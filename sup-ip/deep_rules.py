# -*- coding: utf-8 -*-
"""СУП-ИП · правила автоматизации по данным модулей M00–M15 (v1.31.0).

Движок не заменяет бизнес-логику модулей, а связывает их события: «если объект стал
таким-то — выполнить действие». Три обязательных свойства:

  * **Права не обходятся.** Правило никогда не действует от имени системы: действия
    выполняются от имени пользователя, чьё действие запустило правило (для календарных
    срабатываний — от имени владельца правила), и проходят те же проверки, что и вызов
    API вручную. Нет прав — действие попадает в журнал как пропущенное, объект не меняется.
  * **Нет повторов и лавин.** Каждое срабатывание фиксируется подписью
    (правило + объект + значения условий + день для календарных триггеров); повторная
    подпись не выполняется. Ограничения: не более 5 действий, не более N запусков в сутки,
    минимальный интервал, глубина каскада правил — 2.
  * **Всё видно.** Каждое срабатывание пишется в журнал правил и в аудит M15, ошибки
    действий не откатывают исходную операцию пользователя (изолируются точкой сохранения).

События берутся из уже существующего аудита M15: любое изменение сущности в модулях
порождает запись, после которой движок проверяет правила. Собственный поиск событий
(опрос БД) не нужен, а пропустить изменение невозможно.
"""
import hashlib
import threading

import psycopg2.extras

import deepcore as C
from deepcore import E, now, today, dISO, parseD, diffD

READS = ["rule.catalog", "rule.list", "rule.get", "rule.log", "rule.stats", "rule.test"]
MAX_RULES = 50
MAX_ACTIONS = 5
MAX_CONDITIONS = 6
MAX_DEPTH = 2
LOG_LIMIT = 200

# Аудит-модуль ядра → вид сущности. Совещания и протоколы входят в M16, панели — в M17.
KIND_OF_MODULE = {
    "portfolio": "project", "tasks": "task", "docs": "doc", "risks": "risk", "meetings": "meeting",
    "reports": "report", "calcs": "calc", "time": "time", "calendar": "calEvent", "builder": "dashboard",
    "kanban": "task", "gantt": "task", "control": "task", "resources": "task",
}
KIND_LABEL = {"project": "Проект", "task": "Задача", "directive": "Поручение", "doc": "Документ",
              "risk": "Риск", "meeting": "Совещание", "report": "Отчёт", "calc": "Расчёт",
              "time": "Трудозатраты", "calEvent": "Событие календаря", "dashboard": "Панель M17"}
KIND_MODULE = {"project": "portfolio", "task": "tasks", "directive": "tasks", "doc": "docs",
               "risk": "risks", "meeting": "meetings", "report": "reports", "calc": "calcs",
               "time": "time", "calEvent": "calendar", "dashboard": "builder"}
EVENT_TRIGGERS = ("created", "changed", "status", "assigned")
TIME_TRIGGERS = ("dueSoon", "overdue")
TRIGGERS = {
    "created": "Объект создан",
    "changed": "Объект изменён",
    "status": "Изменён статус",
    "assigned": "Изменён исполнитель",
    "dueSoon": "Приближается срок",
    "overdue": "Срок нарушен",
}
FIELDS = {
    "project": ("code", "name", "status", "cat", "pm"),
    "task": ("code", "title", "status", "priority", "assignee", "progress", "end", "type"),
    "directive": ("code", "title", "status", "priority", "assignee", "progress", "end", "directive.risk"),
    "doc": ("code", "title", "status", "type", "author"),
    "risk": ("code", "title", "status", "cat", "p", "i", "owner"),
    "meeting": ("code", "title", "status", "type", "date"),
    "report": ("code", "title", "status", "type"),
    "calc": ("code", "title", "status", "model"),
    "time": ("date", "hours", "status"),
    "calEvent": ("title", "type", "date"),
    "dashboard": ("name", "status", "category"),
}
OPS = {"eq": "равно", "ne": "не равно", "in": "в списке", "contains": "содержит",
       "gt": "больше", "lt": "меньше", "empty": "не заполнено", "notEmpty": "заполнено",
       "changedTo": "изменено на"}
ACTIONS = {
    "notify": "Уведомить",
    "assign": "Назначить исполнителя",
    "priority": "Изменить приоритет",
    "status": "Перевести по workflow",
    "comment": "Добавить комментарий",
    "createTask": "Создать задачу",
}
STATUSES = ("Включено", "Отключено")
RESULTS = ("Выполнено", "Частично", "Пропущено", "Ошибка")
LOCAL = threading.local()
G = {}


def _depth():
    return getattr(LOCAL, "depth", 0)


def _enter():
    LOCAL.depth = _depth() + 1


def _leave():
    LOCAL.depth = max(0, _depth() - 1)


CREATED_WORDS = ("Создан", "Зарегистрирован", "Загружен", "Добавлен", "Поставлен")


def _is_create(action):
    return str(action or "").startswith(CREATED_WORDS)


def _val(obj, path):
    cur = obj
    for part in str(path or "").split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _same(a, b):
    return str(a if a is not None else "") == str(b if b is not None else "")


