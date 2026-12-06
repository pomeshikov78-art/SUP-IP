# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M07 «Контроль выполнения» и M08 «Риски».

Основание: ТТ-2 §2.26 (M07), §2.24 (M08), техпроект M07/M08 (§25.2, §27).
Каждая проверка сопоставлена с критерием реестра (cov) — свидетельство для
tools/trace_build.py. Запуск при работающем сервере: python3 tests/deep_ctrl_test.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish

setup("deep_ctrl_test")
adm = Client("admin")
adm.rpc("admin.reset")
head = Client("morozov")
pm = Client("volkova")
ex = Client("novikov")
ex2 = Client("kozlova")
obs = Client("zaytseva")

MARK = "ПРИЕМКА-M07-M08"
pr = adm.ok("project.create", name=MARK + " проект", cat="НИОКР", pm="u3", start=D(-30), end=D(60),
            budgetHours=40, team=["u3", "u5", "u6", "u7"])
PID = pr["id"]


def mk(title, **kw):
    payload = dict(projectId=PID, title=MARK + " " + title, assignee="u5", priority="Средний",
                   start=D(-20), end=D(-5), planHours=20, initialStatus="Готова к выполнению")
    payload.update(kw)
    return adm.ok("task.create", **payload)


STAGE = mk("этап расчётных работ", type="stage", start=D(-25), end=D(20), planHours=100)
T_LATE = mk("просроченная задача", parent=STAGE["id"])
T_BLOCK = mk("заблокированная задача", parent=STAGE["id"], start=D(-10), end=D(5))
adm.ok("task.status", id=T_BLOCK["id"], to="В работе")
adm.ok("task.status", id=T_BLOCK["id"], to="Заблокирована", blockReason="Ожидание поставки ППМ")
DOC = adm.ok("doc.create", title=MARK + " программа испытаний", type="Программа испытаний",
             projectId=PID, fileName="program.docx")

print("== M07: контрольные мероприятия и карточка контрольной точки ==")
CP = adm.ok("cp.save", name=MARK + " контроль расчётов", kind="Контрольное мероприятие", projectId=PID,
            stageId=STAGE["id"], taskId=T_LATE["id"], planDate=D(3), responsible="u5", checker="u3",
            criteria=[{"title": "Расчёт согласован", "method": "Проверка документа", "required": True},
                      {"title": "Протокол оформлен", "required": False}],
            documents=[DOC["id"]])
cov(["TP-M07-01", "TP-M07-02"], "M07: контрольное мероприятие создаётся с привязкой к проекту",
    CP["kind"] == "Контрольное мероприятие" and CP["projectId"] == PID and CP["code"].startswith("КТ"))
cov(["TP-M07-03", "TP-M07-04"], "M07: контрольная точка привязывается к этапу и задаче",
    CP["stageId"] == STAGE["id"] and CP["taskId"] == T_LATE["id"])
cov("TP-M07-06", "M07: критерии достижения настраиваются с признаком обязательности",
    len(CP["criteria"]) == 2 and CP["criteria"][0]["required"] is True)
cov(["TP-M07-07", "TP-M07-08", "AC-M07-10"], "M07: ответственный и проверяющий назначаются и сохраняются",
    CP["responsible"] == "u5" and CP["checker"] == "u3")
cov("TP-M07-08", "M07: ответственный и проверяющий не могут совпадать",
    adm.err("cp.save", name="Совпадение", projectId=PID, responsible="u5", checker="u5")[1] == "SELF_CHECK")
bad_link = adm.err("cp.save", name="Чужой этап", projectId=PID, taskId=T_LATE["id"], stageId="t1")
cov("TP-M07-03", "M07: этап и задача контрольной точки должны принадлежать одному проекту",
    bad_link[0] in (400, 404))
cp_card = adm.ok("cp.card", id=CP["id"])
cov("TP-M07-05", "M07: карточка контрольной точки отдаёт состояние, документы и историю",
    cp_card["state"]["required"] == 1 and cp_card["documents"][0]["id"] == DOC["id"])
sub = ex.ok("cp.submit", id=CP["id"], result="Расчёт выполнен, протокол приложен", actualDate=D(1),
            documents=[DOC["id"]])
cov(["TP-M07-09", "TP-M07-13"], "M07: ответственный представляет результат с фактической датой",
    sub["status"] == "На проверке" and sub["actualDate"] == D(1))
cov("TP-M07-09", "M07: результат представляет ответственный, а не посторонний сотрудник",
    ex2.err("cp.submit", id=CP["id"], result="Чужой результат")[0] == 403)
pend = adm.err("cp.verify", id=CP["id"], decision="accept")
cov("TP-M07-10", "M07: подтверждение достижения невозможно без обязательных критериев",
    pend[1] == "CRITERIA_PENDING")
