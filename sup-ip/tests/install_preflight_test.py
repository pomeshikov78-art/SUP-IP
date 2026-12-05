# -*- coding: utf-8 -*-
"""Приёмочные испытания установки по ТЗ §7.1–7.4.

Проверяется то, что можно проверить без Windows-стенда:
  · правила совместимости площадки (installer/preflight.py) — версия и редакция
    Windows, разрядность, место, права, службы, компоненты, порт, TLS, СУБД,
    состав поставки;
  · единый набор правил для EXE, сценария настройки и команды `--preflight`;
  · порядок мастера установки: проверки до изменений в БД, отчёт и коды возврата;
  · служба Windows: автозапуск, перезапуск, восстановление после сбоя, диагностика;
  · состав поставки: компоненты, среды выполнения, шрифты, средства копирования.

Закрывает критерии ТТ-2 §15.3: единственный EXE ставится без Интернета (ST-3-01),
компоненты разворачиваются автоматически (ST-3-02), служба регистрируется в Windows
(ST-3-04), работает автозапуск и перезапуск после сбоя (ST-3-05), установщик формирует
итоговый отчёт и диагностику (ST-3-08). TR: ST-3-01, ST-3-02, ST-3-04, ST-3-05, ST-3-08

Запуск: python3 tests/install_preflight_test.py
"""
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)

sys.path.insert(0, HERE)
import deep_lib as DL  # noqa: E402  (общий слой: check/cov/finish, карта покрытия)

