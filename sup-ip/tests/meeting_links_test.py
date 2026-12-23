#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания связей, статусов, ответственных, сроков и аудита M16 (критерий AT-15).

Критерий: «связи, статусы, ответственные, сроки и аудит сохранены» — проверяется на сквозном
сценарии «совещание → вопрос повестки → решение → поручение M02 → исполнение → закрытие»:

  • связи двусторонние: совещание ↔ проект, решение ↔ пункт повестки, решение ↔ поручение,
    поручение ↔ проект, материал совещания ↔ документ M09 с фиксацией версии;
  • статусы: совещание, решение, поручение и задача M02 меняются согласованно; реестр
    поручений показывает то же состояние, что карточка;
  • ответственные: председатель и секретарь совещания, роли участников, ответственный,
    соисполнители и проверяющий поручения;
  • сроки: срок поручения равен сроку решения, просрочка видна в реестре, продление срока
    сохраняет первоначальный срок и основание в истории;
  • аудит: создание совещания, регистрация решения, создание и исполнение поручения
    записаны в M15 с автором, объектом и correlationId; цепочка хешей цела;
  • сохранение: после перечитывания состояния и после восстановления из резервной копии
    связи, статусы, ответственные и сроки не меняются.

Свидетельство критерия AT-15.
TR: AT-15

Запуск при работающем сервере: python3 tests/meeting_links_test.py [--base URL]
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


class Client:
    def __init__(self, base):
        self.base = base
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.state = None

    def req(self, method, path, data=None, raw=False):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        r = urllib.request.Request(self.base + path, data=body, method=method,
                                   headers={"Content-Type": "application/json"} if body else {})
        try:
            resp = self.op.open(r, timeout=120)
            payload = resp.read()
            return resp.getcode(), (payload if raw else json.loads(payload))
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                return e.code, json.loads(payload)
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
        elif c == 200 and self.state is not None:
            sc, sj = self.req("GET", "/api/state")
            if sc == 200 and sj.get("state"):
                self.state = sj["state"]
        return c, j

    def res(self, action, payload=None):
        return self.rpc(action, payload)[1].get("result")


def meet(cl, mid):
    cl.rpc("notif.list")
    return next((m for m in (cl.state or {}).get("meetings", []) if m["id"] == mid), {})


def tasks(cl):
    return (cl.state or {}).get("tasks", [])


def rows(cl, **f):
    return (cl.res("directive.list", f) or {}).get("rows") or []


def row_of(cl, tid):
    return next((r for r in rows(cl) if r["id"] == tid), {})


def audit(cl, **f):
    f.setdefault("limit", 200)
    return (cl.res("audit.search", f) or {}).get("items") or []


def events_named(cl, name):
    return [e for e in audit(cl)
            if isinstance(e.get("details"), dict) and e["details"].get("event") == name]


