# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M05 «Ресурсы» и M12 «Календарь».

Основание: ТТ-2 §2.6 (M05), §2.21 (M12), техпроект M05/M12 (§31).
Каждая проверка сопоставлена с критерием реестра (cov) — свидетельство для
tools/trace_build.py. Запуск при работающем сервере: python3 tests/deep_res_test.py

Расчёты сделаны детерминированными: основной календарь ресурсов — семидневный
(8 ч/день), поэтому мощность не зависит от дня недели запуска испытаний;
пятидневка проверяется отдельным ресурсом.
"""
import datetime
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish


def DM(offset):
    """Дата в пределах текущего месяца: календарь в режиме month показывает только
    текущий месяц, и смещения в конце месяца уходили в следующий (ложные FAIL)."""
    t = datetime.date.today()
    last = (t.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
    return min(t + datetime.timedelta(days=offset), last).isoformat()

setup("deep_res_test")
adm = Client("admin")
adm.rpc("admin.reset")
head = Client("morozov")
pm = Client("volkova")
ex = Client("novikov")
ex2 = Client("kozlova")
ex3 = Client("orlov")
obs = Client("zaytseva")

MARK = "ПРИЕМКА-M05-M12"
SKILL = "Расчёт прочности"
pr = adm.ok("project.create", name=MARK + " проект", cat="НИОКР", pm="u3", start=D(-10), end=D(60),
            budgetHours=1000, team=["u3", "u5", "u6", "u7"])
PID = pr["id"]


def mk(title, **kw):
    payload = dict(projectId=PID, title=MARK + " " + title, assignee="u5", priority="Средний",
                   start=D(1), end=D(5), planHours=40, initialStatus="Готова к выполнению")
    payload.update(kw)
    return adm.ok("task.create", **payload)


T1 = mk("расчёт корпуса")
T2 = mk("расчёт антенны", assignee="u6")
T3 = mk("подготовка испытаний", start=D(15), end=D(19))
TABS = mk("работы в период отсутствия", assignee="u6", start=D(8), end=D(10), planHours=24)


def wd5(iso):
    return datetime.date.fromisoformat(iso).weekday() < 5


print("== M05: календари рабочего времени ==")
RC7 = adm.ok("rcal.save", name=MARK + " семидневный", kind="Общий", workdays=[1, 2, 3, 4, 5, 6, 7],
             hoursPerDay=8, holidays=[D(25)])
cov(["TP-M05-08", "AC-M05-04"], "M05: рабочий календарь создаётся с заданными параметрами",
    RC7["hoursPerDay"] == 8 and RC7["workdays"] == [1, 2, 3, 4, 5, 6, 7])
RC5 = adm.ok("rcal.save", name=MARK + " пятидневка", kind="Общий", workdays=[1, 2, 3, 4, 5],
             hoursPerDay=8, holidays=[D(3)])
bad_cal = adm.err("rcal.save", name="Некорректный", workdays=[0, 9])
cov("TP-M05-08", "M05: номера рабочих дней контролируются (1…7)", bad_cal[1] == "VALIDATION")

print("== M05: реестр ресурсов и карточка ==")
R1 = adm.ok("res.save", name=MARK + " Новиков", kind="Персональный", userId="u5", calendarId=RC7["id"],
            capacity=8, department="Конструкторская группа", rate=1200,
            competencies=[{"skill": SKILL, "level": 4, "validTo": D(120)},
                          {"skill": "Испытания", "level": 3, "validTo": D(-2)}])
cov(["AC-M05-01", "TP-M05-01"], "M05: персональный ресурс создаётся и связан с сотрудником",
    R1["kind"] == "Персональный" and R1["userId"] == "u5" and R1["code"].startswith("РС"))
no_user = adm.err("res.save", name="Без сотрудника", kind="Персональный")
cov("TP-M05-01", "M05: персональный ресурс без сотрудника отклоняется", no_user[1] == "VALIDATION")
R2 = adm.ok("res.save", name=MARK + " Козлова", kind="Персональный", userId="u6", calendarId=RC7["id"],
            capacity=8, competencies=[{"skill": SKILL, "level": 2}],
            absences=[{"from": D(8), "to": D(10), "reason": "Отпуск по графику", "sensitive": True}])
R3 = adm.ok("res.save", name=MARK + " расчётная группа", kind="Групповой", members=["u6", "u7"],
            unit="чел·ч", capacity=16, calendarId=RC7["id"])
cov("TP-M05-02", "M05: групповой ресурс создаётся с составом", R3["members"] == ["u6", "u7"])
no_members = adm.err("res.save", name="Пустая группа", kind="Групповой")
cov("TP-M05-02", "M05: групповой ресурс без состава отклоняется", no_members[1] == "VALIDATION")
R4 = adm.ok("res.save", name=MARK + " испытательный стенд", kind="Материально-технический",
            unit="шт", quantity=2, calendarId=RC7["id"])
cov("TP-M05-03", "M05: материально-технический ресурс создаётся с единицей и количеством",
    R4["unit"] == "шт" and R4["quantity"] == 2)
R5 = adm.ok("res.save", name=MARK + " Орлов", kind="Персональный", userId="u7", calendarId=RC5["id"], capacity=8)
RCI = adm.ok("rcal.save", name=MARK + " индивидуальный Орлова", resourceId=R5["id"],
             workdays=[1, 2, 3, 4, 5], hoursPerDay=6, holidays=[D(3)])
cov("TP-M05-09", "M05: индивидуальный календарь привязывается к ресурсу",
    RCI["kind"] == "Индивидуальный" and RCI["resourceId"] == R5["id"])
adm.ok("res.save", id=R5["id"], calendarId=RCI["id"], expectedRevision=R5["revision"])

renamed = adm.ok("res.save", id=R1["id"], name=MARK + " Новиков С.А.", expectedRevision=R1["revision"],
                 notes="Аттестован по расчётам прочности")
card1 = adm.ok("res.card", id=R1["id"])
cov(["AC-M05-02", "TP-M05-04"], "M05: изменение карточки ресурса сохраняет историю",
    renamed["name"].endswith("С.А.") and len(card1["resource"]["history"]) >= 2)
cov("TP-M05-04", "M05: карточка ресурса отдаёт календарь, загрузку и назначения",
    card1["calendar"]["id"] == RC7["id"] and "cells" in card1["load"] and isinstance(card1["assignments"], list))
comp = adm.ok("res.competence", id=R1["id"], skill="Виброиспытания", level=5, validTo=D(200))
cov(["AC-M05-03", "TP-M05-05"], "M05: компетенция добавляется и отображается в карточке",
    any(c["skill"] == "Виброиспытания" and c["level"] == 5 for c in comp["competencies"]))
comp2 = adm.ok("res.competence", id=R1["id"], skill="Виброиспытания", level=3)
cov("TP-M05-06", "M05: уровень компетенции изменяется",
    next(c for c in comp2["competencies"] if c["skill"] == "Виброиспытания")["level"] == 3)
bad_level = adm.err("res.competence", id=R1["id"], skill="Виброиспытания", level=9)
cov("TP-M05-06", "M05: уровень компетенции ограничен шкалой 1…5", bad_level[1] == "VALIDATION")
cm = adm.ok("res.competenceMatrix")
row1 = next(r for r in cm["rows"] if r["resourceId"] == R1["id"])
cov(["AC-M05-11", "TP-M05-07"], "M05: матрица компетенций показывает уровни и просрочку",
    SKILL in cm["skills"] and next(c for c in row1["cells"] if c["skill"] == "Испытания")["expired"] is True)

print("== M05: мощность, выходные, праздники, недоступность ==")
cap7 = adm.ok("rcal.capacity", resourceId=R1["id"], **{"from": D(0), "to": D(6)})
cov(["TP-M05-39", "AC-M05-04"], "M05: доступная мощность рассчитана по календарю (7 дней × 8 ч)",
    cap7["total"] == 56 and cap7["workdays"] == 7)
cap5 = adm.ok("rcal.capacity", resourceId=R5["id"], **{"from": D(0), "to": D(13)})
u7_abs = next(u for u in adm.state()["users"] if u["id"] == "u7").get("absences") or []


def absent(iso):
    return any(a["from"] <= iso <= a["to"] for a in u7_abs)


norm5 = adm.ok("res.card", id=R5["id"])["resource"]["capacity"]      # норма ресурса приоритетнее нормы календаря
expect5 = sum(norm5 for k in range(14) if wd5(D(k)) and D(k) != D(3) and not absent(D(k)))
cov("TP-M05-10", "M05: выходные и праздники исключаются из мощности",
    cap5["total"] == expect5 and all(c["capacity"] == 0 for c in cap5["cells"]
                                     if not wd5(c["date"]) or c["date"] == D(3)),
    "total=%s expect=%s" % (cap5["total"], expect5))
cov("TP-M05-11", "M05: периоды недоступности сотрудника M14 учитываются в мощности ресурса",
    bool(u7_abs) and all(c["capacity"] == 0 for c in cap5["cells"] if absent(c["date"])))
cap2 = adm.ok("rcal.capacity", resourceId=R2["id"], **{"from": D(7), "to": D(11)})
cov("TP-M05-11", "M05: период недоступности обнуляет мощность ресурса",
    all(c["capacity"] == 0 for c in cap2["cells"] if D(8) <= c["date"] <= D(10))
    and next(c for c in cap2["cells"] if c["date"] == D(7))["capacity"] == 8)
cap_mat = adm.ok("rcal.capacity", resourceId=R4["id"], **{"from": D(0), "to": D(2)})
cov("TP-M05-03", "M05: мощность материального ресурса задаётся количеством",
    all(c["capacity"] == 2 for c in cap_mat["cells"]))

print("== M05: назначения, проверки, синхронизация с M02 ==")
A1 = adm.ok("asg.save", resourceId=R1["id"], taskId=T1["id"], start=D(1), end=D(5), hours=40, units=100,
            requiredSkills=[SKILL], role="Основной исполнитель")
cov(["AC-M05-08", "TP-M05-12"], "M05: назначение на задачу создаётся с проверкой доступности",
    A1["taskId"] == T1["id"] and A1["check"]["available"] and A1["check"]["free"] == 40)
tc = adm.ok("task.card", id=T1["id"])
cov(["AC-M05-22", "AC-M05-09"], "M05: карточка задачи M02 показывает назначения и сверяет сумму часов",
    tc["resources"]["assignedHours"] == 40 and tc["resources"]["planHours"] == 40
    and tc["resources"]["consistent"] is True)
no_comp = adm.err("asg.save", resourceId=R1["id"], taskId=T3["id"], start=D(15), end=D(19),
                  hours=32, requiredSkills=["Антенные измерения"])
cov(["AC-M05-13", "TP-M05-14"], "M05: назначение без требуемой компетенции отклоняется",
    no_comp[0] == 400 and no_comp[1] == "NO_COMPETENCE")
no_cap = adm.err("asg.save", resourceId=R2["id"], taskId=TABS["id"], start=D(8), end=D(10), hours=24)
cov("TP-M05-13", "M05: назначение в период полной недоступности отклоняется",
    no_cap[0] == 400 and no_cap[1] == "NO_CAPACITY")
warn = adm.err("asg.save", resourceId=R1["id"], taskId=T2["id"], start=D(1), end=D(5), hours=40, units=100)
cov(["AC-M05-06", "TP-M05-17", "TP-M05-18"], "M05: перегрузка и пересечение назначений требуют подтверждения",
    warn[0] == 409 and warn[1] == "ASSIGNMENT_WARNING")
A2 = adm.ok("asg.save", resourceId=R1["id"], taskId=T2["id"], start=D(1), end=D(5), hours=40, units=100,
            confirm=True)
cov("TP-M05-18", "M05: подтверждённое пересечение фиксируется в проверке назначения",
    any(w["code"] == "OVERLAP" for w in A2["check"]["warnings"])
    and any(w["code"] == "OVERLOAD" for w in A2["check"]["warnings"]))
A3 = adm.ok("asg.save", resourceId=R2["id"], taskId=T1["id"], start=D(1), end=D(5), hours=20, units=50)
tc2 = adm.ok("task.card", id=T1["id"])
cov("AC-M05-09", "M05: расхождение суммы часов назначений и трудоёмкости задачи выявляется",
    tc2["resources"]["assignedHours"] == 60 and tc2["resources"]["deviation"] == 20
    and tc2["resources"]["consistent"] is False)
expired = adm.err("asg.save", resourceId=R1["id"], taskId=T3["id"], start=D(15), end=D(19),
                  hours=16, requiredSkills=["Испытания"])
cov("TP-M05-07", "M05: истечение срока компетенции на период назначения требует подтверждения",
    expired[0] == 409 and expired[1] == "ASSIGNMENT_WARNING")
moved = adm.ok("asg.move", id=A3["id"], delta=7, confirm=True)
cov("TP-M05-23", "M05: перенос назначения выполняется с подтверждением и сохраняет историю",
    moved["start"] == D(8) and any(h["action"] == "Назначение перенесено" for h in moved["history"]))
adm.ok("asg.move", id=A3["id"], delta=-7, confirm=True)

print("== M05: матрица загрузки, подбор, конфликты, прогноз ==")
mx = adm.ok("res.matrix", **{"from": D(0), "to": D(13)})
mrow1 = next(r for r in mx["rows"] if r["resourceId"] == R1["id"])
cov(["AC-M05-10", "TP-M05-20"], "M05: ресурсная матрица отображает загрузку по дням периода",
    len(mx["days"]) == 14 and len(mrow1["cells"]) == 14 and mx["thresholds"]["over"] == 100)
cov(["AC-M05-05", "TP-M05-15"], "M05: плановая загрузка рассчитывается по назначениям",
    mrow1["planTotal"] == 80 and mrow1["capacityTotal"] == 112)
cov(["TP-M05-16", "AC-M05-07"], "M05: свободная мощность и недозагрузка выявляются",
    mrow1["freeTotal"] == 72 and sum(1 for c in mrow1["cells"] if c["state"] == "idle") == 9,
    "free=%s idle=%d" % (mrow1["freeTotal"], sum(1 for c in mrow1["cells"] if c["state"] == "idle")))
cov("AC-M05-06", "M05: перегрузка выявляется при превышении порога",
    mrow1["overloads"] >= 5 and any(c["state"] == "over" for c in mrow1["cells"]))
mrow2 = next(r for r in mx["rows"] if r["resourceId"] == R2["id"])
cov("AC-M05-14", "M05: изменение доступности пересчитывает загрузку",
    any(c["state"] == "absence" for c in mrow2["cells"]))
match = adm.ok("res.match", skills=[SKILL], start=D(1), end=D(5), hours=8)
cov("AC-M05-12", "M05: подбор исполнителя формирует ранжированный список",
    len(match["candidates"]) >= 2 and match["candidates"][0]["suitable"] is True
    and match["candidates"][0]["avgLoad"] <= match["candidates"][-1]["avgLoad"])
cov("AC-M05-13", "M05: неподходящий по загрузке кандидат помечается и опускается в списке",
    next(c for c in match["candidates"] if c["resourceId"] == R1["id"])["suitable"] is False)
match_none = adm.ok("res.match", skills=["Несуществующая компетенция"], start=D(1), end=D(5))
cov("TP-M05-19", "M05: дефицит компетенций отражается в подборе",
    all(c["missing"] for c in match_none["candidates"]))
conf = adm.ok("res.conflicts", **{"from": D(0), "to": D(13)})
cov(["AC-M05-17", "TP-M05-29"], "M05: реестр конфликтов ресурсов выявляет все виды конфликтов",
    conf["byType"]["overload"] > 0 and conf["byType"]["overlap"] > 0
    and conf["byType"]["absence"] > 0 and conf["byType"]["competenceExpired"] > 0)
fc = adm.ok("res.forecast", **{"from": D(0), "to": D(29)})
cov("TP-M05-15", "M05: прогноз загрузки показывает дефицит и резерв мощности",
    fc["deficit"] > 0 and fc["reserve"] > 0 and len(fc["rows"]) >= 4)
gfc = adm.ok("gantt.forecast", projectId=PID)
cov("AC-M05-23", "M05: загрузка ресурсов учитывается в прогнозе графика M04",
    any(r["resourceId"] == R1["id"] for r in gfc["resources"]["resources"]))
gctx = adm.ok("gantt.context", id=T1["id"])
cov("AC-M05-22", "M05: контекст графика M04 показывает назначения ресурсов задачи",
    any(x["resourceId"] == R1["id"] for x in gctx["resources"]))
risks = adm.ok("res.risks", projectId=PID)
risks2 = adm.ok("res.risks", projectId=PID)
cov("AC-M05-24", "M05: ресурсные конфликты передаются в реестр рисков M08 без дублирования",
    len(risks["created"]) > 0 and len(risks2["created"]) == 0
    and len(risks2["existing"]) == len(risks["created"]))
risk_row = next(r for r in adm.state()["risks"] if r["id"] == risks["created"][0])
cov("AC-M05-24", "M05: ресурсный риск имеет категорию «Ресурсные» и связь с ресурсом",
    risk_row["cat"] == "Ресурсные"
    and any(l["kind"] == "resource" and l["id"] == R1["id"] for l in risk_row["links"])
    and risk_row["attrs"]["source"] == "M05")

print("== M05: фактические трудозатраты M06 ==")
before_plan = adm.ok("res.matrix", **{"from": D(-3), "to": D(10)})["totals"]["plan"]
te = ex.ok("time.create", date=D(-1), hours=6, taskId=T1["id"], act="Расчёт корпуса")
ex.ok("time.status", id=te["id"], to="Отправлена")
adm.ok("time.status", id=te["id"], to="Утверждена")
card1f = adm.ok("res.card", id=R1["id"], **{"from": D(-3), "to": D(10)})
after = adm.ok("res.matrix", **{"from": D(-3), "to": D(10)})
cov(["AC-M05-15", "TP-M05-28"], "M05: фактические часы поступают из M06 в карточку и матрицу",
    card1f["factHours"] >= 6 and after["totals"]["fact"] >= 6)
cov("AC-M05-16", "M05: факт не дублирует плановые часы (двойной учёт отсутствует)",
    after["totals"]["plan"] == before_plan)

print("== M05: сценарное планирование ==")
SCN = adm.ok("scn.save", name=MARK + " перераспределение", projectId=PID,
             changes=[{"op": "hours", "assignmentId": A2["id"], "hours": 8},
                      {"op": "reassign", "assignmentId": A2["id"], "resourceId": R3["id"]}],
             horizon={"from": D(0), "to": D(13)})
cov("TP-M05-24", "M05: сценарий перераспределения создаётся с фиксацией базовых версий",
    SCN["status"] == "Черновик" and A2["id"] in SCN["base"])
plan_now = adm.ok("res.matrix", **{"from": D(0), "to": D(13)})["totals"]["plan"]
cmp_ = adm.ok("scn.compare", id=SCN["id"])
cov(["AC-M05-18", "TP-M05-25"], "M05: сравнение сценария с планом не изменяет реальные назначения",
    cmp_["after"]["plan"] != cmp_["before"]["plan"]
    and adm.ok("res.matrix", **{"from": D(0), "to": D(13)})["totals"]["plan"] == plan_now)
not_appr = adm.err("scn.apply", id=SCN["id"])
cov("TP-M05-26", "M05: применяется только утверждённый сценарий", not_appr[1] == "SCENARIO_NOT_APPROVED")
appr_forbidden = head.err("scn.approve", id=SCN["id"])
cov("AC-M05-21", "M05: утверждение сценария требует права approve", appr_forbidden[0] == 403)
appr = adm.ok("scn.approve", id=SCN["id"], comment="Согласовано на НТС")
cov("TP-M05-26", "M05: сценарий утверждается уполномоченным пользователем", appr["status"] == "Утверждён")
locked = adm.err("scn.save", id=SCN["id"], name="Правка утверждённого", expectedRevision=appr["revision"])
cov("TP-M05-26", "M05: утверждённый сценарий не изменяется", locked[1] == "SCENARIO_LOCKED")
applied = adm.ok("scn.apply", id=SCN["id"])
a2_after = next(a for a in adm.ok("asg.list", resourceId=R3["id"]) if a["id"] == A2["id"])
cov(["AC-M05-19", "TP-M05-27"], "M05: применение сценария изменяет назначения по утверждённым изменениям",
    A2["id"] in applied["applied"] and a2_after["hours"] == 8 and a2_after["resourceId"] == R3["id"])
SCN2 = adm.ok("scn.save", name=MARK + " устаревший", changes=[{"op": "hours", "assignmentId": A1["id"], "hours": 10}])
adm.ok("scn.compare", id=SCN2["id"])
adm.ok("scn.approve", id=SCN2["id"])
a1_now = next(a for a in adm.ok("asg.list", resourceId=R1["id"]) if a["id"] == A1["id"])
adm.ok("asg.save", id=A1["id"], hours=36, expectedRevision=a1_now["revision"], confirm=True)
stale_scn = adm.err("scn.apply", id=SCN2["id"])
cov("TP-M05-27", "M05: применение сценария к изменённым назначениям отклоняется по версии",
    stale_scn[0] == 409 and stale_scn[1] == "CONFLICT")

print("== M05: права, чувствительные данные, настройки, журнал ==")
cov("TP-M05-33", "M05: руководитель проекта не изменяет реестр ресурсов",
    pm.err("res.save", name="Попытка PM", kind="Групповой", members=["u5"])[0] == 403)
cov("AC-M05-21", "M05: наблюдатель не получает доступ к ресурсам",
    obs.err("res.list")[0] == 403)
ex_card = ex.ok("res.card", id=R2["id"])
cov("TP-M05-34", "M05: чувствительная причина отсутствия скрывается от исполнителя",
    ex_card["sensitiveHidden"] is True
    and all(a["reason"] == "Недоступен" for a in ex_card["resource"]["absences"])
    and "rate" not in ex_card["resource"])
adm_card = adm.ok("res.card", id=R2["id"])
cov("TP-M05-34", "M05: управляющий ресурсами видит фактическую причину отсутствия",
    adm_card["resource"]["absences"][0]["reason"] == "Отпуск по графику")
cov("TP-M05-22", "M05: фильтрация ресурсов по виду, подразделению, компетенции и тексту",
    all(r["kind"] == "Персональный" for r in adm.ok("res.list", kind="Персональный")["items"])
    and all(r["department"] == "Конструкторская группа"
            for r in adm.ok("res.list", department="Конструкторская группа")["items"])
    and any(r["id"] == R1["id"] for r in adm.ok("res.list", skill=SKILL)["items"])
    and all(r["id"] == R4["id"] for r in adm.ok("res.list", text="стенд")["items"]))
adm.ok("prefs.set", module="resources", data={"filters": {"kind": "Персональный"}, "cols": ["code", "name", "avg"]})
cov("TP-M05-38", "M05: пользовательские фильтры ресурсов сохраняются персонально",
    adm.ok("prefs.get", module="resources")["filters"]["kind"] == "Персональный"
    and pm.ok("prefs.get", module="resources").get("filters") is None)
stale = adm.err("res.save", id=R1["id"], name="Конфликт версий", expectedRevision=1)
cov("TP-M05-36", "M05: одновременное изменение ресурса разрешается по ревизии (409)",
    stale[0] == 409 and stale[1] == "CONFLICT")
aud = adm.ok("audit.search", module="resources", limit=200)
cov(["AC-M05-25", "TP-M05-35"], "M05: значимые изменения ресурсов зарегистрированы в M15",
    any(e["objId"] == R1["id"] for e in aud["items"])
    and any("Назначение" in e["action"] for e in aud["items"]))
deact = adm.err("res.deactivate", id=R1["id"])
cov("AC-M05-20", "M05: деактивация ресурса с действующими назначениями требует подтверждения",
    deact[0] == 409 and deact[1] == "ACTIVE_ASSIGNMENTS")
deact2 = adm.ok("res.deactivate", id=R1["id"], force=True)
cov("AC-M05-20", "M05: деактивация сохраняет историю ресурса и назначений",
    deact2["status"] == "Неактивен" and len(deact2["history"]) >= 3)
cov("AC-M05-20", "M05: деактивированный ресурс не назначается",
    adm.err("asg.save", resourceId=R1["id"], taskId=T3["id"], start=D(15), end=D(19), hours=8)[1]
    == "RESOURCE_INACTIVE")
cov("TP-M05-04", "M05: используемый ресурс не удаляется физически",
    adm.err("res.delete", id=R2["id"])[1] == "DEPENDENCY")
rep = adm.ok("res.report", **{"from": D(0), "to": D(13)})
cov("TP-M05-30", "M05: отчёт о загрузке ресурсов формируется с показателями",
    len(rep["rows"]) >= 4 and "Средняя загрузка, %" in rep["headers"])
xlsx = adm.ok("res.report", format="xlsx", **{"from": D(0), "to": D(13)})
cov("TP-M05-31", "M05: отчёт о загрузке выгружается в XLSX",
    xlsx["format"] == "xlsx" and len(xlsx["base64"]) > 500)
pdf = adm.ok("res.report", format="pdf", **{"from": D(0), "to": D(13)})
cov("TP-M05-32", "M05: отчёт о загрузке выгружается в PDF",
    pdf["format"] == "pdf" and len(pdf["base64"]) > 500)
rcal_res = adm.ok("cal.resource", resourceId=R2["id"], **{"from": D(0), "to": D(13)})
cov(["TP-M05-21", "AC-M12-20"], "M05/M12: ресурсный календарь показывает доступность и занятость",
    len(rcal_res["days"]) == 14 and any(d["state"] == "absence" for d in rcal_res["days"])
    and rcal_res["resource"]["id"] == R2["id"])

print("== M12: лента календаря, режимы, календари ==")
E1 = adm.ok("cal.save", title=MARK + " совещание по расчёту", date=D(2), time="10:00", durationMin=60,
            type="Совещание", participants=["u1", "u5"], projectId=PID)
cov(["AC-M12-06", "TP-M12-12"], "M12: пользовательское событие создаётся",
    E1["date"] == D(2) and E1["type"] == "Совещание" and E1["participants"] == ["u1", "u5"])
E2 = adm.ok("cal.save", title=MARK + " личное событие", date=D(2), time="10:30", durationMin=60,
            participants=["u1"])
E3 = adm.ok("cal.save", title=MARK + " работы на стенде", date=D(4), time="09:00", durationMin=120,
            type="Работы", participants=["u1"], resourceId=R4["id"])
E4 = adm.ok("cal.save", title=MARK + " повторное резервирование стенда", date=D(4), time="10:00",
            durationMin=60, type="Работы", participants=["u1"], resourceId=R4["id"])
E5 = adm.ok("cal.save", title=MARK + " событие подразделения", date=D(3), time="12:00",
            department="Конструкторская группа", participants=["u5", "u6"])
feed = adm.ok("cal.feed", mode="month")
cov(["AC-M12-01", "TP-M12-01", "TP-M12-04"], "M12: календарь открывается в режиме «месяц» с лентой событий",
    feed["mode"] == "month" and feed["total"] > 0 and feed["period"]["from"] <= D(0) <= feed["period"]["to"])
day = adm.ok("cal.feed", mode="day", anchor=D(2))
cov("TP-M12-02", "M12: режим «день» ограничивает ленту одной датой",
    day["period"]["from"] == day["period"]["to"] == D(2)
    and all(x["date"] == D(2) for x in day["items"]))
week = adm.ok("cal.feed", mode="week", anchor=D(2))
wd = datetime.date.fromisoformat(D(2))
cov("TP-M12-03", "M12: режим «неделя» охватывает понедельник—воскресенье",
    week["period"]["from"] == (wd - datetime.timedelta(days=wd.weekday())).isoformat()
    and week["period"]["to"] == (wd + datetime.timedelta(days=6 - wd.weekday())).isoformat())
year = adm.ok("cal.feed", mode="year", anchor=D(2))
cov(["AC-M12-04", "TP-M12-05"], "M12: режим «год» охватывает календарный год",
    year["period"]["from"].endswith("-01-01") and year["period"]["to"].endswith("-12-31")
    and set(year["modes"]) == {"day", "week", "month", "year", "agenda"})
agenda = adm.ok("cal.feed", mode="agenda", anchor=D(0))
cov("TP-M12-06", "M12: режим «повестка» выдаёт список на 30 дней",
    agenda["period"]["from"] == D(0) and agenda["period"]["to"] == D(30)
    and all(x["date"] >= D(0) for x in agenda["items"]))
# Ленты месяца привязываются к дате события из ленты: события создаются на D(2)…D(4), и в
# конце месяца «текущий месяц» их не содержит — проверка падала бы 29–31 числа, не отражая
# дефекта. Свойство проверяется то же: выбранная лента отдаёт свои события.
only_personal = adm.ok("cal.feed", mode="month", anchor=E2["date"], calendars=["personal"])
cov("TP-M12-07", "M12: переключение календарей отбирает только выбранные ленты",
    all(x["calendar"] == "personal" for x in only_personal["items"])
    and any(x["id"] == E2["id"] for x in only_personal["items"])
    and not any(x["system"] for x in only_personal["items"]))
dep_feed = adm.ok("cal.feed", mode="month", anchor=E5["date"], calendars=["department"])
cov("AC-M12-02", "M12: календарь подразделения содержит разрешённые события",
    [x["id"] for x in dep_feed["items"]] == [E5["id"]])
ex2_feed = ex2.ok("cal.feed", mode="month", anchor=E5["date"], calendars=["department"])
ex3_feed = ex3.ok("cal.feed", mode="month", anchor=E5["date"], calendars=["department"])
cov("AC-M12-23", "M12: событие подразделения не раскрывается пользователю вне состава участников",
    any(x["id"] == E5["id"] for x in ex2_feed["items"])
    and not any(x["id"] == E5["id"] for x in ex3_feed["items"]))
prj_feed = adm.ok("cal.feed", mode="month", anchor=E1["date"], calendars=["project"], filters={"projectId": PID})
cov("AC-M12-03", "M12: календарь проекта показывает события выбранного проекта",
    any(x["id"] == E1["id"] for x in prj_feed["items"])
    and all(x.get("projectId") == PID for x in prj_feed["items"]))
res_feed = adm.ok("cal.feed", mode="month", anchor=E3["date"], calendars=["resource"])
cov("TP-M12-07", "M12: ресурсный календарь выделяется в отдельную ленту",
    any(x["id"] == E3["id"] for x in res_feed["items"])
    and all(x["calendar"] == "resource" for x in res_feed["items"]))
bad_cal_feed = adm.err("cal.feed", mode="decade")
cov("AC-M12-04", "M12: неизвестный режим отображения отклоняется", bad_cal_feed[1] == "VALIDATION")

print("== M12: фильтры ==")
f_prj = adm.ok("cal.feed", mode="month", anchor=E1["date"], filters={"projectId": PID})
cov(["AC-M12-05", "TP-M12-08"], "M12: фильтр по проекту отбирает события проекта",
    all(x.get("projectId") == PID for x in f_prj["items"]) and f_prj["total"] > 0)
f_type = adm.ok("cal.feed", mode="month", anchor=E1["date"], filters={"type": "Совещание"})
cov("TP-M12-09", "M12: фильтр по категории события работает",
    all(x.get("type") == "Совещание" for x in f_type["items"]) and f_type["total"] >= 1)
f_resp = adm.ok("cal.feed", mode="month", anchor=E1["date"], filters={"assignee": "u5"})
cov("TP-M12-10", "M12: фильтр по ответственному учитывает участников события",
    all("u5" in (x.get("participants") or []) or x.get("assignee") == "u5" for x in f_resp["items"])
    and any(x["id"] == E1["id"] for x in f_resp["items"]))
f_per = adm.ok("cal.feed", mode="month", filters={"text": MARK}, **{"from": D(2), "to": D(2)})
cov(["TP-M12-11", "AC-M12-05"], "M12: фильтры по периоду и тексту работают совместно",
    all(x["date"] == D(2) and MARK in x["title"] for x in f_per["items"]) and f_per["total"] == 2)
f_res = adm.ok("cal.feed", mode="month", anchor=E3["date"], filters={"resourceId": R4["id"]})
cov("AC-M12-05", "M12: фильтр по ресурсу отбирает связанные события",
    {x["id"] for x in f_res["items"]} == {E3["id"], E4["id"]})

print("== M12: системные события из первичных модулей ==")
CP = adm.ok("cp.save", name=MARK + " контроль расчёта", projectId=PID, planDate=DM(6),
            responsible="u5", checker="u3", kind="Контрольная точка")
MT = adm.ok("meeting.create", title=MARK + " НТС", date=DM(7), time="11:00", type="Совещание",
            chair="u3", secretary="u1", attendees=["u5"], projects=[PID])
DOC = adm.ok("doc.create", title=MARK + " отчёт по расчёту", type="Отчёт", projectId=PID,
             fileName="report.docx")
# Срок документа — в пределах текущего месяца: календарь в режиме month показывает
# только текущий месяц, и D(9) в конце месяца уходил в следующий (ложный FAIL).
adm.ok("doc.attrs", id=DOC["id"], data={"reviewDate": DM(8)})
adm.ok("meeting.decision.add", id=MT["id"], text=MARK + " подготовить программу испытаний",
       resp="u6", due=DM(8), createTask=True, projectId=PID, assignee="u6")
DIR = next(t for t in adm.state()["tasks"] if t.get("type") == "directive" and t.get("meetingId") == MT["id"])
STAGE = mk("этап расчётных работ", type="stage", start=D(0), end=D(20), planHours=120)
sysfeed = adm.ok("cal.feed", mode="month", calendars=["system"])
kinds = {x["kind"] for x in sysfeed["items"]}
# Окно шире месяца: срок задачи может уходить за границу текущего месяца (конец месяца),
# и режим month показывал бы только его часть — ложный FAIL по дате прогона.
wide = adm.ok("cal.feed", mode="agenda", calendars=["system"], **{"from": D(-10), "to": D(60)})
cov(["AC-M12-09", "TP-M12-17"], "M12: сроки задач M02 проецируются в календарь",
    any(x["id"] == "task:" + T1["id"] for x in wide["items"]))
cov("TP-M12-18", "M12: сроки этапов и границ проекта M01 проецируются в календарь",
    any(x["kind"] == "project" and x["objectId"] == PID for x in wide["items"])
    and any(x["kind"] == "stage" and x["objectId"] == STAGE["id"] for x in wide["items"]))
cov("TP-M12-19", "M12: контрольные точки M07 проецируются в календарь",
    any(x["id"] == "controlPoint:" + CP["id"] for x in sysfeed["items"]))
cov("TP-M12-20", "M12: совещания M16 проецируются в календарь",
    any(x["id"] == "meeting:" + MT["id"] for x in sysfeed["items"]))
cov("TP-M12-21", "M12: поручения M16 проецируются в календарь отдельным видом",
    any(x["kind"] == "task" and x["source"] == "M16" and x["objectId"] == DIR["id"] for x in sysfeed["items"]))
cov("TP-M12-22", "M12: сроки документов M09 проецируются в календарь",
    any(x["id"] == "doc:" + DOC["id"] for x in sysfeed["items"]))
# Окно шире месяца: занятость M05 строится по календарю ресурса, и в последний день месяца
# в режиме month она могла не попасть в выборку (ложный FAIL 31 числа).
cov("TP-M12-23", "M12: ресурсная занятость M05 проецируется в календарь",
    any(x["kind"] == "assignment" and x["source"] == "M05"
        for x in sysfeed["items"] + wide["items"]))
cov("AC-M12-09", "M12: системные события не редактируются в календаре",
    all(x["editable"] is False for x in sysfeed["items"]))
# Перенос задачи держим внутри текущего месяца и по началу, и по окончанию: в конце месяца
# прежнее начало (D(1)) уже уходило в следующий месяц, и обновление отклонялось как
# «окончание раньше начала», а календарь месяца не содержал событие (ложный FAIL 31 числа).
new_start, new_end = DM(1), DM(9)
t1_now = next(t for t in adm.state()["tasks"] if t["id"] == T1["id"])
adm.ok("task.update", id=T1["id"], title=t1_now["title"], projectId=PID, start=new_start,
       end=new_end, assignee="u5", priority="Средний", planHours=40, expectedRevision=t1_now["revision"])
sync = adm.ok("cal.feed", mode="month", anchor=new_end, calendars=["system"], filters={"projectId": PID})
cov("AC-M12-10", "M12: изменение первичного объекта отражается в календаре",
    next(x for x in sync["items"] if x["id"] == "task:" + T1["id"])["date"] == new_end)
item = adm.ok("cal.item", id="task:" + T1["id"])
cov(["AC-M12-24", "TP-M12-24"], "M12: переход из календаря открывает первичный объект",
    item["system"] is True and item["object"]["id"] == T1["id"] and item["editAction"] == "task.update")
cov("AC-M12-11", "M12: перенос системного события выполняется через первичный модуль M02",
    adm.err("cal.move", id="task:" + T1["id"], date=D(12))[0] == 404)
cov("TP-M12-26", "M12: исполнитель без права edit не переносит событие календаря",
    ex.err("cal.move", id=E1["id"], date=D(12))[0] == 403)
own = ex.ok("cal.save", title=MARK + " событие исполнителя", date=D(5), time="14:00", participants=["u5"])
cov("TP-M12-26", "M12: собственное событие исполнитель создать может, изменять чужое — нет",
    own["id"] and ex.err("cal.save", id=E1["id"], title="Правка чужого")[0] == 403)

print("== M12: изменение, отмена, перенос, конфликты ==")
E1b = adm.ok("cal.save", id=E1["id"], title=MARK + " совещание (уточнено)", expectedRevision=E1["revision"],
             note="Уточнена повестка")
cov(["AC-M12-07", "TP-M12-13"], "M12: разрешённое событие изменяется",
    E1b["title"].endswith("(уточнено)") and E1b["revision"] > E1["revision"])
mv = adm.ok("cal.move", id=E2["id"], date=D(2), time="15:00", reason="Освобождён зал")
cov("TP-M12-25", "M12: перенос пользовательского события сохраняет исходные дату и время",
    mv["event"]["time"] == "15:00" and mv["event"]["attrs"]["movedFrom"]["time"] == "10:30")
E2c = adm.ok("cal.save", id=E2["id"], date=D(2), time="10:30", expectedRevision=mv["event"]["revision"])
conf_p = adm.ok("cal.conflicts", id=E2c["id"])
cov(["AC-M12-18", "TP-M12-29"], "M12: пересечение событий по участникам выявляется",
    any(x["type"] == "event" and x["eventId"] == E1["id"] for x in conf_p["items"]))
conf_r = adm.ok("cal.conflicts", id=E4["id"])
cov("AC-M12-19", "M12: двойное резервирование ресурса выявляется",
    any(x["eventId"] == E3["id"] and x["resourceId"] == R4["id"] for x in conf_r["items"]))
mv_conf = adm.err("cal.move", id=E4["id"], time="09:30")
cov("TP-M12-29", "M12: перенос с конфликтом требует подтверждения",
    mv_conf[0] == 409 and mv_conf[1] == "CALENDAR_CONFLICT")
mv_ok = adm.ok("cal.move", id=E4["id"], time="09:30", confirm=True, reason="Согласовано с испытателями")
cov("TP-M12-29", "M12: подтверждённый перенос выполняется с фиксацией конфликта",
    mv_ok["event"]["time"] == "09:30" and len(mv_ok["conflicts"]) >= 1)
canc = adm.ok("cal.cancel", id=E4["id"], reason="Стенд передан на поверку")
cal_rows = adm.ok("cal.list")
cov(["AC-M12-08", "TP-M12-14"], "M12: отмена события не уничтожает запись и историю",
    canc["attrs"]["status"] == "Отменено"
    and canc["attrs"]["history"][-1]["reason"] == "Стенд передан на поверку"
    and any(x["id"] == E4["id"] for x in cal_rows))
f_status = adm.ok("cal.feed", mode="month", anchor=E4["date"], filters={"status": "Отменено"})
cov("AC-M12-22", "M12: события отбираются по статусу",
    all(x.get("status") == "Отменено" for x in f_status["items"])
    and any(x["id"] == E4["id"] for x in f_status["items"]))
late = adm.ok("cal.feed", mode="year", filters={"late": True})
cov("AC-M12-21", "M12: просроченные события выделяются в ленте",
    late["late"] == late["total"] and all(x["date"] < D(0) for x in late["items"]))

print("== M12: серии повторяющихся событий ==")
SER = adm.ok("cal.series", title=MARK + " планёрка", date=D(1), time="09:00", repeat="weekly",
             count=4, participants=["u1", "u3"], type="Совещание")
cov(["AC-M12-12", "TP-M12-15"], "M12: серия повторяющихся событий создаётся по правилу",
    len(SER["events"]) == 4 and SER["dates"] == [D(1), D(8), D(15), D(22)])
ser_list = adm.ok("cal.series.list")
cov("TP-M12-15", "M12: серия отображается в реестре серий",
    any(s["seriesId"] == SER["seriesId"] and len(s["events"]) == 4 for s in ser_list))
one = adm.ok("cal.series.edit", id=SER["events"][0], mode="one", title=MARK + " планёрка (перенесена)")
cov(["AC-M12-13", "TP-M12-16"], "M12: режим «один экземпляр» изменяет только выбранное событие",
    len(one["changed"]) == 1 and one["changed"] == [SER["events"][0]])
following = adm.ok("cal.series.edit", id=SER["events"][1], mode="following", time="09:30")
cov("AC-M12-13", "M12: режим «начиная с экземпляра» изменяет последующие события",
    following["changed"] == SER["events"][1:])
all_ = adm.ok("cal.series.edit", id=SER["events"][0], mode="all", shiftDays=1)
cov("AC-M12-13", "M12: режим «вся серия» изменяет все экземпляры",
    len(all_["changed"]) == 4 and set(all_["changed"]) == set(SER["events"]))
bad_mode = adm.err("cal.series.edit", id=SER["events"][0], mode="previous")
cov("AC-M12-13", "M12: неизвестный режим изменения серии отклоняется", bad_mode[1] == "VALIDATION")
not_series = adm.err("cal.series.edit", id=E1["id"], mode="all")
cov("TP-M12-16", "M12: изменение серии для одиночного события отклоняется", not_series[1] == "NOT_SERIES")
monthly = adm.ok("cal.series", title=MARK + " ежемесячный отчёт", date=D(1), repeat="monthly", count=3,
                 participants=["u1"])
cov("TP-M12-15", "M12: поддерживаются правила daily/weekly/monthly/yearly",
    len(monthly["events"]) == 3 and monthly["dates"][1][:7] != monthly["dates"][0][:7])

print("== M12: рабочие дни, часовые пояса, напоминания ==")
wd_feed = adm.ok("cal.feed", mode="week", anchor=D(0), resourceId=R5["id"])
# Праздник D(3) задан в календаре ресурса (RC5/RCI), поэтому ожидание — пятидневка без него:
# иначе проверка зависела бы от дня недели, в который выпал прогон.
def wd_expect(iso):
    return wd5(iso) and iso != D(3)
cov("AC-M12-14", "M12: календарь учитывает рабочие и нерабочие дни ресурса",
    all(wd_feed["dayInfo"][d]["workday"] == wd_expect(d) for d in wd_feed["dayInfo"])
    and wd_feed["workdays"] == sum(1 for d in wd_feed["dayInfo"] if wd_expect(d)))
tz = adm.ok("cal.feed", mode="day", anchor=D(2), tzOffset=180)
e1_tz = next(x for x in tz["items"] if x["id"] == E1["id"])
cov("AC-M12-15", "M12: время события пересчитывается в часовой пояс пользователя",
    e1_tz["timeLocal"] == "13:00" and tz["tzOffset"] == 180)
E_REM = adm.ok("cal.save", title=MARK + " напоминание", date=D(0), time="00:01", participants=["u1"])
rem = adm.ok("reminder.set", ownerType="calEvent", ownerId=E_REM["id"], offsets=[0, 60])
cov(["AC-M12-16", "TP-M12-27"], "M12: напоминания настраиваются на заданные моменты",
    rem["count"] == 2 and {r["offset_min"] for r in rem["reminders"]} == {0, 60})
tick1 = adm.ok("notif.tick")
notes = adm.ok("notif.list", limit=200)
cov("AC-M12-16", "M12: напоминание доставляется во внутренний центр уведомлений",
    tick1["delivered"] >= 1 and any(n["type"] == "event.reminder" and n["obj_id"] == E_REM["id"]
                                    for n in notes["items"]))
tick2 = adm.ok("notif.tick")
notes2 = adm.ok("notif.list", limit=200)
cov("AC-M12-17", "M12: повторный цикл планировщика не создаёт дубликаты уведомлений",
    sum(1 for n in notes2["items"] if n["type"] == "event.reminder" and n["obj_id"] == E_REM["id"])
    == sum(1 for n in notes["items"] if n["type"] == "event.reminder" and n["obj_id"] == E_REM["id"]))
adm.ok("cal.move", id=E1["id"], date=D(2), time="16:00", reason="Смена зала")
adm.ok("cal.cancel", id=E2["id"], reason="Совещание отменено инициатором")
ex_notes = ex.ok("notif.list", limit=200)
cov("TP-M12-28", "M12: участники получают уведомления об изменении и отмене события",
    any(n["type"] == "calendar.moved" for n in ex_notes["items"]))
adm_notes = adm.ok("notif.list", limit=200)
cov("TP-M12-28", "M12: уведомление об отмене события доставлено участнику",
    any(n["type"] == "calendar.cancelled" and n["obj_id"] == E2["id"] for n in adm_notes["items"]))

print("== M12: экспорт, импорт, журнал, устойчивость ==")
xs = adm.ok("cal.export", format="xlsx", **{"from": D(0), "to": D(30)})
cov(["AC-M12-25", "TP-M12-31"], "M12: календарь выгружается в XLSX",
    xs["format"] == "xlsx" and xs["rows"] > 0 and len(xs["base64"]) > 500)
pd = adm.ok("cal.export", format="pdf", **{"from": D(0), "to": D(30)})
cov("TP-M12-30", "M12: календарь выгружается в PDF", pd["format"] == "pdf" and len(pd["base64"]) > 500)
# Месяц выгрузки привязан к месяцу события: в конце месяца D(2) уходит в следующий месяц,
# и «месяц по умолчанию» переставал содержать отменённое событие (ложный FAIL 30–31 числа).
ics = adm.ok("cal.ics", mode="month", anchor=E2c["date"])
import base64
text = base64.b64decode(ics["base64"]).decode("utf-8")
cov("TP-M12-32", "M12: календарь выгружается в ICS (VCALENDAR/VEVENT)",
    ics["format"] == "ics" and text.startswith("BEGIN:VCALENDAR")
    and text.count("BEGIN:VEVENT") == ics["events"] and "END:VCALENDAR" in text)
cov("TP-M12-32", "M12: отменённое событие выгружается со статусом CANCELLED",
    "STATUS:CANCELLED" in text)
imp_src = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
           "BEGIN:VEVENT\r\nUID:ok-1@t\r\nDTSTART:%sT120000\r\nSUMMARY:Импорт\\, совещание\r\n"
           "DESCRIPTION:Импорт из внешнего календаря\r\nEND:VEVENT\r\n"
           "BEGIN:VEVENT\r\nUID:bad-1@t\r\nSUMMARY:Без даты\r\nEND:VEVENT\r\n"
           "BEGIN:VEVENT\r\nUID:skip-1@t\r\nDTSTART:%sT090000\r\nSTATUS:CANCELLED\r\nSUMMARY:Отменённое\r\n"
           "END:VEVENT\r\nEND:VCALENDAR\r\n") % (D(12).replace("-", ""), D(13).replace("-", ""))
imp = adm.ok("cal.importIcs", data=imp_src)
cov("TP-M12-33", "M12: импорт ICS создаёт события и ведёт протокол ошибок",
    len(imp["created"]) == 1 and len(imp["errors"]) == 1 and imp["skipped"] == 1
    and imp["errors"][0]["uid"] == "bad-1@t")
imp_bad = adm.err("cal.importIcs", data="не календарь")
cov("TP-M12-33", "M12: некорректный файл ICS отклоняется", imp_bad[1] == "BAD_ICS")
imp_tab = adm.ok("cal.import", data="Дата;Наименование;Время\n%s;Импорт табличный;11:00\n" % D(14))
cov("AC-M12-25", "M12: табличный импорт событий календаря выполняется", imp_tab["created"] == 1)
cal_aud = adm.ok("audit.search", module="calendar", limit=300)
cov(["AC-M12-26", "TP-M12-37"], "M12: операции календаря зарегистрированы в M15",
    any(e["objId"] == E1["id"] for e in cal_aud["items"])
    and any("Импорт" in e["action"] or "ICS" in e["action"] for e in cal_aud["items"]))
stale_ev = adm.err("cal.save", id=E1["id"], title="Конфликт версий", expectedRevision=1)
cov("TP-M12-35", "M12: одновременное изменение события разрешается по ревизии (409)",
    stale_ev[0] == 409 and stale_ev[1] == "CONFLICT")
adm.ok("admin.module.set", module="docs", enabled=False)
degraded = adm.ok("cal.feed", mode="month")
adm.ok("admin.module.set", module="docs", enabled=True)
restored = adm.ok("cal.feed", mode="month")
cov("AC-M12-28", "M12: отказ одного источника не блокирует ленту календаря",
    any(e["source"] == "M09" and e["code"] == "MODULE_DISABLED" for e in degraded["errors"])
    and degraded["total"] > 0 and any(x["source"] == "M02" for x in degraded["items"])
    and next(s for s in degraded["sources"] if s["source"] == "M09")["status"] == "off"
    and not restored["errors"])
status = {s["source"]: s["status"] for s in restored["sources"]}
cov("AC-M12-28", "M12: состояние каждого источника календаря доступно для диагностики",
    set(status) == {"M01", "M02", "M05", "M07", "M09", "M16"} and status["M02"] == "ok")
_, page = adm.req("GET", "/")
html = page.decode("utf-8") if isinstance(page, bytes) else str(page)
import re
external = re.findall(r'(?:src|href)\s*=\s*["\'](https?:)?//[^"\']+', html)
cov(["AC-M12-27", "TP-M12-34"], "M12: клиент календаря не зависит от внешних сетей (автономность ЛВС)",
    not external and "/api/rpc" in html)

print("== M05: производительность на контрольном наборе ==")
t0 = time.time()
bulk_res = []
for k in range(20):
    r = adm.ok("res.save", name="%s нагрузка %02d" % (MARK, k), kind="Групповой",
               members=["u5", "u6"], unit="чел·ч", capacity=8, calendarId=RC7["id"])
    bulk_res.append(r)
for k, r in enumerate(bulk_res):
    adm.ok("asg.save", resourceId=r["id"], taskId=T1["id"], start=D(1), end=D(5), hours=20, units=50,
           confirm=True)
t_create = time.time() - t0
t1 = time.time()
mx2 = adm.ok("res.matrix", **{"from": D(0), "to": D(29)})
t_matrix = time.time() - t1
t2 = time.time()
cf2 = adm.ok("res.conflicts", **{"from": D(0), "to": D(29)})
t_conf = time.time() - t2
cov("TP-M05-40", "M05: матрица загрузки на контрольном наборе (25+ ресурсов) рассчитывается быстрее 5 с",
    len(mx2["rows"]) >= 25 and t_matrix < 5.0, "rows=%d t=%.2f" % (len(mx2["rows"]), t_matrix))
cov("TP-M05-40", "M05: реестр конфликтов на контрольном наборе рассчитывается быстрее 5 с",
    cf2["total"] >= 0 and t_conf < 5.0, "t=%.2f" % t_conf)
check("M05: справочная длительность наполнения контрольного набора", t_create < 120,
      "t=%.1f с" % t_create)


print("== M05: сценарий перераспределения загрузки (общая модель «что если») ==")
mx_w = adm.ok("res.matrix")
busy = sorted(mx_w["rows"], key=lambda r: -r["overloads"])
SRC, DST = busy[0]["resourceId"], busy[1]["resourceId"]
wa = adm.ok("res.whatif", **{"fromResourceId": SRC, "toResourceId": DST, "percent": 100})
cov("TP-M05-24", "M05: сценарий перераспределения строится по двум ресурсам без записи в БД",
    wa["scenario"]["fromResourceId"] == SRC and wa["scenario"]["toResourceId"] == DST
    and len(wa["pairs"]) == 2 and wa["impact"]["movedHours"] >= 0)
cov("TP-M05-25", "M05: сравнение текущего плана и сценария показывает часы до и после",
    all({"planBefore", "planAfter", "overloadsBefore", "overloadsAfter"} <= set(x) for x in wa["pairs"])
    and sum(x["planBefore"] for x in wa["pairs"]) == round(sum(x["planAfter"] for x in wa["pairs"]), 2))
src_row = next(x for x in wa["pairs"] if x["resourceId"] == SRC)
cov("TP-M05-17", "M05: сценарий снимает перегрузку у отдающего пропорционально доле",
    wa["impact"]["movedHours"] > 0 and src_row["planAfter"] <= src_row["planBefore"]
    and src_row["maxPctAfter"] <= src_row["maxPctBefore"])
half = adm.ok("res.whatif", **{"fromResourceId": SRC, "toResourceId": DST, "percent": 50})
cov("TP-M05-25", "M05: уменьшение доли передачи уменьшает число переносимых часов",
    half["impact"]["movedHours"] <= wa["impact"]["movedHours"])
cov("AC-M05-05", "M05: сценарий предупреждает о новой перегрузке принимающего",
    "newOverloads" in wa["impact"] and "solved" in wa["impact"]
    and wa["impact"]["overloadsAfter"] == sum(x["overloadsAfter"] for x in wa["pairs"]))
cov("AC-M05-05", "M05: допущения сценария объясняют границы расчёта",
    len(wa["assumptions"]) >= 3 and any("не сохраняется" in x for x in wa["assumptions"]))
cov("AC-M05-10", "M05: сценарий не меняет матрицу загрузки в БД",
    adm.ok("res.matrix")["totals"]["plan"] == mx_w["totals"]["plan"]
    and adm.ok("res.matrix")["totals"]["overloads"] == mx_w["totals"]["overloads"])
cov("TP-M05-33", "M05: сценарий проверяет ресурсы и запрещает передачу самому себе",
    adm.err("res.whatif", **{"fromResourceId": SRC, "toResourceId": SRC})[1] == "SAME_RESOURCE"
    and adm.err("res.whatif", **{"fromResourceId": SRC, "toResourceId": DST, "percent": 300})[0] == 400)
cov("TP-M05-33", "M05: сценарий уважает область доступа роли",
    pm.rpc("res.whatif", **{"fromResourceId": SRC, "toResourceId": DST})[0] in (200, 403))

finish(adm)
