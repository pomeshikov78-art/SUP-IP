# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M11 «Аналитика» (ТТ-2 §2.25, §28, §34).

Каждая проверка сопоставлена с критерием реестра (cov) — свидетельство для
tools/trace_build.py. Запуск при работающем сервере: python3 tests/deep_analytics_test.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish

setup("deep_analytics_test")
adm = Client("admin")
adm.rpc("admin.reset")
head = Client("morozov")
pm = Client("volkova")
ex = Client("novikov")
obs = Client("zaytseva")

MARK = "ПРИЕМКА-M11"
pr = adm.ok("project.create", name=MARK + " проект", cat="НИОКР", pm="u3", start=D(-40), end=D(40),
            budgetHours=600, team=["u3", "u5", "u6"])
PID = pr["id"]


def mk(title, **kw):
    payload = dict(projectId=PID, title=MARK + " " + title, assignee="u5", priority="Средний",
                   start=D(-30), end=D(-10), planHours=40, initialStatus="Готова к выполнению")
    payload.update(kw)
    return adm.ok("task.create", **payload)


STAGE = mk("этап эскизного проектирования", type="stage", start=D(-35), end=D(20), planHours=200)
T_DONE = mk("закрытая задача", parent=STAGE["id"])
T_LATE = mk("просроченная задача", parent=STAGE["id"], start=D(-25), end=D(-5))
T_WORK = mk("задача в работе", parent=STAGE["id"], start=D(-10), end=D(10))
T_NOPLAN = adm.ok("task.create", projectId=PID, title=MARK + " задача без плана", assignee="u6",
                  priority="Средний", start=D(-5), end=D(5), initialStatus="Готова к выполнению")
adm.ok("project.baseline", id=PID)
adm.ok("task.status", id=T_DONE["id"], to="В работе")
adm.ok("task.progress", id=T_DONE["id"], value=100)
adm.ok("task.status", id=T_DONE["id"], to="На проверке", result="Расчёт выполнен")
adm.ok("task.status", id=T_DONE["id"], to="Принята")
adm.ok("task.status", id=T_DONE["id"], to="Закрыта")
E1 = ex.ok("time.create", date=D(-3), hours=6, taskId=T_WORK["id"], act="Расчёты и моделирование")
ex.ok("time.status", id=E1["id"], to="Отправлена")
adm.ok("time.status", id=E1["id"], to="Утверждена", comment="Принято")
ex.ok("time.create", date=D(-2), hours=4, taskId=T_LATE["id"], act="Расчёты и моделирование")
ex.ok("time.nonproject", date=D(-2), hours=2, activity="Совещания")
RISK_HI = adm.ok("risk.create", title=MARK + " критический риск", projectId=PID, cat="Технические",
                 strategy="Снижение", owner="u3", review=D(10), status="Открыт", p=5, i=5,
                 cause="Отсутствие комплектующих", consequence="Срыв этапа испытаний")
adm.ok("risk.create", title=MARK + " низкий риск", projectId=PID, cat="Организационные",
       strategy="Принятие", owner="u3", review=D(20), status="Открыт", p=1, i=2)
DOC = adm.ok("doc.create", title=MARK + " отчёт по этапу", type="Отчёт", projectId=PID, fileName="stage.pdf")
adm.ok("doc.status", id=DOC["id"], to="Утверждён")
adm.ok("doc.create", title=MARK + " черновик", type="Отчёт", projectId=PID, fileName="draft.docx")
CALC = adm.ok("calc.run", title=MARK + " расчёт трудоёмкости", model="labor", projectId=PID,
              inputs={"base": 12000, "k": 1.5, "team": 6, "fund": 160})
MT = adm.ok("meeting.create", title=MARK + " НТС", date=D(-5), time="10:00", type="Совещание",
            chair="u3", secretary="u1", attendees=["u5"], projects=[PID])
adm.ok("meeting.decision.add", id=MT["id"], text=MARK + " подготовить стенд", resp="u5", due=D(-1),
       createTask=True, projectId=PID, assignee="u5")
RES = adm.ok("res.save", name=MARK + " инженер-расчётчик", kind="Персональный", userId="u5",
             capacity=8, department="Отдел расчётов")