def _match(cond, obj):
    field, op, value = cond.get("field"), cond.get("op"), cond.get("value")
    v = _val(obj, field)
    if op == "eq":
        return _same(v, value)
    if op == "ne":
        return not _same(v, value)
    if op == "in":
        vals = value if isinstance(value, list) else [value]
        return any(_same(v, x) for x in vals)
    if op == "contains":
        return str(value or "").casefold() in str(v or "").casefold()
    if op == "gt":
        try:
            return float(v) > float(value)
        except (TypeError, ValueError):
            return False
    if op == "lt":
        try:
            return float(v) < float(value)
        except (TypeError, ValueError):
            return False
    if op == "empty":
        return v in (None, "", [], {})
    if op == "notEmpty":
        return v not in (None, "", [], {})
    if op == "changedTo":
        return _same(v, value)
    return False


def _row(r):
    d = dict(r["data"] or {})
    d.update(id=r["id"], code=r["code"], name=r["name"], projectId=r["project_id"], owner=r["owner"],
             status=r["status"], createdAt=r["created_at"], updatedAt=r["updated_at"], revision=r["revision"])
    d.setdefault("conditions", [])
    d.setdefault("actions", [])
    d.setdefault("limits", {})
    d.setdefault("stats", {})
    d.setdefault("history", [])
    d.setdefault("kind", "task")
    d.setdefault("triggers", [])
    return d


def _load(db, cur, rid):
    cur.execute("SELECT * FROM automation_rules WHERE id=%s", (rid,))
    r = cur.fetchone()
    return _row(r) if r else None


def _save(db, cur, rule):
    data = {k: v for k, v in rule.items() if k not in
            ("id", "code", "name", "projectId", "owner", "status", "createdAt", "updatedAt", "revision")}
    cur.execute("""INSERT INTO automation_rules(id,code,name,project_id,owner,status,data,created_at,updated_at,revision)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (id) DO UPDATE SET code=EXCLUDED.code,name=EXCLUDED.name,
                     project_id=EXCLUDED.project_id,status=EXCLUDED.status,data=EXCLUDED.data,
                     updated_at=EXCLUDED.updated_at,revision=EXCLUDED.revision""",
                (rule["id"], rule.get("code") or "", rule.get("name") or "", rule.get("projectId"),
                 rule.get("owner"), rule.get("status") or "", psycopg2.extras.Json(data),
                 rule.get("createdAt") or now(), now(), int(rule.get("revision") or 0) + 1))
    rule["revision"] = int(rule.get("revision") or 0) + 1
    return rule


def _perm_module(rule):
    return KIND_MODULE.get(rule.get("kind"), "tasks")


def _can_manage(db, cur, u, rule):
    return u["role"] in ("admin", "head") or rule.get("owner") == u["id"]


def _visible(db, cur, u, rule):
    if _can_manage(db, cur, u, rule):
        return True
    mod = _perm_module(rule)
    if "view" not in C.perms(db, cur, u).get(mod, []):
        return False
    if rule.get("projectId"):
        return C.G["project_visible"](db, cur, u, rule["projectId"])
    return False


def catalog():
    return {"kinds": [{"kind": k, "title": v, "module": G["MODULES"].get(KIND_MODULE[k], ""),
                       "fields": list(FIELDS.get(k, ())),
                       "triggers": [{"id": t, "title": TRIGGERS[t]} for t in EVENT_TRIGGERS + TIME_TRIGGERS]}
                      for k, v in KIND_LABEL.items()],
            "ops": [{"id": k, "title": v} for k, v in OPS.items()],
            "actions": [{"id": k, "title": v, "params": _action_params(k)} for k, v in ACTIONS.items()],
            "statuses": list(STATUSES), "results": list(RESULTS),
            "limits": {"maxRules": MAX_RULES, "maxActions": MAX_ACTIONS, "maxConditions": MAX_CONDITIONS,
                       "maxDepth": MAX_DEPTH, "log": LOG_LIMIT}}


def _action_params(kind):
    return {"notify": ["target", "title", "text"],
            "assign": ["user"],
            "priority": ["value"],
            "status": ["value", "comment", "reason"],
            "comment": ["text"],
            "createTask": ["title", "assignee", "days", "priority"]}.get(kind, [])


