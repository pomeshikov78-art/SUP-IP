# -*- coding: utf-8 -*-
"""Отчёты о готовности и соответствии ТТ-2, установщик в тихом режиме (v1.40.0).

Проверяется:
  * генератор отчётов берёт числа из реестра и протокола, а не из литералов;
  * отчёты содержат обязательные разделы и все модули M00–M17, SYS, VIS;
  * реестр ограничений един для отчётов и эксплуатационных документов;
  * критерии приёмки AT-* засчитываются только наборами, зелёными в протоколе;
  * установщик поддерживает тихий режим с параметрами, /REPAIR и защиту от понижения версии;
  * конвейер исполняет приёмку установщика.

Запуск: python3 tests/readiness_report_test.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
DOCS = os.path.join(ROOT, "docs")
GEN = os.path.join(ROOT, "tools", "make_readiness_report.py")
PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok  " + name)
    else:
        FAIL += 1
        print("FAIL  " + name + "  " + str(extra)[:400])


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def version():
    m = re.search(r'^VERSION = "([0-9.]+)"', read(os.path.join(APP, "server.py")), re.M)
    return m.group(1) if m else ""


def main():
    ver = version()
    tr = json.loads(read(os.path.join(ROOT, "tools", "traceability.json")))
    proto = json.loads(read(os.path.join(DOCS, "protocols", "acceptance-latest.json")))
    lim = json.loads(read(os.path.join(ROOT, "tools", "limitations.json")))
    reqs = tr["requirements"]

    print("== Реестр ограничений: один источник ==")
    check("tools/limitations.json существует", os.path.isfile(os.path.join(ROOT, "tools", "limitations.json")))
    check("у каждого ограничения есть ID, влияние, состояние и план",
          all(all(k in x for k in ("id", "title", "impact", "status", "plan")) for x in lim),
          [x.get("id") for x in lim if not all(k in x for k in ("id", "title", "impact", "status", "plan"))])
    check("ID ограничений уникальны", len({x["id"] for x in lim}) == len(lim))
    check("состояния ограничений из допустимого набора",
          {x["status"] for x in lim} <= {"открыто", "частично закрыто", "закрыто"},
          {x["status"] for x in lim})
    md = read(os.path.join(ROOT, "tools", "make_docs.py"))
    check("make_docs.py читает limitations.json, а не хранит список отдельно",
          "limitations.json" in md and '"L-05", "Откат БД' not in md)

    print("== Генератор отчётов ==")
    check("генератор существует", os.path.isfile(GEN))
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run([sys.executable, GEN, "--out", td], capture_output=True, text=True, timeout=300)
        check("генератор отрабатывает без ошибок", r.returncode == 0, (r.stderr or r.stdout)[-400:])
        names = ("ОТЧЁТ-О-ГОТОВНОСТИ.md", "СООТВЕТСТВИЕ-ТТ-2.md", "РЕЕСТР-ОГРАНИЧЕНИЙ.md")
        check("созданы три документа", all(os.path.isfile(os.path.join(td, n)) for n in names),
              [n for n in names if not os.path.isfile(os.path.join(td, n))])
        ready = read(os.path.join(td, "ОТЧЁТ-О-ГОТОВНОСТИ.md"))
        comp = read(os.path.join(td, "СООТВЕТСТВИЕ-ТТ-2.md"))
        lims = read(os.path.join(td, "РЕЕСТР-ОГРАНИЧЕНИЙ.md"))

        check("в отчёте о готовности — версия сборки", ver in ready, ver)
        conf = sum(1 for x in reqs if x["status"] == "Подтверждено")
        check("число подтверждённых требований взято из реестра",
              ("%d из %d" % (conf, len(reqs))) in ready, conf)
        suites = proto.get("suites") or {}
        checks_total = sum(s.get("passed", 0) + s.get("failed", 0) for s in suites.values())
        check("число наборов и проверок взято из протокола",
              ("| Наборов в протоколе | %d |" % len(suites)) in ready
              and ("| Проверок выполнено | %d |" % checks_total) in ready, (len(suites), checks_total))
        check("раздел нагрузки перечисляет классы §9.1",
              all(k in ready for k in ("Сохранение карточки", "Поиск", "Диаграмма Ганта")))
        check("перечислены все ограничения реестра",
              sum(1 for x in lim if ("| %s |" % x["id"]) in ready) == len(lim))
        check("есть чек-лист приёмки в эксплуатацию", "Что нужно для приёмки в эксплуатацию" in ready)

        check("в отчёте о соответствии есть методика учёта", "Методика учёта" in comp)
        check("модули M00–M17, SYS и VIS перечислены",
              all(("| %s |" % m) in comp for m in ["M%02d" % i for i in range(18)] + ["SYS", "VIS"]))
        check("есть разрез по разделам ТТ-2", "Соответствие по разделам ТТ-2" in comp)
        check("есть заключение", "## 7. Заключение" in comp)
        check("реестр ограничений содержит все ID", all(x["id"] in lims for x in lim))

    print("== Критерии приёмки AT-* ==")
    trb = read(os.path.join(ROOT, "tools", "trace_build.py"))
    check("метка AT засчитывается только зелёным набором",
          'tok.startswith("AT-") and fn not in runs' in trb)
    check("набор traceability_test.py входит в протокол приёмки",
          "traceability_test.py" in read(os.path.join(ROOT, "tools", "run_acceptance.py")))
    green = {n for n, s in suites.items() if s.get("returncode") == 0}
    confirmed = [a for a in tr["acceptance"] if a.get("status") == "Подтверждено"]
    check("подтверждённые AT-критерии подкреплены зелёными наборами",
          all(set(a.get("evidence") or []) & green for a in confirmed),
          [a["id"] for a in confirmed if not (set(a.get("evidence") or []) & green)])
    check("AT-критерии подтверждаются наборами, а не метками (не менее 6 из 20)",
          len(confirmed) >= 6, len(confirmed))

    print("== Установщик: тихий режим ==")
    nsi = read(os.path.join(APP, "installer", "setup.nsi"))
    for key in ("/PGMODE=", "/PGFILE=", "/PGHOST=", "/PGPORT=", "/PGSUPERPASS=", "/PORT=",
                "/ADMINPASS=", "/HTTPS=", "/REPAIR", "/ALLOWDOWNGRADE"):
        check("ключ %s разбирается" % key, key in nsi)
    check("в тихом режиме причина отказа пишется в журнал и код возврата",
          "!macro FAILMSG MSG CODE" in nsi and "SetErrorLevel ${CODE}" in nsi)
    check("диалоги в тихом режиме не показываются",
          "${IfNot} ${Silent}" in nsi and "SetErrorLevel" in nsi)
    check("есть режим восстановления без изменения данных",
          '${If} $Repair == "1"' in nsi and "БД, схема и служба не пересоздаются" in nsi)
    check("понижение версии блокируется сравнением версий",
          "${VersionCompare}" in nsi and '$AllowDown != "1"' in nsi)
    check("контроль целостности офлайн-пакета PostgreSQL",
          "$5 < 209715200" in nsi and "Офлайн-пакет PostgreSQL в установщике повреждён" in nsi)
    # FIX: BUG-017 — пароль суперпользователя PostgreSQL не должен попадать в журнал
    # установки: команда исполняется, а в журнал пишется обезличенный вариант.
    check("команда установки СУБД в журнал пишется с маской (BUG-017)",
          '!macro RUNMASK MSG CMD LOGCMD' in nsi
          and 'insertmacro RUNMASK "Установка PostgreSQL' in nsi
          and '--superpassword "***"' in nsi
          and 'insertmacro RUN "Установка PostgreSQL' not in nsi)
    check("тихое удаление сохраняет данные",
          '${If} ${Silent}' in nsi and "Тихое удаление: данные сохраняются" in nsi)
    check("журнал удаления сохраняется рядом с данными", "uninstaller.log" in nsi)
    check("в шапке сценария описан тихий режим", "/S /PGMODE=exist" in nsi)

    ps1 = os.path.join(APP, "tests", "installer_silent_acceptance.ps1")
    check("сценарий приёмки установщика существует", os.path.isfile(ps1))
    if os.path.isfile(ps1):
        t = read(ps1)
        check("сценарий проверяет установку, /REPAIR, отказ параметров и удаление",
              all(k in t for k in ("/REPAIR", "(код 4)", "uninstall.exe", "ИТОГ: ok ")))
    wf = read(os.path.join(ROOT, ".github", "workflows", "build.yml"))
    check("конвейер исполняет приёмку установщика",
          "installer_silent_acceptance.ps1" in wf and "SUP-IP-windows-x64" in wf)
    check("полный установщик собирается в каждом прогоне (L-11)",
          "Кэш офлайн-пакета PostgreSQL" in wf and "SUP-IP-full-installer" in wf
          and "if: startsWith(github.ref, 'refs/tags/v') || (github.event_name == 'workflow_dispatch' && inputs.bundle_postgres)\n        run: |\n          curl" not in wf)
    check("офлайн-ветка проверяется на чистом Windows-раннере",
          "windows-full-installer" in wf and "-PgMode auto" in wf)
    check("копия конвейера в tools/github совпадает",
          read(os.path.join(ROOT, ".github", "workflows", "build.yml")) ==
          read(os.path.join(ROOT, "tools", "github", "build.yml")))

    print("== Документация поставки ==")
    readme = read(os.path.join(ROOT, "README.md"))
    check("README описывает ключи тихого режима", "## 3б. Автоматизированная установка" in readme
          and "/ALLOWDOWNGRADE" in readme)
    check("README ссылается на отчёты о готовности и соответствии",
          "ОТЧЁТ-О-ГОТОВНОСТИ.md" in readme and "СООТВЕТСТВИЕ-ТТ-2.md" in readme)
    check("отчёты лежат в docs", all(os.path.isfile(os.path.join(DOCS, n)) for n in
                                     ("ОТЧЁТ-О-ГОТОВНОСТИ.md", "СООТВЕТСТВИЕ-ТТ-2.md",
                                      "РЕЕСТР-ОГРАНИЧЕНИЙ.md")))
    check("CHANGELOG содержит запись текущего выпуска",
          ("## v%s" % ver) in read(os.path.join(ROOT, "CHANGELOG.md")), ver)

    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
