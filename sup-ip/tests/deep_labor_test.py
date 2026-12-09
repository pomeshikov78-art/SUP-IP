# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M06 «Трудозатраты» (правка №5 ТЗ: ввод без проекта).

Основание: ТТ-2 §1.24, §11.2, техпроект M06.
Каждая проверка сопоставлена с критерием реестра (cov) — свидетельство для
tools/trace_build.py. Запуск при работающем сервере: python3 tests/deep_labor_test.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish

setup("deep_labor_test")
adm = Client("admin")
adm.rpc("admin.reset")
head = Client("morozov")
pm = Client("volkova")
ex = Client("novikov")
ex2 = Client("kozlova")
obs = Client("zaytseva")

MARK = "ПРИЕМКА-M06"
pr = adm.ok("project.create", name=MARK + " проект", cat="НИОКР", pm="u3", start=D(-20), end=D(30),
            budgetHours=200, team=["u3", "u5", "u6"])
PID = pr["id"]
T1 = adm.ok("task.create", projectId=PID, title=MARK + " расчёт", assignee="u5", priority="Средний",
            start=D(-10), end=D(5), planHours=20, initialStatus="Готова к выполнению")
T2 = adm.ok("task.create", projectId=PID, title=MARK + " работы без плана", assignee="u5", priority="Средний",
            start=D(-5), end=D(2), planHours=0, initialStatus="Готова к выполнению")
T3 = adm.ok("task.create", projectId=PID, title=MARK + " работы второго исполнителя", assignee="u6",
            priority="Средний", start=D(-10), end=D(5), planHours=16, initialStatus="Готова к выполнению")
T5 = adm.ok("task.create", projectId=PID, title=MARK + " работы руководителя проекта", assignee="u3",
            priority="Средний", start=D(-10), end=D(5), planHours=8, initialStatus="Готова к выполнению")

print("== M06: непроектные активности (правка №5 ТЗ) ==")
acts = adm.ok("time.activities")
cov("AC-M06-06", "M06: справочник непроектных активностей доступен отдельно от проектных",
    "Совещания" in acts["nonProject"] and "Расчёты и моделирование" in acts["project"])
NP = ex.ok("time.nonproject", date=D(-1), hours=2, activity="Совещания", comment="Совещание по проекту")
cov("AC-M06-06", "M06: непроектная запись учитывается без проекта",
    NP["projectId"] is None and NP["taskId"] is None and NP["attrs"]["kind"] == "nonproject")
cov("AC-M06-06", "M06: активность вне справочника отклоняется",
    ex.err("time.nonproject", date=D(-1), hours=1, activity="Неизвестная активность")[1] == "BAD_ACTIVITY")
NP2 = ex.ok("time.nonproject", date=D(-1), activity="Обучение", **{"from": "10:00", "to": "11:30"})
cov("AC-M06-02", "M06: интервальный ввод рассчитывает продолжительность",
    NP2["hours"] == 1.5 and NP2["attrs"]["interval"] == {"from": "10:00", "to": "11:30"})
cov(["AC-M06-07", "TP-M06-07"], "M06: пересечение интервалов одного сотрудника выявляется",
    ex.err("time.nonproject", date=D(-1), activity="Согласования",
           **{"from": "11:00", "to": "12:00"})[1] == "INTERVAL_OVERLAP")
cov("AC-M06-02", "M06: интервал с окончанием раньше начала отклоняется",
    ex.err("time.nonproject", date=D(-1), activity="Обучение",
           **{"from": "12:00", "to": "11:00"})[0] == 400)

print("== M06: проектные записи, проверки ввода ==")
E1 = ex.ok("time.create", date=D(-2), hours=4, taskId=T1["id"], act="Расчёты и моделирование")
cov("TP-M06-02", "M06: проектная запись привязывается к проекту через задачу M02",
    E1["projectId"] == PID and E1["taskId"] == T1["id"])
E1i = ex.ok("time.interval", id=E1["id"], **{"from": "09:00", "to": "13:00"})
cov("AC-M06-02", "M06: интервал проектной записи пересчитывает часы",
    E1i["hours"] == 4.0 and E1i["attrs"]["interval"]["from"] == "09:00")
cov("AC-M06-07", "M06: пересечение интервалов проектной записи выявляется",
    ex.err("time.nonproject", date=D(-2), activity="Обучение",
           **{"from": "10:00", "to": "11:00"})[1] == "INTERVAL_OVERLAP")
