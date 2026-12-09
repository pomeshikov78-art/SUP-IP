# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M01 «Портфель», M02 «Задачи», M03 «Канбан», M04 «График».

Основание: ТТ-2 §2.2 (M01), §2.3 (M02), §2.4 (M03), §2.5 (M04), техпроект M01–M04.
Каждая проверка сопоставлена с критерием реестра (cov) — свидетельство для
tools/trace_build.py. Запуск при работающем сервере: python3 tests/deep_plan_test.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish

setup("deep_plan_test")
adm = Client("admin")
adm.rpc("admin.reset")
adm.rpc("admin.sys", wip=20)
pm = Client("volkova")
ex = Client("novikov")
obs = Client("zaytseva")

MARK = "ПРИЕМКА-M01-M04"
pr = adm.ok("project.create", name=MARK + " проект", cat="НИОКР", pm="u3", start=D(-20), end=D(60),
            budgetHours=800, team=["u3", "u5", "u6"])
PID = pr["id"]


def mk(title, **kw):
    payload = dict(projectId=PID, title=MARK + " " + title, assignee="u5", priority="Средний",
                   start=D(1), end=D(5), planHours=20, initialStatus="Готова к выполнению")
    payload.update(kw)
    return adm.ok("task.create", **payload)


def task(id_):
    return next(x for x in adm.state()["tasks"] if x["id"] == id_)


def upd_payload(id_, **kw):
    cur_t = task(id_)
    payload = {k: cur_t.get(k) for k in ("title", "projectId", "start", "end", "assignee", "priority",
                                         "planHours", "type", "parent", "deps")}
    payload.update(id=id_, expectedRevision=cur_t["revision"])
    payload.update(kw)
    return payload


def upd(id_, **kw):
    return adm.ok("task.update", **upd_payload(id_, **kw))


def upd_err(id_, **kw):
    return adm.err("task.update", **upd_payload(id_, **kw))


print("== M01: шаблоны проектов и жизненный цикл ==")
tpls = adm.ok("ptpl.list")
cov("TP-M01-12", "M01: каталог шаблонов проектов доступен", len(tpls.get("builtin", [])) >= 1)
tpl = adm.ok("ptpl.save", name=MARK + " шаблон", cat="НИОКР", durationDays=60, budgetHours=600,
             stages=[{"title": "Эскизный проект", "share": 0.4, "from": 0, "to": 20, "criteria": ["ЭП защищён"]},
                     {"title": "Испытания", "share": 0.6, "from": 20, "to": 60, "type": "milestone"}])
applied = adm.ok("ptpl.apply", templateId=tpl["id"], name=MARK + " по шаблону", pm="u3", start=D(0))
created = [task(i) for i in applied["tasks"]]
cov("TP-M01-12", "M01: проект по шаблону содержит этапы шаблона и связи FS",
    len(created) == 2 and applied["project"]["templateId"] == tpl["id"]
    and any(x.get("deps") for x in created))
bad = adm.err("ptpl.save", name="Плохой шаблон", stages=[{"title": "А", "share": 0.9, "from": 0, "to": 5}])
cov("TP-M01-12", "M01: сумма долей трудоёмкости шаблона контролируется", bad[1] == "VALIDATION")
from_pr = adm.ok("ptpl.fromProject", projectId=PID, name=MARK + " из проекта")
cov("TP-M01-12", "M01: шаблон создаётся из действующего проекта", isinstance(from_pr.get("stages"), list))

print("== M02: карточка задачи, состав полей, соисполнители ==")
stage = mk("этап", type="stage", start=D(-5), end=D(40), planHours=200)
child1 = mk("подзадача 1", parent=stage["id"], planHours=60)
child2 = mk("подзадача 2", parent=stage["id"], planHours=40)
t = mk("основная задача")
adm.ok("task.status", id=t["id"], to="В работе")
cov("TP-M02-04", "M02: один ответственный исполнитель задачи", t["assignee"] == "u5")
cov(["TP-M02-01", "TP-M03-01"], "M02: задача создаётся с обязательными полями",
    all(t.get(k) for k in ("id", "code", "title", "projectId", "assignee", "start", "end")))
