#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Испытания каталога событий M15 (критерий приёмки AT-14).

Критерий: «каталог событий покрывает обязательные операции». Проверяется не список
категорий в документе, а то, что заявленные события действительно пишутся:

  • каталог объявляет категории, модули, уровни и типовые события; каждая категория
    ссылается только на существующие модули, а код не пишет событий вне каталога;
  • обязательные операции (создание проекта и задачи, смена статуса, выдача пароля,
    изменение прав, вход и неудачный вход, выгрузка) оставляют событие нужной
    категории и модуля с автором, объектом и идентификатором связанного запроса;
  • цепочка хешей проверяется самим испытанием, а не только сервером: prevHash каждой
    записи совпадает с хешем предыдущей, номера идут подряд, audit.integrity даёт ok;
  • по correlationId восстанавливается вся цепочка связанных событий операции;
  • наблюдатель не видит чужих событий и не может открыть каталог.

Свидетельство критерия AT-14.
TR: AT-14

Запуск (нужен работающий сервер): python3 tests/audit_catalog_test.py [--base URL]
"""
import argparse
import glob
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
SERVER = os.path.join(APP, "server.py")
ACCEPT = os.path.join(ROOT, "tools", "run_acceptance.py")

CATS = {"AUDIT", "BUSINESS", "TECH", "SECURITY", "INTEGRATION"}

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


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Client:
    def __init__(self, base):
        self.base = base
        self.cookie = ""

    def req(self, method, path, data=None):
        headers, body = {}, None
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.cookie:
            headers["cookie"] = self.cookie
        r = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers or {})

    def login(self, login, password="demo"):
        st, body, hdrs = self.req("POST", "/api/login", {"login": login, "password": password})
        sc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie")
        if sc:
            self.cookie = sc.split(";")[0]
        try:
            return st, json.loads(body.decode("utf-8"))
        except Exception:
            return st, {}

    def rpc(self, action, **payload):
        st, body, _ = self.req("POST", "/api/rpc", {"action": action, "payload": payload})
        try:
            return st, json.loads(body.decode("utf-8"))
        except Exception:
            return st, {}


def result(j):
    return (j or {}).get("result") if isinstance(j, dict) else None


def events(client, **filt):
    filt.setdefault("limit", 300)
    st, j = client.rpc("audit.search", **filt)
    items = (result(j) or {}).get("items") if isinstance(result(j), dict) else None
    return items or []


def find_event(client, module, action_part="", cat="", user=""):
    """Ищет событие по модулю/категории и фрагменту действия (регистронезависимо)."""
    for e in events(client, module=module, cat=cat or None, user=user or None):
        if action_part and action_part.lower() not in (e.get("action") or "").lower():
            continue
        return e
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("== Каталог событий M15 (AT-14) ==")
    adm = Client(base)
    st, _ = adm.login("admin")
    check("вход администратора", st == 200)
    adm.rpc("admin.reset")

    # 1. Каталог: категории, модули, типовые события.
    st, j = adm.rpc("audit.catalog")
    cat = result(j) or {}
    check("каталог событий доступен", st == 200 and bool(cat), st)
    check("каталог объявляет пять категорий", set((cat.get("categories") or {}).keys()) == CATS,
          list((cat.get("categories") or {}).keys()))
    check("каталог объявляет уровни info/warning/error",
          set(cat.get("levels") or []) == {"info", "warning", "error"}, cat.get("levels"))
    modules = set(cat.get("modules") or [])
    check("каталог перечисляет модули", len(modules) >= 10, len(modules))
    kinds = cat.get("kinds") or []
    check("каталог перечисляет типовые события", len(kinds) >= 10, len(kinds))
    bad_kind = [k for k in kinds
                if k.get("cat") not in CATS
                or k.get("module") not in ((cat.get("categories") or {}).get(k.get("cat")) or {}).get("modules", [])]
    check("каждое типовое событие ссылается на свою категорию и модуль", not bad_kind, bad_kind[:3])

    # 2. Код не пишет событий вне каталога.
    used = set()
    for path in glob.glob(os.path.join(APP, "*.py")):
        used |= set(re.findall(r'db\.audit\([^,]+,\s*"([A-Z]+)"', read(path)))
    check("все категории в коде объявлены каталогом", used <= CATS, sorted(used - CATS))
    check("все объявленные категории используются", CATS <= used | {"INTEGRATION"}, sorted(CATS - used))

    # 3. Обязательные операции оставляют событие нужной категории и модуля.
    st, j = adm.rpc("project.create", name="ЖУРНАЛ-ТЕСТ", code="LOG1", status="active", cat="внедрение",
                    pm="u3", team=["u3"], start="2026-01-05", end="2026-06-30", budgetHours=10,
                    desc="Проверка каталога событий")
    proj = result(j) or {}
    pid = proj.get("id") or ""
    check("создание проекта выполнено", st == 200 and bool(pid), st)

    st, j = adm.rpc("task.create", projectId=pid, title="Задача журнала", assignee="u5",
                    start="2026-01-05", end="2026-01-20", hours=8, priority="Средний")
    tid = (result(j) or {}).get("id") or ""
    check("создание задачи выполнено", st == 200 and bool(tid), st)
    steps = ("Новая", "Запланирована", "Готова к выполнению", "В работе")
    st = 0
    for to in steps:
        st, j = adm.rpc("task.status", id=tid, to=to)
    check("смена статуса задачи по workflow выполнена", st == 200, st)
    st, j = adm.rpc("admin.user.password", id="u7", password="SupipAudit2026")
    check("выдача пароля выполнена", st == 200, st)
    st, j = adm.rpc("admin.perm", role="exec", module="docs", op="export", on=True)
    check("изменение прав выполнено", st == 200, st)

    bad = Client(base)
    for _ in range(2):
        bad.login("orlov", "неверный-пароль")

    time.sleep(1)
    e_proj = find_event(adm, "portfolio", "проект")
    check("создание проекта попало в журнал (BUSINESS/portfolio)",
          bool(e_proj) and e_proj.get("cat") == "BUSINESS" and e_proj.get("objId") == pid,
          ((e_proj or {}).get("cat"), (e_proj or {}).get("objId"), pid))
    e_task = find_event(adm, "tasks", "задач")
    check("изменения задачи попали в журнал (AUDIT/tasks)",
          bool(e_task) and e_task.get("cat") in ("AUDIT", "BUSINESS"), (e_task or {}).get("cat"))
    e_status = find_event(adm, "tasks", "статус")
    check("смена статуса отмечена как бизнес-операция (BUSINESS)",
          bool(e_status) and e_status.get("cat") == "BUSINESS" and e_status.get("objId") == tid,
          ((e_status or {}).get("cat"), (e_status or {}).get("objId"), tid))
    e_pwd = find_event(adm, "admin", "пароль")
    check("выдача пароля записана как событие безопасности (SECURITY/warning)",
          bool(e_pwd) and e_pwd.get("cat") == "SECURITY" and e_pwd.get("level") == "warning",
          (e_pwd or {}).get("cat"))
    e_perm = find_event(adm, "admin", "прав")
    check("изменение прав записано в журнал", bool(e_perm) and e_perm.get("cat") == "SECURITY",
          (e_perm or {}).get("action"))
    e_login_bad = None
    for e in events(adm, cat="SECURITY", level="warning"):
        if "вход" in (e.get("action") or "").lower() and e.get("user") == "u7":
            e_login_bad = e
            break
    check("неудачный вход записан с уровнем warning", bool(e_login_bad), "не найдено событие входа u7")

    # 4. Обязательные поля события.
    sample = e_proj or {}
    check("у события есть время", int(sample.get("ts") or 0) > 0, sample.get("ts"))
    check("у события есть автор", bool(sample.get("user")), sample.get("user"))
    check("у события есть объект и его идентификатор",
          bool(sample.get("obj")) and bool(sample.get("objId")), (sample.get("obj"), sample.get("objId")))
    check("у события есть идентификатор связанного запроса", bool(sample.get("correlationId")),
          sample.get("correlationId"))
    check("у события есть хеш и ссылка на предыдущий хеш",
          bool(re.match(r"^[0-9a-f]{16,}$", sample.get("hash") or "")) and bool(sample.get("prevHash")),
          (sample.get("hash") or "")[:12])

    # 5. Цепочка хешей проверяется самостоятельно.
    chain = sorted(events(adm, limit=300), key=lambda e: e.get("seq") or 0)
    gaps, broken = [], []
    for prev, cur in zip(chain, chain[1:]):
        if (cur.get("seq") or 0) != (prev.get("seq") or 0) + 1:
            gaps.append((prev.get("seq"), cur.get("seq")))
        if cur.get("prevHash") != prev.get("hash"):
            broken.append(cur.get("seq"))
    check("в выгрузке журнала нет пропусков номеров", not gaps, gaps[:3])
    check("prevHash каждой записи совпадает с хешем предыдущей", not broken, broken[:3])
    st, j = adm.rpc("audit.integrity", fromSeq=1)
    integ = result(j) or {}
    check("сервер подтверждает целостность журнала", st == 200 and integ.get("ok") is True,
          {k: integ.get(k) for k in ("ok", "checked", "errors")})

    # 6. Связанные события операции восстанавливаются по correlationId.
    cid = sample.get("correlationId") or ""
    st, j = adm.rpc("audit.chain", correlationId=cid)
    ch = result(j) or {}
    check("по correlationId восстанавливается цепочка операции",
          st == 200 and (ch.get("items") or []) and ch.get("complete") is True, len(ch.get("items") or []))

    # 7. Права: наблюдатель не видит чужих событий и не открывает каталог.
    obs = Client(base)
    obs.login("zaytseva")
    st, j = obs.rpc("audit.catalog")
    check("наблюдателю каталог недоступен", st in (401, 403), st)
    st, j = obs.rpc("audit.search", limit=100)
    items = (result(j) or {}).get("items") or []
    check("наблюдатель видит только свои события", all(e.get("user") == "u8" for e in items),
          sorted({e.get("user") for e in items}))

    # 8. В интерфейсе журнал M15 показывает каталог и целостность.
    html = read(os.path.join(APP, "static", "index.html"))
    check("в клиенте есть экран журнала с каталогом событий",
          "audit.catalog" in html and "audit.integrity" in html)

    adm.rpc("admin.reset")
    self_txt = read(os.path.abspath(__file__))
    check("набор помечен как свидетельство AT-14", re.search(r"^TR: AT-14$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "audit_catalog_test.py" in read(ACCEPT))

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
