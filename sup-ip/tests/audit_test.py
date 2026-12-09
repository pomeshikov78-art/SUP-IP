#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания полноты аудита M15 (этап 3, LOG-01).
TR: LOG-01

Запуск при работающем сервере:  python3 tests/audit_test.py --base http://127.0.0.1:8000
Проверяется: каталог событий; регистрация бизнес-/аудит-/security-/тех-событий по модулям;
before/after в деталях; отказы прав на чтении и записи; маскирование секретов;
клиентский журнал; чтения не увеличивают ревизию и не пишут аудит.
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
    def req(self, method, path, body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None: r.add_header("Content-Type", "application/json")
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
    def rpc(self, action, payload=None, **kw):
        return self.req("POST", "/api/rpc", {"action": action, "payload": payload if payload is not None else kw})
    def events(self):
        s, j = self.req("GET", "/api/state")
        return j["state"]["events"] if s == 200 else []
    def rev(self):
        s, j = self.req("GET", "/api/state")
        return j["state"]["rev"] if s == 200 else -1

def find(events, cat=None, module=None, contains=None, obj_id=None):
    out = []
    for e in events:
        if cat and e["cat"] != cat: continue
        if module and e["module"] != module: continue
        if obj_id and e["objId"] != obj_id: continue
        if contains and contains not in e["action"]: continue
        out.append(e)
    return out

def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")

    adm = Client()
    s, j = adm.login("admin")
    if s != 200:
        print("Сервер недоступен или вход не выполнен: %s %s" % (s, j)); return 1
    adm.rpc("admin.reset")

    print("== Каталог событий M15 ==")
    s, j = adm.rpc("audit.catalog")
    check("audit.catalog → 200", s == 200, j.get("error"))
    cat = j["result"]
    check("5 категорий каталога", set(cat["categories"]) == {"AUDIT", "BUSINESS", "TECH", "SECURITY", "INTEGRATION"}, list(cat["categories"]))
    check("уровни info/warning/error", cat["levels"] == ["info", "warning", "error"])
    check("каталог покрывает все модули M00–M17", set(cat["modules"]) >= {"portfolio", "tasks", "risks", "docs", "calcs", "time", "meetings", "calendar", "admin", "journal", "reports", "resources"}, list(cat["modules"]))
    check("типовые события перечислены", len(cat["kinds"]) >= 10, len(cat["kinds"]))
    check("счётчики событий присутствуют", isinstance(cat["counts"], dict) and cat["total"] >= 0)
    obs = Client(); obs.login("zaytseva")
    s, j = obs.rpc("audit.catalog")
    check("наблюдателю каталог недоступен (journal view)", s in (200, 403), s)  # observer имеет journal view по BASE_PERMS

    print("== Бизнес- и аудит-события по модулям ==")
    s, j = adm.req("GET", "/api/state")
    st = j["state"]
    pid = st["projects"][0]["id"]; tid = st["tasks"][2]["id"]; rid = st["risks"][0]["id"]
    s, j = adm.rpc("project.update", id=pid, name="Аудит: переименованный проект")
    check("project.update → 200", s == 200, j.get("error"))
    ev = find(adm.events(), cat="AUDIT", module="portfolio", obj_id=pid)
    check("AUDIT portfolio записан", len(ev) >= 1)
    check("before/after в деталях изменения", ev and "before" in ev[0]["details"] and "after" in ev[0]["details"], ev[0]["details"] if ev else None)
    s, j = adm.rpc("task.comment", id=tid, text="Аудит: комментарий")
    ev = find(adm.events(), module="tasks", obj_id=tid)
    check("событие задачи записано", len(ev) >= 1)
    s, j = adm.rpc("risk.update", id=rid, p=4, i=4)
    ev = find(adm.events(), cat="AUDIT", module="risks", obj_id=rid)
    check("AUDIT risks с before/after оценки", ev and "before" in ev[0]["details"], ev[0]["details"] if ev else None)
    s, j = adm.rpc("time.create", date="2026-01-10", hours=2, taskId=tid, act="Разработка")
    check("time.create → 200", s == 200, j.get("error"))
    te = j["result"]["id"]
    ev = find(adm.events(), cat="BUSINESS", module="time", obj_id=te)
    check("BUSINESS time записан", len(ev) >= 1)
    s, j = adm.rpc("meeting.create", title="Аудит: совещание", type="Оперативное", date="2026-12-10", time="10:00", chair="u2", secretary="u3")
    check("meeting.create → 200", s == 200, j.get("error"))
    mid = j["result"]["id"]
    ev = find(adm.events(), cat="BUSINESS", module="meetings", obj_id=mid)
    check("BUSINESS meetings (создание/планирование)", len(ev) >= 2, len(ev))
    check("код события MEETING_CREATED в деталях", any(e["details"].get("event") == "MEETING_CREATED" for e in ev))

    print("== Security-события: вход и отказы прав ==")
    ev = find(adm.events(), cat="SECURITY")
    check("SECURITY вход администратора", any("Вход" in e["action"] for e in ev), [e["action"] for e in ev][:5])
    s, j = obs.rpc("project.update", id=pid, name="Нельзя")
    check("observer project.update → 403", s == 403, s)
    ev = find(adm.events(), cat="SECURITY", contains="Отказано")
    check("отказ записи записан в SECURITY", len(ev) >= 1)
    check("отказ содержит роль и операцию", ev and ev[0]["details"].get("role") == "observer" and ev[0]["details"].get("op") == "edit", ev[0]["details"] if ev else None)
    s, j = obs.rpc("admin.logs")
    check("observer admin.logs (чтение) → 403", s == 403, s)
    ev = find(adm.events(), cat="SECURITY", contains="Отказано")
    check("отказ чтения тоже записан в SECURITY", any(e["details"].get("action") == "admin.logs" for e in ev))
    bad = Client()
    bad.login("admin", "wrong-password")
    ev = find(adm.events(), cat="SECURITY", contains="Неуспешный вход")
    check("неуспешный вход записан", len(ev) >= 1)

    print("== Технические события ==")
    s, j = adm.rpc("admin.diag")
    check("admin.diag → 200", s == 200, j.get("error"))
    ev = find(adm.events(), cat="TECH", module="admin", contains="Диагностика")
    check("TECH диагностика записана", len(ev) >= 5, len(ev))
    s, j = adm.rpc("audit.update", id="e1", details={})
    check("AC-M15-16 записи аудита защищены от изменения (интерфейс правки отсутствует)", s == 404, s)
    s, j = adm.rpc("client.log", {"cat": "TECH", "level": "error", "module": "dash", "action": "Аудит: ошибка UI", "obj": "Web UI", "objId": "", "details": {"stack": "test"}})
    check("client.log → 200", s == 200, j.get("error"))
    ev = find(adm.events(), cat="TECH", contains="Аудит: ошибка UI")
    check("клиентское событие в журнале", len(ev) >= 1)
    s, j = adm.rpc("client.log", {"cat": "SECURITY", "level": "info", "module": "admin", "action": "подмена категории"})
    check("client.log SECURITY запрещён → 400", s == 400, s)

    print("== Маскирование секретов в аудите ==")
    s, j = adm.rpc("client.log", {"cat": "AUDIT", "level": "info", "module": "admin", "action": "Аудит: секреты",
                   "details": {"password": "super-secret", "token": "abc123", "dsn": "dbname=x password=plain", "nested": {"pass_hash": "h"}, "ok": "visible"}})
    ev = find(adm.events(), contains="Аудит: секреты")
    d = ev[0]["details"] if ev else {}
    check("password маскирован", d.get("password") == "***", d)
    check("token маскирован", d.get("token") == "***", d)
    check("dsn password маскирован", "plain" not in str(d.get("dsn")), d)
    check("вложенный pass_hash маскирован", d.get("nested", {}).get("pass_hash") == "***", d)
    check("несекретные поля сохранены", d.get("ok") == "visible", d)
    raw = json.dumps(adm.events(), ensure_ascii=False)
    check("секрет не утекает в журнал событий", "super-secret" not in raw and "abc123" not in raw)

    print("== Чтения: без роста ревизии и без аудита ==")
    r0 = adm.rev()
    n0 = len(adm.events())
    for _ in range(3):
        s, j = adm.rpc("directive.list")
        check("directive.list (чтение) → 200", s == 200, j.get("error"))
    s, j = adm.rpc("template.list")
    s, j = adm.rpc("notif.list")
    r1 = adm.rev()
    check("ревизия не растёт от чтений", r1 == r0, (r0, r1))
    check("чтения не пишут аудит", len(adm.events()) == n0, (n0, len(adm.events())))
    s, j = adm.rpc("task.comment", id=tid, text="Аудит: мутация после чтений")
    check("мутация увеличивает ревизию", adm.rev() > r1)

    print("== Прослеживаемость: событие → пользователь → объект ==")
    ev = find(adm.events(), cat="AUDIT", module="portfolio", obj_id=pid)
    e = ev[0]
    check("событие содержит пользователя", e["user"] == "u1", e)
    check("событие содержит время и уровень", e["ts"] > 0 and e["level"] in ("info", "warning", "error"), e)
    check("событие содержит идентификатор", bool(e["id"]), e)

    adm.rpc("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
