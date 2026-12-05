# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M11 «Аналитика»: стоимостная модель.

Основание: ТТ-2 §2.14 (аналитика: план/факт/прогноз, достоверность), AC-M11-20
«Прогноз», AC-M11-25 «Качество данных», TP-M11-24/25/26/28/32.
Проверяется справочник ставок (сотрудник → роль → по умолчанию, действие с даты),
оценка плана по ставке на дату начала работ, факт по дате списания M06, прогноз по
остатку плана, покрытие ставками, скрытие чужих персональных ставок и права.
Запуск при работающем сервере: python3 tests/deep_cost_test.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish

setup("deep_cost_test")
adm = Client("admin")
adm.rpc("admin.reset")
pm = Client("volkova")
ex = Client("novikov")
ex2 = Client("kozlova")
obs = Client("zaytseva")
ex3 = Client("orlov")

MARK = "ПРИЕМКА-M11-СТОИМОСТЬ"

print("== M11: каталог и справочник ставок ==")
cat = adm.ok("cost.catalog")
cov("AC-M11-25", "M11: каталог стоимостной модели описывает области, правила и источники",
    bool(cat) and cat["canEdit"] is True and set(cat["scopes"]) == {"Сотрудник", "Роль"}
    and "default" in [r["id"] for r in cat["roles"]] and len(cat["sources"]) == 3)

cov("TP-M11-28", "M11: изменять ставки вправе только роль с правом «Изменение»",
    ex.ok("cost.rates")["canEdit"] is False and ex.err("cost.rate.save", scope="Роль", ref="exec",
                                                       rate=900)[1] == "FORBIDDEN")

cov("AC-M11-25", "M11: без ставок справочник пуст и расчёт даёт нулевую стоимость",
    adm.ok("cost.rates")["items"] == [])

bad_role = adm.err("cost.rate.save", scope="Роль", ref="нет-такой", rate=1000)
cov("AC-M11-25", "M11: неизвестная роль в ставке отклоняется", bad_role[1] == "BAD_ROLE")
bad_user = adm.err("cost.rate.save", scope="Сотрудник", ref="u99", rate=1000)
cov("AC-M11-25", "M11: неизвестный сотрудник в ставке отклоняется", bad_user[1] == "NOT_FOUND")
bad_rate = adm.err("cost.rate.save", scope="Роль", ref="exec", rate=-5)
cov("AC-M11-25", "M11: отрицательная ставка отклоняется", bad_rate[0] == 400)

print("== M11: проект с известными планами и трудозатратами ==")
pr = adm.ok("project.create", name=MARK + " проект", cat="НИОКР", pm="u3",
            start=D(-60), end=D(30), budgetHours=200, team=["u3", "u5", "u6"])
PID = pr["id"]
T1 = adm.ok("task.create", projectId=PID, title=MARK + " работы исполнителя", assignee="u5",
            priority="Средний", start=D(-20), end=D(10), planHours=40,
            initialStatus="Готова к выполнению")
T2 = adm.ok("task.create", projectId=PID, title=MARK + " работы второго исполнителя", assignee="u6",
            priority="Средний", start=D(-20), end=D(10), planHours=20,
            initialStatus="Готова к выполнению")
T3 = adm.ok("task.create", projectId=PID, title=MARK + " работы руководителя", assignee="u3",
            priority="Средний", start=D(-20), end=D(10), planHours=10,
            initialStatus="Готова к выполнению")

E1 = ex.ok("time.create", date=D(-5), hours=10, taskId=T1["id"], act="Расчёты и моделирование")
ex.ok("time.status", id=E1["id"], to="Отправлена")
adm.ok("time.status", id=E1["id"], to="Утверждена", comment="Принято")
E2 = ex2.ok("time.create", date=D(-5), hours=5, taskId=T2["id"], act="Расчёты и моделирование")
ex2.ok("time.status", id=E2["id"], to="Отправлена")
E3 = ex.ok("time.create", date=D(-1), hours=1, taskId=T1["id"], act="Расчёты и моделирование",
           confirm=True)
ex.ok("time.status", id=E3["id"], to="Отправлена")
ex.ok("time.create", date=D(-4), hours=3, taskId=T1["id"], act="Расчёты и моделирование",
      confirm=True)

nocost = adm.ok("cost.project", projectId=PID)
cov("AC-M11-25", "M11: без ставок часы попадают в unrated, а стоимость равна нулю",
    nocost["totals"]["plan"] == 0 and nocost["totals"]["fact"] == 0
    and nocost["totals"]["unratedHours"] > 0 and len(nocost["unrated"]) == 3
    and nocost["coverage"] == 0)

print("== M11: приоритет ставок и действие с даты ==")
adm.ok("cost.rate.save", scope="Роль", ref="exec", rate=1500, fromDate=D(-30))
adm.ok("cost.rate.save", scope="Сотрудник", ref="u5", rate=2000, fromDate=D(-10))

pc = adm.ok("cost.project", projectId=PID)
row5 = next(r for r in pc["rows"] if r["userId"] == "u5")
row6 = next(r for r in pc["rows"] if r["userId"] == "u6")
cov("TP-M11-24", "M11: план оценивается по ставке на дату начала работ (до персональной ставки)",
    row5["planHours"] == 40 and row5["plan"] == 60000)