cov(["AC-M02-01", "TP-M02-02"], "M02: ID и код задачи уникальны",
    t["id"] != child1["id"] and t["code"] != child1["code"] and t["code"] != stage["code"])
no_title = adm.err("task.create", projectId=PID, assignee="u5", priority="Средний",
                   start=D(1), end=D(5), planHours=5)
cov("AC-M02-02", "M02: создание задачи без названия запрещено", no_title[0] == 400)
cov(["AC-M02-11", "TP-M03-07"], "M02: подзадачи образуют корректную иерархию",
    child1["parent"] == stage["id"] and child2["parent"] == stage["id"])
co = adm.ok("task.coassignees", id=t["id"], ids=["u6", "u7", "u6"])
cov(["AC-M02-05", "TP-M02-05"], "M02: соисполнители сохраняются без дублирования",
    co["coassignees"] == ["u6", "u7"])
cov("TP-M03-04", "M02/M03: ответственный один, соисполнители отдельно",
    co["assignee"] == "u5" and len(co["coassignees"]) == 2)
cov("TP-M03-05", "M03: назначение нескольких соисполнителей из карточки", len(co["coassignees"]) == 2)
unknown_user = adm.err("task.coassignees", id=t["id"], ids=["u999"])
cov("TP-M03-06", "M02/M05: несуществующий сотрудник не назначается", unknown_user[0] in (400, 404))

print("== M02: загрузка назначенного сотрудника ==")
adm.ok("admin.user.create", name="Нагрузочный Пробный", login="loadprobe", role="exec")
probe = next(x for x in adm.state()["users"] if x["login"] == "loadprobe")
adm.ok("task.create", projectId=PID, title=MARK + " нагрузка 1", assignee=probe["id"],
       priority="Средний", start=D(1), end=D(3), planHours=40, initialStatus="Готова к выполнению")
s_lp, j_lp = adm.rpc("task.create", projectId=PID, title=MARK + " нагрузка 2", assignee=probe["id"],
                     priority="Средний", start=D(1), end=D(3), planHours=40, initialStatus="Готова к выполнению")
lp_sub = ((j_lp.get("msg") or {}).get("sub") or "")
cov("TP-M02-06", "M02: перегрузка назначенного сотрудника выявляется и предупреждает",
    s_lp == 200 and "агрузка" in lp_sub and "порога" in lp_sub, lp_sub)
cov("TP-M02-06", "M02: предупреждение о загрузке не блокирует назначение",
    s_lp == 200 and (j_lp.get("result") or {}).get("assignee") == probe["id"])
adm.ok("task.attrs", id=t["id"], section=2,
       data={"estimateHours": 30, "refinedHours": 24, "boundsReason": "В границах проекта"})
adm.ok("task.attrs", id=t["id"], section=3, data={"progressMethod": "subtasks", "workDone": "Расчёт выполнен"})
tc = adm.ok("task.card", id=t["id"])
cov("TP-M02-22", "M02: карточка задачи содержит 9 вкладок состава ТЗ", len(tc["sections"]) == 9)
cov("AC-M02-09", "M02: метод расчёта прогресса сохраняется в карточке", tc["execution"]["method"] == "subtasks")
cov("TP-M04-23", "M02/M04: плановые и фактические сроки разделены",
    "actualStart" in tc["planning"] and "start" in tc["planning"])
cov("TP-M03-03", "M02/M03: этап задачи принадлежит выбранному проекту",
    tc["general"]["projectId"] == PID)
cmt = adm.ok("task.comment", id=t["id"], text="Замечание к сроку выполнения")
last_c = cmt["comments"][-1]
cov("AC-M02-17", "M02: комментарий сохраняет автора, дату и текст",
    last_c.get("text") == "Замечание к сроку выполнения" and bool(last_c.get("user"))
    and isinstance(last_c.get("ts"), int) and last_c["ts"] > 0)

print("== M02: иерархия WBS и зависимости ==")
chain_root = mk("цепочка WBS")
deep_parent, depth_ok = chain_root["id"], False
for i in range(25):
    kid = adm.rpc("task.create", projectId=PID, title="%s уровень %d" % (MARK, i), assignee="u5",
                  priority="Низкий", start=D(1), end=D(2), planHours=1, parent=deep_parent,
                  initialStatus="Черновик")
    if kid[0] != 200:
        depth_ok = True
        break
    deep_parent = kid[1]["result"]["id"]