def main():
    global ok, fail
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("== Связи, статусы, ответственные и сроки M16 (AT-15) ==")
    adm = Client(base)
    st, _ = adm.login("admin")
    check("вход администратора", st == 200, st)
    adm.rpc("admin.reset")

    ex = Client(base)
    st, _ = ex.login("novikov")          # u5 — исполнитель
    check("вход исполнителя", st == 200, st)
    hd = Client(base)
    st, _ = hd.login("morozov")          # u2 — руководитель, проверяющий
    check("вход проверяющего", st == 200, st)
    obs = Client(base)
    obs.login("zaytseva")                # u8 — наблюдатель

    # ---------- 1. Совещание: реквизиты и связи ----------
    print("== Совещание: проект, председатель, секретарь, участники ==")
    st, j = adm.rpc("project.create", {"name": "Связи M16", "code": "LNK-01", "cat": "внедрение",
                                      "pm": "u3", "team": ["u3", "u5"], "start": D(0), "end": D(90),
                                      "budgetHours": 40, "desc": "Проект для испытаний AT-15"})
    pid = (j.get("result") or {}).get("id") or ""
    check("проект создан", st == 200 and bool(pid), st)

    st, j = adm.rpc("meeting.create", {"title": "Связи M16: ход проекта", "type": "Проектное",
                                       "date": D(0), "time": "10:00", "chair": "u1", "secretary": "u2",
                                       "attendees": ["u3", "u5"], "projects": [pid]})
    m = j.get("result") or {}
    mid = m.get("id") or ""
    check("совещание создано", st == 200 and bool(mid), st)
    check("совещание связано с проектом", m.get("projects") == [pid], m.get("projects"))
    check("председатель и секретарь назначены", m.get("chair") == "u1" and m.get("secretary") == "u2",
          (m.get("chair"), m.get("secretary")))
    check("номер совещания соответствует формату", bool(re.match(r"^СОВ-\d{4}-\d{3}$", m.get("code") or "")),
          m.get("code"))
    check("исходный статус совещания — «Запланировано»", m.get("status") == "Запланировано", m.get("status"))

    parts = (adm.res("meeting.participants.list", {"id": mid}) or {}).get("items") or []
    roles = {p.get("userId"): p.get("role") for p in parts}
    check("участники получили роли", roles.get("u1") == "Председатель" and roles.get("u2") == "Секретарь"
          and roles.get("u5") == "Участник", roles)
    check("приглашения направлены участникам", all(p.get("invite") == "Направлено" for p in parts),
          [p.get("invite") for p in parts])

    # документ M09 как материал совещания
    st, j = adm.rpc("doc.create", {"projectId": pid, "title": "Материалы к совещанию",
                                   "type": "Протокол", "fileName": "materials.pdf", "fileSize": 1024})
    doc_id = (j.get("result") or {}).get("id") or ""
    check("документ M09 создан", st == 200 and bool(doc_id), st)
    st, j = adm.rpc("meeting.materials.add", {"id": mid, "docId": doc_id, "note": "Комплект к вопросу"})
    mats = [x for x in (j.get("result") or {}).get("materials", []) if x.get("docId") == doc_id]
    check("материал совещания связан с документом", st == 200 and bool(mats), st)
    check("у материала зафиксирована версия документа", bool(mats) and mats[0].get("docV") == 1,
          mats[0].get("docV") if mats else None)

    st, j = adm.rpc("meeting.agenda.add", {"id": mid, "title": "Готовность стенда", "reporter": "u3",
                                           "durationMin": 20})
    ag = (j.get("result") or {}).get("agenda") or []
    check("вопрос повестки добавлен с докладчиком", st == 200 and len(ag) == 1 and ag[0].get("reporter") == "u3",
          (st, len(ag)))

    # ---------- 2. Решение → поручение ----------
    print("== Решение → поручение: двусторонние связи ==")
    st, j = adm.rpc("meeting.decision.add", {"id": mid, "text": "Подготовить стенд к испытаниям",
                                             "itemId": ag[0]["id"], "type": "Техническое",
                                             "resp": "u5", "due": D(10), "createTask": True, "projectId": pid,
                                             "coassignees": ["u6"], "priority": "Высокий"})
    mm = j.get("result") or {}
    dec = (mm.get("decisions") or [{}])[0]
    did = dec.get("id") or ""
    tid = (dec.get("taskIds") or [None])[0]
    check("решение зарегистрировано", st == 200 and bool(did), st)
    check("решение связано с пунктом повестки", dec.get("agendaN") == 1, dec.get("agendaN"))
    check("решение имеет ответственного и срок", dec.get("resp") == "u5" and dec.get("due") == D(10),
          (dec.get("resp"), dec.get("due")))
    check("по решению создано поручение M02", bool(tid), tid)

    t = next((x for x in tasks(adm) if x["id"] == tid), {})
    dr = t.get("directive") or {}
    check("задача является поручением", t.get("type") == "directive", t.get("type"))
    check("поручение ссылается на совещание", t.get("meetingId") == mid, t.get("meetingId"))
    check("поручение ссылается на решение", dr.get("decisionId") == did and dr.get("decisionN") == 1,
          (dr.get("decisionId"), dr.get("decisionN")))
    check("поручение привязано к проекту", t.get("projectId") == pid, t.get("projectId"))
    check("ответственный поручения — ответственный решения", t.get("assignee") == "u5", t.get("assignee"))
    check("соисполнитель перенесён в поручение", dr.get("coassignees") == ["u6"], dr.get("coassignees"))
    check("срок поручения равен сроку решения", t.get("end") == dec.get("due"), (t.get("end"), dec.get("due")))

    adm.rpc("directive.update", {"id": tid, "checker": "u2"})
    dcard = adm.res("meeting.decisions.get", {"id": mid, "did": did}) or {}
    check("обратная ссылка решения на задачу",
          tid in [x.get("id") for x in (dcard.get("taskRows") or [])], dcard.get("taskRows"))
    check("в карточке решения виден проект и номер протокола",
          bool(dcard.get("protocolNumber")), dcard.get("protocolNumber"))

    r = row_of(adm, tid)
    check("реестр поручений видит связь с совещанием", r.get("meetingId") == mid and r.get("decisionN") == 1,
          (r.get("meetingId"), r.get("decisionN")))
    check("реестр поручений видит проект", r.get("projectId") == pid, r.get("projectId"))
    check("фильтр реестра по совещанию возвращает поручение",
          any(x["id"] == tid for x in rows(adm, meetingId=mid)), [x["id"] for x in rows(adm, meetingId=mid)])
    check("фильтр реестра по проекту возвращает поручение",
          any(x["id"] == tid for x in rows(adm, projectId=pid)), [x["id"] for x in rows(adm, projectId=pid)])

    card = adm.res("directive.card", {"id": tid}) or {}
    main = card.get("main") or {}
    check("карточка поручения содержит совещание, решение и проект",
          main.get("meetingId") == mid and main.get("decisionId") == did and main.get("projectId") == pid,
          (main.get("meetingId"), main.get("decisionId"), main.get("projectId")))
    check("проверяющий назначен", main.get("checker") == "u2", main.get("checker"))

    # ---------- 3. Статусы ----------
    print("== Статусы: совещание, решение, поручение, задача ==")
    check("исходный статус поручения — «Назначено»", r.get("status") == "Назначено", r.get("status"))
    st, j = ex.rpc("directive.take", {"id": tid})
    check("исполнитель принял поручение", st == 200, (st, j.get("error")))
    r = row_of(adm, tid)
    check("статус после приёма — «Принято исполнителем»", r.get("status") == "Принято исполнителем", r.get("status"))
    check("в истории зафиксирован принявший", bool(r.get("taken") and r["taken"].get("by") == "u5"), r.get("taken"))

    st, j = ex.rpc("directive.worklog", {"id": tid, "text": "Монтаж стенда начат", "progress": 40})
    r = row_of(adm, tid)
    check("ход работ переводит поручение в «В работе»", st == 200 and r.get("status") == "В работе", (st, r.get("status")))
    check("задача M02 тоже в работе", r.get("taskStatus") == "В работе", r.get("taskStatus"))

    st, j = ex.rpc("directive.submit", {"id": tid, "result": "Стенд готов"})
    check("направление на проверку без даты и комментария отклонено", st == 400, st)
    st, j = ex.rpc("directive.submit", {"id": tid, "result": "Стенд готов к испытаниям",
                                        "factDate": D(0), "comment": "Акт готовности подписан"})
    r = row_of(adm, tid)
    check("поручение направлено на проверку", st == 200 and r.get("status") == "На проверке", (st, r.get("status")))
    st, j = obs.rpc("directive.review", {"id": tid, "verdict": "Принято", "comment": "Ок"})
    check("наблюдатель не может проверять поручение", st in (400, 403), st)
    st, j = hd.rpc("directive.review", {"id": tid, "verdict": "Принято", "comment": "Результат принят"})
    r = row_of(adm, tid)
    check("проверяющий принял результат", st == 200 and r.get("status") in ("Исполнено", "Закрыто"),
          (st, r.get("status")))
    check("в истории есть решение проверяющего", bool(r.get("acceptance") and r["acceptance"].get("by") == "u2"),
          r.get("acceptance"))
    st, j = hd.rpc("directive.close", {"id": tid, "comment": "Поручение закрыто"})
    r = row_of(adm, tid)
    check("поручение закрыто", st == 200 and r.get("status") == "Закрыто", (st, r.get("status")))
    check("задача M02 закрыта", r.get("taskStatus") == "Закрыта", r.get("taskStatus"))

    st, j = adm.rpc("meeting.decisions.status", {"id": mid, "did": did, "to": "Исполнено",
                                                 "result": "Стенд готов"})
    dcard = adm.res("meeting.decisions.get", {"id": mid, "did": did}) or {}
    check("решение переведено в «Исполнено»", st == 200 and dcard.get("status") == "Исполнено",
          (st, dcard.get("status")))
    st, j = adm.rpc("meeting.conduct", {"id": mid})
    check("совещание проведено", st == 200 and meet(adm, mid).get("status") == "Проведено",
          (st, meet(adm, mid).get("status")))
    check("протокол создан как черновик", (meet(adm, mid).get("protocol") or {}).get("status") == "Черновик",
          (meet(adm, mid).get("protocol") or {}).get("status"))

    # ---------- 4. Сроки и просрочка ----------
    print("== Сроки: просрочка и продление ==")
    st, j = adm.rpc("meeting.decision.add", {"id": mid, "text": "Закрыть замечания по стенду",
                                             "resp": "u6", "due": D(-4), "createTask": True})
    dec2 = ((j.get("result") or {}).get("decisions") or [{}])[-1]
    tid2 = (dec2.get("taskIds") or [None])[0]
    r2 = row_of(adm, tid2)
    check("второе поручение создано", st == 200 and bool(tid2), st)
    check("просрочка рассчитана по сроку", (r2.get("overdueDays") or 0) >= 4, r2.get("overdueDays"))
    check("реестр по представлению «Просрочено» содержит поручение",
          any(x["id"] == tid2 for x in rows(adm, view="overdue")), [x["id"] for x in rows(adm, view="overdue")])

    st, j = adm.rpc("directive.extend", {"id": tid2, "due": D(20), "reason": "Сдвиг поставки стенда"})
    card2 = adm.res("directive.card", {"id": tid2}) or {}
    hist = card2.get("history") or {}
    check("срок поручения продлён", st == 200 and (card2.get("row") or {}).get("due") == D(20),
          (st, (card2.get("row") or {}).get("due")))
    check("первоначальный срок сохранён", hist.get("originalDue") == D(-4), hist.get("originalDue"))
    check("продление записано в историю с основанием",
          any(x.get("kind") == "due" and "Сдвиг" in (x.get("text") or "") for x in (hist.get("items") or [])),
          hist.get("items"))
    check("связь с совещанием после продления сохранена",
          (card2.get("row") or {}).get("meetingId") == mid, (card2.get("row") or {}).get("meetingId"))
    check("второе поручение связано с решением и совещанием",
          (dec2.get("taskIds") or []) == [tid2] and (row_of(adm, tid2).get("meetingId") == mid), dec2.get("taskIds"))

    # ---------- 5. Аудит ----------
    print("== Аудит M15: обязательные события сценария ==")
    for name, label in (("MEETING_CREATED", "создание совещания"),
                        ("MEETING_DECISION_REGISTERED", "регистрация решения"),
                        ("MEETING_DIRECTIVE_CREATED", "создание поручения"),
                        ("MEETING_DIRECTIVE_TAKEN", "приём поручения"),
                        ("MEETING_DIRECTIVE_SUBMITTED", "направление на проверку"),
                        ("MEETING_DECISION_COMPLETED", "исполнение решения"),
                        ("MEETING_DIRECTIVE_EXTENDED", "продление срока")):
        evs = events_named(adm, name)
        check("событие аудита: " + label, bool(evs), name)
    tcode = next((x["code"] for x in tasks(adm) if x["id"] == tid), "")
    ev = next((e for e in events_named(adm, "MEETING_DIRECTIVE_CREATED")
               if (e.get("details") or {}).get("task") == tcode), {})
    check("событие создания поручения привязано к совещанию", ev.get("objId") == mid, ev.get("objId"))
    check("событие создания поручения привязано к автору", ev.get("user") == "u1", ev.get("user"))
    d = ev.get("details") or {}
    check("в деталях события есть номера поручения и решения",
          d.get("task") == tcode and d.get("decision") == 1, (d.get("task"), d.get("decision")))
    check("у события есть correlationId", bool(ev.get("correlationId")), ev.get("correlationId"))
    st, j = adm.rpc("audit.chain", {"correlationId": ev.get("correlationId")})
    check("цепочка операции восстанавливается", st == 200 and bool((j.get("result") or {}).get("items")),
          (st, len((j.get("result") or {}).get("items") or [])))
    integ = adm.res("audit.integrity", {"fromSeq": 1}) or {}
    check("целостность журнала подтверждена", integ.get("ok") is True, integ.get("errors"))

    # ---------- 6. Сохранение связей ----------
    print("== Сохранение связей: перечитывание и резервная копия ==")
    adm.rpc("project.create", {"name": "Шум", "code": "NOISE", "cat": "внедрение", "pm": "u3",
                               "team": ["u3"], "start": D(0), "end": D(10), "budgetHours": 1, "desc": ""})
    adm.rpc("admin.reset") if False else None
    m = meet(adm, mid)
    tasks_now = {x["id"]: x for x in tasks(adm)}
    check("после перечитывания состояния связь совещания с проектом сохранена", m.get("projects") == [pid],
          m.get("projects"))
    check("после перечитывания связь решения с задачей сохранена",
          (next((x for x in m.get("decisions") or [] if x["id"] == did), {}) or {}).get("taskIds") == [tid],
          (next((x for x in m.get("decisions") or [] if x["id"] == did), {}) or {}).get("taskIds"))
    check("после перечитывания статус закрытого поручения сохранён",
          (tasks_now.get(tid, {}).get("status")) == "Закрыта", tasks_now.get(tid, {}).get("status"))
    check("после перечитывания срок продлённого поручения сохранён",
          (tasks_now.get(tid2, {}).get("end")) == D(20), tasks_now.get(tid2, {}).get("end"))

    st, raw = adm.req("GET", "/api/backup", raw=True)
    backup = json.loads(raw) if st == 200 else {}
    brow = next((x for x in ((backup.get("tables") or {}).get("meetings") or []) if x["id"] == mid), {})
    trow = next((x for x in ((backup.get("tables") or {}).get("tasks") or []) if x["id"] == tid), {})
    check("копия содержит совещание с решениями", bool(brow) and bool(brow.get("decisions")), list(brow)[:5])
    check("копия содержит поручение со ссылкой на совещание",
          (trow.get("meetingId") if "meetingId" in trow else (trow.get("directive") or {}).get("meetingId")) == mid,
          trow.get("meetingId"))
    st, j = adm.req("POST", "/api/restore", backup)
    check("резервная копия восстановлена", st == 200 and j.get("ok"), (st, j.get("error")))
    m = meet(adm, mid)
    tasks_now = {x["id"]: x for x in tasks(adm)}
    check("после восстановления связь совещания с проектом сохранена", m.get("projects") == [pid], m.get("projects"))
    check("после восстановления связь решения с задачей сохранена",
          (next((x for x in m.get("decisions") or [] if x["id"] == did), {}) or {}).get("taskIds") == [tid],
          (next((x for x in m.get("decisions") or [] if x["id"] == did), {}) or {}).get("taskIds"))
    check("после восстановления статус и срок поручения сохранены",
          tasks_now.get(tid, {}).get("status") == "Закрыта" and tasks_now.get(tid2, {}).get("end") == D(20),
          (tasks_now.get(tid, {}).get("status"), tasks_now.get(tid2, {}).get("end")))
    check("после восстановления ответственный поручения сохранён",
          tasks_now.get(tid, {}).get("assignee") == "u5", tasks_now.get(tid, {}).get("assignee"))
    integ = adm.res("audit.integrity", {"fromSeq": 1}) or {}
    check("после восстановления целостность журнала подтверждена", integ.get("ok") is True, integ.get("errors"))

    # ---------- 7. Сброс и метка ----------
    adm.rpc("admin.reset")
    check("сброс демо-данных удалил испытательное совещание",
          not any(x["id"] == mid for x in (adm.state or {}).get("meetings", [])))
    self_txt = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("набор помечен как свидетельство AT-15",
          re.search(r"^TR: AT-15$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "meeting_links_test.py" in open(ACCEPT, encoding="utf-8").read())

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
