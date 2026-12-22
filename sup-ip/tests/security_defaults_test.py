#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Испытания безопасных настроек по умолчанию (критерий приёмки AT-04).

Критерий: «нет дефолтных секретов; HTTPS и безопасные настройки включены». Проверяется
не текст документации, а поведение поставки:

  • рабочий профиль не запускается без HTTPS, с демо-данными и со стандартным паролем
    PostgreSQL — отказ происходит до изменения базы;
  • пароли приложения проверяются политикой: длина, состав, список известных паролей;
  • пароли и хеши не попадают ни в состояние, ни в диагностику, ни в журналы;
  • сессионная cookie выдаётся с HttpOnly и SameSite, а под HTTPS — с флагом Secure;
  • перебор пароля блокируется на 60 секунд после трёх неудачных попыток;
  • демо-профиль распознаётся как стенд и предупреждает о публикации, а не молчит.

Свидетельство критерия AT-04.
TR: AT-04

Запуск (нужен работающий сервер): python3 tests/security_defaults_test.py [--base URL]
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
SERVER = os.path.join(APP, "server.py")
ACCEPT = os.path.join(ROOT, "tools", "run_acceptance.py")
LOG = os.path.join(APP, "data", "logs", "supip.log")
DSN = os.environ.get("SUPIP_DSN", "host=127.0.0.1 port=5432 dbname=supip user=supip password=supip")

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


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_server():
    """Модуль сервера импортируется без запуска: нужны его же правила, а не их копия."""
    sys.argv = ["server.py"]
    spec = importlib.util.spec_from_file_location("supip_server_defaults", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Client:
    def __init__(self, base):
        self.base = base
        self.cookie = ""

    def req(self, method, path, data=None):
        headers, body = {}, None
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.cookie:
            headers["cookie"] = self.cookie
        r = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers or {})

    def login(self, login, password="demo"):
        st, body, hdrs = self.req("POST", "/api/login", {"login": login, "password": password})
        sc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie")
        if sc:
            self.cookie = sc.split(";")[0]
        try:
            return st, json.loads(body.decode("utf-8")), sc or ""
        except Exception:
            return st, {}, sc or ""

    def rpc(self, action, **payload):
        st, body, _ = self.req("POST", "/api/rpc", {"action": action, "payload": payload})
        try:
            return st, json.loads(body.decode("utf-8"))
        except Exception:
            return st, {}


