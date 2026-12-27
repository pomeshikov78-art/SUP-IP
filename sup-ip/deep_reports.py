# -*- coding: utf-8 -*-
"""Углубление M13 «Отчёты» и M00 «Главный дашборд» (ТТ-2 §2.24, §34, §15).

M13: каталог стандартных отчётов, мастер формирования (период → проект → состав разделов →
     проверка источников и прав → предпросмотр), конструктор пользовательских шаблонов
     с версионированием, периодические задания и пакетное формирование, согласование
     и утверждение экземпляра, контроль происхождения данных (lineage + контрольная сумма),
     выгрузка XLSX/CSV/PDF/DOCX/автономного HTML из сохранённого снимка, регистрация в M09.
M00: персонализация главного дашборда по роли, автообновление, расширенные фильтры,
     сохранение пользовательских представлений.

Данные собираются только через серверную проекцию прав (object_visible/access_policy),
произвольный SQL и пользовательские формулы не выполняются.
"""
import datetime
import hashlib
import json

import deepcore as C
import deep_analytics
from deepcore import E, clone, now, today, parseD, dISO, diffD

ANALYTICS_VARS = deep_analytics.VAR_NAMES


def g_rpc_error():
    return C.G["RpcError"]

C.register("reportTemplate", "report_templates", "reports", "ШО", "rtpl", "global", "Шаблон отчёта")
C.register("reportSchedule", "report_schedules", "reports", "РЗ", "rsched", "global", "Периодическое задание")

SECTIONS = [
    ("summary", "Сводка показателей", "M01", ["Показатель", "Значение"]),
    ("projects", "Портфель проектов", "M01", ["Код", "Наименование", "Статус", "РП", "Начало", "Окончание", "Готовность, %"]),
    ("tasks", "Задачи и исполнение", "M02", ["Код", "Задача", "Статус", "Исполнитель", "План, ч", "Факт, ч", "Готовность, %", "Просрочка"]),
    ("schedule", "Сроки и отклонения графика", "M04", ["Код", "Задача", "План. начало", "План. окончание", "Факт. окончание", "Отклонение, дн"]),
    ("resources", "Загрузка ресурсов", "M05", ["Ресурс", "Вид", "Мощность, ч", "План, ч", "Факт, ч", "Загрузка, %"]),
    ("labor", "Трудозатраты", "M06", ["Сотрудник", "Проект", "План, ч", "Факт, ч", "Отклонение, ч", "Утверждено, ч"]),
    ("control", "Контрольные точки и отклонения", "M07", ["Код", "Объект", "Вид", "Срок", "Состояние", "Просрочка, дн"]),
    ("risks", "Риски", "M08", ["Код", "Риск", "Категория", "P", "I", "Уровень", "Статус", "Владелец"]),
    ("docs", "Документы", "M09", ["Шифр", "Наименование", "Стадия", "Версия", "Статус", "Дата"]),
    ("calcs", "Инженерные расчёты", "M10", ["Код", "Расчёт", "Модель", "Версия", "Статус", "Проверен"]),
    ("calendar", "Календарь событий", "M12", ["Дата", "Событие", "Вид", "Участники"]),
]
SECTION_KEYS = [x[0] for x in SECTIONS]
SECTION_MODULE = {x[0]: x[2] for x in SECTIONS}
SECTION_HEAD = {x[0]: x[3] for x in SECTIONS}
CATALOG = [
    ("portfolio", "Отчёт по портфелю проектов", "Руководство", ["summary", "projects", "risks"], ["summary", "projects"]),
    ("project", "Отчёт по проекту", "Проектный", ["summary", "projects", "tasks", "schedule", "risks", "docs"], ["summary", "tasks"]),
    ("execution", "Отчёт об исполнении задач", "Исполнение", ["summary", "tasks", "schedule"], ["tasks"]),
    ("schedule", "Отчёт по срокам и отклонениям", "Исполнение", ["schedule", "control"], ["schedule"]),
    ("resources", "Отчёт о загрузке ресурсов", "Ресурсы", ["resources", "labor"], ["resources"]),
    ("labor", "Отчёт по трудозатратам", "Ресурсы", ["labor", "summary"], ["labor"]),
    ("control", "Отчёт по контролю выполнения", "Контроль", ["control", "tasks", "risks"], ["control"]),
    ("risks", "Отчёт по рискам", "Контроль", ["risks", "summary"], ["risks"]),
    ("docs", "Реестр документов", "Документация", ["docs"], ["docs"]),
    ("calcs", "Реестр инженерных расчётов", "НИОКР", ["calcs", "summary"], ["calcs"]),
    ("niod", "Отчёт по НИОКР", "НИОКР", ["summary", "calcs", "docs", "risks", "control"], ["summary", "calcs"]),
    ("calendar", "Календарный план мероприятий", "Планирование", ["calendar", "control"], ["calendar"]),
    ("full", "Сводный отчёт по всем разделам", "Руководство", SECTION_KEYS, ["summary"]),
]
REPORT_ST = ["Сформирован", "На проверке", "Возвращён", "Утверждён", "Аннулирован"]
TPL_ST = ["Черновик", "Опубликован", "Архивный"]
PERIODS = ["day", "week", "month", "quarter", "year", "custom"]
SCHED_PERIODS = ["daily", "weekly", "monthly", "quarterly"]
READS = ["rpt.catalog", "rpt.wizard", "rpt.preview", "rpt.compare", "rpt.card", "rpt.list", "rpt.lineage", "rpt.history", "rpt.quality",
         "rtpl.list", "rtpl.get", "rtpl.versions", "rsched.list", "dash.personal"]


def _fmt(ts):
    return datetime.datetime.fromtimestamp((ts or now()) / 1000).strftime("%d.%m.%Y %H:%M")