cov("AC-M06-24", "M06: повторная идентичная запись не создаётся без подтверждения",
    ex.err("time.create", date=D(-2), hours=4, taskId=T1["id"], act="Расчёты и моделирование")[1]
    == "DUPLICATE_ENTRY")
dup_ok = ex.ok("time.create", date=D(-2), hours=4, taskId=T1["id"], act="Расчёты и моделирование",
               confirm=True)
cov("AC-M06-24", "M06: подтверждённое повторное списание создаётся", bool(dup_ok["id"]))
adm.ok("resource.update", userId="u6", absence={"from": D(-3), "to": D(-3), "reason": "Отгул"})
cov("TP-M06-08", "M06: списание в период недоступности сотрудника требует подтверждения",
    ex2.err("time.create", date=D(-3), hours=2, taskId=T3["id"], act="Расчёты и моделирование")[1]
    == "ABSENT_DAY")
absent_ok = ex2.ok("time.create", date=D(-3), hours=2, taskId=T3["id"], act="Расчёты и моделирование",
                   confirm=True)
cov("TP-M06-08", "M06: подтверждённое списание в период недоступности фиксируется",
    bool(absent_ok and absent_ok["id"]))
RC = adm.ok("rcal.save", name=MARK + " календарь", workdays=[1, 2, 3, 4, 5, 6, 7], hoursPerDay=8)
RES = adm.ok("res.save", name=MARK + " расчётчик", kind="Персональный", userId="u5", calendarId=RC["id"])
adm.ok("asg.save", resourceId=RES["id"], taskId=T1["id"], start=D(-10), end=D(5), hours=20, units=100)
cov("TP-M06-09", "M06: списание на задачу с чужим назначением M05 требует подтверждения",
    ex2.err("time.create", date=D(-4), hours=1, taskId=T1["id"], act="Расчёты и моделирование")[1]
    == "NO_ASSIGNMENT")
norm_hit = False
for k in range(4):
    r = ex.err("time.nonproject", date=D(-6), hours=4, activity="Административная деятельность")
    if r[1] == "NORM_EXCEEDED":
        norm_hit = True
        break
    ex.ok("time.nonproject", date=D(-6), hours=4, activity="Административная деятельность", confirm=True)
cov("AC-M06-08", "M06: превышение нормы дня выдаёт предупреждение с подтверждением", norm_hit)

print("== M06: таймер с серверным состоянием ==")
tm = ex.ok("time.timer", op="start", taskId=T1["id"], activity="Расчёты и моделирование", note="Замер")
cov("AC-M06-03", "M06: таймер запускается и хранит состояние на сервере", tm["startedAt"] > 0)
cov("AC-M06-03", "M06: повторный запуск таймера запрещён",
    ex.err("time.timer", op="start")[1] == "TIMER_RUNNING")
ex_new = Client("novikov")                      # новый сеанс — имитация перезапуска браузера
st = ex_new.ok("time.timer", op="status")
cov("AC-M06-04", "M06: состояние таймера восстанавливается в новом сеансе",
    st["startedAt"] == tm["startedAt"] and st["elapsedMin"] >= 0)
stopped = ex_new.ok("time.timer", op="stop")
cov("AC-M06-03", "M06: остановка таймера создаёт запись трудозатрат",
    stopped["hours"] > 0 and stopped["attrs"]["timer"]["startedAt"] == tm["startedAt"])
cov("AC-M06-03", "M06: остановка незапущенного таймера отклоняется",
    ex_new.err("time.timer", op="stop")[1] == "NO_TIMER")
ex.ok("time.timer", op="start", activity="Совещания")
cov("AC-M06-03", "M06: таймер отменяется без создания записи", ex.ok("time.timer", op="cancel") is True)

print("== M06: представления, план/факт, контроль превышения ==")
day = ex.ok("time.views", view="day", date=D(-1))
cov("AC-M06-18", "M06: представление «день» согласовано с исходными записями",
    day["totals"]["all"] == round(sum(e["hours"] for e in day["entries"]), 2)
    and day["byDay"][D(-1)] == day["totals"]["all"])
