#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Откат БД, файлов и конфигурации к резервному комплекту (L-05, ТТ-2 §7.6).

Ограничение L-05: «откат БД при смене схемы выполняется восстановлением копии вручную;
автоматический откат возможен только при совпадении схемы». Закрывается так:
  * перед применением миграций программа сама снимает копию «до миграции»
    (schema — версия, которую покидаем), поэтому точка возврата есть всегда;
  * `SUP-IP.exe --rollback-db <файл>` возвращает БД, файлы и конфигурацию одной командой,
    предварительно снимая копию текущего состояния («до отката»), и приводит метку схемы
    к версии копии — следующий запуск применит миграции заново.

Проверяется без СУБД: формат комплекта, отказы (нет файла, мусор, нет manifest,
копия из более новой версии, повреждённые SHA-256), наличие входа --rollback-db.
С СУБД (SUPIP_DSN или supip.ini): фактическое восстановление данных, копия «до отката»,
метка схемы, событие M15, автоматическая копия перед миграцией, коды возврата CLI.

Запуск: python3 tests/rollback_test.py [--dsn "host=... dbname=... user=... password=..."]
TR: AT-07
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
SERVER = os.path.join(APP, "server.py")
ok = fail = skip = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        print("  FAIL " + name + ("  " + str(extra) if extra else ""))


def skipped(name, why):
    global skip
    skip += 1
    print("  --  " + name + " (пропуск: " + why + ")")