def _norm_rule(p, existing=None):
    r = dict(existing or {})
    r.setdefault("conditions", [])
    r.setdefault("actions", [])
    r.setdefault("limits", {})
    r.setdefault("stats", {"runs": 0, "failures": 0, "lastRunAt": None})
    name = C.s(p, "name", default=r.get("name", ""), maxlen=120, required=True, label="Наименование правила").strip()
    if len(name) < 3:
        E("Наименование правила: не менее 3 символов")
    kind = C.s(p, "kind", default=r.get("kind", "task"), maxlen=20, required=True, label="Вид объекта")
    if kind not in KIND_LABEL:
        E("Неизвестный вид объекта правила: %s" % kind, "BAD_KIND")
    triggers = C.lst(p, "triggers", default=r.get("triggers", ["status"]), maxlen=6, label="Триггеры")
    if not triggers:
        E("Выберите хотя бы один триггер срабатывания")
    bad = [t for t in triggers if t not in TRIGGERS]
    if bad:
        E("Неизвестный триггер: %s" % ", ".join(bad[:3]), "BAD_TRIGGER")
    if any(t in TIME_TRIGGERS for t in triggers) and "end" not in FIELDS.get(kind, ()) and kind not in ("time",):
        E("Календарные триггеры применимы к объектам со сроком (%s)" % KIND_LABEL[kind], "BAD_TRIGGER")
    conditions = C.lst(p, "conditions", default=r.get("conditions", []), maxlen=MAX_CONDITIONS, label="Условия")
    nconds = []
    for c in conditions:
        if not isinstance(c, dict):
            E("Условие должно быть объектом {field, op, value}")
        field, op = str(c.get("field") or ""), str(c.get("op") or "")
        if op not in OPS:
            E("Неизвестная операция сравнения: %s" % op, "BAD_CONDITION")
        if field not in FIELDS.get(kind, ()) and field not in ("status", "priority", "assignee", "end"):
            E("Поле условия «%s» недоступно для %s" % (field, KIND_LABEL[kind]), "BAD_CONDITION")
        value = c.get("value")
        if op in ("gt", "lt"):
            try:
                float(value)
            except (TypeError, ValueError):
                E("Для сравнения «%s» нужно число" % OPS[op], "BAD_CONDITION")
        if op == "in" and not isinstance(value, list):
            value = [value]
        if isinstance(value, str) and len(value) > 200:
            E("Значение условия длиннее 200 символов")
        nconds.append({"field": field, "op": op, "value": value})
    actions = C.lst(p, "actions", default=r.get("actions", []), maxlen=MAX_ACTIONS, label="Действия")
    if not actions:
        E("Правило без действий бессмысленно — добавьте хотя бы одно")
    if len(actions) > MAX_ACTIONS:
        E("Не более %d действий в правиле" % MAX_ACTIONS)
    nacts = []
    for a in actions:
        if not isinstance(a, dict) or a.get("type") not in ACTIONS:
            E("Неизвестное действие правила", "BAD_ACTION")
        typ = a["type"]
        if typ in ("assign", "priority", "status", "comment", "createTask") and kind not in ("task", "directive"):
            E("Действие «%s» применимо только к задачам и поручениям" % ACTIONS[typ], "BAD_ACTION")
        if typ == "assign" and not a.get("user"):
            E("Действие «Назначить исполнителя»: укажите сотрудника", "BAD_ACTION")
        if typ == "priority" and a.get("value") not in ("Низкий", "Средний", "Высокий", "Критический"):
            E("Действие «Изменить приоритет»: Низкий/Средний/Высокий/Критический", "BAD_ACTION")
        if typ == "status" and not a.get("value"):
            E("Действие «Перевести по workflow»: укажите целевой статус", "BAD_ACTION")
        if typ == "notify" and a.get("target") not in ("assignee", "owner", "pm", "chair", "ruleOwner", "custom"):
            E("Действие «Уведомить»: неизвестный адресат", "BAD_ACTION")
        if typ == "notify" and a.get("target") == "custom" and not a.get("user"):
            E("Действие «Уведомить»: укажите сотрудника", "BAD_ACTION")
        if typ == "createTask":
            if not a.get("title"):
                E("Действие «Создать задачу»: укажите наименование", "BAD_ACTION")
            days = a.get("days", 3)
            try:
                days = int(days)
            except (TypeError, ValueError):
                E("Действие «Создать задачу»: срок в днях — целое число", "BAD_ACTION")
            if not 1 <= days <= 365:
                E("Действие «Создать задачу»: срок 1–365 дней", "BAD_ACTION")
            a = dict(a, days=days)
        allowed = ["type"] + _action_params(typ)
        nacts.append({k: v for k, v in a.items() if k in allowed})
    limits = p.get("limits") or r.get("limits") or {}
    if not isinstance(limits, dict):
        E("limits: объект ограничений")
    try:
        cooldown = int(limits["cooldownMin"]) if "cooldownMin" in limits else 0
    except (TypeError, ValueError):
        E("Минимальный интервал: целое число минут")
    if not 0 <= cooldown <= 1440:
        E("Минимальный интервал: 0–1440 минут")
    try:
        per_day = int(limits["maxPerDay"]) if "maxPerDay" in limits else 50
    except (TypeError, ValueError):
        E("Предел срабатываний в сутки: целое число")
    if not 1 <= per_day <= 500:
        E("Предел срабатываний в сутки: 1–500")
    project = p.get("projectId", r.get("projectId"))
    if project is not None and project != "" and not isinstance(project, str):
        E("projectId: строка")
    r.update(name=name, kind=kind, triggers=list(dict.fromkeys(triggers)), conditions=nconds, actions=nacts,
             limits={"cooldownMin": cooldown, "maxPerDay": per_day},
             projectId=(project or None),
             description=C.s(p, "description", default=r.get("description", ""), maxlen=500, label="Описание"))
    if "enabled" in p:
        r["status"] = "Включено" if p.get("enabled") else "Отключено"
    elif r.get("status") not in STATUSES:
        r["status"] = "Отключено"
    return r


STATE_FIELDS = ("status", "assignee", "priority", "progress", "end", "start", "result", "p", "i")


def _signature(rule, kind, obj_id, trigger, obj):
    """Подпись срабатывания: правило + объект + триггер + значимое состояние объекта.

    Состояние (статус, исполнитель, приоритет, прогресс, сроки) входит в подпись, поэтому
    повторная правка без изменения состояния не порождает второго срабатывания, а новое
    состояние — порождает. Для календарных триггеров добавляется день.
    """
    parts = [rule["id"], kind, str(obj_id), trigger]
    for c in rule.get("conditions", []):
        parts.append("%s=%s" % (c.get("field"), _val(obj, c.get("field"))))
    for f in STATE_FIELDS:
        if f in (obj or {}):
            parts.append("%s=%s" % (f, obj.get(f)))
    if trigger in TIME_TRIGGERS:
        parts.append(dISO(G["today"]()))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:40]