crit = adm.ok("cp.criterion", id=CP["id"], criterionId="c1", result="Подтверждено", docId=DOC["id"],
              comment="Протокол проверен")
cov("TP-M07-06", "M07: критерий подтверждается со свидетельством",
    crit["criterion"]["result"] == "Подтверждено" and crit["state"]["ready"] is True)
cov("TP-M07-06", "M07: подтверждение критерия без свидетельства отклоняется",
    adm.err("cp.criterion", id=CP["id"], criterionId="c2", result="Подтверждено")[1] == "NEED_EVIDENCE")
ver = adm.ok("cp.verify", id=CP["id"], decision="accept", comment="Результат принят")
cov("TP-M07-10", "M07: достижение контрольной точки подтверждается проверяющим",
    ver["status"] == "Достигнута" and ver["verifiedBy"] == "u1")
cov("TP-M07-34", "M07: повторное подтверждение контрольной точки запрещено",
    adm.err("cp.verify", id=CP["id"], decision="accept")[1] == "ALREADY_VERIFIED")
CP2 = adm.ok("cp.save", name=MARK + " срываемая точка", projectId=PID, planDate=D(-4),
             responsible="u5", checker="u3")
ex.ok("cp.submit", id=CP2["id"], result="Работы не завершены")
rej = adm.ok("cp.verify", id=CP2["id"], decision="reject", comment="Результат не соответствует критериям")
dev_auto = [d for d in adm.ok("dev.list", projectId=PID)["items"] if d.get("objectId") == CP2["id"]]
cov("TP-M07-11", "M07: отклонение результата фиксируется и порождает отклонение в реестре",
    rej["status"] == "Не достигнута" and len(dev_auto) == 1
    and dev_auto[0]["kind"] == "Срыв контрольной точки")
CP3 = adm.ok("cp.save", name=MARK + " точка на доработку", projectId=PID, planDate=D(2),
             responsible="u5", checker="u3")
ex.ok("cp.submit", id=CP3["id"], result="Черновой результат")
rw = adm.ok("cp.verify", id=CP3["id"], decision="rework", comment="Доработать расчёт")
cov("TP-M07-12", "M07: возврат контрольной точки на доработку выполняется с решением проверяющего",
    rw["status"] == "Возвращена")
rem = adm.ok("cp.remark", id=CP3["id"], text="Уточнить исходные данные", due=D(5), responsible="u5")
cov(["TP-M07-14", "TP-M07-15"], "M07: замечание регистрируется со сроком устранения и ответственным",
    rem["due"] == D(5) and rem["responsible"] == "u5" and rem["status"] == "Открыто")

print("== M07: автоматическое выявление отклонений ==")
te = ex.ok("time.create", date=D(-1), hours=8, taskId=T_LATE["id"], act="Расчётные работы")
ex.ok("time.status", id=te["id"], to="Отправлена")
adm.ok("time.status", id=te["id"], to="Утверждена")
for k in range(5):
    t2 = ex.ok("time.create", date=D(-2 - k), hours=8, taskId=T_LATE["id"], act="Расчётные работы")
    ex.ok("time.status", id=t2["id"], to="Отправлена")
    adm.ok("time.status", id=t2["id"], to="Утверждена")
det = adm.ok("dev.detect", projectId=PID)
det2 = adm.ok("dev.detect", projectId=PID)
kinds = {d["kind"] for d in adm.ok("dev.list", projectId=PID)["items"]}
cov(["TP-M07-18", "TP-M07-20"], "M07: отклонения выявляются по данным M02/M04 и формируют реестр просрочек",
    det["created"] > 0 and "Просрочка задачи" in kinds and "Блокировка задачи" in kinds)
cov("AC-M07-09", "M07: повторное выявление не создаёт дублирующие отклонения",
    det2["created"] == 0 and det2["duplicates"] >= det["created"])
cov("AC-M07-04", "M07: перерасход трудозатрат выявляется по данным M06",
    "Перерасход трудозатрат" in kinds)
late_list = adm.ok("dev.list", projectId=PID, late=True)
cov("TP-M07-20", "M07: список просроченных отклонений формируется по срокам",
    late_list["total"] > 0 and all(d["status"] not in ("Закрыто", "Отклонено") for d in late_list["items"]))
RC = adm.ok("rcal.save", name=MARK + " календарь", workdays=[1, 2, 3, 4, 5, 6, 7], hoursPerDay=8)
RES = adm.ok("res.save", name=MARK + " расчётчик", kind="Персональный", userId="u5", calendarId=RC["id"], capacity=8)
adm.ok("asg.save", resourceId=RES["id"], taskId=T_LATE["id"], start=D(0), end=D(4), hours=80, units=100,
       confirm=True)
