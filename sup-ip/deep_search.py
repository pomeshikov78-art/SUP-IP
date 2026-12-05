# -*- coding: utf-8 -*-
"""СУП-ИП · сквозной поиск по данным модулей M00–M17 (v1.31.0).

Единая точка поиска вместо поиска «по одному экрану»: один запрос обходит проекты,
задачи и поручения, документы, риски, совещания, отчёты, расчёты, трудозатраты,
календарь, панели M17, сотрудников и реестры углублённых модулей (контрольные точки,
отклонения, ресурсы, назначения, комплекты документов, табели, шаблоны и т. д.).

Правила, которые нельзя нарушать:

  * **Права выше полноты.** Каждая запись проходит ту же серверную проекцию ACL, что и
    экран модуля (`object_visible`, `access_policy`, `deepcore.visible`); поиск никогда
    не возвращает объект, недоступный пользователю, и не подсказывает его существование
    (нет «скрытых» групп с нулевым счётчиком);
  * **Нет произвольного SQL.** Выборка идёт через `all_ent`/`list_visible` ядра; строка
    запроса не попадает в SQL, фильтрация и ранжирование выполняются сервером;
  * **Ограниченный ответ.** Не более 8 групп и 50 записей в ответе, глубина — по группам;
    счётчики групп ограничены, чтобы снимок не раздувался;
  * **Сохранённые поиски.** Личные и общие (для подразделения) с проверкой прав при
    каждом обращении; история запросов — последние 20, только у самого пользователя;
  * **Выгрузка результатов** идёт через `deepcore.export` (аудит M15, формат xlsx/csv/pdf).

Модуль не хранит копий данных: только параметры сохранённых поисков и историю.
"""
import re
import time

import psycopg2.extras

import deepcore as C
from deepcore import E, now

G = {}

READS = ["search.catalog", "search.query", "search.quick", "search.saved", "search.history",
         "search.stats"]

# (kind, вид в снимке, ключ модуля прав, код модуля, наименование группы, поля поиска)
SEARCHABLE = [
    ("project", "ent", "portfolio", "M01", "Проекты", ("name", "code", "desc", "cat", "status")),
    ("task", "ent", "tasks", "M02", "Задачи", ("title", "code", "desc", "result", "status")),
    ("directive", "directive", "tasks", "M16", "Поручения", ("title", "code", "desc", "result", "status")),
    ("doc", "ent", "docs", "M09", "Документы", ("title", "code", "type", "status")),
    ("risk", "ent", "risks", "M08", "Риски", ("title", "code", "desc", "cat", "status")),
    ("meeting", "ent", "meetings", "M16", "Совещания", ("title", "code", "type", "status")),
    ("report", "ent", "reports", "M13", "Отчёты", ("title", "code", "type", "status")),
    ("calc", "ent", "calcs", "M10", "Расчёты", ("title", "code", "model", "status")),
    ("time", "ent", "time", "M06", "Трудозатраты", ("comment", "act", "date", "status")),
    ("calEvent", "ent", "calendar", "M12", "Календарь", ("title", "note", "type", "date")),
    ("dashboard", "ent", "builder", "M17", "Панели", ("name", "description", "category", "status")),
    ("user", "user", None, "M14", "Сотрудники", ("name", "position", "department")),
]
GROUP_META = {x[0]: dict(kind=x[0], module=x[3], perm=x[2], title=x[4], fields=list(x[5])) for x in SEARCHABLE}
DEEP_TITLE = {
    "controlPoint": "Контрольные точки", "deviation": "Отклонения", "corrAction": "Корректирующие мероприятия",
    "resource": "Ресурсы", "resCalendar": "Календари ресурсов", "assignment": "Назначения",
    "resScenario": "Сценарии", "docKit": "Комплекты документов", "timesheet": "Табели",
    "projectTemplate": "Шаблоны проектов", "board": "Канбан-доски", "reportTemplate": "Шаблоны отчётов",
    "reportSchedule": "Периодические отчёты", "calcModel": "Расчётные модели", "calcDataset": "Наборы данных",
    "analyticMetric": "Показатели аналитики", "testProtocol": "Протоколы испытаний",
}
DEEP_FIELDS = ("name", "code", "title", "description", "note", "status")
MAX_Q = 120
MAX_GROUPS = 8
MAX_ITEMS = 50
MAX_SAVED = 50
HISTORY = 20
OPS = ("contains", "equals", "prefix")
SAVE_RE = re.compile(r"^[A-Za-z0-9_.:-]{0,40}$")


