#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания контроля исполнения поручений MTG-15 (ТТ-2 §18.1–18.5).
Запуск при работающем сервере:  python3 tests/escalation_test.py --base http://127.0.0.1:8000
Проверяется: семь представлений экрана контроля (§18.1), контрольная таблица из десяти столбцов (§18.2),
шесть индикаторов состояния срока и настраиваемый порог предупреждения 3/5/7 дней (§18.3), восемь
контрольных правил (§18.4), четыре настраиваемых уровня эскалации с задержкой подъёма, автоматическая
и ручная эскалация, неизменность ответственного и срока при эскалации (§18.5), права и аудит.
В начале и в конце испытаний восстанавливается эталонный набор (admin.reset).
Только стандартная библиотека Python.
TR: MTG-15
"""
import argparse, datetime, json, sys, urllib.request, urllib.error, http.cookiejar

BASE = "http://127.0.0.1:8000"
ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1; print("  ok  " + name)
    else: fail += 1; print("  FAIL " + name + ("  " + str(extra) if extra else ""))

def D(off):
    return (datetime.date.today() + datetime.timedelta(days=off)).isoformat()

class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.state = None
    def req(self, method, path, data=None, raw=False):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        r = urllib.request.Request(BASE + path, data=body, method=method,
                                   headers={"Content-Type": "application/json"} if body else {})
        try:
            resp = self.op.open(r, timeout=120)
            payload = resp.read()
            return resp.getcode(), (payload if raw else json.loads(payload))
        except urllib.error.HTTPError as e:
            payload = e.read()
            try: return e.code, json.loads(payload)
            except Exception: return e.code, {}
    def login(self, login, password="demo"):
        c, j = self.req("POST", "/api/login", {"login": login, "password": password})
        self.state = j.get("state")
        return c, j
    def rpc(self, action, payload=None):
        c, j = self.req("POST", "/api/rpc", {"action": action, "payload": payload or {}})
        if j.get("state"): self.state = j["state"]
        elif c == 200 and self.state is not None:
            # Этап 3: операции чтения не возвращают полный снимок (PERF-01) —
            # клиент обновляет состояние отдельным запросом, как это делает Web UI.
            sc, sj = self.req("GET", "/api/state")
            if sc == 200 and sj.get("state"): self.state = sj["state"]
        return c, j
    def res(self, action, payload=None):
        return self.rpc(action, payload)[1].get("result")
    def err(self, action, payload=None):
        return (self.rpc(action, payload)[1].get("error") or {}).get("message", "")

def ctl(cl, **f):
    return cl.res("directive.control", f) or {}

def row(cl, tid, view="all"):
    return next((x for x in ctl(cl, view=view).get("rows", []) if x["id"] == tid), {})

def esc(cl, tid):
    return cl.res("directive.escalation.get", {"id": tid}) or {}

def task(cl, tid):
    cl.rpc("notif.list")
    return next((t for t in (cl.state or {}).get("tasks", []) if t["id"] == tid), {})

def notifs(cl, type_, obj_id=None):
    cl.rpc("notif.list")
    return [n for n in cl.state["notifications"] if n["type"] == type_ and (obj_id is None or n["obj_id"] == obj_id)]

def events_of(cl):
    cl.rpc("notif.list")
    out = set()
    for e in (cl.state or {}).get("events", []):
        d = e.get("details") or {}
        if d.get("event"): out.add(d["event"])
        for k in d.get("events") or []: out.add(k)
    return out

VIEWS18 = ["all", "mine", "overdue", "soon", "review", "returned", "closed"]
COLS18 = ["Поручение", "Проект", "Ответственный", "Срок", "Остаток дней", "Состояние", "Прогресс",
          "Последнее обновление", "Проверяющий", "Замечания"]
IND18 = ["ok", "soon", "overdue", "review", "returned", "paused"]
RULES18 = ["remind", "dueCheck", "overdueEvent", "notifyAssignee", "escalate", "reviewNotOnlyDue",
           "returnReason", "closeConfirm"]
LEVELS18 = ["assignee", "supervisor", "pm", "head"]

def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")

    adm = Client(); c, j = adm.login("admin")
    check("вход администратора", c == 200 and j.get("ok"), c)
    c, j = adm.rpc("admin.reset")
    check("подготовка эталонного набора", c == 200 and j.get("ok"), j.get("error"))

    head = Client(); head.login("morozov")   # u2 — руководитель подразделения, председатель
    pm = Client(); pm.login("volkova")       # u3 — руководитель проекта П-2026-01
    exe = Client(); exe.login("novikov")     # u5 — исполнитель
    co = Client(); co.login("kozlova")       # u6 — второй исполнитель
    obs = Client(); obs.login("zaytseva")    # u8 — наблюдатель

    print("== Подготовка поручений для контроля исполнения (§18) ==")
    c, j = adm.rpc("meeting.create", {"title": "Испытания контроля исполнения MTG-15", "type": "Оперативное",
                                      "date": D(0), "time": "09:00", "chair": "u2", "secretary": "u3",
                                      "attendees": ["u5", "u6"], "projects": ["p1"]})
    mid = (j.get("result") or {}).get("id")
    check("испытательное совещание создано", c == 200 and bool(mid), j.get("error"))
    adm.rpc("meeting.agenda.add", {"id": mid, "title": "Контроль исполнения поручений", "reporter": "u3"})
    def mk(text, resp, due, **kw):
        c, j = adm.rpc("meeting.decision.add", dict(id=mid, text=text, resp=resp, due=due, agendaN=1,
                                                    createTask=True, **kw))
        d = (j.get("result") or {}).get("decisions", [{}])[-1]
        return (d.get("taskIds") or [None])[0]
    tSoon = mk("Подготовить сводку по этапу", "u5", D(2), coassignees=["u6"])
    tDue = mk("Передать протокол измерений", "u5", D(0))
    tOd1 = mk("Уточнить ведомость покупных", "u5", D(-1))
    tOd3 = mk("Согласовать перечень оборудования", "u6", D(-3))
    tOd7 = mk("Выдать исходные данные по стенду", "u5", D(-7))
    tOd14 = mk("Подготовить расчёт запаса помехоустойчивости", "u6", D(-14))
    tFar = mk("Проработать вариант компоновки", "u6", D(20))
    tWarn = mk("Подготовить справку по режимам работы", "u6", D(6))
    tRev = mk("Оформить комплект отчётности", "u5", D(5))
    tRet = mk("Подготовить программу испытаний", "u5", D(5))
    tPause = mk("Собрать макет узла крепления", "u5", D(5))
    tDone = mk("Передать копию акта в дело", "u6", D(5))
    check("двенадцать испытательных поручений созданы",
          all([tSoon, tDue, tOd1, tOd3, tOd7, tOd14, tFar, tWarn, tRev, tRet, tPause, tDone]))
    sub = {"result": "Комплект подготовлен", "factDate": D(0), "comment": "Материалы приложены к поручению"}
    exe.rpc("directive.submit", dict(id=tRev, **sub))
    exe.rpc("directive.submit", dict(id=tRet, **sub))
    c, j = head.rpc("directive.review", {"id": tRet, "verdict": "На доработку",
                                         "comment": "Нет раздела по режимам испытаний"})
    check("поручение возвращено на доработку с причиной", c == 200 and j.get("ok"), j.get("error"))
    c, j = exe.rpc("directive.pause", {"id": tPause, "reason": "Ожидается поставка комплектующих"})
    check("поручение приостановлено с основанием", c == 200 and j.get("ok"), j.get("error"))
    co.rpc("directive.submit", dict(id=tDone, **sub))
    c, j = head.rpc("directive.review", {"id": tDone, "verdict": "Принято", "comment": "Соответствует критериям"})
    check("результат одного поручения принят", c == 200 and j.get("ok"), j.get("error"))
    c, j = head.rpc("directive.close", {"id": tDone, "comment": "Акт передан в дело"})
    check("поручение закрыто подтверждением результата", c == 200 and j.get("ok"), j.get("error"))

    print("== §18.1. Представления экрана контроля ==")
    r = ctl(adm)
    check("экран контроля исполнения доступен", "rows" in r and "views" in r and "indicators" in r)
    keys = [v["key"] for v in r.get("views", [])]
    check("семь представлений ТЗ §18.1 присутствуют", all(k in keys for k in VIEWS18), keys)
    check("дополнительно представление отклонений", "issues" in keys, keys)
    check("наименования представлений на русском",
          dict((v["key"], v["name"]) for v in r["views"]).get("overdue") == "Просроченные", r["views"])
    check("представление «Ближайшие сроки» названо по ТЗ",
          dict((v["key"], v["name"]) for v in r["views"]).get("soon") == "Ближайшие сроки")
    check("представление по умолчанию — отклонения", r.get("view") == "issues", r.get("view"))
    allrows = ctl(adm, view="all")
    ndir = len([t for t in adm.state["tasks"] if t["type"] == "directive"])
    check("«Все поручения» содержит все поручения", allrows["total"] == ndir, (allrows["total"], ndir))
    check("в отклонения только поручения с отклонениями", all(x["issues"] for x in r["rows"]))
    check("без отклонений поручение в представление отклонений не попадает",
          not any(x["id"] == tFar for x in r["rows"]))
    mine = ctl(exe, view="mine")
    check("«Мои поручения» — только свои", mine["total"] >= 5 and
          all("u5" in [x["assignee"], x["checker"], x["controller"]] + x["coassignees"] for x in mine["rows"]),
          mine["total"])
    check("чужое поручение в «Мои поручения» не попадает", not any(x["id"] == tOd3 for x in mine["rows"]))
    od = ctl(adm, view="overdue")
    check("«Просроченные» — только просроченные", od["total"] >= 4 and
          all(x["indicator"] == "overdue" for x in od["rows"]), od["total"])
    sn = ctl(adm, view="soon")
    check("«Ближайшие сроки» — только приближающийся срок", sn["total"] >= 1 and
          all(x["indicator"] == "soon" for x in sn["rows"]), sn["total"])
    rv = ctl(adm, view="review")
    check("«На проверке» — только ожидающие проверки", rv["total"] >= 1 and
          all(x["status"] == "На проверке" for x in rv["rows"]), rv["total"])
    rt = ctl(adm, view="returned")
    check("«Возвращённые» — только возвращённые на доработку", rt["total"] >= 1 and
          all(x["status"] == "Возвращено на доработку" for x in rt["rows"]), rt["total"])
    cl = ctl(adm, view="closed")
    check("«Закрытые» — исполненные и закрытые", cl["total"] >= 1 and
          all(x["status"] in ("Закрыто", "Исполнено") for x in cl["rows"]), cl["total"])
    check("закрытое поручение видно в «Закрытых»", any(x["id"] == tDone for x in cl["rows"]))
    c, j = adm.rpc("directive.control", {"view": "unknown"})
    check("неизвестное представление отклонено", c == 400, c)
    check("сообщение об ошибке представления на русском",
          "Неизвестное представление контроля" in (j.get("error") or {}).get("message", ""), j.get("error"))
    c, j = obs.rpc("directive.control", {"view": "all"})
    check("наблюдателю доступен просмотр контроля", c == 200 and j.get("ok"), c)

    print("== §18.2. Контрольная таблица ==")
    check("десять столбцов контрольной таблицы", r.get("columns") == COLS18, r.get("columns"))
    rB = row(adm, tOd3)
    check("строка содержит номер и формулировку поручения", rB.get("code") and rB.get("title"), rB.get("code"))
    check("строка содержит проект", rB.get("projectCode") == "П-2026-01" and bool(rB.get("projectName")),
          (rB.get("projectCode"), rB.get("projectName")))
    check("строка содержит ответственного", rB.get("assignee") == "u6", rB.get("assignee"))
    check("строка содержит срок", rB.get("due") == D(-3), rB.get("due"))
    check("остаток дней отрицателен при просрочке", rB.get("daysLeft") == -3, rB.get("daysLeft"))
    check("остаток дней положителен до срока", row(adm, tFar).get("daysLeft") == 20, row(adm, tFar).get("daysLeft"))
    check("остаток дней равен нулю в день срока", row(adm, tDue).get("daysLeft") == 0, row(adm, tDue).get("daysLeft"))
    check("строка содержит состояние поручения", rB.get("status") == "Назначено", rB.get("status"))
    check("строка содержит прогресс", isinstance(rB.get("progress"), int), rB.get("progress"))
    check("прогресс закрытого поручения — 100", row(adm, tDone).get("progress") == 100, row(adm, tDone).get("progress"))
    check("строка содержит последнее обновление", bool(rB.get("stateAt")) and "idleDays" in rB)
    check("строка содержит проверяющего", "checker" in rB and "controller" in rB)
    adm.rpc("directive.update", {"id": tFar, "checker": "u4"})
    check("назначенный проверяющий отображается", row(adm, tFar).get("checker") == "u4", row(adm, tFar).get("checker"))
    check("строка содержит замечания", "remarks" in rB and "remarksKind" in rB)
    rRet = row(adm, tRet)
    check("замечание возврата содержит причину", rRet.get("remarks") == "Нет раздела по режимам испытаний", rRet.get("remarks"))
    check("вид замечания — возврат на доработку", rRet.get("remarksKind") == "Возврат на доработку", rRet.get("remarksKind"))
    check("замечание содержит дату", bool(rRet.get("remarksAt")), rRet.get("remarksAt"))
    before = row(adm, tFar).get("stateAt")
    co.rpc("directive.worklog", {"id": tFar, "text": "Компоновка проработана на 40%", "progress": 40})
    after = row(adm, tFar)
    check("последнее обновление изменилось после хода работ", after.get("stateAt") >= before and after.get("progress") == 40,
          (before, after.get("stateAt"), after.get("progress")))
    adm.rpc("directive.update", {"id": tFar, "due": None})
    check("без срока остаток дней не рассчитывается", row(adm, tFar).get("daysLeft") is None, row(adm, tFar).get("daysLeft"))
    adm.rpc("directive.extend", {"id": tFar, "due": D(20), "reason": "Восстановление срока испытания"})
    r = ctl(adm, view="all", meetingId=mid)
    check("отбор по совещанию", r["total"] >= 12 and all(x["meetingId"] == mid for x in r["rows"]), r["total"])
    r = ctl(adm, view="all", projectId="p1")
    check("отбор по проекту", all(x["projectId"] == "p1" for x in r["rows"]) and r["total"] >= 12, r["total"])
    r = ctl(adm, view="all", assignee="u6")
    check("отбор по ответственному", all(x["assignee"] == "u6" or "u6" in x["coassignees"] for x in r["rows"]))
    r = ctl(adm, view="all", check="overdue")
    check("отбор по категории отклонения", all("overdue" in x["issues"] for x in r["rows"]) and r["total"] >= 4)

    print("== §18.3. Индикаторы состояния срока ==")
    r = ctl(adm, view="all")
    inds = {x["key"]: x for x in r.get("indicators", [])}
    check("шесть индикаторов §18.3", list(inds) == IND18, list(inds))
    check("наименования индикаторов на русском", inds.get("ok", {}).get("name") == "Срок не наступил", inds.get("ok"))
    check("индикатор «Срок приближается»", inds.get("soon", {}).get("name") == "Срок приближается")
    check("индикатор «Ожидает проверки»", inds.get("review", {}).get("name") == "Ожидает проверки")
    check("индикатор «Приостановлено»", inds.get("paused", {}).get("name") == "Приостановлено")
    check("срок не наступил — индикатор «норма»", row(adm, tFar).get("indicator") == "ok", row(adm, tFar).get("indicator"))
    check("приближающийся срок — индикатор «приближается»", row(adm, tSoon).get("indicator") == "soon")
    check("просрочка — индикатор «просрочено»", row(adm, tOd1).get("indicator") == "overdue")
    check("на проверке — индикатор «ожидает проверки»", row(adm, tRev).get("indicator") == "review")
    check("возврат — индикатор «возвращено»", row(adm, tRet).get("indicator") == "returned")
    check("приостановка — индикатор «приостановлено»", row(adm, tPause).get("indicator") == "paused")
    check("закрытое поручение не индицируется", row(adm, tDone).get("indicator") is None, row(adm, tDone).get("indicator"))
    cnt = {x["key"]: x["count"] for x in r["indicators"]}
    check("счётчики индикаторов соответствуют всем поручениям",
          cnt["overdue"] == sum(1 for x in r["rows"] if x["indicator"] == "overdue") and
          cnt["paused"] == sum(1 for x in r["rows"] if x["indicator"] == "paused"), cnt)
    r = ctl(adm, view="all", indicator="overdue")
    check("отбор по индикатору", all(x["indicator"] == "overdue" for x in r["rows"]) and r["total"] >= 4)
    print("   порог предупреждения 3 / 5 / 7 дней")
    base3 = ctl(adm, view="all", indicator="soon")["total"]
    adm.rpc("directive.controlConfig", {"dueSoonDays": 5})
    base5 = ctl(adm, view="all", indicator="soon")["total"]
    adm.rpc("directive.controlConfig", {"dueSoonDays": 7})
    base7 = ctl(adm, view="all", indicator="soon")["total"]
    check("порог 5 дней не уменьшает число приближающихся сроков", base5 >= base3, (base3, base5))
    check("порог 7 дней не уменьшает число приближающихся сроков", base7 >= base5, (base5, base7))
    check("порог 7 дней включает поручение со сроком через 6 дней",
          any(x["id"] == tWarn for x in ctl(adm, view="all", indicator="soon")["rows"]), base7)
    adm.rpc("directive.controlConfig", {"dueSoonDays": 3})
    check("порог возвращён к 3 дням", ctl(adm)["cfg"]["dueSoonDays"] == 3)
    check("при пороге 3 дня индикатор срока через 6 дней — «срок не наступил»",
          row(adm, tWarn).get("indicator") == "ok", row(adm, tWarn).get("indicator"))
    c, j = adm.rpc("directive.controlConfig", {"dueSoonDays": 4})
    check("промежуточное значение порога допустимо", c == 200 and j["result"]["dueSoonDays"] == 4, c)
    adm.rpc("directive.controlConfig", {"dueSoonDays": 3})

    print("== §18.4. Контрольные правила ==")
    r = ctl(adm)
    rk = [x["key"] for x in r.get("rules", [])]
    check("восемь контрольных правил §18.4", rk == RULES18, rk)
    check("правила сформулированы по-русски",
          any("напоминание" in x["name"] for x in r["rules"]), r["rules"][:1])
    check("правило проверки при наступлении срока присутствует",
          any("наступлении срока" in x["name"] for x in r["rules"]))
    check("правило эскалации руководителю присутствует",
          any("эскалации" in x["name"] for x in r["rules"]))
    c, j = head.rpc("directive.controlNotify")
    res = j.get("result") or {}
    check("внеочередной проход контроля выполнен", c == 200 and j.get("ok"), j.get("error"))
    check("напоминание до срока выявлено (доставка могла быть выполнена планировщиком ранее)", res.get("found", {}).get("dueSoon", 0) >= 1, res.get("found"))
    check("уведомление о приближающемся сроке у исполнителя",
          len(notifs(exe, "directive.due", tSoon)) >= 1)
    check("при наступлении срока состояние проверено (доставка могла быть выполнена планировщиком ранее)",
          res.get("dueToday", 0) >= 1 or len(notifs(exe, "directive.duetoday", tDue)) >= 1, res.get("dueToday"))
    check("уведомление о наступлении срока доставлено", len(notifs(exe, "directive.duetoday", tDue)) >= 1)
    check("событие проверки при наступлении срока зарегистрировано",
          "MEETING_DIRECTIVE_DUE_CHECK" in events_of(adm))
    check("при просрочке формируется событие", "MEETING_TASK_OVERDUE" in events_of(adm))
    check("ответственный получает уведомление о просрочке", len(notifs(exe, "directive.overdue", tOd1)) >= 1)
    check("руководитель получает уведомление по эскалации", len(notifs(head, "directive.escalated")) >= 1)
    check("оценка на проверке не только по сроку", row(adm, tRev).get("evaluation") == "Срок и результат",
          row(adm, tRev).get("evaluation"))
    check("до проверки оценка по сроку", row(adm, tOd1).get("evaluation") == "Срок", row(adm, tOd1).get("evaluation"))
    tRetTask = task(adm, tRet)
    reviews = ((tRetTask.get("directive") or {}).get("reviews") or [])
    check("возврат зафиксирован в истории проверок", any(x["verdict"] == "На доработку" for x in reviews), reviews)
    check("возврат содержит причину и дату",
          all(x.get("comment") and x.get("ts") for x in reviews if x["verdict"] == "На доработку"))
    c, j = head.rpc("directive.close", {"id": tRev})
    check("закрытие без принятого результата отклонено", c == 400, c)
    check("пояснение о подтверждении результата", "принятым результатом" in (j.get("error") or {}).get("message", ""),
          j.get("error"))

    print("== §18.5. Настройка уровней эскалации ==")
    cfg = ctl(adm)["cfg"]
    e = cfg.get("escalation") or {}
    check("эскалация включена по умолчанию", e.get("enabled") is True, e)
    check("четыре уровня эскалации", [x["key"] for x in e.get("levels", [])] == LEVELS18, e.get("levels"))
    check("наименования уровней по ТЗ §18.5",
          [x["name"] for x in e["levels"]] == ["Исполнитель", "Непосредственный руководитель",
                                               "Руководитель проекта", "Руководитель подразделения"], e["levels"])
    check("задержки подъёма по умолчанию 0/3/7/14 дней",
          [x["afterDays"] for x in e["levels"]] == [0, 3, 7, 14], e["levels"])
    check("все уровни включены по умолчанию", all(x["on"] for x in e["levels"]))
    r = ctl(adm)
    check("счётчики поручений по уровням эскалации",
          [x["key"] for x in r["escalation"]["levels"]] == LEVELS18 and
          all("count" in x for x in r["escalation"]["levels"]), r["escalation"])
    check("уровень «Исполнитель» при просрочке 1 день", row(adm, tOd1).get("escLevel") == "assignee",
          row(adm, tOd1).get("escLevel"))
    check("уровень «Непосредственный руководитель» при просрочке 3 дня",
          row(adm, tOd3).get("escLevel") == "supervisor", row(adm, tOd3).get("escLevel"))
    check("уровень «Руководитель проекта» при просрочке 7 дней",
          row(adm, tOd7).get("escLevel") == "pm", row(adm, tOd7).get("escLevel"))
    check("уровень «Руководитель подразделения» при просрочке 14 дней",
          row(adm, tOd14).get("escLevel") == "head", row(adm, tOd14).get("escLevel"))
    check("номер уровня рассчитан", row(adm, tOd14).get("escLevelN") == 4, row(adm, tOd14).get("escLevelN"))
    check("до срока эскалация не требуется", row(adm, tSoon).get("escLevel") is None, row(adm, tSoon).get("escLevel"))
    c, j = adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "supervisor", "afterDays": 1}]}})
    check("задержка уровня изменена", c == 200 and
          next(x for x in j["result"]["escalation"]["levels"] if x["key"] == "supervisor")["afterDays"] == 1, c)
    check("уровень применяется с новой задержкой", row(adm, tOd1).get("escLevel") == "supervisor",
          row(adm, tOd1).get("escLevel"))
    c, j = adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "supervisor", "on": False}]}})
    check("уровень отключён настройкой", c == 200 and
          next(x for x in j["result"]["escalation"]["levels"] if x["key"] == "supervisor")["on"] is False, c)
    check("отключённый уровень пропускается", row(adm, tOd3).get("escLevel") == "assignee", row(adm, tOd3).get("escLevel"))
    adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "supervisor", "on": True, "afterDays": 3}]}})
    check("уровень восстановлен", row(adm, tOd3).get("escLevel") == "supervisor", row(adm, tOd3).get("escLevel"))
    for bad, name in [(-1, "отрицательная задержка"), (366, "задержка более года"), ("abc", "нечисловая задержка")]:
        c, j = adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "pm", "afterDays": bad}]}})
        check("отклонена " + name, c == 400, (bad, c))
    c, j = adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "everyone"}]}})
    check("неизвестный уровень эскалации отклонён", c == 400, c)
    c, j = adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": k, "on": False} for k in LEVELS18]}})
    check("отключение всех уровней при включённой эскалации отклонено", c == 400, c)
    check("пояснение о необходимости хотя бы одного уровня",
          "хотя бы один уровень" in (j.get("error") or {}).get("message", ""), j.get("error"))
    c, j = adm.rpc("directive.controlConfig", {"escalation": "да"})
    check("настройка эскалации передаётся объектом", c == 400, c)
    check("событие изменения настройки контроля зарегистрировано",
          "MEETING_DIRECTIVE_CONTROL_CONFIG" in events_of(adm))

    print("== §18.5. Цепочка эскалации поручения ==")
    e14 = esc(adm, tOd14)
    check("цепочка эскалации получена", e14.get("id") == tOd14 and len(e14.get("chain", [])) == 4, e14.get("chain"))
    check("цепочка содержит четыре уровня по порядку",
          [x["key"] for x in e14["chain"]] == LEVELS18, e14["chain"])
    check("просрочка в днях указана", e14.get("days") == 14, e14.get("days"))
    check("эскалация требуется при просрочке", e14.get("required") is True)
    check("все уровни достигнуты при просрочке 14 дней", all(x["reached"] for x in e14["chain"]), e14["chain"])
    ch = {x["key"]: x for x in e14["chain"]}
    check("первый уровень — исполнитель поручения", ch["assignee"]["recipients"] == ["u6"], ch["assignee"])
    check("второй уровень — непосредственный руководитель", bool(ch["supervisor"]["recipients"]), ch["supervisor"])
    check("третий уровень — руководитель проекта", ch["pm"]["recipients"] == ["u3"], ch["pm"])
    check("четвёртый уровень — руководитель подразделения", ch["head"]["recipients"] == ["u2"], ch["head"])
    check("текущий уровень — высший достигнутый", e14.get("level") == "head" and e14.get("levelN") == 4, e14.get("level"))
    check("получатели текущего уровня определены", e14.get("recipients") == ["u2"], e14.get("recipients"))
    check("примечание о неизменности ответственного и срока",
          "не изменяет ответственного и срок" in e14.get("note", ""), e14.get("note"))
    eSoon = esc(adm, tSoon)
    check("до срока уровни не достигнуты", not any(x["reached"] for x in eSoon["chain"]), eSoon["chain"])
    check("до срока текущий уровень не определён", eSoon.get("level") is None, eSoon.get("level"))
    check("руководителю разрешена ручная эскалация", esc(head, tOd1).get("canEscalate") is True)
    check("администратору разрешена ручная эскалация", esc(adm, tOd1).get("canEscalate") is True)
    check("исполнителю ручная эскалация запрещена", esc(exe, tOd1).get("canEscalate") is False)
    check("наблюдателю ручная эскалация запрещена", esc(obs, tOd1).get("canEscalate") is False)
    c, j = obs.rpc("directive.escalation.get", {"id": tOd1})
    check("наблюдатель видит цепочку эскалации", c == 200 and j.get("ok"), c)

    print("== §18.5. Ручная эскалация руководителем ==")
    tMan = mk("Подготовить ведомость отклонений по этапу", "u5", D(0))
    check("поручение для ручной эскалации создано", bool(tMan))
    check("до эскалации состояние эскалации пусто", not (esc(adm, tMan).get("state") or {}), esc(adm, tMan).get("state"))
    t0 = task(adm, tMan)
    a0, d0 = t0.get("assignee"), t0.get("end")
    c, j = head.rpc("directive.escalate", {"id": tMan, "comment": "Требуется контроль хода исполнения"})
    check("первый подъём — уровень исполнителя", c == 200 and j["result"]["id"] == tMan, j.get("error"))
    e = esc(adm, tMan)
    check("уровень зафиксирован в состоянии поручения", (e.get("state") or {}).get("level") == "assignee", e.get("state"))
    check("история эскалаций начата", len(e.get("history", [])) == 1, e.get("history"))
    check("основание эскалации сохранено",
          e["history"][0].get("reason") == "Требуется контроль хода исполнения", e["history"][0])
    check("уведомление эскалации доставлено исполнителю", len(notifs(exe, "directive.escalated", tMan)) >= 1)
    c, j = head.rpc("directive.escalate", {"id": tMan, "comment": "Подъём на руководителя"})
    e = esc(adm, tMan)
    check("второй подъём — непосредственный руководитель", (e.get("state") or {}).get("level") == "supervisor", e.get("state"))
    check("номер уровня увеличен", (e.get("state") or {}).get("levelN") == 2, e.get("state"))
    c, j = head.rpc("directive.escalate", {"id": tMan, "comment": "Подъём на руководителя проекта"})
    e = esc(adm, tMan)
    check("третий подъём — руководитель проекта", (e.get("state") or {}).get("level") == "pm", e.get("state"))
    check("уведомление получил руководитель проекта", len(notifs(pm, "directive.escalated", tMan)) >= 1)
    c, j = head.rpc("directive.escalate", {"id": tMan, "comment": "Подъём на руководителя подразделения"})
    e = esc(adm, tMan)
    check("четвёртый подъём — руководитель подразделения", (e.get("state") or {}).get("level") == "head", e.get("state"))
    check("история эскалаций содержит четыре записи", len(e.get("history", [])) == 4, len(e.get("history", [])))
    c, j = head.rpc("directive.escalate", {"id": tMan, "comment": "Выше некуда"})
    check("подъём выше высшего уровня отклонён", c == 400, c)
    check("пояснение о высшем уровне", "высший уровень" in (j.get("error") or {}).get("message", ""), j.get("error"))
    t1 = task(adm, tMan)
    check("эскалация не изменила ответственного", t1.get("assignee") == a0, (a0, t1.get("assignee")))
    check("эскалация не изменила срок", t1.get("end") == d0, (d0, t1.get("end")))
    check("эскалация не изменила состояние поручения", row(adm, tMan).get("status") == "Назначено",
          row(adm, tMan).get("status"))
    check("событие эскалации зарегистрировано", "MEETING_DIRECTIVE_ESCALATED" in events_of(adm))
    c, j = exe.rpc("directive.escalate", {"id": tMan, "comment": "Попытка исполнителя"})
    check("исполнителю эскалация запрещена (403)", c == 403, c)
    c, j = obs.rpc("directive.escalate", {"id": tMan, "comment": "Попытка наблюдателя"})
    check("наблюдателю эскалация запрещена (403)", c == 403, c)
    c, j = adm.rpc("directive.escalate", {"id": tOd3, "level": "pm", "comment": "Сразу на руководителя проекта"})
    check("явное указание уровня допустимо", c == 200 and (esc(adm, tOd3).get("state") or {}).get("level") == "pm",
          j.get("error"))
    c, j = adm.rpc("directive.escalate", {"id": tOd7, "level": "unknown", "comment": "Проверка"})
    check("неизвестный уровень при ручной эскалации отклонён", c == 400, c)
    adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "pm", "on": False}]}})
    c, j = adm.rpc("directive.escalate", {"id": tOd7, "level": "pm", "comment": "Отключённый уровень"})
    check("отключённый уровень при ручной эскалации отклонён", c == 400, c)
    adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "pm", "on": True}]}})
    c, j = adm.rpc("directive.escalate", {"id": tDone, "comment": "Закрытое поручение"})
    check("закрытое поручение не эскалируется", c == 400, c)
    adm.rpc("directive.controlConfig", {"escalation": {"enabled": False}})
    c, j = adm.rpc("directive.escalate", {"id": tOd7, "comment": "Эскалация отключена"})
    check("при отключённой эскалации операция отклонена", c == 400, c)
    check("пояснение об отключённой эскалации", "отключена настройкой" in (j.get("error") or {}).get("message", ""),
          j.get("error"))
    check("при отключённой эскалации уровень не определяется", esc(adm, tOd14).get("level") is None)
    adm.rpc("directive.controlConfig", {"escalation": {"enabled": True}})
    check("эскалация включена повторно", esc(adm, tOd14).get("level") == "head")

    print("== §18.5. Автоматическая эскалация планировщиком ==")
    tAuto = mk("Выдать заключение по результатам измерений", "u6", D(-9))
    check("просроченное поручение для автоматической эскалации создано", bool(tAuto))
    check("до прохода уровень эскалации не зафиксирован", not (esc(adm, tAuto).get("state") or {}))
    c, j = head.rpc("directive.controlNotify")
    res = j.get("result") or {}
    check("проход контроля содержит счётчик эскалаций", "escalated" in res and "byLevel" in res, list(res))
    check("эскалации выполнены автоматически", res.get("escalated", 0) >= 1, res.get("escalated"))
    check("распределение по уровням приведено", set(res.get("byLevel", {})) == set(LEVELS18), res.get("byLevel"))
    check("настройка эскалации в ответе прохода", (res.get("escalation") or {}).get("enabled") is True, res.get("escalation"))
    check("уровень определён по дням просрочки автоматически",
          (esc(adm, tAuto).get("state") or {}).get("level") == "pm", esc(adm, tAuto).get("state"))
    check("руководитель проекта уведомлён автоматически", len(notifs(pm, "directive.escalated", tAuto)) >= 1)
    check("повторный проход в тот же день не дублирует эскалации",
          (head.rpc("directive.controlNotify")[1].get("result") or {}).get("escalated") == 0)
    adm.rpc("directive.controlConfig", {"escalation": {"enabled": False}})
    res2 = head.rpc("directive.controlNotify")[1].get("result") or {}
    check("при отключённой эскалации рассылка по уровням не выполняется", res2.get("escalated") == 0, res2.get("escalated"))
    check("прочие проверки контроля продолжают работать", sum(res2.get("found", {}).values()) >= 1, res2.get("found"))
    adm.rpc("directive.controlConfig", {"escalation": {"enabled": True}})

    print("== Сохранение настройки эскалации в резервной копии ==")
    adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "head", "afterDays": 21}]}})
    c, backup = adm.req("GET", "/api/backup", raw=True)
    backup = json.loads(backup)
    dcfg = (backup["tables"]["settings"][0].get("data") or {}).get("dirControl") or {}
    eback = dcfg.get("escalation") or {}
    check("настройка эскалации в резервной копии",
          next((x for x in eback.get("levels", []) if x["key"] == "head"), {}).get("afterDays") == 21, eback)
    adm.rpc("directive.controlConfig", {"escalation": {"levels": [{"key": "head", "afterDays": 14}]}})
    c, j = adm.req("POST", "/api/restore", backup)
    check("копия восстановлена", c == 200 and j.get("ok"), (c, j.get("error")))
    check("настройка эскалации восстановлена",
          next(x for x in ctl(adm)["cfg"]["escalation"]["levels"] if x["key"] == "head")["afterDays"] == 21)

    print("== Сброс демо-данных ==")
    c, j = adm.rpc("admin.reset")
    check("сброс выполнен", c == 200 and j.get("ok"), j.get("error"))
    check("испытательное совещание удалено",
          not any(m["title"] == "Испытания контроля исполнения MTG-15" for m in adm.state["meetings"]))
    e = ctl(adm)["cfg"]["escalation"]
    check("настройка эскалации возвращена к значениям по умолчанию",
          e["enabled"] is True and [x["afterDays"] for x in e["levels"]] == [0, 3, 7, 14], e)

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    sys.exit(1 if fail else 0)

if __name__ == "__main__":
    main()