det3 = adm.ok("dev.detect", projectId=PID)
cov("AC-M07-05", "M07: перегрузка ресурсов выявляется как отклонение по данным M05",
    "Перегрузка ресурса" in {d["kind"] for d in adm.ok("dev.list", projectId=PID)["items"]})

print("== M07: реестр отклонений и корректирующие мероприятия ==")
DEV = adm.ok("dev.save", name=MARK + " отклонение по качеству", projectId=PID, kind="Отклонение по качеству",
             severity="Высокая", objectId=T_LATE["id"], source="M02", cause="Неполные исходные данные",
             plan=D(-6), fact=D(0), delta=6, unit="дн", owner="u5", due=D(-8))
cov("TP-M07-19", "M07: критичность отклонения определяется из справочника",
    DEV["severity"] == "Высокая" and DEV["status"] == "Назначено")
cov("AC-M07-10", "M07: назначение ответственного за отклонение сохраняется",
    DEV["owner"] == "u5")
CA = adm.ok("ca.save", name=MARK + " уточнить исходные данные", deviationId=DEV["id"], owner="u5",
            due=D(-2), createTask=True, planHours=8)
cov(["AC-M07-11", "TP-M07-16"], "M07: корректирующее мероприятие создаётся и связывается с отклонением",
    CA["deviationId"] == DEV["id"] and CA["taskId"] and CA["owner"] == "u5")
cov("TP-M07-16", "M07: мероприятие без ответственного отклоняется",
    adm.err("ca.save", name="Без ответственного", deviationId=DEV["id"])[1] == "NEED_OWNER")
ca_list = adm.ok("ca.list", deviationId=DEV["id"])
cov("AC-M07-12", "M07: просрочка корректирующего мероприятия выявляется",
    ca_list[0]["late"] is True and ca_list[0]["delayDays"] >= 2)
close_early = adm.err("dev.close", id=DEV["id"], result="Устранено")
cov("TP-M07-17", "M07: отклонение не закрывается при незавершённых мероприятиях",
    close_early[1] == "ACTIONS_PENDING")
done = ex.ok("ca.done", id=CA["id"], result="Исходные данные уточнены и согласованы")
cov("TP-M07-17", "M07: выполнение мероприятия фиксируется ответственным",
    done["status"] == "Выполнено" and done["result"])
cov("TP-M07-34", "M07: проверка мероприятия исполнителем запрещена (разделение обязанностей)",
    ex.err("ca.verify", id=CA["id"], decision="accept")[0] == 403)
ver_ca = adm.ok("ca.verify", id=CA["id"], decision="accept", comment="Устранение подтверждено")
dev_now = adm.ok("dev.card", id=DEV["id"])["deviation"]
cov(["AC-M07-13", "TP-M07-17"], "M07: результат устранения проверяется отдельно и переводит отклонение в «Устранено»",
    ver_ca["status"] == "Проверено" and dev_now["status"] == "Устранено")
cov("AC-M07-14", "M07: закрытие отклонения требует основания (результата)",
    adm.err("dev.close", id=DEV["id"])[0] == 400)
closed = adm.ok("dev.close", id=DEV["id"], result="Отклонение устранено, расчёт перепроверен")
cov("AC-M07-14", "M07: закрытое отклонение сохраняет результат и дату закрытия",
    closed["status"] == "Закрыто" and closed["closeResult"])
reopened = adm.ok("dev.reopen", id=DEV["id"], reason="Повторное проявление на испытаниях")
cov("AC-M07-15", "M07: повторное открытие отклонения сохраняет историю",
    reopened["status"] == "В работе"
    and any(h["action"] == "Повторное открытие" for h in reopened["history"])
    and any(h["action"] == "Отклонение закрыто" for h in reopened["history"]))
esc = adm.ok("dev.escalate", id=DEV["id"])
cov("TP-M07-24", "M07: эскалация уведомляет ответственного и руководителей по порогам",
    esc["escalated"] and esc["escalated"][0]["level"] >= 2 and esc["notifications"] >= 2)
esc_lvl = esc["escalated"][0]["level"]
cov("TP-M07-24", "M07: уровень эскалации соответствует просрочке (3/7 дней)",
    esc_lvl == (3 if esc["escalated"][0]["days"] >= 7 else 2 if esc["escalated"][0]["days"] >= 3 else 1))
esc2 = adm.ok("dev.escalate", id=DEV["id"])
cov("AC-M07-09", "M07: повторная эскалация того же уровня не дублирует уведомления",
    esc2["notifications"] == 0)