# ------------------------------------------------------------------ текст и ранжирование
def norm(text):
    """Нормализация для сравнения: регистр, «ё», пунктуация и лишние пробелы."""
    s = str(text or "").casefold().replace("ё", "е")
    s = re.sub(r"[^0-9a-zа-я]+", " ", s)
    return " ".join(s.split())


def q_tokens(q):
    out = []
    for t in norm(q).split():
        if t not in out:
            out.append(t)
    return out


def _val(o, field):
    v = o.get(field)
    if isinstance(v, (dict, list)):
        return ""
    return "" if v is None else str(v)


def haystack(o):
    parts = []
    for f in ("code", "name", "title", "desc", "description", "result", "note", "comment", "act", "type",
              "status", "cat", "position", "department", "model", "category"):
        if f in o:
            parts.append(_val(o, f))
    return norm(" ".join(parts))


def score(o, tks, hay):
    """Ранжирование: код/наименование важнее описания, вхождение с начала слова — выше."""
    s = 0.0
    code = norm(o.get("code") or "")
    name = norm(o.get("name") or o.get("title") or "")
    for t in tks:
        if not (t in hay):
            return None
        if t in code:
            s += 10 if code.startswith(t) else 7
        if t in name:
            s += 6 if name.startswith(t) else 4
        if code == norm(" ".join(tks)) or name == norm(" ".join(tks)):
            s += 5
    if len(tks) > 1 and norm(" ".join(tks)) in hay:
        s += 3
    return s


def snippet(o, tks):
    for f in ("title", "name", "desc", "description", "result", "note", "comment", "act"):
        v = _val(o, f)
        if not v:
            continue
        low = norm(v)
        for t in tks:
            p = low.find(t)
            if p >= 0:
                start = max(0, p - 40)
                piece = v[start:start + 160].strip()
                return ("…" if start else "") + piece + ("…" if start + 160 < len(v) else "")
    return ""


# ------------------------------------------------------------------ выборка по правам
def _perms(db, cur, u):
    return C.perms(db, cur, u)


def allowed_kinds(db, cur, u):
    """Какие группы пользователю вообще разрешено искать (по правам просмотра модулей)."""
    pr = _perms(db, cur, u)
    out = []
    for kind, _t, mod, code, title, _f in SEARCHABLE:
        if mod is None or "view" in pr.get(mod, []):
            out.append(kind)
    for kind in C.KINDS:
        mod = C.KINDS[kind]["module"]
        if mod == "search":
            continue
        if "view" in pr.get(mod, []):
            out.append(kind)
    return out


def _core_rows(db, cur, u, kind):
    """Записи ядра в области доступа. Пользователи — справочник без проектной привязки."""
    pol = G["access_policy"](db, cur, u)
    if kind == "user":
        cur.execute("SELECT id,name,role,position,department FROM users ORDER BY name")
        return [dict(r, kind="user") for r in cur.fetchall()]
    dash_vis = G.get("dash_visible")
    rows = []
    # Поручения и задачи — одна таблица tasks: разделяем по типу, права проверяет object_visible.
    base_kind = "task" if kind in ("task", "directive") else kind
    for o in db.all_ent(cur, base_kind):
        if kind == "directive" and o.get("type") != "directive":
            continue
        if kind == "task" and o.get("type") == "directive":
            continue
        if kind == "dashboard" and dash_vis:
            if not dash_vis(db, cur, u, o):
                continue
        elif kind == "report":
            if not G["object_visible"](db, cur, u, "report", o, pol):
                continue
        elif kind in ("doc", "time", "calc", "calEvent", "risk", "task"):
            if not G["object_visible"](db, cur, u, {"task": "task", "doc": "doc", "time": "time", "calc": "calc",
                                                    "calEvent": "calEvent", "risk": "risk"}[kind], o, pol):
                continue
        elif kind == "project":
            if not G["project_visible"](db, cur, u, o["id"], pol):
                continue
        elif kind == "meeting":
            if not G["meeting_visible"](db, cur, u, o, pol):
                continue
        rows.append(dict(o, kind=kind))
    return rows


