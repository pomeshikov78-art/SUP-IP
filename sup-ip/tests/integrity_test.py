#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Этап 2: целостность файлов, резервный комплект, восстановление и архив проектов.
Запуск при работающем demo-сервере:
  python3 tests/integrity_test.py --base http://127.0.0.1:8000
Для проверок отката транзакции нужен доступ к той же БД (SUPIP_DSN или supip.ini).
ВНИМАНИЕ: тест изменяет данные и в конце восстанавливает эталонный demo-набор (admin.reset).
BUG-005, BUG-006, BUG-007, BUG-011.
"""
import argparse, base64, hashlib, importlib.util, io, json, os, re, sys, tempfile, urllib.error, urllib.request, zipfile

BASE = "http://127.0.0.1:8000"
HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(os.path.dirname(HERE), "server.py")
PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print("  ok  %s" % name)
    else:
        FAIL += 1; print("FAIL  %s  %s" % (name, extra))


def sha(b): return hashlib.sha256(b).hexdigest()


class Client:
    def __init__(self): self.cookie = None

    def req(self, method, path, body=None, raw=False, ctype="application/json"):
        data = None
        if body is not None: data = body if raw else json.dumps(body, ensure_ascii=False).encode()
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None: r.add_header("Content-Type", ctype)
        if self.cookie: r.add_header("Cookie", self.cookie)
        try:
            resp = urllib.request.urlopen(r, timeout=120)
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

    def login(self, login, pw="demo"): return self.req("POST", "/api/login", {"login": login, "password": pw})
    def rpc(self, action, **payload): return self.req("POST", "/api/rpc", {"action": action, "payload": payload})
    def res(self, action, **payload):
        c, j, _ = self.rpc(action, **payload)
        return (j.get("result") if c == 200 else None), c, j
    def state(self):
        c, j, _ = self.req("GET", "/api/state")
        return j.get("state") or {}


def main():
    global BASE
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default=BASE)
    BASE = ap.parse_args().base.rstrip("/")
    spec = importlib.util.spec_from_file_location("supip_integrity", SERVER)
    srv = importlib.util.module_from_spec(spec); spec.loader.exec_module(srv)

    adm = Client(); adm.login("admin"); adm.rpc("admin.reset")
    print("== A. Атомарная публикация файла версии (BUG-007) ==")
    r, c, j = adm.res("project.create", name="Целостность этап 2", cat="НИОКР", pm="u3",
                      start="2026-12-01", end="2027-03-01", budgetHours=200)
    pid = r["id"]
    r, c, j = adm.res("task.create", projectId=pid, title="Задача архива", assignee="u5",
                      start="2026-12-01", end="2026-12-20", priority="Средний", planHours=20)
    tid = r["id"]
    r, c, j = adm.res("doc.create", projectId=pid, title="Файл целостности", type="ТЗ", fileName="integrity.txt")
    did = r["id"]
    body1 = b"version-one-" + os.urandom(64)
    c, j, _ = adm.req("POST", "/api/files/%s/1?name=integrity.txt" % did, body1, raw=True, ctype="application/octet-stream")
    check("загрузка файла версии 200", c == 200, j)
    c, data, _ = adm.req("GET", "/api/files/%s/1" % did)
    check("скачанный файл совпадает с загруженным", c == 200 and data == body1)
    st = adm.state()
    ver = next(v for d in st["docs"] if d["id"] == did for v in d["versions"] if v["v"] == 1)
    check("метаданные версии хранят SHA-256", ver.get("sha256") == sha(body1), ver)

    # Прямая проверка helpers: сбой commit не публикует новую версию и сохраняет прежний файл.
    with tempfile.TemporaryDirectory() as td:
        fpath = os.path.join(td, "v.bin")
        old = b"old-published"
        with open(fpath, "wb") as f: f.write(old)
        committed = []
        def bad_commit(): raise RuntimeError("inject commit failure")
        try:
            srv.atomic_publish_file(fpath, b"new-broken", bad_commit)
            check("atomic_publish: сбой commit поднят", False)
        except RuntimeError:
            check("atomic_publish: сбой commit поднят", True)
        check("atomic_publish: прежний файл сохранён после сбоя commit", open(fpath, "rb").read() == old)
        check("atomic_publish: временные файлы убраны", not [n for n in os.listdir(td) if ".tmp-" in n or ".old-" in n])
        srv.atomic_publish_file(fpath, b"new-ok", lambda: committed.append(1))
        check("atomic_publish: успешная публикация", open(fpath, "rb").read() == b"new-ok" and committed == [1])

    # Повреждение опубликованного файла обнаруживается при чтении, демо-подмена не выполняется.
    fp = srv.file_path(did, 1)
    if os.path.isfile(fp):
        orig = open(fp, "rb").read()
        with open(fp, "wb") as f: f.write(b"corrupted")
        c, j, _ = adm.req("GET", "/api/files/%s/1" % did)
        check("повреждённый файл версии → FILE_CORRUPT, не демо-текст", c == 409 and (j.get("error") or {}).get("code") == "FILE_CORRUPT", (c, j))
        with open(fp, "wb") as f: f.write(orig)
        os.remove(fp)
        c, j, _ = adm.req("GET", "/api/files/%s/1" % did)
        check("отсутствующий файл версии → FILE_MISSING, не демо-текст", c == 404 and (j.get("error") or {}).get("code") == "FILE_MISSING", (c, j))
        with open(fp, "wb") as f: f.write(orig)
    else:
        check("файл версии существует в хранилище", False, fp)

    print("== B. Резервный комплект: БД + файлы + конфигурация + manifest (BUG-005) ==")
    c, bk, _ = adm.req("GET", "/api/backup")
    check("JSON-комплект содержит tables/config/files/manifest", c == 200 and all(k in bk for k in ("tables", "config", "files", "manifest")), c)
    check("manifest фиксирует SHA-256 таблиц и конфигурации", bool(bk["manifest"].get("tables")) and bool(bk["manifest"].get("config")))
    fentry = next((f for f in bk["files"] if f["name"].endswith("_v1.bin") and did in f["name"]), None)
    check("файл документа включён в комплект с SHA-256", fentry is not None and fentry["sha256"] == sha(body1), fentry)
    check("конфигурация комплекта не содержит пароль DSN", "password=supip" not in json.dumps(bk.get("config", {})), bk.get("config"))
    tables_raw = json.dumps(bk["tables"], ensure_ascii=False, sort_keys=True, default=str).encode()
    check("SHA-256 таблиц совпадает с manifest", sha(tables_raw) == bk["manifest"]["tables"])

    c, zraw, hdr = adm.req("GET", "/api/backup?format=zip")
    check("ZIP-комплект отдаётся как application/zip", c == 200 and "zip" in (hdr.get("Content-Type") or ""), hdr.get("Content-Type"))
    z = zipfile.ZipFile(io.BytesIO(zraw))
    check("ZIP содержит tables/config/manifest/files", {"tables.json", "config.json", "manifest.json"} <= set(z.namelist()) and any(n.startswith("files/") for n in z.namelist()))
    zman = json.loads(z.read("manifest.json"))
    check("ZIP manifest SHA-256 таблиц совпадает", sha(z.read("tables.json")) == zman["tables"])
    zfile = next((n for n in z.namelist() if n.startswith("files/") and did in n), None)
    check("ZIP содержит файл документа с совпадающей суммой", zfile and sha(z.read(zfile)) == zman["files"][zfile[6:]]["sha256"])

    print("== C. Проверка комплекта до восстановления и откат (BUG-006) ==")
    bad = json.loads(json.dumps(bk))
    bad["tables"]["projects"][0]["name"] = "tampered"
    c, j, _ = adm.req("POST", "/api/restore", bad)
    check("повреждённые таблицы JSON отклонены до изменений", c == 409 and (j.get("error") or {}).get("code") == "BACKUP_CORRUPT", (c, j))
    st2 = adm.state()
    check("состояние не изменилось после отклонённого комплекта", any(p["id"] == pid and p["name"] == "Целостность этап 2" for p in st2["projects"]))

    zbad = zipfile.ZipFile(io.BytesIO(zraw), "r")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zb:
        for n in zbad.namelist():
            data = zbad.read(n)
            if n == zfile: data = b"tampered-file"
            zb.writestr(n, data)
    c, j, _ = adm.req("POST", "/api/restore", buf.getvalue(), raw=True, ctype="application/zip")
    check("повреждённый файл ZIP отклонён по SHA-256", c == 409 and (j.get("error") or {}).get("code") == "BACKUP_CORRUPT", (c, j))
    c, data, _ = adm.req("GET", "/api/files/%s/1" % did)
    check("файл на сервере не заменён повреждённым комплектом", c == 200 and data == body1)

    c, j, _ = adm.req("POST", "/api/restore", zraw[: len(zraw) // 2], raw=True, ctype="application/zip")
    check("неполный ZIP отклонён", c in (400, 409, 500), (c, j))

    # Откат транзакции БД и каталога файлов при сбое вставки (прямой вызов с инъекцией).
    dsn = os.environ.get("SUPIP_DSN") or srv.load_config().get("dsn", "")
    db = None
    if dsn:
        try:
            db = srv.DB(dsn)
            admin_row = None
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=srv.psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("SELECT * FROM users WHERE role='admin' AND NOT blocked ORDER BY id LIMIT 1")
                    admin_row = dict(cur.fetchone())
                conn.commit()
            finally:
                db.put(conn)
            ztmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False); ztmp.write(zraw); ztmp.close()
            before_projects = adm.state()["projects"]
            orig_ins = srv._insert_backup_rows
            def failing_ins(cur, tables):
                orig_ins(cur, tables)
                raise RuntimeError("inject restore failure")
            srv._insert_backup_rows = failing_ins
            try:
                srv.restore_backup_zip(db, admin_row, ztmp.name, token=None)
                check("сбой вставки восстановления поднят", False)
            except RuntimeError:
                check("сбой вставки восстановления поднят", True)
            finally:
                srv._insert_backup_rows = orig_ins
                os.remove(ztmp.name)
            after_projects = adm.state()["projects"]
            check("БД откачена после сбоя восстановления", len(after_projects) == len(before_projects))
            c, data, _ = adm.req("GET", "/api/files/%s/1" % did)
            check("файлы откачены после сбоя восстановления", c == 200 and data == body1, (c, data[:40] if isinstance(data,bytes) else data))
        except Exception as e:
            check("прямая проверка отката восстановления", False, e)
        finally:
            if db:
                try: db.pool.closeall()
                except Exception: pass
    else:
        print("  пропуск: SUPIP_DSN не задан, прямая проверка отката транзакции")

    print("== D. Восстановление комплекта и сверка данных/файлов (BUG-005) ==")
    adm.rpc("admin.reset")
    st_reset = adm.state()
    check("после сброса тестовый проект отсутствует", not any(p["id"] == pid for p in st_reset["projects"]))
    c, j, _ = adm.req("POST", "/api/restore", zraw, raw=True, ctype="application/zip")
    check("восстановление ZIP-комплекта 200", c == 200 and j.get("ok"), (c, j))
    if j.get("relogin"): adm.login("admin")
    st_rest = adm.state()
    check("проект восстановлен из комплекта", any(p["id"] == pid for p in st_rest["projects"]))
    check("задача восстановлена из комплекта", any(t["id"] == tid for t in st_rest["tasks"]))
    c, data, _ = adm.req("GET", "/api/files/%s/1" % did)
    check("файл восстановлен побайтно", c == 200 and data == body1)
    ver = next(v for d in st_rest["docs"] if d["id"] == did for v in d["versions"] if v["v"] == 1)
    check("SHA-256 восстановленной версии совпадает", ver.get("sha256") == sha(body1))

    print("== E. Архив проекта вместо разрушительного каскада (BUG-011) ==")
    r, c, j = adm.res("project.delete", id=pid)
    check("project.delete архивирует, а не удаляет", c == 200 and r["status"] == "Архивный", (c, j))
    st_arch = adm.state()
    check("задачи архивного проекта сохранены", any(t["id"] == tid for t in st_arch["tasks"]))
    check("документы архивного проекта сохранены", any(d["id"] == did for d in st_arch["docs"]))
    c, data, _ = adm.req("GET", "/api/files/%s/1" % did)
    check("файл архивного проекта доступен", c == 200 and data == body1)
    c, j, _ = adm.rpc("task.comment", id=tid, text="нельзя")
    check("изменение задачи архивного проекта заблокировано", c in (400, 403), (c, j))
    c, j, _ = adm.rpc("project.update", id=pid, name="нельзя")
    check("изменение архивного проекта заблокировано", c in (400, 403), (c, j))
    hist = [e for e in st_arch["events"] if (e.get("details") or {}).get("event") == "PROJECT_ARCHIVED"]
    check("архивирование зафиксировано в журнале", bool(hist))
    r, c, j = adm.res("project.unarchive", id=pid)
    check("возврат из архива восстанавливает прежний статус", c == 200 and r["status"] == "Инициатива", (c, j))
    r, c, j = adm.res("task.comment", id=tid, text="После возврата из архива")
    check("после возврата задача снова редактируется", c == 200, (c, j))

    print("== E. Хранилище файлов: осиротевшие файлы не накапливаются ==")
    r, c, j = adm.res("doc.create", projectId=pid, title="Файл для сброса", type="ТЗ", fileName="orphan.txt")
    oid = r["id"]
    c, j, _ = adm.req("POST", "/api/files/%s/1?name=orphan.txt" % oid, b"orphan-body" * 100,
                      raw=True, ctype="application/octet-stream")
    opath = srv.file_path(oid, 1)
    check("файл версии опубликован", c == 200 and os.path.isfile(opath), (c, opath))
    adm.rpc("admin.reset")
    check("сброс демо-набора удаляет осиротевшие файлы", not os.path.exists(opath), opath)
    st = adm.state()
    linked = {"%s_v%d.bin" % (re.sub(r"[^A-Za-z0-9_\-]", "", d["id"]), int(v["v"]))
              for d in st["docs"] for v in d.get("versions", []) if v.get("stored")}
    left = [n for n in os.listdir(srv.FILES_DIR) if not n.startswith(".")]
    check("в хранилище нет файлов без ссылок в БД",
          all(n.split(".bin", 1)[0] + ".bin" in linked for n in left), left[:5])

    adm.rpc("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()

# TR: DATA-02, OPS-01, OPS-02
# FIX: BUG-005, BUG-006, BUG-007, BUG-011
