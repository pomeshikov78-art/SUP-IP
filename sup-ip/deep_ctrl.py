# -*- coding: utf-8 -*-
"""Углубление M07 «Контроль выполнения» и M08 «Риски» (ТТ-2 §2.26, §25.2, §2.24, §27).

M07: контрольные мероприятия и карточка контрольной точки, реестр отклонений как самостоятельная
     сущность, корректирующие мероприятия с контролем устранения, контроль этапов НИОКР,
     контроль документов M09, уведомления и эскалация, панель руководителя, отчётность.
M08: полный состав карточки риска, матрица рисков 5×5, связи, права и приёмка закрытия риска.

Отклонение — сущность с жизненным циклом: выявлено → назначено → в работе → устранено → закрыто
(с повторным открытием). Автоматическое выявление не создаёт дублей: ключ отклонения устойчив.
"""
import datetime
import json

import deepcore as C
from deepcore import E, clone, now, today, parseD, dISO, diffD

C.register("controlPoint", "control_points", "control", "КТ", "cp", "project", "Контрольная точка")
C.register("deviation", "deviations", "control", "ОТ", "dev", "project", "Отклонение")
C.register("corrAction", "corr_actions", "control", "КМ", "ca", "project", "Корректирующее мероприятие")

CP_KINDS = ["Контрольное мероприятие", "Контрольная точка"]
CP_STATUS = ["Запланирована", "В работе", "На проверке", "Достигнута", "Не достигнута", "Возвращена", "Отменена"]
DEV_KINDS = ["Просрочка задачи", "Срыв контрольной точки", "Сдвиг базового плана", "Перерасход трудозатрат",
             "Блокировка задачи", "Просрочка пересмотра риска", "Неактуальный документ", "Отклонение по качеству",
             "Перегрузка ресурса"]
DEV_SEVERITY = ["Низкая", "Средняя", "Высокая", "Критическая"]
DEV_STATUS = ["Выявлено", "Назначено", "В работе", "Устранено", "Закрыто", "Отклонено"]
CA_STATUS = ["Назначено", "В работе", "Выполнено", "Проверено", "Просрочено", "Отменено"]
ESC_LEVELS = {1: "Ответственный", 2: "Руководитель проекта", 3: "Руководитель подразделения"}
READS = ["cp.list", "cp.card", "dev.list", "dev.card", "ca.list", "ctl.stages", "ctl.docs", "ctl.panel",
         "ctl.integrity", "risk.card", "risk.matrix", "risk.heat", "risk.rights", "risk.catalog", "risk.list",
         "risk.history", "risk.duplicates", "risk.compare", "risk.overdue", "risk.integrity"]
RISK_STATUS = ["Открыт", "В обработке", "Закрыт", "Реализовался", "Архивный"]
RISK_TRANS = {"Открыт": ["В обработке", "Закрыт", "Реализовался"],
              "В обработке": ["Закрыт", "Реализовался", "Открыт"],
              "Реализовался": ["В обработке", "Закрыт"],
              "Закрыт": ["Архивный"], "Архивный": []}
RISK_STRATEGIES = ["Снижение", "Передача", "Принятие", "Уклонение"]
DEFAULT_SCALES = {"low": 4, "medium": 9, "high": 15}


def cp_data(db, cur, p, existing=None):
    d = clone(existing) if existing else {"kind": "Контрольная точка", "taskId": None, "stageId": None,
                                          "criteria": [], "responsible": None, "checker": None,
                                          "planDate": today(), "actualDate": "", "result": "",
                                          "remarks": [], "documents": [], "achievedAt": None}
    if "kind" in p:
        if p["kind"] not in CP_KINDS:
            E("Вид контроля: %s" % ", ".join(CP_KINDS))
        d["kind"] = p["kind"]
    for k in ("taskId", "stageId", "responsible", "checker"):
        if k in p:
            d[k] = p[k] or None
    if d.get("taskId"):
        C.task(db, cur, d["taskId"])
    if d.get("stageId"):
        st = C.task(db, cur, d["stageId"])
        if d.get("taskId") and st["projectId"] != C.task(db, cur, d["taskId"])["projectId"]:
            E("Этап и задача должны принадлежать одному проекту")
    for k in ("responsible", "checker"):
        if d.get(k):
            row = C.user_row(db, cur, d[k])
            if row["blocked"]:
                E("Сотрудник %s заблокирован" % row["name"])
    if d.get("responsible") and d.get("checker") and d["responsible"] == d["checker"]:
        E("Ответственный и проверяющий не могут совпадать", "SELF_CHECK", 400, "Разделение обязанностей")
    if "planDate" in p:
        d["planDate"] = C.date(p["planDate"], "Плановая дата")
    if "criteria" in p:
        out = []
        for idx, c in enumerate(C.lst(p, "criteria", maxlen=30, label="Критерии достижения")):
            if isinstance(c, str):
                c = {"title": c}
            title = str(c.get("title") or "").strip()[:300]
            if not title:
                E("Формулировка критерия обязательна")
            prev = next((x for x in d.get("criteria") or [] if x.get("id") == c.get("id")), {})
            out.append({"id": c.get("id") or "c%d" % (idx + 1), "title": title,
                        "method": str(c.get("method") or "Проверка результата")[:200],
                        "required": bool(c.get("required", True)),
                        "result": prev.get("result", "Не проверено")})
        d["criteria"] = out
    if "documents" in p:
        docs = [str(x) for x in C.lst(p, "documents", maxlen=50, label="Документы")]
        for did in docs:
            g_doc = db.get_ent(cur, "doc", did)
            if not g_doc:
                E("Документ не найден: %s" % did, "NOT_FOUND", 404)
        d["documents"] = docs
    return C.json_size(d, 80_000, "Контрольная точка")


def cp_state(cp):
    crit = cp.get("criteria") or []
    req = [c for c in crit if c.get("required")]
    pending = [c["id"] for c in req if c.get("result") != "Подтверждено"]
    return {"required": len(req), "pending": pending, "ready": not pending,
            "late": bool(cp.get("planDate") and cp["planDate"] < today() and cp.get("status") not in ("Достигнута", "Отменена")),
            "delayDays": max(0, diffD(today(), cp["planDate"])) if cp.get("planDate") else 0}


def date_ref(d):
    """Срок отклонения: due либо плановая дата. Числовые планы (часы) сроком не являются."""
    for k in ("due", "plan"):
        v = str(d.get(k) or "")
        if len(v) == 10 and v[4] == "-" and v[7] == "-":
            return v
    return ""


def deviation_key(kind, object_id, signature=""):
    return "%s|%s|%s" % (kind, object_id or "", signature)


def detect(db, cur, u, project_id=None):
    """Автоматическое выявление отклонений по данным M01/M02/M04/M06/M08/M09."""
    policy = C.G["access_policy"](db, cur, u)
    found = []
    projects = [p for p in db.all_ent(cur, "project")
                if (not project_id or p["id"] == project_id) and C.G["project_visible"](db, cur, u, p["id"], policy)]
    pids = {p["id"] for p in projects}
    base = {p["id"]: (p.get("baseline") or {}) for p in projects}
    for t in db.all_ent(cur, "task"):
        if t["projectId"] not in pids or t["status"] in C.G["DONE_ST"] + ["Отменена"]:
            continue
        if t["end"] and t["end"] < today():
            found.append({"kind": "Просрочка задачи", "objectId": t["id"], "projectId": t["projectId"],
                          "title": "Просрочка: %s" % t["title"], "severity": "Высокая" if t.get("type") == "milestone" else "Средняя",
                          "plan": t["end"], "fact": today(), "delta": diffD(today(), t["end"]),
                          "unit": "дн", "owner": t.get("assignee"), "source": "M02",
                          "signature": t["end"]})
        if t["status"] == "Заблокирована":
            found.append({"kind": "Блокировка задачи", "objectId": t["id"], "projectId": t["projectId"],
                          "title": "Блокировка: %s" % t["title"], "severity": "Средняя",
                          "plan": "", "fact": t.get("blockReason", ""), "delta": 0, "unit": "",
                          "owner": t.get("assignee"), "source": "M02", "signature": t.get("blockReason", "")[:80]})
        b = base[t["projectId"]].get(t["id"])
        if b and b.get("end") and t["end"] > b["end"]:
            found.append({"kind": "Сдвиг базового плана", "objectId": t["id"], "projectId": t["projectId"],
                          "title": "Сдвиг относительно базового плана: %s" % t["title"], "severity": "Средняя",
                          "plan": b["end"], "fact": t["end"], "delta": diffD(t["end"], b["end"]), "unit": "дн",
                          "owner": t.get("assignee"), "source": "M04", "signature": b["end"] + ">" + t["end"]})
    for p in projects:
        cur.execute("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries WHERE project_id=%s AND status='Утверждена'", (p["id"],))
        used = float(cur.fetchone()["h"] or 0)
        if p["budgetHours"] and used > p["budgetHours"]:
            found.append({"kind": "Перерасход трудозатрат", "objectId": p["id"], "projectId": p["id"],
                          "title": "Перерасход трудозатрат: %s" % p["name"], "severity": "Высокая",
                          "plan": p["budgetHours"], "fact": round(used, 1), "delta": round(used - p["budgetHours"], 1),
                          "unit": "ч", "owner": p["pm"], "source": "M06", "signature": str(int(used))})
    for r in db.all_ent(cur, "risk"):
        if r.get("projectId") in pids and r["status"] != "Закрыт" and r.get("review") and r["review"] < today():
            found.append({"kind": "Просрочка пересмотра риска", "objectId": r["id"], "projectId": r["projectId"],
                          "title": "Пропущен пересмотр риска: %s" % r["title"], "severity": "Средняя",
                          "plan": r["review"], "fact": today(), "delta": diffD(today(), r["review"]), "unit": "дн",
                          "owner": r.get("owner"), "source": "M08", "signature": r["review"]})
    try:
        import deep_res
        if "view" in C.perms(db, cur, u).get("resources", []):
            days = [dISO(parseD(today()) + datetime.timedelta(days=k)) for k in range(14)]
            for x in deep_res.conflicts(db, cur, u, days):
                if x["type"] not in ("overload", "absence"):
                    continue
                r = C.find(db, cur, "resource", x["resourceId"]) or {}
                found.append({"kind": "Перегрузка ресурса", "objectId": x["resourceId"],
                              "projectId": (db.get_ent(cur, "task", (x.get("tasks") or [""])[0]) or {}).get("projectId")
                                           or (projects[0]["id"] if projects else None),
                              "title": "Перегрузка ресурса: %s" % r.get("name", x["resourceId"]),
                              "severity": "Высокая" if x["type"] == "overload" else "Средняя",
                              "plan": x.get("capacity", 0), "fact": x.get("plan", 0),
                              "delta": round(float(x.get("plan") or 0) - float(x.get("capacity") or 0), 2),
                              "unit": "ч", "owner": r.get("userId"), "source": "M05",
                              "signature": "%s:%s" % (x["type"], x["date"])})
    except Exception:                                             # noqa: BLE001 — источник M05 может быть отключён
        pass
    for cp in C.all_rows(db, cur, "controlPoint"):
        if cp.get("projectId") in pids and cp.get("status") not in ("Достигнута", "Отменена") and cp.get("planDate", "") < today():
            found.append({"kind": "Срыв контрольной точки", "objectId": cp["id"], "projectId": cp["projectId"],
                          "title": "Срыв контрольной точки: %s" % cp["name"], "severity": "Критическая",
                          "plan": cp["planDate"], "fact": today(), "delta": diffD(today(), cp["planDate"]),
                          "unit": "дн", "owner": cp.get("responsible"), "source": "M07", "signature": cp["planDate"]})
    return found


