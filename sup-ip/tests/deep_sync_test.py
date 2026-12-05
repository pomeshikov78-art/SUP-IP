#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП · приёмка устойчивости соединения и восстановления состояния (ТТ-2 §9.4, §25).

Проверяется серверный механизм deep_sync: очередь операций клиента применяется
идемпотентно, отказ одной операции не отменяет остальные, конфликт ревизии не приводит
к молчаливой перезаписи, состояние представления переживает перезагрузку, а после
переподключения клиент получает дельту или полный снимок. Дополнительно — растровая
выгрузка графика M04 (PNG) и раздельное отображение плановых и фактических сроков.

Запуск при работающем сервере: python3 tests/deep_sync_test.py [--base ...]
"""
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, check, cov, finish, rev, setup

setup("deep_sync_test")

adm = Client("admin")
pm = Client("volkova")
exe = Client("novikov")
adm.rpc("admin.reset")

st = adm.state()
p1 = st["projects"][0]["id"]
tasks = [t for t in st["tasks"] if t["projectId"] == p1]
t1 = tasks[0]
print("\n== A. Пульс сервера и состояние соединения ==")
net = adm.ok("net.status")
cov("TP-VIS-21", "сервер сообщает состояние связи, версию и курсор ревизии",
    net and net["online"] and net["schema"] >= 18 and net["rev"] > 0 and net["queueLimit"] == 50)
cov("TP-VIS-21", "каталог операций очереди ограничен предметными модулями",
    net and "task.update" in net["actions"] and "admin.reset" not in net["actions"] and "sync.push" not in net["actions"])

print("\n== B. M02: потеря связи и восстановление ==")
q = [{"opId": "m02-a", "action": "task.comment", "payload": {"id": t1["id"], "text": "Комментарий из очереди"}},
     {"opId": "m02-b", "action": "task.progress", "payload": {"id": t1["id"], "value": 55}}]
r = adm.ok("sync.push", ops=q)
cov("TP-M02-33", "очередь операций M02 применяется сервером после восстановления связи",
    r and r["applied"] == 2 and r["rejected"] == 0)
again = adm.ok("sync.push", ops=q)
cov(["TP-M02-34", "ST-2-07"], "повторная отправка той же очереди не задваивает операции",
    again and again["applied"] == 0 and again["duplicates"] == 2)
card = adm.ok("task.card", id=t1["id"])
comments = [c for c in (card or {}).get("comments", []) if c.get("text") == "Комментарий из очереди"]
prog = next((x["progress"] for x in adm.state()["tasks"] if x["id"] == t1["id"]), None)
cov("TP-M02-34", "состояние задачи после синхронизации содержит ровно одно применение",
    len(comments) == 1 and prog == 55, "%s / %s" % (len(comments), prog))

print("\n== C. M03: канбан в очереди ==")
boards = adm.ok("board.list") or []
bid = boards[0]["id"] if boards else (adm.ok("board.save", name="Доска синхронизации", projectId=p1) or {}).get("id")
board = adm.ok("board.list")[0] if adm.ok("board.list") else adm.ok("board.save", name="Доска синхронизации", projectId=p1)
bid = board["id"]
col = next(c for c in board["columns"] if c["id"] == "work")
mv = [t for t in adm.state()["tasks"] if t["projectId"] == p1 and t["status"] == "Готова к выполнению"]
tid = mv[0]["id"] if mv else adm.ok("task.create", projectId=p1, title="Задача для проверки очереди",
                                    assignee="u5", priority="Средний", start=D(1), end=D(4), planHours=8,
                                    initialStatus="Готова к выполнению")["id"]
r = adm.ok("sync.push", ops=[{"opId": "m03-a", "action": "board.move", "payload": {"id": bid, "taskId": tid, "columnId": col["id"]}}])
cov("TP-M03-33", "перемещение карточки канбана из очереди применяется с проверкой перехода",
    r and r["applied"] == 1 and next(x["status"] for x in adm.state()["tasks"] if x["id"] == tid) == "В работе")
bad = adm.ok("sync.push", ops=[{"opId": "m03-b", "action": "board.move", "payload": {"id": bid, "taskId": tid, "columnId": "нет-колонки"}}])
cov("TP-M03-34", "недопустимое перемещение отклоняется, очередь не разрушается",
    bad and bad["rejected"] == 1 and bad["results"][0]["status"] == "rejected")

print("\n== D. M04: график, факт и растровая выгрузка ==")
done = [t for t in adm.state()["tasks"] if t["status"] in ("Принята", "Закрыта")]
dt = done[0] if done else t1
adm.ok("task.actual", id=dt["id"], actualStart=D(-9), actualEnd=D(-2))
plan = adm.ok("gantt.plan", projectId=dt["projectId"])
row = next((x for x in (plan or {}).get("rows", []) if x["id"] == dt["id"]), {})
cov("AC-M04-17", "фактические сроки идут отдельными полями и не подменяют план",
    row.get("actualStart") == D(-9) and row.get("actualEnd") == D(-2) and row.get("start") and row.get("end")
    and (row.get("actualStart") != row.get("start") or row.get("actualEnd") != row.get("end")))
cov("AC-M04-17", "отклонение факта от плана рассчитывается в днях",
    isinstance(row.get("factShiftDays"), int))
png = adm.ok("gantt.png", projectId=dt["projectId"])
body = base64.b64decode(png["base64"]) if png else b""
cov("TP-M04-27", "график выгружается в PNG (сигнатура файла и размеры)",
    body[:8] == b"\x89PNG\r\n\x1a\n" and png["width"] > 200 and png["height"] > 100 and len(body) > 1000)
png2 = adm.ok("gantt.export", projectId=dt["projectId"], format="png")
cov("TP-M04-27", "экспорт графика в формате PNG доступен через общий экспорт",
    png2 and png2.get("format") == "png" and base64.b64decode(png2["base64"])[:4] == b"\x89PNG")
cov("TP-M04-27", "выгрузка PNG фиксируется в журнале M15",
    any("PNG" in e.get("action", "") for e in (adm.ok("audit.search", module="gantt", limit=20) or {}).get("items", [])))
adm.ok("sync.view.save", view="gantt:" + dt["projectId"], state={"filters": {"late": True}, "scroll": 240, "scale": "week"})
back = adm.ok("sync.view.get", view="gantt:" + dt["projectId"])
cov(["TP-M04-32", "TP-VIS-22"], "состояние графика восстанавливается после перезагрузки страницы",
    back and back["restored"] and back["state"]["scroll"] == 240 and back["state"]["scale"] == "week")

print("\n== E. M05/M07/M12: операции из очереди ==")
res = adm.ok("res.save", name="Ресурс синхронизации", userId="u5", capacity=8, role="Инженер")
rid = (res or {}).get("id")
r = adm.ok("sync.push", ops=[{"opId": "m05-a", "action": "res.save", "payload": {"id": rid, "name": "Ресурс синхронизации (обновлён)", "capacity": 6}}])
cov("TP-M05-37", "изменение ресурса из очереди применяется после восстановления связи",
    r and r["applied"] == 1 and (adm.ok("res.card", id=rid) or {}).get("resource", {}).get("capacity") == 6)
cp = adm.ok("cp.save", name="КТ синхронизации", projectId=p1, date=D(5), owner="u3")
r = adm.ok("sync.push", ops=[{"opId": "m07-a", "action": "cp.save", "payload": {"id": cp["id"], "name": "КТ синхронизации (обновлена)", "date": D(6)}}])
cov("TP-M07-35", "контрольная точка изменяется из очереди без потери данных",
    r and r["applied"] == 1 and (adm.ok("cp.card", id=cp["id"]) or {}).get("point", {}).get("name", "").endswith("(обновлена)"))
ev = adm.ok("cal.save", title="Событие синхронизации", date=D(2), calendar="personal")
r = adm.ok("sync.push", ops=[{"opId": "m12-a", "action": "cal.move", "payload": {"id": ev["id"], "date": D(3), "reason": "Перенос после восстановления связи"}}])
cov("TP-M12-36", "перенос события календаря из очереди применяется первичным модулем",
    r and r["applied"] == 1)

print("\n== F. Конфликт версий и разрешение ==")
fresh = adm.ok("task.card", id=t1["id"])
stale = int(fresh["revision"]) - 1
r = adm.ok("sync.push", ops=[{"opId": "conf-1", "action": "task.progress",
                              "payload": {"id": t1["id"], "value": 61, "expectedRevision": stale}}])
cov("ST-4-11", "конкурентное изменение из очереди отклоняется по ревизии (409)",
    r and r["conflicts"] == 1 and r["results"][0]["error"]["code"] == "CONFLICT")
conf = adm.ok("sync.conflicts")
cov("TP-VIS-23", "конфликт содержит серверную версию объекта для разрешения",
    conf and conf["total"] >= 1 and conf["items"][0]["server"] and conf["items"][0]["server"]["revision"] >= fresh["revision"])
res_ok = adm.ok("sync.resolve", opId="conf-1", strategy="client", payload={"id": t1["id"], "value": 61})
cov("TP-VIS-23", "разрешение конфликта «применить свою версию» выполняется сервером",
    res_ok and res_ok["applied"] and next(x["progress"] for x in adm.state()["tasks"] if x["id"] == t1["id"]) == 61)
cov("TP-VIS-23", "повторное разрешение того же конфликта отклоняется",
    adm.err("sync.resolve", opId="conf-1", strategy="discard")[1] == "ALREADY_RESOLVED")
pend = adm.ok("sync.pending")
cov("TP-VIS-21", "нерешённые операции видны в списке ожидания", pend and isinstance(pend["items"], list))

print("\n== G. Права, изоляция и границы очереди ==")
r = exe.ok("sync.push", ops=[{"opId": "exec-1", "action": "cp.save", "payload": {"name": "Чужая КТ", "projectId": p1, "date": D(4), "owner": "u3"}}])
cov("ST-1-16", "операция без прав отклоняется поэлементно, а не выполняется",
    r and r["rejected"] == 1 and r["results"][0]["error"]["code"] == "FORBIDDEN")
r = adm.ok("sync.push", ops=[{"opId": "bad-1", "action": "admin.user.create", "payload": {"login": "x", "name": "x", "role": "exec", "password": "demo1234"}}])
cov("ST-2-03", "очередь не позволяет обойти API: административные операции недоступны",
    r and r["results"][0]["error"]["code"] == "UNKNOWN_SYNC_ACTION")
cov("TP-M02-33", "пустая очередь отклоняется", adm.err("sync.push", ops=[])[1] == "EMPTY_QUEUE")
cov("TP-M02-33", "дубликат opId внутри одной очереди отклоняется",
    adm.err("sync.push", ops=[{"opId": "d", "action": "task.comment", "payload": {"id": t1["id"], "text": "a"}},
                              {"opId": "d", "action": "task.comment", "payload": {"id": t1["id"], "text": "b"}}])[1] == "DUPLICATE_OP")
cov("TP-M02-33", "очередь ограничена 50 операциями",
    adm.err("sync.push", ops=[{"opId": "x%d" % i, "action": "task.comment", "payload": {"id": t1["id"], "text": "t"}} for i in range(51)])[0] == 400)
mixed = adm.ok("sync.push", ops=[{"opId": "mix-1", "action": "task.comment", "payload": {"id": t1["id"], "text": "до отказа"}},
                                 {"opId": "mix-2", "action": "task.progress", "payload": {"id": "нет-такой", "value": 10}},
                                 {"opId": "mix-3", "action": "task.comment", "payload": {"id": t1["id"], "text": "после отказа"}}])
cov(["TP-M03-34", "TP-M05-37", "TP-M07-35", "TP-M12-36"], "отказ одной операции не отменяет остальные в очереди",
    mixed and mixed["applied"] == 2 and mixed["rejected"] == 1)
after = adm.ok("task.card", id=t1["id"])
texts = [c.get("text") for c in (after or {}).get("comments", [])]
cov("TP-M02-34", "операции до и после отказа сохранены в БД",
    "до отказа" in texts and "после отказа" in texts)

print("\n== H. Догоняющее чтение и отключение модуля ==")
cur = (adm.ok("net.status") or {}).get("rev")
pull = adm.ok("sync.pull", cursor=cur)
cov("TP-M04-32", "при актуальном курсоре сервер сообщает об отсутствии изменений",
    pull and pull["mode"] in ("same", "delta"))
adm.ok("task.comment", id=t1["id"], text="изменение после курсора")
pull2 = adm.ok("sync.pull", cursor=cur)
cov("TP-M04-32", "после изменений клиент получает дельту или полный снимок",
    pull2 and pull2["mode"] in ("delta", "full") and pull2["cursor"] > cur)
full = adm.ok("sync.pull", cursor=0)
cov("TP-VIS-22", "полный снимок содержит данные всех модулей пользователя",
    full and full["mode"] == "full" and full["state"]["tasks"] and full["state"]["projects"])
adm.ok("sys.module.activate", module="kanban", enabled=False)
r = adm.ok("sync.push", ops=[{"opId": "off-1", "action": "board.move", "payload": {"id": bid, "taskId": tid, "status": "В работе"}}])
cov("ST-2-04", "операции отключённого модуля блокируются с сохранением данных",
    r and r["results"][0]["error"]["code"] == "MODULE_DISABLED")
adm.ok("sys.module.activate", module="kanban", enabled=True)
cov("ST-2-05", "после включения модуля его данные доступны", bool(adm.ok("board.list")))

print("\n== I. Персональные состояния представлений ==")
adm.ok("sync.view.save", view="tasks:registry", state={"columns": ["code", "status"], "sort": "end", "filters": {"late": True}})
pm.ok("sync.view.save", view="tasks:registry", state={"columns": ["code"], "sort": "code"})
a = adm.ok("sync.view.get", view="tasks:registry")
b = pm.ok("sync.view.get", view="tasks:registry")
cov("TP-VIS-22", "состояния представлений персональны и не пересекаются между пользователями",
    a and b and a["state"]["sort"] == "end" and b["state"]["sort"] == "code")
views = adm.ok("sync.views")
cov("TP-VIS-22", "реестр сохранённых представлений пользователя доступен",
    views and views["total"] >= 2)
cov("TP-VIS-22", "недопустимое имя представления отклоняется",
    adm.err("sync.view.save", view="плохое имя!", state={})[1] == "BAD_VIEW")
summary = adm.ok("sync.summary")
cov("TP-VIS-23", "сводка синхронизации содержит счётчики применённых и отклонённых операций",
    summary and summary["byStatus"]["applied"] >= 5 and summary["cursor"] > 0)

finish(adm)