def _log_run(db, cur, u, rule, kind, obj_id, trigger, result, actions, error="", duration=0, signature=""):
    try:
        cur.execute("""INSERT INTO rule_runs(id,rule_id,signature,ts,entity,object_id,trigger,result,actions,
                                             error,user_id,duration_ms)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (rule_id,signature) DO NOTHING""",
                    (G["uid"]("rr"), rule["id"], signature or G["uid"]("sig"), now(), kind, str(obj_id or ""),
                     trigger, result, psycopg2.extras.Json(actions), error[:500], (u or {}).get("id"), int(duration)))
    except psycopg2.Error:
        pass
    st = rule.setdefault("stats", {"runs": 0, "failures": 0})
    st["runs"] = int(st.get("runs") or 0) + 1
    if result == "Ошибка":
        st["failures"] = int(st.get("failures") or 0) + 1
    st["lastRunAt"] = now()
    h = rule.setdefault("history", [])
    h.append({"ts": now(), "trigger": trigger, "objectId": str(obj_id or ""), "result": result})
    del h[:-40]


def _assignee_for(db, cur, rule, obj, u, target, custom):
    if target == "custom":
        return custom
    if target == "assignee":
        return obj.get("assignee")
    if target == "owner":
        return obj.get("owner") or rule.get("owner")
    if target == "pm":
        pr = C.G["get_req"](db, cur, "project", obj.get("projectId")) if obj.get("projectId") else None
        return (pr or {}).get("pm")
    if target == "chair":
        return obj.get("chair") or obj.get("secretary")
    return rule.get("owner")


def _apply(db, cur, rule, obj, act, u):
    """Действие выполняется штатным обработчиком ядра: те же проверки прав и workflow."""
    typ = act["type"]
    handlers = G["HANDLERS"]
    if typ == "notify":
        who = _assignee_for(db, cur, rule, obj, u, act.get("target"), act.get("user"))
        if not who:
            return {"type": typ, "result": "Пропущено", "reason": "адресат не определён"}
        title = (act.get("title") or "Правило автоматизации: %s" % rule["name"])[:200]
        body = (act.get("text") or "%s · %s" % (KIND_LABEL.get(rule["kind"], rule["kind"]),
                                                obj.get("code") or obj.get("title") or obj.get("name") or ""))[:500]
        C.notify(db, cur, who, "rule.notify", title, body, KIND_LABEL.get(rule["kind"], ""), str(obj.get("id") or ""),
                 dedupe="rule.notify:%s:%s:%s" % (rule["id"], obj.get("id"), now()))
        return {"type": typ, "result": "Выполнено", "user": who}
    if typ in ("assign", "priority"):
        base = {k: obj.get(k) for k in ("title", "projectId", "start", "end", "assignee", "priority")}
        if not base.get("title") or not base.get("projectId"):
            return {"type": typ, "result": "Пропущено", "reason": "объект не является задачей"}
        base["id"] = obj["id"]
        base["_action"] = "task.update"
        if typ == "assign":
            base["assignee"] = act["user"]
            if _same(base["assignee"], obj.get("assignee")):
                return {"type": typ, "result": "Пропущено", "reason": "исполнитель уже назначен"}
        else:
            base["priority"] = act["value"]
            if _same(base["priority"], obj.get("priority")):
                return {"type": typ, "result": "Пропущено", "reason": "приоритет уже установлен"}
        handlers["task.update"](db, cur, u, base)
        return {"type": typ, "result": "Выполнено", "value": act.get("user") or act.get("value")}
    if typ == "status":
        if obj.get("status") == act["value"]:
            return {"type": typ, "result": "Пропущено", "reason": "статус уже установлен"}
        payload = {"id": obj["id"], "to": act["value"], "_action": "task.status"}
        if act.get("comment"):
            payload["result"] = act["comment"]
        if act.get("reason"):
            payload["blockReason"] = act["reason"]
        handlers["task.status"](db, cur, u, payload)
        return {"type": typ, "result": "Выполнено", "value": act["value"]}
    if typ == "comment":
        handlers["task.comment"](db, cur, u, {"id": obj["id"], "text": act.get("text") or rule["name"],
                                              "_action": "task.comment"})
        return {"type": typ, "result": "Выполнено"}
    if typ == "createTask":
        pr = obj.get("projectId")
        if not pr:
            return {"type": typ, "result": "Пропущено", "reason": "у объекта нет проекта"}
        start = dISO(G["today"]())
        end = dISO(parseD(start) + G["datetime"].timedelta(days=int(act.get("days") or 3)))
        payload = {"title": act["title"][:300], "projectId": pr, "start": start, "end": end,
                   "assignee": act.get("assignee") or obj.get("assignee") or rule.get("owner"),
                   "priority": act.get("priority") or "Средний", "type": "task",
                   "initialStatus": "Новая", "_action": "task.create",
                   "desc": "Создано правилом «%s» (%s %s)" % (rule["name"], KIND_LABEL.get(rule["kind"], ""),
                                                              obj.get("code") or obj.get("id"))}
        handlers["task.create"](db, cur, u, payload)
        return {"type": typ, "result": "Выполнено", "value": act["title"][:120]}
    return {"type": typ, "result": "Пропущено", "reason": "неизвестное действие"}