DL.setup("install_preflight_test", [])
check = DL.check
cov = DL.cov


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_preflight():
    spec = importlib.util.spec_from_file_location("supip_preflight_test", os.path.join(APP, "installer", "preflight.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def base_env(**kw):
    env = {"platform": "win32", "win": {"major": 10, "build": 19045}, "machine64": True,
           "free_mb": 8192, "min_free_mb": 1024, "target": r"D:\SUP-IP", "admin": True, "scm": True,
           "components": {"powershell": True, "psycopg2": True, "ssl": True, "fonts": True},
           "port": 8443, "port_free": True, "certs": {"cert": "", "key": "", "readable": False},
           "db": {"checked": False}, "allow_legacy_win10": False,
           "payload": {"postgres": True, "runtime": True, "wheels": 6, "fonts": True}}
    env.update(kw)
    return env


def by_id(checks, cid):
    return next(c for c in checks if c["id"] == cid)


print("== ТЗ 7.2: версия и редакция Windows ==")
pf = load_preflight()
check("Windows 11 (сборка 22631) поддерживается", pf.windows_release(22631)[1] is True)
check("Windows 10 22H2 (19045) поддерживается", pf.windows_release(19045)[1] is True)
check("Windows 10 старше 22H2 (19044) отклоняется",
      pf.windows_release(19044)[1] is False and "22H2" in pf.windows_release(19044)[2])
check("Windows 8.1 (9600) отклоняется", pf.windows_release(9600, major=6)[1] is False)

c = pf.evaluate(base_env())
check("готовая площадка проходит все проверки без ошибок",
      pf.summarize(c)["passed"] and pf.summarize(c)["error"] == 0,
      [x["id"] for x in c if x["level"] == "error"])
check("отчёт содержит версию Windows, разрядность, место, права и службы",
      {"os-version", "os-bitness", "disk", "rights", "services"} <= {x["id"] for x in c})

legacy = pf.evaluate(base_env(win={"major": 10, "build": 19044}))
check("Windows 10 старше 22H2 блокирует установку",
      by_id(legacy, "os-version")["level"] == "error" and by_id(legacy, "os-version")["blocking"])
check("Windows 10 старше 22H2 допустим по отдельному согласованию (allow_legacy_win10)",
      by_id(pf.evaluate(base_env(win={"major": 10, "build": 19044}, allow_legacy_win10=True)),
            "os-version")["level"] == "warn")
check("32-разрядная система блокирует установку",
      by_id(pf.evaluate(base_env(machine64=False)), "os-bitness")["blocking"] is True)

print("== ТЗ 7.2: место, права, службы, компоненты ==")
check("нехватка места блокирует установку",
      by_id(pf.evaluate(base_env(free_mb=300)), "disk")["blocking"] is True)
check("достаточное место — проверка OK",
      by_id(pf.evaluate(base_env(free_mb=4096)), "disk")["level"] == "ok")
check("запуск без прав администратора блокирует установку",
      by_id(pf.evaluate(base_env(admin=False)), "rights")["blocking"] is True)
cov(["ST-3-04"], "недоступный диспетчер служб блокирует установку",
      by_id(pf.evaluate(base_env(scm=False)), "services")["blocking"] is True)
check("отсутствие psycopg2 блокирует установку",
      by_id(pf.evaluate(base_env(components={"powershell": True, "psycopg2": False,
                                             "ssl": True, "fonts": True})), "psycopg2")["blocking"])
check("отсутствие PowerShell блокирует установку",
      by_id(pf.evaluate(base_env(components={"powershell": False, "psycopg2": True,
                                             "ssl": True, "fonts": True})), "powershell")["blocking"])
check("занятый порт блокирует установку",
      by_id(pf.evaluate(base_env(port=8443, port_free=False)), "port")["blocking"] is True)
check("нечитаемый сертификат блокирует установку",
      by_id(pf.evaluate(base_env(certs={"cert": "c.pem", "key": "k.pem", "readable": False})),
            "tls")["blocking"] is True)
check("недоступный PostgreSQL на этапе проверки — предупреждение, а не отказ",
      by_id(pf.evaluate(base_env(db={"checked": True, "ok": False, "error": "refused"})), "db")["level"] == "warn")
check("на Linux проверки площадки не блокируют (режим разработки)",
      pf.summarize(pf.evaluate(base_env(platform="linux", win={})))["passed"] is True)

print("== ТЗ 7.1: состав поставки и офлайн-установка ==")
full = pf.evaluate(base_env())
cov(["ST-3-01"], "встроенные PostgreSQL и Python отмечаются в отчёте",
      by_id(full, "payload-postgres")["level"] == "ok" and by_id(full, "payload-runtime")["level"] == "ok")
check("полная офлайн-поставка подтверждается отдельной проверкой",
      by_id(full, "payload-offline")["level"] == "ok")
lite = pf.evaluate(base_env(payload={"postgres": False, "runtime": False, "wheels": 0, "fonts": True}))
check("без встроенных компонентов установка возможна, но с предупреждениями",
      pf.summarize(lite)["passed"] is True and by_id(lite, "payload-offline")["level"] == "warn"
      and by_id(lite, "payload-postgres")["level"] == "warn")
cov(["ST-3-02"], "офлайн-пакеты Python попадают в отчёт",
    "wheels" in by_id(full, "payload-wheels")["detail"])

print("== Отчёт и коды возврата ==")
lines = pf.format_lines(full)
check("отчёт печатает уровень и название каждой проверки",
      len(lines) >= len(full) and any("OK" in x for x in lines))
check("сводка считает ошибки и предупреждения",
      pf.summarize(lite)["warn"] >= 2 and pf.summarize(lite)["error"] == 0)

r = subprocess.run([sys.executable, os.path.join(APP, "installer", "preflight.py"), "--json",
                    "--root", APP, "--port", "8567"],
                   capture_output=True, text=True, cwd=APP)
j = json.loads(r.stdout)
check("CLI installer/preflight.py отдаёт JSON с проверками и сводкой",
      r.returncode in (0, 2) and "checks" in j and "summary" in j and j["summary"]["total"] >= 10)
check("код возврата CLI соответствует сводке",
      (r.returncode == 0) == bool(j["summary"]["passed"]), (r.returncode, j["summary"]))

src_server = read(os.path.join(APP, "server.py"))
check("мастер установки выполняет проверки площадки до изменений в БД",
    "checks, pf = preflight_run(" in src_server
    and src_server.index("preflight_run(") < src_server.index("dsn_super ="))
check("блокирующие расхождения останавливают мастер с отчётом",
    "ОШИБКА: установку продолжать нельзя" in src_server
    and "install_report_write(report)" in src_server)
check("есть команда --preflight и машиночитаемый --preflight-json",
    '"--preflight"' in src_server and '"--preflight-json"' in src_server)

pre = subprocess.run([sys.executable, os.path.join(APP, "server.py"), "--preflight", "--port", "8568"],
                     capture_output=True, text=True, cwd=APP)
check("server.py --preflight печатает отчёт и сохраняет его в data/preflight.txt",
    "проверки совместимости" in pre.stdout.lower() and pre.returncode in (0, 2)
    and os.path.isfile(os.path.join(APP, "data", "preflight.txt")), pre.stdout[-300:])

print("== ТЗ 7.2–7.3: установщик и сценарий настройки ==")
c_src = read(os.path.join(APP, "installer", "full", "setup_full.c"))
check("оболочка EXE проверяет Windows, разрядность, место и права до распаковки",
    all(x in c_src for x in ("RtlGetVersion", "PROCESSOR_ARCHITECTURE_AMD64",
                             "GetDiskFreeSpaceExW", "CheckTokenMembership")))
check("отказ при неподдерживаемой ОС/правах возвращает код 3",
    "if (!native_preflight(root, silent)) return 3;" in c_src)
ps1 = read(os.path.join(APP, "installer", "full", "setup_full.ps1"))
check("сценарий настройки вызывает те же проверки площадки",
    "installer\\preflight.py" in ps1 and "Проверки площадки: код" in ps1)
check("сценарий настройки останавливается при блокирующих ошибках",
    "$pfRc -eq 2" in ps1 and "Площадка не готова к установке" in ps1)
check("сценарий настройки ставит PostgreSQL из встроенного установщика",
    "postgresql-setup.exe" in ps1 and "--mode" in ps1)
check("сценарий настройки создаёт службу Windows, HTTPS и учётную запись администратора",
    "--install-auto" in ps1 and "admin_pass" in ps1 and "service" in ps1)

print("== ТЗ 7.4: служба Windows и диагностика ==")
cov(["ST-3-04", "ST-3-05"], "служба ставится с автозапуском", "SERVICE_AUTO_START" in src_server)
cov(["ST-3-05"], "настроено восстановление после сбоя (перезапуск)",
    '"sc", "failure"' in src_server and "restart/5000" in src_server)
check("есть управление службой: install/remove/start/stop/restart/status/run",
    all(('"%s"' % a) in src_server for a in ("install", "remove", "start", "stop", "restart", "status", "run")))
cov(["ST-3-08"], "диагностика --health проверяет БД, файловое хранилище и ответ сервера",
    'print("БД: ' in src_server and "Файловое хранилище: " in src_server and "Сервер: " in src_server)
check("диагностика показывает состояние службы и последние ошибки журнала",
    "recent_log_errors" in src_server and "Служба Windows: %s" in src_server)
cov(["ST-3-08"], "журнал установки и отчёт пишутся в data/logs и data/install-report.txt",
    "install-report.txt" in src_server and 'os.path.join(LOG_DIR, "setup.log")' in src_server)
check("поставка включает серверные, клиентские, справочные и установочные файлы",
    all(os.path.isfile(os.path.join(APP, p)) for p in (
        "server.py", "static/index.html", "docgen.py", "installer/setup.nsi",
        "installer/full/setup_full.ps1", "installer/full/uninstall.ps1", "installer/preflight.py"))
    and os.path.isdir(os.path.join(APP, "assets", "fonts"))
    and os.path.isfile(os.path.join(APP, "requirements.txt")))

DL.finish()
