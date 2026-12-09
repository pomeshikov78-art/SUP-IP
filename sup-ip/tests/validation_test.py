#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания единой валидации API (этап 3, BUG-010 / SYS-01).
FIX: BUG-010
TR: SYS-01

Запуск при работающем сервере:  python3 tests/validation_test.py --base http://127.0.0.1:8000
Проверяется: числовые строки форм принимаются; null, bool, NaN/Infinity, дроби для целых,
выход за границы, слишком глубокие/широкие payload, некорректный JSON и Content-Length
дают нормализованный отказ 400 VALIDATION/BAD_*, а не HTTP 500.
В конце — admin.reset (только demo-профиль).
"""
import argparse, json, sys, urllib.request, urllib.error

BASE = "http://127.0.0.1:8000"
PASS, FAIL = 0, 0

def check(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  ok  %s" % name)
    else: FAIL += 1; print("FAIL  %s  %s" % (name, extra))

class Client:
    def __init__(self): self.cookie = None
    def req(self, method, path, body=None, raw=None, ctype="application/json"):
        data = raw if raw is not None else (json.dumps(body, ensure_ascii=False).encode() if body is not None else None)
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None: r.add_header("Content-Type", ctype)
        if self.cookie: r.add_header("Cookie", self.cookie)
        try:
            resp = urllib.request.urlopen(r, timeout=30)
            status, headers, payload = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, headers, payload = e.code, e.headers, e.read()
        sc = headers.get("Set-Cookie")
        if sc and "supip_sid=" in sc:
            v = sc.split("supip_sid=")[1].split(";")[0]
            self.cookie = "supip_sid=" + v if v else None
        if "application/json" in (headers.get("Content-Type") or ""):
            return status, json.loads(payload.decode())
        return status, payload
    def login(self, login, pw="demo"): return self.req("POST", "/api/login", {"login": login, "password": pw})
    def rpc(self, action, **payload): return self.req("POST", "/api/rpc", {"action": action, "payload": payload})

def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")

    adm = Client()
    s, j = adm.login("admin")
    if s != 200:
        print("Сервер недоступен или вход не выполнен: %s %s" % (s, j)); return 1
    adm.rpc("admin.reset")
    s, j = adm.req("GET", "/api/state")
    st = j["state"]
    pid = st["projects"][0]["id"]; tid = st["tasks"][2]["id"]; rid = st["risks"][0]["id"]
    eid = st["time"][0]["id"] if st["time"] else None

    print("== Числовые строки форм принимаются (совместимость с UI) ==")
    s, j = adm.rpc("project.update", id=pid, budgetHours="1500")
    check("budgetHours строкой '1500' → 200", s == 200 and j["result"]["budgetHours"] == 1500, j.get("error"))
    s, j = adm.rpc("task.progress", id=tid, value="55")
    check("progress строкой '55' → 200", s == 200 and j["result"]["progress"] == 55, j.get("error"))
    s, j = adm.rpc("risk.update", id=rid, p="4", i="4",
                   cause="Неопределённость требований", consequence="Срыв срока")
    check("risk p/i строками → 200", s == 200 and j["result"]["p"] == 4, j.get("error"))
    s, j = adm.rpc("resource.update", userId="u5", capacity="7")
    check("capacity строкой → 200", s == 200, j.get("error"))
    s, j = adm.rpc("admin.sys", wip="9", sessionMin="60", loadWarn="85", loadOver="120")
    check("admin.sys строками → 200", s == 200, j.get("error"))

    print("== Недопустимые типы: null/bool/объекты/массивы → 400, не 500 ==")
    bad_vals = [None, True, False, {}, [], "abc", "12abc", ""]
    for v in bad_vals:
        s, j = adm.rpc("project.update", id=pid, budgetHours=v)
        check("budgetHours=%r → 400 VALIDATION" % (v,), s == 400 and j["error"]["code"] == "VALIDATION", (s, j.get("error")))
    for v in [None, True, "abc", {}, []]:
        s, j = adm.rpc("task.progress", id=tid, value=v)
        check("progress value=%r → 400" % (v,), s == 400, (s, j.get("error")))
    for v in [None, True, "abc", {}]:
        s, j = adm.rpc("time.create", date="2026-01-10", hours=v, taskId=tid, act="Разработка")
        check("time hours=%r → 400" % (v,), s == 400, (s, j.get("error")))
    for v in [None, True, "abc", {}]:
        s, j = adm.rpc("risk.update", id=rid, p=v)
        check("risk p=%r → 400" % (v,), s == 400, (s, j.get("error")))

    print("== Границы диапазонов ==")
    for v, okv in [(0, False), (-5, False), (1, True), (10_000_000, True), (10_000_001, False)]:
        s, j = adm.rpc("project.update", id=pid, budgetHours=v)
        check("budgetHours=%d → %s" % (v, "200" if okv else "400"), (s == 200) == okv, (s, j.get("error")))
    for v, okv in [(-1, False), (0, True), (100, True), (101, False)]:
        s, j = adm.rpc("task.progress", id=tid, value=v)
        check("progress=%d → %s" % (v, "200" if okv else "400"), (s == 200) == okv, (s, j.get("error")))
    for v, okv in [(0, False), (1, True), (5, True), (6, False)]:
        s, j = adm.rpc("risk.update", id=rid, p=v, i=3,
                       cause="Неопределённость требований", consequence="Срыв срока")
        check("risk p=%d → %s" % (v, "200" if okv else "400"), (s == 200) == okv, (s, j.get("error")))
    for v, okv in [(0, False), (0.5, True), (12, True), (12.5, False), (-1, False)]:
        s, j = adm.rpc("time.create", date="2026-01-10", hours=v, taskId=tid, act="Разработка")
        check("time hours=%s → %s" % (v, "200" if okv else "400"), (s == 200) == okv, (s, j.get("error")))
    for v, okv in [(0, False), (1, True), (12, True), (13, False)]:
        s, j = adm.rpc("resource.update", userId="u5", capacity=v)
        check("capacity=%d → %s" % (v, "200" if okv else "400"), (s == 200) == okv, (s, j.get("error")))
    for v, okv in [(0, False), (1, True), (20, True), (21, False)]:
        s, j = adm.rpc("admin.sys", wip=v)
        check("wip=%d → %s" % (v, "200" if okv else "400"), (s == 200) == okv, (s, j.get("error")))
    for v, okv in [(4, False), (5, True), (480, True), (481, False)]:
        s, j = adm.rpc("admin.sys", sessionMin=v)
        check("sessionMin=%d → %s" % (v, "200" if okv else "400"), (s == 200) == okv, (s, j.get("error")))
    s, j = adm.rpc("gantt.impact", id=tid, delta=400)
    check("gantt delta=400 → 400", s == 400, (s, j.get("error")))
    s, j = adm.rpc("gantt.impact", id=tid, delta="10")
    check("gantt delta строкой → 200", s == 200, j.get("error"))
    s, j = adm.rpc("admin.dict.remove", **{"dict": "projCats", "index": 9999})
    check("dict index вне диапазона → 400", s == 400, (s, j.get("error")))
    s, j = adm.rpc("admin.dict.remove", **{"dict": "projCats", "index": -1})
    check("dict index=-1 → 400", s == 400, (s, j.get("error")))
    s, j = adm.rpc("admin.dict.add", **{"dict": "projCats", "value": "Приёмочная категория"})
    _, st = adm.req("GET", "/api/state")
    cats = (st.get("state") or {}).get("settings", {}).get("dicts", {}).get("projCats", [])
    check("AC-M14-16 значение справочника добавляется", s == 200 and "Приёмочная категория" in cats, (s, cats))
    if "Приёмочная категория" in cats:
        s2, j2 = adm.rpc("admin.dict.remove", **{"dict": "projCats", "index": cats.index("Приёмочная категория")})
        _, st2 = adm.req("GET", "/api/state")
        cats2 = (st2.get("state") or {}).get("settings", {}).get("dicts", {}).get("projCats", [])
        check("AC-M14-16 значение справочника деактивируется",
              s2 == 200 and "Приёмочная категория" not in cats2, (s2, cats2))

    print("== Дробные и неконечные числа ==")
    s, j = adm.rpc("project.update", id=pid, budgetHours=10.5)
    check("budgetHours=10.5 → 400 (целое поле)", s == 400, (s, j.get("error")))
    s, j = adm.rpc("project.update", id=pid, budgetHours=10.0)
    check("budgetHours=10.0 → 200 (целое значение)", s == 200, j.get("error"))
    s, j = adm.req("POST", "/api/rpc", raw=json.dumps({"action": "task.progress", "payload": {"id": tid, "value": float("nan")}}).encode())
    check("NaN в JSON → 400 BAD_JSON", s == 400 and j["error"]["code"] == "BAD_JSON", (s, j.get("error")))
    s, j = adm.req("POST", "/api/rpc", raw=b'{"action":"task.progress","payload":{"id":"x","value":Infinity}}')
    check("Infinity в JSON → 400 BAD_JSON", s == 400 and j["error"]["code"] == "BAD_JSON", (s, j.get("error")))
    s, j = adm.req("POST", "/api/rpc", raw=b'{"action":"task.progress","payload":{"id":"x","value":1e999}}')
    check("1e999 → 400 (неконечное число)", s == 400, (s, j.get("error")))
    s, j = adm.rpc("time.create", date="2026-01-10", hours="2,5", taskId=tid, act="Разработка")
    check("hours запятая '2,5' → 200", s == 200, j.get("error"))

    print("== Форма payload: глубина, ширина, типы ==")
    deep = {"a": {}}
    cur = deep["a"]
    for _ in range(30):
        cur["b"] = {}; cur = cur["b"]
    s, j = adm.req("POST", "/api/rpc", {"action": "client.log", "payload": deep})
    check("глубина 30 → 400 PAYLOAD_TOO_DEEP", s == 400 and j["error"]["code"] == "PAYLOAD_TOO_DEEP", (s, j.get("error")))
    wide = {"k%d" % i: 1 for i in range(600)}
    s, j = adm.req("POST", "/api/rpc", {"action": "client.log", "payload": wide})
    check("ширина 600 → 400 PAYLOAD_TOO_WIDE", s == 400 and j["error"]["code"] == "PAYLOAD_TOO_WIDE", (s, j.get("error")))
    long_list = list(range(6000))
    s, j = adm.req("POST", "/api/rpc", {"action": "client.log", "payload": {"details": {"x": long_list}}})
    check("список 6000 → 400 PAYLOAD_TOO_LONG", s == 400 and j["error"]["code"] == "PAYLOAD_TOO_LONG", (s, j.get("error")))
    s, j = adm.req("POST", "/api/rpc", {"action": "client.log", "payload": "not-a-dict"})
    check("payload строкой → 400 BAD_PAYLOAD", s == 400 and j["error"]["code"] == "BAD_PAYLOAD", (s, j.get("error")))
    s, j = adm.req("POST", "/api/rpc", {"action": "../etc", "payload": {}})
    check("имя операции с '../' → 400 BAD_ACTION", s == 400 and j["error"]["code"] == "BAD_ACTION", (s, j.get("error")))
    s, j = adm.req("POST", "/api/rpc", {"action": "no.such.action", "payload": {}})
    check("неизвестная операция → 404", s == 404 and j["error"]["code"] == "UNKNOWN_ACTION", (s, j.get("error")))
    s, j = adm.req("POST", "/api/rpc", raw=b"{broken json")
    check("битый JSON → 400 BAD_JSON", s == 400 and j["error"]["code"] == "BAD_JSON", (s, j.get("error")))
    s, j = adm.req("POST", "/api/rpc", raw=b"x" * 10, ctype="text/plain")
    check("не-JSON Content-Type → 415", s == 415, (s, j.get("error")))

    print("== Content-Length и параметры запроса ==")
    import http.client
    hostport = BASE.split("://", 1)[1]
    conn = http.client.HTTPConnection(hostport, timeout=10)
    conn.putrequest("POST", "/api/rpc")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", "abc")
    conn.putheader("Cookie", adm.cookie or "")
    conn.endheaders()
    resp = conn.getresponse(); body = resp.read(); conn.close()
    check("Content-Length=abc → 400 BAD_LENGTH", resp.status == 400, resp.status)
    s, j = adm.req("GET", "/api/state?rev=abc")
    check("state?rev=abc → 400 BAD_REV", s == 400 and j["error"]["code"] == "BAD_REV", (s, j.get("error")))

    print("== Вход: типы логина/пароля ==")
    anon = Client()
    s, j = anon.req("POST", "/api/login", {"login": {"x": 1}, "password": "demo"})
    check("login объектом → 400", s == 400, (s, j.get("error")))
    s, j = anon.req("POST", "/api/login", {"login": "admin", "password": ["demo"]})
    check("password массивом → 400", s == 400, (s, j.get("error")))

    print("== Расчётные модели: границы и типы ==")
    s, j = adm.rpc("calc.run", title="Валидация", model="link", projectId=pid,
                   inputs={"f": 2400, "d": 12, "ptx": 30, "gtx": 18, "grx": 18, "lmisc": 2, "sens": -100})
    check("calc.run корректный → 200", s == 200, j.get("error"))
    s, j = adm.rpc("calc.run", title="Валидация", model="link", projectId=pid,
                   inputs={"f": "abc", "d": 12, "ptx": 30, "gtx": 18, "grx": 18, "lmisc": 2, "sens": -100})
    check("calc.run f='abc' → 400", s == 400, (s, j.get("error")))
    s, j = adm.rpc("calc.run", title="Валидация", model="link", projectId=pid,
                   inputs={"f": 1e9, "d": 12, "ptx": 30, "gtx": 18, "grx": 18, "lmisc": 2, "sens": -100})
    check("calc.run f вне диапазона → 400", s == 400, (s, j.get("error")))

    print("== Обёртки углублённых модулей: некорректный ввод → 400, не 500 ==")
    # Проверки углубления (M05/M06/M08/M09/M10) выполняются ДО обработчика ядра,
    # поэтому разбор чисел в них обязан идти через валидаторы ядра.
    for v in ["abc", {}, [], True, None]:
        s, j = adm.rpc("risk.create", title="Типы оценок", projectId=pid, cat="Технические", p=v, i=3,
                       owner="u3", strategy="Снижение", review="2026-12-15", status="Открыт",
                       cause="Причина", consequence="Последствие")
        check("risk.create p=%r → 400" % (v,), s == 400, (s, j.get("error")))
    for v in ["abc", {}, [], True]:
        s, j = adm.rpc("doc.create", projectId=pid, title="Типы размера", type="ТЗ",
                       fileName="probe.txt", fileSize=v)
        check("doc.create fileSize=%r → 400" % (v,), s == 400, (s, j.get("error")))
    s, j = adm.rpc("model.save", title="Типы диапазона", kernel="labor",
                   inputs=[{"key": "base", "min": "abc"}])
    check("model.save min='abc' → 400", s == 400, (s, j.get("error")))
    s, j = adm.rpc("model.save", title="Типы диапазона", kernel="labor", inputs=["base"])
    check("model.save inputs не объектом → 400", s == 400, (s, j.get("error")))
    s, j = adm.rpc("time.create", date="2026-01-11", hours="abc", taskId=tid, act="Разработка", confirm=True)
    check("time.create hours='abc' с confirm → 400", s == 400, (s, j.get("error")))

    print("== Ошибки нормализованы: code/title/message/status ==")
    s, j = adm.rpc("project.update", id=pid, budgetHours="abc")
    e = j.get("error") or {}
    check("структура ошибки полная", all(k in e for k in ("code", "title", "message")) and s == 400, e)

    adm.rpc("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