week = ex.ok("time.views", view="week", date=D(-1))
month = ex.ok("time.views", view="month", date=D(-1))
cov("AC-M06-18", "M06: сводные значения недели и месяца соответствуют записям",
    week["totals"]["all"] == round(sum(week["byDay"].values()), 2)
    and month["totals"]["all"] == round(sum(month["byDay"].values()), 2)
    and month["period"]["from"] <= D(-1) <= month["period"]["to"])
cov("AC-M06-06", "M06: непроектные часы выделяются в отдельные итоги",
    week["totals"]["nonProject"] > 0 and "Непроектные" in week["byProject"])
cov("AC-M06-15", "M06: полнота учёта рассчитывается по рабочим дням периода",
    week["completeness"]["workdays"] == week["norm"]["workdays"]
    and 0 <= week["completeness"]["pct"] <= 100)
cov("TP-M06-33", "M06: KPI представлений согласованы с суммами по статусам",
    abs(week["totals"]["all"] - (week["totals"]["approved"] + week["totals"]["draft"]
                                 + week["totals"]["sent"] + week["totals"]["rejected"])) < 0.01)
proj_view = ex.ok("time.views", view="projects", **{"from": D(-10), "to": D(0)})
act_view = ex.ok("time.views", view="activities", **{"from": D(-10), "to": D(0)})
cov("AC-M06-18", "M06: аналитика по проектам и активностям совпадает с общим итогом",
    round(sum(proj_view["byProject"].values()), 2) == proj_view["totals"]["all"]
    and round(sum(act_view["byActivity"].values()), 2) == act_view["totals"]["all"])
pf = adm.ok("time.planfact", **{"from": D(-10), "to": D(5)})
row1 = next(r for r in pf["rows"] if r["taskId"] == T1["id"])
cov(["AC-M06-16", "TP-M06-19", "TP-M06-20"], "M06: план/факт и отклонение рассчитываются по задаче",
    row1["plan"] == 20 and row1["deviation"] == round(row1["fact"] - 20, 2))
WEEK_FROM = adm.ok("time.views", view="week")["period"]["from"]
T4 = adm.ok("task.create", projectId=PID, title=MARK + " задача с малым планом", assignee="u5",
            priority="Средний", start=D(-10), end=D(5), planHours=1, initialStatus="Готова к выполнению")
zero = ex.ok("time.create", date=WEEK_FROM, hours=1, taskId=T2["id"], act="Расчёты и моделирование")
ex.ok("time.status", id=zero["id"], to="Отправлена")
z_app = adm.ok("time.status", id=zero["id"], to="Утверждена", comment="Принято")
cov("TP-M06-13", "M06: запись трудозатрат подтверждается руководителем",
    z_app["status"] == "Утверждена" and z_app.get("approvedBy") == "u1")
over_entry = ex.ok("time.create", date=WEEK_FROM, hours=3, taskId=T4["id"], act="Расчёты и моделирование",
                   confirm=True)
ex.ok("time.status", id=over_entry["id"], to="Отправлена")
adm.ok("time.status", id=over_entry["id"], to="Утверждена", comment="Принято")
pf2 = adm.ok("time.planfact", **{"from": D(-10), "to": D(5)})
row2 = next(r for r in pf2["rows"] if r["taskId"] == T2["id"])
cov("AC-M06-17", "M06: нулевой план не приводит к делению на ноль",
    row2["plan"] == 0 and row2["deviationPct"] is None)
# Норма дня превышается явно (1 + 3 + 8 = 12 ч), а не за счёт записей, оставшихся от прошлых
# прогонов: раньше проверка проходила лишь когда неделя WEEK_FROM уже была заполнена.
big = ex.ok("time.create", date=WEEK_FROM, hours=8, taskId=T4["id"], act="Расчёты и моделирование",
            confirm=True)
ex.ok("time.status", id=big["id"], to="Отправлена")
adm.ok("time.status", id=big["id"], to="Утверждена", comment="Принято")
over = ex.ok("time.overrun", date=WEEK_FROM)
cov(["TP-M06-21", "TP-M06-22", "AC-M06-08"], "M06: контроль превышения формирует предупреждения по нормам",
    over["total"] >= 1 and any(w["type"] == "dayNorm" for w in over["warnings"]))
ov5 = adm.ok("time.overrun", date=WEEK_FROM, userId="u5")
cov("TP-M06-21", "M06: перерасход по задаче выявляется контролем превышения",
    any(w["type"] == "taskOverrun" and w["taskId"] == T4["id"] for w in ov5["warnings"])
    and pf2["overruns"] >= 1 and pf2["zeroPlan"] >= 1)