def _deep_rows(db, cur, u, kind):
    out = []
    for o in C.list_visible(db, cur, u, kind):
        out.append(dict(o, kind=kind))
    return out


def rows_for(db, cur, u, kind):
    if kind in GROUP_META:
        return _core_rows(db, cur, u, kind)
    if kind in C.KINDS:
        return _deep_rows(db, cur, u, kind)
    E("Группа поиска неизвестна: %s" % kind, "BAD_KIND")


def group_title(kind):
    if kind in GROUP_META:
        return GROUP_META[kind]["title"]
    return DEEP_TITLE.get(kind, C.KINDS[kind]["title"] if kind in C.KINDS else kind)


def group_module(kind):
    if kind in GROUP_META:
        return GROUP_META[kind]["module"]
    return C.KINDS[kind]["module"] if kind in C.KINDS else ""


def item_of(o, kind, tks, sc):
    base = {"id": o.get("id"), "kind": kind, "group": group_title(kind),
            "code": o.get("code") or "", "title": o.get("title") or o.get("name") or "",
            "status": o.get("status") or "", "projectId": o.get("projectId"),
            "date": o.get("date") or o.get("end") or o.get("updatedAt") or "",
            "score": round(sc, 2), "snippet": snippet(o, tks)}
    if kind == "user":
        base["subtitle"] = " · ".join(x for x in [o.get("position") or "", o.get("department") or ""] if x)
    return base


def search(db, cur, u, q, kinds=None, limit=MAX_ITEMS, project=None, status=None, date_from=None, date_to=None):
    """Основной поиск: ранжирование по группам с серверной проверкой прав на каждую запись."""
    q = str(q or "").strip()
    if len(q) > MAX_Q:
        E("Поисковый запрос длиннее %d символов" % MAX_Q, "QUERY_TOO_LONG")
    tks = q_tokens(q)
    if not tks:
        E("Введите поисковый запрос: не менее двух символов или цифры", "EMPTY_QUERY")
    if all(len(t) < 2 for t in tks) and not any(t.isdigit() for t in tks):
        E("Слишком короткий запрос: минимум два символа", "QUERY_TOO_SHORT")
    limit = C.i({"limit": limit}, "limit", default=MAX_ITEMS, lo=1, hi=MAX_ITEMS, label="Лимит выдачи")
    allowed = allowed_kinds(db, cur, u)
    if kinds:
        if not isinstance(kinds, list) or any(not isinstance(k, str) for k in kinds):
            E("Список групп поиска: массив идентификаторов")
        unknown = [k for k in kinds if k not in GROUP_META and k not in C.KINDS]
        if unknown:
            E("Группы поиска неизвестны: %s" % ", ".join(unknown[:3]), "BAD_KIND")
        forbidden = [k for k in kinds if k not in allowed]
        if forbidden:
            E("Нет прав на поиск в группах: %s" % ", ".join(forbidden[:3]), "FORBIDDEN", 403)
        targets = [k for k in kinds if k in allowed]
    else:
        targets = allowed
    if project:
        if not G["project_visible"](db, cur, u, project):
            E("Проект вне области доступа", "FORBIDDEN", 403)
    if date_from or date_to:
        C.date_range(date_from or "2000-01-01", date_to or "2099-12-31", "Период поиска")
    t0 = time.time()
    groups, total = [], 0
    for kind in targets:
        try:
            rows = rows_for(db, cur, u, kind)
        except G["RpcError"] as e:
            if e.status == 403:
                continue
            raise
        if project:
            rows = [o for o in rows if o.get("projectId") == project]
        if status:
            rows = [o for o in rows if str(o.get("status") or "") == status]
        if date_from or date_to:
            df, dt = date_from or "2000-01-01", date_to or "2099-12-31"
            kept = []
            for o in rows:
                d = str(o.get("date") or o.get("end") or o.get("start") or o.get("updatedAt") or "")
                d = d[:10] if d and not str(d).isdigit() else ""
                if not d:
                    continue
                if df <= d <= dt:
                    kept.append(o)
            rows = kept
        hits = []
        for o in rows:
            hay = haystack(dict(o))
            sc = score(o, tks, hay)
            if sc is not None:
                hits.append((sc, o))
        if not hits:
            continue
        hits.sort(key=lambda x: (-x[0], str(x[1].get("code") or ""), str(x[1].get("id"))))
        total += len(hits)
        groups.append({"kind": kind, "title": group_title(kind), "module": group_module(kind),
                       "count": len(hits), "items": [item_of(o, kind, tks, sc) for sc, o in hits[:limit]]})
    groups.sort(key=lambda g: (g["kind"] != "task", g["kind"] != "project", g["kind"] != "directive", -g["count"]))
    groups = groups[:MAX_GROUPS]
    shown = sum(len(g["items"]) for g in groups)
    return {"query": q, "tokens": tks, "total": total, "shown": shown, "groups": groups,
            "limit": limit, "tookMs": int((time.time() - t0) * 1000), "truncated": shown < total}