def source_states(db, cur, u):
    """Состояние источников панели контроля: отключённый модуль не выдаётся за актуальный (AC-M07-25)."""
    s = db.settings(cur) or {}
    disabled = set(s.get("modulesDisabled") or [])
    perms = C.perms(db, cur, u)
    out = []
    for src, mod in (("M01", "portfolio"), ("M02", "tasks"), ("M04", "gantt"), ("M05", "resources"),
                     ("M06", "time"), ("M08", "risks"), ("M09", "docs")):
        state = "off" if mod in disabled else ("ok" if "view" in perms.get(mod, []) else "noaccess")
        out.append({"source": src, "module": mod, "status": state,
                    "actual": state == "ok",
                    "note": "Источник отключён администратором" if state == "off" else
                            ("Нет прав на источник" if state == "noaccess" else "Данные актуальны")})
    return out


def escalation_level(days, thresholds=None):
    th = thresholds or {"level2": 3, "level3": 7}
    if days >= th["level3"]:
        return 3
    if days >= th["level2"]:
        return 2
    return 1


def init(g):
    reg = g["reg"]
    core = g["HANDLERS"]

    # Обоснование оценок: для рисков высокого уровня обязательны причина и последствие (TP-M08-08)
    for action in ("risk.create", "risk.update"):
        original = core[action]

        def wrapped(db, cur, u, p, _orig=original, _action=action):
            r0 = db.get_ent(cur, "risk", p["id"]) if isinstance(p.get("id"), str) else None
            # Оценки проверяет ядро (api_int): некорректный ввод даёт 400, а не 500.
            pv = C.i(p, "p", default=(r0 or {}).get("p") or 0, label="P")
            iv = C.i(p, "i", default=(r0 or {}).get("i") or 0, label="I")
            if pv * iv >= 9 and not p.get("force"):
                attrs = p.get("attrs") or {}
                have = dict((r0 or {}).get("attrs") or {})
                have.update(attrs if isinstance(attrs, dict) else {})
                if not (str(have.get("cause") or p.get("cause") or "").strip()
                        and str(have.get("consequence") or p.get("consequence") or "").strip()):
                    E("Для риска уровня «Средний» и выше обязательны причина и последствие "
                      "(карточка риска, поля cause/consequence)", "NEED_JUSTIFICATION")
            return _orig(db, cur, u, p)

        core[action] = wrapped

    # ---------------------------------------------------------------- M07: контрольные точки
    @reg("cp.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "view")
        rows = C.list_visible(db, cur, u, "controlPoint")
        if p.get("projectId"):
            rows = [x for x in rows if x.get("projectId") == p["projectId"]]
        if p.get("kind"):
            rows = [x for x in rows if x.get("kind") == p["kind"]]
        if p.get("status"):
            rows = [x for x in rows if x.get("status") == p["status"]]
        return [dict(x, **cp_state(x)) for x in rows], None

    @reg("cp.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "controlPoint", p)
            cp = C.writable(db, cur, u, "controlPoint", C.get(db, cur, "controlPoint", p["id"]))
        else:
            cp = C.new_obj(db, cur, u, "controlPoint", p)
            if not cp.get("projectId"):
                E("Контрольная точка привязывается к проекту", "NEED_PROJECT")
            C.project(db, cur, cp["projectId"])
        cp["name"] = C.s(p, "name", default=cp.get("name"), maxlen=300, required=True, label="Наименование")
        cp["status"] = p.get("status") if p.get("status") in CP_STATUS else (cp.get("status") or "Запланирована")
        cp.update(cp_data(db, cur, p, C.data_part(cp)))
        if cp.get("taskId"):
            cp["projectId"] = C.task(db, cur, cp["taskId"])["projectId"]
        C.history(cp, u, "Контрольная точка сохранена", {"kind": cp["kind"], "planDate": cp["planDate"]})
        C.save(db, cur, "controlPoint", cp)
        if cp.get("responsible"):
            C.notify(db, cur, cp["responsible"], "control.assigned", "Назначена контрольная точка",
                     "%s · план %s" % (cp["name"], cp["planDate"]), "Контрольная точка", cp["id"],
                     dedupe="cp.assign:%s:%s" % (cp["id"], cp.get("responsible")))
        C.audit(db, cur, u, "control", "Контрольная точка сохранена", "Контрольная точка", cp["id"],
                {"code": cp["code"], "kind": cp["kind"], "planDate": cp["planDate"]})
        return cp, C.msg("Контрольная точка сохранена", "%s · %s" % (cp["code"], cp["planDate"]))

    @reg("cp.card")
    def h(db, cur, u, p):
        cp = C.readable(db, cur, u, "controlPoint", C.s(p, "id", required=True, label="Контрольная точка"))
        docs = [db.get_ent(cur, "doc", d) for d in cp.get("documents") or []]
        devs = [x for x in C.list_visible(db, cur, u, "deviation") if x.get("objectId") == cp["id"]]
        return {"point": cp, "state": cp_state(cp), "documents": [d for d in docs if d],
                "deviations": devs, "history": cp.get("history") or [],
                "actions": [a for a in C.list_visible(db, cur, u, "corrAction") if a.get("objectId") == cp["id"]]}, None

    @reg("cp.submit")
    def h(db, cur, u, p):
        cp = C.readable(db, cur, u, "controlPoint", C.s(p, "id", required=True, label="Контрольная точка"))
        if cp.get("responsible") and cp["responsible"] != u["id"] and u["role"] not in ("admin", "head"):
            E("Результат представляет ответственный за контрольную точку", "FORBIDDEN", 403)
        # Ответственный представляет результат по контрольной точке, имея право просмотра M07
        # (исполнитель не обязан иметь право редактирования реестра контроля).
        C.guard(db, cur, u, "control", "view" if cp.get("responsible") == u["id"] else "edit",
                {"projectId": cp["projectId"]})
        result = C.s(p, "result", required=True, maxlen=4000, label="Описание результата")
        cp["result"] = result
        cp["actualDate"] = C.date(p.get("actualDate") or today(), "Фактическая дата")
        cp["status"] = "На проверке"
        cp["submittedBy"] = u["id"]
        cp["submittedAt"] = now()
        if p.get("documents"):
            cp["documents"] = [str(x) for x in C.lst(p, "documents", maxlen=50)]
        C.history(cp, u, "Результат представлен", {"actualDate": cp["actualDate"]})
        C.save(db, cur, "controlPoint", cp)
        if cp.get("checker"):
            C.notify(db, cur, cp["checker"], "control.check", "Контрольная точка на проверке",
                     "%s · результат представлен" % cp["name"], "Контрольная точка", cp["id"],
                     dedupe="cp.submit:%s:%s" % (cp["id"], cp["submittedAt"]))
        C.audit(db, cur, u, "control", "Результат контрольной точки представлен", "Контрольная точка", cp["id"],
                {"code": cp["code"], "actualDate": cp["actualDate"]})
        return cp, C.msg("Результат представлен", "Ожидает подтверждения проверяющим")

    @reg("cp.verify")
    def h(db, cur, u, p):
        cp = C.readable(db, cur, u, "controlPoint", C.s(p, "id", required=True, label="Контрольная точка"))
        C.guard(db, cur, u, "control", "edit", {"projectId": cp["projectId"]})
        if cp.get("checker") and cp["checker"] != u["id"] and u["role"] not in ("admin", "head"):
            E("Подтверждение выполняет назначенный проверяющий", "FORBIDDEN", 403)
        if cp.get("verifiedAt") and not p.get("force"):
            E("Контрольная точка уже проверена — повторное подтверждение запрещено", "ALREADY_VERIFIED", 409)
        if cp.get("status") != "На проверке":
            E("Проверяется контрольная точка в статусе «На проверке»", "BAD_STATE")
        decision = p.get("decision")
        if decision not in ("accept", "reject", "rework"):
            E("Решение: accept/reject/rework")
        if decision == "accept":
            state = cp_state(cp)
            if state["pending"] and not p.get("force"):
                E("Не подтверждены обязательные критерии: %s" % ", ".join(state["pending"]), "CRITERIA_PENDING")
            cp["status"] = "Достигнута"
            cp["achievedAt"] = now()
        elif decision == "reject":
            cp["status"] = "Не достигнута"
        else:
            cp["status"] = "Возвращена"
        cp["verifiedBy"] = u["id"]
        cp["verifiedAt"] = now()
        cp["verifyComment"] = C.s(p, "comment", maxlen=2000)
        if not cp.get("actualDate"):
            cp["actualDate"] = today()
        C.history(cp, u, "Проверка результата", {"decision": decision})
        C.save(db, cur, "controlPoint", cp)
        if decision != "accept":
            dev = C.new_obj(db, cur, u, "deviation", {"projectId": cp["projectId"]})
            dev.update(name="Не достигнута контрольная точка: %s" % cp["name"], status="Выявлено",
                       kind="Срыв контрольной точки", severity="Критическая" if decision == "reject" else "Средняя",
                       objectId=cp["id"], source="M07", plan=cp["planDate"], fact=cp["actualDate"],
                       delta=max(0, diffD(cp["actualDate"], cp["planDate"])), unit="дн",
                       owner=cp.get("responsible"), detectedAt=now(), detectedBy=u["id"],
                       cause=cp["verifyComment"], dedupe=deviation_key("Срыв контрольной точки", cp["id"], cp["planDate"]))
            C.save(db, cur, "deviation", dev)
        if cp.get("responsible"):
            C.notify(db, cur, cp["responsible"], "control.result", "Контрольная точка: " + cp["status"].lower(),
                     "%s · %s" % (cp["name"], cp["verifyComment"][:200]), "Контрольная точка", cp["id"],
                     dedupe="cp.verify:%s:%s" % (cp["id"], cp["verifiedAt"]))
        C.audit(db, cur, u, "control", "Проверка контрольной точки: %s" % decision, "Контрольная точка", cp["id"],
                {"code": cp["code"], "status": cp["status"], "actualDate": cp["actualDate"]})
        return cp, C.msg("Контрольная точка: " + cp["status"].lower())

    @reg("cp.criterion")
    def h(db, cur, u, p):
        """Подтверждение критерия достижения контрольной точки (TP-M07-06/10)."""
        cp = C.readable(db, cur, u, "controlPoint", C.s(p, "id", required=True, label="Контрольная точка"))
        if cp.get("responsible") != u["id"]:
            C.guard(db, cur, u, "control", "edit", {"projectId": cp["projectId"]})
        else:
            C.guard(db, cur, u, "control", "view", {"projectId": cp["projectId"]})
        cid = C.s(p, "criterionId", required=True, maxlen=40, label="Критерий")
        c = next((x for x in cp.get("criteria") or [] if x["id"] == cid), None)
        if not c:
            E("Критерий не найден: %s" % cid, "NOT_FOUND", 404)
        result = p.get("result", "Подтверждено")
        if result not in ("Подтверждено", "Не подтверждено", "Не проверено"):
            E("Результат критерия: Подтверждено/Не подтверждено/Не проверено")
        comment = C.s(p, "comment", maxlen=1000)
        if result == "Подтверждено" and not (comment or p.get("docId")):
            E("Подтверждение критерия требует свидетельства: комментарий или документ M09", "NEED_EVIDENCE")
        if p.get("docId") and not db.get_ent(cur, "doc", p["docId"]):
            E("Документ-свидетельство не найден", "NOT_FOUND", 404)
        c.update(result=result, comment=comment, docId=p.get("docId") or "",
                 checkedBy=u["id"], checkedAt=now())
        C.history(cp, u, "Критерий проверен", {"criterion": cid, "result": result})
        C.save(db, cur, "controlPoint", cp)
        C.audit(db, cur, u, "control", "Критерий контрольной точки: " + result.lower(),
                "Контрольная точка", cp["id"], {"code": cp["code"], "criterion": cid})
        return {"id": cp["id"], "criterion": c, "state": cp_state(cp)}, C.msg("Критерий: " + result.lower())

    @reg("cp.remark")
    def h(db, cur, u, p):
        cp = C.readable(db, cur, u, "controlPoint", C.s(p, "id", required=True, label="Контрольная точка"))
        C.guard(db, cur, u, "control", "edit", {"projectId": cp["projectId"]})
        text = C.s(p, "text", required=True, maxlen=2000, label="Замечание")
        due = C.date(p.get("due") or C.D(7), "Срок устранения")
        remark = {"id": C.uid("rm"), "text": text, "due": due, "by": u["id"], "ts": now(),
                  "responsible": p.get("responsible") or cp.get("responsible"), "status": "Открыто"}
        cp["remarks"] = (cp.get("remarks") or []) + [remark]
        C.history(cp, u, "Замечание", {"due": due})
        C.save(db, cur, "controlPoint", cp)
        if remark["responsible"]:
            C.notify(db, cur, remark["responsible"], "control.remark", "Замечание по контрольной точке",
                     "%s · устранить до %s" % (text[:200], due), "Контрольная точка", cp["id"],
                     dedupe="cp.remark:%s" % remark["id"])
        C.audit(db, cur, u, "control", "Замечание по контрольной точке", "Контрольная точка", cp["id"],
                {"code": cp["code"], "due": due})
        return remark, C.msg("Замечание зарегистрировано", "Срок устранения: " + due)

    @reg("cp.delete")
    def h(db, cur, u, p):
        cp = C.writable(db, cur, u, "controlPoint", C.get(db, cur, "controlPoint", p["id"]))
        cp["status"] = "Отменена"
        C.history(cp, u, "Контрольная точка отменена")
        C.save(db, cur, "controlPoint", cp)
        C.audit(db, cur, u, "control", "Контрольная точка отменена", "Контрольная точка", cp["id"],
                {"code": cp["code"]}, level="warning")
        return cp, C.msg("Контрольная точка отменена", "История сохранена")

    # ---------------------------------------------------------------- M07: реестр отклонений
    @reg("dev.detect")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "create")
        found = detect(db, cur, u, p.get("projectId"))
        existing = {x.get("dedupe"): x for x in C.all_rows(db, cur, "deviation") if x.get("status") != "Закрыто"}
        created, skipped = [], 0
        for f in found:
            key = deviation_key(f["kind"], f["objectId"], str(f.get("signature") or ""))
            if key in existing:
                skipped += 1
                continue
            d = C.new_obj(db, cur, u, "deviation", {"projectId": f["projectId"]})
            d.update(name=f["title"], status="Выявлено", kind=f["kind"], severity=f["severity"],
                     objectId=f["objectId"], source=f["source"], plan=f["plan"], fact=f["fact"],
                     delta=f["delta"], unit=f["unit"], owner=f.get("owner"), detectedAt=now(),
                     detectedBy=u["id"], dedupe=key, actions=[], escalation={"level": 0})
            C.save(db, cur, "deviation", d)
            created.append(d["id"])
            existing[key] = d
        C.audit(db, cur, u, "control", "Выявление отклонений выполнено", "Отклонение", "",
                {"found": len(found), "created": len(created), "duplicates": skipped})
        return {"found": len(found), "created": len(created), "duplicates": skipped, "ids": created}, \
            C.msg("Выявлено отклонений: %d" % len(created), "Повторно не создаются: %d" % skipped)

    @reg("dev.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "view")
        rows = C.list_visible(db, cur, u, "deviation")
        for k in ("projectId", "kind", "severity", "status", "owner"):
            if p.get(k):
                rows = [x for x in rows if x.get(k) == p[k]]
        if p.get("late"):
            rows = [x for x in rows if x.get("status") not in ("Закрыто", "Отклонено")
                    and date_ref(x) and date_ref(x) < today()]
        return {"items": rows, "total": len(rows),
                "bySeverity": {s: sum(1 for x in rows if x.get("severity") == s) for s in DEV_SEVERITY},
                "byStatus": {s: sum(1 for x in rows if x.get("status") == s) for s in DEV_STATUS}}, None

    @reg("dev.card")
    def h(db, cur, u, p):
        d = C.readable(db, cur, u, "deviation", C.s(p, "id", required=True, label="Отклонение"))
        return {"deviation": d, "actions": [a for a in C.list_visible(db, cur, u, "corrAction") if a.get("deviationId") == d["id"]],
                "history": d.get("history") or [], "escalation": d.get("escalation") or {},
                "links": {"risks": d.get("risks") or [], "directives": d.get("directives") or [],
                          "object": d.get("objectId")}}, None

    @reg("dev.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "deviation", p)
            d = C.writable(db, cur, u, "deviation", C.get(db, cur, "deviation", p["id"]))
        else:
            d = C.new_obj(db, cur, u, "deviation", p)
            d.update(detectedAt=now(), detectedBy=u["id"], status="Выявлено", escalation={"level": 0}, actions=[])
        d["name"] = C.s(p, "name", default=d.get("name"), maxlen=300, required=True, label="Суть отклонения")
        if "kind" in p:
            if p["kind"] not in DEV_KINDS:
                E("Вид отклонения: %s" % ", ".join(DEV_KINDS))
            d["kind"] = p["kind"]
        if "severity" in p:
            if p["severity"] not in DEV_SEVERITY:
                E("Критичность: %s" % ", ".join(DEV_SEVERITY))
            d["severity"] = p["severity"]
        for k in ("objectId", "source", "cause", "unit"):
            if k in p:
                d[k] = C.s(p, k, maxlen=2000)
        for k in ("plan", "fact", "delta"):
            if k in p:
                d[k] = p[k]
        if "owner" in p:
            d["owner"] = p["owner"] or None
            if d["owner"]:
                C.user_row(db, cur, d["owner"])
                d["status"] = "Назначено" if d.get("status") == "Выявлено" else d.get("status")
        if "due" in p:
            d["due"] = C.date(p["due"], "Срок устранения") if p["due"] else ""
        if "risks" in p:
            d["risks"] = [str(x) for x in C.lst(p, "risks", maxlen=50)]
        if "directives" in p:
            d["directives"] = [str(x) for x in C.lst(p, "directives", maxlen=50)]
        d.setdefault("kind", "Отклонение по качеству")
        d.setdefault("severity", "Средняя")
        d["dedupe"] = d.get("dedupe") or deviation_key(d["kind"], d.get("objectId"), str(d.get("plan") or ""))
        C.history(d, u, "Отклонение сохранено", {"severity": d["severity"], "owner": d.get("owner")})
        C.save(db, cur, "deviation", d)
        if d.get("owner"):
            C.notify(db, cur, d["owner"], "control.deviation", "Назначено отклонение",
                     "%s · критичность %s" % (d["name"], d["severity"]), "Отклонение", d["id"],
                     dedupe="dev.assign:%s:%s" % (d["id"], d.get("owner")))
        C.audit(db, cur, u, "control", "Отклонение сохранено", "Отклонение", d["id"],
                {"code": d["code"], "kind": d["kind"], "severity": d["severity"]})
        return d, C.msg("Отклонение сохранено", d["code"])

    @reg("dev.close")
    def h(db, cur, u, p):
        d = C.writable(db, cur, u, "deviation", C.get(db, cur, "deviation", C.s(p, "id", required=True, label="Отклонение")))
        result = C.s(p, "result", required=True, maxlen=2000, label="Результат устранения")
        actions = [a for a in C.all_rows(db, cur, "corrAction") if a.get("deviationId") == d["id"] and a.get("status") != "Отменено"]
        unfinished = [a["code"] for a in actions if a.get("status") not in ("Проверено", "Выполнено")]
        if unfinished and not p.get("force"):
            E("Не завершены корректирующие мероприятия: %s" % ", ".join(unfinished), "ACTIONS_PENDING", 400,
              "Контроль устранения")
        d["status"] = "Закрыто"
        d["closedAt"] = now()
        d["closedBy"] = u["id"]
        d["closeResult"] = result
        C.history(d, u, "Отклонение закрыто", {"result": result[:200]})
        C.save(db, cur, "deviation", d)
        C.audit(db, cur, u, "control", "Отклонение закрыто", "Отклонение", d["id"], {"code": d["code"], "result": result[:200]})
        return d, C.msg("Отклонение закрыто", d["code"])

    @reg("dev.reopen")
    def h(db, cur, u, p):
        d = C.writable(db, cur, u, "deviation", C.get(db, cur, "deviation", C.s(p, "id", required=True, label="Отклонение")))
        if d["status"] != "Закрыто":
            E("Повторно открывается закрытое отклонение")
        reason = C.s(p, "reason", required=True, maxlen=1000, label="Основание повторного открытия")
        d["status"] = "В работе"
        d["reopenedAt"] = now()
        d["reopenReason"] = reason
        d["closedAt"] = None
        C.history(d, u, "Повторное открытие", {"reason": reason})
        C.save(db, cur, "deviation", d)
        C.audit(db, cur, u, "control", "Отклонение открыто повторно", "Отклонение", d["id"],
                {"code": d["code"], "reason": reason}, level="warning")
        return d, C.msg("Отклонение открыто повторно")

    @reg("dev.escalate")
    def h(db, cur, u, p):
        """Эскалация: ответственный → РП → руководитель подразделения (пороги настраиваются)."""
        C.guard(db, cur, u, "control", "edit")
        settings = db.settings(cur) or {}
        th = (settings.get("dirControl") or {}).get("escalation") or {"level2": 3, "level3": 7}
        th = {"level2": int(th.get("level2", 3)), "level3": int(th.get("level3", 7))}
        rows = C.list_visible(db, cur, u, "deviation")
        if p.get("id"):
            rows = [x for x in rows if x["id"] == p["id"]]
        sent, escalated = 0, []
        for d in rows:
            if d.get("status") in ("Закрыто", "Отклонено"):
                continue
            ref = date_ref(d)
            days = max(0, diffD(today(), ref)) if ref else 0
            level = escalation_level(days, th)
            esc = dict(d.get("escalation") or {"level": 0})
            if level <= esc.get("level", 0) and not p.get("force"):
                continue
            pr = db.get_ent(cur, "project", d["projectId"]) if d.get("projectId") else None
            targets = []
            if level >= 1 and d.get("owner"):
                targets.append(d["owner"])
            if level >= 2 and pr:
                targets.append(pr["pm"])
            if level >= 3:
                cur.execute("SELECT id FROM users WHERE role='head' AND NOT blocked")
                targets += [r["id"] for r in cur.fetchall()]
            esc.update(level=level, lastAt=now(), days=days,
                       history=(esc.get("history") or []) + [{"ts": now(), "level": level, "by": u["id"], "days": days}])
            d["escalation"] = esc
            C.save(db, cur, "deviation", d)
            C.notify_many(db, cur, targets, "control.escalation",
                          "Эскалация уровня %d: %s" % (level, ESC_LEVELS[level]),
                          "%s · просрочка %d дн" % (d["name"], days), "Отклонение", d["id"],
                          dedupe_suffix="%s:%d:%s" % (d["id"], level, today()))
            sent += len(set(targets))
            escalated.append({"id": d["id"], "level": level, "days": days, "targets": sorted(set(targets))})
        C.audit(db, cur, u, "control", "Эскалация отклонений", "Отклонение", "",
                {"escalated": len(escalated), "notifications": sent, "thresholds": th})
        return {"escalated": escalated, "notifications": sent, "thresholds": th}, \
            C.msg("Эскалация выполнена", "Отклонений: %d · уведомлений: %d" % (len(escalated), sent))

    # ---------------------------------------------------------------- M07: корректирующие мероприятия
    @reg("ca.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "view")
        rows = C.list_visible(db, cur, u, "corrAction")
        if p.get("deviationId"):
            rows = [x for x in rows if x.get("deviationId") == p["deviationId"]]
        out = []
        for a in rows:
            late = bool(a.get("due") and a["due"] < today() and a.get("status") not in ("Проверено", "Отменено"))
            out.append(dict(a, late=late, delayDays=max(0, diffD(today(), a["due"])) if a.get("due") else 0))
        return out, None

    @reg("ca.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "create" if not p.get("id") else "edit")
        if p.get("id"):
            C.check_rev(db, cur, "corrAction", p)
            a = C.writable(db, cur, u, "corrAction", C.get(db, cur, "corrAction", p["id"]))
        else:
            a = C.new_obj(db, cur, u, "corrAction", p)
            a["status"] = "Назначено"
            a["owner"] = None          # ответственный назначается явно (ТЗ M07 §11)
        a["name"] = C.s(p, "name", default=a.get("name"), maxlen=300, required=True, label="Мероприятие")
        if "deviationId" in p:
            a["deviationId"] = p["deviationId"] or None
            if a["deviationId"]:
                d = C.readable(db, cur, u, "deviation", a["deviationId"])
                a["projectId"] = d["projectId"]
                a["objectId"] = d.get("objectId")
        if "owner" in p:
            a["owner"] = p["owner"] or None
            if a["owner"]:
                C.user_row(db, cur, a["owner"])
        if not a.get("owner"):
            E("У корректирующего мероприятия должен быть ответственный", "NEED_OWNER")
        a["due"] = C.date(p.get("due") or a.get("due") or C.D(7), "Срок мероприятия")
        a["desc"] = C.s(p, "desc", default=a.get("desc", ""), maxlen=2000)
        if p.get("createTask") and not a.get("taskId"):
            pr = C.project(db, cur, a["projectId"])
            tn = g["next_seq"](db, cur, "task")
            t = dict(id=C.uid("t"), code="З-%03d" % tn, projectId=pr["id"], parent=None,
                     title="[КМ] " + a["name"], status="Новая", priority="Высокий", assignee=a["owner"],
                     start=today(), end=a["due"], planHours=C.i(p, "planHours", default=8, lo=0, hi=10000),
                     progress=0, deps=[], comments=[], result="", blockReason="", createdAt=now(),
                     createdBy=u["id"], meetingId=None, riskId=None, type="task", desc=a["desc"],
                     attrs={"shortDesc": "Корректирующее мероприятие по отклонению %s" % (a.get("deviationId") or "")})
            db.save_ent(cur, "task", t)
            a["taskId"] = t["id"]
        C.history(a, u, "Мероприятие сохранено", {"due": a["due"], "owner": a["owner"]})
        C.save(db, cur, "corrAction", a)
        C.notify(db, cur, a["owner"], "control.action", "Назначено корректирующее мероприятие",
                 "%s · срок %s" % (a["name"], a["due"]), "Мероприятие", a["id"],
                 dedupe="ca.assign:%s:%s" % (a["id"], a["owner"]))
        C.audit(db, cur, u, "control", "Корректирующее мероприятие сохранено", "Мероприятие", a["id"],
                {"code": a["code"], "deviation": a.get("deviationId"), "due": a["due"]})
        return a, C.msg("Мероприятие сохранено", "%s · срок %s" % (a["code"], a["due"]))

    @reg("ca.done")
    def h(db, cur, u, p):
        a = C.readable(db, cur, u, "corrAction", C.s(p, "id", required=True, label="Мероприятие"))
        if a.get("owner") != u["id"] and u["role"] not in ("admin", "head"):
            E("Результат представляет ответственный за мероприятие", "FORBIDDEN", 403)
        # Исполнитель мероприятия отчитывается о выполнении без права редактирования реестра M07:
        # достаточно права просмотра модуля и назначения ответственным (ТЗ M07 §11).
        C.guard(db, cur, u, "control", "view", {"projectId": a.get("projectId")})
        if a["status"] in ("Проверено", "Отменено"):
            E("Мероприятие уже проверено — повторное выполнение запрещено", "ALREADY_DONE", 409)
        a["result"] = C.s(p, "result", required=True, maxlen=2000, label="Результат мероприятия")
        a["doneAt"] = now()
        a["status"] = "Выполнено"
        C.history(a, u, "Мероприятие выполнено", {})
        C.save(db, cur, "corrAction", a)
        C.audit(db, cur, u, "control", "Корректирующее мероприятие выполнено", "Мероприятие", a["id"], {"code": a["code"]})
        return a, C.msg("Мероприятие выполнено", "Ожидает проверки устранения")

    @reg("ca.verify")
    def h(db, cur, u, p):
        a = C.writable(db, cur, u, "corrAction", C.get(db, cur, "corrAction", C.s(p, "id", required=True, label="Мероприятие")))
        if a["status"] not in ("Выполнено", "Просрочено"):
            E("Проверяется выполненное мероприятие")
        if a.get("owner") == u["id"] and u["role"] not in ("admin", "head"):
            E("Проверка устранения выполняется не исполнителем мероприятия", "SELF_CHECK", 403)
        ok = p.get("decision", "accept") == "accept"
        a["status"] = "Проверено" if ok else "В работе"
        a["verifiedBy"] = u["id"]
        a["verifiedAt"] = now()
        a["verifyComment"] = C.s(p, "comment", maxlen=1000)
        C.history(a, u, "Проверка устранения", {"ok": ok})
        C.save(db, cur, "corrAction", a)
        if ok and a.get("deviationId"):
            d = C.find(db, cur, "deviation", a["deviationId"])
            if d and d["status"] not in ("Закрыто", "Отклонено"):
                rest = [x for x in C.all_rows(db, cur, "corrAction")
                        if x.get("deviationId") == d["id"] and x["id"] != a["id"] and x.get("status") not in ("Проверено", "Отменено")]
                if not rest:
                    d["status"] = "Устранено"
                    C.history(d, u, "Все мероприятия проверены", {})
                    C.save(db, cur, "deviation", d)
        C.audit(db, cur, u, "control", "Проверка корректирующего мероприятия", "Мероприятие", a["id"],
                {"code": a["code"], "accepted": ok})
        return a, C.msg("Мероприятие проверено" if ok else "Мероприятие возвращено в работу")

    # ---------------------------------------------------------------- M07: контроль этапов, документов, панель
    @reg("ctl.stages")
    def h(db, cur, u, p):
        """Контроль этапов НИОКР: план/факт, готовность, документы и отклонения по этапу."""
        C.guard(db, cur, u, "control", "view")
        pr = C.project(db, cur, C.s(p, "projectId", required=True, label="Проект"))
        tasks = [t for t in db.all_ent(cur, "task") if t["projectId"] == pr["id"]]
        stages = [t for t in tasks if not t.get("parent")]
        base = pr.get("baseline") or {}
        docs = [d for d in db.all_ent(cur, "doc") if d.get("projectId") == pr["id"]]
        out = []
        for st in stages:
            kids = [t for t in tasks if t.get("parent") == st["id"]]
            pool = kids or [st]
            done = sum(1 for t in pool if t["status"] in C.G["DONE_ST"])
            b = base.get(st["id"]) or {}
            out.append({"id": st["id"], "code": st["code"], "title": st["title"], "status": st["status"],
                        "start": st["start"], "end": st["end"], "progress": st["progress"],
                        "baselineEnd": b.get("end"), "shiftDays": diffD(st["end"], b["end"]) if b.get("end") else 0,
                        "readiness": round(100 * done / len(pool)), "subtasks": len(kids),
                        "late": bool(st["end"] < today() and st["status"] not in C.G["DONE_ST"] + ["Отменена"]),
                        "docs": sum(1 for d in docs if d.get("taskId") in [x["id"] for x in pool]),
                        "points": [c["id"] for c in C.all_rows(db, cur, "controlPoint") if c.get("stageId") == st["id"]]})
        return {"project": {"id": pr["id"], "code": pr["code"], "name": pr["name"]}, "stages": out,
                "readiness": round(sum(x["readiness"] for x in out) / len(out)) if out else 0}, None

    @reg("ctl.docs")
    def h(db, cur, u, p):
        """Контроль документов M09: актуальность, версии, просроченные согласования."""
        C.guard(db, cur, u, "control", "view")
        policy = g["access_policy"](db, cur, u)
        rows = []
        for d in db.all_ent(cur, "doc"):
            if not g["object_visible"](db, cur, u, "doc", d, policy):
                continue
            if p.get("projectId") and d.get("projectId") != p["projectId"]:
                continue
            versions = d.get("versions") or []
            last = versions[-1] if versions else None
            route = d.get("route") or {}
            pending = [x for x in (route.get("steps") or []) if x.get("status") == "На согласовании"]
            stale_days = int((now() - last["ts"]) / 86_400_000) if last else None
            rows.append({"id": d["id"], "code": d["code"], "title": d["title"], "type": d["type"],
                         "status": d["status"], "versions": len(versions),
                         "lastVersion": (last or {}).get("v"), "lastAt": (last or {}).get("ts"),
                         "ageDays": stale_days, "pendingApprovals": len(pending),
                         "actual": d["status"] in ("Утверждён", "Действует"),
                         "issue": ("Нет версий файла" if not versions else
                                   ("Не утверждён" if d["status"] not in ("Утверждён", "Действует", "Аннулирован") else None))})
        return {"items": rows, "total": len(rows), "issues": sum(1 for x in rows if x["issue"])}, None

    @reg("ctl.panel")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "view")
        devs = C.list_visible(db, cur, u, "deviation")
        cps = C.list_visible(db, cur, u, "controlPoint")
        cas = C.list_visible(db, cur, u, "corrAction")
        open_dev = [d for d in devs if d["status"] not in ("Закрыто", "Отклонено")]
        late_cp = [c for c in cps if cp_state(c)["late"]]
        late_ca = [a for a in cas if a.get("due") and a["due"] < today() and a["status"] not in ("Проверено", "Отменено")]
        projects = []
        policy = g["access_policy"](db, cur, u)
        for pr in db.all_ent(cur, "project"):
            if not g["project_visible"](db, cur, u, pr["id"], policy) or pr["status"] in ("Архивный", "Отменён"):
                continue
            pd = [d for d in open_dev if d.get("projectId") == pr["id"]]
            crit = sum(1 for d in pd if d.get("severity") == "Критическая")
            projects.append({"id": pr["id"], "code": pr["code"], "name": pr["name"], "status": pr["status"],
                             "deviations": len(pd), "critical": crit,
                             "health": "Критическое" if crit else ("Требует внимания" if pd else "В норме")})
        return {"kpi": {"deviations": len(open_dev), "critical": sum(1 for d in open_dev if d["severity"] == "Критическая"),
                        "points": len(cps), "pointsLate": len(late_cp),
                        "pointsAchieved": sum(1 for c in cps if c["status"] == "Достигнута"),
                        "actions": len(cas), "actionsLate": len(late_ca),
                        "closed": sum(1 for d in devs if d["status"] == "Закрыто")},
                "projects": sorted(projects, key=lambda x: -x["critical"])[:50],
                "top": sorted(open_dev, key=lambda d: (DEV_SEVERITY.index(d.get("severity", "Средняя")),
                                                       -(d.get("delta") or 0)), reverse=True)[:20],
                "stale": {"ts": now(), "ageSec": 0, "fresh": True,
                          "note": "Панель рассчитана по данным на момент запроса; отключённые источники "
                                  "помечаются и не выдаются за актуальные"},
                "sources": source_states(db, cur, u)}, None

    @reg("ctl.report")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "control", "view")
        kind = p.get("kind", "deviations")
        if kind == "deviations":
            rows = C.list_visible(db, cur, u, "deviation")
            head = ["Код", "Отклонение", "Вид", "Критичность", "Статус", "План", "Факт", "Отклонение", "Ответственный", "Срок"]
            body = [[d["code"], d["name"], d.get("kind"), d.get("severity"), d["status"], d.get("plan"),
                     d.get("fact"), str(d.get("delta", "")) + " " + str(d.get("unit", "")), d.get("owner"), d.get("due", "")] for d in rows]
            title = "Реестр отклонений"
        elif kind == "points":
            rows = C.list_visible(db, cur, u, "controlPoint")
            head = ["Код", "Контрольная точка", "Вид", "План", "Факт", "Статус", "Ответственный", "Проверяющий"]
            body = [[c["code"], c["name"], c.get("kind"), c.get("planDate"), c.get("actualDate", ""), c["status"],
                     c.get("responsible"), c.get("checker")] for c in rows]
            title = "Контрольные точки"
        else:
            rows = C.list_visible(db, cur, u, "corrAction")
            head = ["Код", "Мероприятие", "Отклонение", "Ответственный", "Срок", "Статус", "Результат"]
            body = [[a["code"], a["name"], a.get("deviationId"), a.get("owner"), a.get("due"), a["status"],
                     a.get("result", "")] for a in rows]
            title = "Корректирующие мероприятия"
        if p.get("format"):
            return C.export(db, cur, u, "control", title, head, body, p["format"]), None
        return {"headers": head, "rows": body, "kind": kind, "total": len(body)}, None

    # ---------------------------------------------------------------- M08: риски
    @reg("risk.card")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "view", r)
        attrs = r.get("attrs") or {}
        scales = risk_scales(db, cur)
        return {"risk": r, "score": r["p"] * r["i"],
                "zone": risk_zone(r["p"], r["i"], scales["thresholds"]),
                "attrs": attrs, "measures": r.get("measures") or [],
                "residual": r.get("residual"), "events": r.get("events") or [],
                "history": r.get("history") or [], "links": r.get("links") or [],
                "deviations": [d for d in C.list_visible(db, cur, u, "deviation") if r["id"] in (d.get("risks") or [])],
                "reviewLate": bool(r.get("review") and r["review"] < today() and r["status"] != "Закрыт")}, None

    @reg("risk.attrs")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "edit", r)
        allowed = ("cause", "consequence", "trigger", "source", "affectedTasks", "affectedStages", "costImpact",
                   "scheduleImpact", "qualityImpact", "detectMethod", "responsePlan", "acceptanceCriteria",
                   "reviewer", "notifyRoles", "tags")
        attrs = dict(r.get("attrs") or {})
        data = p.get("data") or {}
        if not isinstance(data, dict):
            E("Поля карточки риска должны быть объектом")
        for k, v in data.items():
            if k not in allowed:
                E("Неизвестное поле карточки риска: %s" % k, "BAD_FIELD")
            attrs[k] = [str(x)[:80] for x in v][:50] if isinstance(v, list) else str(v)[:2000]
        before = r.get("attrs") or {}
        r["attrs"] = attrs
        db.save_ent(cur, "risk", r)
        C.audit(db, cur, u, "risks", "Карточка риска изменена", "Риск", r["id"],
                {"before": before, "after": attrs}, cat="AUDIT")
        return r, C.msg("Карточка риска сохранена", r["code"])

    @reg("risk.matrix")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "risks", "view")
        policy = g["access_policy"](db, cur, u)
        rows = [r for r in db.all_ent(cur, "risk") if g["object_visible"](db, cur, u, "risk", r, policy)]
        if p.get("projectId"):
            rows = [r for r in rows if r.get("projectId") == p["projectId"]]
        scales = risk_scales(db, cur)
        th = scales["thresholds"]
        cells = {(pp, ii): [] for pp in range(1, 6) for ii in range(1, 6)}
        for r in rows:
            if r["status"] == "Закрыт" and not p.get("includeClosed"):
                continue
            cells[(r["p"], r["i"])].append({"id": r["id"], "code": r["code"], "title": r["title"],
                                            "status": r["status"], "score": r["p"] * r["i"], "owner": r.get("owner")})
        return {"cells": [{"p": pp, "i": ii, "zone": risk_zone(pp, ii, th), "items": cells[(pp, ii)],
                           "count": len(cells[(pp, ii)])} for pp in range(1, 6) for ii in range(1, 6)],
                "total": sum(len(v) for v in cells.values()),
                "zones": {z: sum(len(cells[(pp, ii)]) for pp in range(1, 6) for ii in range(1, 6)
                                 if risk_zone(pp, ii, th) == z)
                          for z in scales["zones"]},
                "thresholds": th, "scales": scales, "ts": now()}, None

    @reg("risk.heat")
    def h(db, cur, u, p):
        """Тепловая карта рисков: ячейки P×I, зоны, бюджет риска и динамика.

        В отличие от `risk.matrix` (только счётчики), здесь по каждой ячейке отдаётся
        состав рисков для drill-down, остаточная оценка после мероприятий, бюджет риска
        (сумма баллов) и динамика по месяцам. Расчёт только читает данные.
        """
        C.guard(db, cur, u, "risks", "view")
        policy = g["access_policy"](db, cur, u)
        rows = [r for r in db.all_ent(cur, "risk") if g["object_visible"](db, cur, u, "risk", r, policy)]
        if p.get("projectId"):
            if not g["project_visible"](db, cur, u, p["projectId"]):
                E("Проект недоступен вашей роли", "FORBIDDEN", 403)
            rows = [r for r in rows if r.get("projectId") == p["projectId"]]
        scales = risk_scales(db, cur)
        th = scales["thresholds"]
        day = today()
        include_closed = bool(p.get("includeClosed"))

        def residual_score(r):
            res = r.get("residual") or {}
            if not res.get("p") or not res.get("i"):
                return None
            return int(res["p"]) * int(res["i"])

        def item(r):
            return {"id": r["id"], "code": r["code"], "title": r["title"],
                    "projectId": r.get("projectId"), "owner": r.get("owner"),
                    "p": r["p"], "i": r["i"], "score": r["p"] * r["i"],
                    "zone": risk_zone(r["p"], r["i"], th),
                    "residualScore": residual_score(r), "status": r["status"],
                    "review": r.get("review") or "",
                    "reviewLate": bool(r.get("review") and r["review"] < day and r["status"] != "Закрыт"),
                    "measures": len(r.get("measures") or []),
                    "measuresDone": len([m for m in (r.get("measures") or []) if m.get("done")])}

        live = [r for r in rows if include_closed or r["status"] != "Закрыт"]
        cells = []
        for pp in range(1, 6):
            for ii in range(1, 6):
                items = [item(r) for r in live if r["p"] == pp and r["i"] == ii]
                items.sort(key=lambda x: (-x["score"], x["code"]))
                cells.append({"p": pp, "i": ii, "zone": risk_zone(pp, ii, th), "score": pp * ii,
                              "count": len(items), "items": items,
                              "budget": sum(x["score"] for x in items),
                              "residualBudget": sum(x["residualScore"] for x in items if x["residualScore"])})
        zones = {}
        for z in scales["zones"]:
            zc = [c for c in cells if c["zone"] == z]
            zones[z] = {"count": sum(c["count"] for c in zc), "cells": len([c for c in zc if c["count"]]),
                        "budget": sum(c["budget"] for c in zc),
                        "residualBudget": sum(c["residualBudget"] for c in zc)}
        total = sum(c["count"] for c in cells)
        measured = [r for r in live if residual_score(r) is not None]
        trend = []
        this_month = parseD(day).replace(day=1)
        for back in range(5, -1, -1):
            first = this_month
            for _ in range(back):
                first = (first - datetime.timedelta(days=1)).replace(day=1)
            nxt = (first + datetime.timedelta(days=32)).replace(day=1)
            key = dISO(first)[:7]
            opened = closed = realized = 0
            for r in rows:
                created = _risk_date(r)
                if created and first <= parseD(created) < nxt:
                    opened += 1
                if r.get("closedAt") and first <= datetime.datetime.fromtimestamp(r["closedAt"] / 1000).date() < nxt:
                    closed += 1
                if r.get("realizedAt") and first <= datetime.datetime.fromtimestamp(r["realizedAt"] / 1000).date() < nxt:
                    realized += 1
            trend.append({"month": key, "opened": opened, "closed": closed, "realized": realized})
        top = sorted([item(r) for r in live], key=lambda x: (-x["score"], x["code"]))[:6]
        return {"cells": cells, "zones": zones, "total": total,
                "totals": {"open": sum(1 for r in live if r["status"] not in ("Закрыт", "Реализовался")),
                           "closed": sum(1 for r in rows if r["status"] == "Закрыт"),
                           "realized": sum(1 for r in rows if r["status"] == "Реализовался"),
                           "lateReview": len([1 for r in live if r.get("review") and r["review"] < day
                                              and r["status"] != "Закрыт"]),
                           "budget": sum(c["budget"] for c in cells),
                           "residualBudget": sum(c["residualBudget"] for c in cells),
                           "measured": len(measured),
                           "reduced": len([r for r in measured if residual_score(r) < r["p"] * r["i"]])},
                "trend": trend, "top": top, "scales": scales, "thresholds": th,
                "projectId": p.get("projectId"), "ts": now()}, None

    @reg("risk.rights")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "risks", "view")
        roles = db.settings(cur)["perms"]
        return {"roles": {role: {"ops": pm.get("risks", [])} for role, pm in roles.items()},
                "my": C.perms(db, cur, u).get("risks", []),
                "note": "Права проверяются ядром на каждую операцию; матрица настраивается в M14"}, None

    @reg("risk.accept")
    def h(db, cur, u, p):
        """Приёмка закрытия риска: мероприятия выполнены, остаточный риск оценён."""
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "approve", r)
        measures = r.get("measures") or []
        unfinished = [m.get("title", m.get("id")) for m in measures if not m.get("done")]
        if unfinished and not p.get("force"):
            E("Не выполнены мероприятия по риску: %s" % ", ".join(str(x) for x in unfinished[:5]),
              "MEASURES_PENDING", 400, "Приёмка риска")
        if not r.get("residual") and not p.get("force"):
            E("Не оценён остаточный риск — приёмка закрытия невозможна", "NEED_RESIDUAL")
        attrs = dict(r.get("attrs") or {})
        attrs["acceptance"] = {"acceptedBy": u["id"], "acceptedAt": now(),
                               "comment": C.s(p, "comment", maxlen=2000),
                               "criteria": attrs.get("acceptanceCriteria", "")}
        r["attrs"] = attrs
        r["status"] = "Закрыт"
        db.save_ent(cur, "risk", r)
        C.audit(db, cur, u, "risks", "Закрытие риска принято", "Риск", r["id"],
                {"code": r["code"], "measures": len(measures)})
        return r, C.msg("Риск закрыт", "Приёмка зафиксирована в карточке")

    @reg("risk.links")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "edit", r)
        links = list(r.get("links") or [])
        if p.get("op", "add") == "remove":
            links = [x for x in links if not (x["kind"] == p.get("kind") and x["id"] == p.get("targetId"))]
        else:
            kind = p.get("kind")
            if kind not in ("task", "doc", "calc", "deviation", "controlPoint", "resource"):
                E("Тип связи риска: task/doc/calc/deviation/controlPoint/resource")
            target = C.s(p, "targetId", required=True, label="Объект связи")
            if kind in ("deviation", "controlPoint", "resource"):
                C.readable(db, cur, u, kind, target)
            else:
                g["get_req"](db, cur, kind, target)
            if not any(x["kind"] == kind and x["id"] == target for x in links):
                links.append({"kind": kind, "id": target, "ts": now(), "by": u["id"]})
        r["links"] = links
        db.save_ent(cur, "risk", r)
        C.audit(db, cur, u, "risks", "Связи риска изменены", "Риск", r["id"], {"count": len(links)})
        return r, C.msg("Связи риска сохранены")

    # ------------------------------------------------- M08: справочники, шкалы, реестр
    def risks_visible(db, cur, u, p=None):
        policy = g["access_policy"](db, cur, u)
        rows = [r for r in db.all_ent(cur, "risk") if g["object_visible"](db, cur, u, "risk", r, policy)]
        p = p or {}
        if not p.get("includeArchived"):
            rows = [r for r in rows if r.get("status") != "Архивный"]
        for k in ("projectId", "cat", "status", "owner", "strategy"):
            if p.get(k):
                rows = [r for r in rows if r.get(k) == p[k]]
        if p.get("text"):
            rows = [r for r in rows if str(p["text"]).lower() in (r["title"] + r["code"]).lower()]
        return rows

    @reg("risk.catalog")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "risks", "view")
        s = db.settings(cur) or {}
        return {"categories": (s.get("dicts") or {}).get("riskCats", []),
                "strategies": RISK_STRATEGIES, "statuses": RISK_STATUS,
                "transitions": RISK_TRANS, "scales": risk_scales(db, cur),
                "note": "Категории настраиваются справочником M14, шкалы — операцией risk.scales.set"}, None

    @reg("risk.scales.set")
    def h(db, cur, u, p):
        """Настройка шкал и порогов зон риска (AC-M08-06)."""
        C.guard(db, cur, u, "admin", "edit")
        s = db.settings(cur) or {}
        cur_sc = risk_scales(db, cur)
        th = dict(cur_sc["thresholds"])
        for k in ("low", "medium", "high"):
            if k in p:
                th[k] = C.i(p, k, lo=1, hi=25, label="Порог зоны " + k)
        if not (th["low"] < th["medium"] < th["high"] <= 25):
            E("Пороги зон должны возрастать: низкий < средний < высокий ≤ 25")
        data = {"low": th["low"], "medium": th["medium"], "high": th["high"]}
        for k, n in (("pLabels", 5), ("iLabels", 5)):
            if k in p:
                vals = [str(x)[:100] for x in C.lst(p, k, maxlen=n, label="Шкала " + k)]
                if len(vals) != n:
                    E("Шкала должна содержать %d наименований" % n)
                data[k] = vals
        before = s.get("riskScales")
        s["riskScales"] = data
        db.save_settings(cur, s)
        C.audit(db, cur, u, "risks", "Шкалы риска изменены", "Настройка", "riskScales",
                {"before": before, "after": data}, cat="AUDIT")
        return risk_scales(db, cur), C.msg("Шкалы риска сохранены")

    @reg("risk.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "risks", "view")
        th = risk_scales(db, cur)["thresholds"]
        rows = risks_visible(db, cur, u, p)
        out = [dict(r, score=r["p"] * r["i"], zone=risk_zone(r["p"], r["i"], th),
                    reviewLate=bool(r.get("review") and r["review"] < today() and r["status"] != "Закрыт"))
               for r in rows]
        if p.get("zone"):
            out = [r for r in out if r["zone"] == p["zone"]]
        if p.get("level"):
            lo, hi = {"Низкий": (1, th["low"]), "Средний": (th["low"] + 1, th["medium"]),
                      "Высокий": (th["medium"] + 1, th["high"]), "Критический": (th["high"] + 1, 25)}.get(p["level"], (1, 25))
            out = [r for r in out if lo <= r["score"] <= hi]
        if p.get("late"):
            out = [r for r in out if r["reviewLate"]]
        return {"items": out, "total": len(out),
                "byZone": {z: sum(1 for r in out if r["zone"] == z) for z in ("Низкий", "Средний", "Высокий", "Критический")},
                "byCat": {c: sum(1 for r in out if r["cat"] == c) for c in sorted({r["cat"] for r in out})},
                "late": sum(1 for r in out if r["reviewLate"]), "ts": now()}, None

    @reg("risk.status")
    def h(db, cur, u, p):
        """Смена статуса риска по допустимым переходам (AC-M08-09)."""
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "edit", r)
        to = C.s(p, "to", required=True, maxlen=40, label="Новый статус")
        if to not in RISK_STATUS:
            E("Статус риска: %s" % ", ".join(RISK_STATUS))
        allowed = RISK_TRANS.get(r["status"], [])
        if to not in allowed:
            E("Переход «%s» → «%s» не допускается (разрешено: %s)" % (r["status"], to, ", ".join(allowed) or "—"),
              "BAD_TRANSITION")
        if to == "Закрыт":
            reason = C.s(p, "reason", required=True, maxlen=1000, label="Основание закрытия")
            unfinished = [m["title"] for m in (r.get("measures") or []) if not m.get("done")]
            if unfinished and not p.get("force"):
                E("Не выполнены мероприятия по риску: %s" % ", ".join(unfinished[:5]), "MEASURES_PENDING")
            if not r.get("residual") and not p.get("force"):
                E("Не оценён остаточный риск — закрытие невозможно", "NEED_RESIDUAL")
            r["closeReason"] = reason
            r["closedAt"] = now()
            r["closedBy"] = u["id"]
        r["status"] = to
        r.setdefault("history", []).append({"ts": now(), "by": u["id"], "status": to,
                                            "reason": C.s(p, "reason", maxlen=1000)})
        db.save_ent(cur, "risk", r)
        C.audit(db, cur, u, "risks", "Статус риска: " + to.lower(), "Риск", r["id"], {"code": r["code"]})
        return r, C.msg("Риск: " + to.lower())

    @reg("risk.reopen")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "edit", r)
        if r["status"] not in ("Закрыт", "Архивный"):
            E("Повторно открывается закрытый или архивный риск")
        reason = C.s(p, "reason", required=True, maxlen=1000, label="Основание повторного открытия")
        before = r["status"]
        r["status"] = "В обработке"
        r["reopenedAt"] = now()
        r["reopenReason"] = reason
        r.setdefault("history", []).append({"ts": now(), "by": u["id"], "status": "В обработке",
                                            "reason": reason, "reopenFrom": before})
        db.save_ent(cur, "risk", r)
        C.audit(db, cur, u, "risks", "Риск открыт повторно", "Риск", r["id"],
                {"code": r["code"], "reason": reason}, level="warning")
        return r, C.msg("Риск открыт повторно", "История оценок сохранена")

    @reg("risk.archive")
    def h(db, cur, u, p):
        """Архивирование риска: запись и история сохраняются (AC-M08-23)."""
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "approve", r)
        if r["status"] != "Закрыт":
            E("Архивируется закрытый риск (текущий статус: %s)" % r["status"], "BAD_STATE")
        r["status"] = "Архивный"
        r["archivedAt"] = now()
        r["archivedBy"] = u["id"]
        r["archivedFrom"] = "Закрыт"
        r.setdefault("history", []).append({"ts": now(), "by": u["id"], "status": "Архивный"})
        db.save_ent(cur, "risk", r)
        C.audit(db, cur, u, "risks", "Риск архивирован", "Риск", r["id"], {"code": r["code"]}, cat="AUDIT")
        return r, C.msg("Риск архивирован", "История и оценки сохранены")

    @reg("risk.history")
    def h(db, cur, u, p):
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "view", r)
        return {"id": r["id"], "history": r.get("history") or [], "events": r.get("events") or [],
                "measures": r.get("measures") or [], "residual": r.get("residual"),
                "status": r["status"]}, None

    @reg("risk.compare")
    def h(db, cur, u, p):
        """Сравнение исходной, текущей и остаточной оценок (TP-M08-17/18)."""
        r = g["get_req"](db, cur, "risk", C.s(p, "id", required=True, label="Риск"))
        C.guard(db, cur, u, "risks", "view", r)
        th = risk_scales(db, cur)["thresholds"]
        hist = [x for x in (r.get("history") or []) if x.get("p") and x.get("i")]
        first = hist[0] if hist else {"p": r["p"], "i": r["i"]}
        res = r.get("residual") or {}
        def item(x):
            return {"p": x.get("p"), "i": x.get("i"), "score": (x.get("p") or 0) * (x.get("i") or 0),
                    "zone": risk_zone(x.get("p") or 0, x.get("i") or 0, th)}
        a, b, c = item(first), item(r), item(res) if res else None
        return {"id": r["id"], "initial": a, "current": b, "residual": c,
                "deltaCurrent": b["score"] - a["score"],
                "deltaResidual": (c["score"] - b["score"]) if c else None,
                "reduced": bool(c and c["score"] < b["score"]),
                "assessments": len(hist)}, None

    @reg("risk.duplicates")
    def h(db, cur, u, p):
        """Поиск вероятных дублей по проекту, категории и нормализованному наименованию."""
        C.guard(db, cur, u, "risks", "view")
        rows = risks_visible(db, cur, u, p)
        def norm(s_):
            return "".join(ch for ch in str(s_).lower() if ch.isalnum())[:120]
        groups = {}
        for r in rows:
            groups.setdefault((r.get("projectId"), r.get("cat"), norm(r["title"])), []).append(r)
        out = [{"key": "%s|%s|%s" % k, "project": k[0], "cat": k[1],
                "items": [{"id": x["id"], "code": x["code"], "title": x["title"], "status": x["status"]} for x in v]}
               for k, v in groups.items() if len(v) > 1]
        return {"groups": out, "total": len(out),
                "note": "Дубли выявляются по проекту, категории и совпадению наименования"}, None

    @reg("risk.overdue")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "risks", "view")
        rows = risks_visible(db, cur, u, p)
        review = [{"id": r["id"], "code": r["code"], "title": r["title"], "review": r["review"],
                   "owner": r.get("owner"), "days": diffD(today(), r["review"])}
                  for r in rows if r.get("review") and r["review"] < today() and r["status"] not in ("Закрыт",)]
        measures = []
        for r in rows:
            for m in r.get("measures") or []:
                if not m.get("done") and m.get("due") and m["due"] < today():
                    measures.append({"riskId": r["id"], "code": r["code"], "measureId": m["id"],
                                     "title": m["title"], "assignee": m.get("assignee"),
                                     "due": m["due"], "days": diffD(today(), m["due"])})
        return {"review": review, "measures": measures,
                "total": len(review) + len(measures)}, None

    @reg("risk.notify")
    def h(db, cur, u, p):
        """Уведомления владельцам рисков с просроченным пересмотром (AC-M08-17)."""
        C.guard(db, cur, u, "risks", "edit")
        data, _ = core["risk.overdue"](db, cur, u, p)
        sent = 0
        for x in data["review"]:
            if C.notify(db, cur, x["owner"], "risk.review", "Наступил срок пересмотра риска",
                        "%s · просрочка %d дн" % (x["title"], x["days"]), "Риск", x["id"],
                        dedupe="risk.review:%s:%s" % (x["id"], today())):
                sent += 1
        C.audit(db, cur, u, "risks", "Уведомления о пересмотре рисков", "Риск", "", {"sent": sent})
        return {"sent": sent, "review": len(data["review"])}, C.msg("Уведомления направлены", "Адресатов: %d" % sent)

    @reg("risk.integrity")
    def h(db, cur, u, p):
        """Проверка целостности связей риска (TP-M08-29)."""
        C.guard(db, cur, u, "risks", "view")
        bad = []
        for r in risks_visible(db, cur, u, {"includeArchived": True}):
            for l in r.get("links") or []:
                if not isinstance(l, dict):
                    bad.append({"riskId": r["id"], "link": l, "issue": "Некорректный формат связи"})
                    continue
                kind, tid = l.get("kind"), l.get("id")
                obj = (C.find(db, cur, kind, tid) if kind in ("deviation", "controlPoint", "resource")
                       else db.get_ent(cur, kind, tid))
                if not obj:
                    bad.append({"riskId": r["id"], "code": r["code"], "kind": kind, "id": tid,
                                "issue": "Объект связи не существует"})
            if r.get("projectId") and not db.get_ent(cur, "project", r["projectId"]):
                bad.append({"riskId": r["id"], "code": r["code"], "issue": "Проект риска не существует"})
        return {"issues": bad, "total": len(bad), "checked": len(risks_visible(db, cur, u, {"includeArchived": True}))}, None

    @reg("risk.report")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "risks", "view")
        th = risk_scales(db, cur)["thresholds"]
        rows = risks_visible(db, cur, u, p)
        head = ["Код", "Риск", "Проект", "Категория", "P", "I", "Балл", "Зона", "Стратегия",
                "Владелец", "Статус", "Пересмотр", "Остаточный балл"]
        body = [[r["code"], r["title"], r.get("projectId"), r["cat"], r["p"], r["i"], r["p"] * r["i"],
                 risk_zone(r["p"], r["i"], th), r["strategy"], r.get("owner"), r["status"], r.get("review"),
                 (r.get("residual") or {}).get("p", 0) * (r.get("residual") or {}).get("i", 0)] for r in rows]
        if p.get("format"):
            return C.export(db, cur, u, "risks", "Реестр рисков", head, body, p["format"]), None
        return {"headers": head, "rows": body, "total": len(body),
                "zones": {z: sum(1 for r in rows if risk_zone(r["p"], r["i"], th) == z)
                          for z in ("Низкий", "Средний", "Высокий", "Критический")}}, None

    @reg("ctl.integrity")
    def h(db, cur, u, p):
        """Целостность связей M07: объект отклонения, мероприятие, документы КТ (TP-M07-36)."""
        C.guard(db, cur, u, "control", "view")
        bad = []
        for d in C.list_visible(db, cur, u, "deviation"):
            oid, src = d.get("objectId"), d.get("source")
            if oid:
                obj = (C.find(db, cur, "resource", oid) if src == "M05" else
                       C.find(db, cur, "controlPoint", oid) if src == "M07" else
                       db.get_ent(cur, "risk" if src == "M08" else "project" if src == "M06" else "task", oid))
                if not obj:
                    bad.append({"entity": "deviation", "id": d["id"], "code": d["code"],
                                "issue": "Объект отклонения не существует", "target": oid})
            for rid in d.get("risks") or []:
                if not db.get_ent(cur, "risk", rid):
                    bad.append({"entity": "deviation", "id": d["id"], "issue": "Риск связи не существует", "target": rid})
        for a in C.list_visible(db, cur, u, "corrAction"):
            if a.get("deviationId") and not C.find(db, cur, "deviation", a["deviationId"]):
                bad.append({"entity": "corrAction", "id": a["id"], "code": a["code"],
                            "issue": "Отклонение мероприятия не существует", "target": a["deviationId"]})
            if a.get("taskId") and not db.get_ent(cur, "task", a["taskId"]):
                bad.append({"entity": "corrAction", "id": a["id"], "issue": "Задача мероприятия не существует",
                            "target": a["taskId"]})
        for c in C.list_visible(db, cur, u, "controlPoint"):
            for did in c.get("documents") or []:
                if not db.get_ent(cur, "doc", did):
                    bad.append({"entity": "controlPoint", "id": c["id"], "code": c["code"],
                                "issue": "Документ контрольной точки не существует", "target": did})
        return {"issues": bad, "total": len(bad)}, None


