#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП v1.21.0. Испытания безопасности и области доступа (этап 1 дорожной карты завершения).
Запуск при работающем сервере:  python3 tests/security_test.py --base http://127.0.0.1:8000

Закрывает дефекты аудита:
  BUG-001 — серверная проекция состояния по области доступа (ТТ-2 M14 §6.1, §7, критерий 12);
  BUG-002 — права на исходный и целевые объекты при изменении связей задачи (M02 §1.9, M14 §6.3);
  BUG-003 — принадлежность задачи исполнителю и права на целевую запись трудозатрат (M06);
  BUG-004 — политика паролей, временные пароли, сессии и рабочая конфигурация (M14 §5.1–5.3, §7).

Испытания негативные: проверяется, что запрещённые операции отклоняются сервером без побочных
изменений. В начале и в конце восстанавливается эталонный набор (admin.reset).
TR: SEC-01, SEC-02, SEC-03, AC-M14-12, AC-M14-06, AC-M14-07, AC-M14-09, AC-M02-22, AC-M06-20
FIX: BUG-001, BUG-002, BUG-003, BUG-004
"""
import argparse
import datetime
import json
import os
import sys
import urllib.request
import urllib.error
import http.cookiejar

BASE = "http://127.0.0.1:8000"
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        print("  FAIL " + name + ("  " + str(extra) if extra else ""))


def D(off):
    return (datetime.date.today() + datetime.timedelta(days=off)).isoformat()


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.state = None

    def req(self, method, path, data=None, raw=False, ctype=None):
        body = (data if raw else json.dumps(data).encode("utf-8")) if data is not None else None
        r = urllib.request.Request(BASE + path, data=body, method=method,
                                   headers={"Content-Type": ctype or "application/json"} if body else {})
        try:
            resp = self.op.open(r, timeout=120)
            payload = resp.read()
            return resp.getcode(), (payload if raw else json.loads(payload))
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                return e.code, json.loads(payload)
            except Exception:
                return e.code, {}

    def login(self, login, password="demo"):
        c, j = self.req("POST", "/api/login", {"login": login, "password": password})
        self.state = j.get("state")
        return c, j

    def rpc(self, action, payload=None, **kw):
        c, j = self.req("POST", "/api/rpc", {"action": action, "payload": payload or kw})
        if j.get("state"):
            self.state = j["state"]
        return c, j

    def res(self, action, payload=None, **kw):
        return self.rpc(action, payload, **kw)[1].get("result")

    def err(self, action, payload=None, **kw):
        return (self.rpc(action, payload, **kw)[1].get("error") or {}).get("message", "")

    def code(self, action, payload=None, **kw):
        return (self.rpc(action, payload, **kw)[1].get("error") or {}).get("code", "")

    def ids(self, key):
        self.rpc("notif.list")
        return {x["id"] for x in (self.state or {}).get(key, [])}


def main():
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=BASE)
    a = ap.parse_args()
    BASE = a.base.rstrip("/")

    adm = Client()
    c, j = adm.login("admin")
    if c != 200:
        print("Сервер недоступен или вход не выполнен: %s" % j)
        sys.exit(2)
    adm.rpc("admin.reset")

    pm = Client(); pm.login("volkova")        # РП проектов p1, p3, p5
    pm2 = Client(); pm2.login("lebedev")      # РП проектов p2, p4, p6
    ex = Client(); ex.login("novikov")        # исполнитель u5
    ex2 = Client(); ex2.login("kozlova")      # исполнитель u6
    head = Client(); head.login("morozov")    # руководитель инженерного подразделения
    obs = Client(); obs.login("zaytseva")     # наблюдатель u8 (назначение «Просмотр» в демо-наборе)

    print("== A. Подготовка изолированного контура (второе подразделение) ==")
    # подразделение вне инженерного дерева: руководитель не должен видеть его проекты
    c, j = adm.rpc("admin.user.create", name="Кузнецова Инна", login="kuznetsova", role="head",
                   department="Смежное подразделение", password="Kuzn-2026-y8")
    check("создан руководитель смежного подразделения", c == 200, j.get("error"))
    users = {u["login"]: u["id"] for u in adm.state["users"]}
    u_pm2 = users.get("kuznetsova")
    check("новый пользователь в справочнике", bool(u_pm2), users)
    other = Client(); other.login("kuznetsova", "Kuzn-2026-y8")
    other.rpc("auth.password", old="Kuzn-2026-y8", new="Kuzn-2026-w9")
    other = Client(); other.login("kuznetsova", "Kuzn-2026-w9")
    head2 = other
    c, j = other.rpc("project.create", name="Закрытый проект смежного подразделения", cat="НИОКР",
                     pm=u_pm2, start=D(-10), end=D(40), budgetHours=300, team=[u_pm2])
    check("проект смежного подразделения создан", c == 200, j.get("error"))
    px = (j.get("result") or {}).get("id")
    c, j = other.rpc("task.create", projectId=px, title="Закрытая задача смежного проекта", assignee=u_pm2,
                     start=D(-5), end=D(10), planHours=24, priority="Высокий", initialStatus="В работе")
    check("задача закрытого проекта создана", c == 200, j.get("error"))
    tx = (j.get("result") or {}).get("id")
    c, j = other.rpc("risk.create", projectId=px, title="Закрытый риск", cat="Технический", p=3, i=3,
                     owner=u_pm2, strategy="Снижение", review=D(20), status="Открыт")
    rx = (j.get("result") or {}).get("id")
    check("риск закрытого проекта создан", c == 200, j.get("error"))
    c, j = other.rpc("doc.create", projectId=px, title="Закрытый документ", type="ТЗ", author=u_pm2,
                     fileName="closed.pdf")
    dx = (j.get("result") or {}).get("id")
    check("документ закрытого проекта создан", c == 200, j.get("error"))
    c, j = other.rpc("time.create", taskId=tx, date=D(-1), hours=4, act="Разработка")
    check("трудозатраты закрытого проекта созданы", c == 200, j.get("error"))
    tex = (j.get("result") or {}).get("id")

    print("== B. BUG-001: проекция состояния по области доступа ==")
    for cl, nm in ((pm, "РП volkova"), (pm2, "РП lebedev"), (ex, "исполнитель novikov"),
                   (ex2, "исполнитель kozlova"), (obs, "наблюдатель zaytseva")):
        cl.rpc("notif.list")
        st = cl.state
        check("%s: закрытый проект не в состоянии" % nm, px not in {x["id"] for x in st["projects"]})
        check("%s: закрытая задача не в состоянии" % nm, tx not in {x["id"] for x in st["tasks"]})
        check("%s: закрытый риск не в состоянии" % nm, rx not in {x["id"] for x in st["risks"]})
        check("%s: закрытый документ не в состоянии" % nm, dx not in {x["id"] for x in st["docs"]})
        check("%s: чужие трудозатраты не в состоянии" % nm, tex not in {x["id"] for x in st["time"]})
    adm.rpc("notif.list")
    check("администратор видит все проекты", px in {x["id"] for x in adm.state["projects"]})
    check("администратор: область доступа «вся система»", adm.state["scope"]["projects"] == "all")
    head2.rpc("notif.list")
    check("руководитель смежного подразделения видит свой проект", px in {x["id"] for x in head2.state["projects"]})
    check("руководитель смежного подразделения не видит инженерные проекты",
          "p1" not in {x["id"] for x in head2.state["projects"]})
    head.rpc("notif.list")
    check("руководитель инженерного подразделения видит проекты своего дерева",
          "p1" in {x["id"] for x in head.state["projects"]})
    check("руководитель инженерного подразделения не видит смежное подразделение",
          px not in {x["id"] for x in head.state["projects"]})
    ex.rpc("notif.list")
    check("исполнитель: проекты только по участию и назначениям",
          all(x["id"] in {"p1", "p2", "p4", "p6"} for x in ex.state["projects"]),
          [x["id"] for x in ex.state["projects"]])
    check("исполнитель: чужие трудозатраты скрыты",
          all(t["userId"] == "u5" for t in ex.state["time"]), {t["userId"] for t in ex.state["time"]})
    check("исполнитель: напоминания только свои",
          all(r["user_id"] == "u5" for r in ex.state["reminders"]))
    check("исполнитель: журнал без чужих событий по недоступным объектам",
          all(e["user"] == "u5" or e["objId"] in (ex.ids("tasks") | ex.ids("projects") | ex.ids("meetings")
                                                 | ex.ids("docs") | ex.ids("risks") | ex.ids("calcs")
                                                 | ex.ids("reports"))
              for e in ex.state["events"]))
    st_ex = ex.state
    check("настройки: чужая матрица прав не выдаётся", set(st_ex["settings"]["perms"]) == {"exec"},
          list(st_ex["settings"]["perms"]))
    check("настройки: административные разделы скрыты",
          "dirControl" not in st_ex["settings"] and "seq" not in st_ex["settings"])
    check("настройки: политика паролей доступна для подсказки", st_ex["settings"]["security"]["minLen"] >= 8)
    check("настройки: чужие виджеты не выдаются",
          all(k == "u5" for k in (st_ex["settings"].get("widgets") or {})))
    adm.rpc("notif.list")
    check("администратор получает полную матрицу прав", len(adm.state["settings"]["perms"]) >= 5)

    print("== C. BUG-001: прямые операции с чужими объектами отклоняются ==")
    cases = [
        ("РП читает закрытый проект", pm, "project.baseline", {"id": px}),
        ("РП меняет закрытый проект", pm, "project.update", {"id": px, "name": "Взлом"}),
        ("РП удаляет закрытый проект", pm, "project.delete", {"id": px}),
        ("РП меняет закрытую задачу", pm, "task.update", {"id": tx, "title": "Взлом", "projectId": px,
                                                          "assignee": u_pm2, "start": D(-5), "end": D(10),
                                                          "priority": "Высокий"}),
        ("РП сдвигает закрытую задачу", pm, "gantt.shift", {"id": tx, "delta": 3}),
        ("РП меняет закрытый риск", pm, "risk.update", {"id": rx, "title": "Взлом"}),
        ("РП выпускает версию закрытого документа", pm, "doc.version", {"id": dx, "fileName": "x.pdf"}),
        ("РП списывает часы на закрытую задачу", pm, "time.create", {"taskId": tx, "date": D(-1), "hours": 2, "act": "x"}),
        ("исполнитель меняет закрытую задачу", ex, "task.progress", {"id": tx, "value": 50}),
        ("исполнитель комментирует закрытую задачу", ex, "task.comment", {"id": tx, "text": "x"}),
        ("наблюдатель меняет закрытый проект", obs, "project.update", {"id": px, "name": "Взлом"}),
        ("руководитель инженерного подразделения читает смежный проект", head, "project.baseline", {"id": px}),
    ]
    for nm, cl, act, payload in cases:
        c, j = cl.rpc(act, payload)
        check("%s → 403" % nm, c == 403, (c, (j.get("error") or {}).get("message")))
    c, payload = pm.req("GET", "/api/files/%s/1" % dx)
    check("скачивание файла закрытого документа → 403", c == 403, c)
    other.rpc("notif.list")
    check("отказы не изменили закрытый проект",
          next(x for x in other.state["projects"] if x["id"] == px)["name"] == "Закрытый проект смежного подразделения")
    check("отказы не изменили закрытую задачу",
          next(x for x in other.state["tasks"] if x["id"] == tx)["title"] == "Закрытая задача смежного проекта")
    adm.rpc("notif.list")
    sec = [e for e in adm.state["events"] if e["cat"] == "SECURITY" and "вне области доступа" in e["action"]]
    check("отказы по области доступа записаны в журнал SECURITY (сохраняются при откате)", len(sec) >= 3,
          [(e["action"], e["objId"]) for e in sec])
    check("в журнале отказов указан объект и инициатор",
          all(e["objId"] and e["user"] for e in sec), sec[:3])
    check("отказ по чужому документу зафиксирован", any(e["objId"] == px for e in sec), px)
    perm = [e for e in adm.state["events"] if e["cat"] == "SECURITY" and "недостаточно прав" in e["action"]]
    check("отказы по ролевой матрице записаны в журнал SECURITY", len(perm) >= 5, len(perm))

    print("== D. Назначение и отзыв доступа к проекту (ТТ-2 M14 §7) ==")
    c, j = pm.rpc("project.access", id=px, grants=[{"userId": "u3", "level": "view"}])
    check("РП не назначает доступ к чужому проекту", c == 403, c)
    c, j = adm.rpc("project.access", id=px)
    check("чтение назначений доступа", c == 200 and isinstance(j["result"]["grants"], list), j.get("error"))
    check("перечень уровней доступа — шесть", len(j["result"]["levels"]) == 6, j["result"]["levels"])
    c, j = adm.rpc("project.access", id=px, grants=[{"userId": "u3", "level": "unknown"}])
    check("неизвестный уровень доступа отклонён", c == 400, c)
    c, j = adm.rpc("project.access", id=px, grants=[{"userId": "u99", "level": "view"}])
    check("несуществующий пользователь отклонён", c == 400, c)
    c, j = adm.rpc("project.access", id=px, grants=[{"userId": "u3", "level": "view"},
                                                    {"userId": "u3", "level": "edit"}])
    check("повторное назначение отклонено", c == 400, c)
    c, j = adm.rpc("project.access", id=px, grants=[{"userId": "u3", "level": "view", "note": "Экспертиза"}])
    check("назначение «Просмотр» выдано", c == 200, j.get("error"))
    pm.rpc("notif.list")
    check("после назначения проект виден в состоянии", px in {x["id"] for x in pm.state["projects"]})
    check("после назначения задача видна в состоянии", tx in {x["id"] for x in pm.state["tasks"]})
    c, j = pm.rpc("project.update", id=px, name="Попытка правки с уровнем «Просмотр»")
    check("уровень «Просмотр» не даёт права изменения", c == 403, c)
    c, j = adm.rpc("project.access", id=px, grants=[{"userId": "u3", "level": "none"}])
    check("отзыв назначения выполнен", c == 200 and j["result"]["grants"] == [], j.get("error"))
    pm.rpc("notif.list")
    check("после отзыва проект снова скрыт", px not in {x["id"] for x in pm.state["projects"]})
    adm.rpc("notif.list")
    check("изменение доступа записано в журнал SECURITY",
          any(e["action"] == "Изменён доступ к проекту" for e in adm.state["events"]))

    print("== E. BUG-002: права на целевые связи задачи ==")
    c, j = pm.rpc("task.create", projectId="p1", title="Задача для проверки ACL", assignee="u5",
                  start=D(1), end=D(6), planHours=16, priority="Средний", initialStatus="В работе")
    tacl = (j.get("result") or {}).get("id")
    check("задача для испытаний ACL создана", c == 200 and bool(tacl), j.get("error"))
    base = {"id": tacl, "title": "Задача для проверки ACL", "projectId": "p1", "assignee": "u5",
            "start": D(1), "end": D(6), "planHours": 16, "priority": "Средний"}
    ex.rpc("notif.list")
    check("исполнитель видит свою задачу", tacl in ex.ids("tasks"))
    for field, val, nm in (("assignee", "u6", "смена исполнителя"), ("projectId", "p2", "перенос в другой проект"),
                           ("planHours", 99, "изменение плановых часов"), ("start", D(2), "изменение даты начала"),
                           ("end", D(20), "изменение срока"), ("priority", "Критический", "изменение приоритета"),
                           ("parent", "t1", "перепривязка родителя"),
                           ("deps", [{"id": "t1", "type": "FS", "lag": 0}], "изменение зависимостей")):
        p = dict(base); p[field] = val
        c, j = ex.rpc("task.update", p)
        check("исполнителю запрещена %s" % nm, c == 403, (c, (j.get("error") or {}).get("message")))
    c, j = ex.rpc("task.update", dict(base, desc="Уточнение хода работ исполнителем"))
    check("исполнитель уточняет описание своей задачи", c == 200, j.get("error"))
    pm.rpc("notif.list")
    t_now = next(x for x in pm.state["tasks"] if x["id"] == tacl)
    check("отказы не изменили постановку задачи",
          t_now["assignee"] == "u5" and t_now["projectId"] == "p1" and t_now["planHours"] == 16
          and t_now["priority"] == "Средний" and not t_now["deps"] and not t_now["parent"], t_now)
    c, j = pm.rpc("task.update", dict(base, projectId="p2"))
    check("РП не переносит задачу в чужой проект", c == 403, (c, (j.get("error") or {}).get("message")))
    c, j = pm.rpc("task.update", dict(base, assignee="u4"))
    check("назначение вне состава проекта отклонено", c == 400 and "не входит в состав проекта" in
          (j.get("error") or {}).get("message", ""), (c, j.get("error")))
    c, j = pm.rpc("task.update", dict(base, assignee="u6"))
    check("РП переназначает задачу внутри своего проекта", c == 200, j.get("error"))
    c, j = pm.rpc("task.update", dict(base, assignee="u5"))
    check("возврат исполнителя выполнен", c == 200, j.get("error"))
    c, j = pm2.rpc("task.update", dict(base, title="Правка чужой задачи"))
    check("другой РП не редактирует задачу чужого проекта", c == 403, c)
    # целостность иерархии
    c, j = pm.rpc("task.create", projectId="p3", title="Задача другого проекта", assignee="u6",
                  start=D(1), end=D(4), planHours=8, priority="Средний")
    tb = (j.get("result") or {}).get("id")
    c, j = pm.rpc("task.update", dict(base, parent=tb))
    check("родитель из другого проекта отклонён", c == 400, c)
    c, j = pm.rpc("task.update", dict(base, parent=tacl))
    check("задача не может быть родителем самой себя", c == 400, c)
    c, j = pm.rpc("task.create", projectId="p1", title="Подзадача", assignee="u5", parent=tacl,
                  start=D(2), end=D(5), planHours=8, priority="Средний")
    tchild = (j.get("result") or {}).get("id")
    check("подзадача создана", c == 200, j.get("error"))
    c, j = pm.rpc("task.update", dict(base, parent=tchild))
    check("циклическая иерархия запрещена", c == 400 and "Циклическая" in (j.get("error") or {}).get("message", ""),
          (c, j.get("error")))
    c, j = pm.rpc("task.create", projectId="p1", title="Вне проекта", assignee="u8",
                  start=D(1), end=D(4), planHours=8, priority="Средний")
    check("создание задачи с исполнителем вне проекта отклонено", c == 400, c)

    print("== F. BUG-003: трудозатраты ==")
    c, j = ex.rpc("time.create", taskId=tx, date=D(-1), hours=3, act="Разработка")
    check("часы на задачу закрытого проекта → 403", c == 403, c)
    c, j = ex2.rpc("time.create", taskId=tacl, date=D(-1), hours=3, act="Разработка")
    check("часы на чужую задачу своего проекта → 403", c == 403, (c, (j.get("error") or {}).get("message")))
    c, j = ex.rpc("time.create", taskId=tacl, date=D(-1), hours=3, act="Разработка")
    check("часы на свою задачу записаны", c == 200, j.get("error"))
    te = (j.get("result") or {}).get("id")
    c, j = ex.rpc("time.create", taskId=tacl, date=D(-1), hours=2, act="Разработка", userId="u6")
    check("списание часов за другого пользователя отклонено", c == 403, c)
    c, j = ex.rpc("time.update", id=te, taskId=tx)
    check("перенос записи на закрытую задачу → 403", c == 403, c)
    c, j = ex2.rpc("time.update", id=te, hours=5)
    check("изменение чужой записи трудозатрат → 403", c == 403, c)
    c, j = pm.rpc("time.update", id=te, hours=5)
    check("РП не изменяет чужую запись трудозатрат", c == 403, c)
    c, j = ex.rpc("time.update", id=te, hours=5)
    check("исполнитель изменяет свою запись", c == 200, j.get("error"))
    ex.rpc("notif.list")
    check("отказ не изменил запись", next(x for x in ex.state["time"] if x["id"] == te)["taskId"] == tacl)
    adm.rpc("notif.list")
    check("отказы по трудозатратам в журнале SECURITY",
          any(e["cat"] == "SECURITY" and "часы на чужую задачу" in e["action"] for e in adm.state["events"]))

    print("== G. BUG-004: политика паролей и первый вход ==")
    c, j = adm.rpc("admin.user.create", name="Тестовый Инженер", login="testeng", role="exec",
                   department="Конструкторская группа")
    check("учётная запись без пароля создаётся", c == 200, j.get("error"))
    temp = (j.get("result") or {}).get("temporary")
    check("выдан временный пароль", bool(temp) and len(temp) >= 12, temp)
    check("временный пароль содержит буквы и цифры",
          bool(temp) and any(ch.isdigit() for ch in temp) and any(ch.isalpha() for ch in temp))
    check("требуется смена при первом входе", (j.get("result") or {}).get("mustChange") is True)
    tu = Client()
    c, j = tu.login("testeng", temp)
    check("вход по временному паролю", c == 200, j.get("error"))
    check("состояние требует смены пароля", tu.state.get("mustChange") is True)
    c, j = tu.rpc("task.create", projectId="p1", title="x", assignee="u5", start=D(1), end=D(2),
                  planHours=1, priority="Средний")
    check("до смены пароля операции запрещены", c == 403 and j["error"]["code"] == "PASSWORD_CHANGE_REQUIRED",
          (c, j.get("error")))
    for pw, nm in (("short1", "короткий пароль"), ("abcdefghijklmnop", "пароль без цифр"),
                   ("1234567890123", "пароль без букв"), ("Password12345", "типовой пароль"),
                   ("testeng12345", "пароль содержит логин")):
        c, j = tu.rpc("auth.password", old=temp, new=pw)
        check("%s отклонён" % nm, c == 400 and j["error"]["code"] == "WEAK_PASSWORD", (c, j.get("error")))
    c, j = tu.rpc("auth.password", old=temp, new=temp)
    check("повторное использование текущего пароля отклонено", c == 400, c)
    c, j = tu.rpc("auth.password", old="неверный", new="Nvk-2026-k1")
    check("смена без верного текущего пароля отклонена", c == 400, c)
    c, j = tu.rpc("auth.password", old=temp, new="Tsteng-2026-k1")
    check("смена на стойкий пароль выполнена", c == 200, j.get("error"))
    tu2 = Client()
    c, j = tu2.login("testeng", "Tsteng-2026-k1")
    check("вход по новому паролю", c == 200 and not tu2.state.get("mustChange"), j.get("error"))
    c, j = tu2.rpc("notif.list")
    check("после смены пароля операции разрешены", c == 200, c)
    c, j = tu.login("testeng", temp)
    check("временный пароль больше не действует", c == 401, c)
    c, j = adm.rpc("admin.user.password", id="u7", password="12345")
    check("сброс на слабый пароль отклонён", c == 400, c)
    c, j = adm.rpc("admin.user.password", id="u7")
    check("сброс без пароля выдаёт временный", c == 200 and len((j["result"] or {}).get("temporary") or "") >= 12,
          j.get("error"))
    orlov = Client()
    c, j = orlov.login("orlov", "demo")
    check("старый пароль после сброса не действует", c == 401, c)

    print("== G2. История паролей, интервал смены, срок действия (ТТ-2 M14 §5.2) ==")
    c, j = adm.rpc("admin.securityPolicy", history=3, minIntervalMin=0)
    check("история паролей настроена", c == 200 and j["result"]["history"] == 3, j.get("error"))
    c, j = tu2.rpc("auth.password", old="Tsteng-2026-k1", new="Tsteng-2026-a1")
    check("смена пароля выполнена", c == 200, j.get("error"))
    c, j = tu2.rpc("auth.password", old="Tsteng-2026-a1", new="Tsteng-2026-b2")
    check("повторная смена пароля выполнена", c == 200, j.get("error"))
    c, j = tu2.rpc("auth.password", old="Tsteng-2026-b2", new="Tsteng-2026-k1")
    check("возврат к использованному паролю отклонён", c == 400 and j["error"]["code"] == "WEAK_PASSWORD",
          (c, j.get("error")))
    c, j = adm.rpc("admin.securityPolicy", minIntervalMin=60)
    check("минимальный интервал между сменами настроен", c == 200 and j["result"]["minIntervalMin"] == 60,
          j.get("error"))
    c, j = tu2.rpc("auth.password", old="Tsteng-2026-b2", new="Tsteng-2026-c3")
    check("смена раньше интервала отклонена", c == 400 and j["error"]["code"] == "PASSWORD_TOO_SOON",
          (c, j.get("error")))
    c, j = adm.rpc("admin.securityPolicy", minIntervalMin=0, history=5, maxAgeDays=90)
    check("срок действия пароля настроен", c == 200 and j["result"]["maxAgeDays"] == 90, j.get("error"))
    c, j = adm.rpc("admin.securityPolicy", maxAgeDays=400)
    check("срок действия свыше 365 дней отклонён", c == 400, c)
    c, j = adm.rpc("admin.securityPolicy", history=30)
    check("история свыше 24 паролей отклонена", c == 400, c)
    adm.rpc("admin.securityPolicy", maxAgeDays=0)
    adm.rpc("admin.reset")

    print("== H. Политика безопасности и рабочая конфигурация ==")
    pol = adm.res("admin.securityPolicy", {})
    check("минимальная длина пароля по умолчанию 12", pol["minLen"] == 12, pol)
    check("проверка сложности включена", pol["complex"] is True)
    c, j = adm.rpc("admin.securityPolicy", minLen=4)
    check("длина пароля меньше 8 отклонена", c == 400, c)
    c, j = adm.rpc("admin.securityPolicy", minLen=16)
    check("политика изменена на 16 символов", c == 200 and j["result"]["minLen"] == 16, j.get("error"))
    ex.rpc("notif.list")
    check("политика видна пользователю в состоянии", ex.state["settings"]["security"]["minLen"] == 16)
    c, j = ex.rpc("admin.securityPolicy", minLen=12)
    check("не-администратор не меняет политику", c == 403, c)
    adm.rpc("admin.securityPolicy", minLen=12)
    rep = adm.res("admin.security", {})
    codes = {x["code"] for x in rep["issues"]}
    check("аудит выявляет демо-учётные записи", "DEMO_CREDENTIALS" in codes, codes)
    check("аудит выявляет отсутствие HTTPS", "NO_TLS" in codes, codes)
    check("аудит выявляет типовой пароль СУБД", "DSN_WEAK" in codes, codes)
    check("аудит выявляет включённый демо-набор", "SEED" in codes, codes)
    check("в демо-профиле нарушения — предупреждения", rep["prod"] is False and rep["ok"] is True, rep["profile"])
    rep_prod = adm.res("admin.security", profile="prod")
    check("в рабочем профиле те же нарушения — ошибки", rep_prod["ok"] is False and len(rep_prod["errors"]) >= 3,
          rep_prod["errors"])
    c, j = ex.rpc("admin.security")
    check("аудит конфигурации доступен только администратору", c == 403, c)

    print("== I. Сессии (ТТ-2 M14 §5.1, §5.3) ==")
    sess = []
    for i in range(4):
        cl = Client(); cl.login("novikov")
        sess.append(cl)
    n_sess = None
    for cl in sess[:3]:
        c, j = cl.rpc("notif.list")
        if c == 401:
            n_sess = "expired"
    check("лимит одновременных сессий: старая сессия завершена", n_sess == "expired", n_sess)
    c, j = sess[3].rpc("notif.list")
    check("последняя сессия работает", c == 200, c)
    adm.rpc("admin.user.block", id="u7")
    orl = Client()
    c, j = orl.login("orlov")
    check("заблокированный пользователь не входит", c in (401, 403), c)
    adm.rpc("admin.user.block", id="u7")

    print("== I2. Журнал сессий и принудительное завершение (ТТ-2 M14 §5.1, §5.3) ==")
    jr = adm.res("admin.sessions", {})
    check("журнал сессий получен", bool(jr["sessions"]), jr)
    need = ("id", "userId", "login", "created", "lastSeen", "ip", "agent", "status", "closedAt", "reason")
    check("журнал содержит все поля §5.3", all(k in jr["sessions"][0] for k in need),
          list(jr["sessions"][0]))
    check("IP клиента в ЛВС зафиксирован", any(x["ip"] for x in jr["sessions"]))
    check("тип браузера зафиксирован", any(x["agent"] for x in jr["sessions"]))
    check("завершённые сессии хранятся с причиной",
          any(x["status"] == "closed" and x["reason"] for x in jr["sessions"]),
          [(x["status"], x["reason"]) for x in jr["sessions"]][:5])
    check("причины завершения соответствуют §5.3",
          {"Превышен лимит одновременных сессий"} <= {x["reason"] for x in jr["sessions"]},
          {x["reason"] for x in jr["sessions"]})
    c, j = head.rpc("admin.sessions")
    check("журнал сессий доступен только администратору", c == 403, c)
    victim = Client(); victim.login("kozlova")
    jr = adm.res("admin.sessions", status="active")
    row = next(x for x in jr["sessions"] if x["userId"] == "u6" and not x["mine"])
    c, j = adm.rpc("admin.session.close", id=row["id"])
    check("администратор завершает сессию принудительно", c == 200, j.get("error"))
    c, j = victim.rpc("notif.list")
    check("завершённая сессия больше не действует", c == 401, c)
    jr = adm.res("admin.sessions", status="closed")
    check("причина «Завершена администратором» записана",
          any(x["reason"] == "Завершена администратором" for x in jr["sessions"]))
    c, j = adm.rpc("admin.session.close", id="ffffffff")
    check("несуществующая сессия отклонена", c == 404, c)
    adm.rpc("notif.list")
    check("завершение сессии записано в журнал SECURITY",
          any(e["action"] == "Сессия завершена администратором" for e in adm.state["events"]))

    print("== J. Проверка модуля безопасности на рабочем профиле (автономно) ==")
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import importlib.util
    spec = importlib.util.spec_from_file_location("supip_sec", os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    good = {"host": "192.168.10.5", "port": "443", "dsn": "host=127.0.0.1 dbname=supip user=supip password=Xk7-qq-2026",
            "cert": "/etc/supip/cert.pem", "key": "/etc/supip/key.pem", "seed": "0", "profile": "prod"}
    r = srv.security_check(good, None, "prod")
    check("рабочая конфигурация без нарушений", r["ok"] and not r["issues"], r["issues"])
    bad = dict(good, cert="", key="", seed="1", dsn="host=127.0.0.1 dbname=supip user=supip password=supip")
    r = srv.security_check(bad, None, "prod")
    check("небезопасная конфигурация в prod отклоняется", not r["ok"] and len(r["errors"]) >= 3,
          [x["code"] for x in r["errors"]])
    r = srv.security_check(bad, None, "demo")
    check("в демо-профиле те же настройки — предупреждения", r["ok"] and len(r["issues"]) >= 3,
          [x["code"] for x in r["issues"]])
    check("пароль из перечня запрещённых отклоняется",
          _raises(srv, "Password12345", srv.SECURITY_DEF))
    check("стойкий пароль принимается", srv.check_password("Kuzn-2026-w9", srv.SECURITY_DEF) is True)
    check("сгенерированный пароль соответствует политике",
          all(srv.check_password(srv.gen_password(), srv.SECURITY_DEF) for _ in range(20)))
    check("срок действия пароля: 0 — не установлен",
          srv.password_expired({"pass_changed": 1}, dict(srv.SECURITY_DEF, maxAgeDays=0)) is False)
    check("срок действия пароля: истёк через 90 дней",
          srv.password_expired({"pass_changed": srv.now_ms() - 91 * srv.DAY * 1000},
                               dict(srv.SECURITY_DEF, maxAgeDays=90)) is True)
    check("срок действия пароля: действующий пароль",
          srv.password_expired({"pass_changed": srv.now_ms()}, dict(srv.SECURITY_DEF, maxAgeDays=90)) is False)
    check("тип браузера определяется без внешних служб",
          srv.browser_of("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0 Safari/537.36") == "Chrome 126",
          srv.browser_of("Mozilla/5.0 Chrome/126.0.0.0"))
    check("пароль, содержащий логин, отклоняется", _raises(srv, "Ivanov-2026-k1", srv.SECURITY_DEF, "ivanov"))

    adm.rpc("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    sys.exit(1 if fail else 0)


def _raises(srv, pw, pol, login=None):
    try:
        srv.check_password(pw, pol, login)
        return False
    except Exception:
        return True


if __name__ == "__main__":
    main()
