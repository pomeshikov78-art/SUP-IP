# -*- coding: utf-8 -*-
"""Углубление M11 «Аналитика»: стоимостная модель — ставки, план, факт, прогноз (v1.32.0).

Зачем это нужно. Портфель измерялся в часах (`budgetHours`, `planHours`), но руководителю
нужен ответ в деньгах: сколько стоит план, сколько уже потрачено, сколько потребует
остаток и где перерасход. Модуль не вводит «смету» отдельным документом — он считает
стоимость по фактическим данным M05/M06/M02 и явно объявленным ставкам.

Правила (все проверки серверные):

  * **Ставка — данные, а не догадка.** Ставка задаётся на роль (`scope="Роль"`) или
    персонально (`scope="Сотрудник"`), действует с даты `fromDate`; применяется последняя
    ставка с датой не позже даты работы. Персональная ставка приоритетнее ролевой,
    ролевая — ставки «По умолчанию» (роль `default`).
  * **Пробелы видны.** Сотрудник без ставки не получает «нулевую стоимость молча»: он
    попадает в список `unrated`, а доля непокрытых часов считается в `coverage`.
  * **Факт — только принятые часы.** В стоимость попадают записи трудозатрат в статусах
    «Утверждена» и «Отправлена» (отдельно показывается, сколько часов ещё не утверждено).
  * **Прогноз — остаток по плану.** `forecast = факт + (план − факт) × ставка` по открытым
    задачам; завершённые задачи в прогноз не добавляют остатка.
  * **Права.** Чтение — право `analytics.view` и область доступа проекта; изменение
    ставок — `analytics.edit` (по умолчанию только администратор). Ставки — не публичный
    справочник: сотрудник без права аналитики не видит ставок других людей.
"""
import math
import threading

import psycopg2.extras

import deepcore as C
from deepcore import E, now, today, date as _date, parseD, dISO

READS = ["cost.catalog", "cost.rates", "cost.project", "cost.summary"]
TABLE = "cost_rates"
SCOPES = ["Сотрудник", "Роль"]
DEFAULT_REF = "default"
CURRENCY = "₽"
FACT_STATUSES = ("Утверждена", "Отправлена")
MAX_RATE = 100000.0
ROLE_LABEL = {"admin": "Администратор", "head": "Руководитель подразделения", "pm": "Руководитель проекта",
              "exec": "Исполнитель", "observer": "Наблюдатель", DEFAULT_REF: "По умолчанию"}


# ------------------------------------------------------------------ ставки
def _rates(db, cur, ids=None):
    if ids:
        cur.execute("SELECT * FROM %s WHERE id = ANY(%%s)" % TABLE, (list(ids),))
    else:
        cur.execute("SELECT * FROM %s ORDER BY scope, ref, from_date" % TABLE)
    out = []
    for r in cur.fetchall():
        d = dict(r)
        d["rate"] = float(d["rate"] or 0)
        out.append(d)
    return out


def _pick(rates, scope, ref, day):
    """Действующая ставка на дату: последняя с fromDate <= day."""
    best = None
    for r in rates:
        if r["scope"] != scope or r["ref"] != ref:
            continue
        if r["from_date"] and day and r["from_date"] > day:
            continue
        if best is None or (r["from_date"] or "") >= (best["from_date"] or ""):
            best = r
    return best


def resolve(rates, user, day):
    """Ставка сотрудника на дату: персональная → ролевая → «По умолчанию»."""
    uid_ = (user or {}).get("id")
    role = (user or {}).get("role") or ""
    for scope, ref in (("Сотрудник", uid_), ("Роль", role), ("Роль", DEFAULT_REF)):
        if not ref:
            continue
        hit = _pick(rates, scope, ref, day)
        if hit:
            return hit
    return None


def _users(db, cur):
    cur.execute("SELECT id,login,name,role,position,department FROM users ORDER BY name")
    return {r["id"]: dict(r) for r in cur.fetchall()}


def _tasks(db, cur):
    return db.all_ent(cur, "task")


