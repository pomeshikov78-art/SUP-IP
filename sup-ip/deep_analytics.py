# -*- coding: utf-8 -*-
"""Углубление M11 «Аналитика и отчётность руководителя» (ТТ-2 §2.25, §28, §34).

Аналитические профили, показатели портфеля/проекта/задач/сроков/трудозатрат/загрузки/
рисков/документов/расчётов/поручений, распределение НИОКР по этапам, разделение
плана, факта и прогноза, контроль качества данных, конструктор пользовательских
показателей с проверкой формулы и обработкой деления на ноль.

Данные поступают только через серверную проекцию прав (access_policy/object_visible);
формулы пользователя разбираются собственным разбором арифметических выражений
над справочником показателей — произвольный код не выполняется.
"""
import datetime
import json
import math

import deepcore as C
import deep_ctrl
from deepcore import E, now, today, parseD, dISO, diffD

C.register("analyticMetric", "analytic_metrics", "analytics", "ПМ", "ametric", "global",
           "Пользовательский показатель")

PROFILES = [
    {"id": "head", "name": "Руководитель предприятия", "roles": ["admin", "head"],
     "blocks": ["portfolio", "schedule", "risks", "load", "results", "nioKR"]},
    {"id": "pm", "name": "Руководитель проекта", "roles": ["pm"],
     "blocks": ["project", "tasks", "schedule", "labor", "docs", "calcs"]},
    {"id": "exec", "name": "Исполнитель", "roles": ["exec"],
     "blocks": ["tasks", "labor", "directives"]},
    {"id": "analyst", "name": "Аналитик", "roles": ["admin", "head", "pm", "observer"],
     "blocks": ["portfolio", "tasks", "labor", "load", "risks", "docs", "calcs", "quality"]},
]
BLOCKS = ["portfolio", "project", "tasks", "schedule", "labor", "load", "risks", "docs", "calcs",
          "directives", "nioKR", "results", "forecast", "quality"]
NIOKR_STAGES = ["Аванпроект", "Эскизное проектирование", "Техническое проектирование",
                "Разработка КД", "Испытания и доводка"]
CONFIDENCE = ["низкая", "средняя", "высокая"]

READS = ["an.profiles", "an.overview", "an.portfolio", "an.project", "an.tasks", "an.schedule",
         "an.labor", "an.load", "an.risks", "an.docs", "an.calcs", "an.directives", "an.nioKR",
         "an.results", "an.forecast", "an.quality", "an.dynamic", "an.metric.catalog",
         "an.metric.list", "an.metric.evaluate"]


# ---------------------------------------------------------------- разбор формул
class Formula:
    """Арифметическое выражение над показателями: + - * / ( ), числа и имена переменных."""

    def __init__(self, text, variables):
        self.text = str(text or "").strip()
        self.vars = variables
        if not self.text:
            E("Формула показателя не задана", "BAD_FORMULA")
        if len(self.text) > 300:
            E("Формула: не длиннее 300 символов", "BAD_FORMULA")
        self.tokens = self._tokens()
        self.pos = 0
        self.used = []
        value = self._expr()
        if self.pos != len(self.tokens):
            E("Формула содержит лишний фрагмент: %s" % self.tokens[self.pos], "BAD_FORMULA")
        self.value = value

    def _tokens(self):
        out, i, s = [], 0, self.text
        while i < len(s):
            ch = s[i]
            if ch.isspace():
                i += 1
                continue
            if ch in "+-*/()":
                out.append(ch)
                i += 1
                continue
            if ch.isdigit() or ch == ".":
                j = i
                while j < len(s) and (s[j].isdigit() or s[j] == "."):
                    j += 1
                try:
                    out.append(float(s[i:j]))
                except ValueError:
                    E("Некорректное число в формуле: %s" % s[i:j], "BAD_FORMULA")
                i = j
                continue
            if ch.isalpha() or ch == "_":
                j = i
                while j < len(s) and (s[j].isalnum() or s[j] in "._"):
                    j += 1
                name = s[i:j]
                if name not in self.vars:
                    E("Неизвестный показатель в формуле: %s" % name, "BAD_FORMULA")
                out.append(name)
                i = j
                continue
            E("Недопустимый символ в формуле: %s" % ch, "BAD_FORMULA")
        return out

    def _peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _expr(self):
        val = self._term()
        while self._peek() in ("+", "-"):
            op = self.tokens[self.pos]
            self.pos += 1
            rhs = self._term()
            val = val + rhs if op == "+" else val - rhs
        return val

    def _term(self):
        val = self._factor()
        while self._peek() in ("*", "/"):
            op = self.tokens[self.pos]
            self.pos += 1
            rhs = self._factor()
            if op == "*":
                val = val * rhs
            else:
                if rhs == 0:
                    self.zero_div = True
                    val = 0.0
                else:
                    val = val / rhs
        return val

    def _factor(self):
        tok = self._peek()
        if tok is None:
            E("Формула оборвана: ожидается значение", "BAD_FORMULA")
        if tok == "(":
            self.pos += 1
            val = self._expr()
            if self._peek() != ")":
                E("Формула: не закрыта скобка", "BAD_FORMULA")
            self.pos += 1
            return val
        if tok == "-":
            self.pos += 1
            return -self._factor()
        if tok == "+":
            self.pos += 1
            return self._factor()
        self.pos += 1
        if isinstance(tok, float):
            return tok
        self.used.append(tok)
        return float(self.vars.get(tok) or 0)

    zero_div = False


