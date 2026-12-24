#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания типов связей M04 и граничных случаев по эталонам (критерий AT-11).

Эталон — независимый расчёт в самом испытании по правилам M04 §1.6 (все лаги — рабочие дни):

    FS: начало последователя  ≥ первый рабочий день после окончания предшественника, + лаг
    SS: начало последователя  ≥ начало предшественника,   + лаг
    FF: окончание последователя ≥ окончание предшественника, + лаг
    SF: окончание последователя ≥ начало предшественника,   + лаг

Для каждой пары «тип × лаг» создаётся предшественник (пн–пт) и последователь, даты которого
выставлены ровно по эталону. Затем для сдвигов предшественника −3…+3 дня сравнивается
предсказание эталона «нарушено/не нарушено» с ответом gantt.impact. Так проверяются граница
(нарушения нет), положительный лаг (нарушение при сдвиге вперёд) и отрицательный лаг
(перекрытие разрешено — последователь может начаться раньше окончания предшественника).

Отдельно: переход через выходные, каскадный сдвиг (даты последователя должны совпасть с
эталоном), веха как предшественник, удаление предшественника. Граничные случаи: недопустимый
тип связи, лаг за пределами ±365, дубль, зависимость на себя, цикл из двух и трёх задач,
кросс-проектная зависимость, сдвиг за пределы ±365.

Свидетельство критерия AT-11 (AC-M04-05, AC-M04-06, AC-M04-07, AC-M04-08, AC-M04-09).
TR: AT-11
FIX: BUG-018

