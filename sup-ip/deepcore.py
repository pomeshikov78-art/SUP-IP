# -*- coding: utf-8 -*-
"""СУП-ИП · общий слой углубления функциональных модулей M00–M13 (v1.30.0).

Принцип владения данными не меняется: единственный владелец — серверная БД PostgreSQL,
клиент получает проекцию по правам. Этот модуль даёт предметным модулям (deep_plan,
deep_res, deep_ctrl, deep_labor, deep_docs, deep_reports) единые механизмы:

  * реестр сущностей единой формы (ключевые колонки + полный состав карточки в JSONB);
  * серверную проверку прав на каждую операцию через ядро (guard/can) и область доступа;
  * оптимистичную блокировку по ревизии записи (expectedRevision → 409 CONFLICT);
  * массовые операции с пообъектной проверкой прав и протоколом отказов;
  * централизованный аудит M15 и выгрузку документов через docgen;
  * персональные настройки представлений (сохранённые фильтры, колонки, стартовая панель).

Произвольный SQL и обход проекции ACL запрещены: любые выборки идут через этот слой.
"""
import contextvars
import copy
import datetime
import json
import math

G = {}
KINDS = {}
COLLECTIONS = []          # функции расширения снимка состояния
REV_PREFIX = {}           # префикс операции → вид сущности для expectedRevision


# Типы уведомлений углублённых модулей. Ядро доставляет только зарегистрированные
# типы (notify() отбрасывает неизвестные), поэтому каталог расширяется при подключении.
DEEP_NOTIF_TYPES = {
    "task.coassignee":      ("Назначено соисполнение задачи", "tasks"),
    "task.reopen":          ("Задача возвращена на доработку", "tasks"),
    "calendar.moved":       ("Перенос события календаря", "calendar"),
    "calendar.cancelled":   ("Отмена события календаря", "calendar"),
    "calendar.series":      ("Изменение серии событий", "calendar"),
    "control.assigned":     ("Назначена контрольная точка", "control"),
    "control.check":        ("Контрольная точка на проверке", "control"),
    "control.result":       ("Результат контрольной точки", "control"),
    "control.remark":       ("Замечание по контрольной точке", "control"),
    "control.deviation":    ("Назначено отклонение", "control"),
    "control.escalation":   ("Эскалация по отклонению", "control"),
    "control.action":       ("Назначено корректирующее мероприятие", "control"),
    "doc.route":            ("Документ на согласование по маршруту", "docs"),
    "doc.route.result":     ("Результат шага маршрута документа", "docs"),
    "time.sheet":           ("Табель ожидает утверждения", "time"),
    "time.sheet.result":    ("Табель рассмотрен", "time"),
    "report.review":        ("Отчёт на согласование", "reports"),
    "report.review.result": ("Результат согласования отчёта", "reports"),
    "report.ready":         ("Готов периодический отчёт", "reports"),
    "resource.conflict":    ("Выявлен конфликт ресурсов", "resources"),
}


def init(g):
    """Подключение к ядру сервера (вызывается один раз при старте)."""
    global G
    G = g
    g["NOTIF_TYPES"].update(DEEP_NOTIF_TYPES)
    _install_revision_hook()


# ---------------------------------------------------------------- доступ к ядру
def E(message, code="VALIDATION", status=400, title="Операция отклонена"):
    raise G["RpcError"](message, title, status, code)


def now():
    return G["now_ms"]()


def uid(prefix):
    return G["uid"](prefix)


def today():
    return G["dISO"](G["today"]())


def D(offset):
    return G["D"](offset)


def parseD(s):
    return G["parseD"](s)


def dISO(d):
    return G["dISO"](d)


def diffD(a, b):
    return G["diffD"](a, b)


def workdays(a, b):
    return G["workdays"](a, b)


def isWk(s):
    return G["isWk"](s)


def clone(x):
    return copy.deepcopy(x)