def capacity_of(r):
    """Норма ресурса: число (ч/день) либо структура с hoursPerDay."""
    cap = r.get("capacity")
    if isinstance(cap, dict):
        return float(cap.get("hoursPerDay") or 8)
    return float(cap or 8)


def risk_level(db, cur, r):
    """Уровень риска по шкалам M08 (ядро хранит P и I, уровень рассчитывается)."""
    th = deep_ctrl.risk_scales(db, cur)["thresholds"]
    return deep_ctrl.risk_zone(int(r.get("p") or 0), int(r.get("i") or 0), th)


def core_visible(db, cur, u, kind, pol):
    return [o for o in db.all_ent(cur, kind) if C.G["object_visible"](db, cur, u, kind, o, pol)]


def scope(db, cur, u, p):
    """Общая выборка аналитики с фильтрами: проект, портфель (категория), РП, период."""
    pol = C.G["access_policy"](db, cur, u)
    frm = C.date(p["from"], "Начало периода") if p.get("from") else dISO(parseD(today()) - datetime.timedelta(days=30))
    to = C.date(p["to"], "Окончание периода") if p.get("to") else today()
    C.date_range(frm, to, "Период аналитики")
    projects = core_visible(db, cur, u, "project", pol)
    if p.get("projectId"):
        projects = [x for x in projects if x["id"] == p["projectId"]]
    if p.get("portfolio"):
        projects = [x for x in projects if x.get("cat") == p["portfolio"]]
    if p.get("pm"):
        projects = [x for x in projects if x.get("pm") == p["pm"]]
    pids = {x["id"] for x in projects}
    tasks = [t for t in core_visible(db, cur, u, "task", pol) if t.get("projectId") in pids]
    entries = [e for e in core_visible(db, cur, u, "time", pol)
               if (e.get("projectId") in pids or not e.get("projectId")) and frm <= e.get("date", "") <= to]
    risks = [r for r in core_visible(db, cur, u, "risk", pol) if r.get("projectId") in pids]
    docs = [d for d in core_visible(db, cur, u, "doc", pol) if d.get("projectId") in pids]
    calcs = [c for c in core_visible(db, cur, u, "calc", pol) if c.get("projectId") in pids]
    return {"pol": pol, "from": frm, "to": to, "projects": projects, "pids": pids, "tasks": tasks,
            "entries": entries, "risks": risks, "docs": docs, "calcs": calcs,
            "filters": {"projectId": p.get("projectId"), "portfolio": p.get("portfolio"),
                        "pm": p.get("pm"), "from": frm, "to": to}}


def in_period(t, s):
    a, b = t.get("start") or "", t.get("end") or ""
    return (not a or a <= s["to"]) and (not b or b >= s["from"])


