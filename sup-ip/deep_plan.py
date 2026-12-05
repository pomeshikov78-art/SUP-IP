# -*- coding: utf-8 -*-
"""Углубление M01 «Портфель», M02 «Задачи», M03 «Канбан», M04 «Гант» (ТТ-2 §1, §5, §11, §24).

M01: шаблоны проектов, жизненный цикл/закрытие/архив, массовые операции, отчётность, связи.
M02: полный состав полей карточки (вкладки 1–7), соисполнители, критерии и правила приёмки,
     вложения, фактические даты, история изменений, массовые операции.
M03: настройка колонок и WIP-лимитов по колонкам, фильтры доски, swimlanes, сортировка,
     сохранение персональных настроек, аналитика Cycle/Lead Time, Throughput, Aging WIP.
M04: критический путь (все типы связей, резервы, несколько путей), контекстная панель,
     панель KPI, редактирование графика с проверкой зависимостей, версии базового плана,
     прогноз сроков и ресурсов, выгрузка XLSX/PDF/CSV.

Все проверки прав выполняет ядро; расчёты производны от единого состояния БД.
"""
import datetime
import json

import deepcore as C
from deepcore import E, clone, now, today, parseD, dISO, diffD

C.register("projectTemplate", "project_templates", "portfolio", "ПШ", "ptpl", "global", "Шаблон проекта")
C.register("board", "boards", "kanban", "ДК", "board", "project", "Доска канбан")

TASK_TYPES = ["Инженерная", "Научно-исследовательская", "Опытно-конструкторская", "Расчётная", "Проектная",
              "Аналитическая", "Документальная", "Организационная", "Контрольная", "Административная",
              "Испытательная", "Закупочная", "Эксплуатационная", "Совещание", "Поручение руководителя", "Иная"]
PROGRESS_METHODS = ["manual", "subtasks", "milestones", "combined"]
CRIT_TYPES = ["документ", "расчёт", "испытание", "согласование", "поставка", "технический результат",
              "организационное действие", "иной проверяемый результат"]
CRIT_RESULTS = ["Не проверено", "Подтверждено", "Не подтверждено"]
PRIORITIES = ["Критический", "Высокий", "Средний", "Низкий"]
SECTIONS = {1: "Общие сведения", 2: "Планирование", 3: "Исполнение", 4: "Критерии приёмки",
            5: "Зависимости", 6: "Подзадачи", 7: "Документы и вложения",
            8: "Комментарии", 9: "История изменений"}
ATTR_KEYS = {
    1: ("shortDesc", "fullDesc", "taskType", "controller", "observers", "tags"),
    2: ("estimateHours", "refinedHours", "controlDate", "calendarId", "allowOutOfProject", "boundsReason"),
    3: ("progressMethod", "workDone", "obstacles", "expectedResult", "resultLink"),
}
SORTS = ["priority", "end", "start", "code", "progress", "assignee"]
SWIMLANES = ["none", "project", "assignee", "priority", "stage"]
READS = ["ptpl.list", "proj.card", "proj.baselines", "task.card", "task.history",
         "board.list", "board.view", "board.analytics", "gantt.plan", "gantt.paths", "gantt.context",
         "gantt.kpi", "gantt.baselines", "gantt.forecast", "prefs.get"]


# ================================================================ M01: шаблоны проектов
def template_data(p, existing=None):
    d = clone(existing) if existing else {"kind": "Пользовательский", "stages": [], "budgetHours": 1000,
                                         "durationDays": 90, "cat": "Разработка", "team": [], "version": 0,
                                         "checklist": [], "desc": ""}
    for k in ("kind", "cat", "desc"):
        if k in p:
            d[k] = C.s(p, k, maxlen=2000)
    if "budgetHours" in p:
        d["budgetHours"] = C.i(p, "budgetHours", lo=1, hi=10_000_000, label="Бюджет часов")
    if "durationDays" in p:
        d["durationDays"] = C.i(p, "durationDays", lo=1, hi=3650, label="Длительность, дней")
    if "stages" in p:
        stages = C.lst(p, "stages", maxlen=200, label="Этапы шаблона")
        out = []
        for st in stages:
            if not isinstance(st, dict):
                E("Этап шаблона должен быть объектом")
            title = str(st.get("title") or "").strip()[:300]
            if not title:
                E("Наименование этапа шаблона обязательно")
            share = float(st.get("share") or 0)
            if not 0 <= share <= 1:
                E("Доля трудоёмкости этапа: от 0 до 1")
            a = int(st.get("from") or 0)
            b = int(st.get("to") or a)
            if b < a:
                E("Этап «%s»: окончание раньше начала" % title)
            out.append({"title": title, "share": share, "from": a, "to": b,
                        "type": st.get("type") if st.get("type") in ("task", "milestone") else "task",
                        "assigneeRole": st.get("assigneeRole") or "pm",
                        "criteria": [str(x)[:300] for x in (st.get("criteria") or [])][:20]})
        if abs(sum(x["share"] for x in out) - 1) > 0.02 and out:
            E("Сумма долей трудоёмкости этапов должна составлять 100 %%")
        d["stages"] = out
    d["version"] = int(d.get("version") or 0) + 1
    return C.json_size(d, 100_000, "Шаблон проекта")


def builtin_templates():
    out = []
    for key, stages in C.G["PROJ_TEMPLATES"].items():
        if not stages:
            continue
        out.append({"id": "builtin:" + key, "code": "ПШ-В-" + key, "name": {"modern": "Модернизация объекта",
                                                                            "nir": "НИОКР (полный цикл)"}.get(key, key),
                    "status": "Действует", "builtin": True, "owner": None, "projectId": None, "revision": 1,
                    "kind": "Базовый", "budgetHours": 1000, "durationDays": stages[-1][3],
                    "stages": [{"title": t, "share": sh, "from": a, "to": b, "type": "task"} for t, sh, a, b in stages]})
    return out


def template_by_id(db, cur, u, id_):
    if str(id_).startswith("builtin:"):
        t = next((x for x in builtin_templates() if x["id"] == id_), None)
        if not t:
            E("Базовый шаблон не найден", "NOT_FOUND", 404)
        return t
    return C.readable(db, cur, u, "projectTemplate", id_)


# ================================================================ M02: карточка задачи
def task_attrs_merge(t, p):
    """Полный состав полей вкладок 1–3 с проверкой типов и справочников (ТТ-2 §1.6)."""
    attrs = dict(t.get("attrs") or {})
    section = C.i(p, "section", default=1, lo=1, hi=3, label="Вкладка карточки")
    p["section"] = section
    data = p.get("data") or {}
    if not isinstance(data, dict):
        E("Поля вкладки должны быть объектом")
    for k, v in data.items():
        if k not in ATTR_KEYS[section]:
            E("Поле «%s» не относится к вкладке %d «%s»" % (k, section, SECTIONS[section]), "BAD_FIELD")
        if k in ("observers", "tags"):
            if not isinstance(v, list) or len(v) > 100 or any(not isinstance(x, str) for x in v):
                E("Поле «%s»: список строк (до 100)" % k)
            attrs[k] = [x[:80] for x in v]
        elif k == "refinedHours":
            attrs[k] = C.i({"v": v}, "v", lo=0, hi=1_000_000, label="Уточнённая трудоёмкость")
        elif k == "controlDate":
            attrs[k] = C.date(str(v), "Контрольная дата") if v else ""
        elif k == "taskType":
            attrs[k] = str(v)[:100]
        elif k == "progressMethod":
            if v not in PROGRESS_METHODS:
                E("Метод расчёта прогресса: %s" % ", ".join(PROGRESS_METHODS))
            attrs[k] = v
        elif k == "allowOutOfProject":
            attrs[k] = bool(v)
        else:
            attrs[k] = str(v)[:4000]
    if attrs.get("progressMethod") and attrs["progressMethod"] not in PROGRESS_METHODS:
        E("Неизвестный метод расчёта прогресса")
    t["attrs"] = attrs
    return t


def criteria_of(t):
    return list((t.get("acceptance") or {}).get("criteria") or [])


def acceptance_state(t):
    crit = criteria_of(t)
    required = [c for c in crit if c.get("required")]
    unconfirmed = [c["id"] for c in required if c.get("result") != "Подтверждено"]
    return {"criteria": crit, "required": len(required), "confirmed": len(required) - len(unconfirmed),
            "pending": unconfirmed, "ready": not unconfirmed,
            "accepted": bool((t.get("acceptance") or {}).get("acceptedAt"))}


def check_acceptance(db, cur, task_id):
    """Задача с обязательными критериями не может быть принята до их подтверждения (§1.6, вкладка 4)."""
    t = db.get_ent(cur, "task", task_id)
    if not t:
        return
    st = acceptance_state(t)
    if st["pending"]:
        E("Не подтверждены обязательные критерии приёмки: %s. Подтвердите их в карточке задачи (вкладка 4)."
          % ", ".join(str(x) for x in st["pending"]), "ACCEPTANCE_PENDING", 400, "Критерии приёмки не подтверждены")


def children_of(db, cur, task_id):
    cur.execute("SELECT id FROM tasks WHERE parent=%s ORDER BY code", (task_id,))
    return [db.get_ent(cur, "task", r["id"]) for r in cur.fetchall()]


def rollup_progress(db, cur, t, method=None):
    """Прогресс родителя: по подзадачам (взвешенно по трудоёмкости) или по контрольным точкам."""
    method = method or (t.get("attrs") or {}).get("progressMethod") or "manual"
    kids = children_of(db, cur, t["id"])
    if method == "subtasks":
        pool = [k for k in kids if k.get("type") != "milestone"]
        if not pool:
            return None
        weights = [max(1, k.get("planHours") or 0) for k in pool]
        return round(sum(w * (k.get("progress") or 0) for w, k in zip(weights, pool)) / sum(weights))
    if method == "milestones":
        pool = [k for k in kids if k.get("type") == "milestone"] or kids
        if not pool:
            return None
        return round(100 * sum(1 for k in pool if k.get("status") in C.G["DONE_ST"]) / len(pool))
    if method == "combined":
        a, b = rollup_progress(db, cur, t, "subtasks"), rollup_progress(db, cur, t, "milestones")
        vals = [x for x in (a, b) if x is not None]
        return round(sum(vals) / len(vals)) if vals else None
    return None