def guard(db, cur, u, mod, op, obj=None):
    G["guard"](db, cur, u, mod, op, obj)


def can(db, cur, u, mod, op, obj=None):
    return G["can"](db, cur, u, mod, op, obj)


def perms(db, cur, u):
    return G["role_perms_of"](db, cur, u)


def project(db, cur, id_):
    return G["get_req"](db, cur, "project", id_)


def task(db, cur, id_):
    return G["get_req"](db, cur, "task", id_)


def user_row(db, cur, id_):
    cur.execute("SELECT id,name,role,position,department,capacity,blocked,absences FROM users WHERE id=%s", (id_,))
    r = cur.fetchone()
    if not r:
        E("Сотрудник не найден: %s" % id_, "NOT_FOUND", 404)
    return dict(r)


def users_all(db, cur):
    cur.execute("SELECT id,name,role,position,department,capacity,blocked,absences FROM users ORDER BY id")
    return [dict(r) for r in cur.fetchall()]


def audit(db, cur, u, module, action, obj="", obj_id="", details=None, cat="BUSINESS", level="info"):
    db.audit(cur, cat, level, u["id"], module, action, obj, obj_id, details or {})


def notify(db, cur, user_id, type_, title, body="", obj="", obj_id="", dedupe=None):
    G["notify"](db, cur, user_id, type_, title, body, obj, obj_id, dedupe=dedupe)


def notify_many(db, cur, user_ids, type_, title, body="", obj="", obj_id="", dedupe_suffix=""):
    G["notify_many"](db, cur, [x for x in dict.fromkeys(user_ids) if x], type_, title, body, obj, obj_id,
                    dedupe_suffix=dedupe_suffix)


def approvers(db, cur, module):
    return G["_approvers"](db, cur, module)


def msg(title, sub="", tone="ok"):
    return G["msg"](title, sub, tone)


def s(p, key, default="", maxlen=2000, required=False, label=None):
    return G["api_str"](p, key, default=default, maxlen=maxlen, required=required, label=label or key)


def i(p, key, default=None, lo=None, hi=None, label=None):
    return G["api_int"](p, key, default=default, lo=lo, hi=hi, label=label or key)


def n(p, key, default=None, lo=None, hi=None, label=None):
    return G["api_num"](p, key, default=default, lo=lo, hi=hi, label=label or key)


def lst(p, key, default=None, maxlen=1000, label=None):
    return G["api_list"](p, key, default=default, maxlen=maxlen, label=label or key)


def date(s_, label="дата"):
    G["check_date"](s_, label)
    return s_


def date_range(a, b, label="Период"):
    date(a, label + " (начало)")
    date(b, label + " (окончание)")
    if b < a:
        E("%s: окончание раньше начала" % label)
    return a, b


def days_between(a, b):
    """Календарные дни включительно (используется в расчётах загрузки и прогнозов)."""
    return max(0, diffD(b, a) + 1)


def overlap(a1, a2, b1, b2):
    return max(a1, b1) <= min(a2, b2)


def clip_period(a1, a2, b1, b2):
    lo, hi = max(a1, b1), min(a2, b2)
    return (lo, hi) if lo <= hi else None


def workdays_in(a, b, calendar=None):
    """Рабочие дни периода по календарю ресурса (по умолчанию — пятидневка)."""
    if b < a:
        return 0
    wd = set((calendar or {}).get("workdays") or [1, 2, 3, 4, 5])
    hol = set((calendar or {}).get("holidays") or [])
    exc = {x["date"]: x for x in ((calendar or {}).get("exceptions") or [])}
    total, d = 0.0, parseD(a)
    end = parseD(b)
    while d <= end:
        iso = dISO(d)
        if iso in exc:
            total += 1 if float(exc[iso].get("hours") or 0) > 0 else 0
        elif iso in hol:
            pass
        elif (d.weekday() + 1) in wd:
            total += 1
        d += datetime.timedelta(days=1)
    return total


