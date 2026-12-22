#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Испытания автономности контура (критерий приёмки AT-08).

Критерий: «изолированный контур; внешние запросы не обязательны». Проверять это
словами нельзя, поэтому испытание состоит из двух независимых доказательств:

  1. Замок автономности. Сервер запускается с SUPIP_NET_GUARD=1: любые исходящие
     соединения вне контура запрещены, попытки учитываются и видны в /api/health.
     Полный рабочий сценарий (вход, состояние, поиск, отчёты, документы, копия)
     выполняется на таком сервере: он обязан работать и не сделать ни одной попытки
     выхода наружу.
  2. Статическая проверка поставки: в серверном коде и клиенте нет адресов, по
     которым что-либо скачивается во время работы. Разрешены только пространства
     имён XML (schemas.openxmlformats.org, w3.org, purl.org) — это строки внутри
     файлов DOCX/XLSX, а не сетевые обращения.

Свидетельство критерия AT-08.
TR: AT-08

Запуск (нужна запущенная СУБД; сервер испытание поднимает само):
  python3 tests/airgap_test.py [--port 8011]
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
SERVER = os.path.join(APP, "server.py")
ACCEPT = os.path.join(ROOT, "tools", "run_acceptance.py")
DSN = os.environ.get("SUPIP_DSN", "host=127.0.0.1 port=5432 dbname=supip user=supip password=supip")

# Хосты в URL, которые допустимы: это пространства имён внутри офисных файлов.
ALLOWED_URL_HOSTS = ("schemas.openxmlformats.org", "www.w3.org", "purl.org",
                     "schemas.microsoft.com", "ns.adobe.com")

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


def free_port(start):
    for p in range(start, start + 40):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit("нет свободного порта")


class Api:
    def __init__(self, base, login="admin", password="demo"):
        self.base = base
        self.cookie = ""
        self.login_name, self.password = login, password

    def _open(self, req):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers or {})

    def req(self, method, path, data=None, ctype="application/json"):
        headers, body = {}, None
        if data is not None:
            body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
            headers["Content-Type"] = ctype
        if self.cookie:
            headers["cookie"] = self.cookie
        st, payload, hdrs = self._open(urllib.request.Request(self.base + path, data=body,
                                                             headers=headers, method=method))
        sc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie")
        if sc:
            self.cookie = sc.split(";")[0]
        return st, payload

    def auth(self):
        st, body = self.req("POST", "/api/login", {"login": self.login_name, "password": self.password})
        return st, body

    def rpc(self, action, **payload):
        st, body = self.req("POST", "/api/rpc", {"action": action, "payload": payload})
        try:
            return st, json.loads(body.decode("utf-8"))
        except Exception:
            return st, {}