print("== M06: согласование записей ==")
E2 = ex.ok("time.create", date=D(-7), hours=3, taskId=T1["id"], act="Расчёты и моделирование")
ex.ok("time.status", id=E2["id"], to="Отправлена")
cov("AC-M06-11", "M06: отклонение записи требует причины",
    pm.err("time.status", id=E2["id"], to="Отклонена")[1] == "NEED_REASON")
rej = pm.ok("time.status", id=E2["id"], to="Отклонена", reason="Не подтверждён объём работ")
cov("AC-M06-11", "M06: причина отклонения сохраняется в записи",
    rej["status"] == "Отклонена" and rej["attrs"]["rejection"]["reason"] == "Не подтверждён объём работ")
resend = ex.ok("time.status", id=E2["id"], to="Отправлена")
cov("AC-M06-12", "M06: повторная отправка возвращает запись в процесс согласования",
    resend["status"] == "Отправлена"
    and any(h["action"] == "Повторная отправка" for h in resend["attrs"]["history"]))
ex2.ok("time.status", id=absent_ok["id"], to="Отправлена")
cov("TP-M06-29", "M06: исполнитель не имеет права утверждения чужих трудозатрат",
    ex.err("time.status", id=absent_ok["id"], to="Утверждена")[1] == "FORBIDDEN")
PE = pm.ok("time.create", date=WEEK_FROM, hours=2, taskId=T5["id"], act="Расчёты и моделирование",
           confirm=True)
pm.ok("time.status", id=PE["id"], to="Отправлена")
cov("TP-M06-29", "M06: нельзя утверждать собственные трудозатраты",
    pm.err("time.status", id=PE["id"], to="Утверждена")[1] == "SELF_APPROVAL")
E3 = ex.ok("time.create", date=D(-8), hours=2, taskId=T1["id"], act="Расчёты и моделирование")
bulk = pm.ok("time.bulkApprove", ids=[E2["id"], E3["id"]], decision="approve", comment="Проверено")
cov("AC-M06-20", "M06: массовое утверждение проверяет каждую запись и ведёт протокол отказов",
    bulk["updated"] == 1 and len(bulk["failed"]) == 1
    and bulk["failed"][0]["id"] == E3["id"])
notes = ex.ok("notif.list", limit=200)
cov("AC-M06-22", "M06: смежные участники получают уведомления о результате согласования",
    any(n["type"] == "time.result" for n in notes["items"]))
hist = ex.ok("time.history", id=E2["id"])
cov("TP-M06-28", "M06: история записи трудозатрат отображается с событиями журнала",
    len(hist["events"]) >= 2 and hist["entry"]["id"] == E2["id"])
rev3 = ex.ok("time.history", id=E3["id"])["entry"]["revision"]
ex.ok("time.update", id=E3["id"], hours=5, expectedRevision=rev3)
stale = ex.err("time.update", id=E3["id"], hours=6, expectedRevision=rev3)
cov("TP-M06-31", "M06: одновременное редактирование записи разрешается по ревизии",
    stale[0] == 409 and stale[1] in ("REVISION_CONFLICT", "CONFLICT", "STALE_REVISION"))

print("== M06: табель, закрытие периода, корректировка ==")
# Табель — за ту же неделю, что и записи: привязка к D(-1) ломала проверку, если прогон
# попадал на понедельник (вчерашний день уже в предыдущей неделе).
SH = ex.ok("sheet.create", date=WEEK_FROM, kind="week")
cov(["TP-M06-10", "AC-M06-09"], "M06: табель создаётся за период с итогами часов",
    SH["status"] == "Заполнен" and SH["hours"] > 0 and SH["norm"] > 0)
cov("TP-M06-10", "M06: повторный табель за тот же период не создаётся",
    ex.err("sheet.create", date=WEEK_FROM, kind="week")[1] == "SHEET_EXISTS")
E4 = ex.ok("time.create", date=WEEK_FROM, hours=1, taskId=T1["id"], act="Расчёты и моделирование",
           confirm=True)
filled = ex.ok("sheet.fill", id=SH["id"])
cov("TP-M06-11", "M06: табель перезаполняется новыми записями периода",
    E4["id"] in filled["entries"] and filled["hours"] > SH["hours"])