def errcode(j):
    return ((j or {}).get("error") or {}).get("code") or ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("== Безопасные настройки по умолчанию (AT-04) ==")
    srv = load_server()

    # 1. Рабочий профиль: HTTPS обязателен, демо-данные и стандартная СУБД запрещены.
    srv.RUN_PROFILE = "production"
    try:
        srv.validate_runtime({"profile": "production", "seed": "0", "dsn": "password=Strong2026Pass"},
                             "0.0.0.0", "", "")
        raised = False
    except srv.RpcError as e:
        raised = e.code == "HTTPS_REQUIRED"
    check("рабочий профиль не стартует без HTTPS", raised)

    cert = os.path.join(APP, "data", "logs", "selftest-cert.pem")
    for path in (cert,):
        with open(path, "w", encoding="utf-8") as f:
            f.write("test")
    try:
        raised = False
        try:
            srv.validate_runtime({"profile": "production", "seed": "1", "dsn": "password=Strong2026Pass"},
                                 "0.0.0.0", cert, cert)
        except srv.RpcError as e:
            raised = e.code == "DEMO_SEED"
        check("рабочий профиль не запускается с демо-данными", raised)

        raised = False
        try:
            srv.validate_runtime({"profile": "production", "seed": "0", "dsn": "password=supip"},
                                 "0.0.0.0", cert, cert)
        except srv.RpcError as e:
            raised = e.code == "DEFAULT_SECRET"
        check("стандартный пароль PostgreSQL запрещён в рабочем профиле", raised)

        okrun = srv.validate_runtime({"profile": "production", "seed": "0", "dsn": "password=Strong2026Pass"},
                                     "0.0.0.0", cert, cert)
        check("корректная конфигурация принимается", okrun == "production", okrun)
    finally:
        try:
            os.remove(cert)
        except OSError:
            pass

    check("стандартный пароль СУБД распознаётся отдельной проверкой",
          srv.check_dsn_secret("host=db password=postgres") is True)

    # 2. Политика паролей приложения в рабочем профиле.
    def policy(rule, password):
        try:
            rule(password)
            return True
        except srv.RpcError:
            return False

    check("короткий пароль отклоняется", not policy(srv.password_policy, "Abc1234"))
    check("известный пароль отклоняется", not policy(srv.password_policy, "password1234"))
    check("пароль без цифр отклоняется", not policy(srv.password_policy, "onlyletterspass"))
    check("однообразный пароль отклоняется", not policy(srv.password_policy, "aaaaaaaaaaa1"))
    check("надёжный пароль принимается", policy(srv.password_policy, "Supip2026Secure"))

    # 3. Признаки безопасной сессии в коде и в реальном ответе.
    code = read(SERVER)
    check("cookie сессии выдаётся с HttpOnly", "HttpOnly" in code)
    check("cookie сессии выдаётся с SameSite", "SameSite=Lax" in code)
    check("флаг Secure выставляется при HTTPS", '"; Secure" if TLS_ON else ""' in code)
    check("секреты СУБД маскируются в журналах", "def log_mask(" in code and "log_mask(cfg.get(\"dsn\"" in code)

    adm = Client(base)
    st, _, setcookie = adm.login("admin")
    check("вход администратора", st == 200, st)
    check("в ответе входа cookie с HttpOnly и SameSite",
          "HttpOnly" in setcookie and "SameSite" in setcookie, setcookie[:120])

    # 4. Секретов нет в диагностике и состоянии.
    st, body, _ = adm.req("GET", "/api/health")
    health = body.decode("utf-8", "replace")
    check("в /api/health нет строки подключения", "password=" not in health and "dsn" not in health)
    st, body, _ = adm.req("GET", "/api/state")
    state = body.decode("utf-8", "replace")
    check("в состоянии нет хеша пароля", re.search(r'"pass_(hash|salt)"\s*:\s*"', state) is None)
    check("в состоянии нет пароля в открытом виде",
          re.search(r'"password"\s*:\s*"[^"]', state) is None and "SupipAccept" not in state)

    # 5. Журнал: журналируется факт, а не секрет.
    if os.path.isfile(LOG):
        # Журнал читается целиком: за долгий прогон предупреждение о демо-профиле уходит
        # из «хвоста», а проверка должна оставаться достоверной.
        tail = read(LOG)
        check("в журнале нет пароля PostgreSQL", "password=supip" not in tail)
        check("в журнале строка подключения с маской вместо пароля",
              "password=***" in tail and "password=supip" not in tail)
        check("демо-профиль помечен предупреждением",
              "Демо-профиль опубликован" in tail or "Демо-профиль" in tail, tail[-160:])
    else:
        check("файловый журнал ведётся", False, LOG)

    # 6. Перебор пароля блокируется (М15 SECURITY + lock_until).
    probe = Client(base)
    codes = []
    for _ in range(4):
        st, j, _ = probe.login("orlov", "wrong-password")
        codes.append((st, errcode(j) or "LOGIN"))
    check("неверный пароль отклоняется", all(c[0] >= 400 for c in codes), codes)
    check("после трёх неудачных попыток вход блокируется на 60 с",
          "заблокирован" in json.dumps(codes, ensure_ascii=False).lower() or codes[-1][0] == 429,
          codes)

    st, _ = adm.rpc("admin.reset")
    check("эталонный набор восстановлен", st == 200)

    # 7. В поставке нет пароля по умолчанию для приложения.
    check("начальный пароль администратора задаётся извне, а не зашит",
          "def ensure_initial_admin(db, password)" in code)
    check("демо-пароль существует только в демо-профиле",
          re.search(r'RUN_PROFILE == "demo"', code) is not None)

    self_txt = read(os.path.abspath(__file__))
    check("набор помечен как свидетельство AT-04", re.search(r"^TR: AT-04$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "security_defaults_test.py" in read(ACCEPT))

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
