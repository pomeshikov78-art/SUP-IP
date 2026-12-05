# -*- coding: utf-8 -*-
"""Углубление M05 «Ресурсы» и M12 «Календарь» (ТТ-2 §2.25, §28, §12).

M05: реестр ресурсов (персональные, групповые, материально-технические), полная карточка,
     компетенции и их актуальность, рабочие и индивидуальные календари, назначения на задачи
     с проверкой доступности и компетенций, матрица загрузки и компетенций, контроль загрузки,
     конфликты ресурсов, сценарное планирование с утверждением и применением по ревизиям,
     прогноз загрузки и отчётность.
M12: полный состав события, проверка конфликтов, ресурсный календарь, перенос с подтверждением,
     импорт/экспорт, разграничение прав.

Расчёт доступной мощности выполняется по календарю ресурса: рабочие дни минус выходные,
праздники и отсутствия. Факт (M06) и план (M05) не суммируются — двойной учёт исключён.
"""
import datetime
import json

import deepcore as C
from deepcore import E, clone, now, today, parseD, dISO, diffD

C.register("resource", "resources", "resources", "РС", "res", "global", "Ресурс")
C.register("resCalendar", "res_calendars", "resources", "КЛ", "rcal", "global", "Календарь ресурса")
C.register("assignment", "assignments", "resources", "НЗ", "asg", "project", "Назначение ресурса")
C.register("resScenario", "res_scenarios", "resources", "СЦ", "scn", "global", "Сценарий перераспределения")

RES_KINDS = ["Персональный", "Групповой", "Материально-технический"]
RES_STATUS = ["Активен", "Ограниченно доступен", "Неактивен"]
COMP_LEVELS = [1, 2, 3, 4, 5]
CAL_KINDS = ["Общий", "Индивидуальный", "Сменный"]
EVENT_TYPES = ["Событие", "Совещание", "Контрольная точка", "Отсутствие", "Работы", "Праздник"]
SCENARIO_STATUS = ["Черновик", "Сравнен", "Утверждён", "Применён", "Отклонён"]
READS = ["res.list", "res.card", "res.matrix", "res.whatif", "res.competenceMatrix", "res.match", "res.conflicts",
         "res.forecast", "rcal.list", "rcal.capacity", "asg.list", "scn.list",
         "cal.conflicts", "cal.resource", "cal.list"]


# ---------------------------------------------------------------- календарь и мощность
def calendar_of(db, cur, resource):
    cid = (resource or {}).get("calendarId")
    if cid:
        cal = C.find(db, cur, "resCalendar", cid)
        if cal:
            return cal
    cur.execute("SELECT * FROM res_calendars WHERE status='Действует' ORDER BY created_at LIMIT 1")
    r = cur.fetchone()
    if r:
        return C.row2obj("resCalendar", r)
    return {"workdays": [1, 2, 3, 4, 5], "hoursPerDay": 8, "holidays": [], "exceptions": []}


def absences_of(db, cur, resource):
    out = list(resource.get("absences") or [])
    uid_ = resource.get("userId")
    if uid_:
        row = C.user_row(db, cur, uid_)
        out += [dict(a, source="M14") for a in (row.get("absences") or [])]
    return out


def day_capacity(db, cur, resource, cal, day):
    """Доступная мощность ресурса на дату: 0 в выходной/праздник/отсутствие."""
    if resource.get("kind") == "Материально-технический":
        return float(resource.get("quantity") or 0)
    if day in (cal.get("holidays") or []):
        return 0.0
    exc = next((x for x in (cal.get("exceptions") or []) if x["date"] == day), None)
    if exc:
        return float(exc.get("hours") or 0)
    if (parseD(day).weekday() + 1) not in (cal.get("workdays") or [1, 2, 3, 4, 5]):
        return 0.0
    for a in absences_of(db, cur, resource):
        if a["from"] <= day <= a["to"]:
            return 0.0
    base = float(resource.get("capacity") or cal.get("hoursPerDay") or 8)
    return base


def absence_reason(db, cur, u, resource, day):
    """Чувствительные причины отсутствия раскрываются только управляющим ресурсами (TP-M05-34)."""
    privileged = u["role"] in ("admin", "head") or "edit" in C.perms(db, cur, u).get("resources", [])
    for a in absences_of(db, cur, resource):
        if a["from"] <= day <= a["to"]:
            return (a.get("reason") or "Недоступен") if privileged else "Недоступен"
    return None


def resource_hours(db, cur, resource):
    """Плановые часы ресурса: назначения M05, при их отсутствии — задачи M02 связанного сотрудника."""
    out = []
    for a in C.all_rows(db, cur, "assignment"):
        if a.get("resourceId") == resource["id"] and a.get("status") != "Отменено":
            out.append({"id": a["id"], "source": "M05", "taskId": a.get("taskId"), "start": a["start"],
                        "end": a["end"], "hours": float(a.get("hours") or 0), "units": float(a.get("units") or 100)})
    if out:
        return out
    uid_ = resource.get("userId")
    if not uid_:
        return out
    for t in db.all_ent(cur, "task"):
        if t.get("assignee") == uid_ and t["status"] not in C.G["DONE_ST"] + ["Отменена"] and t.get("planHours"):
            out.append({"id": t["id"], "source": "M02", "taskId": t["id"], "start": t["start"], "end": t["end"],
                        "hours": float(t["planHours"]), "units": 100.0})
    return out


def spread(hours, start, end, cal):
    """Равномерное распределение часов по рабочим дням периода."""
    wd = C.workdays_in(start, end, cal)
    if wd <= 0:
        return {}
    per = float(hours) / wd
    out, d = {}, parseD(start)
    stop = parseD(end)
    while d <= stop:
        iso = dISO(d)
        if C.workdays_in(iso, iso, cal) > 0:
            out[iso] = per
        d += datetime.timedelta(days=1)
    return out


def load_row(db, cur, u, resource, days, with_fact=True):
    cal = calendar_of(db, cur, resource)
    items = resource_hours(db, cur, resource)
    per_day = {d: 0.0 for d in days}
    tasks_by_day = {d: [] for d in days}
    for it in items:
        for d, h in spread(it["hours"], it["start"], it["end"], cal).items():
            if d in per_day:
                per_day[d] += h
                tasks_by_day[d].append(it["taskId"] or it["id"])
    fact = {d: 0.0 for d in days}
    if with_fact and resource.get("userId"):
        cur.execute("SELECT date, SUM(hours) AS h FROM time_entries WHERE user_id=%s AND status='Утверждена' "
                    "AND date=ANY(%s) GROUP BY date", (resource["userId"], days))
        for r in cur.fetchall():
            fact[r["date"]] = float(r["h"] or 0)
    cells = []
    warn = (db.settings(cur) or {}).get("loadWarn", 85)
    over = (db.settings(cur) or {}).get("loadOver", 100)
    for d in days:
        cap = day_capacity(db, cur, resource, cal, d)
        reason = absence_reason(db, cur, u, resource, d)
        plan = round(per_day[d], 2)
        pct = round(100 * plan / cap) if cap else (999 if plan else 0)
        cells.append({"date": d, "capacity": round(cap, 2), "plan": plan, "fact": round(fact[d], 2),
                      "free": round(max(0.0, cap - plan), 2), "pct": pct,
                      "state": "absence" if reason else ("weekend" if cap == 0 else
                                                        ("over" if pct > over else ("warn" if pct > warn else ("idle" if not plan else "ok")))),
                      "reason": reason, "tasks": tasks_by_day[d],
                      "overload": bool(cap and pct > over) or bool(plan and cap == 0)})
    work = [c for c in cells if c["state"] not in ("absence", "weekend")]
    return {"resourceId": resource["id"], "code": resource["code"], "name": resource["name"],
            "kind": resource.get("kind"), "department": resource.get("department", ""),
            "cells": cells, "avg": round(sum(c["pct"] for c in work) / len(work)) if work else 0,
            "planTotal": round(sum(c["plan"] for c in cells), 2),
            "factTotal": round(sum(c["fact"] for c in cells), 2),
            "capacityTotal": round(sum(c["capacity"] for c in cells), 2),
            "freeTotal": round(sum(c["free"] for c in cells), 2),
            "overloads": sum(1 for c in cells if c["overload"])}


def period_days(p, default=14):
    frm = p.get("from") or today()
    to = p.get("to") or C.D(default - 1)
    C.date_range(frm, to, "Горизонт")
    n = diffD(to, frm) + 1
    if n > 366:
        E("Горизонт расчёта: не более 366 дней")
    return [dISO(parseD(frm) + datetime.timedelta(days=k)) for k in range(n)]