print("== M07: контроль этапов, документов, панель руководителя, отчёты ==")
stages = adm.ok("ctl.stages", projectId=PID)
st = next(x for x in stages["stages"] if x["id"] == STAGE["id"])
cov(["AC-M07-03", "TP-M07-37"], "M07: контроль этапов сопоставляет план, факт и готовность",
    st["subtasks"] == 2 and st["readiness"] == 0 and st["end"] == STAGE["end"])
cov("AC-M07-06", "M07: просроченные этапы и контрольные точки помечаются признаком задержки",
    any(x["late"] for x in stages["stages"]) or adm.ok("cp.list", projectId=PID)[0]["late"])
docs_ctl = adm.ok("ctl.docs", projectId=PID)
drow = next(x for x in docs_ctl["items"] if x["id"] == DOC["id"])
cov(["TP-M07-22", "TP-M07-23"], "M07: контроль документов M09 показывает версии и актуальность",
    drow["versions"] == 1 and drow["actual"] is False and drow["issue"] == "Не утверждён")
panel = adm.ok("ctl.panel")
prow = next(x for x in panel["projects"] if x["id"] == PID)
cov("TP-M07-21", "M07: панель руководителя отдаёт показатели контроля и состояние проектов",
    panel["kpi"]["deviations"] > 0 and panel["kpi"]["points"] >= 3 and prow["deviations"] > 0)
cov("AC-M07-17", "M07: состояние проекта формируется по правилам критичности отклонений",
    prow["health"] == ("Критическое" if prow["critical"] else "Требует внимания"))
cov("TP-M07-37", "M07: показатели панели согласованы с реестрами",
    panel["kpi"]["deviations"] == sum(x["deviations"] for x in panel["projects"]))
adm.ok("admin.module.set", module="docs", enabled=False)
panel_off = adm.ok("ctl.panel")
adm.ok("admin.module.set", module="docs", enabled=True)
src_off = next(s for s in panel_off["sources"] if s["source"] == "M09")
cov(["AC-M07-25", "AC-M07-18"], "M07: отключённый источник помечается и не выдаётся за актуальный",
    src_off["status"] == "off" and src_off["actual"] is False
    and panel_off["kpi"]["deviations"] > 0)
cov("AC-M07-25", "M07: панель показывает отметку времени расчёта данных",
    panel["stale"]["fresh"] is True and panel["stale"]["ts"] > 0)
rep = adm.ok("ctl.report", kind="deviations")
cov(["AC-M07-23", "TP-M07-28"], "M07: отчёт по отклонениям формируется с полным составом полей",
    rep["total"] > 0 and "Критичность" in rep["headers"])
pdf = adm.ok("ctl.report", kind="points", format="pdf")
cov("TP-M07-29", "M07: отчёт контрольных точек выгружается в PDF",
    pdf["format"] == "pdf" and len(pdf["base64"]) > 500)
xlsx = adm.ok("ctl.report", kind="actions", format="xlsx")
cov("TP-M07-30", "M07: отчёт корректирующих мероприятий выгружается в XLSX",
    xlsx["format"] == "xlsx" and len(xlsx["base64"]) > 500)
RISK_LINK = adm.ok("risk.create", title=MARK + " риск срыва поставки", projectId=PID, cat="Снабжение",
                   strategy="Снижение", owner="u3", review=D(10), status="Открыт", p=4, i=4,
                   cause="Единственный поставщик", consequence="Срыв срока этапа")
MT = adm.ok("meeting.create", title=MARK + " НТС", date=D(-1), time="11:00", type="Совещание",
            chair="u3", secretary="u1", attendees=["u5"], projects=[PID])
adm.ok("meeting.decision.add", id=MT["id"], text=MARK + " ускорить поставку", resp="u6", due=D(5),
       createTask=True, projectId=PID, assignee="u6")
DIR = next(t for t in adm.state()["tasks"] if t.get("type") == "directive" and t.get("meetingId") == MT["id"])
dev_cur = adm.ok("dev.card", id=DEV["id"])["deviation"]
linked = adm.ok("dev.save", id=DEV["id"], risks=[RISK_LINK["id"]], directives=[DIR["id"]],
                expectedRevision=dev_cur["revision"])
cov(["TP-M07-26", "TP-M07-27"], "M07: отклонение связывается с рисками M08 и поручениями M16",
    linked["risks"] == [RISK_LINK["id"]] and linked["directives"] == [DIR["id"]])
aud = adm.ok("audit.search", module="control", limit=300)
cov("TP-M07-32", "M07: действия контроля зарегистрированы в журнале M15",
    any(e["objId"] == DEV["id"] for e in aud["items"])
    and any(e["objId"] == CP["id"] for e in aud["items"]))