# ---------------------------------------------------------------- реестр сущностей
def register(kind, table, module, prefix, seq, scope="project", title=""):
    KINDS[kind] = dict(table=table, module=module, prefix=prefix, seq=seq, scope=scope, title=title or kind)
    REV_PREFIX[seq] = kind
    return KINDS[kind]


CORE_KEYS = ("id", "code", "name", "projectId", "owner", "status", "createdAt", "updatedAt", "revision")


def data_part(o):
    """Прикладная часть записи (без служебных полей) — основа значений по умолчанию."""
    return {k: v for k, v in (o or {}).items() if k not in CORE_KEYS}


def spec(kind):
    if kind not in KINDS:
        E("Неизвестный вид сущности: %s" % kind, "BAD_KIND")
    return KINDS[kind]


def row2obj(kind, r):
    o = dict(r.get("data") or {})
    o.update(id=r["id"], code=r["code"], name=r["name"], projectId=r["project_id"], owner=r["owner"],
             status=r["status"], createdAt=r["created_at"], updatedAt=r["updated_at"], revision=r["revision"])
    return o


def all_rows(db, cur, kind, where="", params=()):
    t = spec(kind)["table"]
    cur.execute("SELECT * FROM %s %s ORDER BY created_at, id" % (t, where), params)
    return [row2obj(kind, r) for r in cur.fetchall()]


def find(db, cur, kind, id_):
    t = spec(kind)["table"]
    cur.execute("SELECT * FROM %s WHERE id=%%s" % t, (id_,))
    r = cur.fetchone()
    return row2obj(kind, r) if r else None


def get(db, cur, kind, id_):
    o = find(db, cur, kind, id_)
    if not o:
        E("Запись не найдена: %s" % id_, "NOT_FOUND", 404)
    return o


def visible(db, cur, u, kind, o, policy=None):
    """Проекция области доступа: модуль + проект + владелец (для персональных реестров)."""
    sp = spec(kind)
    if "view" not in perms(db, cur, u).get(sp["module"], []):
        return False
    if sp["scope"] == "owner":
        return o.get("owner") == u["id"] or u["role"] in ("admin", "head") or \
            "approve" in perms(db, cur, u).get(sp["module"], [])
    if u["role"] in ("admin", "head"):
        return True
    pid = o.get("projectId")
    if pid:
        return G["project_visible"](db, cur, u, pid, policy)
    if sp["scope"] == "global":
        return True
    return o.get("owner") == u["id"] or bool(G["access_policy"](db, cur, u)["projects"])


def list_visible(db, cur, u, kind, where="", params=()):
    policy = G["access_policy"](db, cur, u)
    return [o for o in all_rows(db, cur, kind, where, params) if visible(db, cur, u, kind, o, policy)]


def readable(db, cur, u, kind, id_):
    o = get(db, cur, kind, id_)
    if not visible(db, cur, u, kind, o):
        E("Запись недоступна вашей роли", "FORBIDDEN", 403)
    return o


def writable(db, cur, u, kind, o, op="edit"):
    sp = spec(kind)
    guard(db, cur, u, sp["module"], op, {"projectId": o.get("projectId")} if o.get("projectId") else None)
    if not visible(db, cur, u, kind, o):
        E("Запись недоступна вашей роли", "FORBIDDEN", 403)
    if sp["scope"] == "owner" and o.get("owner") != u["id"] and op in ("edit", "delete") and u["role"] not in ("admin", "head"):
        E("Изменять можно только собственные записи", "FORBIDDEN", 403)
    return o


def new_obj(db, cur, u, kind, p):
    sp = spec(kind)
    num = G["next_seq"](db, cur, sp["seq"])
    return dict(id=uid(sp["seq"]), code="%s-%03d" % (sp["prefix"], num), name="", projectId=p.get("projectId") or None,
                owner=u["id"], status="", createdAt=now(), updatedAt=now(), revision=0)