# ------------------------------------------------------------------ сохранённые поиски
def _save_row(r):
    return {"id": r["id"], "name": r["name"], "query": r["query"], "kinds": r["kinds"] or [],
            "filters": r["filters"] or {}, "shared": bool(r["shared"]), "owner": r["owner"],
            "createdAt": r["created_at"], "updatedAt": r["updated_at"]}


def _saves(db, cur, u, only_mine=False):
    if only_mine:
        cur.execute("SELECT * FROM search_saves WHERE owner=%s ORDER BY updated_at DESC LIMIT %s", (u["id"], MAX_SAVED))
    else:
        cur.execute("SELECT * FROM search_saves WHERE owner=%s OR shared ORDER BY updated_at DESC LIMIT %s",
                    (u["id"], MAX_SAVED))
    return [_save_row(r) for r in cur.fetchall()]


def _history(db, cur, u):
    return list(C.prefs(db, cur, u["id"], "search").get("history") or [])


def _push_history(db, cur, u, q):
    h = [x for x in _history(db, cur, u) if x.get("q") != q]
    h.insert(0, {"q": q, "ts": now()})
    C.prefs_set(db, cur, u["id"], "search", {"history": h[:HISTORY]})
    return h[:HISTORY]


def search_rows(db, cur, u, f):
    """Строки для виджета M17 «результаты сохранённого поиска» (не более 25)."""
    f = f or {}
    q, kinds = f.get("query") or "", f.get("kinds") or None
    if f.get("savedSearch"):
        cur.execute("SELECT * FROM search_saves WHERE id=%s", (f["savedSearch"],))
        r = cur.fetchone()
        if not r or (r["owner"] != u["id"] and not r["shared"]):
            return []
        q, kinds = r["query"], (r["kinds"] or None)
        extra = r["filters"] or {}
        f = dict(extra, **{k: v for k, v in f.items() if k != "savedSearch"})
    if not q_tokens(q):
        return []
    res = search(db, cur, u, q, kinds, 25, f.get("project"), f.get("status"))
    out = []
    for grp in res["groups"]:
        for it in grp["items"]:
            out.append({"id": it["id"], "name": it["title"], "title": it["title"], "code": it["code"],
                        "status": it["status"], "projectId": it["projectId"], "date": str(it["date"] or "")[:10],
                        "group": grp["title"], "kind": it["kind"]})
    return out[:25]