submitted = ex.ok("sheet.submit", id=SH["id"])
cov("TP-M06-11", "M06: отправка табеля переводит черновики в статус «Отправлена»",
    submitted["status"] == "Отправлен"
    and all(e["status"] != "Черновик" for e in adm.ok("sheet.card", id=SH["id"])["entries"]))
pm_notes = pm.ok("notif.list", limit=200)
cov("AC-M06-22", "M06: согласующие получают уведомление о табеле",
    any(n["type"] == "time.sheet" and n["obj_id"] == SH["id"] for n in pm_notes["items"]))
cov("TP-M06-29", "M06: исполнитель не имеет права утверждения табеля",
    ex.err("sheet.approve", id=SH["id"])[1] == "FORBIDDEN")
SH2 = pm.ok("sheet.create", date=WEEK_FROM, kind="week")
pm.ok("sheet.submit", id=SH2["id"])
cov("TP-M06-29", "M06: нельзя утверждать собственный табель",
    pm.err("sheet.approve", id=SH2["id"])[1] == "SELF_APPROVAL")
cov("TP-M06-29", "M06: табель утверждается согласующим, не являющимся владельцем",
    head.ok("sheet.approve", id=SH2["id"], decision="approve", comment="Согласовано")["status"]
    == "Утверждён")
back = pm.ok("sheet.approve", id=SH["id"], decision="reject", comment="Уточнить непроектные работы")
cov("TP-M06-15", "M06: табель возвращается на доработку с решением согласующего",
    back["status"] == "Возвращён" and back["route"][0]["status"] == "Возвращено")
ex.ok("sheet.fill", id=SH["id"])
ex.ok("sheet.submit", id=SH["id"])
appr = pm.ok("sheet.approve", id=SH["id"], decision="approve", comment="Согласовано")
cov("TP-M06-15", "M06: повторно отправленный табель утверждается",
    appr["status"] == "Утверждён" and appr["approvedBy"] == "u3")
closed = pm.ok("sheet.close", id=SH["id"])
cov("TP-M06-17", "M06: отчётный период закрывается после утверждения",
    closed["status"] == "Закрыт" and closed["closedAt"] > 0)
cov("TP-M06-17", "M06: закрытый табель не перезаполняется",
    ex.err("sheet.fill", id=SH["id"])[0] == 400)
entry_id = closed["entries"][0]
before_hours = next(e for e in adm.ok("sheet.card", id=SH["id"])["entries"] if e["id"] == entry_id)["hours"]
corr = pm.ok("sheet.correct", id=SH["id"], entryId=entry_id, hours=round(before_hours + 1, 2),
             reason="Уточнение по акту выполненных работ")
cov(["TP-M06-18", "AC-M06-14"], "M06: корректировка закрытого периода сохраняет исходное значение",
    corr["entry"]["attrs"]["corrections"][0]["before"] == before_hours
    and corr["sheet"]["status"] == "На согласовании")
cov("TP-M06-18", "M06: корректировка закрытого периода требует основания",
    pm.err("sheet.correct", id=SH["id"], entryId=entry_id, hours=2)[0] == 400)
card = adm.ok("sheet.card", id=SH["id"])
cov("TP-M06-18", "M06: процедура корректировки фиксируется в истории табеля",
    len(card["corrections"]) >= 1 and any("Корректировка" in h["action"] for h in card["history"]))
adm.ok("resource.update", userId="u6", clearAbsences=True)
adm.ok("admin.user.block", id="u6", blocked=True)
cov("TP-M06-04", "M06: табель заблокированного сотрудника не создаётся",
    adm.err("sheet.create", date=D(-1), kind="week", userId="u6")[1] == "USER_BLOCKED")
adm.ok("admin.user.block", id="u6", blocked=False)

print("== M06: сохранение данных при потере соединения ==")
REF = "offline-%s-1" % MARK
o1 = ex.ok("time.create", date=D(-6), hours=2, taskId=T1["id"], act="Расчёты и моделирование",
           clientRef=REF, confirm=True)
o2 = ex.ok("time.create", date=D(-6), hours=2, taskId=T1["id"], act="Расчёты и моделирование",
           clientRef=REF, confirm=True)
cov("TP-M06-32", "M06: повторная отправка после сбоя соединения не создаёт дубль",
    o2["id"] == o1["id"] and o2["attrs"]["clientRef"] == REF)