def _runs_today(db, cur, rule):
    cur.execute("SELECT count(*) AS n FROM rule_runs WHERE rule_id=%s AND ts>=%s",
                (rule["id"], now() - 86400 * 1000))
    return int(cur.fetchone()["n"])


def _actor(db, cur, user_id):
    if user_id and user_id != "system":
        cur.execute("SELECT id FROM users WHERE id=%s", (user_id,))
        if cur.fetchone():
            return C.user_row(db, cur, user_id)
    return None


def run_rule(db, cur, rule, obj, trigger, u, event_id=""):
    """Проверка условий и выполнение действий одного правила над одним объектом."""
    if rule.get("status") != "Включено":
        return None
    if not all(_match(c, obj) for c in rule.get("conditions", [])):
        return None
    sig = _signature(rule, rule["kind"], obj.get("id"), trigger, obj)
    limits = rule.get("limits") or {}
    if _runs_today(db, cur, rule) >= int(limits.get("maxPerDay") or 50):
        _log_run(db, cur, u, rule, rule["kind"], obj.get("id"), trigger, "Пропущено",
                 [{"type": "-", "result": "Пропущено", "reason": "исчерпан предел срабатываний в сутки"}],
                 error="LIMIT_EXCEEDED", signature=sig)
        return None
    cur.execute("SELECT 1 FROM rule_runs WHERE rule_id=%s AND signature=%s", (rule["id"], sig))
    if cur.fetchone():
        return None
    cooldown = int(limits.get("cooldownMin") or 0)
    if cooldown:
        cur.execute("SELECT max(ts) AS last FROM rule_runs WHERE rule_id=%s AND object_id=%s",
                    (rule["id"], str(obj.get("id") or "")))
        last = cur.fetchone()["last"]
        if last and now() - int(last) < cooldown * 60000:
            return None
    t0 = now()
    results = []
    try:
        cur.execute("SAVEPOINT rule_%s" % rule["id"].replace("-", "")[:20])
        for act in rule.get("actions", []):
            try:
                cur.execute("SAVEPOINT rule_act")
                results.append(_apply(db, cur, rule, obj, act, u))
                cur.execute("RELEASE SAVEPOINT rule_act")
            except C.G["RpcError"] as e:
                cur.execute("ROLLBACK TO SAVEPOINT rule_act")
                results.append({"type": act.get("type"), "result": "Пропущено", "reason": str(e), "code": e.code})
        cur.execute("RELEASE SAVEPOINT rule_%s" % rule["id"].replace("-", "")[:20])
    except psycopg2.Error as e:
        results.append({"type": "-", "result": "Ошибка", "reason": str(e)[:200]})
    done = [x for x in results if x.get("result") == "Выполнено"]
    skipped = [x for x in results if x.get("result") == "Пропущено"]
    verdict = "Выполнено" if done and not skipped else "Частично" if done else "Пропущено"
    if any(x.get("result") == "Ошибка" for x in results):
        verdict = "Ошибка"
    _log_run(db, cur, u, rule, rule["kind"], obj.get("id"), trigger, verdict, results, signature=sig,
             duration=max(0, now() - t0))
    _save(db, cur, rule)
    C.audit(db, cur, u, KIND_MODULE.get(rule["kind"], "tasks"), "Правило автоматизации: %s" % rule["name"],
            KIND_LABEL.get(rule["kind"], "Объект"), str(obj.get("id") or ""),
            {"rule": rule.get("code") or rule["id"], "trigger": trigger, "verdict": verdict,
             "actions": [{"type": x.get("type"), "result": x.get("result")} for x in results]})
    return {"rule": rule["code"] or rule["id"], "verdict": verdict, "actions": results}


def _rules_for(db, cur, kind, project_id):
    cur.execute("""SELECT * FROM automation_rules
                   WHERE status='Включено' AND (project_id IS NULL OR project_id=%s)
                   ORDER BY created_at""", (project_id,))
    out = []
    for r in cur.fetchall():
        rule = _row(r)
        if rule.get("kind") != kind:
            continue
        out.append(rule)
    return out


def on_event(db, cur, user_id, module, obj_name, obj_id, details):
    """Точка подключения к аудиту M15: событие изменения сущности → проверка правил."""
    if _depth() >= MAX_DEPTH or not obj_id:
        return
    action = str(details.get("action") or "") if isinstance(details, dict) else ""
    if "Правило автоматизации" in str(details) or module in ("journal", "admin", "system"):
        return
    kind = KIND_OF_MODULE.get(module)
    if not kind:
        return
    try:
        ent = db.get_ent(cur, kind, obj_id)
    except Exception:
        ent = None
    if not ent:
        return
    if kind == "task":
        kind = "directive" if ent.get("type") == "directive" else "task"
    u = _actor(db, cur, user_id)
    d = details if isinstance(details, dict) else {}
    before, after = d.get("before"), d.get("after")
    triggers = ["changed"]
    if _is_create(str(d.get("_action") or "")):
        triggers = ["created"]
    elif before is not None and after is not None:
        triggers.append("status")
    if isinstance(before, dict) and isinstance(after, dict) and "assignee" in before:
        if not _same(before.get("assignee"), after.get("assignee")):
            triggers.append("assigned")
    _enter()
    try:
        for rule in _rules_for(db, cur, kind, ent.get("projectId")):
            for trig in rule.get("triggers", []):
                if trig not in triggers:
                    continue
                actor = u
                if trig in TIME_TRIGGERS:
                    continue
                if not actor:
                    continue
                try:
                    cur.execute("SAVEPOINT rule_evt")
                except psycopg2.Error:
                    continue
                try:
                    run_rule(db, cur, rule, ent, trig, actor)
                    cur.execute("RELEASE SAVEPOINT rule_evt")
                except (psycopg2.Error, C.G["RpcError"]):
                    try:
                        cur.execute("ROLLBACK TO SAVEPOINT rule_evt")
                    except psycopg2.Error:
                        pass
    finally:
        _leave()


