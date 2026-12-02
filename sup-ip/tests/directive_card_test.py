#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП v1.18.0. Испытания MTG-13 «Реестр поручений» и MTG-14 «Карточка поручения»
(ТТ-2, спецификация M16 §16–17).
Запуск при работающем сервере:  python3 tests/directive_card_test.py --base http://127.0.0.1:8000

Проверяется:
 A. Реестр §16.2: полный состав столбцов (ID, номер, поручение, совещание, протокол, решение,
    ответственный, соисполнители, дата постановки, срок, состояние, прогресс, проверяющий, просрочка).
 B. Фильтры §16.3: мои, подразделения, по проекту, совещанию, ответственному, сроку, состоянию,
    просроченные, ожидающие проверки, возвращённые, закрытые.
 C. Состояния §16.4: десять состояний поверх задачи M02; просрочка — вычисляемый признак.
 D. Карточка §17.1–17.2: реквизиты и шесть вкладок.
 E. Фиксация исполнения §17.3: принятие, план, ход работ, комментарий, результат, направление
    на проверку, запрос переноса срока (с разрешением руководителя), препятствие.
 F. Подтверждение §17.4: обязательные результат/дата/комментарий/материалы; принимает, возвращает
    (с замечаниями), отклоняет, закрывает; разделение полномочий автора и проверяющего.
 G. Права, уведомления, журнал M15 и совместимость с приёмкой §2.11.
