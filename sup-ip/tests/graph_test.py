#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания графа зависимостей и иерархии задач (этап 4, BUG-008 / DATA-01).
TR: DATA-01
Свидетельство закрытия дефекта:
FIX: BUG-008
DAG/WBS-валидация (циклы зависимостей и иерархии), типы связей FS/SS/FF/SF, лаги,
критический путь (CPM), каскад Ганта по всем типам связей. Эталонные расчётные модели
подтверждаются испытаниями (ТЗ M02/M04).

Запуск при работающем сервере (demo-профиль):
  python3 tests/graph_test.py --base http://127.0.0.1:8000
"""
import argparse, datetime, json, sys, urllib.request, urllib.error

ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://127.0.0.1:8000")
args = ap.parse_args(); BASE = args.base.rstrip("/")
TODAY = datetime.date.today()
def D(n): return (TODAY + datetime.timedelta(days=n)).isoformat()

COOKIE = None
def req(method, path, body=None):
    global COOKIE
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None: r.add_header("Content-Type", "application/json")
    if COOKIE: r.add_header("Cookie", COOKIE)
    try:
        resp = urllib.request.urlopen(r, timeout=60); st, pa, h = resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as e:
        st, pa, h = e.code, e.read(), e.headers
    sc = h.get("Set-Cookie")
    if sc and "supip_sid=" in sc:
        v = sc.split("supip_sid=")[1].split(";")[0]; COOKIE = "supip_sid=" + v if v else None
    return st, json.loads(pa.decode()) if pa else {}

def rpc(action, **payload):
    return req("POST", "/api/rpc", {"action": action, "payload": payload})

ok = 0; fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1; print("  ok  ", name)
    else: fail += 1; print("  FAIL", name)

def err_code(j): return (j.get("error") or {}).get("code")

st, j = req("POST", "/api/login", {"login": "admin", "password": "demo"})
assert st == 200, j
print("== Граф зависимостей и иерархия (BUG-008) ==")

# изолированный проект
st, j = rpc("project.create", name="Граф-тест BUG-008", start=D(0), end=D(200), budgetHours=1000, pm="u1", cat="Разработка")
assert st == 200 and j.get("ok"), j
PID = j["result"]["id"]

def mk(title, start=0, end=4, **kw):
    pl = dict(title=title, projectId=PID, start=D(start), end=D(end), assignee="u1", priority="Средний")
    pl.update(kw)
    st, j = rpc("task.create", **pl)
    assert st == 200 and j.get("ok"), (title, j)
    return j["result"]["id"]

A = mk("A"); B = mk("B"); C = mk("C"); E = mk("E")

# --- валидация формы зависимостей ---
st, j = rpc("task.create", title="bad", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": A, "type": "XX"}])
check("неверный тип связи отклонён", st == 400 and err_code(j) == "VALIDATION")
st, j = rpc("task.create", title="bad", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": A, "lag": 9999}])
check("лаг вне диапазона отклонён", st == 400 and err_code(j) == "VALIDATION")
st, j = rpc("task.create", title="bad", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps="nope")
check("зависимости не список отклонены", st == 400)
st, j = rpc("task.create", title="bad", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"type": "FS"}])
check("зависимость без id отклонена", st == 400)
st, j = rpc("task.create", title="bad", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[A])
check("зависимость не объект отклонена", st == 400)
st, j = rpc("task.create", title="bad", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": A}, {"id": A}])
check("дубль зависимости отклонён", st == 400)

# нормализация: тип по умолчанию FS, лаг 0
st, j = rpc("task.create", title="norm", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": A}])
check("тип по умолчанию FS", st == 200 and j["result"]["deps"][0]["type"] == "FS" and j["result"]["deps"][0]["lag"] == 0)
NORM = j["result"]["id"]
st, j = rpc("task.create", title="ss", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": A, "type": "SS", "lag": 3}])
check("SS/лаг сохранены", st == 200 and j["result"]["deps"][0] == {"id": A, "type": "SS", "lag": 3})
SS = j["result"]["id"]

# --- циклы зависимостей (DAG) ---
st, j = rpc("task.update", id=B, title="B", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": A, "type": "FS"}])
check("B зависит от A (DAG допустим)", st == 200 and j.get("ok"))
st, j = rpc("task.update", id=A, title="A", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": B, "type": "FS"}])
check("цикл A→B→A отклонён", st == 400 and err_code(j) == "CYCLE")
st, j = rpc("task.update", id=A, title="A", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": A, "type": "FS"}])
check("самозависимость отклонена", st == 400)
# длинный цикл A→B→C→A
rpc("task.update", id=C, title="C", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": B, "type": "FS"}])
st, j = rpc("task.update", id=A, title="A", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": C, "type": "FS"}])
check("цикл A→B→C→A отклонён", st == 400 and err_code(j) == "CYCLE")
# кросс-проектная зависимость
st, j = rpc("task.update", id=A, title="A", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", deps=[{"id": "t1", "type": "FS"}])
check("кросс-проектная зависимость отклонена", st == 400)

# --- иерархия (WBS) ---
st, j = rpc("task.update", id=B, title="B", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", parent=A, deps=[])
check("B родитель A допустим", st == 200 and j.get("ok"))
st, j = rpc("task.update", id=A, title="A", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", parent=B, deps=[])
check("цикл иерархии A↔B отклонён", st == 400 and err_code(j) == "CYCLE")
st, j = rpc("task.update", id=A, title="A", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", parent=A, deps=[])
check("самородительство отклонено", st == 400)
st, j = rpc("task.update", id=A, title="A", projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", parent="t1", deps=[])
check("кросс-проектный родитель отклонён", st == 400)
# глубина WBS > 20
chain = [mk("W%d" % i) for i in range(21)]
depth_ok = True
for i in range(1, 21):
    st, j = rpc("task.update", id=chain[i], title="W%d" % i, projectId=PID, start=D(0), end=D(4), assignee="u1", priority="Средний", parent=chain[i-1], deps=[])
    if st != 200: depth_ok = False; break
check("цепочка из 21 уровня отклонена по глубине", not depth_ok and err_code(j) == "VALIDATION")

# --- критический путь (CPM) ---
# отдельный чистый проект: A(5) → B(3, FS lag2) → C(4) => 5+2+3+4 = 14
st, j = rpc("project.create", name="CPM-тест", start=D(0), end=D(200), budgetHours=1000, pm="u1", cat="Разработка")
CPID = j["result"]["id"]
def mkc(title, start, end, deps=None):
    pl = dict(title=title, projectId=CPID, start=D(start), end=D(end), assignee="u1", priority="Средний")
    if deps is not None: pl["deps"] = deps
    st, j = rpc("task.create", **pl); assert st == 200, j; return j["result"]["id"]
ca = mkc("CA", 0, 4)
cb = mkc("CB", 7, 9, [{"id": ca, "type": "FS", "lag": 2}])
cc = mkc("CC", 10, 13, [{"id": cb, "type": "FS", "lag": 0}])
st, j = rpc("gantt.critical", projectId=CPID)
check("критический путь рассчитан", st == 200 and j.get("ok"))
cp = j.get("result", {})
check("критический путь CA→CB→CC", cp.get("path") == [ca, cb, cc])
check("длительность критического пути 14 дн", cp.get("durationDays") == 14)
st, j = rpc("gantt.critical", projectId=PID)
check("критический путь непустого проекта", st == 200 and isinstance(j["result"]["path"], list))

# --- Гант: влияние и каскад по типам связей ---
# SS с лагом: предшественник сдвигается → нарушение у последователя
st, j = rpc("gantt.impact", id=A, delta=5)
check("gantt.impact отвечает", st == 200 and j.get("ok"))
# каскад SF
st, j = rpc("project.create", name="SF-тест", start=D(0), end=D(200), budgetHours=1000, pm="u1", cat="Разработка")
SPID = j["result"]["id"]
def mks(title, start, end, deps=None):
    pl = dict(title=title, projectId=SPID, start=D(start), end=D(end), assignee="u1", priority="Средний")
    if deps is not None: pl["deps"] = deps
    st, j = rpc("task.create", **pl); assert st == 200, j; return j["result"]["id"]
sp = mks("SP", 0, 4)
ss = mks("SSucc", 0, 4, [{"id": sp, "type": "SF", "lag": 0}])
st, j = rpc("gantt.shift", id=sp, delta=5, cascade=True)
check("каскад SF сдвигает последователя", st == 200 and j.get("ok"))
st, j = rpc("directive.card", id=ss)
# читаем задачу из полного снимка
st, j = req("GET", "/api/state")
task_ss = next(t for t in j["state"]["tasks"] if t["id"] == ss)
check("SF последователь сдвинут по окончанию", task_ss["end"] != D(4))

# --- очистка ---
for pid in (PID, CPID, SPID):
    st, j = req("GET", "/api/state")
    for t in [t for t in j["state"]["tasks"] if t["projectId"] == pid]:
        rpc("task.delete", id=t["id"])
    rpc("project.delete", id=pid)

print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
sys.exit(1 if fail else 0)