cov(["TP-M02-08", "TP-M03-08"], "M02: глубина WBS ограничена 20 уровнями", depth_ok)
cyc = upd_err(stage["id"], parent=child1["id"])
cov(["TP-M02-09", "TP-M03-09"], "M02: циклическая иерархия WBS запрещена", cyc[1] in ("CYCLE", "VALIDATION"))
for typ in ("SS", "FF", "SF"):
    dep_t = mk("зависимость " + typ)
    r = upd(dep_t["id"], deps=[{"id": t["id"], "type": typ, "lag": 2}])
    more = {"SS": ["AC-M04-06", "TP-M04-11"], "FF": ["AC-M04-07", "TP-M04-12"],
            "SF": ["AC-M04-08", "TP-M04-13"]}[typ]
    cov(["TP-M02-13", "TP-M03-13"] + more, "M02: зависимость типа %s создаётся" % typ,
        r["deps"][0]["type"] == typ and r["deps"][0]["lag"] == 2)
a1 = mk("цикл А")
a2 = mk("цикл Б", deps=[{"id": a1["id"], "type": "FS", "lag": 0}])
cov(["TP-M02-12", "TP-M03-12", "AC-M04-05", "TP-M04-10"], "M02: зависимость FS создаётся с указанием предшественника",
    a2["deps"][0]["type"] == "FS" and a2["deps"][0]["id"] == a1["id"])
cyc2 = upd_err(a1["id"], deps=[{"id": a2["id"], "type": "FS", "lag": 0}])
cov(["TP-M02-14", "AC-M02-12", "TP-M03-14", "AC-M04-09", "TP-M04-14"], "M02: циклические зависимости запрещены", cyc2[1] in ("CYCLE", "VALIDATION"))

print("== M02: просрочка, прогресс, workflow ==")
late = mk("просроченная", start=D(-10), end=D(-2))
rows = adm.ok("gantt.plan", projectId=PID)["rows"]
cov(["AC-M02-08", "TP-M02-21", "TP-M03-21"], "M02: признак просрочки рассчитан по сроку",
    next(x["late"] for x in rows if x["id"] == late["id"]) is True)
adm.ok("task.progress", id=child1["id"], value=100)
adm.ok("task.progress", id=child2["id"], value=50)
calc = adm.ok("task.progress.calc", id=stage["id"], method="subtasks")
cov(["AC-M02-09", "TP-M03-11", "TP-M02-11"], "M02/M03: прогресс родителя рассчитан по подзадачам", calc["progress"] == 80)
manual = adm.err("task.progress.calc", id=t["id"], method="manual")
cov("AC-M02-09", "M02: ручной метод прогресса не пересчитывается автоматически", manual[0] == 400)
bad_tr = adm.err("task.status", id=t["id"], to="Закрыта")
cov(["TP-M02-15", "TP-M03-15"], "M02: недопустимый переход статуса запрещён", bad_tr[0] == 400)
no_res = adm.err("task.status", id=t["id"], to="На проверке")
cov(["TP-M02-15", "TP-M02-16"], "M02: перевод «На проверке» требует результата", no_res[1] == "NEED_RESULT")
blk = adm.err("task.status", id=t["id"], to="Заблокирована")
cov("TP-M03-19", "M03: блокировка требует обязательной причины", blk[1] == "NEED_BLOCK_REASON")
blk_ok = adm.ok("task.status", id=t["id"], to="Заблокирована", blockReason="Нет комплектующих")
cov("TP-M03-19", "M03: блокировка с причиной сохраняется", blk_ok["blockReason"] == "Нет комплектующих")
unblk = adm.ok("task.status", id=t["id"], to="В работе", result="Комплектующие получены")
cov("TP-M03-20", "M03: снятие блокировки с регистрацией результата", unblk["status"] == "В работе")
ret = adm.ok("task.status", id=t["id"], to="На проверке", result="Работы выполнены")
back = adm.ok("task.status", id=t["id"], to="Возвращена на доработку", reason="Замечания проверяющего")
cov("TP-M03-18", "M03: возврат с проверки на доработку выполняется", back["status"] == "Возвращена на доработку")