В начале и в конце испытаний восстанавливается эталонный набор (admin.reset).
Только стандартная библиотека Python.
TR: MTG-13, MTG-14
"""
import argparse, datetime, json, sys, urllib.request, urllib.error, http.cookiejar

BASE = "http://127.0.0.1:8000"
ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1; print("  ok  " + name)
    else: fail += 1; print("  FAIL " + name + ("  " + str(extra) if extra else ""))

def D(off):
    return (datetime.date.today() + datetime.timedelta(days=off)).isoformat()

class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.state = None
    def req(self, method, path, data=None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        r = urllib.request.Request(BASE + path, data=body, method=method,
                                   headers={"Content-Type": "application/json"} if body else {})
        try:
            resp = self.op.open(r, timeout=120)
            return resp.getcode(), json.loads(resp.read())
        except urllib.error.HTTPError as e:
            try: return e.code, json.loads(e.read())
            except Exception: return e.code, {}
    def login(self, login, password="demo"):
        c, j = self.req("POST", "/api/login", {"login": login, "password": password})
        self.state = j.get("state")
        return c, j
    def rpc(self, action, payload=None):
        c, j = self.req("POST", "/api/rpc", {"action": action, "payload": payload or {}})
        if j.get("state"): self.state = j["state"]
        elif c == 200 and self.state is not None:
            # Этап 3: операции чтения не возвращают полный снимок (PERF-01) —
            # клиент обновляет состояние отдельным запросом, как это делает Web UI.
            sc, sj = self.req("GET", "/api/state")
            if sc == 200 and sj.get("state"): self.state = sj["state"]
        return c, j
    def res(self, action, payload=None):
        return self.rpc(action, payload)[1].get("result")

def st_of(cl):
    cl.rpc("notif.list")
    return cl.state or {}

def row_of(cl, tid):
    return next((r for r in cl.res("directive.list", {})["rows"] if r["id"] == tid), {})

def card(cl, tid):
    return cl.res("directive.card", {"id": tid}) or {}

def notifs(cl, type_, obj_id):
    cl.rpc("notif.list")
    return [n for n in cl.state["notifications"] if n["type"] == type_ and n["obj_id"] == obj_id]

def events_of(cl):
    out = set()
    for e in st_of(cl).get("events", []):
        d = e.get("details") or {}
        if d.get("event"): out.add(d["event"])
        for k in d.get("events") or []: out.add(k)
    return out

STATUSES16 = ["Черновик", "Назначено", "Принято исполнителем", "В работе", "На проверке",
              "Возвращено на доработку", "Исполнено", "Закрыто", "Приостановлено", "Отменено"]
TABS17 = ["Основные сведения", "Исполнение", "Результаты", "Документы", "Проверка", "История"]

def new_directive(cl, mid, text, assignee="u5", due=None, **kw):
    c, j = cl.rpc("meeting.decision.add", {"id": mid, "text": text, "resp": assignee,
                                           "due": due or D(7), "createTask": True})
    d = (j.get("result") or {}).get("decisions", [{}])[-1]
    tid = (d.get("taskIds") or [None])[0]
    if kw and tid: cl.rpc("directive.update", dict(id=tid, **kw))
    return tid

def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")

    adm = Client(); c, j = adm.login("admin")
    check("вход администратора", c == 200 and j.get("ok"), c)
    c, j = adm.rpc("admin.reset")
    check("подготовка эталонного набора", c == 200 and j.get("ok"), j.get("error"))

    head = Client(); head.login("morozov")    # u2 — руководитель подразделения, председатель
    pm = Client(); pm.login("volkova")        # u3 — руководитель проектов, постановщик
    pm2 = Client(); pm2.login("lebedev")      # u4 — второй РП
    exe = Client(); exe.login("novikov")      # u5 — исполнитель
    co = Client(); co.login("kozlova")        # u6 — соисполнитель
    other = Client(); other.login("orlov")    # u7 — посторонний исполнитель
    obs = Client(); obs.login("zaytseva")     # u8 — наблюдатель

    print("== Подготовка: совещание и поручение (§17.1) ==")
    c, j = pm.rpc("meeting.create", {"title": "Испытания карточки поручения MTG-14", "type": "Оперативное",
                                     "date": D(0), "time": "10:00", "chair": "u2", "secretary": "u4",
                                     "attendees": ["u5", "u6", "u7"], "projects": ["p1"]})
    mid = (j.get("result") or {}).get("id")
    check("совещание создано постановщиком", c == 200 and mid, j.get("error"))
    pm.rpc("meeting.agenda.add", {"id": mid, "title": "Ход работ по этапу", "reporter": "u5"})
    tid = new_directive(pm, mid, "Подготовить комплект отчётности по этапу", "u5", D(7))
    check("поручение создано из решения", bool(tid))
    c, j = adm.rpc("directive.update", {"id": tid, "coassignees": ["u6"], "checker": "u2",
                                        "expected": "Комплект отчётности в составе 4 документов, подписанный РП",
                                        "criteria": "Отчётность согласована с испытательной группой",
                                        "priority": "Критический", "requireDocs": True, "separate": True})
    check("реквизиты карточки §17.1 сохранены", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("ожидаемый результат сохранён", r.get("expected", "").startswith("Комплект отчётности"), r.get("expected"))
    check("проверяющий назначен", r.get("checker") == "u2", r.get("checker"))
    check("приоритет сохранён", r.get("priority") == "Критический", r.get("priority"))
    check("критерии исполнения сохранены", "испытательной группой" in r.get("criteria", ""))
    check("обязательность подтверждающих материалов включена", r.get("requireDocs") is True)
    check("разделение полномочий включено", r.get("separate") is True)
    c, j = adm.rpc("directive.update", {"id": tid, "checker": "u3"})
    check("автор поручения не назначается проверяющим (§17.4)", c == 400, c)
    c, j = adm.rpc("directive.update", {"id": tid, "checker": "u999"})
    check("несуществующий проверяющий отклоняется", c == 400, c)
    c, j = adm.rpc("directive.update", {"id": tid, "priority": "Небывалый"})
    check("недопустимый приоритет отклоняется", c == 400, c)

    print("== A. Реестр поручений §16.2: состав столбцов ==")
    reg = adm.res("directive.list", {})
    check("реестр доступен", isinstance(reg, dict) and "rows" in reg)
    cols = ["id", "code", "title", "meetingId", "protocolV", "decisionN", "assignee", "coassignees",
            "postedDate", "due", "status", "progress", "checker", "overdueDays"]
    check("все 14 столбцов §16.2 присутствуют", all(k in r for k in cols), [k for k in cols if k not in r])
    check("идентификатор и номер поручения", r["id"] == tid and r["code"].startswith("З-"), r.get("code"))
    check("совещание-источник указано", r["meetingId"] == mid and r["meetingCode"].startswith("СОВ-"))
    check("протокол и решение доступны", "protocolV" in r and r["decisionN"] == 1)
    check("ответственный и соисполнители", r["assignee"] == "u5" and r["coassignees"] == ["u6"])
    check("дата постановки зафиксирована", r["postedDate"] == D(0), r["postedDate"])
    check("срок исполнения", r["due"] == D(7), r["due"])
    check("прогресс выполнения", r["progress"] == 0, r["progress"])
    check("проверяющий в реестре", r["checker"] == "u2")
    check("просрочка — вычисляемое поле", r["overdue"] is False and r["overdueDays"] == 0)
    check("подразделение ответственного доступно для фильтра", r["assigneeDept"] == "Конструкторская группа", r.get("assigneeDept"))

    print("== C. Состояния §16.4 ==")
    check("перечень из 10 состояний", reg["statuses"] == STATUSES16, reg["statuses"])
    check("сводка по 10 состояниям", len(reg["byStatus"]) == 10, len(reg["byStatus"]))
    check("просрочка не входит в перечень состояний", "Просрочено" not in reg["statuses"])
    check("исходное состояние «Назначено»", r["status"] == "Назначено", r["status"])
    check("состояние задачи M02 remains единым владельцем", r["taskStatus"] == "Готова к выполнению", r["taskStatus"])

    print("== D. Карточка поручения §17.2: шесть вкладок ==")
    cd = card(exe, tid)
    check("карточка открывается исполнителю", bool(cd) and cd.get("id") == tid)
    check("шесть вкладок §17.2", [t["name"] for t in cd["tabs"]] == TABS17, [t["name"] for t in cd["tabs"]])
    main_t = cd["main"]
    fields17 = ["id", "code", "title", "decisionId", "meetingId", "protocolV", "postedDate", "due",
                "assignee", "coassignees", "checker", "priority", "criteria", "expected", "status", "comment"]
    check("вкладка «Основные сведения»: все поля §17.1", all(k in main_t for k in fields17),
          [k for k in fields17 if k not in main_t])
    check("основание — ссылка на решение", main_t["decisionId"] and main_t["decisionN"] == 1)
    check("ссылка на совещание и протокол", main_t["meetingId"] == mid and "protocolV" in main_t)
    check("перечень приоритетов доступен", main_t["priorities"] == ["Критический", "Высокий", "Средний", "Низкий"])
    check("вкладка «Исполнение» пуста до начала работ", cd["exec"]["plan"] == [] and cd["exec"]["worklog"] == [])
    check("вкладка «Результаты» содержит ожидаемый результат", cd["results"]["expected"] == main_t["expected"])
    check("вкладка «Документы»: материалы обязательны", cd["docs"]["required"] is True)
    check("вкладка «Проверка»: проверяющий и разделение полномочий",
          cd["review"]["checker"] == "u2" and cd["review"]["separate"] is True)
    check("вкладка «История»: постановка поручения", any(x["kind"] == "posted" for x in cd["history"]["items"]))
    check("права исполнителя в карточке", cd["rights"]["isExec"] is True and cd["rights"]["exec"] is True)
    check("исполнитель не проверяющий", cd["rights"]["review"] is False)
    c, j = obs.rpc("directive.card", {"id": tid})
    check("наблюдатель видит карточку (просмотр)", c == 200, c)
    check("наблюдатель не фиксирует исполнение", (j.get("result") or {}).get("rights", {}).get("exec") is False)

    print("== E. Фиксация исполнения §17.3 ==")
    c, j = other.rpc("directive.take", {"id": tid})
    check("посторонний исполнитель не принимает поручение (403)", c == 403, c)
    c, j = exe.rpc("directive.take", {"id": tid})
    check("исполнитель принимает поручение", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("состояние «Принято исполнителем» (§16.4)", r["status"] == "Принято исполнителем", r["status"])
    check("отметка о принятии сохранена", (r["taken"] or {}).get("by") == "u5")
    c, j = exe.rpc("directive.take", {"id": tid})
    check("повторное принятие отклоняется", c == 400, c)
    check("постановщик уведомлён о принятии", len(notifs(pm, "directive.taken", tid)) >= 1)

    steps = [{"title": "Собрать протоколы измерений", "due": D(2)},
             {"title": "Свести отчёт по этапу", "due": D(4)},
             {"title": "Согласовать с РП", "due": D(6), "done": True}]
    c, j = exe.rpc("directive.plan", {"id": tid, "steps": steps})
    check("план выполнения сохранён", c == 200, j.get("error"))
    cd = card(exe, tid)
    check("план из трёх шагов", len(cd["exec"]["plan"]) == 3, cd["exec"]["plan"])
    check("шаг плана со сроком и отметкой", cd["exec"]["plan"][0]["due"] == D(2) and cd["exec"]["plan"][2]["done"] is True)
    check("счётчики плана в реестре", row_of(adm, tid)["planTotal"] == 3 and row_of(adm, tid)["planDone"] == 1)
    c, j = exe.rpc("directive.plan", {"id": tid, "steps": [{"title": ""}]})
    check("шаг плана без формулировки отклоняется", c == 400, c)
    c, j = exe.rpc("directive.plan", {"id": tid, "steps": [{"title": "Шаг", "due": "32.13.2026"}]})
    check("некорректная дата шага отклоняется", c == 400, c)
    c, j = exe.rpc("directive.plan", {"id": tid, "steps": [{"title": "Ш%d" % i} for i in range(21)]})
    check("более 20 шагов плана отклоняется", c == 400, c)
    c, j = other.rpc("directive.plan", {"id": tid, "steps": steps})
    check("посторонний не меняет план (403)", c == 403, c)

    c, j = exe.rpc("directive.worklog", {"id": tid, "text": "Собраны протоколы измерений по 3 стендам", "progress": 35})
    check("ход работ зафиксирован", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("процент выполнения обновлён", r["progress"] == 35, r["progress"])
    check("состояние «В работе» после начала работ", r["status"] == "В работе", r["status"])
    check("запись хода работ в карточке", len(card(exe, tid)["exec"]["worklog"]) == 1)
    c, j = exe.rpc("directive.worklog", {"id": tid, "text": "  "})
    check("пустое сообщение о ходе работ отклоняется", c == 400, c)
    c, j = exe.rpc("directive.worklog", {"id": tid, "text": "Ход", "progress": 120})
    check("процент вне 0…100 отклоняется", c == 400, c)

    c, j = co.rpc("directive.comment", {"id": tid, "text": "Расчётная часть будет готова завтра"})
    check("соисполнитель добавляет комментарий", c == 200, j.get("error"))
    check("комментарий в карточке", len(card(exe, tid)["exec"]["comments"]) == 1)
    check("уведомление о комментарии", len(notifs(exe, "directive.comment", tid)) >= 1)
    c, j = other.rpc("directive.comment", {"id": tid, "text": "Чужой комментарий"})
    check("посторонний не комментирует (403)", c == 403, c)

    c, j = exe.rpc("directive.obstacle", {"id": tid, "text": "Не получены данные лаборатории по стенду №2"})
    check("препятствие зарегистрировано", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("препятствие видно в реестре", (r["obstacle"] or {}).get("text", "").startswith("Не получены"))
    check("задача заблокирована, состояние «В работе» (§16.4)", r["taskStatus"] == "Заблокирована" and r["status"] == "В работе")
    check("председатель уведомлён о препятствии", len(notifs(head, "directive.obstacle", tid)) >= 1)
    c, j = exe.rpc("directive.obstacle", {"id": tid, "text": "Повторное препятствие"})
    check("повторное препятствие без снятия отклоняется", c == 400, c)
    c, j = exe.rpc("directive.obstacle", {"id": tid, "clear": True})
    check("препятствие снято", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("после снятия препятствия поручение в работе", r["obstacle"] is None and r["taskStatus"] == "В работе")
    c, j = exe.rpc("directive.obstacle", {"id": tid, "clear": True})
    check("снятие отсутствующего препятствия отклоняется", c == 400, c)

    print("== F. Направление на проверку §17.4: обязательные сведения ==")
    c, j = exe.rpc("directive.submit", {"id": tid})
    check("без результата/даты/комментария/материалов не направляется", c == 400, c)
    check("сообщение перечисляет недостающие сведения",
          all(w in (j.get("error") or {}).get("message", "") for w in ("результат", "дата исполнения", "комментарий")),
          j.get("error"))
    c, j = exe.rpc("directive.result", {"id": tid, "result": "Комплект отчётности подготовлен", "factDate": D(0)})
    check("результат зафиксирован", c == 200, j.get("error"))
    c, j = exe.rpc("directive.submit", {"id": tid})
    check("без комментария и материалов не направляется", c == 400, c)
    c, j = exe.rpc("directive.result", {"id": tid, "comment": "Отчётность передана РП, замечаний нет"})
    check("комментарий к результату сохранён", c == 200, j.get("error"))
    c, j = exe.rpc("directive.submit", {"id": tid})
    check("при обязательных материалах без документов не направляется", c == 400 and
          "материалы" in (j.get("error") or {}).get("message", ""), j.get("error"))
    c, j = exe.rpc("directive.result", {"id": tid, "factDate": D(3)})
    check("дата исполнения в будущем отклоняется", c == 400, c)
    doc_id = st_of(adm)["docs"][0]["id"]
    c, j = exe.rpc("directive.attach", {"id": tid, "docId": doc_id})
    check("подтверждающий документ приложен", c == 200, j.get("error"))
    check("документ виден на вкладке «Документы»", len(card(exe, tid)["docs"]["items"]) == 1)
    c, j = other.rpc("directive.submit", {"id": tid})
    check("посторонний не направляет на проверку (403)", c == 403, c)
    c, j = exe.rpc("directive.submit", {"id": tid})
    check("поручение направлено на проверку", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("состояние «На проверке» (§16.4)", r["status"] == "На проверке", r["status"])
    check("прогресс 90 при направлении на проверку", r["progress"] == 90, r["progress"])
    check("запись о направлении сохранена", len(r["submissions"]) == 1)
    check("проверяющий уведомлён", len(notifs(head, "directive.submitted", tid)) >= 1)
    c, j = exe.rpc("directive.submit", {"id": tid})
    check("повторное направление отклоняется", c == 400, c)

    print("== F. Проверка результата §17.4 ==")
    c, j = exe.rpc("directive.review", {"id": tid, "verdict": "Принято"})
    check("исполнитель не проверяет собственный результат (403)", c == 403, c)
    c, j = pm.rpc("directive.review", {"id": tid, "verdict": "Принято"})
    check("автор поручения не независимый проверяющий (403, §17.4)", c == 403, c)
    c, j = head.rpc("directive.review", {"id": tid, "verdict": "Непонятно"})
    check("недопустимое решение проверки отклоняется", c == 400, c)
    c, j = head.rpc("directive.review", {"id": tid, "verdict": "На доработку"})
    check("возврат без замечаний отклоняется (§17.4)", c == 400, c)
    c, j = head.rpc("directive.review", {"id": tid, "verdict": "Отклонено"})
    check("отклонение без замечаний отклоняется", c == 400, c)
    c, j = head.rpc("directive.review", {"id": tid, "verdict": "На доработку", "comment": "Нет протокола поверки стенда №2"})
    check("возврат на доработку с замечаниями", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("состояние «Возвращено на доработку» (§16.4)", r["status"] == "Возвращено на доработку", r["status"])
    check("замечания сохранены в проверке", (r["acceptance"] or {}).get("comment", "").startswith("Нет протокола"))
    check("дата факта сброшена при возврате", r["factDate"] is None)
    check("исполнитель уведомлён о возврате", len(notifs(exe, "directive.rework", tid)) >= 1)
    exe.rpc("directive.worklog", {"id": tid, "text": "Протокол поверки получен и приложен", "progress": 70})
    c, j = exe.rpc("directive.submit", {"id": tid})
    check("после возврата требуется заново указать дату исполнения", c == 400, c)
    exe.rpc("directive.result", {"id": tid, "factDate": D(0)})
    exe.rpc("directive.submit", {"id": tid})
    c, j = head.rpc("directive.review", {"id": tid, "verdict": "Отклонено", "comment": "Результат не соответствует критериям: нет подписи РП"})
    check("отклонение результата с замечаниями", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("после отклонения поручение возвращено в работу", r["status"] == "В работе", r["status"])
    check("отклонение зафиксировано в карточке", (r["rejected"] or {}).get("verdict") == "Отклонено")
    check("исполнитель уведомлён об отклонении", len(notifs(exe, "directive.rejected", tid)) >= 1)
    exe.rpc("directive.result", {"id": tid, "result": "Комплект отчётности подписан РП", "factDate": D(0)})
    exe.rpc("directive.submit", {"id": tid})
    check("повторное направление после отклонения", row_of(adm, tid)["status"] == "На проверке")
    c, j = head.rpc("directive.close", {"id": tid})
    check("закрытие до принятия результата отклоняется", c == 400, c)
    c, j = head.rpc("directive.review", {"id": tid, "verdict": "Принято", "comment": "Комплект соответствует критериям"})
    check("проверяющий принимает результат", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("состояние «Исполнено» (§16.4)", r["status"] == "Исполнено", r["status"])
    check("задача M02 переведена в «Принята»", r["taskStatus"] == "Принята" and r["progress"] == 100)
    check("дата фактического исполнения зафиксирована", r["factDate"] == D(0), r["factDate"])
    check("история проверок накапливается", len(r["reviews"]) == 3, len(r["reviews"]))
    check("исполнитель и соисполнитель уведомлены о приёмке",
          len(notifs(exe, "directive.accepted", tid)) >= 1 and len(notifs(co, "directive.accepted", tid)) >= 1)
    c, j = exe.rpc("directive.close", {"id": tid})
    check("исполнитель не закрывает поручение (403)", c == 403, c)
    c, j = head.rpc("directive.close", {"id": tid, "comment": "Поручение закрыто, документы переданы в дело"})
    check("проверяющий закрывает поручение", c == 200, j.get("error"))
    r = row_of(adm, tid)
    check("состояние «Закрыто» (§16.4)", r["status"] == "Закрыто", r["status"])
    check("отметка о закрытии сохранена", (r["closed"] or {}).get("by") == "u2")
    check("задача M02 закрыта", r["taskStatus"] == "Закрыта")
    check("уведомление о закрытии", len(notifs(exe, "directive.closed", tid)) >= 1)
    c, j = head.rpc("directive.close", {"id": tid})
    check("повторное закрытие отклоняется", c == 400, c)
    c, j = exe.rpc("directive.worklog", {"id": tid, "text": "Работа после закрытия"})
    check("фиксация исполнения закрытого поручения недоступна", c == 400, c)
    evs = events_of(adm)
    for need in ("MEETING_DIRECTIVE_TAKEN", "MEETING_DIRECTIVE_PLAN", "MEETING_DIRECTIVE_PROGRESS",
                 "MEETING_DIRECTIVE_RESULT", "MEETING_DIRECTIVE_SUBMITTED", "MEETING_DIRECTIVE_ACCEPTED",
                 "MEETING_DIRECTIVE_REWORK", "MEETING_DIRECTIVE_REJECTED", "MEETING_DIRECTIVE_CLOSED",
                 "MEETING_DIRECTIVE_OBSTACLE"):
        check("событие журнала: %s" % need, need in evs)
    check("закрытие поручения даёт событие MEETING_TASK_COMPLETED (§2.13)", "MEETING_TASK_COMPLETED" in evs)

    print("== E. Перенос срока с разрешения руководителя (§17.3) ==")
    tid2 = new_directive(pm, mid, "Передать исходные данные в лабораторию", "u5", D(3))
    adm.rpc("directive.update", {"id": tid2, "checker": "u2", "separate": True})
    c, j = exe.rpc("directive.extend", {"id": tid2, "due": D(12), "reason": "Прямое продление исполнителем"})
    check("прямое продление срока исполнителем недоступно", c in (400, 403), c)
    c, j = exe.rpc("directive.reschedule.request", {"id": tid2, "due": D(12)})
    check("запрос переноса без основания отклоняется", c == 400, c)
    c, j = exe.rpc("directive.reschedule.request", {"id": tid2, "due": D(1), "reason": "Раньше текущего срока"})
    check("перенос на более ранний срок отклоняется", c == 400, c)
    c, j = exe.rpc("directive.reschedule.request", {"id": tid2, "due": D(12), "reason": "Лаборатория задерживает исходные данные"})
    check("запрос переноса направлен", c == 200, j.get("error"))
    r = row_of(adm, tid2)
    check("срок НЕ изменён до разрешения", r["due"] == D(3), r["due"])
    check("запрос на рассмотрении", r["pendingReschedule"] == 1 and r["reschedule"][0]["state"] == "На рассмотрении")
    check("руководитель уведомлён о запросе", len(notifs(head, "directive.resched.request", tid2)) >= 1)
    c, j = exe.rpc("directive.reschedule.request", {"id": tid2, "due": D(15), "reason": "Повторный запрос"})
    check("второй запрос при нерассмотренном отклоняется", c == 400, c)
    rq = r["reschedule"][0]["id"]
    c, j = exe.rpc("directive.reschedule.decide", {"id": tid2, "requestId": rq, "approve": True})
    check("исполнитель не разрешает перенос (403)", c == 403, c)
    c, j = co.rpc("directive.reschedule.decide", {"id": tid2, "requestId": rq, "approve": True})
    check("соисполнитель не разрешает перенос (403)", c == 403, c)
    c, j = head.rpc("directive.reschedule.decide", {"id": tid2, "requestId": "нет-такого", "approve": True})
    check("несуществующий запрос отклоняется", c == 400, c)
    c, j = head.rpc("directive.reschedule.decide", {"id": tid2, "requestId": rq, "approve": True})
    check("руководитель разрешает перенос", c == 200, j.get("error"))
    r = row_of(adm, tid2)
    check("срок изменён после разрешения", r["due"] == D(12), r["due"])
    check("первоначальный срок сохранён (§17.3)", r["originalDue"] == D(3), r["originalDue"])
    check("перенос записан в историю сроков",
          any(h["from"] == D(3) and h["to"] == D(12) for h in r["dueHistory"]), r["dueHistory"])
    check("история хранит инициатора запроса", r["dueHistory"][-1].get("requestedBy") == "u5")
    check("запрос помечен разрешённым", r["reschedule"][0]["state"] == "Разрешено")
    check("исполнитель уведомлён о разрешении", len(notifs(exe, "directive.resched.approved", tid2)) >= 1)
    c, j = head.rpc("directive.reschedule.decide", {"id": tid2, "requestId": rq, "approve": True})
    check("повторное рассмотрение запроса отклоняется", c == 400, c)
    exe.rpc("directive.reschedule.request", {"id": tid2, "due": D(20), "reason": "Дополнительная задержка"})
    rq2 = row_of(adm, tid2)["reschedule"][-1]["id"]
    c, j = head.rpc("directive.reschedule.decide", {"id": tid2, "requestId": rq2, "approve": False})
    check("отказ в переносе без комментария отклоняется", c == 400, c)
    c, j = head.rpc("directive.reschedule.decide", {"id": tid2, "requestId": rq2, "approve": False,
                                                    "comment": "Срок критичен для этапа, перенос невозможен"})
    check("руководитель отказывает в переносе", c == 200, j.get("error"))
    r = row_of(adm, tid2)
    check("при отказе срок не изменился", r["due"] == D(12), r["due"])
    check("отказ зафиксирован с комментарием", r["reschedule"][-1]["state"] == "Отклонено")
    check("исполнитель уведомлён об отказе", len(notifs(exe, "directive.resched.rejected", tid2)) >= 1)
    check("перенос срока отражён в журнале", "MEETING_DIRECTIVE_RESCHEDULE_APPROVED" in events_of(adm) and
          "MEETING_DIRECTIVE_RESCHEDULE_REJECTED" in events_of(adm))

    print("== Приостановка, возобновление, отмена (§16.4) ==")
    c, j = exe.rpc("directive.pause", {"id": tid2})
    check("приостановка без основания отклоняется", c == 400, c)
    c, j = exe.rpc("directive.pause", {"id": tid2, "reason": "Ожидание решения технического совета"})
    check("поручение приостановлено", c == 200, j.get("error"))
    check("состояние «Приостановлено»", row_of(adm, tid2)["status"] == "Приостановлено")
    c, j = exe.rpc("directive.pause", {"id": tid2, "reason": "Повторно"})
    check("повторная приостановка отклоняется", c == 400, c)
    c, j = exe.rpc("directive.resume", {"id": tid2})
    check("поручение возобновлено", c == 200, j.get("error"))
    check("состояние «В работе» после возобновления", row_of(adm, tid2)["status"] == "В работе")
    c, j = exe.rpc("directive.resume", {"id": tid2})
    check("возобновление неприостановленного отклоняется", c == 400, c)
    tid3 = new_directive(pm, mid, "Уточнить перечень оборудования", "u6", D(5))
    c, j = other.rpc("directive.cancel", {"id": tid3, "reason": "Чужая отмена"})
    check("посторонний не отменяет поручение (403)", c == 403, c)
    c, j = pm.rpc("directive.cancel", {"id": tid3})
    check("отмена без основания отклоняется", c == 400, c)
    c, j = pm.rpc("directive.cancel", {"id": tid3, "reason": "Решение утратило актуальность"})
    check("постановщик отменяет поручение", c == 200, j.get("error"))
    check("состояние «Отменено» (§16.4)", row_of(adm, tid3)["status"] == "Отменено")
    check("исполнитель уведомлён об отмене", len(notifs(co, "directive.cancelled", tid3)) >= 1)

    print("== Просрочка — вычисляемый признак (§16.4) ==")
    tid4 = new_directive(pm, mid, "Поручение с истёкшим сроком", "u7", D(-4))
    r = row_of(adm, tid4)
    check("просрочка вычислена", r["overdue"] is True and r["overdueDays"] >= 4, r["overdueDays"])
    check("состояние не подменяется просрочкой", r["status"] == "Назначено", r["status"])
    check("реестр: фильтр «просроченные»", all(x["overdueDays"] > 0 for x in adm.res("directive.list", {"view": "overdue"})["rows"]))
    check("просроченное поручение попадает в фильтр", tid4 in [x["id"] for x in adm.res("directive.list", {"view": "overdue"})["rows"]])

    print("== B. Фильтры реестра §16.3 ==")
    views = [v["id"] for v in reg["views"]]
    check("представления реестра объявлены", set(["all", "mine", "dept", "overdue", "review", "returned", "closed"]) <= set(views), views)
    mine = exe.res("directive.list", {"view": "mine"})["rows"]
    check("«мои поручения» — только свои", all(x["assignee"] == "u5" or "u5" in x["coassignees"] or
                                              x["checker"] == "u5" for x in mine), [x["code"] for x in mine])
    check("«мои поручения» содержат поручение исполнителя", tid in [x["id"] for x in mine])
    check("«мои поручения» не содержат чужие", tid3 not in [x["id"] for x in mine])
    dept = exe.res("directive.list", {"view": "dept"})["rows"]
    check("«поручения подразделения» — своё подразделение",
          all(x["assigneeDept"] == "Конструкторская группа" for x in dept), [x["assigneeDept"] for x in dept])
    dept2 = adm.res("directive.list", {"view": "dept", "dept": "Расчётная группа"})["rows"]
    check("фильтр по конкретному подразделению", all(x["assigneeDept"] == "Расчётная группа" for x in dept2))
    check("фильтр по проекту", all(x["projectId"] == "p1" for x in adm.res("directive.list", {"projectId": "p1"})["rows"]))
    bym = adm.res("directive.list", {"meetingId": mid})["rows"]
    check("фильтр по совещанию", all(x["meetingId"] == mid for x in bym) and len(bym) >= 4, len(bym))
    check("фильтр по ответственному", all(x["assignee"] == "u6" or "u6" in x["coassignees"]
                                          for x in adm.res("directive.list", {"assignee": "u6"})["rows"]))
    check("фильтр по проверяющему", all(x["checker"] == "u2" or x["controller"] == "u2"
                                        for x in adm.res("directive.list", {"checker": "u2"})["rows"]))
    check("фильтр по сроку (от)", all((x["due"] or "") >= D(5) for x in adm.res("directive.list", {"from": D(5)})["rows"]))
    check("фильтр по сроку (до)", all((x["due"] or "") <= D(5) for x in adm.res("directive.list", {"to": D(5)})["rows"]))
    check("фильтр по дате постановки", all(x["postedDate"] == D(0) for x in adm.res("directive.list", {"postedFrom": D(0), "postedTo": D(0)})["rows"]))
    check("фильтр по приоритету", all(x["priority"] == "Критический" for x in adm.res("directive.list", {"priority": "Критический"})["rows"]))
    check("фильтр «ожидающие проверки»", all(x["status"] in ("На проверке", "Исполнено")
                                             for x in adm.res("directive.list", {"view": "review"})["rows"]))
    check("фильтр «возвращённые»", all(x["status"] == "Возвращено на доработку"
                                       for x in adm.res("directive.list", {"view": "returned"})["rows"]))
    closed = adm.res("directive.list", {"view": "closed"})["rows"]
    check("фильтр «закрытые»", all(x["status"] in ("Закрыто", "Исполнено") for x in closed))
    check("закрытое поручение попадает в фильтр", tid in [x["id"] for x in closed])
    check("фильтр «в исполнении» исключает завершённые",
          all(x["status"] not in ("Исполнено", "Закрыто", "Отменено") for x in adm.res("directive.list", {"view": "active"})["rows"]))
    check("поиск по формулировке", all("лабораторию" in x["title"].lower() or "лабораторию" in x["decisionText"].lower()
                                       for x in adm.res("directive.list", {"q": "лабораторию"})["rows"]))
    c, j = adm.rpc("directive.list", {"view": "несуществующее"})
    check("неизвестное представление отклоняется", c == 400, c)
    c, j = adm.rpc("directive.list", {"status": "Несуществующее"})
    check("неизвестное состояние отклоняется", c == 400, c)
    legacy = adm.res("directive.list", {"status": "Выполнено"})["rows"]
    check("прежнее наименование состояния принимается (совместимость)", all(x["status"] == "Исполнено" for x in legacy))
    overdue_legacy = adm.res("directive.list", {"status": "Просрочено"})["rows"]
    check("«Просрочено» трактуется как признак, а не состояние", all(x["overdueDays"] > 0 for x in overdue_legacy))

    print("== Синхронизация с задачей M02 и совместимость приёмки §2.11 ==")
    tid5 = new_directive(pm, mid, "Совместимость: приёмка руководителем", "u5", D(6))
    adm.rpc("directive.update", {"id": tid5, "checker": "u2"})
    exe.rpc("task.status", {"id": tid5, "to": "В работе"})
    check("состояние следует за задачей M02", row_of(adm, tid5)["status"] == "В работе")
    exe.rpc("task.status", {"id": tid5, "to": "На проверке", "result": "Работа выполнена"})
    check("«На проверке» из задачи M02", row_of(adm, tid5)["status"] == "На проверке")
    c, j = head.rpc("directive.accept", {"id": tid5, "verdict": "Принято", "comment": "Принято руководителем"})
    check("совместимая приёмка руководителем работает", c == 200, j.get("error"))
    r = row_of(adm, tid5)
    check("приёмка закрывает поручение", r["status"] == "Закрыто" and r["taskStatus"] == "Закрыта")
    check("приёмка сохранена как проверка", (r["acceptance"] or {}).get("verdict") == "Принято")
    tid6 = new_directive(pm, mid, "Черновик поручения без исполнителя", "u5", D(6))
    adm.rpc("directive.update", {"id": tid6, "assignee": None})
    check("поручение без исполнителя — «Черновик» (§16.4)", row_of(adm, tid6)["status"] == "Черновик")
    c, j = exe.rpc("directive.take", {"id": tid6})
    check("принять неназначенное поручение нельзя", c in (400, 403), c)

    print("== Права просмотра реестра ==")
    c, j = obs.rpc("directive.list", {})
    check("наблюдатель видит реестр", c == 200, c)
    c, j = obs.rpc("directive.review", {"id": tid2, "verdict": "Принято"})
    check("наблюдатель не проверяет результат (403)", c == 403, c)
    c, j = obs.rpc("directive.reschedule.decide", {"id": tid2, "requestId": rq, "approve": True})
    check("наблюдатель не разрешает перенос (403)", c == 403, c)

    print("== Сброс демо-данных ==")
    c, j = adm.rpc("admin.reset")
    check("сброс выполнен", c == 200 and j.get("ok"), j.get("error"))
    check("испытательное совещание удалено",
          all(m["title"] != "Испытания карточки поручения MTG-14" for m in st_of(adm)["meetings"]))

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0

if __name__ == "__main__":
    sys.exit(main())