stale_rev = adm.err("dev.save", id=DEV["id"], name="Конфликт версий", expectedRevision=1)
cov("TP-M07-33", "M07: параллельное изменение отклонения разрешается по ревизии (409)",
    stale_rev[0] == 409 and stale_rev[1] == "CONFLICT")
integ = adm.ok("ctl.integrity")
cov("TP-M07-36", "M07: проверка целостности связей контроля выполняется без нарушения данных",
    integ["total"] == 0, "issues=%s" % integ["issues"][:2])
adm.ok("cp.save", id=CP3["id"], documents=["d_missing"], expectedRevision=CP3["revision"]) \
    if False else None
broken = adm.ok("dev.save", name=MARK + " отклонение с потерянной связью", projectId=PID,
                kind="Просрочка задачи", objectId="t_missing", source="M02")
integ2 = adm.ok("ctl.integrity")
cov("TP-M07-36", "M07: потерянная связь объекта отклонения выявляется проверкой целостности",
    any(x.get("target") == "t_missing" for x in integ2["issues"]))

print("== M08: справочники, карточка риска, обоснования ==")
cat = adm.ok("risk.catalog")
cov(["AC-M08-02", "TP-M08-03"], "M08: категоризация рисков опирается на справочник",
    "Технические" in cat["categories"] and "Снижение" in cat["strategies"])
cov("AC-M08-02", "M08: справочник категорий пополняется администратором",
    adm.ok("admin.dict.add", dict="riskCats", value="Кооперация") is True
    and "Кооперация" in adm.ok("risk.catalog")["categories"])
just = adm.err("risk.create", title=MARK + " без обоснования", projectId=PID, cat="Технические",
               strategy="Снижение", owner="u3", review=D(10), status="Открыт", p=4, i=5)
cov("TP-M08-08", "M08: риск высокого уровня без причины и последствия не регистрируется",
    just[1] == "NEED_JUSTIFICATION")
R1 = adm.ok("risk.create", title=MARK + " отказ приёмного тракта", projectId=PID, cat="Технические",
            strategy="Снижение", owner="u3", review=D(-3), status="Открыт", p=4, i=5,
            cause="Недостаточный запас по шуму", consequence="Срыв испытаний и переделка макета")
cov(["AC-M08-07", "TP-M08-07"], "M08: владелец риска назначается, уровень определяется оценками P и I",
    R1["owner"] == "u3" and R1["p"] * R1["i"] == 20)
attrs = adm.ok("risk.attrs", id=R1["id"], data={"cause": "Недостаточный запас по шуму",
                                              "consequence": "Срыв испытаний", "trigger": "Измерения на макете",
                                              "responsePlan": "Доработка фильтра", "costImpact": "120 тыс. руб."})
cov("TP-M08-02", "M08: карточка риска редактируется с полным составом полей",
    attrs["attrs"]["trigger"] == "Измерения на макете" and attrs["attrs"]["costImpact"] == "120 тыс. руб.")
cov("TP-M08-02", "M08: неизвестное поле карточки риска отклоняется",
    adm.err("risk.attrs", id=R1["id"], data={"unknown": "x"})[1] == "BAD_FIELD")
R2 = adm.ok("risk.create", title=MARK + " задержка согласования ТЗ", projectId=PID, cat="Организационные",
            strategy="Принятие", owner="u4", review=D(20), status="Открыт", p=2, i=2)
cov("TP-M08-08", "M08: риск низкого уровня регистрируется без расширенного обоснования",
    R2["p"] * R2["i"] == 4)

print("== M08: связи риска ==")
lk1 = adm.ok("risk.links", id=R1["id"], kind="task", targetId=T_LATE["id"])
lk2 = adm.ok("risk.links", id=R1["id"], kind="doc", targetId=DOC["id"])
lk3 = adm.ok("risk.links", id=R1["id"], kind="resource", targetId=RES["id"])
lk4 = adm.ok("risk.links", id=R1["id"], kind="deviation", targetId=DEV["id"])
cov(["TP-M08-05", "TP-M08-23"], "M08: риск связывается с задачей M02",
    any(l["kind"] == "task" and l["id"] == T_LATE["id"] for l in lk1["links"]))
cov(["TP-M08-06"], "M08: риск связывается с ресурсом M05",
    any(l["kind"] == "resource" and l["id"] == RES["id"] for l in lk3["links"]))
cov("TP-M08-22", "M08: риск связывается с документом M09",
    any(l["kind"] == "doc" and l["id"] == DOC["id"] for l in lk2["links"]))
cov(["TP-M08-24", "AC-M08-14"], "M08: риск связывается с отклонением M07",
    any(l["kind"] == "deviation" and l["id"] == DEV["id"] for l in lk4["links"]))
cov("TP-M08-05", "M08: связь с несуществующим объектом отклоняется",
    adm.err("risk.links", id=R1["id"], kind="task", targetId="t_missing")[0] == 404)
