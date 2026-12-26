#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Сквозной сценарий конструктора дашбордов DASH-01…DASH-17 (критерий AT-16).

Свидетельство критерия AT-16 «DASH-01…DASH-17 пройдены; данные не раскрываются сверх прав»:
существующие наборы проверяли наличие экранов (`coverage_m00_m01_m17_test.py`) и отдельные
операции API (`builder_test.py`), но ни один не проходил путь панели целиком — от каталога
до диагностики — и не сверял выдачу с правами ролей на одном сценарии.

Сценарий:
1. Каталог (DASH-01) и главный экран (DASH-02): состав виджетов, источников и шаблонов,
   фильтрация каталога по правам роли; роли без доступа к M17 модуль закрыт.
2. Создание (DASH-03) из шаблона и с нуля, копирование; компоновка (DASH-04) с проверкой
   сетки 12 колонок, каталог виджетов (DASH-05) и настройки виджета (DASH-06).
3. Источник данных (DASH-07) и конструктор показателей (DASH-08): безопасное дерево
   агрегаций, ссылки на сохранённые показатели, циклы, размерности.
4. Фильтры (DASH-09) и предпросмотр (DASH-10) на живых данных проекта.
5. Публикация (DASH-11), управление доступом (DASH-12), шаблоны (DASH-13), версии (DASH-14),
   настройки обновления с кэшем (DASH-15), экспорт и печать (DASH-16), диагностика (DASH-17).
6. Права: чужая и неопубликованная панель не раскрывается (404), роль без прав M17 получает
   отказ даже при явном указании в ACL, проектная панель доступна только участникам проекта
   и обладателям портфеля; значения виджетов считаются по серверной проекции прав
   (задачи, журнал, расчёты видны только в своей области).

TR: AT-16
FIX: BUG-020, BUG-021

