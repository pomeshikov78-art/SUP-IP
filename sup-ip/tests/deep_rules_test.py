#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП · приёмка правил автоматизации по модулям M00–M15 (v1.31.0).

Проверяется движок deep_rules: правила описываются сервером (вид объекта, триггер,
условия, действия), выполняются от имени пользователя, чьё действие их запустило,
не обходят workflow и права, не повторяются на одно и то же состояние и полностью
журналируются. Отдельно проверяются ограничения (действия, условия, суточный предел,
интервал, глубина каскада) и пробный прогон без последствий.

Запуск при работающем сервере: python3 tests/deep_rules_test.py [--base ...]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, check, finish, setup

setup("deep_rules_test")

adm = Client("admin")
pm = Client("volkova")
exe = Client("novikov")
adm.rpc("admin.reset")

st = adm.state()
p_own = next(p["id"] for p in st["projects"] if p["pm"] == "u3")
p_foreign = next(p["id"] for p in st["projects"] if p["pm"] != "u3")
own_task = next(t for t in st["tasks"] if t["projectId"] == p_own and t["type"] != "directive"
                and t["status"] in ("В работе", "Запланирована", "Готова к выполнению"))


def mkrule(**kw):
    base = dict(name="Тестовое правило", kind="task", triggers=["changed"], conditions=[],
                actions=[{"type": "comment", "text": "Сработало правило"}], enabled=True)
    base.update(kw)
    return base


print("\n== A. Каталог и описание правил ==")
cat = adm.ok("rule.catalog")
kinds = {k["kind"] for k in (cat or {}).get("kinds", [])}
check("каталог правил перечисляет виды объектов и их поля",
      cat and kinds >= {"task", "directive", "doc", "risk", "meeting", "report"} and
      all(k["fields"] for k in cat["kinds"]))
acts = {a["id"] for a in (cat or {}).get("actions", [])}
check("каталог содержит шесть действий автоматизации", acts == {"notify", "assign", "priority", "status",
                                                                 "comment", "createTask"}, str(acts))
check("каталог объявляет операции сравнения и ограничения",
      cat and {o["id"] for o in cat["ops"]} >= {"eq", "ne", "in", "contains", "gt", "lt", "empty"} and
      cat["limits"]["maxActions"] == 5 and cat["limits"]["maxDepth"] == 2)

print("\n== B. Проверка описания правила ==")
check("правило без действий отклоняется", adm.err("rule.save", **mkrule(actions=[]))[0] == 400)
check("неизвестный вид объекта отклоняется", adm.err("rule.save", **mkrule(kind="nope"))[1] == "BAD_KIND")
check("неизвестный триггер отклоняется", adm.err("rule.save", **mkrule(triggers=["nope"]))[1] == "BAD_TRIGGER")
check("неизвестная операция условия отклоняется",
      adm.err("rule.save", **mkrule(conditions=[{"field": "status", "op": "nope", "value": "x"}]))[1] == "BAD_CONDITION")
check("поле условия вне вида объекта отклоняется",
      adm.err("rule.save", **mkrule(conditions=[{"field": "nonexistent", "op": "eq", "value": "x"}]))[1] == "BAD_CONDITION")
check("числовое сравнение требует число",
      adm.err("rule.save", **mkrule(conditions=[{"field": "progress", "op": "gt", "value": "много"}]))[0] == 400)
check("назначение без сотрудника отклоняется",
      adm.err("rule.save", **mkrule(actions=[{"type": "assign"}]))[1] == "BAD_ACTION")
check("недопустимый приоритет отклоняется",
      adm.err("rule.save", **mkrule(actions=[{"type": "priority", "value": "Очень"}]))[1] == "BAD_ACTION")
check("действие над документами не применяется к документам",
      adm.err("rule.save", **mkrule(kind="doc", actions=[{"type": "comment", "text": "x"}]))[1] == "BAD_ACTION")
check("календарный триггер недоступен объекту без срока",
      adm.err("rule.save", **mkrule(kind="doc", triggers=["overdue"]))[1] == "BAD_TRIGGER")