def health(base):
    with urllib.request.urlopen(base + "/api/health", timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def start_guarded(port):
    env = dict(os.environ)
    env.update({"SUPIP_NET_GUARD": "1", "SUPIP_DSN": DSN, "SUPIP_SCHED_PERIOD": "21600",
                "PYTHONPATH": env.get("PYTHONPATH", "")})
    log = open(os.path.join(APP, "data", "logs", "airgap-test.log"), "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "server.py", "--profile", "demo", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=APP, env=env, stdout=log, stderr=log)
    base = "http://127.0.0.1:%d" % port
    for _ in range(60):
        if proc.poll() is not None:
            return proc, base, None
        try:
            return proc, base, health(base)
        except Exception:
            time.sleep(1)
    return proc, base, None


def scan_urls():
    """Все URL в серверном коде и клиенте, кроме пространств имён офисных форматов."""
    bad = []
    targets = []
    for name in sorted(os.listdir(APP)):
        if name.endswith(".py"):
            targets.append(os.path.join(APP, name))
    static = os.path.join(APP, "static")
    if os.path.isdir(static):
        for name in sorted(os.listdir(static)):
            if name.endswith((".js", ".html", ".css")):
                targets.append(os.path.join(static, name))
    for path in targets:
        try:
            text = open(path, encoding="utf-8").read()
        except Exception:
            continue
        for m in re.finditer(r"https?://([A-Za-z0-9._-]+)", text):
            host = m.group(1).lower()
            if host in ALLOWED_URL_HOSTS or host.startswith(("127.", "localhost")):
                continue
            bad.append((os.path.basename(path), host))
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()

    print("== Автономность контура (AT-08) ==")
    check("серверный код содержит замок автономности",
          os.path.isfile(SERVER) and "SUPIP_NET_GUARD" in open(SERVER, encoding="utf-8").read())

    # 1. Замок действительно блокирует выход наружу (проверяется в отдельном процессе,
    #    чтобы не менять сетевую среду самого испытания).
    probe = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.argv=['server.py']; import server; server.net_guard_install();\n"
         "import socket\n"
         "try:\n"
         "    socket.create_connection(('8.8.8.8', 53), timeout=2); print('OPEN')\n"
         "except OSError as e: print('BLOCKED')\n"
         "print(server.net_guard_report()['attempts'])"],
        cwd=APP, capture_output=True, text=True, timeout=120,
        env=dict(os.environ, SUPIP_NET_GUARD="1", SUPIP_DSN=DSN))
    out = (probe.stdout or "") + (probe.stderr or "")
    check("замок блокирует соединение наружу", "BLOCKED" in out and "OPEN" not in out, out[-200:])
    check("попытка выхода наружу учтена", re.search(r"^1$", out, flags=re.M) is not None, out[-120:])

    # 2. Полный рабочий сценарий на сервере с включённым замком.
    port = a.port or free_port(8061)
    proc, base, h = start_guarded(port)
    try:
        check("сервер с замком запустился и отвечает", bool(h), h)
        if not h:
            log = os.path.join(APP, "data", "logs", "airgap-test.log")
            print("  журнал сервера:", open(log, encoding="utf-8").read()[-600:] if os.path.isfile(log) else "нет")
        else:
            g = h.get("netGuard") or {}
            check("в /api/health виден замок автономности", g.get("enabled") is True, g)
            check("на старте попыток выхода наружу нет", g.get("attempts") == 0, g)

            api = Api(base)
            st, body = api.auth()
            check("вход на сервере с замком", st == 200 and json.loads(body.decode("utf-8")).get("ok"), st)

            ops = []
            st, body = api.req("GET", "/api/state")
            ops.append(("состояние", st == 200))
            st, j = api.rpc("search.query", q="проект")
            ops.append(("поиск", st == 200 and bool(j.get("ok"))))
            st, j = api.rpc("search.catalog")
            ops.append(("каталог поиска", st == 200 and bool(j.get("ok"))))
            st, j = api.rpc("rpt.catalog")
            ops.append(("каталог отчётов", st == 200 and bool(j.get("ok"))))
            st, j = api.rpc("rpt.generate", kind="subject")
            ops.append(("отчёт", st == 200 and bool(j.get("ok"))))
            st, j = api.rpc("search.stats")
            ops.append(("статистика поиска", st == 200 and bool(j.get("ok"))))
            st, body = api.req("GET", "/api/export?format=csv&kind=tasks")
            ops.append(("выгрузка", st == 200 and len(body) > 10))
            st, body = api.req("GET", "/api/backup?format=zip")
            ops.append(("резервная копия", st == 200 and body[:2] == b"PK"))
            st, j = api.rpc("audit.search", q="")
            ops.append(("журнал аудита", st == 200 and bool(j.get("ok"))))
            st, j = api.rpc("dash.personal")
            ops.append(("дашборд", st == 200 and bool(j.get("ok"))))
            for name, cond in ops:
                check("операция «%s» выполнена автономно" % name, cond)

            g2 = (health(base) or {}).get("netGuard") or {}
            check("за весь сценарий нет ни одной попытки выхода наружу", g2.get("attempts") == 0, g2)
            check("рабочие операции не требуют внешних запросов", all(c for _, c in ops),
                  [n for n, c in ops if not c])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except Exception:
            proc.kill()

    # 3. Статическая проверка поставки.
    bad = scan_urls()
    check("в поставке нет адресов внешних загрузок", not bad, bad[:5])
    srv = open(SERVER, encoding="utf-8").read()
    check("замок учитывает попытки, а не молча игнорирует", "NET_ATTEMPTS" in srv)
    check("замок ограничен контуром, а не отключает сеть целиком", "NET_ALLOW" in srv)

    self_txt = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("набор помечен как свидетельство AT-08", re.search(r"^TR: AT-08$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "airgap_test.py" in open(ACCEPT, encoding="utf-8").read())

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