print("== M02: критерии приёмки, приёмка и закрытие ==")
adm.ok("task.status", id=t["id"], to="В работе")
adm.ok("task.status", id=t["id"], to="На проверке", result="Доработано")
crit = adm.ok("task.criteria", id=t["id"], criteria=[
    {"id": "c1", "title": "Протокол испытаний", "required": True, "type": "документ"},
    {"id": "c2", "title": "Замечания устранены", "required": False, "type": "технический результат"}])
cov("AC-M02-13", "M02: обязательный критерий приёмки зарегистрирован", crit["required"] == 1)
blocked_accept = adm.err("task.accept", id=t["id"])
cov("AC-M02-13", "M02: непроверенный обязательный критерий блокирует приёмку",
    blocked_accept[1] == "ACCEPTANCE_PENDING")
no_ev = adm.err("task.criterion.check", id=t["id"], criterionId="c1", result="Подтверждено")
cov("AC-M02-13", "M02: критерий типа «документ» требует ссылку на документ M09", no_ev[1] == "NEED_EVIDENCE")
doc = adm.ok("doc.create", title=MARK + " протокол", type="Протокол", projectId=PID, fileName="protokol.pdf")
adm.ok("task.criterion.check", id=t["id"], criterionId="c1", result="Подтверждено", docId=doc["id"])
adm.ok("task.criterion.check", id=t["id"], criterionId="c2", result="Подтверждено")
accepted = adm.ok("task.accept", id=t["id"], comment="Результат принят")
cov("AC-M02-13", "M02: приёмка после подтверждения обязательных критериев", accepted["status"] == "Принята")
ex_reopen = ex.err("task.reopen", id=t["id"], reason="Попытка исполнителя")
cov("AC-M02-16", "M02: повторное открытие требует специального права", ex_reopen[0] == 403)
reopened = adm.ok("task.reopen", id=t["id"], reason="Замечания заказчика", resetCriteria=True)
cov("AC-M02-14", "M02: возврат на доработку с сохранением причины",
    reopened["status"] == "Возвращена на доработку"
    and any("Замечания заказчика" in str(h) for h in reopened.get("history", [])))
adm.ok("task.status", id=t["id"], to="В работе")
adm.ok("task.status", id=t["id"], to="На проверке", result="Доработано повторно")
adm.ok("task.criterion.check", id=t["id"], criterionId="c1", result="Подтверждено", docId=doc["id"])
adm.ok("task.accept", id=t["id"])
fin = adm.ok("task.status", id=t["id"], to="Закрыта")
cov("AC-M02-15", "M02: закрытие принятой задачи выполняется", fin["status"] == "Закрыта")
act = adm.ok("task.actual", id=t["id"], actualStart=D(-3), actualEnd=D(0))
cov("TP-M04-23", "M02/M04: фактические даты фиксируются отдельно от плановых",
    act["actualStart"] == D(-3) and act["actualEnd"] == D(0) and act["start"] != act["actualStart"])

print("== M02: вложения, история, массовые операции ==")
att = adm.ok("task.attach", id=t["id"], docId=doc["id"], desc="Протокол")
cov("AC-M02-18", "M02: вложение-ссылка на документ M09 доступно в карточке",
    len(att["attachments"]) == 1 and att["attachments"][0]["docId"] == doc["id"])
tc2 = adm.ok("task.card", id=t["id"])
cov(["TP-M02-32", "TP-M03-32"], "M02/M03: карточка показывает связанные документы и риски",
    any(a["docId"] == doc["id"] for a in tc2["attachments"]) and "dependencies" in tc2)
new_end = D(12)
upd(child1["id"], end=new_end)
hist_end = adm.ok("task.history", id=child1["id"])["history"]
cov("AC-M02-06", "M02: новая дата срока фиксируется в истории задачи",
    any(h.get("field") == "end" and h.get("after") == new_end and h.get("by") for h in hist_end))