NP_REF = "offline-%s-2" % MARK
n1 = ex.ok("time.nonproject", date=D(-6), hours=1, activity="Обучение", clientRef=NP_REF, confirm=True)
n2 = ex.ok("time.nonproject", date=D(-6), hours=1, activity="Обучение", clientRef=NP_REF, confirm=True)
cov("TP-M06-32", "M06: непроектный черновик восстанавливается без дублирования",
    n2["id"] == n1["id"] and n1["status"] == "Черновик")
reconnect = Client("novikov")
rv = reconnect.ok("time.views", view="day", date=D(-6))
cov("TP-M06-32", "M06: черновик сохраняется на сервере и доступен после переподключения",
    any(e["id"] == o1["id"] for e in rv["entries"])
    and any(e["id"] == n1["id"] for e in rv["entries"]))

print("== M06: импорт, экспорт, журнал, целостность, производительность ==")
imp_src = ("Дата;Часы;Активность;Задача;Комментарий\n"
           "%s;2;Расчёты и моделирование;%s;Импорт корректной строки\n"
           "%s;25;Обучение;;Превышение часов\n"
           "%s;1;Несуществующая активность;;Ошибка справочника\n"
           "%s;1;Расчёты и моделирование;З-999;Несуществующая задача\n") % (
               D(-11), T1["code"], D(-11), D(-11), D(-11))
imp = ex.ok("time.import", data=imp_src)
cov(["TP-M06-23", "TP-M06-24"], "M06: импорт создаёт корректные строки и ведёт протокол ошибок",
    imp["created"] == 1 and len(imp["errors"]) == 3
    and {e["line"] for e in imp["errors"]} == {3, 4, 5})
cov("TP-M06-24", "M06: импорт с некорректным заголовком отклоняется",
    ex.err("time.import", data="Колонка1;Колонка2\n1;2")[1] == "BAD_HEADER")
cov("TP-M06-29", "M06: исполнитель не выгружает трудозатраты в файлы",
    ex.err("time.export", format="csv", **{"from": D(-15), "to": D(0)})[0] == 403)
for fmt, rid in (("pdf", "TP-M06-25"), ("xlsx", "TP-M06-26"), ("csv", "TP-M06-27")):
    f = adm.ok("time.export", format=fmt, userId="u5", **{"from": D(-15), "to": D(0)})
    cov([rid, "AC-M06-23"], "M06: экспорт трудозатрат в %s формируется корректно" % fmt.upper(),
        f["format"] == fmt and len(f["base64"]) > 200 and f["rows"] > 0)
aud = adm.ok("audit.search", module="time", limit=400)
cov("TP-M06-30", "M06: события трудозатрат зафиксированы в журнале M15",
    any("Табель" in e["action"] for e in aud["items"])
    and any("Импорт" in e["action"] for e in aud["items"]))
integ = adm.ok("time.integrity", **{"from": D(-20), "to": D(0)})
cov("TP-M06-34", "M06: целостность связей трудозатрат с M01/M02 подтверждается",
    integ["checked"] > 0 and integ["total"] == 0, "issues=%s" % integ["issues"][:2])
cov("TP-M06-29", "M06: наблюдатель не получает доступ к трудозатратам",
    obs.err("time.views", view="week")[0] == 403)
cov("TP-M06-29", "M06: исполнитель не выполняет массовое утверждение",
    ex.err("time.bulkApprove", ids=[E4["id"]], decision="approve")[0] == 403)
t0 = time.time()
rows = ["Дата;Часы;Активность"] + ["%s;1;Обучение" % D(-12) for _ in range(60)]
imp2 = adm.ok("time.import", data="\n".join(rows))
t_imp = time.time() - t0
t1 = time.time()
v = adm.ok("time.views", view="month", date=D(-1), userId="u1")
t_view = time.time() - t1
t2 = time.time()
pf3 = adm.ok("time.planfact", **{"from": D(-30), "to": D(5)})
t_pf = time.time() - t2
cov("AC-M06-25", "M06: представления и план/факт на контрольном наборе (80+ записей) быстрее 3 с",
    imp2["created"] == 60 and t_view < 3.0 and t_pf < 3.0,
    "view=%.2f planfact=%.2f" % (t_view, t_pf))
check("M06: справочная длительность импорта 60 строк", t_imp < 60, "t=%.1f с" % t_imp)

finish(adm)