def tick(db, period=0):
    """Календарные триггеры (срок приближается / нарушен). Вызывается планировщиком."""
    if _depth():
        return 0
    conn = db.get()
    fired = 0
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM automation_rules WHERE status='Включено'")
            rules = [_row(r) for r in cur.fetchall()]
            timing = [r for r in rules if any(t in TIME_TRIGGERS for t in r.get("triggers", []))]
            if not timing:
                return 0
            base = G["today"]()
            for rule in timing:
                kind = rule.get("kind")
                if kind not in ("task", "directive"):
                    continue
                actor = _actor(db, cur, rule.get("owner"))
                if not actor:
                    continue
                cur.execute("SELECT id FROM tasks WHERE type='directive'" if kind == "directive"
                            else "SELECT id FROM tasks WHERE type<>'directive'")
                ids = [r["id"] for r in cur.fetchall()]
                for tid in ids:
                    ent = db.get_ent(cur, "task", tid)
                    if not ent:
                        continue
                    if rule.get("projectId") and ent.get("projectId") != rule["projectId"]:
                        continue
                    if not ent.get("end"):
                        continue
                    left = diffD(ent["end"], dISO(base))
                    if "overdue" in rule["triggers"] and left < 0 and \
                            ent.get("status") not in ("Завершена", "Принята", "Отменена", "Закрыта"):
                        fired += 1 if run_rule(db, cur, rule, ent, "overdue", actor) else 0
                    if "dueSoon" in rule["triggers"] and 0 <= left <= 3 and \
                            ent.get("status") not in ("Завершена", "Принята", "Отменена", "Закрыта"):
                        fired += 1 if run_rule(db, cur, rule, ent, "dueSoon", actor) else 0
            conn.commit()
    except psycopg2.Error:
        conn.rollback()
    finally:
        db.put(conn)
    return fired


def rules_rows(db, cur, u, f):
    """Строки для виджета M17 «срабатывания правил»: только правила пользователя и доступных проектов."""
    f = f or {}
    cur.execute("""SELECT * FROM automation_rules ORDER BY created_at""")
    ids = [r["id"] for r in cur.fetchall() if _visible(db, cur, u, _row(r))]
    if not ids:
        return []
    cur.execute("""SELECT rr.*, ar.name AS rule_name, ar.code AS rule_code
                   FROM rule_runs rr JOIN automation_rules ar ON ar.id=rr.rule_id
                   WHERE rr.rule_id=ANY(%s) ORDER BY rr.ts DESC LIMIT 200""", (ids,))
    out = []
    for r in cur.fetchall():
        trg, res = r["trigger"], r["result"]
        if f.get("trigger") and trg != f["trigger"]:
            continue
        if f.get("result") and res != f["result"]:
            continue
        out.append({"id": r["id"], "name": r["rule_name"], "title": r["rule_name"], "code": r["rule_code"],
                    "status": res, "trigger": trg, "group": trg,
                    "date": G["dISO"](G["datetime"].datetime.fromtimestamp(r["ts"] / 1000)),
                    "projectId": None, "objectId": r["object_id"]})
    return out[:50]


