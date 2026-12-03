# -*- coding: utf-8 -*-
"""СУП-ИП · устойчивость соединения и восстановление состояния (ТТ-2 §9.4, §10, §31).

Единый механизм для всех предметных модулей: клиент, потерявший связь с сервером,
продолжает работать с последней полученной проекцией, накапливает операции в исходящей
очереди и после восстановления связи отправляет её одним пакетом. Сервер:

  * применяет очередь идемпотентно — повторная отправка того же opId не выполняет
    операцию второй раз (защита от неконтролируемого дублирования, ST-2-07);
  * изолирует каждую операцию точкой сохранения: отказ одной не отменяет остальные;
  * проверяет права и доступность модуля для каждой операции отдельно;
  * возвращает конфликт ревизии (409) вместо молчаливой перезаписи чужих изменений;
  * хранит подтверждение каждой операции (ревизия, время, результат) — операция
    считается выполненной только после подтверждения сервером (TP-VIS-23);
  * отдаёт дельту с курсора клиента либо полный снимок, если дельта недоступна,
    и сохраняет состояние представления (фильтры, колонки, прокрутка) на сервере.

Владелец данных по-прежнему один — PostgreSQL; очередь клиента не является источником
истины и не применяется без серверной проверки прав.
"""
import json
import re

import deepcore as C
from deepcore import E, now, today, clone

READS = ["net.status", "sync.pull", "sync.pending", "sync.conflicts", "sync.summary",
         "sync.view.get", "sync.views", "sync.op"]

# Операции, разрешённые к отложенному применению из очереди клиента. Только предметные
# изменения: администрирование, права, журналы и сами операции синхронизации исключены.
SYNC_ACTIONS = {
    "tasks":     ("task.create", "task.update", "task.status", "task.progress", "task.attrs",
                  "task.comment", "task.actual", "task.coassignees"),
    "kanban":    ("board.move", "board.save", "board.prefs"),
    "gantt":     ("gantt.edit", "gantt.shift", "gantt.baseline", "gantt.prefs"),
    "resources": ("res.save", "asg.save", "asg.move", "scn.save"),
    "control":   ("cp.save", "cp.criterion", "dev.save", "ca.save"),
    "calendar":  ("cal.save", "cal.move", "cal.cancel", "cal.series.edit"),
    "time":      ("time.create", "time.update", "time.nonproject"),
}
ACTION_MODULE = {a: m for m, acts in SYNC_ACTIONS.items() for a in acts}
MAX_QUEUE = 50
OP_STATUS = ["applied", "conflict", "rejected"]
RESOLVE = ["server", "client", "discard"]
VIEW_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,60}$")
VIEW_KEYS = ("filters", "columns", "sort", "scroll", "scale", "selection", "mode", "expanded", "period")


def _row(cur, key):
    cur.execute("SELECT * FROM sync_ops WHERE key=%s", (key,))
    r = cur.fetchone()
    return dict(r) if r else None


def _record(cur, u, key, op_id, action, mod, status, result=None, error=None, obj_id="", client_ts=0):
    import psycopg2.extras
    cur.execute("""INSERT INTO sync_ops(key,op_id,user_id,module,action,status,object_id,result,error,ts,client_ts,resolved)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'')
                   ON CONFLICT (key) DO UPDATE SET status=EXCLUDED.status,result=EXCLUDED.result,
                     error=EXCLUDED.error,ts=EXCLUDED.ts""" ,
                (key, op_id, u["id"], mod, action, status, obj_id or "",
                 psycopg2.extras.Json(result if result is not None else {}),
                 psycopg2.extras.Json(error if error is not None else {}), now(), int(client_ts or 0)))
    return _row(cur, key)


def _pub(r):
    return {"opId": r["op_id"], "action": r["action"], "module": r["module"], "status": r["status"],
            "objectId": r["object_id"], "result": r["result"], "error": r["error"], "ts": r["ts"],
            "clientTs": r["client_ts"], "resolved": r["resolved"] or ""}


def _obj_id(action, payload, data):
    for src in (data if isinstance(data, dict) else {}, payload or {}):
        for k in ("id", "taskId", "objectId"):
            v = src.get(k)
            if isinstance(v, str) and v:
                return v
    return ""


