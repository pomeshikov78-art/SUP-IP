#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания кэша снимка состояния (этап 3, PERF-01 / BUG-009).
TR: SYS-01

Запуск (нужна демо-база PostgreSQL, сервер не требуется):
  python3 tests/cache_test.py --dsn "dbname=supip user=supip password=supip host=127.0.0.1"

Проверяется: готовый JSON снимка и кэш строк после каждой записи побайтово совпадают
с прямым чтением БД для разных ролей; откат транзакции не оставляет следов в кэше;
прямой SQL по таблицам снимка сбрасывает кэш; конкурентные читатели во время записей
не получают повреждённый JSON. Все изменения выполняются на временных сущностях
(prefix CACHE) и удаляются в finally — демо-набор не мутирует.
"""
import argparse, json, os, sys, threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import server as S  # noqa: E402

PASS = FAIL = 0
def check(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  ok  " + name)
    else: FAIL += 1; print("FAIL  " + name + "  " + str(extra))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("SUPIP_DSN", "dbname=supip user=supip password=supip host=127.0.0.1"))
    args = ap.parse_args()
    S.RUN_PROFILE = "demo"
    db = S.DB(args.dsn)

    def users():
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM users WHERE id IN ('u1','u3','u5','u8') ORDER BY id")
                return [dict(r) for r in cur.fetchall()]
        finally: db.put(conn)

    def cached_bytes(u):
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                b = db.state_json(cur, u).data
            conn.commit(); return b
        finally: db.put(conn)

    def compare(label):
        for u in users():
            got = cached_bytes(u)
            db.invalidate_state_cache()
            ref = cached_bytes(u)
            check("%s: кэш == БД (%s)" % (label, u["login"]), got == ref, "len %d vs %d" % (len(got), len(ref)))
            check("%s: повторный кэш (%s)" % (label, u["login"]), cached_bytes(u) == ref)

    def write(fn):
        with db.wlock:
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                    fn(cur)
                    db.bump(cur)
                conn.commit()
            except Exception:
                conn.rollback(); raise
            finally: db.put(conn)

    try:
        compare("baseline")
        def create(cur):
            db.save_ent(cur, "project", dict(id="cachep1", code="CACHE-P1", name="Кэш-проект", cat="Разработка",
                        status="Инициатива", pm="u3", start="2026-01-01", end="2026-12-31", budgetHours=10,
                        team=["u3", "u5"], desc="", baseline={}, baselineAt=None, createdAt=S.now_ms()))
            db.save_ent(cur, "task", dict(id="cachet1", code="CACHE-T1", projectId="cachep1", title="Кэш-задача",
                        type="task", status="Новая", priority="Средний", assignee="u5", start="2026-01-01", end="2026-02-01",
                        planHours=1, progress=0, result="", blockReason="", desc="", deps=[], comments=[],
                        createdAt=S.now_ms(), createdBy="u3"))
        write(create)
        compare("после создания")

        def comment(cur):
            t = db.get_ent(cur, "task", "cachet1")
            t.setdefault("comments", []).append({"user": "u1", "ts": S.now_ms(), "text": "cache-check"})
            db.save_ent(cur, "task", t)
        write(comment)
        compare("после комментария")

        def rename(cur):
            t = db.get_ent(cur, "task", "cachet1")
            t["code"] = "CACHE-Z9"
            db.save_ent(cur, "task", t)
        write(rename)
        compare("после смены ключа сортировки")

        # откат: изменение не должно попасть в кэш следующей ревизии
        with db.wlock:
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                    t = db.get_ent(cur, "task", "cachet1")
                    t["title"] = "ОТКАЧЕНО"
                    db.save_ent(cur, "task", t)
                    raise RuntimeError("rollback")
            except RuntimeError:
                conn.rollback()
            finally: db.put(conn)
        write(comment)
        compare("после отката и следующей записи")
        conn = db.get()
        with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
            t = db.get_ent(cur, "task", "cachet1")
        conn.commit(); db.put(conn)
        check("откатанное изменение не применено", t["title"] != "ОТКАЧЕНО", t["title"])

        # прямой SQL по таблице снимка + явный сброс (как в _tpl_seed_cur / restore)
        def raw(cur):
            cur.execute("UPDATE projects SET name='Кэш-проект raw' WHERE id='cachep1'")
            db.invalidate_state_cache()
        write(raw)
        compare("после прямого SQL")

        # конкурентные читатели во время записей
        errs = []; stop = [False]
        def reader():
            u = users()[0]
            while not stop[0]:
                try: json.loads(cached_bytes(u))
                except Exception as e: errs.append(str(e))
        th = threading.Thread(target=reader, daemon=True); th.start()
        for _ in range(5): write(comment)
        stop[0] = True; th.join(timeout=5)
        check("читатели во время записей без ошибок", not errs, errs[:3])
        compare("после конкурентных записей")

        def delete(cur):
            db.del_ent(cur, "task", "cachet1")
            db.del_ent(cur, "project", "cachep1")
        write(delete)
        compare("после удаления")
    finally:
        with db.wlock:
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("DELETE FROM tasks WHERE id='cachet1'")
                    cur.execute("DELETE FROM projects WHERE id='cachep1'")
                    db.invalidate_state_cache()
                    db.bump(cur)
                conn.commit()
            finally: db.put(conn)
    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