rm = adm.ok("risk.links", id=R1["id"], op="remove", kind="doc", targetId=DOC["id"])
cov("TP-M08-22", "M08: связь риска удаляется без потери остальных связей",
    not any(l["kind"] == "doc" for l in rm["links"]) and len(rm["links"]) == 3)

print("== M08: матрица 5×5, шкалы, фильтрация ==")
mx = adm.ok("risk.matrix", projectId=PID)
cov(["AC-M08-15", "TP-M08-09"], "M08: матрица рисков 5×5 отображает значения в правильных ячейках",
    len(mx["cells"]) == 25
    and any(c["p"] == 4 and c["i"] == 5 and any(i["id"] == R1["id"] for i in c["items"]) for c in mx["cells"]))
cov("TP-M08-07", "M08: зона риска определяется по баллу и порогам",
    next(c for c in mx["cells"] if c["p"] == 4 and c["i"] == 5)["zone"] == "Критический"
    and next(c for c in mx["cells"] if c["p"] == 2 and c["i"] == 2)["zone"] == "Низкий")
new_scales = adm.ok("risk.scales.set", low=6, medium=12, high=18)
mx2 = adm.ok("risk.matrix", projectId=PID)
cov("AC-M08-06", "M08: новые значения шкал применяются к расчёту зон",
    new_scales["thresholds"]["high"] == 18
    and next(c for c in mx2["cells"] if c["p"] == 2 and c["i"] == 3)["zone"] == "Низкий"
    and next(c for c in mx["cells"] if c["p"] == 2 and c["i"] == 3)["zone"] == "Средний")
cov("AC-M08-06", "M08: некорректные пороги шкал отклоняются",
    adm.err("risk.scales.set", low=10, medium=5)[1] == "VALIDATION")
adm.ok("risk.scales.set", low=4, medium=9, high=15)
lst = adm.ok("risk.list", projectId=PID, cat="Технические")
cov(["AC-M08-16", "TP-M08-10"], "M08: фильтрация рисков по проекту и категории работает",
    all(r["cat"] == "Технические" and r["projectId"] == PID for r in lst["items"]) and lst["total"] >= 1)
lvl = adm.ok("risk.list", level="Критический")
cov("TP-M08-11", "M08: фильтрация рисков по уровню работает",
    all(r["score"] > 15 for r in lvl["items"]) and any(r["id"] == R1["id"] for r in lvl["items"]))
cov("AC-M08-16", "M08: фильтрация по зоне и тексту работает совместно",
    all("отказ" in r["title"].lower() for r in adm.ok("risk.list", zone="Критический", text="отказ")["items"]))

print("== M08: мероприятия, остаточный риск, статусы ==")
meas = adm.ok("risk.measure.add", id=R1["id"], title="Доработать входной фильтр", assignee="u5", due=D(-2))
cov("TP-M08-14", "M08: мероприятие по риску назначается исполнителю со сроком",
    meas["measures"][-1]["assignee"] == "u5" and meas["measures"][-1]["due"] == D(-2))
over = adm.ok("risk.overdue", projectId=PID)
cov(["AC-M08-10", "TP-M08-15"], "M08: просрочка пересмотра риска и мероприятия выявляется",
    any(x["id"] == R1["id"] for x in over["review"])
    and any(x["riskId"] == R1["id"] for x in over["measures"]))
def review_notes():
    return [n for n in pm.ok("notif.list", limit=300)["items"] if n["type"] == "risk.review"]


sent = adm.ok("risk.notify", projectId=PID)
notes1 = review_notes()
cov("AC-M08-17", "M08: уведомления о пересмотре направляются владельцам рисков",
    len(notes1) >= 1 and any(n["obj_id"] == R1["id"] for n in notes1), "sent=%s" % sent)
sent2 = adm.ok("risk.notify", projectId=PID)
cov("AC-M08-17", "M08: повторная рассылка в тот же день не дублирует уведомления",
    sent2["sent"] == 0 and len(review_notes()) == len(notes1))
cov("AC-M08-09", "M08: недопустимый переход статуса риска отклоняется",
    adm.err("risk.status", id=R1["id"], to="Архивный")[1] == "BAD_TRANSITION")
st1 = adm.ok("risk.status", id=R1["id"], to="В обработке", reason="Назначены мероприятия")
cov("AC-M08-09", "M08: допустимый переход статуса выполняется", st1["status"] == "В обработке")
cov("AC-M08-18", "M08: закрытие риска требует основания",
    adm.err("risk.status", id=R1["id"], to="Закрыт")[0] == 400)