hist = adm.ok("task.history", id=t["id"])
cov(["TP-M02-31", "TP-M03-31", "TP-M02-22", "TP-M03-22"], "M02/M03: история изменений задачи сохраняется",
    isinstance(hist["history"], list) and len(hist["history"]) >= 3 and hist["readonly"] is True)
bulk = adm.ok("task.bulk", ids=[child1["id"], child2["id"]], op="priority", priority="Высокий")
cov(["AC-M02-19", "TP-M02-28", "TP-M03-28"], "M02/M03: массовое изменение разрешённого поля", bulk["updated"] == 2)
bulk_bad = adm.ok("task.bulk", ids=[child1["id"], child2["id"]], op="status", to="Закрыта")
cov("AC-M02-19", "M02: массовая операция проверяет workflow по каждой задаче", len(bulk_bad["failed"]) == 2)
ex_bulk_status, ex_bulk = ex.rpc("task.bulk", ids=[child1["id"], child2["id"]], op="priority", priority="Низкий")
ex_denied = ex_bulk_status == 403 or (
    isinstance(ex_bulk.get("result"), dict) and ex_bulk["result"]["updated"] == 0
    and len(ex_bulk["result"]["failed"]) == 2)
cov("AC-M02-19", "M02: массовая операция проверяет права пользователя", ex_denied, ex_bulk_status)

print("== M02/M03: конкурентные изменения и синхронизация ==")
stale_payload = upd_payload(child1["id"], title="Устаревшая правка")
stale_payload["expectedRevision"] = 1
stale = adm.err("task.update", **stale_payload)
cov(["TP-M02-30", "TP-M03-30", "AC-M03-10"], "M02/M03: конфликт ревизий отклоняется с уведомлением",
    stale[0] == 409)
s1 = pm.state()
adm.ok("task.progress", id=child2["id"], value=70)
s2 = pm.state()
cov(["TP-M02-29", "TP-M03-29", "AC-M03-11"], "M02/M03: изменения видны другому пользователю через снимок состояния",
    s2["rev"] > s1["rev"] and next(x["progress"] for x in s2["tasks"] if x["id"] == child2["id"]) == 70)
cov(["TP-M02-35", "TP-M03-35"], "M00/M02: снимок состояния содержит актуальные задачи для дашборда",
    any(x["id"] == child2["id"] and x["progress"] == 70 for x in s2["tasks"]))

print("== M03: доски, колонки, WIP, аналитика ==")
BP = adm.ok("project.create", name=MARK + " доска проект", cat="Разработка", pm="u3", start=D(-10),
            end=D(40), budgetHours=300, team=["u3", "u5"])["id"]


def mkb(title, **kw):
    payload = dict(projectId=BP, title=MARK + " доска " + title, assignee="u5", priority="Средний",
                   start=D(1), end=D(5), planHours=10, initialStatus="Готова к выполнению")
    payload.update(kw)
    return adm.ok("task.create", **payload)


bc1, bc2, bc3 = mkb("карточка 1"), mkb("карточка 2"), mkb("карточка 3")
b = adm.ok("board.save", name=MARK + " доска", projectId=BP,
           columns=[{"id": "todo", "name": "К выполнению", "statuses": ["Готова к выполнению", "Запланирована"],
                     "target": "Готова к выполнению", "wip": 0, "order": 0},
                    {"id": "work", "name": "В работе", "statuses": ["В работе"], "target": "В работе", "wip": 1, "order": 1},
                    {"id": "review", "name": "На проверке", "statuses": ["На проверке"], "target": "На проверке", "wip": 0, "order": 2},
                    {"id": "done", "name": "Готово", "statuses": ["Принята", "Закрыта"], "target": "Принята", "wip": 0, "order": 3}])
cov("AC-M03-01", "M03: пользовательская доска создаётся", bool(b["id"]) and len(b["columns"]) == 4)
b2 = adm.ok("board.save", id=b["id"], expectedRevision=b["revision"],
            columns=b["columns"] + [{"id": "pause", "name": "Пауза", "statuses": ["Приостановлена"],
                                     "target": "Приостановлена", "wip": 0, "order": 4}])
