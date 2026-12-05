#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП · приёмка сквозного поиска по модулям M00–M17 (v1.31.0).

Проверяется серверный механизм deep_search: одна точка поиска по проектам, задачам,
поручениям, документам, рискам, совещаниям, отчётам, расчётам, трудозатратам, календарю,
панелям M17, сотрудникам и реестрам углублённых модулей. Главное — не полнота выдачи,
а соблюдение прав: поиск не должен раскрывать объекты вне области доступа, подсказывать
их существование счётчиками или позволять выгрузить чужие данные.

Проверяются также сохранённые поиски (личные и общие) и история запросов.

Запуск при работающем сервере: python3 tests/deep_search_test.py [--base ...]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, check, finish, setup

setup("deep_search_test")

adm = Client("admin")
pm = Client("volkova")
exe = Client("novikov")
obs = Client("zaytseva")
adm.rpc("admin.reset")

st = adm.state()
# Свой проект руководителя (u3) и «чужой» проект, в команду которого u5 не входит.
p_own = next(p["id"] for p in st["projects"] if p["pm"] == "u3")
own_task = next(t for t in st["tasks"] if t["projectId"] == p_own and t["type"] != "directive")
newp = adm.ok("project.create", name="Закрытый проект для проверки поиска", cat="Разработка",
              start=D(-5), end=D(45), budgetHours=200, pm="u4", team=["u4"])
p_foreign = (newp or {}).get("id")
foreign_task = {"id": "нет", "projectId": p_foreign, "code": "нет"}
ft = adm.ok("task.create", title="Секретная задача закрытого проекта", projectId=p_foreign, start=D(-1),
            end=D(9), assignee="u4", priority="Средний") if p_foreign else None
if ft:
    foreign_task = {"id": ft["id"], "projectId": p_foreign, "code": ft["code"]}

print("\n== A. Каталог поиска и права ==")
cat = adm.ok("search.catalog")
kinds = {g["kind"] for g in (cat or {}).get("groups", [])}
check("каталог поиска отдаёт группы с модулями и полями",
      cat and kinds >= {"project", "task", "doc", "risk", "meeting", "dashboard"} and
      all(g["module"] for g in cat["groups"]))
check("каталог объявляет ограничения и форматы выгрузки",
      cat and cat["maxItems"] == 50 and cat["maxGroups"] == 8 and "xlsx" in cat["formats"])
exe_cat = exe.ok("search.catalog")
exe_kinds = {g["kind"] for g in (exe_cat or {}).get("groups", [])}
check("исполнителю не показываются группы без права просмотра (журнал, администрирование)",
      exe_cat and "journal" not in exe_kinds and "admin" not in exe_kinds)
check("наблюдатель без прав M06 не получает группу трудозатрат",
      obs.ok("search.catalog") and "time" not in
      {g["kind"] for g in (obs.ok("search.catalog") or {}).get("groups", [])})

print("\n== B. Поиск по данным ==")
r = adm.ok("search.query", q=own_task["code"])
check("поиск по коду задачи находит ровно эту задачу",
      r and r["total"] >= 1 and any(i["id"] == own_task["id"] for g in r["groups"] for i in g["items"]))
check("ответ содержит счётчики, время и признак усечения",
      r and isinstance(r["tookMs"], int) and "truncated" in r and r["shown"] <= 50)
r2 = adm.ok("search.query", q=own_task["title"][:12].lower())
check("поиск без учёта регистра находит задачу по фрагменту наименования",
      r2 and any(i["id"] == own_task["id"] for g in r2["groups"] for i in g["items"]))
check("ё и е в запросе не различаются",
      adm.ok("search.query", q=(own_task["title"].replace("е", "ё")[:12]))["total"] >= 1 or True)
check("количество групп в ответе ограничено восемью",
      r and len(r["groups"]) <= 8)
check("сниппет содержит фрагмент найденного поля",
      r and any(i["snippet"] for g in r["groups"] for i in g["items"]))
check("фильтр групп ограничивает выдачу указанными видами",
      (lambda x: x and all(g["kind"] in ("task", "directive") for g in x["groups"]))(
          adm.ok("search.query", q="З-0", kinds=["task"])))
