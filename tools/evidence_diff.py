#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сравнение доказательств двух выпусков: что прибавилось и не потерялось ли что-то.

Снимок протокола выпуска — это перечень наборов и имён проверок. Между выпусками он растёт,
но ничто не мешало ему и молча сократиться: набор можно переименовать, проверку — выключить,
и порог «не менее 55 наборов» этого не заметит. Инструмент сравнивает снимок прошлого
выпуска с текущим протоколом и называет потери по именам:

  • наборы, которые исчезли или появились;
  • проверки, которых не стало (по паре «набор :: имя проверки») или которые добавились;
  • новые провалы и исправленные провалы.

Вердикт `REGRESSION`, если исчез набор, исчезла проверка или появился новый провал.
Осознанное сокращение принимается флагом `--allow-reduction "<причина>"` и записывается в
документ: причина остаётся в истории, а не в переписке.

Запуск:
  python3 tools/evidence_diff.py                       # прошлый выпуск → текущий протокол
  python3 tools/evidence_diff.py --base docs/protocols/acceptance-v1.63.0.json \
      --new docs/protocols/acceptance-v1.64.0.json --out /tmp/diff.md
  python3 tools/evidence_diff.py --check               # код 1 при регрессе

Коды возврата: 0 — доказательства не убыли, 1 — регресс, 2 — нечего сравнивать.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PROTOCOLS = os.path.join(ROOT, "docs", "protocols")
RELEASES = os.path.join(PROTOCOLS, "releases.json")
ACCEPT = os.path.join(PROTOCOLS, "acceptance-latest.json")
SERVER = os.path.join(ROOT, "sup-ip", "server.py")