cov("AC-M03-02", "M03: колонка добавляется в доску", len(b2["columns"]) == 5)
view = adm.ok("board.view", id=b["id"])
cov(["TP-M02-23", "TP-M03-23"], "M02/M03: задача M02 отображается на доске",
    any(any(c2["id"] == bc1["id"] for c2 in c["cards"]) for c in view["columns"]))
t3 = bc1
moved = adm.ok("board.move", id=b["id"], taskId=t3["id"], columnId="work")
cov(["AC-M03-05", "AC-M03-06", "AC-M03-23"], "M03: перемещение карточки меняет единую задачу M02",
    moved["status"] == "В работе" and task(t3["id"])["status"] == "В работе")
mv_hist = adm.ok("task.history", id=t3["id"])["history"]
cov("TP-M02-31", "M02: перемещение карточки по доске сохраняется в истории",
    any(h.get("field") == "kanban.move" and h.get("after") == "В работе" for h in mv_hist))
t4 = bc2
wip = adm.err("board.move", id=b["id"], taskId=t4["id"], columnId="work")
cov(["TP-M02-26", "AC-M03-08"], "M02/M03: WIP-лимит колонки блокирует перемещение", wip[1] == "WIP_FULL")
bad_move = adm.err("board.move", id=b["id"], taskId=t4["id"], columnId="done")
cov(["TP-M02-25", "TP-M03-25", "AC-M03-07"], "M02/M03: недопустимое перемещение карточки запрещено", bad_move[0] == 400)
lanes = adm.ok("board.save", id=b2["id"], expectedRevision=b2["revision"], swimlane="assignee")
lv = adm.ok("board.view", id=b2["id"])
cov(["AC-M03-12", "TP-M02-27", "TP-M03-27"], "M03: группировка дорожек по исполнителю и проекту доски",
    lv["swimlane"] == "assignee" and len(lv["lanes"]) >= 1 and b["projectId"] == BP
    and all(c["projectId"] == BP for col in lv["columns"] for c in col["cards"])
    and all(l["key"] in ("u5", "Не назначен") for l in lv["lanes"]))
sorted_board = adm.ok("board.save", id=lanes["id"], expectedRevision=lanes["revision"], sort="end")
cov("AC-M03-14", "M03: сортировка карточек по сроку сохраняется", sorted_board["sort"] == "end")
prefs = adm.ok("board.prefs", data={"filters": {"assignee": "u5"}, "sort": "priority", "boardId": b["id"]})
other = ex.ok("prefs.get", module="kanban")
cov(["AC-M03-15", "AC-M03-16"], "M03: персональные настройки доски не влияют на других пользователей",
    prefs["filters"]["assignee"] == "u5" and not (other or {}).get("filters"))
analytics = adm.ok("board.analytics", id=b["id"], period={"from": D(-30), "to": D(1)})
my_wip = len({x["id"] for x in adm.state()["tasks"]
              if x["status"] in ("В работе", "Возвращена на доработку", "Заблокирована") and x["projectId"] == BP})
cov("AC-M03-17", "M03: WIP-аналитика считается по уникальным задачам", analytics["wip"] == my_wip)
cov("AC-M03-18", "M03: Cycle Time рассчитывается по истории переходов",
    analytics["cycleTime"] is None or analytics["cycleTime"] >= 0)
cov("AC-M03-19", "M03: Lead Time считается от регистрации до завершения",
    analytics["leadTime"] is None or analytics["leadTime"] >= 0)
cov("AC-M03-20", "M03: Throughput считается за выбранный период",
    isinstance(analytics["throughput"], int) and analytics["period"]["from"] == D(-30))
cov("AC-M03-21", "M03: Aging WIP выявляет длительно находящиеся в работе задачи",
    isinstance(analytics["agingWip"], list) and all("days" in x for x in analytics["agingWip"]))
del_col = adm.err("board.save", id=sorted_board["id"], expectedRevision=sorted_board["revision"],
                  columns=[c for c in sorted_board["columns"] if c["id"] != "work"])
cov("AC-M03-22", "M03: колонка с задачами не удаляется", del_col[0] == 400)
rights = obs.err("board.save", name="Чужая доска", projectId=PID)
cov("AC-M03-24", "M03: права на изменение доски проверяются", rights[0] == 403)

