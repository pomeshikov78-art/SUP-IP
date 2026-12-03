# -*- coding: utf-8 -*-
"""Углубление M10 «Инженерные расчёты»: задания, очередь, протоколы (ТТ-2 §2.23, §29).

Дополняет deep_docs (каталог моделей, верификация, исходные данные, Excel) операциями
жизненного цикла расчётного задания: постановка в очередь с лимитом параллельных заданий,
исполнение с фиксацией этапа и бюджета времени, отмена, пакетный запуск, контрольные суммы
входных и выходных пакетов, проверка воспроизводимости, протокол расчёта и его передача
в M09, связи с рисками и документами, архивирование.

Произвольные исполняемые компоненты не запускаются: исполнение идёт через проверенное
ядро из закрытого перечня CALC_MODELS.
"""
import base64
import hashlib
import json
import time

import deepcore as C
import deep_docs
from deepcore import E, now, today

CALC_STATUS = ["В очереди", "Выполняется", "Выполнен", "Ошибка", "Тайм-аут", "Отменён",
               "Проверен", "Принят", "Архивный"]
UNIT_ALIASES = {"ч": "ч", "час": "ч", "часы": "ч", "h": "ч", "м": "м", "м2": "м2", "м²": "м2",
                "кг": "кг", "т": "т", "руб": "руб", "руб.": "руб", "%": "%", "шт": "шт"}

READS = ["calc.queue", "calc.checksum", "calc.reproduce", "calc.stages", "model.versions", "ds.preview"]


def sha_of(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:32]


def calc_cfg(db, cur):
    s = (db.settings(cur) or {}).get("calcs") or {}
    return {"maxParallel": int(s.get("maxParallel") or 2), "timeoutMs": int(s.get("timeoutMs") or 30000)}