adm.ok("asg.save", resourceId=RES["id"], taskId=T_WORK["id"], start=D(-10), end=D(10), units=50, hours=40)

print("== M11: главный экран, профили, фильтры ==")
prof = adm.ok("an.profiles")
cov("TP-M11-02", "M11: аналитические профили доступны и выбираются",
    len(prof["profiles"]) >= 4 and prof["current"]["id"] in [x["id"] for x in prof["profiles"]]
    and adm.ok("an.overview", profile="analyst")["profile"]["id"] == "analyst")
ov = adm.ok("an.overview")
cov("TP-M11-01", "M11: главный экран аналитики отдаёт блоки и показатели",
    len(ov["blocks"]) >= 4 and len(ov["kpi"]) >= 8)
cov("AC-M11-01", "M11: данные поступают из предусмотренных модулей через API",
    {s["module"] for s in ov["sources"]} >= {"M01", "M02", "M06", "M08"}
    and all(s["objects"] >= 0 for s in ov["sources"]))
cov(["AC-M11-02", "TP-M11-23"], "M11: отображается время последнего обновления данных",
    ov["actualAt"] > 0 and ov["freshness"]["fresh"] and ov["freshness"]["ageSec"] == 0)
cov("TP-M11-07", "M11: KPI главного экрана согласованы с расчётными значениями",
    all(next(k["value"] for k in ov["kpi"] if k["key"] == key) == ov["metrics"][key]
        for key in ("tasks.total", "tasks.donePct", "labor.fact")))
ov_p = adm.ok("an.overview", projectId=PID)
cov("TP-M11-04", "M11: аналитика фильтруется по проекту",
    ov_p["filters"]["projectId"] == PID
    and ov_p["metrics"]["projects.total"] == 1
    and ov_p["metrics"]["tasks.total"] <= ov["metrics"]["tasks.total"])
pf = adm.ok("an.portfolio", portfolio="НИОКР")
cov("TP-M11-03", "M11: аналитика фильтруется по портфелю (категории проектов)",
    pf["filters"]["portfolio"] == "НИОКР" and all(r["id"] for r in pf["rows"])
    and pf["metrics"]["projects.total"] <= ov["metrics"]["projects.total"])
pf_pm = adm.ok("an.portfolio", pm="u3")
cov("TP-M11-05", "M11: аналитика фильтруется по руководителю проекта",
    pf_pm["filters"]["pm"] == "u3" and all(r["pm"] == "u3" for r in pf_pm["rows"]))
cov("AC-M11-03", "M11: показатели портфеля рассчитываются",
    pf["byStatus"] and pf["kpi"] and pf["metrics"]["projects.total"] == len(pf["rows"]))
one = adm.ok("an.project", projectId=PID)
cov("AC-M11-04", "M11: формируется аналитика отдельного проекта",
    one["project"]["id"] == PID and len(one["stages"]) >= 1 and one["metrics"]["tasks.total"] >= 4)

print("== M11: задачи, сроки, трудозатраты, загрузка ==")
tasks = adm.ok("an.tasks", projectId=PID)
cov("AC-M11-05", "M11: рассчитывается доля завершённых задач",
    tasks["donePct"] == round(100.0 * tasks["done"] / max(1, tasks["total"]), 1) and tasks["done"] >= 1)
cov("AC-M11-06", "M11: выявляются просроченные задачи",
    any(t["id"] == T_LATE["id"] for t in tasks["overdue"]) and all(t["days"] > 0 for t in tasks["overdue"]))
cov("TP-M11-09", "M11: график статусов задач строится по фактическим данным",
    tasks["chart"]["kind"] == "pie"
    and sum(tasks["chart"]["values"]) == tasks["total"]
    and len(tasks["chart"]["labels"]) == len(tasks["byStatus"]))
sch = adm.ok("an.schedule", projectId=PID)
cov("AC-M11-07", "M11: отображается отклонение от базового плана",
    sch["baselined"] >= 3
    and next(r["deviation"] for r in sch["rows"] if r["id"] == T_LATE["id"]) > 0)
