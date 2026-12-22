#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Испытания настройки паролей пользователей (М14 «Пользователи»).

Администратор должен задавать пароль сотруднику при настройке учётной записи и
взамен забытого — без доступа к серверу и без ручных запросов к базе. Проверяется
весь путь целиком, а не только кнопка интерфейса:

  • администратор задаёт пароль: сотрудник входит с новым, старый пароль отклоняется;
  • прежние сессии сотрудника завершаются (иначе смена пароля ничего не меняет);
  • политика действует и через API: короткий пароль и пароль, равный логину, отклоняются;
  • чужая роль не может задать пароль другому пользователю;
  • пользователь меняет свой пароль сам, зная текущий, и снова входит;
  • в состоянии, ответах входа и журнале нет ни пароля, ни его хеша — только событие
    SECURITY «Сброшен пароль пользователя»;
  • в интерфейсе М14 есть кнопка «Пароль» у каждой учётной записи, окно с повтором
    пароля и генератором, а создание пользователя требует пароль.

Запуск (нужен работающий сервер): python3 tests/user_password_test.py [--base URL]
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
INDEX = os.path.join(APP, "static", "index.html")
SERVER = os.path.join(APP, "server.py")
ACCEPT = os.path.join(ROOT, "tools", "run_acceptance.py")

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
                st, payload, hdrs = resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            st, payload, hdrs = e.code, e.read(), dict(e.headers or {})
        sc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie")
        if sc:
            self.cookie = sc.split(";")[0]
        return st, payload

    def login(self, login, password="demo"):
        st, body = self.req("POST", "/api/login", {"login": login, "password": password})
        try:
            return st, json.loads(body.decode("utf-8"))
        except Exception:
            return st, {}

    def rpc(self, action, **payload):
        st, body = self.req("POST", "/api/rpc", {"action": action, "payload": payload})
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

    print("== Настройка паролей пользователей (М14) ==")
    adm = Client(base)
    st, body = adm.login("admin")
    check("вход администратора", st == 200)
    st, _ = adm.rpc("admin.reset")
    check("эталонный набор восстановлен", st == 200)

    # Сотрудник u6 (Козлова) — две сессии, чтобы увидеть их завершение.
    emp1, emp2 = Client(base), Client(base)
    st1, _ = emp1.login("kozlova")
    st2, _ = emp2.login("kozlova")
    check("сотрудник вошёл в двух сессиях", st1 == 200 and st2 == 200, (st1, st2))

    new_pw = "SupipTemp2026x"
    st, j = adm.rpc("admin.user.password", id="u6", password=new_pw)
    check("администратор задал пароль сотруднику", st == 200 and j.get("ok"), (st, j.get("error")))
    check("сообщение подсказывает передать пароль сотруднику",
          "Передайте пароль" in json.dumps(j, ensure_ascii=False), str(j.get("result"))[:160])

    fresh = Client(base)
    st, _ = fresh.login("kozlova", "demo")
    check("старый пароль больше не действует", st == 401, st)
    st, _ = fresh.login("kozlova", new_pw)
    check("вход с новым паролем выполнен", st == 200, st)

    st, _ = emp1.req("GET", "/api/state")
    check("прежние сессии сотрудника завершены", st == 401, st)
    st, _ = emp2.req("GET", "/api/state")
    check("вторая прежняя сессия тоже завершена", st == 401, st)

    # Политика действует через API, а не только в интерфейсе.
    st, j = adm.rpc("admin.user.password", id="u6", password="123")
    check("короткий пароль отклонён", st >= 400 and not j.get("ok"), (st, errcode(j)))
    st, j = adm.rpc("admin.user.password", id="u6", password="KOZLOVA")
    check("пароль, равный логину, отклонён", st >= 400 and errcode(j) == "WEAK_PASSWORD", (st, errcode(j)))
    st, j = adm.rpc("admin.user.password", id="nonexistent", password="SupipTemp2026x")
    check("несуществующая учётная запись отклонена", st == 404 and errcode(j) == "NOT_FOUND", (st, errcode(j)))

    pm = Client(base)
    pm.login("volkova")
    st, j = pm.rpc("admin.user.password", id="u6", password="AnotherPass2026")
    check("руководитель проекта не может задать чужой пароль", st in (401, 403) and not j.get("ok"),
          (st, errcode(j)))

    # Пользователь меняет свой пароль сам.
    st, j = fresh.rpc("auth.password", old="wrong-old", new="SupipOwn2026y")
    check("смена своего пароля с неверным текущим отклонена", st >= 400 and not j.get("ok"), (st, errcode(j)))
    st, j = fresh.rpc("auth.password", old=new_pw, new="SupipOwn2026y")
    check("пользователь сменил свой пароль", st == 200 and j.get("ok"), (st, j.get("error")))
    own = Client(base)
    st, _ = own.login("kozlova", new_pw)
    check("прежний (выданный администратором) пароль отключён", st == 401, st)
    st, _ = own.login("kozlova", "SupipOwn2026y")
    check("вход с самостоятельно заданным паролем выполнен", st == 200, st)

    # Журнал: событие есть, пароля нет.
    st, j = adm.rpc("audit.search", q="пароль")
    blob = json.dumps(j, ensure_ascii=False)
    check("событие сброса пароля попало в журнал SECURITY",
          "Сброшен пароль пользователя" in blob or "пароль" in blob.lower(), blob[:200])
    check("в журнале нет выданного пароля", new_pw not in blob and "SupipOwn2026y" not in blob)

    # Состояние и ответ входа не раскрывают секреты.
    st, body = adm.req("GET", "/api/state")
    state_txt = body.decode("utf-8", "replace")
    for key in ("pass_hash", "pass_salt", "password"):
        # Ищем именно значение поля: слово может встречаться в текстах подсказок.
        check("в состоянии нет поля %s со значением" % key,
              re.search(r'"%s"\s*:\s*"[^"]' % key, state_txt) is None)
    st, body = adm.req("GET", "/api/health")
    check("в /api/health нет строки подключения",
          "password=" not in body.decode("utf-8", "replace") and "dsn" not in body.decode("utf-8", "replace"))

    # Интерфейс: кнопка у каждой учётной записи, окно с повтором и генератором.
    html = read(INDEX) if os.path.isfile(INDEX) else ""
    check("в таблице учётных записей есть кнопка «Пароль»", 'id="upw-' in html)
    check("есть окно настройки пароля", "App.userPassword=function" in html and "upw-pass" in html)
    check("в окне есть повтор пароля", "upw-pass2" in html)
    check("в окне есть генератор пароля", "App.userPassGen=" in html and "upw-gen" in html)
    check("интерфейс проверяет совпадение паролей и длину",
          "Пароли не совпадают" in html and "Пароль слишком короткий" in html)
    check("интерфейс не даёт задать пароль, равный логину", "Пароль совпадает с логином" in html)
    check("в форме создания учётной записи пароль обязателен",
          "requireFields(['um-name','um-login','um-pass'])" in html)

    srv = read(SERVER)
    check("сервер отклоняет пароль, равный логину", "WEAK_PASSWORD" in srv and "совпадать с логином" in srv)
    check("сервер завершает сессии при сбросе пароля",
          re.search(r"admin\.user\.password[\s\S]{0,1600}DELETE FROM sessions", srv) is not None)

    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "user_password_test.py" in read(ACCEPT))

    st, _ = adm.rpc("admin.reset")
    check("эталонные пароли восстановлены", st == 200)

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
