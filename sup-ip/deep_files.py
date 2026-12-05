# -*- coding: utf-8 -*-
"""Углубление M09 «Документы»: файлы и версии, поиск, комплекты, архив (ТТ-2 §2.22, §26).

Дополняет deep_docs (классификатор, карточка, маршруты) операциями работы с файлами:
контроль формата и размера, пакетная загрузка, предпросмотр, сравнение версий,
поиск по метаданным и полнотекстовый поиск при включённом компоненте, связи с объектами
M01/M02/M07/M08/M10, комплекты документов и контроль комплектности, архивирование
и восстановление, резервная копия файлов, выгрузка реестра.
"""
import base64
import hashlib
import json
import os

import deepcore as C
from deepcore import E, now, today, clone

C.register("docKit", "doc_kits", "docs", "КД", "kit", "project", "Комплект документов")

# Допустимые форматы вложений (исполняемые файлы не принимаются — AC-M09-03, AC-M10-26)
DOC_FORMATS = {
    "pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "doc": "application/msword", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel", "csv": "text/csv", "txt": "text/plain", "md": "text/markdown",
    "html": "text/html", "xml": "application/xml", "json": "application/json",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation", "zip": "application/zip",
}
TEXT_EXT = ("txt", "csv", "md", "html", "xml", "json")
IMAGE_EXT = ("png", "jpg", "jpeg", "gif", "bmp")
LINK_KINDS = ("project", "task", "risk", "controlPoint", "calc")
KIT_STATUS = ["Формируется", "Укомплектован", "Некомплект", "Закрыт"]

READS = ["doc.formats", "doc.preview", "doc.search", "doc.compare", "doc.history", "doc.stale",
         "doc.links", "doc.kit.list", "doc.kit.check", "doc.kit.card"]


def ext_of(name):
    return os.path.splitext(str(name or ""))[1].lower().lstrip(".")


def doc_limit(db, cur):
    s = db.settings(cur) or {}
    mb = float((s.get("dirDocs") or {}).get("maxFileSizeMb") or 25)
    return int(min(mb, 25) * 1024 * 1024)


def fulltext_on(db, cur):
    return bool(((db.settings(cur) or {}).get("components") or {}).get("fulltext"))


def check_file(db, cur, name, size):
    ext = ext_of(name)
    if ext not in DOC_FORMATS:
        E("Формат «%s» не поддерживается хранилищем документов. Допустимо: %s"
          % (ext or "—", ", ".join(sorted(DOC_FORMATS))), "BAD_FORMAT", 400, "Проверка формата")
    limit = doc_limit(db, cur)
    if size > limit:
        E("Файл %.2f МБ превышает лимит %.0f МБ" % (size / 1048576.0, limit / 1048576.0),
          "FILE_TOO_LARGE", 413, "Проверка размера")
    if size <= 0:
        E("Пустой файл не загружается", "EMPTY_FILE")
    return ext


def version_of(doc, v=None):
    vs = doc.get("versions") or []
    if not vs:
        E("У документа нет загруженных версий", "NO_VERSION", 404)
    if v is None:
        return vs[-1]
    ver = next((x for x in vs if int(x["v"]) == int(v)), None)
    if not ver:
        E("Версия %s не найдена" % v, "NOT_FOUND", 404)
    return ver


def stale_info(doc, ver=None):
    """Признак устаревшей версии (AC-M09-17)."""
    vs = doc.get("versions") or []
    attrs = doc.get("attrs") or {}
    reasons = []
    if doc.get("status") == "Устарел":
        reasons.append("Документ переведён в статус «Устарел»")
    review = attrs.get("reviewDate")
    if review and str(review) < today():
        reasons.append("Наступил срок пересмотра (%s)" % review)
    if ver and vs and int(ver["v"]) < int(vs[-1]["v"]):
        reasons.append("Загружена более новая версия v%s" % vs[-1]["v"])
    route = doc.get("route") or {}
    if route.get("version") and ver and int(ver["v"]) > int(route["version"]) and route.get("approvedAt"):
        reasons.append("Утверждена версия v%s, просматривается v%s" % (route["version"], ver["v"]))
    return {"stale": bool(reasons), "reasons": reasons}