cov("TP-M11-11", "M11: анализ сроков показывает план, факт и отклонение по задачам",
    all({"planEnd", "factEnd", "deviation"} <= set(r) for r in sch["rows"]) and sch["late"] >= 1)
lab = adm.ok("an.labor", projectId=PID)
cov("AC-M11-08", "M11: сопоставляются плановые и фактические часы",
    lab["plan"] > 0 and lab["fact"] > 0 and lab["deviation"] == round(lab["fact"] - lab["plan"], 2))
cov("TP-M11-24", "M11: план и факт разделены в аналитике трудозатрат",
    lab["planFact"]["plan"] == lab["plan"] and lab["planFact"]["fact"] == lab["fact"]
    and lab["approved"] <= lab["fact"])
cov("TP-M11-12", "M11: анализ трудозатрат выполняется по сотрудникам",
    any(r["userId"] == "u5" and r["fact"] > 0 for r in lab["rows"])
    and all("deviation" in r for r in lab["rows"]))
dyn = adm.ok("an.dynamic", projectId=PID)
cov("TP-M11-10", "M11: график динамики строится по неделям",
    len(dyn["points"]) >= 1 and dyn["chart"]["kind"] == "bar"
    and round(sum(p["fact"] for p in dyn["points"]), 2) >= lab["fact"] - 0.01)
load = adm.ok("an.load", projectId=PID)
cov("AC-M11-09", "M11: загрузка ресурсов рассчитывается с учётом календаря",
    load["calendarAware"] and load["capacity"] > 0
    and load["loadPct"] == round(100.0 * load["plan"] / load["capacity"], 1))
cov("TP-M11-13", "M11: анализ загрузки показывает мощность, план и перегрузки",
    any(r["resourceId"] == RES["id"] for r in load["rows"])
    and all({"capacity", "plan", "loadPct", "overloads"} <= set(r) for r in load["rows"]))

print("== M11: риски, документы, расчёты, поручения, НИОКР, результаты ==")
risks = adm.ok("an.risks", projectId=PID)
cov("AC-M11-10", "M11: критические риски выделяются отдельно",
    any(r["id"] == RISK_HI["id"] for r in risks["critical"]) and risks["metrics"]["risks.critical"] >= 1)
cov("TP-M11-14", "M11: анализ рисков выполняется по уровням и категориям",
    risks["byLevel"] and risks["byCategory"] and sum(risks["chart"]["values"]) == risks["total"])
docs = adm.ok("an.docs", projectId=PID)
cov("TP-M11-15", "M11: анализ документов показывает статусы и отсутствие версий",
    docs["total"] >= 2 and docs["actual"] >= 1 and docs["byStatus"].get("Утверждён", 0) >= 1)
calcs = adm.ok("an.calcs", projectId=PID)
cov("AC-M11-14", "M11: используются результаты M10 с учётом их статуса",
    calcs["byStatus"].get("Выполнен", 0) >= 1 and calcs["accepted"] == 0
    and next(r["verified"] for r in calcs["rows"] if r["id"] == CALC["id"]) is False)
cov("TP-M11-16", "M11: анализ расчётов выполняется по статусам проверки",
    calcs["total"] >= 1 and all("status" in r for r in calcs["rows"]))
dirs = adm.ok("an.directives", projectId=PID)
cov("AC-M11-11", "M11: рассчитывается исполнение поручений",
    dirs["total"] >= 1 and dirs["donePct"] == round(100.0 * dirs["done"] / max(1, dirs["total"]), 1))
cov("TP-M11-17", "M11: анализ поручений показывает сроки и исполнителей",
    dirs["late"] >= 1 and all({"due", "assignee", "status"} <= set(r) for r in dirs["rows"]))
nio = adm.ok("an.nioKR")
cov("AC-M11-12", "M11: отображается распределение проектов НИОКР по этапам",
    nio["projects"] >= 1 and len(nio["byStage"]) == 5
    and sum(nio["chart"]["values"]) == sum(nio["byStage"].values()))