def resources_visible(db, cur, u, p=None):
    rows = C.list_visible(db, cur, u, "resource")
    p = p or {}
    if p.get("kind"):
        rows = [r for r in rows if r.get("kind") == p["kind"]]
    if p.get("department"):
        rows = [r for r in rows if r.get("department") == p["department"]]
    if p.get("skill"):
        rows = [r for r in rows if any(c["skill"] == p["skill"] for c in r.get("competencies") or [])]
    if p.get("status"):
        rows = [r for r in rows if r.get("status") == p["status"]]
    if p.get("text"):
        rows = [r for r in rows if str(p["text"]).lower() in (r["name"] + r["code"]).lower()]
    return rows


def conflicts(db, cur, u, days, resources=None):
    """Конфликты: перегрузка, пересечение назначений, отсутствие, дефицит компетенций."""
    out = []
    resources = resources if resources is not None else resources_visible(db, cur, u)
    for r in resources:
        row = load_row(db, cur, u, r, days)
        for c in row["cells"]:
            if c["overload"]:
                out.append({"type": "overload", "severity": "high", "resourceId": r["id"], "resource": r["name"],
                            "date": c["date"], "plan": c["plan"], "capacity": c["capacity"], "pct": c["pct"],
                            "reason": "План %s ч при доступной мощности %s ч" % (c["plan"], c["capacity"]),
                            "tasks": c["tasks"]})
            if c["state"] == "absence" and c["plan"]:
                out.append({"type": "absence", "severity": "high", "resourceId": r["id"], "resource": r["name"],
                            "date": c["date"], "plan": c["plan"], "capacity": 0,
                            "reason": "Назначение в период недоступности", "tasks": c["tasks"]})
        items = resource_hours(db, cur, r)
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                if a["taskId"] == b["taskId"]:
                    continue
                if C.overlap(a["start"], a["end"], b["start"], b["end"]) and a["units"] + b["units"] > 100:
                    out.append({"type": "overlap", "severity": "medium", "resourceId": r["id"], "resource": r["name"],
                                "date": max(a["start"], b["start"]), "assignments": [a["id"], b["id"]],
                                "reason": "Пересекающиеся назначения: суммарная занятость %d%%" % (a["units"] + b["units"])})
        for c in r.get("competencies") or []:
            if c.get("validTo") and c["validTo"] < today():
                out.append({"type": "competenceExpired", "severity": "low", "resourceId": r["id"], "resource": r["name"],
                            "date": c["validTo"], "reason": "Компетенция «%s» просрочена" % c["skill"]})
    return out


def project_load(db, cur, u, project_id, days=30):
    """Прогноз загрузки по проекту (панель ресурсов M04/M05)."""
    horizon = [dISO(parseD(today()) + datetime.timedelta(days=k)) for k in range(days)]
    rows = []
    for r in resources_visible(db, cur, u):
        items = [x for x in resource_hours(db, cur, r)
                 if x["taskId"] and (db.get_ent(cur, "task", x["taskId"]) or {}).get("projectId") == project_id]
        if not items:
            continue
        cal = calendar_of(db, cur, r)
        per_day = {d: 0.0 for d in horizon}
        for it in items:
            for d, h in spread(it["hours"], it["start"], it["end"], cal).items():
                if d in per_day:
                    per_day[d] += h
        caps = {d: day_capacity(db, cur, r, cal, d) for d in horizon}
        rows.append({"resourceId": r["id"], "name": r["name"],
                     "plan": round(sum(per_day.values()), 2),
                     "capacity": round(sum(caps.values()), 2),
                     "overloadDays": sum(1 for d in horizon if caps[d] and per_day[d] > caps[d]),
                     "peakPct": max([round(100 * per_day[d] / caps[d]) for d in horizon if caps[d]] or [0])})
    return {"horizon": {"from": horizon[0], "to": horizon[-1]}, "resources": rows,
            "overloaded": sum(1 for x in rows if x["overloadDays"]),
            "note": "План — назначения M05 (при их отсутствии — задачи M02); факт M06 в прогноз не добавляется"}


def task_resources(db, cur, u, task_id):
    out = []
    for a in C.all_rows(db, cur, "assignment"):
        if a.get("taskId") != task_id:
            continue
        r = C.find(db, cur, "resource", a.get("resourceId"))
        if not r or not C.visible(db, cur, u, "resource", r):
            continue
        out.append({"assignmentId": a["id"], "resourceId": r["id"], "name": r["name"], "kind": r.get("kind"),
                    "hours": a.get("hours"), "units": a.get("units"), "start": a["start"], "end": a["end"],
                    "status": a.get("status")})
    return out


def resource_data(db, cur, p, existing=None):
    d = clone(existing) if existing else {"kind": "Персональный", "userId": None, "category": "", "unit": "чел·ч",
                                          "capacity": 8, "quantity": 0, "department": "", "calendarId": None,
                                          "competencies": [], "members": [], "absences": [], "rate": 0,
                                          "notes": "", "sensitivity": "Обычная"}
    if "kind" in p:
        if p["kind"] not in RES_KINDS:
            E("Вид ресурса: %s" % ", ".join(RES_KINDS))
        d["kind"] = p["kind"]
    for k in ("category", "unit", "department", "notes", "sensitivity"):
        if k in p:
            d[k] = C.s(p, k, maxlen=1000)
    if "userId" in p:
        d["userId"] = p["userId"] or None
        if d["userId"]:
            row = C.user_row(db, cur, d["userId"])
            d.setdefault("department", row.get("department") or "")
            if not d.get("capacity"):
                d["capacity"] = row.get("capacity") or 8
    if "capacity" in p:
        d["capacity"] = C.n(p, "capacity", lo=0, hi=24, label="Норма, ч/день")
    if "quantity" in p:
        d["quantity"] = C.n(p, "quantity", lo=0, hi=1_000_000, label="Количество")
    if "rate" in p:
        d["rate"] = C.n(p, "rate", lo=0, hi=1_000_000, label="Ставка")
    if "calendarId" in p:
        d["calendarId"] = p["calendarId"] or None
        if d["calendarId"]:
            C.get(db, cur, "resCalendar", d["calendarId"])
    if "members" in p:
        d["members"] = [str(x)[:40] for x in C.lst(p, "members", maxlen=200, label="Состав группового ресурса")]
    if "absences" in p:
        out = []
        for a in C.lst(p, "absences", maxlen=200, label="Периоды недоступности"):
            C.date_range(a["from"], a["to"], "Недоступность")
            out.append({"from": a["from"], "to": a["to"], "reason": str(a.get("reason") or "Недоступен")[:200],
                        "sensitive": bool(a.get("sensitive"))})
        d["absences"] = out
    if "competencies" in p:
        out = []
        for c in C.lst(p, "competencies", maxlen=100, label="Компетенции"):
            skill = str(c.get("skill") or "").strip()[:100]
            if not skill:
                E("Наименование компетенции обязательно")
            level = int(c.get("level") or 1)
            if level not in COMP_LEVELS:
                E("Уровень компетенции: 1…5")
            item = {"skill": skill, "level": level, "validTo": c.get("validTo") or "",
                    "confirmedBy": c.get("confirmedBy"), "note": str(c.get("note") or "")[:300]}
            if item["validTo"]:
                C.date(item["validTo"], "Срок действия компетенции")
            out.append(item)
        d["competencies"] = out
    if d["kind"] == "Персональный" and not d.get("userId"):
        E("Персональный ресурс должен быть связан с сотрудником справочника")
    if d["kind"] == "Групповой" and not d.get("members"):
        E("Групповой ресурс должен содержать состав")
    if d["kind"] == "Материально-технический" and not d.get("unit"):
        E("Материально-технический ресурс: укажите единицу измерения")
    return C.json_size(d, 100_000, "Карточка ресурса")


