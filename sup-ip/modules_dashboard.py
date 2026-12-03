# -*- coding: utf-8 -*-
"""M17: каталог, редактор, публикация и диагностика настраиваемых дашбордов.

Хранение — типизированные записи domain_records (backup/restore и ревизии ядра).
Опубликованная панель содержит только определения показателей: значения при
preview/export всегда вычисляются с объектной ACL текущего пользователя.
"""
import datetime
import html
import json
import re
import time

base = None  # передаётся сервером при install; модуль не создаёт второй экземпляр ядра

DASH_KINDS = {
    "dashboard_definition": {"key": "dashboards", "module": "builder", "private": False, "shared": True},
    "dashboard_template":   {"key": "dashboardTemplates", "module": "builder", "private": False, "shared": True},
}
READ_ACTIONS = {"dashboard.preview", "dashboard.versions", "dashboard.diagnostics"}
REFRESH_VALUES = (0, 5, 12, 30, 60, 300)
ACCESS_MODES = ("private", "all", "users", "roles")


def _owner(db, cur, user, row, op="edit"):
    if row["owner_id"] != user["id"] and user["role"] not in ("admin", "head"):
        raise base.C.PermError("builder", op, user["role"])
    base.C.guard(db, cur, user, "builder", op)


def _get(db, cur, user, rid, kind="dashboard_definition"):
    return base._get_visible(db, cur, user, base.C.api_str({"id": rid}, "id", required=True, maxlen=100), kind)


def _access(db, cur, value):
    value = value if isinstance(value, dict) else {}
    mode = value.get("mode", "private")
    if mode not in ACCESS_MODES:
        base._err("Доступ панели: private, all, users или roles")
    def strings(key):
        items = value.get(key) or []
        if not isinstance(items, list) or len(items) > 100 or any(not isinstance(x, str) or not x or len(x) > 100 for x in items):
            base._err("Доступ панели: %s должен быть списком не более 100 идентификаторов" % key)
        if len(set(items)) != len(items): base._err("Списки доступа не должны содержать повторы")
        return list(items)
    users, roles = strings("userIds"), strings("roles")
    if mode == "users" and not users: base._err("Выберите хотя бы одного получателя панели")
    if mode == "roles" and not roles: base._err("Выберите хотя бы одну роль получателей")
    if users:
        cur.execute("SELECT id FROM users WHERE id=ANY(%s)", (users,))
        if {r["id"] for r in cur.fetchall()} != set(users): base._err("Получатель панели не найден")
    known_roles = set(base.C.ROLES) | set(base.C.custom_roles_of(db, cur))
    if any(role not in known_roles for role in roles): base._err("Роль получателей панели не найдена")
    return {"mode": mode, "userIds": users if mode == "users" else [], "roles": roles if mode == "roles" else []}


def _layout(value):
    value = value if isinstance(value, dict) else {}
    columns = value.get("columns", 3)
    gap = value.get("gap", 12)
    row_height = value.get("rowHeight", 180)
    for number, lo, hi, label in ((columns, 1, 4, "Число колонок"), (gap, 0, 40, "Отступ"), (row_height, 100, 600, "Высота строки")):
        if isinstance(number, bool) or not isinstance(number, int) or not lo <= number <= hi:
            base._err("%s: целое число от %d до %d" % (label, lo, hi))
    return {"columns": columns, "gap": gap, "rowHeight": row_height}


def _refresh(value):
    if isinstance(value, bool) or not isinstance(value, int) or value not in REFRESH_VALUES:
        base._err("Интервал обновления: 0, 5, 12, 30, 60 или 300 секунд")
    return value


