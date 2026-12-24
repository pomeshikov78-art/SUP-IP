#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Сквозной сценарий «трудозатраты → контроль отклонений» с ролями и историей (критерий AT-12).

Сценарий проходит весь путь одним потоком, как в реальной работе подразделения:

1. Руководитель проекта (pm) создаёт проект с бюджетом 8 ч, задачу исполнителю с планом 12 ч
   и контрольную точку с критерием достижения, ответственным и проверяющим.
2. Исполнитель (exec) списывает часы (черновик), отправляет их на согласование. Ограничения
   проверяются здесь же: часы в одной записи ≤ 12, дата не в будущем, посторонний исполнитель
   не списывает на чужую задачу, отправленную запись нельзя править, наблюдатель без прав M06.
3. Руководитель утверждает записи. Разделение обязанностей: свои трудозатраты утвердить нельзя
   (SELF_APPROVAL), исполнитель не имеет права утверждения.
4. Факт (9 ч утверждённых при плане 12 ч и бюджете проекта 8 ч) виден в план/факте M06,
   а перерасход бюджета автоматически становится отклонением M07 (dev.detect), причём повторное
   выявление не создаёт дубль.
5. Отклонение обрабатывается по процедуре M07: корректирующее мероприятие с ответственным →
   отчёт о выполнении → проверка не исполнителем (SELF_CHECK запрещён) → устранение → закрытие →
   повторное открытие с основанием → закрытие.
6. Контрольная точка M07: критерий подтверждается только со свидетельством, результат
   представляет ответственный, достижение подтверждает назначенный проверяющий.
7. История и события: история записи трудозатрат, история отклонения и контрольной точки
   содержит все переходы; события M06/M07 регистрируются в журнале M15, целостность журнала
   подтверждена; панель и отчёты M07 показывают итог сценария.

Свидетельство критерия AT-12.
TR: AT-12