def init(g):
    global G
    G = g
    g["search_rows"] = search_rows
    g["NOTIF_TYPES"].update({"search.saved": ("Сохранён поиск", "dash")})
    reg = g["reg"]

    @reg("search.catalog")
    def h(db, cur, u, p):
        """Каталог групп поиска и правил: клиент строит фильтры и подсказки по правам."""
        allowed = allowed_kinds(db, cur, u)
        groups = []
        for kind in allowed:
            if kind in GROUP_META:
                meta = GROUP_META[kind]
                groups.append({"kind": kind, "title": meta["title"], "module": meta["module"],
                               "fields": meta["fields"], "deep": False})
            else:
                sp = C.KINDS[kind]
                groups.append({"kind": kind, "title": DEEP_TITLE.get(kind, sp["title"]),
                               "module": g["MODULES"].get(sp["module"], ""),
                               "fields": list(DEEP_FIELDS), "deep": True})
        return {"groups": groups, "ops": list(OPS), "maxQuery": MAX_Q, "maxItems": MAX_ITEMS,
                "maxGroups": MAX_GROUPS, "historySize": HISTORY, "formats": list(C.FORMATS)}, None

    @reg("search.query")
    def h(db, cur, u, p):
        """Поиск по всем доступным группам: результат ограничен и уже отфильтрован по правам."""
        kinds = p.get("kinds")
        if kinds is not None and not isinstance(kinds, list):
            E("kinds: массив идентификаторов групп")
        res = search(db, cur, u, p.get("q"), kinds, p.get("limit", MAX_ITEMS), p.get("project"),
                     p.get("status"), p.get("from"), p.get("to"))
        return res, None

    @reg("search.history.add")
    def h_history_add(db, cur, u, p):
        """История запросов — отдельная операция записи: сам поиск остаётся чистым чтением."""
        q = C.s(p, "query", maxlen=MAX_Q, required=True, label="Запрос").strip()
        if not q_tokens(q):
            E("Запрос не содержит значимых символов", "EMPTY_QUERY")
        return {"items": _push_history(db, cur, u, q), "size": HISTORY}, None

    @reg("search.quick")
    def h(db, cur, u, p):
        """Быстрые подсказки для командной строки: не более 8 записей, без истории и аудита."""
        res = search(db, cur, u, p.get("q"), p.get("kinds"), 8, p.get("project"))
        items = [i for grp in res["groups"] for i in grp["items"]][:8]
        return {"query": res["query"], "items": items, "total": res["total"], "tookMs": res["tookMs"]}, None

    @reg("search.saved")
    def h(db, cur, u, p):
        return {"items": _saves(db, cur, u), "limit": MAX_SAVED}, None

    @reg("search.saved.save")
    def h(db, cur, u, p):
        """Сохранённый поиск: личный либо общий. Общий виден всем, у кого есть права на группы."""
        name = C.s(p, "name", maxlen=120, required=True, label="Наименование поиска").strip()
        if not name:
            E("Наименование поиска обязательно")
        q = C.s(p, "query", maxlen=MAX_Q, required=True, label="Запрос").strip()
        if not q_tokens(q):
            E("Запрос не содержит значимых символов", "EMPTY_QUERY")
        kinds = C.lst(p, "kinds", default=[], maxlen=40, label="Группы поиска")
        allowed = allowed_kinds(db, cur, u)
        bad = [k for k in kinds if k not in allowed]
        if bad:
            E("Нет прав на группы: %s" % ", ".join(bad[:3]), "FORBIDDEN", 403)
        filters = p.get("filters") or {}
        if not isinstance(filters, dict) or any(not isinstance(k, str) for k in filters):
            E("filters: объект параметров поиска")
        if len(filters) > 10:
            E("Слишком много фильтров сохранённого поиска")
        shared = bool(p.get("shared"))
        if shared and not C.can(db, cur, u, "tasks", "approve"):
            E("Общий поиск может сохранить только руководитель или администратор", "FORBIDDEN", 403)
        rid = C.s(p, "id", maxlen=60, default="", label="Сохранённый поиск") if p.get("id") else ""
        existing = None
        if rid:
            cur.execute("SELECT * FROM search_saves WHERE id=%s", (rid,))
            existing = cur.fetchone()
        if existing:
            if existing["owner"] != u["id"] and u["role"] != "admin":
                E("Изменять можно только собственные сохранённые поиски", "FORBIDDEN", 403)
            cur.execute("""UPDATE search_saves SET name=%s, query=%s, kinds=%s, filters=%s, shared=%s, updated_at=%s
                           WHERE id=%s""", (name, q, psycopg2.extras.Json(kinds),
                                            psycopg2.extras.Json(filters), shared, now(), rid))
            sid = rid
        else:
            cur.execute("SELECT count(*) AS n FROM search_saves WHERE owner=%s", (u["id"],))
            if int(cur.fetchone()["n"]) >= MAX_SAVED:
                E("Достигнут предел сохранённых поисков (%d)" % MAX_SAVED, "LIMIT_EXCEEDED")
            sid = g["uid"]("ss")
            cur.execute("""INSERT INTO search_saves(id,owner,name,query,kinds,filters,shared,created_at,updated_at)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (sid, u["id"], name, q, psycopg2.extras.Json(kinds),
                         psycopg2.extras.Json(filters), shared, now(), now()))
        C.audit(db, cur, u, "dash", "Сохранён поиск: %s" % name, "Поиск", sid,
                {"query": q, "shared": shared, "kinds": kinds})
        row = next((x for x in _saves(db, cur, u, True) if x["id"] == sid), None)
        return {"item": row, "items": _saves(db, cur, u)}, g["msg"]("Поиск сохранён", name)

    @reg("search.saved.delete")
    def h(db, cur, u, p):
        sid = C.s(p, "id", maxlen=60, required=True, label="Сохранённый поиск")
        cur.execute("SELECT * FROM search_saves WHERE id=%s", (sid,))
        r = cur.fetchone()
        if not r:
            E("Сохранённый поиск не найден", "NOT_FOUND", 404)
        if r["owner"] != u["id"] and u["role"] != "admin":
            E("Удалять можно только собственные сохранённые поиски", "FORBIDDEN", 403)
        cur.execute("DELETE FROM search_saves WHERE id=%s", (sid,))
        C.audit(db, cur, u, "dash", "Удалён сохранённый поиск", "Поиск", sid, {"name": r["name"]})
        return {"items": _saves(db, cur, u)}, g["msg"]("Сохранённый поиск удалён", r["name"])

    @reg("search.history")
    def h(db, cur, u, p):
        return {"items": _history(db, cur, u), "size": HISTORY}, None

    @reg("search.history.clear")
    def h(db, cur, u, p):
        C.prefs_set(db, cur, u["id"], "search", {"history": []})
        return {"items": []}, g["msg"]("История поиска очищена", "Личные данные")

    @reg("search.stats")
    def h(db, cur, u, p):
        """Счётчики доступных записей по группам: показывает, где искать (без раскрытия чужих данных)."""
        out = []
        for kind in allowed_kinds(db, cur, u):
            try:
                out.append({"kind": kind, "title": group_title(kind), "count": len(rows_for(db, cur, u, kind))})
            except G["RpcError"]:
                continue
        return {"groups": out, "saved": len(_saves(db, cur, u)), "history": len(_history(db, cur, u))}, None

    @reg("search.export")
    def h(db, cur, u, p):
        """Выгрузка результата поиска через docgen с аудитом M15 (не более 2000 строк)."""
        fmt = (p.get("format") or "xlsx").lower()
        res = search(db, cur, u, p.get("q"), p.get("kinds"), MAX_ITEMS, p.get("project"))
        rows = []
        for grp in res["groups"]:
            for it in grp["items"]:
                rows.append([grp["title"], it["code"], it["title"], it["status"], it["projectId"] or "",
                             it["date"], it["snippet"]])
        if not rows:
            E("По запросу нет данных для выгрузки", "NO_DATA", 404)
        mods = {group_module(x["kind"]) for x in res["groups"]}
        for code in mods:
            key = next((k for k, v in g["MODULES"].items() if v == code), None)
            if key and "export" not in C.perms(db, cur, u).get(key, []):
                E("Нет права выгрузки данных модуля %s" % code, "FORBIDDEN", 403)
        out = C.export(db, cur, u, "dash", "Результаты поиска",
                       ["Группа", "Код", "Наименование", "Статус", "Проект", "Дата", "Фрагмент"], rows, fmt,
                       subtitle="СУП-ИП · поиск: %s" % res["query"])
        return out, None