def risk_scales(db, cur):
    s = (db.settings(cur) or {}).get("riskScales") or {}
    th = dict(DEFAULT_SCALES)
    th.update({k: int(s.get(k, v)) for k, v in DEFAULT_SCALES.items()})
    return {"thresholds": th,
            "p": s.get("pLabels") or ["Маловероятно", "Маловероятный", "Возможный", "Вероятный", "Почти достоверный"],
            "i": s.get("iLabels") or ["Незначительное", "Малое", "Умеренное", "Значительное", "Критическое"],
            "zones": ["Низкий", "Средний", "Высокий", "Критический"]}


def _risk_date(r):
    """Дата регистрации риска: первая запись истории или метка создания."""
    hist = r.get("history") or []
    ts = (hist[0].get("ts") if hist else None) or r.get("createdAt") or r.get("ts")
    if not ts:
        return ""
    if isinstance(ts, str):
        return ts[:10]
    try:
        return datetime.datetime.fromtimestamp(float(ts) / 1000).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return ""


def risk_zone(p, i, th=None):
    th = th or DEFAULT_SCALES
    score = p * i
    return ("Низкий" if score <= th["low"] else
            ("Средний" if score <= th["medium"] else ("Высокий" if score <= th["high"] else "Критический")))


@C.collections
def ctrl_collections(db, cur, u):
    if "view" not in C.perms(db, cur, u).get("control", []):
        return {"controlPoints": [], "deviations": [], "corrActions": []}
    return {"controlPoints": C.list_visible(db, cur, u, "controlPoint"),
            "deviations": C.list_visible(db, cur, u, "deviation"),
            "corrActions": C.list_visible(db, cur, u, "corrAction")}