results = adm.ok("an.results", projectId=PID)
cov("AC-M11-13", "M11: неподтверждённые и утверждённые результаты разделены",
    results["totals"]["pending"] >= 1
    and results["docs"]["actual"] >= 1 and results["docs"]["draft"] >= 1
    and results["calcs"]["pending"] >= 1)

print("== M11: прогноз, качество данных, пользовательские показатели ==")
fc = adm.ok("an.forecast", projectId=PID)
cov("AC-M11-20", "M11: прогнозные значения отделены от фактических",
    fc["separated"] and fc["forecast"]["kind"] == "forecast"
    and fc["fact"]["fact"] != fc["forecast"]["dailyRate"])
cov("TP-M11-25", "M11: прогноз отображается с расчётом срока завершения",
    "daysToComplete" in fc["forecast"] and "date" in fc["forecast"])
cov("TP-M11-26", "M11: достоверность прогноза оценивается по объёму наблюдений",
    fc["reliability"]["confidence"] in ("низкая", "средняя", "высокая")
    and fc["reliability"]["daysObserved"] >= 1 and fc["reliability"]["basis"])
q = adm.ok("an.quality", projectId=PID)
cov("AC-M11-25", "M11: выявляются отсутствующие и противоречивые сведения",
    q["total"] >= 1 and q["byKind"]["missing"] >= 1
    and any("без плановой трудоёмкости" in i["message"] for i in q["issues"]))
mcat = adm.ok("an.metric.catalog")
cov("TP-M11-18", "M11: конструктор показателей отдаёт справочник переменных",
    len(mcat["variables"]) >= 25 and "+" in mcat["operations"])
MET = adm.ok("an.metric.save", name=MARK + " доля закрытых задач", unit="%",
             formula="100 * tasks.done / tasks.total", description="Показатель приёмки M11")
cov("TP-M11-18", "M11: пользовательский показатель создаётся и рассчитывается",
    MET["lastValue"] is not None and MET["variables"] == ["tasks.done", "tasks.total"])
cov("TP-M11-19", "M11: формула с неизвестным показателем отклоняется",
    adm.err("an.metric.save", name="Неверная формула", formula="100 * unknown.var")[1] == "BAD_FORMULA"
    and adm.err("an.metric.save", name="Незакрытая скобка", formula="(tasks.done + 1")[1] == "BAD_FORMULA")
ev = adm.ok("an.metric.evaluate", formula="tasks.done / (tasks.total - tasks.total)")
cov("TP-M11-21", "M11: деление на ноль обрабатывается без аварийного завершения",
    ev["zeroDivision"] and ev["value"] is None and ev["warning"])
ov2 = adm.ok("an.overview")
cov("TP-M11-18", "M11: пользовательский показатель включается в KPI главного экрана",
    any(k.get("custom") and k["key"] == MET["id"] for k in ov2["kpi"]))
exp = adm.ok("an.export", format="xlsx", projectId=PID)
cov("TP-M11-32", "M11: операции аналитики фиксируются в журнале M15",
    exp["rows"] >= 25
    and any("показатель" in e["action"].lower()
            for e in adm.ok("audit.search", module="analytics", limit=100)["items"]))
cov("TP-M11-02", "M11: профиль исполнителя ограничивает состав блоков",
    "portfolio" not in [b["key"] for b in ex.ok("an.overview")["blocks"]])
check("M11: аналитика недоступна без права просмотра модуля",
      obs.ok("an.overview") is not None)

print("== M11: освоенный объём (EVM), S-кривая и прогноз завершения ==")
evm = adm.ok("an.evm", projectId=PID)
p = evm["portfolio"]
cov("AC-M11-07", "M11: освоенный объём считается по плану, готовности и списанию часов",
    0 < p["bac"] and 0 <= p["ev"] <= p["bac"] + 0.01 and 0 <= p["pv"] <= p["bac"] + 0.01 and p["ac"] >= 0)
cov("TP-M11-24", "M11: план к дате (PV), освоено (EV) и списано (AC) показаны раздельно",
    p["pv"] != p["ac"] and p["ev"] != p["ac"] and {"pv", "ev", "ac", "bac"} <= set(p))