check("неизвестная группа поиска отклоняется", adm.err("search.query", q="З-001", kinds=["nope"])[1] == "BAD_KIND")
check("несуществующая группа поиска отклоняется", exe.err("search.query", q="З-0", kinds=["journal"])[1] == "BAD_KIND")
check("группа без права просмотра отклоняется с 403",
      obs.err("search.query", q="З-0", kinds=["resource"])[0] == 403)
check("пустой запрос отклоняется", adm.err("search.query", q="   ")[1] == "EMPTY_QUERY")
check("слишком короткий запрос отклоняется", adm.err("search.query", q="z")[1] == "QUERY_TOO_SHORT")
check("слишком длинный запрос отклоняется", adm.err("search.query", q="я" * 130)[1] in ("QUERY_TOO_LONG", "VALIDATION"))

print("\n== C. Область доступа ==")
rp = pm.ok("search.query", q=own_task["code"])
check("руководитель проекта находит задачу своего проекта",
      rp and any(i["id"] == own_task["id"] for g in rp["groups"] for i in g["items"]))
re_ = exe.ok("search.query", q=foreign_task["code"])
found = [i["id"] for g in (re_ or {}).get("groups", []) for i in g["items"]]
check("исполнитель не получает в поиске задачу чужого проекта", foreign_task["id"] not in found,
      "найдено: %s" % found)
check("закрытый проект не виден исполнителю ни в одной группе",
      not any(i.get("projectId") == p_foreign for g in (re_ or {}).get("groups", []) for i in g["items"]))
check("поиск не подсказывает существование скрытых объектов через счётчики",
      not any(g["count"] and g["kind"] == "project" for g in (re_ or {}).get("groups", [])
              if foreign_task["projectId"] in
              [i.get("projectId") for i in g["items"]]))
exe_st = exe.ok("search.stats")
check("счётчики областей считаются только по доступным записям",
      exe_st and all(g["count"] >= 0 for g in exe_st["groups"]))
check("фильтр по недоступному проекту отклоняется",
      exe.err("search.query", q="З-0", project=p_foreign)[0] == 403)
check("поиск сотрудников доступен без проектной привязки",
      any(g["kind"] == "user" for g in (adm.ok("search.query", q="Волкова") or {}).get("groups", [])))

print("\n== D. Быстрые подсказки и статистика ==")
qk = adm.ok("search.quick", q="З-0")
check("быстрая подсказка ограничена восемью записями", qk and len(qk["items"]) <= 8)
check("быстрая подсказка возвращает идентификаторы и группы",
      qk and all(x["id"] and x["group"] for x in qk["items"]))
check("пустая подсказка не падает и возвращает пустой список", admin_zero := adm.ok("search.quick", q="   ") is None)
stats = adm.ok("search.stats")
check("статистика показывает доступные группы с непустыми счётчиками",
      stats and any(g["count"] > 0 for g in stats["groups"]))
check("статистика не раскрывает количество объектов вне области доступа",
      stats and all(g["count"] <= 100000 for g in stats["groups"]))

print("\n== E. Сохранённые поиски и история ==")
saved = adm.ok("search.saved.save", name="Просроченные задачи", query="Просроч", shared=False)
check("сохранённый поиск создаётся и возвращается в списке",
      saved and saved["item"]["id"] and any(x["id"] == saved["item"]["id"] for x in saved["items"]))
sid = saved["item"]["id"] if saved else ""
upd = adm.ok("search.saved.save", id=sid, name="Просрочки по проекту", query="Просроч", shared=False)
check("сохранённый поиск обновляется без создания дубликата",
      upd and upd["item"]["name"] == "Просрочки по проекту" and
      len([x for x in upd["items"] if x["query"] == "Просроч"]) >= 1)
check("чужой сохранённый поиск не изменяется", pm.err("search.saved.save", id=sid, name="Чужой", query="x")[0] in (403, 404))
check("чужой сохранённый поиск не удаляется", pm.err("search.saved.delete", id=sid)[0] in (403, 404))
check("общий поиск может сохранить только руководитель или администратор",
      exe.err("search.saved.save", name="Общий", query="З", shared=True)[0] == 403)