def base_metrics(db, cur, u, p):
    """Показатели аналитики: единый справочник для KPI, формул и отчётов M13."""
    s = scope(db, cur, u, p)
    tasks = [t for t in s["tasks"] if in_period(t, s)]
    done_st = C.G["DONE_ST"]
    done = [t for t in tasks if t.get("status") in done_st]
    overdue = [t for t in tasks if t.get("status") not in done_st and (t.get("end") or "") < today()]
    plan = sum(float(t.get("planHours") or 0) for t in tasks)
    fact = sum(float(e.get("hours") or 0) for e in s["entries"])
    approved = sum(float(e.get("hours") or 0) for e in s["entries"] if e.get("status") == "Утверждена")
    nonproject = sum(float(e.get("hours") or 0) for e in s["entries"] if not e.get("projectId"))
    progress = sum(float(t.get("progress") or 0) for t in tasks) / max(1, len(tasks))
    levels = {r["id"]: risk_level(db, cur, r) for r in s["risks"]}
    critical = [r for r in s["risks"] if levels[r["id"]] in ("Высокий", "Критический")]
    res = C.list_visible(db, cur, u, "resource")
    asg = C.list_visible(db, cur, u, "assignment")
    cap = sum(capacity_of(r) for r in res) * max(1, C.workdays(s["from"], s["to"]))
    load_plan = sum(float(a.get("hours") or 0) for a in asg)
    directives = [t for t in s["tasks"] if t.get("type") == "directive"]
    dir_done = [t for t in directives if t.get("status") in done_st]
    baselines = {}
    for x in s["projects"]:
        for tid, item in (x.get("baseline") or {}).items():
            baselines[tid] = item
    dev_days = []
    for t in tasks:
        bl = baselines.get(t["id"]) or (t.get("attrs") or {}).get("baseline") or {}
        pe = bl.get("end") or t.get("end") or ""
        fe = t.get("actualEnd") or ""
        if fe and pe:
            dev_days.append(diffD(fe, pe))
        elif pe and t.get("status") not in done_st and pe < today():
            dev_days.append(diffD(today(), pe))
    accepted_calcs = [c for c in s["calcs"] if c.get("status") in ("Проверен", "Принят")]
    actual_docs = [d for d in s["docs"] if d.get("status") in ("Утверждён", "Действует")]
    v = {
        "projects.total": len(s["projects"]),
        "projects.active": len([x for x in s["projects"] if x.get("status") in ("Выполняется", "Утверждён")]),
        "projects.budgetHours": sum(float(x.get("budgetHours") or 0) for x in s["projects"]),
        "tasks.total": len(tasks),
        "tasks.done": len(done),
        "tasks.overdue": len(overdue),
        "tasks.donePct": round(100.0 * len(done) / max(1, len(tasks)), 1),
        "tasks.progress": round(progress, 1),
        "labor.plan": round(plan, 2),
        "labor.fact": round(fact, 2),
        "labor.approved": round(approved, 2),
        "labor.nonproject": round(nonproject, 2),
        "labor.deviation": round(fact - plan, 2),
        "labor.deviationPct": round(100.0 * (fact - plan) / plan, 1) if plan else 0.0,
        "resources.capacity": round(cap, 2),
        "resources.plan": round(load_plan, 2),
        "resources.loadPct": round(100.0 * load_plan / cap, 1) if cap else 0.0,
        "risks.total": len(s["risks"]),
        "risks.critical": len(critical),
        "docs.total": len(s["docs"]),
        "docs.actual": len(actual_docs),
        "calcs.total": len(s["calcs"]),
        "calcs.accepted": len(accepted_calcs),
        "directives.total": len(directives),
        "directives.done": len(dir_done),
        "directives.donePct": round(100.0 * len(dir_done) / max(1, len(directives)), 1),
        "schedule.deviationDays": round(sum(dev_days) / len(dev_days), 1) if dev_days else 0.0,
        "schedule.lateTasks": len([d for d in dev_days if d > 0]),
    }
    return s, v


VAR_NAMES = {
    "projects.total": "Проектов в выборке", "projects.active": "Активных проектов",
    "projects.budgetHours": "Бюджет трудоёмкости, ч", "tasks.total": "Задач в выборке",
    "tasks.done": "Задач завершено", "tasks.overdue": "Задач просрочено",
    "tasks.donePct": "Доля завершённых задач, %", "tasks.progress": "Средняя готовность, %",
    "labor.plan": "Плановые трудозатраты, ч", "labor.fact": "Фактические трудозатраты, ч",
    "labor.approved": "Утверждённые трудозатраты, ч", "labor.nonproject": "Непроектные трудозатраты, ч",
    "labor.deviation": "Отклонение трудозатрат, ч", "labor.deviationPct": "Отклонение трудозатрат, %",
    "resources.capacity": "Мощность ресурсов, ч", "resources.plan": "План назначений, ч",
    "resources.loadPct": "Загрузка ресурсов, %", "risks.total": "Рисков всего",
    "risks.critical": "Критических рисков", "docs.total": "Документов всего",
    "docs.actual": "Действующих документов", "calcs.total": "Расчётов всего",
    "calcs.accepted": "Принятых расчётов", "directives.total": "Поручений всего",
    "directives.done": "Поручений исполнено", "directives.donePct": "Исполнение поручений, %",
    "schedule.deviationDays": "Среднее отклонение сроков, дн", "schedule.lateTasks": "Задач с отклонением срока",
}