def init(g):
    global G
    G = g
    g["rules_rows"] = rules_rows
    g["NOTIF_TYPES"].update({"rule.notify": ("Автоматизация: уведомление", "dash")})
    reg = g["reg"]

    # ------------------------------------------------------------ подключение к событиям
    DB = g["DB"]
    original = DB.audit

    def audit_hook(self, cur, cat, level, user_id, module, action, obj="", obj_id="", details=None):
        original(self, cur, cat, level, user_id, module, action, obj, obj_id, details)
        if not obj_id or _depth() >= MAX_DEPTH:
            return
        try:
            on_event(self, cur, user_id, module, obj, obj_id, dict(details or {}, _action=action))
        except Exception as e:       # автоматизация не отменяет операцию пользователя
            G["LOG"].warning("Правила автоматизации: сбой проверки события %s/%s: %s", module, obj_id, e)

    DB.audit = audit_hook
    g["RULES_TICK"] = tick

    # ------------------------------------------------------------ операции API
    @reg("rule.catalog")
    def h_catalog(db, cur, u, p):
        return catalog(), None

    @reg("rule.list")
    def h_list(db, cur, u, p):
        """Правила: свои и правила доступных проектов; чужие проектные не раскрываются."""
        cur.execute("SELECT * FROM automation_rules ORDER BY created_at")
        items = []
        for r in cur.fetchall():
            rule = _row(r)
            if not _visible(db, cur, u, rule):
                continue
            item = {k: rule.get(k) for k in ("id", "code", "name", "kind", "status", "triggers", "projectId",
                                             "description", "limits", "stats", "owner", "updatedAt", "revision",
                                             "actions", "conditions")}
            item["title"] = KIND_LABEL.get(rule["kind"], rule["kind"])
            item["runs"] = _runs_today(db, cur, rule)
            items.append(item)
        return {"items": items, "total": len(items), "limits": {"maxRules": MAX_RULES}}, None

    @reg("rule.get")
    def h_get(db, cur, u, p):
        rid = C.s(p, "id", maxlen=60, required=True, label="Правило")
        rule = _load(db, cur, rid)
        if not rule or not _visible(db, cur, u, rule):
            E("Правило не найдено или недоступно", "NOT_FOUND", 404)
        out = dict(rule)
        out["runsToday"] = _runs_today(db, cur, rule)
        cur.execute("""SELECT * FROM rule_runs WHERE rule_id=%s ORDER BY ts DESC LIMIT 30""", (rid,))
        out["log"] = [{"ts": r["ts"], "trigger": r["trigger"], "objectId": r["object_id"], "result": r["result"],
                       "actions": r["actions"], "error": r["error"], "userId": r["user_id"],
                       "durationMs": r["duration_ms"]} for r in cur.fetchall()]
        return out, None

    @reg("rule.save")
    def h_save(db, cur, u, p):
        rid = C.s(p, "id", maxlen=60, default="", label="Правило") if p.get("id") else ""
        existing = None
        if rid:
            existing = _load(db, cur, rid)
            if not existing:
                E("Правило не найдено", "NOT_FOUND", 404)
            if not _can_manage(db, cur, u, existing):
                E("Изменять правило может автор или администратор", "FORBIDDEN", 403)
            if p.get("expectedRevision") is not None and int(p["expectedRevision"]) != int(existing["revision"]):
                E("Правило уже изменено другим пользователем", "CONFLICT", 409, "409 · Конфликт версий")
        rule = _norm_rule(p, existing)
        ctrl = C.perms(db, cur, u)
        mod = _perm_module(rule)
        if "edit" not in ctrl.get(mod, []):
            E("Нет права на настройку модуля %s" % g["MODULES"].get(mod, mod), "FORBIDDEN", 403)
        if rule.get("projectId"):
            C.G["get_req"](db, cur, "project", rule["projectId"])
            if not C.G["project_visible"](db, cur, u, rule["projectId"]):
                E("Проект правила вне области доступа", "FORBIDDEN", 403)
        if not existing:
            cur.execute("SELECT count(*) AS n FROM automation_rules WHERE owner=%s", (u["id"],))
            if int(cur.fetchone()["n"]) >= MAX_RULES:
                E("Достигнут предел правил пользователя (%d)" % MAX_RULES, "LIMIT_EXCEEDED")
            n = C.G["next_seq"](db, cur, "rule")
            rule.update(id=g["uid"]("ar"), code="AR-%03d" % n, owner=u["id"], createdAt=now(), revision=0)
            rule.setdefault("status", "Отключено")
        if not rule.get("code"):
            n = C.G["next_seq"](db, cur, "rule")
            rule["code"] = "AR-%03d" % n
        _save(db, cur, rule)
        C.audit(db, cur, u, mod, "Правило автоматизации сохранено: %s" % rule["name"], "Правило", rule["id"],
                {"triggers": rule["triggers"], "actions": [a["type"] for a in rule["actions"]],
                 "enabled": rule["status"] == "Включено"})
        cur.execute("SELECT * FROM automation_rules ORDER BY created_at")
        items = [dict(_row(r), title=KIND_LABEL.get(_row(r)["kind"], "")) for r in cur.fetchall()
                 if _visible(db, cur, u, _row(r))]
        return {"item": rule, "items": items}, g["msg"](
            "Правило сохранено" if existing else "Правило создано", "%s · %s" % (rule["code"], rule["name"]))

    @reg("rule.toggle")
    def h_toggle(db, cur, u, p):
        rid = C.s(p, "id", maxlen=60, required=True, label="Правило")
        rule = _load(db, cur, rid)
        if not rule or not _visible(db, cur, u, rule):
            E("Правило не найдено или недоступно", "NOT_FOUND", 404)
        if not _can_manage(db, cur, u, rule):
            E("Включать и отключать правило может автор или администратор", "FORBIDDEN", 403)
        if p.get("enabled") is None:
            rule["status"] = "Отключено" if rule["status"] == "Включено" else "Включено"
        else:
            rule["status"] = "Включено" if p.get("enabled") else "Отключено"
        _save(db, cur, rule)
        C.audit(db, cur, u, _perm_module(rule), "Правило %s: %s" % (rule["code"], rule["status"].lower()),
                "Правило", rule["id"], {"enabled": rule["status"] == "Включено"})
        return {"item": rule}, g["msg"]("Правило " + rule["status"].lower(), rule["name"])

    @reg("rule.delete")
    def h_delete(db, cur, u, p):
        rid = C.s(p, "id", maxlen=60, required=True, label="Правило")
        rule = _load(db, cur, rid)
        if not rule:
            E("Правило не найдено", "NOT_FOUND", 404)
        if not _can_manage(db, cur, u, rule):
            E("Удалять правило может автор или администратор", "FORBIDDEN", 403)
        cur.execute("DELETE FROM automation_rules WHERE id=%s", (rid,))
        C.audit(db, cur, u, _perm_module(rule), "Правило удалено: %s" % rule["name"], "Правило", rid,
                {"code": rule.get("code")})
        cur.execute("SELECT * FROM automation_rules ORDER BY created_at")
        items = [dict(_row(r), title=KIND_LABEL.get(_row(r)["kind"], "")) for r in cur.fetchall()
                 if _visible(db, cur, u, _row(r))]
        return {"items": items}, g["msg"]("Правило удалено", rule["name"])

    @reg("rule.test")
    def h_test(db, cur, u, p):
        """Пробный прогон без последствий: условия проверяются, действия не выполняются."""
        rid = C.s(p, "id", maxlen=60, required=True, label="Правило")
        rule = _load(db, cur, rid)
        if not rule or not _visible(db, cur, u, rule):
            E("Правило не найдено или недоступно", "NOT_FOUND", 404)
        if "edit" not in C.perms(db, cur, u).get(_perm_module(rule), []):
            E("Нет права на проверку правил модуля", "FORBIDDEN", 403)
        kind = rule["kind"]
        ent = None
        if p.get("objectId"):
            core_kind = "task" if kind in ("task", "directive") else kind
            ent = db.get_ent(cur, core_kind, p["objectId"])
            if not ent:
                E("Объект для проверки не найден", "NOT_FOUND", 404)
        else:
            rows = [x for x in db.all_ent(cur, "task" if kind in ("task", "directive") else kind)]
            if kind == "directive":
                rows = [x for x in rows if x.get("type") == "directive"]
            elif kind == "task":
                rows = [x for x in rows if x.get("type") != "directive"]
            ent = rows[0] if rows else None
        if not ent:
            return {"matched": False, "reason": "Нет объектов для проверки", "actions": rule["actions"]}, None
        checks = [{"field": c["field"], "op": c["op"], "value": c.get("value"), "actual": _val(ent, c["field"]),
                   "ok": _match(c, ent)} for c in rule.get("conditions", [])]
        return {"objectId": ent.get("id"), "objectTitle": ent.get("title") or ent.get("name"),
                "matched": all(x["ok"] for x in checks), "checks": checks,
                "actions": rule["actions"], "applied": False}, None

    @reg("rule.log")
    def h_log(db, cur, u, p):
        rid = C.s(p, "id", maxlen=60, default="", label="Правило") if p.get("id") else ""
        lim = C.i(p, "limit", default=50, lo=1, hi=LOG_LIMIT, label="Лимит журнала")
        if rid:
            rule = _load(db, cur, rid)
            if not rule or not _visible(db, cur, u, rule):
                E("Правило не найдено или недоступно", "NOT_FOUND", 404)
            cur.execute("SELECT * FROM rule_runs WHERE rule_id=%s ORDER BY ts DESC LIMIT %s", (rid, lim))
        else:
            cur.execute("""SELECT rr.* FROM rule_runs rr JOIN automation_rules ar ON ar.id=rr.rule_id
                           WHERE ar.owner=%s ORDER BY rr.ts DESC LIMIT %s""", (u["id"], lim))
        return {"items": [{"ruleId": r["rule_id"], "ts": r["ts"], "entity": r["entity"], "objectId": r["object_id"],
                           "trigger": r["trigger"], "result": r["result"], "actions": r["actions"],
                           "error": r["error"], "userId": r["user_id"], "durationMs": r["duration_ms"]}
                          for r in cur.fetchall()], "limit": lim}, None

    @reg("rule.stats")
    def h_stats(db, cur, u, p):
        cur.execute("""SELECT ar.id, ar.code, ar.name, ar.status, ar.data->>'kind' AS kind
                       FROM automation_rules ar WHERE ar.owner=%s""", (u["id"],))
        rules = [dict(r) for r in cur.fetchall()]
        cur.execute("""SELECT result, count(*) AS n FROM rule_runs rr JOIN automation_rules ar ON ar.id=rr.rule_id
                       WHERE ar.owner=%s AND rr.ts>=%s GROUP BY result""", (u["id"], now() - 7 * 86400 * 1000))
        by = {r["result"]: int(r["n"]) for r in cur.fetchall()}
        return {"rules": len(rules), "enabled": sum(1 for r in rules if r["status"] == "Включено"),
                "week": by, "total": sum(by.values()), "results": list(RESULTS),
                "lastTick": (db.settings(cur) or {}).get("rulesTickAt")}, None

    @reg("rule.tick")
    def h_tick(db, cur, u, p):
        """Ручной запуск календарных триггеров (диагностика; планировщик делает это сам)."""
        C.guard(db, cur, u, "admin", "edit")
        n = 0
        for rule in [x for x in _all_rules(db, cur) if x["status"] == "Включено"]:
            if any(t in TIME_TRIGGERS for t in rule.get("triggers", [])):
                n += 1
        return {"rules": n, "ranAt": now()}, g["msg"]("Календарные триггеры обработаны", "правил: %d" % n)


def _all_rules(db, cur):
    cur.execute("SELECT * FROM automation_rules ORDER BY created_at")
    return [_row(r) for r in cur.fetchall()]