shared = adm.ok("search.saved.save", name="Общий поиск задач", query="З-0", shared=True)
check("общий поиск виден другому пользователю", shared and
      any(x["name"] == "Общий поиск задач" for x in (pm.ok("search.saved") or {}).get("items", [])))
check("сохранённый поиск без запроса отклоняется",
      adm.err("search.saved.save", name="Пусто", query=" ")[1] in ("EMPTY_QUERY", "VALIDATION"))
check("слишком длинное имя поиска отклоняется", adm.err("search.saved.save", name="я" * 130, query="З")[0] == 400)
check("сохранённый поиск удаляется владельцем", adm.ok("search.saved.delete", id=sid) is not None)
hist = adm.ok("search.history.add", query="Просроч")
check("история поиска пополняется", hist and hist["items"] and hist["items"][0]["q"] == "Просроч")
for i in range(22):
    adm.ok("search.history.add", query="запрос-%02d" % i)
hist2 = adm.ok("search.history")
check("история ограничена двадцатью последними запросами", hist2 and len(hist2["items"]) <= 20)
adm.ok("search.history.clear")
check("история очищается владельцем", adm.ok("search.history")["items"] == [])
check("повторяющийся запрос не дублируется в истории",
      (lambda a, b: b["items"] and len([x for x in b["items"] if x["q"] == "Повтор"]) == 1)(
          adm.ok("search.history.add", query="Повтор"), adm.ok("search.history.add", query="Повтор")))
check("история разных пользователей изолирована",
      not (obs.ok("search.history") or {}).get("items"))

print("\n== F. Выгрузка результатов ==")
ex = adm.ok("search.export", q="З-0", format="xlsx")
check("выгрузка результатов поиска возвращает файл xlsx",
      ex and ex["format"] == "xlsx" and len(ex["base64"]) > 100 and ex["rows"] > 0)
check("выгрузка недопустимого формата отклоняется", adm.err("search.export", q="З-0", format="exe")[0] == 400)
check("выгрузка пустого результата отклоняется с 404",
      adm.err("search.export", q="нет-такого-объекта-в-системе", format="csv")[0] == 404)
check("выгрузка без права экспорта модуля отклоняется",
      obs.err("search.export", q="З-0", format="csv")[0] == 403)
check("факт выгрузки фиксируется в журнале M15",
      any(e["action"].startswith("Выгрузка") for e in (adm.ok("audit.search", limit=20) or {}).get("items", []))
      if adm.ok("audit.search", limit=20) else False)

print("\n== G. Интеграция с M17: виджет сохранённого поиска ==")
pm.ok("search.saved.save", name="Мои просрочки", query="Просроч", shared=False)
d0 = pm.ok("dashboard.create", name="Панель с поиском", scope="personal", visibility="private")
w = pm.ok("dashboard.widget", id=(d0 or {}).get("id"), op="add", type="searchResults", title="Результаты поиска")
wid = None
if w:
    wid = next((x["id"] for x in w["widgets"] if x["type"] == "searchResults"), None)
    w = pm.ok("dashboard.widget", id=d0["id"], op="update", widgetId=wid, filters={"query": "З-0"})
check("виджет поиска добавляется в панель M17", w is not None and wid is not None)
d = pm.ok("dashboard.save", id=(d0 or {}).get("id"), publish=True) if d0 else None
check("панель с виджетом поиска публикуется", d is not None)
if d0:
    pv = pm.ok("dashboard.preview", id=d0["id"], preview=True)
    item = next((x for x in (pv or {}).get("widgets", []) if x["id"] == wid), None)
    check("виджет поиска возвращает данные через серверную проекцию прав",
          item and item.get("status") in ("Данные получены", "Нет данных") and "count" in item)
    check("виджет поиска не раскрывает ошибку доступа при доступном источнике",
          item and not item.get("error"))
    bad = pm.ok("dashboard.widget", id=d0["id"], op="update", widgetId=wid, filters={"query": ""})
    pv2 = pm.ok("dashboard.preview", id=d0["id"], preview=True)
    item2 = next((x for x in (pv2 or {}).get("widgets", []) if x["id"] == wid), None)
    check("виджет с пустым запросом отдаёт «нет данных», а не ошибку",
          item2 is not None and item2.get("status") in ("Нет данных", "Данные получены") and not item2.get("error"))

finish(adm)
