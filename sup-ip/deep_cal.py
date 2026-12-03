# -*- coding: utf-8 -*-
"""Углубление M12 «Календарь» (ТТ-2 §2.21, §31): единая лента календарей, режимы
отображения, повторяющиеся события и три режима изменения серии, конфликты участников
и ресурсов, перенос системных событий через первичный модуль, экспорт/импорт ICS,
устойчивость к отказу отдельного источника, часовой пояс пользователя.

Календарь — представление: системные события (этапы M01, задачи M02, сроки документов M09,
поручения M16, занятость M05) не дублируются, а проецируются из первичных объектов
с серверной проверкой прав; изменение такого события выполняется в первичном модуле.
"""
import datetime
import json

import deepcore as C
from deepcore import E, clone, now, today, parseD, dISO, diffD

MODES = ["day", "week", "month", "year", "agenda"]
CALENDARS = ["personal", "project", "department", "resource", "system"]
REPEAT = ["none", "daily", "weekly", "monthly", "yearly"]
SERIES_MODES = ["one", "all", "following"]
EVENT_STATUS = ["Запланировано", "Проведено", "Отменено"]
READS = ["cal.feed", "cal.series.list", "cal.item"]


def bounds(mode, anchor=None, frm=None, to=None):
    d = parseD(anchor or today())
    if frm and to:
        return C.date_range(frm, to, "Период календаря")
    if mode == "day":
        return dISO(d), dISO(d)
    if mode == "week":
        return dISO(d - datetime.timedelta(days=d.weekday())), dISO(d + datetime.timedelta(days=6 - d.weekday()))
    if mode == "month":
        first = d.replace(day=1)
        nxt = (first + datetime.timedelta(days=31)).replace(day=1)
        return dISO(first), dISO(nxt - datetime.timedelta(days=1))
    if mode == "year":
        return dISO(d.replace(month=1, day=1)), dISO(d.replace(month=12, day=31))
    return dISO(d), dISO(d + datetime.timedelta(days=30))


def minutes(t):
    h, m = [int(x) for x in (t or "09:00").split(":")]
    return h * 60 + m


def series_dates(start, rule, count=0, until=None, limit=200):
    if rule == "none":
        return [start]
    d = parseD(start)
    out = []
    end = parseD(until) if until else None
    n = int(count or 0) or (12 if not end else limit)
    step = {"daily": lambda x: x + datetime.timedelta(days=1),
            "weekly": lambda x: x + datetime.timedelta(days=7),
            "monthly": lambda x: (x.replace(day=1) + datetime.timedelta(days=32)).replace(day=min(x.day, 28)),
            "yearly": lambda x: x.replace(year=x.year + 1)}[rule]
    cur = d
    for _ in range(min(n, limit)):
        out.append(dISO(cur))
        if end and cur >= end:
            break
        cur = step(cur)
    return out


