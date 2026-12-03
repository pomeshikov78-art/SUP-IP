# -*- coding: utf-8 -*-
"""Углубление M09 «Документы» и M10 «Инженерные расчёты» (ТТ-2 §2.22, §26, §2.23, §29).

M09: классификатор документов, полный состав карточки, маршруты согласования (последовательные
     и параллельные шаги, роли и персональные назначения, сроки, замечания, повторный круг),
     матрица прав и приёмка документа с контролем версии.
M10: каталог расчётных моделей (базовые ядра + пользовательские модели на их основе),
     верификация по эталонному примеру, управление исходными данными (наборы, импорт,
     контроль диапазонов и единиц), интеграция с Excel (шаблон ввода и приём результатов),
     приёмка расчёта.

Произвольные формулы пользователей не выполняются: расчёт идёт через проверенное ядро,
а пользовательская модель задаёт состав параметров, диапазоны и эталон.
"""
import datetime
import hashlib
import json
import math

import deepcore as C
from deepcore import E, clone, now, today, parseD, dISO, diffD

C.register("calcModel", "calc_models", "calcs", "МД", "model", "global", "Расчётная модель")
C.register("calcDataset", "calc_datasets", "calcs", "НД", "ds", "project", "Набор исходных данных")

DOC_STAGES = ["Разработка", "Проверка", "Согласование", "Утверждение", "Действует", "Аннулирован"]
DOC_GRIFS = ["Открытый", "Для служебного пользования", "Коммерческая тайна"]
ROUTE_STATUS = ["Ожидает", "На согласовании", "Согласовано", "Замечания", "Утверждено", "Отклонено"]
MODEL_STATUS = ["Черновик", "Верифицирована", "Ошибка эталона", "Архивная"]
READS = ["doc.classifier", "doc.card", "doc.rights", "doc.route.state", "model.catalog", "model.get",
         "ds.list", "ds.get", "calc.card"]


def route_of(doc):
    return dict(doc.get("route") or {})


def route_state(doc):
    r = route_of(doc)
    steps = r.get("steps") or []
    current = next((s for s in steps if s["status"] == "На согласовании"), None)
    approved = [s for s in steps if s["status"] in ("Согласовано", "Утверждено")]
    remarks = [s for s in steps if s["status"] == "Замечания"]
    return {"steps": steps, "mode": r.get("mode", "sequential"), "current": current,
            "approved": len(approved), "total": len(steps), "remarks": len(remarks),
            "sent": bool(r.get("sentAt")), "approvedAll": bool(steps) and len(approved) == len(steps),
            "final": r.get("approvedAt"), "round": r.get("round", 1)}


def classifier_catalog(db, cur):
    dicts = (db.settings(cur) or {}).get("dicts", {})
    return {"types": dicts.get("docTypes", []), "stages": DOC_STAGES, "grifs": DOC_GRIFS,
            "categories": ["Проектная", "Конструкторская", "Технологическая", "Эксплуатационная",
                           "Отчётная", "Организационно-распорядительная", "Испытательная"],
            "required": ["cipher", "category", "stage"],
            "note": "Классификатор настраивается администратором в M14 (справочники)"}


