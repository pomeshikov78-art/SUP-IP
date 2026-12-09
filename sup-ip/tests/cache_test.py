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

    VOLATILE = ("sync",)

    def norm(b):
        """Снимок без полей, которые меняются от самого чтения.

        `sync.cursor`/`pending` отражают, сколько событий сессия уже забрала: чтение снимка
        само сдвигает курсор в БД, поэтому байтовая сверка кэша с пересборкой плавала
        (наблюдалось «cursor 83108 vs 83113» при одинаковой длине). Для сверки содержимого
        эти поля обнуляются; их числовой тип проверяется отдельно.
        """
        try:
            d = json.loads(b.decode("utf-8"))
        except Exception:
            return b
        if isinstance(d, dict) and isinstance(d.get("sync"), dict):
            d["sync"] = {k: (0 if k in ("cursor", "pending") else v) for k, v in d["sync"].items()}
        return json.dumps(d, ensure_ascii=False, sort_keys=True).encode("utf-8")

    def compare(label):
        for u in users():
            # Сверка атомарна: иначе фоновый планировщик уведомлений успевает записать
            # между чтением кэша и пересборкой, и проверка плавает (наблюдалось
            # «len 74725 vs 74725» — совпадала длина, менялось содержимое уведомлений).
            with db.wlock:
                got = cached_bytes(u)
                db.invalidate_state_cache()
                ref = cached_bytes(u)
                again = cached_bytes(u)
            # Сверка содержимого — по нормализованным байтам, затем отдельно типы курсора.
            same = norm(got) == norm(ref)
            diff = ""
            if not same:
                got, ref = norm(got), norm(ref)
                i = next((n for n in range(min(len(got), len(ref))) if got[n] != ref[n]), -1)
                if i >= 0:
                    diff = " · расхождение с байта %d: %r / %r" % (
                        i, got[max(0, i - 40):i + 40], ref[max(0, i - 40):i + 40])
            check("%s: кэш == БД (%s)" % (label, u["login"]), same,
                  "len %d vs %d%s" % (len(got), len(ref), diff))
            check("%s: повторный кэш (%s)" % (label, u["login"]), norm(again) == norm(ref))
            sync = json.loads(again.decode("utf-8")).get("sync") or {}
            check("%s: курсор синхронизации — число (%s)" % (label, u["login"]),
                  isinstance(sync.get("cursor"), int) and isinstance(sync.get("pending"), int), sync)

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

        # Перф-инварианты: запись не должна заставлять перечитывать 10 000 строк и заново
        # сериализовать весь реестр задач (иначе §9.1 на целевом объёме не выдерживается).
        def write_patched(fn, action="task.comment"):
            """Запись так, как её выполняет диспетчер: begin_write, коммит, перенос кэша строк."""
            with db.wlock:
                conn = db.get()
                try:
                    with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                        db.begin_write(action)
                        fn(cur)
                        db.bump(cur)
                    conn.commit()
                except Exception:
                    conn.rollback(); raise
                finally: db.put(conn)
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                    rev = db.rev(cur)
                    db.patch_rows_cache(cur, rev)
                conn.commit()
                return rev
            finally: db.put(conn)

        admin = next(u for u in users() if u["role"] == "admin")
        rev0 = write_patched(comment)
        check("строки переходят на ревизию без перечитывания",
              db._rows_cache is not None and db._rows_cache[0] == rev0 and not db._rows_dirty,
              (db._rows_cache[0] if db._rows_cache else None, rev0, db._rows_dirty))
        compare("после точечной записи с переносом кэша")
        cached_bytes(admin)
        frags_before = dict((db._frag_cache or (0, {}))[1].get("task") or {})
        check("фрагменты снимка построены и привязаны к ревизии",
              db._frag_cache is not None and db._frag_cache[0] == rev0, db._frag_cache and db._frag_cache[0])

        other = "cachet1"
        rev1 = write_patched(comment)
        frags_after = dict((db._frag_cache or (0, {}))[1].get("task") or {})
        cached_bytes(admin)
        frags_after = dict(db._frag_cache[1].get("task") or {})
        untouched = next((k for k in frags_after if k != other and k in frags_before), None)
        check("изменённая сущность пересобрана", frags_after.get(other) is not frags_before.get(other))
        check("фрагменты неизменённых сущностей переиспользованы",
              untouched is None or frags_after[untouched] is frags_before[untouched],
              "нет неизменённых сущностей" if untouched is None else "")

        # Операция, меняющая только журнал M15, не должна сбрасывать коллекции у всех сессий.
        content_before = db._content_rev
        db._coll_cache.clear(); db._coll_cache[("probe", db._content_rev, False)] = {"probe": True}
        def journal_only(cur):
            db.audit(cur, "AUDIT", "info", "u1", "tasks", "Проверка перф-инварианта", "Задача", "cachet1", {})
        epoch_before = db._content_epoch
        rev2 = write_patched(journal_only, action="directive.report")
        check("журнальная операция не двигает эпоху содержимого",
              db._content_epoch == epoch_before, (epoch_before, db._content_epoch))
        check("запись в журнал не двигает ревизию содержимого",
              db._content_rev == content_before, (content_before, db._content_rev, rev2))
        check("запись в журнал сохраняет кэш коллекций дельты",
              ("probe", db._content_rev, False) in db._coll_cache, list(db._coll_cache)[:3])
        db._coll_cache.pop(("probe", db._content_rev, False), None)
        compare("после записи в журнал")

        # Гонка «читатель увидел новую ревизию раньше, чем writer опубликовал содержимое»:
        # ревизия становится видна сразу после COMMIT, поэтому эпоха содержимого обязана
        # двигаться ДО фиксации — иначе клиент закэширует старые коллекции под новой ревизией.
        # Зонд — операция, меняющая содержимое коллекций (task.update): комментарий
        # коллекций не меняет и эпоху не двигает (проверка ниже).
        epoch_before = db._content_epoch
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                with db.wlock:
                    db.begin_write("task.update")
                    rev_tmp = db.bump(cur)
                    epoch_at_bump = db._content_epoch
                conn.rollback()
        finally:
            db.put(conn)
        db._change_log.pop(rev_tmp, None)
        check("эпоха содержимого двигается до COMMIT (гонка ревизии и кэша)",
              epoch_at_bump == epoch_before + 1, (epoch_before, epoch_at_bump))
        # Комментарий меняет только обсуждение задачи: коллекции снимка (каталоги, матрицы,
        # аналитика, стоимость) от него не зависят, поэтому эпоха содержимого не двигается.
        # Иначе каждое сообщение десяти сессий §9.1 заставляло всех пересобирать расширенные
        # коллекции — хвост задержек сохранения превышал порог 2 с (AT-09).
        epoch_before = db._content_epoch
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                with db.wlock:
                    db.begin_write("task.comment")
                    rev_tmp = db.bump(cur)
                    epoch_at_bump = db._content_epoch
                conn.rollback()
        finally:
            db.put(conn)
        db._change_log.pop(rev_tmp, None)
        check("комментарий не двигает эпоху содержимого (коллекции от него не зависят)",
              epoch_at_bump == epoch_before, (epoch_before, epoch_at_bump))
        db._coll_cache.clear()
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=S.psycopg2.extras.RealDictCursor) as cur:
                pol = S.access_policy(db, cur, admin); rp = S.role_perms_of(db, cur, admin)
                db._delta_collections(cur, admin, pol, rp, db.rev(cur), changed_kinds=["task"])
        finally:
            db.put(conn)
        keys = list(db._coll_cache)
        check("кэш коллекций дельты ключуется эпохой содержимого, а не ревизией",
              bool(keys) and all(k[1] == db._content_epoch for k in keys), keys[:2])
        # Проверки выше прогревают кэш «как есть»; дальнейшие сравнения начинают с чистого.
        db.invalidate_state_cache()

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