def assignment_check(db, cur, u, r, data, exclude_id=None):
    """Проверка назначения: доступность, компетенции, пересечения, мощность (TP-M05-13/14/18)."""
    problems, warnings = [], []
    cal = calendar_of(db, cur, r)
    days = [dISO(parseD(data["start"]) + datetime.timedelta(days=k))
            for k in range(diffD(data["end"], data["start"]) + 1)]
    if len(days) > 730:
        E("Период назначения: не более 730 дней")
    free = sum(day_capacity(db, cur, r, cal, d) for d in days)
    if free <= 0:
        problems.append({"code": "NO_CAPACITY", "message": "Ресурс недоступен на всём периоде назначения"})
    required = data.get("requiredSkills") or []
    have = {c["skill"]: c for c in r.get("competencies") or []}
    for sk in required:
        c = have.get(sk)
        if not c:
            problems.append({"code": "NO_COMPETENCE", "message": "Нет компетенции «%s»" % sk})
        elif c.get("validTo") and c["validTo"] < data["end"]:
            warnings.append({"code": "COMPETENCE_EXPIRES", "message": "Компетенция «%s» истекает %s" % (sk, c["validTo"])})
    other = [a for a in C.all_rows(db, cur, "assignment")
             if a.get("resourceId") == r["id"] and a["id"] != exclude_id and a.get("status") != "Отменено"]
    for a in other:
        if C.overlap(a["start"], a["end"], data["start"], data["end"]):
            if float(a.get("units") or 0) + float(data.get("units") or 0) > 100:
                warnings.append({"code": "OVERLAP", "message": "Пересечение с назначением %s: занятость %d%%"
                                 % (a["code"], float(a.get("units") or 0) + float(data.get("units") or 0))})
    per_day = spread(float(data.get("hours") or 0), data["start"], data["end"], cal)
    busy = {d: 0.0 for d in days}
    for a in other:
        for d, h in spread(float(a.get("hours") or 0), a["start"], a["end"], cal).items():
            if d in busy:
                busy[d] += h
    over = [d for d in days if day_capacity(db, cur, r, cal, d) and
            busy[d] + per_day.get(d, 0) > day_capacity(db, cur, r, cal, d) + 1e-9]
    if over:
        warnings.append({"code": "OVERLOAD", "message": "Перегрузка в дни: %s" % ", ".join(over[:10]), "days": over})
    return {"free": round(free, 2), "problems": problems, "warnings": warnings,
            "available": not problems, "overloadDays": over}


def scenario_metrics(db, cur, u, changes_map, days):
    rows = [load_row(db, cur, u, r, days) for r in resources_visible(db, cur, u)]
    return {"plan": round(sum(x["planTotal"] for x in rows), 2),
            "capacity": round(sum(x["capacityTotal"] for x in rows), 2),
            "free": round(sum(x["freeTotal"] for x in rows), 2),
            "overloads": sum(x["overloads"] for x in rows),
            "resources": len(rows), "assignments": len(changes_map)}


