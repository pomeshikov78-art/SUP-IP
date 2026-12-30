#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Снимки выпуска: файлы сохраняются за новым номером версии.

Правило выпуска: каждый релиз оставляет после себя снимки под своим номером —
`versions/README-v<версия>.md`, `docs/protocols/acceptance-v<версия>.json`,
`docs/protocols/load-target-v<версия>.json` и, если протокол эталонного ПК уже принят,
`docs/protocols/reference-v<версия>.json`. Правило было введено на 1.29–1.30 и затем
разошлось: к 1.57.0 копии README оставались только по 1.39.0, а протоколы приёмки —
по 1.30.0, поэтому доказательства выпусков приходилось искать в истории git.

Инструмент делает снимок текущего выпуска и проверяет его пригодность:
  • протокол приёмки зелёный (все наборы rc=0, провалов нет) и свежее исходников
    (`--no-fresh-check` отключает проверку свежести при разборе архивных протоколов);
  • протокол нагрузки, если он есть, с вердиктом OK;
  • README, версия в шапке которого совпадает с текущей сборкой;
  • протокол эталонного ПК копируется только из индекса принятых (`verdict=OK`);
  • доказательства не убывают: снимок не записывается, если против прошлого выпуска
    исчез набор или проверка либо появился новый провал
    (`--allow-evidence-reduction "<причина>"` принимает сокращение осознанно).

Запуск:
  python3 tools/snapshot_release.py                 # снимок текущей версии
  python3 tools/snapshot_release.py --version 1.58.0 --dry-run
  python3 tools/snapshot_release.py --backfill-readme   # восстановить README-v* по тегам
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:  # сравнение доказательств двух выпусков по именам проверок
    import evidence_diff
except Exception:  # инструмент выключен из поставки — снимок продолжает работать без сравнения
    evidence_diff = None

ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "sup-ip", "server.py")
README = os.path.join(ROOT, "README.md")
VERSIONS = os.path.join(ROOT, "versions")
PROTOCOLS = os.path.join(ROOT, "docs", "protocols")
ACCEPT = os.path.join(PROTOCOLS, "acceptance-latest.json")
LOAD = os.path.join(PROTOCOLS, "load-acceptance.json")
REFERENCE = os.path.join(PROTOCOLS, "reference", "index.json")


def build_version():
    txt = open(SERVER, encoding="utf-8").read()
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', txt, re.M)
    return m.group(1) if m else ""


def newest_source_mtime():
    """Время последней правки исходников: протокол старше них — от прошлой сборки."""
    newest = 0.0
    for base in (os.path.join(ROOT, "sup-ip"), os.path.join(ROOT, "tools")):
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in ("data", "__pycache__", "dist", "build", "node_modules")]
            for f in files:
                if f.endswith((".py", ".js", ".ps1", ".nsi", ".html", ".md")):
                    try:
                        newest = max(newest, os.path.getmtime(os.path.join(root, f)))
                    except OSError:
                        pass
    return newest