Запуск при работающем сервере: python3 tests/dashboards_e2e_test.py [--base URL]
"""
import argparse
import base64
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
ACCEPT = os.path.join(ROOT, "tools", "run_acceptance.py")
MARK = "AT16"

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


def D(off):
    import datetime
    return (datetime.date.today() + datetime.timedelta(days=off)).isoformat()


class Client:
    def __init__(self, base):
        self.base = base
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.state = None
        self.user = {}

    def req(self, method, path, data=None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        r = urllib.request.Request(self.base + path, data=body, method=method,
                                   headers={"Content-Type": "application/json"} if body else {})
        try:
            resp = self.op.open(r, timeout=180)
            return resp.getcode(), json.loads(resp.read())
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read())
            except Exception:
                return e.code, {}

    def login(self, login, password="demo"):
        c, j = self.req("POST", "/api/login", {"login": login, "password": password})
        self.state = j.get("state")
        me = (self.state or {}).get("me")
        self.user = {"id": me} if isinstance(me, str) else (me or {})
        return c, j

    def rpc(self, action, payload=None):
        c, j = self.req("POST", "/api/rpc", {"action": action, "payload": payload or {}})
        if j.get("state"):
            self.state = j["state"]
        return c, j

    def ok(self, action, **payload):
        c, j = self.rpc(action, payload)
        assert c == 200 and j.get("ok"), (action, c, j.get("error"))
        return j.get("result")

    def err(self, action, **payload):
        c, j = self.rpc(action, payload)
        return c, ((j.get("error") or {}).get("code") or ""), j


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("== Сквозной сценарий M17: DASH-01…17 и права доступа (AT-16) ==")
    adm = Client(base)
    st, _ = adm.login("admin")
    check("вход администратора", st == 200, st)
    adm.ok("admin.reset")
    pm = Client(base)          # u3 — руководитель проекта (M17: view/edit/approve/export)
    exe = Client(base)         # u5 — исполнитель, участник проекта P1
    guest = Client(base)       # u6 — исполнитель вне проекта P1
    head = Client(base)        # u2 — руководитель подразделения (портфель всех проектов)
    obs = Client(base)         # u8 — наблюдатель без прав M17
    for cl, lg in ((pm, "volkova"), (exe, "novikov"), (guest, "kozlova"), (head, "morozov"), (obs, "zaytseva")):
        c, _ = cl.login(lg)
        check("вход %s" % lg, c == 200, c)
    PM, EX, HEAD, OBS = pm.user["id"], exe.user["id"], head.user["id"], obs.user["id"]

    # ---------- Подготовка: два проекта, задачи и расчёт ----------
    p1 = pm.ok("project.create", name="M17 проект P1", code=MARK + "-P1", cat="внедрение", pm=PM,
               team=[PM, EX], start=D(-20), end=D(20), budgetHours=200, desc="Свидетельство AT-16")
    p2 = head.ok("project.create", name="M17 проект P2", code=MARK + "-P2", cat="внедрение", pm=HEAD,
                 team=[HEAD], start=D(-20), end=D(20), budgetHours=200, desc="Чужой проект для проверки прав")
    P1, P2 = p1["id"], p2["id"]
    pm.ok("task.create", projectId=P1, title=MARK + " задача P1", assignee=EX, start=D(-5), end=D(2),
          planHours=16, priority="Средний")
    head.ok("task.create", projectId=P2, title=MARK + " задача P2", assignee=HEAD, start=D(-5), end=D(2),
            planHours=8, priority="Средний")
    calc1 = pm.ok("calc.run", title=MARK + " расчёт P1", model="link", projectId=P1,
                  inputs={"f": 2400, "d": 30, "ptx": 30, "gtx": 32, "grx": 30, "lmisc": 2, "sens": -110})
    calc2 = head.ok("calc.run", title=MARK + " расчёт P2", model="link", projectId=P2,
                    inputs={"f": 2400, "d": 30, "ptx": 30, "gtx": 32, "grx": 30, "lmisc": 2, "sens": -110})
    check("подготовлены два проекта с задачами и расчётами",
          p1["id"] != p2["id"] and bool(calc1["id"]) and bool(calc2["id"]))

    # ---------- DASH-01: каталог ----------
    print("== DASH-01: каталог панелей, виджетов и источников ==")
    cat = adm.ok("dashboard.catalog")
    types = {w["type"] for w in cat["widgets"]}
    cats = {w["category"] for w in cat["widgets"]}
    check("DASH-01 каталог содержит 48 типов виджетов в 9 категориях", len(types) == 48 and len(cats) == 9,
          (len(types), len(cats)))
    check("DASH-01 каталог содержит 23 шаблона и 19 источников данных",
          len(cat["templates"]) == 23 and len(cat["sources"]) == 19,
          (len(cat["templates"]), len(cat["sources"])))
    check("DASH-01 каталог объявляет события M17 и допустимые интервалы",
          "dashboard.published" in cat["events"] and 300 in cat["intervals"])
    cat_exe = exe.ok("dashboard.catalog")
    check("DASH-01 каталог фильтруется по правам роли (исполнителю недоступны системные источники)",
          "services" not in {s["id"] for s in cat_exe["sources"]}
          and len(cat_exe["widgets"]) < len(cat["widgets"]),
          [s["id"] for s in cat_exe["sources"]])
    st, code, _ = obs.err("dashboard.catalog")
    check("DASH-01 роль без прав M17 каталог не получает", st == 403, (st, code))

    # ---------- DASH-03/13: создание и шаблоны ----------
    print("== DASH-03/13: создание панели и шаблоны ==")
    tpl = pm.ok("dashboard.create", name=MARK + " из шаблона", category="персональный", templateId="tpl-13")
    check("DASH-03 панель создаётся в статусе «Черновик» с владельцем",
          tpl["status"] == "Черновик" and tpl["owner"] == PM and tpl["publishedVersion"] == 0,
          (tpl["status"], tpl["owner"]))
    check("DASH-13 создание из шаблона разворачивает его виджеты",
          [w["type"] for w in tpl["widgets"]] == ["table"], [w["type"] for w in tpl["widgets"]])
    st, code, _ = pm.err("dashboard.create", name="", category="персональный")
    check("DASH-03 пустое наименование отклоняется", st == 400 and code == "BAD_DEFINITION", (st, code))
    st, code, _ = pm.err("dashboard.create", name=MARK + " плохой шаблон", category="персональный",
                         templateId="tpl-99")
    check("DASH-13 несуществующий шаблон отклоняется", st == 400, (st, code))
    st, code, _ = pm.err("dashboard.create", name=MARK + " плохая категория", category="нет-такой")
    check("DASH-03 неизвестная категория панели отклоняется", st == 400, (st, code))
    dup = pm.ok("dashboard.copy", id=tpl["id"])
    check("DASH-03 копия независима от оригинала",
          dup["id"] != tpl["id"] and dup["versions"] == [] and dup["publishedVersion"] == 0
          and dup["name"].endswith("копия"), dup["name"])

    # ---------- Рабочая панель проекта ----------
    dash = pm.ok("dashboard.create", name=MARK + " панель P1", category="проектный", scope="project",
                 visibility="project", projectId=P1)
    DID = dash["id"]
    check("DASH-03 проектная панель создаётся с привязкой к проекту",
          dash.get("projectId") == P1 and dash.get("visibility") == "project",
          (dash.get("projectId"), dash.get("visibility")))
    st, code, _ = pm.err("dashboard.create", name=MARK + " без проекта", category="проектный",
                         visibility="project")
    check("DASH-03 проектная видимость без проекта отклоняется", st == 400, (st, code))

    # ---------- DASH-04/05/06: компоновка, виджеты, настройки ----------
    print("== DASH-04/05/06: компоновка и настройка виджетов ==")
    w1 = pm.ok("dashboard.widget", id=DID, op="add", type="counter", title="Задачи проекта", source="tasks")
    W1 = w1["widgets"][-1]["id"]
    w2 = pm.ok("dashboard.widget", id=DID, op="add", type="bar", title="Расчёты проекта", source="calcs")
    W2 = w2["widgets"][-1]["id"]
    check("DASH-04 виджеты добавляются в сетку", len(w2["widgets"]) == 2, len(w2["widgets"]))
    widths = [pm.ok("dashboard.widget", id=DID, op="update", widgetId=W1, w=w)["widgets"][0]["w"]
              for w in (3, 4, 6, 8, 12)]
    check("DASH-04 ширина виджета 3/4/6/8/12 колонок принимается", widths == [3, 4, 6, 8, 12], widths)
    st, code, _ = pm.err("dashboard.widget", id=DID, op="update", widgetId=W1, w=5)
    check("DASH-04 ширина вне сетки отклоняется", st == 400, (st, code))
    st, code, _ = pm.err("dashboard.widget", id=DID, op="update", widgetId=W1, w=12, x=1)
    check("DASH-04 позиция за границей сетки отклоняется", st == 400, (st, code))
    moved = pm.ok("dashboard.widget", id=DID, op="move", widgetId=W2, index=0)
    check("DASH-04 порядок виджетов меняется", moved["widgets"][0]["id"] == W2, [x["id"] for x in moved["widgets"]])
    st, code, _ = pm.err("dashboard.widget", id=DID, op="add", type="несуществующий")
    check("DASH-05 неизвестный тип виджета отклоняется", st == 400, (st, code))
    st, code, _ = pm.err("dashboard.widget", id=DID, op="update", widgetId=W1, direction="вверх")
    check("DASH-06 недопустимое направление оценки отклоняется", st == 400, (st, code))
    tuned = pm.ok("dashboard.widget", id=DID, op="update", widgetId=W1, title="Задачи P1",
                  description="Задачи проекта P1", hidden=False,
                  thresholds=[{"from": 0, "to": 5, "color": "red"}],
                  display={"precision": 0, "limit": 20, "columns": ["id", "title", "status"]})
    tw = next(x for x in tuned["widgets"] if x["id"] == W1)
    check("DASH-06 настройки виджета (заголовок, пороги, отображение) сохраняются",
          tw["title"] == "Задачи P1" and tw["thresholds"] == [{"from": 0, "to": 5, "color": "red"}]
          and tw["display"]["limit"] == 20, (tw["title"], tw["display"]["limit"]))

    # ---------- DASH-07: источник данных ----------
    print("== DASH-07: источник данных и его права ==")
    switched = pm.ok("dashboard.widget", id=DID, op="update", widgetId=W2, source="projects",
                     title="Проекты в работе")
    check("DASH-07 источник данных виджета меняется",
          next(x for x in switched["widgets"] if x["id"] == W2)["source"] == "projects")
    st, code, _ = pm.err("dashboard.widget", id=DID, op="add", type="counter", source="users; DROP TABLE users")
    check("DASH-07 посторонний источник (SQL) отклоняется", st == 400, (st, code))
    pm.ok("dashboard.access", id=DID, visibility="project",
          acl={"publishers": [PM], "viewers": [OBS]})
    pm.ok("dashboard.widget", id=DID, op="add", type="services", title="Сервисы", source="services")
    st, code, _ = pm.err("dashboard.publish", id=DID)
    check("DASH-07 публикация с источником вне прав роли отклоняется", st == 403, (st, code))
    left = pm.ok("dashboard.diagnostics", id=DID)
    services = next(x for x in left if x["title"] == "Сервисы")
    check("DASH-17 диагностика показывает отказ по источнику как ошибку виджета",
          services["status"] == "Нет доступа" and services.get("code") == "FORBIDDEN",
          (services["status"], services.get("code")))
    pm.ok("dashboard.widget", id=DID, op="remove", widgetId=services["id"])

    # ---------- DASH-08: конструктор показателей ----------
    print("== DASH-08: конструктор показателей ==")
    m_count = pm.ok("metric.save", name=MARK + " число задач", source="tasks", unit="объекты",
                    definition={"op": "count", "field": "id", "unit": "объекты"})
    m_share = pm.ok("metric.save", name=MARK + " доля от плана", source="tasks", unit="%",
                    definition={"op": "percent", "left": {"op": "metric", "id": m_count["id"]},
                                "right": {"op": "number", "value": 10}, "leftUnit": "%", "rightUnit": "%"})
    val = pm.ok("metric.evaluate", id=m_share["id"])
    check("DASH-08 показатель-ссылка считается на серверных данных",
          m_share["version"] == 1 and isinstance(val["value"], (int, float)) and val["count"] >= 1, val)
    st, code, _ = pm.err("metric.save", name=MARK + " цикл", source="tasks", id=m_share["id"],
                         definition={"op": "metric", "id": m_share["id"]})
    check("DASH-08 циклическая зависимость показателей отклоняется", code == "METRIC_CYCLE", (st, code))
    st, code, _ = pm.err("metric.save", name=MARK + " размерности", source="tasks",
                         definition={"op": "difference", "left": {"op": "number", "value": 10},
                                     "right": {"op": "number", "value": 2}, "leftUnit": "ч", "rightUnit": "%"})
    check("DASH-08 несовместимые размерности отклоняются", code == "UNIT_MISMATCH", (st, code))
    st, code, _ = pm.err("metric.save", name=MARK + " неизвестный", source="tasks",
                         definition={"op": "metric", "id": "met_nope"})
    check("DASH-08 ссылка на недоступный показатель отклоняется", st == 400, (st, code))
    adm_metric = adm.ok("metric.save", name=MARK + " показатель администратора", source="tasks",
                        definition={"op": "count", "field": "id", "unit": "объекты"})
    st, code, _ = pm.err("metric.evaluate", id=adm_metric["id"])
    check("DASH-08 чужой приватный показатель не раскрывается другой роли", st == 404, (st, code))

    # ---------- DASH-09/10: фильтры и предпросмотр ----------
    print("== DASH-09/10: фильтры и предпросмотр ==")
    pm.ok("dashboard.access", id=DID, visibility="project",
          acl={"publishers": [PM], "viewers": [OBS]})
    pm.ok("dashboard.widget", id=DID, op="update", widgetId=W1, source="tasks")
    prev = pm.ok("dashboard.preview", id=DID, preview=True, filters={"project": P1})
    task_w = next(x for x in prev["widgets"] if x["id"] == W1)
    check("DASH-09 фильтр по проекту ограничивает строки виджета",
          task_w["status"] == "Данные получены" and task_w["count"] >= 1
          and all(r.get("status") for r in task_w["rows"]), (task_w["status"], task_w["count"]))
    check("DASH-09 фильтр попадает в результат предпросмотра", prev["filters"].get("project") == P1,
          prev["filters"])
    st, code, _ = pm.err("dashboard.preview", id=DID, filters={"нет-такого": 1})
    check("DASH-09 неизвестный фильтр отклоняется", st == 400, (st, code))
    before = pm.ok("dashboard.get", id=DID)
    pm.ok("dashboard.preview", id=DID, preview=True)
    after = pm.ok("dashboard.get", id=DID)
    check("DASH-10 предпросмотр не меняет определение панели",
          before["definitionVersion"] == after["definitionVersion"] and after["status"] == "Черновик",
          (before["definitionVersion"], after["definitionVersion"]))
    check("DASH-10 предпросмотр отдаёт значения и состояние каждого виджета",
          all(x["status"] in ("Данные получены", "Нет данных", "Нет доступа") for x in prev["widgets"])
          and all("durationMs" in x for x in prev["widgets"]), [x["status"] for x in prev["widgets"]])

    # ---------- DASH-11/12: публикация и доступ ----------
    print("== DASH-11/12: публикация и управление доступом ==")
    empty = pm.ok("dashboard.create", name=MARK + " пустая", category="персональный")
    pm.ok("dashboard.access", id=empty["id"], visibility="private", acl={"publishers": [PM]})
    st, code, _ = pm.err("dashboard.publish", id=empty["id"])
    check("DASH-11 пустая панель не публикуется", st == 400, (st, code))
    nopub = pm.ok("dashboard.create", name=MARK + " без публикатора", category="персональный")
    pm.ok("dashboard.widget", id=nopub["id"], op="add", type="counter", source="tasks")
    st, code, _ = pm.err("dashboard.publish", id=nopub["id"])
    check("DASH-11 публикация без назначенного публикатора отклоняется", st == 403, (st, code))
    pub1 = pm.ok("dashboard.publish", id=DID, note="Первая редакция")
    check("DASH-11 публикация создаёт неизменяемую версию",
          pub1["status"] == "Опубликован" and pub1["publishedVersion"] == 1
          and len(pub1["versions"]) == 1 and not pub1["hasDraft"],
          (pub1["status"], pub1["publishedVersion"]))
    main_state = [x for x in (pm.state or {}).get("dashboards") or []]
    check("DASH-02 главный экран получает опубликованную панель из снимка данных клиента",
          any(x["id"] == DID and x.get("status") == "Опубликован" and x.get("widgets") for x in main_state),
          [(x.get("name"), x.get("status")) for x in main_state])
    check("DASH-02 снимок данных несёт каталог виджетов, источников и шаблонов для главного экрана",
          {"widgets", "sources", "templates"} <= set((pm.state or {}).get("dashboardCatalog") or {}),
          sorted((pm.state or {}).get("dashboardCatalog") or {}))
    draft = pm.ok("dashboard.widget", id=DID, op="add", type="counter", title="Риски P1", source="risks")
    viewer = exe.ok("dashboard.get", id=DID)
    check("DASH-12 участник проекта видит опубликованную редакцию, а не черновик",
          len(viewer["widgets"]) == len(pub1["versions"][0]["widgets"]) == len(draft["widgets"]) - 1
          and viewer.get("status") == "Опубликован", (len(viewer["widgets"]), len(draft["widgets"])))
    check("DASH-12 черновик не раскрыт зрителю", viewer.get("hasDraft") is True, viewer.get("hasDraft"))
    st, code, _ = guest.err("dashboard.get", id=DID)
    check("DASH-12 посторонний не видит проектную панель", st == 404 and code == "NOT_FOUND", (st, code))
    st, code, _ = guest.err("dashboard.preview", id=DID)
    check("DASH-12 посторонний не получает и данные предпросмотра", st == 404, (st, code))
    head_view = head.ok("dashboard.get", id=DID)
    check("DASH-12 руководитель подразделения видит проектную панель по портфелю",
          head_view["id"] == DID)
    st, code, _ = obs.err("dashboard.get", id=DID)
    check("DASH-12 роль без прав M17 не получает панель даже при явном указании в ACL", st == 403, (st, code))
    st, code, _ = pm.err("dashboard.access", id=DID, visibility="system")
    check("DASH-12 общесистемная видимость доступна только администратору", st == 403, (st, code))
    st, code, _ = exe.err("dashboard.access", id=DID, visibility="project", acl={"viewers": [EX]})
    check("DASH-12 изменение доступа требует прав редактора", st in (403, 404), (st, code))

    # ---------- DASH-14: версии ----------
    print("== DASH-14: версии панели ==")
    pub2 = pm.ok("dashboard.publish", id=DID, note="Вторая редакция")
    vers = pm.ok("dashboard.versions", id=DID)
    check("DASH-14 публикация создаёт следующую версию",
          pub2["publishedVersion"] == 2 and [v["version"] for v in vers] == [1, 2],
          [v["version"] for v in vers])
    restored = pm.ok("dashboard.restore", id=DID, version=1)
    check("DASH-14 восстановление версии создаёт черновик из неё",
          len(restored["widgets"]) == len(vers[0]["widgets"]) and restored["status"] == "Черновик",
          (len(restored["widgets"]), restored["status"]))
    check("DASH-14 восстановление не меняет опубликованную версию",
          restored["publishedVersion"] == 2, restored["publishedVersion"])
    viewer2 = exe.ok("dashboard.get", id=DID)
    check("DASH-14 зритель продолжает получать опубликованную редакцию",
          len(viewer2["widgets"]) == len(vers[1]["widgets"]), (len(viewer2["widgets"]), len(vers[1]["widgets"])))
    st, code, _ = pm.err("dashboard.restore", id=DID, version=99)
    check("DASH-14 несуществующая версия не восстанавливается", st == 404, (st, code))

    # ---------- DASH-15: обновление и кэш ----------
    print("== DASH-15: настройки обновления ==")
    st, code, _ = pm.err("dashboard.save", id=DID, refresh={"mode": "periodic", "interval": 45})
    check("DASH-15 интервал вне серверной политики отклоняется", st == 400, (st, code))
    saved = pm.ok("dashboard.save", id=DID, refresh={"mode": "periodic", "interval": 300})
    check("DASH-15 допустимый интервал обновления сохраняется",
          saved["refresh"] == {"mode": "periodic", "interval": 300}, saved["refresh"])
    r1 = pm.ok("dashboard.refresh", id=DID)
    r2 = pm.ok("dashboard.refresh", id=DID)
    check("DASH-15 обновление отдаёт данные, повторный вызов работает из кэша",
          r1.get("cache") == "miss" and r2.get("cache") == "hit", (r1.get("cache"), r2.get("cache")))

    # ---------- DASH-16: экспорт и печать ----------
    print("== DASH-16: экспорт и печать ==")
    html = pm.ok("dashboard.export", id=DID, format="html", filters={"project": P1})
    csv_out = pm.ok("dashboard.export", id=DID, format="csv", filters={"project": P1})
    pdf_out = pm.ok("dashboard.export", id=DID, format="pdf", filters={"project": P1})
    csv_txt = base64.b64decode(csv_out["base64"]).decode("utf-8", "replace")
    check("DASH-16 экспорт формируется в HTML, CSV и PDF",
          b"<" in base64.b64decode(html["base64"])[:200]
          and "Задачи P1" in csv_txt
          and base64.b64decode(pdf_out["base64"])[:5] == b"%PDF-",
          (html["name"], csv_out["name"], pdf_out["name"]))
    only = pm.ok("dashboard.export", id=DID, format="csv", widgetIds=[W1], filters={"project": P1})
    only_txt = base64.b64decode(only["base64"]).decode("utf-8", "replace")
    check("DASH-16 экспорт выбранных виджетов содержит только их",
          "Задачи P1" in only_txt and "Проекты в работе" not in only_txt, only_txt[:120])
    st, code, _ = pm.err("dashboard.export", id=DID, format="docx")
    check("DASH-16 неподдерживаемый формат экспорта отклоняется", st == 400, (st, code))
    st, code, _ = guest.err("dashboard.export", id=DID, format="csv")
    check("DASH-16 посторонний не выгружает панель", st == 404, (st, code))
    st, code, _ = obs.err("dashboard.export", id=DID, format="csv")
    check("DASH-16 роль без прав M17 не выгружает панель", st == 403, (st, code))

    # ---------- DASH-17: диагностика ----------
    print("== DASH-17: диагностика виджетов ==")
    diag = pm.ok("dashboard.diagnostics", id=DID)
    check("DASH-17 диагностика показывает состояние каждого виджета",
          len(diag) == len(pm.ok("dashboard.get", id=DID)["widgets"])
          and all("durationMs" in x and "status" in x for x in diag), len(diag))
    st, code, _ = exe.err("dashboard.diagnostics", id=DID)
    check("DASH-17 диагностика доступна только редактору панели", st == 403, (st, code))

    # ---------- Права: данные не раскрываются сверх прав ----------
    print("== AT-16: данные не раскрываются сверх прав ==")
    sysd = adm.ok("dashboard.create", name=MARK + " системная панель", category="технический",
                  scope="management", visibility="system")
    for typ, src, title in (("counter", "tasks", "Задачи"), ("counter", "events", "Журнал"),
                            ("counter", "calcs", "Расчёты")):
        adm.ok("dashboard.widget", id=sysd["id"], op="add", type=typ, title=title, source=src,
               display={"precision": 0, "limit": 50, "columns": ["id", "title", "status"]})
    adm.ok("dashboard.publish", id=sysd["id"])
    a_prev = adm.ok("dashboard.preview", id=sysd["id"], preview=True)
    e_prev = exe.ok("dashboard.preview", id=sysd["id"], preview=True)
    aw = {x["title"]: x for x in a_prev["widgets"]}
    ew = {x["title"]: x for x in e_prev["widgets"]}
    check("AT-16 значения виджетов считаются по серверной проекции прав",
          aw["Задачи"]["count"] > ew["Задачи"]["count"], (aw["Задачи"]["count"], ew["Задачи"]["count"]))
    check("AT-16 журнал не раскрывается роли без права на журнал",
          ew["Журнал"]["status"] == "Нет доступа" and ew["Журнал"]["code"] == "FORBIDDEN",
          (ew["Журнал"]["status"], ew["Журнал"].get("code")))
    check("AT-16 расчёты видны только в своей области доступа",
          aw["Расчёты"]["count"] > ew["Расчёты"]["count"]
          and any(str(r.get("title")) == MARK + " расчёт P2" for r in aw["Расчёты"]["rows"])
          and all(str(r.get("title")) != MARK + " расчёт P2" for r in ew["Расчёты"]["rows"]),
          (aw["Расчёты"]["count"], ew["Расчёты"]["count"]))
    rows_titles = json.dumps(e_prev, ensure_ascii=False)
    check("AT-16 в данных виджетов нет объектов чужого проекта",
          MARK + " задача P2" not in rows_titles and MARK + " расчёт P2" not in rows_titles)
    pm.ok("dashboard.publish", id=DID, note="Редакция для проверки удаления")
    st, code, _ = adm.err("dashboard.delete", id=DID)
    check("AT-16 удаление общей опубликованной панели требует подтверждения", st == 409 and code == "NEED_CONFIRM",
          (st, code))
    for act in ("dashboard.refresh", "dashboard.favorite", "dashboard.versions"):
        st, code, _ = obs.err(act, id=sysd["id"])
        check("AT-16 роль без прав M17 не выполняет %s" % act, st == 403, (st, code))
    for act, payload in (("metric.catalog", {}), ("metric.list", {}),
                         ("metric.evaluate", {"id": m_count["id"]})):
        c, j = obs.rpc(act, payload)
        check("AT-16 роль без прав M17 не выполняет %s" % act, c == 403, (c, (j.get("error") or {}).get("code")))

    # ---------- Журнал M15 ----------
    print("== M15: события конструктора ==")
    ev = adm.ok("audit.search", module="builder", limit=200)
    actions = " · ".join((e.get("action") or "") for e in ev.get("items") or [])
    check("DASH-11 публикация и доступ фиксируются в журнале M15",
          "Сохранён черновик панели" in actions and "Изменён статус публикации" in actions
          and "Изменён доступ к черновику панели" in actions, actions[:160])
    check("DASH-17 события конструктора содержат идентификаторы событий",
          any((e.get("details") or {}).get("event") == "dashboard.published" for e in ev.get("items") or []))

    # ---------- Свидетельство ----------
    print("== Свидетельство ==")
    self_txt = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("набор помечен как свидетельство AT-16", re.search(r"^TR: AT-16$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "dashboards_e2e_test.py" in open(ACCEPT, encoding="utf-8").read())

    adm.ok("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