def _tasks_cached(db, cur):
    """Строки задач из общего кэша снимка на ревизию, если он доступен.

    Снимок и так читает все задачи один раз на ревизию (`DB._state_rows`); отдельное
    чтение тех же 10 000 строк ради панели стоимости было чистой потерей времени —
    на целевом объёме §9.1 это 0,4 с на каждую запись, потому что ревизия меняется.
    """
    loader = getattr(db, "_state_rows", None)
    if loader is None:
        return _tasks(db, cur)
    rows = loader(cur, db.rev(cur))
    return rows.get("task") or []


def _time_rows(db, cur, project_id=None):
    if project_id:
        cur.execute("SELECT * FROM time_entries WHERE project_id=%s ORDER BY date", (project_id,))
    else:
        cur.execute("SELECT * FROM time_entries ORDER BY date")
    return [dict(r) for r in cur.fetchall()]


def _visible_project(db, cur, u, pid):
    if not C.G["project_visible"](db, cur, u, pid):
        E("Проект недоступен вашей роли", "FORBIDDEN", 403)
    return pid


def project_cost(db, cur, u, project_id, rates=None, tasks=None, times=None, users=None, checked=False):
    """План/факт/прогноз стоимости проекта по сотрудникам и задачам.

    Коллекция снимка считает стоимость сразу по всем проектам, поэтому дорогие выборки
    (задачи, списания, сотрудники, ставки) и проверка доступа передаются снаружи:
    иначе на целевом объёме §9.1 (10 000 задач) каждый проект заново читал весь реестр задач.
    """
    if not checked:
        _visible_project(db, cur, u, project_id)
    rates = rates if rates is not None else _rates(db, cur)
    users = users if users is not None else _users(db, cur)
    if tasks is None:
        tasks = [t for t in _tasks(db, cur) if t.get("projectId") == project_id]
    if times is None:
        times = _time_rows(db, cur, project_id)
    done = C.G["DONE_ST"] + ["Отменена"]
    rows = {}

    def row(uid_, role=None):
        key = uid_ or "—"
        if key not in rows:
            usr = users.get(uid_) or {}
            rows[key] = {"userId": uid_, "name": usr.get("name") or "Не назначен",
                         "role": usr.get("role") or role or "", "position": usr.get("position") or "",
                         "planHours": 0.0, "factHours": 0.0, "pendingHours": 0.0,
                         "plan": 0.0, "fact": 0.0, "forecast": 0.0, "rate": None, "rated": True,
                         "tasks": 0}
        return rows[key]

    rate_by = {}      # (сотрудник, дата начала) → ставка: на 10 000 задач resolve вызывался 10 000 раз
    for t in tasks:
        if t.get("type") == "directive":
            continue
        if t.get("status") in done:
            continue
        hours = float(t.get("planHours") or 0)
        if hours <= 0:
            continue
        uid_ = t.get("assignee")
        usr = users.get(uid_) or {}
        day = t.get("start") or today()
        key = (uid_, day)
        if key in rate_by:
            rate = rate_by[key]
        else:
            rate = rate_by[key] = resolve(rates, usr if uid_ else None, day)
        r = row(uid_)
        r["tasks"] += 1
        r["planHours"] += hours
        if rate:
            r["rate"] = rate["rate"]
            r["plan"] += hours * rate["rate"]
        else:
            r["rated"] = False

    for te in times:
        hours = float(te.get("hours") or 0)
        if hours <= 0:
            continue
        uid_ = te.get("user_id") or te.get("userId")
        usr = users.get(uid_) or {}
        rate = resolve(rates, usr, te.get("date") or today())
        r = row(uid_)
        if te.get("status") in FACT_STATUSES:
            r["factHours"] += hours
            if rate:
                r["rate"] = rate["rate"]
                r["fact"] += hours * rate["rate"]
            else:
                r["rated"] = False
        elif te.get("status") in ("Черновик", "Возвращена"):
            r["pendingHours"] += hours

    total = {"planHours": 0.0, "factHours": 0.0, "pendingHours": 0.0,
             "plan": 0.0, "fact": 0.0, "forecast": 0.0}
    for r in rows.values():
        remaining = max(0.0, r["planHours"] - r["factHours"])
        r["forecast"] = r["fact"] + remaining * (r["rate"] or 0)
        for k in total:
            total[k] += r[k]
    rated_hours = sum(r["planHours"] for r in rows.values() if r["rated"])
    all_plan_hours = sum(r["planHours"] for r in rows.values())
    unrated = [{"userId": r["userId"], "name": r["name"], "role": r["role"],
                "planHours": round(r["planHours"], 2), "factHours": round(r["factHours"], 2)}
               for r in rows.values() if not r["rated"] and (r["planHours"] or r["factHours"])]
    return {
        "projectId": project_id, "currency": CURRENCY,
        "totals": dict({k: round(v, 2) for k, v in total.items()},
                       unratedHours=round(sum(u["planHours"] + u["factHours"] for u in unrated), 2)),
        "variance": round(total["forecast"] - total["plan"], 2),
        "coverage": round(100.0 * rated_hours / all_plan_hours, 1) if all_plan_hours else 100.0,
        "unrated": unrated,
        "rows": sorted([{k: (round(r[k], 2) if isinstance(r[k], float) else r[k]) for k in r}
                        for r in rows.values()], key=lambda x: -x["fact"]),
    }


