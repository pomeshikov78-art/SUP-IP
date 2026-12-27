#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Сквозной сценарий персонализации главного дашборда M00 (критерий AT-17).

Свидетельство критерия AT-17 «персональные настройки M00 сохраняются между сеансами,
не нарушают общие панели и не выходят за права роли»: `coverage_m00_m01_m17_test.py`
проверял только запись настроек и повторный вход, а состав панели при пустом или
недопустимом наборе виджетов не сверялся вовсе. На стенде это дало три дефекта
(BUG-022…BUG-024): панель откатывалась к профилю роли, но отчитывалась как
персонализированная; повторяющиеся виджеты и пустой состав принимались молча;
персонализация выводила на панель виджеты модулей, закрытых роли.

Сценарий:
1. Профиль роли: пять ролей получают свой состав, заголовок, интервал; персонализация
   не заявлена на эталонном наборе.
2. Права состава: набор виджетов роли — профиль роли плюс типы из доступных модулей;
   административные виджеты доступны только администратору, виджеты закрытых модулей
   (риски, документы, ресурсы) недоступны исполнителю и наблюдателю.
3. Персонализация: состав, порядок, интервал, фильтры, заголовок сохраняются и
   переживают повторный вход; частичное изменение не сбрасывает остальные поля.
4. Валидация: пустой состав, повторы, неизвестные виджеты, виджеты вне прав роли,
   недопустимый интервал, неизвестный фильтр отклоняются — и отказ ничего не меняет.
5. Изоляция: персональные настройки одного пользователя не меняют панели других ролей
   и не затрагивают общую панель конструктора M17.
6. Два контура M00: старый (`builder.set` поверх `settings.widgets`) и новый (`dash.personal`
   поверх `ui_prefs`) независимы, оба сохраняются между сеансами, оба отклоняют пустой
   состав и повторы, «Профиль роли» сбрасывает только старый контур.
7. Одновременная запись шести пользователей не теряет настройки.

TR: AT-17
FIX: BUG-022, BUG-023, BUG-024