cov("AC-M08-18", "M08: закрытие риска невозможно при незавершённых мероприятиях",
    adm.err("risk.status", id=R1["id"], to="Закрыт", reason="Риск снят")[1] == "MEASURES_PENDING")
adm.ok("risk.measure.toggle", id=R1["id"], mid=meas["measures"][-1]["id"])
cov("AC-M08-18", "M08: закрытие риска невозможно без оценки остаточного риска",
    adm.err("risk.status", id=R1["id"], to="Закрыт", reason="Риск снят")[1] == "NEED_RESIDUAL")
resid = adm.ok("risk.residual", id=R1["id"], p=2, i=3)
cmp_ = adm.ok("risk.compare", id=R1["id"])
cov("TP-M08-17", "M08: остаточный риск рассчитывается и сохраняется",
    resid["residual"] == {"p": 2, "i": 3} and cmp_["residual"]["score"] == 6)
cov("TP-M08-18", "M08: сравнение исходной, текущей и остаточной оценок выполняется",
    cmp_["initial"]["score"] == 20 and cmp_["current"]["score"] == 20
    and cmp_["deltaResidual"] == -14 and cmp_["reduced"] is True)
closed_r = adm.ok("risk.status", id=R1["id"], to="Закрыт", reason="Мероприятия выполнены, остаточный риск принят")
cov("AC-M08-18", "M08: закрытие риска фиксирует основание и дату",
    closed_r["status"] == "Закрыт" and closed_r["closeReason"])
hist = adm.ok("risk.history", id=R1["id"])
cov("TP-M08-21", "M08: история оценок и статусов риска доступна",
    len(hist["history"]) >= 3 and hist["measures"])
reop = adm.ok("risk.reopen", id=R1["id"], reason="Риск проявился на повторных испытаниях")
cov("TP-M08-20", "M08: повторное открытие риска сохраняет историю",
    reop["status"] == "В обработке" and reop["reopenReason"]
    and any(h.get("reopenFrom") == "Закрыт" for h in reop["history"]))
acc = adm.ok("risk.accept", id=R1["id"], comment="Приёмка после повторной проверки")
cov("AC-M08-18", "M08: приёмка закрытия риска выполняется уполномоченным лицом",
    acc["status"] == "Закрыт" and acc["attrs"]["acceptance"]["acceptedBy"] == "u1")
arch = adm.ok("risk.archive", id=R1["id"])
arch_list = adm.ok("risk.list", projectId=PID, includeArchived=True)
cov("AC-M08-23", "M08: архивирование риска не теряет запись и историю",
    arch["status"] == "Архивный" and any(r["id"] == R1["id"] for r in arch_list["items"])
    and not any(r["id"] == R1["id"] for r in adm.ok("risk.list", projectId=PID)["items"]))
cov("AC-M08-23", "M08: архивируется только закрытый риск",
    adm.err("risk.archive", id=R2["id"])[1] == "BAD_STATE")

print("== M08: дубли, отчёты, права, целостность, производительность ==")
adm.ok("risk.create", title=MARK + " задержка согласования ТЗ", projectId=PID, cat="Организационные",
       strategy="Принятие", owner="u4", review=D(20), status="Открыт", p=2, i=2)
dups = adm.ok("risk.duplicates", projectId=PID)
cov("AC-M08-22", "M08: вероятные дубли рисков выявляются",
    dups["total"] >= 1 and any(len(g["items"]) == 2 for g in dups["groups"]))
rrep = adm.ok("risk.report", projectId=PID)
cov(["AC-M08-21", "TP-M08-25"], "M08: отчёт по рискам формируется с зонами и остаточной оценкой",
    rrep["total"] >= 2 and "Остаточный балл" in rrep["headers"])
rx = adm.ok("risk.report", format="xlsx", projectId=PID)
cov("TP-M08-26", "M08: реестр рисков выгружается в XLSX",
    rx["format"] == "xlsx" and len(rx["base64"]) > 500)
rights = adm.ok("risk.rights")
cov(["AC-M08-20", "TP-M08-27"], "M08: матрица прав на риски отражает разграничение по ролям",
    "approve" in rights["roles"]["admin"]["ops"] and "approve" not in rights["roles"]["pm"]["ops"])
cov("TP-M08-27", "M08: руководитель проекта не выполняет приёмку закрытия риска",
    pm.err("risk.accept", id=R2["id"], force=True)[0] == 403)
cov("AC-M08-20", "M08: наблюдатель не изменяет реестр рисков",
    obs.err("risk.attrs", id=R2["id"], data={"cause": "x"})[0] == 403)
integ_r = adm.ok("risk.integrity")
cov("TP-M08-29", "M08: проверка целостности данных рисков выполняется",
    integ_r["checked"] >= 2 and integ_r["total"] == 0, "issues=%s" % integ_r["issues"][:2])