def _check_edit(db, cur, u):
    if "edit" not in C.perms(db, cur, u).get("analytics", []):
        E("Изменение ставок стоимости вправе выполнять роль с правом «Изменение» в модуле M11",
          "FORBIDDEN", 403)


def init(g):
    global G
    G = g
    reg = g["reg"]

    @reg("cost.catalog")
    def h_catalog(db, cur, u, p):
        """Каталог стоимостной модели: ставки, единицы, источники данных, правила."""
        if "view" not in C.perms(db, cur, u).get("analytics", []):
            E("Модуль «Аналитика» недоступен вашей роли", "FORBIDDEN", 403)
        can_edit = "edit" in C.perms(db, cur, u).get("analytics", [])
        return {"currency": CURRENCY, "scopes": SCOPES,
                "roles": [{"id": k, "label": v} for k, v in ROLE_LABEL.items()],
                "factStatuses": list(FACT_STATUSES), "canEdit": can_edit,
                "sources": ["M02 задачи (план часов)", "M06 трудозатраты (факт часов)", "M05 сотрудники и роли"],
                "rules": ["Ставка действует с даты; применяется последняя ставка с датой не позже работы",
                          "Персональная ставка приоритетнее ролевой, ролевая — ставке «По умолчанию»",
                          "В факт входят утверждённые и отправленные часы; черновики показаны отдельно",
                          "План оценивается по ставке на дату начала работ, часы факта — по ставке на дату списания",
                          "Прогноз = факт + остаток плана × действующая ставка; сотрудники без ставки попадают в unrated"]}, None

    @reg("cost.rates")
    def h_rates(db, cur, u, p):
        """Ставки: администратор видит все, остальные с правом аналитики — только без персональных сумм коллег."""
        if "view" not in C.perms(db, cur, u).get("analytics", []):
            E("Модуль «Аналитика» недоступен вашей роли", "FORBIDDEN", 403)
        items = _rates(db, cur)
        can_edit = "edit" in C.perms(db, cur, u).get("analytics", [])
        users = _users(db, cur)
        out = []
        for r in items:
            if r["scope"] == "Сотрудник" and not can_edit and r["ref"] != u["id"]:
                continue      # чужие персональные ставки не раскрываются
            out.append({"id": r["id"], "scope": r["scope"], "ref": r["ref"],
                        "label": (users.get(r["ref"]) or {}).get("name") or ROLE_LABEL.get(r["ref"], r["ref"]),
                        "rate": round(r["rate"], 2), "currency": r["currency"],
                        "fromDate": r["from_date"], "createdBy": r["created_by"],
                        "createdAt": r["created_at"], "revision": r["revision"]})
        return {"items": out, "canEdit": can_edit, "currency": CURRENCY}, None

    @reg("cost.rate.save")
    def h_rate_save(db, cur, u, p):
        """Добавить или изменить ставку (scope/ref/rate/fromDate); история сохраняется."""
        _check_edit(db, cur, u)
        scope = C.s(p, "scope", required=True, label="Область ставки")
        if scope in ("По умолчанию", "Общее", "default"):
            scope, p = "Роль", dict(p, ref=DEFAULT_REF)
        if scope not in SCOPES:
            E("Область ставки: %s" % ", ".join(SCOPES), "BAD_SCOPE")
        ref = C.s(p, "ref", required=True, maxlen=64, label="Сотрудник или роль")
        if scope == "Роль" and ref in ("По умолчанию", "Общее"):
            ref = DEFAULT_REF
        if scope == "Роль" and ref not in ROLE_LABEL:
            E("Неизвестная роль: %s" % ref, "BAD_ROLE")
        if scope == "Сотрудник":
            cur.execute("SELECT id FROM users WHERE id=%s", (ref,))
            if not cur.fetchone():
                E("Сотрудник не найден: %s" % ref, "NOT_FOUND", 404)
        rate = C.n(p, "rate", lo=0, hi=MAX_RATE, label="Ставка, ₽/час")
        if rate is None or rate < 0:
            E("Ставка: неотрицательное число", "BAD_RATE")
        from_date = C.date(p.get("fromDate") or today(), "Дата начала действия ставки")
        rid = C.s(p, "id", "", maxlen=64) or C.uid("cr")
        cur.execute("SELECT id FROM %s WHERE id=%%s" % TABLE, (rid,))
        exists = bool(cur.fetchone())
        if exists:
            cur.execute("""UPDATE cost_rates SET scope=%s, ref=%s, rate=%s, from_date=%s, currency=%s,
                             created_by=%s, revision=cost_rates.revision+1, updated_at=%s WHERE id=%s""",
                        (scope, ref, rate, from_date, CURRENCY, u["id"], now(), rid))
        else:
            cur.execute("""INSERT INTO cost_rates(id,scope,ref,rate,from_date,currency,created_at,created_by,revision,updated_at)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,1,%s)""",
                        (rid, scope, ref, rate, from_date, CURRENCY, now(), u["id"], now()))
        C.audit(db, cur, u, "analytics", "Ставка стоимости: %s %s = %s" % (scope, ref, rate),
                "Ставка", rid, {"scope": scope, "ref": ref, "rate": rate, "fromDate": from_date,
                                "created": not exists})
        return {"id": rid, "scope": scope, "ref": ref, "rate": rate, "fromDate": from_date}, None

    @reg("cost.rate.delete")
    def h_rate_delete(db, cur, u, p):
        """Удалить ошибочную ставку (история фактов не пересчитывается задним числом)."""
        _check_edit(db, cur, u)
        rid = C.s(p, "id", required=True, label="Ставка")
        cur.execute("SELECT * FROM %s WHERE id=%%s" % TABLE, (rid,))
        r = cur.fetchone()
        if not r:
            E("Ставка не найдена", "NOT_FOUND", 404)
        cur.execute("DELETE FROM %s WHERE id=%%s" % TABLE, (rid,))
        C.audit(db, cur, u, "analytics", "Ставка стоимости удалена", "Ставка", rid,
                {"scope": r["scope"], "ref": r["ref"], "rate": float(r["rate"] or 0)})
        return {"id": rid, "deleted": True}, None

    @reg("cost.project")
    def h_project(db, cur, u, p):
        """Стоимость проекта: план, факт, прогноз, перерасход и сотрудники без ставки."""
        if "view" not in C.perms(db, cur, u).get("analytics", []):
            E("Модуль «Аналитика» недоступен вашей роли", "FORBIDDEN", 403)
        pid = C.s(p, "projectId", required=True, label="Проект")
        res = project_cost(db, cur, u, pid)
        res["generatedAt"] = now()
        return res, None

    @reg("cost.summary")
    def h_summary(db, cur, u, p):
        """Стоимость портфеля доступных проектов: сводка, доли, проекты-лидеры по факту."""
        if "view" not in C.perms(db, cur, u).get("analytics", []):
            E("Модуль «Аналитика» недоступен вашей роли", "FORBIDDEN", 403)
        rates = _rates(db, cur)
        pol = C.G["access_policy"](db, cur, u)
        projects = [pr for pr in db.all_ent(cur, "project")
                    if C.G["project_visible"](db, cur, u, pr["id"], pol)]
        total = {"plan": 0.0, "fact": 0.0, "forecast": 0.0, "planHours": 0.0, "factHours": 0.0}
        rows, unrated = [], []
        for pr in projects:
            try:
                r = project_cost(db, cur, u, pr["id"], rates)
            except Exception as e:      # проект без прав в промежуточной проверке не валит сводку
                C.G["LOG"].warning("Стоимость: проект %s пропущен: %s", pr["id"], e)
                continue
            for k in total:
                total[k] += r["totals"][k]
            rows.append({"projectId": pr["id"], "code": pr.get("code"), "name": pr.get("name"),
                         "status": pr.get("status"), "plan": r["totals"]["plan"],
                         "fact": r["totals"]["fact"], "forecast": r["totals"]["forecast"],
                         "planHours": r["totals"]["planHours"], "factHours": r["totals"]["factHours"],
                         "variance": r["variance"], "coverage": r["coverage"]})
            for x in r["unrated"]:
                unrated.append(dict(x, projectId=pr["id"], project=pr.get("code")))
        rows.sort(key=lambda x: -x["fact"])
        return {"currency": CURRENCY,
                "totals": {k: round(v, 2) for k, v in total.items()},
                "variance": round(total["forecast"] - total["plan"], 2),
                "projects": rows, "unrated": unrated,
                "ratedProjects": len([r for r in rows if r["coverage"] >= 99.9]),
                "generatedAt": now()}, None

    # ------------------------------------------------------------ снимок состояния
    @C.collections
    def cost_collection(db, cur, user):
        """Краткая стоимость доступных проектов для панели M11 (без ставок и имён).

        Расчёт по всем проектам одинаков для любой роли: он считается один раз на ревизию
        и лишь фильтруется областью доступа. Иначе каждая из десяти сессий §9.1
        пересчитывала одни и те же 106 проектов на каждую новую ревизию.
        """
        if "view" not in C.perms(db, cur, user).get("analytics", []):
            return {"cost": []}
        if C.skipped("cost"):
            # Ответу эта коллекция не нужна (дельта без изменений задач/проектов/списаний).
            return {}
        pol = C.G["access_policy"](db, cur, user)
        try:
            cache = C.G.setdefault("COST_BY_REV", {})
            # Ревизия стоимости: сервер двигает её только теми операциями, которые меняют
            # часы/прогресс/ставки. Комментарий стоимость не меняет — пересчёт не нужен.
            rev = getattr(db, "_cost_rev", None) or db.rev(cur)
            with _COST_LOCK:
                hit = cache.get(rev)
            if hit is None:
                hit = _cost_snapshot(db, cur)
                with _COST_LOCK:
                    cache[rev] = hit
                    while len(cache) > 4:
                        cache.pop(next(iter(cache)))
            out = [dict(row) for pid, row in list(hit.items())
                   if C.G["project_visible"](db, cur, user, pid, pol)]
        except Exception as e:
            C.G["LOG"].warning("Стоимость: снимок не построен: %s", e)
            return {"cost": []}
        return {"cost": out}