cov("TP-M11-24", "M11: ролевая ставка применяется, если персональной ещё нет",
    row6["rate"] == 1500 and row6["plan"] == 30000)
cov("TP-M11-25", "M11: факт считается по ставке на дату работы — персональной",
    row5["factHours"] == 11 and row5["fact"] == 22000 and row6["factHours"] == 5
    and row6["fact"] == 7500)
cov("AC-M11-25", "M11: черновики не входят в факт и показаны отдельно",
    row5["pendingHours"] == 3 and pc["totals"]["fact"] == 29500)

cov("AC-M11-20", "M11: прогноз = факт + остаток плана × ставка",
    row5["forecast"] == 22000 + (40 - 11) * 2000 and row6["forecast"] == 7500 + (20 - 5) * 1500
    and abs(pc["totals"]["forecast"] - (row5["forecast"] + row6["forecast"])) < 0.01)

T4 = adm.ok("task.create", projectId=PID, title=MARK + " работы после персональной ставки",
            assignee="u5", priority="Средний", start=D(-3), end=D(6), planHours=10,
            initialStatus="Готова к выполнению")
pc4 = adm.ok("cost.project", projectId=PID)
row5b = next(r for r in pc4["rows"] if r["userId"] == "u5")
cov("TP-M11-24", "M11: персональная ставка приоритетнее ролевой для работ после её даты",
    row5b["planHours"] == 50 and row5b["plan"] == 60000 + 10 * 2000)

adm.ok("cost.rate.save", scope="Роль", ref="exec", rate=1200, fromDate=D(-2))
pc5 = adm.ok("cost.project", projectId=PID)
row6b = next(r for r in pc5["rows"] if r["userId"] == "u6")
cov("TP-M11-24", "M11: применяется последняя ставка с датой не позже даты работы",
    row6b["fact"] == 5 * 1500)

print("== M11: покрытие ставками и ставка по умолчанию ==")
cov("AC-M11-25", "M11: сотрудники без ставки перечислены в unrated",
    any(u["userId"] == "u3" for u in pc5["unrated"]) and pc5["coverage"] < 100)

adm.ok("cost.rate.save", scope="По умолчанию", ref="", rate=1000, fromDate=D(-90))
pc6 = adm.ok("cost.project", projectId=PID)
row3 = next(r for r in pc6["rows"] if r["userId"] == "u3")
cov("TP-M11-24", "M11: ставка «По умолчанию» применяется, когда нет персональной и ролевой",
    row3["rate"] == 1000 and row3["plan"] == 10000 and pc6["unrated"] == []
    and pc6["coverage"] == 100)

print("== M11: сводка, снимок состояния и права ==")
summ = adm.ok("cost.summary")
tot = summ["totals"]
cov("AC-M11-20", "M11: сводка по портфелю суммирует план, факт и прогноз",
    tot["plan"] >= 100000 and tot["fact"] >= 29500
    and tot["forecast"] >= tot["fact"] and summ["ratedProjects"] >= 1)

snap = adm.state()["cost"]
cov(["AC-M11-01", "AC-M11-20"], "M11: стоимость проектов доступна в снимке состояния",
    any(x["projectId"] == PID and x["plan"] > 0 for x in snap))

cov("TP-M11-28", "M11: наблюдатель видит стоимость, но не может менять ставки",
    isinstance(obs.ok("cost.summary"), dict) and obs.ok("cost.rates")["canEdit"] is False)

hidden = adm.ok("project.create", name=MARK + " чужой проект", cat="НИОКР", pm="u4",
                start=D(-5), end=D(20), budgetHours=50, team=["u4", "u6"])
cov("TP-M11-28", "M11: чужой проект недоступен исполнителю, не входящему в команду",
    ex.err("cost.project", projectId=hidden["id"])[0] == 403
    and ex3.err("cost.project", projectId=PID)[0] == 403)

print("== M11: история ставок, скрытие и аудит ==")
rates = adm.ok("cost.rates")
cov("AC-M11-25", "M11: справочник отдаёт историю ставок с датами действия",
    len(rates["items"]) >= 4 and all(r.get("fromDate") for r in rates["items"]))

adm.ok("cost.rate.save", scope="Сотрудник", ref="u6", rate=1100, fromDate=D(-3))
cov("TP-M11-28", "M11: персональные ставки других сотрудников скрываются",
    all(not (r["scope"] == "Сотрудник" and r["ref"] == "u6") for r in ex.ok("cost.rates")["items"])
    and any(r["scope"] == "Сотрудник" and r["ref"] == "u6" for r in adm.ok("cost.rates")["items"]))

before = {r["id"] for r in adm.ok("cost.rates")["items"]}
rid = sorted(before)[0]
cov("AC-M11-25", "M11: ставка удаляется из справочника",
    bool(adm.ok("cost.rate.delete", id=rid))
    and {r["id"] for r in adm.ok("cost.rates")["items"]} == before - {rid})

events = adm.ok("audit.search", module="analytics", limit=400)["items"]
cov("TP-M11-32", "M11: создание и удаление ставок фиксируются в журнале M15",
    sum(1 for e in events if "ставк" in str(e.get("action", "")).lower()) >= 2)

finish(adm)
