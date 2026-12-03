# -*- coding: utf-8 -*-
"""Функциональное расширение M00–M13.

Модуль подключается к существующему RPC-ядру без параллельного API и без
собственного механизма аутентификации. Все записи проходят ACL ядра, общий
аудит и ревизии. Произвольные SQL/JS-выражения в расширении не исполняются.
"""
import csv
import datetime
import hashlib
import html
import io
import json
import re
from types import SimpleNamespace

import psycopg2.extras

C = SimpleNamespace()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS domain_records(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL,
  project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
  owner_id TEXT REFERENCES users(id) ON DELETE SET NULL,
  title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Черновик',
  payload JSONB NOT NULL DEFAULT '{}',
  created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
  created_at BIGINT NOT NULL, updated_by TEXT REFERENCES users(id) ON DELETE SET NULL,
  updated_at BIGINT NOT NULL, revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_domain_kind ON domain_records(kind, status, updated_at);
CREATE INDEX IF NOT EXISTS ix_domain_project ON domain_records(project_id, kind);
"""

MIGRATION_SQL = [
    SCHEMA_SQL.strip(),
    "ALTER TABLE cal_events ADD COLUMN IF NOT EXISTS duration_min INT NOT NULL DEFAULT 60",
    "ALTER TABLE cal_events ADD COLUMN IF NOT EXISTS project_id TEXT REFERENCES projects(id) ON DELETE SET NULL",
]

KINDS = {
    "dashboard_metric":   {"key": "metrics",          "module": "builder",   "private": True},
    "dashboard_filter":   {"key": "dashboardFilters", "module": "builder",   "private": True},
    "dashboard_layout":   {"key": "dashboardLayouts", "module": "builder",   "private": True},
    "kanban_config":      {"key": "kanbanConfigs",    "module": "kanban",    "private": True},
    "project_template":   {"key": "projectTemplates", "module": "portfolio", "private": False},
    "project_link":       {"key": "projectLinks",     "module": "portfolio", "private": False},
    "task_detail":        {"key": "taskDetails",      "module": "tasks",     "private": False},
    "resource_scenario":  {"key": "resourceScenarios","module": "resources", "private": False},
    "work_calendar":      {"key": "workCalendars",    "module": "resources", "private": True},
    "control_deviation":  {"key": "deviationRecords", "module": "control",   "private": False},
    "corrective_action":  {"key": "correctiveActions","module": "control",   "private": False},
    "control_milestone":  {"key": "controlMilestones","module": "control",   "private": False},
    "rd_stage":           {"key": "rdStages",         "module": "control",   "private": False},
    "doc_route":          {"key": "docRoutes",        "module": "docs",      "private": False},
    "calc_input_set":     {"key": "calcInputSets",    "module": "calcs",     "private": False},
    "report_definition":  {"key": "reportDefinitions","module": "reports",   "private": True},
    "report_template":    {"key": "reportTemplates",  "module": "reports",   "private": True},
    "report_schedule":    {"key": "reportSchedules",  "module": "reports",   "private": True},
}

READ_ACTIONS = {
    "metric.preview", "resource.plan", "resource.conflicts", "control.summary",
    "gantt.summary", "calendar.conflicts", "calendar.export",
    "calc.model.catalog", "calc.input.export", "doc.route.get",
}

WRITE_ACTIONS = {
    "ext.save", "ext.delete", "project.template.apply", "project.bulk", "task.bulk",
    "resource.assign", "control.deviation.status", "doc.route.start", "doc.route.decide",
    "doc.route.cancel", "calc.input.apply", "calendar.create", "calendar.update",
    "calendar.move", "calendar.delete", "calendar.import", "time.import", "time.export",
    "report.definition.run", "report.schedule.save", "report.schedule.run", "report.toDoc",
}

STATUS_FLOW = {
    "control_deviation": {
        "Новое": ["В работе", "Отклонено"],
        "В работе": ["На контроле", "Закрыто", "Отклонено"],
        "На контроле": ["В работе", "Закрыто"],
        "Закрыто": [], "Отклонено": ["Новое"],
    },
    "corrective_action": {
        "Запланировано": ["В работе", "Отменено"],
        "В работе": ["Выполнено", "Отменено"],
        "Выполнено": ["Проверено", "В работе"],
        "Проверено": [], "Отменено": [],
    },
}


def _err(text, title="Проверка входных данных", code="VALIDATION", status=400):
    raise C.RpcError(text, title, status, code)


def _payload(value, max_bytes=65536):
    if value is None:
        return {}
    if not isinstance(value, dict):
        _err("payload должен быть объектом")
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > max_bytes:
        _err("Размер данных записи превышает %d байт" % max_bytes)
    return value


def _row_obj(row):
    return {
        "id": row["id"], "kind": row["kind"], "projectId": row["project_id"],
        "ownerId": row["owner_id"], "title": row["title"], "status": row["status"],
        "payload": row["payload"] or {}, "createdBy": row["created_by"],
        "createdAt": row["created_at"], "updatedBy": row["updated_by"],
        "updatedAt": row["updated_at"], "revision": row["revision"],
    }


def _get(cur, rid, kind=None):
    cur.execute("SELECT * FROM domain_records WHERE id=%s", (rid,))
    row = cur.fetchone()
    if not row or (kind and row["kind"] != kind):
        _err("Запись расширения не найдена: %s" % rid, "Объект не найден", "NOT_FOUND", 404)
    return row


def _visible(db, cur, user, row, policy=None):
    spec = KINDS[row["kind"]]
    perms = C.role_perms_of(db, cur, user)
    if "view" not in perms.get(spec["module"], []):
        return False
    if spec.get("shared") and user["role"] not in ("admin", "head") and row["owner_id"] != user["id"]:
        # M17: публикация не заменяет объектную ACL. Сама панель доступна по sharing,
        # а значения показателей вычисляются заново для каждого получателя.
        if row["status"] != "Опубликован":
            return False
        access = (row["payload"] or {}).get("access") or {"mode": "private"}
        mode = access.get("mode", "private")
        allowed = mode == "all"
        if mode == "users": allowed = user["id"] in (access.get("userIds") or [])
        if mode == "roles":
            roles = access.get("roles") or []
            custom_role = user.get("customRole") or user.get("custom_role")
            allowed = user.get("role") in roles or (custom_role and custom_role in roles)
        if not allowed:
            return False
    elif spec["private"] and user["role"] not in ("admin", "head") and row["owner_id"] != user["id"]:
        return False
    if row["project_id"] and not C.project_visible(db, cur, user, row["project_id"], policy):
        return False
    return True


def _get_visible(db, cur, user, rid, kind=None):
    row = _get(cur, rid, kind)
    if not _visible(db, cur, user, row):
        raise C.PermError(KINDS[row["kind"]]["module"], "view", user["role"])
    return row


def _guard_record(db, cur, user, row, op="edit"):
    spec = KINDS[row["kind"]]
    if not _visible(db, cur, user, row):
        raise C.PermError(spec["module"], "view", user["role"])
    C.guard(db, cur, user, spec["module"], op,
            {"projectId": row["project_id"], "id": row["project_id"]} if row["project_id"] else None)
    if user["role"] not in ("admin", "head"):
        if spec["private"] and row["owner_id"] != user["id"]:
            raise C.PermError(spec["module"], op, user["role"])
        if row["project_id"]:
            pr = db.get_ent(cur, "project", row["project_id"])
            if user["role"] == "pm" and (not pr or pr.get("pm") != user["id"]):
                raise C.PermError(spec["module"], op, user["role"])
            if user["role"] == "exec":
                raise C.PermError(spec["module"], op, user["role"])
    if row["project_id"]:
        pr = db.get_ent(cur, "project", row["project_id"])
        if pr and pr.get("status") == "Архивный" and op not in ("view", "export", "delete"):
            _err("Архивный проект доступен только для чтения", "Проект в архиве", "PROJECT_ARCHIVED")


def _save_row(db, cur, user, kind, title, status, payload, project_id=None,
              owner_id=None, rid=None, expected_revision=None):
    now = C.now_ms()
    if rid:
        old = _get(cur, rid, kind)
        if expected_revision is not None and old["revision"] != expected_revision:
            _err("Запись изменена другим пользователем", "409 · Конфликт версий", "CONFLICT", 409)
        cur.execute("""UPDATE domain_records SET title=%s,status=%s,payload=%s,project_id=%s,
                       owner_id=%s,updated_by=%s,updated_at=%s,revision=revision+1 WHERE id=%s RETURNING *""",
                    (title, status, psycopg2.extras.Json(payload), project_id, owner_id,
                     user["id"], now, rid))
    else:
        rid = C.uid("x")
        cur.execute("""INSERT INTO domain_records(id,kind,project_id,owner_id,title,status,payload,
                       created_by,created_at,updated_by,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                    (rid, kind, project_id, owner_id or user["id"], title, status,
                     psycopg2.extras.Json(payload), user["id"], now, user["id"], now))
    db._invalidate_rows()
    return cur.fetchone()


def _delete_row(db, cur, rid):
    cur.execute("DELETE FROM domain_records WHERE id=%s", (rid,))
    db._invalidate_rows()


def _validate_project(db, cur, user, project_id):
    if not project_id:
        return None
    pr = C.get_req(db, cur, "project", project_id)
    C.guard(db, cur, user, "portfolio", "view", pr)
    return project_id


def _validate_kind(db, cur, user, kind, payload, project_id):
    """Предметная валидация вместо произвольного JSON-хранилища."""
    if kind == "dashboard_metric":
        definition = payload.get("definition") or payload
        _metric_definition(definition)
        if definition.get("savedFilterId"):
            saved = _get_visible(db, cur, user, definition["savedFilterId"], "dashboard_filter")
            if (saved["payload"] or {}).get("source") != definition["source"]:
                _err("Сохранённый фильтр относится к другому источнику показателя")
        payload["definition"] = definition
    elif kind == "dashboard_filter":
        source = payload.get("source")
        if source not in SOURCES: _err("Сохранённый фильтр: неизвестный источник")
        _metric_definition({"source": source, "aggregation": "count", "filters": payload.get("filters") or []})
    elif kind == "dashboard_layout":
        interval = payload.get("intervalSec", 12)
        if isinstance(interval, bool) or not isinstance(interval, (int, float)) or interval not in (0, 5, 12, 30, 60, 300):
            _err("Интервал обновления: 0, 5, 12, 30, 60 или 300 секунд")
        if payload.get("defaultFilterId"):
            _get_visible(db, cur, user, payload["defaultFilterId"], "dashboard_filter")
    elif kind == "kanban_config":
        columns = payload.get("columns")
        if not isinstance(columns, list) or not columns or len(columns) > 12:
            _err("Канбан: укажите от 1 до 12 колонок")
        known = set(C.KB_COLS)
        for col in columns:
            if not isinstance(col, dict) or col.get("key") not in known:
                _err("Канбан: неизвестная базовая колонка")
            wip = col.get("wip", 0)
            if isinstance(wip, bool) or not isinstance(wip, int) or not 0 <= wip <= 999:
                _err("WIP-лимит: целое число от 0 до 999")
    elif kind == "project_template":
        tasks = payload.get("tasks")
        if not isinstance(tasks, list) or len(tasks) > 100:
            _err("Шаблон проекта: список задач должен содержать не более 100 элементов")
        for task in tasks:
            if not isinstance(task, dict) or not str(task.get("title") or "").strip():
                _err("Шаблон проекта: у каждой задачи должно быть название")
            for key in ("startOffset", "endOffset", "planHours"):
                val = task.get(key, 0)
                if isinstance(val, bool) or not isinstance(val, (int, float)):
                    _err("Шаблон проекта: %s должен быть числом" % key)
    elif kind == "project_link":
        target = payload.get("targetProjectId")
        if not target or target == project_id:
            _err("Связь проектов должна вести на другой проект")
        _validate_project(db, cur, user, target)
    elif kind == "task_detail":
        task = C.get_req(db, cur, "task", payload.get("taskId"))
        if project_id != task["projectId"]:
            _err("Детализация задачи должна относиться к проекту задачи")
        C.guard(db, cur, user, "tasks", "view", task)
    elif kind in ("resource_scenario", "work_calendar"):
        if kind == "work_calendar":
            uid = payload.get("userId") or user["id"]
            cur.execute("SELECT 1 FROM users WHERE id=%s AND NOT blocked", (uid,))
            if not cur.fetchone():
                _err("Сотрудник рабочего календаря не найден")
            hours = payload.get("dailyHours", 8)
            if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 1 <= hours <= 12:
                _err("Рабочий календарь: от 1 до 12 часов в день")
            days = payload.get("workdays", [0, 1, 2, 3, 4])
            if not isinstance(days, list) or any(isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 6 for x in days):
                _err("Рабочие дни задаются числами 0–6")
        else:
            allocations = payload.get("allocations", [])
            if not isinstance(allocations, list) or len(allocations) > 500:
                _err("Сценарий: allocations должен быть списком не более 500 назначений")
    elif kind in ("control_deviation", "corrective_action", "control_milestone", "rd_stage"):
        due = payload.get("due") or payload.get("date")
        if due:
            C.check_date(due, "срок")
        if kind == "control_deviation":
            severity = payload.get("severity", "Средняя")
            if severity not in ("Низкая", "Средняя", "Высокая", "Критическая"):
                _err("Недопустимая критичность отклонения")
        if kind == "corrective_action" and payload.get("deviationId"):
            _get_visible(db, cur, user, payload["deviationId"], "control_deviation")
    elif kind == "calc_input_set":
        model = payload.get("model")
        inputs = payload.get("inputs") or {}
        C.calc_validate(model, inputs)
    elif kind in ("report_definition", "report_template"):
        if kind == "report_definition":
            if payload.get("reportType") not in REPORT_TYPES:
                _err("Неизвестный тип отчёта")
            params = payload.get("params") or {}
            if not isinstance(params, dict): _err("Параметры отчёта должны быть объектом")
            for key in ("from", "to"):
                if params.get(key): C.check_date(params[key], "период отчёта")
            if params.get("from") and params.get("to") and params["from"] > params["to"]:
                _err("Начало периода отчёта позже окончания")
            if params.get("projectId"): _validate_project(db, cur, user, params["projectId"])
            if payload.get("templateId"):
                _get_visible(db, cur, user, payload["templateId"], "report_template")
        sections = payload.get("sections", [])
        if not isinstance(sections, list) or any(x not in REPORT_SECTIONS for x in sections):
            _err("Отчётный шаблон содержит неизвестный раздел")
    elif kind == "report_schedule":
        _schedule_payload(payload)
    return payload


def _record_mutation_op(kind, existing=False):
    if kind in ("dashboard_metric", "dashboard_filter", "dashboard_layout", "kanban_config",
                "resource_scenario", "work_calendar"):
        return "edit"
    if KINDS[kind]["module"] == "reports":
        return "create"
    return "edit" if existing else "create"


def ext_save(db, cur, u, p):
    kind = p.get("kind")
    if kind not in KINDS or kind == "doc_route" or (kind in KINDS and KINDS[kind].get("shared")):
        _err("Недопустимый или служебный вид записи; для панелей M17 используйте предметные RPC")
    rid = p.get("id")
    old = _get_visible(db, cur, u, rid, kind) if rid else None
    spec = KINDS[kind]
    op = _record_mutation_op(kind, bool(old))
    C.guard(db, cur, u, spec["module"], op)
    title = C.api_str(p, "title", old["title"] if old else "", 300, "Название", True).strip()
    project_id = p.get("projectId", old["project_id"] if old else None)
    _validate_project(db, cur, u, project_id)
    owner_id = p.get("ownerId", old["owner_id"] if old else u["id"])
    if spec["private"]:
        if old and owner_id != old["owner_id"] and u["role"] not in ("admin", "head"):
            raise C.PermError(spec["module"], op, u["role"])
        if not old:
            owner_id = u["id"]
    elif owner_id:
        cur.execute("SELECT 1 FROM users WHERE id=%s AND NOT blocked", (owner_id,))
        if not cur.fetchone():
            _err("Ответственный не найден или заблокирован")
    synthetic = {"id": rid or "new", "kind": kind, "project_id": project_id,
                 "owner_id": owner_id, "status": old["status"] if old else "Черновик"}
    if old:
        _guard_record(db, cur, u, old, op)
    else:
        C.guard(db, cur, u, spec["module"], op,
                {"projectId": project_id} if project_id else None)
    payload = _payload(p.get("payload", old["payload"] if old else {}))
    payload = _validate_kind(db, cur, u, kind, dict(payload), project_id)
    status = p.get("status", old["status"] if old else "Черновик")
    if not isinstance(status, str) or len(status) > 80:
        _err("Некорректный статус")
    if old and kind in STATUS_FLOW and status != old["status"]:
        _err("Для смены статуса используйте предметную операцию workflow")
    row = _save_row(db, cur, u, kind, title, status, payload, project_id, owner_id, rid,
                    C.api_int(p, "expectedRevision", lo=1, label="Ревизия") if p.get("expectedRevision") is not None else None)
    db.audit(cur, "AUDIT", "info", u["id"], spec["module"],
             "Запись расширения изменена" if old else "Запись расширения создана",
             kind, row["id"], {"title": title, "status": status, "projectId": project_id})
    if kind in ("control_deviation", "corrective_action") and owner_id and owner_id != u["id"]:
        C.notify(db, cur, owner_id, "control.assigned", title,
                 "%s · %s" % (kind, status), "Отклонение" if kind == "control_deviation" else "Мероприятие", row["id"])
    return _row_obj(row), C.msg("Запись сохранена", KINDS[kind]["key"])


def ext_delete(db, cur, u, p):
    row = _get_visible(db, cur, u, C.api_str(p, "id", required=True, maxlen=100))
    if KINDS[row["kind"]].get("shared"):
        _err("Для панелей M17 используйте предметные RPC", "Служебная запись", "DEDICATED_RPC_REQUIRED")
    _guard_record(db, cur, u, row, _record_mutation_op(row["kind"], True))
    if row["kind"] in ("doc_route", "control_deviation") and u["role"] not in ("admin", "head"):
        raise C.PermError(KINDS[row["kind"]]["module"], "delete", u["role"])
    _delete_row(db, cur, row["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], KINDS[row["kind"]]["module"],
             "Запись расширения удалена", row["kind"], row["id"], {"title": row["title"]})
    return True, C.msg("Запись удалена")


# ---------------- M00: конструктор показателей ----------------
SOURCES = {
    "projects": ("project", "portfolio", {"budgetHours", "createdAt"}),
    "tasks":    ("task", "tasks", {"planHours", "progress", "createdAt"}),
    "time":     ("time", "time", {"hours"}),
    "risks":    ("risk", "risks", {"p", "i"}),
    "docs":     ("doc", "docs", set()),
    "calcs":    ("calc", "calcs", set()),
    "reports":  ("report", "reports", set()),
}
FILTER_FIELDS = {
    "projects": {"id", "code", "name", "cat", "status", "pm", "start", "end", "budgetHours"},
    "tasks": {"id", "code", "projectId", "title", "type", "status", "priority", "assignee", "start", "end", "planHours", "progress"},
    "time": {"id", "userId", "taskId", "projectId", "date", "hours", "act", "status"},
    "risks": {"id", "code", "projectId", "cat", "status", "owner", "p", "i", "review"},
    "docs": {"id", "code", "projectId", "type", "status", "author", "taskId"},
    "calcs": {"id", "code", "projectId", "model", "status", "by", "ts"},
    "reports": {"id", "code", "type", "status", "by", "ts"},
}


def _metric_definition(d):
    if not isinstance(d, dict):
        _err("Показатель: definition должен быть объектом")
    source = d.get("source")
    if source not in SOURCES:
        _err("Показатель: неизвестный источник данных")
    agg = d.get("aggregation", "count")
    if agg not in ("count", "sum", "avg", "min", "max"):
        _err("Показатель: недопустимая агрегация")
    field = d.get("field")
    if agg != "count" and field not in SOURCES[source][2]:
        _err("Показатель: поле недоступно для агрегации")
    filters = d.get("filters", [])
    if not isinstance(filters, list) or len(filters) > 20:
        _err("Показатель: не более 20 фильтров")
    for f in filters:
        if not isinstance(f, dict) or f.get("field") not in FILTER_FIELDS[source]:
            _err("Показатель: недопустимое поле фильтра")
        if f.get("op", "eq") not in ("eq", "ne", "contains", "gt", "gte", "lt", "lte", "in", "empty"):
            _err("Показатель: недопустимая операция фильтра")
        if not isinstance(f.get("value", ""), (str, int, float, bool, list)):
            _err("Показатель: некорректное значение фильтра")
    period = d.get("period") or {}
    if not isinstance(period, dict):
        _err("Показатель: период должен быть объектом")
    for key in ("from", "to"):
        if period.get(key):
            C.check_date(period[key], "период")
    return d


def _filter_match(value, op, expected):
    if op == "empty":
        return value in (None, "", [])
    if op == "in":
        return value in (expected if isinstance(expected, list) else [expected])
    if op == "contains":
        return str(expected).lower() in str(value or "").lower()
    if op == "eq": return value == expected or str(value) == str(expected)
    if op == "ne": return not _filter_match(value, "eq", expected)
    try:
        a, b = float(value), float(expected)
    except (TypeError, ValueError):
        a, b = str(value or ""), str(expected or "")
    if op == "gt": return a > b
    if op == "gte": return a >= b
    if op == "lt": return a < b
    if op == "lte": return a <= b
    return False


def _metric_rows(db, cur, user, source):
    kind, module, _ = SOURCES[source]
    C.guard(db, cur, user, module, "view")
    rows = db._state_rows(cur, db.rev(cur))[kind]
    policy = C.access_policy(db, cur, user)
    return [o for o in rows if C.object_visible(db, cur, user, kind, o, policy)]


def _metric_compute(db, cur, user, definition):
    definition = _metric_definition(definition)
    if definition.get("savedFilterId"):
        saved = _get_visible(db, cur, user, definition["savedFilterId"], "dashboard_filter")
        if (saved["payload"] or {}).get("source") != definition["source"]:
            _err("Сохранённый фильтр относится к другому источнику показателя")
        definition = dict(definition)
        definition["filters"] = list(definition.get("filters") or []) + list((saved["payload"] or {}).get("filters") or [])
        definition = _metric_definition(definition)
    source = definition["source"]
    rows = _metric_rows(db, cur, user, source)
    period = definition.get("period") or {}
    date_field = {"time": "date", "reports": "ts", "calcs": "ts"}.get(source, "start")
    out = []
    for row in rows:
        value = row.get(date_field)
        if date_field == "ts" and value:
            value = datetime.datetime.fromtimestamp(value / 1000, datetime.timezone.utc).date().isoformat()
        if period.get("from") and (not value or str(value) < period["from"]): continue
        if period.get("to") and (not value or str(value) > period["to"]): continue
        if all(_filter_match(row.get(f["field"]), f.get("op", "eq"), f.get("value")) for f in definition.get("filters", [])):
            out.append(row)
    agg = definition.get("aggregation", "count")
    if agg == "count":
        value = len(out)
    else:
        vals = [float(o[definition["field"]]) for o in out if isinstance(o.get(definition["field"]), (int, float)) and not isinstance(o.get(definition["field"]), bool)]
        value = 0 if not vals and agg == "sum" else (None if not vals else {"sum": sum(vals), "avg": sum(vals)/len(vals), "min": min(vals), "max": max(vals)}[agg])
    return value, len(out)


def metric_preview(db, cur, u, p):
    if p.get("id"):
        row = _get_visible(db, cur, u, p["id"], "dashboard_metric")
        definition = row["payload"]["definition"]
    else:
        C.guard(db, cur, u, "dash", "view")
        definition = p.get("definition")
    value, count = _metric_compute(db, cur, u, definition)
    raw = json.dumps(definition, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return {"value": value, "count": count, "unit": definition.get("unit", ""),
            "definitionHash": hashlib.sha256(raw).hexdigest()[:16], "rev": db.rev(cur)}, None


def builder_set(db, cur, u, p):
    C.guard(db, cur, u, "builder", "edit")
    keys = p.get("keys", [])
    if not isinstance(keys, list) or len(keys) > 100 or len(set(keys)) != len(keys):
        _err("Состав дашборда: до 100 уникальных виджетов")
    for key in keys:
        if key in C.WIDGET_KEYS:
            continue
        match = re.fullmatch(r"metric:([A-Za-z0-9_-]{1,100})", str(key))
        if not match:
            _err("Некорректный состав виджетов")
        _get_visible(db, cur, u, match.group(1), "dashboard_metric")
    settings = db.settings(cur)
    settings["widgets"][u["id"]] = keys
    db.save_settings(cur, settings)
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Изменён состав дашборда", "Дашборд", u["id"], {"keys": keys})
    return True, C.msg("Панель сохранена", "Главный дашборд M00 обновлён")


# ---------------- M01/M02: шаблоны и массовые операции ----------------
def _ids(p, maximum=100):
    ids = p.get("ids")
    if not isinstance(ids, list) or not ids or len(ids) > maximum or any(not isinstance(x, str) or not x for x in ids):
        _err("ids: от 1 до %d идентификаторов" % maximum)
    if len(set(ids)) != len(ids):
        _err("ids содержит повторы")
    return ids


def project_template_apply(db, cur, u, p):
    tpl = _get_visible(db, cur, u, C.api_str(p, "templateId", required=True, maxlen=100), "project_template")
    C.guard(db, cur, u, "portfolio", "create")
    data = dict(p)
    data["template"] = "none"
    project, _ = C._project_create_core(db, cur, u, data)
    start = C.parseD(project["start"])
    made = []
    prev = None
    for index, spec in enumerate(tpl["payload"].get("tasks", [])):
        a = start + datetime.timedelta(days=int(spec.get("startOffset", 0)))
        b = start + datetime.timedelta(days=int(spec.get("endOffset", spec.get("startOffset", 0))))
        if b < a: _err("Шаблон: окончание задачи раньше начала (строка %d)" % (index + 1))
        task_data = {
            "title": spec["title"], "projectId": project["id"], "start": a.isoformat(), "end": b.isoformat(),
            "assignee": spec.get("assignee") or project["pm"], "priority": spec.get("priority") or "Средний",
            "planHours": spec.get("planHours", 0), "type": spec.get("type", "task"),
            "desc": spec.get("desc", ""), "deps": [{"id": prev, "type": "FS", "lag": 0}] if prev and spec.get("chain", True) else [],
            "initialStatus": "Черновик",
        }
        task, _ = C._task_create_core(db, cur, u, task_data)
        made.append(task); prev = task["id"]
    db.audit(cur, "BUSINESS", "info", u["id"], "portfolio", "Проект создан по пользовательскому шаблону",
             "Проект", project["id"], {"templateId": tpl["id"], "tasks": len(made)})
    return {"project": project, "tasks": made}, C.msg("Проект создан по шаблону", "%s · задач: %d" % (project["code"], len(made)))


def project_bulk(db, cur, u, p):
    ids = _ids(p)
    action = p.get("action")
    if action not in ("status", "archive", "update"):
        _err("Массовая операция проекта: status, archive или update")
    changed = []
    for pid in ids:
        pr = C.get_req(db, cur, "project", pid)
        if action == "archive":
            obj, _ = C._project_delete_core(db, cur, u, {"id": pid})
        elif action == "status":
            obj, _ = C._project_status_core(db, cur, u, {"id": pid, "to": p.get("to")})
        else:
            data = {k: p[k] for k in ("cat", "pm", "desc") if k in p}
            if not data: _err("Нет полей для массового изменения")
            data["id"] = pid
            obj, _ = C._project_update_core(db, cur, u, data)
        changed.append(obj)
    return {"count": len(changed), "ids": ids}, C.msg("Массовая операция выполнена", "Проектов: %d" % len(changed))


def task_bulk(db, cur, u, p):
    ids = _ids(p)
    action = p.get("action")
    if action not in ("status", "update", "delete"):
        _err("Массовая операция задачи: status, update или delete")
    for tid in ids:
        task = C.get_req(db, cur, "task", tid)
        if action == "status":
            task_status_wip(db, cur, u, {"id": tid, "to": p.get("to"), "result": p.get("result", ""), "blockReason": p.get("blockReason", "")})
        elif action == "delete":
            C._task_delete_core(db, cur, u, {"id": tid})
        else:
            allowed = ("assignee", "priority", "start", "end", "planHours")
            data = {k: task.get(k) for k in ("title", "projectId", "start", "end", "assignee", "priority", "type", "planHours", "parent", "deps", "desc")}
            updates = {k: p[k] for k in allowed if k in p}
            if not updates: _err("Нет полей для массового изменения")
            data.update(updates); data["id"] = tid
            C._task_update_core(db, cur, u, data)
    return {"count": len(ids), "ids": ids}, C.msg("Массовая операция выполнена", "Задач: %d" % len(ids))


def _check_wip_limit(db, cur, u, task_id, old_status):
    task = C.get_req(db, cur, "task", task_id)
    if task["status"] == old_status: return
    cur.execute("SELECT * FROM domain_records WHERE kind='kanban_config' AND owner_id=%s AND (project_id=%s OR project_id IS NULL)", (u["id"], task["projectId"]))
    for config in cur.fetchall():
        for column in (config["payload"] or {}).get("columns") or []:
            limit = int(column.get("wip") or 0)
            statuses = [column["status"]] if column.get("status") else (C.KB_COLS.get(column.get("key")) or {}).get("sts") or []
            if not limit or task["status"] not in statuses: continue
            cur.execute("SELECT COUNT(*) AS n FROM tasks WHERE project_id=%s AND status=ANY(%s) AND id<>%s",
                        (task["projectId"], statuses, task_id))
            if cur.fetchone()["n"] >= limit:
                _err("Колонка «%s» уже содержит максимум задач: %d" % (task["status"], limit),
                     "WIP-лимит колонки", "WIP_LIMIT", 409)


def task_status_wip(db, cur, u, p):
    old = C.get_req(db, cur, "task", C.api_str(p, "id", required=True, maxlen=100))
    old_status = old["status"]
    result = C._task_status_core(db, cur, u, p)
    _check_wip_limit(db, cur, u, old["id"], old_status)
    return result


def kanban_move_wip(db, cur, u, p):
    old = C.get_req(db, cur, "task", C.api_str(p, "id", required=True, maxlen=100))
    old_status = old["status"]
    result = C._kanban_move_core(db, cur, u, p)
    _check_wip_limit(db, cur, u, old["id"], old_status)
    return result


# ---------------- M04: контекстные KPI графика ----------------
def gantt_summary(db, cur, u, p):
    pr = C.get_req(db, cur, "project", C.api_str(p, "projectId", required=True, maxlen=100))
    C.guard(db, cur, u, "gantt", "view", pr)
    critical = C.gantt_critical_path(db, cur, pr["id"])
    tasks = [t for t in db._state_rows(cur, db.rev(cur))["task"] if t.get("projectId") == pr["id"] and t.get("status") != "Отменена"]
    times = [x for x in db._state_rows(cur, db.rev(cur))["time"] if x.get("projectId") == pr["id"] and x.get("status") != "Отклонена"]
    today = C.dISO(C.today())
    overdue = [t for t in tasks if t.get("end") and t["end"] < today and t["status"] not in C.DONE_ST]
    plan = sum(float(t.get("planHours") or 0) for t in tasks)
    actual = sum(float(x.get("hours") or 0) for x in times)
    weighted = sum((100 if t["status"] in C.DONE_ST else float(t.get("progress") or 0)) * (float(t.get("planHours")) or 1) for t in tasks)
    weight = sum(float(t.get("planHours")) or 1 for t in tasks)
    return {"critical": critical, "kpi": {"tasks": len(tasks), "overdue": len(overdue),
            "milestones": sum(t.get("type") == "milestone" for t in tasks),
            "progress": round(weighted / weight) if weight else 0, "planHours": plan,
            "actualHours": actual, "hoursVariance": actual - plan},
            "project": {"id": pr["id"], "code": pr["code"], "name": pr["name"]}}, None


# ---------------- M05: ресурсное и сценарное планирование ----------------
def _period(p, default_days=14):
    start = p.get("from") or C.dISO(C.today())
    end = p.get("to") or C.dISO(C.parseD(start) + datetime.timedelta(days=default_days - 1))
    C.check_date(start); C.check_date(end)
    if end < start or (C.parseD(end) - C.parseD(start)).days > 92:
        _err("Период ресурсного плана: не более 93 дней, окончание не раньше начала")
    return start, end


def _task_workdays(task, workdays):
    start, end = C.parseD(task["start"]), C.parseD(task["end"])
    return max(sum(1 for n in range((end - start).days + 1)
                   if (start + datetime.timedelta(days=n)).weekday() in workdays), 1)


def _resource_plan_data(db, cur, u, p):
    start, end = _period(p)
    C.guard(db, cur, u, "resources", "view")
    cur.execute("SELECT * FROM users WHERE NOT blocked ORDER BY name")
    users = cur.fetchall()
    all_tasks = db._state_rows(cur, db.rev(cur))["task"]
    policy = C.access_policy(db, cur, u)
    tasks = [t for t in all_tasks if C.object_visible(db, cur, u, "task", t, policy) and t.get("status") not in C.DONE_ST + ["Отменена"] and t.get("type") != "milestone"]
    cur.execute("SELECT * FROM domain_records WHERE kind='work_calendar'")
    calendars = {r["payload"].get("userId"): r["payload"] for r in cur.fetchall()}
    days = []
    day = C.parseD(start)
    while day <= C.parseD(end):
        days.append(day); day += datetime.timedelta(days=1)
    matrix = []
    conflicts = []
    for usr in users:
        cal = calendars.get(usr["id"], {})
        cap = float(cal.get("dailyHours") or usr["capacity"] or 8)
        workdays = set(cal.get("workdays") or [0, 1, 2, 3, 4])
        cells = []
        for day in days:
            iso = day.isoformat()
            absence = next((a for a in (usr["absences"] or []) if a.get("from") <= iso <= a.get("to")), None)
            assigned = [t for t in tasks if t.get("assignee") == usr["id"] and t.get("start") <= iso <= t.get("end")]
            loaded = assigned if day.weekday() in workdays else []
            hours = sum(float(t.get("planHours") or 0) / _task_workdays(t, workdays) for t in loaded)
            available = 0 if absence or day.weekday() not in workdays else cap
            pct = round(100 * hours / available) if available else (100 if hours else 0)
            cells.append({"date": iso, "hours": round(hours, 2), "available": available,
                          "pct": pct, "tasks": [t["id"] for t in assigned],
                          "absence": absence.get("reason") if absence else None})
            if len(assigned) > 1 and hours > available:
                conflicts.append({"userId": usr["id"], "date": iso, "type": "Перегрузка",
                                  "taskIds": [t["id"] for t in assigned], "hours": round(hours, 2), "available": available})
        work_cells = [x for x in cells if x["available"]]
        matrix.append({"userId": usr["id"], "name": usr["name"], "position": usr["position"],
                       "capacity": cap, "cells": cells,
                       "averageLoad": round(sum(x["pct"] for x in work_cells) / len(work_cells)) if work_cells else 0,
                       "peakLoad": max([x["pct"] for x in cells] or [0])})
    return {"from": start, "to": end, "days": [d.isoformat() for d in days], "matrix": matrix, "conflicts": conflicts}


def resource_plan(db, cur, u, p):
    data = _resource_plan_data(db, cur, u, p)
    data["scenarios"] = [_row_obj(r) for r in _visible_kind_rows(db, cur, u, "resource_scenario")]
    data["forecast"] = [{"userId": row["userId"], "averageLoad": row["averageLoad"],
                         "risk": "Перегрузка" if row["peakLoad"] > 100 else ("Высокая загрузка" if row["peakLoad"] >= 85 else "Норма")}
                        for row in data["matrix"]]
    return data, None


def resource_conflicts(db, cur, u, p):
    return _resource_plan_data(db, cur, u, p)["conflicts"], None


def resource_assign(db, cur, u, p):
    task = C.get_req(db, cur, "task", C.api_str(p, "taskId", required=True, maxlen=100))
    C.guard(db, cur, u, "tasks", "edit", task)
    assignee = C.api_str(p, "userId", required=True, maxlen=100)
    if not p.get("allowOverload"):
        data = _resource_plan_data(db, cur, u, {"from": task["start"], "to": task["end"]})
        cur.execute("SELECT payload FROM domain_records WHERE kind='work_calendar' AND payload->>'userId'=%s ORDER BY updated_at DESC LIMIT 1", (assignee,))
        calendar_row = cur.fetchone(); workdays = set(((calendar_row or {}).get("payload") or {}).get("workdays") or [0, 1, 2, 3, 4])
        share = float(task.get("planHours") or 0) / _task_workdays(task, workdays)
        busy = []
        for row in data["matrix"]:
            if row["userId"] != assignee: continue
            for cell in row["cells"]:
                already = task["id"] in cell["tasks"]
                addition = share if C.parseD(cell["date"]).weekday() in workdays else 0
                base = cell["hours"] - (addition if already else 0)
                proposed = base + addition
                if proposed > cell["available"] + 1e-9 and proposed > cell["hours"] + 1e-9:
                    busy.append(cell)
        if busy:
            _err("Назначение создаёт перегрузку в %d дн. Измените сроки/трудоёмкость или подтвердите перегрузку явно." % len(busy),
                 "Конфликт ресурсов", "RESOURCE_OVERLOAD", 409)
    data = {k: task.get(k) for k in ("title", "projectId", "start", "end", "priority", "type", "planHours", "parent", "deps", "desc")}
    data.update({"id": task["id"], "assignee": assignee})
    result, _ = C._task_update_core(db, cur, u, data)
    return result, C.msg("Исполнитель назначен", "%s · ресурсный контроль выполнен" % task["code"])


# ---------------- M06: проектные и непроектные трудозатраты ----------------
def _daily_time_check(db, cur, user_id, date, added, exclude_id=None, comment=""):
    query = "SELECT COALESCE(SUM(hours),0) AS total FROM time_entries WHERE user_id=%s AND date=%s AND status<>'Отклонена'"
    args = [user_id, date]
    if exclude_id:
        query += " AND id<>%s"; args.append(exclude_id)
    cur.execute(query, args)
    total = float(cur.fetchone()["total"] or 0) + float(added)
    cur.execute("SELECT capacity FROM users WHERE id=%s", (user_id,))
    row = cur.fetchone()
    capacity = float(row["capacity"] if row else 8)
    return total, capacity


def time_create(db, cur, u, p):
    C.req(p, "date", "hours", "act")
    C.check_date(p["date"])
    hours = C.api_num(p, "hours", lo=0.001, hi=12, label="Часы")
    if p["date"] > C.dISO(C.today()): _err("Нельзя списывать часы на будущую дату")
    comment = C.api_str(p, "comment", "", 500)
    act = C.api_str(p, "act", required=True, maxlen=200)
    task_id = p.get("taskId")
    project_id = None
    task = None
    if task_id:
        task = C.get_req(db, cur, "task", task_id)
        project_id = task["projectId"]
        if p.get("projectId") and p["projectId"] != project_id:
            _err("Проект записи должен совпадать с проектом задачи")
        C.guard(db, cur, u, "time", "create", {"projectId": project_id, "userId": u["id"]})
        if not C.task_participant(task, u["id"]) and u["role"] not in ("admin", "head"):
            raise C.PermError("time", "create", u["role"])
    else:
        if p.get("projectId"):
            _err("Для проектной записи укажите задачу; для непроектной активности проект не выбирается")
        C.guard(db, cur, u, "time", "create", {"userId": u["id"]})
    total, capacity = _daily_time_check(db, cur, u["id"], p["date"], hours, comment=comment)
    entry = dict(id=C.uid("te"), userId=u["id"], taskId=task["id"] if task else None,
                 projectId=project_id, date=p["date"], hours=hours, act=act,
                 comment=comment, status="Черновик", approvedBy=None)
    db.save_ent(cur, "time", entry)
    db.audit(cur, "BUSINESS", "info", u["id"], "time", "Списаны непроектные трудозатраты" if not task else "Списаны трудозатраты",
             "Трудозатраты", entry["id"], {"hours": hours, "task": task["code"] if task else None,
                                         "date": p["date"], "nonProject": not bool(task)})
    target = task["code"] if task else "непроектную активность"
    tone = "warn" if total > capacity else "ok"
    return entry, C.msg("%s ч записано на %s" % (hours, target),
                        "Итого за день: %.1f ч%s" % (total, " · превышение нормы зафиксировано" if total > capacity else ""), tone)


def time_update(db, cur, u, p):
    entry = C.get_req(db, cur, "time", C.api_str(p, "id", required=True, maxlen=100))
    C.guard(db, cur, u, "time", "edit", entry)
    if entry["status"] != "Черновик": _err("Изменять можно только записи в статусе «Черновик»")
    if entry["userId"] != u["id"]: raise C.PermError("time", "edit", u["role"])
    date = p.get("date", entry["date"]); C.check_date(date)
    if date > C.dISO(C.today()): _err("Нельзя списывать часы на будущую дату")
    hours = C.api_num(p, "hours", default=entry["hours"], lo=0.001, hi=12, label="Часы")
    comment = C.api_str(p, "comment", entry.get("comment") or "", 500)
    task_id = p.get("taskId", entry.get("taskId"))
    task = None
    if task_id:
        task = C.get_req(db, cur, "task", task_id)
        C.guard(db, cur, u, "time", "create", {"projectId": task["projectId"], "userId": u["id"]})
        if not C.task_participant(task, u["id"]) and u["role"] not in ("admin", "head"):
            raise C.PermError("time", "edit", u["role"])
    elif p.get("projectId"):
        _err("Непроектная запись не может быть связана с проектом без задачи")
    total, capacity = _daily_time_check(db, cur, u["id"], date, hours, entry["id"], comment)
    entry.update(date=date, hours=hours, comment=comment, taskId=task["id"] if task else None,
                 projectId=task["projectId"] if task else None)
    if p.get("act") is not None: entry["act"] = C.api_str(p, "act", required=True, maxlen=200)
    db.save_ent(cur, "time", entry)
    db.audit(cur, "AUDIT", "info", u["id"], "time", "Запись трудозатрат изменена", "Трудозатраты", entry["id"],
             {"hours": hours, "nonProject": not bool(task), "dailyTotal": total})
    return entry, C.msg("Запись обновлена", "Итого за день: %.1f ч" % total, "warn" if total > capacity else "ok")


def time_import(db, cur, u, p):
    C.guard(db, cur, u, "time", "create", {"userId": u["id"]})
    rows = p.get("rows")
    if isinstance(rows, str):
        try:
            rows = list(csv.DictReader(io.StringIO(rows), delimiter=p.get("delimiter") or ";"))
        except Exception:
            _err("Не удалось разобрать CSV трудозатрат")
    if not isinstance(rows, list) or not rows or len(rows) > 500:
        _err("Импорт: передайте от 1 до 500 строк")
    made = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict): _err("Импорт: строка %d не является объектом" % (index + 1))
        data = {"date": row.get("date") or row.get("Дата"), "hours": row.get("hours") or row.get("Часы"),
                "taskId": row.get("taskId") or row.get("Задача") or None,
                "act": row.get("act") or row.get("Вид деятельности"),
                "comment": row.get("comment") or row.get("Комментарий") or "Импорт CSV"}
        try:
            entry, _ = time_create(db, cur, u, data)
        except C.RpcError as exc:
            _err("Строка %d: %s" % (index + 1, exc), "Импорт отменён — изменения откатаны", "IMPORT_ROW")
        made.append(entry)
    db.audit(cur, "INTEGRATION", "info", u["id"], "time", "Импорт трудозатрат завершён", "Трудозатраты", "",
             {"rows": len(made), "nonProject": sum(not x["taskId"] for x in made)})
    return {"count": len(made), "ids": [x["id"] for x in made]}, C.msg("Импорт завершён", "Добавлено записей: %d" % len(made))


def time_export(db, cur, u, p):
    C.guard(db, cur, u, "time", "export")
    start, end = _period(p, 31)
    rows = _metric_rows(db, cur, u, "time")
    rows = [x for x in rows if start <= x["date"] <= end]
    buf = io.StringIO(); writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Дата", "Сотрудник", "Проект", "Задача", "Вид деятельности", "Часы", "Статус", "Комментарий"])
    for x in rows:
        writer.writerow([x["date"], x.get("userId"), x.get("projectId") or "Непроектная активность",
                         x.get("taskId") or "", x["act"], x["hours"], x["status"], x.get("comment") or ""])
    db.audit(cur, "INTEGRATION", "info", u["id"], "time", "Экспорт трудозатрат", "Трудозатраты", "",
             {"from": start, "to": end, "rows": len(rows)})
    return {"fileName": "trudozatraty_%s_%s.csv" % (start, end), "content": "﻿" + buf.getvalue(), "count": len(rows)}, None


# ---------------- M07: самостоятельные отклонения и корректирующие действия ----------------
def control_deviation_status(db, cur, u, p):
    row = _get_visible(db, cur, u, C.api_str(p, "id", required=True, maxlen=100))
    kind = row["kind"]
    if kind not in STATUS_FLOW: _err("Для этой записи workflow не предусмотрен")
    _guard_record(db, cur, u, row, "edit")
    to = p.get("to")
    if to not in STATUS_FLOW[kind].get(row["status"], []):
        _err("Переход «%s» → «%s» запрещён" % (row["status"], to), "Недопустимый переход")
    note = C.api_str(p, "note", "", 2000).strip()
    if to in ("Закрыто", "Выполнено", "Проверено", "Отклонено") and len(note) < 5:
        _err("Для завершения укажите результат/основание (не менее 5 символов)")
    payload = dict(row["payload"] or {})
    history = list(payload.get("history") or [])
    history.append({"ts": C.now_ms(), "by": u["id"], "from": row["status"], "to": to, "note": note})
    payload["history"] = history[-100:]
    if to in ("Закрыто", "Проверено"): payload["closedAt"] = C.now_ms(); payload["closedBy"] = u["id"]
    saved = _save_row(db, cur, u, kind, row["title"], to, payload, row["project_id"], row["owner_id"], row["id"])
    if row["owner_id"] and row["owner_id"] != u["id"]:
        C.notify(db, cur, row["owner_id"], "control.status", "Статус: %s" % row["title"],
                 "%s → %s · %s" % (row["status"], to, note), "Отклонение" if kind == "control_deviation" else "Мероприятие", row["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "control", "Изменён статус контрольного объекта", kind, row["id"],
             {"from": row["status"], "to": to, "note": note})
    return _row_obj(saved), C.msg("Статус изменён", "%s → %s" % (row["status"], to))


def control_summary(db, cur, u, p):
    C.guard(db, cur, u, "control", "view")
    result = {}
    for kind in ("control_deviation", "corrective_action", "control_milestone", "rd_stage"):
        result[KINDS[kind]["key"]] = [_row_obj(r) for r in _visible_kind_rows(db, cur, u, kind)]
    deviations = result["deviationRecords"]
    result["kpi"] = {"openDeviations": sum(x["status"] not in ("Закрыто", "Отклонено") for x in deviations),
                     "critical": sum(x["status"] not in ("Закрыто", "Отклонено") and x["payload"].get("severity") == "Критическая" for x in deviations),
                     "actionsOpen": sum(x["status"] not in ("Проверено", "Отменено") for x in result["correctiveActions"]),
                     "overdue": sum(bool(x["payload"].get("due")) and x["payload"]["due"] < C.dISO(C.today()) and x["status"] not in ("Закрыто", "Отклонено") for x in deviations)}
    cur.execute("SELECT COUNT(*) AS n FROM docs WHERE status='На согласовании'")
    result["kpi"]["docsPending"] = cur.fetchone()["n"]
    return result, None


def control_cycle(db, cur):
    """Эскалация просроченных отклонений; вызывается общим планировщиком."""
    today = C.dISO(C.today()); delivered = 0
    cur.execute("SELECT * FROM domain_records WHERE kind='control_deviation' AND status NOT IN ('Закрыто','Отклонено')")
    for row in cur.fetchall():
        due = (row["payload"] or {}).get("due")
        if not due or due >= today or not row["owner_id"]: continue
        if C.notify(db, cur, row["owner_id"], "control.overdue", "Просрочено отклонение: %s" % row["title"],
                    "Срок %s · критичность %s" % (C._fd(due), (row["payload"] or {}).get("severity", "Средняя")),
                    "Отклонение", row["id"], dedupe="control.overdue:%s:%s" % (row["id"], today)):
            delivered += 1
        if (row["payload"] or {}).get("severity") in ("Высокая", "Критическая"):
            cur.execute("SELECT id FROM users WHERE role IN ('admin','head') AND NOT blocked")
            for target in cur.fetchall():
                if C.notify(db, cur, target["id"], "control.escalation", "Эскалация отклонения: %s" % row["title"],
                            "Просрочка с %s · владелец %s" % (C._fd(due), row["owner_id"]), "Отклонение", row["id"],
                            dedupe="control.escalation:%s:%s:%s" % (row["id"], target["id"], today)):
                    delivered += 1
    return delivered


# ---------------- M09: маршруты согласования ----------------
def _doc_route_row(cur, doc_id, active_only=False):
    sql = "SELECT * FROM domain_records WHERE kind='doc_route' AND payload->>'docId'=%s"
    if active_only: sql += " AND status='На согласовании'"
    sql += " ORDER BY created_at DESC LIMIT 1"
    cur.execute(sql, (doc_id,)); return cur.fetchone()


def doc_route_get(db, cur, u, p):
    doc = C.get_req(db, cur, "doc", C.api_str(p, "docId", required=True, maxlen=100))
    C.guard(db, cur, u, "docs", "view", doc)
    cur.execute("SELECT * FROM domain_records WHERE kind='doc_route' AND payload->>'docId'=%s ORDER BY created_at DESC", (doc["id"],))
    return {"docId": doc["id"], "routes": [_row_obj(r) for r in cur.fetchall()]}, None


def doc_route_start(db, cur, u, p):
    doc = C.get_req(db, cur, "doc", C.api_str(p, "docId", required=True, maxlen=100))
    C.guard(db, cur, u, "docs", "edit", doc)
    if doc["status"] not in ("Черновик", "На согласовании"):
        _err("Маршрут можно запустить для черновика или документа на согласовании")
    if _doc_route_row(cur, doc["id"], True): _err("Активный маршрут уже существует", "Маршрут уже запущен", "ROUTE_ACTIVE", 409)
    if not any(v.get("stored") for v in doc.get("versions") or []):
        _err("Сначала загрузите файл актуальной версии документа", "Файл документа не зарегистрирован", "FILE_REQUIRED", 409)
    steps = p.get("steps")
    if not isinstance(steps, list) or not steps or len(steps) > 20:
        _err("Маршрут: от 1 до 20 последовательных согласующих")
    user_ids = [x.get("userId") if isinstance(x, dict) else x for x in steps]
    if any(not isinstance(x, str) or not x for x in user_ids) or len(set(user_ids)) != len(user_ids):
        _err("Согласующие должны быть уникальными пользователями")
    if doc.get("author") in user_ids:
        _err("Автор не может входить в маршрут согласования собственного документа", "Разделение обязанностей", "SELF_APPROVAL", 403)
    cur.execute("SELECT id FROM users WHERE id=ANY(%s) AND NOT blocked", (user_ids,))
    if {r["id"] for r in cur.fetchall()} != set(user_ids): _err("Согласующий не найден или заблокирован")
    route_steps = [{"userId": uid, "status": "Ожидает" if i else "Текущий", "comment": "", "decidedAt": None}
                   for i, uid in enumerate(user_ids)]
    payload = {"docId": doc["id"], "steps": route_steps, "current": 0,
               "history": [{"ts": C.now_ms(), "by": u["id"], "action": "start"}]}
    row = _save_row(db, cur, u, "doc_route", "Маршрут: %s" % doc["title"], "На согласовании",
                    payload, doc["projectId"], doc["author"] or u["id"])
    doc["status"] = "На согласовании"; db.save_ent(cur, "doc", doc)
    C.notify(db, cur, user_ids[0], "doc.approval", "Согласование: %s" % doc["title"],
             "%s · шаг 1/%d · %s" % (doc["code"], len(user_ids), u["name"]), "Документ", doc["id"],
             dedupe="doc.route.step:%s:0" % row["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "docs", "Запущен маршрут согласования", "Документ", doc["id"],
             {"routeId": row["id"], "steps": user_ids})
    return _row_obj(row), C.msg("Маршрут согласования запущен", "Шагов: %d" % len(steps))


def doc_route_decide(db, cur, u, p):
    rid = p.get("routeId")
    row = _get(cur, rid) if rid else _doc_route_row(cur, C.api_str(p, "docId", required=True, maxlen=100), True)
    if not row or row["kind"] != "doc_route": _err("Активный маршрут не найден", "Объект не найден", "NOT_FOUND", 404)
    if not _visible(db, cur, u, row): raise C.PermError("docs", "view", u["role"])
    if row["status"] != "На согласовании": _err("Маршрут уже завершён")
    doc = C.get_req(db, cur, "doc", row["payload"]["docId"])
    payload = dict(row["payload"]); current = int(payload.get("current", 0)); steps = list(payload["steps"])
    step = dict(steps[current])
    if step["userId"] != u["id"]: raise C.PermError("docs", "approve", u["role"])
    if doc.get("author") == u["id"]: _err("Автор не может согласовать собственный документ", "Разделение обязанностей", "SELF_APPROVAL", 403)
    decision = p.get("decision")
    if decision not in ("approve", "reject"): _err("decision: approve или reject")
    comment = C.api_str(p, "comment", "", 2000).strip()
    if decision == "reject" and len(comment) < 5: _err("При возврате укажите замечание (не менее 5 символов)")
    step.update(status="Согласовано" if decision == "approve" else "Возвращено", comment=comment, decidedAt=C.now_ms())
    steps[current] = step
    history = list(payload.get("history") or []) + [{"ts": C.now_ms(), "by": u["id"], "step": current, "decision": decision, "comment": comment}]
    if decision == "reject":
        status = "Возвращён"; doc["status"] = "Черновик"; next_user = None
    elif current + 1 < len(steps):
        status = "На согласовании"; current += 1
        steps[current] = dict(steps[current], status="Текущий"); next_user = steps[current]["userId"]
    else:
        status = "Согласован"; doc["status"] = "Утверждён"; next_user = None
    payload.update(steps=steps, current=current, history=history[-200:])
    saved = _save_row(db, cur, u, "doc_route", row["title"], status, payload, row["project_id"], row["owner_id"], row["id"])
    db.save_ent(cur, "doc", doc)
    if next_user:
        C.notify(db, cur, next_user, "doc.approval", "Согласование: %s" % doc["title"],
                 "%s · шаг %d/%d" % (doc["code"], current + 1, len(steps)), "Документ", doc["id"],
                 dedupe="doc.route.step:%s:%d" % (row["id"], current))
    if doc.get("author") and doc["author"] != u["id"]:
        C.notify(db, cur, doc["author"], "doc.approved" if status == "Согласован" else "doc.rework",
                 "Документ: %s" % status, "%s · %s" % (doc["code"], comment), "Документ", doc["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "docs", "Решение по маршруту согласования", "Документ", doc["id"],
             {"routeId": row["id"], "step": current, "decision": decision, "status": status})
    return _row_obj(saved), C.msg("Решение сохранено", status)


def doc_route_cancel(db, cur, u, p):
    row = _get_visible(db, cur, u, C.api_str(p, "routeId", required=True, maxlen=100), "doc_route")
    doc = C.get_req(db, cur, "doc", row["payload"]["docId"])
    C.guard(db, cur, u, "docs", "edit", doc)
    if u["role"] not in ("admin", "head") and doc.get("author") != u["id"]: raise C.PermError("docs", "edit", u["role"])
    if row["status"] != "На согласовании": _err("Завершённый маршрут нельзя отменить")
    reason = C.api_str(p, "reason", required=True, maxlen=1000)
    payload = dict(row["payload"]); payload["cancelReason"] = reason
    saved = _save_row(db, cur, u, "doc_route", row["title"], "Отменён", payload, row["project_id"], row["owner_id"], row["id"])
    doc["status"] = "Черновик"; db.save_ent(cur, "doc", doc)
    db.audit(cur, "AUDIT", "warning", u["id"], "docs", "Маршрут согласования отменён", "Документ", doc["id"], {"reason": reason})
    return _row_obj(saved), C.msg("Маршрут отменён", "Документ возвращён в черновики")


def _doc_status_guarded(db, cur, u, p):
    doc_id = p.get("id")
    # Обязательный файл относится к новому маршруту doc.route.start. Прежний прямой
    # workflow сохраняет совместимость; ручной обход именно активного маршрута запрещён.
    if doc_id and _doc_route_row(cur, doc_id, True):
        _err("Документ находится в маршруте: решение принимает текущий согласующий через doc.route.decide",
             "Используйте маршрут согласования", "ROUTE_ACTIVE", 409)
    return C._doc_status_core(db, cur, u, p)


def _doc_version_guarded(db, cur, u, p):
    if p.get("id") and _doc_route_row(cur, p["id"], True):
        _err("Сначала завершите или отмените активный маршрут", "Новая версия заблокирована", "ROUTE_ACTIVE", 409)
    return C._doc_version_core(db, cur, u, p)


# ---------------- M10: модели и управляемые исходные данные ----------------
def calc_model_catalog(db, cur, u, p):
    C.guard(db, cur, u, "calcs", "view")
    models = []
    for key, model in C.CALC_MODELS.items():
        models.append({"key": key, "name": model["name"], "version": model["ver"],
                       "category": model.get("cat", ""), "description": model.get("desc", ""),
                       "inputs": [{"key": x[0], "name": x[1], "min": x[2], "max": x[3]} for x in model["inputs"]],
                       "engine": "built-in", "excelExchange": "csv"})
    return {"models": models, "engines": [{"id": "built-in", "name": "Встроенное расчётное ядро"},
                                           {"id": "csv", "name": "Обмен исходными данными с Excel (CSV)"}]}, None


def calc_input_apply(db, cur, u, p):
    row = _get_visible(db, cur, u, C.api_str(p, "inputSetId", required=True, maxlen=100), "calc_input_set")
    data = dict(p); data.update(model=row["payload"]["model"], inputs=row["payload"]["inputs"])
    data.setdefault("projectId", row["project_id"])
    data.setdefault("title", row["title"])
    result, message = C._calc_run_core(db, cur, u, data)
    db.audit(cur, "INTEGRATION", "info", u["id"], "calcs", "Расчёт запущен из набора исходных данных", "Расчёт", result["id"],
             {"inputSetId": row["id"], "inputSetRevision": row["revision"]})
    result["inputSetId"] = row["id"]
    return result, message


def calc_input_export(db, cur, u, p):
    row = _get_visible(db, cur, u, C.api_str(p, "inputSetId", required=True, maxlen=100), "calc_input_set")
    C.guard(db, cur, u, "calcs", "export", {"projectId": row["project_id"]})
    buf = io.StringIO(); writer = csv.writer(buf, delimiter=";")
    writer.writerow(["model", "version", "parameter", "value"])
    model = C.CALC_MODELS[row["payload"]["model"]]
    for key, name, _lo, _hi in model["inputs"]:
        writer.writerow([row["payload"]["model"], model["ver"], key, row["payload"]["inputs"].get(key)])
    return {"fileName": "calc_inputs_%s.csv" % row["id"], "content": "﻿" + buf.getvalue()}, None


# ---------------- M12: события, перенос, конфликты и обмен ----------------
def _cal_data(db, cur, u, p, existing=None):
    date = p.get("date", existing["date"] if existing else None)
    C.req({"date": date, "title": p.get("title", existing["title"] if existing else None)}, "date", "title")
    C.check_date(date)
    time_value = p.get("time", existing.get("time") if existing else "")
    if time_value: time_value = C.check_time(time_value)
    duration = C.api_int(p, "durationMin", default=(existing.get("durationMin") or 60) if existing else 60,
                         lo=1, hi=1440, label="Длительность, минут")
    participants = p.get("participants", existing.get("participants") if existing else [u["id"]])
    if not isinstance(participants, list) or not participants or len(participants) > 100:
        _err("Участники: список от 1 до 100 пользователей")
    participants = list(dict.fromkeys(participants))
    cur.execute("SELECT id FROM users WHERE id=ANY(%s) AND NOT blocked", (participants,))
    if {r["id"] for r in cur.fetchall()} != set(participants): _err("Участник события не найден или заблокирован")
    project_id = p.get("projectId", existing.get("projectId") if existing else None)
    _validate_project(db, cur, u, project_id)
    return {"title": C.api_str(p, "title", existing["title"] if existing else "", 300, "Название", True).strip(),
            "date": date, "time": time_value, "durationMin": duration, "projectId": project_id,
            "type": "Событие", "participants": participants,
            "note": C.api_str(p, "note", existing.get("note") if existing else "", 1000)}


def _minutes(value):
    if not value: return None
    hh, mm = value.split(":"); return int(hh) * 60 + int(mm)


def _calendar_conflicts_cur(cur, event, exclude_id=None):
    if not event.get("time"): return []
    cur.execute("SELECT * FROM cal_events WHERE date=%s AND id<>%s", (event["date"], exclude_id or ""))
    start = _minutes(event["time"]); end = start + int(event.get("durationMin") or 60)
    people = set(event.get("participants") or [])
    out = []
    for row in cur.fetchall():
        if not row["mtime"]: continue
        other_start = _minutes(row["mtime"]); other_end = other_start + int(row["duration_min"] or 60)
        common = sorted(people & set(row["participants"] or []))
        if common and start < other_end and other_start < end:
            out.append({"id": row["id"], "title": row["title"], "date": row["date"], "time": row["mtime"],
                        "durationMin": row["duration_min"] or 60, "participants": common})
    return out


def _cal_check(cur, event, p, exclude_id=None):
    conflicts = _calendar_conflicts_cur(cur, event, exclude_id)
    if conflicts and not p.get("allowConflicts"):
        names = ", ".join("%s %s" % (x["time"], x["title"]) for x in conflicts[:3])
        _err("Пересечение по участникам: %s. Измените время или явно подтвердите разрешение конфликта." % names,
             "Конфликт календаря", "CALENDAR_CONFLICT", 409)
    if conflicts and len(C.api_str(p, "resolution", "", 500).strip()) < 5:
        _err("Для сохранения пересекающегося события укажите resolution — основание разрешения конфликта")
    return conflicts


def calendar_create(db, cur, u, p):
    event = _cal_data(db, cur, u, p)
    C.guard(db, cur, u, "calendar", "create", {"participants": event["participants"], "projectId": event["projectId"]})
    conflicts = _cal_check(cur, event, p)
    event["id"] = C.uid("ce"); db.save_ent(cur, "calEvent", event)
    C.reminders_set(db, cur, "calEvent", event, event["participants"], C.DEFAULT_REMINDERS, u["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "calendar", "Создано событие календаря", "Событие", event["id"],
             {"title": event["title"], "conflictsAllowed": len(conflicts), "resolution": p.get("resolution", "")})
    return event, C.msg("Событие добавлено", "Конфликтов: %d · напоминания установлены" % len(conflicts), "warn" if conflicts else "ok")


def calendar_update(db, cur, u, p):
    old = C.get_req(db, cur, "calEvent", C.api_str(p, "id", required=True, maxlen=100))
    C.guard(db, cur, u, "calendar", "edit", old)
    event = _cal_data(db, cur, u, p, old); event["id"] = old["id"]
    conflicts = _cal_check(cur, event, p, old["id"])
    moved = (old["date"], old.get("time"), old.get("durationMin")) != (event["date"], event["time"], event["durationMin"])
    db.save_ent(cur, "calEvent", event)
    C.reminders_set(db, cur, "calEvent", event, event["participants"], C.DEFAULT_REMINDERS, u["id"])
    if moved:
        C.notify_many(db, cur, [x for x in event["participants"] if x != u["id"]], "event.moved",
                      "Событие перенесено: %s" % event["title"], "%s %s" % (C._fd(event["date"]), event["time"]),
                      "Событие", event["id"], dedupe_suffix="move:%s:%s" % (event["date"], event["time"]))
    db.audit(cur, "AUDIT", "info", u["id"], "calendar", "Событие изменено", "Событие", old["id"],
             {"before": {"date": old["date"], "time": old.get("time")}, "after": {"date": event["date"], "time": event["time"]},
              "conflictsAllowed": len(conflicts)})
    return event, C.msg("Событие сохранено", "Участники уведомлены" if moved else "")


def calendar_move(db, cur, u, p):
    return calendar_update(db, cur, u, p)


def calendar_delete(db, cur, u, p):
    event = C.get_req(db, cur, "calEvent", C.api_str(p, "id", required=True, maxlen=100))
    C.guard(db, cur, u, "calendar", "edit", event)
    db.del_ent(cur, "calEvent", event["id"])
    cur.execute("DELETE FROM reminders WHERE owner_type='calEvent' AND owner_id=%s", (event["id"],))
    db.audit(cur, "AUDIT", "info", u["id"], "calendar", "Событие календаря удалено", "Событие", event["id"], {})
    return True, C.msg("Событие удалено")


def calendar_conflicts(db, cur, u, p):
    C.guard(db, cur, u, "calendar", "view")
    events = [x for x in db._state_rows(cur, db.rev(cur))["calEvent"] if C.object_visible(db, cur, u, "calEvent", x)]
    out = []
    for event in events:
        for other in _calendar_conflicts_cur(cur, event, event["id"]):
            if other["id"] in {x["id"] for x in events}:
                out.append({"eventId": event["id"], "event": event["title"], "other": other})
    return {"conflicts": out, "count": len(out)}, None


def _ics_unescape(value):
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m.group(1).lower() == "n" else m.group(1), str(value or ""))


def _ics_events(text):
    """Минимальный строгий RFC 5545 VEVENT importer; неизвестные свойства игнорируются."""
    raw = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines = []
    for line in raw:
        if line.startswith((" ", "\t")) and lines: lines[-1] += line[1:]
        elif line: lines.append(line)
    events, current = [], None
    for line in lines:
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            if current is not None: _err("ICS: вложенный VEVENT не поддерживается")
            current = {}
        elif upper == "END:VEVENT":
            if current is None: _err("ICS: END:VEVENT без BEGIN:VEVENT")
            events.append(current); current = None
        elif current is not None and ":" in line:
            left, value = line.split(":", 1); parts = left.split(";"); key = parts[0].upper()
            params = dict(x.split("=", 1) for x in parts[1:] if "=" in x)
            if key in ("SUMMARY", "DESCRIPTION", "DTSTART", "DTEND", "DURATION", "RRULE"):
                current[key] = (value, params)
    if current is not None or not events or len(events) > 500: _err("ICS: от 1 до 500 завершённых событий VEVENT")
    result = []
    for index, event in enumerate(events):
        try:
            if "RRULE" in event: _err("повторяющиеся события RRULE импортируйте отдельными VEVENT")
            start_raw, start_params = event["DTSTART"]
            all_day = start_params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", start_raw) is not None
            if all_day:
                start = datetime.datetime.strptime(start_raw, "%Y%m%d"); date = start.date().isoformat(); time_value = ""; duration = 1440
            else:
                start = datetime.datetime.strptime(start_raw.rstrip("Z"), "%Y%m%dT%H%M%S")
                date = start.date().isoformat(); time_value = start.strftime("%H:%M"); duration = 60
            if "DTEND" in event:
                end_raw, end_params = event["DTEND"]
                if all_day:
                    end = datetime.datetime.strptime(end_raw, "%Y%m%d")
                    duration = max(1, int((end - start).total_seconds() // 60))
                else:
                    end = datetime.datetime.strptime(end_raw.rstrip("Z"), "%Y%m%dT%H%M%S")
                    duration = int((end - start).total_seconds() // 60)
            elif "DURATION" in event:
                match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?", event["DURATION"][0])
                if not match: _err("некорректная DURATION")
                duration = int(match.group(1) or 0) * 1440 + int(match.group(2) or 0) * 60 + int(match.group(3) or 0)
            if duration < 1: _err("окончание должно быть позже начала")
            title = _ics_unescape(event.get("SUMMARY", ("", {}))[0]).strip()
            if not title: _err("отсутствует SUMMARY")
            result.append({"title": title, "date": date, "time": time_value, "durationMin": duration,
                           "note": _ics_unescape(event.get("DESCRIPTION", ("", {}))[0])})
        except C.RpcError: raise
        except (KeyError, ValueError, TypeError) as exc:
            _err("ICS: событие %d: некорректные DTSTART/DTEND/DURATION (%s)" % (index + 1, exc))
    return result


def calendar_import(db, cur, u, p):
    rows = p.get("events")
    if isinstance(rows, str):
        try:
            rows = _ics_events(rows) if "BEGIN:VCALENDAR" in rows.upper() else list(csv.DictReader(io.StringIO(rows), delimiter=p.get("delimiter") or ";"))
        except C.RpcError: raise
        except Exception: _err("Не удалось разобрать CSV/ICS календаря")
    if not isinstance(rows, list) or not rows or len(rows) > 500: _err("Импорт: от 1 до 500 событий")
    made = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict): _err("Строка %d: ожидается объект" % (index + 1))
        participants = row.get("participants") or row.get("Участники") or [u["id"]]
        if isinstance(participants, str): participants = [x.strip() for x in participants.split(",") if x.strip()]
        data = {"title": row.get("title") or row.get("Название"), "date": row.get("date") or row.get("Дата"),
                "time": row.get("time") or row.get("Время") or "", "durationMin": row.get("durationMin") or row.get("Длительность") or 60,
                "participants": participants, "note": row.get("note") or row.get("Примечание") or ""}
        if p.get("allowConflicts"):
            data["allowConflicts"] = True; data["resolution"] = p.get("resolution") or ""
        try: event, _ = calendar_create(db, cur, u, data)
        except C.RpcError as exc:
            if exc.code == "CALENDAR_CONFLICT":
                _err("Строка %d: %s" % (index + 1, exc), "Конфликт календаря — импорт отменён", "CALENDAR_CONFLICT", 409)
            _err("Строка %d: %s" % (index + 1, exc), "Импорт отменён", "IMPORT_ROW")
        made.append(event)
    return {"count": len(made), "ids": [x["id"] for x in made]}, C.msg("Календарь импортирован", "Событий: %d" % len(made))


def _ics_escape(value):
    return str(value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def calendar_export(db, cur, u, p):
    C.guard(db, cur, u, "calendar", "export")
    start, end = _period(p, 31)
    events = [x for x in db._state_rows(cur, db.rev(cur))["calEvent"] if start <= x["date"] <= end and C.object_visible(db, cur, u, "calEvent", x)]
    fmt = p.get("format", "csv")
    if fmt == "ics":
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SUP-IP//Calendar//RU", "CALSCALE:GREGORIAN"]
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for x in events:
            start_dt = datetime.datetime.fromisoformat(x["date"] + "T" + (x.get("time") or "00:00"))
            end_dt = start_dt + datetime.timedelta(minutes=x.get("durationMin") or 60)
            if x.get("time"):
                date_fields = ["DTSTART:%s" % start_dt.strftime("%Y%m%dT%H%M%S"), "DTEND:%s" % end_dt.strftime("%Y%m%dT%H%M%S")]
            else:
                date_fields = ["DTSTART;VALUE=DATE:%s" % start_dt.strftime("%Y%m%d"),
                               "DTEND;VALUE=DATE:%s" % (start_dt + datetime.timedelta(days=1)).strftime("%Y%m%d")]
            lines += ["BEGIN:VEVENT", "UID:%s@sup-ip" % x["id"], "DTSTAMP:%s" % stamp] + date_fields + [
                      "SUMMARY:%s" % _ics_escape(x["title"]), "DESCRIPTION:%s" % _ics_escape(x.get("note")), "END:VEVENT"]
        lines.append("END:VCALENDAR")
        return {"fileName": "calendar.ics", "content": "\r\n".join(lines) + "\r\n", "contentType": "text/calendar;charset=utf-8"}, None
    if fmt != "csv": _err("Формат календаря: csv или ics")
    buf = io.StringIO(); writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Название", "Дата", "Время", "Длительность", "Участники", "Примечание"])
    for x in events: writer.writerow([x["title"], x["date"], x.get("time") or "", x.get("durationMin") or 60, ",".join(x.get("participants") or []), x.get("note") or ""])
    return {"fileName": "calendar.csv", "content": "﻿" + buf.getvalue(), "count": len(events)}, None


# ---------------- M13: определения, шаблоны и расписания ----------------
REPORT_TYPES = {"summary", "portfolio", "project", "time", "risks", "directives"}
REPORT_SECTIONS = {"portfolio", "tasks", "deviations", "resources", "risks", "time", "documents", "calcs", "directives", "sources"}


def _schedule_payload(payload):
    if payload.get("reportType") not in REPORT_TYPES: _err("Расписание: неизвестный тип отчёта")
    if payload.get("frequency") not in ("daily", "weekly", "monthly"): _err("Периодичность: daily, weekly или monthly")
    next_run = payload.get("nextRun")
    if isinstance(next_run, bool) or not isinstance(next_run, (int, float)) or next_run <= 0: _err("nextRun: метка времени запуска в миллисекундах")
    recipients = payload.get("recipients", [])
    if not isinstance(recipients, list) or len(recipients) > 100 or any(not isinstance(x, str) for x in recipients): _err("Получатели: список пользователей")
    params = payload.get("params") or {}
    if not isinstance(params, dict): _err("Параметры отчёта должны быть объектом")


def _next_run(frequency, previous=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    base = datetime.datetime.fromtimestamp(previous / 1000, datetime.timezone.utc) if previous else now
    if base < now: base = now
    if frequency == "daily": result = base + datetime.timedelta(days=1)
    elif frequency == "weekly": result = base + datetime.timedelta(days=7)
    else:
        month = base.month + 1; year = base.year + (month - 1) // 12; month = (month - 1) % 12 + 1
        import calendar as _calendar
        result = base.replace(year=year, month=month, day=min(base.day, _calendar.monthrange(year, month)[1]))
    return int(result.timestamp() * 1000)


def report_schedule_save(db, cur, u, p):
    payload = _payload(p.get("payload") or {})
    _schedule_payload(payload)
    rid = p.get("id")
    old = _get_visible(db, cur, u, rid, "report_schedule") if rid else None
    if old: _guard_record(db, cur, u, old, "create")
    else: C.guard(db, cur, u, "reports", "create")
    title = C.api_str(p, "title", old["title"] if old else "Периодический отчёт", 300, "Название", True)
    status = p.get("status", old["status"] if old else "Активно")
    if status not in ("Активно", "Приостановлено"): _err("Статус расписания: Активно или Приостановлено")
    row = _save_row(db, cur, u, "report_schedule", title, status, payload,
                    (payload.get("params") or {}).get("projectId"), u["id"], rid)
    db.audit(cur, "AUDIT", "info", u["id"], "reports", "Расписание отчёта сохранено", "Расписание", row["id"],
             {"frequency": payload["frequency"], "nextRun": payload["nextRun"], "status": status})
    return _row_obj(row), C.msg("Расписание сохранено", "Следующий запуск: %s" % datetime.datetime.fromtimestamp(payload["nextRun"] / 1000).strftime("%d.%m.%Y %H:%M"))


def _report_table(headers, rows):
    head = "".join("<th>%s</th>" % html.escape(str(x)) for x in headers)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % html.escape(str(x if x is not None else "")) for x in row) for row in rows)
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (head, body)


def _report_generate(db, cur, u, report_type, params, title=None, schedule_id=None, definition_id=None):
    C.guard(db, cur, u, "reports", "create")
    if report_type not in REPORT_TYPES: _err("Неизвестный тип отчёта")
    rev = db.rev(cur); rows = db._state_rows(cur, rev); policy = C.access_policy(db, cur, u)
    projects = [x for x in rows["project"] if C.object_visible(db, cur, u, "project", x, policy)]
    tasks = [x for x in rows["task"] if C.object_visible(db, cur, u, "task", x, policy)]
    times = [x for x in rows["time"] if C.object_visible(db, cur, u, "time", x, policy)]
    risks = [x for x in rows["risk"] if C.object_visible(db, cur, u, "risk", x, policy)]
    project_id = (params or {}).get("projectId") or (params or {}).get("proj")
    if project_id:
        projects = [x for x in projects if x["id"] == project_id]
        if not projects: raise C.PermError("portfolio", "view", u["role"])
        tasks = [x for x in tasks if x.get("projectId") == project_id]
        times = [x for x in times if x.get("projectId") == project_id]
        risks = [x for x in risks if x.get("projectId") == project_id]
    date_from = (params or {}).get("from")
    date_to = (params or {}).get("to")
    if date_from: C.check_date(date_from); times = [x for x in times if x["date"] >= date_from]
    if date_to: C.check_date(date_to); times = [x for x in times if x["date"] <= date_to]
    default_sections = {
        "summary": {"portfolio", "tasks", "risks", "time"},
        "portfolio": {"portfolio"}, "project": {"portfolio", "tasks", "risks", "time"},
        "time": {"time"}, "risks": {"risks"}, "directives": {"directives"},
    }[report_type]
    selected = set(default_sections); template_id = None
    if definition_id:
        definition = _get(cur, definition_id)
        template_id = (definition["payload"] or {}).get("templateId")
        if template_id:
            template = _get(cur, template_id)
            if template["kind"] != "report_template" or not _visible(db, cur, u, template):
                _err("Шаблон отчёта недоступен", "Объект не найден", "NOT_FOUND", 404)
            selected = set((template["payload"] or {}).get("sections") or [])
    selected.add("sources")  # lineage обязателен независимо from пользовательского макета
    sections = []
    if "portfolio" in selected:
        sections.append(("Портфель проектов", _report_table(["Код", "Проект", "Статус", "Начало", "Окончание"],
                         [[x["code"], x["name"], x["status"], x["start"], x["end"]] for x in projects])))
    if "tasks" in selected:
        sections.append(("Задачи и контрольные точки", _report_table(["Код", "Задача", "Тип", "Статус", "Срок", "Прогресс"],
                         [[x["code"], x["title"], x["type"], x["status"], x["end"], x["progress"]] for x in tasks])))
    if "directives" in selected:
        directives = [x for x in tasks if x.get("type") == "directive"]
        sections.append(("Поручения", _report_table(["Код", "Поручение", "Ответственный", "Срок", "Статус"],
                         [[x["code"], x["title"], x.get("assignee"), x["end"], x["status"]] for x in directives])))
    if "risks" in selected:
        sections.append(("Риски", _report_table(["Код", "Риск", "P", "I", "Балл", "Статус"],
                         [[x["code"], x["title"], x["p"], x["i"], x["p"] * x["i"], x["status"]] for x in risks])))
    if "time" in selected:
        sections.append(("Трудозатраты", _report_table(["Дата", "Сотрудник", "Проект / активность", "Задача", "Часы", "Статус"],
                         [[x["date"], x.get("userId"), x.get("projectId") or "Непроектная активность", x.get("taskId") or "", x["hours"], x["status"]] for x in times])))
    if "resources" in selected:
        by_user = {}
        for task in tasks:
            key = task.get("assignee") or "Не назначено"
            by_user[key] = by_user.get(key, 0) + float(task.get("planHours") or 0)
        sections.append(("Ресурсная загрузка по плану", _report_table(["Исполнитель", "Плановые часы"], sorted(by_user.items()))))
    if "deviations" in selected:
        deviations = [_row_obj(x) for x in _visible_kind_rows(db, cur, u, "control_deviation")]
        if project_id: deviations = [x for x in deviations if x.get("projectId") == project_id]
        sections.append(("Отклонения", _report_table(["Отклонение", "Критичность", "Срок", "Статус"],
                         [[x["title"], x["payload"].get("severity"), x["payload"].get("due"), x["status"]] for x in deviations])))
    if "documents" in selected:
        docs = [x for x in rows["doc"] if C.object_visible(db, cur, u, "doc", x, policy) and (not project_id or x.get("projectId") == project_id)]
        sections.append(("Документы M09", _report_table(["Код", "Документ", "Тип", "Статус"],
                         [[x["code"], x["title"], x["type"], x["status"]] for x in docs])))
    if "calcs" in selected:
        calcs = [x for x in rows["calc"] if C.object_visible(db, cur, u, "calc", x, policy) and (not project_id or x.get("projectId") == project_id)]
        sections.append(("Расчёты M10", _report_table(["Код", "Расчёт", "Модель", "Статус"],
                         [[x["code"], x["title"], x["model"], x["status"]] for x in calcs])))
    lineage = {"sourceRev": rev, "sources": ["projects", "tasks", "time_entries", "risks", "domain_records", "docs", "calcs"],
               "templateId": template_id, "sections": sorted(selected),
               "filters": params or {}, "scheduleId": schedule_id, "definitionId": definition_id,
               "generatedAt": C.now_ms()}
    meta = "СУП-ИП · сформировано %s · ревизия данных %s · записи ограничены правами пользователя" % (
        datetime.datetime.now().strftime("%d.%m.%Y %H:%M:%S"), rev)
    body = "<h1>%s</h1><div class=\"rmeta\">%s</div>" % (html.escape(title or report_type), html.escape(meta))
    for name, table in sections: body += "<h2>%s</h2>%s" % (html.escape(name), table)
    body += "<h2>Происхождение данных</h2><p>Источники: %s. Ревизия: %s. Разделы: %s. Фильтры: %s</p>" % (
        html.escape(", ".join(lineage["sources"])), rev, html.escape(", ".join(sorted(selected))),
        html.escape(json.dumps(params or {}, ensure_ascii=False)))
    if len(body) > 2_000_000:
        _err("Отчёт превышает 2 МБ: сузьте период или проектный фильтр", "Отчёт слишком велик", "REPORT_TOO_BIG", 413)
    number = C.next_seq(db, cur, "report")
    report = dict(id=C.uid("rp"), code="ОТ-%03d" % number, type=report_type,
                  title=(title or report_type)[:300], params=lineage, ts=C.now_ms(), by=u["id"],
                  status="Сформирован", html=body)
    db.save_ent(cur, "report", report)
    db.audit(cur, "BUSINESS", "info", u["id"], "reports", "Сформирован отчёт серверным конструктором", "Отчёт", report["id"],
             {"type": report_type, "sourceRev": rev, "scheduleId": schedule_id, "definitionId": definition_id})
    return report


def report_definition_run(db, cur, u, p):
    row = _get_visible(db, cur, u, C.api_str(p, "definitionId", required=True, maxlen=100), "report_definition")
    report = _report_generate(db, cur, u, row["payload"]["reportType"], row["payload"].get("params") or {}, row["title"], definition_id=row["id"])
    return report, C.msg("Отчёт сформирован", "%s · источник данных зафиксирован" % report["code"])


def report_submit(db, cur, u, p):
    report = C.get_req(db, cur, "report", C.api_str(p, "id", required=True, maxlen=100))
    C.guard(db, cur, u, "reports", "create", report)
    if report.get("by") != u["id"] and u["role"] not in ("admin", "head"):
        raise C.PermError("reports", "create", u["role"])
    if report["status"] != "Сформирован":
        _err("На согласование можно отправить только сформированный отчёт", "Недопустимый статус", "REPORT_STATE", 409)
    report["status"] = "На согласовании"; db.save_ent(cur, "report", report)
    recipients = [x for x in C._approvers(db, cur, "reports") if x != u["id"]]
    C.notify_many(db, cur, recipients, "report.approval", "На согласование: %s" % report["title"],
                  "%s · %s" % (report["code"], u["name"]), "Отчёт", report["id"], dedupe_suffix=report["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "reports", "Отчёт отправлен на согласование", "Отчёт", report["id"],
             {"code": report["code"], "approvers": recipients})
    return report, C.msg("Отчёт отправлен на согласование", "Уведомлений: %d" % len(recipients))


def report_schedule_run(db, cur, u, p):
    row = _get_visible(db, cur, u, C.api_str(p, "id", required=True, maxlen=100), "report_schedule")
    _guard_record(db, cur, u, row, "create")
    report = _schedule_run_row(db, cur, u, row)
    return report, C.msg("Отчёт создан по расписанию", report["code"])


def _schedule_run_row(db, cur, u, row):
    payload = dict(row["payload"])
    report = _report_generate(db, cur, u, payload["reportType"], payload.get("params") or {}, row["title"], schedule_id=row["id"])
    payload["lastRun"] = C.now_ms(); payload["lastReportId"] = report["id"]
    payload["nextRun"] = _next_run(payload["frequency"], payload.get("nextRun"))
    _save_row(db, cur, u, "report_schedule", row["title"], row["status"], payload, row["project_id"], row["owner_id"], row["id"])
    recipients = payload.get("recipients") or ([row["owner_id"]] if row["owner_id"] else [])
    C.notify_many(db, cur, [x for x in recipients if x != u["id"]], "report.ready", "Отчёт готов: %s" % row["title"],
                  report["code"], "Отчёт", report["id"], dedupe_suffix=report["id"])
    return report


def report_schedule_cycle(db, cur):
    now = C.now_ms(); generated = 0; changed = 0
    cur.execute("SELECT * FROM domain_records WHERE kind='report_schedule' AND status='Активно' AND (payload->>'nextRun')::bigint<=%s ORDER BY updated_at LIMIT 20", (now,))
    schedules = cur.fetchall()
    for row in schedules:
        if not row["owner_id"]: continue
        cur.execute("SELECT * FROM users WHERE id=%s AND NOT blocked", (row["owner_id"],))
        owner = cur.fetchone()
        if not owner or "create" not in C.role_perms_of(db, cur, owner).get("reports", []):
            payload = dict(row["payload"]); payload["lastError"] = "Владелец расписания заблокирован или не имеет reports/create"
            payload["nextRun"] = _next_run(payload["frequency"], payload.get("nextRun"))
            _save_row(db, cur, owner or {"id": None}, "report_schedule", row["title"], "Приостановлено", payload,
                      row["project_id"], row["owner_id"], row["id"])
            changed += 1
            db.audit(cur, "TECH", "warning", "system", "reports", "Периодический отчёт приостановлен: нет прав владельца",
                     "Расписание", row["id"], {"event": "report.schedule.owner_blocked"})
            continue
        try:
            _schedule_run_row(db, cur, owner, row); generated += 1; changed += 1
        except Exception as exc:
            payload = dict(row["payload"]); payload["lastError"] = str(exc)[:500]; payload["nextRun"] = _next_run(payload["frequency"], payload.get("nextRun"))
            _save_row(db, cur, owner, "report_schedule", row["title"], row["status"], payload, row["project_id"], row["owner_id"], row["id"])
            C.notify(db, cur, owner["id"], "report.error", "Ошибка периодического отчёта: %s" % row["title"],
                     str(exc)[:500], "Расписание", row["id"], dedupe="report.error:%s:%s" % (row["id"], payload["nextRun"]))
            changed += 1
            db.audit(cur, "TECH", "error", "system", "reports", "Ошибка периодического отчёта: %s" % exc,
                     "Расписание", row["id"], {"event": "report.schedule.failed"})
    return changed


def report_to_doc(db, cur, u, p):
    report = C.get_req(db, cur, "report", C.api_str(p, "id", required=True, maxlen=100))
    C.guard(db, cur, u, "reports", "view", report)
    params = dict(report.get("params") or {})
    if params.get("documentId"):
        _err("Этот отчёт уже зарегистрирован документом M09", "Повторная регистрация не требуется", "ALREADY_REGISTERED", 409)
    project_id = params.get("projectId") or (params.get("filters") or {}).get("projectId") or (params.get("filters") or {}).get("proj")
    if not project_id:
        visible = [x for x in db._state_rows(cur, db.rev(cur))["project"] if C.object_visible(db, cur, u, "project", x)]
        if not visible: _err("Для регистрации отчёта нужен доступный проект")
        project_id = visible[0]["id"]
    file_name = report["code"] + ".html"
    body = report["html"].encode("utf-8")
    if not body or len(body) > C.MAX_FILE:
        _err("HTML-снимок отчёта пуст или превышает предельный размер файла", "Недопустимый размер", "FILE_TOO_BIG", 413)
    doc, _ = C._doc_create_core(db, cur, u, {"title": report["title"], "type": "Перечень", "projectId": project_id,
        "fileName": file_name, "fileSize": len(body), "note": "Регистрация отчёта %s в M09" % report["code"]})
    sha = C.hashlib.sha256(body).hexdigest()
    cur.execute("UPDATE doc_versions SET stored=TRUE,size=%s,file_name=%s,sha256=%s WHERE doc_id=%s AND v=1",
                (len(body), file_name, sha, doc["id"]))
    params["documentId"] = doc["id"]; params["documentVersion"] = 1; params["documentSha256"] = sha
    report["params"] = params; db.save_ent(cur, "report", report)
    db.audit(cur, "INTEGRATION", "info", u["id"], "reports", "Отчёт зарегистрирован документом M09", "Отчёт", report["id"],
             {"docId": doc["id"], "projectId": project_id, "v": 1, "sha256": sha})
    db.invalidate_state_cache(); db.bump(cur)
    C.atomic_publish_file(C.file_path(doc["id"], 1), body, cur.connection.commit)
    doc = C.get_req(db, cur, "doc", doc["id"])
    return {"doc": doc, "report": report, "uploadRequired": False}, C.msg("Отчёт зарегистрирован в M09", "%s · файл v1 · контрольная сумма сохранена" % doc["code"])


# ---------------- Общее состояние и подключение ----------------
def _visible_kind_rows(db, cur, user, kind):
    cur.execute("SELECT * FROM domain_records WHERE kind=%s ORDER BY created_at,id", (kind,))
    policy = C.access_policy(db, cur, user)
    return [r for r in cur.fetchall() if _visible(db, cur, user, r, policy)]


def state(db, cur, user, policy=None, role_perms=None):
    """Безопасная проекция расширений в существующий /api/state."""
    out = {spec["key"]: [] for spec in KINDS.values()}
    cur.execute("SELECT * FROM domain_records ORDER BY created_at,id")
    for row in cur.fetchall():
        if _visible(db, cur, user, row, policy):
            out[KINDS[row["kind"]]["key"]].append(_row_obj(row))
    return {"ext": out}


def install(namespace):
    """Регистрация обработчиков в HANDLERS существующего ядра."""
    C.__dict__.update(namespace)
    # Явные ссылки сохраняются до замены обработчиков.
    mapping = {
        "_project_create_core": "project.create", "_project_update_core": "project.update",
        "_project_status_core": "project.status", "_project_delete_core": "project.delete",
        "_task_create_core": "task.create", "_task_update_core": "task.update",
        "_task_status_core": "task.status", "_task_delete_core": "task.delete", "_kanban_move_core": "kanban.move",
        "_doc_status_core": "doc.status", "_doc_version_core": "doc.version",
        "_doc_create_core": "doc.create", "_calc_run_core": "calc.run",
    }
    for target, action in mapping.items(): setattr(C, target, C.HANDLERS[action])
    handlers = {
        "ext.save": ext_save, "ext.delete": ext_delete,
        "metric.preview": metric_preview, "builder.set": builder_set,
        "project.template.apply": project_template_apply, "project.bulk": project_bulk, "task.bulk": task_bulk,
        "task.status": task_status_wip, "kanban.move": kanban_move_wip,
        "gantt.summary": gantt_summary,
        "resource.plan": resource_plan, "resource.conflicts": resource_conflicts, "resource.assign": resource_assign,
        "time.create": time_create, "time.update": time_update, "time.import": time_import, "time.export": time_export,
        "control.deviation.status": control_deviation_status, "control.summary": control_summary,
        "doc.route.get": doc_route_get, "doc.route.start": doc_route_start,
        "doc.route.decide": doc_route_decide, "doc.route.cancel": doc_route_cancel,
        "doc.status": _doc_status_guarded, "doc.version": _doc_version_guarded,
        "calc.model.catalog": calc_model_catalog, "calc.input.apply": calc_input_apply, "calc.input.export": calc_input_export,
        "calendar.create": calendar_create, "calendar.update": calendar_update, "calendar.move": calendar_move,
        "calendar.delete": calendar_delete, "calendar.conflicts": calendar_conflicts,
        "calendar.import": calendar_import, "calendar.export": calendar_export,
        "report.definition.run": report_definition_run, "report.submit": report_submit, "report.schedule.save": report_schedule_save,
        "report.schedule.run": report_schedule_run, "report.toDoc": report_to_doc,
    }
    C.HANDLERS.update(handlers)
    return {"read": READ_ACTIONS, "write": WRITE_ACTIONS}