def _widgets(db, cur, user, value):
    if not isinstance(value, list) or len(value) > 50:
        base._err("Панель M17: список должен содержать не более 50 виджетов")
    result, ids = [], set()
    for item in value:
        if not isinstance(item, dict): base._err("Виджет панели должен быть объектом")
        key = item.get("key")
        if not isinstance(key, str): base._err("Не указан тип виджета")
        uid = item.get("uid") or base.C.uid("w")
        if not isinstance(uid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", uid) or uid in ids:
            base._err("Некорректный или повторяющийся идентификатор виджета")
        ids.add(uid)
        title = item.get("title") or ""
        if not isinstance(title, str) or len(title) > 200: base._err("Название виджета: не более 200 символов")
        size = item.get("size", "m")
        if size not in ("s", "m", "l"): base._err("Размер виджета: s, m или l")
        out = {"uid": uid, "key": key, "title": title.strip(), "size": size}
        match = re.fullmatch(r"metric:([A-Za-z0-9_-]{1,100})", key)
        if match:
            definition = item.get("definition")
            if definition is None:
                metric = base._get_visible(db, cur, user, match.group(1), "dashboard_metric")
                definition = (metric["payload"] or {}).get("definition")
            base._metric_definition(definition)
            # JSON-копия отсекает нестандартные объекты и сохраняет версию определения.
            out["definition"] = json.loads(json.dumps(definition, ensure_ascii=False))
            out["source"] = definition.get("source")
            out["aggregation"] = definition.get("aggregation", "count")
        elif key not in base.C.WIDGET_KEYS:
            base._err("Неизвестный тип виджета: %s" % key)
        result.append(out)
    return result


def _snapshot(title, description, payload):
    return {
        "title": title, "description": description,
        "widgets": payload.get("widgets") or [], "layout": payload.get("layout") or _layout({}),
        "refreshSec": payload.get("refreshSec", 12),
        "access": payload.get("access") or {"mode": "private", "userIds": [], "roles": []},
    }


def _history(payload, title, description, user, note=""):
    versions = list(payload.get("versions") or [])
    number = max([int(v.get("v", 0)) for v in versions] or [0]) + 1
    versions.append({"v": number, "ts": base.C.now_ms(), "by": user["id"],
                     "note": str(note or "")[:500], "snapshot": _snapshot(title, description, payload)})
    return versions[-20:]


def _normalise(db, cur, user, p, old=None, old_title="", old_description=""):
    previous = (old["payload"] if old else {}) or {}
    title = base.C.api_str(p, "title", old_title, 300, "Название панели", True).strip()
    description = p.get("description", old_description)
    if not isinstance(description, str) or len(description) > 4000: base._err("Описание панели: не более 4000 символов")
    payload = {
        "description": description.strip(),
        "widgets": _widgets(db, cur, user, p.get("widgets", previous.get("widgets") or [])),
        "layout": _layout(p.get("layout", previous.get("layout") or {})),
        "refreshSec": _refresh(p.get("refreshSec", previous.get("refreshSec", 12))),
        "access": _access(db, cur, p.get("access", previous.get("access") or {})),
        "versions": list(previous.get("versions") or []),
    }
    return title, description, payload


def _save(db, cur, user, kind, title, status, payload, owner, rid=None, expected=None):
    payload = base._payload(payload, 500000)
    if expected is not None:
        expected = base.C.api_int({"expectedRevision": expected}, "expectedRevision", lo=1, label="Ревизия")
    return base._save_row(db, cur, user, kind, title, status, payload, None, owner, rid, expected)


def dashboard_create(db, cur, u, p):
    base.C.guard(db, cur, u, "builder", "edit")
    # Новая панель всегда приватный черновик; sharing задаётся отдельной публикацией.
    data = dict(p); data["access"] = {"mode": "private"}
    title, description, payload = _normalise(db, cur, u, data)
    payload["description"] = description
    row = _save(db, cur, u, "dashboard_definition", title, "Черновик", payload, u["id"])
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Создан дашборд M17", "Дашборд", row["id"], {"title": title})
    return base._row_obj(row), base.C.msg("Дашборд создан", "Черновик доступен только вам")


def dashboard_update(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); _owner(db, cur, u, row)
    title, description, payload = _normalise(db, cur, u, p, row, row["title"], (row["payload"] or {}).get("description", ""))
    payload["versions"] = _history(row["payload"] or {}, row["title"], (row["payload"] or {}).get("description", ""), u, p.get("note") or "Перед редактированием")
    payload["description"] = description
    saved = _save(db, cur, u, "dashboard_definition", title, "Черновик", payload, row["owner_id"], row["id"], p.get("expectedRevision"))
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Дашборд M17 изменён", "Дашборд", row["id"], {"title": title, "revision": saved["revision"]})
    return base._row_obj(saved), base.C.msg("Черновик сохранён", "Предыдущая редакция добавлена в историю")


def _preview_widget(db, cur, user, widget):
    started = time.monotonic()
    result = {"uid": widget["uid"], "key": widget["key"], "title": widget.get("title") or widget["key"],
              "size": widget.get("size", "m"), "kind": "metric" if widget["key"].startswith("metric:") else "builtin"}
    try:
        if result["kind"] == "metric":
            value, count = base._metric_compute(db, cur, user, widget.get("definition"))
            result.update(value=value, count=count, source=widget.get("source"), aggregation=widget.get("aggregation"), status="ok")
        else:
            result.update(status="ok", description="Встроенный виджет M00")
    except Exception as exc:
        result.update(status="error", error=str(getattr(exc, "message", None) or "Источник виджета недоступен"),
                      code=getattr(exc, "code", "WIDGET_ERROR"))
    result["durationMs"] = round((time.monotonic() - started) * 1000, 2)
    return result


def _preview(db, cur, user, row):
    payload = row["payload"] or {}
    widgets = [_preview_widget(db, cur, user, w) for w in payload.get("widgets") or []]
    return {"id": row["id"], "title": row["title"], "status": row["status"], "revision": row["revision"],
            "description": payload.get("description", ""), "layout": payload.get("layout") or _layout({}),
            "refreshSec": payload.get("refreshSec", 12), "widgets": widgets,
            "errors": sum(w["status"] == "error" for w in widgets), "rev": db.rev(cur), "generatedAt": base.C.now_ms()}


def dashboard_preview(db, cur, u, p):
    return _preview(db, cur, u, _get(db, cur, u, p.get("id"))), None


def dashboard_diagnostics(db, cur, u, p):
    result = _preview(db, cur, u, _get(db, cur, u, p.get("id")))
    result["healthy"] = result["errors"] == 0 and bool(result["widgets"])
    if not result["widgets"]: result["errors"] = 1
    return result, None


def _notify_shared(db, cur, user, row, access):
    recipients = set(access["userIds"])
    cur.execute("SELECT * FROM users WHERE NOT blocked")
    candidates = cur.fetchall()
    if access["mode"] == "all":
        recipients.update(r["id"] for r in candidates)
    elif access["mode"] == "roles":
        recipients.update(r["id"] for r in candidates if r["role"] in access["roles"] or r.get("custom_role") in access["roles"])
    # Sharing не делает панель доступной без builder.view; не раскрываем даже её название
    # уведомлением пользователю, который не сможет открыть объект.
    for target in sorted(candidates, key=lambda item: item["id"]):
        uid = target["id"]
        if uid == user["id"] or uid not in recipients:
            continue
        if "view" not in base.C.role_perms_of(db, cur, target).get("builder", []):
            continue
        base.C.notify(db, cur, uid, "dashboard.shared", "Опубликована панель: %s" % row["title"],
                      "Доступ: %s · владелец: %s" % (access["mode"], user["name"]), "Дашборд", row["id"],
                      dedupe="dashboard.shared:%s:%s:%s" % (row["id"], uid, row["revision"]))


def dashboard_publish(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); _owner(db, cur, u, row)
    payload = dict(row["payload"] or {})
    access = _access(db, cur, p.get("access", payload.get("access") or {}))
    preview = _preview(db, cur, u, row)
    if not preview["widgets"] or preview["errors"]:
        base._err("Устраните ошибки виджетов и добавьте хотя бы один виджет перед публикацией", "Панель не готова", "DASHBOARD_INVALID", 409)
    payload["versions"] = _history(payload, row["title"], payload.get("description", ""), u, p.get("note") or "Перед публикацией")
    now = base.C.now_ms(); payload.update(access=access, publishedAt=now, publishedBy=u["id"])
    saved = _save(db, cur, u, "dashboard_definition", row["title"], "Опубликован", payload, row["owner_id"], row["id"], p.get("expectedRevision"))
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Дашборд M17 опубликован", "Дашборд", row["id"], {"access": access, "revision": saved["revision"]})
    _notify_shared(db, cur, u, saved, access)
    return base._row_obj(saved), base.C.msg("Дашборд опубликован", "Значения получателей рассчитываются по их правам")


def dashboard_access(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); _owner(db, cur, u, row)
    payload = dict(row["payload"] or {})
    access = _access(db, cur, p.get("access"))
    payload["versions"] = _history(payload, row["title"], payload.get("description", ""), u, "До изменения доступа")
    payload["access"] = access
    saved = _save(db, cur, u, "dashboard_definition", row["title"], row["status"], payload, row["owner_id"], row["id"], p.get("expectedRevision"))
    db.audit(cur, "AUDIT", "warning", u["id"], "builder", "Изменён доступ к дашборду M17", "Дашборд", row["id"], access)
    if row["status"] == "Опубликован": _notify_shared(db, cur, u, saved, access)
    return base._row_obj(saved), base.C.msg("Доступ сохранён")


def dashboard_unpublish(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); _owner(db, cur, u, row)
    saved = _save(db, cur, u, "dashboard_definition", row["title"], "Черновик", dict(row["payload"] or {}), row["owner_id"], row["id"], p.get("expectedRevision"))
    db.audit(cur, "AUDIT", "warning", u["id"], "builder", "Публикация дашборда M17 снята", "Дашборд", row["id"])
    return base._row_obj(saved), base.C.msg("Панель возвращена в черновики")


def dashboard_delete(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); _owner(db, cur, u, row)
    cur.execute("""UPDATE domain_records SET payload=payload-'activeDashboardId',revision=revision+1,
                   updated_by=%s,updated_at=%s WHERE kind='dashboard_layout' AND payload->>'activeDashboardId'=%s""",
                (u["id"], base.C.now_ms(), row["id"]))
    base._delete_row(db, cur, row["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "builder", "Дашборд M17 удалён", "Дашборд", row["id"], {"title": row["title"]})
    return True, base.C.msg("Дашборд удалён")


def dashboard_versions(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); _owner(db, cur, u, row, "view")
    versions = [{k: v for k, v in item.items() if k != "snapshot"} for item in (row["payload"] or {}).get("versions") or []]
    return {"id": row["id"], "versions": list(reversed(versions))}, None


def dashboard_restore(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); _owner(db, cur, u, row)
    number = base.C.api_int(p, "version", lo=1, label="Версия")
    old_payload = row["payload"] or {}
    version = next((v for v in old_payload.get("versions") or [] if int(v.get("v", 0)) == number), None)
    if not version: base._err("Версия дашборда не найдена", "Объект не найден", "NOT_FOUND", 404)
    snap = version["snapshot"]
    title, description, payload = _normalise(db, cur, u, snap, None)
    payload["versions"] = _history(old_payload, row["title"], old_payload.get("description", ""), u, "Перед восстановлением v%d" % number)
    payload["description"] = description; payload["access"] = {"mode": "private", "userIds": [], "roles": []}
    saved = _save(db, cur, u, "dashboard_definition", title, "Черновик", payload, row["owner_id"], row["id"], p.get("expectedRevision"))
    db.audit(cur, "AUDIT", "warning", u["id"], "builder", "Восстановлена версия дашборда M17", "Дашборд", row["id"], {"version": number})
    return base._row_obj(saved), base.C.msg("Версия восстановлена как приватный черновик")


def dashboard_activate(db, cur, u, p):
    rid = p.get("id") or None
    if rid: _get(db, cur, u, rid)
    cur.execute("SELECT * FROM domain_records WHERE kind='dashboard_layout' AND owner_id=%s ORDER BY created_at LIMIT 1", (u["id"],))
    old = cur.fetchone(); payload = dict((old or {}).get("payload") or {})
    payload["activeDashboardId"] = rid
    payload.setdefault("intervalSec", 12)
    return base.ext_save(db, cur, u, {"kind": "dashboard_layout", "id": (old or {}).get("id"),
        "title": "Персональная панель", "status": "Активна", "payload": payload})


def dashboard_template_save(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); _owner(db, cur, u, row, "view")
    title = base.C.api_str(p, "title", "Шаблон: " + row["title"], 300, "Название шаблона", True)
    snapshot = _snapshot(row["title"], (row["payload"] or {}).get("description", ""), row["payload"] or {})
    snapshot["access"] = {"mode": "private", "userIds": [], "roles": []}
    payload = {"dashboard": snapshot, "access": {"mode": "all", "userIds": [], "roles": []}}
    saved = _save(db, cur, u, "dashboard_template", title, "Опубликован", payload, u["id"])
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Сохранён шаблон дашборда M17", "Шаблон дашборда", saved["id"], {"sourceId": row["id"]})
    return base._row_obj(saved), base.C.msg("Шаблон опубликован в общем каталоге")


def dashboard_template_apply(db, cur, u, p):
    template = _get(db, cur, u, p.get("templateId"), "dashboard_template")
    base.C.guard(db, cur, u, "builder", "edit")
    snap = dict((template["payload"] or {}).get("dashboard") or {})
    snap["title"] = p.get("title") or snap.get("title") or template["title"]
    snap["access"] = {"mode": "private"}
    title, description, payload = _normalise(db, cur, u, snap)
    payload["description"] = description
    saved = _save(db, cur, u, "dashboard_definition", title, "Черновик", payload, u["id"])
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Дашборд создан из шаблона M17", "Дашборд", saved["id"], {"templateId": template["id"]})
    return base._row_obj(saved), base.C.msg("Панель создана из шаблона", "Приватный черновик")


def dashboard_template_delete(db, cur, u, p):
    row = _get(db, cur, u, p.get("id"), "dashboard_template"); _owner(db, cur, u, row)
    base._delete_row(db, cur, row["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "builder", "Шаблон дашборда M17 удалён", "Шаблон дашборда", row["id"])
    return True, base.C.msg("Шаблон удалён")


def dashboard_export(db, cur, u, p):
    row = _get(db, cur, u, p.get("id")); view = _preview(db, cur, u, row)
    cards = []
    for widget in view["widgets"]:
        title = widget["title"]
        if widget["kind"] == "metric" and widget["status"] == "ok":
            value = "—" if widget["value"] is None else str(widget["value"])
            text = "<strong>%s</strong><br>записей: %d · источник: %s" % (html.escape(value), widget["count"], html.escape(widget.get("source") or ""))
        elif widget["status"] == "error":
            text = "Виджет недоступен"
        else:
            text = "Встроенный виджет M00; интерактивное представление доступно в приложении"
        cards.append('<section><h2>%s</h2><p>%s</p></section>' % (html.escape(title), text))
    stamp = datetime.datetime.fromtimestamp(view["generatedAt"] / 1000).strftime("%d.%m.%Y %H:%M:%S")
    document = '<!doctype html><html lang="ru"><meta charset="utf-8"><title>%s</title><style>body{font:14px Arial;max-width:1100px;margin:30px auto;color:#172033}section{display:inline-block;vertical-align:top;width:30%%;min-height:100px;margin:1%%;padding:16px;border:1px solid #ccd5e1;border-radius:8px}strong{font-size:28px}@media print{body{margin:0}section{break-inside:avoid}}</style><h1>%s</h1><p>Сформировано: %s · ревизия данных: %d · пользователь: %s</p>%s</html>' % (
        html.escape(row["title"]), html.escape(row["title"]), html.escape(stamp), view["rev"], html.escape(u["name"]), "".join(cards))
    # Export — запись аудита, поэтому операция намеренно не входит в READ_ACTIONS:
    # прямой RPC журналируется так же, как выгрузка кнопкой браузера.
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Экспорт дашборда M17", "Дашборд", row["id"],
             {"sourceRev": view["rev"], "widgets": len(cards), "format": "html"})
    return {"fileName": "dashboard-%s.html" % row["id"], "content": document,
            "contentType": "text/html;charset=utf-8", "count": len(cards)}, None


def install(namespace, extension):
    global base
    base = extension
    base.KINDS.update(DASH_KINDS)
    base.C.__dict__.update(namespace)
    handlers = {
        "dashboard.create": dashboard_create, "dashboard.update": dashboard_update,
        "dashboard.preview": dashboard_preview, "dashboard.publish": dashboard_publish,
        "dashboard.access": dashboard_access, "dashboard.unpublish": dashboard_unpublish,
        "dashboard.delete": dashboard_delete, "dashboard.versions": dashboard_versions,
        "dashboard.restore": dashboard_restore, "dashboard.activate": dashboard_activate,
        "dashboard.template.save": dashboard_template_save, "dashboard.template.apply": dashboard_template_apply,
        "dashboard.template.delete": dashboard_template_delete, "dashboard.export": dashboard_export,
        "dashboard.diagnostics": dashboard_diagnostics,
    }
    base.C.HANDLERS.update(handlers)
    return {"read": READ_ACTIONS}