def load_server():
    spec = importlib.util.spec_from_file_location("supip_server_rollback_test", SERVER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def source():
    with open(SERVER, encoding="utf-8") as f:
        return f.read()


def zip_with_manifest(path, manifest, tables=None, cfg=None):
    """Минимальный комплект для проверок формата: только manifest обязателен."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("tables.json", json.dumps(tables or {}, ensure_ascii=False))
        z.writestr("config.json", json.dumps(cfg or {}, ensure_ascii=False))
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("SUPIP_DSN", ""))
    a = ap.parse_args()
    if a.dsn:
        os.environ["SUPIP_DSN"] = a.dsn

    srv = load_server()
    tmp = tempfile.mkdtemp(prefix="rollback-test-")
    try:
        print("== A. Формат комплекта и отказы (без СУБД) ==")
        try:
            srv.rollback_db(None, os.path.join(tmp, "нет-такого.zip"))
            check("отсутствующий файл отклонён", False)
        except srv.RpcError as e:
            check("отсутствующий файл отклонён", e.code == "BACKUP_BAD", e.code)

        junk = os.path.join(tmp, "junk.zip")
        with open(junk, "wb") as f:
            f.write(b"this is not a backup at all")
        try:
            srv.rollback_db(None, junk)
            check("мусорный файл отклонён", False)
        except srv.RpcError as e:
            check("мусорный файл отклонён", e.code == "BACKUP_BAD", e.code)

        noman = os.path.join(tmp, "noman.zip")
        with zipfile.ZipFile(noman, "w") as z:
            z.writestr("tables.json", "{}")
        try:
            srv.rollback_db(None, noman)
            check("ZIP без manifest отклонён", False)
        except srv.RpcError as e:
            check("ZIP без manifest отклонён", e.code == "BACKUP_BAD", e.code)

        future = os.path.join(tmp, "future.zip")
        zip_with_manifest(future, {"format": "supip-backup-zip", "version": 1,
                                   "schema": srv.SCHEMA_VERSION + 1, "appVersion": "9.9.9"})
        try:
            srv.rollback_db(None, future)
            check("копия из более новой версии отклонена", False)
        except srv.RpcError as e:
            check("копия из более новой версии отклонена", e.code == "BACKUP_VERSION", e.code)

        src = source()
        check("вход --rollback-db объявлен", '"--rollback-db"' in src)
        check("коды возврата 2/3/4 описаны в обработчике",
              src.count('sys.exit(2 if e.status == 400 else 3)') >= 1 and "sys.exit(4)" in src)
        check("migrate снимает копию до применения миграций",
              "pre_migrate_backup(db, cur, cur_ver)" in src and "L-05" in src)
        readme = open(os.path.join(os.path.dirname(APP), "README.md"), encoding="utf-8").read()
        check("README описывает откат одной командой", "--rollback-db" in readme)

        print("== B. Восстановление на живой БД ==")
        dsn = os.environ.get("SUPIP_DSN") or srv.load_config().get("dsn", "")
        db = None
        if not dsn:
            skipped("откат на живой БД", "SUPIP_DSN не задан")
        else:
            db = srv.DB(dsn)
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=srv.psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("SELECT * FROM users WHERE role='admin' AND NOT blocked ORDER BY id LIMIT 1")
                    admin = dict(cur.fetchone())
                    cur.execute("SELECT id, name FROM projects ORDER BY id LIMIT 1")
                    row = cur.fetchone()
                conn.commit()
            finally:
                db.put(conn)

            bpath = os.path.join(tmp, "copy.zip")
            man = srv.make_backup_zip(db, admin, bpath)
            check("копия создана и открывается как ZIP", zipfile.is_zipfile(bpath))
            check("manifest копии содержит формат, схему и версию",
                  man.get("format") == "supip-backup-zip" and man.get("schema") == srv.SCHEMA_VERSION
                  and bool(man.get("appVersion")), man)
            check("в manifest перечислены таблицы, конфигурация и файлы",
                  bool(man.get("tables")) and bool(man.get("config")) and isinstance(man.get("files"), dict))
            with zipfile.ZipFile(bpath) as z:
                check("в комплекте есть tables/config/manifest",
                      {"tables.json", "config.json", "manifest.json"} <= set(z.namelist()))
                check("файлы комплекта лежат в files/",
                      all(n.startswith("files/") for n in z.namelist()
                          if n not in ("tables.json", "config.json", "manifest.json")))

            # Повреждённая копия: подмена tables.json внутри ZIP ломает SHA-256.
            broken = os.path.join(tmp, "broken.zip")
            with zipfile.ZipFile(bpath) as src_z, zipfile.ZipFile(broken, "w") as dst_z:
                for n in src_z.namelist():
                    data = src_z.read(n)
                    if n == "tables.json":
                        data = data.replace(b'"projects"', b'"projectsX"', 1)
                    dst_z.writestr(n, data)
            try:
                srv.rollback_db(db, broken)
                check("копия с расхождением SHA-256 отклонена", False)
            except srv.RpcError as e:
                check("копия с расхождением SHA-256 отклонена", e.code == "BACKUP_CORRUPT", e.code)

            # Порча данных и откат через CLI (проверяется сам вход, а не только функция).
            conn = db.get()
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE projects SET name='ИЗМЕНЕНО ПЕРЕД ОТКАТОМ' WHERE id=%s", (row["id"],))
                conn.commit()
            finally:
                db.put(conn)
            env = dict(os.environ)
            env.setdefault("PYTHONPATH", env.get("PYTHONPATH", ""))
            r = subprocess.run([sys.executable, "server.py", "--rollback-db", bpath], cwd=APP,
                               capture_output=True, text=True, timeout=300, env=env)
            check("CLI --rollback-db завершился кодом 0", r.returncode == 0,
                  (r.returncode, (r.stdout or r.stderr)[-300:]))
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=srv.psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("SELECT name FROM projects WHERE id=%s", (row["id"],))
                    restored = cur.fetchone()["name"]
                    cur.execute("SELECT v FROM meta WHERE k='schema'")
                    schema_now = int(cur.fetchone()["v"])
                    cur.execute("SELECT v FROM meta WHERE k='rollback_at'")
                    mark = cur.fetchone()
                    # Журнал M15 хранит текст события в action (колонки message нет).
                    cur.execute("SELECT COUNT(*) AS n FROM events WHERE ts > %s AND action ILIKE %s",
                                (int(srv.now_ms()) - 600000, "%восстановлен%"))
                    ev = cur.fetchone()["n"]
                conn.commit()
            finally:
                db.put(conn)
            check("данные восстановлены из комплекта", restored == row["name"], (restored, row["name"]))
            check("метка схемы равна версии копии", schema_now == man["schema"], (schema_now, man["schema"]))
            check("в meta зафиксирован факт отката", mark is not None)
            check("событие восстановления записано в журнал M15", ev >= 1, ev)
            safety = [p for p in os.listdir(srv.BACKUP_DIR) if p.startswith("before-rollback-")]
            check("копия состояния «до отката» сохранена", bool(safety), srv.BACKUP_DIR)

            # CLI: несуществующий и повреждённый файлы — разные коды возврата.
            r = subprocess.run([sys.executable, "server.py", "--rollback-db", os.path.join(tmp, "нет.zip")],
                               cwd=APP, capture_output=True, text=True, timeout=300, env=env)
            check("CLI: отсутствующий файл → код 2", r.returncode == 2, r.returncode)
            r = subprocess.run([sys.executable, "server.py", "--rollback-db", broken],
                               cwd=APP, capture_output=True, text=True, timeout=300, env=env)
            check("CLI: повреждённый комплект → код 3", r.returncode == 3, (r.returncode, r.stdout[-200:]))

            print("== C. Копия перед миграцией (автоматически) ==")
            before = set(os.listdir(srv.BACKUP_DIR))
            fake = srv.SCHEMA_VERSION + 1
            srv.MIGRATIONS[fake] = ["SELECT 1"]
            try:
                applied = srv.migrate(db)
                check("фиктивная миграция применена", fake in applied, applied)
                new_files = set(os.listdir(srv.BACKUP_DIR)) - before
                pre = [p for p in new_files if p.startswith("pre-migrate-")]
                check("перед миграцией снята копия pre-migrate-*.zip", bool(pre), sorted(new_files))
                if pre:
                    path = os.path.join(srv.BACKUP_DIR, pre[0])
                    with zipfile.ZipFile(path) as z:
                        pm = json.loads(z.read("manifest.json").decode("utf-8"))
                    check("в копии указана покидаемая версия схемы", pm.get("schema") == srv.SCHEMA_VERSION,
                          pm.get("schema"))
                    check("копия помечена как pre-migrate", pm.get("kind") == "pre-migrate", pm.get("kind"))
                    check("копия перед миграцией пригодна для отката", srv.rollback_db(db, path)["schema"] >= 1)
                    os.remove(path)
            finally:
                srv.MIGRATIONS.pop(fake, None)
                conn = db.get()
                try:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE meta SET v=%s WHERE k='schema'", (str(srv.SCHEMA_VERSION),))
                    conn.commit()
                finally:
                    db.put(conn)
            if db:
                try:
                    db.pool.closeall()
                except Exception:
                    pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\nИТОГ: %d ok, %d FAIL, %d пропущено" % (ok, fail, skip))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