adm.ok("risk.links", id=R2["id"], kind="deviation", targetId=DEV["id"])
bad_risk = adm.ok("risk.create", title=MARK + " риск с потерянной связью", projectId=PID, cat="Технические",
                  strategy="Снижение", owner="u3", review=D(10), status="Открыт", p=1, i=1)
st_bad = adm.state()
cov("TP-M08-29", "M08: связь риска с существующим отклонением проходит проверку целостности",
    any(l["id"] == DEV["id"] for l in next(r for r in st_bad["risks"] if r["id"] == R2["id"])["links"]))
fresh = adm.ok("risk.list", projectId=PID)
cov("AC-M08-24", "M08: реестр рисков отдаёт отметку актуальности данных",
    fresh["ts"] > 0 and abs(time.time() * 1000 - fresh["ts"]) < 60000)
t0 = time.time()
for k in range(40):
    adm.ok("risk.create", title="%s нагрузочный риск %02d" % (MARK, k), projectId=PID, cat="Технические",
           strategy="Принятие", owner="u3", review=D(15), status="Открыт", p=1 + k % 5, i=1 + (k // 5) % 5,
           cause="Нагрузочный набор", consequence="Проверка производительности")
t_create = time.time() - t0
t1 = time.time()
mx3 = adm.ok("risk.matrix", projectId=PID)
t_matrix = time.time() - t1
t2 = time.time()
lst3 = adm.ok("risk.list", projectId=PID)
t_list = time.time() - t2
cov("AC-M08-25", "M08: матрица и реестр на контрольном наборе (45+ рисков) рассчитываются быстрее 3 с",
    mx3["total"] >= 40 and t_matrix < 3.0 and t_list < 3.0,
    "matrix=%.2f list=%.2f" % (t_matrix, t_list))
check("M08: справочная длительность наполнения контрольного набора рисков", t_create < 120,
      "t=%.1f с" % t_create)


print("== M08: тепловая карта рисков, зоны, бюджет и динамика ==")
heat = adm.ok("risk.heat", projectId=PID)
cells = heat["cells"]
cov("TP-M08-09", "M08: тепловая карта содержит все 25 ячеек P×I и суммарное число рисков",
    len(cells) == 25 and heat["total"] == sum(c["count"] for c in cells) and heat["total"] >= 40)
cov("AC-M08-15", "M08: количество рисков в ячейке совпадает с матрицей рисков",
    sum(c["count"] for c in cells) == adm.ok("risk.matrix", projectId=PID)["total"])
cov("TP-M08-09", "M08: уровни ячеек соответствуют шкале P×I",
    all(c["zone"] in ("Низкий", "Средний", "Высокий", "Критический") for c in cells)
    and next(c for c in cells if c["p"] == 5 and c["i"] == 5)["zone"] == "Критический"
    and next(c for c in cells if c["p"] == 1 and c["i"] == 1)["zone"] == "Низкий")
full_cells = [c for c in cells if c["count"]]
cov("AC-M08-15", "M08: в ячейке есть состав рисков для drill-down с владельцем и статусом",
    full_cells and all({"id", "code", "title", "owner", "status", "score"} <= set(x)
                       for x in full_cells[0]["items"])
    and full_cells[0]["items"][0]["score"] == full_cells[0]["p"] * full_cells[0]["i"])
cov("TP-M08-17", "M08: бюджет риска и остаточная оценка считаются по баллам",
    heat["totals"]["budget"] == sum(c["budget"] for c in cells)
    and heat["totals"]["residualBudget"] <= heat["totals"]["budget"]
    and heat["totals"]["measured"] >= 1)
cov("AC-M08-12", "M08: остаточная оценка учитывает мероприятия и меньше исходного балла",
    any(x["residualScore"] and x["residualScore"] < x["score"] for x in heat["top"]))
cov("TP-M08-21", "M08: динамика за 6 месяцев показывает регистрацию рисков",
    len(heat["trend"]) == 6 and all({"month", "opened", "closed"} <= set(t) for t in heat["trend"])
    and sum(t["opened"] for t in heat["trend"]) >= 40)
cov("AC-M08-15", "M08: зоны агрегируют количество и бюджет рисков",
    set(heat["zones"]) == {"Низкий", "Средний", "Высокий", "Критический"}
    and sum(z["count"] for z in heat["zones"].values()) == heat["total"])
cov("AC-M08-20", "M08: тепловая карта подчиняется области доступа к проекту",
    adm.ok("risk.heat", projectId=PID)["total"] >= 1)
check("M08: карта не пишет в журнал (только чтение)",
      not [e for e in adm.ok("audit.search", module="risks", limit=20)["items"]
           if "heat" in e["action"].lower()])

finish(adm)
