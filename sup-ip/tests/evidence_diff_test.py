#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания сравнения доказательств двух выпусков (AT-19, L-07).

Снимок протокола — перечень наборов и имён проверок. Порог «не менее N наборов» не замечает,
что проверка исчезла, а набор переименован: счётчик тот же, доказательство — другое.
Набор проверяет, что сравнение по именам ловит потерю, не считает регрессом рост и что
правило действует при записи снимка выпуска.

Запуск: python3 tests/evidence_diff_test.py
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
TOOL = os.path.join(ROOT, "tools", "evidence_diff.py")
sys.path.insert(0, os.path.join(ROOT, "tools"))
try:  # единый список наборов-судей снимка
    from snapshot_release import SNAPSHOT_SUITES as judges
except Exception:
    judges = ()
SNAPSHOT = os.path.join(ROOT, "tools", "snapshot_release.py")
PROTOCOLS = os.path.join(ROOT, "docs", "protocols")

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        print("  FAIL " + name + ("  " + str(extra) if extra else ""))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def tool():
    spec = importlib.util.spec_from_file_location("evidence_diff_t", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(*args):
    p = subprocess.run([sys.executable, TOOL] + list(args), capture_output=True, text=True, cwd=ROOT)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def proto(path, suites, ok_flag=True):
    """Протокол приёмки: suites = {набор: [(имя проверки, прошла ли)]}."""
    data = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ok": ok_flag, "suites": {}}
    for name, checks in suites.items():
        data["suites"][name] = {
            "passed": sum(1 for _, p in checks if p), "failed": sum(1 for _, p in checks if not p),
            "returncode": 0 if all(p for _, p in checks) else 1,
            "checks": [{"name": n, "passed": p, "detail": ""} for n, p in checks]}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def main():
    print("== Инструмент сравнения доказательств ==")
    ed = tool()
    ver = ed.build_version()
    check("инструмент сравнения существует", os.path.isfile(TOOL))
    check("версия сборки читается", bool(re.match(r"^\d+\.\d+\.\d+$", ver or "")), ver)
    check("набор включён в приёмочный прогон",
          "evidence_diff_test.py" in read(os.path.join(ROOT, "tools", "run_acceptance.py")))

    print("== Прошлый выпуск находится по оглавлению ==")
    base_ver, base_path = ed.previous_release(ver)
    check("прошлый выпуск найден", bool(base_path) and os.path.isfile(base_path), base_path)
    check("прошлый выпуск старше текущего", ed.version_key(base_ver) < ed.version_key(ver), base_ver)
    check("из двух прошлых выпусков выбран ближайший",
          base_ver == max((r["version"] for r in json.load(open(
              os.path.join(PROTOCOLS, "releases.json"), encoding="utf-8"))["releases"]
              if ed.version_key(r["version"]) < ed.version_key(ver)), key=ed.version_key), base_ver)

    print("== Сравнение по именам: потеря видна ==")
    tmp = tempfile.mkdtemp(prefix="supip-diff-")
    b = os.path.join(tmp, "base.json")
    proto(b, {"api_test.py": [("health", True), ("state без сессии", True)],
              "graph_test.py": [("цикл найден", True)]})
    d = ed.diff(ed.load(b), ed.load(b))
    check("одинаковые протоколы не дают разницы",
          not any(d[k] for k in ("suites_added", "suites_removed", "checks_added",
                                 "checks_removed", "failures_new")), d)
    check("одинаковые протоколы не считаются регрессом", ed.regressions(d) == [], ed.regressions(d))

    # исчезла одна проверка: счётчики набора уменьшились, имя пропало
    n1 = os.path.join(tmp, "lost-check.json")
    proto(n1, {"api_test.py": [("health", True)], "graph_test.py": [("цикл найден", True)]})
    d1 = ed.diff(ed.load(b), ed.load(n1))
    check("исчезнувшая проверка названа по имени",
          d1["checks_removed"] == ["api_test.py :: state без сессии"], d1["checks_removed"])
    check("исчезнувшая проверка — регресс", len(ed.regressions(d1)) == 1, ed.regressions(d1))
    rc, text = run("--base", b, "--new", n1, "--check")
    check("код 1 при потере проверки", rc == 1 and "REGRESSION" in text, (rc, text[-200:]))

    # исчез набор целиком
    n2 = os.path.join(tmp, "lost-suite.json")
    proto(n2, {"api_test.py": [("health", True), ("state без сессии", True)]})
    d2 = ed.diff(ed.load(b), ed.load(n2))
    check("исчезнувший набор назван", d2["suites_removed"] == ["graph_test.py"], d2["suites_removed"])
    check("исчезнувший набор — регресс",
          any("набор" in r for r in ed.regressions(d2)), ed.regressions(d2))

    # переименование — это потеря плюс прибавление, а не «всё хорошо»
    n3 = os.path.join(tmp, "renamed.json")
    proto(n3, {"api_test.py": [("health", True), ("state без сессии → 401", True)],
               "graph_test.py": [("цикл найден", True)]})
    d3 = ed.diff(ed.load(b), ed.load(n3))
    check("переименование видно как потеря",
          d3["checks_removed"] == ["api_test.py :: state без сессии"]
          and d3["checks_added"] == ["api_test.py :: state без сессии → 401"], d3)
    check("переименование блокируется без явной причины", ed.regressions(d3) != [])

    print("== Наборы-судьи не судят снимок до его записи ==")
    check("потеря в наборе-судье не блокирует снимок",
          ed.regressions(d2, ignore={"graph_test.py"}) == [],
          ed.regressions(d2, ignore={"graph_test.py"}))
    check("исключение не скрывает потерю в обычном наборе",
          ed.regressions(d1, ignore={"graph_test.py"}) != [],
          ed.regressions(d1, ignore={"graph_test.py"}))
    check("исключение действует только по имени набора",
          ed.regressions(d2, ignore={"api_test.py"}) != [])

    print("== Рост и исправления регрессом не считаются ==")
    n4 = os.path.join(tmp, "growth.json")
    proto(n4, {"api_test.py": [("health", True), ("state без сессии", True), ("новая проверка", True)],
               "graph_test.py": [("цикл найден", True)],
               "new_test.py": [("первая проверка", True)]})
    d4 = ed.diff(ed.load(b), ed.load(n4))
    check("новые набор и проверки перечислены",
          d4["suites_added"] == ["new_test.py"]
          and d4["checks_added"] == ["api_test.py :: новая проверка"], d4)
    check("рост не считается регрессом", ed.regressions(d4) == [], ed.regressions(d4))
    rc, text = run("--base", b, "--new", n4, "--check")
    check("код 0 при росте", rc == 0 and "OK" in text, (rc, text[-200:]))
    check("счётчики роста сходятся с протоколами",
          d4["totals_base"]["checks"] == 3 and d4["totals_new"]["checks"] == 5, d4["totals_new"])

    print("== Новый провал — регресс, исправленный — нет ==")
    b5 = os.path.join(tmp, "b5.json")
    proto(b5, {"api_test.py": [("health", False), ("state", True)]})
    n5 = os.path.join(tmp, "n5.json")
    proto(n5, {"api_test.py": [("health", True), ("state", True)]})
    d5 = ed.diff(ed.load(b5), ed.load(n5))
    check("исправленный провал назван", d5["failures_fixed"] == ["api_test.py"], d5)
    check("исправление не регресс", ed.regressions(d5) == [], ed.regressions(d5))
    d6 = ed.diff(ed.load(n5), ed.load(b5))
    check("появившийся провал назван", d6["failures_new"] == ["api_test.py"], d6)
    check("появившийся провал — регресс",
          any("провал" in r for r in ed.regressions(d6)), ed.regressions(d6))

    print("== Документ сравнения ==")
    doc = os.path.join(tmp, "diff.md")
    rc, text = run("--base", b, "--new", n4, "--out", doc, "--version", "9.9.9")
    body = read(doc) if os.path.isfile(doc) else ""
    check("документ записан", rc == 0 and bool(body), (rc, text[-200:]))
    check("документ собран генератором", "generated by tools/evidence_diff.py" in body)
    check("документ называет сравниваемые выпуски", "9.9.9" in body and "1." in body, body[:200])
    check("документ содержит таблицу чисел",
          "| Проверки | 3 | 5 | +2 |" in body, body[body.find("| Проверки"):][:80])
    check("документ называет потерянные проверки", "Исчезли проверки" in body)
    check("документ указывает свидетельство", "evidence_diff_test.py" in body)
    check("документ объясняет исключение наборов-судей", "SNAPSHOT_SUITES" in body)
    check("документ не пустой и без заглушек", "TODO" not in body and "None" not in body)

    d_doc = os.path.join(tmp, "regress.md")
    rc, text = run("--base", b, "--new", n1, "--out", d_doc, "--version", "9.9.9")
    rbody = read(d_doc) if os.path.isfile(d_doc) else ""
    check("регресс попадает в документ", rc == 1 and "REGRESSION" in rbody, rbody[-200:])
    check("в документе названа причина регресса", "state без сессии" in rbody)
    rc, text = run("--base", b, "--new", n1, "--out", d_doc, "--version", "9.9.9",
                   "--allow-reduction", "проверка перенесена в другой набор")
    rbody = read(d_doc) if os.path.isfile(d_doc) else ""
    check("осознанное сокращение принимается и записывается",
          rc == 0 and "проверка перенесена в другой набор" in rbody, (rc, rbody[-200:]))
    rc, text = run("--base", b, "--new", n4, "--json")
    check("--json печатает разницу", rc == 0 and '"checks_added"' in text, text[:200])

    print("== Отказы ==")
    rc, text = run("--base", os.path.join(tmp, "no-such.json"), "--new", n1, "--check")
    check("нет протокола прошлого выпуска — код 2", rc == 2, (rc, text[-200:]))
    rc, text = run("--base", b, "--new", os.path.join(tmp, "no-such.json"), "--check")
    check("нет текущего протокола — код 2", rc == 2, (rc, text[-200:]))

    print("== Реальные снимки: доказательства не убывали ==")
    snap = os.path.join(PROTOCOLS, "acceptance-v%s.json" % ver)
    current = os.path.join(PROTOCOLS, "acceptance-latest.json")
    check("у текущего выпуска есть снимок протокола", os.path.isfile(snap), snap)
    check("текущий протокол приёмки на месте", os.path.isfile(current), current)

    # Сравнение проверяется на последнем подписанном выпуске: его снимок и документ сравнения
    # окончательны, а протокол текущего прогона дописывается по наборам и на середине неполон.
    rel = [r for r in (json.load(open(os.path.join(PROTOCOLS, "releases.json"),
                                      encoding="utf-8")).get("releases") or [])
           if r.get("verdict") == "OK" and r.get("acceptance")]
    rel.sort(key=lambda r: ed.version_key(r.get("version")))
    check("есть хотя бы один подписанный выпуск со снимком", bool(rel), len(rel))
    if rel:
        last = rel[-1]
        last_ver = last["version"]
        last_snap = os.path.join(PROTOCOLS, last["acceptance"])
        last_base_ver, last_base = ed.previous_release(last_ver)
        check("у подписанного выпуска есть снимок протокола", os.path.isfile(last_snap), last_snap)
        check("у подписанного выпуска есть прошлый выпуск для сравнения",
              bool(last_base) and os.path.isfile(last_base), last_base)
        if os.path.isfile(last_snap) and last_base:
            real = ed.diff(ed.load(last_base), ed.load(last_snap))
            check("проверок в выпуске не меньше, чем в прошлом",
                  real["totals_new"]["checks"] >= real["totals_base"]["checks"], real["totals_new"])
            check("наборов в выпуске не меньше, чем в прошлом",
                  real["totals_new"]["suites"] >= real["totals_base"]["suites"], real["totals_new"])
            # Провалы в наборах-судьях на момент записи снимка ожидаемы: они проверяют сам снимок.
            check("новых провалов вне наборов-судей нет",
                  not [x for x in real["failures_new"] if x not in judges],
                  [x for x in real["failures_new"] if x not in judges])
            check("в снимке нет провалов сборки",
                  all(not (s.get("failed") or 0) for n, s in ed.load(last_snap)["suites"].items()
                      if n not in judges),
                  [n for n, s in ed.load(last_snap)["suites"].items()
                   if (s.get("failed") or 0) and n not in judges][:3])
            dd = os.path.join(PROTOCOLS, "evidence-diff-v%s.md" % last_ver)
            dtext = read(dd) if os.path.isfile(dd) else ""
            check("документ сравнения лежит рядом со снимком", bool(dtext), dd)
            check("документ сравнения не фиксирует регресс", dtext and "REGRESSION" not in dtext,
                  dtext[-200:])
            check("документ сравнения называет прошлый выпуск",
                  ("**%s**" % last_base_ver) in dtext, dtext[:300])
            lost = [x for x in real["checks_removed"] + real["suites_removed"]
                    if x.split(" :: ")[0] not in judges]
            check("потеря проверки либо отсутствует, либо объяснена документом",
                  not lost or "Сокращение принято осознанно" in dtext, (lost[:3], dtext[-200:]))

    print("== Правило выпуска в репозитории ==")
    src = read(SNAPSHOT)
    check("снимок сравнивает доказательства до записи", "evidence_diff.check(" in src)
    check("снимок отказывает при потере", "доказательства убыли" in src)
    check("снимок пишет документ сравнения", 'evidence-diff-v%s.md' in src)
    check("осознанное сокращение принимает флаг снимка", "--allow-evidence-reduction" in src)
    pack = read(os.path.join(ROOT, "tools", "make_acceptance_pack.py"))
    check("комплект требует документ сравнения", "evidence-diff-v{ver}.md" in pack)
    hist = read(os.path.join(ROOT, "tools", "make_release_history.py"))
    check("сводный документ ссылается на сравнение", "evidence-diff-v" in hist)

    # Снимок с потерей проверки не создаётся: проверяем на копии снимка прошлого выпуска.
    dry = os.path.join(tmp, "snap")
    os.makedirs(dry)
    shutil.copyfile(base_path, os.path.join(dry, os.path.basename(base_path)))
    shutil.copyfile(os.path.join(PROTOCOLS, "releases.json"), os.path.join(dry, "releases.json"))
    prev = ed.load(base_path)
    suite = sorted(prev["suites"])[0]
    check("для проверки отказа взят набор прошлого выпуска", bool(suite), suite)
    cut = json.load(open(base_path, encoding="utf-8"))
    lost = cut["suites"][suite]["checks"].pop(0)["name"]
    cut["suites"][suite]["passed"] -= 1
    cut["started_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cut["finished_at"] = cut["started_at"]
    cut_path = os.path.join(tmp, "cut.json")
    with open(cut_path, "w", encoding="utf-8") as f:
        json.dump(cut, f, ensure_ascii=False)
    p = subprocess.run([sys.executable, SNAPSHOT, "--version", ver, "--dry-run",
                        "--protocol", cut_path, "--out", dry,
                        "--versions-dir", os.path.join(tmp, "versions"),
                        "--readme", os.path.join(ROOT, "README.md"), "--load", ""],
                       capture_output=True, text=True, cwd=ROOT)
    out = (p.stdout or "") + (p.stderr or "")
    check("снимок отказывает при исчезнувшей проверке", p.returncode == 2, out[-300:])
    check("причина отказа названа по имени проверки", lost in out, lost)
    p = subprocess.run([sys.executable, SNAPSHOT, "--version", ver, "--dry-run",
                        "--protocol", cut_path, "--out", dry,
                        "--versions-dir", os.path.join(tmp, "versions"),
                        "--readme", os.path.join(ROOT, "README.md"), "--load", "",
                        "--allow-evidence-reduction", "проверка снята по решению комиссии"],
                       capture_output=True, text=True, cwd=ROOT)
    check("с явной причиной снимок создаётся",
          p.returncode == 0, ((p.stdout or "") + (p.stderr or ""))[-300:])

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