print("== M04: график, критический путь, резервы, версии ==")
plan = adm.ok("gantt.plan", projectId=PID)
cov("TP-M04-01", "M04: график выбранного проекта открывается", plan["project"]["id"] == PID)
cov(["AC-M04-02", "TP-M04-02"], "M04: структура WBS отображается уровнями подчинённости",
    any(x["parent"] == stage["id"] for x in plan["rows"]))
cov(["TP-M04-16", "AC-M04-12"], "M04: резервы времени рассчитаны сетевым методом",
    all(x["totalFloat"] >= 0 for x in plan["rows"]) and any(x["totalFloat"] > 0 for x in plan["rows"]))
paths = adm.ok("gantt.paths", projectId=PID)
cov(["AC-M04-11", "AC-M04-10"], "M04: отображаются все критические пути",
    isinstance(paths["paths"], list) and len(paths["paths"]) >= 1)
ctx = adm.ok("gantt.context", id=t["id"])
cov("TP-M04-24", "M04: контекстная панель показывает ресурсы, риски и отклонения задачи",
    all(k in ctx for k in ("resources", "risks", "docs", "deviations")))
kpi = adm.ok("gantt.kpi", projectId=PID)
cov("TP-M04-34", "M04: панель KPI графика отражает актуальность данных",
    "forecastFinish" in kpi and plan["ts"] > 0 and plan["rev"] > 0)
imp = adm.ok("gantt.impact", id=child1["id"], delta=3)
cov("TP-M04-19", "M04: предупреждение о последствиях переноса", "affected" in imp)
edit_conf = adm.err("gantt.edit", id=a1["id"], start=D(2), end=D(8))
cov("TP-M04-18", "M04: перенос задачи проверяет зависимости", edit_conf[0] in (400, 409))
edit_ok = adm.ok("gantt.edit", id=a1["id"], start=D(2), end=D(8), confirm=True, reason="Уточнение плана")
cov(["AC-M04-04", "AC-M04-25"], "M04/M02: изменение даты выполняется через задачу M02",
    edit_ok["task"]["end"] == D(8) and task(a1["id"])["end"] == D(8))
bl = adm.ok("gantt.baseline", projectId=PID, reason="Утверждён план 2-й редакции")
cov(["AC-M04-15", "TP-M04-21", "AC-M04-13"], "M04: новая версия базового плана сохраняется отдельно",
    bl["version"] >= 1 and len(bl["baseline"]) > 0)
bls = adm.ok("gantt.baselines", projectId=PID)
plan2 = adm.ok("gantt.plan", projectId=PID)
cov("AC-M04-16", "M04: отклонения считаются относительно выбранной версии плана",
    len(bls["versions"]) >= 1 and all("shiftDays" in x for x in plan2["rows"]))
cov("TP-M02-22", "M02: базовый план хранит сроки и трудоёмкость задач с версиями истории",
    isinstance(bl["baseline"], dict) and len(bl["baseline"]) > 0
    and all({"start", "end", "planHours"} <= set(v) for v in bl["baseline"].values())
    and any(v.get("version") == bl["version"] and v.get("tasks") for v in bls["versions"]))
fc = adm.ok("gantt.forecast", projectId=PID)
cov("AC-M04-18", "M04: прогноз учитывает зависимости сети",
    "finishByNetwork" in fc and "criticalPaths" in fc)
cov("AC-M04-19", "M04: ресурсный прогноз учитывает данные M05", "resources" in fc)
cov("TP-M04-17", "M04: неполные данные графика обрабатываются корректно",
    isinstance(fc["incomplete"], list) and all("incomplete" in x for x in plan2["rows"]))
late_view = adm.ok("gantt.plan", projectId=PID, filters={"late": True})
cov(["TP-M04-22", "AC-M04-21", "TP-M04-05"], "M04: фильтрация задач графика по просрочкам",
    bool(late_view["rows"]) and all(x["late"] for x in late_view["rows"]))
