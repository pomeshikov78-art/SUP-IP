# -*- coding: utf-8 -*-
"""Углубление M06 «Трудозатраты» (ТТ-2 §1.24, §11.2, правка №5 ТЗ).

Правка №5: ввод трудозатрат БЕЗ проекта — непроектные активности (совещания, обучение,
административная работа) учитываются в табеле наравне с проектными, но не искажают
себестоимость проектов. Проектная запись по-прежнему определяется задачей M02.

Дополнительно: интервальный ввод и таймер с серверным состоянием, полные представления
(день/неделя/месяц/табель/проекты/активности/план-факт), табель и маршрут согласования,
закрытие отчётного периода и корректировка по процедуре, контроль превышения нормы и
перерасхода, импорт с протоколом ошибочных строк и экспорт PDF/XLSX/CSV.
"""
import datetime
import json

import deepcore as C
from deepcore import E, clone, now, today, parseD, dISO, diffD

C.register("timesheet", "timesheets", "time", "ТБ", "sheet", "owner", "Табель")

NON_PROJECT = ["Совещания", "Согласования", "Обучение", "Административная деятельность",
               "Подготовка отчётов", "Работа с документацией", "Прочие непроектные работы"]
SHEET_STATUS = ["Черновик", "Заполнен", "Отправлен", "На согласовании", "Утверждён", "Возвращён", "Закрыт"]
ENTRY_STATUS = ["Черновик", "Отправлена", "Утверждена", "Отклонена"]
VIEWS = ["day", "week", "month", "sheet", "projects", "activities", "planfact", "overrun"]
READS = ["time.views", "time.overrun", "time.history", "time.planfact", "sheet.list", "sheet.card",
         "time.activities", "time.integrity"]


def week_bounds(day):
    d = parseD(day)
    mon = d - datetime.timedelta(days=d.weekday())
    return dISO(mon), dISO(mon + datetime.timedelta(days=6))


def month_bounds(day):
    d = parseD(day)
    first = d.replace(day=1)
    nxt = (first + datetime.timedelta(days=31)).replace(day=1)
    return dISO(first), dISO(nxt - datetime.timedelta(days=1))


def entries_of(db, cur, user_id=None, frm=None, to=None, project=None):
    q = "SELECT * FROM time_entries WHERE 1=1"
    args = []
    if user_id:
        q += " AND user_id=%s"; args.append(user_id)
    if frm:
        q += " AND date>=%s"; args.append(frm)
    if to:
        q += " AND date<=%s"; args.append(to)
    if project == "none":
        q += " AND project_id IS NULL"
    elif project:
        q += " AND project_id=%s"; args.append(project)
    q += " ORDER BY date, id"
    cur.execute(q, tuple(args))
    return [db.row2obj("time", r) for r in cur.fetchall()]


def visible_entries(db, cur, u, rows):
    policy = C.G["access_policy"](db, cur, u)
    return [e for e in rows if C.G["object_visible"](db, cur, u, "time", e, policy)]


def interval_minutes(a, b):
    ah, am = [int(x) for x in a.split(":")]
    bh, bm = [int(x) for x in b.split(":")]
    return (bh * 60 + bm) - (ah * 60 + am)


def check_overlap(db, cur, user_id, date, start, end, exclude=None):
    """Пересечение интервалов одного сотрудника за дату запрещено (AC-M06-07)."""
    if not start or not end:
        return []
    lo = interval_minutes("00:00", start)
    hi = interval_minutes("00:00", end)
    if hi <= lo:
        E("Интервал: окончание должно быть позже начала")
    conflicts = []
    for e in entries_of(db, cur, user_id, date, date):
        if e["id"] == exclude:
            continue
        iv = (e.get("attrs") or {}).get("interval")
        if not iv:
            continue
        elo = interval_minutes("00:00", iv["from"])
        ehi = interval_minutes("00:00", iv["to"])
        if lo < ehi and elo < hi:
            conflicts.append({"id": e["id"], "interval": iv, "hours": e["hours"]})
    return conflicts


def day_norm(db, cur, user_id):
    row = C.user_row(db, cur, user_id)
    return float(row.get("capacity") or 8)


def plan_hours(db, cur, user_id, frm, to):
    total = 0.0
    for t in db.all_ent(cur, "task"):
        if t.get("assignee") != user_id or not t.get("planHours") or t["status"] == "Отменена":
            continue
        if C.overlap(t["start"], t["end"], frm, to):
            lo, hi = C.clip_period(t["start"], t["end"], frm, to)
            wd_all = max(1, C.workdays(t["start"], t["end"]))
            wd = C.workdays(lo, hi)
            total += float(t["planHours"]) * wd / wd_all
    return round(total, 2)