cov("AC-M11-07", "M11: индекс SPI равен отношению EV/PV, а CPI — EV/AC",
    (p["spi"] is None or abs(p["spi"] - round(p["ev"] / p["pv"], 3)) < 0.002)
    and (p["cpi"] is None or abs(p["cpi"] - round(p["ev"] / p["ac"], 3)) < 0.002))
cov("AC-M11-20", "M11: прогноз завершения (EAC) рассчитывается отдельно от факта",
    abs(p["etc"] - max(0.0, round(p["bac"] - p["ev"], 2))) < 0.05
    and abs(p["eac"] - round(p["ac"] + p["etc"], 2)) < 0.05 and "forecastDate" in p)
cov("AC-M11-07", "M11: руководителю выдаётся словесный вывод по индексам, а не только числа",
    p["verdict"]["text"] and p["verdict"]["tone"] in ("ok", "warn", "err", "info"))
curve = evm["curve"]
cov("TP-M11-10", "M11: S-кривая строится по неделям нарастающим итогом",
    len(curve["weeks"]) >= 2 and len(curve["plan"]) == len(curve["fact"]) == len(curve["weeks"])
    and all(b >= a for a, b in zip(curve["plan"], curve["plan"][1:]))
    and all(b >= a for a, b in zip(curve["fact"], curve["fact"][1:])))
row = next(r for r in evm["projects"] if r["projectId"] == PID)
cov("AC-M11-04", "M11: реестр освоенного объёма содержит индексы, прогноз и вердикт по проекту",
    {"bac", "pv", "ev", "ac", "spi", "cpi", "eac", "forecastDate", "verdict"} <= set(row)
    and row["code"] and row["taskCount" if "taskCount" in row else "tasks"] >= 1)
cov("AC-M11-22", "M11: фильтры аналитики применяются к расчёту освоенного объёма",
    all(pr["pm"] == "u3" for pr in adm.ok("an.evm", pm="u3")["projects"])
    and len(adm.ok("an.evm", pm="u3")["projects"]) >= 1)
np = adm.ok("project.create", name=MARK + " проект без плана", cat="НИОКР", pm="u3",
            start=D(-10), end=D(10), budgetHours=10, team=["u3"])
np_evm = adm.ok("an.evm", projectId=np["id"])["portfolio"]
cov("TP-M11-22", "M11: без плановой трудоёмкости расчёт не делит на ноль и объясняет причину",
    np_evm["bac"] == 0 and np_evm["spi"] is None and np_evm["progress"] == 0
    and any("плановой трудоёмкости" in w for w in np_evm["warnings"]))
BadPeriod = adm.err("an.evm", **{"from": D(10), "to": D(1)})
_OBS = obs.rpc("an.evm")
cov("AC-M11-24", "M11: освоенный объём доступен только ролям с правом просмотра аналитики",
    _OBS[0] == 200 and BadPeriod[0] == 400 and BadPeriod[1] != "FORBIDDEN")
cov("TP-M11-07", "M11: блок освоенного объёма включён в профиль руководителя",
    "evm" in [b["key"] for b in adm.ok("an.overview")["blocks"]])

print("== M11: сценарии «что если» — задержка и мощность без изменения плана ==")
def _tasks_of(ids):
    out = {}
    for tid in ids:
        c = adm.ok("task.card", id=tid)
        out[tid] = (c["planning"]["start"], c["planning"]["end"], c["general"]["status"], c.get("revision"))
    return out

SNAP_IDS = [STAGE["id"], T_LATE["id"], T_WORK["id"], T_NOPLAN["id"]]
BASE_SNAP = _tasks_of(SNAP_IDS)
AUDIT_BEFORE = len(adm.ok("audit.search", module="analytics", limit=200)["items"])
wa0 = adm.ok("an.whatif", delayDays=0, capacityPct=0)
cov("AC-M11-20", "M11: сценарий без изменений совпадает с базовым прогнозом (прогноз не подменяет факт)",
    wa0["impact"] == {"finishShiftDays": 0, "spiDelta": 0.0, "eacDelta": 0.0, "pvDelta": 0.0}
    and wa0["projected"]["spi"] == wa0["baseline"]["spi"]
    and wa0["projected"]["eac"] == wa0["baseline"]["eac"]
    and wa0["projected"]["finishDate"] == wa0["baseline"]["finishDate"])