Запуск при работающем сервере: python3 tests/flow_m06_m07_test.py [--base URL]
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
        self.user = {}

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
        me = (self.state or {}).get("me")
        self.user = {"id": me} if isinstance(me, str) else (me or {})
        return c, j

    def rpc(self, action, payload=None):
        c, j = self.req("POST", "/api/rpc", {"action": action, "payload": payload or {}})
        if j.get("state"):
            self.state = j["state"]
        return c, j

    def ok(self, action, **payload):
        c, j = self.rpc(action, payload)
        assert c == 200 and j.get("ok"), (action, c, j.get("error"))
        return j.get("result")

    def err(self, action, **payload):
        c, j = self.rpc(action, payload)
        return c, ((j.get("error") or {}).get("code") or ""), j


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("== Сквозной сценарий M06 → M07 с ролями и историей (AT-12) ==")
    adm = Client(base)
    st, _ = adm.login("admin")
    check("вход администратора", st == 200, st)
    adm.ok("admin.reset")

    pm = Client(base)                       # u3, руководитель проектов — права time/approve и control/edit
    ex = Client(base)                       # u5, инженер-конструктор — исполнитель
    guest = Client(base)                    # u6, исполнитель вне проекта
    obs = Client(base)                      # u8, специалист по качеству — наблюдатель
    for cl, lg in ((pm, "volkova"), (ex, "novikov"), (guest, "kozlova"), (obs, "zaytseva")):
        c, _ = cl.login(lg)
        check("вход %s" % lg, c == 200, c)
    PM, EX, GUEST, OBS = pm.user["id"], ex.user["id"], guest.user["id"], obs.user["id"]

    # ---------- 1. Подготовка: проект, задача, контрольная точка ----------
    print("== Подготовка: проект, задача, контрольная точка ==")
    pr = pm.ok("project.create", name="Сквозной M06/M07", code="FLOW-01", cat="внедрение",
               pm=PM, team=[PM, EX, OBS], start=D(-10), end=D(20), budgetHours=8,
               desc="Сквозной сценарий трудозатрат и контроля")
    PID = pr["id"]
    check("проект создан с бюджетом 8 ч", pr.get("budgetHours") == 8, pr.get("budgetHours"))
    task = pm.ok("task.create", projectId=PID, title="Разработка технического предложения",
                 assignee=EX, start=D(-8), end=D(-1), planHours=12, priority="Высокий")
    TASK = task["id"]
    check("задача исполнителя создана с планом 12 ч", task.get("planHours") == 12, task.get("planHours"))
    own_task = pm.ok("task.create", projectId=PID, title="Согласование бюджета проекта",
                     assignee=PM, start=D(-6), end=D(-2), planHours=4, priority="Средний")
    cp = pm.ok("cp.save", name="Готовность технического предложения", projectId=PID,
               kind="Контрольная точка", planDate=D(-1), responsible=EX, checker=PM,
               criteria=[{"title": "Техническое предложение согласовано с заказчиком"}])
    CP = cp["id"]
    check("контрольная точка создана с ответственным и проверяющим",
          cp.get("responsible") == EX and cp.get("checker") == PM, (cp.get("responsible"), cp.get("checker")))
    st, code, _ = pm.err("cp.save", name="Самопроверка", projectId=PID, kind="Контрольная точка",
                         planDate=D(1), responsible=EX, checker=EX,
                         criteria=[{"title": "Критерий"}])
    check("ответственный и проверяющий не могут совпадать (SELF_CHECK)", st == 400, (st, code))

    # ---------- 2. Исполнитель списывает часы ----------
    print("== Исполнитель: списание и отправка на согласование ==")
    e1 = ex.ok("time.create", date=D(-3), hours=3, taskId=TASK, act="Разработка", comment="Проект ТП")
    e2 = ex.ok("time.create", date=D(-2), hours=6, taskId=TASK, act="Разработка", comment="Расчёты")
    check("исполнитель списывает 3 ч — черновик", e1.get("status") == "Черновик", e1.get("status"))
    check("исполнитель списывает 6 ч вторым днём", e2.get("status") == "Черновик" and e2["hours"] == 6)
    st, code, _ = ex.err("time.create", date=D(-1), hours=13, taskId=TASK, act="Разработка")
    check("часы свыше 12 в одной записи отклонены", st == 400, (st, code))
    st, code, _ = ex.err("time.create", date=D(3), hours=2, taskId=TASK, act="Разработка")
    check("списание на будущую дату отклонено", st == 400, (st, code))
    st, code, _ = guest.err("time.create", date=D(-1), hours=2, taskId=TASK, act="Разработка")
    check("посторонний исполнитель не списывает на чужую задачу", st == 403, (st, code))

    ex.ok("time.status", id=e1["id"], to="Отправлена")
    ex.ok("time.status", id=e2["id"], to="Отправлена")
    hist = ex.ok("time.history", id=e1["id"])
    check("AC-M06-10 исполнитель отправляет записи на согласование",
          hist["entry"]["status"] == "Отправлена" and hist["entry"]["approvedBy"] in (None, ""),
          hist["entry"].get("status"))
    st, code, _ = ex.err("time.status", id=e1["id"], to="Утверждена")
    check("AC-M06-19 права: исполнитель не утверждает трудозатраты", st == 403, (st, code))
    st, code, _ = ex.err("time.update", id=e1["id"], hours=5)
    check("отправленную запись нельзя править", st == 400, (st, code))
    st, code, _ = obs.err("time.create", date=D(-1), hours=2, taskId=TASK, act="Разработка")
    check("AC-M06-19 права: наблюдатель не списывает часы", st == 403, (st, code))

    # ---------- 3. Руководитель утверждает, разделение обязанностей ----------
    print("== Руководитель: утверждение и разделение обязанностей ==")
    a1 = pm.ok("time.status", id=e1["id"], to="Утверждена")
    a2 = pm.ok("time.status", id=e2["id"], to="Утверждена")
    check("AC-M06-13 руководитель утверждает записи", a1["status"] == a2["status"] == "Утверждена",
          (a1.get("status"), a2.get("status")))
    check("AC-M06-13 утверждающий зафиксирован в записи", a1.get("approvedBy") == PM, a1.get("approvedBy"))
    self_e = pm.ok("time.create", date=D(-2), hours=2, taskId=own_task["id"], act="Согласование")
    pm.ok("time.status", id=self_e["id"], to="Отправлена")
    st, code, _ = pm.err("time.status", id=self_e["id"], to="Утверждена")
    check("AC-M06-19 права: свои трудозатраты не утверждаются (SELF_APPROVAL)",
          st == 403 and code == "SELF_APPROVAL", (st, code))
    notes = ex.ok("notif.list", limit=50)
    check("уведомление об утверждении доставлено исполнителю",
          any("трудозатрат" in (n.get("title") or "").lower() for n in notes.get("items") or []),
          len(notes.get("items") or []))

    pf = pm.ok("time.planfact", **{"from": D(-10), "to": D(0)})
    row = next((r for r in pf["rows"] if r["taskId"] == TASK), {})
    check("AC-M06-16 план/факт: план 12 ч, утверждённый факт 9 ч, отклонение −3 ч",
          row.get("plan") == 12 and row.get("fact") == 9 and row.get("deviation") == -3
          and row.get("overrun") is False, row)
    hist = ex.ok("time.history", id=e2["id"])
    acts = " · ".join(x["action"] for x in hist["events"]).lower()
    check("AC-M06-21 история записи содержит списание, отправку и утверждение",
          "списаны трудозатраты" in acts and "отправлена" in acts and "утверждена" in acts, acts)
    integ = pm.ok("time.integrity", **{"from": D(-10), "to": D(0)})
    check("целостность связей трудозатрат подтверждена", integ.get("total") == 0, integ)
    events = adm.ok("audit.search", module="time", limit=200)
    ev_actions = " · ".join((e.get("action") or "") for e in events.get("items") or []).lower()
    check("AC-M06-22 события M06 зафиксированы в журнале M15",
          "утверждена" in ev_actions and "списаны трудозатраты" in ev_actions, ev_actions[:120])

    # ---------- 4. Перерасход бюджета становится отклонением M07 ----------
    print("== M07: выявление отклонения по данным M06 ==")
    det = pm.ok("dev.detect", projectId=PID)
    devs = pm.ok("dev.list", projectId=PID, kind="Перерасход трудозатрат")["items"]
    check("AC-M07-09 выявление создаёт отклонение перерасхода", len(devs) == 1, [d["kind"] for d in devs])
    dev = devs[0] if devs else {}
    DEV = dev.get("id") or ""
    check("отклонение содержит план бюджета 8 ч и факт 9 ч",
          dev.get("plan") == 8 and dev.get("fact") == 9, (dev.get("plan"), dev.get("fact")))
    check("отклонение привязано к проекту и источнику M06",
          dev.get("projectId") == PID and dev.get("source") == "M06", (dev.get("projectId"), dev.get("source")))
    det2 = pm.ok("dev.detect", projectId=PID)
    devs2 = pm.ok("dev.list", projectId=PID, kind="Перерасход трудозатрат")["items"]
    check("AC-M07-09 повторное выявление не создаёт дубль",
          det2.get("created") == 0 and len(devs2) == 1, (det2.get("created"), len(devs2)))
    st, code, _ = ex.err("dev.save", name="Ручное отклонение", projectId=PID, kind="Отклонение по качеству")
    check("AC-M07-19 права: исполнитель не создаёт отклонения вручную", st == 403, (st, code))
    st, code, _ = guest.err("dev.list", projectId=PID)
    check("AC-M07-19 права: исполнитель вне проекта не видит его отклонений",
          st == 200 and not (guest.rpc("dev.list", {"projectId": PID})[1].get("result") or {}).get("items"),
          st)

    # ---------- 5. Корректирующее мероприятие ----------
    print("== M07: корректирующее мероприятие и проверка устранения ==")
    st, code, _ = pm.err("ca.save", name="Без ответственного", deviationId=DEV, due=D(5))
    check("мероприятие без ответственного отклонено (NEED_OWNER)",
          st == 400 and code == "NEED_OWNER", (st, code))
    ca = pm.ok("ca.save", name="Сократить объём работ и уложиться в бюджет", deviationId=DEV,
               owner=EX, due=D(5), desc="Перепланирование оставшихся работ")
    CA = ca["id"]
    check("AC-M07-11 мероприятие создано с ответственным и связано с отклонением",
          ca.get("owner") == EX and ca.get("deviationId") == DEV, (ca.get("owner"), ca.get("deviationId")))
    st, code, _ = pm.err("dev.close", id=DEV, result="Закрыто досрочно")
    check("закрытие при незавершённых мероприятиях запрещено (ACTIONS_PENDING)",
          st == 400 and code == "ACTIONS_PENDING", (st, code))

    done = ex.ok("ca.done", id=CA, result="Объём сокращён, бюджет соблюдён")
    check("AC-M07-11 ответственный отчитывается о выполнении", done.get("status") == "Выполнено",
          done.get("status"))
    st, code, _ = ex.err("ca.verify", id=CA, decision="accept")
    check("AC-M07-19 права: исполнитель без права M07 не проверяет мероприятие",
          st == 403 and code == "FORBIDDEN", (st, code))
    ca_self = pm.ok("ca.save", name="Мероприятие руководителя", projectId=PID, owner=PM, due=D(5))
    pm.ok("ca.done", id=ca_self["id"], result="Выполнено руководителем")
    st, code, _ = pm.err("ca.verify", id=ca_self["id"], decision="accept")
    check("AC-M07-19 права: своё мероприятие не проверяется (SELF_CHECK)",
          st == 403 and code == "SELF_CHECK", (st, code))
    ver = pm.ok("ca.verify", id=CA, decision="accept", comment="Результат подтверждён")
    check("AC-M07-13 проверка результата выполнена не исполнителем", ver.get("status") == "Проверено",
          ver.get("status"))
    dev_after = pm.ok("dev.card", id=DEV)["deviation"]
    check("AC-M07-13 после проверки отклонение переходит в «Устранено»",
          dev_after.get("status") == "Устранено", dev_after.get("status"))

    closed = pm.ok("dev.close", id=DEV, result="Мероприятие выполнено и проверено")
    check("AC-M07-14 отклонение закрыто с результатом устранения",
          closed.get("status") == "Закрыто" and closed.get("closeResult"), closed.get("status"))
    reop = pm.ok("dev.reopen", id=DEV, reason="Заказчик вернул замечание по объёму")
    check("AC-M07-15 отклонение переоткрыто с основанием",
          reop.get("status") == "В работе" and bool(reop.get("reopenReason")),
          (reop.get("status"), reop.get("reopenReason")))
    re2 = pm.ok("dev.close", id=DEV, result="Замечание заказчика снято")
    check("AC-M07-15 повторное закрытие после переоткрытия", re2.get("status") == "Закрыто", re2.get("status"))
    card = pm.ok("dev.card", id=DEV)
    dev_hist = " · ".join((h.get("text") or h.get("action") or "") for h in card.get("history") or []).lower()
    check("AC-M07-20 история отклонения фиксирует устранение и закрытие",
          len(card.get("history") or []) >= 3 and "закрыт" in dev_hist, card.get("history"))

    # ---------- 6. Контрольная точка ----------
    print("== M07: контрольная точка с критерием и проверкой ==")
    st, code, _ = ex.err("cp.criterion", id=CP, criterionId="c1", result="Подтверждено")
    check("AC-M07-06 критерий без свидетельства не подтверждается (NEED_EVIDENCE)",
          st == 400 and code == "NEED_EVIDENCE", (st, code))
    crit = ex.ok("cp.criterion", id=CP, criterionId="c1", result="Подтверждено",
                 comment="Согласование заказчика от 12.11, письмо №17")
    state = ex.ok("cp.card", id=CP)["state"]
    check("AC-M07-06 критерий подтверждён ответственным", state.get("ready") is True, state)
    sub = ex.ok("cp.submit", id=CP, result="Техническое предложение выполнено в полном объёме")
    check("AC-M07-06 результат представлен ответственным", sub.get("status") == "На проверке",
          sub.get("status"))
    st, code, _ = ex.err("cp.verify", id=CP, decision="accept")
    check("AC-M07-06 проверку выполняет назначенный проверяющий (не ответственный)",
          st == 403, (st, code))
    acc = pm.ok("cp.verify", id=CP, decision="accept", comment="Проверено")
    check("AC-M07-06 достижение точки подтверждено проверяющим", acc.get("status") == "Достигнута",
          acc.get("status"))
    st, code, _ = pm.err("cp.verify", id=CP, decision="accept")
    check("AC-M07-06 повторная проверка отклонена (ALREADY_VERIFIED)",
          st == 409 and code == "ALREADY_VERIFIED", (st, code))
    cph = pm.ok("cp.card", id=CP)["history"]
    cph_txt = " · ".join((h.get("action") or "") for h in cph).lower()
    check("AC-M07-06 история точки содержит критерий, результат и проверку",
          len(cph) >= 3 and "результат представлен" in cph_txt and "провер" in cph_txt, cph)

    # ---------- 7. Панель, отчёты, журнал ----------
    print("== Итог сценария: панель, отчёты, журнал ==")
    panel = pm.ok("ctl.panel")
    kpi = panel.get("kpi") or {}
    check("панель M07 показывает закрытое отклонение",
          kpi.get("closed", 0) >= 1, kpi)
    check("панель M07 показывает достигнутую контрольную точку",
          kpi.get("pointsAchieved", 0) >= 1, kpi)
    rep = pm.ok("ctl.report", kind="deviations")
    codes = [r[0] for r in rep.get("rows") or []]
    check("отчёт по отклонениям содержит отклонение сценария", dev.get("code") in codes, codes[:5])
    stages = pm.ok("ctl.stages", projectId=PID)
    check("контроль этапов показывает готовность проекта",
          isinstance(stages.get("readiness"), int) and bool(stages.get("stages")), stages.get("readiness"))
    integ = adm.ok("audit.integrity", fromSeq=1)
    check("целостность журнала M15 подтверждена", integ.get("ok") is True, integ.get("errors"))
    ctl_events = adm.ok("audit.search", module="control", limit=200)
    ctl_actions = " · ".join((e.get("action") or "") for e in ctl_events.get("items") or []).lower()
    check("события M07 зафиксированы в журнале M15",
          "отклонение закрыто" in ctl_actions and "мероприятие" in ctl_actions, ctl_actions[:120])
    pm.ok("dev.list", projectId=PID)
    snap = pm.state or {}
    check("итог сценария виден в снимке данных клиента",
          any(d.get("id") == DEV for d in snap.get("deviations") or snap.get("deviation") or []),
          sorted(snap)[:6])

    # ---------- 8. Свидетельство ----------
    print("== Свидетельство ==")
    self_txt = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("набор помечен как свидетельство AT-12",
          re.search(r"^TR: AT-12$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "flow_m06_m07_test.py" in open(ACCEPT, encoding="utf-8").read())

    adm.ok("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
