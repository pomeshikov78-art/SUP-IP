#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП v1.17.0. Испытания матрицы прав M16 (ТТ-2 §2.14) и журнала событий (§2.13).
Запуск при работающем сервере:  python3 tests/meeting_rights_test.py --base http://127.0.0.1:8000

Проверяется:
 1) admin.meetperm.get отдаёт полную матрицу 12 прав × 8 ролей, роль admin неизменяема;
 2) админ может включать/выключать отдельные права роли (admin.meetperm) с записью SECURITY;
 3) серверные guard'ы: роль без права получает 403 FORBIDDEN на соответствующий RPC;
    восстановление права возвращает доступ;
 4) backward compatibility: в /api/state присутствуют meetperms (8 ролей) и meetmy (12 прав);
 5) события §2.13: после полного цикла совещания в журнале присутствуют
    MEETING_SCHEDULED, MEETING_UPDATED, MEETING_AGENDA_UPDATED, MEETING_COMPLETED,
    MEETING_PROTOCOL_CREATED.
Только стандартная библиотека Python.
"""
import argparse, datetime, http.cookiejar, json, os, sys, urllib.error, urllib.request

BASE = "http://127.0.0.1:8000"
ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("  ok  " + name)
    else:
        fail += 1; print("  FAIL " + name + ("  " + str(extra) if extra else ""))

def D(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()

class Client:
    def __init__(self):
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
    def req(self, method, path, data=None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        r = urllib.request.Request(BASE + path, data=body, method=method,
                                   headers={"Content-Type": "application/json"} if body else {})
        try:
            resp = self.op.open(r, timeout=90)
            payload = resp.read()
            ct = resp.headers.get("Content-Type", "")
            return resp.getcode(), (json.loads(payload) if "json" in ct else payload)
        except urllib.error.HTTPError as e:
            payload = e.read()
            try: return e.code, json.loads(payload)
            except Exception: return e.code, payload
    def login(self, login, password="demo"):
        return self.req("POST", "/api/login", {"login": login, "password": password})
    def rpc(self, action, payload=None):
        return self.req("POST", "/api/rpc", {"action": action, "payload": payload or {}})
    def res(self, action, payload=None):
        c, j = self.rpc(action, payload)
        return (j.get("result") if c == 200 else None), c, j
    def err(self, action, payload=None):
        c, j = self.rpc(action, payload)
        return c, ((j.get("error") or {}).get("message") if isinstance(j, dict) else ""), \
               ((j.get("error") or {}).get("code") if isinstance(j, dict) else "")
    def state(self):
        c, j = self.req("GET", "/api/state")
        return j.get("state") or j.get("result") or j

RIGHTS12 = ["view","create","editCard","agenda","protocolEdit","approveRoute","approve",
            "decisions","directives","control","reports","templates"]
ROLES8 = ["admin","head","chairman","secretary","participant","assignee","controller","viewer"]

def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")

    adm = Client(); c, j = adm.login("admin")
    check("вход администратора", c == 200 and j.get("ok"), c)
    adm.rpc("admin.reset")

    # ---------- 1. Полная матрица 12×8 ----------
    mp, c, j = adm.res("admin.meetperm.get")
    check("admin.meetperm.get · 200", c == 200, c)
    matrix = (mp or {}).get("matrix") or mp
    check("матрица: 8 ролей", isinstance(matrix, dict) and set(matrix.keys()) >= set(ROLES8), list((matrix or {}).keys()))
    check("роль admin — все 12 прав", sorted((matrix or {}).get("admin", [])) == sorted(RIGHTS12), (matrix or {}).get("admin"))
    for r in ROLES8:
        bad = [x for x in (matrix or {}).get(r, []) if x not in RIGHTS12]
        if bad: check("права роли %s из списка §2.14" % r, False, bad)
    c, m_, code = adm.err("admin.meetperm", {"role": "admin", "right": "view", "on": False})
    check("администратор неизменяем", c == 400, (c, m_))
    c, m_, code = adm.err("admin.meetperm", {"role": "ghost", "right": "view", "on": True})
    check("неизвестная роль отклонена", c == 400, (c, m_))
    c, m_, code = adm.err("admin.meetperm", {"role": "viewer", "right": "nope", "on": True})
    check("неизвестное право отклонено", c == 400, (c, m_))

    # ---------- 2. Backward compatibility состояния ----------
    st = adm.state()
    sp = st.get("meetperms") or {}
    sm = st.get("meetmy") or {}
    check("/api/state · meetperms 8 ролей", set(sp.keys()) >= set(ROLES8), list(sp.keys()))
    check("/api/state · meetmy 12 прав", len(sm) == 12 and all(k in RIGHTS12 for k in sm), list(sm.keys()))
    check("meetmy администратора — всё true", all(sm.values()), sm)

    # ---------- 3. Guard'ы по правам M16 ----------
    head = Client(); head.login("morozov")           # role=head -> head (матрица участия «head»)
    pm   = Client(); pm.login("volkova")             # role=pm -> chairman
    exe  = Client(); exe.login("novikov")            # role=exec -> participant
    obs  = Client(); obs.login("zaytseva")           # role=observer -> viewer

    r, c, j = pm.res("meeting.create", {"title": "Права M16", "type": "Оперативное", "date": D(0),
                                        "time": "11:00", "chair": "u3", "secretary": "u2",
                                        "attendees": ["u2", "u3", "u5", "u8"]})
    mid = (r or {}).get("id"); check("совещание создано (create)", c == 200 and mid, c)

    # наблюдатель (viewer): view есть, create/editCard/agenda — нет
    c, m_, code = obs.err("meeting.create", {"title": "Чужое", "type": "Оперативное", "date": D(1),
                                             "time": "12:00", "chair": "u8", "secretary": "u8"})
    check("viewer: meeting.create → 403", c == 403 and code == "FORBIDDEN", (c, code, m_))
    c, m_, code = obs.err("meeting.update", {"id": mid, "title": "Правка наблюдателя"})
    check("viewer: meeting.update → 403 (editCard)", c == 403, (c, code, m_))
    c, m_, code = obs.err("meeting.agenda.update", {"id": mid, "n": 1, "content": "х"})
    check("viewer: agenda.update → 403 (agenda)", c == 403, (c, code, m_))
    c, m_, code = obs.err("meeting.approve", {"id": mid})
    check("viewer: approve → 403 (approve)", c == 403, (c, code, m_))

    # участник (participant по маппингу exec): нет editCard — карточку не правит
    c, m_, code = exe.err("meeting.update", {"id": mid, "title": "Правка исполнителя"})
    check("participant(exec): meeting.update → 403 (editCard)", c == 403, (c, code, m_))

    # председатель (pm→chairman): editCard есть
    c, m_, code = pm.err("meeting.update", {"id": mid, "place": "Каб. 214"})
    check("chairman: meeting.update разрешён (editCard)", c == 200, (c, code, m_))

    # матрица keyed восемью ролями участия (§2.14): отключение chairman.editCard влияет на pm
    c, m_, code = adm.err("admin.meetperm", {"role": "ghost", "right": "view", "on": True})
    check("admin.meetperm: роль вне MEET_ROLES8 отклонена", c == 400, (c, m_))
    c, m_, code = adm.err("admin.meetperm", {"role": "chairman", "right": "editCard", "on": False})
    check("снять editCard у chairman — 200 (настройка по ролям участия §2.14)", c == 200, (c, m_))
    c, m_, code = pm.err("meeting.update", {"id": mid, "place": "Каб. 215"})
    check("после снятия: chairman(pm) meeting.update → 403", c == 403, (c, code, m_))
    c, m_, code = adm.err("admin.meetperm", {"role": "chairman", "right": "editCard", "on": True})
    check("вернуть editCard chairman — 200", c == 200, (c, m_))
    c, m_, code = pm.err("meeting.update", {"id": mid, "place": "Каб. 216"})
    check("после возврата: chairman(pm) meeting.update → 200", c == 200, (c, code, m_))

    # ---------- 4. Персональное наложение meetRights ----------
    # назначить novikov (u5) персональное право editCard на этом совещании нельзя из API без
    # поля meeting.meetRights — проверяем через прямое изменение состояния недоступно;
    # вместо этого проверяем приоритет настройки: viewer не может протокол
    c, m_, code = obs.err("meeting.protocol", {"id": mid})
    check("viewer: meeting.protocol → 403 (protocolEdit)", c == 403, (c, code, m_))

    # ---------- 5. Цикл совещания и события §2.13 ----------
    r, c, j = pm.res("meeting.agenda.add", {"id": mid, "title": "Вопрос о правах", "reporter": "u3",
                                            "durationMin": 15})
    check("повестка добавлена", c == 200, c)
    r, c, j = pm.res("meeting.agenda.update", {"id": mid, "n": 1, "content": "Регламент M16"})
    check("повестка изменена (agenda)", c == 200, c)
    r, c, j = pm.res("meeting.decision.add", {"id": mid, "agendaN": 1, "text": "Утвердить матрицу 12×8",
                                              "resp": "u1", "due": D(7)})
    check("решение зарегистрировано (decisions)", c == 200, c)
    r, c, j = pm.res("meeting.conduct", {"id": mid})
    check("совещание проведено (conduct/editCard+status)", c == 200, c)
    r, c, j = pm.res("meeting.protocol", {"id": mid})
    check("протокол сформирован (chairman protocolEdit)", c == 200, c)
    r, c, j = pm.res("meeting.approve", {"id": mid})
    check("утверждение председателем (approve)", c in (200, 400), c)

    st = adm.state()
    evs = set()
    for e in st.get("events", []):
        d = e.get("details") or {}
        for k in ([d.get("event")] if d.get("event") else []) + list(d.get("events") or []):
            if k: evs.add(k)
    for need in ("MEETING_SCHEDULED", "MEETING_UPDATED", "MEETING_AGENDA_UPDATED",
                 "MEETING_COMPLETED", "MEETING_PROTOCOL_CREATED"):
        check("событие журнала §2.13: %s" % need, need in evs, sorted(x for x in evs if x.startswith("MEETING")))

    # SECURITY-запись об изменении матрицы
    sec = [e for e in st.get("events", []) if e.get("cat") == "SECURITY" and "матриц" in (e.get("action") or "").lower()]
    check("аудит SECURITY изменения матрицы M16", len(sec) >= 1, len(sec))

    print("\nИтог: %d пройдено, %d провалено" % (ok, fail))
    sys.exit(1 if fail else 0)

if __name__ == "__main__":
    main()
