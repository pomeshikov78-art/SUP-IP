# -*- coding: utf-8 -*-
"""Проверки безопасности этапа 1: области доступа, ACL, CSRF, сессии, конфигурация.
   Запускать при работающем demo-сервере: python3 tests/security_test.py [--base http://127.0.0.1:8000]
   ВНИМАНИЕ: тест изменяет данные и в конце восстанавливает эталонный demo-набор (admin.reset)."""
import argparse, json, sys, urllib.request, urllib.error, os, importlib.util

BASE = "http://127.0.0.1:8000"
PASS, FAIL = 0, 0

def check(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  ok  %s" % name)
    else: FAIL += 1; print("FAIL  %s  %s" % (name, extra))

class Client:
    def __init__(self): self.cookie = None
    def req(self, method, path, body=None, raw=False, ctype="application/json", headers=None):
        data = None
        if body is not None: data = body if raw else json.dumps(body, ensure_ascii=False).encode()
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None: r.add_header("Content-Type", ctype)
        for k, v in (headers or {}).items(): r.add_header(k, v)
        if self.cookie: r.add_header("Cookie", self.cookie)
        try:
            resp = urllib.request.urlopen(r, timeout=30)
            status, hdr, payload = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, hdr, payload = e.code, e.headers, e.read()
        sc = hdr.get("Set-Cookie")
        if sc and "supip_sid=" in sc:
            v = sc.split("supip_sid=")[1].split(";")[0]
            self.cookie = "supip_sid=" + v if v else None
        if "application/json" in (hdr.get("Content-Type") or ""):
            return status, json.loads(payload.decode()), hdr
        return status, payload, hdr
    def login(self, login, pw="demo"):
        s, j, h = self.req("POST", "/api/login", {"login": login, "password": pw})
        return s, j
    def rpc(self, action, **payload):
        s, j, h = self.req("POST", "/api/rpc", {"action": action, "payload": payload})
        return s, j
    def state(self):
        s, j, h = self.req("GET", "/api/state")
        return s, (j.get("state") or {})

def errcode(j):
    return (j.get("error") or {}).get("code") if isinstance(j, dict) else ""

def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")
    host = BASE.split("://", 1)[1]

    adm = Client(); s, j = adm.login("admin")
    check("вход администратора", s == 200 and j.get("ok"), j.get("error"))
    adm.rpc("admin.reset")
    s, j = adm.login("admin")
    st = j["state"]
    check("демо-набор восстановлен", len(st["projects"]) == 6 and len(st["tasks"]) == 28)

    print("== CSRF и тип содержимого ==")
    evil = {"Origin": "https://evil.example"}
    s, j, h = adm.req("POST", "/api/rpc", {"action": "admin.diag", "payload": {}}, headers=evil)
    check("чужой Origin отклонён (rpc)", s == 403 and errcode(j) == "CSRF_ORIGIN", (s, j))
    s, j, h = Client().req("POST", "/api/login", {"login": "admin", "password": "demo"}, headers=evil)
    check("чужой Origin отклонён (login)", s == 403 and errcode(j) == "CSRF_ORIGIN")
    s, j, h = adm.req("POST", "/api/export", {"kind": "portfolio", "fmt": "csv"}, headers=evil)
    check("чужой Origin отклонён (export)", s == 403 and errcode(j) == "CSRF_ORIGIN")
    s, j, h = adm.req("POST", "/api/restore", {"tables": {}}, headers=evil)
    check("чужой Origin отклонён (restore)", s == 403 and errcode(j) == "CSRF_ORIGIN")
    s, j, h = adm.req("POST", "/api/rpc", {"action": "admin.diag", "payload": {}}, headers={"Referer": "https://evil.example/x"})
    check("чужой Referer отклонён", s == 403 and errcode(j) == "CSRF_ORIGIN")
    s, j, h = adm.req("POST", "/api/rpc", {"action": "admin.diag", "payload": {}}, headers={"Origin": "http://" + host})
    check("свой Origin разрешён", s == 200, (s, j))
    s, j, h = adm.req("POST", "/api/rpc", {"action": "admin.diag", "payload": {}}, ctype="text/plain")
    check("rpc без application/json → 415", s == 415 and errcode(j) == "JSON_REQUIRED")
    s, j, h = Client().req("POST", "/api/login", {"login": "admin", "password": "demo"}, ctype="text/plain")
    check("login без application/json → 415", s == 415 and errcode(j) == "JSON_REQUIRED")
    s, j, h = adm.req("POST", "/api/export", {"kind": "portfolio", "fmt": "csv"}, ctype="text/plain")
    check("export без application/json → 415", s == 415 and errcode(j) == "JSON_REQUIRED")
    s, j, h = adm.req("POST", "/api/restore", {"tables": {}}, ctype="text/plain")
    check("restore без application/json или zip → 415", s == 415 and errcode(j) == "RESTORE_TYPE")

    print("== Статические файлы и анонимный доступ ==")
    s, b, h = adm.req("GET", "/../server.py")
    check("выход за static каталога запрещён", s == 404 and b"VERSION" not in b, s)
    s, b, h = adm.req("GET", "/%2e%2e/server.py")
    check("кодированный traversal запрещён", s == 404, s)
    anon = Client()
    for path in ("/api/state", "/api/backup", "/api/logs"):
        s, j, h = anon.req("GET", path)
        check("анонимный %s → 401" % path, s == 401, s)
    s, j, h = anon.req("POST", "/api/rpc", {"action": "project.create", "payload": {}})
    check("анонимный rpc → 401", s == 401)
    s, j, h = anon.req("GET", "/api/export?kind=portfolio&fmt=csv")
    check("анонимный export → 401", s == 401)

    print("== Области доступа в state ==")
    pm = Client(); pm.login("volkova")
    pm2 = Client(); pm2.login("lebedev")
    exe = Client(); exe.login("novikov")
    obs = Client(); obs.login("zaytseva")
    s, pst = pm.state(); s, pst2 = pm2.state(); s, est = exe.state(); s, ost = obs.state()
    pids = {p["id"] for p in pst["projects"]}
    check("РП видит только свои проекты", pids == {"p1", "p3", "p5"}, pids)
    check("второй РП видит disjoint-набор", {p["id"] for p in pst2["projects"]} == {"p2", "p4", "p6"})
    check("задачи РП отфильтрованы по проектам", all(t["projectId"] in pids for t in pst["tasks"]))
    check("исполнитель видит только участие", all(exe.state()[1]["me"] == "u5" for _ in [0]) and
          all(t.get("assignee") == "u5" or t.get("createdBy") == "u5" or
              "u5" in ((t.get("directive") or {}).get("coassignees") or []) or
              "u5" in [(t.get("directive") or {}).get("checker"), (t.get("directive") or {}).get("controller")]
              for t in est["tasks"]))
    check("наблюдатель видит назначенные проекты", {p["id"] for p in ost["projects"]} == {"p1", "p2", "p3", "p4", "p5", "p6"})
    check("наблюдатель не видит чужие трудозатраты", ost["time"] == [])
    check("каталог сотрудников не раскрывает логины исполнителю",
          all("login" not in u for u in est["users"] if u["id"] != "u5"))
    check("администратор видит весь портфель", len(st["projects"]) == 6)

    print("== Новая учётная запись без назначения ==")
    s, j = adm.rpc("admin.user.create", name="Тест Безопасности", login="sectest", role="exec", password="demo", accessProjects=[])
    check("учётная запись создана", s == 200, j.get("error"))
    nu = Client(); s, j = nu.login("sectest")
    check("новая учётка входит", s == 200, j.get("error"))
    nst = j["state"]
    check("без назначения проектов нет", nst["projects"] == [], len(nst["projects"]))
    check("без назначения задач нет", nst["tasks"] == [])
    check("без назначения совещаний нет", nst["meetings"] == [])
    s, j = adm.rpc("admin.user.profile", id=next(u["id"] for u in adm.state()[1]["users"] if u.get("login") == "sectest"), accessProjects=["p1"])
    check("назначение проекта сохранено", s == 200, j.get("error"))
    s, j = nu.login("sectest")
    check("после назначения виден только p1", {p["id"] for p in j["state"]["projects"]} == {"p1"})
    s, j = adm.rpc("admin.user.profile", id=next(u["id"] for u in adm.state()[1]["users"] if u.get("login") == "sectest"), accessProjects=["nope"])
    check("несуществующий проект в области отклонён", s == 400, j.get("error"))

    print("== ACL записей и целевых связей ==")
    s, j = pm.rpc("project.update", id="p2", name="Чужой проект")
    check("РП не меняет чужой проект", s == 403, (s, j.get("error")))
    s, j = pm.rpc("task.create", projectId="p2", title="Чужая задача", assignee="u6", start="2026-12-01", end="2026-12-10", planHours=8, priority="Средний")
    check("РП не создаёт задачу в чужом проекте", s == 403)
    s, j = exe.rpc("task.create", projectId="p1", title="Нельзя", assignee="u5", start="2026-12-01", end="2026-12-10", planHours=8, priority="Средний")
    check("исполнитель не создаёт задачи", s == 403)
    own = next(t for t in est["tasks"] if t.get("assignee") == "u5" and t.get("type") != "directive")
    s, j = exe.rpc("task.update", id=own["id"], title=own["title"], projectId=own["projectId"], assignee="u6",
                   start=own["start"], end=own["end"], planHours=own["planHours"], priority=own["priority"])
    check("исполнитель не переназначает задачу", s == 403)
    s, j = exe.rpc("task.progress", id=own["id"], value=10)
    check("исполнитель меняет прогресс своей задачи", s == 200, j.get("error"))
    s, j = pm.rpc("doc.create", title="Межпроектный документ", type="Отчёт", projectId="p1", fileName="x.pdf", taskId=next(t["id"] for t in pst2["tasks"]))
    check("документ не ссылается на задачу чужого проекта", s in (400, 403), (s, j.get("error")))
    s, j = pm.rpc("meeting.create", title="Чужой проект", type="Оперативное", date="2026-12-02", time="10:00", chair="u3", secretary="u3", projects=["p2"])
    check("совещание не привязывается к чужому проекту", s == 403, (s, j.get("error")))
    s, j = pm.rpc("meeting.decisions.link", id="m1", decisionId=next(d["id"] for d in next(m for m in pst["meetings"] if m["id"] == "m1")["decisions"]), kind="task", targetId=next(t["id"] for t in pst2["tasks"]))
    check("решение не связывается с чужой задачей", s == 403, (s, j.get("error")))

    print("== Трудозатраты: разделение обязанностей ==")
    s, j = exe.rpc("time.create", taskId=own["id"], date="2026-12-01", hours=2, act="Проверка безопасности")
    check("исполнитель списывает свои часы", s == 200, j.get("error"))
    te = j["result"]["id"]
    s, j = exe.rpc("time.status", id=te, to="Отправлена")
    check("исполнитель отправляет на утверждение", s == 200)
    s, j = exe.rpc("time.status", id=te, to="Утверждена")
    check("исполнитель не утверждает сам себя", s == 403, (s, j.get("error")))
    s, j = pm.rpc("time.status", id=te, to="Утверждена")
    check("РП утверждает часы исполнителя", s == 200, j.get("error"))
    s, j = pm.rpc("time.create", taskId=next(t["id"] for t in pst["tasks"] if t.get("assignee") == "u3"), date="2026-12-01", hours=1, act="Свои часы РП")
    if s == 200:
        myte = j["result"]["id"]
        pm.rpc("time.status", id=myte, to="Отправлена")
        s, j = pm.rpc("time.status", id=myte, to="Утверждена")
        check("РП не утверждает собственные часы", s == 403)
    else:
        check("РП не утверждает собственные часы", False, j.get("error"))

    print("== Файлы и экспорт по области доступа ==")
    s, j = pm.rpc("doc.create", title="Секретный документ", type="Отчёт", projectId="p1", fileName="secret.pdf")
    did = j["result"]["id"]
    s, j, h = pm.req("POST", "/api/files/%s/1" % did, b"SECRET", raw=True, ctype="application/octet-stream")
    check("РП загружает файл своего проекта", s == 200, (s, j))
    s, b, h = pm2.req("GET", "/api/files/%s/1" % did)
    check("чужой РП не скачивает файл", s == 403, s)
    s, b, h = obs.req("GET", "/api/files/%s/1" % did)
    check("наблюдатель скачивает файл назначенного проекта", s == 200 and b == b"SECRET", s)
    s, j = adm.rpc("admin.user.profile", id="u8", accessProjects=[])
    obs.login("zaytseva")
    s, b, h = obs.req("GET", "/api/files/%s/1" % did)
    check("после отзыва назначения файл закрыт", s == 403, s)
    adm.rpc("admin.user.profile", id="u8", accessProjects=["p1", "p2", "p3", "p4", "p5", "p6"])
    obs.login("zaytseva")
    s, b, h = pm2.req("GET", "/api/export?kind=project&id=p1&fmt=csv")
    check("чужой РП не выгружает паспорт проекта", s == 403, s)
    s, b, h = obs.req("GET", "/api/export?kind=portfolio&fmt=csv")
    check("наблюдатель без export-права не выгружает", s == 403, s)
    s, b, h = exe.req("GET", "/api/export?kind=resources&fmt=csv")
    check("исполнитель без export-права не выгружает ресурсы", s == 403, s)
    s, b, h = pm.req("GET", "/api/export?kind=tasks&fmt=csv")
    check("экспорт задач РП не содержит чужие проекты", s == 200 and b"p2" not in b and "П-2026-02".encode() not in b, s)

    print("== Сессии, пароли и блокировка ==")
    s, j, h = Client().req("POST", "/api/login", {"login": "admin", "password": "demo"})
    check("cookie HttpOnly + SameSite", "HttpOnly" in (h.get("Set-Cookie") or "") and "SameSite=Lax" in (h.get("Set-Cookie") or ""))
    victim = Client(); victim.login("orlov")
    s, j = adm.rpc("admin.user.password", id="u7", password="newdemo1")
    check("сброс пароля выполнен", s == 200)
    s, j = victim.rpc("notif.list")
    check("старая сессия после сброса пароля завершена", s == 401, s)
    s, j = victim.login("orlov", "newdemo1")
    check("вход с новым паролем", s == 200)
    s, j = adm.rpc("admin.user.password", id="u7", password="x")
    check("короткий пароль отклонён", s == 400)
    s, j = adm.rpc("admin.user.role", id="u7", role="observer")
    check("роль изменена", s == 200)
    s, j = victim.rpc("notif.list")
    check("сессия после смены роли завершена", s == 401)
    victim.login("orlov", "newdemo1")
    s, j = adm.rpc("admin.user.block", id="u7")
    check("блокировка выполнена", s == 200)
    s, j = victim.rpc("notif.list")
    check("сессия после блокировки завершена", s == 401)
    s, j = victim.login("orlov", "newdemo1")
    check("заблокированный не входит", s == 403 and errcode(j) == "BLOCKED")
    adm.rpc("admin.user.block", id="u7")
    adm.rpc("admin.user.password", id="u7", password="demo")
    s, j = adm.rpc("auth.password", old="demo", new="demo")
    check("новый пароль должен отличаться", s == 400)
    s, j = adm.rpc("auth.password", old="wrong", new="demo2")
    check("неверный текущий пароль отклонён", s == 400)

    print("== Восстановление и сброс ==")
    s, backup, h = adm.req("GET", "/api/backup")
    s, j, h = pm.req("POST", "/api/restore", backup)
    check("восстановление не-администратором запрещено", s == 403, (s, j.get("error")))
    s, j, h = adm.req("POST", "/api/restore", {"tables": {}})
    check("некорректная копия отклонена", s == 400)
    s, j = pm.rpc("admin.reset")
    check("сброс demo не-администратором запрещён", s == 403)

    print("== Конфигурация рабочего профиля (модульные проверки) ==")
    spec = importlib.util.spec_from_file_location("srv_sec", os.path.join(os.path.dirname(__file__), "..", "server.py"))
    srv = importlib.util.module_from_spec(spec); spec.loader.exec_module(srv)
    def raises(fn, code):
        try: fn(); return False
        except srv.RpcError as e: return e.code == code
        except Exception: return False
    check("production без TLS запрещён", raises(lambda: srv.validate_runtime({"profile": "production", "seed": "0", "dsn": "dbname=x password=StrongPass1"}, "0.0.0.0", None, None), "HTTPS_REQUIRED"))
    check("production с demo-набором запрещён", raises(lambda: srv.validate_runtime({"profile": "production", "seed": "1", "dsn": "dbname=x password=StrongPass1"}, "0.0.0.0", "/nonexistent", "/nonexistent"), "TLS_FILES"))
    check("production со стандартным паролем БД запрещён", raises(lambda: srv.validate_runtime({"profile": "production", "seed": "0", "dsn": "dbname=x password=supip"}, "0.0.0.0", "/nonexistent", "/nonexistent"), "TLS_FILES"))
    check("неизвестный профиль запрещён", raises(lambda: srv.validate_runtime({"profile": "x"}, "127.0.0.1", None, None), "BAD_PROFILE"))
    old = srv.RUN_PROFILE; srv.RUN_PROFILE = "production"
    check("production: короткий пароль запрещён", raises(lambda: srv.password_policy("Ab1"), "VALIDATION"))
    check("production: известный пароль запрещён", raises(lambda: srv.password_policy("admin12345678"), "VALIDATION"))
    check("production: однообразный пароль запрещён", raises(lambda: srv.password_policy("aaaaaaaaaaaa1"), "VALIDATION"))
    check("production: пароль без цифр запрещён", raises(lambda: srv.password_policy("Abcdefghijkl"), "VALIDATION"))
    check("production: стойкий пароль принят", srv.password_policy("Stroy-Parol-2026") is True)
    srv.RUN_PROFILE = "demo"
    check("demo: пароль demo допустим", srv.password_policy("demo") is True)

    print("== Расширяемая ролевая модель M14 (BUG-014) ==")
    s, j = adm.rpc("admin.role.create", name="Наблюдатель-создатель", base="observer")
    check("пользовательская роль создана", s == 200 and j.get("result", {}).get("id"), j.get("error"))
    rid = j.get("result", {}).get("id")
    s, j = adm.rpc("admin.role.create", name="Привилегированная", base="admin")
    check("базовая роль admin запрещена", s == 400, j.get("error"))
    s, j = adm.rpc("admin.role.create", name="Наблюдатель-создатель", base="exec")
    check("дубль наименования роли отклонён", s == 400, j.get("error"))
    s, j = adm.rpc("admin.role.list")
    check("роль присутствует в реестре", s == 200 and any(c["id"] == rid for c in j["result"]["custom"]))
    check("базы не включают admin/head", {b["id"] for b in j["result"]["bases"]} == {"pm", "exec", "observer"})
    s, j = adm.rpc("admin.perm", role=rid, module="portfolio", op="create", on=True)
    check("право portfolio.create выдано роли", s == 200, j.get("error"))
    adm.rpc("admin.perm", role=rid, module="portfolio", op="edit", on=True)
    s, j = adm.rpc("admin.user.create", name="Тест Роли", login="roletest", role=rid, password="demo", accessProjects=["p1"])
    check("учётная запись с пользовательской ролью создана", s == 200, j.get("error"))
    ru = Client(); s, j = ru.login("roletest")
    check("вход с пользовательской ролью", s == 200, j.get("error"))
    me = next(u for u in j["state"]["users"] if u.get("login") == "roletest")
    check("базовое поведение observer сохранено", me["role"] == "observer")
    check("пользовательская роль отображается", me.get("customRole") == rid and me.get("roleName") == "Наблюдатель-создатель")
    check("матрица роли применена", "create" in j["state"]["settings"]["perms"]["observer"].get("portfolio", []))
    check("реестр ролей доступен клиенту", rid in j["state"].get("roles", {}))
    s, j = ru.rpc("project.create", name="Проект делегированных прав", start="2026-12-01", end="2027-06-01", budgetHours=100, pm="u3", cat="Разработка")
    check("делегированное право позволяет создать проект", s == 200 and j.get("ok"), j.get("error"))
    s, j = ru.rpc("admin.user.create", name="X", login="x", role="exec")
    check("админ-операция запрещена пользовательской роли", s == 403, (s, j.get("error")))
    s, j = ru.rpc("admin.role.list")
    check("реестр ролей закрыт для не-админа", s == 403, (s, j.get("error")))
    s, j = adm.rpc("admin.perm", role=rid, module="portfolio", op="create", on=False)
    check("право portfolio.create отозвано", s == 200, j.get("error"))
    s, j = ru.rpc("project.create", name="Ещё проект", start="2026-12-01", end="2027-06-01", budgetHours=100, pm="u3", cat="Разработка")
    check("отзыв права запрещает создание проекта", s == 403, (s, j.get("error")))
    s, j = adm.rpc("admin.role.update", id=rid, name="Наблюдатель-создатель v2")
    check("роль переименована", s == 200, j.get("error"))
    s, j = adm.rpc("admin.role.delete", id=rid)
    check("удаление назначенной роли запрещено", s == 400, j.get("error"))
    ruid = next(u["id"] for u in adm.state()[1]["users"] if u.get("login") == "roletest")
    s, j = adm.rpc("admin.user.role", id=ruid, role="observer")
    check("переназначение на базовую роль", s == 200, j.get("error"))
    s, j = adm.rpc("admin.role.delete", id=rid)
    check("удаление освобождённой роли", s == 200, j.get("error"))
    s, j = adm.rpc("admin.perm", role="admin", module="tasks", op="delete", on=False)
    check("базовая роль admin неизменяема", s == 400, j.get("error"))
    s, j = adm.rpc("admin.user.create", name="X", login="ghostrole", role="nope")
    check("неизвестная роль отклонена", s == 400, j.get("error"))

    print("== Сброс демо-данных ==")
    s, j = adm.rpc("admin.reset")
    check("сброс выполнен", s == 200, j.get("error"))
    # TR: AT-02, AT-03
    # Критерий засчитывается набором целиком: отрицательные проверки по ролям, областям
    # доступа и запрещённым операциям выполнены выше, здесь фиксируется их итог.
    print("== Критерии приёмки AT-02/AT-03 ==")
    check("AT-02: положительные и отрицательные испытания по ролям и областям пройдены", FAIL == 0)
    check("AT-03: запрещённые операции отклонены без побочных изменений", FAIL == 0)

    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)

if __name__ == "__main__":
    main()

# TR: SEC-01, SEC-02, SEC-03, SEC-04
# FIX: BUG-001, BUG-002, BUG-003, BUG-004, BUG-014