def save(db, cur, kind, o):
    """Запись с повышением ревизии: конкурентное изменение обнаруживается до применения."""
    t = spec(kind)["table"]
    core = ("id", "code", "name", "projectId", "owner", "status", "createdAt", "updatedAt", "revision")
    data = {k: v for k, v in o.items() if k not in core}
    rev = int(o.get("revision") or 0) + 1
    o["revision"] = rev
    o["updatedAt"] = now()
    import psycopg2.extras
    cur.execute("""INSERT INTO %s(id,code,name,project_id,owner,status,data,created_at,updated_at,revision)
                   VALUES(%%s,%%s,%%s,%%s,%%s,%%s,%%s,%%s,%%s,%%s)
                   ON CONFLICT (id) DO UPDATE SET code=EXCLUDED.code,name=EXCLUDED.name,
                     project_id=EXCLUDED.project_id,owner=EXCLUDED.owner,status=EXCLUDED.status,
                     data=EXCLUDED.data,updated_at=EXCLUDED.updated_at,revision=EXCLUDED.revision""" % t,
                (o["id"], o.get("code") or "", o.get("name") or "", o.get("projectId"), o.get("owner"),
                 o.get("status") or "", psycopg2.extras.Json(data), o.get("createdAt") or now(), o["updatedAt"], rev))
    return o


def drop(db, cur, kind, id_):
    cur.execute("DELETE FROM %s WHERE id=%%s" % spec(kind)["table"], (id_,))


def check_rev(db, cur, kind, p):
    exp = p.get("expectedRevision")
    if exp is None or not p.get("id"):
        return
    exp = i(p, "expectedRevision", lo=1, label="Ожидаемая ревизия")
    o = find(db, cur, kind, p["id"])
    if o and int(o.get("revision") or 1) != exp:
        E("Запись уже изменена другим пользователем (ревизия %d вместо %d). Данные обновлены — повторите действие."
          % (o["revision"], exp), "CONFLICT", 409, "409 · Конфликт версий")


def _install_revision_hook():
    """Оптимистичная блокировка для реестров углублённых модулей (ядро проверяет свои сущности)."""
    core = G["check_revision"]

    def hook(db, cur, action, payload):
        prefix = action.split(".")[0]
        kind = REV_PREFIX.get(prefix)
        if kind and isinstance(payload, dict) and payload.get("expectedRevision") is not None and payload.get("id"):
            check_rev(db, cur, kind, payload)
            return
        return core(db, cur, action, payload)
    G["check_revision"] = hook


def history(o, u, action, details=None):
    h = o.setdefault("history", [])
    h.append(dict(ts=now(), by=u["id"], action=action, details=details or {}))
    if len(h) > 400:
        del h[:-400]
    return o


# ---------------------------------------------------------------- массовые операции
def bulk(db, cur, u, kind, ids, apply, op="edit", limit=500):
    """Массовая операция: права проверяются по каждому объекту, отказы не прерывают остальные.

    Возвращает протокол: применённые записи и причины отказа — он же пишется в аудит M15.
    """
    ids = lst({"ids": ids}, "ids", maxlen=limit, label="Список записей")
    if not ids:
        E("Не выбрано ни одной записи")
    done, failed = [], []
    for id_ in dict.fromkeys(ids):
        try:
            o = get(db, cur, kind, id_)
            writable(db, cur, u, kind, o, op)
            done.append(apply(o))
        except G["RpcError"] as e:
            failed.append({"id": id_, "code": e.code, "message": str(e)})
    return {"updated": len(done), "failed": failed, "items": done, "requested": len(ids)}