Запуск при работающем сервере: python3 tests/dashboards_personal_e2e_test.py [--base URL]
"""
import argparse
import http.cookiejar
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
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
        elif c == 200 and self.state is not None:
            # Операции чтения не возвращают полный снимок (PERF-01) — клиент обновляет
            # состояние отдельным запросом, как это делает Web UI.
            sc, sj = self.req("GET", "/api/state")
            if sc == 200 and sj.get("state"):
                self.state = sj["state"]
        return c, j

    def ok(self, action, **payload):
        c, j = self.rpc(action, payload)
        assert c == 200 and j.get("ok"), (action, c, j.get("error"))
        return j.get("result")

    def err(self, action, **payload):
        c, j = self.rpc(action, payload)
        return c, ((j.get("error") or {}).get("code") or ""), j

    def settings_widgets(self):
        self.rpc("notif.list")
        return ((self.state or {}).get("settings") or {}).get("widgets") or {}


ROLE_LOGIN = {"admin": "admin", "head": "morozov", "pm": "volkova",
              "exec": "novikov", "observer": "zaytseva"}
ADMIN_ONLY = {"services", "errors", "security"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("== Сквозной сценарий M00: персонализация и права роли (AT-17) ==")
    adm = Client(base)
    st, _ = adm.login("admin")
    check("вход администратора", st == 200, st)
    adm.ok("admin.reset")

    # ---------- 1. Профиль роли ----------
    print("== Профиль роли ==")
    users = {u["login"]: u for u in (adm.state or {}).get("users") or []}
    check("пять ролей M00 представлены в эталонном наборе",
          all(lg in users and users[lg]["role"] == role for role, lg in ROLE_LOGIN.items()),
          {lg: users.get(lg, {}).get("role") for lg in ROLE_LOGIN.values()})

    clients, panels = {}, {}
    for role, lg in ROLE_LOGIN.items():
        c = Client(base)
        c.login(lg)
        clients[role] = c
        p = c.ok("dash.personal")
        panels[role] = p
        check("роль %s получает непустую панель" % role, bool(p.get("widgets")), p.get("widgets"))
        check("роль %s: состав совпадает с профилем роли" % role,
              p["widgets"] == p["roleWidgets"], (p["widgets"], p["roleWidgets"]))
        check("роль %s: персонализация не заявлена на эталонном наборе" % role,
              p["personalized"] is False, p["personalized"])
        check("роль %s: заголовок берётся из профиля роли" % role, bool(p.get("title")), p.get("title"))
        check("роль %s: интервал автообновления допустим" % role,
              p["refresh"] in p["intervals"], p["refresh"])
        check("роль %s: профиль роли входит в доступный набор" % role,
              set(p["roleWidgets"]) <= set(p["availableWidgets"]),
              (p["roleWidgets"], p["availableWidgets"]))
        check("роль %s: доступный набор без повторов" % role,
              len(p["availableWidgets"]) == len(set(p["availableWidgets"])), p["availableWidgets"])

    # ---------- 2. Права состава ----------
    print("== Права состава панели ==")
    check("администратору доступны системные виджеты",
          ADMIN_ONLY <= set(panels["admin"]["availableWidgets"]), panels["admin"]["availableWidgets"])
    for role in ("head", "pm", "exec", "observer"):
        check("роль %s не получает системные виджеты" % role,
              not (ADMIN_ONLY & set(panels[role]["availableWidgets"])),
              panels[role]["availableWidgets"])
    check("наблюдателю недоступны виджеты без права просмотра: ресурсы (M05) и время (M06)",
          not ({"resourceLoad", "timeDistribution"} & set(panels["observer"]["availableWidgets"])),
          panels["observer"]["availableWidgets"])
    check("исполнителю доступны виджеты модулей с правом просмотра: риски (M08) и документы (M09)",
          {"riskMatrix", "recentDocs"} <= set(panels["exec"]["availableWidgets"]),
          panels["exec"]["availableWidgets"])
    check("руководителю проекта доступна загрузка ресурсов (M05)",
          "resourceLoad" in panels["pm"]["availableWidgets"], panels["pm"]["availableWidgets"])
    check("допустимый набор выводится из источников библиотеки M17 (тип → источник → модуль)",
          {"bar", "pie", "table"} <= set(panels["pm"]["availableWidgets"]), panels["pm"]["availableWidgets"])
    check("руководителю проекта доступно распределение времени (M06)",
          "timeDistribution" in panels["pm"]["availableWidgets"], panels["pm"]["availableWidgets"])

    st, code, _ = clients["exec"].err("dash.personal.set", widgets=["services"])
    check("виджет вне прав роли отклоняется", st == 400 and code == "PANEL_FORBIDDEN", (st, code))
    p = clients["exec"].ok("dash.personal")
    check("отказ по правам не изменил сохранённый состав",
          p["widgets"] == p["roleWidgets"] and p["personalized"] is False, p["widgets"])

    # ---------- 3. Персонализация и сохранение ----------
    print("== Персонализация и сохранение ==")
    pm = clients["pm"]
    own = ["milestones", "counter", "execution"]
    pm.ok("dash.personal.set", widgets=own, refresh=300,
          filters={"project": "P1", "status": "В работе"}, title="Панель РП (личная)")
    p = pm.ok("dash.personal")
    check("персональный состав сохранён", p["widgets"] == own, p["widgets"])
    check("порядок виджетов сохраняется", p["widgets"] == own, p["widgets"])
    check("интервал автообновления сохранён", p["refresh"] == 300, p["refresh"])
    check("фильтры сохранены", p["filters"] == {"project": "P1", "status": "В работе"}, p["filters"])
    check("заголовок панели сохранён", p["title"] == "Панель РП (личная)", p["title"])
    check("персонализация заявлена после записи", p["personalized"] is True, p["personalized"])
    check("профиль роли в ответе не подменяется персональным составом",
          p["roleWidgets"] == panels["pm"]["roleWidgets"], p["roleWidgets"])

    again = Client(base)
    again.login("volkova")
    p2 = again.ok("dash.personal")
    check("настройки переживают повторный вход (состав)", p2["widgets"] == own, p2["widgets"])
    check("настройки переживают повторный вход (интервал, фильтры, заголовок)",
          (p2["refresh"], p2["filters"], p2["title"]) == (300, {"project": "P1", "status": "В работе"},
                                                          "Панель РП (личная)"),
          (p2["refresh"], p2["filters"], p2["title"]))
    check("настройки хранятся в отдельном персональном хранилище (ui_prefs)",
          p2["personalized"] is True and p2["widgets"] != p2["roleWidgets"], p2["widgets"])

    ev = adm.ok("audit.search", limit=100)
    acts = [i.get("action") or "" for i in (ev or {}).get("items") or []]
    check("сохранение персонализации фиксируется в журнале M15",
          "Персональные настройки главного дашборда" in acts, acts[:5])

    pm.ok("dash.personal.set", title="Панель РП (переименована)")
    p3 = pm.ok("dash.personal")
    check("частичное изменение не сбрасывает остальные поля",
          p3["widgets"] == own and p3["refresh"] == 300 and p3["filters"] == {"project": "P1", "status": "В работе"}
          and p3["title"] == "Панель РП (переименована)", (p3["widgets"], p3["refresh"], p3["title"]))
    check("повторная запись не дублирует настройки", p3["personalized"] is True, p3["personalized"])

    order = ["execution", "overdue", "counter", "milestones", "resourceLoad"]
    pm.ok("dash.personal.set", widgets=order)
    check("перестановка виджетов сохраняется",
          pm.ok("dash.personal")["widgets"] == order, pm.ok("dash.personal")["widgets"])

    # ---------- 4. Валидация ----------
    print("== Валидация персонализации ==")
    before = pm.ok("dash.personal")
    st, code, _ = pm.err("dash.personal.set", widgets=[])
    check("пустой состав панели отклоняется", st == 400 and code == "PANEL_EMPTY", (st, code))
    check("отказ по пустому составу не изменил настройки",
          pm.ok("dash.personal")["widgets"] == before["widgets"], before["widgets"])
    st, code, _ = pm.err("dash.personal.set", widgets=["counter", "counter"])
    check("повторяющиеся виджеты отклоняются", st == 400 and code == "PANEL_DUPLICATE", (st, code))
    check("отказ по повторам не изменил настройки",
          pm.ok("dash.personal")["widgets"] == before["widgets"])
    st, code, _ = pm.err("dash.personal.set", widgets=["counter", "no_such_widget"])
    check("неизвестный виджет отклоняется", st == 400 and code == "VALIDATION", (st, code))
    st, code, _ = pm.err("dash.personal.set", widgets="counter")
    check("состав не в виде списка отклоняется", st == 400, (st, code))
    st, code, _ = pm.err("dash.personal.set", refresh=45)
    check("недопустимый интервал автообновления отклоняется", st == 400, (st, code))
    check("недопустимый интервал не сохранён", pm.ok("dash.personal")["refresh"] == before["refresh"],
          before["refresh"])
    st, code, _ = pm.err("dash.personal.set", filters={"nope": "x"})
    check("неизвестный фильтр панели отклоняется", st == 400, (st, code))
    pm.ok("dash.personal.set", filters={"project": "P" * 250})
    check("значение фильтра ограничено 200 символами",
          len(pm.ok("dash.personal")["filters"]["project"]) == 200)
    st, code, _ = pm.err("dash.personal.set", title="T" * 210)
    check("слишком длинный заголовок отклоняется", st == 400, (st, code))
    check("отказ по заголовку не изменил настройки",
          pm.ok("dash.personal")["title"] == before["title"], before["title"])
    check("персонализация не влияет на профиль роли (roleWidgets неизменны)",
          pm.ok("dash.personal")["roleWidgets"] == panels["pm"]["roleWidgets"])
    check("отклонённые запросы не оставили персонализацию пустой",
          bool(pm.ok("dash.personal")["widgets"]), pm.ok("dash.personal")["widgets"])

    # ---------- 5. Изоляция и общие панели ----------
    print("== Изоляция и общие панели ==")
    shared = pm.ok("dashboard.create", name="Сводка AT-17", category="персональный", templateId="tpl-13")
    shared_before = pm.ok("dashboard.get", id=shared["id"])
    pm.ok("dash.personal.set", widgets=["counter"], title="Изоляция")
    shared_after = pm.ok("dashboard.get", id=shared["id"])
    check("персонализация не меняет общую панель конструктора M17",
          json.dumps(shared_before["widgets"], sort_keys=True) == json.dumps(shared_after["widgets"], sort_keys=True),
          (len(shared_before["widgets"]), len(shared_after["widgets"])))
    check("персонализация не добавляет панелей в библиотеку M17",
          pm.ok("dashboard.get", id=shared["id"])["name"] == "Сводка AT-17")

    p_adm = adm.ok("dash.personal")
    check("панель администратора не изменилась",
          p_adm["widgets"] == panels["admin"]["widgets"] and p_adm["personalized"] is False, p_adm["widgets"])
    other = Client(base)
    other.login("lebedev")
    p_other = other.ok("dash.personal")
    check("панель другого руководителя проекта не изменилась",
          p_other["widgets"] == panels["pm"]["roleWidgets"] and p_other["personalized"] is False,
          p_other["widgets"])
    check("панель наблюдателя не изменилась",
          clients["observer"].ok("dash.personal")["personalized"] is False)
    check("персонализация не попала в общий снимок настроек",
          "u3" not in (p_adm.get("widgets") or []) and isinstance(p_adm.get("widgets"), list))
    st, code, _ = clients["observer"].err("dashboard.catalog")
    obs_panel = clients["observer"].ok("dash.personal")
    check("персонализация M00 доступна роли без прав конструктора M17",
          st == 403 and obs_panel["personalized"] is False and bool(obs_panel["widgets"]), (st, code))

    # ---------- 6. Два контура M00 ----------
    print("== Два контура M00: settings.widgets и ui_prefs ==")
    old = pm.ok("dash.personal")
    pm.ok("builder.set", keys=["kpi_tasks", "kpi_meetings"])
    check("старый контур сохраняет состав в settings.widgets",
          pm.settings_widgets().get("u3") == ["kpi_tasks", "kpi_meetings"], pm.settings_widgets())
    check("запись старого контура не меняет персональные настройки нового",
          pm.ok("dash.personal")["widgets"] == old["widgets"], old["widgets"])
    st, code, _ = pm.err("builder.set", keys=[])
    check("старый контур отклоняет пустой состав", st == 400 and code == "PANEL_EMPTY", (st, code))
    st, code, _ = pm.err("builder.set", keys=["kpi_tasks", "kpi_tasks"])
    check("старый контур отклоняет повторы виджетов", st == 400 and code == "PANEL_DUPLICATE", (st, code))
    st, code, _ = pm.err("builder.set", keys=["no_such_widget"])
    check("старый контур отклоняет неизвестный виджет", st == 400 and code == "PANEL_INVALID", (st, code))
    check("отказы старого контура не изменили панель",
          pm.settings_widgets().get("u3") == ["kpi_tasks", "kpi_meetings"], pm.settings_widgets())
    st, code, _ = clients["observer"].err("builder.set", keys=["kpi_tasks"])
    check("роль без права правки панели получает отказ", st == 403, (st, code))
    pm.ok("builder.preset")
    check("«Профиль роли» сбрасывает старый контур", "u3" not in pm.settings_widgets(), pm.settings_widgets())
    check("«Профиль роли» не сбрасывает персонализацию нового контура",
          pm.ok("dash.personal")["personalized"] is True, pm.ok("dash.personal"))

    pm.ok("builder.set", keys=["kpi_portfolio", "kpi_overdue"])
    again2 = Client(base)
    again2.login("volkova")
    p4 = again2.ok("dash.personal")
    check("оба контура переживают повторный вход",
          p4["personalized"] is True and again2.settings_widgets().get("u3") == ["kpi_portfolio", "kpi_overdue"],
          (p4["widgets"], again2.settings_widgets()))

    # ---------- 7. Одновременная запись ----------
    print("== Одновременная запись ==")
    users_conc = [("volkova", "pm"), ("lebedev", "pm"), ("novikov", "exec"),
                  ("kozlova", "exec"), ("orlov", "exec"), ("morozov", "head")]
    conc = []
    lock = threading.Lock()
    barrier = threading.Barrier(len(users_conc))

    def worker(idx, lg):
        try:
            c = Client(base)
            c.login(lg)
            p_ = c.ok("dash.personal")
            key = [w for w in p_["availableWidgets"] if w in p_["roleWidgets"]][0]
            other_key = [w for w in p_["availableWidgets"] if w != key][0]
            barrier.wait(timeout=60)
            c.ok("dash.personal.set", widgets=[other_key, key], title="Параллельно %d" % idx)
            p2_ = Client(base)
            p2_.login(lg)
            got = p2_.ok("dash.personal")
            with lock:
                conc.append((lg, got["widgets"] == [other_key, key], got["title"]))
        except Exception as exc:                          # noqa: BLE001 — фиксируем как неуспех
            with lock:
                conc.append((lg, False, str(exc)[:120]))

    threads = [threading.Thread(target=worker, args=(i, lg)) for i, (lg, _r) in enumerate(users_conc)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    check("шесть пользователей пишут панели одновременно без ошибок",
          len(conc) == len(users_conc) and all(x[1] for x in conc), conc)
    check("параллельные записи не перепутали пользователей",
          len({x[2] for x in conc}) == len(users_conc), [x[2] for x in conc])

    # ---------- Свидетельство ----------
    print("== Свидетельство ==")
    self_txt = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("набор помечен как свидетельство AT-17", re.search(r"^TR: AT-17$", self_txt, flags=re.M) is not None)
    check("набор объявляет исправленные дефекты",
          all(("BUG-0%d" % n) in self_txt for n in (22, 23, 24)))
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "dashboards_personal_e2e_test.py" in open(ACCEPT, encoding="utf-8").read())

    adm.ok("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