def init(g):
    reg = g["reg"]

    # ---------------------------------------------------------------- M05: реестр ресурсов
    @reg("res.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        return {"items": resources_visible(db, cur, u, p),
                "kinds": RES_KINDS, "statuses": RES_STATUS,
                "skills": sorted({c["skill"] for r in C.all_rows(db, cur, "resource") for c in r.get("competencies") or []})}, None

    @reg("res.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "edit" if p.get("id") else "create")
        if p.get("id"):
            C.check_rev(db, cur, "resource", p)
            r = C.writable(db, cur, u, "resource", C.get(db, cur, "resource", p["id"]))
        else:
            r = C.new_obj(db, cur, u, "resource", p)
        r["name"] = C.s(p, "name", default=r.get("name"), maxlen=200, required=True, label="Наименование ресурса")
        r["status"] = p.get("status") if p.get("status") in RES_STATUS else (r.get("status") or "Активен")
        r.update(resource_data(db, cur, p, C.data_part(r)))
        C.history(r, u, "Карточка ресурса сохранена", {"kind": r["kind"], "competencies": len(r["competencies"])})
        C.save(db, cur, "resource", r)
        C.audit(db, cur, u, "resources", "Ресурс сохранён", "Ресурс", r["id"],
                {"code": r["code"], "kind": r["kind"], "name": r["name"]})
        return r, C.msg("Ресурс сохранён", "%s · %s" % (r["code"], r["kind"]))

    @reg("res.card")
    def h(db, cur, u, p):
        r = C.readable(db, cur, u, "resource", C.s(p, "id", required=True, label="Ресурс"))
        cal = calendar_of(db, cur, r)
        days = period_days(p, 14)
        privileged = u["role"] in ("admin", "head") or "edit" in C.perms(db, cur, u).get("resources", [])
        card = clone(r)
        if not privileged:
            card["absences"] = [dict(a, reason="Недоступен") for a in card.get("absences") or []]
            card.pop("rate", None)
        fact = 0.0
        if r.get("userId"):
            cur.execute("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries WHERE user_id=%s AND status='Утверждена'",
                        (r["userId"],))
            fact = float(cur.fetchone()["h"] or 0)
        return {"resource": card, "calendar": cal, "load": load_row(db, cur, u, r, days),
                "assignments": [a for a in C.list_visible(db, cur, u, "assignment") if a.get("resourceId") == r["id"]],
                "factHours": round(fact, 2),
                "competencies": card.get("competencies") or [],
                "sensitiveHidden": not privileged}, None

    @reg("res.competence")
    def h(db, cur, u, p):
        r = C.writable(db, cur, u, "resource", C.get(db, cur, "resource", C.s(p, "id", required=True, label="Ресурс")))
        comps = list(r.get("competencies") or [])
        skill = C.s(p, "skill", required=True, maxlen=100, label="Компетенция")
        op = p.get("op", "set")
        if op == "remove":
            comps = [c for c in comps if c["skill"] != skill]
        else:
            level = C.i(p, "level", lo=1, hi=5, label="Уровень компетенции")
            valid = p.get("validTo") or ""
            if valid:
                C.date(valid, "Срок действия компетенции")
            item = next((c for c in comps if c["skill"] == skill), None)
            if item:
                item.update(level=level, validTo=valid, confirmedBy=u["id"], confirmedAt=now())
            else:
                comps.append({"skill": skill, "level": level, "validTo": valid, "confirmedBy": u["id"], "confirmedAt": now()})
        r["competencies"] = comps
        C.history(r, u, "Компетенции изменены", {"skill": skill, "op": op})
        C.save(db, cur, "resource", r)
        C.audit(db, cur, u, "resources", "Компетенции ресурса изменены", "Ресурс", r["id"], {"skill": skill, "op": op})
        return r, C.msg("Компетенции сохранены")

    @reg("res.deactivate")
    def h(db, cur, u, p):
        r = C.writable(db, cur, u, "resource", C.get(db, cur, "resource", C.s(p, "id", required=True, label="Ресурс")))
        active = [a for a in C.all_rows(db, cur, "assignment")
                  if a.get("resourceId") == r["id"] and a.get("status") not in ("Отменено", "Закрыто") and a["end"] >= today()]
        if active and not p.get("force"):
            E("У ресурса %d действующих назначений. Перенесите их или подтвердите деактивацию (force=true)."
              % len(active), "ACTIVE_ASSIGNMENTS", 409, "Деактивация ресурса")
        r["status"] = "Неактивен"
        r["deactivatedAt"] = now()
        r["deactivatedBy"] = u["id"]
        for a in active:
            a["status"] = "Отменено"
            C.history(a, u, "Отменено при деактивации ресурса")
            C.save(db, cur, "assignment", a)
        C.save(db, cur, "resource", r)
        C.audit(db, cur, u, "resources", "Ресурс деактивирован", "Ресурс", r["id"],
                {"code": r["code"], "cancelled": len(active)}, level="warning")
        return r, C.msg("Ресурс деактивирован", "История назначений сохранена")

    @reg("res.delete")
    def h(db, cur, u, p):
        r = C.writable(db, cur, u, "resource", C.get(db, cur, "resource", C.s(p, "id", required=True, label="Ресурс")), "delete")
        used = [a for a in C.all_rows(db, cur, "assignment") if a.get("resourceId") == r["id"]]
        if used:
            E("Ресурс используется в %d назначениях — деактивируйте его вместо удаления" % len(used), "DEPENDENCY", 409)
        C.drop(db, cur, "resource", r["id"])
        C.audit(db, cur, u, "resources", "Ресурс удалён", "Ресурс", r["id"], {"code": r["code"]}, cat="AUDIT", level="warning")
        return True, C.msg("Ресурс удалён")

    # ---------------------------------------------------------------- M05: календари
    @reg("rcal.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        return C.list_visible(db, cur, u, "resCalendar"), None

    @reg("rcal.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "edit")
        if p.get("id"):
            C.check_rev(db, cur, "resCalendar", p)
            c = C.writable(db, cur, u, "resCalendar", C.get(db, cur, "resCalendar", p["id"]))
        else:
            c = C.new_obj(db, cur, u, "resCalendar", p)
        c["name"] = C.s(p, "name", default=c.get("name") or "Рабочий календарь", maxlen=200, required=True)
        c["status"] = "Действует"
        data = C.data_part(c)
        data.setdefault("kind", "Общий")
        data.setdefault("workdays", [1, 2, 3, 4, 5])
        data.setdefault("hoursPerDay", 8)
        data.setdefault("holidays", [])
        data.setdefault("exceptions", [])
        if "kind" in p:
            if p["kind"] not in CAL_KINDS:
                E("Вид календаря: %s" % ", ".join(CAL_KINDS))
            data["kind"] = p["kind"]
        if "workdays" in p:
            wd = C.lst(p, "workdays", maxlen=7, label="Рабочие дни")
            if any(int(x) not in range(1, 8) for x in wd):
                E("Рабочие дни: 1 (пн) … 7 (вс)")
            data["workdays"] = sorted({int(x) for x in wd})
        if "hoursPerDay" in p:
            data["hoursPerDay"] = C.n(p, "hoursPerDay", lo=0, hi=24, label="Норма часов в день")
        if "holidays" in p:
            data["holidays"] = sorted({C.date(str(x), "Праздник") for x in C.lst(p, "holidays", maxlen=400)})
        if "exceptions" in p:
            out = []
            for x in C.lst(p, "exceptions", maxlen=400, label="Исключения календаря"):
                out.append({"date": C.date(x["date"], "Дата исключения"),
                            "hours": float(x.get("hours") or 0), "reason": str(x.get("reason") or "")[:200]})
            data["exceptions"] = out
        if "resourceId" in p:
            data["resourceId"] = p["resourceId"] or None
            if data["resourceId"]:
                C.get(db, cur, "resource", data["resourceId"])
            data["kind"] = "Индивидуальный" if data["resourceId"] else data["kind"]
        c.update(data)
        C.save(db, cur, "resCalendar", c)
        C.audit(db, cur, u, "resources", "Календарь ресурса сохранён", "Календарь", c["id"],
                {"name": c["name"], "kind": c["kind"], "holidays": len(c["holidays"])})
        return c, C.msg("Календарь сохранён", c["code"])

    @reg("rcal.capacity")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        r = C.readable(db, cur, u, "resource", C.s(p, "resourceId", required=True, label="Ресурс"))
        days = period_days(p, 30)
        cal = calendar_of(db, cur, r)
        cells = [{"date": d, "capacity": day_capacity(db, cur, r, cal, d),
                  "reason": absence_reason(db, cur, u, r, d)} for d in days]
        return {"resourceId": r["id"], "calendar": cal, "cells": cells,
                "total": round(sum(c["capacity"] for c in cells), 2),
                "workdays": sum(1 for c in cells if c["capacity"] > 0)}, None

    @reg("rcal.delete")
    def h(db, cur, u, p):
        c = C.writable(db, cur, u, "resCalendar", C.get(db, cur, "resCalendar", p["id"]))
        used = [r for r in C.all_rows(db, cur, "resource") if r.get("calendarId") == c["id"]]
        if used:
            E("Календарь используется ресурсами: %s" % ", ".join(r["code"] for r in used[:5]), "DEPENDENCY", 409)
        C.drop(db, cur, "resCalendar", c["id"])
        C.audit(db, cur, u, "resources", "Календарь удалён", "Календарь", c["id"], {}, cat="AUDIT", level="warning")
        return True, C.msg("Календарь удалён")

    # ---------------------------------------------------------------- M05: назначения
    @reg("asg.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        rows = C.list_visible(db, cur, u, "assignment")
        if p.get("resourceId"):
            rows = [a for a in rows if a.get("resourceId") == p["resourceId"]]
        if p.get("taskId"):
            rows = [a for a in rows if a.get("taskId") == p["taskId"]]
        return rows, None

    @reg("asg.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "edit")
        if p.get("id"):
            C.check_rev(db, cur, "assignment", p)
            a = C.writable(db, cur, u, "assignment", C.get(db, cur, "assignment", p["id"]))
        else:
            a = C.new_obj(db, cur, u, "assignment", p)
        rid = C.s(p, "resourceId", default=a.get("resourceId"), required=True, label="Ресурс")
        r = C.readable(db, cur, u, "resource", rid)
        if r.get("status") == "Неактивен":
            E("Ресурс деактивирован — назначение невозможно", "RESOURCE_INACTIVE")
        tid = C.s(p, "taskId", default=a.get("taskId"), required=True, label="Задача")
        t = C.task(db, cur, tid)
        C.guard(db, cur, u, "tasks", "view", t)
        data = C.data_part(a)
        data.update(resourceId=rid, taskId=tid)
        data["start"] = C.date(p.get("start") or data.get("start") or t["start"], "Начало назначения")
        data["end"] = C.date(p.get("end") or data.get("end") or t["end"], "Окончание назначения")
        C.date_range(data["start"], data["end"], "Назначение")
        data["units"] = C.n(p, "units", default=data.get("units", 100), lo=1, hi=200, label="Занятость, %")
        data["hours"] = C.n(p, "hours", default=data.get("hours", t.get("planHours") or 0), lo=0, hi=1_000_000, label="Часы")
        data["requiredSkills"] = [str(x)[:100] for x in C.lst(p, "requiredSkills", default=data.get("requiredSkills", []), maxlen=20)]
        data["role"] = C.s(p, "role", default=data.get("role", "Исполнитель"), maxlen=100)
        check = assignment_check(db, cur, u, r, data, a["id"])
        if not check["available"] and not p.get("force"):
            E("Назначение отклонено: %s" % "; ".join(x["message"] for x in check["problems"]),
              check["problems"][0]["code"], 400, "Проверка назначения")
        if check["warnings"] and not p.get("confirm") and not p.get("force"):
            E("Назначение требует подтверждения: %s" % "; ".join(x["message"] for x in check["warnings"]),
              "ASSIGNMENT_WARNING", 409, "Конфликт загрузки")
        a.update(data)
        a["projectId"] = t["projectId"]
        a["name"] = "%s → %s" % (r["name"], t["code"])
        a["status"] = p.get("status") if p.get("status") in ("Планируется", "Подтверждено", "Отменено", "Закрыто") else "Подтверждено"
        a["check"] = check
        C.history(a, u, "Назначение сохранено", {"hours": a["hours"], "units": a["units"]})
        C.save(db, cur, "assignment", a)
        C.audit(db, cur, u, "resources", "Назначение ресурса сохранено", "Назначение", a["id"],
                {"resource": r["code"], "task": t["code"], "hours": a["hours"], "units": a["units"],
                 "warnings": [w["code"] for w in check["warnings"]]})
        return a, C.msg("Назначение сохранено", "%s · %s ч · %d%%" % (a["code"], a["hours"], a["units"]))

    @reg("asg.move")
    def h(db, cur, u, p):
        a = C.writable(db, cur, u, "assignment", C.get(db, cur, "assignment", C.s(p, "id", required=True, label="Назначение")))
        r = C.readable(db, cur, u, "resource", a["resourceId"])
        before = {"start": a["start"], "end": a["end"], "resourceId": a["resourceId"]}
        if p.get("resourceId"):
            r = C.readable(db, cur, u, "resource", p["resourceId"])
            a["resourceId"] = r["id"]
        if p.get("delta") is not None:
            delta = C.i(p, "delta", lo=-730, hi=730, label="Сдвиг, дней")
            a["start"] = dISO(parseD(a["start"]) + datetime.timedelta(days=delta))
            a["end"] = dISO(parseD(a["end"]) + datetime.timedelta(days=delta))
        if p.get("start"):
            a["start"] = C.date(p["start"], "Начало")
        if p.get("end"):
            a["end"] = C.date(p["end"], "Окончание")
        C.date_range(a["start"], a["end"], "Назначение")
        check = assignment_check(db, cur, u, r, a, a["id"])
        if (check["problems"] or check["warnings"]) and not p.get("confirm"):
            E("Перенос требует подтверждения: %s" % "; ".join(x["message"] for x in check["problems"] + check["warnings"]),
              "ASSIGNMENT_WARNING", 409, "Проверка переноса")
        a["check"] = check
        C.history(a, u, "Назначение перенесено", {"before": before, "after": {"start": a["start"], "end": a["end"]}})
        C.save(db, cur, "assignment", a)
        C.audit(db, cur, u, "resources", "Назначение перенесено", "Назначение", a["id"],
                {"before": before, "after": {"start": a["start"], "end": a["end"], "resourceId": a["resourceId"]}})
        return a, C.msg("Назначение перенесено", a["code"])

    @reg("asg.delete")
    def h(db, cur, u, p):
        a = C.writable(db, cur, u, "assignment", C.get(db, cur, "assignment", p["id"]))
        a["status"] = "Отменено"
        C.history(a, u, "Назначение отменено")
        C.save(db, cur, "assignment", a)
        C.audit(db, cur, u, "resources", "Назначение отменено", "Назначение", a["id"], {"code": a["code"]}, level="warning")
        return a, C.msg("Назначение отменено", "Запись сохранена в истории")

    # ---------------------------------------------------------------- M05: матрицы и подбор
    @reg("res.matrix")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        days = period_days(p, 14)
        rows = [load_row(db, cur, u, r, days) for r in resources_visible(db, cur, u, p)]
        return {"days": days, "rows": rows,
                "thresholds": {"warn": (db.settings(cur) or {}).get("loadWarn", 85),
                               "over": (db.settings(cur) or {}).get("loadOver", 100)},
                "totals": {"plan": round(sum(r["planTotal"] for r in rows), 2),
                           "capacity": round(sum(r["capacityTotal"] for r in rows), 2),
                           "fact": round(sum(r["factTotal"] for r in rows), 2),
                           "overloads": sum(r["overloads"] for r in rows)}, "ts": now()}, None

    @reg("res.whatif")
    def h(db, cur, u, p):
        """Сценарий перераспределения загрузки на общей модели «что если».

        Часть плановых часов отдающего ресурса (`fromResourceId`) передаётся принимающему
        (`toResourceId`): видно, сколько дней перегрузки снимается и не возникает ли она
        у принимающего. Ничего не записывается — применение выполняется назначениями M05
        с проверкой версий.
        """
        C.guard(db, cur, u, "resources", "view")
        days = period_days(p, 14)
        src_id = C.s(p, "fromResourceId", required=True, label="Отдающий ресурс")
        dst_id = C.s(p, "toResourceId", required=True, label="Принимающий ресурс")
        if src_id == dst_id:
            E("Отдающий и принимающий ресурсы должны различаться", "SAME_RESOURCE")
        percent = C.n(p, "percent", default=50, lo=5, hi=100, label="Передаваемая доля перегрузки, %")
        visible = {r["id"]: r for r in resources_visible(db, cur, u, p)}
        if src_id not in visible or dst_id not in visible:
            E("Ресурс недоступен вашей роли", "FORBIDDEN", 403)
        rows = [load_row(db, cur, u, r, days, with_fact=False) for r in (visible[src_id], visible[dst_id])]
        src, dst = rows[0], rows[1]
        th = {"warn": (db.settings(cur) or {}).get("loadWarn", 85),
              "over": (db.settings(cur) or {}).get("loadOver", 100)}
        share = percent / 100.0

        def over_hours(row):
            """Часы сверх нормы: именно их и передаёт сценарий."""
            return round(sum(max(0.0, c["plan"] - c["capacity"]) for c in row["cells"]), 2)

        moved_by_day = []
        total_moved = 0.0
        for cs, cd in zip(src["cells"], dst["cells"]):
            excess = max(0.0, cs["plan"] - cs["capacity"])
            move = round(excess * share, 2)
            if move:
                moved_by_day.append({"date": cs["date"], "hours": move, "capacity": cd["capacity"],
                                     "toPlan": round(cd["plan"] + move, 2)})
                total_moved += move

        def after(row, delta_by_date):
            cells = []
            over = 0
            for c in row["cells"]:
                plan = round(c["plan"] + delta_by_date.get(c["date"], 0.0), 2)
                pct = round(100 * plan / c["capacity"]) if c["capacity"] else (999 if plan else 0)
                is_over = bool(c["capacity"] and pct > th["over"]) or bool(plan and c["capacity"] == 0)
                over += 1 if is_over else 0
                cells.append({"date": c["date"], "capacity": c["capacity"], "plan": plan,
                              "pct": pct, "state": c["state"], "overload": is_over})
            work = [c for c in cells if c["state"] not in ("absence", "weekend")]
            return {"cells": cells, "planTotal": round(sum(c["plan"] for c in cells), 2),
                    "overloads": over,
                    "avg": round(sum(c["pct"] for c in work) / len(work)) if work else 0}

        subtract = {d["date"]: -d["hours"] for d in moved_by_day}
        add = {d["date"]: d["hours"] for d in moved_by_day}
        src_after = after(src, subtract)
        dst_after = after(dst, add)
        pairs = [{"resourceId": src["resourceId"], "name": src["name"], "role": "отдаёт",
                  "planBefore": src["planTotal"], "planAfter": src_after["planTotal"],
                  "overloadsBefore": src["overloads"], "overloadsAfter": src_after["overloads"],
                  "maxPctBefore": max([c["pct"] for c in src["cells"]] or [0]),
                  "maxPctAfter": max([c["pct"] for c in src_after["cells"]] or [0])},
                 {"resourceId": dst["resourceId"], "name": dst["name"], "role": "принимает",
                  "planBefore": dst["planTotal"], "planAfter": dst_after["planTotal"],
                  "overloadsBefore": dst["overloads"], "overloadsAfter": dst_after["overloads"],
                  "maxPctBefore": max([c["pct"] for c in dst["cells"]] or [0]),
                  "maxPctAfter": max([c["pct"] for c in dst_after["cells"]] or [0])}]
        overload_before = src["overloads"] + dst["overloads"]
        overload_after = src_after["overloads"] + dst_after["overloads"]
        return {"horizon": {"from": days[0], "to": days[-1], "days": len(days)},
                "scenario": {"fromResourceId": src_id, "toResourceId": dst_id, "percent": percent},
                "impact": {"movedHours": round(total_moved, 2), "freedOverloadHours": round(over_hours(src) * share, 2),
                           "overloadsBefore": overload_before, "overloadsAfter": overload_after,
                           "overloadsDelta": overload_after - overload_before,
                           "newOverloads": max(0, overload_after - overload_before),
                           "solved": max(0, overload_before - overload_after)},
                "pairs": pairs, "days": moved_by_day,
                "chart": {"labels": [x["date"][5:] for x in moved_by_day],
                          "values": [x["hours"] for x in moved_by_day], "unit": "ч"},
                "thresholds": th,
                "assumptions": ["Передаются только часы сверх нормы отдающего ресурса",
                                "Мощность принимающего не увеличивается: сценарий показывает риск новой перегрузки",
                                "Компетенции и доступность не проверяются — это делает назначение M05",
                                "Сценарий не сохраняется в БД"],
                "ts": now()}, None

    @reg("res.competenceMatrix")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        rows = resources_visible(db, cur, u, p)
        skills = sorted({c["skill"] for r in rows for c in r.get("competencies") or []})
        matrix = []
        for r in rows:
            have = {c["skill"]: c for c in r.get("competencies") or []}
            matrix.append({"resourceId": r["id"], "name": r["name"],
                           "cells": [{"skill": sk, "level": (have.get(sk) or {}).get("level", 0),
                                      "expired": bool((have.get(sk) or {}).get("validTo") and have[sk]["validTo"] < today())}
                                     for sk in skills]})
        return {"skills": skills, "rows": matrix}, None

    @reg("res.match")
    def h(db, cur, u, p):
        """Подбор исполнителя: компетенции, доступность, загрузка (AC-M05-12/13)."""
        C.guard(db, cur, u, "resources", "view")
        skills = [str(x) for x in C.lst(p, "skills", maxlen=20, label="Требуемые компетенции")]
        start = C.date(p.get("start") or today(), "Начало")
        end = C.date(p.get("end") or C.D(7), "Окончание")
        C.date_range(start, end, "Период подбора")
        hours = C.n(p, "hours", default=8, lo=0, hi=100000, label="Требуемые часы")
        days = [dISO(parseD(start) + datetime.timedelta(days=k)) for k in range(diffD(end, start) + 1)]
        out = []
        for r in resources_visible(db, cur, u, {"status": "Активен"}):
            if r.get("kind") == "Материально-технический":
                continue
            data = {"start": start, "end": end, "hours": hours, "units": 100, "requiredSkills": skills}
            chk = assignment_check(db, cur, u, r, data)
            row = load_row(db, cur, u, r, days, with_fact=False)
            out.append({"resourceId": r["id"], "name": r["name"], "kind": r.get("kind"),
                        "competencies": {c["skill"]: c["level"] for c in r.get("competencies") or []},
                        "missing": [x["message"] for x in chk["problems"] if x["code"] == "NO_COMPETENCE"],
                        "free": chk["free"], "avgLoad": row["avg"], "overloadDays": len(chk["overloadDays"]),
                        "suitable": chk["available"] and not chk["overloadDays"],
                        "warnings": [w["message"] for w in chk["warnings"]]})
        out.sort(key=lambda x: (not x["suitable"], len(x["missing"]), x["avgLoad"]))
        return {"candidates": out, "required": skills, "period": {"from": start, "to": end}}, None

    @reg("res.conflicts")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        days = period_days(p, 14)
        items = conflicts(db, cur, u, days)
        return {"items": items, "total": len(items),
                "byType": {t: sum(1 for x in items if x["type"] == t) for t in ("overload", "absence", "overlap", "competenceExpired")},
                "horizon": {"from": days[0], "to": days[-1]}}, None

    @reg("res.forecast")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        days = period_days(p, 30)
        rows = [load_row(db, cur, u, r, days, with_fact=False) for r in resources_visible(db, cur, u, p)]
        return {"horizon": {"from": days[0], "to": days[-1]}, "rows": rows,
                "deficit": round(sum(max(0, r["planTotal"] - r["capacityTotal"]) for r in rows), 2),
                "reserve": round(sum(r["freeTotal"] for r in rows), 2),
                "note": "Прогноз строится по плановым назначениям и календарю доступности"}, None

    @reg("res.report")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        days = period_days(p, 14)
        rows = [load_row(db, cur, u, r, days) for r in resources_visible(db, cur, u, p)]
        head = ["Код", "Ресурс", "Вид", "Подразделение", "План, ч", "Мощность, ч", "Факт, ч", "Свободно, ч", "Средняя загрузка, %", "Дней перегрузки"]
        body = [[r["code"], r["name"], r["kind"], r["department"], r["planTotal"], r["capacityTotal"],
                 r["factTotal"], r["freeTotal"], r["avg"], r["overloads"]] for r in rows]
        if p.get("format"):
            return C.export(db, cur, u, "resources", "Загрузка ресурсов", head, body, p["format"],
                            subtitle="Период %s — %s" % (days[0], days[-1])), None
        return {"headers": head, "rows": body, "horizon": {"from": days[0], "to": days[-1]}}, None

    @reg("res.risks")
    def h(db, cur, u, p):
        """Передача ресурсных конфликтов в реестр рисков M08 (AC-M05-24).

        Повторный вызов не дублирует риски: ключ конфликта хранится в attrs ресурсного риска.
        """
        C.guard(db, cur, u, "resources", "view")
        C.guard(db, cur, u, "risks", "create")
        days = period_days(p, 14)
        items = [x for x in conflicts(db, cur, u, days)
                 if x["type"] in ("overload", "absence", "competenceExpired")]
        if p.get("resourceId"):
            items = [x for x in items if x["resourceId"] == p["resourceId"]]
        known = {}
        for r in db.all_ent(cur, "risk"):
            key = (r.get("attrs") or {}).get("resourceConflictKey")
            if key:
                known[key] = r
        created, existing, skipped = [], [], []
        for x in items:
            tasks = [t for t in (x.get("tasks") or []) if db.get_ent(cur, "task", t)]
            t = db.get_ent(cur, "task", tasks[0]) if tasks else None
            pid = p.get("projectId") or (t or {}).get("projectId")
            if not pid:
                skipped.append({"resourceId": x["resourceId"], "reason": "Конфликт вне проекта — риск не создаётся"})
                continue
            key = "%s:%s:%s" % (x["type"], x["resourceId"], x["date"])
            if key in known:
                existing.append(known[key]["id"])
                continue
            score = {"overload": (4, 4), "absence": (3, 4), "competenceExpired": (3, 3)}[x["type"]]
            r, _ = g["HANDLERS"]["risk.create"](db, cur, u, {
                "title": "Ресурсный конфликт: %s · %s" % (x["resource"], x["reason"])[:300],
                "projectId": pid, "cat": "Ресурсные", "strategy": "Снижение",
                "owner": p.get("owner") or (t or {}).get("assignee") or u["id"],
                "review": C.D(7), "status": "Открыт", "p": score[0], "i": score[1],
                "desc": "%s · дата %s · источник M05" % (x["reason"], x["date"]),
                "cause": x["reason"], "consequence": "Срыв срока задачи и перерасход трудозатрат проекта",
                "force": True})
            r["attrs"] = dict(r.get("attrs") or {}, resourceConflictKey=key, resourceId=x["resourceId"],
                              source="M05", conflictType=x["type"], conflictDate=x["date"],
                              cause=x["reason"], consequence="Срыв срока задачи и перерасход трудозатрат проекта")
            r["links"] = ([{"kind": "resource", "id": x["resourceId"], "ts": now(), "by": u["id"]}]
                          + [{"kind": "task", "id": tid, "ts": now(), "by": u["id"]} for tid in tasks[:10]])
            db.save_ent(cur, "risk", r)
            known[key] = r
            created.append(r["id"])
            C.notify(db, cur, r["owner"], "resource.conflict", "Ресурсный конфликт передан в M08",
                     "%s · %s" % (x["resource"], x["reason"]), "Риск", r["id"],
                     dedupe="res.conflict:%s:%s" % (key, r["owner"]))
        C.audit(db, cur, u, "resources", "Ресурсные конфликты переданы в реестр рисков", "Риск", "",
                {"created": len(created), "existing": len(existing), "skipped": len(skipped)})
        return {"created": created, "existing": existing, "skipped": skipped, "conflicts": len(items)}, \
            C.msg("Риски по ресурсам", "Создано: %d · уже зарегистрировано: %d" % (len(created), len(existing)))

    # ---------------------------------------------------------------- M05: сценарии
    @reg("scn.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "view")
        return C.list_visible(db, cur, u, "resScenario"), None

    @reg("scn.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "resources", "edit")
        if p.get("id"):
            C.check_rev(db, cur, "resScenario", p)
            s = C.writable(db, cur, u, "resScenario", C.get(db, cur, "resScenario", p["id"]))
            if s.get("status") in ("Применён", "Утверждён"):
                E("Утверждённый сценарий не изменяется: создайте новый", "SCENARIO_LOCKED", 409)
        else:
            s = C.new_obj(db, cur, u, "resScenario", p)
        s["name"] = C.s(p, "name", default=s.get("name") or "Сценарий перераспределения", maxlen=200, required=True)
        s["status"] = "Черновик"
        changes = C.lst(p, "changes", default=s.get("changes", []), maxlen=500, label="Изменения сценария")
        base = {}
        for ch in changes:
            if not isinstance(ch, dict) or ch.get("op") not in ("reassign", "shift", "hours", "units", "remove", "add"):
                E("Операция сценария: reassign/shift/hours/units/remove/add")
            if ch.get("assignmentId"):
                a = C.readable(db, cur, u, "assignment", ch["assignmentId"])
                base[a["id"]] = {"revision": a["revision"], "resourceId": a["resourceId"], "taskId": a["taskId"],
                                 "start": a["start"], "end": a["end"], "hours": a["hours"], "units": a["units"]}
        s["changes"] = changes
        s["base"] = base
        s["horizon"] = p.get("horizon") or s.get("horizon") or {"from": today(), "to": C.D(29)}
        C.history(s, u, "Сценарий сохранён", {"changes": len(changes)})
        C.save(db, cur, "resScenario", s)
        C.audit(db, cur, u, "resources", "Сценарий перераспределения сохранён", "Сценарий", s["id"],
                {"name": s["name"], "changes": len(changes)})
        return s, C.msg("Сценарий сохранён", "%s · изменений: %d" % (s["code"], len(changes)))

    def apply_changes(db, cur, u, s, dry=True):
        """Применение изменений сценария к копии назначений (dry) либо к БД."""
        current = {a["id"]: clone(a) for a in C.all_rows(db, cur, "assignment")}
        touched = []
        for ch in s.get("changes") or []:
            aid = ch.get("assignmentId")
            if ch["op"] == "add":
                nid = C.uid("asg")
                current[nid] = {"id": nid, "code": "СЦ-" + nid[-4:], "resourceId": ch.get("resourceId"),
                                "taskId": ch.get("taskId"), "start": ch.get("start"), "end": ch.get("end"),
                                "hours": float(ch.get("hours") or 0), "units": float(ch.get("units") or 100),
                                "status": "Планируется", "projectId": ch.get("projectId"), "revision": 0}
                touched.append(nid)
                continue
            a = current.get(aid)
            if not a:
                E("Назначение сценария не найдено: %s" % aid, "NOT_FOUND", 404)
            if ch["op"] == "remove":
                a["status"] = "Отменено"
            elif ch["op"] == "reassign":
                a["resourceId"] = ch.get("resourceId") or a["resourceId"]
            elif ch["op"] == "shift":
                delta = int(ch.get("delta") or 0)
                a["start"] = dISO(parseD(a["start"]) + datetime.timedelta(days=delta))
                a["end"] = dISO(parseD(a["end"]) + datetime.timedelta(days=delta))
            elif ch["op"] == "hours":
                a["hours"] = float(ch.get("hours") or 0)
            elif ch["op"] == "units":
                a["units"] = float(ch.get("units") or 100)
            touched.append(aid)
        return current, touched

    def metrics_of(db, cur, u, mapping, days):
        totals = {"plan": 0.0, "capacity": 0.0, "overloads": 0}
        for r in resources_visible(db, cur, u):
            cal = calendar_of(db, cur, r)
            per_day = {d: 0.0 for d in days}
            for a in mapping.values():
                if a.get("resourceId") != r["id"] or a.get("status") == "Отменено":
                    continue
                for d, hh in spread(float(a.get("hours") or 0), a["start"], a["end"], cal).items():
                    if d in per_day:
                        per_day[d] += hh
            for d in days:
                cap = day_capacity(db, cur, r, cal, d)
                totals["capacity"] += cap
                totals["plan"] += per_day[d]
                if cap and per_day[d] > cap + 1e-9:
                    totals["overloads"] += 1
                if not cap and per_day[d]:
                    totals["overloads"] += 1
        return {"plan": round(totals["plan"], 2), "capacity": round(totals["capacity"], 2),
                "free": round(max(0.0, totals["capacity"] - totals["plan"]), 2),
                "overloads": totals["overloads"], "assignments": sum(1 for a in mapping.values() if a.get("status") != "Отменено")}

    @reg("scn.compare")
    def h(db, cur, u, p):
        s = C.readable(db, cur, u, "resScenario", C.s(p, "id", required=True, label="Сценарий"))
        hz = s.get("horizon") or {}
        days = period_days(hz, 30)
        before = {a["id"]: clone(a) for a in C.all_rows(db, cur, "assignment")}
        after, touched = apply_changes(db, cur, u, s)
        mb, ma = metrics_of(db, cur, u, before, days), metrics_of(db, cur, u, after, days)
        s["comparison"] = {"before": mb, "after": ma, "ts": now(),
                           "delta": {k: round(ma[k] - mb[k], 2) for k in mb}}
        if s["status"] == "Черновик":
            s["status"] = "Сравнен"
        C.save(db, cur, "resScenario", s)
        return {"id": s["id"], "before": mb, "after": ma, "delta": s["comparison"]["delta"],
                "touched": touched, "horizon": {"from": days[0], "to": days[-1]}}, None

    @reg("scn.approve")
    def h(db, cur, u, p):
        s = C.readable(db, cur, u, "resScenario", C.s(p, "id", required=True, label="Сценарий"))
        C.guard(db, cur, u, "resources", "approve")
        decision = p.get("decision", "approve")
        if decision not in ("approve", "reject"):
            E("Решение по сценарию: approve/reject")
        if not s.get("comparison") and decision == "approve":
            E("Сценарий утверждается после сравнения с текущим планом", "NEED_COMPARISON")
        s["status"] = "Утверждён" if decision == "approve" else "Отклонён"
        s["approvedBy"] = u["id"]
        s["approvedAt"] = now()
        s["approvalComment"] = C.s(p, "comment", maxlen=1000)
        C.history(s, u, "Решение по сценарию", {"status": s["status"]})
        C.save(db, cur, "resScenario", s)
        C.audit(db, cur, u, "resources", "Сценарий: " + s["status"].lower(), "Сценарий", s["id"],
                {"code": s["code"], "decision": decision})
        return s, C.msg("Сценарий " + s["status"].lower())

    @reg("scn.apply")
    def h(db, cur, u, p):
        s = C.readable(db, cur, u, "resScenario", C.s(p, "id", required=True, label="Сценарий"))
        C.guard(db, cur, u, "resources", "approve")
        if s["status"] != "Утверждён":
            E("Применяется только утверждённый сценарий (текущий статус: %s)" % s["status"], "SCENARIO_NOT_APPROVED")
        for aid, snap in (s.get("base") or {}).items():
            a = C.find(db, cur, "assignment", aid)
            if not a:
                E("Назначение %s удалено после создания сценария" % aid, "CONFLICT", 409)
            if a["revision"] != snap["revision"]:
                E("Назначение %s изменено другим пользователем (ревизия %d вместо %d) — сценарий требует пересчёта"
                  % (a["code"], a["revision"], snap["revision"]), "CONFLICT", 409, "409 · Конфликт версий")
        mapping, touched = apply_changes(db, cur, u, s, dry=False)
        applied = []
        for aid in touched:
            a = mapping[aid]
            if aid in (s.get("base") or {}):
                C.save(db, cur, "assignment", a)
            else:
                obj = C.new_obj(db, cur, u, "assignment", {"projectId": a.get("projectId")})
                obj.update({k: v for k, v in a.items() if k not in ("id", "code", "revision")})
                C.save(db, cur, "assignment", obj)
                aid = obj["id"]
            applied.append(aid)
        s["status"] = "Применён"
        s["appliedAt"] = now()
        s["appliedBy"] = u["id"]
        s["applied"] = applied
        C.history(s, u, "Сценарий применён", {"assignments": len(applied)})
        C.save(db, cur, "resScenario", s)
        C.audit(db, cur, u, "resources", "Сценарий применён к плану", "Сценарий", s["id"],
                {"code": s["code"], "assignments": len(applied)})
        return {"id": s["id"], "applied": applied}, C.msg("Сценарий применён", "Изменено назначений: %d" % len(applied))

    # ---------------------------------------------------------------- M12: календарь
    @reg("cal.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calendar", "view")
        policy = g["access_policy"](db, cur, u)
        rows = [e for e in db.all_ent(cur, "calEvent") if g["object_visible"](db, cur, u, "calEvent", e, policy)]
        if p.get("from"):
            rows = [e for e in rows if e["date"] >= p["from"]]
        if p.get("to"):
            rows = [e for e in rows if e["date"] <= p["to"]]
        return rows, None

    @reg("cal.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calendar", "edit" if p.get("id") else "create")
        if p.get("id"):
            e = g["get_req"](db, cur, "calEvent", p["id"])
            C.guard(db, cur, u, "calendar", "edit", e)
        else:
            e = {"id": C.uid("ce"), "participants": [u["id"]], "revision": 1}
        e["title"] = C.s(p, "title", default=e.get("title"), maxlen=300, required=True, label="Наименование события")
        e["date"] = C.date(p.get("date") or e.get("date") or today(), "Дата события")
        e["time"] = g["check_time"](p.get("time") or e.get("time") or "09:00")
        e["type"] = p.get("type") if p.get("type") in EVENT_TYPES else e.get("type", "Событие")
        e["participants"] = [str(x) for x in C.lst(p, "participants", default=e.get("participants", [u["id"]]), maxlen=100)]
        e["note"] = C.s(p, "note", default=e.get("note", ""), maxlen=1000)
        attrs = dict(e.get("attrs") or {})
        for k in ("projectId", "taskId", "resourceId", "durationMin", "place", "importBatch", "movedFrom",
                  "department", "tzOffset"):
            if k in p:
                attrs[k] = p[k]
        if attrs.get("projectId"):
            C.project(db, cur, attrs["projectId"])
        if attrs.get("taskId"):
            C.task(db, cur, attrs["taskId"])
        if attrs.get("resourceId"):
            C.readable(db, cur, u, "resource", attrs["resourceId"])
        if attrs.get("durationMin") is not None:
            attrs["durationMin"] = C.i({"v": attrs["durationMin"]}, "v", lo=0, hi=1440, label="Длительность, мин")
        e["attrs"] = attrs
        db.save_ent(cur, "calEvent", e)
        g["reminders_set"](db, cur, "calEvent", e, e["participants"] or [u["id"]], g["DEFAULT_REMINDERS"], u["id"])
        C.audit(db, cur, u, "calendar", "Событие календаря сохранено", "Событие", e["id"],
                {"title": e["title"], "date": e["date"], "type": e["type"]})
        return e, C.msg("Событие сохранено", e["date"])

    def event_conflicts(db, cur, u, e, ignore_id=None):
        out = []
        attrs = e.get("attrs") or {}
        dur = int(attrs.get("durationMin") or 60)
        start = e.get("time") or "09:00"
        sh, sm = [int(x) for x in start.split(":")]
        lo = sh * 60 + sm
        hi = lo + dur
        for o in db.all_ent(cur, "calEvent"):
            if o["id"] == (ignore_id or e.get("id")) or o["date"] != e["date"]:
                continue
            common = set(o.get("participants") or []) & set(e.get("participants") or [])
            oa = o.get("attrs") or {}
            same_resource = attrs.get("resourceId") and attrs.get("resourceId") == oa.get("resourceId")
            if not common and not same_resource:
                continue
            ot = o.get("time") or "09:00"
            oh, om = [int(x) for x in ot.split(":")]
            olo = oh * 60 + om
            ohi = olo + int(oa.get("durationMin") or 60)
            if lo < ohi and olo < hi:
                out.append({"type": "event", "eventId": o["id"], "title": o["title"], "time": ot,
                            "participants": sorted(common), "resourceId": attrs.get("resourceId") if same_resource else None,
                            "reason": "Пересечение по времени с событием «%s»" % o["title"]})
        if attrs.get("resourceId"):
            r = C.find(db, cur, "resource", attrs["resourceId"])
            if r:
                cal = calendar_of(db, cur, r)
                if day_capacity(db, cur, r, cal, e["date"]) == 0:
                    out.append({"type": "availability", "resourceId": r["id"],
                                "reason": "Ресурс недоступен в дату события"})
        return out

    @reg("cal.conflicts")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calendar", "view")
        e = g["get_req"](db, cur, "calEvent", C.s(p, "id", required=True, label="Событие"))
        C.guard(db, cur, u, "calendar", "view", e)
        return {"items": event_conflicts(db, cur, u, e)}, None

    @reg("cal.move")
    def h(db, cur, u, p):
        e = g["get_req"](db, cur, "calEvent", C.s(p, "id", required=True, label="Событие"))
        C.guard(db, cur, u, "calendar", "edit", e)
        before = {"date": e["date"], "time": e.get("time")}
        if p.get("date"):
            e["date"] = C.date(p["date"], "Новая дата")
        if p.get("time"):
            e["time"] = g["check_time"](p["time"])
        conf = event_conflicts(db, cur, u, e, ignore_id=e["id"])
        if conf and not p.get("confirm"):
            E("Перенос создаёт конфликты: %s. Подтвердите перенос (confirm=true)."
              % "; ".join(x["reason"] for x in conf), "CALENDAR_CONFLICT", 409, "Конфликт календаря")
        attrs = dict(e.get("attrs") or {})
        attrs["movedFrom"] = before
        attrs["movedAt"] = now()
        attrs["movedBy"] = u["id"]
        attrs["moveReason"] = C.s(p, "reason", maxlen=500)
        e["attrs"] = attrs
        db.save_ent(cur, "calEvent", e)
        g["reminders_set"](db, cur, "calEvent", e, e.get("participants") or [u["id"]], g["DEFAULT_REMINDERS"], u["id"])
        C.notify_many(db, cur, e.get("participants") or [], "calendar.moved", "Событие перенесено",
                      "%s → %s %s" % (e["title"], e["date"], e.get("time") or ""), "Событие", e["id"],
                      dedupe_suffix="%s:%s" % (e["id"], now()))
        C.audit(db, cur, u, "calendar", "Событие перенесено", "Событие", e["id"],
                {"before": before, "after": {"date": e["date"], "time": e.get("time")}, "conflicts": len(conf)})
        return {"event": e, "conflicts": conf}, C.msg("Событие перенесено", "%s %s" % (e["date"], e.get("time") or ""))

    @reg("cal.resource")
    def h(db, cur, u, p):
        """Ресурсный календарь: доступность, назначения и события в едином горизонте."""
        C.guard(db, cur, u, "calendar", "view")
        r = C.readable(db, cur, u, "resource", C.s(p, "resourceId", required=True, label="Ресурс"))
        days = period_days(p, 30)
        cal = calendar_of(db, cur, r)
        load = load_row(db, cur, u, r, days)
        events = [e for e in db.all_ent(cur, "calEvent")
                  if (e.get("attrs") or {}).get("resourceId") == r["id"] and e["date"] in days]
        return {"resource": {"id": r["id"], "name": r["name"], "kind": r.get("kind")},
                "calendar": cal, "days": load["cells"], "events": events,
                "assignments": [a for a in C.list_visible(db, cur, u, "assignment") if a.get("resourceId") == r["id"]]}, None

    @reg("cal.import")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calendar", "create")
        rows = C.parse_table(C.s(p, "data", required=True, maxlen=500_000, label="Данные импорта"))
        head = [x.lower() for x in rows[0]]
        need = ["дата", "наименование"]
        if not all(any(n in c for c in head) for n in need):
            E("Ожидаются колонки: Дата, Наименование[, Время, Тип, Длительность]", "BAD_HEADER")
        idx = {n: next(i for i, c in enumerate(head) if n in c) for n in need}
        opt = {n: next((i for i, c in enumerate(head) if n in c), None) for n in ("время", "тип", "длительность")}
        batch = C.uid("imp")
        created, errors = [], []
        for ln, row in enumerate(rows[1:], start=2):
            try:
                if len(row) <= max(idx.values()):
                    E("Недостаточно колонок")
                e = {"id": C.uid("ce"), "title": row[idx["наименование"]][:300],
                     "date": C.date(row[idx["дата"]], "Дата"),
                     "time": g["check_time"](row[opt["время"]] if opt["время"] is not None and len(row) > opt["время"] and row[opt["время"]] else "09:00"),
                     "type": (row[opt["тип"]] if opt["тип"] is not None and len(row) > opt["тип"] else "Событие") or "Событие",
                     "participants": [u["id"]], "note": "Импорт " + batch, "revision": 1,
                     "attrs": {"importBatch": batch,
                               "durationMin": int(row[opt["длительность"]]) if opt["длительность"] is not None and len(row) > opt["длительность"] and str(row[opt["длительность"]]).isdigit() else 60}}
                if e["type"] not in EVENT_TYPES:
                    e["type"] = "Событие"
                if not e["title"]:
                    E("Пустое наименование")
                db.save_ent(cur, "calEvent", e)
                created.append(e["id"])
            except g["RpcError"] as ex:
                errors.append({"line": ln, "message": str(ex)})
            except Exception as ex:
                errors.append({"line": ln, "message": str(ex)})
        C.audit(db, cur, u, "calendar", "Импорт событий календаря", "Событие", "",
                {"batch": batch, "created": len(created), "errors": len(errors)}, cat="INTEGRATION")
        return {"batch": batch, "created": len(created), "errors": errors, "ids": created}, \
            C.msg("Импортировано событий: %d" % len(created), "Ошибочных строк: %d" % len(errors))

    @reg("cal.export")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calendar", "view")
        policy = g["access_policy"](db, cur, u)
        rows = [e for e in db.all_ent(cur, "calEvent") if g["object_visible"](db, cur, u, "calEvent", e, policy)]
        if p.get("from"):
            rows = [e for e in rows if e["date"] >= p["from"]]
        if p.get("to"):
            rows = [e for e in rows if e["date"] <= p["to"]]
        head = ["Дата", "Время", "Наименование", "Тип", "Длительность, мин", "Участники", "Проект", "Ресурс"]
        body = [[e["date"], e.get("time", ""), e["title"], e["type"], (e.get("attrs") or {}).get("durationMin", 60),
                 len(e.get("participants") or []), (e.get("attrs") or {}).get("projectId", ""),
                 (e.get("attrs") or {}).get("resourceId", "")] for e in rows]
        return C.export(db, cur, u, "calendar", "Календарь событий", head, body, p.get("format", "xlsx")), None


@C.collections
def res_collections(db, cur, u):
    if "view" not in C.perms(db, cur, u).get("resources", []):
        return {"resources": [], "resCalendars": [], "assignments": [], "resScenarios": []}
    return {"resources": C.list_visible(db, cur, u, "resource"),
            "resCalendars": C.list_visible(db, cur, u, "resCalendar"),
            "assignments": C.list_visible(db, cur, u, "assignment"),
            "resScenarios": C.list_visible(db, cur, u, "resScenario")}