check("более пяти действий отклоняется",
      adm.err("rule.save", **mkrule(actions=[{"type": "comment", "text": str(i)} for i in range(6)]))[0] == 400)
check("более шести условий отклоняется",
      adm.err("rule.save", **mkrule(conditions=[{"field": "status", "op": "ne", "value": str(i)}
                                                for i in range(7)]))[0] == 400)
check("интервал вне диапазона отклоняется",
      adm.err("rule.save", **mkrule(limits={"cooldownMin": 5000}))[0] == 400)
check("суточный предел вне диапазона отклоняется",
      adm.err("rule.save", **mkrule(limits={"maxPerDay": 0}))[0] == 400)
check("слишком короткое наименование отклоняется",
      adm.err("rule.save", **mkrule(name="я"))[0] == 400)

print("\n== C. Права на управление правилами ==")
check("исполнитель не настраивает правила документов",
      exe.err("rule.save", **mkrule(kind="doc", actions=[{"type": "notify", "target": "owner"}]))[0] == 403)
check("исполнитель не настраивает правила рисков",
      exe.err("rule.save", **mkrule(kind="risk", actions=[{"type": "notify", "target": "owner"}]))[0] == 403)
check("руководитель проекта не настраивает правило чужого проекта",
      pm.err("rule.save", **mkrule(projectId=p_foreign))[0] == 403)
admin_rule = adm.ok("rule.save", **mkrule(name="Правило администратора", projectId=None))
check("правило создаётся и получает код", admin_rule and admin_rule["item"]["code"].startswith("AR-"))
arid = (admin_rule or {}).get("item", {}).get("id", "")
own = pm.ok("rule.save", **mkrule(name="Правило РП", projectId=p_own))
check("правило проекта создаётся руководителем проекта", own and own["item"]["projectId"] == p_own)
check("правило другого автора не раскрывается", pm.err("rule.get", id=arid)[0] in (403, 404))
check("правило другого автора не изменяется", pm.err("rule.save", id=arid, **mkrule(name="Подмена"))[0] in (403, 404))
check("правило другого автора не отключается", pm.err("rule.toggle", id=arid, enabled=False)[0] in (403, 404))
check("правило другого автора не удаляется", pm.err("rule.delete", id=arid)[0] in (403, 404))
pm_list = pm.ok("rule.list")
check("в списке правил нет чужих приватных правил",
      pm_list and all(x["id"] != arid for x in pm_list["items"]))

print("\n== D. Срабатывание и журнал ==")
r = adm.ok("rule.save", **mkrule(name="Отметка изменения задачи"))
rid = r["item"]["id"]
adm.ok("task.comment", id=own_task["id"], text="Запуск правила")
log = adm.ok("rule.log", id=rid)
runs = [x for x in (log or {}).get("items", []) if x["objectId"] == own_task["id"]]
check("правило срабатывает на изменение задачи", len(runs) == 1 and runs[0]["result"] == "Выполнено",
      str(runs))
check("в журнале указано действие и результат", runs and runs[0]["actions"][0]["result"] == "Выполнено")
card = adm.ok("task.card", id=own_task["id"])
check("действие правила выполнено штатным обработчиком (комментарий добавлен)",
      any(c.get("text") == "Сработало правило" for c in (card or {}).get("comments", [])))
adm.ok("task.comment", id=own_task["id"], text="Повтор без изменения состояния")
runs2 = [x for x in (adm.ok("rule.log", id=rid) or {}).get("items", []) if x["objectId"] == own_task["id"]]
check("повторная правка без изменения состояния не порождает второго срабатывания", len(runs2) == 1,
      "срабатываний: %d" % len(runs2))
adm.ok("task.progress", id=own_task["id"], value=42)
adm.ok("task.comment", id=own_task["id"], text="Состояние изменилось")
runs3 = [x for x in (adm.ok("rule.log", id=rid) or {}).get("items", []) if x["objectId"] == own_task["id"]]
check("изменение состояния объекта порождает новое срабатывание", len(runs3) == 2,
      "срабатываний: %d" % len(runs3))