def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]

    # ---------------------------------------------------------------- M09
    @reg("doc.classifier")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "docs", "view")
        return classifier_catalog(db, cur), None

    @reg("doc.card")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "view", d)
        tasks = [t for t in db.all_ent(cur, "task") if d["id"] in json.dumps(t.get("attachments") or [])]
        return {"doc": d, "classifier": d.get("classifier") or {}, "attrs": d.get("attrs") or {},
                "route": route_state(d), "versions": d.get("versions") or [],
                "actual": d["status"] in ("Утверждён", "Действует"),
                "usedInTasks": [{"id": t["id"], "code": t["code"], "title": t["title"]} for t in tasks],
                "controls": [c for c in C.list_visible(db, cur, u, "controlPoint") if d["id"] in (c.get("documents") or [])]}, None

    @reg("doc.attrs")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "edit", d)
        allowed = ("cipher", "category", "stage", "grif", "sheets", "author", "checker", "approver",
                   "department", "keywords", "reviewDate", "storage", "externalRef", "language", "note")
        cls = dict(d.get("classifier") or {})
        attrs = dict(d.get("attrs") or {})
        data = p.get("data") or {}
        if not isinstance(data, dict):
            E("Поля карточки документа должны быть объектом")
        cat = classifier_catalog(db, cur)
        for k, v in data.items():
            if k not in allowed:
                E("Неизвестное поле карточки документа: %s" % k, "BAD_FIELD")
            if k == "stage" and v not in DOC_STAGES:
                E("Стадия документа: %s" % ", ".join(DOC_STAGES))
            if k == "grif" and v not in DOC_GRIFS:
                E("Гриф: %s" % ", ".join(DOC_GRIFS))
            if k == "category" and v not in cat["categories"]:
                E("Категория документа: %s" % ", ".join(cat["categories"]))
            if k == "reviewDate" and v:
                C.date(v, "Дата пересмотра")
            if k in ("cipher", "category", "stage", "grif"):
                cls[k] = str(v)[:200]
            attrs[k] = [str(x)[:80] for x in v][:50] if isinstance(v, list) else str(v)[:2000]
        d["classifier"] = cls
        d["attrs"] = attrs
        db.save_ent(cur, "doc", d)
        C.audit(db, cur, u, "docs", "Карточка документа изменена", "Документ", d["id"],
                {"code": d["code"], "fields": sorted(data)}, cat="AUDIT")
        return d, C.msg("Карточка документа сохранена", d["code"])

    @reg("doc.route.set")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "edit", d)
        r = route_of(d)
        if r.get("sentAt") and not p.get("reset"):
            E("Маршрут направленного документа изменяется через новый круг (reset=true)", "ROUTE_LOCKED", 409)
        mode = p.get("mode", "sequential")
        if mode not in ("sequential", "parallel"):
            E("Вид маршрута: sequential/parallel")
        steps = []
        for idx, st in enumerate(C.lst(p, "steps", maxlen=20, label="Шаги маршрута")):
            if not isinstance(st, dict):
                E("Шаг маршрута должен быть объектом")
            user = st.get("user") or None
            if user:
                C.user_row(db, cur, user)
            role = str(st.get("role") or "Согласующий")[:100]
            if not user and role not in ("Проверяющий", "Согласующий", "Нормоконтроль", "Утверждающий",
                                         "Руководитель проекта", "Руководитель подразделения"):
                E("Неизвестная роль маршрута: %s" % role)
            steps.append({"n": idx + 1, "role": role, "user": user, "status": "Ожидает",
                          "deadline": C.date(st["deadline"], "Срок шага") if st.get("deadline") else "",
                          "comment": "", "ts": None})
        if not steps:
            E("Маршрут должен содержать хотя бы один шаг")
        d["route"] = {"mode": mode, "steps": steps, "round": int(r.get("round", 1)), "sentAt": None,
                      "approvedAt": None, "history": r.get("history") or []}
        db.save_ent(cur, "doc", d)
        C.audit(db, cur, u, "docs", "Маршрут согласования настроен", "Документ", d["id"],
                {"code": d["code"], "mode": mode, "steps": len(steps)})
        return d, C.msg("Маршрут сохранён", "Шагов: %d · %s" % (len(steps), mode))

    @reg("doc.route.send")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "edit", d)
        r = route_of(d)
        steps = r.get("steps") or []
        if not steps:
            E("Не настроен маршрут согласования", "NO_ROUTE")
        if not (d.get("versions") or []):
            E("На согласование направляется документ с загруженной версией файла", "NO_VERSION")
        if r.get("sentAt") and not p.get("newRound"):
            E("Документ уже направлен на согласование", "ALREADY_SENT", 409)
        for st in steps:
            st["status"] = "Ожидает"
            st["comment"] = ""
            st["ts"] = None
        if r.get("mode", "sequential") == "parallel":
            for st in steps:
                st["status"] = "На согласовании"
        else:
            steps[0]["status"] = "На согласовании"
        r["steps"] = steps
        r["sentAt"] = now()
        r["sentBy"] = u["id"]
        r["round"] = int(r.get("round", 1)) + (1 if p.get("newRound") else 0)
        r["version"] = len(d.get("versions") or [])
        d["route"] = r
        d["status"] = "На согласовании"
        db.save_ent(cur, "doc", d)
        targets = [st["user"] for st in steps if st["status"] == "На согласовании" and st["user"]]
        C.notify_many(db, cur, targets, "doc.route", "Документ на согласование",
                      "%s · %s" % (d["code"], d["title"]), "Документ", d["id"],
                      dedupe_suffix="%s:%s" % (d["id"], r["round"]))
        C.audit(db, cur, u, "docs", "Документ направлен на согласование", "Документ", d["id"],
                {"code": d["code"], "round": r["round"], "version": r["version"], "steps": len(steps)})
        return d, C.msg("Документ направлен", "Круг %d · версия %d" % (r["round"], r["version"]))

    @reg("doc.route.decide")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "approve", d)
        r = route_of(d)
        steps = r.get("steps") or []
        step = next((s for s in steps if s["status"] == "На согласовании" and (not s["user"] or s["user"] == u["id"])), None)
        if not step:
            E("Нет шага маршрута, ожидающего вашего решения", "NO_STEP", 409)
        decision = p.get("decision")
        if decision not in ("approve", "remarks", "reject"):
            E("Решение: approve/remarks/reject")
        comment = C.s(p, "comment", maxlen=2000)
        if decision in ("remarks", "reject") and not comment.strip():
            E("Замечания и отказ требуют комментария", "NEED_COMMENT")
        step.update(status={"approve": "Согласовано", "remarks": "Замечания", "reject": "Отклонено"}[decision],
                    comment=comment, ts=now(), user=u["id"])
        if decision == "approve":
            nxt = next((s for s in steps if s["status"] == "Ожидает"), None)
            if nxt and r.get("mode", "sequential") == "sequential":
                nxt["status"] = "На согласовании"
                if nxt["user"]:
                    C.notify(db, cur, nxt["user"], "doc.route", "Документ на согласование",
                             "%s · шаг %d (%s)" % (d["code"], nxt["n"], nxt["role"]), "Документ", d["id"],
                             dedupe="doc.step:%s:%d:%s" % (d["id"], nxt["n"], r.get("round", 1)))
            elif not nxt:
                d["status"] = "Согласован"
        else:
            d["status"] = "Возвращён"
            for s in steps:
                if s["status"] == "На согласовании":
                    s["status"] = "Ожидает"
        r["steps"] = steps
        r["history"] = (r.get("history") or []) + [{"ts": now(), "by": u["id"], "n": step["n"],
                                                    "decision": decision, "comment": comment}]
        d["route"] = r
        db.save_ent(cur, "doc", d)
        if d.get("author"):
            C.notify(db, cur, d["author"], "doc.route.result", "Документ: " + step["status"].lower(),
                     "%s · %s" % (d["code"], comment[:200]), "Документ", d["id"],
                     dedupe="doc.decide:%s:%s:%s" % (d["id"], step["n"], now()))
        C.audit(db, cur, u, "docs", "Решение по маршруту документа", "Документ", d["id"],
                {"code": d["code"], "step": step["n"], "decision": decision})
        return d, C.msg("Шаг %d: %s" % (step["n"], step["status"]))

    @reg("doc.route.approve")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "approve", d)
        st = route_state(d)
        if not st["approvedAll"]:
            E("Утверждение возможно после согласования всех шагов маршрута (%d из %d)"
              % (st["approved"], st["total"]), "ROUTE_INCOMPLETE")
        r = route_of(d)
        r["approvedAt"] = now()
        r["approvedBy"] = u["id"]
        r["approveComment"] = C.s(p, "comment", maxlen=2000)
        d["route"] = r
        d["status"] = "Утверждён"
        db.save_ent(cur, "doc", d)
        C.audit(db, cur, u, "docs", "Документ утверждён", "Документ", d["id"],
                {"code": d["code"], "round": r.get("round"), "version": r.get("version")})
        return d, C.msg("Документ утверждён", d["code"])

    @reg("doc.route.state")
    def h(db, cur, u, p):
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "view", d)
        return route_state(d), None

    @reg("doc.rights")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "docs", "view")
        roles = db.settings(cur)["perms"]
        return {"roles": {role: {"ops": pm.get("docs", [])} for role, pm in roles.items()},
                "my": C.perms(db, cur, u).get("docs", []),
                "note": "Утверждение и согласование требуют права approve; проверка выполняется ядром"}, None

    @reg("doc.accept")
    def h(db, cur, u, p):
        """Приёмка документа: классификатор заполнен, версия загружена, маршрут пройден."""
        d = g["get_req"](db, cur, "doc", C.s(p, "id", required=True, label="Документ"))
        C.guard(db, cur, u, "docs", "approve", d)
        cls = d.get("classifier") or {}
        missing = [k for k in ("cipher", "category", "stage") if not cls.get(k)]
        versions = d.get("versions") or []
        st = route_state(d)
        checks = [{"key": "classifier", "name": "Классификатор заполнен", "ok": not missing, "details": missing},
                  {"key": "version", "name": "Загружена версия файла", "ok": bool(versions), "details": []},
                  {"key": "route", "name": "Маршрут согласования пройден", "ok": st["approvedAll"] or not st["total"],
                   "details": [s["role"] for s in st["steps"] if s["status"] not in ("Согласовано", "Утверждено")]}]
        failed = [c["name"] for c in checks if not c["ok"]]
        if failed:
            E("Документ не может быть принят: %s" % "; ".join(failed), "ACCEPTANCE_BLOCKED", 400, "Приёмка документа")
        attrs = dict(d.get("attrs") or {})
        attrs["acceptance"] = {"acceptedBy": u["id"], "acceptedAt": now(), "version": len(versions),
                               "comment": C.s(p, "comment", maxlen=2000), "checks": checks}
        d["attrs"] = attrs
        d["status"] = "Действует"
        db.save_ent(cur, "doc", d)
        C.audit(db, cur, u, "docs", "Документ принят", "Документ", d["id"],
                {"code": d["code"], "version": len(versions)})
        return d, C.msg("Документ принят", "Статус «Действует» · версия %d" % len(versions))

    # ---------------------------------------------------------------- M10: каталог моделей
    def builtin_models():
        out = []
        for key, m in g["CALC_MODELS"].items():
            out.append({"id": "builtin:" + key, "code": "МД-В-" + key, "name": m["name"], "kernel": key,
                        "version": m["ver"], "status": "Верифицирована", "builtin": True, "owner": None,
                        "projectId": None, "revision": 1,
                        "inputs": [{"key": k, "name": n, "min": lo, "max": hi} for k, n, lo, hi in m["inputs"]],
                        "purpose": "Базовое расчётное ядро СУП-ИП", "reference": None})
        return out

    def model_by_id(db, cur, u, id_):
        if str(id_).startswith("builtin:"):
            m = next((x for x in builtin_models() if x["id"] == id_), None)
            if not m:
                E("Базовая модель не найдена", "NOT_FOUND", 404)
            return m
        return C.readable(db, cur, u, "calcModel", id_)

    def model_inputs(model, inputs):
        """Проверка диапазонов модели (базовое ядро + пользовательские ограничения)."""
        kernel = g["CALC_MODELS"].get(model["kernel"])
        if not kernel:
            E("Расчётное ядро модели недоступно", "NO_KERNEL")
        vals = {}
        overrides = {x["key"]: x for x in model.get("inputs") or []}
        for k, name, lo, hi in kernel["inputs"]:
            ov = overrides.get(k) or {}
            lo = max(lo, float(ov.get("min", lo)))
            hi = min(hi, float(ov.get("max", hi)))
            if lo > hi:
                E("Параметр «%s»: пользовательский диапазон вне допустимого" % name)
            vals[k] = C.n(inputs, k, lo=lo, hi=hi, label=ov.get("name") or name)
        return kernel, vals

    @reg("model.catalog")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calcs", "view")
        return {"builtin": builtin_models(), "custom": C.list_visible(db, cur, u, "calcModel"),
                "statuses": MODEL_STATUS,
                "note": "Пользовательская модель использует проверенное ядро; произвольные формулы не выполняются"}, None

    @reg("model.get")
    def h(db, cur, u, p):
        return model_by_id(db, cur, u, C.s(p, "id", required=True, label="Модель")), None

    @reg("model.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calcs", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "calcModel", p)
            m = C.writable(db, cur, u, "calcModel", C.get(db, cur, "calcModel", p["id"]))
        else:
            m = C.new_obj(db, cur, u, "calcModel", p)
        m["name"] = C.s(p, "name", default=m.get("name"), maxlen=200, required=True, label="Наименование модели")
        kernel = C.s(p, "kernel", default=m.get("kernel"), required=True, label="Расчётное ядро")
        if kernel not in g["CALC_MODELS"]:
            E("Ядро: %s" % ", ".join(g["CALC_MODELS"]))
        m["kernel"] = kernel
        m["version"] = C.s(p, "version", default=m.get("version", "1.0"), maxlen=20)
        m["purpose"] = C.s(p, "purpose", default=m.get("purpose", ""), maxlen=2000)
        m["source"] = C.s(p, "source", default=m.get("source", ""), maxlen=500)
        m["status"] = "Черновик"
        base = {k: (n, lo, hi) for k, n, lo, hi in g["CALC_MODELS"][kernel]["inputs"]}
        inputs = []
        for item in C.lst(p, "inputs", default=m.get("inputs", []), maxlen=50, label="Параметры модели"):
            key = item.get("key")
            if key not in base:
                E("Неизвестный параметр ядра: %s" % key)
            n, lo, hi = base[key]
            if not isinstance(item, dict):
                E("Параметр модели должен быть объектом")
            item_lo = C.n(item, "min", default=lo, label="Минимум параметра")
            item_hi = C.n(item, "max", default=hi, label="Максимум параметра")
            if item_lo < lo or item_hi > hi or item_lo > item_hi:
                E("Параметр «%s»: диапазон должен быть внутри [%s, %s]" % (n, lo, hi))
            inputs.append({"key": key, "name": str(item.get("name") or n)[:200], "min": item_lo, "max": item_hi,
                           "unit": str(item.get("unit") or "")[:20], "required": bool(item.get("required", True))})
        m["inputs"] = inputs or [{"key": k, "name": n, "min": lo, "max": hi} for k, (n, lo, hi) in base.items()]
        if "reference" in p:
            ref = p["reference"]
            if not isinstance(ref, dict) or not isinstance(ref.get("inputs"), dict):
                E("Эталонный пример: объект с inputs и expected")
            m["reference"] = {"inputs": ref["inputs"], "expected": ref.get("expected") or {},
                              "tolerance": float(ref.get("tolerance") or 0.01)}
        C.history(m, u, "Модель сохранена", {"kernel": kernel, "version": m["version"]})
        C.save(db, cur, "calcModel", m)
        C.audit(db, cur, u, "calcs", "Расчётная модель сохранена", "Модель", m["id"],
                {"code": m["code"], "kernel": kernel, "version": m["version"]})
        return m, C.msg("Модель сохранена", "%s · требуется верификация по эталону" % m["code"])

    @reg("model.verify")
    def h(db, cur, u, p):
        """Верификация модели по эталонному примеру (расчётный эталон, ТТ-2 §29)."""
        m = C.writable(db, cur, u, "calcModel", C.get(db, cur, "calcModel", C.s(p, "id", required=True, label="Модель")))
        ref = m.get("reference")
        if not ref:
            E("Не задан эталонный пример модели", "NO_REFERENCE")
        kernel, vals = model_inputs(m, ref["inputs"])
        out = kernel["run"](vals)
        got = {o["k"]: o["v"] for o in out["outs"]}
        tol = float(ref.get("tolerance") or 0.01)
        diffs = []
        for k, expect in (ref.get("expected") or {}).items():
            if k not in got:
                E("Эталон ссылается на неизвестный результат: %s" % k)
            delta = abs(float(got[k]) - float(expect))
            allowed = max(tol, abs(float(expect)) * tol)
            diffs.append({"key": k, "expected": expect, "got": got[k], "delta": round(delta, 6),
                          "ok": delta <= allowed})
        ok = bool(diffs) and all(x["ok"] for x in diffs)
        m["status"] = "Верифицирована" if ok else "Ошибка эталона"
        m["verification"] = {"ts": now(), "by": u["id"], "ok": ok, "diffs": diffs, "tolerance": tol}
        C.history(m, u, "Верификация модели", {"ok": ok})
        C.save(db, cur, "calcModel", m)
        C.audit(db, cur, u, "calcs", "Верификация расчётной модели", "Модель", m["id"],
                {"code": m["code"], "ok": ok, "diffs": diffs}, cat="INTEGRATION")
        return m, C.msg("Модель верифицирована" if ok else "Эталон не сошёлся",
                        "Проверено результатов: %d" % len(diffs), "ok" if ok else "warn")

    @reg("model.run")
    def h(db, cur, u, p):
        m = model_by_id(db, cur, u, C.s(p, "modelId", required=True, label="Модель"))
        if not m.get("builtin") and m.get("status") != "Верифицирована" and not p.get("force"):
            E("Модель не верифицирована по эталону", "MODEL_NOT_VERIFIED")
        kernel, vals = model_inputs(m, p.get("inputs") or {})
        payload = dict(p)
        payload.update(model=m["kernel"], inputs=vals, title=C.s(p, "title", default=m["name"], maxlen=300, required=True))
        payload.pop("modelId", None)
        c, message = core["calc.run"](db, cur, u, payload)
        c = db.get_ent(cur, "calc", c["id"])
        c["ver"] = m["version"]
        outs = dict(c.get("outputs") or {})
        outs["modelId"] = m["id"]
        outs["modelName"] = m["name"]
        outs["datasetId"] = p.get("datasetId")
        c["outputs"] = outs
        db.save_ent(cur, "calc", c)
        C.audit(db, cur, u, "calcs", "Расчёт по модели каталога", "Расчёт", c["id"],
                {"model": m["id"], "version": m["version"], "dataset": p.get("datasetId")}, cat="INTEGRATION")
        return c, message

    @reg("model.delete")
    def h(db, cur, u, p):
        m = C.writable(db, cur, u, "calcModel", C.get(db, cur, "calcModel", p["id"]))
        m["status"] = "Архивная"
        C.history(m, u, "Модель переведена в архив")
        C.save(db, cur, "calcModel", m)
        C.audit(db, cur, u, "calcs", "Расчётная модель архивирована", "Модель", m["id"], {"code": m["code"]})
        return m, C.msg("Модель архивирована", "Выполненные расчёты сохраняют ссылку на версию")

    # ---------------------------------------------------------------- M10: исходные данные
    @reg("ds.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calcs", "view")
        rows = C.list_visible(db, cur, u, "calcDataset")
        if p.get("projectId"):
            rows = [x for x in rows if x.get("projectId") == p["projectId"]]
        return rows, None

    @reg("ds.get")
    def h(db, cur, u, p):
        return C.readable(db, cur, u, "calcDataset", C.s(p, "id", required=True, label="Набор")), None

    @reg("ds.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calcs", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "calcDataset", p)
            d = C.writable(db, cur, u, "calcDataset", C.get(db, cur, "calcDataset", p["id"]))
        else:
            d = C.new_obj(db, cur, u, "calcDataset", p)
        d["name"] = C.s(p, "name", default=d.get("name"), maxlen=200, required=True, label="Наименование набора")
        d["status"] = p.get("status") if p.get("status") in ("Черновик", "Проверен", "Утверждён") else (d.get("status") or "Черновик")
        d["modelId"] = p.get("modelId") or d.get("modelId")
        d["source"] = C.s(p, "source", default=d.get("source", ""), maxlen=500)
        d["units"] = C.s(p, "units", default=d.get("units", ""), maxlen=100)
        columns = C.lst(p, "columns", default=d.get("columns", []), maxlen=50, label="Колонки набора")
        if columns and any(not isinstance(x, str) for x in columns):
            E("Колонки: список наименований")
        d["columns"] = columns
        rows = C.lst(p, "rows", default=d.get("rows", []), maxlen=5000, label="Строки набора")
        norm = []
        for r in rows:
            if isinstance(r, dict):
                norm.append({str(k)[:80]: v for k, v in r.items()})
            elif isinstance(r, list):
                norm.append({(columns[i] if i < len(columns) else "c%d" % i): v for i, v in enumerate(r)})
            else:
                E("Строка набора: объект или список значений")
        d["rows"] = norm
        d["checksum"] = hashlib.sha256(json.dumps(norm, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]
        C.json_size(d, 400_000, "Набор исходных данных")
        C.history(d, u, "Набор сохранён", {"rows": len(norm)})
        C.save(db, cur, "calcDataset", d)
        C.audit(db, cur, u, "calcs", "Набор исходных данных сохранён", "Набор", d["id"],
                {"code": d["code"], "rows": len(norm), "checksum": d["checksum"]})
        return d, C.msg("Набор сохранён", "%s · строк: %d" % (d["code"], len(norm)))

    @reg("ds.import")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calcs", "create")
        table = C.parse_table(C.s(p, "data", required=True, maxlen=1_000_000, label="Данные импорта"))
        columns = table[0]
        rows, errors = [], []
        for ln, row in enumerate(table[1:], start=2):
            if len(row) != len(columns):
                errors.append({"line": ln, "message": "Число значений не совпадает с заголовком"})
                continue
            item = {}
            for k, v in zip(columns, row):
                try:
                    item[k] = float(str(v).replace(",", ".")) if str(v).strip() else None
                except ValueError:
                    item[k] = v
            rows.append(item)
        d = C.new_obj(db, cur, u, "calcDataset", p)
        d.update(name=C.s(p, "name", default="Импорт исходных данных", maxlen=200, required=True),
                 status="Черновик", columns=columns, rows=rows, source=C.s(p, "source", default="Импорт Excel/CSV", maxlen=500),
                 checksum=hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32])
        C.save(db, cur, "calcDataset", d)
        C.audit(db, cur, u, "calcs", "Импорт исходных данных", "Набор", d["id"],
                {"rows": len(rows), "errors": len(errors)}, cat="INTEGRATION")
        return {"dataset": d, "errors": errors}, C.msg("Импортировано строк: %d" % len(rows),
                                                      "Ошибочных строк: %d" % len(errors))

    @reg("ds.validate")
    def h(db, cur, u, p):
        d = C.readable(db, cur, u, "calcDataset", C.s(p, "id", required=True, label="Набор"))
        m = model_by_id(db, cur, u, d["modelId"]) if d.get("modelId") else None
        problems = []
        if m:
            keys = [x["key"] for x in m["inputs"]]
            for k in keys:
                if k not in (d.get("columns") or []):
                    problems.append({"code": "MISSING_COLUMN", "message": "Нет колонки параметра «%s»" % k})
            for idx, row in enumerate(d.get("rows") or []):
                for spec in m["inputs"]:
                    v = row.get(spec["key"])
                    if v is None:
                        problems.append({"code": "EMPTY", "line": idx + 1, "message": "Пустое значение «%s»" % spec["key"]})
                    elif not isinstance(v, (int, float)):
                        problems.append({"code": "TYPE", "line": idx + 1, "message": "«%s»: ожидается число" % spec["key"]})
                    elif not spec["min"] <= v <= spec["max"]:
                        problems.append({"code": "RANGE", "line": idx + 1,
                                         "message": "«%s» = %s вне [%s, %s]" % (spec["key"], v, spec["min"], spec["max"])})
        else:
            for idx, row in enumerate(d.get("rows") or []):
                if any(v is None for v in row.values()):
                    problems.append({"code": "EMPTY", "line": idx + 1, "message": "Пустые значения в строке"})
        if not problems:
            d["status"] = "Проверен"
            C.save(db, cur, "calcDataset", d)
        return {"ok": not problems, "problems": problems, "rows": len(d.get("rows") or [])}, \
            C.msg("Набор проверен" if not problems else "Набор содержит ошибки", "Замечаний: %d" % len(problems))

    @reg("ds.export")
    def h(db, cur, u, p):
        d = C.readable(db, cur, u, "calcDataset", C.s(p, "id", required=True, label="Набор"))
        cols = d.get("columns") or []
        rows = [[r.get(c) for c in cols] for r in d.get("rows") or []]
        return C.export(db, cur, u, "calcs", d["name"], cols, rows, p.get("format", "xlsx"),
                        subtitle="Источник: %s · контрольная сумма %s" % (d.get("source", "—"), d.get("checksum", ""))), None

    # ---------------------------------------------------------------- M10: Excel и приёмка
    @reg("calc.excel")
    def h(db, cur, u, p):
        """Шаблон ввода для Excel: параметры модели, диапазоны, единицы и эталон."""
        m = model_by_id(db, cur, u, C.s(p, "modelId", required=True, label="Модель"))
        head = ["Параметр", "Ключ", "Минимум", "Максимум", "Единица", "Значение"]
        ref = (m.get("reference") or {}).get("inputs") or {}
        rows = [[x.get("name", x["key"]), x["key"], x["min"], x["max"], x.get("unit", ""), ref.get(x["key"], "")]
                for x in m["inputs"]]
        return C.export(db, cur, u, "calcs", "Шаблон ввода %s" % m["code"], head, rows, p.get("format", "xlsx"),
                        subtitle="Модель «%s» v%s · ядро %s" % (m["name"], m["version"], m["kernel"])), None

    @reg("calc.card")
    def h(db, cur, u, p):
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "view", c)
        outs = c.get("outputs") or {}
        model = None
        if outs.get("modelId"):
            model = C.find(db, cur, "calcModel", outs["modelId"])
        dataset = C.find(db, cur, "calcDataset", outs.get("datasetId")) if outs.get("datasetId") else None
        return {"calc": c, "model": model, "dataset": dataset,
                "verified": bool(c.get("verifiedBy")),
                "acceptance": outs.get("acceptance"),
                "runs": c.get("runs") or []}, None

    @reg("calc.accept")
    def h(db, cur, u, p):
        """Приёмка расчёта: проверка выполнена, исходные данные прослеживаемы."""
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "approve", c)
        if not c.get("verifiedBy"):
            E("Расчёт не проверен вторым специалистом (calc.verify)", "NOT_VERIFIED")
        outs = dict(c.get("outputs") or {})
        if outs.get("datasetId"):
            d = C.find(db, cur, "calcDataset", outs["datasetId"])
            if not d:
                E("Набор исходных данных недоступен", "NO_DATASET")
            if d["status"] == "Черновик":
                E("Исходные данные не проверены (ds.validate)", "DATASET_NOT_CHECKED")
        outs["acceptance"] = {"acceptedBy": u["id"], "acceptedAt": now(),
                              "comment": C.s(p, "comment", maxlen=2000),
                              "datasetId": outs.get("datasetId"), "modelId": outs.get("modelId")}
        c["outputs"] = outs
        c["status"] = "Принят"
        db.save_ent(cur, "calc", c)
        C.audit(db, cur, u, "calcs", "Расчёт принят", "Расчёт", c["id"], {"code": c["code"]})
        return c, C.msg("Расчёт принят", c["code"])

    # Общие помощники для смежных модулей углубления (deep_files, deep_calc)
    globals()["HELPERS"] = {"model_by_id": model_by_id, "model_inputs": model_inputs,
                            "builtin_models": builtin_models, "route_state": route_state,
                            "classifier": classifier_catalog}


@C.collections
def docs_collections(db, cur, u):
    if "view" not in C.perms(db, cur, u).get("calcs", []):
        return {"calcModels": [], "calcDatasets": []}
    return {"calcModels": C.list_visible(db, cur, u, "calcModel"),
            "calcDatasets": C.list_visible(db, cur, u, "calcDataset")}