def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]

    def stamp(s, modules):
        return {"ts": now(), "actualAt": now(), "period": {"from": s["from"], "to": s["to"]},
                "filters": s["filters"],
                "sources": [{"module": m, "objects": n, "ts": now()} for m, n in modules]}

    def profile_of(u, p):
        pid = p.get("profile")
        if pid:
            prof = next((x for x in PROFILES if x["id"] == pid), None)
            if not prof:
                E("Аналитический профиль: %s" % ", ".join(x["id"] for x in PROFILES), "BAD_PROFILE")
            return prof
        return next((x for x in PROFILES if u["role"] in x["roles"]), PROFILES[-1])

    @reg("an.profiles")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        prof = profile_of(u, p)
        return {"profiles": PROFILES, "current": prof, "blocks": BLOCKS,
                "variables": [{"key": k, "name": n} for k, n in sorted(VAR_NAMES.items())]}, None

    @reg("an.portfolio")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        by_status, by_cat = {}, {}
        for x in s["projects"]:
            by_status[x["status"]] = by_status.get(x["status"], 0) + 1
            by_cat[x.get("cat", "—")] = by_cat.get(x.get("cat", "—"), 0) + 1
        rows = [{"id": x["id"], "code": x["code"], "name": x["name"], "status": x["status"],
                 "pm": x.get("pm"), "budgetHours": x.get("budgetHours", 0),
                 "tasks": len([t for t in s["tasks"] if t.get("projectId") == x["id"]]),
                 "progress": round(sum(float(t.get("progress") or 0) for t in s["tasks"]
                                       if t.get("projectId") == x["id"]) /
                                   max(1, len([t for t in s["tasks"] if t.get("projectId") == x["id"]])), 1)}
                for x in s["projects"]]
        return dict(stamp(s, [("M01", len(s["projects"])), ("M02", len(s["tasks"]))]),
                    rows=rows, byStatus=by_status, byCategory=by_cat,
                    kpi=[{"key": k, "name": VAR_NAMES[k], "value": v[k]}
                         for k in ("projects.total", "projects.active", "tasks.donePct", "risks.critical")],
                    chart={"kind": "pie", "labels": sorted(by_status), "values": [by_status[k] for k in sorted(by_status)],
                           "unit": "проектов"}, metrics=v), None

    @reg("an.project")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        pid = C.s(p, "projectId", required=True, label="Проект")
        s, v = base_metrics(db, cur, u, dict(p, projectId=pid))
        pr = next((x for x in s["projects"] if x["id"] == pid), None)
        if not pr:
            E("Проект недоступен вашей роли", "FORBIDDEN", 403)
        stages = [t for t in s["tasks"] if t.get("type") == "stage"]
        return dict(stamp(s, [("M01", 1), ("M02", len(s["tasks"])), ("M06", len(s["entries"]))]),
                    project={"id": pr["id"], "code": pr["code"], "name": pr["name"], "status": pr["status"]},
                    stages=[{"id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"],
                             "progress": t.get("progress", 0)} for t in stages],
                    kpi=[{"key": k, "name": VAR_NAMES[k], "value": v[k]}
                         for k in ("tasks.total", "tasks.donePct", "labor.plan", "labor.fact", "labor.deviation")],
                    metrics=v), None

    @reg("an.tasks")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        tasks = [t for t in s["tasks"] if in_period(t, s)]
        by_status = {}
        for t in tasks:
            by_status[t["status"]] = by_status.get(t["status"], 0) + 1
        overdue = [{"id": t["id"], "code": t["code"], "title": t["title"], "end": t.get("end"),
                    "days": diffD(today(), t.get("end")), "assignee": t.get("assignee")}
                   for t in tasks if t.get("status") not in C.G["DONE_ST"] and (t.get("end") or "") < today()]
        return dict(stamp(s, [("M02", len(tasks))]), total=len(tasks), done=v["tasks.done"],
                    donePct=v["tasks.donePct"], byStatus=by_status, overdue=overdue,
                    chart={"kind": "pie", "labels": sorted(by_status),
                           "values": [by_status[k] for k in sorted(by_status)], "unit": "задач"},
                    metrics={k: v[k] for k in v if k.startswith("tasks.")}), None

    @reg("an.schedule")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        baselines = {}
        for x in s["projects"]:
            for tid, item in (x.get("baseline") or {}).items():
                baselines[tid] = item
        rows = []
        for t in s["tasks"]:
            bl = baselines.get(t["id"]) or (t.get("attrs") or {}).get("baseline") or {}
            pe = bl.get("end") or t.get("end") or ""
            fe = t.get("actualEnd") or ""
            delta = diffD(fe, pe) if fe and pe else (diffD(today(), pe) if pe and pe < today()
                                                     and t.get("status") not in C.G["DONE_ST"] else 0)
            rows.append({"id": t["id"], "code": t["code"], "title": t["title"], "planEnd": pe,
                         "factEnd": fe, "deviation": delta, "baselined": bool(bl)})
        late = [r for r in rows if r["deviation"] > 0]
        return dict(stamp(s, [("M04", len(rows))]), rows=rows, late=len(late),
                    averageDeviation=v["schedule.deviationDays"],
                    baselined=len([r for r in rows if r["baselined"]]),
                    chart={"kind": "bar", "labels": [r["code"] for r in late][:20],
                           "values": [r["deviation"] for r in late][:20], "unit": "дн"},
                    metrics={k: v[k] for k in v if k.startswith("schedule.")}), None

    @reg("an.labor")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        by_user = {}
        for e in s["entries"]:
            item = by_user.setdefault(e.get("userId"), {"plan": 0.0, "fact": 0.0, "approved": 0.0, "nonproject": 0.0})
            item["fact"] += float(e.get("hours") or 0)
            if e.get("status") == "Утверждена":
                item["approved"] += float(e.get("hours") or 0)
            if not e.get("projectId"):
                item["nonproject"] += float(e.get("hours") or 0)
        for t in s["tasks"]:
            if t.get("assignee"):
                by_user.setdefault(t["assignee"], {"plan": 0.0, "fact": 0.0, "approved": 0.0, "nonproject": 0.0})
                by_user[t["assignee"]]["plan"] += float(t.get("planHours") or 0)
        rows = []
        for uid_, item in by_user.items():
            row = {"userId": uid_, "name": C.user_row(db, cur, uid_)["name"] if uid_ else "—"}
            row.update({k: round(x, 2) for k, x in item.items()})
            row["deviation"] = round(item["fact"] - item["plan"], 2)
            rows.append(row)
        rows.sort(key=lambda x: x["name"])
        return dict(stamp(s, [("M06", len(s["entries"])), ("M02", len(s["tasks"]))]), rows=rows,
                    plan=v["labor.plan"], fact=v["labor.fact"], approved=v["labor.approved"],
                    nonproject=v["labor.nonproject"], deviation=v["labor.deviation"],
                    planFact={"plan": v["labor.plan"], "fact": v["labor.fact"]},
                    chart={"kind": "bar", "labels": [r["name"] for r in rows][:20],
                           "values": [r["fact"] for r in rows][:20], "unit": "ч"},
                    metrics={k: v[k] for k in v if k.startswith("labor.")}), None

    @reg("an.load")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        rows = []
        if "view" in C.perms(db, cur, u).get("resources", []):
            matrix = core["res.matrix"](db, cur, u, {"from": s["from"], "to": s["to"]})[0]
            for r in matrix["rows"]:
                rows.append({"resourceId": r["resourceId"], "capacity": r["capacityTotal"],
                             "plan": r["planTotal"], "fact": r.get("factTotal", 0),
                             "loadPct": round(100.0 * r["planTotal"] / r["capacityTotal"], 1)
                             if r["capacityTotal"] else 0.0,
                             "overloads": r["overloads"]})
        return dict(stamp(s, [("M05", len(rows))]), rows=rows, capacity=v["resources.capacity"],
                    plan=v["resources.plan"], loadPct=v["resources.loadPct"],
                    calendarAware=True,
                    chart={"kind": "bar", "labels": [r["resourceId"] for r in rows][:20],
                           "values": [r["loadPct"] for r in rows][:20], "unit": "%"},
                    metrics={k: v[k] for k in v if k.startswith("resources.")}), None

    @reg("an.risks")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        by_level, by_cat = {}, {}
        for r in s["risks"]:
            lv = risk_level(db, cur, r)
            by_level[lv] = by_level.get(lv, 0) + 1
            by_cat[r.get("cat", "—")] = by_cat.get(r.get("cat", "—"), 0) + 1
        critical = [{"id": r["id"], "code": r["code"], "title": r["title"], "level": risk_level(db, cur, r),
                     "score": int(r.get("p") or 0) * int(r.get("i") or 0), "status": r.get("status"),
                     "owner": r.get("owner")}
                    for r in s["risks"] if risk_level(db, cur, r) in ("Высокий", "Критический")]
        return dict(stamp(s, [("M08", len(s["risks"]))]), total=len(s["risks"]), critical=critical,
                    byLevel=by_level, byCategory=by_cat,
                    chart={"kind": "bar", "labels": ["Низкий", "Средний", "Высокий", "Критический"],
                           "values": [by_level.get(x, 0) for x in ("Низкий", "Средний", "Высокий", "Критический")],
                           "unit": "рисков"},
                    metrics={k: v[k] for k in v if k.startswith("risks.")}), None

    @reg("an.docs")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        by_status = {}
        for d in s["docs"]:
            by_status[d["status"]] = by_status.get(d["status"], 0) + 1
        no_version = [d["code"] for d in s["docs"] if not (d.get("versions") or [])]
        return dict(stamp(s, [("M09", len(s["docs"]))]), total=len(s["docs"]), actual=v["docs.actual"],
                    byStatus=by_status, withoutVersion=no_version,
                    metrics={k: v[k] for k in v if k.startswith("docs.")}), None

    @reg("an.calcs")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        by_status = {}
        for c in s["calcs"]:
            by_status[c["status"]] = by_status.get(c["status"], 0) + 1
        return dict(stamp(s, [("M10", len(s["calcs"]))]), total=len(s["calcs"]), accepted=v["calcs.accepted"],
                    byStatus=by_status,
                    rows=[{"id": c["id"], "code": c["code"], "title": c["title"], "status": c["status"],
                           "verified": bool(c.get("verifiedBy")), "model": c.get("model")} for c in s["calcs"]],
                    metrics={k: v[k] for k in v if k.startswith("calcs.")}), None

    @reg("an.directives")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        dirs = [t for t in s["tasks"] if t.get("type") == "directive"]
        late = [t for t in dirs if t.get("status") not in C.G["DONE_ST"] and (t.get("end") or "") < today()]
        return dict(stamp(s, [("M16", len(dirs))]), total=len(dirs), done=v["directives.done"],
                    donePct=v["directives.donePct"], late=len(late),
                    rows=[{"id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"],
                           "due": t.get("end"), "assignee": t.get("assignee")} for t in dirs],
                    metrics={k: v[k] for k in v if k.startswith("directives.")}), None

    @reg("an.nioKR")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        nio = [x for x in s["projects"] if x.get("cat") in ("НИОКР", "ОКР", "НИР")]
        dist = {k: 0 for k in NIOKR_STAGES}
        for t in s["tasks"]:
            if t.get("type") != "stage":
                continue
            title = t.get("title", "").lower()
            for k in NIOKR_STAGES:
                if k.lower().split()[0] in title:
                    dist[k] += 1
                    break
        results = [t for t in s["tasks"] if (t.get("acceptance") or {}).get("criteria")]
        return dict(stamp(s, [("M01", len(nio)), ("M02", len(s["tasks"]))]), projects=len(nio),
                    byStage=dist, results=len(results),
                    chart={"kind": "bar", "labels": NIOKR_STAGES, "values": [dist[k] for k in NIOKR_STAGES],
                           "unit": "этапов"}), None

    @reg("an.results")
    def h(db, cur, u, p):
        """Разделение неподтверждённых и утверждённых результатов (AC-M11-13)."""
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        confirmed, pending = [], []
        for t in s["tasks"]:
            acc = t.get("acceptance") or {}
            if not acc.get("criteria") and t.get("status") not in C.G["DONE_ST"]:
                continue
            item = {"id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"],
                    "accepted": bool(acc.get("acceptedAt"))}
            (confirmed if item["accepted"] else pending).append(item)
        docs_ok = [d for d in s["docs"] if d.get("status") in ("Утверждён", "Действует")]
        calcs_ok = [c for c in s["calcs"] if c.get("status") in ("Проверен", "Принят")]
        return dict(stamp(s, [("M02", len(confirmed) + len(pending)), ("M09", len(docs_ok)), ("M10", len(calcs_ok))]),
                    confirmed=confirmed, pending=pending,
                    docs={"actual": len(docs_ok), "draft": len(s["docs"]) - len(docs_ok)},
                    calcs={"accepted": len(calcs_ok), "pending": len(s["calcs"]) - len(calcs_ok)},
                    totals={"confirmed": len(confirmed), "pending": len(pending)}), None

    @reg("an.forecast")
    def h(db, cur, u, p):
        """Прогноз отдельно от факта с оценкой достоверности (AC-M11-20, TP-M11-25/26)."""
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        days = sorted({e["date"] for e in s["entries"] if e.get("projectId")})
        fact = v["labor.fact"] - v["labor.nonproject"]
        rate = fact / len(days) if days else 0.0
        remaining = max(0.0, v["labor.plan"] - fact)
        need_days = math.ceil(remaining / rate) if rate > 0 else None
        confidence = "низкая" if len(days) < 3 else ("средняя" if len(days) < 8 else "высокая")
        if rate <= 0:
            confidence = "низкая"
        forecast_date = dISO(parseD(today()) + datetime.timedelta(days=need_days)) if need_days is not None else None
        return dict(stamp(s, [("M06", len(s["entries"]))]),
                    fact={"plan": v["labor.plan"], "fact": round(fact, 2), "remaining": round(remaining, 2)},
                    forecast={"dailyRate": round(rate, 2), "daysToComplete": need_days, "date": forecast_date,
                              "kind": "forecast"},
                    reliability={"confidence": confidence, "daysObserved": len(days),
                                 "reliable": confidence != "низкая",
                                 "basis": "Среднесуточное списание за %d дней наблюдений" % len(days),
                                 "levels": CONFIDENCE},
                    separated=True), None

    @reg("an.quality")
    def h(db, cur, u, p):
        """Контроль качества данных: пропуски и противоречия (AC-M11-25)."""
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        issues = []

        def add(kind, obj, code, message, severity="warning"):
            issues.append({"kind": kind, "object": obj, "id": obj and code, "message": message,
                           "severity": severity})

        for t in s["tasks"]:
            if not t.get("assignee"):
                add("missing", "task", t["code"], "Задача без исполнителя")
            if not t.get("planHours"):
                add("missing", "task", t["code"], "Задача без плановой трудоёмкости")
            if t.get("start") and t.get("end") and t["start"] > t["end"]:
                add("contradiction", "task", t["code"], "Начало задачи позже окончания", "error")
            if t.get("status") in C.G["DONE_ST"] and float(t.get("progress") or 0) < 100:
                add("contradiction", "task", t["code"], "Задача закрыта при готовности менее 100 %", "error")
        for x in s["projects"]:
            if not x.get("pm"):
                add("missing", "project", x["code"], "Проект без руководителя")
            if x.get("start") and x.get("end") and x["start"] > x["end"]:
                add("contradiction", "project", x["code"], "Начало проекта позже окончания", "error")
        for e in s["entries"]:
            if e.get("taskId") and not e.get("projectId"):
                add("contradiction", "time", e["id"], "Списание на задачу без проекта", "error")
        for r in s["risks"]:
            if not r.get("owner"):
                add("missing", "risk", r["code"], "Риск без владельца")
        for d in s["docs"]:
            if not (d.get("versions") or []):
                add("missing", "doc", d["code"], "Документ без загруженной версии")
        for c in s["calcs"]:
            if c.get("status") == "Выполнен" and not c.get("verifiedBy"):
                add("missing", "calc", c["code"], "Расчёт не проверен вторым специалистом")
        return dict(stamp(s, [("M01", len(s["projects"])), ("M02", len(s["tasks"]))]),
                    issues=issues, total=len(issues),
                    errors=len([x for x in issues if x["severity"] == "error"]),
                    byKind={k: len([x for x in issues if x["kind"] == k]) for k in ("missing", "contradiction")}), None

    @reg("an.dynamic")
    def h(db, cur, u, p):
        """Динамика показателей по неделям (TP-M11-10)."""
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        buckets = {}
        for e in s["entries"]:
            d = parseD(e["date"])
            mon = dISO(d - datetime.timedelta(days=d.weekday()))
            item = buckets.setdefault(mon, {"fact": 0.0, "approved": 0.0})
            item["fact"] += float(e.get("hours") or 0)
            if e.get("status") == "Утверждена":
                item["approved"] += float(e.get("hours") or 0)
        labels = sorted(buckets)
        return dict(stamp(s, [("M06", len(s["entries"]))]),
                    points=[{"week": k, "fact": round(buckets[k]["fact"], 2),
                             "approved": round(buckets[k]["approved"], 2)} for k in labels],
                    chart={"kind": "bar", "labels": labels, "values": [round(buckets[k]["fact"], 2) for k in labels],
                           "unit": "ч"}), None

    @reg("an.overview")
    def h(db, cur, u, p):
        """Главный экран аналитики: профиль, KPI, блоки, отметка актуальности."""
        C.guard(db, cur, u, "analytics", "view")
        prof = profile_of(u, p)
        s, v = base_metrics(db, cur, u, p)
        block_names = {"portfolio": "an.portfolio", "project": "an.tasks", "tasks": "an.tasks",
                       "schedule": "an.schedule", "labor": "an.labor", "load": "an.load",
                       "risks": "an.risks", "docs": "an.docs", "calcs": "an.calcs",
                       "directives": "an.directives", "nioKR": "an.nioKR", "results": "an.results",
                       "forecast": "an.forecast", "quality": "an.quality"}
        blocks = []
        for b in prof["blocks"]:
            if b == "project" and not p.get("projectId"):
                continue
            blocks.append({"key": b, "action": block_names[b],
                           "title": {"portfolio": "Портфель проектов", "project": "Показатели проекта",
                                     "tasks": "Исполнение задач", "schedule": "Сроки и отклонения",
                                     "labor": "Трудозатраты", "load": "Загрузка ресурсов",
                                     "risks": "Риски", "docs": "Документы", "calcs": "Инженерные расчёты",
                                     "directives": "Поручения", "nioKR": "Этапы НИОКР",
                                     "results": "Результаты", "forecast": "Прогноз", "quality": "Качество данных"}[b]})
        kpi = [{"key": k, "name": VAR_NAMES[k], "value": v[k]} for k in
               ("projects.total", "tasks.total", "tasks.donePct", "tasks.overdue", "labor.plan",
                "labor.fact", "labor.deviation", "resources.loadPct", "risks.critical", "directives.donePct")]
        custom = [m for m in C.all_rows(db, cur, "analyticMetric")
                  if m.get("owner") == u["id"] or m.get("public")]
        for m in custom:
            f = Formula(m["formula"], v)
            kpi.append({"key": m["id"], "name": m["name"], "value": None if f.zero_div else round(f.value, 2),
                        "unit": m.get("unit", ""), "custom": True, "warning": "Деление на ноль" if f.zero_div else ""})
        return dict(stamp(s, [("M01", len(s["projects"])), ("M02", len(s["tasks"])), ("M06", len(s["entries"])),
                              ("M08", len(s["risks"]))]),
                    profile=prof, blocks=blocks, kpi=kpi, metrics=v,
                    charts=[{"kind": "pie", "title": "Статусы задач", "key": "tasks"},
                            {"kind": "bar", "title": "Динамика трудозатрат", "key": "dynamic"}],
                    freshness={"ts": now(), "ageSec": 0, "fresh": True}), None

    # ---------------------------------------------------------- конструктор показателей
    @reg("an.metric.catalog")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        return {"variables": [{"key": k, "name": n} for k, n in sorted(VAR_NAMES.items())],
                "operations": ["+", "-", "*", "/", "(", ")"],
                "example": "100 * tasks.done / tasks.total",
                "note": "Формула разбирается сервером; произвольный код не выполняется"}, None

    @reg("an.metric.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        rows = [m for m in C.all_rows(db, cur, "analyticMetric") if m.get("owner") == u["id"] or m.get("public")]
        return {"items": rows, "total": len(rows)}, None

    @reg("an.metric.evaluate")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        formula = p.get("formula")
        if not formula and p.get("id"):
            m = C.get(db, cur, "analyticMetric", p["id"])
            formula = m["formula"]
        f = Formula(formula, v)
        return {"value": None if f.zero_div else round(f.value, 4), "zeroDivision": f.zero_div,
                "used": sorted(set(f.used)), "variables": {k: v[k] for k in sorted(set(f.used))},
                "warning": "Деление на ноль: значение не определено" if f.zero_div else ""}, None

    @reg("an.metric.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        if p.get("id"):
            C.check_rev(db, cur, "analyticMetric", p)
            m = C.get(db, cur, "analyticMetric", p["id"])
            if m.get("owner") != u["id"] and u["role"] != "admin":
                E("Чужой показатель не изменяется", "FORBIDDEN", 403)
        else:
            m = C.new_obj(db, cur, u, "analyticMetric", p)
        m["name"] = C.s(p, "name", default=m.get("name"), required=True, maxlen=200, label="Наименование показателя")
        m["formula"] = C.s(p, "formula", default=m.get("formula"), required=True, maxlen=300, label="Формула")
        m["unit"] = C.s(p, "unit", default=m.get("unit", ""), maxlen=30)
        m["description"] = C.s(p, "description", default=m.get("description", ""), maxlen=1000)
        m["public"] = bool(p.get("public")) and u["role"] in ("admin", "head")
        _s, v = base_metrics(db, cur, u, p)
        f = Formula(m["formula"], v)
        m["variables"] = sorted(set(f.used))
        m["lastValue"] = None if f.zero_div else round(f.value, 4)
        C.history(m, u, "Показатель сохранён", {"formula": m["formula"]})
        C.save(db, cur, "analyticMetric", m)
        C.audit(db, cur, u, "analytics", "Пользовательский показатель сохранён", "Показатель", m["id"],
                {"code": m["code"], "formula": m["formula"], "variables": m["variables"]}, cat="AUDIT")
        return m, C.msg("Показатель сохранён", "%s = %s" % (m["name"], m["formula"]))

    @reg("an.metric.delete")
    def h(db, cur, u, p):
        m = C.get(db, cur, "analyticMetric", C.s(p, "id", required=True, label="Показатель"))
        if m.get("owner") != u["id"] and u["role"] != "admin":
            E("Чужой показатель не удаляется", "FORBIDDEN", 403)
        C.drop(db, cur, "analyticMetric", m["id"])
        C.audit(db, cur, u, "analytics", "Пользовательский показатель удалён", "Показатель", m["id"],
                {"code": m["code"]}, cat="AUDIT")
        return True, C.msg("Показатель удалён")

    @reg("an.export")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "analytics", "view")
        s, v = base_metrics(db, cur, u, p)
        head = ["Показатель", "Обозначение", "Значение"]
        body = [[VAR_NAMES[k], k, v[k]] for k in sorted(v)]
        return C.export(db, cur, u, "analytics", "Аналитика %s — %s" % (s["from"], s["to"]), head, body,
                        p.get("format", "xlsx"),
                        subtitle="Профиль %s · проект %s" % (profile_of(u, p)["name"], p.get("projectId") or "все")), None

    # Публичные помощники для M13 (показатели M11 в отчётах)
    globals()["ANALYTICS"] = {"metrics": base_metrics, "variables": VAR_NAMES, "formula": Formula}


@C.collections
def analytics_collections(db, cur, u):
    if "view" not in C.perms(db, cur, u).get("analytics", []):
        return {"analyticMetrics": []}
    return {"analyticMetrics": [m for m in C.all_rows(db, cur, "analyticMetric")
                                if m.get("owner") == u["id"] or m.get("public")]}