check("журнал правил доступен списком", (adm.ok("rule.log", limit=10) or {}).get("items"))
check("срабатывание правила зафиксировано в журнале M15",
      any("Правило автоматизации" in e["action"] for e in (adm.ok("audit.search", limit=30) or {}).get("items", [])))
stats = adm.ok("rule.stats")
check("сводка правил считает срабатывания за неделю", stats and stats["total"] >= 2)

print("\n== E. Ограничения: отключение, интервал, суточный предел ==")
adm.ok("rule.toggle", id=rid, enabled=False)
adm.ok("task.progress", id=own_task["id"], value=43)
before = len([x for x in (adm.ok("rule.log", id=rid) or {}).get("items", []) if x["objectId"] == own_task["id"]])
check("отключённое правило не срабатывает", before == 2, "срабатываний: %d" % before)
adm.ok("rule.toggle", id=rid, enabled=True)
cool = adm.ok("rule.save", id=rid, **mkrule(name="Отметка изменения задачи", limits={"cooldownMin": 60}))
check("ограничение интервала сохраняется", cool and cool["item"]["limits"]["cooldownMin"] == 60)
adm.ok("task.progress", id=own_task["id"], value=44)
adm.ok("task.comment", id=own_task["id"], text="В пределах интервала")
after_cool = len([x for x in (adm.ok("rule.log", id=rid) or {}).get("items", []) if x["objectId"] == own_task["id"]])
check("минимальный интервал блокирует повторное срабатывание", after_cool == 2,
      "срабатываний: %d" % after_cool)
lim = adm.ok("rule.save", **mkrule(name="Один запуск в сутки", limits={"maxPerDay": 1}))
limid = lim["item"]["id"]
adm.ok("task.comment", id=own_task["id"], text="Первое срабатывание предела")
adm.ok("task.progress", id=own_task["id"], value=45)
adm.ok("task.comment", id=own_task["id"], text="Второе срабатывание предела")
limlog = (adm.ok("rule.log", id=limid) or {}).get("items", [])
check("суточный предел фиксируется в журнале как пропуск",
      any(x["result"] == "Пропущено" and (x.get("error") == "LIMIT_EXCEEDED") for x in limlog), str(limlog[:2]))

print("\n== F. Действия над задачей ==")
adm.ok("task.progress", id=own_task["id"], value=12)
assign = adm.ok("rule.save", **mkrule(name="Передача исполнителю", projectId=p_own, triggers=["changed"],
                                       actions=[{"type": "assign", "user": "u6"}]))
assignid = assign["item"]["id"]
adm.ok("task.comment", id=own_task["id"], text="Передача по правилу")
t = next((x for x in adm.state()["tasks"] if x["id"] == own_task["id"]), {})
check("правило назначает исполнителя", t.get("assignee") == "u6", str(t.get("assignee")))
prio = adm.ok("rule.save", **mkrule(name="Повышение приоритета", projectId=p_own, triggers=["changed"],
                                     actions=[{"type": "priority", "value": "Критический"}]))
adm.ok("task.comment", id=own_task["id"], text="Приоритет по правилу")
t = next((x for x in adm.state()["tasks"] if x["id"] == own_task["id"]), {})
check("правило изменяет приоритет", t.get("priority") == "Критический", str(t.get("priority")))
st_rule = adm.ok("rule.save", **mkrule(name="Перевод по workflow", projectId=p_own, triggers=["changed"],
                                        actions=[{"type": "status", "value": "Заблокирована",
                                                  "reason": "Причина блокировки правилом"}]))
adm.ok("task.comment", id=own_task["id"], text="Статус по правилу")
t = next((x for x in adm.state()["tasks"] if x["id"] == own_task["id"]), {})
check("правило переводит задачу по workflow", t.get("status") == "Заблокирована", str(t.get("status")))
check("запрещённый переход отклоняется и попадает в журнал как пропуск",
      (lambda r: r and any(a["result"] == "Пропущено" for x in r["items"] for a in x["actions"]))(
          adm.ok("rule.log", id=st_rule["item"]["id"])))