Запуск при работающем сервере: python3 tests/gantt_links_test.py [--base URL]
"""
import argparse
import datetime
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
ACCEPT = os.path.join(ROOT, "tools", "run_acceptance.py")

ok = 0
fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        print("  FAIL " + name + ("  " + str(extra) if extra else ""))


def D(off):
    return (datetime.date.today() + datetime.timedelta(days=off)).isoformat()


# ---------- эталон: независимый расчёт дат по правилам M04 §1.6 ----------
def pd(s):
    return datetime.date.fromisoformat(s)


def first_workday_after(s):
    d = pd(s) + datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d += datetime.timedelta(days=1)
    return d


def wd_shift(s, n):
    """Сдвиг на n рабочих дней в любую сторону."""
    d = s if isinstance(s, datetime.date) else pd(s)
    step = 1 if n >= 0 else -1
    for _ in range(abs(int(n))):
        d += datetime.timedelta(days=step)
        while d.weekday() >= 5:
            d += datetime.timedelta(days=step)
    return d


def ref_edge(dep_type, pred_start, pred_end, lag):
    """(поле последователя, требуемая дата) по эталону."""
    if dep_type == "FS":
        return "start", wd_shift(first_workday_after(pred_end), lag)
    if dep_type == "SS":
        return "start", wd_shift(pred_start, lag)
    if dep_type == "FF":
        return "end", wd_shift(pred_end, lag)
    return "end", wd_shift(pred_start, lag)


def ref_violated(case, delta):
    """Предсказание эталона: нарушает ли связь сдвиг предшественника на delta календарных дней."""
    pred_start = case["pred_start"]
    pred_end = (pd(case["pred_end"]) + datetime.timedelta(days=delta)).isoformat()
    pred_start = (pd(pred_start) + datetime.timedelta(days=delta)).isoformat()
    field, need = ref_edge(case["type"], pred_start, pred_end, case["lag"])
    actual = case["succ_start"] if field == "start" else case["succ_end"]
    return need > pd(actual)


def workday_from(off):
    d = datetime.date.today() + datetime.timedelta(days=off)
    while d.weekday() != 0:          # понедельник
        d += datetime.timedelta(days=1)
    return d


class Client:
    def __init__(self, base):
        self.base = base
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.state = None

    def req(self, method, path, data=None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        r = urllib.request.Request(self.base + path, data=body, method=method,
                                   headers={"Content-Type": "application/json"} if body else {})
        try:
            resp = self.op.open(r, timeout=120)
            return resp.getcode(), json.loads(resp.read())
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read())
            except Exception:
                return e.code, {}

    def login(self, login, password="demo"):
        c, j = self.req("POST", "/api/login", {"login": login, "password": password})
        self.state = j.get("state")
        return c, j

    def rpc(self, action, payload=None):
        c, j = self.req("POST", "/api/rpc", {"action": action, "payload": payload or {}})
        if j.get("state"):
            self.state = j["state"]
        return c, j

    def res(self, action, payload=None):
        return self.rpc(action, payload)[1].get("result")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("== Типы связей M04 и граничные случаи по эталонам (AT-11) ==")
    adm = Client(base)
    st, _ = adm.login("admin")
    check("вход администратора", st == 200, st)
    adm.rpc("admin.reset")

    st, j = adm.rpc("project.create", {"name": "Связи M04", "code": "GNT-01", "cat": "внедрение",
                                      "pm": "u3", "team": ["u3"], "start": D(0), "end": D(150),
                                      "budgetHours": 200, "desc": "Эталонные связи Ганта"})
    pid = (j.get("result") or {}).get("id") or ""
    check("проект создан", st == 200 and bool(pid), st)
    st, j = adm.rpc("project.create", {"name": "Чужой проект", "code": "GNT-02", "cat": "внедрение",
                                       "pm": "u3", "team": ["u3"], "start": D(0), "end": D(30),
                                       "budgetHours": 10, "desc": ""})
    other_pid = (j.get("result") or {}).get("id") or ""

    def mk(title, start, end, typ="task"):
        c, r = adm.rpc("task.create", {"projectId": pid, "title": title, "type": typ,
                                       "assignee": "u3", "start": start, "end": end,
                                       "hours": 8, "priority": "Средний"})
        return r.get("result") or {}

    def body(t, deps):
        return {"id": t["id"], "title": t["title"], "projectId": t["projectId"],
                "start": t["start"], "end": t["end"], "assignee": t["assignee"],
                "priority": t["priority"], "planHours": t.get("planHours") or 8, "deps": deps}

    def set_deps(t, deps):
        return adm.rpc("task.update", body(t, deps))

    def affected(task_id, delta):
        c, j = adm.rpc("gantt.impact", {"id": task_id, "delta": delta})
        if c != 200:
            return None
        return [x["taskId"] for x in (j.get("result") or {}).get("affected") or []]

    # ---------- 1. Эталонная матрица: тип × лаг ----------
    print("== Эталонная матрица: FS/SS/FF/SF × лаг −2/0/+2 ==")
    monday = workday_from(7)
    pred_start = monday.isoformat()
    pred_end = (monday + datetime.timedelta(days=4)).isoformat()   # пятница
    matrix = []
    for typ in ("FS", "SS", "FF", "SF"):
        for lag in (-2, 0, 2):
            pred = mk("П-%s-%+d" % (typ, lag), pred_start, pred_end)
            field, need = ref_edge(typ, pred_start, pred_end, lag)
            if field == "start":
                s, e = need, need + datetime.timedelta(days=2)
            else:
                e, s = need, need - datetime.timedelta(days=2)
            succ = mk("ПС-%s-%+d" % (typ, lag), s.isoformat(), e.isoformat())
            c, j = set_deps(succ, [{"id": pred["id"], "type": typ, "lag": lag}])
            saved = next((x for x in (j.get("result") or {}).get("deps") or []), {})
            check("связь %s, лаг %+d: сохранены тип и лаг" % (typ, lag),
                  c == 200 and saved.get("type") == typ and saved.get("lag") == lag, (c, saved))
            matrix.append({"type": typ, "lag": lag, "pred": pred, "succ": succ,
                           "pred_start": pred_start, "pred_end": pred_end,
                           "succ_start": s.isoformat(), "succ_end": e.isoformat()})

    ids = {"FS": "AC-M04-05", "SS": "AC-M04-06", "FF": "AC-M04-07", "SF": "AC-M04-08"}
    for typ in ("FS", "SS", "FF", "SF"):
        bad, seen = [], []
        for case in (c for c in matrix if c["type"] == typ):
            preds = []
            for delta in (-3, -1, 0, 1, 3):
                got = affected(case["pred"]["id"], delta)
                exp = ref_violated(case, delta)
                preds.append(exp)
                if got is None or ((case["succ"]["id"] in got) != exp):
                    bad.append((case["lag"], delta, exp, got))
            seen.append((case["lag"], preds))
            check("эталон %s при лаге %+d различает нарушения (проверка не вакуумна)" % (typ, case["lag"]),
                  any(preds) and not all(preds), preds)
        check("%s %s: даты по расчётному эталону, 3 лага × 5 сдвигов" % (ids[typ], typ), not bad, bad)

    # ---------- 2. Отрицательный лаг даёт перекрытие ----------
    print("== Отрицательный лаг: перекрытие разрешено ==")
    for typ in ("FS", "SS", "FF", "SF"):
        case = next(c for c in matrix if c["type"] == typ and c["lag"] == -2)
        c, j = set_deps(case["succ"], [{"id": case["pred"]["id"], "type": typ, "lag": -2}])
        got = affected(case["pred"]["id"], 0)
        check("лаг −2 у %s: перекрытие на границе допустимо" % typ,
              c == 200 and got is not None and case["succ"]["id"] not in got, (c, got))
        c, j = set_deps(case["succ"], [{"id": case["pred"]["id"], "type": typ, "lag": 0}])
        got = affected(case["pred"]["id"], 0)
        check("лаг 0 у %s при тех же датах даёт нарушение" % typ,
              c == 200 and got is not None and case["succ"]["id"] in got, (c, got))

    # ---------- 3. Переход через выходные ----------
    print("== Граница выходных: FS от пятницы ==")
    fri = pred_end
    mon = first_workday_after(fri)
    check("эталон: после пятницы первый рабочий день — понедельник", mon.weekday() == 0, mon.isoformat())
    p_wk = mk("П-пятница", pred_start, fri)
    s_wk = mk("ПС-понедельник", mon.isoformat(), (mon + datetime.timedelta(days=2)).isoformat())
    set_deps(s_wk, [{"id": p_wk["id"], "type": "FS", "lag": 0}])
    for delta in (0, 1, 2, 3):
        got = affected(p_wk["id"], delta)
        exp = (first_workday_after((pd(fri) + datetime.timedelta(days=delta)).isoformat()) > mon)
        check("FS через выходные, сдвиг %+d: %s" % (delta, "нарушено" if exp else "не нарушено"),
              got is not None and ((s_wk["id"] in got) == exp), got)

    # ---------- 4. Каскад по эталону ----------
    print("== Каскадный сдвиг по эталону ==")
    p_cas = mk("П-каскад", pred_start, pred_end)
    _, need = ref_edge("FS", pred_start, pred_end, 2)
    s_cas = mk("ПС-каскад", need.isoformat(), (need + datetime.timedelta(days=2)).isoformat())
    set_deps(s_cas, [{"id": p_cas["id"], "type": "FS", "lag": 2}])
    st, j = adm.rpc("gantt.shift", {"id": p_cas["id"], "delta": 3, "cascade": True})
    check("каскадный сдвиг выполнен", st == 200, (st, j.get("error")))
    adm.rpc("notif.list")
    cur = next((x for x in adm.state["tasks"] if x["id"] == s_cas["id"]), {})
    _, exp_start = ref_edge("FS", pred_start, (pd(pred_end) + datetime.timedelta(days=3)).isoformat(), 2)
    check("эталон каскада: начало последователя совпало",
          cur.get("start") == exp_start.isoformat(), (cur.get("start"), exp_start.isoformat()))
    check("эталон каскада: длительность сохранена",
          cur.get("end") == (exp_start + datetime.timedelta(days=2)).isoformat(), cur.get("end"))
    got = affected(p_cas["id"], 0)
    check("после каскада связь не нарушена", got is not None and s_cas["id"] not in got, got)

    # ---------- 5. Веха как предшественник ----------
    print("== Веха как предшественник ==")
    ms_date = (pd(pred_start) + datetime.timedelta(days=14)).isoformat()
    ms = mk("Веха", ms_date, ms_date, typ="milestone")
    check("веха имеет нулевую длительность", ms.get("start") == ms.get("end") == ms_date,
          (ms.get("start"), ms.get("end")))
    after_ms = first_workday_after(ms_date)
    s_ms = mk("ПС-после вехи", after_ms.isoformat(), (after_ms + datetime.timedelta(days=1)).isoformat())
    c, j = set_deps(s_ms, [{"id": ms["id"], "type": "FS", "lag": 0}])
    check("связь от вехи сохранена", c == 200, (c, j.get("error")))
    for delta in (0, 1, 3):
        got = affected(ms["id"], delta)
        exp = first_workday_after((pd(ms_date) + datetime.timedelta(days=delta)).isoformat()) > after_ms
        check("эталон вехи, сдвиг %+d: %s" % (delta, "нарушено" if exp else "не нарушено"),
              got is not None and ((s_ms["id"] in got) == exp), got)

    # ---------- 6. Граничные случаи и запреты ----------
    print("== Граничные случаи и запреты ==")
    t_val = mk("П-валидация", pred_start, pred_end)
    bad = [
        ("неизвестный тип связи", [{"id": t_val["id"], "type": "XX", "lag": 0}]),
        ("лаг больше 365", [{"id": t_val["id"], "type": "FS", "lag": 366}]),
        ("лаг меньше −365", [{"id": t_val["id"], "type": "FS", "lag": -366}]),
        ("дубль зависимости", [{"id": t_val["id"], "type": "FS", "lag": 0},
                               {"id": t_val["id"], "type": "SS", "lag": 0}]),
        ("зависимость без идентификатора", [{"type": "FS", "lag": 0}]),
        ("зависимость не объект", ["t_val"]),
    ]
    for label, deps in bad:
        c, j = set_deps(mk("П-ошибка-" + label, pred_start, pred_end), deps)
        check("%s отклоняется (400)" % label, c == 400, (c, (j.get("error") or {}).get("code")))
    c, j = adm.rpc("task.update", body(t_val, "не список"))
    check("зависимости не списком отклоняются (400)", c == 400, (c, (j.get("error") or {}).get("code")))
    c, j = set_deps(t_val, [{"id": t_val["id"], "type": "FS", "lag": 0}])
    check("AC-M04-09 самозависимость отклоняется", c == 400, (c, (j.get("error") or {}).get("code")))
    c, j = set_deps(t_val, [])
    check("снятие зависимостей допускается", c == 200, (c, j.get("error")))

    c, r = adm.rpc("task.create", {"projectId": other_pid, "title": "Чужая задача", "assignee": "u3",
                                   "start": pred_start, "end": pred_end, "hours": 8, "priority": "Средний"})
    foreign = r.get("result") or {}
    c, j = set_deps(t_val, [{"id": foreign["id"], "type": "FS", "lag": 0}])
    check("кросс-проектная зависимость отклоняется", c == 400, (c, (j.get("error") or {}).get("code")))

    a1 = mk("Ц-1", pred_start, pred_end)
    a2 = mk("Ц-2", pred_start, pred_end)
    c, j = set_deps(a2, [{"id": a1["id"], "type": "FS", "lag": 0}])
    check("связь A → B допустима", c == 200, (c, j.get("error")))
    c, j = set_deps(a1, [{"id": a2["id"], "type": "FS", "lag": 0}])
    check("AC-M04-09 цикл из двух задач отклоняется", c == 400, (c, (j.get("error") or {}).get("code")))
    a3 = mk("Ц-3", pred_start, pred_end)
    set_deps(a3, [{"id": a2["id"], "type": "SS", "lag": 1}])
    c, j = set_deps(a1, [{"id": a3["id"], "type": "FF", "lag": 0}])
    check("AC-M04-09 цикл из трёх задач отклоняется", c == 400, (c, (j.get("error") or {}).get("code")))

    c, j = adm.rpc("gantt.impact", {"id": a1["id"], "delta": 366})
    check("сдвиг больше 365 дней отклоняется", c == 400, c)
    c, j = adm.rpc("gantt.shift", {"id": a1["id"], "delta": -400, "cascade": True})
    check("сдвиг меньше −365 дней отклоняется", c == 400, c)

    p_del = mk("П-удаляемая", pred_start, pred_end)
    s_del = mk("ПС-после-удаления", first_workday_after(pred_end).isoformat(),
               (first_workday_after(pred_end) + datetime.timedelta(days=1)).isoformat())
    set_deps(s_del, [{"id": p_del["id"], "type": "FS", "lag": 0}])
    c, j = adm.rpc("task.delete", {"id": p_del["id"]})
    check("предшественник удалён", c == 200, (c, j.get("error")))
    adm.rpc("notif.list")
    s_now = next((x for x in adm.state["tasks"] if x["id"] == s_del["id"]), {})
    check("после удаления предшественника зависимость снята", s_now.get("deps") == [], s_now.get("deps"))

    # ---------- 7. Журнал и свидетельство ----------
    print("== Журнал и свидетельство ==")
    events = (adm.res("audit.search", {"module": "tasks", "limit": 200}) or {}).get("items") or []
    check("изменение зависимостей отражено в журнале",
          any("Задача изменена" in (e.get("action") or "") for e in events), len(events))
    integ = adm.res("audit.integrity", {"fromSeq": 1}) or {}
    check("целостность журнала подтверждена", integ.get("ok") is True, integ.get("errors"))

    self_txt = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("набор помечен как свидетельство AT-11",
          re.search(r"^TR: AT-11$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "gantt_links_test.py" in open(ACCEPT, encoding="utf-8").read())

    adm.rpc("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