def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]
    H = deep_docs.HELPERS
    model_by_id = H["model_by_id"]
    model_inputs = H["model_inputs"]

    def new_calc(db, cur, u, p, model, status, inputs, outputs):
        n = g["next_seq"](db, cur, "calc")
        c = dict(id=g["uid"]("c"), code="Р-%s-%03d" % (today()[:4], n),
                 title=C.s(p, "title", default=model["name"], maxlen=300, required=True, label="Наименование"),
                 model=model["kernel"], ver=model.get("version") or "1.0",
                 projectId=p.get("projectId"), taskId=p.get("taskId") or None, by=u["id"],
                 ts=g["now_ms"](), status=status, verifiedBy=None, verifiedAt=None,
                 inputs=inputs, outputs=outputs, runs=[])
        db.save_ent(cur, "calc", c)
        return c

    def outs_meta(model, p, extra=None):
        meta = {"modelId": model["id"], "modelName": model["name"], "modelVersion": model.get("version"),
                "kernel": model["kernel"], "engineVersion": (g["CALC_MODELS"].get(model["kernel"]) or {}).get("ver"),
                "datasetId": p.get("datasetId"), "sources": p.get("sources") or {},
                "units": p.get("units") or {}, "budgetMs": p.get("timeoutMs"),
                "stages": [{"stage": "Постановка", "ts": now(), "by": None}]}
        meta.update(extra or {})
        return meta

    def check_units(model, units):
        """Проверка размерностей: единицы параметров должны совпадать с паспортом модели."""
        if not units:
            return
        spec = {x["key"]: (x.get("unit") or "") for x in model.get("inputs") or []}
        for k, v in units.items():
            if k not in spec:
                E("Неизвестный параметр в единицах измерения: %s" % k, "BAD_PARAM")
            want = UNIT_ALIASES.get(str(spec[k]).lower(), str(spec[k]).lower())
            got = UNIT_ALIASES.get(str(v).lower(), str(v).lower())
            if want and got and want != got:
                E("Параметр «%s»: ожидается размерность «%s», передано «%s»" % (k, spec[k], v),
                  "UNIT_MISMATCH", 400, "Проверка размерностей")

    def dataset_gate(db, cur, u, p):
        if not p.get("datasetId"):
            return None
        d = C.readable(db, cur, u, "calcDataset", p["datasetId"])
        if d.get("status") == "Черновик":
            E("Исходные данные не проверены: выполните ds.validate", "DATASET_NOT_CHECKED", 409,
              "Запрет запуска при критических ошибках")
        return d

    # ---------------------------------------------------------- расширение model.run
    _run = core["model.run"]

    def run_checked(db, cur, u, p):
        m = model_by_id(db, cur, u, C.s(p, "modelId", required=True, label="Модель"))
        check_units(m, p.get("units") or {})
        ds = dataset_gate(db, cur, u, p)
        if ds is not None and not p.get("sources"):
            p = dict(p, sources={"dataset": ds["code"], "source": ds.get("source", ""),
                                 "checksum": ds.get("checksum")})
        t0 = time.perf_counter()
        c, message = _run(db, cur, u, p)
        elapsed = (time.perf_counter() - t0) * 1000.0
        c = db.get_ent(cur, "calc", c["id"])
        outs = dict(c.get("outputs") or {})
        outs.update(outs_meta(m, p, {"durationMs": round(elapsed, 3),
                                     "inputSha": sha_of(c.get("inputs") or {}),
                                     "outputSha": sha_of(outs.get("outs") or {})}))
        outs["stages"] = (outs.get("stages") or []) + [
            {"stage": "Исполнение ядра", "ts": now(), "ms": round(elapsed, 3)},
            {"stage": "Сохранение результата", "ts": now()}]
        budget = p.get("timeoutMs")
        if budget is not None and float(budget) < elapsed:
            c["status"] = "Тайм-аут"
            outs["error"] = "Превышен бюджет времени задания: %.3f мс при %s мс" % (elapsed, budget)
        c["outputs"] = outs
        db.save_ent(cur, "calc", c)
        return c, message

    core["model.run"] = run_checked

    # ---------------------------------------------------------- очередь заданий
    @reg("calc.queue")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "calcs", "view")
        cfg = calc_cfg(db, cur)
        policy = g["access_policy"](db, cur, u)
        jobs = []
        for c in db.all_ent(cur, "calc"):
            if c["status"] not in ("В очереди", "Выполняется"):
                continue
            if not g["object_visible"](db, cur, u, "calc", c, policy):
                continue
            jobs.append({"id": c["id"], "code": c["code"], "title": c["title"], "status": c["status"],
                         "by": c["by"], "ts": c["ts"], "model": c["model"],
                         "modelId": (c.get("outputs") or {}).get("modelId"),
                         "position": len(jobs) + 1})
        jobs.sort(key=lambda x: x["ts"])
        for n, j in enumerate(jobs, start=1):
            j["position"] = n
        return {"jobs": jobs, "queued": sum(1 for j in jobs if j["status"] == "В очереди"),
                "running": sum(1 for j in jobs if j["status"] == "Выполняется"),
                "limit": cfg["maxParallel"], "timeoutMs": cfg["timeoutMs"], "statuses": CALC_STATUS}, None

    @reg("calc.queue.set")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "edit")
        s = db.settings(cur) or {}
        cfg = calc_cfg(db, cur)
        before = dict(cfg)
        if "maxParallel" in p:
            cfg["maxParallel"] = C.i(p, "maxParallel", lo=1, hi=16, label="Лимит параллельных заданий")
        if "timeoutMs" in p:
            cfg["timeoutMs"] = C.i(p, "timeoutMs", lo=0, hi=600000, label="Бюджет времени, мс")
        s["calcs"] = cfg
        db.save_settings(cur, s)
        C.audit(db, cur, u, "calcs", "Параметры очереди расчётов изменены", "Настройка", "calcs",
                {"before": before, "after": cfg}, cat="AUDIT")
        return cfg, C.msg("Параметры очереди сохранены")

    @reg("calc.submit")
    def h(db, cur, u, p):
        """Постановка расчётного задания в очередь (AC-M10-10)."""
        pid = C.s(p, "projectId", required=True, label="Проект")
        C.guard(db, cur, u, "calcs", "create", {"projectId": pid})
        m = model_by_id(db, cur, u, C.s(p, "modelId", required=True, label="Модель"))
        if not m.get("builtin") and m.get("status") != "Верифицирована":
            E("Модель не верифицирована по эталону", "MODEL_NOT_VERIFIED")
        check_units(m, p.get("units") or {})
        inputs = p.get("inputs") or {}
        if not isinstance(inputs, dict):
            E("Параметры задания: объект")
        outs = outs_meta(m, p, {"queued": True, "submittedBy": u["id"], "submittedAt": now()})
        c = new_calc(db, cur, u, p, m, "В очереди", inputs, outs)
        C.audit(db, cur, u, "calcs", "Расчётное задание поставлено в очередь", "Расчёт", c["id"],
                {"code": c["code"], "model": m["id"], "version": m.get("version")}, cat="INTEGRATION")
        return c, C.msg("Задание в очереди", "%s · исполняется операцией calc.tick" % c["code"])

    def execute(db, cur, u, c):
        """Исполнение задания ядром с фиксацией этапа, ошибки и бюджета времени."""
        outs = dict(c.get("outputs") or {})
        m = model_by_id(db, cur, u, outs.get("modelId"))
        c["status"] = "Выполняется"
        outs["stages"] = (outs.get("stages") or []) + [{"stage": "Исполнение", "ts": now()}]
        c["outputs"] = outs
        db.save_ent(cur, "calc", c)
        t0 = time.perf_counter()
        try:
            kernel, vals = model_inputs(m, c.get("inputs") or {})
            res = kernel["run"](vals)
        except g["RpcError"] as ex:
            outs = dict(c.get("outputs") or {})
            outs["error"] = str(ex)
            outs["errorCode"] = ex.code
            outs["stages"] = (outs.get("stages") or []) + [{"stage": "Ошибка", "ts": now()}]
            c["status"] = "Ошибка"
            c["outputs"] = outs
            db.save_ent(cur, "calc", c)
            C.audit(db, cur, u, "calcs", "Ошибка расчётного задания", "Расчёт", c["id"],
                    {"code": c["code"], "error": str(ex)}, cat="INTEGRATION", level="warning")
            return c
        elapsed = max(0.001, (time.perf_counter() - t0) * 1000.0)
        outs = dict(c.get("outputs") or {})
        outs.update(res)
        outs["durationMs"] = round(elapsed, 3)
        outs["inputSha"] = sha_of(vals)
        outs["outputSha"] = sha_of(res.get("outs") or {})
        outs["engineVersion"] = kernel.get("ver")
        outs["stages"] = (outs.get("stages") or []) + [{"stage": "Результат сохранён", "ts": now(),
                                                        "ms": round(elapsed, 3)}]
        outs.pop("queued", None)
        c["inputs"] = vals
        c["outputs"] = outs
        c["ver"] = m.get("version") or c["ver"]
        c["ts"] = g["now_ms"]()
        budget = outs.get("budgetMs")
        if budget is not None and float(budget) < elapsed:
            c["status"] = "Тайм-аут"
            outs["error"] = "Превышен бюджет времени задания: %.3f мс при %s мс" % (elapsed, budget)
        else:
            c["status"] = "Выполнен"
        c["runs"] = (c.get("runs") or []) + [{"ts": g["now_ms"](), "by": u["id"], "inputs": dict(vals),
                                              "ok": bool(res.get("ok")), "ms": round(elapsed, 3)}]
        db.save_ent(cur, "calc", c)
        C.audit(db, cur, u, "calcs", "Расчётное задание исполнено", "Расчёт", c["id"],
                {"code": c["code"], "status": c["status"], "ms": round(elapsed, 3)}, cat="INTEGRATION")
        return c

    @reg("calc.tick")
    def h(db, cur, u, p):
        """Исполнение очереди с соблюдением лимита параллельных заданий."""
        C.guard(db, cur, u, "calcs", "create")
        cfg = calc_cfg(db, cur)
        limit = C.i(p, "limit", default=cfg["maxParallel"], lo=1, hi=16, label="Число заданий за проход")
        policy = g["access_policy"](db, cur, u)
        queued = [c for c in db.all_ent(cur, "calc") if c["status"] == "В очереди"
                  and g["object_visible"](db, cur, u, "calc", c, policy)]
        queued.sort(key=lambda x: x["ts"])
        done = []
        for c in queued[:limit]:
            done.append(execute(db, cur, u, c))
        return {"processed": len(done), "items": done, "waiting": max(0, len(queued) - len(done)),
                "limit": limit}, C.msg("Очередь обработана", "Исполнено: %d · ожидают: %d"
                                       % (len(done), max(0, len(queued) - len(done))))

    @reg("calc.cancel")
    def h(db, cur, u, p):
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "create", c)
        if c["status"] not in ("В очереди", "Выполняется"):
            E("Отменяется задание в очереди или на исполнении", "BAD_STATE", 409)
        outs = dict(c.get("outputs") or {})
        outs["stages"] = (outs.get("stages") or []) + [{"stage": "Отмена", "ts": now(), "by": u["id"]}]
        outs["cancelReason"] = C.s(p, "reason", maxlen=500)
        c["outputs"] = outs
        c["status"] = "Отменён"
        db.save_ent(cur, "calc", c)
        C.audit(db, cur, u, "calcs", "Расчётное задание отменено", "Расчёт", c["id"], {"code": c["code"]})
        return c, C.msg("Задание отменено", c["code"])

    @reg("calc.batch")
    def h(db, cur, u, p):
        """Пакетный запуск независимых заданий (AC-M10-24)."""
        pid = C.s(p, "projectId", required=True, label="Проект")
        C.guard(db, cur, u, "calcs", "create", {"projectId": pid})
        items = C.lst(p, "items", maxlen=50, label="Пакет заданий")
        if not items:
            E("Пакет не содержит заданий")
        prepared, errors = [], []
        for n, it in enumerate(items, start=1):
            try:
                if not isinstance(it, dict):
                    E("Задание должно быть объектом")
                m = model_by_id(db, cur, u, C.s(it, "modelId", required=True, label="Модель"))
                if not m.get("builtin") and m.get("status") != "Верифицирована":
                    E("Модель не верифицирована по эталону", "MODEL_NOT_VERIFIED")
                check_units(m, it.get("units") or {})
                if not isinstance(it.get("inputs") or {}, dict):
                    E("Параметры задания: объект")
                prepared.append((n, m, it))
            except g["RpcError"] as ex:
                errors.append({"n": n, "code": ex.code, "message": str(ex)})
        created = []
        for n, m, it in prepared:
            q = dict(it)
            q["projectId"] = pid
            outs = outs_meta(m, q, {"queued": True, "batch": True})
            created.append(new_calc(db, cur, u, q, m, "В очереди", q.get("inputs") or {}, outs))
        if p.get("run"):
            created = [execute(db, cur, u, c) for c in created]
        C.audit(db, cur, u, "calcs", "Пакет расчётных заданий", "Проект", pid,
                {"created": len(created), "errors": len(errors)}, cat="INTEGRATION")
        return {"created": created, "errors": errors, "total": len(items)}, \
            C.msg("Пакет обработан", "Заданий: %d · ошибок: %d" % (len(created), len(errors)),
                  "ok" if not errors else "warn")

    @reg("calc.stages")
    def h(db, cur, u, p):
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "view", c)
        outs = c.get("outputs") or {}
        return {"id": c["id"], "status": c["status"], "stages": outs.get("stages") or [],
                "durationMs": outs.get("durationMs"), "error": outs.get("error"),
                "budgetMs": outs.get("budgetMs")}, None

    @reg("calc.checksum")
    def h(db, cur, u, p):
        """Контроль целостности входных и выходных пакетов (AC-M10-16)."""
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "view", c)
        outs = c.get("outputs") or {}
        in_sha = sha_of(c.get("inputs") or {})
        out_sha = sha_of(outs.get("outs") or {})
        ds = C.find(db, cur, "calcDataset", outs.get("datasetId")) if outs.get("datasetId") else None
        ds_sha = None
        if ds:
            ds_sha = hashlib.sha256(json.dumps(ds.get("rows") or [], ensure_ascii=False,
                                               sort_keys=True).encode()).hexdigest()[:32]
        return {"id": c["id"], "inputSha": in_sha, "outputSha": out_sha,
                "storedInputSha": outs.get("inputSha"), "storedOutputSha": outs.get("outputSha"),
                "inputsOk": outs.get("inputSha") in (None, in_sha),
                "outputsOk": outs.get("outputSha") in (None, out_sha),
                "datasetSha": ds_sha, "datasetStoredSha": (ds or {}).get("checksum"),
                "datasetOk": (not ds) or ds_sha == ds.get("checksum"),
                "engineVersion": outs.get("engineVersion") or c.get("ver"),
                "modelVersion": outs.get("modelVersion") or c.get("ver")}, None

    @reg("calc.reproduce")
    def h(db, cur, u, p):
        """Проверка воспроизводимости: повторный прогон ядра на сохранённых данных."""
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "view", c)
        outs = c.get("outputs") or {}
        m = model_by_id(db, cur, u, outs["modelId"]) if outs.get("modelId") else None
        kernel = g["CALC_MODELS"].get(c["model"])
        if not kernel:
            E("Расчётное ядро недоступно", "NO_KERNEL")
        again = kernel["run"](dict(c.get("inputs") or {}))
        before = {o["k"]: o["v"] for o in (outs.get("outs") or [])}
        now_ = {o["k"]: o["v"] for o in (again.get("outs") or [])}
        diffs = [{"key": k, "was": before.get(k), "now": now_.get(k)}
                 for k in sorted(set(before) | set(now_)) if before.get(k) != now_.get(k)]
        return {"id": c["id"], "same": not diffs, "diffs": diffs,
                "modelVersion": (m or {}).get("version") or c.get("ver"),
                "engineVersion": kernel.get("ver"), "runs": len(c.get("runs") or [])}, None

    @reg("calc.export")
    def h(db, cur, u, p):
        """Протокол расчёта: параметры, результаты, версии, контрольные суммы."""
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "view", c)
        outs = c.get("outputs") or {}
        head = ["Раздел", "Показатель", "Значение", "Единица"]
        body = [["Паспорт", "Модель", outs.get("modelName") or c["model"], ""],
                ["Паспорт", "Версия модели", outs.get("modelVersion") or c["ver"], ""],
                ["Паспорт", "Версия ядра", outs.get("engineVersion") or c["ver"], ""],
                ["Паспорт", "Контрольная сумма входа", outs.get("inputSha") or "—", ""],
                ["Паспорт", "Контрольная сумма выхода", outs.get("outputSha") or "—", ""]]
        for k, v in (c.get("inputs") or {}).items():
            body.append(["Исходные данные", k, v, (outs.get("units") or {}).get(k, "")])
        for o in outs.get("outs") or []:
            body.append(["Результат", o.get("n") or o.get("k"), o.get("v"), o.get("u", "")])
        body.append(["Итог", "Заключение", outs.get("verdict", "—"), ""])
        return C.export(db, cur, u, "calcs", "Протокол расчёта %s" % c["code"], head, body,
                        p.get("format", "pdf"),
                        subtitle="%s · %s · статус %s" % (c["title"], c["code"], c["status"])), None

    @reg("calc.toDoc")
    def h(db, cur, u, p):
        """Документирование расчёта через M09 (AC-M10-22)."""
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "view", c)
        if c["status"] not in ("Проверен", "Принят"):
            E("В M09 передаётся проверенный или принятый расчёт", "NOT_VERIFIED", 409)
        pid = C.s(p, "projectId", default=c.get("projectId"), required=True, label="Проект")
        C.guard(db, cur, u, "docs", "create", {"projectId": pid})
        proto = core["calc.export"](db, cur, u, {"id": c["id"], "format": "pdf"})[0]
        d, _m = core["doc.create"](db, cur, u, {"title": "Протокол расчёта %s" % c["code"], "type": "Протокол",
                                               "projectId": pid, "fileName": "%s.pdf" % c["code"],
                                               "fileSize": len(proto["base64"]), "note": "Протокол расчёта M10"})
        core["doc.upload"](db, cur, u, {"id": d["id"], "v": 1, "name": "%s.pdf" % c["code"],
                                        "base64": proto["base64"]})
        core["doc.link"](db, cur, u, {"id": d["id"], "kind": "calc", "targetId": c["id"]})
        outs = dict(c.get("outputs") or {})
        outs["docId"] = d["id"]
        c["outputs"] = outs
        db.save_ent(cur, "calc", c)
        C.audit(db, cur, u, "calcs", "Протокол расчёта передан в M09", "Расчёт", c["id"],
                {"code": c["code"], "doc": d["code"]}, cat="INTEGRATION")
        return {"calc": c, "doc": db.get_ent(cur, "doc", d["id"])}, \
            C.msg("Протокол сохранён в M09", d["code"])

    @reg("calc.link")
    def h(db, cur, u, p):
        """Связь расчёта с риском, документом или задачей (AC-M10-21)."""
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "edit", c)
        kind = C.s(p, "kind", required=True, label="Вид связи")
        if kind not in ("risk", "doc", "task"):
            E("Вид связи: risk/doc/task")
        tid = C.s(p, "targetId", required=True, label="Объект связи")
        obj = g["get_req"](db, cur, kind, tid)
        C.guard(db, cur, u, {"risk": "risks", "doc": "docs", "task": "tasks"}[kind], "view", obj)
        outs = dict(c.get("outputs") or {})
        links = [x for x in (outs.get("links") or []) if not (x["kind"] == kind and x["id"] == tid)]
        links.append({"kind": kind, "id": tid, "ts": now(), "by": u["id"]})
        outs["links"] = links[:50]
        c["outputs"] = outs
        db.save_ent(cur, "calc", c)
        if kind == "risk":
            r = db.get_ent(cur, "risk", tid)
            rl = [x for x in (r.get("links") or []) if not (x.get("kind") == "calc" and x.get("id") == c["id"])]
            rl.append({"kind": "calc", "id": c["id"], "ts": now(), "by": u["id"]})
            r["links"] = rl[:50]
            db.save_ent(cur, "risk", r)
        C.audit(db, cur, u, "calcs", "Связь расчёта установлена", "Расчёт", c["id"],
                {"code": c["code"], "kind": kind, "target": tid})
        return {"id": c["id"], "links": links}, C.msg("Связь сохранена")

    @reg("calc.archive")
    def h(db, cur, u, p):
        c = g["get_req"](db, cur, "calc", C.s(p, "id", required=True, label="Расчёт"))
        C.guard(db, cur, u, "calcs", "edit", c)
        if c["status"] == "Архивный":
            E("Расчёт уже в архиве", "ALREADY_ARCHIVED", 409)
        outs = dict(c.get("outputs") or {})
        outs["archive"] = {"by": u["id"], "at": now(), "from": c["status"],
                           "runs": len(c.get("runs") or []), "reason": C.s(p, "reason", maxlen=500)}
        c["outputs"] = outs
        c["status"] = "Архивный"
        db.save_ent(cur, "calc", c)
        C.audit(db, cur, u, "calcs", "Расчёт архивирован", "Расчёт", c["id"],
                {"code": c["code"], "runs": len(c.get("runs") or [])})
        return c, C.msg("Расчёт в архиве", "Исходные данные, результаты и история сохранены")

    # ---------------------------------------------------------- версии модели, предпросмотр импорта
    @reg("model.versions")
    def h(db, cur, u, p):
        m = model_by_id(db, cur, u, C.s(p, "id", required=True, label="Модель"))
        hist = m.get("history") or []
        return {"id": m["id"], "version": m.get("version"), "status": m.get("status"),
                "history": hist, "verification": m.get("reference") and m.get("verification"),
                "versions": sorted({h.get("details", {}).get("version") or m.get("version")
                                    for h in hist if isinstance(h, dict)})}, None

    @reg("ds.preview")
    def h(db, cur, u, p):
        """Предварительный просмотр импорта с сопоставлением столбцов (TP-M10-12/13/14)."""
        C.guard(db, cur, u, "calcs", "view")
        table = C.parse_table(C.s(p, "data", required=True, maxlen=1_000_000, label="Данные импорта"))
        columns = table[0]
        mapping = p.get("mapping") or {}
        if not isinstance(mapping, dict):
            E("Сопоставление столбцов: объект «колонка файла → параметр модели»")
        m = model_by_id(db, cur, u, p["modelId"]) if p.get("modelId") else None
        keys = [x["key"] for x in (m or {}).get("inputs", [])]
        errors = []
        for src, dst in mapping.items():
            if src not in columns:
                errors.append({"column": src, "message": "Колонка отсутствует в файле"})
            if keys and dst not in keys:
                errors.append({"column": src, "message": "Параметр «%s» не входит в модель" % dst})
        rows = []
        for ln, row in enumerate(table[1:], start=2):
            if len(row) != len(columns):
                errors.append({"line": ln, "message": "Число значений не совпадает с заголовком"})
                continue
            item = {}
            for k, v in zip(columns, row):
                key = mapping.get(k, k)
                try:
                    item[key] = float(str(v).replace(",", ".")) if str(v).strip() else None
                except ValueError:
                    item[key] = v
            rows.append(item)
        missing = [k for k in keys if k not in {mapping.get(c, c) for c in columns}]
        for k in missing:
            errors.append({"column": k, "message": "Не сопоставлен обязательный параметр модели"})
        limit = C.i(p, "limit", default=20, lo=1, hi=200, label="Строк предпросмотра")
        return {"columns": columns, "mapping": mapping, "rows": rows[:limit], "total": len(rows),
                "errors": errors, "critical": bool(missing or any("line" in e for e in errors)),
                "model": (m or {}).get("id")}, None