def actual_hours(db, cur, task_id):
    cur.execute("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries WHERE task_id=%s AND status='Утверждена'", (task_id,))
    return float(cur.fetchone()["h"] or 0)


def task_card(db, cur, u, t):
    C.guard(db, cur, u, "tasks", "view", t)
    attrs = t.get("attrs") or {}
    pr = db.get_ent(cur, "project", t["projectId"]) if t.get("projectId") else None
    kids = children_of(db, cur, t["id"])
    cur.execute("SELECT id,code,title,status,deps,start,\"end\" FROM tasks WHERE project_id=%s", (t["projectId"],))
    succ = [{"id": r["id"], "code": r["code"], "title": r["title"], "status": r["status"],
             "dep": next((d for d in (r["deps"] or []) if d.get("id") == t["id"]), None)}
            for r in cur.fetchall() if any(d.get("id") == t["id"] for d in (r["deps"] or []))]
    preds = []
    for d in t.get("deps") or []:
        pt = db.get_ent(cur, "task", d["id"])
        if not pt:
            continue
        preds.append({"id": pt["id"], "code": pt["code"], "title": pt["title"], "status": pt["status"],
                      "type": d.get("type", "FS"), "lag": d.get("lag", 0),
                      "state": "Выполнена" if pt["status"] in C.G["DONE_ST"] else "Ожидается",
                      "blocking": pt["status"] == "Заблокирана"})
    attachments = []
    for a in t.get("attachments") or []:
        doc = db.get_ent(cur, "doc", a["docId"]) if a.get("docId") else None
        attachments.append(dict(a, docTitle=(doc or {}).get("title"), docStatus=(doc or {}).get("status"),
                                docCode=(doc or {}).get("code"),
                                lost=not doc if a.get("docId") else False))
    return {
        "id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"], "revision": t["revision"],
        "general": {"id": t["id"], "code": t["code"], "title": t["title"], "shortDesc": attrs.get("shortDesc", ""),
                    "fullDesc": attrs.get("fullDesc", t.get("desc", "")), "projectId": t["projectId"],
                    "projectCode": (pr or {}).get("code"), "stageId": t.get("parent"),
                    "taskType": attrs.get("taskType", "Инженерная"), "type": t.get("type"),
                    "priority": t["priority"], "status": t["status"], "author": t.get("createdBy"),
                    "assignee": t.get("assignee"), "coassignees": t.get("coassignees") or [],
                    "controller": attrs.get("controller"), "observers": attrs.get("observers") or [],
                    "tags": attrs.get("tags") or []},
        "planning": {"start": t["start"], "end": t["end"], "actualStart": t.get("actualStart") or "",
                     "actualEnd": t.get("actualEnd") or "", "planHours": t["planHours"],
                     "estimateHours": attrs.get("estimateHours", t["planHours"]),
                     "refinedHours": attrs.get("refinedHours", t["planHours"]),
                     "controlDate": attrs.get("controlDate", ""), "calendarId": attrs.get("calendarId", ""),
                     "priority": t["priority"], "deps": t.get("deps") or [],
                     "projectBounds": {"start": (pr or {}).get("start"), "end": (pr or {}).get("end")},
                     "outOfBounds": bool(pr and (t["start"] < pr["start"] or t["end"] > pr["end"])),
                     "allowOutOfProject": bool(attrs.get("allowOutOfProject")),
                     "boundsReason": attrs.get("boundsReason", "")},
        "execution": {"progress": t["progress"], "method": attrs.get("progressMethod", "manual"),
                      "workDone": attrs.get("workDone", ""), "actualHours": actual_hours(db, cur, t["id"]),
                      "updatedAt": t.get("updatedAt") or t.get("createdAt"),
                      "obstacles": attrs.get("obstacles", t.get("blockReason", "")),
                      "expectedResult": attrs.get("expectedResult", ""), "resultLink": attrs.get("resultLink", ""),
                      "result": t.get("result", ""),
                      "note": "Процент выполнения не выводится из отношения факт/план часов (§1.6, вкладка 3)"},
        "acceptance": acceptance_state(t),
        "dependencies": {"predecessors": preds, "successors": succ},
        "subtasks": [{"id": k["id"], "code": k["code"], "title": k["title"], "status": k["status"],
                      "progress": k["progress"], "planHours": k["planHours"], "type": k.get("type")} for k in kids],
        "attachments": attachments,
        "resources": task_resource_block(db, cur, u, t),
        "comments": t.get("comments") or [],
        "history": t.get("history") or [],
        "sections": SECTIONS,
    }


def task_resource_block(db, cur, u, t):
    """Синхронизация M02 ↔ M05: назначения ресурсов видны в карточке задачи,
    сумма часов назначений сверяется с трудоёмкостью задачи (AC-M05-08/09/22)."""
    import deep_res
    if "view" not in C.perms(db, cur, u).get("resources", []):
        return {"items": [], "assignedHours": 0, "planHours": t.get("planHours") or 0,
                "deviation": 0, "consistent": True, "hidden": True}
    items = deep_res.task_resources(db, cur, u, t["id"])
    assigned = round(sum(float(x.get("hours") or 0) for x in items if x.get("status") != "Отменено"), 2)
    plan = float(t.get("planHours") or 0)
    return {"items": items, "assignedHours": assigned, "planHours": plan,
            "deviation": round(assigned - plan, 2),
            "consistent": abs(assigned - plan) < 0.01 or not items,
            "note": "Часы назначений M05 сверяются с трудоёмкостью задачи M02"}


def log_task(t, u, field, before, after, reason=""):
    h = t.setdefault("history", [])
    h.append({"ts": now(), "by": u["id"], "field": field, "before": before, "after": after, "reason": reason})
    if len(h) > 500:
        del h[:-500]
    return t


# ================================================================ M03: доска канбан
def default_columns():
    kb = C.G["KB_COLS"]
    names = {"plan": "План", "todo": "К выполнению", "work": "В работе", "review": "На проверке",
             "pause": "Приостановлено", "done": "Готово"}
    return [{"id": k, "name": names.get(k, k), "statuses": v["sts"], "target": v["target"],
             "wip": 0 if not v.get("wip") else 8, "color": "#2563eb", "dod": "", "order": i}
            for i, (k, v) in enumerate(kb.items())]


def board_data(p, existing=None):
    d = clone(existing) if existing else {"columns": default_columns(), "swimlane": "none", "sort": "priority",
                                          "filters": {}, "groupBy": "none", "wipMode": "block", "desc": ""}
    if "swimlane" in p:
        if p["swimlane"] not in SWIMLANES:
            E("Группировка дорожек: %s" % ", ".join(SWIMLANES))
        d["swimlane"] = p["swimlane"]
    if "sort" in p:
        if p["sort"] not in SORTS:
            E("Сортировка карточек: %s" % ", ".join(SORTS))
        d["sort"] = p["sort"]
    if "wipMode" in p:
        if p["wipMode"] not in ("block", "warn"):
            E("Реакция на WIP-лимит: block (запрет) или warn (предупреждение)")
        d["wipMode"] = p["wipMode"]
    if "filters" in p:
        f = p["filters"]
        if not isinstance(f, dict) or any(k not in ("project", "assignee", "priority", "status", "tag", "period", "text") for k in f):
            E("Неизвестный фильтр доски")
        d["filters"] = f
    if "columns" in p:
        cols = C.lst(p, "columns", maxlen=20, label="Колонки доски")
        if not cols:
            E("Доска должна содержать хотя бы одну колонку")
        ids, out = set(), []
        for idx, col in enumerate(cols):
            if not isinstance(col, dict):
                E("Колонка должна быть объектом")
            cid = str(col.get("id") or "").strip()[:40]
            if not cid or cid in ids:
                E("Идентификаторы колонок должны быть непустыми и уникальными")
            ids.add(cid)
            sts = col.get("statuses") or []
            known = [s for s in C.G["T_TRANS"]]
            if not isinstance(sts, list) or not sts or any(s not in known for s in sts):
                E("Колонка «%s»: статусы должны быть из workflow задачи" % cid)
            target = col.get("target") or sts[0]
            if target not in sts:
                E("Колонка «%s»: целевой статус должен входить в её состав" % cid)
            wip = int(col.get("wip") or 0)
            if not 0 <= wip <= 500:
                E("WIP-лимит колонки: 0 (без лимита) … 500")
            out.append({"id": cid, "name": str(col.get("name") or cid)[:100], "statuses": sts, "target": target,
                        "wip": wip, "color": str(col.get("color") or "#2563eb")[:20],
                        "dod": str(col.get("dod") or "")[:1000], "order": idx})
        d["columns"] = out
    return C.json_size(d, 60_000, "Доска")


def board_tasks(db, cur, u, b):
    policy = C.G["access_policy"](db, cur, u)
    rows = db.all_ent(cur, "task")
    f = b.get("filters") or {}
    out = []
    for t in rows:
        if t.get("type") == "directive":
            continue
        if not C.G["object_visible"](db, cur, u, "task", t, policy):
            continue
        if b.get("projectId") and t["projectId"] != b["projectId"]:
            continue
        if f.get("project") and t["projectId"] != f["project"]:
            continue
        if f.get("assignee") and t.get("assignee") != f["assignee"]:
            continue
        if f.get("priority") and t.get("priority") != f["priority"]:
            continue
        if f.get("status") and t.get("status") != f["status"]:
            continue
        if f.get("text") and str(f["text"]).lower() not in (t["title"] + " " + t["code"]).lower():
            continue
        per = f.get("period") or {}
        if isinstance(per, dict) and (per.get("from") or per.get("to")):
            if per.get("from") and t["end"] < per["from"]:
                continue
            if per.get("to") and t["start"] > per["to"]:
                continue
        out.append(t)
    prio = {p: i for i, p in enumerate(PRIORITIES)}
    key = b.get("sort") or "priority"
    if key == "priority":
        out.sort(key=lambda t: (prio.get(t.get("priority"), 9), t["end"]))
    elif key in ("end", "start", "code"):
        out.sort(key=lambda t: str(t.get(key) or ""))
    elif key == "progress":
        out.sort(key=lambda t: -(t.get("progress") or 0))
    elif key == "assignee":
        out.sort(key=lambda t: str(t.get("assignee") or ""))
    return out