def init(g):
    reg = g["reg"]

    # ------------------------------------------------------------------ состояние связи
    @reg("net.status")
    def h(db, cur, u, p):
        """Пульс сервера: клиент определяет потерю связи и расхождение ревизий."""
        s = db.settings(cur) or {}
        return {"online": True, "serverTime": now(), "version": g["VERSION"], "schema": g["SCHEMA_VERSION"],
                "rev": db.rev(cur), "sessionMin": s.get("sessionMin", 60),
                "modulesDisabled": s.get("modulesDisabled") or [],
                "queueLimit": MAX_QUEUE, "actions": sorted(ACTION_MODULE)}, None

    @reg("sync.pull")
    def h(db, cur, u, p):
        """Догоняющее чтение после переподключения: дельта с курсора либо полный снимок."""
        cursor = p.get("cursor")
        cursor = C.i(p, "cursor", default=0, lo=0, label="Курсор ревизии") if cursor is not None else 0
        rev = db.rev(cur)
        if not cursor:
            return {"mode": "full", "cursor": rev, "serverTime": now(),
                    "state": json.loads(db.state_json(cur, u).data)}, None
        delta = db.delta_since(cur, u, cursor)
        if delta is None:
            return {"mode": "full", "cursor": rev, "serverTime": now(), "reason": "DELTA_UNAVAILABLE",
                    "state": json.loads(db.state_json(cur, u).data)}, None
        if delta.get("same"):
            return {"mode": "same", "cursor": rev, "serverTime": now(), "changed": {}, "removed": {}}, None
        return {"mode": "delta", "cursor": delta["rev"], "serverTime": now(), "changed": delta["changed"],
                "removed": delta["removed"], "collections": delta.get("collections") or {}}, None

    # ------------------------------------------------------------------ очередь операций
    @reg("sync.push")
    def h(db, cur, u, p):
        ops = C.lst(p, "ops", maxlen=MAX_QUEUE, label="Очередь операций")
        if not ops:
            E("Очередь операций пуста", "EMPTY_QUEUE")
        disabled = set((db.settings(cur) or {}).get("modulesDisabled") or [])
        results, applied, dups, conflicts, rejected = [], 0, 0, 0, 0
        seen = set()
        for idx, raw in enumerate(ops):
            if not isinstance(raw, dict):
                E("Операция №%d должна быть объектом" % (idx + 1))
            op_id = C.s(raw, "opId", maxlen=80, required=True, label="Идентификатор операции")
            action = C.s(raw, "action", maxlen=60, required=True, label="Операция")
            payload = raw.get("payload") or {}
            if not isinstance(payload, dict):
                E("Операция %s: полезная нагрузка должна быть объектом" % op_id)
            client_ts = raw.get("clientTs") or 0
            if not isinstance(client_ts, (int, float)) or isinstance(client_ts, bool):
                client_ts = 0
            key = u["id"] + ":" + op_id
            if op_id in seen:
                E("Операция %s встречается в очереди дважды" % op_id, "DUPLICATE_OP")
            seen.add(op_id)
            prev = _row(cur, key)
            if prev:                                   # идемпотентность повторной отправки
                dups += 1
                results.append(dict(_pub(prev), ok=prev["status"] == "applied", duplicate=True))
                continue
            mod = ACTION_MODULE.get(action)
            if not mod:
                rejected += 1
                r = _record(cur, u, key, op_id, action, "", "rejected",
                            error={"code": "UNKNOWN_SYNC_ACTION", "message": "Операция не поддерживается очередью: %s" % action},
                            client_ts=client_ts)
                results.append(dict(_pub(r), ok=False, duplicate=False))
                continue
            if mod in disabled:
                rejected += 1
                r = _record(cur, u, key, op_id, action, mod, "rejected",
                            error={"code": "MODULE_DISABLED", "message": "Модуль %s отключён администратором" % g["MODULES"].get(mod, mod)},
                            client_ts=client_ts)
                results.append(dict(_pub(r), ok=False, duplicate=False))
                continue
            sp = "sp_sync_%d" % idx
            cur.execute("SAVEPOINT " + sp)
            data, err, status = None, None, "applied"
            try:
                pl = g["validate_rpc_payload"](action, dict(payload))
                g["check_revision"](db, cur, action, pl)   # оптимистичная блокировка ядра
                handler = g["HANDLERS"].get(action)
                if not handler:
                    E("Неизвестная операция: %s" % action, "UNKNOWN_ACTION", 404)
                data, _m = handler(db, cur, u, pl)
                cur.execute("RELEASE SAVEPOINT " + sp)
            except g["RpcError"] as e:
                cur.execute("ROLLBACK TO SAVEPOINT " + sp)
                cur.execute("RELEASE SAVEPOINT " + sp)
                status = "conflict" if e.code in ("CONFLICT", "REVISION_CONFLICT") else "rejected"
                err = {"code": e.code, "title": e.title, "message": str(e), "status": e.status}
            except Exception as e:                     # сбой БД не должен ронять всю очередь
                cur.execute("ROLLBACK TO SAVEPOINT " + sp)
                cur.execute("RELEASE SAVEPOINT " + sp)
                status = "rejected"
                err = {"code": "INTERNAL", "message": "Операция не применена: %s" % type(e).__name__, "status": 500}
            obj_id = _obj_id(action, payload, data)
            if status == "applied":
                applied += 1
                db.bump(cur)
            elif status == "conflict":
                conflicts += 1
            else:
                rejected += 1
            r = _record(cur, u, key, op_id, action, mod, status,
                        result=data if isinstance(data, (dict, list, bool, int, float, str)) else {"value": str(data)},
                        error=err, obj_id=obj_id, client_ts=client_ts)
            results.append(dict(_pub(r), ok=status == "applied", duplicate=False))
        db.invalidate_state_cache()
        C.audit(db, cur, u, "journal", "Синхронизация очереди операций: применено %d, повторов %d, конфликтов %d, отказов %d"
                % (applied, dups, conflicts, rejected), "Синхронизация", u["id"],
                {"applied": applied, "duplicates": dups, "conflicts": conflicts, "rejected": rejected, "queue": len(ops)},
                cat="TECH", level="info" if not (conflicts or rejected) else "warning")
        db.bump(cur)
        tone = "ok" if not (conflicts or rejected) else "warn"
        return {"applied": applied, "duplicates": dups, "conflicts": conflicts, "rejected": rejected,
                "results": results, "cursor": db.rev(cur), "serverTime": now()}, \
            C.msg("Очередь синхронизирована", "Применено %d · повторов %d · конфликтов %d · отказов %d"
                  % (applied, dups, conflicts, rejected), tone)

    @reg("sync.op")
    def h(db, cur, u, p):
        op_id = C.s(p, "opId", maxlen=80, required=True, label="Идентификатор операции")
        r = _row(cur, u["id"] + ":" + op_id)
        if not r:
            E("Операция не найдена: %s" % op_id, "NOT_FOUND", 404)
        return _pub(r), None

    @reg("sync.pending")
    def h(db, cur, u, p):
        """Операции, требующие решения пользователя после переподключения."""
        cur.execute("SELECT * FROM sync_ops WHERE user_id=%s AND status<>'applied' AND resolved='' ORDER BY ts", (u["id"],))
        rows = [_pub(dict(r)) for r in cur.fetchall()]
        return {"items": rows, "total": len(rows)}, None

    @reg("sync.conflicts")
    def h(db, cur, u, p):
        cur.execute("SELECT * FROM sync_ops WHERE user_id=%s AND status='conflict' AND resolved='' ORDER BY ts", (u["id"],))
        out = []
        for r in cur.fetchall():
            item = _pub(dict(r))
            obj_id = item["objectId"]
            server = None
            if obj_id:
                for kind in ("task", "project", "risk", "doc"):
                    o = db.get_ent(cur, kind, obj_id)
                    if o and g["object_visible"](db, cur, u, kind, o):
                        server = {"kind": kind, "id": obj_id, "revision": o.get("revision"),
                                  "status": o.get("status"), "title": o.get("title") or o.get("name")}
                        break
                if server is None:
                    for kind in C.KINDS:
                        o = C.find(db, cur, kind, obj_id)
                        if o and C.visible(db, cur, u, kind, o):
                            server = {"kind": kind, "id": obj_id, "revision": o.get("revision"),
                                      "status": o.get("status"), "title": o.get("name")}
                            break
            item["server"] = server
            out.append(item)
        return {"items": out, "total": len(out)}, None

    @reg("sync.resolve")
    def h(db, cur, u, p):
        """Разрешение конфликта: принять серверную версию, повторить свою или отбросить."""
        op_id = C.s(p, "opId", maxlen=80, required=True, label="Идентификатор операции")
        strategy = C.s(p, "strategy", required=True, maxlen=20, label="Способ разрешения")
        if strategy not in RESOLVE:
            E("Способ разрешения должен быть одним из: %s" % ", ".join(RESOLVE))
        key = u["id"] + ":" + op_id
        r = _row(cur, key)
        if not r:
            E("Операция не найдена: %s" % op_id, "NOT_FOUND", 404)
        if r["resolved"]:
            E("Конфликт по операции %s уже разрешён (%s)" % (op_id, r["resolved"]), "ALREADY_RESOLVED", 409)
        payload = p.get("payload")
        retried = None
        if strategy == "client":
            if r["status"] != "conflict":
                E("Повторить можно только операцию с конфликтом версий", "NOT_CONFLICT", 409)
            pl = payload if isinstance(payload, dict) else None
            if pl is None:
                E("Для повтора нужна актуальная полезная нагрузка операции", "NEED_PAYLOAD")
            pl = dict(pl)
            pl.pop("expectedRevision", None)          # повтор применяется к текущей ревизии
            handler = g["HANDLERS"].get(r["action"])
            if not handler:
                E("Операция более не поддерживается: %s" % r["action"], "UNKNOWN_ACTION", 404)
            data, _m = handler(db, cur, u, g["validate_rpc_payload"](r["action"], pl))
            retried = data
            import psycopg2.extras
            cur.execute("UPDATE sync_ops SET status='applied', result=%s, error='{}', resolved='client', ts=%s WHERE key=%s",
                        (psycopg2.extras.Json(data if isinstance(data, (dict, list, bool, int, float, str)) else {}), now(), key))
        else:
            cur.execute("UPDATE sync_ops SET resolved=%s, ts=%s WHERE key=%s", (strategy, now(), key))
        db.invalidate_state_cache()
        C.audit(db, cur, u, "journal", "Разрешён конфликт синхронизации операции %s (%s)" % (op_id, strategy),
                "Синхронизация", op_id, {"strategy": strategy, "action": r["action"]}, cat="TECH")
        db.bump(cur)
        return {"opId": op_id, "strategy": strategy, "applied": strategy == "client", "result": retried,
                "cursor": db.rev(cur)}, C.msg("Конфликт разрешён", {"server": "Принята серверная версия",
                                                                   "client": "Применена ваша версия поверх текущих данных",
                                                                   "discard": "Локальное изменение отброшено"}[strategy])

    @reg("sync.summary")
    def h(db, cur, u, p):
        cur.execute("SELECT status, COUNT(*) AS n FROM sync_ops WHERE user_id=%s GROUP BY status", (u["id"],))
        by = {r["status"]: int(r["n"]) for r in cur.fetchall()}
        cur.execute("SELECT MAX(ts) AS t FROM sync_ops WHERE user_id=%s", (u["id"],))
        last = cur.fetchone()["t"] or 0
        cur.execute("SELECT module, updated_at FROM ui_prefs WHERE user_id=%s AND module LIKE 'view:%%' ORDER BY module", (u["id"],))
        views = [{"view": r["module"][5:], "savedAt": r["updated_at"]} for r in cur.fetchall()]
        return {"byStatus": {k: by.get(k, 0) for k in OP_STATUS}, "lastSync": last, "cursor": db.rev(cur),
                "views": views, "online": True, "serverTime": now()}, None

    # ------------------------------------------------------------------ состояние представления
    @reg("sync.view.save")
    def h(db, cur, u, p):
        view = C.s(p, "view", maxlen=60, required=True, label="Представление")
        if not VIEW_RE.match(view):
            E("Недопустимое имя представления", "BAD_VIEW")
        state = p.get("state")
        if not isinstance(state, dict):
            E("Состояние представления должно быть объектом")
        state = {k: v for k, v in state.items() if k in VIEW_KEYS}
        C.json_size(state, 40_000, "Состояние представления")
        data = {"state": state, "savedAt": now(), "cursor": db.rev(cur)}
        C.prefs_set(db, cur, u["id"], "view:" + view, data)
        return {"view": view, "state": state, "savedAt": data["savedAt"], "cursor": data["cursor"]}, \
            C.msg("Состояние представления сохранено", "Восстановится после перезагрузки страницы и переподключения")

    @reg("sync.view.get")
    def h(db, cur, u, p):
        view = C.s(p, "view", maxlen=60, required=True, label="Представление")
        if not VIEW_RE.match(view):
            E("Недопустимое имя представления", "BAD_VIEW")
        data = C.prefs(db, cur, u["id"], "view:" + view)
        return {"view": view, "state": data.get("state") or {}, "savedAt": data.get("savedAt") or 0,
                "cursor": db.rev(cur), "restored": bool(data)}, None

    @reg("sync.views")
    def h(db, cur, u, p):
        cur.execute("SELECT module, data, updated_at FROM ui_prefs WHERE user_id=%s AND module LIKE 'view:%%' ORDER BY module", (u["id"],))
        items = [{"view": r["module"][5:], "state": (r["data"] or {}).get("state") or {}, "savedAt": r["updated_at"]}
                 for r in cur.fetchall()]
        return {"items": items, "total": len(items)}, None

    @C.collections
    def _state(db, cur, u):
        cur.execute("SELECT COUNT(*) AS n FROM sync_ops WHERE user_id=%s AND status<>'applied' AND resolved=''", (u["id"],))
        n = int(cur.fetchone()["n"])
        return {"sync": {"pending": n, "cursor": db.rev(cur), "online": True}}
