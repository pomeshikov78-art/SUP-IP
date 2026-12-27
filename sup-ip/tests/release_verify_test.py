#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Проверка скачанного релиза: суммы, протокол приёмки и номер версии (AT-19).

Релиз прикладывает к себе доказательства, но заказчик получает папку с файлами — и должен
сам убедиться, что это тот самый выпуск и он принят. Набор проверяет
`tools/verify_release.py`: сверка всех активов по `SHA256SUMS.txt`, чтение вердикта
протокола приёмки, сходимость счётчиков сводки со снимком и номера версии в README.

1. Скачанный комплект сходится: код 0, все проверки ok, итог «принят».
2. Подмена файла, пропавший актив и лишний файл называются поимённо (код 1).
3. Красный протокол, сводка другого выпуска, разошедшиеся счётчики, README другой версии
   и нагрузка не OK — расхождения, а не «принят».
4. Без списка сумм и без папки проверять нечего — код 2, а не ложное «принято».
5. Правило в репозитории: конвейер прикладывает список сумм и сводку протокола.

TR: AT-19
"""
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(ROOT, "sup-ip")
TOOLS = os.path.join(ROOT, "tools")
TOOL = os.path.join(TOOLS, "verify_release.py")
SUMS = os.path.join(TOOLS, "release_checksums.py")

VER = "9.9.9"
ok = 0
fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        print("  FAIL " + name + ("  " + str(extra) if extra else ""))


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def protocol(suites=None, verdict_ok=True):
    suites = suites or {"a_test.py": {"passed": 7, "failed": 0, "returncode": 0},
                        "b_test.py": {"passed": 3, "failed": 0, "returncode": 0}}
    return {"started_at": "2026-12-02T10:00:00Z", "finished_at": "2026-12-02T10:05:00Z",
            "ok": verdict_ok, "suites": suites}


def summary_text(ver, suites, verdict="OK"):
    checks = sum(s.get("passed", 0) for s in suites.values())
    fails = sum(s.get("failed", 0) for s in suites.values())
    lines = ["# Протокол приёмки СУП-ИП %s" % ver, "",
             "- Сборка: `abc1234`",
             "- Прогон: 2026-12-02T10:00:00Z — 2026-12-02T10:05:00Z",
             "- Наборов: %d · проверок: %d · провалов: %d · вердикт: **%s**" % (len(suites), checks, fails, verdict),
             "- Снимок протокола: `acceptance-v%s.json`" % ver, "",
             "| Набор | Проверок | Провалов | Секунд |", "|---|---:|---:|---:|"]
    for name in sorted(suites):
        lines.append("| %s | %s | %s | 1.0 |" % (name, suites[name].get("passed", 0), suites[name].get("failed", 0)))
    return "\n".join(lines) + "\n"


def make_release(folder, ver=VER, suites=None, proto_ok=True, summary_ver=None,
                 summary_suites=None, readme_ver=None, load_verdict="OK"):
    """Комплект активов релиза с суммами — как его скачивает заказчик."""
    os.makedirs(folder, exist_ok=True)
    suites = suites or {"a_test.py": {"passed": 7, "failed": 0, "returncode": 0},
                        "b_test.py": {"passed": 3, "failed": 0, "returncode": 0}}
    write(os.path.join(folder, "acceptance-v%s.json" % ver), json.dumps(protocol(suites, proto_ok), ensure_ascii=False, indent=1))
    write(os.path.join(folder, "acceptance-v%s.md" % ver),
          summary_text(summary_ver or ver, summary_suites or suites,
                       "OK" if proto_ok else "FAIL"))
    write(os.path.join(folder, "README-v%s.md" % ver),
          "# СУП-ИП\n\n**Версия %s · клиент-серверная реализация**\n" % (readme_ver or ver))
    write(os.path.join(folder, "load-target-v%s.json" % ver),
          json.dumps({"verdict": load_verdict, "classes": {}}, ensure_ascii=False))
    write(os.path.join(folder, "SUP-IP.exe"), "MZ binary stub")
    names = ["acceptance-v%s.json" % ver, "acceptance-v%s.md" % ver,
             "README-v%s.md" % ver, "load-target-v%s.json" % ver, "SUP-IP.exe"]
    args = []
    for n in names:
        args += ["--asset", "%s=%s" % (n, os.path.join(folder, n))]
    r = subprocess.run([sys.executable, SUMS] + args + ["--out", os.path.join(folder, "SHA256SUMS.txt")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return folder


def run(folder, *args):
    p = subprocess.run([sys.executable, TOOL, "--dir", folder, "--version", VER] + list(args),
                       capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main():
    print("== Проверка скачанного релиза ==")
    check("инструмент проверки релиза существует", os.path.isfile(TOOL))
    acc = open(os.path.join(TOOLS, "run_acceptance.py"), encoding="utf-8").read()
    check("набор включён в приёмочный прогон", "release_verify_test.py" in acc)

    tmp = tempfile.mkdtemp(prefix="supip-verify-")

    # ---------- Принятый комплект ----------
    print("== Принятый комплект ==")
    good = make_release(os.path.join(tmp, "good"))
    rc, out = run(good)
    check("принятый комплект сходится", rc == 0 and "ИТОГ: принят" in out, out[-400:])
    check("проверено не меньше пятнадцати условий", out.count("\nok  ") + out.startswith("ok  ") >= 15,
          out.count("ok  "))
    check("счётчики сводки сверяются со снимком протокола",
          "ok   счётчики сводки совпадают со снимком протокола" in out, out[-500:])
    check("номер версии сверяется по README и сводке",
          "ok   README описывает этот выпуск" in out and "ok   сводка называет этот выпуск" in out)

    # ---------- Расхождения ----------
    print("== Расхождения называются поимённо ==")
    bad_dir = make_release(os.path.join(tmp, "tampered"))
    write(os.path.join(bad_dir, "SUP-IP.exe"), "MZ binary stub + вредоносная правка")
    rc, out = run(bad_dir)
    check("подмена файла не проходит как принятый релиз",
          rc == 1 and "FAIL суммы файлов сходятся" in out and "SUP-IP.exe" in out, out[-400:])

    miss = make_release(os.path.join(tmp, "missing"))
    os.remove(os.path.join(miss, "SUP-IP.exe"))
    rc, out = run(miss)
    check("пропавший актив назван", rc == 1 and "все активы списка скачаны" in out and "SUP-IP.exe" in out, out[-400:])

    extra = make_release(os.path.join(tmp, "extra"))
    write(os.path.join(extra, "leftover.tmp"), "чужой файл")
    rc, out = run(extra)
    check("лишний файл в папке назван", rc == 1 and "лишних файлов нет" in out and "leftover.tmp" in out, out[-400:])

    # ---------- Доказательства не сходятся ----------
    print("== Доказательства не сходятся ==")
    red = make_release(os.path.join(tmp, "red"),
                       suites={"a_test.py": {"passed": 5, "failed": 2, "returncode": 1}},
                       proto_ok=False)
    rc, out = run(red)
    check("красный протокол не выдаётся за принятый",
          rc == 1 and "FAIL протокол приёмки зелёный" in out, out[-400:])

    other = make_release(os.path.join(tmp, "otherver"),
                         summary_ver="8.8.8", summary_suites={"a_test.py": {"passed": 1, "failed": 0}})
    rc, out = run(other)
    check("сводка другого выпуска не принимается", rc == 1 and "сводка называет этот выпуск" in out, out[-400:])
    check("счётчики сводки другого выпуска ловятся", rc == 1 and "счётчики сводки совпадают" in out, out[-400:])

    old_readme = make_release(os.path.join(tmp, "readme"), readme_ver="8.8.8")
    rc, out = run(old_readme)
    check("README другой версии не принимается", rc == 1 and "README описывает этот выпуск" in out, out[-400:])

    bad_load = make_release(os.path.join(tmp, "load"), load_verdict="FAIL")
    rc, out = run(bad_load)
    check("нагрузка не OK не принимается", rc == 1 and "снимок нагрузки с вердиктом OK" in out, out[-400:])

    # ---------- Нечего проверять ----------
    print("== Нечего проверять ==")
    empty = os.path.join(tmp, "empty")
    os.makedirs(empty)
    rc, out = run(empty)
    check("без списка сумм — код 2, а не «принято»", rc == 2 and "список сумм не найден" in out, out[-300:])
    rc, out = run(os.path.join(tmp, "нет-такой-папки"))
    check("без папки — код 2", rc == 2 and "папка не найдена" in out, out[-300:])
    broken = make_release(os.path.join(tmp, "brokensums"))
    write(os.path.join(broken, "SHA256SUMS.txt"), "не сумма  файл\n")
    rc, out = run(broken)
    check("испорченный список сумм не принимается", rc == 1 and "список сумм разобран" in out, out[-300:])

    # ---------- Правило в репозитории ----------
    print("== Правило в репозитории ==")
    wf = open(os.path.join(ROOT, ".github", "workflows", "build.yml"), encoding="utf-8").read()
    rel = wf[wf.index("- name: Публикация Release"):]
    nxt = rel.find("\n      - name:", 1)
    if nxt > 0:
        rel = rel[:nxt]
    check("конвейер прикладывает список сумм и снимок протокола",
          "SHA256SUMS.txt" in rel and "acceptance-v$v" in rel)
    check("тело релиза — сводка протокола выпуска",
          'notes="docs/protocols/acceptance-v$v.md"' in rel, rel[-300:])
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    check("проверка скачанного релиза описана в README", "verify_release.py" in readme)
    self_txt = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("набор помечен как свидетельство AT-19", re.search(r"^TR: AT-19$", self_txt, re.M) is not None)

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