def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]
    g["REV_KIND"].setdefault("cal", "calEvent")     # expectedRevision для cal.save/cal.move/cal.cancel

    def visible_events(db, cur, u):
        pol = g["access_policy"](db, cur, u)
        return [e for e in db.all_ent(cur, "calEvent") if g["object_visible"](db, cur, u, "calEvent", e, pol)]

    def system_items(db, cur, u, frm, to):
        """Проекция системных событий M01/M02/M05/M07/M09/M16.

        Каждый источник изолирован: отказ или отключение модуля даёт запись в errors[]
        и статус источника, но не блокирует ленту остальных календарей (AC-M12-28).
        """
        items, errors, sources = [], [], []
        pol = g["access_policy"](db, cur, u)
        perms = C.perms(db, cur, u)
        disabled = set((db.settings(cur) or {}).get("modulesDisabled") or [])

        def in_range(d):
            return bool(d) and frm <= str(d)[:10] <= to

        def add(kind, source, obj_id, title, date, extra=None):
            item = {"id": "%s:%s" % (kind, obj_id), "kind": kind, "source": source, "objectId": obj_id,
                    "title": title, "date": str(date)[:10], "time": "", "system": True,
                    "calendar": "system",
                    "late": bool(str(date)[:10] < today() and (extra or {}).get("status") not in
                                 ("Закрыта", "Принята", "Отменена", "Завершён", "Отменён")),
                    "editable": False}
            item.update(extra or {})
            items.append(item)

        def run(source, module, fn):
            if module in disabled:
                errors.append({"source": source, "code": "MODULE_DISABLED",
                               "message": "Модуль %s отключён администратором" % module})
                sources.append({"source": source, "module": module, "status": "off", "items": 0})
                return
            if "view" not in perms.get(module, []):
                sources.append({"source": source, "module": module, "status": "noaccess", "items": 0})
                return
            n0 = len(items)
            try:
                fn()
                sources.append({"source": source, "module": module, "status": "ok", "items": len(items) - n0})
            except Exception as ex:                               # noqa: BLE001 — изоляция источника
                del items[n0:]
                errors.append({"source": source, "code": "SOURCE_ERROR", "message": str(ex)})
                sources.append({"source": source, "module": module, "status": "error", "items": 0})

        def src_projects():
            for pr in db.all_ent(cur, "project"):
                if not g["object_visible"](db, cur, u, "project", pr, pol):
                    continue
                for key, label in (("start", "Начало проекта"), ("end", "Окончание проекта")):
                    if in_range(pr.get(key)):
                        add("project", "M01", pr["id"], "%s: %s" % (label, pr["name"]), pr[key],
                            {"projectId": pr["id"], "status": pr["status"]})

        def src_tasks():
            for t in db.all_ent(cur, "task"):
                if not g["object_visible"](db, cur, u, "task", t, pol):
                    continue
                if in_range(t.get("end")):
                    if t.get("type") == "directive":
                        src, kind, label = "M16", "task", "Поручение: "
                    elif t.get("type") == "stage":
                        src, kind, label = "M01", "stage", "Этап: "
                    elif t.get("type") == "milestone":
                        src, kind, label = "M02", "milestone", "Веха: "
                    else:
                        src, kind, label = "M02", "task", "Срок задачи: "
                    add(kind, src, t["id"], label + t["title"], t["end"],
                        {"projectId": t["projectId"], "status": t["status"], "assignee": t.get("assignee")})

        def src_docs():
            for d in db.all_ent(cur, "doc"):
                if not g["object_visible"](db, cur, u, "doc", d, pol):
                    continue
                attrs = d.get("attrs") or {}
                steps = (d.get("route") or {}).get("steps") or []
                pending = next((s.get("deadline") for s in steps
                                if s.get("deadline") and s.get("status") in ("Ожидает", "На согласовании")), "")
                due = attrs.get("reviewDate") or pending or attrs.get("dueDate") or ""
                if in_range(due):
                    add("doc", "M09", d["id"], "Документ: " + d["title"], due,
                        {"projectId": d.get("projectId"), "status": d["status"]})

        def src_control():
            for cp in C.list_visible(db, cur, u, "controlPoint"):
                if in_range(cp.get("planDate")):
                    add("controlPoint", "M07", cp["id"], "Контроль: " + cp["name"], cp["planDate"],
                        {"projectId": cp.get("projectId"), "status": cp.get("status"),
                         "assignee": cp.get("responsible"), "cpKind": cp.get("kind")})

        def src_meetings():
            for m in db.all_ent(cur, "meeting"):
                if not g["object_visible"](db, cur, u, "meeting", m, pol):
                    continue
                if in_range(m.get("date")):
                    add("meeting", "M16", m["id"], "Совещание: " + m["title"], m["date"],
                        {"time": m.get("time") or "", "status": m.get("status"),
                         "participants": [x.get("userId") for x in (m.get("participants") or [])
                                          if isinstance(x, dict) and x.get("userId")],
                         "projectId": (m.get("projects") or [None])[0]})

        def src_resources():
            for a in C.list_visible(db, cur, u, "assignment"):
                if a.get("status") == "Отменено":
                    continue
                if in_range(a.get("start")) or in_range(a.get("end")):
                    r = C.find(db, cur, "resource", a["resourceId"])
                    add("assignment", "M05", a["id"],
                        "Занятость: %s" % (r["name"] if r else a["resourceId"]),
                        a["start"] if in_range(a.get("start")) else a["end"],
                        {"projectId": a.get("projectId"), "resourceId": a["resourceId"],
                         "hours": a.get("hours")})

        run("M01", "portfolio", src_projects)
        run("M02", "tasks", src_tasks)
        run("M09", "docs", src_docs)
        run("M07", "control", src_control)
        run("M16", "meetings", src_meetings)
        run("M05", "resources", src_resources)
        return items, errors, sources

    @reg("cal.feed")
    def h(db, cur, u, p):
        """Единая лента: пользовательские и системные события, режимы и фильтры."""
        C.guard(db, cur, u, "calendar", "view")
        mode = p.get("mode", "month")
        if mode not in MODES:
            E("Режим календаря: %s" % ", ".join(MODES))
        frm, to = bounds(mode, p.get("anchor"), p.get("from"), p.get("to"))
        cals = C.lst(p, "calendars", default=CALENDARS, maxlen=10, label="Календари")
        bad = [c for c in cals if c not in CALENDARS]
        if bad:
            E("Неизвестный календарь: %s" % ", ".join(bad))
        f = p.get("filters") or {}
        if not isinstance(f, dict) or any(k not in ("projectId", "assignee", "type", "status", "text",
                                                    "resourceId", "late", "participant") for k in f):
            E("Неизвестный фильтр календаря")
        tz = C.i(p, "tzOffset", default=0, lo=-720, hi=840, label="Смещение часового пояса, мин")
        items = []
        for e in visible_events(db, cur, u):
            attrs = e.get("attrs") or {}
            status = attrs.get("status", "Запланировано")
            kind_cal = ("resource" if attrs.get("resourceId") else
                        "project" if attrs.get("projectId") else
                        "department" if attrs.get("department") else "personal")
            if kind_cal not in cals:
                continue
            if not (frm <= e["date"] <= to):
                continue
            items.append({"id": e["id"], "kind": "event", "source": "M12", "objectId": e["id"],
                          "calendar": kind_cal, "department": attrs.get("department"),
                          "title": e["title"], "date": e["date"], "time": e.get("time") or "",
                          "type": e.get("type"), "participants": e.get("participants") or [],
                          "projectId": attrs.get("projectId"), "resourceId": attrs.get("resourceId"),
                          "durationMin": attrs.get("durationMin", 60), "status": status,
                          "seriesId": attrs.get("seriesId"), "system": False, "editable": True,
                          "late": bool(e["date"] < today() and status == "Запланировано"),
                          "tzOffset": attrs.get("tzOffset", 0),
                          "timeLocal": "%02d:%02d" % divmod((minutes(e.get("time")) + tz - int(attrs.get("tzOffset", 0))) % 1440, 60)})
        errors, sources = [], []
        if "system" in cals:
            sys_items, errors, sources = system_items(db, cur, u, frm, to)
            items += sys_items
        if f.get("projectId"):
            items = [x for x in items if x.get("projectId") == f["projectId"]]
        if f.get("assignee"):
            items = [x for x in items if x.get("assignee") == f["assignee"] or
                     f["assignee"] in (x.get("participants") or [])]
        if f.get("participant"):
            items = [x for x in items if f["participant"] in (x.get("participants") or [])]
        if f.get("type"):
            items = [x for x in items if x.get("type") == f["type"] or x["kind"] == f["type"]]
        if f.get("status"):
            items = [x for x in items if x.get("status") == f["status"]]
        if f.get("resourceId"):
            items = [x for x in items if x.get("resourceId") == f["resourceId"]]
        if f.get("late"):
            items = [x for x in items if x["late"]]
        if f.get("text"):
            items = [x for x in items if str(f["text"]).lower() in x["title"].lower()]
        items.sort(key=lambda x: (x["date"], x.get("time") or "", x["title"]))
        rcal = None
        if p.get("resourceId"):
            try:
                r = C.readable(db, cur, u, "resource", p["resourceId"])
                rcal = C.find(db, cur, "resCalendar", r.get("calendarId")) or None
            except g["RpcError"]:
                rcal = None                          # нет прав на ресурс — общий производственный календарь
        days, day_info = {}, {}
        dcur, dend = parseD(frm), parseD(to)
        while dcur <= dend:
            iso = dISO(dcur)
            wd = C.workdays_in(iso, iso, rcal) > 0
            day_info[iso] = {"workday": wd, "capacityDays": C.workdays_in(iso, iso, rcal)}
            dcur += datetime.timedelta(days=1)
        for x in items:
            days.setdefault(x["date"], []).append(x["id"])
            x["workday"] = day_info.get(x["date"], {}).get("workday", True)
        by_source = {}
        for x in items:
            by_source[x["source"]] = by_source.get(x["source"], 0) + 1
        return {"mode": mode, "modes": MODES, "calendars": cals, "available": CALENDARS,
                "period": {"from": frm, "to": to}, "items": items, "errors": errors, "sources": sources,
                "days": days, "dayInfo": day_info, "bySource": by_source, "total": len(items),
                "workdays": sum(1 for v in day_info.values() if v["workday"]),
                "filters": f, "tzOffset": tz, "late": sum(1 for x in items if x["late"]),
                "ts": now()}, None

    @reg("cal.item")
    def h(db, cur, u, p):
        """Карточка события календаря с указанием первичного объекта для перехода."""
        C.guard(db, cur, u, "calendar", "view")
        id_ = C.s(p, "id", required=True, label="Событие")
        if ":" in id_:
            kind, obj_id = id_.split(":", 1)
            mapping = {"project": ("project", "portfolio"), "task": ("task", "tasks"),
                       "doc": ("doc", "docs"), "assignment": (None, "resources"),
                       "controlPoint": (None, "control"), "meeting": ("meeting", "meetings")}
            ent, mod = mapping.get(kind, (None, "calendar"))
            if ent:
                obj = db.get_ent(cur, ent, obj_id)
            else:
                obj = C.find(db, cur, "assignment" if kind == "assignment" else "controlPoint", obj_id)
            if not obj:
                E("Первичный объект не найден", "NOT_FOUND", 404)
            C.guard(db, cur, u, mod, "view")
            return {"system": True, "kind": kind, "module": mod, "object": obj,
                    "editAction": {"project": "project.update", "task": "task.update",
                                   "doc": "doc.status", "assignment": "asg.move",
                                   "controlPoint": "cp.save", "meeting": "meeting.update"}[kind]}, None
        e = g["get_req"](db, cur, "calEvent", id_)
        C.guard(db, cur, u, "calendar", "view", e)
        return {"system": False, "kind": "event", "module": "calendar", "object": e,
                "editAction": "cal.save"}, None

    @reg("cal.series")
    def h(db, cur, u, p):
        """Создание серии повторяющихся событий (правило, число повторов или дата окончания)."""
        C.guard(db, cur, u, "calendar", "create")
        rule = p.get("repeat", "weekly")
        if rule not in REPEAT or rule == "none":
            E("Правило повторения: %s" % ", ".join(x for x in REPEAT if x != "none"))
        start = C.date(C.s(p, "date", required=True, label="Дата начала"), "Дата начала")
        dates = series_dates(start, rule, C.i(p, "count", default=0, lo=0, hi=200, label="Число повторов"),
                             p.get("until"))
        if p.get("until"):
            C.date(p["until"], "Дата окончания серии")
        sid = C.uid("ser")
        made = []
        for d in dates:
            payload = dict(p)
            for k in ("repeat", "count", "until", "id", "mode", "expectedRevision"):
                payload.pop(k, None)
            payload["date"] = d
            e, _ = core["cal.save"](db, cur, u, payload)
            e = db.get_ent(cur, "calEvent", e["id"])
            attrs = dict(e.get("attrs") or {})
            attrs.update(seriesId=sid, seriesRule=rule, seriesStart=start, seriesIndex=len(made))
            e["attrs"] = attrs
            db.save_ent(cur, "calEvent", e)
            made.append(e["id"])
        C.audit(db, cur, u, "calendar", "Создана серия событий", "Серия", sid,
                {"rule": rule, "count": len(made), "start": start})
        return {"seriesId": sid, "rule": rule, "events": made, "dates": dates}, \
            C.msg("Серия создана", "Событий: %d · %s" % (len(made), rule))

    @reg("cal.series.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calendar", "view")
        out = {}
        for e in visible_events(db, cur, u):
            sid = (e.get("attrs") or {}).get("seriesId")
            if sid:
                out.setdefault(sid, {"seriesId": sid, "rule": e["attrs"].get("seriesRule"),
                                     "events": []})["events"].append({"id": e["id"], "date": e["date"],
                                                                      "status": (e.get("attrs") or {}).get("status", "Запланировано")})
        return list(out.values()), None

    @reg("cal.series.edit")
    def h(db, cur, u, p):
        """Три режима изменения серии: один экземпляр, вся серия, начиная с экземпляра."""
        e = g["get_req"](db, cur, "calEvent", C.s(p, "id", required=True, label="Событие"))
        C.guard(db, cur, u, "calendar", "edit", e)
        attrs = e.get("attrs") or {}
        sid = attrs.get("seriesId")
        if not sid:
            E("Событие не входит в серию", "NOT_SERIES")
        mode = p.get("mode", "one")
        if mode not in SERIES_MODES:
            E("Режим изменения серии: one/all/following")
        peers = [x for x in visible_events(db, cur, u) if (x.get("attrs") or {}).get("seriesId") == sid]
        peers.sort(key=lambda x: x["date"])
        if mode == "one":
            targets = [e]
        elif mode == "all":
            targets = peers
        else:
            targets = [x for x in peers if x["date"] >= e["date"]]
        changed = []
        delta = C.i(p, "shiftDays", default=0, lo=-365, hi=365, label="Сдвиг, дней")
        for t in targets:
            before = {"date": t["date"], "time": t.get("time"), "title": t["title"]}
            if p.get("title"):
                t["title"] = C.s(p, "title", maxlen=300)
            if p.get("time"):
                t["time"] = g["check_time"](p["time"])
            if delta:
                t["date"] = dISO(parseD(t["date"]) + datetime.timedelta(days=delta))
            if p.get("status"):
                if p["status"] not in EVENT_STATUS:
                    E("Статус события: %s" % ", ".join(EVENT_STATUS))
                a = dict(t.get("attrs") or {})
                a["status"] = p["status"]
                t["attrs"] = a
            a = dict(t.get("attrs") or {})
            a["seriesEdit"] = {"mode": mode, "ts": now(), "by": u["id"], "before": before}
            t["attrs"] = a
            db.save_ent(cur, "calEvent", t)
            changed.append(t["id"])
        C.notify_many(db, cur, e.get("participants") or [], "calendar.series", "Изменена серия событий",
                      "%s · режим %s · событий: %d" % (e["title"], mode, len(changed)), "Событие", e["id"],
                      dedupe_suffix="%s:%s" % (sid, now()))
        C.audit(db, cur, u, "calendar", "Изменение серии событий", "Серия", sid,
                {"mode": mode, "changed": len(changed)})
        return {"seriesId": sid, "mode": mode, "changed": changed}, \
            C.msg("Серия изменена", "Режим: %s · событий: %d" % (mode, len(changed)))

    @reg("cal.cancel")
    def h(db, cur, u, p):
        """Отмена события: запись и история сохраняются (ТЗ M12 §8)."""
        e = g["get_req"](db, cur, "calEvent", C.s(p, "id", required=True, label="Событие"))
        C.guard(db, cur, u, "calendar", "edit", e)
        attrs = dict(e.get("attrs") or {})
        history = list(attrs.get("history") or [])
        history.append({"ts": now(), "by": u["id"], "action": "cancel",
                        "reason": C.s(p, "reason", required=True, maxlen=500, label="Основание отмены"),
                        "date": e["date"], "time": e.get("time")})
        attrs["status"] = "Отменено"
        attrs["history"] = history[-100:]
        e["attrs"] = attrs
        db.save_ent(cur, "calEvent", e)
        C.notify_many(db, cur, e.get("participants") or [], "calendar.cancelled", "Событие отменено",
                      "%s · %s" % (e["title"], attrs["history"][-1]["reason"]), "Событие", e["id"],
                      dedupe_suffix="%s:%s" % (e["id"], now()))
        C.audit(db, cur, u, "calendar", "Событие отменено", "Событие", e["id"],
                {"title": e["title"], "reason": attrs["history"][-1]["reason"]}, cat="AUDIT")
        return e, C.msg("Событие отменено", "История события сохранена")

    def ics_text(events, title="Календарь СУП-ИП"):
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SUPIP//M12//RU", "CALSCALE:GREGORIAN",
                 "X-WR-CALNAME:%s" % title]
        for e in events:
            d = e["date"].replace("-", "")
            t = (e.get("time") or "09:00").replace(":", "") + "00"
            dur = int((e.get("attrs") or {}).get("durationMin") or 60)
            end_min = minutes(e.get("time")) + dur
            lines += ["BEGIN:VEVENT", "UID:%s@supip" % e["id"],
                      "DTSTAMP:%sT%s" % (d, t), "DTSTART:%sT%s" % (d, t),
                      "DURATION:PT%dM" % dur,
                      "SUMMARY:%s" % str(e["title"]).replace(",", "\\,").replace(";", "\\;"),
                      "DESCRIPTION:%s" % str(e.get("note") or "").replace("\n", "\\n"),
                      "STATUS:%s" % ("CANCELLED" if (e.get("attrs") or {}).get("status") == "Отменено" else "CONFIRMED"),
                      "END:VEVENT"]
        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"

    @reg("cal.ics")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calendar", "export")
        frm, to = bounds(p.get("mode", "month"), p.get("anchor"), p.get("from"), p.get("to"))
        events = [e for e in visible_events(db, cur, u) if frm <= e["date"] <= to]
        text = ics_text(events)
        C.audit(db, cur, u, "calendar", "Выгрузка календаря в ICS", "Календарь", "",
                {"events": len(events), "period": [frm, to]}, cat="INTEGRATION")
        return {"name": "calendar_%s_%s.ics" % (frm, to), "format": "ics", "events": len(events),
                "base64": g["base64"].b64encode(text.encode("utf-8")).decode()}, None

    @reg("cal.importIcs")
    def h(db, cur, u, p):
        """Импорт ICS: разбор VEVENT, протокол ошибок, пакет импорта для отката."""
        C.guard(db, cur, u, "calendar", "create")
        text = C.s(p, "data", required=True, maxlen=1_000_000, label="Данные ICS")
        if "BEGIN:VCALENDAR" not in text:
            E("Ожидается файл ICS (BEGIN:VCALENDAR)", "BAD_ICS")
        batch = C.uid("ics")
        created, errors, skipped = [], [], 0
        for block in text.split("BEGIN:VEVENT")[1:]:
            body = block.split("END:VEVENT")[0]
            fields = {}
            for line in body.replace("\r\n", "\n").replace("\n ", "").split("\n"):
                if ":" in line:
                    k, v = line.split(":", 1)
                    fields[k.split(";")[0].strip().upper()] = v.strip()
            try:
                raw = fields.get("DTSTART", "")
                if len(raw) < 8:
                    E("Нет даты DTSTART")
                date = "%s-%s-%s" % (raw[0:4], raw[4:6], raw[6:8])
                C.date(date, "Дата события")
                time = (raw[9:11] + ":" + raw[11:13]) if len(raw) >= 13 else "09:00"
                title = (fields.get("SUMMARY") or "Событие импорта").replace("\\,", ",").replace("\\;", ";")[:300]
                if fields.get("STATUS") == "CANCELLED":
                    skipped += 1
                    continue
                e, _ = core["cal.save"](db, cur, u, {"title": title, "date": date, "time": time,
                                                     "note": (fields.get("DESCRIPTION") or "")[:1000],
                                                     "importBatch": batch})
                created.append(e["id"])
            except g["RpcError"] as ex:
                errors.append({"uid": fields.get("UID", ""), "message": str(ex)})
        C.audit(db, cur, u, "calendar", "Импорт календаря из ICS", "Календарь", batch,
                {"created": len(created), "errors": len(errors), "skipped": skipped}, cat="INTEGRATION")
        return {"batch": batch, "created": created, "errors": errors, "skipped": skipped}, \
            C.msg("Импорт ICS выполнен", "Событий: %d · ошибок: %d" % (len(created), len(errors)))
