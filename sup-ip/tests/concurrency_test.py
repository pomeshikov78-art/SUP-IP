#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания конкурентного редактирования и разделения чтения/записи (этап 3).
TR: SYS-01

Запуск при работающем сервере:  python3 tests/concurrency_test.py --base http://127.0.0.1:8000
Проверяется: ревизии записей растут при изменении; expectedRevision даёт 409 CONFLICT
при устаревшей версии; без expectedRevision сохраняется совместимость; параллельные
чтения не сериализуются глобальной блокировкой записи; конкурентные мутации не теряют
обновления (последняя запись побеждает только при явном отсутствии ревизии).
В конце — admin.reset (только demo-профиль).
"""
import argparse, concurrent.futures, json, sys, time, urllib.request, urllib.error

BASE = "http://127.0.0.1:8000"
PASS, FAIL = 0, 0

def check(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  ok  %s" % name)
    else: FAIL += 1; print("FAIL  %s  %s" % (name, extra))

class Client:
    def __init__(self): self.cookie = None
    def req(self, method, path, body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None: r.add_header("Content-Type", "application/json")
        if self.cookie: r.add_header("Cookie", self.cookie)
        try:
            resp = urllib.request.urlopen(r, timeout=60)
            status, headers, payload = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, headers, payload = e.code, e.headers, e.read()
        sc = headers.get("Set-Cookie")
        if sc and "supip_sid=" in sc:
            v = sc.split("supip_sid=")[1].split(";")[0]
            self.cookie = "supip_sid=" + v if v else None
        if "application/json" in (headers.get("Content-Type") or ""):
            return status, json.loads(payload.decode())
        return status, payload
    def login(self, login, pw="demo"): return self.req("POST", "/api/login", {"login": login, "password": pw})
    def rpc(self, action, **payload): return self.req("POST", "/api/rpc", {"action": action, "payload": payload})

def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")

    adm = Client()
    s, j = adm.login("admin")
    if s != 200:
        print("Сервер недоступен или вход не выполнен: %s %s" % (s, j)); return 1
    adm.rpc("admin.reset")
    s, j = adm.req("GET", "/api/state")
    st = j["state"]
    pid = "p1"; tid = "t3"   # p1 ведёт volkova (u3); t3 — задача этого проекта

    print("== Ревизии записей ==")
    p0 = next(p for p in st["projects"] if p["id"] == pid)
    check("revision присутствует в state проекта", isinstance(p0.get("revision"), int) and p0["revision"] >= 1, p0.get("revision"))
    t0 = next(t for t in st["tasks"] if t["id"] == tid)
    check("revision присутствует в state задачи", isinstance(t0.get("revision"), int) and t0["revision"] >= 1, t0.get("revision"))
    s, j = adm.rpc("project.update", id=pid, name="Конкурентность: v2")
    check("project.update → 200", s == 200, j.get("error"))
    rev2 = j["result"]["revision"]
    check("ревизия выросла после изменения", rev2 == p0["revision"] + 1, (p0["revision"], rev2))
    s, j = adm.rpc("project.update", id=pid, name="Конкурентность: v3")
    check("ревизия растёт последовательно", j["result"]["revision"] == rev2 + 1, j["result"].get("revision"))

    print("== Оптимистичная блокировка: expectedRevision ==")
    s, j = adm.rpc("project.update", id=pid, name="Конкурентность: устаревшая версия", expectedRevision=rev2)
    check("устаревшая ревизия → 409 CONFLICT", s == 409 and j["error"]["code"] == "CONFLICT", (s, j.get("error")))
    s, j = adm.req("GET", "/api/state")
    nm = next(p["name"] for p in j["state"]["projects"] if p["id"] == pid)
    check("конфликт не применил изменение", nm == "Конкурентность: v3", nm)
    cur_rev = next(p["revision"] for p in j["state"]["projects"] if p["id"] == pid)
    s, j = adm.rpc("project.update", id=pid, name="Конкурентность: актуальная версия", expectedRevision=cur_rev)
    check("актуальная ревизия → 200", s == 200, j.get("error"))
    s, j = adm.rpc("project.update", id=pid, name="Конкурентность: без ревизии (совместимость)")
    check("без expectedRevision совместимость сохранена", s == 200, j.get("error"))
    s, j = adm.rpc("task.comment", id=tid, text="Конкурентность: комментарий")   # ревизия задачи становится > 1
    check("комментарий задачи применён", s == 200, j.get("error"))
    s, j = adm.rpc("task.comment", id=tid, text="Конкурентность: устаревшая ревизия", expectedRevision=1)
    check("task expectedRevision=1 устарел → 409", s == 409 and j["error"]["code"] == "CONFLICT", (s, j.get("error")))
    s, j = adm.rpc("project.update", id=pid, expectedRevision="abc")
    check("expectedRevision не число → 400", s == 400, (s, j.get("error")))

    print("== Два пользователя: конфликт редактирования ==")
    pm = Client(); pm.login("volkova")
    s, j = pm.req("GET", "/api/state")
    if s != 200:
        print("volkova недоступна: %s" % s); return 1
    p_pm = next((p for p in j["state"]["projects"] if p["id"] == pid), None)
    check("РП видит проект", p_pm is not None)
    rev_pm = p_pm["revision"]
    s, j = adm.rpc("project.update", id=pid, name="Конкурентность: правка администратора")
    check("администратор изменил первым", s == 200, j.get("error"))
    s, j = pm.rpc("project.update", id=pid, name="Конкурентность: правка РП поверх старой версии", expectedRevision=rev_pm)
    check("РП со старой ревизией → 409", s == 409 and j["error"]["code"] == "CONFLICT", (s, j.get("error")))
    s, j = pm.req("GET", "/api/state")
    nm = next(p["name"] for p in j["state"]["projects"] if p["id"] == pid)
    check("данные администратора не перезаписаны", nm == "Конкурентность: правка администратора", nm)

    print("== Параллельные чтения не сериализуются ==")
    readers = [Client() for _ in range(8)]
    for c in readers: c.login("admin")
    def read_one(c):
        t0 = time.time()
        s, j = c.rpc("directive.list")
        return time.time() - t0, s
    tw0 = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(read_one, readers))
    wall = time.time() - tw0
    total = sum(r[0] for r in results)
    check("8 параллельных чтений → 200", all(s == 200 for _, s in results), results)
    check("чтения выполняются параллельно (wall < 0.8×суммы)", wall < max(0.8 * total, 0.5), (round(wall, 3), round(total, 3)))
    print("      wall=%.3fs sum=%.3fs" % (wall, total))

    print("== Конкурентные записи: целостность и ревизии ==")
    writers = [Client() for _ in range(6)]
    for c in writers: c.login("admin")
    def write_one(i_c):
        i, c = i_c
        s, j = c.rpc("task.comment", id=tid, text="Конкурентная запись %d" % i)
        return s
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        codes = list(ex.map(write_one, enumerate(writers)))
    check("6 конкурентных мутаций → 200", all(s == 200 for s in codes), codes)
    s, j = adm.req("GET", "/api/state")
    t = next(t for t in j["state"]["tasks"] if t["id"] == tid)
    texts = [c["text"] for c in t["comments"]]
    check("все 6 комментариев сохранены (без потерянных обновлений)",
          all("Конкурентная запись %d" % i in texts for i in range(6)), len(texts))
    check("ревизия задачи выросла на 6", t["revision"] >= t0["revision"] + 6, (t0["revision"], t["revision"]))

    print("== Чтение во время записи: согласованный снимок ==")
    stop = [False]
    read_errors = []
    def reader_loop():
        c = Client(); c.login("admin")
        while not stop[0]:
            s, j = c.rpc("meeting.decisions.list")
            if s != 200: read_errors.append(s)
            time.sleep(0.01)
    import threading
    th = threading.Thread(target=reader_loop, daemon=True); th.start()
    for i in range(10):
        adm.rpc("task.comment", id=tid, text="Фон %d" % i)
    stop[0] = True; th.join(timeout=5)
    check("чтения во время записей без ошибок", not read_errors, read_errors[:5])

    adm.rpc("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