def bulk_core(db, cur, u, kind, ids, apply, module, op="edit", limit=500):
    """Массовая операция над сущностями ядра (проекты, задачи, записи трудозатрат)."""
    ids = lst({"ids": ids}, "ids", maxlen=limit, label="Список записей")
    if not ids:
        E("Не выбрано ни одной записи")
    done, failed = [], []
    for id_ in dict.fromkeys(ids):
        try:
            o = G["get_req"](db, cur, kind, id_)
            guard(db, cur, u, module, op, o)
            done.append(apply(o))
        except G["RpcError"] as e:
            failed.append({"id": id_, "code": e.code, "message": str(e)})
    return {"updated": len(done), "failed": failed, "items": done, "requested": len(ids)}


# ---------------------------------------------------------------- выгрузка документов
FORMATS = ("xlsx", "csv", "pdf", "docx", "html")


def export(db, cur, u, module, title, headers, rows, fmt="xlsx", subtitle="", meta=None):
    guard(db, cur, u, module, "export")
    fmt = (fmt or "xlsx").lower()
    if fmt not in FORMATS:
        E("Формат выгрузки: %s" % ", ".join(FORMATS))
    docgen = G["docgen"]
    if docgen is None:
        E("Генератор документов недоступен", "NO_DOCGEN", 503)
    d = docgen.Document(title, subtitle=subtitle or "СУП-ИП · %s" % today(), meta=meta or [])
    d.table(headers, rows)
    data = docgen.render(d, fmt)
    audit(db, cur, u, module, "Выгрузка: %s" % title, "Отчёт", "", {"format": fmt, "rows": len(rows)}, cat="INTEGRATION")
    return {"name": "%s.%s" % (title, fmt), "base64": G["base64"].b64encode(data).decode(),
            "format": fmt, "rows": len(rows)}


def parse_table(text, delimiter=None):
    """Разбор табличных данных импорта (CSV/TSV/выгрузка Excel) без внешних зависимостей."""
    text = (text or "").strip()
    if not text:
        E("Пустой файл импорта")
    lines = [x for x in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if x.strip()]
    delim = delimiter or ("\t" if lines[0].count("\t") > lines[0].count(";") else
                          (";" if lines[0].count(";") >= lines[0].count(",") else ","))
    out = []
    for ln in lines:
        cells, buf, quoted = [], "", False
        for ch in ln:
            if ch == '"':
                quoted = not quoted
            elif ch == delim and not quoted:
                cells.append(buf.strip()); buf = ""
            else:
                buf += ch
        cells.append(buf.strip())
        out.append(cells)
    return out


# ---------------------------------------------------------------- персональные настройки
def prefs(db, cur, user_id, module):
    cur.execute("SELECT data FROM ui_prefs WHERE user_id=%s AND module=%s", (user_id, module))
    r = cur.fetchone()
    return dict(r["data"]) if r else {}


def prefs_set(db, cur, user_id, module, data):
    import psycopg2.extras
    cur.execute("""INSERT INTO ui_prefs(user_id,module,data,updated_at) VALUES(%s,%s,%s,%s)
                   ON CONFLICT (user_id,module) DO UPDATE SET data=EXCLUDED.data, updated_at=EXCLUDED.updated_at""",
                (user_id, module, psycopg2.extras.Json(data), now()))
    return data


# Какие тяжёлые коллекции не нужны в этом ответе (например, стоимость M11 в дельте,
# которая не касалась задач). Контекст, а не глобальный флаг: сервер многопоточный.
SKIP_COLLECTIONS = contextvars.ContextVar("skip_collections", default=frozenset())


def skipped(key):
    return key in SKIP_COLLECTIONS.get()


def collections(fn):
    COLLECTIONS.append(fn)
    return fn


def state_collections(db, cur, user):
    out = {}
    for fn in COLLECTIONS:
        out.update(fn(db, cur, user))
    return out


def json_size(obj, limit=200_000, label="Данные"):
    if len(json.dumps(obj, ensure_ascii=False, default=str)) > limit:
        E("%s: превышен предельный объём записи" % label, "PAYLOAD_TOO_BIG")
    return obj


def num_or_none(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None