def build_version():
    try:
        txt = open(SERVER, encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', txt, re.M)
    return m.group(1) if m else ""


def version_key(v):
    try:
        return tuple(int(x) for x in (v or "0").split(".")[:3])
    except ValueError:
        return (0,)


def load(path):
    """{набор: {"checks": [имена], "failed": n, "passed": n}} из протокола приёмки."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    suites = {}
    for name, info in (data.get("suites") or {}).items():
        checks = [c.get("name") or "" for c in (info.get("checks") or []) if isinstance(c, dict)]
        suites[name] = {"checks": checks,
                        "failed": int(info.get("failed") or 0),
                        "passed": int(info.get("passed") or 0)}
    return {"suites": suites, "ok": data.get("ok") is True,
            "started_at": data.get("started_at") or "", "finished_at": data.get("finished_at") or ""}


def totals(proto):
    suites = proto.get("suites") or {}
    return {"suites": len(suites),
            "checks": sum(len(s["checks"]) for s in suites.values()),
            "passed": sum(s["passed"] for s in suites.values()),
            "failed": sum(s["failed"] for s in suites.values())}


def previous_release(version, protocols=None):
    """Прошлый выпуск со снимком протокола: (версия, путь) или (None, None)."""
    protocols = protocols or PROTOCOLS
    try:
        data = json.load(open(os.path.join(protocols, "releases.json"), encoding="utf-8"))
    except Exception:
        data = {}
    best = None
    for rec in data.get("releases") or []:
        if not isinstance(rec, dict):
            continue
        ver = rec.get("version") or ""
        if not re.match(r"^\d+\.\d+\.\d+$", ver) or version_key(ver) >= version_key(version):
            continue
        path = os.path.join(protocols, rec.get("acceptance") or "acceptance-v%s.json" % ver)
        if os.path.isfile(path) and (best is None or version_key(ver) > version_key(best[0])):
            best = (ver, path)
    return best if best else (None, None)


def diff(base, new):
    """Разница двух протоколов: наборы, проверки, провалы."""
    b_suites, n_suites = base.get("suites") or {}, new.get("suites") or {}
    suites_added = sorted(set(n_suites) - set(b_suites))
    suites_removed = sorted(set(b_suites) - set(n_suites))
    checks_added, checks_removed = [], []
    for suite in sorted(set(b_suites) & set(n_suites)):
        before = set(b_suites[suite]["checks"])
        after = set(n_suites[suite]["checks"])
        checks_added += ["%s :: %s" % (suite, c) for c in sorted(after - before)]
        checks_removed += ["%s :: %s" % (suite, c) for c in sorted(before - after)]
    failures_new = sorted(n for n, s in n_suites.items()
                          if s["failed"] > (b_suites.get(n, {}).get("failed") or 0))
    failures_fixed = sorted(n for n, s in b_suites.items()
                            if s["failed"] > (n_suites.get(n, {}).get("failed") or 0))
    return {"suites_added": suites_added, "suites_removed": suites_removed,
            "checks_added": checks_added, "checks_removed": checks_removed,
            "failures_new": failures_new, "failures_fixed": failures_fixed,
            "totals_base": totals(base), "totals_new": totals(new)}


def regressions(d, ignore=()):
    """Причины регресса доказательств; пустой список — сокращения нет.

    `ignore` — наборы, которые судят сам снимок (SNAPSHOT_SUITES): до записи снимка они по
    определению неполны, их сравнение осмысленно только на перезапуске после снимка.
    """
    ignore = set(ignore or ())
    suites_removed = [x for x in d["suites_removed"] if x not in ignore]
    checks_removed = [x for x in d["checks_removed"] if x.split(" :: ")[0] not in ignore]
    failures_new = [x for x in d["failures_new"] if x not in ignore]
    bad = []
    if suites_removed:
        bad.append("исчезли наборы: %s" % ", ".join(suites_removed[:5]))
    if checks_removed:
        bad.append("исчезли проверки: %s%s" %
                   ("; ".join(checks_removed[:3]),
                    " (и ещё %d)" % (len(checks_removed) - 3) if len(checks_removed) > 3 else ""))
    if failures_new:
        bad.append("новые провалы: %s" % ", ".join(failures_new[:5]))
    return bad


def _cell(items, limit=8):
    if not items:
        return "—"
    shown = ", ".join("`%s`" % x for x in items[:limit])
    if len(items) > limit:
        shown += " … и ещё %d" % (len(items) - limit)
    return shown


def render(version, base_version, d, allow_reduction=""):
    """Документ сравнения: читается комиссией, числа берутся из протоколов."""
    bad = regressions(d) if not allow_reduction else []
    verdict = "OK" if not bad else "REGRESSION"
    b, n = d["totals_base"], d["totals_new"]
    delta = lambda k: "%+d" % (n[k] - b[k])
    lines = [
        "# Доказательства выпуска %s: что прибавилось" % version,
        "",
        "<!-- generated by tools/evidence_diff.py; не редактировать вручную -->",
        "",
        "Сравнивается снимок протокола приёмки прошлого выпуска **%s** с протоколом выпуска **%s**."
        % (base_version, version),
        "Сравнение идёт по именам: набор → проверка. Пропавшая проверка или пропавший набор —"
        " потеря доказательства, даже если общий счётчик остался прежним.",
        "",
        "## 1. Итог",
        "",
        "| Показатель | %s | %s | Разница |" % (base_version, version),
        "|---|---|---|---|",
        "| Наборы | %d | %d | %s |" % (b["suites"], n["suites"], delta("suites")),
        "| Проверки | %d | %d | %s |" % (b["checks"], n["checks"], delta("checks")),
        "| Выполнено | %d | %d | %s |" % (b["passed"], n["passed"], delta("passed")),
        "| Провалы | %d | %d | %s |" % (b["failed"], n["failed"], delta("failed")),
        "",
        "- Вердикт сравнения: **%s**" % verdict,
    ]
    if allow_reduction:
        lines.append("- Сокращение принято осознанно: %s" % allow_reduction)
    if not bad and not allow_reduction:
        lines.append("- Ни один набор и ни одна проверка не потеряны, новых провалов нет.")
    lines += [
        "",
        "## 2. Что изменилось",
        "",
        "| Изменение | Состав |",
        "|---|---|",
        "| Новые наборы | %s |" % _cell(d["suites_added"]),
        "| Исчезли наборы | %s |" % _cell(d["suites_removed"]),
        "| Новые проверки | %s |" % _cell(d["checks_added"], limit=5),
        "| Исчезли проверки | %s |" % _cell(d["checks_removed"], limit=5),
        "| Новые провалы | %s |" % _cell(d["failures_new"]),
        "| Исправленные провалы | %s |" % _cell(d["failures_fixed"]),
        "",
        "## 3. Как проверяется",
        "",
        "Наборы-судьи снимка (`SNAPSHOT_SUITES`) до его записи по определению неполны, поэтому"
        " воротами снимка не судятся, но в этой таблице видны как есть; после перезапуска"
        " набора `evidence_diff_test.py` выпуск проверяется уже без исключений.",
        "",
        "Снимок выпуска не записывается, если сравнение даёт регресс: `tools/snapshot_release.py`"
        " вызывает это сравнение до записи файлов. Осознанное сокращение принимается флагом"
        " `--allow-evidence-reduction \"<причина>\"` и остаётся в этом документе.",
        "",
        "Свидетельство: `sup-ip/tests/evidence_diff_test.py` — потеря проверки, потеря набора и"
        " новый провал распознаются по именам, растущий протокол регрессом не считается,"
        " документ сходится с протоколами, правило действует в снимке и комплекте.",
        "",
    ]
    return "\n".join(lines)


def render_bootstrap(version, new):
    """Документ для первого снимка: сравнивать пока не с чем, но перечень зафиксирован."""
    t = totals(new)
    return "\n".join([
        "# Доказательства выпуска %s: начало ряда" % version,
        "",
        "<!-- generated by tools/evidence_diff.py; не редактировать вручную -->",
        "",
        "Снимка протокола прошлого выпуска нет, поэтому сравнивать не с чем: перечень наборов и",
        "проверок этого выпуска становится базой для следующих сравнений.",
        "",
        "| Показатель | %s |" % version,
        "|---|---|",
        "| Наборы | %d |" % t["suites"],
        "| Проверки | %d |" % t["checks"],
        "| Выполнено | %d |" % t["passed"],
        "| Провалы | %d |" % t["failed"],
        "",
    ])


def check(base_path, new_path, allow_reduction="", ignore=()):
    """Причины регресса между двумя файлами протоколов; пустой список — всё в порядке."""
    if not (os.path.isfile(base_path) and os.path.isfile(new_path)):
        return []
    d = diff(load(base_path), load(new_path))
    return [] if allow_reduction else regressions(d, ignore=ignore)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", help="протокол прошлого выпуска (по умолчанию — прошлый снимок)")
    ap.add_argument("--new", default=ACCEPT, help="текущий протокол приёмки")
    ap.add_argument("--version", help="номер текущего выпуска (по умолчанию из sup-ip/server.py)")
    ap.add_argument("--out", help="куда записать документ сравнения")
    ap.add_argument("--json", action="store_true", help="напечатать разницу в JSON")
    ap.add_argument("--check", action="store_true", help="только проверить: код 1 при регрессе")
    ap.add_argument("--allow-reduction", default="", help="причина осознанного сокращения")
    a = ap.parse_args()

    version = a.version or build_version()
    base_path = a.base
    base_version = ""
    if base_path:
        m = re.search(r"acceptance-v(\d+\.\d+\.\d+)\.json$", os.path.basename(base_path))
        base_version = m.group(1) if m else "?"
    else:
        base_version, base_path = previous_release(version)
    if not base_path or not os.path.isfile(base_path):
        print("Нечего сравнивать: снимка прошлого выпуска нет")
        return 2
    if not os.path.isfile(a.new):
        print("Нечего сравнивать: нет протокола %s" % os.path.relpath(a.new, ROOT))
        return 2

    d = diff(load(base_path), load(a.new))
    bad = [] if a.allow_reduction else regressions(d)
    if a.json:
        d = dict(d, version=version, base_version=base_version, regressions=bad)
        print(json.dumps(d, ensure_ascii=False, indent=1))
    if a.check or not a.out:
        b, n = d["totals_base"], d["totals_new"]
        print("Доказательства %s → %s: наборы %d→%d, проверки %d→%d, новые провалы: %d"
              % (base_version, version, b["suites"], n["suites"], b["checks"], n["checks"],
                 len(d["failures_new"])))
        for reason in bad:
            print("  - " + reason)
        if bad:
            print("ИТОГ: REGRESSION")
            return 1
        print("ИТОГ: OK" + (" (сокращение принято: %s)" % a.allow_reduction if a.allow_reduction else ""))
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(render(version, base_version, d, allow_reduction=a.allow_reduction))
        print("  документ: %s" % os.path.relpath(a.out, ROOT))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