def _checksum(rows):
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def period_bounds(p):
    """Период отчёта: явные даты либо именованный период относительно текущей даты."""
    kind = p.get("period") or "month"
    if kind not in PERIODS:
        E("Период: %s" % ", ".join(PERIODS))
    if p.get("from") and p.get("to"):
        a, b = C.date_range(p["from"], p["to"], "Период отчёта")
        return {"kind": "custom", "from": a, "to": b}
    t = parseD(today())
    if kind == "day":
        a = b = dISO(t)
    elif kind == "week":
        a, b = dISO(t - datetime.timedelta(days=t.weekday())), dISO(t + datetime.timedelta(days=6 - t.weekday()))
    elif kind == "month":
        first = t.replace(day=1)
        nxt = (first + datetime.timedelta(days=31)).replace(day=1)
        a, b = dISO(first), dISO(nxt - datetime.timedelta(days=1))
    elif kind == "quarter":
        q = (t.month - 1) // 3
        first = t.replace(month=q * 3 + 1, day=1)
        nxt = (first + datetime.timedelta(days=95)).replace(day=1)
        nxt = nxt.replace(month=((nxt.month - 1) // 3) * 3 + 1, day=1)
        a, b = dISO(first), dISO(nxt - datetime.timedelta(days=1))
    elif kind == "year":
        a, b = dISO(t.replace(month=1, day=1)), dISO(t.replace(month=12, day=31))
    else:
        E("Период «custom» требует дат «from» и «to»", "NEED_PERIOD")
    return {"kind": kind, "from": a, "to": b}



# ---------------------------------------------------------------- сравнение периодов (M12)
def shift_bounds(per, kind, back):
    """Сдвиг границ периода на `back` периодов назад без обращения к БД."""
    a, b = parseD(per["from"]), parseD(per["to"])
    if back <= 0:
        return {"kind": kind, "from": per["from"], "to": per["to"]}
    if kind == "day":
        a2, b2 = a - datetime.timedelta(days=back), b - datetime.timedelta(days=back)
    elif kind == "week":
        a2, b2 = a - datetime.timedelta(days=7 * back), b - datetime.timedelta(days=7 * back)
    elif kind == "month":
        m = a.month - back
        y = a.year + (m - 1) // 12
        m = (m - 1) % 12 + 1
        a2 = a.replace(year=y, month=m, day=1)
        nm = m + 1
        ny = y + (nm - 1) // 12
        nm = (nm - 1) % 12 + 1
        b2 = (a.replace(year=ny, month=nm, day=1) - datetime.timedelta(days=1))
    elif kind == "quarter":
        m = a.month - 3 * back
        y = a.year + (m - 1) // 12
        m = (m - 1) % 12 + 1
        a2 = a.replace(year=y, month=m, day=1)
        nm = m + 3
        ny = y + (nm - 1) // 12
        nm = (nm - 1) % 12 + 1
        b2 = (a.replace(year=ny, month=nm, day=1) - datetime.timedelta(days=1))
    else:
        a2, b2 = a.replace(year=a.year - back), b.replace(year=b.year - back)
    return {"kind": kind, "from": dISO(a2), "to": dISO(b2)}


KPI_ORDER = [
    ("tasks.total", "Задач в периоде", "шт", "up"),
    ("tasks.done", "Задач завершено", "шт", "up"),
    ("tasks.overdue", "Просрочено", "шт", "down"),
    ("labor.plan", "План, ч", "ч", "neutral"),
    ("labor.fact", "Факт, ч", "ч", "up"),
    ("labor.approved", "Утверждено, ч", "ч", "up"),
    ("risks.opened", "Открыто рисков", "шт", "down"),
    ("docs.approved", "Утверждено документов", "шт", "up"),
    ("calcs.done", "Выполнено расчётов", "шт", "up"),
]


def period_kpi(db, cur, u, per):
    """Показатели периода: только видимые объекты, без изменения данных."""
    tasks = visible_core(db, cur, u, "task")
    entries = visible_core(db, cur, u, "time")
    risks = visible_core(db, cur, u, "risk")
    docs = visible_core(db, cur, u, "doc")
    calcs = visible_core(db, cur, u, "calc")

    def inp(value):
        return bool(value) and per["from"] <= str(value)[:10] <= per["to"]

    done_st = C.G["DONE_ST"]
    t_in = [t for t in tasks if inp(t.get("end")) or inp(t.get("start"))]
    e_in = [e for e in entries if inp(e.get("date"))]
    out = {
        "tasks.total": len(t_in),
        "tasks.done": sum(1 for t in t_in if t.get("status") in done_st),
        "tasks.overdue": sum(1 for t in t_in if t.get("status") not in done_st
                              and (t.get("end") or "") < today() and (t.get("end") or "") >= per["from"]),
        "labor.plan": round(sum(float(t.get("planHours") or 0) for t in t_in if inp(t.get("end"))), 2),
        "labor.fact": round(sum(float(e.get("hours") or 0) for e in e_in), 2),
        "labor.approved": round(sum(float(e.get("hours") or 0) for e in e_in if e.get("status") == "Утверждена"), 2),
        "risks.opened": sum(1 for r in risks if inp(_obj_date(r))),
        "docs.approved": sum(1 for d in docs if d.get("status") == "Утверждён" and inp(_obj_date(d))),
        "calcs.done": sum(1 for c in calcs if inp(_obj_date(c))),
    }
    return out


def _obj_date(o):
    """Дата создания объекта: явная дата, метка времени или начало истории."""
    if o.get("date"):
        return o["date"]
    ts = o.get("ts") or o.get("createdAt") or o.get("created")
    if ts:
        if isinstance(ts, str):
            return ts[:10]
        try:
            return datetime.datetime.fromtimestamp(float(ts) / 1000).strftime("%Y-%m-%d")
        except (TypeError, ValueError, OSError):
            return str(ts)[:10]
    hist = o.get("history") or []
    if hist and hist[0].get("ts"):
        try:
            return datetime.datetime.fromtimestamp(float(hist[0]["ts"]) / 1000).strftime("%Y-%m-%d")
        except (TypeError, ValueError, OSError):
            return ""
    return ""


def period_buckets(per, limit=8):
    """Разбиение периода на недели (или месяцы для года) для графика план/факт."""
    a, b = parseD(per["from"]), parseD(per["to"])
    span = (b - a).days + 1
    step = 7 if span <= 92 else 30
    out, cur_from = [], a
    while cur_from <= b and len(out) < limit:
        cur_to = min(cur_from + datetime.timedelta(days=step - 1), b)
        out.append({"from": dISO(cur_from), "to": dISO(cur_to)})
        cur_from = cur_to + datetime.timedelta(days=1)
    return out


def period_series(db, cur, u, per):
    tasks = visible_core(db, cur, u, "task")
    entries = visible_core(db, cur, u, "time")
    buckets = period_buckets(per)
    plan, fact = [], []
    for bk in buckets:
        plan.append(round(sum(float(t.get("planHours") or 0) for t in tasks
                              if bk["from"] <= str(t.get("end") or "")[:10] <= bk["to"]), 2))
        fact.append(round(sum(float(e.get("hours") or 0) for e in entries
                              if bk["from"] <= str(e.get("date") or "")[:10] <= bk["to"]), 2))
    labels = [str(bk["from"])[5:] + "…" + str(bk["to"])[5:] for bk in buckets]
    step = (parseD(buckets[0]["to"]) - parseD(buckets[0]["from"])).days + 1 if buckets else 7
    return {"labels": labels, "plan": plan, "fact": fact, "step": step}

SECTION_KIND = {"summary": "project", "projects": "project", "tasks": "task", "schedule": "task",
                "resources": "resource", "labor": "time", "control": "controlPoint", "risks": "risk",
                "docs": "doc", "calcs": "calc", "calendar": "calEvent"}


def _section_count(db, cur, u, key, per, pid=None):
    """Число объектов раздела, относящихся к периоду (для сравнения периодов)."""
    kind = SECTION_KIND.get(key)
    if not kind:
        return 0
    try:
        rows = visible_core(db, cur, u, kind)
    except Exception:                                    # коллекция может отсутствовать в поставке
        return 0
    if pid:
        rows = [x for x in rows if x.get("projectId") in (None, pid)]
    if key in ("summary", "projects", "resources"):
        return len(rows)
    if kind == "task":                                   # задачи учитываются пересечением периода
        return sum(1 for t in rows if (t.get("start") or per["from"]) <= per["to"]
                   and (t.get("end") or per["from"]) >= per["from"])
    return sum(1 for x in rows if per["from"] <= str(_obj_date(x))[:10] <= per["to"])


def in_period(date_str, per):
    if not date_str:
        return True
    return per["from"] <= str(date_str)[:10] <= per["to"]


def visible_core(db, cur, u, kind, policy=None):
    pol = policy or C.G["access_policy"](db, cur, u)
    return [o for o in db.all_ent(cur, kind) if C.G["object_visible"](db, cur, u, kind, o, pol)]


def collect(db, cur, u, params, keys):
    """Сбор данных разделов отчёта с проекцией прав и фиксацией происхождения."""
    per = period_bounds(params)
    pid = params.get("projectId") or None
    if pid:
        C.project(db, cur, pid)
        if not C.G["project_visible"](db, cur, u, pid):
            E("Проект недоступен вашей роли", "FORBIDDEN", 403)
    pol = C.G["access_policy"](db, cur, u)
    perms = C.perms(db, cur, u)
    uname = {x["id"]: x["name"] for x in C.users_all(db, cur)}
    sections, lineage, skipped = [], [], []

    def keep(o):
        return not pid or o.get("projectId") == pid or o.get("id") == pid

    def add(key, rows, ids, extra=None):
        rows = rows[:1000]
        sec = {"key": key, "name": dict((x[0], x[1]) for x in SECTIONS)[key], "module": SECTION_MODULE[key],
               "headers": SECTION_HEAD[key], "rows": rows, "count": len(rows)}
        if extra:
            sec.update(extra)
        sections.append(sec)
        lineage.append({"section": key, "module": SECTION_MODULE[key], "objects": len(ids),
                        "ids": ids[:1000], "checksum": _checksum(rows)})

    an_vars = {}
    if params.get("kpi"):
        try:
            _s, an_vars = deep_analytics.ANALYTICS["metrics"](db, cur, u, params)
        except Exception:                                      # noqa: BLE001 — аналитика может быть отключена
            an_vars = {}
    projects = [x for x in visible_core(db, cur, u, "project", pol) if keep(x)]
    tasks = [x for x in visible_core(db, cur, u, "task", pol) if keep(x)]
    tasks_p = [x for x in tasks if in_period(x.get("end"), per) or in_period(x.get("start"), per)]
    entries = [x for x in visible_core(db, cur, u, "time", pol) if keep(x) and in_period(x.get("date"), per)]
    fact_task, fact_user, approved_user = {}, {}, {}
    for e in entries:
        h = float(e.get("hours") or 0)
        if e.get("taskId"):
            fact_task[e["taskId"]] = fact_task.get(e["taskId"], 0) + h
        fact_user[e.get("userId")] = fact_user.get(e.get("userId"), 0) + h
        if e.get("status") == "Утверждена":
            approved_user[e.get("userId")] = approved_user.get(e.get("userId"), 0) + h
    plan_user = {}
    for t in tasks_p:
        if t.get("assignee"):
            plan_user[t["assignee"]] = plan_user.get(t["assignee"], 0) + float(t.get("planHours") or 0)
    overdue = [t for t in tasks_p if t.get("status") not in C.G["DONE_ST"] and (t.get("end") or "") < today()]

    for key in keys:
        mod = {"M01": "portfolio", "M02": "tasks", "M04": "gantt", "M05": "resources", "M06": "time",
               "M07": "control", "M08": "risks", "M09": "docs", "M10": "calcs", "M12": "calendar"}[SECTION_MODULE[key]]
        if "view" not in perms.get(mod, []):
            skipped.append({"section": key, "reason": "Нет права просмотра модуля %s" % SECTION_MODULE[key]})
            continue
        if key == "summary":
            done = [t for t in tasks_p if t.get("status") in C.G["DONE_ST"]]
            plan = sum(float(t.get("planHours") or 0) for t in tasks_p)
            fact = sum(fact_task.values())
            rows = [["Проектов в выборке", len(projects)], ["Задач в выборке", len(tasks_p)],
                    ["Задач завершено", len(done)], ["Просрочено задач", len(overdue)],
                    ["Плановые трудозатраты, ч", round(plan, 2)], ["Фактические трудозатраты, ч", round(fact, 2)],
                    ["Отклонение трудозатрат, ч", round(fact - plan, 2)],
                    ["Средняя готовность, %", round(sum(float(t.get("progress") or 0) for t in tasks_p) / max(1, len(tasks_p)), 1)],
                    ["Период", "%s — %s" % (per["from"], per["to"])]]
            add(key, rows, [t["id"] for t in tasks_p],
                {"kpi": [{"name": r[0], "value": r[1]} for r in rows[:6]]})
        elif key == "projects":
            rows = [[x["code"], x["name"], x["status"], uname.get(x.get("pm"), ""), x.get("start", ""), x.get("end", ""),
                     round(sum(float(t.get("progress") or 0) for t in tasks if t.get("projectId") == x["id"]) /
                           max(1, len([t for t in tasks if t.get("projectId") == x["id"]])), 1)] for x in projects]
            add(key, rows, [x["id"] for x in projects],
                {"chart": {"kind": "bar", "labels": [x["code"] for x in projects][:20],
                           "values": [len([t for t in tasks if t.get("projectId") == x["id"]]) for x in projects][:20],
                           "unit": "задач"}})
        elif key == "tasks":
            rows = [[t["code"], t["title"], t["status"], uname.get(t.get("assignee"), ""), t.get("planHours", 0),
                     round(fact_task.get(t["id"], 0), 2), t.get("progress", 0),
                     "да" if t in overdue else "нет"] for t in tasks_p]
            add(key, rows, [t["id"] for t in tasks_p],
                {"chart": {"kind": "pie", "labels": sorted({t["status"] for t in tasks_p}),
                           "values": [len([x for x in tasks_p if x["status"] == s]) for s in sorted({t["status"] for t in tasks_p})],
                           "unit": "задач"}})
        elif key == "schedule":
            rows = []
            for t in tasks_p:
                bl = (t.get("attrs") or {}).get("baseline") or {}
                plan_end = bl.get("end") or t.get("end") or ""
                fact_end = t.get("actualEnd") or ""
                delta = diffD(fact_end, plan_end) if fact_end and plan_end else (
                    diffD(today(), plan_end) if plan_end and t.get("status") not in C.G["DONE_ST"] and plan_end < today() else 0)
                rows.append([t["code"], t["title"], bl.get("start") or t.get("start", ""), plan_end, fact_end, delta])
            add(key, rows, [t["id"] for t in tasks_p])
        elif key == "resources":
            res = C.list_visible(db, cur, u, "resource")
            rows = []
            for r in res:
                cap = deep_analytics.capacity_of(r) * 20
                plan = sum(float(a.get("hours") or 0) for a in C.list_visible(db, cur, u, "assignment")
                           if a.get("resourceId") == r["id"])
                fact = fact_user.get(r.get("userId"), 0)
                rows.append([r["name"], r.get("kind", ""), round(cap, 1), round(plan, 1), round(fact, 1),
                             round(100.0 * plan / cap, 1) if cap else 0])
            add(key, rows, [r["id"] for r in res],
                {"chart": {"kind": "bar", "labels": [r["name"] for r in res][:20],
                           "values": [round(sum(float(a.get("hours") or 0) for a in C.list_visible(db, cur, u, "assignment")
                                                  if a.get("resourceId") == r["id"]), 1) for r in res][:20], "unit": "ч"}})
        elif key == "labor":
            rows = []
            for uid_, name in sorted(uname.items(), key=lambda x: x[1]):
                f = fact_user.get(uid_, 0)
                pl = plan_user.get(uid_, 0)
                if not f and not pl:
                    continue
                rows.append([name, "Все доступные проекты" if not pid else pid, round(pl, 2), round(f, 2),
                             round(f - pl, 2), round(approved_user.get(uid_, 0), 2)])
            add(key, rows, [e["id"] for e in entries])
        elif key == "control":
            cps = [x for x in C.list_visible(db, cur, u, "controlPoint") if keep(x)]
            devs = [x for x in C.list_visible(db, cur, u, "deviation") if keep(x)]
            rows = [[x["code"], x["name"], "Контрольная точка", x.get("date", ""), x.get("status", ""),
                     max(0, diffD(today(), x.get("date"))) if x.get("date") and x.get("status") != "Достигнута" else 0]
                    for x in cps]
            rows += [[x["code"], x["name"], "Отклонение", x.get("dueDate", ""), x.get("status", ""),
                      max(0, diffD(today(), x.get("dueDate"))) if x.get("dueDate") and x.get("status") not in ("Закрыто", "Отклонено") else 0]
                     for x in devs]
            add(key, rows, [x["id"] for x in cps] + [x["id"] for x in devs])
        elif key == "risks":
            risks = [x for x in visible_core(db, cur, u, "risk", pol) if keep(x)]
            rows = [[x["code"], x["title"], x.get("cat", ""), x.get("p", 0), x.get("i", 0),
                     x.get("level", ""), x.get("status", ""), uname.get(x.get("owner"), "")] for x in risks]
            add(key, rows, [x["id"] for x in risks],
                {"chart": {"kind": "bar", "labels": ["Низкий", "Средний", "Высокий", "Критический"],
                           "values": [len([x for x in risks if x.get("level") == lv])
                                      for lv in ("Низкий", "Средний", "Высокий", "Критический")], "unit": "рисков"}})
        elif key == "docs":
            docs = [x for x in visible_core(db, cur, u, "doc", pol) if keep(x)]
            rows = [[x.get("code", ""), x.get("title", ""), (x.get("classifier") or {}).get("stage", ""),
                     len(x.get("versions") or []), x.get("status", ""), x.get("date", "")] for x in docs]
            add(key, rows, [x["id"] for x in docs])
        elif key == "calcs":
            calcs = [x for x in visible_core(db, cur, u, "calc", pol) if keep(x)]
            rows = [[x["code"], x["title"], x.get("model", ""), x.get("ver", ""), x.get("status", ""),
                     uname.get(x.get("verifiedBy"), "") or "—"] for x in calcs]
            add(key, rows, [x["id"] for x in calcs])
        elif key == "calendar":
            evs = [x for x in visible_core(db, cur, u, "calEvent", pol) if in_period(x.get("date"), per)]
            rows = [[x.get("date", ""), x.get("title", ""), x.get("type", ""),
                     ", ".join(uname.get(p_, p_) for p_ in (x.get("participants") or []))] for x in evs]
            add(key, rows, [x["id"] for x in evs])
    kpi_rows = []
    for item in (params.get("kpi") or []):
        try:
            if item.get("formula"):
                f = deep_analytics.Formula(item["formula"], an_vars)
                value = None if f.zero_div else round(f.value, 2)
            else:
                value = an_vars.get(item.get("key"))
            kpi_rows.append([item["name"], value if value is not None else "не определено",
                             item.get("unit", "")])
        except g_rpc_error():
            kpi_rows.append([item["name"], "ошибка формулы", item.get("unit", "")])
    if kpi_rows:
        summ = next((x for x in sections if x["key"] == "summary"), None)
        if summ:
            summ["rows"] = summ["rows"] + [[r[0], r[1]] for r in kpi_rows]
            summ["count"] = len(summ["rows"])
            summ["kpiMetrics"] = kpi_rows
        else:
            add("summary", [[r[0], r[1]] for r in kpi_rows], [], {"kpiMetrics": kpi_rows})
    return {"period": per, "projectId": pid, "sections": sections, "lineage": lineage, "skipped": skipped,
            "generatedAt": now(), "generatedBy": u["id"],
            "checksum": _checksum([[s["key"], s["rows"]] for s in sections])}


def render_html(snapshot, title, code=""):
    """Автономный HTML-снимок: встроенные стили и SVG-диаграммы, без внешних ресурсов."""
    def esc(x):
        return (str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    def svg(chart):
        labels, values = chart.get("labels") or [], [float(v or 0) for v in chart.get("values") or []]
        if not values:
            return ""
        mx = max(values) or 1
        if chart.get("kind") == "pie":
            total = sum(values) or 1
            out, start = [], 0.0
            colors = ["#2563eb", "#16a34a", "#f59e0b", "#dc2626", "#7c3aed", "#0891b2", "#65a30d", "#db2777"]
            for i, v in enumerate(values):
                frac = v / total
                end = start + frac * 360
                large = 1 if frac > 0.5 else 0
                import math
                x1, y1 = 100 + 80 * math.sin(math.radians(start)), 100 - 80 * math.cos(math.radians(start))
                x2, y2 = 100 + 80 * math.sin(math.radians(end)), 100 - 80 * math.cos(math.radians(end))
                out.append('<path d="M100,100 L%.2f,%.2f A80,80 0 %d,1 %.2f,%.2f Z" fill="%s"/>'
                           % (x1, y1, large, x2, y2, colors[i % len(colors)]))
                start = end
            legend = "".join('<div style="font-size:12px"><span style="display:inline-block;width:10px;height:10px;background:%s"></span> %s — %s</div>'
                             % (colors[i % len(colors)], esc(labels[i] if i < len(labels) else i), values[i]) for i in range(len(values)))
            return '<div style="display:flex;gap:16px;align-items:center"><svg width="200" height="200" viewBox="0 0 200 200">%s</svg><div>%s</div></div>' % ("".join(out), legend)
        bars = []
        for i, v in enumerate(values):
            h = 120.0 * v / mx
            bars.append('<rect x="%d" y="%.1f" width="26" height="%.1f" fill="#2563eb"/>'
                        '<text x="%d" y="140" font-size="9" text-anchor="middle">%s</text>'
                        % (10 + i * 34, 130 - h, h, 23 + i * 34, esc(str(labels[i] if i < len(labels) else i))[:8]))
        return '<svg width="%d" height="150" viewBox="0 0 %d 150">%s</svg>' % (max(120, len(values) * 34 + 20), max(120, len(values) * 34 + 20), "".join(bars))

    parts = ['<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>%s</title></head>'
             '<body style="font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#111827">' % esc(title),
             '<h1 style="font-size:20px">%s</h1>' % esc(title),
             '<p style="color:#6b7280;font-size:13px">СУП-ИП · %s · период %s — %s · снимок от %s</p>'
             % (esc(code or "предпросмотр"), snapshot["period"]["from"], snapshot["period"]["to"], _fmt(snapshot["generatedAt"]))]
    for sec in snapshot["sections"]:
        parts.append('<h2 style="font-size:16px;margin-top:22px">%s</h2>' % esc(sec["name"]))
        if sec.get("kpi"):
            parts.append('<div style="display:flex;flex-wrap:wrap;gap:10px">' + "".join(
                '<div style="border:1px solid #e5e7eb;border-radius:8px;padding:8px 12px"><div style="font-size:11px;color:#6b7280">%s</div>'
                '<div style="font-size:18px;font-weight:600">%s</div></div>' % (esc(k["name"]), esc(k["value"])) for k in sec["kpi"]) + "</div>")
        if sec.get("chart"):
            parts.append(svg(sec["chart"]))
        parts.append('<table style="border-collapse:collapse;width:100%;font-size:12px;margin-top:8px"><tr>' +
                     "".join('<th style="border:1px solid #d1d5db;background:#f3f4f6;padding:4px;text-align:left">%s</th>' % esc(h) for h in sec["headers"]) + "</tr>")
        for row in sec["rows"]:
            parts.append("<tr>" + "".join('<td style="border:1px solid #e5e7eb;padding:4px">%s</td>' % esc(c) for c in row) + "</tr>")
        parts.append("</table>")
    parts.append('<p style="color:#6b7280;font-size:11px;margin-top:18px">Контрольная сумма данных: %s. '
                 'Отчёт сформирован автономно, внешние ресурсы не используются.</p>' % snapshot["checksum"])
    parts.append("</body></html>")
    return "".join(parts)


def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]

    def tpl_of(db, cur, u, id_):
        return C.readable(db, cur, u, "reportTemplate", id_)

    def params_from(p, tpl=None):
        prm = dict((tpl or {}).get("params") or {})
        prm.update({k: v for k, v in p.items() if k in ("period", "from", "to", "projectId", "sections", "title", "type")})
        if tpl:
            prm.setdefault("sections", tpl.get("sections"))
            prm.setdefault("type", tpl.get("kind") or "custom")
            prm["kpi"] = tpl.get("kpi") or []
            prm["layout"] = tpl.get("layout") or {}
        kind = prm.get("type") or "project"
        cat = {c[0]: c for c in CATALOG}
        if kind not in cat and kind != "custom":
            E("Вид отчёта: %s или custom" % ", ".join(cat))
        default_sections = cat[kind][3] if kind in cat else SECTION_KEYS
        keys = prm.get("sections") or default_sections
        if not isinstance(keys, list) or not keys:
            E("Состав разделов отчёта не задан")
        bad = [k for k in keys if k not in SECTION_KEYS]
        if bad:
            E("Неизвестные разделы отчёта: %s" % ", ".join(map(str, bad)))
        required = cat[kind][4] if kind in cat else []
        missing = [k for k in required if k not in keys]
        if missing:
            E("Обязательные разделы отчёта: %s" % ", ".join(missing), "REQUIRED_SECTIONS")
        prm["type"] = kind
        prm["sections"] = list(dict.fromkeys(keys))
        return prm

    @reg("rpt.catalog")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "reports", "view")
        perms = C.perms(db, cur, u)
        out = []
        for key, name, cat, sections, required in CATALOG:
            mods = {SECTION_MODULE[s] for s in sections}
            need = {"M01": "portfolio", "M02": "tasks", "M04": "gantt", "M05": "resources", "M06": "time",
                    "M07": "control", "M08": "risks", "M09": "docs", "M10": "calcs", "M12": "calendar"}
            available = all("view" in perms.get(need[m], []) for m in mods)
            out.append({"id": key, "name": name, "category": cat, "sections": sections, "required": required,
                        "available": available,
                        "sources": [{"section": s, "module": SECTION_MODULE[s]} for s in sections]})
        return {"reports": out, "categories": sorted({c[2] for c in CATALOG}),
                "sections": [{"key": k, "name": n, "module": m, "headers": hd} for k, n, m, hd in SECTIONS],
                "periods": PERIODS, "formats": list(C.FORMATS), "statuses": REPORT_ST,
                "templates": C.list_visible(db, cur, u, "reportTemplate")}, None

    @reg("rpt.wizard")
    def h(db, cur, u, p):
        """Мастер: проверка состава, источников и прав до формирования."""
        C.guard(db, cur, u, "reports", "view")
        tpl = tpl_of(db, cur, u, p["templateId"]) if p.get("templateId") else None
        prm = params_from(p, tpl)
        per = period_bounds(prm)
        perms = C.perms(db, cur, u)
        need = {"M01": "portfolio", "M02": "tasks", "M04": "gantt", "M05": "resources", "M06": "time",
                "M07": "control", "M08": "risks", "M09": "docs", "M10": "calcs", "M12": "calendar"}
        sources = []
        for k in prm["sections"]:
            mod = need[SECTION_MODULE[k]]
            sources.append({"section": k, "module": SECTION_MODULE[k], "operation": mod,
                            "allowed": "view" in perms.get(mod, [])})
        return {"steps": ["type", "period", "project", "sections", "sources", "preview"],
                "params": prm, "period": per, "sources": sources,
                "canGenerate": all(s["allowed"] for s in sources) and "create" in perms.get("reports", []),
                "canExport": "export" in perms.get("reports", [])}, None

    @reg("rpt.preview")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "reports", "view")
        tpl = tpl_of(db, cur, u, p["templateId"]) if p.get("templateId") else None
        prm = params_from(p, tpl)
        snap = collect(db, cur, u, prm, prm["sections"])
        title = C.s(p, "title", default=prm.get("title") or "Предпросмотр отчёта", maxlen=300)
        snap["html"] = render_html(snap, title)
        snap["rows"] = sum(s["count"] for s in snap["sections"])
        return snap, None

    @reg("rpt.generate")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "reports", "create")
        tpl = tpl_of(db, cur, u, p["templateId"]) if p.get("templateId") else None
        prm = params_from(p, tpl)
        snap = collect(db, cur, u, prm, prm["sections"])
        if not snap["sections"]:
            E("Нет доступных разделов: проверьте права на источники данных", "NO_DATA", 403)
        title = C.s(p, "title", default=prm.get("title") or (tpl or {}).get("name") or "Отчёт",
                    maxlen=300, required=True, label="Наименование отчёта")
        html = render_html(snap, title)
        n = g["next_seq"](db, cur, "report")
        r = dict(id=C.uid("rp"), code="ОТ-%03d" % n, type=prm["type"], title=title,
                 params={"period": snap["period"], "projectId": snap["projectId"], "sections": prm["sections"],
                         "templateId": (tpl or {}).get("id"), "templateVersion": (tpl or {}).get("version"),
                         "data": [{"key": s["key"], "count": s["count"]} for s in snap["sections"]]},
                 ts=now(), by=u["id"], status="Сформирован", html=html, revision=1,
                 lineage={"checksum": snap["checksum"], "generatedAt": snap["generatedAt"], "sections": snap["lineage"],
                          "skipped": snap["skipped"], "engine": "СУП-ИП %s" % g["VERSION"],
                          "rows": sum(s["count"] for s in snap["sections"])},
                 route={"steps": [], "history": []}, templateId=(tpl or {}).get("id") or "",
                 period=snap["period"])
        C.json_size(r["lineage"], 400_000, "Происхождение данных отчёта")
        db.save_ent(cur, "report", r)
        C.audit(db, cur, u, "reports", "Отчёт сформирован", "Отчёт", r["id"],
                {"code": r["code"], "type": r["type"], "rows": r["lineage"]["rows"], "checksum": snap["checksum"]},
                cat="INTEGRATION")
        return r, C.msg("Отчёт сформирован", "%s · разделов: %d · строк: %d"
                        % (r["code"], len(snap["sections"]), r["lineage"]["rows"]))

    @reg("rpt.batch")
    def h(db, cur, u, p):
        """Пакетное формирование: по проектам и/или периодам."""
        C.guard(db, cur, u, "reports", "create")
        projects = C.lst(p, "projectIds", maxlen=100, label="Проекты")
        periods = C.lst(p, "periods", default=["month"], maxlen=24, label="Периоды")
        if not projects:
            projects = [None]
        made, errors = [], []
        for pid in projects:
            for per in periods:
                payload = dict(p)
                payload.pop("projectIds", None)
                payload.pop("periods", None)
                payload.update(projectId=pid, period=per)
                try:
                    r, _ = core["rpt.generate"](db, cur, u, payload)
                    made.append(r["id"])
                except g["RpcError"] as ex:
                    errors.append({"projectId": pid, "period": per, "message": str(ex)})
        return {"created": made, "errors": errors, "count": len(made)}, \
            C.msg("Пакет сформирован", "Отчётов: %d · ошибок: %d" % (len(made), len(errors)))

    @reg("rpt.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "reports", "view")
        pol = g["access_policy"](db, cur, u)
        rows = [x for x in db.all_ent(cur, "report") if g["object_visible"](db, cur, u, "report", x, pol)]
        if p.get("type"):
            rows = [x for x in rows if x["type"] == p["type"]]
        if p.get("status"):
            rows = [x for x in rows if x["status"] == p["status"]]
        return [{k: v for k, v in x.items() if k != "html"} for x in rows], None

    @reg("rpt.card")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "report", C.s(p, "id", required=True, label="Отчёт"))
        C.guard(db, cur, u, "reports", "view", r)
        return {"report": r, "lineage": r.get("lineage") or {}, "route": r.get("route") or {},
                "locked": r["status"] == "Утверждён",
                "history": (r.get("route") or {}).get("history") or []}, None

    @reg("rpt.lineage")
    def h(db, cur, u, p):
        """Контроль происхождения: источники, объём и контрольная сумма снимка."""
        r = g["get_req"](db, cur, "report", C.s(p, "id", required=True, label="Отчёт"))
        C.guard(db, cur, u, "reports", "view", r)
        lin = r.get("lineage") or {}
        html_sum = hashlib.sha256((r.get("html") or "").encode()).hexdigest()
        stored = lin.get("htmlChecksum")
        return {"lineage": lin, "htmlChecksum": html_sum,
                "intact": stored is None or stored == html_sum,
                "sources": lin.get("sections") or [], "skipped": lin.get("skipped") or []}, None

    @reg("rpt.compare")
    def h(db, cur, u, p):
        """Сравнение периодов: что изменилось и стало ли лучше (только чтение).

        Параметры: вид периода (день/неделя/месяц/квартал/год), глубина сравнения
        (предыдущий период или год назад) и проект. Показатели считаются по видимым
        объектам, поэтому сравнение не раскрывает чужие данные и не пишется в БД.
        """
        C.guard(db, cur, u, "reports", "view")
        kind = p.get("period") or "month"
        if kind not in PERIODS:
            E("Период: %s" % ", ".join(PERIODS))
        if kind == "custom":
            per = period_bounds({"period": "custom", "from": p.get("from"), "to": p.get("to")})
        else:
            per = period_bounds({"period": kind})
        mode = C.s(p, "mode", default="prev", maxlen=20, label="База сравнения")
        if mode not in ("prev", "year"):
            E("База сравнения: prev (предыдущий период) или year (год назад)")
        back = (4 if kind == "quarter" else 12 if kind == "month" else 1) if mode == "year" else 1
        base = shift_bounds(per, kind, back)
        pol = C.G["access_policy"](db, cur, u)
        if p.get("projectId"):
            if not C.G["project_visible"](db, cur, u, p["projectId"]):
                E("Проект недоступен вашей роли", "FORBIDDEN", 403)

        def metrics_for(per_):
            if not p.get("projectId"):
                return period_kpi(db, cur, u, per_)
            # при выбранном проекте показатели считаются по его объектам
            saved = dict(per_)
            vals = period_kpi(db, cur, u, saved)
            # при выбранном проекте показатели считаются по его объектам
            tasks = [t for t in visible_core(db, cur, u, "task") if t.get("projectId") == p["projectId"]]
            entries = [e for e in visible_core(db, cur, u, "time") if e.get("projectId") == p["projectId"]]
            risks = [r for r in visible_core(db, cur, u, "risk") if r.get("projectId") == p["projectId"]]
            docs = [d for d in visible_core(db, cur, u, "doc") if d.get("projectId") == p["projectId"]]
            calcs = [c for c in visible_core(db, cur, u, "calc") if c.get("projectId") == p["projectId"]]
            done_st = C.G["DONE_ST"]
            inp = lambda v: bool(v) and per_["from"] <= str(v)[:10] <= per_["to"]
            t_in = [t for t in tasks if inp(t.get("end")) or inp(t.get("start"))]
            e_in = [e for e in entries if inp(e.get("date"))]
            vals.update({
                "tasks.total": len(t_in),
                "tasks.done": sum(1 for t in t_in if t.get("status") in done_st),
                "tasks.overdue": sum(1 for t in t_in if t.get("status") not in done_st
                                      and (t.get("end") or "") < today() and (t.get("end") or "") >= per_["from"]),
                "labor.plan": round(sum(float(t.get("planHours") or 0) for t in t_in if inp(t.get("end"))), 2),
                "labor.fact": round(sum(float(e.get("hours") or 0) for e in e_in), 2),
                "labor.approved": round(sum(float(e.get("hours") or 0) for e in e_in
                                            if e.get("status") == "Утверждена"), 2),
                "risks.opened": sum(1 for r in risks if inp(_obj_date(r))),
                "docs.approved": sum(1 for d in docs if d.get("status") == "Утверждён" and inp(_obj_date(d))),
                "calcs.done": sum(1 for c in calcs if inp(_obj_date(c))),
            })
            return vals

        cur_v = metrics_for(per)
        base_v = metrics_for(base)
        kpi = []
        for key, name, unit, better in KPI_ORDER:
            a, b = cur_v.get(key), base_v.get(key)
            delta = round((a or 0) - (b or 0), 2)
            pct = round(100.0 * delta / b, 1) if b else None
            if better == "neutral" or not delta:
                tone = "info"
            elif (delta > 0) == (better == "up"):
                tone = "ok"
            else:
                tone = "warn" if abs(delta) <= max(1.0, (b or 0) * 0.1) else "err"
            kpi.append({"key": key, "name": name, "unit": unit, "better": better,
                        "current": a, "base": b, "delta": delta, "deltaPct": pct, "tone": tone})
        series = period_series(db, cur, u, per)
        base_series = period_series(db, cur, u, base)
        series["basePlan"] = base_series["plan"]
        series["baseFact"] = base_series["fact"]
        sections = [{"key": k, "name": nm, "module": m,
                     "current": _section_count(db, cur, u, k, per, p.get("projectId")),
                     "base": _section_count(db, cur, u, k, base, p.get("projectId"))}
                    for k, nm, m, _h in SECTIONS]
        for s_ in sections:
            s_["delta"] = s_["current"] - s_["base"]
        improved = [k for k in kpi if k["tone"] == "ok"]
        worsened = [k for k in kpi if k["tone"] in ("warn", "err")]
        return dict(ts=now(), actualAt=now(), period={"from": per["from"], "to": per["to"]},
                    filters={"period": kind, "mode": mode, "projectId": p.get("projectId")},
                    sources=[{"module": "M02", "objects": cur_v["tasks.total"], "ts": now()},
                             {"module": "M06", "objects": len(period_series(db, cur, u, per)["labels"]), "ts": now()},
                             {"module": "M08", "objects": cur_v["risks.opened"], "ts": now()}],
                    periods={"current": dict(per, label="Текущий"), "base": dict(base, label="База"),
                             "mode": mode, "kind": kind},
                    kpi=kpi, series=series, sections=sections,
                    summary={"improved": len(improved), "worsened": len(worsened),
                             "neutral": len(kpi) - len(improved) - len(worsened),
                             "verdict": ("Динамика положительная" if len(improved) > len(worsened) else
                                         "Динамика отрицательная" if len(worsened) > len(improved) else
                                         "Существенных изменений нет")},
                    projectId=p.get("projectId")), None

    @reg("rpt.quality")
    def h(db, cur, u, p):
        """Контроль качества: пустые разделы, недоступные источники, пропуски данных (AC-M13-27)."""
        r = g["get_req"](db, cur, "report", C.s(p, "id", required=True, label="Отчёт"))
        C.guard(db, cur, u, "reports", "view", r)
        lin = r.get("lineage") or {}
        issues = []
        for sec in (r.get("params") or {}).get("data") or []:
            if not sec.get("count"):
                issues.append({"kind": "empty", "section": sec["key"],
                               "message": "Раздел «%s» не содержит строк" % sec["key"]})
        for sk in lin.get("skipped") or []:
            issues.append({"kind": "source", "section": sk["section"], "message": sk["reason"]})
        prm = dict((r.get("params") or {}))
        prm.update(period=(r.get("period") or {}).get("kind", "custom"),
                   **{"from": (r.get("period") or {}).get("from"), "to": (r.get("period") or {}).get("to")})
        try:
            quality = core["an.quality"](db, cur, u, prm)[0]
            for it in quality["issues"][:100]:
                issues.append({"kind": "data", "section": it["object"], "message": it["message"],
                               "severity": it["severity"]})
        except g["RpcError"]:
            pass
        return {"reportId": r["id"], "issues": issues, "total": len(issues),
                "rows": lin.get("rows", 0), "ok": not issues}, None

    @reg("rpt.history")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "report", C.s(p, "id", required=True, label="Отчёт"))
        C.guard(db, cur, u, "reports", "view", r)
        return (r.get("route") or {}).get("history") or [], None

    @reg("rpt.send")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "report", C.s(p, "id", required=True, label="Отчёт"))
        C.guard(db, cur, u, "reports", "edit", r)
        if r["status"] == "Утверждён":
            E("Утверждённый отчёт неизменяем: сформируйте новый экземпляр", "LOCKED", 409)
        route = dict(r.get("route") or {})
        route["sentAt"] = now()
        route["sentBy"] = u["id"]
        route["reviewer"] = p.get("reviewer") or None
        route["history"] = (route.get("history") or []) + [{"ts": now(), "by": u["id"], "action": "send",
                                                           "comment": C.s(p, "comment", maxlen=2000)}]
        r["route"] = route
        r["status"] = "На проверке"
        db.save_ent(cur, "report", r)
        targets = [route["reviewer"]] if route.get("reviewer") else C.approvers(db, cur, "reports")
        C.notify_many(db, cur, [x for x in targets if x and x != u["id"]], "report.review",
                      "Отчёт на проверку", "%s · %s" % (r["code"], r["title"]), "Отчёт", r["id"],
                      dedupe_suffix=r["id"])
        C.audit(db, cur, u, "reports", "Отчёт направлен на проверку", "Отчёт", r["id"], {"code": r["code"]})
        return r, C.msg("Отчёт направлен на проверку", r["code"])

    @reg("rpt.review")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "report", C.s(p, "id", required=True, label="Отчёт"))
        C.guard(db, cur, u, "reports", "approve", r)
        if r["status"] != "На проверке":
            E("Отчёт не на проверке (статус «%s»)" % r["status"], "BAD_STATE", 409)
        decision = p.get("decision")
        if decision not in ("approve", "return"):
            E("Решение: approve/return")
        comment = C.s(p, "comment", maxlen=2000)
        if decision == "return" and not comment.strip():
            E("Возврат требует комментария", "NEED_COMMENT")
        route = dict(r.get("route") or {})
        route["history"] = (route.get("history") or []) + [{"ts": now(), "by": u["id"], "action": decision, "comment": comment}]
        if decision == "approve":
            route["approvedAt"] = now()
            route["approvedBy"] = u["id"]
            r["status"] = "Утверждён"
            lin = dict(r.get("lineage") or {})
            lin["htmlChecksum"] = hashlib.sha256((r.get("html") or "").encode()).hexdigest()
            r["lineage"] = lin
        else:
            r["status"] = "Возвращён"
        r["route"] = route
        db.save_ent(cur, "report", r)
        if r.get("by"):
            C.notify(db, cur, r["by"], "report.review.result",
                     "Отчёт утверждён" if decision == "approve" else "Отчёт возвращён на доработку",
                     "%s · %s" % (r["code"], comment[:200]), "Отчёт", r["id"],
                     dedupe="report.review:%s:%s" % (r["id"], now()))
        C.audit(db, cur, u, "reports", "Решение по отчёту", "Отчёт", r["id"],
                {"code": r["code"], "decision": decision}, cat="AUDIT")
        return r, C.msg("Отчёт утверждён" if decision == "approve" else "Отчёт возвращён", r["code"])

    @reg("rpt.export")
    def h(db, cur, u, p):
        """Выгрузка из сохранённого снимка (без пересчёта данных)."""
        r = g["get_req"](db, cur, "report", C.s(p, "id", required=True, label="Отчёт"))
        C.guard(db, cur, u, "reports", "export", r)
        fmt = (p.get("format") or "xlsx").lower()
        if fmt not in C.FORMATS:
            E("Формат выгрузки: %s" % ", ".join(C.FORMATS))
        docgen = g["docgen"]
        if fmt == "html":
            data = (r.get("html") or "").encode("utf-8")
        else:
            d = docgen.Document(r["title"], subtitle="Отчёт %s · снимок от %s" % (r["code"], _fmt(r["ts"])),
                                meta=[("Вид отчёта", r["type"]), ("Статус", r["status"]),
                                      ("Контрольная сумма", (r.get("lineage") or {}).get("checksum", "—"))])
            d.blocks.extend(docgen.blocks_from_html(r["html"]))
            d.note("Данные соответствуют моменту формирования снимка (M13, контроль происхождения).")
            data = docgen.render(d, fmt)
        C.audit(db, cur, u, "reports", "Выгрузка отчёта", "Отчёт", r["id"],
                {"code": r["code"], "format": fmt}, cat="INTEGRATION")
        return {"name": "%s.%s" % (r["code"], fmt), "format": fmt,
                "base64": g["base64"].b64encode(data).decode(), "bytes": len(data)}, None

    @reg("rpt.toDoc")
    def h(db, cur, u, p):
        """Интеграция с M09: регистрация утверждённого отчёта как документа."""
        r = g["get_req"](db, cur, "report", C.s(p, "id", required=True, label="Отчёт"))
        C.guard(db, cur, u, "reports", "view", r)
        C.guard(db, cur, u, "docs", "create")
        if r["status"] != "Утверждён":
            E("В документооборот передаётся утверждённый отчёт", "NOT_APPROVED")
        pid = p.get("projectId") or (r.get("params") or {}).get("projectId")
        if not pid:
            E("Для регистрации отчёта в M09 укажите проект", "NEED_PROJECT")
        payload = {"title": r["title"], "type": "Отчёт", "projectId": pid,
                   "fileName": "%s.html" % r["code"], "fileSize": len(r.get("html") or ""),
                   "note": "Отчёт %s, снимок от %s" % (r["code"], _fmt(r["ts"]))}
        d, message = core["doc.create"](db, cur, u, payload)
        d = db.get_ent(cur, "doc", d["id"])
        d["classifier"] = {"cipher": C.s(p, "cipher", default=r["code"], maxlen=100),
                           "category": "Отчётная", "stage": "Разработка"}
        attrs = dict(d.get("attrs") or {})
        attrs["reportId"] = r["id"]
        attrs["reportChecksum"] = (r.get("lineage") or {}).get("checksum")
        d["attrs"] = attrs
        db.save_ent(cur, "doc", d)
        d = db.get_ent(cur, "doc", d["id"])
        C.audit(db, cur, u, "reports", "Отчёт зарегистрирован в M09", "Документ", d["id"],
                {"report": r["code"], "doc": d["code"]}, cat="INTEGRATION")
        return d, C.msg("Отчёт зарегистрирован как документ", d["code"])

    # ---------------------------------------------------------- конструктор шаблонов
    @reg("rtpl.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "reports", "view")
        rows = C.list_visible(db, cur, u, "reportTemplate")
        if p.get("category"):
            rows = [x for x in rows if x.get("category") == p["category"]]
        if p.get("q"):
            q = C.s(p, "q", maxlen=200).strip().lower()
            rows = [x for x in rows if q in (x.get("name", "") + " " + x.get("code", "")).lower()]
        if p.get("status"):
            rows = [x for x in rows if x.get("status") == p["status"]]
        return rows, None

    @reg("rtpl.get")
    def h(db, cur, u, p):
        return tpl_of(db, cur, u, C.s(p, "id", required=True, label="Шаблон")), None

    @reg("rtpl.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "reports", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "reportTemplate", p)
            t = C.writable(db, cur, u, "reportTemplate", C.get(db, cur, "reportTemplate", p["id"]))
            if t.get("status") == "Опубликован" and p.get("sections") and p["sections"] != t.get("sections") \
                    and not p.get("newVersion"):
                E("Изменение опубликованного шаблона создаёт новую версию (newVersion=true)", "NEED_VERSION", 409)
        else:
            t = C.new_obj(db, cur, u, "reportTemplate", p)
            t["versions"] = []
            t["version"] = 1
        # Снимок прежней версии формируется ДО применения изменений (AC-M13-25)
        prev_sections = list(t.get("sections") or [])
        prev_params = clone(t.get("params") or {})
        prev_kpi = clone(t.get("kpi") or [])
        t["name"] = C.s(p, "name", default=t.get("name"), maxlen=200, required=True, label="Наименование шаблона")
        t["category"] = C.s(p, "category", default=t.get("category", "Пользовательский"), maxlen=100)
        t["kind"] = C.s(p, "kind", default=t.get("kind", "custom"), maxlen=50)
        if t["kind"] != "custom" and t["kind"] not in {c[0] for c in CATALOG}:
            E("Вид отчёта: %s или custom" % ", ".join(c[0] for c in CATALOG))
        sections = C.lst(p, "sections", default=t.get("sections") or ["summary"], maxlen=20, label="Разделы")
        bad = [x for x in sections if x not in SECTION_KEYS]
        if bad:
            E("Неизвестные разделы: %s" % ", ".join(map(str, bad)))
        t["sections"] = sections
        t["params"] = {k: v for k, v in (p.get("params") or t.get("params") or {}).items()
                       if k in ("period", "from", "to", "projectId")}
        t["filters"] = {k: str(v)[:200] for k, v in (p.get("filters") or t.get("filters") or {}).items()
                        if k in ("status", "priority", "assignee", "category", "department")}
        kpi = []
        for item in C.lst(p, "kpi", default=t.get("kpi", []), maxlen=20, label="Показатели отчёта"):
            if not isinstance(item, dict):
                E("Показатель отчёта: объект с name и formula/key")
            name = str(item.get("name") or "")[:200]
            key = str(item.get("key") or "")[:80]
            formula = str(item.get("formula") or "")[:300]
            if not name:
                E("Показатель отчёта: не заполнено наименование")
            if key and key not in ANALYTICS_VARS:
                E("Неизвестный показатель M11: %s" % key, "BAD_METRIC")
            if formula:
                deep_analytics.Formula(formula, {k: 0.0 for k in ANALYTICS_VARS})
            if not key and not formula:
                E("Показатель отчёта: укажите показатель M11 или формулу")
            kpi.append({"name": name, "key": key, "formula": formula, "unit": str(item.get("unit") or "")[:30]})
        t["kpi"] = kpi
        t["layout"] = {"charts": bool((p.get("layout") or t.get("layout") or {}).get("charts", True)),
                       "kpi": bool((p.get("layout") or t.get("layout") or {}).get("kpi", True)),
                       "orientation": (p.get("layout") or t.get("layout") or {}).get("orientation", "portrait")}
        t["status"] = p.get("status") if p.get("status") in TPL_ST else (t.get("status") or "Черновик")
        if t["status"] == "Опубликован":
            missing = [k for k in ({c[0]: c[4] for c in CATALOG}.get(t["kind"]) or []) if k not in sections]
            if missing:
                E("Публикация требует обязательных разделов: %s" % ", ".join(missing), "REQUIRED_SECTIONS")
        if p.get("newVersion"):
            t["versions"] = (t.get("versions") or []) + [{"version": t.get("version", 1), "ts": now(), "by": u["id"],
                                                          "sections": prev_sections, "params": prev_params,
                                                          "kpi": prev_kpi}]
            t["version"] = int(t.get("version", 1)) + 1
        C.history(t, u, "Шаблон сохранён", {"version": t.get("version"), "sections": len(sections)})
        C.save(db, cur, "reportTemplate", t)
        C.audit(db, cur, u, "reports", "Шаблон отчёта сохранён", "Шаблон", t["id"],
                {"code": t["code"], "version": t.get("version")})
        return t, C.msg("Шаблон сохранён", "%s · версия %s" % (t["code"], t.get("version")))

    @reg("rtpl.versions")
    def h(db, cur, u, p):
        t = tpl_of(db, cur, u, C.s(p, "id", required=True, label="Шаблон"))
        return {"current": t.get("version", 1), "versions": t.get("versions") or []}, None

    @reg("rtpl.restore")
    def h(db, cur, u, p):
        C.check_rev(db, cur, "reportTemplate", p)
        t = C.writable(db, cur, u, "reportTemplate", C.get(db, cur, "reportTemplate", p["id"]))
        ver = C.i(p, "version", lo=1, hi=1000, label="Версия")
        item = next((x for x in t.get("versions") or [] if x["version"] == ver), None)
        if not item:
            E("Версия шаблона не найдена", "NOT_FOUND", 404)
        t["versions"] = (t.get("versions") or []) + [{"version": t.get("version", 1), "ts": now(), "by": u["id"],
                                                      "sections": list(t.get("sections") or []),
                                                      "params": clone(t.get("params") or {}),
                                                      "kpi": clone(t.get("kpi") or [])}]
        t["sections"] = list(item["sections"])
        t["params"] = clone(item.get("params") or {})
        t["kpi"] = clone(item.get("kpi") or [])
        t["version"] = int(t.get("version", 1)) + 1
        t["status"] = "Черновик"
        C.history(t, u, "Восстановлена версия %d" % ver)
        C.save(db, cur, "reportTemplate", t)
        C.audit(db, cur, u, "reports", "Восстановлена версия шаблона", "Шаблон", t["id"], {"version": ver})
        return t, C.msg("Версия восстановлена", "Новая версия %d" % t["version"])

    @reg("rtpl.delete")
    def h(db, cur, u, p):
        t = C.writable(db, cur, u, "reportTemplate", C.get(db, cur, "reportTemplate", p["id"]), op="delete")
        used = [x for x in db.all_ent(cur, "report") if x.get("templateId") == t["id"]]
        if used:
            t["status"] = "Архивный"
            C.save(db, cur, "reportTemplate", t)
            C.audit(db, cur, u, "reports", "Шаблон архивирован", "Шаблон", t["id"], {"reports": len(used)})
            return t, C.msg("Шаблон архивирован", "Сформированные отчёты сохраняют ссылку: %d" % len(used))
        C.drop(db, cur, "reportTemplate", t["id"])
        C.audit(db, cur, u, "reports", "Шаблон удалён", "Шаблон", t["id"], {"code": t["code"]}, cat="AUDIT")
        return True, C.msg("Шаблон удалён")

    # ---------------------------------------------------------- периодические задания
    @reg("rsched.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "reports", "view")
        return C.list_visible(db, cur, u, "reportSchedule"), None

    @reg("rsched.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "reports", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "reportSchedule", p)
            s = C.writable(db, cur, u, "reportSchedule", C.get(db, cur, "reportSchedule", p["id"]))
        else:
            s = C.new_obj(db, cur, u, "reportSchedule", p)
            s["runs"] = []
        s["name"] = C.s(p, "name", default=s.get("name"), maxlen=200, required=True, label="Наименование задания")
        s["templateId"] = p.get("templateId") or s.get("templateId")
        if s["templateId"]:
            tpl_of(db, cur, u, s["templateId"])
        s["kind"] = C.s(p, "kind", default=s.get("kind", "project"), maxlen=50)
        s["periodicity"] = p.get("periodicity") if p.get("periodicity") in SCHED_PERIODS else (s.get("periodicity") or "monthly")
        s["reportPeriod"] = p.get("reportPeriod") if p.get("reportPeriod") in PERIODS else (s.get("reportPeriod") or "month")
        s["recipients"] = [x for x in C.lst(p, "recipients", default=s.get("recipients", []), maxlen=50, label="Получатели")]
        for uid_ in s["recipients"]:
            C.user_row(db, cur, uid_)
        s["status"] = p.get("status") if p.get("status") in ("Активно", "Приостановлено") else (s.get("status") or "Активно")
        s["nextRun"] = p.get("nextRun") or s.get("nextRun") or C.D(1)
        C.date(s["nextRun"], "Дата следующего запуска")
        C.history(s, u, "Задание сохранено", {"periodicity": s["periodicity"]})
        C.save(db, cur, "reportSchedule", s)
        C.audit(db, cur, u, "reports", "Периодическое задание сохранено", "Задание", s["id"],
                {"code": s["code"], "periodicity": s["periodicity"]})
        return s, C.msg("Задание сохранено", "%s · %s" % (s["code"], s["periodicity"]))

    @reg("rsched.run")
    def h(db, cur, u, p):
        s = C.writable(db, cur, u, "reportSchedule", C.get(db, cur, "reportSchedule", C.s(p, "id", required=True, label="Задание")))
        payload = {"templateId": s.get("templateId"), "type": s.get("kind"), "period": s.get("reportPeriod"),
                   "projectId": s.get("projectId"), "title": "%s · %s" % (s["name"], today())}
        payload = {k: v for k, v in payload.items() if v}
        runs = list(s.get("runs") or [])
        try:
            r, _ = core["rpt.generate"](db, cur, u, payload)
            runs.append({"ts": now(), "ok": True, "reportId": r["id"], "code": r["code"]})
            s["lastError"] = ""
            C.notify_many(db, cur, s.get("recipients") or [], "report.ready", "Готов периодический отчёт",
                          "%s · %s" % (s["name"], r["code"]), "Отчёт", r["id"], dedupe_suffix=r["id"])
            result = {"ok": True, "reportId": r["id"]}
        except g["RpcError"] as ex:
            runs.append({"ts": now(), "ok": False, "error": str(ex)})
            s["lastError"] = str(ex)
            result = {"ok": False, "error": str(ex)}
        s["runs"] = runs[-50:]
        step = {"daily": 1, "weekly": 7, "monthly": 30, "quarterly": 91}[s["periodicity"]]
        s["nextRun"] = C.D(step)
        s["lastRun"] = now()
        C.save(db, cur, "reportSchedule", s)
        C.audit(db, cur, u, "reports", "Запуск периодического задания", "Задание", s["id"],
                {"code": s["code"], "ok": result["ok"]}, cat="INTEGRATION",
                level="info" if result["ok"] else "warning")
        return dict(s, **{"result": result}), C.msg("Отчёт сформирован" if result["ok"] else "Ошибка формирования",
                                                   s["code"], "ok" if result["ok"] else "warn")

    @reg("rsched.tick")
    def h(db, cur, u, p):
        """Плановый запуск наступивших заданий (вызывается фоновым обработчиком)."""
        C.guard(db, cur, u, "reports", "approve")
        due = [x for x in C.list_visible(db, cur, u, "reportSchedule")
               if x.get("status") == "Активно" and (x.get("nextRun") or "") <= today()]
        done, failed = [], []
        for s in due[:50]:
            res, _ = core["rsched.run"](db, cur, u, {"id": s["id"], "expectedRevision": s["revision"]})
            (done if res["result"]["ok"] else failed).append(s["id"])
        return {"due": len(due), "created": done, "failed": failed}, \
            C.msg("Плановые отчёты", "Сформировано: %d · ошибок: %d" % (len(done), len(failed)))

    @reg("rsched.delete")
    def h(db, cur, u, p):
        s = C.writable(db, cur, u, "reportSchedule", C.get(db, cur, "reportSchedule", p["id"]), op="delete")
        C.drop(db, cur, "reportSchedule", s["id"])
        C.audit(db, cur, u, "reports", "Периодическое задание удалено", "Задание", s["id"], {"code": s["code"]}, cat="AUDIT")
        return True, C.msg("Задание удалено")

    # ---------------------------------------------------------- M00: персонализация
    ROLE_DEFAULT = {
        "admin": {"widgets": ["services", "errors", "security", "counter"], "refresh": 300, "title": "Состояние системы"},
        "head": {"widgets": ["counter", "bar", "deviations", "riskMatrix", "resourceLoad"], "refresh": 300,
                 "title": "Панель руководителя"},
        "pm": {"widgets": ["counter", "milestones", "execution", "overdue", "resourceLoad"], "refresh": 60,
               "title": "Панель руководителя проекта"},
        "exec": {"widgets": ["table", "overdue", "milestones"], "refresh": 60, "title": "Мои задачи"},
        "observer": {"widgets": ["counter", "bar", "milestones"], "refresh": 900, "title": "Обзор проектов"},
    }
    # Виджеты, которые вообще можно поставить на главную панель (M00 ↔ библиотека M17).
    WIDGET_POOL = ("counter", "bar", "line", "pie", "table", "overdue", "milestones", "riskMatrix",
                   "resourceLoad", "execution", "deviations", "services", "errors", "security",
                   "timeDistribution", "recentDocs")

    def panel_allowed(db, cur, u):
        """Допустимый состав панели: профиль роли + виджеты из модулей с правом просмотра.

        Так персонализация M00 не может вывести на панель виджет модуля, закрытого роли:
        набор типов и источников берётся из библиотеки M17 (dashboards.SOURCES), а не
        дублируется здесь.
        """
        role = ROLE_DEFAULT.get(u["role"], ROLE_DEFAULT["observer"])
        allowed = list(role["widgets"])
        default_source = C.G.get("dash_default_source") or {}
        widget_cats = C.G.get("dash_widget_cats") or {}
        sources = C.G.get("dash_sources") or {}
        pm = C.perms(db, cur, u)
        for typ in C.G.get("dash_widget_types") or []:
            if typ not in WIDGET_POOL or typ in allowed:
                continue
            src = default_source.get(typ) or default_source.get(widget_cats.get(typ) or "")
            spec = sources.get(src or "")
            if spec and "view" in pm.get(spec[2], []):
                allowed.append(typ)
        return role, allowed

    @reg("dash.personal")
    def h(db, cur, u, p):
        """Главный дашборд пользователя: роль → состав, персональные настройки поверх роли."""
        C.guard(db, cur, u, "dash", "view") if "dash" in C.perms(db, cur, u) else None
        pref = C.prefs(db, cur, u["id"], "M00") or {}
        role, allowed = panel_allowed(db, cur, u)
        # Сохранённый состав, отфильтрованный по правам роли: пустой или недопустимый список
        # не считается персонализацией (иначе панель показывала профиль роли с personalized=True).
        own = [w for w in (pref.get("widgets") or []) if w in allowed]
        widgets = own or role["widgets"]
        interval = pref.get("refresh", role["refresh"])
        if interval not in (0, 30, 60, 300, 900, 1800, 3600):
            interval = role["refresh"]
        return {"role": u["role"], "title": pref.get("title") or role["title"], "widgets": widgets,
                "roleWidgets": role["widgets"], "availableWidgets": allowed,
                "refresh": interval, "filters": pref.get("filters") or {},
                "availableFilters": ["period", "project", "stage", "department", "manager", "assignee",
                                     "status", "priority", "category", "resourceType", "direction"],
                "intervals": [0, 30, 60, 300, 900, 1800, 3600],
                "personalized": bool(own)}, None

    @reg("dash.personal.set")
    def h(db, cur, u, p):
        pref = dict(C.prefs(db, cur, u["id"], "M00") or {})
        if "widgets" in p:
            ws = C.lst(p, "widgets", maxlen=24, label="Виджеты")
            if not ws:
                E("Панель не может быть пустой: оставьте хотя бы один виджет", code="PANEL_EMPTY")
            dup = sorted({str(x) for x in ws if ws.count(x) > 1})
            if dup:
                E("Виджеты не должны повторяться: %s" % ", ".join(dup), code="PANEL_DUPLICATE")
            bad = [x for x in ws if x not in WIDGET_POOL]
            if bad:
                E("Неизвестные виджеты: %s" % ", ".join(map(str, bad)))
            role, allowed = panel_allowed(db, cur, u)
            foreign = [x for x in ws if x not in allowed]
            if foreign:
                E("Виджеты вне прав роли «%s»: %s" % (u["role"], ", ".join(map(str, foreign))),
                  code="PANEL_FORBIDDEN")
            pref["widgets"] = ws
        if "refresh" in p:
            iv = C.i(p, "refresh", lo=0, hi=3600, label="Интервал обновления")
            if iv not in (0, 30, 60, 300, 900, 1800, 3600):
                E("Интервал автообновления: 0/30/60/300/900/1800/3600 с")
            pref["refresh"] = iv
        if "filters" in p:
            f = p["filters"]
            if not isinstance(f, dict):
                E("Фильтры должны быть объектом")
            allowed = {"period", "project", "stage", "department", "manager", "assignee", "status",
                       "priority", "category", "resourceType", "direction"}
            bad = [k for k in f if k not in allowed]
            if bad:
                E("Неизвестные фильтры: %s" % ", ".join(bad))
            pref["filters"] = {k: str(v)[:200] for k, v in f.items()}
        if "title" in p:
            pref["title"] = C.s(p, "title", maxlen=200)
        C.prefs_set(db, cur, u["id"], "M00", pref)
        C.audit(db, cur, u, "dash", "Персональные настройки главного дашборда", "Настройки", u["id"],
                {"widgets": len(pref.get("widgets") or []), "refresh": pref.get("refresh")})
        return pref, C.msg("Настройки главного дашборда сохранены")


@C.collections
def reports_collections(db, cur, u):
    if "view" not in C.perms(db, cur, u).get("reports", []):
        return {"reportTemplates": [], "reportSchedules": []}
    return {"reportTemplates": C.list_visible(db, cur, u, "reportTemplate"),
            "reportSchedules": C.list_visible(db, cur, u, "reportSchedule")}
