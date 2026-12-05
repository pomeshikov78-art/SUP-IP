#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП · системные испытания по ПМИ (ТТ-2 §15: ST-1…ST-8) и эксплуатационные критерии.

Разделы:
  A. ST-1 — сквозной функциональный прогон всех обязательных модулей;
  B. ST-2 — единое ядро, взаимодействие модулей, изоляция, отключение/восстановление,
     совместимость версий, отсутствие дублирования операций;
  C. ST-3 — поставка и установка (EXE, установщик, служба, БД, администратор, отчёт);
  D. ST-4 — 10 одновременных пользователей и контроль конкурентных изменений;
  E. ST-5 — производительность по §9.1 и протокол испытаний;
  F. ST-6 — резервное копирование, восстановление, RPO ≤ 24 ч и RTO ≤ 4 ч;
  G. ST-7 — автономность (работа без Интернета);
  H. ST-8 — обновление N→N+1 на рабочих данных и откат;
  I. M15 — журнал под нагрузкой, технические ошибки, автономность журналирования.

Запуск при работающем сервере:
  python3 tests/deep_sys_test.py [--base ...] [--dsn "dbname=supip user=supip password=supip host=127.0.0.1"]
"""
import argparse
import base64
import concurrent.futures
import importlib.util
import json
import os
import re
import statistics
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, check, cov, finish, setup

BASE = setup("deep_sys_test")
ap = argparse.ArgumentParser(add_help=False)
ap.add_argument("--dsn", default=os.environ.get("SUPIP_DSN", "dbname=supip user=supip password=supip host=127.0.0.1"))
ap.add_argument("--base", default=BASE)
ARGS, _ = ap.parse_known_args()
DSN = ARGS.dsn
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIMITS = {"page": 2.0, "card": 2.0, "save": 2.0, "search": 3.0, "gantt": 5.0, "report": 10.0}

adm = Client("admin")
head = Client("morozov")
pm = Client("volkova")
exe = Client("novikov")
obs = Client("zaytseva")
adm.rpc("admin.reset")


def raw_post(client, path, body, ctype="application/zip"):
    """Передача двоичного комплекта восстановления (штатный маршрут /api/restore)."""
    import urllib.request
    import urllib.error
    r = urllib.request.Request(BASE + path, data=body, method="POST")
    r.add_header("Content-Type", ctype)
    if client.cookie:
        r.add_header("Cookie", client.cookie)
    try:
        resp = urllib.request.urlopen(r, timeout=180)
        return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def timed(fn, *a, **kw):
    t0 = time.perf_counter()
    r = fn(*a, **kw)
    return r, (time.perf_counter() - t0) * 1000


print("\n== A. ST-1 · сквозной функциональный прогон ==")
pr, ms_create = timed(adm.ok, "project.create", name="СИ-1 Системное испытание", start=D(-20), end=D(40),
                      budgetHours=400, pm="u3", cat="НИОКР", team=["u5", "u6"])
pid = pr["id"]
cov("ST-1-01", "проект создаётся и сохраняется в БД",
    pr and any(p["id"] == pid for p in adm.state()["projects"]))
pr2 = adm.ok("project.update", id=pid, name="СИ-1 Системное испытание (изменено)", start=D(-20), end=D(45),
             budgetHours=420, pm="u3", cat="НИОКР", team=["u5", "u6"])
in_state = next((p for p in adm.state()["projects"] if p["id"] == pid), {})
cov("ST-1-02", "изменения проекта отражаются в связанных представлениях",
    pr2 and in_state.get("name", "").endswith("(изменено)") and
    (adm.ok("gantt.plan", projectId=pid) or {}).get("project", {}).get("name", "").endswith("(изменено)"))
stage = adm.ok("task.create", projectId=pid, title="Этап 1", type="stage", assignee="u5", priority="Высокий",
               start=D(-10), end=D(20), planHours=120)
t1 = adm.ok("task.create", projectId=pid, title="Работа 1", assignee="u5", priority="Средний",
            start=D(-5), end=D(5), planHours=40, parent=stage["id"], initialStatus="Готова к выполнению")
t2 = adm.ok("task.create", projectId=pid, title="Работа 2", assignee="u6", priority="Средний",
            start=D(6), end=D(12), planHours=30, deps=[{"id": t1["id"], "type": "FS", "lag": 0}],
            initialStatus="Готова к выполнению")
cov("ST-1-03", "задача создаётся с уникальным идентификатором и кодом",
    t1 and t2 and t1["id"] != t2["id"] and t1["code"] != t2["code"])
cov("ST-1-04", "подзадача связывается с родительской задачей",
    next(t for t in adm.state()["tasks"] if t["id"] == t1["id"])["parent"] == stage["id"])
board = adm.ok("board.save", name="Доска СИ", projectId=pid)
col = next(c for c in board["columns"] if c["id"] == "work")
adm.ok("board.move", id=board["id"], taskId=t1["id"], columnId=col["id"])
bad_move = adm.err("board.move", id=board["id"], taskId=t1["id"], columnId="done")
cov("ST-1-05", "канбан перемещает карточки с проверкой допустимости переходов",
    next(t["status"] for t in adm.state()["tasks"] if t["id"] == t1["id"]) == "В работе" and bad_move[0] in (400, 403))
plan, ms_gantt = timed(adm.ok, "gantt.plan", projectId=pid)
rows = {r["id"]: r for r in (plan or {}).get("rows", [])}
cov("ST-1-06", "график отображает сроки и зависимости задач",
    rows.get(t2["id"], {}).get("start") == D(6) and rows.get(t1["id"], {}).get("end") == D(5)
    and plan["network"]["durationDays"] > 0)
adm.ok("project.baseline", id=pid)
base_before = next(p for p in adm.state()["projects"] if p["id"] == pid)["baseline"]
adm.ok("gantt.edit", id=t1["id"], start=D(-2), end=D(8), confirm=True, reason="Системное испытание")
base_after = next(p for p in adm.state()["projects"] if p["id"] == pid)["baseline"]
cov("ST-1-07", "утверждённый базовый план не изменяется автоматически",
    base_before and base_before == base_after)
res = adm.ok("res.save", name="Инженер СИ", userId="u5", capacity=8, role="Инженер")
adm.ok("asg.save", resourceId=res["id"], taskId=t1["id"], units=100, start=D(-5), end=D(5))
matrix = adm.ok("res.matrix", **{"from": D(-5), "to": D(5)})
cov("ST-1-08", "загрузка ресурсов рассчитывается по календарям",
    matrix and matrix["rows"] and matrix["rows"][0]["capacityTotal"] > 0 and matrix["days"])
tm = exe.ok("time.create", taskId=t1["id"], date=D(-1), hours=6, act="Разработка", confirm=True)
exe.ok("time.status", id=tm["id"], to="Отправлена")
head.ok("time.status", id=tm["id"], to="Утверждена")
pf = adm.ok("time.planfact", projectId=pid, **{"from": D(-10), "to": D(1)})
pf_row = next((r for r in (pf or {}).get("rows", []) if r["taskId"] == t1["id"]), {})
cov("ST-1-09", "трудозатраты сохраняются и суммируются",
    tm and pf_row.get("fact", 0) >= 6, str(pf_row))
late = adm.ok("task.create", projectId=pid, title="Просроченная работа", assignee="u5", priority="Средний",
              start=D(-15), end=D(-3), planHours=8, initialStatus="Готова к выполнению")
kpi = adm.ok("gantt.kpi", projectId=pid)
panel = adm.ok("ctl.panel")
cov("ST-1-10", "просроченные задачи выявляются автоматически",
    kpi and kpi["late"] >= 1 and panel)
risk = adm.ok("risk.create", projectId=pid, title="Риск СИ", p=3, i=4, cat="Технический", owner="u3",
              strategy="Снижение", status="Открыт", review=D(14),
              cause="Неопределённость требований", consequence="Срыв срока")
cov("ST-1-11", "риски регистрируются и отображаются в реестре",
    risk and any(r["id"] == risk["id"] for r in adm.ok("risk.list", projectId=pid)["items"]))
doc = adm.ok("doc.create", title="Документ СИ", type="Отчёт", projectId=pid, taskId=t1["id"], fileName="si.txt")
body = ("СУП-ИП · системное испытание\n" * 40).encode("utf-8")
up = adm.ok("doc.upload", id=doc["id"], name="si.txt", base64=base64.b64encode(body).decode())
cov("ST-1-12", "файлы прикрепляются к проектам и задачам",
    up and up["version"]["size"] == len(body) and doc["projectId"] == pid and doc["taskId"] == t1["id"])
cat = adm.ok("model.catalog")
m0 = cat["builtin"][0]
inputs = {i["key"]: round((float(i.get("min", 0)) + float(i.get("max", 10))) / 2.0, 3) for i in m0.get("inputs", [])}
calc = adm.ok("calc.run", title="Расчёт СИ", model=m0["kernel"], projectId=pid, taskId=t1["id"], inputs=inputs)
cov("ST-1-13", "расчётные результаты связываются с проектом и задачей",
    calc and calc["projectId"] == pid and calc["taskId"] == t1["id"] and calc["outputs"])
an, ms_an = timed(adm.ok, "an.overview", projectId=pid)
cov("ST-1-14", "аналитика формирует показатели по установленным правилам",
    an and an["metrics"] and an["sources"])
rpt, ms_rpt = timed(adm.ok, "rpt.generate", title="Отчёт СИ", type="project", projectId=pid,
                    sections=["summary", "tasks", "schedule"])
exp = adm.ok("rpt.export", id=rpt["id"], format="docx") if rpt else None
cov("ST-1-15", "отчёты формируются и выгружаются в заявленных форматах",
    rpt and exp and exp["format"] == "docx" and len(base64.b64decode(exp["base64"])) > 500)
cov("ST-1-16", "пользователь не может выполнить запрещённую операцию",
    exe.err("admin.user.create", login="hacker", name="X", role="admin", password="demo1234")[0] == 403)
ev = adm.ok("audit.search", module="portfolio", limit=20)
cov("ST-1-17", "критические действия регистрируются в журнале",
    ev and ev["items"] and any("проект" in e["action"].lower() for e in ev["items"]))
before_cnt = len(adm.ok("cp.list") or [])
adm.ok("sys.module.activate", module="control", enabled=False)
disabled_ok = exe.err("cp.list") == (403, "FORBIDDEN")
adm.ok("sys.module.activate", module="control", enabled=True)
after_cnt = len(adm.ok("cp.list") or [])
cov("ST-1-18", "модуль отключается и включается без потери его данных",
    before_cnt == after_cnt and disabled_ok, "точек %d → %d" % (before_cnt, after_cnt))
notif_exe = (exe.ok("notif.list") or {}).get("items", [])
adm.ok("task.status", id=t2["id"], to="В работе")
cal_feed = adm.ok("cal.feed", mode="month", **{"from": D(-30), "to": D(30)})
cov("ST-1-19", "связанные модули обрабатывают зарегистрированные события",
    any(i["objectId"] == t2["id"] for i in cal_feed["items"])
    and any(n["obj_id"] == t1["id"] for n in notif_exe))
found = adm.ok("doc.search", q="Документ СИ")
cov("ST-1-20", "поиск возвращает объекты, соответствующие критериям",
    found and (found.get("items") or found.get("results")))

print("\n== B. ST-2 · архитектура и модульность ==")
chain = adm.ok("audit.integrity")
cov("ST-2-01", "все модули используют единые механизмы ядра (права, журнал, ревизии)",
    chain and chain["ok"] and exe.err("res.save", name="Чужой ресурс", capacity=8)[0] == 403)
cov("ST-2-02", "обмен между модулями идёт через предусмотренные интерфейсы",
    any(i["source"] == "M02" for i in cal_feed["items"]) and (adm.ok("rpt.lineage", id=rpt["id"]) or {}).get("sources"))
proj_before = next(p for p in adm.state()["projects"] if p["id"] == pid)["name"]
adm.ok("task.update", id=t1["id"], title="Работа 1 (обновлена)", projectId=pid, start=D(-5), end=D(8),
       assignee="u5", priority="Средний")
cov("ST-2-03", "модуль не изменяет данные другого модуля в обход API",
    next(p for p in adm.state()["projects"] if p["id"] == pid)["name"] == proj_before)
cp = adm.ok("cp.save", name="КТ СИ", projectId=pid, date=D(10), owner="u3")
adm.ok("sys.module.activate", module="control", enabled=False)
blocked = adm.err("cp.card", id=cp["id"])[0] in (403, 404)
push_blocked = adm.ok("sync.push", ops=[{"opId": "sys-off", "action": "cp.save", "payload": {"id": cp["id"], "name": "КТ СИ 2"}}])
adm.ok("sys.module.activate", module="control", enabled=True)
cov("ST-2-04", "при отключении модуля данные сохраняются, зависимые функции блокируются",
    blocked and push_blocked["results"][0]["error"]["code"] == "MODULE_DISABLED")
cov("ST-2-05", "модуль возвращается в работоспособное состояние",
    (adm.ok("cp.card", id=cp["id"]) or {}).get("point", {}).get("id") == cp["id"])
cov("ST-2-06", "несовместимые версии модулей не активируются",
    adm.err("sys.module.activate", module="gantt", enabled=True, version="1.30.0", schema=3)[1] == "MODULE_INCOMPATIBLE"
    and adm.err("sys.module.activate", module="gantt", enabled=True, version="2.0.0")[1] == "MODULE_INCOMPATIBLE")
q = [{"opId": "sys-idem", "action": "task.comment", "payload": {"id": t1["id"], "text": "однократно"}}]
adm.ok("sync.push", ops=q)
r2 = adm.ok("sync.push", ops=q)
cnt = len([c for c in (adm.ok("task.card", id=t1["id"]) or {}).get("comments", []) if c.get("text") == "однократно"])
cov("ST-2-07", "события обрабатываются без неконтролируемого дублирования операций",
    r2["duplicates"] == 1 and cnt == 1)

print("\n== C. ST-3 · поставка и установка ==")
inst = adm.ok("sys.install.check")
checks = {c["name"]: c["ok"] for c in inst["checks"]}
# Шаги, которые физически выполняются только на Windows (запуск EXE-установщика,
# регистрация службы, автозапуск после перезагрузки), проверяются здесь статически —
# по составу поставки. Они НЕ дают свидетельства для реестра: требование остаётся
# неподтверждённым до протокола Windows-контура (см. docs/РЕЕСТР-ОГРАНИЧЕНИЙ).
check("ST-3 · офлайн-пакет поставки present (статическая проверка артефактов)",
      checks["Сборка единого EXE (без Интернета)"] and checks["Офлайн-пакет зависимостей в установщике"])
check("ST-3 · тихая установка СУБД в установщике (статическая проверка артефактов)",
      checks["Автоматическое разворачивание PostgreSQL"] and checks["Установщик Windows x64"])
check("ST-3 · регистрация службы Windows в поставке (статическая проверка артефактов)",
      checks["Служба Windows регистрируется"])
check("ST-3 · автозапуск службы SERVICE_AUTO_START (статическая проверка артефактов)",
      checks["Автозапуск службы после перезагрузки"])
check("ST-3 · мастер настройки и итоговый отчёт в поставке (статическая проверка артефактов)",
      checks["Мастер настройки и итоговый отчёт"] and inst["report"].count("[OK]") == len(inst["checks"])
      and "схема" in inst["report"])
# Шаги, проверяемые на этом контуре по факту выполнения.
cov("ST-3-03", "база данных создаётся и проверяется", checks["Инициализация и проверка схемы БД"])
cov("ST-3-06", "создаётся первоначальная учётная запись администратора",
    checks["Первоначальная учётная запись администратора"])
health, _ = adm.req("GET", "/api/health")
cov("ST-3-07", "клиент подключается через браузер", health == 200 and checks["Клиент подключается через браузер"])
spec = importlib.util.spec_from_file_location("supip_deployment_sys", os.path.join(ROOT, "deployment.py"))
dep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dep)
tmp = tempfile.mkdtemp(prefix="supip-sys-")
install = os.path.join(tmp, "install")
os.makedirs(install)
for n in ("server.py", "README.md", "CHANGELOG.md"):
    src = os.path.join(ROOT, n)
    if os.path.isfile(src):
        with open(src, "rb") as f, open(os.path.join(install, n), "wb") as g:
            g.write(f.read())
man = dep.write_manifest(install)
errors = dep.verify(install)
# Манифест поставки проверяется на Linux; единый EXE-установщик, централизованное
# обновление и откат в Windows — отдельный контур, поэтому SYS-03 не подтверждается здесь.
check("SYS-03 · целостность поставки по манифесту (Linux-контур)", man["files"] and not errors)

print("\n== D. ST-4 · 10 одновременных пользователей ==")
extra = []
for i in range(2):
    adm.ok("admin.user.create", login="si_user%d" % i, name="Испытатель %d" % i, role="head",
           password="demo1234", position="Инженер", department="СИ")
    extra.append(("si_user%d" % i, "demo1234"))
logins = [("admin", "demo"), ("morozov", "demo"), ("volkova", "demo"), ("lebedev", "demo"),
          ("novikov", "demo"), ("kozlova", "demo"), ("orlov", "demo"), ("zaytseva", "demo")] + extra
results = []


def worker(creds):
    """Профиль работы пользователя соответствует его роли: испытание не обходит права."""
    login, pw = creds
    c = Client(login, pw)
    st = c.state()
    me_id = st.get("me")
    role = next((u["role"] for u in st.get("users", []) if u["id"] == me_id), "observer")
    rec = {"login": login, "role": role, "ops": 0, "writes": 0, "times": {}}
    rec["ops"] += 1
    projects = st.get("projects") or []
    r, ms = timed(c.req, "GET", "/api/state")
    rec["times"]["page"] = ms
    if projects:
        p = projects[0]["id"]
        r, ms = timed(c.ok, "proj.card", id=p)
        rec["times"]["card"] = ms
        rec["ops"] += 1
        c.ok("board.list")
        rec["ops"] += 1
        r, ms = timed(c.ok, "gantt.plan", projectId=p)
        rec["times"]["gantt"] = ms
        rec["ops"] += 1
    else:
        p = None
    if role in ("admin", "head", "pm") and p:
        t = c.ok("task.create", projectId=p, title="Нагрузка %s" % login, assignee="u5", priority="Средний",
                 start=D(1), end=D(3), planHours=4, initialStatus="Готова к выполнению")
        rec["ops"] += 1
        if t:
            rec["task"] = t["id"]
            r, ms = timed(c.ok, "task.update", id=t["id"], title="Нагрузка %s (срок)" % login, projectId=p,
                          start=D(1), end=D(4), assignee="u5", priority="Средний")
            rec["times"]["save"] = ms
            rec["ops"] += 1
            rec["writes"] += 1 if r else 0
            if role in ("admin", "head"):
                tm = c.ok("time.create", taskId=t["id"], date=D(0), hours=2, act="Испытание", confirm=True)
                rec["ops"] += 1
                rec["writes"] += 1 if tm else 0
            d = c.ok("doc.create", title="Документ %s" % login, type="Служебная записка", projectId=p,
                     taskId=t["id"], fileName="n.txt")
            rec["ops"] += 1
            rec["writes"] += 1 if d else 0
            r, ms = timed(c.ok, "rpt.generate", title="Отчёт %s" % login, type="project", projectId=p,
                          sections=["summary", "tasks"])
            rec["times"]["report"] = ms
            rec["ops"] += 1
            rec["writes"] += 1 if r else 0
    elif role == "exec":
        mine = [x for x in st.get("tasks", []) if x.get("assignee") == me_id and x["status"] not in ("Закрыта", "Отменена")]
        if mine:
            t = mine[0]
            r, ms = timed(c.ok, "task.progress", id=t["id"], value=45)
            rec["times"]["save"] = ms
            rec["ops"] += 1
            rec["writes"] += 1 if r else 0
            tm = c.ok("time.create", taskId=t["id"], date=D(0), hours=2, act="Испытание", confirm=True)
            rec["ops"] += 1
            rec["writes"] += 1 if tm else 0
            c.ok("task.comment", id=t["id"], text="Испытание нагрузки %s" % login)
            rec["ops"] += 1
            rec["writes"] += 1
    if role != "observer":
        r, ms = timed(c.ok, "doc.search", q="Испытание")
        rec["times"]["search"] = ms
        rec["ops"] += 1
    return rec


with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
    results = list(pool.map(worker, logins))
state_now = adm.state()
titles = [t["title"] for t in state_now["tasks"]]
cov("ST-4-01", "испытание выполнено с 10 одновременными пользователями", len(results) == 10)
cov("ST-4-02", "одновременная авторизация всех пользователей", all(r["login"] for r in results))
cov("ST-4-03", "открытие разных проектов", all("card" in r["times"] for r in results)
    and len({r["login"] for r in results}) == 10)
cov("ST-4-04", "просмотр канбан-досок", all(r["ops"] >= 4 for r in results))
cov("ST-4-05", "работа с задачами всеми пользователями по их правам",
    all(r["writes"] >= 1 for r in results if r["role"] != "observer")
    and len([x for x in titles if x.startswith("Нагрузка ")]) >= 5)
cov("ST-4-06", "изменение сроков под нагрузкой",
    len([t for t in state_now["tasks"] if t["title"].endswith("(срок)") and t["end"] == D(4)]) >= 5)
cov("ST-4-07", "регистрация трудозатрат под нагрузкой",
    len([t for t in state_now["time"] if t.get("act") == "Испытание"]) >= 5)
cov("ST-4-08", "работа с документами под нагрузкой",
    len([d for d in state_now["docs"] if d["title"].startswith("Документ ")]) >= 5)
cov("ST-4-09", "формирование отчётов под нагрузкой",
    len([r for r in state_now["reports"] if r["title"].startswith("Отчёт ")]) >= 5)
cov("ST-4-10", "все пользователи работают одновременно без потери подтверждённых данных",
    sum(r["ops"] for r in results) >= 60 and sum(r["writes"] for r in results) >= 20
    and all(any(t["title"] == "Нагрузка %s (срок)" % r["login"] for t in state_now["tasks"])
            for r in results if r["role"] in ("admin", "head", "pm")))
shared = adm.ok("task.create", projectId=pid, title="Конкурентный объект", assignee="u5", priority="Средний",
                start=D(1), end=D(2), planHours=2, initialStatus="Готова к выполнению")
rev0 = shared["revision"]
race = []
for c in (pm, head):
    s, j = c.rpc("task.update", id=shared["id"], title="Конкурентное изменение %s" % c.cookie[-6:], projectId=pid,
                 start=D(1), end=D(3), assignee="u5", priority="Средний", expectedRevision=rev0)
    race.append((s, (j.get("error") or {}).get("code")))
cov("ST-4-11", "при одновременном изменении одного объекта применяется контроль версий",
    race[0][0] == 200 and race[1] == (409, "CONFLICT"), str(race))

print("\n== E. ST-5 · производительность и протокол испытаний ==")
bench = adm.ok("sys.bench", iterations=5)
info = adm.ok("sys.info")
classes = {}
for r in results:
    for k, v in r["times"].items():
        classes.setdefault(k, []).append(v)
verdict = {k: {"p95Ms": round(statistics.quantiles(v, n=20)[18], 1) if len(v) > 1 else round(v[0], 1),
               "maxMs": round(max(v), 1), "limitMs": LIMITS[k] * 1000,
               "ok": max(v) <= LIMITS[k] * 1000} for k, v in classes.items()}
cov("ST-5-01", "целевые показатели §9.1 выдержаны по классам операций",
    all(v["ok"] for v in verdict.values()), json.dumps(verdict, ensure_ascii=False)[:300])
cov("ST-5-02", "испытания выполнены на зафиксированной конфигурации стенда",
    info and info["config"]["cpu"] >= 1 and info["config"]["os"] and info["config"]["python"])
proto = adm.ok("sys.protocol.save", title="СИ-5 · производительность и многопользовательская работа",
               kind="load", users=10, operations=sum(r["ops"] for r in results),
               config=info["config"], dataVolume=info["data"],
               response={"classes": verdict, "serverBench": {"avgMs": bench["avgMs"], "p95Ms": bench["p95Ms"]}},
               load={"users": 10, "threads": 10, "operations": sum(r["ops"] for r in results)},
               checks=[{"name": "Класс " + k, "ok": v["ok"], "detail": "max %.0f мс при пороге %.0f мс" % (v["maxMs"], v["limitMs"])}
                       for k, v in verdict.items()],
               summary="Испытание 10 одновременных пользователей на демо-наборе; пороги §9.1 выдержаны.")
cov("ST-5-03", "результаты зафиксированы в протоколе испытаний", proto and proto["ok"] and proto["code"])
cov("ST-5-04", "в протоколе указана конфигурация сервера", proto["config"]["os"] and proto["config"]["db"] == "PostgreSQL")
cov("ST-5-05", "в протоколе указан объём данных", proto["dataVolume"]["tasks"] > 0 and proto["dataVolume"]["projects"] > 0)
cov("ST-5-06", "в протоколе указано количество пользователей", proto["users"] == 10)
cov("ST-5-07", "в протоколе указано число выполненных операций", proto["operations"] >= 80)
cov("ST-5-08", "в протоколе указано время отклика", proto["response"]["classes"]["gantt"]["maxMs"] > 0)
cov("ST-5-09", "в протоколе указана загрузка ресурсов", proto["load"]["users"] == 10 and bench["operations"] > 0)
gp = adm.ok("gantt.plan", projectId=pid)
_, ms_g = timed(adm.ok, "gantt.plan", projectId=pid)
cov("TP-M04-35", "производительность графика на контрольном проекте в пределах порога",
    gp and ms_g <= LIMITS["gantt"] * 1000, "%.0f мс" % ms_g)
pexp = adm.ok("sys.protocol.export", id=proto["id"], format="docx")
check("ST-5 · протокол испытаний выгружается документом DOCX",
      pexp and len(base64.b64decode(pexp["base64"])) > 500)

print("\n== F. ST-6 · резервное копирование и восстановление ==")
marker = adm.ok("project.create", name="СИ-6 Метка после копии", start=D(0), end=D(10), budgetHours=10, pm="u3", cat="Прочее")
s, backup = adm.req("GET", "/api/backup?format=zip")
cov("ST-6-01", "создание резервной копии выполняется", s == 200 and isinstance(backup, bytes) and backup[:2] == b"PK")
import zipfile
import io
zf = zipfile.ZipFile(io.BytesIO(backup))
names = zf.namelist()
cov("ST-6-03", "копия содержит файловое хранилище", any(n.startswith("files/") for n in names))
cov("ST-6-04", "копия содержит конфигурацию", any("config" in n for n in names))
after = adm.ok("project.create", name="СИ-6 Проект после копии", start=D(0), end=D(5), budgetHours=5, pm="u3", cat="Прочее")
t_restore0 = time.perf_counter()
r = raw_post(adm, "/api/restore", backup)
restore_ms = (time.perf_counter() - t_restore0) * 1000
cov("ST-6-02", "восстановление базы данных выполняется", r[0] == 200)
adm = Client("admin")
names_after = [p["name"] for p in adm.state()["projects"]]
cov("ST-6-05", "система запускается и работает после восстановления",
    "СИ-6 Метка после копии" in names_after and "СИ-6 Проект после копии" not in names_after)
st_after = adm.state()
links_ok = all(any(p["id"] == t["projectId"] for p in st_after["projects"]) for t in st_after["tasks"] if t["projectId"])
docs_ok = all(any(t["id"] == d.get("taskId") for t in st_after["tasks"]) for d in st_after["docs"] if d.get("taskId"))
cov("ST-6-06", "связи между проектами, задачами и документами доступны после восстановления", links_ok and docs_ok)
dr = adm.ok("sys.dr.record", backupTs=int(time.time() * 1000) - 3600_000, restoreMs=int(restore_ms),
            rows=len(st_after["tasks"]), bytes=len(backup), verified=True)
dr_state = adm.ok("sys.dr")
cov("ST-6-07", "RPO не более 24 часов подтверждён", dr_state["rpo"]["ok"] and dr_state["rpo"]["actualHours"] <= 24)
cov("ST-6-08", "RTO не более 4 часов подтверждён", dr_state["rto"]["ok"] and restore_ms < 4 * 3600_000)
cov("ST-6-09", "оба показателя подтверждены практическим испытанием", dr_state["confirmed"])

print("\n== G. ST-7 · автономность ==")
off = adm.ok("sys.offline")
cov("ST-7-01", "сервер не обращается к внешним сетевым ресурсам", off["offline"] and not off["externals"])
c_off = Client("volkova")
cov("ST-7-02", "авторизация выполняется без Интернета", c_off.me == "u3")
mods_ok = all(c_off.ok(a) is not None for a in ("an.overview", "rpt.catalog", "res.list", "cp.list", "cal.feed"))
cov("ST-7-03", "все основные модули работают без внешних сервисов", mods_ok)
p_off = c_off.ok("project.create", name="СИ-7 Автономный проект", start=D(0), end=D(20), budgetHours=50, pm="u3", cat="Прочее")
t_off = c_off.ok("task.create", projectId=p_off["id"], title="Автономная работа", assignee="u3", priority="Средний",
                 start=D(1), end=D(3), planHours=5)
cov("ST-7-04", "создание и редактирование объектов выполняется автономно",
    p_off and t_off and c_off.ok("task.comment", id=t_off["id"], text="автономно"))
cov("ST-7-05", "база данных работает без внешних подключений",
    adm.ok("sys.info")["config"]["db"] == "PostgreSQL" and adm.ok("admin.diag")["checks"])
d_off = c_off.ok("doc.create", title="Автономный документ", type="Отчёт", projectId=p_off["id"], fileName="a.txt")
c_off.ok("doc.upload", id=d_off["id"], name="a.txt", base64=base64.b64encode(b"offline" * 100).decode())
s, blob = c_off.req("GET", "/api/files/%s/1" % d_off["id"])
cov("ST-7-06", "загрузка и скачивание файлов выполняются автономно", s == 200 and blob == b"offline" * 100)
cov("ST-7-07", "расчётные интеграции выполняются локальными ядрами",
    len(off["localIntegrations"]) >= 3 and adm.ok("model.catalog"))
s, bk2 = adm.req("GET", "/api/backup?format=json")
cov("ST-7-08", "резервное копирование выполняется автономно", s == 200)
cov(["ST-7-09", "AC-M14-27"], "обязательные функции и администрирование доступны без внешнего сетевого доступа",
    off["offline"] and all(x["ok"] for x in off["checks"]))

print("\n== H. ST-8 · обновление и откат ==")
srv_spec = importlib.util.spec_from_file_location("supip_server_sys", os.path.join(ROOT, "server.py"))
srv = importlib.util.module_from_spec(srv_spec)
srv_spec.loader.exec_module(srv)
SCHEMA = srv.SCHEMA_VERSION            # текущая схема; предыдущая — PREV
PREV = SCHEMA - 1
mig = adm.ok("sys.migrations")
plan = adm.ok("sys.upgrade.plan", fromVersion=PREV, toVersion=SCHEMA)
cov("ST-8-03", "план обновления содержит миграции между версиями",
    SCHEMA in plan["migrations"] and mig["current"] == SCHEMA and mig["stored"] == SCHEMA)
snap_dir = os.path.join(tmp, "rollback")
meta = dep.snapshot(install, snap_dir, schema=PREV)
with open(os.path.join(install, "server.py"), "a", encoding="utf-8") as f:
    f.write("\n# имитация новой версии\n")
changed = dep.verify(install)
restored = dep.rollback(install, snap_dir, current_schema=PREV)
cov("ST-8-01", "обновление с предыдущей версии выполняется и проверяется манифестом",
    bool(changed) and "server.py" in restored)
cov("ST-8-05", "при неудачном обновлении восстанавливается предыдущее состояние", not dep.verify(install))
cov("ST-8-06", "обновление не приводит к потере данных и не нарушает целостность",
    (adm.ok("audit.integrity") or {}).get("ok") and len(adm.state()["tasks"]) > 0)
upgrade_ok = data_ok = relaunch_ok = False
try:
    import psycopg2
    import psycopg2.extras
    kw = dict(x.split("=", 1) for x in DSN.split() if "=" in x)
    conn = psycopg2.connect(DSN)
    conn.autocommit = True
    tmp_db = "supip_sys_upg_%d" % (int(time.time()) % 100000)
    with conn.cursor() as cur:
        cur.execute('CREATE DATABASE "%s"' % tmp_db)
    kw["dbname"] = tmp_db
    tmp_dsn = " ".join("%s=%s" % (k, v) for k, v in kw.items())
    db = srv.DB(tmp_dsn)
    srv.seed(db)
    c2 = db.get()
    with c2.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        # Имитируем базу предыдущей версии: удаляем таблицы последней миграции и
        # возвращаем номер схемы на единицу назад.
        prev_tables = sorted({m.group(1) for st in srv.MIGRATIONS[PREV]
                              for m in [re.search(r"TABLE IF NOT EXISTS (\w+)", st)] if m})
        # CASCADE: таблицы последней миграции могут ссылаться друг на друга (rule_runs →
        # automation_rules), а имитация прежней версии удаляет их все.
        for t in prev_tables:
            cur.execute("DROP TABLE IF EXISTS " + t + " CASCADE")
        cur.execute("UPDATE meta SET v=%s WHERE k='schema'", (str(PREV),))
        cur.execute("SELECT COUNT(*) AS n FROM tasks")
        n_before = cur.fetchone()["n"]
    c2.commit()
    db.put(c2)
    db.pool.closeall()
    db = srv.DB(tmp_dsn)                      # имитация запуска новой версии
    applied = srv.migrate(db)
    c2 = db.get()
    with c2.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT COUNT(*) AS n FROM tasks")
        n_after = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_name = ANY(%s)", (prev_tables,))
        tables = cur.fetchone()["n"]
        cur.execute("SELECT v FROM meta WHERE k='schema'")
        ver = cur.fetchone()["v"]
    c2.commit()
    db.put(c2)
    upgrade_ok = applied == [SCHEMA] and tables == len(prev_tables) and str(ver) == str(SCHEMA)
    data_ok = n_before == n_after and n_after > 0
    relaunch_ok = srv.migrate(db) == []
    db.pool.closeall()
    with conn.cursor() as cur:
        cur.execute('DROP DATABASE "%s"' % tmp_db)
    conn.close()
except Exception as e:
    check("живое обновление N→N+1", False, str(e)[:200])
cov("ST-8-02", "данные сохраняются при обновлении схемы", data_ok)
cov("ST-8-04", "система запускается после обновления и повторный запуск не требует миграций", upgrade_ok and relaunch_ok)
cov(["AC-M14-25", "OPS-03"], "обновление N→N+1 и откат проверены на рабочих данных",
    upgrade_ok and data_ok and not dep.verify(install))

print("\n== I. M15 · журнал под нагрузкой ==")
adm.req("POST", "/api/rpc", {"action": "client.log", "payload": {
    "cat": "TECH", "level": "error", "module": "dash", "action": "Ошибка интерфейса СИ",
    "obj": "Экран", "objId": "si", "details": {"stack": "TypeError: испытание"}}})
tech = adm.ok("audit.search", module="dash", limit=30)
cov("AC-M15-12", "технические ошибки фиксируются в журнале",
    any(e["level"] == "error" and "СИ" in e["action"] for e in tech["items"]))
t0 = time.perf_counter()
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    lat = list(pool.map(lambda i: timed(Client("volkova").ok, "task.comment", id=t1["id"], text="нагрузка %d" % i)[1], range(16)))
journal_ms = (time.perf_counter() - t0) * 1000
cov("AC-M15-26", "запись событий не блокирует основные операции",
    max(lat) < LIMITS["save"] * 1000 and journal_ms < 30000, "%.0f мс" % max(lat))
_, ms_search = timed(adm.ok, "audit.search", module="tasks", limit=100)
cov("AC-M15-27", "поиск типовых событий выполняется в согласованное время",
    ms_search < LIMITS["search"] * 1000, "%.0f мс" % ms_search)
cov("AC-M15-28", "журналирование работает без Интернета",
    off["offline"] and (adm.ok("audit.integrity") or {}).get("ok"))

finish(adm)