def column_of(b, t):
    for col in b.get("columns") or []:
        if t["status"] in col["statuses"]:
            return col
    return None


def board_view(db, cur, u, b):
    tasks = board_tasks(db, cur, u, b)
    lanes = {}
    for t in tasks:
        lane = {"none": "Все задачи", "project": (db.get_ent(cur, "project", t["projectId"]) or {}).get("code", "—"),
                "assignee": t.get("assignee") or "Не назначен", "priority": t.get("priority"),
                "stage": t.get("parent") or "Верхний уровень"}[b.get("swimlane") or "none"]
        lanes.setdefault(str(lane), []).append(t)
    cols = []
    for col in sorted(b.get("columns") or [], key=lambda c: c.get("order", 0)):
        items = [t for t in tasks if t["status"] in col["statuses"]]
        cols.append(dict(col, count=len(items), wipExceeded=bool(col.get("wip") and len(items) > col["wip"]),
                         cards=[{"id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"],
                                 "priority": t["priority"], "assignee": t.get("assignee"), "end": t["end"],
                                 "progress": t["progress"], "projectId": t["projectId"],
                                 "late": bool(t["end"] < today() and t["status"] not in C.G["DONE_ST"] + ["Отменена"])}
                                for t in items]))
    return {"id": b["id"], "name": b["name"], "columns": cols, "swimlane": b.get("swimlane"),
            "lanes": [{"key": k, "count": len(v)} for k, v in lanes.items()],
            "total": len(tasks), "filters": b.get("filters") or {}, "sort": b.get("sort"), "ts": now()}


def board_analytics(db, cur, u, b, period=None):
    """Cycle Time, Lead Time, Throughput, Aging WIP по истории статусов задачи (§2.21)."""
    tasks = board_tasks(db, cur, u, b)
    per = period or (b.get("filters") or {}).get("period") or {}
    frm, to = per.get("from") or C.D(-30), per.get("to") or today()
    done_st = C.G["DONE_ST"]
    cycle, lead, throughput, aging = [], [], [], []
    for t in tasks:
        hist = t.get("history") or []
        started = next((h["ts"] for h in hist if h.get("after") == "В работе"), None)
        finished = next((h["ts"] for h in hist if h.get("after") in done_st), None)
        created = t.get("createdAt")
        if started and finished and finished >= started:
            cycle.append((finished - started) / 86_400_000)
        if created and finished:
            lead.append((finished - created) / 86_400_000)
        if finished and frm <= dISO(datetime.date.fromtimestamp(finished / 1000)) <= to:
            throughput.append(t["id"])
        if t["status"] in ("В работе", "Возвращена на доработку", "Заблокирована"):
            base = started or created or now()
            aging.append({"id": t["id"], "code": t["code"], "days": round((now() - base) / 86_400_000, 1)})
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    return {"period": {"from": frm, "to": to}, "cycleTime": avg(cycle), "leadTime": avg(lead),
            "throughput": len(throughput), "agingWip": sorted(aging, key=lambda x: -x["days"])[:50],
            "wip": sum(1 for t in tasks if t["status"] in ("В работе", "Возвращена на доработку", "Заблокирована")),
            "sample": {"cycle": len(cycle), "lead": len(lead)},
            "note": "Показатели рассчитаны по истории статусов; при отсутствии данных возвращается null, а не ноль"}


# ================================================================ M04: CPM и график
def cpm(db, cur, project_id, tolerance=0):
    """Сетевой расчёт: ранние/поздние даты, резервы, критические пути (FS/SS/FF/SF с лагом)."""
    cur.execute("SELECT id,code,title,start,\"end\",deps,status,parent,type,plan_hours,assignee,progress,"
                "actual_start,actual_end "
                "FROM tasks WHERE project_id=%s AND status<>'Отменена'", (project_id,))
    rows = [dict(r) for r in cur.fetchall()]
    tasks = {r["id"]: r for r in rows}
    if not tasks:
        pr0 = db.get_ent(cur, "project", project_id) or {}
        anchor0 = pr0.get("start") or today()
        return {"tasks": [], "paths": [], "critical": [], "durationDays": 0, "incomplete": [],
                "finish": None, "anchor": anchor0, "tolerance": tolerance}
    incomplete = [i for i, r in tasks.items() if not r["start"] or not r["end"]]
    dur = {}
    for i, r in tasks.items():
        if r["start"] and r["end"]:
            dur[i] = 0 if r.get("type") == "milestone" else max(1, diffD(r["end"], r["start"]) + 1)
        else:
            dur[i] = 0 if r.get("type") == "milestone" else 1
    preds = {i: [d for d in (r["deps"] or []) if isinstance(d, dict) and d.get("id") in tasks] for i, r in tasks.items()}
    succ = {i: [] for i in tasks}
    indeg = {i: 0 for i in tasks}
    for i, ds in preds.items():
        for d in ds:
            succ[d["id"]].append((i, d))
            indeg[i] += 1
    order, q = [], [i for i in tasks if indeg[i] == 0]
    deg = dict(indeg)
    while q:
        n = q.pop(0)
        order.append(n)
        for m, _ in succ[n]:
            deg[m] -= 1
            if deg[m] == 0:
                q.append(m)
    if len(order) != len(tasks):
        E("Граф зависимостей содержит цикл — сетевой расчёт не выполняется", "CYCLE", 400, "Цикл в графе")
    es, ef = {}, {}
    for n in order:
        start = 0
        for d in preds[n]:
            pid, typ, lag = d["id"], d.get("type", "FS"), int(d.get("lag") or 0)
            if typ == "FS":
                cand = ef[pid] + 1 + lag
            elif typ == "SS":
                cand = es[pid] + lag
            elif typ == "FF":
                cand = ef[pid] + lag - dur[n] + 1
            else:                                    # SF
                cand = es[pid] + lag - dur[n] + 1
            start = max(start, cand)
        es[n] = start
        ef[n] = start + dur[n] - 1 if dur[n] else start
    finish = max(ef.values())
    lf, ls = {}, {}
    for n in reversed(order):
        end = finish
        for m, d in succ[n]:
            typ, lag = d.get("type", "FS"), int(d.get("lag") or 0)
            if typ == "FS":
                cand = ls[m] - 1 - lag
            elif typ == "SS":
                cand = ls[m] - lag + dur[n] - 1
            elif typ == "FF":
                cand = lf[m] - lag
            else:                                    # SF
                cand = lf[m] - lag + dur[n] - 1
            end = min(end, cand)
        lf[n] = max(end, ef[n]) if not succ[n] else end
        ls[n] = lf[n] - dur[n] + 1 if dur[n] else lf[n]
    floats = {n: ls[n] - es[n] for n in tasks}
    critical = [n for n in tasks if floats[n] <= tolerance]
    # Несколько критических путей: цепочки критических работ по драйверным связям.
    paths, ends = [], [n for n in critical if not any(m in critical for m, _ in succ[n])]
    for end_node in sorted(ends, key=lambda n: -ef[n])[:10]:
        chain, node, guard_ = [end_node], end_node, 0
        while guard_ < 500:
            guard_ += 1
            cand = [d["id"] for d in preds[node] if d["id"] in critical]
            if not cand:
                break
            node = max(cand, key=lambda x: ef[x])
            chain.append(node)
        paths.append(list(reversed(chain)))
    pr = db.get_ent(cur, "project", project_id)
    anchor = parseD(pr["start"]) if pr else parseD(min(r["start"] for r in rows if r["start"]))
    out = []
    for n in tasks:
        r = tasks[n]
        out.append({"id": n, "code": r["code"], "title": r["title"], "status": r["status"], "parent": r["parent"],
                    "type": r.get("type"), "assignee": r.get("assignee"), "progress": r.get("progress"),
                    "durationDays": dur[n], "totalFloat": floats[n], "critical": floats[n] <= tolerance,
                    "earlyStart": dISO(anchor + datetime.timedelta(days=es[n])),
                    "earlyFinish": dISO(anchor + datetime.timedelta(days=ef[n])),
                    "lateStart": dISO(anchor + datetime.timedelta(days=ls[n])),
                    "lateFinish": dISO(anchor + datetime.timedelta(days=lf[n])),
                    "start": r["start"], "end": r["end"], "incomplete": n in incomplete,
                    # AC-M04-17: фактические сроки идут отдельными полями и не подменяют план
                    "actualStart": r.get("actual_start") or "", "actualEnd": r.get("actual_end") or "",
                    "actualDays": (diffD(r["actual_end"], r["actual_start"]) + 1)
                    if r.get("actual_start") and r.get("actual_end") else 0,
                    "factShiftDays": (diffD(r["actual_end"], r["end"])
                                      if r.get("actual_end") and r["end"] else 0)})
    return {"tasks": out, "paths": paths, "critical": critical, "durationDays": finish + 1,
            "incomplete": incomplete, "finish": dISO(anchor + datetime.timedelta(days=finish)),
            "anchor": dISO(anchor), "tolerance": tolerance}


def schedule_kpi(db, cur, u, pr):
    tasks = [t for t in db.all_ent(cur, "task") if t["projectId"] == pr["id"] and t["status"] != "Отменена"]
    base = pr.get("baseline") or {}
    late = [t for t in tasks if t["end"] and t["end"] < today() and t["status"] not in C.G["DONE_ST"]]
    shifted = [{"id": t["id"], "code": t["code"], "days": diffD(t["end"], base[t["id"]]["end"])}
               for t in tasks if t["id"] in base and base[t["id"]].get("end") and t["end"] > base[t["id"]]["end"]]
    done = [t for t in tasks if t["status"] in C.G["DONE_ST"]]
    plan_h = sum(t["planHours"] for t in tasks)
    cur.execute("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries WHERE project_id=%s AND status='Утверждена'", (pr["id"],))
    fact_h = float(cur.fetchone()["h"] or 0)
    weighted = sum(t["planHours"] * t["progress"] for t in tasks)
    return {"tasks": len(tasks), "done": len(done), "late": len(late), "milestones": sum(1 for t in tasks if t.get("type") == "milestone"),
            "progress": round(weighted / plan_h) if plan_h else 0, "planHours": plan_h, "actualHours": round(fact_h, 1),
            "hoursDeviation": round(fact_h - plan_h, 1), "baselineShifted": len(shifted),
            "maxShift": max([x["days"] for x in shifted], default=0), "shifts": shifted[:50],
            "budgetHours": pr["budgetHours"], "baselineAt": pr.get("baselineAt"),
            "forecastFinish": max([t["end"] for t in tasks], default=pr["end"])}


