#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП v1.17.0. Испытания модуля M16: события (§2.13) и роли/права доступа (§2.14).
Запуск при работающем сервере:  python3 tests/meeting_rights_test.py --base http://127.0.0.1:8000

Проверяется:
 A. Матрица прав M16: 12 специализированных прав × 8 ролей участия, роль «Администратор»
    неизменяема, настройка admin.meetperm с записью SECURITY, синхронизация с общей матрицей.
 B. Проверка прав ядром: по каждому из 12 прав роль без права получает 403 FORBIDDEN,
    возврат права восстанавливает доступ (проверка не на клиенте, а на сервере).
 C. Права настраиваются НЕЗАВИСИМО ОТ ДОЛЖНОСТНОЙ РОЛИ (§2.14): персональное назначение
    роли участия на совещании (meeting.rights.set) и точечные наложения прав
    (meeting.rights.override), сброс (meeting.rights.clear).
 D. События модуля (§2.13): все 13 системных событий полного цикла совещания
    от создания до новой редакции протокола и приёмки поручения.
Только стандартная библиотека Python.
"""
import argparse, datetime, http.cookiejar, json, sys, urllib.error, urllib.request

BASE = "http://127.0.0.1:8000"
ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("  ok  " + name)
    else:
        fail += 1; print("  FAIL " + name + ("  " + str(extra)[:300] if extra != "" else ""))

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
            resp = self.op.open(r, timeout=120)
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
        return (j.get("result") if c == 200 and isinstance(j, dict) else None), c, j
    def err(self, action, payload=None):
        c, j = self.rpc(action, payload)
        e = (j.get("error") or {}) if isinstance(j, dict) else {}
        return c, e.get("message", ""), e.get("code", "")
    def state(self):
        c, j = self.req("GET", "/api/state")
        return j.get("state") or j.get("result") or j

RIGHTS12 = ["view", "create", "editCard", "agenda", "protocolEdit", "approveRoute", "approve",
            "decisions", "directives", "control", "reports", "templates"]
RIGHTS_RU = ["Просмотр совещаний", "Создание совещаний", "Редактирование карточек", "Формирование повестки",
             "Редактирование протокола", "Согласование протокола", "Утверждение протокола",
             "Регистрация решений", "Создание поручений", "Контроль исполнения", "Просмотр отчётов",
             "Управление шаблонами"]
ROLES8 = ["admin", "head", "chairman", "secretary", "participant", "assignee", "controller", "viewer"]
ROLES_RU = ["Администратор", "Руководитель подразделения", "Председатель", "Секретарь", "Участник",
            "Исполнитель поручения", "Контролирующее лицо", "Наблюдатель"]
EVENTS13 = ["MEETING_CREATED", "MEETING_UPDATED", "MEETING_SCHEDULED", "MEETING_COMPLETED",
            "AGENDA_UPDATED", "MEETING_PROTOCOL_CREATED", "MEETING_PROTOCOL_SENT_FOR_APPROVAL",
            "MEETING_PROTOCOL_APPROVED", "MEETING_PROTOCOL_VERSION_CREATED", "MEETING_DECISION_REGISTERED",
            "MEETING_TASK_CREATED", "MEETING_TASK_OVERDUE", "MEETING_TASK_COMPLETED"]

def events_of(st):
    """Все коды событий журнала M15 (поле details.event и список details.events)."""
    out = set()
    for e in st.get("events", []):
        d = e.get("details") or {}
        if not isinstance(d, dict): continue
        if d.get("event"): out.add(d["event"])
        for k in d.get("events") or []: out.add(k)
    return out

def matrix_of(cl):
    r, c, j = cl.res("admin.meetperm.get")
    return (r or {}).get("matrix") or {}

def rights_view(cl, mid):
    r, c, j = cl.res("meeting.rights.get", {"id": mid})
    return r or {}, c

def dec_task(r, did):
    """Идентификатор поручения, созданного по решению (RPC возвращает карточку совещания)."""
    d = next((x for x in (r or {}).get("decisions", []) if x.get("id") == did), {})
    ids = d.get("taskIds") or ([d["taskId"]] if d.get("taskId") else [])
    return ids[-1] if ids else None

def urow(rv, uid):
    return next((x for x in rv.get("users", []) if x["id"] == uid), {})

def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")

    adm = Client(); c, j = adm.login("admin")
    check("вход администратора", c == 200 and j.get("ok"), c)
    adm.rpc("admin.reset")
    head = Client(); head.login("morozov")     # u2 head   → роль участия «head»
    pm = Client(); pm.login("volkova")         # u3 pm     → «chairman»
    pm2 = Client(); pm2.login("lebedev")       # u4 pm     → «chairman», контролирующее лицо
    exe = Client(); exe.login("novikov")       # u5 exec   → «participant»
    obs = Client(); obs.login("zaytseva")      # u8 observer → «viewer»

    print("== A. Матрица прав M16: 12 прав × 8 ролей (ТТ-2 §2.14) ==")
    mp, c, j = adm.res("admin.meetperm.get")
    check("admin.meetperm.get · 200", c == 200, c)
    mp = mp or {}
    check("справочник прав: 12 позиций", [x["id"] for x in mp.get("rights", [])] == RIGHTS12, mp.get("rights"))
    check("наименования прав соответствуют §2.14", [x["name"] for x in mp.get("rights", [])] == RIGHTS_RU,
          [x["name"] for x in mp.get("rights", [])])
    check("справочник ролей: 8 позиций", list((mp.get("roles") or {}).keys()) == ROLES8, mp.get("roles"))
    check("наименования ролей соответствуют §2.14", list((mp.get("roles") or {}).values()) == ROLES_RU,
          mp.get("roles"))
    check("маппинг должностных ролей на роли участия", mp.get("map") ==
          {"admin": "admin", "head": "head", "pm": "chairman", "exec": "participant", "observer": "viewer"},
          mp.get("map"))
    matrix = mp.get("matrix") or {}
    check("матрица содержит ровно 8 ролей", set(matrix.keys()) == set(ROLES8), list(matrix.keys()))
    for r in ROLES8:
        check("права роли «%s» — из перечня §2.14" % r,
              all(x in RIGHTS12 for x in matrix.get(r, [])) and len(set(matrix.get(r, []))) == len(matrix.get(r, [])),
              matrix.get(r))
    check("роль «Администратор» — все 12 прав", sorted(matrix.get("admin", [])) == sorted(RIGHTS12))
    check("наблюдатель: просмотр и отчёты", "view" in matrix.get("viewer", []) and "create" not in matrix.get("viewer", []))
    check("секретарь: формирование повестки и протокол", {"agenda", "protocolEdit"} <= set(matrix.get("secretary", [])))
    check("секретарь: без утверждения протокола", "approve" not in matrix.get("secretary", []))
    check("контролирующее лицо: контроль исполнения", "control" in matrix.get("controller", []))
    check("исполнитель поручения: контроль без правки карточек",
          "control" in matrix.get("assignee", []) and "editCard" not in matrix.get("assignee", []))
    check("участник: без регистрации решений", "decisions" not in matrix.get("participant", []))

    c, m_, code = adm.err("admin.meetperm", {"role": "admin", "right": "view", "on": False})
    check("роль «Администратор» неизменяема", c == 400 and "неизменяем" in m_, (c, m_))
    c, m_, code = adm.err("admin.meetperm", {"role": "ghost", "right": "view", "on": True})
    check("неизвестная роль отклонена", c == 400, (c, m_))
    c, m_, code = adm.err("admin.meetperm", {"role": "viewer", "right": "nope", "on": True})
    check("неизвестное право отклонено", c == 400, (c, m_))
    c, m_, code = pm.err("admin.meetperm", {"role": "viewer", "right": "create", "on": True})
    check("не-администратор не меняет матрицу (403)", c == 403, (c, code))
    c, m_, code = obs.err("admin.meetperm.get")
    check("не-администратор не читает настройку матрицы (403)", c == 403, (c, code))

    st = adm.state()
    check("/api/state · meetperms — 8 ролей", set((st.get("meetperms") or {}).keys()) == set(ROLES8))
    check("/api/state · meetmy — 12 прав", set((st.get("meetmy") or {}).keys()) == set(RIGHTS12))
    check("meetmy администратора — все права доступны", all((st.get("meetmy") or {}).values()))
    st_exe = exe.state()
    check("meetmy участника — просмотр есть, создание отсутствует",
          (st_exe.get("meetmy") or {}).get("view") is True and (st_exe.get("meetmy") or {}).get("create") is False,
          st_exe.get("meetmy"))

    print("== A2. Настройка прав роли: включение/выключение каждого из 12 прав ==")
    for right in [x for x in RIGHTS12 if x != "view"]:
        c, m_, code = adm.err("admin.meetperm", {"role": "controller", "right": right, "on": False})
        mx = matrix_of(adm)
        check("снятие права «%s» у контролирующего лица" % right, c == 200 and right not in mx.get("controller", []),
              (c, m_))
        c, m_, code = adm.err("admin.meetperm", {"role": "controller", "right": right, "on": True})
        mx = matrix_of(adm)
        check("возврат права «%s» контролирующему лицу" % right, c == 200 and right in mx.get("controller", []),
              (c, m_))
    mx = matrix_of(adm)
    check("право просмотра сопровождает любое действующее право роли", "view" in mx.get("controller", []))
    for right in ("control", "reports", "templates", "create", "editCard", "agenda", "protocolEdit",
                  "approveRoute", "approve", "decisions", "directives"):
        adm.rpc("admin.meetperm", {"role": "controller", "right": right, "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "view", "on": False})
    check("роль без действующих прав может остаться и без просмотра",
          matrix_of(adm).get("controller") == [], matrix_of(adm).get("controller"))
    for right in ("view", "control", "reports"):
        adm.rpc("admin.meetperm", {"role": "controller", "right": right, "on": True})
    check("матрица по-прежнему содержит ровно 8 ролей", set(mx.keys()) == set(ROLES8), list(mx.keys()))
    st = adm.state()
    sec = [e for e in st.get("events", []) if e.get("cat") == "SECURITY"
           and e.get("action") == "Изменена матрица прав совещаний"]
    check("каждая смена права M16 отражена в журнале SECURITY", len(sec) >= 24, len(sec))
    check("в записи SECURITY указаны роль и право",
          all((e.get("details") or {}).get("role") and (e.get("details") or {}).get("right") for e in sec[:5]),
          sec[0] if sec else None)
    adm.rpc("admin.meetperm", {"role": "controller", "right": "approve", "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "decisions", "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "directives", "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "editCard", "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "agenda", "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "protocolEdit", "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "approveRoute", "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "create", "on": False})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "templates", "on": False})

    print("== A3. Связь общей матрицы модулей и матрицы M16 ==")
    c, j = adm.rpc("admin.perm", {"role": "pm", "module": "meetings", "op": "edit", "on": False})
    mx = matrix_of(adm)
    check("снятие meetings.edit синхронно снимает editCard у председателя",
          c == 200 and "editCard" not in mx.get("chairman", []), mx.get("chairman"))
    check("синхронизация не создаёт лишних ключей ролей", set(mx.keys()) == set(ROLES8), list(mx.keys()))
    c, j = adm.rpc("admin.perm", {"role": "pm", "module": "meetings", "op": "edit", "on": True})
    mx = matrix_of(adm)
    check("возврат meetings.edit возвращает editCard председателю",
          c == 200 and "editCard" in mx.get("chairman", []), mx.get("chairman"))
    r, c, j = adm.res("admin.diag")
    checks = dict((r or {}).get("checks") or [])
    check("диагностика: матрица прав M16 12×8 исправна", checks.get("Матрица прав M16 12×8") is True, checks)

    print("== B. Проверка прав ядром: 403 FORBIDDEN по каждому праву §2.14 ==")
    r, c, j = pm.res("meeting.create", {"title": "Права M16 · полный цикл", "type": "Оперативное",
                                        "date": D(0), "time": "11:00", "chair": "u2", "secretary": "u3",
                                        "attendees": ["u2", "u3", "u4", "u5", "u8"]})
    mid = (r or {}).get("id")
    check("совещание создано правом «Создание совещаний»", c == 200 and mid, (c, j.get("error")))

    # право «Просмотр совещаний»
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "control", "on": False})
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "reports", "on": False})
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "view", "on": False})
    c, m_, code = obs.err("meeting.agenda.list", {"id": mid})
    check("без права «Просмотр совещаний» → 403 FORBIDDEN", c == 403 and code == "FORBIDDEN", (c, code, m_))
    check("в отказе указано право M16 и ссылка на §2.14", "M16" in m_ and "2.14" in m_, m_)
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "view", "on": True})
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "control", "on": True})
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "reports", "on": True})
    c, m_, code = obs.err("meeting.agenda.list", {"id": mid})
    check("возврат права просмотра восстанавливает доступ", c == 200, (c, m_))

    # право «Создание совещаний»
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "create", "on": False})
    c, m_, code = pm.err("meeting.create", {"title": "Без права создания", "type": "Оперативное",
                                            "date": D(1), "time": "12:00", "chair": "u3", "secretary": "u3"})
    check("без права «Создание совещаний» → 403", c == 403 and "Создание совещаний" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "create", "on": True})
    r, c, j = pm.res("meeting.create", {"title": "Проверка возврата права создания", "type": "Оперативное",
                                        "date": D(1), "time": "12:00", "chair": "u3", "secretary": "u3"})
    check("возврат права создания восстанавливает доступ", c == 200, c)
    tmp_mid = (r or {}).get("id")

    # право «Редактирование карточек»
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "editCard", "on": False})
    c, m_, code = pm.err("meeting.update", {"id": mid, "place": "Каб. 214"})
    check("без права «Редактирование карточек» → 403", c == 403 and "Редактирование карточек" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "editCard", "on": True})
    c, m_, code = pm.err("meeting.update", {"id": mid, "place": "Каб. 214"})
    check("возврат права правки карточки восстанавливает доступ", c == 200, (c, m_))

    # право «Формирование повестки»
    r, c, j = pm.res("meeting.agenda.add", {"id": mid, "title": "Регламент прав M16", "reporter": "u3",
                                            "durationMin": 15})
    check("вопрос повестки добавлен", c == 200, (c, j.get("error")))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "agenda", "on": False})
    c, m_, code = pm.err("meeting.agenda.update", {"id": mid, "n": 1, "content": "Проверка прав"})
    check("без права «Формирование повестки» → 403", c == 403 and "Формирование повестки" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "agenda", "on": True})
    c, m_, code = pm.err("meeting.agenda.update", {"id": mid, "n": 1, "content": "Проверка прав M16"})
    check("возврат права повестки восстанавливает доступ", c == 200, (c, m_))

    # право «Регистрация решений»
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "decisions", "on": False})
    c, m_, code = pm.err("meeting.decision.add", {"id": mid, "agendaN": 1, "text": "Проверка прав",
                                                  "resp": "u5", "due": D(7)})
    check("без права «Регистрация решений» → 403", c == 403 and "Регистрация решений" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "decisions", "on": True})
    r, c, j = pm.res("meeting.decision.add", {"id": mid, "agendaN": 1, "text": "Утвердить матрицу прав 12×8",
                                              "resp": "u5", "due": D(7)})
    check("возврат права регистрации решений восстанавливает доступ", c == 200, (c, j.get("error")))
    did = ((r or {}).get("decisions") or [{}])[-1].get("id")

    # право «Создание поручений»
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "directives", "on": False})
    c, m_, code = pm.err("meeting.decision.toTask", {"id": mid, "did": did, "title": "Поручение по решению",
                                                     "assignee": "u5", "due": D(7), "projectId": "p1"})
    check("без права «Создание поручений» → 403", c == 403 and "Создание поручений" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "directives", "on": True})
    r, c, j = pm.res("meeting.decision.toTask", {"id": mid, "did": did, "title": "Внедрить матрицу прав M16",
                                                 "assignee": "u5", "due": D(7), "projectId": "p1",
                                                 "criteria": "Матрица согласована и опубликована"})
    check("возврат права создания поручений восстанавливает доступ", c == 200, (c, j.get("error")))
    tid = dec_task(r, did)

    # право «Контроль исполнения»
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "control", "on": False})
    c, m_, code = obs.err("directive.control")
    check("без права «Контроль исполнения» → 403", c == 403 and "Контроль исполнения" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "control", "on": True})
    c, m_, code = obs.err("directive.control")
    check("возврат права контроля восстанавливает доступ", c == 200, (c, m_))

    # право «Просмотр отчётов»
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "reports", "on": False})
    c, m_, code = obs.err("directive.report", {"kind": "registry"})
    check("без права «Просмотр отчётов» → 403", c == 403 and "Просмотр отчётов" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "viewer", "right": "reports", "on": True})
    c, m_, code = obs.err("directive.report", {"kind": "registry"})
    check("возврат права отчётов восстанавливает доступ", c == 200, (c, m_))

    # право «Управление шаблонами»
    mx = matrix_of(adm)
    check("право «Управление шаблонами» присутствует в матрице", "templates" in mx.get("admin", []))
    c, m_, code = head.err("template.create", {"name": "Шаблон руководителя", "blocks": []})
    check("руководитель без права управления шаблонами → 403", c == 403, (c, m_))
    adm.rpc("admin.meetperm", {"role": "head", "right": "templates", "on": True})
    c, m_, code = head.err("template.create", {"name": "Шаблон руководителя", "blocks": []})
    check("право M16 не подменяет общую матрицу модулей (двухуровневая проверка)", c == 403, (c, m_))
    adm.rpc("admin.meetperm", {"role": "head", "right": "templates", "on": False})

    # право «Утверждение протокола» — у руководителя подразделения есть и общее право, и право M16
    adm.rpc("admin.meetperm", {"role": "head", "right": "approve", "on": False})
    c, m_, code = head.err("meeting.approve", {"id": mid})
    check("без права M16 «Утверждение протокола» руководитель не утверждает → 403",
          c == 403 and "Утверждение протокола" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "head", "right": "approve", "on": True})

    print("== C. Права независимо от должностной роли (§2.14) ==")
    rv, c = rights_view(adm, mid)
    check("meeting.rights.get · 200", c == 200, c)
    check("экран прав: 12 прав и 8 ролей", len(rv.get("rights", [])) == 12 and len(rv.get("roles", {})) == 8)
    check("в списке лиц председатель и секретарь", urow(rv, "u2").get("chair") and urow(rv, "u3").get("secretary"))
    check("участники состава присутствуют", {"u2", "u3", "u4", "u5", "u8"} <= {x["id"] for x in rv.get("users", [])},
          [x["id"] for x in rv.get("users", [])])
    check("роль участия по должности: исполнитель → «Участник»", urow(rv, "u5").get("meetRole") == "participant",
          urow(rv, "u5"))
    check("должностная роль сохранена отдельно", urow(rv, "u5").get("jobRole") == "exec", urow(rv, "u5"))
    c, m_, code = obs.err("meeting.rights.set", {"id": mid, "userId": "u5", "role": "secretary"})
    check("наблюдатель не назначает роли участия (403)", c == 403, (c, code))
    c, m_, code = adm.err("meeting.rights.set", {"id": mid, "userId": "u5", "role": "ghost"})
    check("неизвестная роль участия отклонена", c == 400, (c, m_))
    c, m_, code = adm.err("meeting.rights.set", {"id": mid, "userId": "u5", "role": "admin"})
    check("роль «Администратор» персонально не назначается", c == 400, (c, m_))
    c, m_, code = adm.err("meeting.rights.set", {"id": mid, "userId": "u7", "role": "secretary"})
    check("лицо вне состава совещания отклоняется", c == 400, (c, m_))
    c, m_, code = adm.err("meeting.rights.set", {"id": mid, "userId": "u9", "role": "secretary"})
    check("несуществующий пользователь → 404", c == 404 and code == "NOT_FOUND", (c, code))

    # одна и та же должностная роль exec, но разные права на совещание
    adm.rpc("admin.perm", {"role": "exec", "module": "meetings", "op": "edit", "on": True})
    check("выдача должностного права синхронно пополняет матрицу M16",
          "editCard" in matrix_of(adm).get("participant", []), matrix_of(adm).get("participant"))
    adm.rpc("admin.meetperm", {"role": "participant", "right": "editCard", "on": False})
    c, m_, code = exe.err("meeting.update", {"id": mid, "place": "Каб. 301"})
    check("должностное право есть, права M16 «editCard» у участника нет → 403",
          c == 403 and "Редактирование карточек" in m_, (c, m_))
    c, j = adm.rpc("meeting.rights.set", {"id": mid, "userId": "u5", "role": "secretary"})
    rv = rights_view(adm, mid)[0]
    check("назначена роль участия «Секретарь» исполнителю", c == 200 and urow(rv, "u5").get("meetRole") == "secretary",
          (c, urow(rv, "u5")))
    check("должностная роль исполнителя не изменилась", urow(rv, "u5").get("jobRole") == "exec")
    c, m_, code = exe.err("meeting.update", {"id": mid, "place": "Каб. 301"})
    check("после назначения роли участия правка карточки разрешена (независимо от должности)", c == 200, (c, m_))
    c, m_, code = exe.err("meeting.decision.add", {"id": mid, "agendaN": 1, "text": "Решение секретаря совещания",
                                                   "resp": "u5", "due": D(5)})
    check("роль участия даёт право регистрации решений", c == 200, (c, m_))
    c, m_, code = adm.err("meeting.rights.set", {"id": mid, "userId": "u5", "role": "secretary"})
    check("повторное назначение той же роли отклоняется", c == 400, (c, m_))

    # точечные наложения прав поверх роли участия
    c, j = adm.rpc("meeting.rights.override", {"id": mid, "userId": "u5", "right": "editCard", "on": False})
    rv = rights_view(adm, mid)[0]
    check("персональное снятие права зафиксировано", c == 200 and "editCard" not in urow(rv, "u5").get("rights", []),
          (c, urow(rv, "u5")))
    c, m_, code = exe.err("meeting.update", {"id": mid, "place": "Каб. 302"})
    check("персональное снятие права действует на сервере → 403", c == 403, (c, m_))
    c, m_, code = adm.err("meeting.rights.override", {"id": mid, "userId": "u5", "right": "editCard", "on": False})
    check("повторное снятие того же права отклоняется", c == 400, (c, m_))
    c, j = adm.rpc("meeting.rights.override", {"id": mid, "userId": "u5", "right": "editCard", "on": True})
    check("персональный возврат права", c == 200, c)
    c, m_, code = exe.err("meeting.update", {"id": mid, "place": "Каб. 302"})
    check("после возврата права правка снова разрешена", c == 200, (c, m_))
    c, m_, code = adm.err("meeting.rights.override", {"id": mid, "userId": "u5", "right": "nope", "on": True})
    check("неизвестное право в наложении отклонено", c == 400, (c, m_))
    c, m_, code = adm.err("meeting.rights.override", {"id": mid, "userId": "u1", "right": "view", "on": False})
    check("права администратора персонально не изменяются", c in (400, 404), (c, m_))
    c, j = adm.rpc("meeting.rights.override", {"id": mid, "userId": "u8", "right": "decisions", "on": True})
    rv = rights_view(adm, mid)[0]
    check("наблюдателю персонально выдано право регистрации решений",
          c == 200 and "decisions" in urow(rv, "u8").get("rights", []), (c, urow(rv, "u8")))
    check("персональное право не меняет матрицу роли «Наблюдатель»",
          "decisions" not in matrix_of(adm).get("viewer", []))
    c, j = adm.rpc("meeting.rights.clear", {"id": mid, "userId": "u8"})
    rv = rights_view(adm, mid)[0]
    check("сброс персональных настроек наблюдателя", c == 200 and urow(rv, "u8").get("override") is None, (c, rv))
    c, m_, code = adm.err("meeting.rights.clear", {"id": mid, "userId": "u8"})
    check("повторный сброс без настроек отклоняется", c == 400, (c, m_))
    c, j = adm.rpc("meeting.rights.clear", {"id": mid, "userId": "u5"})
    rv = rights_view(adm, mid)[0]
    check("сброс возвращает роль участия по должности", urow(rv, "u5").get("meetRole") == "participant", urow(rv, "u5"))
    c, m_, code = exe.err("meeting.update", {"id": mid, "place": "Каб. 303"})
    check("после сброса права участника снова ограничены", c == 403, (c, m_))
    adm.rpc("admin.perm", {"role": "exec", "module": "meetings", "op": "edit", "on": False})
    adm.rpc("admin.meetperm", {"role": "participant", "right": "editCard", "on": False})
    st = adm.state()
    evs = events_of(st)
    for e in ("MEETING_RIGHTS_ROLE_SET", "MEETING_RIGHTS_CHANGED", "MEETING_RIGHTS_CLEARED"):
        check("журнал SECURITY: событие %s" % e, e in evs, sorted(x for x in evs if x.startswith("MEETING_RIGHTS")))
    sec2 = [e for e in st.get("events", []) if e.get("cat") == "SECURITY"
            and e.get("action") in ("Назначена роль участия в совещании", "Изменены персональные права на совещание",
                                    "Сброшены персональные права на совещание")]
    check("все персональные назначения отражены в журнале SECURITY", len(sec2) >= 6, len(sec2))

    print("== D. Полный цикл совещания: 13 событий §2.13 ==")
    r, c, j = pm.res("meeting.create", {"title": "События M16 §2.13", "type": "Оперативное", "date": D(0),
                                        "time": "10:00", "chair": "u2", "secretary": "u3",
                                        "attendees": ["u2", "u3", "u5"]})
    m2 = (r or {}).get("id")
    check("совещание для цикла событий создано", c == 200 and m2, (c, j.get("error")))
    pm.rpc("meeting.update", {"id": m2, "place": "Каб. 101"})
    pm.rpc("meeting.agenda.add", {"id": m2, "title": "Ход внедрения матрицы прав", "reporter": "u3", "durationMin": 20})
    pm.rpc("meeting.agenda.update", {"id": m2, "n": 1, "content": "Рассмотрение регламента"})
    r, c, j = pm.res("meeting.decision.add", {"id": m2, "agendaN": 1, "text": "Ввести матрицу прав в действие",
                                              "resp": "u5", "due": D(3)})
    d2 = ((r or {}).get("decisions") or [{}])[-1].get("id")
    check("решение цикла зарегистрировано", c == 200 and d2, (c, j.get("error")))
    r, c, j = pm.res("meeting.decision.toTask", {"id": m2, "did": d2, "title": "Опубликовать матрицу прав",
                                                 "assignee": "u5", "due": D(3), "projectId": "p1",
                                                 "criteria": "Матрица опубликована в руководстве"})
    t2 = dec_task(r, d2)
    check("поручение по решению создано", c == 200 and t2, (c, j.get("error")))
    r, c, j = pm.res("meeting.run.start", {"id": m2})
    check("рассмотрение начато (MTG-08)", c == 200, j.get("error"))
    item = ((r or {}).get("current") or {}).get("id")
    c, j = pm.rpc("meeting.run.draft", {"id": m2, "itemId": item,
                                        "fields": {"summary": "Матрица прав рассмотрена",
                                                   "outcome": "Принято без замечаний"}})
    check("черновик рассмотрения сохранён", c == 200, j.get("error"))
    c, j = pm.rpc("meeting.run.commit", {"id": m2, "itemId": item})
    check("рассмотрение зафиксировано", c == 200, j.get("error"))
    c, j = pm.rpc("meeting.run.item.done", {"id": m2, "itemId": item})
    check("вопрос отмечен рассмотренным", c == 200, j.get("error"))
    c, j = pm.rpc("meeting.run.finish", {"id": m2, "confirm": True})
    check("рассмотрение завершено", c == 200, j.get("error"))
    c, j = pm.rpc("meeting.conduct", {"id": m2})
    check("совещание проведено", c == 200, j.get("error"))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "protocolEdit", "on": False})
    c, m_, code = pm.err("meeting.protocol", {"id": m2})
    check("без права «Редактирование протокола» → 403", c == 403 and "Редактирование протокола" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "protocolEdit", "on": True})
    c, j = pm.rpc("meeting.protocol", {"id": m2})
    check("протокол сформирован (DOCX + PDF в M09)", c == 200, j.get("error"))
    route = [{"user": "u3", "role": "Секретарь"}, {"user": "u2", "role": "Председатель"}]
    c, j = adm.rpc("protocol.route", {"id": m2, "route": route})
    check("маршрут согласования настроен", c == 200, j.get("error"))
    c, j = pm.rpc("protocol.send", {"id": m2, "note": "Протокол подготовлен секретарём"})
    check("протокол направлен на согласование", c == 200, j.get("error"))

    # право «Согласование протокола»: без него согласующий не даёт результат
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "approveRoute", "on": False})
    c, m_, code = pm.err("protocol.review", {"id": m2, "decision": "Согласовано"})
    check("без права «Согласование протокола» → 403", c == 403 and "Согласование протокола" in m_, (c, m_))
    adm.rpc("admin.meetperm", {"role": "chairman", "right": "approveRoute", "on": True})
    c, j = pm.rpc("protocol.review", {"id": m2, "decision": "Согласовано", "comment": "Замечаний нет"})
    check("секретарь согласовал протокол", c == 200, j.get("error"))
    c, j = head.rpc("protocol.review", {"id": m2, "decision": "Согласовано", "comment": "Согласовано"})
    check("председатель согласовал протокол", c == 200, j.get("error"))
    c, j = head.rpc("protocol.approve", {"id": m2, "note": "Утверждено"})
    check("руководитель подразделения утвердил протокол", c == 200, j.get("error"))
    c, j = adm.rpc("protocol.newVersion", {"id": m2, "note": "Новая редакция после уточнения"})
    check("создана новая редакция протокола", c == 200, j.get("error"))

    # просрочка поручения → событие MEETING_TASK_OVERDUE (§2.13)
    r, c, j = pm.res("meeting.create", {"title": "Просрочка поручения §2.13", "type": "Оперативное",
                                        "date": D(-12), "time": "09:00", "chair": "u2", "secretary": "u3",
                                        "attendees": ["u2", "u3", "u5"]})
    m3 = (r or {}).get("id")
    pm.rpc("meeting.agenda.add", {"id": m3, "title": "Контроль сроков", "reporter": "u3"})
    r, c, j = pm.res("meeting.decision.add", {"id": m3, "agendaN": 1, "text": "Выполнить в срок",
                                              "resp": "u5", "due": D(-5)})
    d3 = ((r or {}).get("decisions") or [{}])[-1].get("id")
    r, c, j = pm.res("meeting.decision.toTask", {"id": m3, "did": d3, "title": "Просроченное поручение",
                                                 "assignee": "u5", "due": D(-5), "projectId": "p1"})
    t3 = dec_task(r, d3)
    check("поручение с истёкшим сроком создано", c == 200 and t3, (c, j.get("error")))
    c, j = adm.rpc("directive.controlNotify")
    check("внеочередной контроль выполнен", c == 200, j.get("error"))
    st = adm.state()
    evs = events_of(st)
    check("событие MEETING_TASK_OVERDUE зарегистрировано", "MEETING_TASK_OVERDUE" in evs,
          sorted(x for x in evs if x.startswith("MEETING_TASK")))

    # исполнение и приёмка поручения → событие MEETING_TASK_COMPLETED (§2.13)
    exe.rpc("task.status", {"id": t2, "to": "В работе"})
    exe.rpc("task.status", {"id": t2, "to": "На проверке", "result": "Матрица прав опубликована"})
    c, j = head.rpc("directive.accept", {"id": t2, "verdict": "Принято", "comment": "Результат принят"})
    check("поручение принято руководителем", c == 200, j.get("error"))

    st = adm.state()
    evs = events_of(st)
    for need in EVENTS13:
        check("событие журнала §2.13: %s" % need, need in evs,
              sorted(x for x in evs if x.startswith("MEETING") or x == "AGENDA_UPDATED"))
    check("все 13 событий §2.13 присутствуют", all(e in evs for e in EVENTS13),
          [e for e in EVENTS13 if e not in evs])
    ev = next((e for e in st.get("events", []) if (e.get("details") or {}).get("event") == "MEETING_PROTOCOL_APPROVED"), {})
    check("событие утверждения содержит код совещания", bool((ev.get("details") or {}).get("code")), ev)
    check("события модуля отнесены к M16 (meetings)",
          all(e.get("module") == "meetings" for e in st.get("events", [])
              if (e.get("details") or {}).get("event") in EVENTS13), "module")

    print("== E. Завершение и восстановление исходных настроек ==")
    rv, c = rights_view(adm, m2)
    check("экран прав доступен и после утверждения протокола", c == 200 and len(rv.get("users", [])) >= 3, c)
    adm.rpc("admin.meetperm", {"role": "controller", "right": "control", "on": True})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "reports", "on": True})
    adm.rpc("admin.meetperm", {"role": "controller", "right": "view", "on": True})
    mx = matrix_of(adm)
    check("итоговая матрица: 8 ролей × не более 12 прав",
          set(mx.keys()) == set(ROLES8) and all(len(v) <= 12 for v in mx.values()))
    if tmp_mid: adm.rpc("meeting.delete", {"id": tmp_mid, "reason": "Служебная проверка прав"})
    c, j = adm.rpc("admin.reset")
    check("сброс демо-данных выполнен", c == 200, c)

    print("\nИтог: %d пройдено, %d провалено" % (ok, fail))
    sys.exit(1 if fail else 0)

if __name__ == "__main__":
    main()