def docs_visible(db, cur, u):
    policy = C.G["access_policy"](db, cur, u)
    return [d for d in db.all_ent(cur, "doc")
            if C.G["object_visible"](db, cur, u, "doc", d, policy)]


def links_of(doc):
    return list((doc.get("attrs") or {}).get("links") or [])


def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]
    put_file = g["atomic_publish_file"]
    path_of = g["file_path"]
    read_bytes = g["read_file_bytes"]

    def store(db, cur, u, doc, v, name, body):
        """Запись файла версии в хранилище data/files с контрольной суммой.

        Публикация файла выполняется атомарно (временный файл + fsync + rename);
        фиксация транзакции БД производится диспетчером RPC после возврата обработчика.
        """
        ext = check_file(db, cur, name, len(body))
        sha = hashlib.sha256(body).hexdigest()
        cur.execute("UPDATE doc_versions SET stored=TRUE, size=%s, file_name=%s, sha256=%s "
                    "WHERE doc_id=%s AND v=%s", (len(body), name[:200], sha, doc["id"], int(v)))
        put_file(path_of(doc["id"], int(v)), body, lambda: None)
        C.audit(db, cur, u, "docs", "Загружен файл версии документа", "Документ", doc["id"],
                {"code": doc["code"], "v": int(v), "name": name, "size": len(body), "sha256": sha},
                cat="INTEGRATION")
        return {"v": int(v), "name": name, "size": len(body), "sha256": sha, "format": ext,
                "mime": DOC_FORMATS[ext]}

    # ---------------------------------------------------------- контроль ввода файлов
    _create = core["doc.create"]

    def create_checked(db, cur, u, p):
        if p.get("fileName"):
            check_file(db, cur, p["fileName"], C.i(p, "fileSize", default=1, label="Размер файла"))
        return _create(db, cur, u, p)

    core["doc.create"] = create_checked

    _version = core["doc.version"]

    def version_checked(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        if d.get("status") in ("Утверждён", "Действует") and not p.get("newVersion"):
            E("Утверждённая версия не перезаписывается: загрузите новую версию (newVersion=true)",
              "VERSION_LOCKED", 409, "Запрет перезаписи утверждённой версии")
        if p.get("fileName"):
            check_file(db, cur, p["fileName"], C.i(p, "fileSize", default=1, label="Размер файла"))
        return _version(db, cur, u, p)

    core["doc.version"] = version_checked

    @reg("doc.formats")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "docs", "view")
        return {"formats": DOC_FORMATS, "maxSizeMb": round(doc_limit(db, cur) / 1048576.0, 2),
                "preview": {"pdf": True, "image": True, "text": True, "office": "выгрузка файла"},
                "fulltext": fulltext_on(db, cur),
                "note": "Исполняемые файлы не принимаются; лимит настраивается в M14 (dirDocs)"}, None

    @reg("doc.upload")
    def h(db, cur, u, p):
        """Загрузка файла версии через RPC (эквивалент POST /api/files/{id}/{v})."""
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "edit", d)
        ver = version_of(d, p.get("v"))
        approved_v = int((d.get("route") or {}).get("version") or 0)
        if ver.get("stored") and (d.get("status") in ("Утверждён", "Действует") or int(ver["v"]) <= approved_v) \
                and not p.get("newVersion"):
            E("Версия v%s утверждена и не перезаписывается (newVersion=true — новая версия)" % ver["v"],
              "VERSION_LOCKED", 409, "Запрет перезаписи утверждённой версии")
        name = C.s(p, "name", default=ver.get("name") or "file.bin", maxlen=200, label="Имя файла")
        raw = C.s(p, "base64", required=True, maxlen=40_000_000, label="Содержимое файла")
        try:
            body = base64.b64decode(raw, validate=True)
        except Exception:
            E("Содержимое файла должно быть корректной строкой base64", "BAD_BASE64")
        info = store(db, cur, u, d, ver["v"], name, body)
        db.save_ent(cur, "doc", d)
        return {"doc": db.get_ent(cur, "doc", d["id"]), "version": info}, \
            C.msg("Файл загружен", "%s · %.1f КБ" % (name, len(body) / 1024.0))

    @reg("doc.batch")
    def h(db, cur, u, p):
        """Пакетная загрузка документов с протоколом ошибок (AC-M09-02, TP-M09-07)."""
        pid = C.s(p, "projectId", required=True, label="Проект")
        C.guard(db, cur, u, "docs", "create", {"projectId": pid})
        C.project(db, cur, pid)
        items = C.lst(p, "items", maxlen=50, label="Пакет документов")
        if not items:
            E("Пакет не содержит документов")
        prepared, errors = [], []
        for n, it in enumerate(items, start=1):
            try:
                if not isinstance(it, dict):
                    E("Элемент пакета должен быть объектом")
                title = C.s(it, "title", required=True, maxlen=300, label="Наименование")
                dtype = C.s(it, "type", required=True, maxlen=100, label="Тип документа")
                name = C.s(it, "fileName", required=True, maxlen=200, label="Имя файла")
                body = b""
                if it.get("base64"):
                    try:
                        body = base64.b64decode(it["base64"], validate=True)
                    except Exception:
                        E("Содержимое файла должно быть корректной строкой base64", "BAD_BASE64")
                    check_file(db, cur, name, len(body))
                else:
                    check_file(db, cur, name, C.i(it, "fileSize", default=1, label="Размер файла"))
                prepared.append({"n": n, "title": title, "type": dtype, "fileName": name, "body": body,
                                 "fileSize": len(body) or C.i(it, "fileSize", default=0, label="Размер файла"),
                                 "classifier": it.get("classifier") or {}, "note": it.get("note") or ""})
            except g["RpcError"] as ex:
                errors.append({"n": n, "code": ex.code, "message": str(ex)})
        created = []
        for it in prepared:
            d, _m = create_checked(db, cur, u, {"title": it["title"], "type": it["type"], "projectId": pid,
                                              "fileName": it["fileName"], "fileSize": it["fileSize"],
                                              "note": it["note"] or "Пакетная загрузка"})
            if it["classifier"]:
                core["doc.attrs"](db, cur, u, {"id": d["id"], "data": it["classifier"]})
            if it["body"]:
                store(db, cur, u, d, 1, it["fileName"], it["body"])
            created.append(db.get_ent(cur, "doc", d["id"]))
        C.audit(db, cur, u, "docs", "Пакетная загрузка документов", "Проект", pid,
                {"created": len(created), "errors": len(errors)}, cat="INTEGRATION")
        return {"created": created, "errors": errors, "total": len(items)}, \
            C.msg("Пакет обработан", "Загружено: %d · ошибок: %d" % (len(created), len(errors)),
                  "ok" if not errors else "warn")

    @reg("doc.preview")
    def h(db, cur, u, p):
        """Предпросмотр поддерживаемых форматов (AC-M09-16, TP-M09-23/24/25)."""
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "view", d)
        ver = version_of(d, p.get("v"))
        data, name, demo = read_bytes(db, cur, u, d["id"], int(ver["v"]))
        ext = ext_of(name) or ext_of(ver.get("name"))
        out = {"docId": d["id"], "code": d["code"], "v": int(ver["v"]), "name": name,
               "size": len(data), "demo": demo, "format": ext,
               "mime": DOC_FORMATS.get(ext, "application/octet-stream"),
               "download": "/api/files/%s/%d" % (d["id"], int(ver["v"]))}
        out.update(stale_info(d, ver))
        if ext in IMAGE_EXT:
            out.update(kind="image", supported=True, base64=base64.b64encode(data).decode())
        elif ext == "pdf":
            out.update(kind="pdf", supported=True, base64=base64.b64encode(data).decode())
        elif ext in TEXT_EXT or demo:
            out.update(kind="text", supported=True, text=data.decode("utf-8", "replace")[:20000])
        else:
            out.update(kind="office", supported=True,
                       note="Формат открывается выгрузкой файла или средствами офисного пакета")
        return out, None

    @reg("doc.search")
    def h(db, cur, u, p):
        """Поиск по метаданным и полнотекстовый поиск (TP-M09-21/22)."""
        C.guard(db, cur, u, "docs", "view")
        mode = p.get("mode", "meta")
        if mode not in ("meta", "fulltext"):
            E("Режим поиска: meta/fulltext")
        if mode == "fulltext" and not fulltext_on(db, cur):
            E("Компонент полнотекстового поиска отключён (включается администратором)",
              "FULLTEXT_DISABLED", 409, "Поиск")
        q = C.s(p, "q", maxlen=200).strip().lower()
        rows = docs_visible(db, cur, u)
        found = []
        for d in rows:
            cls = d.get("classifier") or {}
            attrs = d.get("attrs") or {}
            if p.get("projectId") and d.get("projectId") != p["projectId"]:
                continue
            if p.get("type") and d.get("type") != p["type"]:
                continue
            if p.get("author") and d.get("author") != p["author"]:
                continue
            for k in ("stage", "grif", "category"):
                if p.get(k) and cls.get(k) != p[k]:
                    continue
            if p.get("status") and d.get("status") != p["status"]:
                continue
            if p.get("from") or p.get("to"):
                vs = d.get("versions") or []
                ts = vs[-1]["ts"] if vs else 0
                day = g["dISO"](g["datetime"].datetime.fromtimestamp(ts / 1000).date()) if ts else ""
                if p.get("from") and day < p["from"]:
                    continue
                if p.get("to") and day > p["to"]:
                    continue
            hay = " ".join([d.get("title", ""), d.get("code", ""), d.get("type", ""),
                            json.dumps(cls, ensure_ascii=False), json.dumps(attrs, ensure_ascii=False)]).lower()
            hit = {"where": "meta"}
            if q and q not in hay:
                if mode != "fulltext":
                    continue
                text = ""
                for ver in reversed(d.get("versions") or []):
                    if not ver.get("stored"):
                        continue
                    ext = ext_of(ver.get("name"))
                    if ext not in TEXT_EXT:
                        continue
                    try:
                        body, _n, _demo = read_bytes(db, cur, u, d["id"], int(ver["v"]))
                        text = body.decode("utf-8", "replace").lower()
                    except g["RpcError"]:
                        text = ""
                    break
                if q not in text:
                    continue
                pos = text.find(q)
                hit = {"where": "fulltext", "snippet": text[max(0, pos - 60):pos + 120]}
            item = {"id": d["id"], "code": d["code"], "title": d["title"], "type": d["type"],
                    "status": d["status"], "projectId": d["projectId"], "classifier": cls,
                    "versions": len(d.get("versions") or []), "author": d.get("author")}
            item.update(hit)
            item.update(stale_info(d))
            found.append(item)
        limit = C.i(p, "limit", default=100, lo=1, hi=500, label="Ограничение выборки")
        return {"items": found[:limit], "total": len(found), "mode": mode,
                "fulltext": fulltext_on(db, cur), "q": q}, None

    @reg("doc.search.config")
    def h(db, cur, u, p):
        """Включение компонента полнотекстового поиска (M14)."""
        C.guard(db, cur, u, "admin", "edit")
        s = db.settings(cur) or {}
        comp = dict(s.get("components") or {})
        before = bool(comp.get("fulltext"))
        comp["fulltext"] = bool(p.get("fulltext"))
        s["components"] = comp
        db.save_settings(cur, s)
        C.audit(db, cur, u, "docs", "Компонент полнотекстового поиска изменён", "Настройка", "components",
                {"before": before, "after": comp["fulltext"]}, cat="AUDIT")
        return {"fulltext": comp["fulltext"]}, C.msg("Настройка поиска сохранена")

    @reg("doc.compare")
    def h(db, cur, u, p):
        """Сравнение метаданных версий (TP-M09-15)."""
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "view", d)
        a = version_of(d, C.i(p, "v1", lo=1, label="Версия 1"))
        b = version_of(d, C.i(p, "v2", lo=1, label="Версия 2"))
        diffs = []
        for k, label in (("name", "Имя файла"), ("size", "Размер"), ("note", "Примечание"),
                         ("by", "Автор версии"), ("sha256", "Контрольная сумма"), ("stored", "Файл в хранилище")):
            if a.get(k) != b.get(k):
                diffs.append({"field": k, "label": label, "a": a.get(k), "b": b.get(k)})
        return {"docId": d["id"], "v1": a, "v2": b, "diffs": diffs, "same": not diffs,
                "sizeDelta": int(b.get("size") or 0) - int(a.get("size") or 0)}, None

    @reg("doc.history")
    def h(db, cur, u, p):
        """История документа: версии, маршрут, журнал M15 (AC-M09-21)."""
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "view", d)
        cur.execute("SELECT ts,cat,action,user_id,details FROM events WHERE obj_id=%s ORDER BY ts", (d["id"],))
        events = [{"ts": r["ts"], "cat": r["cat"], "action": r["action"], "by": r["user_id"],
                   "details": r["details"]} for r in cur.fetchall()]
        return {"docId": d["id"], "versions": d.get("versions") or [],
                "route": (d.get("route") or {}).get("history") or [],
                "events": events, "total": len(events)}, None

    @reg("doc.stale")
    def h(db, cur, u, p):
        """Реестр устаревших документов и версий (AC-M09-17)."""
        C.guard(db, cur, u, "docs", "view")
        items = []
        for d in docs_visible(db, cur, u):
            info = stale_info(d, (d.get("versions") or [None])[-1])
            if info["stale"]:
                items.append({"id": d["id"], "code": d["code"], "title": d["title"],
                              "status": d["status"], "reasons": info["reasons"]})
        return {"items": items, "total": len(items), "date": today()}, None

    # ---------------------------------------------------------- архивирование
    @reg("doc.archive")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "edit", d)
        if d.get("status") == "Архивный":
            E("Документ уже в архиве", "ALREADY_ARCHIVED", 409)
        attrs = dict(d.get("attrs") or {})
        attrs["archive"] = {"by": u["id"], "at": now(), "from": d["status"],
                            "reason": C.s(p, "reason", maxlen=500)}
        d["attrs"] = attrs
        d["status"] = "Архивный"
        db.save_ent(cur, "doc", d)
        C.audit(db, cur, u, "docs", "Документ архивирован", "Документ", d["id"],
                {"code": d["code"], "versions": len(d.get("versions") or [])})
        return d, C.msg("Документ в архиве", "Файлы и история сохранены")

    @reg("doc.restore")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "edit", d)
        if d.get("status") != "Архивный":
            E("Восстанавливается архивный документ", "NOT_ARCHIVED")
        attrs = dict(d.get("attrs") or {})
        arch = attrs.get("archive") or {}
        d["status"] = arch.get("from") or "Черновик"
        attrs["restore"] = {"by": u["id"], "at": now()}
        d["attrs"] = attrs
        db.save_ent(cur, "doc", d)
        C.audit(db, cur, u, "docs", "Документ восстановлен из архива", "Документ", d["id"],
                {"code": d["code"], "status": d["status"]})
        return d, C.msg("Документ восстановлен", "Статус «%s»" % d["status"])

    # ---------------------------------------------------------- связи с объектами
    @reg("doc.links")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "view", d)
        return {"docId": d["id"], "links": links_of(d), "kinds": list(LINK_KINDS),
                "projectId": d.get("projectId"), "taskId": d.get("taskId"), "riskId": d.get("riskId")}, None

    @reg("doc.link")
    def h(db, cur, u, p):
        """Связь документа с проектом, задачей, риском, контрольной точкой, расчётом."""
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "edit", d)
        kind = C.s(p, "kind", required=True, label="Вид связи")
        if kind not in LINK_KINDS:
            E("Вид связи: %s" % ", ".join(LINK_KINDS))
        tid = C.s(p, "targetId", required=True, label="Объект связи")
        if kind == "controlPoint":
            obj = C.readable(db, cur, u, "controlPoint", tid)
        else:
            obj = g["get_req"](db, cur, kind, tid)
            C.guard(db, cur, u, {"project": "portfolio", "task": "tasks", "risk": "risks",
                                 "calc": "calcs"}[kind], "view", obj)
        if kind != "project" and obj.get("projectId") and d.get("projectId") \
                and obj["projectId"] != d["projectId"]:
            E("Объект связи принадлежит другому проекту", "CROSS_PROJECT")
        links = [x for x in links_of(d) if not (x["kind"] == kind and x["id"] == tid)]
        links.append({"kind": kind, "id": tid, "ts": now(), "by": u["id"],
                      "title": obj.get("title") or obj.get("name") or obj.get("code")})
        attrs = dict(d.get("attrs") or {})
        attrs["links"] = links[:100]
        d["attrs"] = attrs
        if kind == "task":
            d["taskId"] = tid
        if kind == "risk":
            d["riskId"] = tid
        db.save_ent(cur, "doc", d)
        C.audit(db, cur, u, "docs", "Связь документа установлена", "Документ", d["id"],
                {"code": d["code"], "kind": kind, "target": tid})
        return {"docId": d["id"], "links": links}, C.msg("Связь сохранена", "%s → %s" % (kind, tid))

    @reg("doc.unlink")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "edit", d)
        kind = C.s(p, "kind", required=True, label="Вид связи")
        tid = C.s(p, "targetId", required=True, label="Объект связи")
        attrs = dict(d.get("attrs") or {})
        before = links_of(d)
        attrs["links"] = [x for x in before if not (x["kind"] == kind and x["id"] == tid)]
        if len(attrs["links"]) == len(before):
            E("Связь не найдена", "NOT_FOUND", 404)
        d["attrs"] = attrs
        db.save_ent(cur, "doc", d)
        C.audit(db, cur, u, "docs", "Связь документа удалена", "Документ", d["id"],
                {"code": d["code"], "kind": kind, "target": tid})
        return {"docId": d["id"], "links": attrs["links"]}, C.msg("Связь удалена")

    # ---------------------------------------------------------- комплекты документов
    @reg("doc.kit.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "docs", "view")
        rows = C.list_visible(db, cur, u, "docKit")
        if p.get("projectId"):
            rows = [x for x in rows if x.get("projectId") == p["projectId"]]
        return {"items": rows, "statuses": KIT_STATUS}, None

    @reg("doc.kit.card")
    def h(db, cur, u, p):
        k = C.readable(db, cur, u, "docKit", C.s(p, "id", required=True, label="Комплект"))
        return {"kit": k, "check": kit_check(db, cur, u, k)}, None

    def kit_check(db, cur, u, k):
        docs = docs_visible(db, cur, u)
        required = k.get("required") or []
        present, missing = [], []
        for req in required:
            match = [d for d in docs if d.get("projectId") == k.get("projectId")
                     and (not req.get("type") or d.get("type") == req["type"])
                     and (not req.get("title") or req["title"].lower() in d.get("title", "").lower())
                     and (not req.get("docId") or d["id"] == req["docId"])]
            actual = [d for d in match if d.get("status") in ("Утверждён", "Действует")]
            item = {"requirement": req, "found": len(match), "actual": len(actual),
                    "docs": [{"id": d["id"], "code": d["code"], "status": d["status"]} for d in match[:10]]}
            if actual:
                present.append(item)
            else:
                missing.append(item)
        total = len(required)
        return {"kitId": k["id"], "required": total, "present": len(present), "missing": missing,
                "items": present + missing, "complete": total > 0 and not missing,
                "pct": round(100.0 * len(present) / total, 1) if total else 0.0}

    @reg("doc.kit.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "docs", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "docKit", p)
            k = C.writable(db, cur, u, "docKit", C.get(db, cur, "docKit", p["id"]))
        else:
            k = C.new_obj(db, cur, u, "docKit", p)
        k["name"] = C.s(p, "name", default=k.get("name"), required=True, maxlen=200, label="Наименование комплекта")
        pid = C.s(p, "projectId", default=k.get("projectId"), required=True, label="Проект")
        C.project(db, cur, pid)
        k["projectId"] = pid
        k["stage"] = C.s(p, "stage", default=k.get("stage", ""), maxlen=100)
        req = []
        for it in C.lst(p, "required", default=k.get("required", []), maxlen=100, label="Состав комплекта"):
            if not isinstance(it, dict):
                E("Позиция комплекта: объект с type/title/docId")
            req.append({"type": str(it.get("type") or "")[:100], "title": str(it.get("title") or "")[:200],
                        "docId": str(it.get("docId") or "")[:64], "note": str(it.get("note") or "")[:300]})
        if not req:
            E("Комплект должен содержать хотя бы одну позицию")
        k["required"] = req
        chk = kit_check(db, cur, u, k)
        k["status"] = "Укомплектован" if chk["complete"] else "Некомплект"
        C.history(k, u, "Комплект сохранён", {"required": len(req), "present": chk["present"]})
        C.save(db, cur, "docKit", k)
        C.audit(db, cur, u, "docs", "Комплект документов сохранён", "Комплект", k["id"],
                {"code": k["code"], "required": len(req), "complete": chk["complete"]})
        return {"kit": k, "check": chk}, C.msg("Комплект сохранён", "Укомплектовано %d из %d"
                                              % (chk["present"], chk["required"]),
                                              "ok" if chk["complete"] else "warn")

    @reg("doc.kit.check")
    def h(db, cur, u, p):
        k = C.readable(db, cur, u, "docKit", C.s(p, "id", required=True, label="Комплект"))
        return kit_check(db, cur, u, k), None

    @reg("doc.kit.close")
    def h(db, cur, u, p):
        k = C.writable(db, cur, u, "docKit", C.get(db, cur, "docKit", C.s(p, "id", required=True, label="Комплект")))
        C.guard(db, cur, u, "docs", "approve", {"projectId": k.get("projectId")})
        chk = kit_check(db, cur, u, k)
        if not chk["complete"] and not p.get("force"):
            E("Комплект не укомплектован: %d позиций без действующих документов" % len(chk["missing"]),
              "KIT_INCOMPLETE", 409, "Проверка комплектности")
        k["status"] = "Закрыт"
        k["closedAt"] = now()
        k["closedBy"] = u["id"]
        C.history(k, u, "Комплект закрыт", {"complete": chk["complete"]})
        C.save(db, cur, "docKit", k)
        C.audit(db, cur, u, "docs", "Комплект документов закрыт", "Комплект", k["id"], {"code": k["code"]})
        return k, C.msg("Комплект закрыт", k["code"])

    @reg("doc.kit.delete")
    def h(db, cur, u, p):
        k = C.writable(db, cur, u, "docKit", C.get(db, cur, "docKit", p["id"]), op="delete")
        C.drop(db, cur, "docKit", k["id"])
        C.audit(db, cur, u, "docs", "Комплект документов удалён", "Комплект", k["id"], {"code": k["code"]})
        return True, C.msg("Комплект удалён")

    # ---------------------------------------------------------- реестр, резервная копия
    @reg("doc.export")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "docs", "view")
        rows = docs_visible(db, cur, u)
        if p.get("projectId"):
            rows = [d for d in rows if d.get("projectId") == p["projectId"]]
        head = ["Шифр", "Наименование", "Тип", "Категория", "Стадия", "Гриф", "Статус", "Версий", "Автор"]
        body = []
        for d in rows:
            cls = d.get("classifier") or {}
            body.append([d["code"], d["title"], d["type"], cls.get("category", "—"), cls.get("stage", "—"),
                         cls.get("grif", "—"), d["status"], len(d.get("versions") or []),
                         C.user_row(db, cur, d["author"])["name"] if d.get("author") else "—"])
        return C.export(db, cur, u, "docs", "Реестр документов", head, body, p.get("format", "xlsx")), None

    @reg("doc.backup")
    def h(db, cur, u, p):
        """Резервная копия файлов документа (TP-M09-37)."""
        C.guard(db, cur, u, "docs", "export")
        rows = docs_visible(db, cur, u)
        if p.get("id"):
            rows = [d for d in rows if d["id"] == p["id"]]
        files = []
        for d in rows:
            for ver in d.get("versions") or []:
                if not ver.get("stored"):
                    continue
                data, name, demo = read_bytes(db, cur, u, d["id"], int(ver["v"]))
                if demo:
                    continue
                files.append({"docId": d["id"], "code": d["code"], "v": int(ver["v"]), "name": name,
                              "sha256": ver.get("sha256"), "base64": base64.b64encode(data).decode()})
        pack = {"kind": "supip-doc-files", "version": 1, "ts": now(), "files": files}
        raw = json.dumps(pack, ensure_ascii=False).encode("utf-8")
        C.audit(db, cur, u, "docs", "Резервная копия файлов документов", "Документ", p.get("id") or "",
                {"files": len(files), "bytes": len(raw)}, cat="INTEGRATION")
        return {"name": "doc-files-%s.json" % today(), "base64": base64.b64encode(raw).decode(),
                "files": len(files), "sha256": hashlib.sha256(raw).hexdigest()}, \
            C.msg("Копия файлов сформирована", "Файлов: %d" % len(files))

    @reg("doc.files.restore")
    def h(db, cur, u, p):
        """Восстановление файлов из резервной копии (TP-M09-38)."""
        C.guard(db, cur, u, "docs", "create")
        raw = C.s(p, "data", required=True, maxlen=60_000_000, label="Данные копии")
        try:
            pack = json.loads(base64.b64decode(raw, validate=True).decode("utf-8"))
        except Exception:
            E("Копия файлов повреждена или не является пакетом СУП-ИП", "BAD_BACKUP")
        if pack.get("kind") != "supip-doc-files":
            E("Неизвестный формат пакета файлов", "BAD_BACKUP")
        restored, errors = [], []
        for f in pack.get("files") or []:
            try:
                d = g["get_req"](db, cur, "doc", f["docId"])
                C.guard(db, cur, u, "docs", "edit", d)
                version_of(d, f["v"])
                body = base64.b64decode(f["base64"], validate=True)
                if f.get("sha256") and hashlib.sha256(body).hexdigest() != f["sha256"]:
                    E("Контрольная сумма файла не совпадает", "FILE_CORRUPT", 409)
                info = store(db, cur, u, d, f["v"], f["name"], body)
                restored.append({"docId": d["id"], "v": info["v"], "sha256": info["sha256"]})
            except g["RpcError"] as ex:
                errors.append({"docId": f.get("docId"), "v": f.get("v"), "message": str(ex)})
        C.audit(db, cur, u, "docs", "Файлы документов восстановлены из копии", "Документ", "",
                {"restored": len(restored), "errors": len(errors)}, cat="INTEGRATION")
        return {"restored": restored, "errors": errors}, \
            C.msg("Восстановление выполнено", "Файлов: %d · ошибок: %d" % (len(restored), len(errors)),
                  "ok" if not errors else "warn")


@C.collections
def files_collections(db, cur, u):
    if "view" not in C.perms(db, cur, u).get("docs", []):
        return {"docKits": []}
    return {"docKits": C.list_visible(db, cur, u, "docKit")}