def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]

    # --- контроль ввода трудозатрат: доступность, назначение M05, дубли (TP-M06-04/08/09, AC-M06-24)
    _create = core["time.create"]

    def create_checked(db, cur, u, p):
        date = str(p.get("date") or "")
        row = C.user_row(db, cur, u["id"])
        if row.get("blocked"):
            E("Сотрудник заблокирован — списание трудозатрат недоступно", "USER_BLOCKED", 403)
        if not p.get("confirm"):
            for a in row.get("absences") or []:
                if a["from"] <= date <= a["to"]:
                    E("Дата %s приходится на период недоступности сотрудника (%s). "
                      "Подтвердите списание (confirm=true)." % (date, a.get("reason", "недоступен")),
                      "ABSENT_DAY", 409, "Проверка доступности")
            tid = p.get("taskId")
            if tid:
                try:
                    import deep_res
                    if "view" in C.perms(db, cur, u).get("resources", []):
                        asg = [a for a in C.all_rows(db, cur, "assignment")
                               if a.get("taskId") == tid and a.get("status") != "Отменено"]
                        if asg:
                            mine = [a for a in asg
                                    if (C.find(db, cur, "resource", a["resourceId"]) or {}).get("userId") == u["id"]]
                            if not mine:
                                E("На задачу %s назначены другие ресурсы M05. Подтвердите списание "
                                  "(confirm=true) или согласуйте назначение." % tid,
                                  "NO_ASSIGNMENT", 409, "Проверка назначения M05")
                except g["RpcError"]:
                    raise
                except Exception:                              # noqa: BLE001 — модуль M05 может быть отключён
                    pass
            cur.execute("SELECT id,hours FROM time_entries WHERE user_id=%s AND date=%s "
                        "AND task_id IS NOT DISTINCT FROM %s AND hours=%s",
                        (u["id"], date, tid, C.n(p, "hours", default=0, label="Часы")))
            same = cur.fetchone()
            if same:
                E("Запись за %s с теми же часами уже существует (%s). Повторное списание "
                  "требует подтверждения (confirm=true)." % (date, same["id"]),
                  "DUPLICATE_ENTRY", 409, "Возможное дублирование")
        return _create(db, cur, u, p)

    def with_client_ref(fn):
        """Идемпотентность ввода по клиентской ссылке (TP-M06-32).

        Клиент сохраняет черновик локально и при восстановлении соединения повторяет
        отправку с тем же clientRef: сервер возвращает уже созданную запись, дубль не появляется.
        """
        def wrapped(db, cur, u, p):
            ref = str(p.get("clientRef") or "")[:64]
            if ref:
                cur.execute("SELECT id FROM time_entries WHERE user_id=%s AND attrs->>'clientRef'=%s LIMIT 1",
                            (u["id"], ref))
                got = cur.fetchone()
                if got:
                    e = db.get_ent(cur, "time", got["id"])
                    return e, C.msg("Запись уже сохранена",
                                    "Повторная отправка после сбоя соединения не создаёт дубль")
            res, m = fn(db, cur, u, p)
            if ref and res.get("id"):
                e = db.get_ent(cur, "time", res["id"])
                attrs = dict(e.get("attrs") or {})
                attrs["clientRef"] = ref
                e["attrs"] = attrs
                db.save_ent(cur, "time", e)
                C.audit(db, cur, u, "time", "Ввод восстановлен после сбоя соединения", "Трудозатраты", e["id"],
                        {"clientRef": ref, "hours": e["hours"], "date": e["date"]})
                return e, m
            return res, m
        return wrapped

    core["time.create"] = with_client_ref(create_checked)

    # --- отклонение требует причины, повторная отправка возвращает запись в согласование
    _status = core["time.status"]

    def status_checked(db, cur, u, p):
        e = g["get_req"](db, cur, "time", p.get("id"))
        to = p.get("to")
        if to == "Утверждена" and e["userId"] == u["id"]:
            E("Нельзя утверждать собственные трудозатраты", "SELF_APPROVAL", 403,
              "Разделение обязанностей: утверждает руководитель или РП")
        if to == "Отклонена":
            reason = C.s(p, "reason", default=C.s(p, "comment", maxlen=1000), maxlen=1000)
            if not reason.strip():
                E("Отклонение трудозатрат требует причины", "NEED_REASON")
            res, m = _status(db, cur, u, p)
            res = db.get_ent(cur, "time", e["id"])
            attrs = dict(res.get("attrs") or {})
            attrs["rejection"] = {"by": u["id"], "at": now(), "reason": reason}
            attrs["history"] = (attrs.get("history") or []) + [
                {"ts": now(), "by": u["id"], "action": "Отклонена", "reason": reason}]
            res["attrs"] = attrs
            db.save_ent(cur, "time", res)
            C.notify(db, cur, res["userId"], "time.result", "Трудозатраты отклонены", reason[:300],
                     "Трудозатраты", res["id"], dedupe="time.reject:%s:%s" % (res["id"], now()))
            return res, C.msg("Запись отклонена", reason[:120])
        if to == "Отправлена" and e["status"] == "Отклонена":
            C.guard(db, cur, u, "time", "edit", e)
            attrs = dict(e.get("attrs") or {})
            attrs["history"] = (attrs.get("history") or []) + [
                {"ts": now(), "by": u["id"], "action": "Повторная отправка",
                 "hours": e["hours"], "wasRejected": (attrs.get("rejection") or {}).get("reason", "")}]
            e["attrs"] = attrs
            e["status"] = "Отправлена"
            db.save_ent(cur, "time", e)
            C.notify_many(db, cur, [x for x in C.approvers(db, cur, "time") if x != e["userId"]],
                          "time.approval", "Трудозатраты повторно направлены на утверждение",
                          "%s · %s ч" % (e["date"], e["hours"]), "Трудозатраты", e["id"],
                          dedupe_suffix="%s:%s" % (e["id"], now()))
            C.audit(db, cur, u, "time", "Трудозатраты отправлены повторно", "Трудозатраты", e["id"],
                    {"hours": e["hours"], "date": e["date"]})
            return e, C.msg("Запись отправлена повторно", "Возвращена в процесс согласования")
        return _status(db, cur, u, p)

    core["time.status"] = status_checked

    @reg("time.activities")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "time", "view")
        dicts = (db.settings(cur) or {}).get("dicts", {})
        return {"project": dicts.get("activities", []), "nonProject": NON_PROJECT,
                "note": "Непроектные активности не относятся к проекту (правка №5 ТЗ)"}, None

    @reg("time.nonproject")
    def h(db, cur, u, p):
        """Ввод трудозатрат без проекта: непроектная активность (правка №5 ТЗ)."""
        C.guard(db, cur, u, "time", "create", {"userId": u["id"]})
        date = C.date(C.s(p, "date", required=True, label="Дата"), "Дата")
        if date > today():
            E("Нельзя списывать часы на будущую дату")
        interval_input = bool(p.get("from") and p.get("to"))
        hours = 0.0 if interval_input else C.n(p, "hours", lo=0.01, hi=12, label="Часы")
        activity = C.s(p, "activity", required=True, maxlen=200, label="Непроектная активность")
        allowed = NON_PROJECT + list((db.settings(cur) or {}).get("dicts", {}).get("activities", []))
        if activity not in allowed:
            E("Активность должна быть из справочника непроектных работ", "BAD_ACTIVITY")
        attrs = {"kind": "nonproject", "activity": activity}
        if p.get("from") and p.get("to"):
            start = g["check_time"](p["from"], "начало интервала")
            end = g["check_time"](p["to"], "окончание интервала")
            conf = check_overlap(db, cur, u["id"], date, start, end)
            if conf:
                E("Интервал пересекается с записью %s" % conf[0]["id"], "INTERVAL_OVERLAP", 400, "Пересечение интервалов")
            attrs["interval"] = {"from": start, "to": end}
            hours = round(interval_minutes(start, end) / 60, 2)
        norm = day_norm(db, cur, u["id"])
        cur.execute("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries WHERE user_id=%s AND date=%s", (u["id"], date))
        already = float(cur.fetchone()["h"] or 0)
        if already + hours > norm * 1.5 and not p.get("confirm"):
            E("Суммарно за день %.2f ч при норме %.1f ч — подтвердите превышение (confirm=true)"
              % (already + hours, norm), "NORM_EXCEEDED", 409, "Превышение нормы")
        e = dict(id=C.uid("te"), userId=u["id"], taskId=None, projectId=None, date=date, hours=hours,
                 act=activity, comment=C.s(p, "comment", maxlen=500), status="Черновик", approvedBy=None,
                 attrs=attrs, sheetId="")
        db.save_ent(cur, "time", e)
        C.audit(db, cur, u, "time", "Списаны непроектные трудозатраты", "Трудозатраты", e["id"],
                {"hours": hours, "activity": activity, "date": date, "kind": "nonproject"})
        return e, C.msg("%s ч · %s" % (hours, activity), "Непроектная активность · черновик")

    @reg("time.interval")
    def h(db, cur, u, p):
        """Интервальный ввод проектной записи с проверкой пересечений."""
        e = g["get_req"](db, cur, "time", C.s(p, "id", required=True, label="Запись"))
        C.guard(db, cur, u, "time", "edit", e)
        if e["status"] != "Черновик":
            E("Интервал изменяется только в черновике")
        start = g["check_time"](C.s(p, "from", required=True, label="Начало"), "начало интервала")
        end = g["check_time"](C.s(p, "to", required=True, label="Окончание"), "окончание интервала")
        conf = check_overlap(db, cur, e["userId"], e["date"], start, end, exclude=e["id"])
        if conf:
            E("Интервал пересекается с записью %s (%s—%s)" % (conf[0]["id"], conf[0]["interval"]["from"], conf[0]["interval"]["to"]),
              "INTERVAL_OVERLAP", 400, "Пересечение интервалов")
        attrs = dict(e.get("attrs") or {})
        attrs["interval"] = {"from": start, "to": end}
        e["attrs"] = attrs
        e["hours"] = round(interval_minutes(start, end) / 60, 2)
        db.save_ent(cur, "time", e)
        C.audit(db, cur, u, "time", "Интервал трудозатрат изменён", "Трудозатраты", e["id"],
                {"from": start, "to": end, "hours": e["hours"]})
        return e, C.msg("Интервал сохранён", "%s—%s · %s ч" % (start, end, e["hours"]))

    @reg("time.timer")
    def h(db, cur, u, p):
        """Таймер: состояние хранится сервером и переживает перезапуск браузера."""
        op = p.get("op", "start")
        s = db.settings(cur)
        timers = s.setdefault("timers", {})
        if op == "start":
            if timers.get(u["id"]):
                E("Таймер уже запущен: остановите его или отмените", "TIMER_RUNNING", 409)
            task_id = p.get("taskId")
            if task_id:
                C.task(db, cur, task_id)
            timers[u["id"]] = {"startedAt": now(), "taskId": task_id, "date": today(),
                               "activity": C.s(p, "activity", maxlen=200), "note": C.s(p, "note", maxlen=500)}
            db.save_settings(cur, s)
            C.audit(db, cur, u, "time", "Таймер запущен", "Трудозатраты", "", {"task": task_id})
            return timers[u["id"]], C.msg("Таймер запущен", "Состояние сохранено на сервере")
        timer = timers.get(u["id"])
        if not timer:
            E("Таймер не запущен", "NO_TIMER", 404)
        if op == "status":
            return dict(timer, elapsedMin=round((now() - timer["startedAt"]) / 60000, 2)), None
        if op == "cancel":
            timers.pop(u["id"], None)
            db.save_settings(cur, s)
            C.audit(db, cur, u, "time", "Таймер отменён", "Трудозатраты", "", {})
            return True, C.msg("Таймер отменён")
        if op != "stop":
            E("Операция таймера: start/stop/status/cancel")
        minutes = (now() - timer["startedAt"]) / 60000
        hours = round(max(0.01, minutes / 60), 2)
        if hours > 12:
            E("Таймер превысил 12 часов — введите запись вручную с основанием", "TIMER_TOO_LONG")
        timers.pop(u["id"], None)
        db.save_settings(cur, s)
        if timer.get("taskId"):
            e, m = core["time.create"](db, cur, u, {"taskId": timer["taskId"], "date": timer["date"],
                                                    "hours": hours, "act": timer.get("activity") or "Работа по задаче",
                                                    "comment": timer.get("note", ""), "confirm": True,
                                                    "_action": "time.create"})
        else:
            e, m = h_nonproject(db, cur, u, {"date": timer["date"], "hours": hours,
                                             "activity": timer.get("activity") or NON_PROJECT[0],
                                             "comment": timer.get("note", ""), "confirm": True})
        attrs = dict(e.get("attrs") or {})
        attrs["timer"] = {"startedAt": timer["startedAt"], "stoppedAt": now(), "minutes": round(minutes, 2)}
        e["attrs"] = attrs
        db.save_ent(cur, "time", e)
        C.audit(db, cur, u, "time", "Таймер остановлен, запись создана", "Трудозатраты", e["id"], {"hours": hours})
        return e, C.msg("Записано %s ч по таймеру" % hours)

    h_nonproject = None

    @reg("time.views")
    def h(db, cur, u, p):
        """Полные представления трудозатрат: день, неделя, месяц, табель, проекты, активности, план/факт."""
        C.guard(db, cur, u, "time", "view")
        view = p.get("view", "week")
        if view not in VIEWS:
            E("Представление: %s" % ", ".join(VIEWS))
        day = C.date(p.get("date") or today(), "Дата")
        user_id = p.get("userId") or u["id"]
        if user_id != u["id"]:
            C.guard(db, cur, u, "time", "approve")
        frm, to = {"day": (day, day), "week": week_bounds(day), "month": month_bounds(day)}.get(view, (p.get("from") or month_bounds(day)[0], p.get("to") or month_bounds(day)[1]))
        if p.get("from"):
            frm = C.date(p["from"], "Начало периода")
        if p.get("to"):
            to = C.date(p["to"], "Окончание периода")
        C.date_range(frm, to, "Период")
        rows = visible_entries(db, cur, u, entries_of(db, cur, user_id, frm, to))
        approved = [e for e in rows if e["status"] == "Утверждена"]
        by_day, by_project, by_activity = {}, {}, {}
        for e in rows:
            by_day[e["date"]] = round(by_day.get(e["date"], 0) + e["hours"], 2)
            key = e.get("projectId") or "Непроектные"
            by_project[key] = round(by_project.get(key, 0) + e["hours"], 2)
            act = (e.get("attrs") or {}).get("activity") or e["act"]
            by_activity[act] = round(by_activity.get(act, 0) + e["hours"], 2)
        norm = day_norm(db, cur, user_id)
        workdays = C.workdays(frm, to)
        plan = plan_hours(db, cur, user_id, frm, to)
        fact = round(sum(e["hours"] for e in approved), 2)
        # Полнота учёта — только по рабочим дням периода: записи в выходные не поднимают
        # показатель выше 100 %, а учитываются отдельно (daysOffEntries).
        filled_workdays = len([d for d in by_day if by_day[d] > 0 and not C.isWk(d)])
        return {"view": view, "period": {"from": frm, "to": to}, "userId": user_id,
                "entries": rows, "byDay": by_day, "byProject": by_project, "byActivity": by_activity,
                "totals": {"all": round(sum(e["hours"] for e in rows), 2), "approved": fact,
                           "draft": round(sum(e["hours"] for e in rows if e["status"] == "Черновик"), 2),
                           "sent": round(sum(e["hours"] for e in rows if e["status"] == "Отправлена"), 2),
                           "rejected": round(sum(e["hours"] for e in rows if e["status"] == "Отклонена"), 2),
                           "nonProject": round(sum(e["hours"] for e in rows if not e.get("projectId")), 2)},
                "norm": {"perDay": norm, "period": round(norm * workdays, 2), "workdays": workdays},
                "completeness": {"daysWithEntries": filled_workdays,
                                 "daysOffEntries": len([d for d in by_day if by_day[d] > 0]) - filled_workdays,
                                 "workdays": workdays,
                                 "pct": round(100 * filled_workdays / workdays) if workdays else 0,
                                 "hoursPct": round(100 * fact / (norm * workdays), 1) if workdays and norm else 0},
                "planFact": {"plan": plan, "fact": fact, "deviation": round(fact - plan, 2),
                             "deviationPct": round(100 * (fact - plan) / plan, 1) if plan else None,
                             "note": "Нулевой план не даёт деления на ноль: отклонение в % = null"},
                "ts": now()}, None

    @reg("time.planfact")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "time", "view")
        frm = C.date(p.get("from") or month_bounds(today())[0], "Начало")
        to = C.date(p.get("to") or month_bounds(today())[1], "Окончание")
        C.date_range(frm, to, "Период")
        rows = []
        policy = C.G["access_policy"](db, cur, u)
        for t in db.all_ent(cur, "task"):
            if not C.G["object_visible"](db, cur, u, "task", t, policy):
                continue
            cur.execute("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries WHERE task_id=%s AND status='Утверждена' AND date>=%s AND date<=%s",
                        (t["id"], frm, to))
            fact = float(cur.fetchone()["h"] or 0)
            if not fact and not t.get("planHours"):
                continue
            plan = float(t.get("planHours") or 0)
            rows.append({"taskId": t["id"], "code": t["code"], "title": t["title"], "projectId": t["projectId"],
                         "plan": plan, "fact": round(fact, 2), "deviation": round(fact - plan, 2),
                         "deviationPct": round(100 * (fact - plan) / plan, 1) if plan else None,
                         "overrun": bool(plan and fact > plan)})
        return {"period": {"from": frm, "to": to}, "rows": rows,
                "overruns": sum(1 for r in rows if r["overrun"]),
                "zeroPlan": sum(1 for r in rows if not r["plan"])}, None

    @reg("time.overrun")
    def h(db, cur, u, p):
        """Контроль превышения: норма дня/недели, перерасход по задачам и проектам."""
        C.guard(db, cur, u, "time", "view")
        day = C.date(p.get("date") or today(), "Дата")
        user_id = p.get("userId") or u["id"]
        wf, wt = week_bounds(day)
        norm = day_norm(db, cur, user_id)
        rows = visible_entries(db, cur, u, entries_of(db, cur, user_id, wf, wt))
        by_day = {}
        for e in rows:
            by_day[e["date"]] = round(by_day.get(e["date"], 0) + e["hours"], 2)
        warnings = []
        for d, hh in sorted(by_day.items()):
            if hh > norm:
                warnings.append({"type": "dayNorm", "date": d, "hours": hh, "norm": norm,
                                 "message": "Превышена дневная норма: %.2f ч при %.1f ч" % (hh, norm)})
        week_total = round(sum(by_day.values()), 2)
        if week_total > norm * 5:
            warnings.append({"type": "weekNorm", "hours": week_total, "norm": norm * 5,
                             "message": "Превышена недельная норма: %.2f ч" % week_total})
        pf = h_planfact(db, cur, u, {"from": wf, "to": wt})[0]
        for r in pf["rows"]:
            if r["overrun"]:
                warnings.append({"type": "taskOverrun", "taskId": r["taskId"], "code": r["code"],
                                 "plan": r["plan"], "fact": r["fact"],
                                 "message": "Перерасход по задаче %s: %.2f из %.2f ч" % (r["code"], r["fact"], r["plan"])})
        return {"userId": user_id, "week": {"from": wf, "to": wt}, "byDay": by_day,
                "warnings": warnings, "total": len(warnings), "norm": norm}, None

    h_planfact = None

    @reg("time.bulkApprove")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "time", "approve")
        decision = p.get("decision", "approve")
        if decision not in ("approve", "reject"):
            E("Решение: approve/reject")

        def apply(e):
            if e["status"] != "Отправлена":
                E("Утверждаются записи в статусе «Отправлена»", "BAD_STATE")
            if e["userId"] == u["id"]:
                E("Нельзя утверждать собственные трудозатраты", "SELF_APPROVAL", 403)
            e["status"] = "Утверждена" if decision == "approve" else "Отклонена"
            e["approvedBy"] = u["id"] if decision == "approve" else None
            attrs = dict(e.get("attrs") or {})
            attrs["approval"] = {"by": u["id"], "at": now(), "decision": decision,
                                 "comment": C.s(p, "comment", maxlen=500)}
            e["attrs"] = attrs
            db.save_ent(cur, "time", e)
            C.notify(db, cur, e["userId"], "time.result", "Трудозатраты " + e["status"].lower(),
                     "%s · %s ч" % (e["date"], e["hours"]), "Трудозатраты", e["id"],
                     dedupe="time.bulk:%s:%s" % (e["id"], e["status"]))
            return {"id": e["id"], "status": e["status"]}
        res = C.bulk_core(db, cur, u, "time", p.get("ids"), apply, "time", "approve")
        C.audit(db, cur, u, "time", "Массовое согласование трудозатрат", "Трудозатраты", "",
                {"decision": decision, "updated": res["updated"], "failed": len(res["failed"])})
        return res, C.msg("Обработано записей: %d" % res["updated"], "Отказов: %d" % len(res["failed"]))

    @reg("time.history")
    def h(db, cur, u, p):
        e = g["get_req"](db, cur, "time", C.s(p, "id", required=True, label="Запись"))
        C.guard(db, cur, u, "time", "view", e)
        cur.execute("SELECT ts,action,details,user_id FROM events WHERE obj_id=%s ORDER BY seq", (e["id"],))
        events = [{"ts": r["ts"], "action": r["action"], "details": r["details"], "by": r["user_id"]}
                  for r in cur.fetchall()]
        return {"entry": e, "events": events, "approval": (e.get("attrs") or {}).get("approval"),
                "corrections": (e.get("attrs") or {}).get("corrections") or []}, None

    @reg("time.import")
    def h(db, cur, u, p):
        """Импорт XLSX/CSV (табличный текст) с протоколом ошибочных строк."""
        C.guard(db, cur, u, "time", "create", {"userId": u["id"]})
        rows = C.parse_table(C.s(p, "data", required=True, maxlen=1_000_000, label="Данные импорта"))
        head = [x.lower() for x in rows[0]]
        need = ["дата", "часы", "активность"]
        if not all(any(n in c for c in head) for n in need):
            E("Ожидаются колонки: Дата, Часы, Активность[, Задача, Комментарий]", "BAD_HEADER")
        idx = {n: next(i for i, c in enumerate(head) if n in c) for n in need}
        opt = {n: next((i for i, c in enumerate(head) if n in c), None) for n in ("задача", "комментарий")}
        batch = C.uid("imp")
        created, errors = [], []
        for ln, row in enumerate(rows[1:], start=2):
            try:
                if len(row) <= max(idx.values()):
                    E("Недостаточно колонок")
                date = C.date(row[idx["дата"]], "Дата")
                if date > today():
                    E("Будущая дата")
                hours = float(str(row[idx["часы"]]).replace(",", "."))
                if not 0 < hours <= 12:
                    E("Часы: от 0 до 12")
                act = row[idx["активность"]][:200]
                if not act:
                    E("Пустая активность")
                code = row[opt["задача"]] if opt["задача"] is not None and len(row) > opt["задача"] else ""
                comment = (row[opt["комментарий"]] if opt["комментарий"] is not None and len(row) > opt["комментарий"] else "")[:500]
                if code:
                    cur.execute("SELECT id,project_id FROM tasks WHERE code=%s", (code,))
                    tr = cur.fetchone()
                    if not tr:
                        E("Задача %s не найдена" % code)
                    t = db.get_ent(cur, "task", tr["id"])
                    if not g["task_participant"](t, u["id"]) and u["role"] not in ("admin", "head"):
                        E("Нет права списания на задачу %s" % code)
                    e = dict(id=C.uid("te"), userId=u["id"], taskId=t["id"], projectId=t["projectId"], date=date,
                             hours=hours, act=act, comment=comment, status="Черновик", approvedBy=None,
                             attrs={"kind": "project", "importBatch": batch}, sheetId="")
                else:
                    if act not in NON_PROJECT:
                        E("Непроектная активность должна быть из справочника")
                    e = dict(id=C.uid("te"), userId=u["id"], taskId=None, projectId=None, date=date,
                             hours=hours, act=act, comment=comment, status="Черновик", approvedBy=None,
                             attrs={"kind": "nonproject", "activity": act, "importBatch": batch}, sheetId="")
                db.save_ent(cur, "time", e)
                created.append(e["id"])
            except g["RpcError"] as ex:
                errors.append({"line": ln, "message": str(ex)})
            except Exception as ex:
                errors.append({"line": ln, "message": str(ex)})
        C.audit(db, cur, u, "time", "Импорт трудозатрат", "Трудозатраты", "",
                {"batch": batch, "created": len(created), "errors": len(errors)}, cat="INTEGRATION")
        return {"batch": batch, "created": len(created), "errors": errors, "ids": created}, \
            C.msg("Импортировано записей: %d" % len(created), "Ошибочных строк: %d" % len(errors))

    @reg("time.export")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "time", "view")
        frm = C.date(p.get("from") or month_bounds(today())[0], "Начало")
        to = C.date(p.get("to") or month_bounds(today())[1], "Окончание")
        rows = visible_entries(db, cur, u, entries_of(db, cur, p.get("userId") or u["id"], frm, to, p.get("projectId")))
        head = ["Дата", "Сотрудник", "Проект", "Задача", "Активность", "Часы", "Статус", "Вид"]
        body = []
        for e in rows:
            t = db.get_ent(cur, "task", e["taskId"]) if e.get("taskId") else None
            pr = db.get_ent(cur, "project", e["projectId"]) if e.get("projectId") else None
            body.append([e["date"], C.user_row(db, cur, e["userId"])["name"], (pr or {}).get("code", "—"),
                         (t or {}).get("code", "—"), e["act"], e["hours"], e["status"],
                         "проектная" if e.get("projectId") else "непроектная"])
        return C.export(db, cur, u, "time", "Трудозатраты %s — %s" % (frm, to), head, body, p.get("format", "xlsx")), None

    @reg("time.integrity")
    def h(db, cur, u, p):
        """Целостность связей трудозатрат с M01/M02/M05 (TP-M06-34)."""
        C.guard(db, cur, u, "time", "view")
        frm = C.date(p.get("from") or month_bounds(today())[0], "Начало")
        to = C.date(p.get("to") or month_bounds(today())[1], "Окончание")
        rows = visible_entries(db, cur, u, entries_of(db, cur, p.get("userId"), frm, to))
        bad = []
        for e in rows:
            if e.get("taskId"):
                t = db.get_ent(cur, "task", e["taskId"])
                if not t:
                    bad.append({"id": e["id"], "issue": "Задача записи не существует", "target": e["taskId"]})
                elif t["projectId"] != e.get("projectId"):
                    bad.append({"id": e["id"], "issue": "Проект записи не совпадает с проектом задачи",
                                "target": e["taskId"]})
            if e.get("projectId") and not db.get_ent(cur, "project", e["projectId"]):
                bad.append({"id": e["id"], "issue": "Проект записи не существует", "target": e["projectId"]})
            if not e.get("projectId") and not e.get("taskId") and not (e.get("attrs") or {}).get("activity"):
                bad.append({"id": e["id"], "issue": "Непроектная запись без активности"})
            if e.get("sheetId") and not C.find(db, cur, "timesheet", e["sheetId"]):
                bad.append({"id": e["id"], "issue": "Табель записи не существует", "target": e["sheetId"]})
        return {"issues": bad, "total": len(bad), "checked": len(rows)}, None

    # ---------------------------------------------------------------- табель и согласование
    @reg("sheet.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "time", "view")
        rows = C.list_visible(db, cur, u, "timesheet")
        if p.get("status"):
            rows = [x for x in rows if x["status"] == p["status"]]
        return rows, None

    @reg("sheet.create")
    def h(db, cur, u, p):
        """Создание и заполнение табеля за период (неделя или месяц)."""
        C.guard(db, cur, u, "time", "create", {"userId": u["id"]})
        day = C.date(p.get("date") or today(), "Дата периода")
        kind = p.get("kind", "week")
        if kind not in ("week", "month"):
            E("Вид табеля: week/month")
        frm, to = week_bounds(day) if kind == "week" else month_bounds(day)
        user_id = p.get("userId") or u["id"]
        if user_id != u["id"]:
            C.guard(db, cur, u, "time", "approve")
        if C.user_row(db, cur, user_id).get("blocked"):
            E("Табель заблокированного сотрудника не создаётся", "USER_BLOCKED", 403)
        for s in C.all_rows(db, cur, "timesheet"):
            if s.get("userId") == user_id and s.get("from") == frm and s.get("to") == to and s["status"] != "Возвращён":
                E("Табель за период %s — %s уже существует (%s)" % (frm, to, s["code"]), "SHEET_EXISTS", 409)
        rows = entries_of(db, cur, user_id, frm, to)
        s = C.new_obj(db, cur, u, "timesheet", {})
        s.update(name="Табель %s — %s" % (frm, to), status="Заполнен", userId=user_id, kind=kind,
                 **{"from": frm, "to": to},
                 entries=[e["id"] for e in rows],
                 hours=round(sum(e["hours"] for e in rows), 2),
                 nonProjectHours=round(sum(e["hours"] for e in rows if not e.get("projectId")), 2),
                 norm=round(day_norm(db, cur, user_id) * C.workdays(frm, to), 2),
                 route=[{"role": "Руководитель подразделения", "user": None, "status": "Ожидает"}],
                 corrections=[])
        C.history(s, u, "Табель создан", {"entries": len(rows)})
        C.save(db, cur, "timesheet", s)
        C.audit(db, cur, u, "time", "Табель создан", "Табель", s["id"],
                {"code": s["code"], "period": [frm, to], "hours": s["hours"]})
        return s, C.msg("Табель создан", "%s · %s ч · записей: %d" % (s["code"], s["hours"], len(rows)))

    @reg("sheet.fill")
    def h(db, cur, u, p):
        s = C.writable(db, cur, u, "timesheet", C.get(db, cur, "timesheet", C.s(p, "id", required=True, label="Табель")))
        if s["status"] not in ("Черновик", "Заполнен", "Возвращён"):
            E("Перезаполняется табель в статусе «Черновик», «Заполнен» или «Возвращён»")
        rows = entries_of(db, cur, s["userId"], s["from"], s["to"])
        s["entries"] = [e["id"] for e in rows]
        s["hours"] = round(sum(e["hours"] for e in rows), 2)
        s["nonProjectHours"] = round(sum(e["hours"] for e in rows if not e.get("projectId")), 2)
        s["status"] = "Заполнен"
        C.history(s, u, "Табель перезаполнен", {"hours": s["hours"]})
        C.save(db, cur, "timesheet", s)
        return s, C.msg("Табель заполнен", "%s ч · записей: %d" % (s["hours"], len(rows)))

    @reg("sheet.submit")
    def h(db, cur, u, p):
        s = C.writable(db, cur, u, "timesheet", C.get(db, cur, "timesheet", C.s(p, "id", required=True, label="Табель")))
        if s["status"] not in ("Заполнен", "Возвращён"):
            E("Отправляется заполненный табель")
        rows = entries_of(db, cur, s["userId"], s["from"], s["to"])
        drafts = [e for e in rows if e["status"] == "Черновик"]
        for e in drafts:
            e["status"] = "Отправлена"
            e["sheetId"] = s["id"]
            db.save_ent(cur, "time", e)
        s["entries"] = [e["id"] for e in rows]
        s["hours"] = round(sum(e["hours"] for e in rows), 2)
        s["status"] = "Отправлен"
        s["submittedAt"] = now()
        s["submittedBy"] = u["id"]
        C.history(s, u, "Табель отправлен", {"entries": len(rows)})
        C.save(db, cur, "timesheet", s)
        C.notify_many(db, cur, [x for x in C.approvers(db, cur, "time") if x != s["userId"]], "time.sheet",
                      "Табель на утверждение: %s ч" % s["hours"],
                      "%s · период %s — %s" % (C.user_row(db, cur, s["userId"])["name"], s["from"], s["to"]),
                      "Табель", s["id"], dedupe_suffix="%s:%s" % (s["id"], s["submittedAt"]))
        C.audit(db, cur, u, "time", "Табель отправлен на согласование", "Табель", s["id"],
                {"code": s["code"], "hours": s["hours"], "entries": len(rows)})
        return s, C.msg("Табель отправлен", "Записей: %d · %s ч" % (len(rows), s["hours"]))

    @reg("sheet.approve")
    def h(db, cur, u, p):
        s = C.readable(db, cur, u, "timesheet", C.s(p, "id", required=True, label="Табель"))
        C.guard(db, cur, u, "time", "approve")
        if s["userId"] == u["id"]:
            E("Нельзя утверждать собственный табель", "SELF_APPROVAL", 403, "Разделение обязанностей")
        if s["status"] not in ("Отправлен", "На согласовании"):
            E("Утверждается отправленный табель (текущий статус: %s)" % s["status"])
        decision = p.get("decision", "approve")
        if decision not in ("approve", "reject"):
            E("Решение: approve/reject")
        rows = entries_of(db, cur, s["userId"], s["from"], s["to"])
        comment = C.s(p, "comment", maxlen=1000)
        for e in rows:
            if e["status"] == "Отправлена":
                e["status"] = "Утверждена" if decision == "approve" else "Отклонена"
                e["approvedBy"] = u["id"] if decision == "approve" else None
                e["sheetId"] = s["id"]
                attrs = dict(e.get("attrs") or {})
                attrs["approval"] = {"by": u["id"], "at": now(), "decision": decision, "comment": comment, "sheet": s["id"]}
                e["attrs"] = attrs
                db.save_ent(cur, "time", e)
        s["status"] = "Утверждён" if decision == "approve" else "Возвращён"
        s["approvedBy"] = u["id"]
        s["approvedAt"] = now()
        s["approvalComment"] = comment
        s["route"] = [{"role": "Руководитель подразделения", "user": u["id"],
                       "status": "Утверждено" if decision == "approve" else "Возвращено", "ts": now(), "comment": comment}]
        C.history(s, u, "Решение по табелю", {"decision": decision})
        C.save(db, cur, "timesheet", s)
        C.notify(db, cur, s["userId"], "time.sheet.result", "Табель " + s["status"].lower(),
                 "%s — %s · %s" % (s["from"], s["to"], comment[:200]), "Табель", s["id"],
                 dedupe="sheet.result:%s:%s" % (s["id"], s["status"]))
        C.audit(db, cur, u, "time", "Табель: " + s["status"].lower(), "Табель", s["id"],
                {"code": s["code"], "decision": decision, "entries": len(rows)})
        return s, C.msg("Табель " + s["status"].lower())

    @reg("sheet.close")
    def h(db, cur, u, p):
        """Закрытие отчётного периода: изменения возможны только по процедуре корректировки."""
        s = C.readable(db, cur, u, "timesheet", C.s(p, "id", required=True, label="Табель"))
        C.guard(db, cur, u, "time", "approve")
        if s["status"] != "Утверждён":
            E("Закрывается утверждённый табель")
        s["status"] = "Закрыт"
        s["closedAt"] = now()
        s["closedBy"] = u["id"]
        C.history(s, u, "Период закрыт", {})
        C.save(db, cur, "timesheet", s)
        C.audit(db, cur, u, "time", "Отчётный период закрыт", "Табель", s["id"],
                {"code": s["code"], "period": [s["from"], s["to"]]})
        return s, C.msg("Период закрыт", "Корректировка — только по процедуре")

    @reg("sheet.correct")
    def h(db, cur, u, p):
        """Корректировка закрытого периода: основание, новая запись, повторное согласование."""
        s = C.readable(db, cur, u, "timesheet", C.s(p, "id", required=True, label="Табель"))
        C.guard(db, cur, u, "time", "approve")
        if s["status"] != "Закрыт":
            E("Процедура корректировки применяется к закрытому периоду")
        reason = C.s(p, "reason", required=True, maxlen=1000, label="Основание корректировки")
        entry_id = C.s(p, "entryId", required=True, label="Корректируемая запись")
        e = g["get_req"](db, cur, "time", entry_id)
        if not (s["from"] <= e["date"] <= s["to"]) or e["userId"] != s["userId"]:
            E("Запись не относится к табелю этого сотрудника и периода")
        hours = C.n(p, "hours", lo=0.01, hi=12, label="Новое значение часов")
        before = e["hours"]
        attrs = dict(e.get("attrs") or {})
        attrs["corrections"] = (attrs.get("corrections") or []) + [
            {"ts": now(), "by": u["id"], "before": before, "after": hours, "reason": reason}]
        e["attrs"] = attrs
        e["hours"] = hours
        e["status"] = "Отправлена"
        e["approvedBy"] = None
        db.save_ent(cur, "time", e)
        s["corrections"] = (s.get("corrections") or []) + [
            {"ts": now(), "by": u["id"], "entryId": e["id"], "before": before, "after": hours, "reason": reason}]
        s["status"] = "На согласовании"
        s["closedAt"] = None
        C.history(s, u, "Корректировка закрытого периода", {"entry": e["id"], "reason": reason})
        C.save(db, cur, "timesheet", s)
        C.audit(db, cur, u, "time", "Корректировка закрытого периода", "Табель", s["id"],
                {"code": s["code"], "entry": e["id"], "before": before, "after": hours, "reason": reason},
                cat="AUDIT", level="warning")
        return {"sheet": s, "entry": e}, C.msg("Корректировка зарегистрирована", "Табель возвращён на согласование")

    @reg("sheet.card")
    def h(db, cur, u, p):
        s = C.readable(db, cur, u, "timesheet", C.s(p, "id", required=True, label="Табель"))
        rows = entries_of(db, cur, s["userId"], s["from"], s["to"])
        return {"sheet": s, "entries": rows,
                "byDay": {d: round(sum(e["hours"] for e in rows if e["date"] == d), 2)
                          for d in sorted({e["date"] for e in rows})},
                "route": s.get("route") or [], "corrections": s.get("corrections") or [],
                "history": s.get("history") or []}, None

    # связывание обработчиков, используемых внутри других операций
    core["time.nonproject"] = with_client_ref(core["time.nonproject"])
    h_nonproject = core["time.nonproject"]
    h_planfact = core["time.planfact"]


@C.collections
def labor_collections(db, cur, u):
    if "view" not in C.perms(db, cur, u).get("time", []):
        return {"timesheets": []}
    return {"timesheets": C.list_visible(db, cur, u, "timesheet")}