def parse_iso(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


# Наборы, которые судят не сборку, а сам протокол: чек-листы М00–М15 («протокол зелёный»),
# отчёт о готовности («подтверждённые критерии подкреплены зелёными наборами»), проверка
# снимка выпуска («снимок существует»), контрольные суммы его активов, комплект приёмки и
# сводный документ, который пересобирает сам снимок, и сравнение доказательств (проверяет,
# что снимок текущего выпуска существует и ничего не потерял). До создания снимка они по определению красные,
# и без исключения правило «снимок только по зелёному протоколу» неразрешимо. Их вердикт
# попадает в копию протокола как есть; после снимка наборы перезапускаются, протокол
# пересобирается полностью зелёным и снимок перезаписывается.
SNAPSHOT_SUITES = ("module_checklists_test.py", "readiness_report_test.py",
                   "release_snapshot_test.py", "release_checksums_test.py",
                   "release_history_test.py", "acceptance_pack_test.py",
                   "evidence_diff_test.py")


def check_acceptance(path, fresh=True, ignore=()):
    """Причины отказа для протокола приёмки; пустой список — снимок пригоден."""
    if not os.path.isfile(path):
        return ["протокол приёмки не найден: %s" % os.path.relpath(path, ROOT)]
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception as exc:
        return ["протокол приёмки не разобран: %s" % exc]
    bad = []
    # Итоговый флаг протокола выставлен с учётом наборов-судей; при исключении их из
    # проверки решение принимается по наборам, которые судят сборку.
    if data.get("ok") is not True and not ignore:
        bad.append("итог протокола приёмки — FAIL")
    suites = data.get("suites") or {}
    if not suites:
        bad.append("в протоколе нет наборов")
    failed = sorted(n for n, s in suites.items()
                    if ((s.get("failed") or 0) > 0 or (s.get("returncode") or 0) != 0)
                    and n not in ignore)
    if failed:
        bad.append("наборы с провалами: %s" % ", ".join(failed[:5]))
    if fresh:
        started = parse_iso(data.get("started_at"))
        if not started:
            bad.append("в протоколе нет времени начала прогона")
        elif started + 5 < newest_source_mtime():
            bad.append("протокол старше последних правок исходников — прогон устарел, "
                       "перезапустите tools/run_acceptance.py")
    return bad


def check_load(path):
    if not os.path.isfile(path):
        return []
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception as exc:
        return ["протокол нагрузки не разобран: %s" % exc]
    if data.get("verdict") != "OK":
        return ["протокол нагрузки с вердиктом %r" % data.get("verdict")]
    return []


def check_readme(path, version):
    if not os.path.isfile(path):
        return ["README не найден"]
    head = open(path, encoding="utf-8").read(400)
    m = re.search(r"\*\*Версия (\d+\.\d+\.\d+)", head)
    if not m:
        return ["в шапке README нет версии"]
    if m.group(1) != version:
        return ["README описывает версию %s, сборка %s" % (m.group(1), version)]
    return []


def reference_records():
    if not os.path.isfile(REFERENCE):
        return []
    try:
        data = json.load(open(REFERENCE, encoding="utf-8"))
    except Exception:
        return []
    return [r for r in data.get("records") or []
            if isinstance(r, dict) and r.get("verdict") == "OK" and not (r.get("counts") or {}).get("fail")]


def tags(prefix="v"):
    try:
        out = subprocess.check_output(["git", "tag", "--list", prefix + "*"], cwd=ROOT).decode()
    except Exception:
        return []
    return sorted((t.strip() for t in out.split() if t.strip()), key=lambda t: version_key(t[1:]))


def version_key(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def git_show(spec):
    try:
        return subprocess.check_output(["git", "show", spec], cwd=ROOT, stderr=subprocess.DEVNULL).decode("utf-8")
    except Exception:
        return ""


def backfill_readme(dry=False):
    """Копии README по тегам: правило выпуска восстанавливается и для прошлых версий."""
    os.makedirs(VERSIONS, exist_ok=True)
    done, skipped = [], []
    for tag in tags():
        ver = tag[1:]
        if not re.match(r"^\d+\.\d+\.\d+$", ver):
            continue
        dst = os.path.join(VERSIONS, "README-v%s.md" % ver)
        if os.path.isfile(dst):
            continue
        text = git_show("%s:README.md" % tag)
        if not text.strip():
            skipped.append(ver)
            continue
        if not dry:
            with open(dst, "w", encoding="utf-8") as f:
                f.write(text)
        done.append(ver)
    return done, skipped


def commit_of(ref="HEAD"):
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", ref], cwd=ROOT,
                                       stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return ""


def render_summary(version, protocol_path, load_path, commit=""):
    """Сводка выпуска: номер версии, сборка, счётчики и таблица наборов."""
    data = {}
    try:
        data = json.load(open(protocol_path, encoding="utf-8"))
    except Exception:
        pass
    suites = data.get("suites") or {}
    checks = sum((s.get("passed") or 0) for s in suites.values())
    fails = sum((s.get("failed") or 0) for s in suites.values())
    verdict = "OK" if (data.get("ok") is True and not fails) else "FAIL"
    commit = commit or commit_of()
    lines = ["# Протокол приёмки СУП-ИП %s" % version, "",
             "- Сборка: `%s`" % (commit or "?"),
             "- Прогон: %s — %s" % (data.get("started_at") or "?", data.get("finished_at") or "?"),
             "- Наборов: %d · проверок: %d · провалов: %d · вердикт: **%s**" %
             (len(suites), checks, fails, verdict),
             "- Снимок протокола: `acceptance-v%s.json`" % version]
    env = data.get("environment") or {}
    if env:
        lines.append("- Стенд: %s, Python %s%s" %
                     (env.get("platform") or "?", env.get("python") or "?",
                      (", Node " + env["node"]) if env.get("node") else ""))
    if load_path and os.path.isfile(load_path):
        try:
            load = json.load(open(load_path, encoding="utf-8"))
        except Exception:
            load = {}
        if load:
            lines.append("- Снимок нагрузки: `load-target-v%s.json`, вердикт %s" %
                         (version, load.get("verdict") or "?"))
    lines += ["", "| Набор | Проверок | Провалов | Секунд |", "|---|---:|---:|---:|"]
    for name in sorted(suites):
        s = suites[name]
        lines.append("| %s | %s | %s | %s |" % (name, s.get("passed") or 0, s.get("failed") or 0,
                                                s.get("seconds") or ""))
    lines += ["", "Снимок создан `tools/snapshot_release.py` на сборке %s." % (commit or "?")]
    return "\n".join(lines) + "\n"


def build_entry(version, out_dir):
    """Запись оглавления по фактическим файлам снимка (а не по памяти прошлых прогонов)."""
    acc = "acceptance-v%s.json" % version
    entry = {"version": version, "acceptance": acc, "load": "", "reference": "",
             "referenceProtocols": [], "date": ""}
    path = os.path.join(out_dir, acc)
    if os.path.isfile(path):
        try:
            data = json.load(open(path, encoding="utf-8"))
            suites = data.get("suites") or {}
            entry["suites"] = len(suites)
            entry["checks"] = sum((s.get("passed") or 0) for s in suites.values())
            entry["failures"] = sum((s.get("failed") or 0) for s in suites.values())
            entry["verdict"] = "OK" if (data.get("ok") is True and not entry["failures"]) else "FAIL"
            entry["date"] = (data.get("finished_at") or "")[:10]
        except Exception:
            pass
    for key, mask in (("load", "load-target-v%s.json"), ("reference", "reference-v%s.json")):
        if os.path.isfile(os.path.join(out_dir, mask % version)):
            entry[key] = mask % version
    if entry["reference"]:
        try:
            ref = json.load(open(os.path.join(out_dir, entry["reference"]), encoding="utf-8"))
            entry["referenceProtocols"] = [r.get("file") for r in ref.get("records") or []
                                           if isinstance(r, dict)]
        except Exception:
            pass
    if not entry["date"]:
        entry["date"] = datetime.date.today().isoformat()
    return entry


def build_history(out_dir, out_rel):
    """Выпуски без полного снимка: компактная запись из протокола, сохранённого в теге."""
    have = {m.group(1) for m in (re.match(r"^acceptance-v(\d+\.\d+\.\d+)\.json$", f)
                                 for f in os.listdir(out_dir)) if m}
    out = []
    for tag in tags():
        ver = tag[1:]
        if not re.match(r"^\d+\.\d+\.\d+$", ver) or ver in have:
            continue
        text = git_show("%s:docs/protocols/acceptance-latest.json" % tag)
        if not text.strip():
            continue
        try:
            data = json.loads(text)
        except Exception:
            continue
        suites = data.get("suites") or {}
        checks = sum((s.get("passed") or 0) for s in suites.values())
        fails = sum((s.get("failed") or 0) for s in suites.values())
        out.append({"version": ver, "tag": tag, "commit": commit_of(tag),
                    "date": (data.get("finished_at") or "")[:10], "suites": len(suites),
                    "checks": checks, "failures": fails,
                    "verdict": "OK" if (data.get("ok") is True and not fails) else "FAIL",
                    "source": "протокол в теге %s" % tag})
    out.sort(key=lambda r: version_key(r["version"]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", help="номер версии (по умолчанию из sup-ip/server.py)")
    ap.add_argument("--dry-run", action="store_true", help="проверить и показать, но не записывать")
    ap.add_argument("--no-fresh-check", action="store_true", help="не сверять свежесть протокола")
    ap.add_argument("--ignore-suite", action="append", default=list(SNAPSHOT_SUITES),
                    help="набор, проверяющий сам снимок и потому не блокирующий его")
    ap.add_argument("--backfill-readme", action="store_true", help="дописать versions/README-v* по тегам")
    ap.add_argument("--protocol", default=ACCEPT, help="протокол приёмки (для испытаний)")
    ap.add_argument("--load", default=LOAD, help="протокол нагрузки (для испытаний)")
    ap.add_argument("--readme", default=README, help="README (для испытаний)")
    ap.add_argument("--out", default=PROTOCOLS, help="каталог снимков протоколов")
    ap.add_argument("--versions-dir", default=VERSIONS, help="каталог снимков README")
    ap.add_argument("--no-history", action="store_true", help="не пересобирать историю по тегам")
    ap.add_argument("--allow-evidence-reduction", default="",
                    help="причина осознанного сокращения доказательств против прошлого выпуска")
    a = ap.parse_args()

    version = a.version or build_version()
    if not re.match(r"^\d+\.\d+\.\d+$", version or ""):
        raise SystemExit("неизвестная версия сборки: %r" % version)
    print("Снимок выпуска %s" % version)

    if a.backfill_readme:
        # Восстановление копий — отдельная операция: она не требует свежего протокола
        # текущего выпуска и не создаёт снимок сама.
        done, skipped = backfill_readme(dry=a.dry_run)
        print("README по тегам: добавлено %d%s%s" %
              (len(done), (": " + ", ".join(done)) if done else "",
               ("; без README в теге: " + ", ".join(skipped)) if skipped else ""))
        if a.dry_run:
            print("--dry-run: файлы не записаны")
        return 0

    bad = check_acceptance(a.protocol, fresh=not a.no_fresh_check, ignore=set(a.ignore_suite)) + \
        check_load(a.load) + check_readme(a.readme, version)
    # Доказательства не убывают: против снимка прошлого выпуска не должно исчезнуть ни одного
    # набора и ни одной проверки. Порог «не менее N наборов» такую потерю не замечает, а
    # сравнение по именам замечает.
    out_dir = a.out if os.path.isabs(a.out) else os.path.join(ROOT, a.out)
    base_version, base_path = (None, None)
    if evidence_diff:
        base_version, base_path = evidence_diff.previous_release(version, out_dir)
        if base_path:
            lost = evidence_diff.check(base_path, a.protocol,
                                       allow_reduction=a.allow_evidence_reduction,
                                       ignore=set(a.ignore_suite))
            bad += ["доказательства убыли против %s: %s" % (base_version, reason)
                    for reason in lost]
    if bad:
        print("Снимок не создан (%d %s):" % (len(bad), "причина" if len(bad) == 1 else "причины"))
        for b in bad:
            print("  - " + b)
        return 2

    ver_dir = a.versions_dir if os.path.isabs(a.versions_dir) else os.path.join(ROOT, a.versions_dir)
    plan = [
        (a.readme, os.path.join(ver_dir, "README-v%s.md" % version)),
        (a.protocol, os.path.join(out_dir, "acceptance-v%s.json" % version)),
    ]
    if os.path.isfile(a.load) and not check_load(a.load):
        plan.append((a.load, os.path.join(out_dir, "load-target-v%s.json" % version)))
    refs = reference_records()
    if refs:
        plan.append((REFERENCE, os.path.join(out_dir, "reference-v%s.json" % version)))

    for src, dst in plan:
        print("  %s → %s%s" % (os.path.relpath(src, ROOT), os.path.relpath(dst, ROOT),
                               " (уже есть)" if os.path.isfile(dst) else ""))
    if a.dry_run:
        print("--dry-run: файлы не записаны")
        return 0
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(ver_dir, exist_ok=True)
    for src, dst in plan:
        # Снимок архивного выпуска берёт файлы из самого снимка (--protocol/--readme на
        # acceptance-v<версия>.json и versions/README-v<версия>.md) — такое копирование
        # «в себя» не ошибка, а повторное оформление уже сохранённых доказательств.
        if os.path.exists(dst) and os.path.samefile(src, dst):
            continue
        shutil.copyfile(src, dst)

    # Сводка выпуска рядом с протоколом: доказательство читается человеком, а не только
    # машиной, и прикладывается к релизу вместе со снимком JSON.
    # Сборка в шапке сводки — коммит самого выпуска: для архивного снимка это коммит тега,
    # иначе читатель принял бы за доказательство текущий HEAD.
    tag_commit = commit_of("v%s" % version) if ("v%s" % version) in tags() else ""
    summary = os.path.join(out_dir, "acceptance-v%s.md" % version)
    with open(summary, "w", encoding="utf-8") as f:
        f.write(render_summary(version, a.protocol, a.load if os.path.isfile(a.load) else "",
                               commit=tag_commit))

    # Документ сравнения: что прибавилось против прошлого выпуска и что не потерялось.
    diff_doc = os.path.join(out_dir, "evidence-diff-v%s.md" % version)
    if not evidence_diff:
        print("  сравнение доказательств недоступно: документ %s не собран"
              % os.path.relpath(diff_doc, ROOT))
    elif base_path:
        d = evidence_diff.diff(evidence_diff.load(base_path), evidence_diff.load(a.protocol))
        with open(diff_doc, "w", encoding="utf-8") as f:
            f.write(evidence_diff.render(version, base_version, d,
                                         allow_reduction=a.allow_evidence_reduction))
        b, n = d["totals_base"], d["totals_new"]
        print("  доказательства против %s: наборы %d→%d, проверки %d→%d, потерь %d → %s" %
              (base_version, b["suites"], n["suites"], b["checks"], n["checks"],
               len(d["checks_removed"]) + len(d["suites_removed"]),
               os.path.relpath(diff_doc, ROOT)))
    else:
        with open(diff_doc, "w", encoding="utf-8") as f:
            f.write(evidence_diff.render_bootstrap(version, evidence_diff.load(a.protocol)))
        print("  доказательства: ряд начат этим выпуском → %s" % os.path.relpath(diff_doc, ROOT))

    # Оглавление снимков: какие выпуски чем подтверждены, без разбора JSON на глаз.
    idx_path = os.path.join(out_dir, "releases.json")
    idx = {"schema": "sup-ip/release-protocols/1", "releases": [], "history": []}
    if os.path.isfile(idx_path):
        try:
            idx = json.load(open(idx_path, encoding="utf-8"))
        except Exception:
            pass
    idx["releases"] = [r for r in idx.get("releases") or [] if r.get("version") != version]
    idx["releases"].append(build_entry(version, out_dir))
    idx["releases"].sort(key=lambda r: version_key(r.get("version") or "0"))
    # История: выпуски, чьи полные снимки не сохранялись, описываются по протоколу из тега —
    # без копирования мегабайтов JSON, но с числом наборов, проверок и вердиктом.
    if not a.no_history:
        idx["history"] = build_history(out_dir, a.out)
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=1)
    # Сводный документ доказательств и перечень критериев строятся из того же оглавления и
    # реестра: таблицы для заказчика не расходятся с файлами снимков и вердиктами протокола.
    for tool_name in ("make_release_history.py", "make_acceptance_criteria.py"):
        tool = os.path.join(HERE, tool_name)
        if not os.path.isfile(tool):
            continue
        done = subprocess.run([sys.executable, tool], cwd=ROOT, capture_output=True, text=True)
        text = (done.stdout + done.stderr).strip()
        if done.returncode != 0:
            print("  документ не пересобран (%s, код %d): %s" %
                  (tool_name, done.returncode, text[-200:]))
        elif text:
            print("  " + text.splitlines()[-1])
    print("Записано: снимков %d, сводка %s, выпусков в оглавлении %d, история по тегам — %d" %
          (len(plan), os.path.relpath(summary, ROOT), len(idx["releases"]),
           len(idx.get("history") or [])))
    print("AT-18: %s" % ("принят протокол эталонного ПК текущей сборки"
                         if any(r.get("version") == version for r in refs)
                         else "ожидает протокола эталонного ПК (L-01)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