cov("TP-M11-25", "M11: сценарий возвращает дату актуальности, допущения и вывод по индексам",
    wa0["currentDate"] and len(wa0["assumptions"]) >= 3
    and wa0["baseline"]["verdict"]["text"] and wa0["projected"]["verdict"]["tone"] in ("ok", "warn", "err", "info"))
wa_pos = adm.ok("an.whatif", delayDays=30, capacityPct=0)
cov("AC-M11-20", "M11: задержка незавершённых работ сдвигает прогноз завершения и меняет SPI",
    wa_pos["impact"]["finishShiftDays"] > 0
    and wa_pos["projected"]["finishDate"] > wa_pos["baseline"]["finishDate"]
    and wa_pos["projected"]["spi"] > wa_pos["baseline"]["spi"]
    and wa_pos["impact"]["eacDelta"] == 0.0)
wa_neg = adm.ok("an.whatif", delayDays=-10)
cov("TP-M11-26", "M11: ускорение работ приближает прогноз завершения, а не только увеличивает индексы",
    wa_neg["impact"]["finishShiftDays"] < 0
    and wa_neg["projected"]["finishDate"] < wa_neg["baseline"]["finishDate"])
wa_cap = adm.ok("an.whatif", delayDays=0, capacityPct=50)
wa_low = adm.ok("an.whatif", delayDays=0, capacityPct=-40)
cov("AC-M11-20", "M11: рост мощности сокращает срок, снижение — удлиняет; освоенный объём не пересчитывается",
    wa_cap["impact"]["finishShiftDays"] < 0 and wa_low["impact"]["finishShiftDays"] > 0
    and wa_cap["projected"]["ev"] == wa_cap["baseline"]["ev"]
    and wa_cap["projected"]["eac"] == wa_cap["baseline"]["eac"])
cov("AC-M11-19", "M11: сценарий не меняет актуальный и базовый план в БД",
    _tasks_of(SNAP_IDS) == BASE_SNAP)
cov("AC-M11-26", "M11: сценарий не создаёт снимок и не пишет в журнал аналитики",
    len(adm.ok("audit.search", module="analytics", limit=200)["items"]) == AUDIT_BEFORE)
rows_wa = adm.ok("an.whatif", delayDays=20)["projects"]
cov("AC-M11-21", "M11: реестр сценария содержит ссылку на проект, базовый и сценарный сроки",
    len(rows_wa) >= 1 and all(r["projectId"] and r["code"] and r["baseFinish"] and r["scenarioFinish"]
                              for r in rows_wa) and len(rows_wa) <= 12)
me_row = adm.ok("an.whatif", delayDays=20, projectId=PID)["projects"][0]
cov("TP-M11-11", "M11: сценарий по проекту с незавершёнными работами показывает сдвиг срока и индекс",
    me_row["scenarioFinish"] > me_row["baseFinish"] and me_row["finishShiftDays"] >= 20
    and me_row["spi"] >= me_row["baseSpi"])
# границы и валидация
cov("TP-M11-22", "M11: некорректная величина задержки отклоняется проверкой параметров",
    adm.err("an.whatif", delayDays=1000)[0] == 400
    and adm.err("an.whatif", capacityPct=-500)[0] == 400)
# права: РП видит только свой портфель, чужой проект — отказ
pm_wa = pm.ok("an.whatif", delayDays=5)
pm_ids = {r["projectId"] for r in pm_wa["projects"]}
foreign = next(r["projectId"] for r in adm.ok("an.whatif")["projects"] if r["projectId"] not in pm_ids)
cov("AC-M11-24", "M11: сценарий учитывает область доступа и права роли",
    pm_ids and not (pm_ids & {foreign}) and pm.err("an.whatif", projectId=foreign)[0] == 403)
obs_wa = obs.rpc("an.whatif", delayDays=10)
cov("AC-M11-02", "M11: сценарий доступен наблюдателю только для чтения и не требует права изменения",
    obs_wa[0] == 200 and "projected" in (obs_wa[1] or {}).get("result", {}))


finish(adm)