nt = adm.ok("rule.save", **mkrule(name="Уведомление автора правила", projectId=p_own, triggers=["changed"],
                                   actions=[{"type": "notify", "target": "ruleOwner",
                                             "title": "Правило: проверьте задачу"}]))
adm.ok("task.progress", id=own_task["id"], value=20)
adm.ok("task.comment", id=own_task["id"], text="Уведомление по правилу")
notifs = [n for n in (adm.ok("notif.list") or {}).get("items", []) if n["type"] == "rule.notify"]
check("правило отправляет уведомление зарегистрированного типа", bool(notifs))
ct = adm.ok("rule.save", **mkrule(name="Создание задачи по правилу", projectId=p_own, triggers=["changed"],
                                   actions=[{"type": "createTask", "title": "Задача из правила", "days": 5,
                                             "assignee": "u7"}]))
adm.ok("task.progress", id=own_task["id"], value=30)
adm.ok("task.comment", id=own_task["id"], text="Создание задачи правилом")
created = [x for x in adm.state()["tasks"] if x["title"] == "Задача из правила"]
check("правило создаёт задачу в проекте", len(created) == 1 and created[0]["projectId"] == p_own)
check("созданная задача помечена основанием", created and "правилом" in (created[0].get("desc") or "").lower())

print("\n== G. Пробный прогон и диагностика ==")
dry = adm.ok("rule.test", id=assignid, objectId=own_task["id"])
check("пробный прогон возвращает результат проверки условий без применения",
      dry and dry["applied"] is False and isinstance(dry["checks"], list))
check("пробный прогон показывает фактические значения полей",
      dry and all("actual" in c for c in dry["checks"]))
tt = adm.ok("rule.test", id=adm.ok("rule.save", **mkrule(
    name="Проверка несовпадения", conditions=[{"field": "status", "op": "eq", "value": "Нет такого"}]))[
    "item"]["id"], objectId=own_task["id"])
check("пробный прогон честно сообщает о несовпадении условий", tt and tt["matched"] is False)
check("пробный прогон недоступного правила отклоняется", pm.err("rule.test", id=arid)[0] in (403, 404))

print("\n== H. Интеграция с M17 и календарные триггеры ==")
d0 = adm.ok("dashboard.create", name="Панель автоматизации", scope="personal", visibility="private")
w = adm.ok("dashboard.widget", id=(d0 or {}).get("id"), op="add", type="ruleRuns", title="Срабатывания правил")
wid = next((x["id"] for x in w["widgets"] if x["type"] == "ruleRuns"), None) if w else None
check("виджет срабатываний правил добавляется в панель M17", wid is not None)
if d0:
    pv = adm.ok("dashboard.preview", id=d0["id"], preview=True)
    item = next((x for x in (pv or {}).get("widgets", []) if x["id"] == wid), None)
    check("виджет срабатываний отдаёт данные без ошибок",
          item and item.get("status") in ("Данные получены", "Нет данных") and not item.get("error"))
due = adm.ok("rule.save", **mkrule(name="Напоминание о сроке", projectId=p_own, triggers=["dueSoon", "overdue"],
                                    conditions=[], actions=[{"type": "notify", "target": "ruleOwner",
                                                             "title": "Приближается срок"}]))
check("календарные триггеры сохраняются", due and set(due["item"]["triggers"]) == {"dueSoon", "overdue"})
tick = adm.ok("rule.tick")
check("планировщик обрабатывает календарные триггеры", tick and tick["rules"] >= 1)
check("ручной запуск календарных триггеров доступен только администратору",
      exe.err("rule.tick")[0] == 403)
check("предел числа правил объявлен", (adm.ok("rule.list") or {}).get("limits", {}).get("maxRules") == 50)

print("\n== I. Удаление и изоляция ==")
check("правило удаляется автором", adm.ok("rule.delete", id=rid) is not None)
check("удалённое правило больше не читается", adm.err("rule.get", id=rid)[0] == 404)
check("удаление правила не удаляет журнал M15",
      any("Правило удалено" in e["action"] for e in (adm.ok("audit.search", limit=30) or {}).get("items", [])))

finish(adm)