def resource_forecast(db, cur, u, pr, days=30):
    import deep_res
    return deep_res.project_load(db, cur, u, pr["id"], days)


# ================================================================ регистрация операций
def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]
    g["REV_KIND"]["proj"] = "project"      # оптимистичная блокировка карточки проекта

    # --- приёмка задачи контролируется критериями (вкладка 4) во всех путях смены статуса
    for action in ("task.status", "kanban.move"):
        original = core[action]

        def wrapped(db, cur, u, p, _o=original, _a=action):
            to = p.get("to") if _a == "task.status" else (g["KB_COLS"].get(p.get("col")) or {}).get("target")
            if to in ("Принята", "Закрыта") and p.get("id"):
                check_acceptance(db, cur, p["id"])
            return _o(db, cur, u, p)
        core[action] = wrapped

    # ---------------------------------------------------------------- M01
    @reg("ptpl.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "portfolio", "view")
        return {"builtin": builtin_templates(),
                "custom": C.list_visible(db, cur, u, "projectTemplate")}, None

    @reg("ptpl.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "portfolio", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "projectTemplate", p)
            t = C.writable(db, cur, u, "projectTemplate", C.get(db, cur, "projectTemplate", p["id"]))
        else:
            t = C.new_obj(db, cur, u, "projectTemplate", p)
        t["name"] = C.s(p, "name", default=t.get("name"), maxlen=200, required=True, label="Наименование шаблона")
        t["status"] = p.get("status") if p.get("status") in ("Черновик", "Действует", "Архивный") else (t.get("status") or "Действует")
        data = template_data(p, C.data_part(t))
        t.update(data)
        C.history(t, u, "Шаблон сохранён", {"version": t["version"], "stages": len(t["stages"])})
        C.save(db, cur, "projectTemplate", t)
        C.audit(db, cur, u, "portfolio", "Шаблон проекта сохранён", "Шаблон проекта", t["id"],
                {"name": t["name"], "stages": len(t["stages"]), "version": t["version"]})
        return t, C.msg("Шаблон сохранён", "%s · этапов: %d" % (t["code"], len(t["stages"])))

    @reg("ptpl.delete")
    def h(db, cur, u, p):
        t = C.writable(db, cur, u, "projectTemplate", C.get(db, cur, "projectTemplate", p["id"]), "delete")
        C.drop(db, cur, "projectTemplate", t["id"])
        C.audit(db, cur, u, "portfolio", "Шаблон проекта удалён", "Шаблон проекта", t["id"], {"name": t["name"]}, cat="AUDIT", level="warning")
        return True, C.msg("Шаблон удалён")

    @reg("ptpl.apply")
    def h(db, cur, u, p):
        """Создание проекта по шаблону: этапы, сроки, трудоёмкость, связи FS (TP-M01-12)."""
        C.guard(db, cur, u, "portfolio", "create")
        tpl = template_by_id(db, cur, u, C.s(p, "templateId", required=True, label="Шаблон"))
        payload = dict(p)
        payload.pop("templateId", None)
        payload.setdefault("cat", tpl.get("cat") or "Разработка")
        payload.setdefault("budgetHours", tpl.get("budgetHours") or 1000)
        payload.setdefault("start", today())
        payload.setdefault("end", C.D(int(tpl.get("durationDays") or 90)))
        payload["template"] = tpl["id"].split(":", 1)[1] if tpl.get("builtin") else "none"
        pr, _m = core["project.create"](db, cur, u, payload)
        created = []
        if not tpl.get("builtin"):
            prev = None
            for st in tpl.get("stages") or []:
                tn = g["next_seq"](db, cur, "task")
                start = dISO(parseD(pr["start"]) + datetime.timedelta(days=int(st["from"])))
                end = dISO(parseD(pr["start"]) + datetime.timedelta(days=int(st["to"])))
                t = dict(id=C.uid("t"), code="З-%03d" % tn, projectId=pr["id"], parent=None, title=st["title"],
                         status="Новая" if not prev else "Черновик", priority="Высокий" if not prev else "Средний",
                         assignee=pr["pm"], start=start, end=end, type=st.get("type", "task"),
                         planHours=round(pr["budgetHours"] * float(st["share"])), progress=0,
                         deps=[{"id": prev, "type": "FS", "lag": 0}] if prev else [], comments=[], result="",
                         blockReason="", createdAt=now(), createdBy=u["id"], meetingId=None, riskId=None, desc="",
                         acceptance={"criteria": [{"id": "c%d" % (i + 1), "title": c, "method": "Проверка результата",
                                                   "type": "иной проверяемый результат", "required": True,
                                                   "result": "Не проверено"} for i, c in enumerate(st.get("criteria") or [])]})
                db.save_ent(cur, "task", t)
                created.append(t["id"])
                prev = t["id"]
        pr = db.get_ent(cur, "project", pr["id"])
        pr["templateId"] = tpl["id"]
        db.save_ent(cur, "project", pr)
        C.audit(db, cur, u, "portfolio", "Проект создан по шаблону", "Проект", pr["id"],
                {"template": tpl["id"], "name": pr["name"], "stages": len(tpl.get("stages") or [])})
        return {"project": pr, "tasks": created, "template": tpl["id"]}, \
            C.msg("Проект создан по шаблону", "%s · %s" % (pr["code"], tpl["name"]))

    @reg("ptpl.fromProject")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "portfolio", "view", pr)
        C.guard(db, cur, u, "portfolio", "create")
        cur.execute("SELECT id,title,start,\"end\",plan_hours,type,parent FROM tasks WHERE project_id=%s AND status<>'Отменена' ORDER BY start", (pr["id"],))
        rows = [dict(r) for r in cur.fetchall()]
        total = sum(r["plan_hours"] or 0 for r in rows) or 1
        span = max(1, diffD(pr["end"], pr["start"]))
        stages = [{"title": r["title"], "share": round((r["plan_hours"] or 0) / total, 4),
                   "from": max(0, diffD(r["start"], pr["start"])), "to": max(0, diffD(r["end"], pr["start"])),
                   "type": r["type"] if r["type"] in ("task", "milestone") else "task"} for r in rows if not r["parent"]]
        share = sum(x["share"] for x in stages)
        if stages and share:
            for x in stages:
                x["share"] = round(x["share"] / share, 4)
        t = C.new_obj(db, cur, u, "projectTemplate", {})
        t.update(name=C.s(p, "name", default="Шаблон: " + pr["name"], maxlen=200, required=True),
                 status="Черновик", kind="Из проекта", cat=pr["cat"], budgetHours=pr["budgetHours"],
                 durationDays=span, stages=stages, version=1, desc="Снимок структуры проекта " + pr["code"])
        C.save(db, cur, "projectTemplate", t)
        C.audit(db, cur, u, "portfolio", "Шаблон создан из проекта", "Шаблон проекта", t["id"], {"project": pr["code"], "stages": len(stages)})
        return t, C.msg("Шаблон создан из проекта", "%s · этапов: %d" % (t["code"], len(stages)))

    @reg("proj.card")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "id", required=True, label="Проект"))
        C.guard(db, cur, u, "portfolio", "view", pr)
        tasks = [t for t in db.all_ent(cur, "task") if t["projectId"] == pr["id"]]
        docs = [d for d in db.all_ent(cur, "doc") if d.get("projectId") == pr["id"]]
        risks = [r for r in db.all_ent(cur, "risk") if r.get("projectId") == pr["id"]]
        calcs = [c for c in db.all_ent(cur, "calc") if c.get("projectId") == pr["id"]]
        return {"project": pr, "kpi": schedule_kpi(db, cur, u, pr),
                "stages": [{"id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"],
                            "progress": t["progress"], "start": t["start"], "end": t["end"]}
                           for t in tasks if not t.get("parent")],
                "links": pr.get("links") or [], "closure": pr.get("closure") or {},
                "attrs": pr.get("attrs") or {}, "baselines": pr.get("baselines") or [],
                "related": {"docs": len(docs), "risks": len(risks), "calcs": len(calcs), "tasks": len(tasks)},
                "lifecycle": {"status": pr["status"], "transitions": g["P_TRANS"].get(pr["status"], []),
                              "archived": pr["status"] == "Архивный", "archivedAt": pr.get("archivedAt"),
                              "closed": bool((pr.get("closure") or {}).get("closedAt"))}}, None

    @reg("proj.attrs")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "id", required=True, label="Проект"))
        C.guard(db, cur, u, "portfolio", "edit", pr)
        attrs = dict(pr.get("attrs") or {})
        allowed = ("customer", "contract", "nirStage", "direction", "complexity", "priority", "curator",
                   "objectAddress", "financing", "tags", "notes")
        data = p.get("data") or {}
        if not isinstance(data, dict):
            E("Поля карточки должны быть объектом")
        for k, v in data.items():
            if k not in allowed:
                E("Неизвестное поле карточки проекта: %s" % k, "BAD_FIELD")
            attrs[k] = [str(x)[:80] for x in v][:50] if isinstance(v, list) else str(v)[:2000]
        before = pr.get("attrs") or {}
        pr["attrs"] = attrs
        db.save_ent(cur, "project", pr)
        C.audit(db, cur, u, "portfolio", "Карточка проекта изменена", "Проект", pr["id"],
                {"before": before, "after": attrs}, cat="AUDIT")
        return pr, C.msg("Карточка проекта сохранена", pr["code"])

    @reg("proj.close")
    def h(db, cur, u, p):
        """Закрытие проекта: контроль целостности (задачи, документы, акт) и фиксация результата."""
        pr = C.project(db, cur, C.s(p, "id", required=True, label="Проект"))
        C.guard(db, cur, u, "portfolio", "edit", pr)
        act = C.s(p, "act", required=True, maxlen=4000, label="Основание закрытия (акт/протокол)")
        tasks = [t for t in db.all_ent(cur, "task") if t["projectId"] == pr["id"]]
        open_tasks = [t["code"] for t in tasks if t["status"] not in C.G["DONE_ST"] + ["Отменена"]]
        docs = [d for d in db.all_ent(cur, "doc") if d.get("projectId") == pr["id"]]
        pending_docs = [d["code"] for d in docs if d["status"] not in ("Утверждён", "Действует", "Аннулирован")]
        checks = [{"key": "tasks", "name": "Все задачи закрыты или отменены", "ok": not open_tasks, "details": open_tasks[:20]},
                  {"key": "docs", "name": "Документы утверждены", "ok": not pending_docs, "details": pending_docs[:20]},
                  {"key": "act", "name": "Основание закрытия указано", "ok": bool(act.strip()), "details": []}]
        failed = [c["name"] for c in checks if not c["ok"]]
        if failed and not p.get("force"):
            E("Проект нельзя закрыть: %s" % "; ".join(failed), "CLOSURE_BLOCKED", 400, "Контроль закрытия проекта")
        if failed and p.get("force") and u["role"] not in ("admin", "head"):
            E("Закрытие с незакрытыми позициями доступно руководителю подразделения", "FORBIDDEN", 403)
        if pr["status"] not in ("Выполняется", "Требует внимания", "Приостановлен"):
            E("Закрытие доступно для выполняющегося проекта (текущий статус: %s)" % pr["status"])
        if pr["status"] != "Выполняется":
            pr["status"] = "Выполняется"
        pr["status"] = "Завершён"
        pr["closure"] = {"closedAt": now(), "closedBy": u["id"], "act": act, "checks": checks,
                         "forced": bool(failed), "reason": C.s(p, "reason", maxlen=1000)}
        db.save_ent(cur, "project", pr)
        C.audit(db, cur, u, "portfolio", "Проект закрыт", "Проект", pr["id"],
                {"code": pr["code"], "act": act[:200], "forced": bool(failed), "checks": checks})
        return pr, C.msg("Проект закрыт", "Архивирование доступно операцией «В архив»")

    @reg("proj.links")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "id", required=True, label="Проект"))
        C.guard(db, cur, u, "portfolio", "edit", pr)
        links = list(pr.get("links") or [])
        op = p.get("op", "add")
        if op == "add":
            kind = p.get("kind")
            if kind not in ("project", "risk", "doc", "calc", "meeting"):
                E("Тип связи: project/risk/doc/calc/meeting")
            target = C.s(p, "targetId", required=True, label="Объект связи")
            obj = g["get_req"](db, cur, kind, target)
            C.guard(db, cur, u, {"project": "portfolio", "risk": "risks", "doc": "docs", "calc": "calcs",
                                 "meeting": "meetings"}[kind], "view", obj)
            if any(x["kind"] == kind and x["id"] == target for x in links):
                E("Связь уже установлена")
            links.append({"kind": kind, "id": target, "note": C.s(p, "note", maxlen=300), "ts": now(), "by": u["id"]})
        elif op == "remove":
            links = [x for x in links if not (x["kind"] == p.get("kind") and x["id"] == p.get("targetId"))]
        else:
            E("Операция связи: add/remove")
        pr["links"] = links
        db.save_ent(cur, "project", pr)
        C.audit(db, cur, u, "portfolio", "Связи проекта изменены", "Проект", pr["id"], {"count": len(links), "op": op})
        return pr, C.msg("Связи сохранены", "Всего связей: %d" % len(links))

    @reg("proj.bulk")
    def h(db, cur, u, p):
        op = p.get("op")
        if op not in ("status", "pm", "cat", "archive"):
            E("Массовая операция проекта: status/pm/cat/archive")
        changed = []

        def apply(pr):
            before = pr["status"]
            if op == "status":
                to = p.get("to")
                if to not in g["P_TRANS"].get(pr["status"], []):
                    E("Workflow: «%s» → «%s» запрещён" % (pr["status"], to), "FORBIDDEN_TRANSITION")
                pr["status"] = to
            elif op == "pm":
                pm = C.s(p, "pm", required=True, label="Руководитель")
                C.user_row(db, cur, pm)
                pr["pm"] = pm
                pr["team"] = list(dict.fromkeys([pm] + (pr.get("team") or [])))
            elif op == "cat":
                pr["cat"] = C.s(p, "cat", required=True, maxlen=100, label="Категория")
            else:
                if pr["status"] == "Архивный":
                    E("Проект уже в архиве")
                pr["archivedFrom"] = pr["status"]
                pr["status"] = "Архивный"
                pr["archivedAt"] = now()
            db.save_ent(cur, "project", pr)
            changed.append({"id": pr["id"], "code": pr["code"], "before": before, "after": pr["status"]})
            return changed[-1]
        res = C.bulk_core(db, cur, u, "project", p.get("ids"), apply, "portfolio",
                          "delete" if op == "archive" else "edit")
        C.audit(db, cur, u, "portfolio", "Массовая операция проектов: %s" % op, "Проект", "",
                {"op": op, "updated": res["updated"], "failed": len(res["failed"])})
        return res, C.msg("Обновлено проектов: %d" % res["updated"],
                          "Отказов: %d · права проверены по каждому объекту" % len(res["failed"]))

    @reg("proj.report")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "portfolio", "view")
        policy = g["access_policy"](db, cur, u)
        rows = []
        for pr in db.all_ent(cur, "project"):
            if not g["project_visible"](db, cur, u, pr["id"], policy):
                continue
            if p.get("status") and pr["status"] != p["status"]:
                continue
            if p.get("cat") and pr["cat"] != p["cat"]:
                continue
            k = schedule_kpi(db, cur, u, pr)
            rows.append([pr["code"], pr["name"], pr["status"], pr["cat"], pr["start"], pr["end"],
                         k["tasks"], k["done"], k["late"], k["progress"], k["planHours"], k["actualHours"],
                         k["maxShift"], (pr.get("closure") or {}).get("closedAt") or ""])
        head = ["Код", "Наименование", "Статус", "Категория", "Начало", "Окончание", "Задач", "Закрыто",
                "Просрочено", "Прогресс, %", "План, ч", "Факт, ч", "Сдвиг, дн", "Закрыт"]
        fmt = p.get("format")
        if fmt:
            return C.export(db, cur, u, "portfolio", "Портфель проектов", head, rows, fmt,
                            subtitle="СУП-ИП · M01 · %s" % today()), None
        return {"headers": head, "rows": rows, "total": len(rows), "ts": now()}, None

    @reg("proj.baselines")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "id", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "view", pr)
        return {"current": pr.get("baseline") or {}, "versions": pr.get("baselines") or [],
                "baselineAt": pr.get("baselineAt")}, None

    # ---------------------------------------------------------------- M02
    @reg("task.card")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "view", t)
        return task_card(db, cur, u, t), None

    @reg("task.attrs")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "edit", t)
        if p.get("section") in (8, 9):
            E("Вкладка «%s» доступна только для чтения: комментарии и история ведутся отдельными операциями"
              % SECTIONS[p["section"]], "READONLY_SECTION")
        before = clone(t.get("attrs") or {})
        task_attrs_merge(t, p)
        log_task(t, u, "attrs.section%d" % p.get("section", 1), before, t["attrs"], C.s(p, "reason", maxlen=500))
        db.save_ent(cur, "task", t)
        C.audit(db, cur, u, "tasks", "Карточка задачи: вкладка %d" % p.get("section", 1), "Задача", t["id"],
                {"code": t["code"], "section": p.get("section", 1)}, cat="AUDIT")
        return t, C.msg("Поля карточки сохранены", SECTIONS[p.get("section", 1)])

    @reg("task.coassignees")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "edit", t)
        ids = C.lst(p, "ids", maxlen=50, label="Соисполнители")
        if any(not isinstance(x, str) for x in ids):
            E("Соисполнители: список идентификаторов")
        ids = [x for x in dict.fromkeys(ids) if x != t.get("assignee")]
        for uid_ in ids:
            row = C.user_row(db, cur, uid_)
            if row["blocked"]:
                E("Сотрудник %s заблокирован" % row["name"])
        before = t.get("coassignees") or []
        t["coassignees"] = ids
        log_task(t, u, "coassignees", before, ids)
        db.save_ent(cur, "task", t)
        C.notify_many(db, cur, [x for x in ids if x not in before], "task.coassignee",
                      "Вы назначены соисполнителем", "%s · %s" % (t["code"], t["title"]), "Задача", t["id"],
                      dedupe_suffix="%s:%s" % (t["id"], now()))
        C.audit(db, cur, u, "tasks", "Соисполнители задачи изменены", "Задача", t["id"],
                {"code": t["code"], "before": before, "after": ids})
        return t, C.msg("Соисполнители сохранены", "Назначено: %d" % len(ids))

    @reg("task.criteria")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "edit", t)
        items = C.lst(p, "criteria", maxlen=50, label="Критерии приёмки")
        out, ids = [], set()
        for idx, c in enumerate(items):
            if not isinstance(c, dict):
                E("Критерий приёмки должен быть объектом")
            cid = str(c.get("id") or "c%d" % (idx + 1))[:40]
            if cid in ids:
                E("Идентификаторы критериев должны быть уникальны")
            ids.add(cid)
            title = str(c.get("title") or "").strip()[:300]
            if not title:
                E("Формулировка критерия обязательна")
            typ = c.get("type") or "иной проверяемый результат"
            if typ not in CRIT_TYPES:
                E("Тип критерия: %s" % ", ".join(CRIT_TYPES))
            prev = next((x for x in criteria_of(t) if x["id"] == cid), {})
            out.append({"id": cid, "title": title, "method": str(c.get("method") or "Проверка результата")[:200],
                        "type": typ, "required": bool(c.get("required", True)),
                        "result": prev.get("result", "Не проверено"), "checkedBy": prev.get("checkedBy"),
                        "checkedAt": prev.get("checkedAt"), "evidence": prev.get("evidence")})
        acc = dict(t.get("acceptance") or {})
        acc["criteria"] = out
        acc.pop("acceptedAt", None)
        t["acceptance"] = acc
        log_task(t, u, "acceptance.criteria", len(criteria_of(t)), len(out))
        db.save_ent(cur, "task", t)
        C.audit(db, cur, u, "tasks", "Критерии приёмки изменены", "Задача", t["id"], {"code": t["code"], "count": len(out)})
        return acceptance_state(t), C.msg("Критерии приёмки сохранены", "Обязательных: %d" % sum(1 for c in out if c["required"]))

    @reg("task.criterion.check")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "approve", t)
        cid = C.s(p, "criterionId", required=True, label="Критерий")
        result = p.get("result")
        if result not in CRIT_RESULTS:
            E("Результат проверки: %s" % ", ".join(CRIT_RESULTS))
        acc = dict(t.get("acceptance") or {})
        crit = list(acc.get("criteria") or [])
        target = next((c for c in crit if c["id"] == cid), None)
        if not target:
            E("Критерий не найден", "NOT_FOUND", 404)
        if result == "Подтверждено" and target["type"] == "документ" and not p.get("docId"):
            E("Подтверждение критерия типа «документ» требует ссылки на документ M09", "NEED_EVIDENCE")
        target.update(result=result, checkedBy=u["id"], checkedAt=now(),
                      comment=C.s(p, "comment", maxlen=1000),
                      evidence={"docId": p.get("docId"), "calcId": p.get("calcId"), "note": C.s(p, "note", maxlen=500)})
        acc["criteria"] = crit
        t["acceptance"] = acc
        log_task(t, u, "acceptance.check", cid, result)
        db.save_ent(cur, "task", t)
        C.audit(db, cur, u, "tasks", "Проверка критерия приёмки", "Задача", t["id"],
                {"code": t["code"], "criterion": cid, "result": result})
        return acceptance_state(t), C.msg("Критерий: " + result)

    @reg("task.accept")
    def h(db, cur, u, p):
        """Приёмка результата: все обязательные критерии подтверждены, статус «Принята»."""
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "approve", t)
        if t["status"] != "На проверке":
            E("Приёмка выполняется для задачи в статусе «На проверке» (текущий: %s)" % t["status"])
        check_acceptance(db, cur, t["id"])
        if not (t.get("result") or "").strip():
            E("Не описан результат выполнения задачи", "NEED_RESULT")
        acc = dict(t.get("acceptance") or {})
        acc.update(acceptedBy=u["id"], acceptedAt=now(), comment=C.s(p, "comment", maxlen=2000),
                   snapshot=[clone(c) for c in acc.get("criteria") or []])
        t["acceptance"] = acc
        db.save_ent(cur, "task", t)
        res, m = core["task.status"](db, cur, u, {"id": t["id"], "to": "Принята", "_action": "task.status"})
        C.audit(db, cur, u, "tasks", "Результат задачи принят", "Задача", t["id"],
                {"code": t["code"], "criteria": len(acc.get("criteria") or [])})
        return res, C.msg("Результат принят", "Задача переведена в статус «Принята»")

    @reg("task.reopen")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "approve", t)
        reason = C.s(p, "reason", required=True, maxlen=1000, label="Основание возврата")
        if t["status"] not in ("На проверке", "Принята", "Закрыта"):
            E("Возврат на доработку возможен из статусов «На проверке», «Принята», «Закрыта»")
        acc = dict(t.get("acceptance") or {})
        acc.update(acceptedAt=None, acceptedBy=None, reopenedAt=now(), reopenReason=reason)
        for c in acc.get("criteria") or []:
            if c.get("result") == "Подтверждено" and p.get("resetCriteria"):
                c.update(result="Не проверено", checkedBy=None, checkedAt=None)
        t["acceptance"] = acc
        t["status"] = "Возвращена на доработку"
        t["progress"] = 60
        log_task(t, u, "reopen", "Принята", "Возвращена на доработку", reason)
        db.save_ent(cur, "task", t)
        if t.get("assignee"):
            C.notify(db, cur, t["assignee"], "task.reopen", "Задача возвращена на доработку",
                     "%s · %s" % (t["code"], reason), "Задача", t["id"], dedupe="reopen:%s:%s" % (t["id"], now()))
        C.audit(db, cur, u, "tasks", "Задача возвращена на доработку", "Задача", t["id"],
                {"code": t["code"], "reason": reason}, level="warning")
        return t, C.msg("Задача возвращена на доработку", reason[:120])

    @reg("task.attach")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "edit", t)
        att = list(t.get("attachments") or [])
        if p.get("op", "add") == "remove":
            att = [a for a in att if a.get("id") != p.get("attachmentId")]
        else:
            doc_id = C.s(p, "docId", required=True, label="Документ M09")
            doc = g["get_req"](db, cur, "doc", doc_id)
            C.guard(db, cur, u, "docs", "view", doc)
            att.append({"id": C.uid("att"), "docId": doc_id, "version": p.get("version") or (len(doc.get("versions") or []) or None),
                        "desc": C.s(p, "desc", maxlen=500), "docType": doc["type"], "fileName": p.get("fileName", ""),
                        "addedAt": now(), "addedBy": u["id"]})
        t["attachments"] = att
        log_task(t, u, "attachments", None, len(att))
        db.save_ent(cur, "task", t)
        C.audit(db, cur, u, "tasks", "Вложения задачи изменены", "Задача", t["id"], {"code": t["code"], "count": len(att)})
        return t, C.msg("Вложения сохранены", "Ссылка на документ M09 сохраняется при его переименовании")

    @reg("task.actual")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "edit", t)
        before = {"actualStart": t.get("actualStart"), "actualEnd": t.get("actualEnd")}
        if p.get("actualStart"):
            t["actualStart"] = C.date(p["actualStart"], "Фактическое начало")
        if p.get("actualEnd"):
            t["actualEnd"] = C.date(p["actualEnd"], "Фактическое завершение")
        if t.get("actualStart") and t.get("actualEnd") and t["actualEnd"] < t["actualStart"]:
            E("Фактическое завершение раньше фактического начала")
        if t.get("actualEnd") and t["status"] not in C.G["DONE_ST"]:
            E("Фактическая дата завершения фиксируется для принятой или закрытой задачи")
        log_task(t, u, "actual", before, {"actualStart": t.get("actualStart"), "actualEnd": t.get("actualEnd")})
        db.save_ent(cur, "task", t)
        C.audit(db, cur, u, "tasks", "Фактические даты задачи", "Задача", t["id"], {"code": t["code"], **before})
        return t, C.msg("Фактические даты сохранены")

    @reg("task.progress.calc")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "edit", t)
        method = p.get("method") or (t.get("attrs") or {}).get("progressMethod") or "subtasks"
        if method not in PROGRESS_METHODS:
            E("Метод расчёта прогресса: %s" % ", ".join(PROGRESS_METHODS))
        if method == "manual":
            E("Ручной метод не пересчитывается: задайте значение операцией task.progress")
        value = rollup_progress(db, cur, t, method)
        if value is None:
            E("Нет подзадач или контрольных точек для расчёта прогресса", "NO_DATA")
        before = t["progress"]
        t["progress"] = int(max(0, min(100, value)))
        attrs = dict(t.get("attrs") or {})
        attrs["progressMethod"] = method
        t["attrs"] = attrs
        log_task(t, u, "progress", before, t["progress"], "метод: " + method)
        db.save_ent(cur, "task", t)
        C.audit(db, cur, u, "tasks", "Прогресс рассчитан", "Задача", t["id"],
                {"code": t["code"], "method": method, "before": before, "after": t["progress"]})
        return t, C.msg("Прогресс: %d%%" % t["progress"], "Метод: " + method)

    @reg("task.bulk")
    def h(db, cur, u, p):
        op = p.get("op")
        if op not in ("status", "assignee", "priority", "shift", "progress"):
            E("Массовая операция задачи: status/assignee/priority/shift/progress")

        # Исполнитель не меняет защищённые поля задачи и не выполняет недоступные ему переходы
        # (те же ограничения, что и в одиночной операции task.update / task.status).
        if u["role"] == "exec" and op in ("assignee", "priority", "shift"):
            E("Исполнитель не изменяет поле «%s» массовой операцией" % op, "FORBIDDEN", 403)

        def apply(t):
            before = clone({k: t.get(k) for k in ("status", "assignee", "priority", "start", "end", "progress")})
            if u["role"] == "exec" and not g["task_participant"](t, u["id"]):
                E("Задача не назначена исполнителю", "FORBIDDEN", 403)
            if op == "status":
                to = p.get("to")
                if to not in g["T_TRANS"].get(t["status"], []):
                    E("Workflow: «%s» → «%s» запрещён" % (t["status"], to), "FORBIDDEN_TRANSITION")
                if u["role"] == "exec" and to not in g["EXEC_TRANS"].get(t["status"], []):
                    E("Переход «%s» недоступен роли Исполнитель" % to, "FORBIDDEN", 403)
                if to in ("Принята", "Закрыта"):
                    check_acceptance(db, cur, t["id"])
                g["apply_task_status"](t, to)
            elif op == "assignee":
                uid_ = C.s(p, "assignee", required=True, label="Исполнитель")
                row = C.user_row(db, cur, uid_)
                if row["blocked"]:
                    E("Сотрудник заблокирован")
                t["assignee"] = uid_
            elif op == "priority":
                if p.get("priority") not in PRIORITIES:
                    E("Приоритет: %s" % ", ".join(PRIORITIES))
                t["priority"] = p["priority"]
            elif op == "shift":
                delta = C.i(p, "delta", lo=-365, hi=365, label="Сдвиг, дней")
                t["start"] = dISO(parseD(t["start"]) + datetime.timedelta(days=delta))
                t["end"] = dISO(parseD(t["end"]) + datetime.timedelta(days=delta))
            else:
                t["progress"] = C.i(p, "value", lo=0, hi=100, label="Прогресс")
            log_task(t, u, "bulk." + op, before, {k: t.get(k) for k in before})
            db.save_ent(cur, "task", t)
            return {"id": t["id"], "code": t["code"], "before": before, "after": {k: t.get(k) for k in before}}
        res = C.bulk_core(db, cur, u, "task", p.get("ids"), apply, "tasks", "edit")
        C.audit(db, cur, u, "tasks", "Массовая операция задач: %s" % op, "Задача", "",
                {"op": op, "updated": res["updated"], "failed": len(res["failed"])})
        return res, C.msg("Обновлено задач: %d" % res["updated"], "Отказов: %d" % len(res["failed"]))

    @reg("task.history")
    def h(db, cur, u, p):
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "view", t)
        return {"id": t["id"], "history": t.get("history") or [], "comments": t.get("comments") or [],
                "readonly": True}, None

    # ---------------------------------------------------------------- M03
    @reg("board.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "kanban", "view")
        return C.list_visible(db, cur, u, "board"), None

    @reg("board.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "kanban", "edit")
        if p.get("id"):
            C.check_rev(db, cur, "board", p)
            b = C.writable(db, cur, u, "board", C.get(db, cur, "board", p["id"]))
        else:
            b = C.new_obj(db, cur, u, "board", p)
            if b.get("projectId"):
                C.project(db, cur, b["projectId"])
        b["name"] = C.s(p, "name", default=b.get("name") or "Доска проекта", maxlen=200, required=True)
        b["status"] = "Действует"
        old_cols = list(b.get("columns") or [])
        new_data = board_data(p, C.data_part(b))
        if p.get("id") and "columns" in p:
            kept = {c["id"] for c in new_data["columns"]}
            for col in old_cols:
                if col["id"] in kept:
                    continue
                if b.get("projectId"):
                    cur.execute("SELECT COUNT(*) AS n FROM tasks WHERE status = ANY(%s) AND project_id=%s",
                                (col["statuses"], b["projectId"]))
                else:
                    cur.execute("SELECT COUNT(*) AS n FROM tasks WHERE status = ANY(%s)", (col["statuses"],))
                n = cur.fetchone()["n"]
                if n and not p.get("force"):
                    E("Колонка «%s» содержит задачи (%d): переместите их в другую колонку" % (col["name"], n),
                      "COLUMN_NOT_EMPTY", 400, "Удаление колонки")
        b.update(new_data)
        C.history(b, u, "Доска сохранена", {"columns": len(b["columns"])})
        C.save(db, cur, "board", b)
        C.audit(db, cur, u, "kanban", "Доска канбан сохранена", "Доска", b["id"],
                {"name": b["name"], "columns": len(b["columns"]), "wip": {c["id"]: c["wip"] for c in b["columns"]}})
        return b, C.msg("Доска сохранена", "%s · колонок: %d" % (b["code"], len(b["columns"])))

    @reg("board.delete")
    def h(db, cur, u, p):
        b = C.writable(db, cur, u, "board", C.get(db, cur, "board", p["id"]), "edit")
        C.drop(db, cur, "board", b["id"])
        C.audit(db, cur, u, "kanban", "Доска удалена", "Доска", b["id"], {"name": b["name"]}, cat="AUDIT", level="warning")
        return True, C.msg("Доска удалена", "Задачи не изменяются: доска — представление M02")

    @reg("board.view")
    def h(db, cur, u, p):
        b = C.readable(db, cur, u, "board", C.s(p, "id", required=True, label="Доска"))
        return board_view(db, cur, u, b), None

    @reg("board.move")
    def h(db, cur, u, p):
        """Перемещение карточки с учётом колонок доски, их WIP-лимитов и workflow задачи."""
        b = C.readable(db, cur, u, "board", C.s(p, "id", required=True, label="Доска"))
        t = C.task(db, cur, C.s(p, "taskId", required=True, label="Задача"))
        C.guard(db, cur, u, "tasks", "edit", t)
        col = next((c for c in b["columns"] if c["id"] == p.get("columnId")), None)
        if not col:
            E("Колонка не найдена", "NOT_FOUND", 404)
        if t["status"] in col["statuses"]:
            return t, None
        path = g["trans_path"](t["status"], col["target"], u["role"] == "exec")
        if path is None:
            E("Переход «%s» → «%s» запрещён workflow задачи" % (t["status"], col["target"]),
              "FORBIDDEN_TRANSITION", 400, "Недопустимое перемещение")
        if "Принята" in path:
            C.guard(db, cur, u, "tasks", "approve", t)
            check_acceptance(db, cur, t["id"])
        if col.get("wip"):
            # WIP считается в области доски: для проектной доски — только задачи этого проекта.
            if b.get("projectId"):
                cur.execute("SELECT COUNT(*) AS n FROM tasks WHERE status = ANY(%s) AND id<>%s AND project_id=%s",
                            (col["statuses"], t["id"], b["projectId"]))
            else:
                cur.execute("SELECT COUNT(*) AS n FROM tasks WHERE status = ANY(%s) AND id<>%s",
                            (col["statuses"], t["id"]))
            n = cur.fetchone()["n"]
            if n >= col["wip"]:
                if b.get("wipMode", "block") == "block":
                    C.audit(db, cur, u, "kanban", "Отклонено перемещение: WIP-лимит колонки", "Задача", t["id"],
                            {"column": col["id"], "limit": col["wip"], "count": n}, level="warning")
                    E("Колонка «%s»: %d из %d задач. Завершите начатое или измените лимит."
                      % (col["name"], n, col["wip"]), "WIP_FULL", 400, "WIP-лимит колонки")
        if "На проверке" in path and not (p.get("result") or t.get("result") or "").strip():
            E("Колонка «%s» требует описание результата" % col["name"], "NEED_RESULT")
        if p.get("result"):
            t["result"] = C.s(p, "result", maxlen=4000)
        before = t["status"]
        for st in path:
            g["apply_task_status"](t, st)
        log_task(t, u, "kanban.move", before, t["status"], "доска " + b["code"])
        db.save_ent(cur, "task", t)
        C.audit(db, cur, u, "kanban", "Канбан: перемещение карточки", "Задача", t["id"],
                {"board": b["id"], "column": col["id"], "before": before, "after": t["status"], "chain": [before] + path})
        return t, C.msg("«%s» → «%s»" % (before, t["status"]), "Колонка «%s»" % col["name"])

    @reg("board.analytics")
    def h(db, cur, u, p):
        b = C.readable(db, cur, u, "board", C.s(p, "id", required=True, label="Доска"))
        return board_analytics(db, cur, u, b, p.get("period")), None

    @reg("board.prefs")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "kanban", "view")
        data = C.prefs(db, cur, u["id"], "kanban")
        data.update({k: v for k, v in (p.get("data") or {}).items() if k in ("filters", "sort", "swimlane", "columns", "boardId")})
        C.prefs_set(db, cur, u["id"], "kanban", data)
        return data, C.msg("Настройки доски сохранены", "Персонально для пользователя")

    # ---------------------------------------------------------------- M04
    @reg("gantt.paths")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "view", pr)
        return cpm(db, cur, pr["id"], C.i(p, "tolerance", default=0, lo=0, hi=30, label="Допуск резерва")), None

    @reg("gantt.plan")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "view", pr)
        net = cpm(db, cur, pr["id"])
        base = pr.get("baseline") or {}
        prefs = C.prefs(db, cur, u["id"], "gantt")
        rows = []
        for t in net["tasks"]:
            b = base.get(t["id"]) or {}
            rows.append(dict(t, baselineStart=b.get("start"), baselineEnd=b.get("end"),
                             shiftDays=diffD(t["end"], b["end"]) if b.get("end") and t["end"] else 0,
                             late=bool(t["end"] and t["end"] < today() and t["status"] not in C.G["DONE_ST"])))
        f = p.get("filters") or prefs.get("filters") or {}
        if f.get("status"):
            rows = [r for r in rows if r["status"] == f["status"]]
        if f.get("assignee"):
            rows = [r for r in rows if r["assignee"] == f["assignee"]]
        if f.get("critical"):
            rows = [r for r in rows if r["critical"]]
        if f.get("late"):
            rows = [r for r in rows if r["late"]]
        if f.get("priority"):
            rows = [r for r in rows if r.get("priority") == f["priority"]]
        if f.get("stage"):
            rows = [r for r in rows if r.get("parent") == f["stage"] or r["id"] == f["stage"]]
        if f.get("milestones"):
            rows = [r for r in rows if r.get("type") == "milestone"]
        if f.get("text"):
            rows = [r for r in rows if str(f["text"]).lower() in (r["title"] + r["code"]).lower()]
        return {"project": {"id": pr["id"], "code": pr["code"], "name": pr["name"], "start": pr["start"], "end": pr["end"]},
                "rows": rows, "network": {k: net[k] for k in ("paths", "durationDays", "incomplete", "finish", "anchor")},
                "kpi": schedule_kpi(db, cur, u, pr), "baselineAt": pr.get("baselineAt"),
                "filters": f, "ts": now(), "rev": db.rev(cur)}, None

    @reg("gantt.context")
    def h(db, cur, u, p):
        """Контекстная панель задачи: сроки, связи, ресурсы, риски, документы, отклонения."""
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        C.guard(db, cur, u, "gantt", "view", t)
        card = task_card(db, cur, u, t)
        pr = db.get_ent(cur, "project", t["projectId"])
        net = cpm(db, cur, t["projectId"])
        node = next((x for x in net["tasks"] if x["id"] == t["id"]), {})
        risks = [r for r in db.all_ent(cur, "risk") if r.get("projectId") == t["projectId"] and
                 (r.get("id") == t.get("riskId") or t["id"] in json.dumps(r.get("links") or []))]
        docs = [d for d in db.all_ent(cur, "doc") if d.get("taskId") == t["id"]]
        import deep_res
        load = deep_res.task_resources(db, cur, u, t["id"])
        return {"task": card, "network": node, "project": {"id": pr["id"], "code": pr["code"], "name": pr["name"]},
                "risks": [{"id": r["id"], "code": r["code"], "title": r["title"], "score": r["p"] * r["i"]} for r in risks],
                "docs": [{"id": d["id"], "code": d["code"], "title": d["title"], "status": d["status"]} for d in docs],
                "resources": load, "actualHours": actual_hours(db, cur, t["id"]),
                "deviations": [x for x in C.all_rows(db, cur, "deviation") if x.get("objectId") == t["id"]]}, None

    @reg("gantt.kpi")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "view", pr)
        return schedule_kpi(db, cur, u, pr), None

    @reg("gantt.edit")
    def h(db, cur, u, p):
        """Редактирование графика: новые даты с проверкой зависимостей и подтверждением последствий."""
        t = C.task(db, cur, C.s(p, "id", required=True, label="Задача"))
        pr = C.project(db, cur, t["projectId"])
        C.guard(db, cur, u, "gantt", "edit", pr)
        start = C.date(p.get("start") or t["start"], "Начало")
        end = C.date(p.get("end") or t["end"], "Окончание")
        if end < start:
            E("Окончание не может быть раньше начала")
        affected = []
        cur.execute("SELECT id,deps,start,\"end\",code FROM tasks WHERE project_id=%s AND id<>%s", (pr["id"], t["id"]))
        for r in cur.fetchall():
            for d in r["deps"] or []:
                if d.get("id") != t["id"]:
                    continue
                lag = int(d.get("lag") or 0)
                typ = d.get("type", "FS")
                need = {"FS": diffD(dISO(parseD(end) + datetime.timedelta(days=1 + lag)), r["start"]),
                        "SS": diffD(start, r["start"]) + lag,
                        "FF": diffD(end, r["end"]) + lag,
                        "SF": diffD(start, r["end"]) + lag}[typ]
                if need > 0:
                    affected.append({"id": r["id"], "code": r["code"], "type": typ, "lag": lag, "shiftDays": need})
        if affected and not p.get("confirm"):
            E("Перенос затрагивает зависимые задачи: %s. Подтвердите перенос (confirm=true) или включите каскад."
              % ", ".join(x["code"] for x in affected), "DEPENDENCY_IMPACT", 409, "Последствия переноса")
        before = {"start": t["start"], "end": t["end"]}
        t["start"], t["end"] = start, end
        log_task(t, u, "schedule", before, {"start": start, "end": end}, C.s(p, "reason", maxlen=500))
        db.save_ent(cur, "task", t)
        shifted = [t["code"]]
        if p.get("cascade"):
            queue, seen = [t["id"]], {t["id"]}
            while queue:
                ct = db.get_ent(cur, "task", queue.pop(0))
                cur.execute("SELECT id FROM tasks WHERE project_id=%s", (ct["projectId"],))
                for r in cur.fetchall():
                    if r["id"] in seen:
                        continue
                    x = db.get_ent(cur, "task", r["id"])
                    for d in x.get("deps") or []:
                        if d.get("id") != ct["id"]:
                            continue
                        lag = int(d.get("lag") or 0)
                        typ = d.get("type", "FS")
                        need = {"FS": diffD(dISO(parseD(ct["end"]) + datetime.timedelta(days=1 + lag)), x["start"]),
                                "SS": diffD(ct["start"], x["start"]) + lag,
                                "FF": diffD(ct["end"], x["end"]) + lag,
                                "SF": diffD(ct["start"], x["end"]) + lag}[typ]
                        if need > 0:
                            xb = {"start": x["start"], "end": x["end"]}
                            x["start"] = dISO(parseD(x["start"]) + datetime.timedelta(days=need))
                            x["end"] = dISO(parseD(x["end"]) + datetime.timedelta(days=need))
                            log_task(x, u, "schedule.cascade", xb, {"start": x["start"], "end": x["end"]}, "каскад от " + ct["code"])
                            db.save_ent(cur, "task", x)
                            shifted.append(x["code"])
                            seen.add(x["id"])
                            queue.append(x["id"])
        C.audit(db, cur, u, "gantt", "График изменён", "Задача", t["id"],
                {"code": t["code"], "before": before, "after": {"start": start, "end": end},
                 "cascade": bool(p.get("cascade")), "shifted": shifted, "reason": p.get("reason", "")}, level="warning")
        return {"task": t, "affected": affected, "shifted": shifted}, \
            C.msg("Сроки изменены", "Каскад: " + ", ".join(shifted) if len(shifted) > 1 else "Базовый план не изменён")

    @reg("gantt.baseline")
    def h(db, cur, u, p):
        """Новая версия базового плана с основанием; прежние версии сохраняются."""
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "edit", pr)
        reason = C.s(p, "reason", required=True, maxlen=1000, label="Основание новой версии плана")
        cur.execute("SELECT id,start,\"end\",plan_hours FROM tasks WHERE project_id=%s AND status<>'Отменена'", (pr["id"],))
        snap = {r["id"]: {"start": r["start"], "end": r["end"], "planHours": r["plan_hours"]} for r in cur.fetchall()}
        versions = list(pr.get("baselines") or [])
        n = len(versions) + 1
        versions.append({"version": n, "ts": now(), "by": u["id"], "reason": reason, "tasks": snap})
        pr["baselines"] = versions[-20:]
        pr["baseline"] = snap
        pr["baselineAt"] = now()
        db.save_ent(cur, "project", pr)
        C.audit(db, cur, u, "gantt", "Сохранена версия базового плана", "Проект", pr["id"],
                {"code": pr["code"], "version": n, "tasks": len(snap), "reason": reason})
        return {"version": n, "baseline": snap, "versions": len(pr["baselines"])}, \
            C.msg("Базовый план: версия %d" % n, "Зафиксировано задач: %d" % len(snap))

    @reg("gantt.baselines")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "view", pr)
        return {"versions": pr.get("baselines") or [], "current": pr.get("baseline") or {}}, None

    @reg("gantt.forecast")
    def h(db, cur, u, p):
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "view", pr)
        net = cpm(db, cur, pr["id"])
        k = schedule_kpi(db, cur, u, pr)
        rest = sum(t["planHours"] * (100 - t["progress"]) / 100 for t in db.all_ent(cur, "task")
                   if t["projectId"] == pr["id"] and t["status"] not in C.G["DONE_ST"] + ["Отменена"])
        days = C.i(p, "days", default=30, lo=1, hi=180, label="Горизонт прогноза")
        return {"finishByNetwork": net["finish"], "finishByPlan": k["forecastFinish"],
                "planFinish": pr["end"], "deviationDays": diffD(net["finish"] or pr["end"], pr["end"]),
                "criticalPaths": net["paths"], "remainingHours": round(rest, 1),
                "resources": resource_forecast(db, cur, u, pr, days),
                "incomplete": net["incomplete"], "ts": now()}, None

    @reg("gantt.png")
    def h_png(db, cur, u, p):
        """Растровый снимок графика (TP-M04-27): план, базовый план и факт раздельно."""
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "export", pr)
        net = cpm(db, cur, pr["id"])
        base = pr.get("baseline") or {}
        rows = [dict(t, baselineStart=(base.get(t["id"]) or {}).get("start"),
                     baselineEnd=(base.get(t["id"]) or {}).get("end")) for t in net["tasks"]]
        dates = [r[k] for r in rows for k in ("start", "end", "actualStart", "actualEnd") if r.get(k)]
        frm = p.get("from") or (min(dates) if dates else pr["start"])
        to = p.get("to") or (max(dates) if dates else pr["end"])
        frm, to = C.date_range(frm, to, "Период графика")
        import raster
        cv = raster.gantt_png(rows, frm, to, title="%s %s" % (pr["code"], pr["name"]), today_=today(),
                              day_px=C.i(p, "dayPx", default=14, lo=4, hi=40, label="Масштаб, пикс/день"))
        body = cv.png()
        C.audit(db, cur, u, "gantt", "Выгрузка графика в PNG", "Проект", pr["id"],
                {"rows": len(rows), "bytes": len(body), "period": [frm, to]}, cat="INTEGRATION")
        return {"name": "%s-gantt.png" % pr["code"], "format": "png", "width": cv.w, "height": cv.h,
                "base64": C.G["base64"].b64encode(body).decode(), "rows": len(rows),
                "period": {"from": frm, "to": to}}, \
            C.msg("График выгружен в PNG", "%d работ · %d×%d пикселей" % (len(rows), cv.w, cv.h))

    @reg("gantt.export")
    def h(db, cur, u, p):
        if (p.get("format") or "").lower() == "png":
            return h_png(db, cur, u, p)
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        C.guard(db, cur, u, "gantt", "view", pr)
        net = cpm(db, cur, pr["id"])
        base = pr.get("baseline") or {}
        head = ["Код", "Наименование", "Статус", "Начало", "Окончание", "Длительность, дн", "Резерв, дн",
                "Критическая", "Базовое начало", "Базовое окончание", "Прогресс, %",
                "Факт. начало", "Факт. окончание", "Отклонение факта, дн"]
        rows = [[t["code"], t["title"], t["status"], t["start"] or "", t["end"] or "", t["durationDays"],
                 t["totalFloat"], "да" if t["critical"] else "нет", (base.get(t["id"]) or {}).get("start", ""),
                 (base.get(t["id"]) or {}).get("end", ""), t["progress"],
                 t.get("actualStart") or "", t.get("actualEnd") or "", t.get("factShiftDays") or 0] for t in net["tasks"]]
        return C.export(db, cur, u, "gantt", "График %s" % pr["code"], head, rows, p.get("format", "xlsx"),
                        subtitle="СУП-ИП · M04 · %s · критический путь: %d работ" % (today(), len(net["critical"]))), None

    @reg("gantt.prefs")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "gantt", "view")
        data = C.prefs(db, cur, u["id"], "gantt")
        data.update({k: v for k, v in (p.get("data") or {}).items() if k in ("filters", "scale", "columns", "showBaseline", "showCritical")})
        C.prefs_set(db, cur, u["id"], "gantt", data)
        return data, C.msg("Настройки графика сохранены")

    # ---------------------------------------------------------------- персональные настройки
    @reg("prefs.get")
    def h(db, cur, u, p):
        module = C.s(p, "module", required=True, maxlen=40, label="Модуль")
        if module not in ("dash", "kanban", "gantt", "resources", "time", "control", "reports", "tasks", "docs", "calcs", "calendar", "risks"):
            E("Настройки этого модуля не поддерживаются")
        C.guard(db, cur, u, module, "view")
        return C.prefs(db, cur, u["id"], module), None

    @reg("prefs.set")
    def h(db, cur, u, p):
        module = C.s(p, "module", required=True, maxlen=40, label="Модуль")
        if module not in ("dash", "kanban", "gantt", "resources", "time", "control", "reports", "tasks", "docs", "calcs", "calendar", "risks"):
            E("Настройки этого модуля не поддерживаются")
        C.guard(db, cur, u, module, "view")
        data = p.get("data")
        if not isinstance(data, dict):
            E("Настройки должны быть объектом")
        C.json_size(data, 40_000, "Настройки")
        C.prefs_set(db, cur, u["id"], module, data)
        return data, C.msg("Настройки сохранены", "Персонально для пользователя · модуль " + module)


@C.collections
def plan_collections(db, cur, u):
    return {"projectTemplates": C.list_visible(db, cur, u, "projectTemplate") if "view" in C.perms(db, cur, u).get("portfolio", []) else [],
            "boards": C.list_visible(db, cur, u, "board") if "view" in C.perms(db, cur, u).get("kanban", []) else []}