_COST_LOCK = threading.Lock()


def _cost_snapshot(db, cur):
    """Стоимость всех проектов на текущую ревизию: {projectId: краткая строка}."""
    rates = _rates(db, cur)
    users = _users(db, cur)
    # Один проход по задачам и списаниям на весь снимок (O(задачи), а не O(проекты × задачи)).
    tasks_by = {}
    for t in _tasks_cached(db, cur):
        tasks_by.setdefault(t.get("projectId"), []).append(t)
    times_by = {}
    for te in _time_rows(db, cur):
        times_by.setdefault(te.get("project_id") or te.get("projectId"), []).append(te)
    rows_loader = getattr(db, "_state_rows", None)
    projects = (rows_loader(cur, db.rev(cur)).get("project") if rows_loader else None) or db.all_ent(cur, "project")
    out = {}
    for pr in projects:
        try:
            r = project_cost(db, cur, None, pr["id"], rates,
                             tasks=tasks_by.get(pr["id"], []), times=times_by.get(pr["id"], []),
                             users=users, checked=True)
        except Exception as e:
            # Один проект не должен обнулять панель стоимости у всей роли.
            C.G["LOG"].warning("Стоимость: проект %s пропущен: %s", pr["id"], e)
            continue
        out[pr["id"]] = {"projectId": pr["id"], "code": pr.get("code"),
                         "plan": r["totals"]["plan"], "fact": r["totals"]["fact"],
                         "forecast": r["totals"]["forecast"], "currency": CURRENCY,
                         "coverage": r["coverage"]}
    return out