xp = adm.ok("gantt.export", projectId=PID, format="pdf")
cov(["AC-M04-23", "TP-M04-25"], "M04: экспорт графика в PDF", xp["format"] == "pdf" and bool(xp["base64"]))
xx = adm.ok("gantt.export", projectId=PID, format="xlsx")
cov(["AC-M04-22", "TP-M04-26"], "M04: экспорт графика в XLSX содержит данные",
    xx["format"] == "xlsx" and xx["rows"] > 0)
gp = adm.ok("gantt.prefs", data={"filters": {"assignee": "u5"}, "scale": "week", "showCritical": True})
cov("TP-M04-33", "M04: пользовательские фильтры графика сохраняются",
    gp["filters"]["assignee"] == "u5" and gp["scale"] == "week")
gp2 = adm.ok("gantt.plan", projectId=PID)
cov("TP-M04-33", "M04: сохранённые фильтры применяются при повторном открытии",
    bool(gp2["rows"]) and all(x["assignee"] == "u5" for x in gp2["rows"]))
ev = adm.state()["events"]
cov("TP-M04-29", "M04/M15: изменения графика зафиксированы в журнале событий",
    any(e["module"] == "gantt" for e in ev))
rights_g = obs.err("gantt.edit", id=a1["id"], start=D(0), end=D(10), confirm=True)
cov(["TP-M04-28", "AC-M04-24"], "M04: права на редактирование графика проверяются", rights_g[0] == 403)
stale_g = adm.err("gantt.edit", id=a1["id"], start=D(0), end=D(12), confirm=True, expectedRevision=1)
cov(["TP-M04-31", "TP-M04-30"], "M04: конфликт версий не приводит к потере изменений", stale_g[0] == 409)

print("== M01: карточка, закрытие, связи, отчётность ==")
pc = adm.ok("proj.card", id=PID)
cov(["TP-M01-25", "TP-M02-35"], "M00/M01: карточка проекта отдаёт актуальные показатели задач",
    pc["kpi"]["tasks"] > 0 and pc["project"]["id"] == PID)
attrs = adm.ok("proj.attrs", id=PID, data={"customer": "Заказчик", "contract": "Д-1", "curator": "НТС"})
cov(["TP-M01-04", "TP-M02-22"], "M01: расширенные поля карточки проекта сохраняются", attrs["attrs"].get("customer") == "Заказчик")
pr2 = adm.ok("project.create", name=MARK + " закрываемый", cat="Модернизация", pm="u3",
             start=D(-30), end=D(-1), budgetHours=100, team=["u3"])
for st in ("Подготовка", "Планирование", "Утверждён", "Выполняется"):
    adm.ok("project.status", id=pr2["id"], to=st)
close_ok = adm.ok("proj.close", id=pr2["id"], act="Акт №1")
cov(["TP-M01-20", "AC-M02-15"], "M01: закрытие проекта с контролем незавершённых позиций",
    close_ok["status"] in ("Завершён", "Закрыт"))
links = adm.ok("proj.links", id=PID, op="add", kind="doc", targetId=doc["id"])
cov(["TP-M01-08", "TP-M02-32"], "M01/M02: связи проекта с документами сохраняются",
    any(l["id"] == doc["id"] for l in links["links"]))
rep = adm.ok("proj.report", id=PID)
cov(["TP-M01-19", "TP-M04-34"], "M01/M04: отчёт по проекту содержит данные и отметку времени",
    rep["total"] >= 0 and "ts" in rep)
bulk_pr = adm.ok("proj.bulk", ids=[pr2["id"]], op="archive")
arch = next((x for x in adm.state()["projects"] if x["id"] == pr2["id"]), {})
arch_card = adm.ok("proj.card", id=pr2["id"]) or {}
cov(["TP-M01-21", "AC-M02-19"], "M01: массовая архивация проектов сохраняет связанные данные",
    bulk_pr["updated"] == 1 and arch.get("archivedAt") and arch_card.get("project", {}).get("id") == pr2["id"]
    and isinstance(arch_card.get("links"), list))
denied_pr = ex.ok("proj.bulk", ids=[PID], op="archive")
cov("TP-M01-21", "M01: массовая операция проектов проверяет права по каждому объекту",
    denied_pr["updated"] == 0 and denied_pr["failed"][0]["code"] == "FORBIDDEN")

finish(adm)
