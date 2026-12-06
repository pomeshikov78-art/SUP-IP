#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания фонового планировщика уведомлений на большом объёме задач.
Запуск:  python3 tests/notif_cycle_test.py [--dsn "host=... dbname=supip user=... password=..."]
         DSN берётся из --dsn, затем из SUPIP_DSN, затем из supip.ini.

Причина набора — превышение порога ТТ-2 §9.1 по классу «сохранение» (2 с) на целевом
объёме 10 000 задач: фоновый цикл планировщика обходил все задачи одной транзакцией
под глобальной блокировкой записи (db.wlock) и удерживал её ~5 с, а суточная
дедупликация выполнялась 10 000 холостыми INSERT ... ON CONFLICT DO NOTHING.
Интерактивное сохранение карточки ждало конца цикла (замер max до 7,1 с).

Проверяется:
  A. постраничный обход (notification_tasks_cur с курсором) не теряет задачи на границах
     страниц и доставляет ровно тот же состав, что и сплошной обход (notification_cycle_cur);
  B. дедупликация в запросе эквивалентна ON CONFLICT: повторный цикл не доставляет ничего;
  C. ревизия публикуется один раз за цикл (иначе кэш снимков сбрасывается десятки раз);
  D. блокировка записи удерживается короткими интервалами: ожидание захвата db.wlock
     параллельной «интерактивной» записью не превышает 0,5 с при 250 задачах;
  E. просрочка и истечение срока различаются типом уведомления;
  F. наступивший срок пересмотра риска не срывает цикл (колонка review в выборке шага 4);
  G. стенд убирается полностью (задачи, риск и уведомления с префиксом NCT).

Свидетельство: docs/protocols/load-acceptance.json (класс save), отчёт
docs/ОТЧЕТ-УГЛУБЛЕНИЕ-M00-M15.md §9.1. Только стандартная библиотека и psycopg2.
"""
import argparse, importlib.util, os, sys, threading, time
import psycopg2.extras

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "server.py")
PREFIX = "nct"
N_TASKS = 250          # заведомо больше страницы NOTIF_CYCLE_BATCH
LOCK_LIMIT_S = 0.5     # допустимое ожидание блокировки записи интерактивной операцией

ok = fail = 0


def cur_of(conn):
    """Серверные обработчики читают строки по имени колонки."""
    return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print("  ok  " + name)
    else:
        fail += 1; print("FAIL  " + name + ("  — " + str(extra) if extra else ""))


def load_server():
    spec = importlib.util.spec_from_file_location("supip_server_notif_cycle_test", SERVER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def seed_tasks(srv, db, n, end_offset=-3, first=0, prefix=PREFIX):
    """Задачи стенда напрямую в БД: просроченные, с исполнителем, без уведомлений.

    Свой префикс нужен разделу с имитацией параллельного цикла: он не должен снимать
    уведомления основного стенда (иначе соседний цикл доставляет и их тоже)."""
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            cur.execute("SELECT id FROM users WHERE role='exec' ORDER BY id LIMIT 1")
            ex = cur.fetchone()["id"]
            cur.execute("SELECT id FROM projects ORDER BY id LIMIT 1")
            pid = cur.fetchone()["id"]
            now = int(time.time() * 1000)
            ids = ["%st%04d" % (prefix, i) for i in range(first, first + n)]
            for k, tid in enumerate(ids):
                cur.execute(
                    'INSERT INTO tasks(id,code,project_id,title,status,priority,assignee,start,"end",'
                    'plan_hours,progress,created_at,revision) '
                    "VALUES(%s,%s,%s,%s,'В работе','Средний',%s,%s,%s,8,10,%s,1) ON CONFLICT (id) DO NOTHING",
                    (tid, "NCT-%04d" % (first + k), pid, "Задача планировщика %d" % k, ex,
                     srv.D(-30), srv.D(end_offset), now))
            cur.execute("DELETE FROM notifications WHERE obj='Задача' AND obj_id LIKE %s", (prefix + "t%",))
        conn.commit()
        return ids
    finally:
        db.put(conn)


def cleanup(srv, db):
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            cur.execute("DELETE FROM notifications WHERE obj='Задача' AND obj_id LIKE %s", (PREFIX + "t%",))
            cur.execute("DELETE FROM tasks WHERE id LIKE %s", (PREFIX + "t%",))
            cur.execute("SELECT count(*) AS n FROM tasks WHERE id LIKE %s", (PREFIX + "t%",))
            left_t = cur.fetchone()["n"]
            cur.execute("SELECT count(*) AS n FROM notifications WHERE obj_id LIKE %s", (PREFIX + "t%",))
            left_n = cur.fetchone()["n"]
            cur.execute("UPDATE meta SET v=(v::bigint+1)::text WHERE k='rev'")
        conn.commit()
        return left_t, left_n
    finally:
        db.put(conn)


def notif_keys(db, ids):
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            cur.execute("SELECT obj_id, type FROM notifications WHERE obj='Задача' AND obj_id = ANY(%s)", (ids,))
            return {(r["obj_id"], r["type"]) for r in cur.fetchall()}
    finally:
        db.put(conn)


class BumpCounter:
    """Считает публикации ревизии, сделанные этим процессом.

    Глобальную ревизию (meta.rev) для проверки «один bump за цикл» сравнивать нельзя:
    на стенде параллельно работает фоновый планировщик сервера, и его цикл добавляет
    собственные публикации. Набор же проверяет именно свой цикл, поэтому считает
    вызовы db.bump в своём процессе."""

    def __init__(self, db):
        self.n = 0
        self._orig = db.bump

        def counted(cur):
            v = self._orig(cur)
            self.n += 1
            return v

        db.bump = counted

    def take(self):
        n, self.n = self.n, 0
        return n


def rev_of(db):
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            return db.rev(cur)
    finally:
        db.put(conn)


def lock_probe(db, stop, waits):
    """Имитация интерактивной записи: замеряет ожидание захвата блокировки записи."""
    while not stop.is_set():
        t0 = time.time()
        with db.wlock:
            held = time.time() - t0
        waits.append(held)
        time.sleep(0.005)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("SUPIP_DSN", ""))
    ap.add_argument("--base", default="http://127.0.0.1:8000",
                    help="принимается для единообразия запуска наборов; набор работает напрямую с БД")
    a = ap.parse_args()
    srv = load_server()
    dsn = a.dsn or srv.load_config().get("dsn", "")
    if not dsn:
        print("SKIP: не задан DSN PostgreSQL")
        return 0
    db = srv.DB(dsn)
    print("== A. Постраничный обход задач планировщиком ==")
    ids = seed_tasks(srv, db, N_TASKS)
    check("стенд создан: %d просроченных задач" % N_TASKS, len(ids) == N_TASKS)
    r0 = rev_of(db)
    counter = BumpCounter(db)
    # Часть задач мог доставить фоновый планировщик сервера, пока мы готовили стенд:
    # считаем «своё + уже доставленное», иначе параллельный цикл выглядит как потеря.
    already = len(notif_keys(db, ids))
    delivered = srv.notification_cycle(db)
    bumps = counter.take()
    keys = notif_keys(db, ids)
    check("доставлены уведомления по всем задачам стенда", already + delivered >= N_TASKS and len(keys) >= N_TASKS,
          "доставлено циклом %s, уже было %s, уведомлений %s" % (delivered, already, len(keys)))
    check("задачи не теряются на границах страниц (шаг %d)" % srv.NOTIF_CYCLE_BATCH,
          {i for i, _t in keys} >= set(ids), "покрыто %d из %d" % (len({i for i, _t in keys}), len(ids)))
    check("ревизия опубликована один раз за цикл", bumps == 1,
          "публикаций за цикл %s (ревизия %s → %s)" % (bumps, r0, rev_of(db)))

    print("\n== B. Дедупликация в запросе эквивалентна ON CONFLICT ==")
    again = srv.notification_cycle(db)
    bumps_again = counter.take()
    check("повторный цикл не доставляет повторных уведомлений", again == 0, "доставлено %s" % again)
    check("повторный цикл не поднимает ревизию", bumps_again == 0,
          "публикаций за цикл %s (ревизия %s)" % (bumps_again, rev_of(db)))
    # сплошной обход (путь M14 notif.tick) на том же составе — в откатываемой транзакции.
    # Состав сравниваем с прочитанным прямо перед этим: между проверками мог успеть
    # сработать фоновый планировщик сервера.
    keys_now = notif_keys(db, ids)
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            cur.execute("DELETE FROM notifications WHERE obj='Задача' AND obj_id LIKE %s", (PREFIX + "t%",))
            full = srv.notification_cycle_cur(db, cur)
            cur.execute("SELECT obj_id, type FROM notifications WHERE obj='Задача' AND obj_id = ANY(%s)", (ids,))
            full_keys = {(r["obj_id"], r["type"]) for r in cur.fetchall()}
        conn.rollback()
    finally:
        db.put(conn)
    check("сплошной и постраничный обход дают одинаковый состав", full_keys == keys_now and full >= N_TASKS,
          "сплошной %s, постраничный %s" % (len(full_keys), len(keys_now)))

    print("\n== C. Блокировка записи удерживается короткими интервалами ==")
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            cur.execute("DELETE FROM notifications WHERE obj='Задача' AND obj_id LIKE %s", (PREFIX + "t%",))
        conn.commit()
    finally:
        db.put(conn)
    stop = threading.Event(); waits = []
    probe = threading.Thread(target=lock_probe, args=(db, stop, waits), daemon=True)
    probe.start()
    t0 = time.time()
    got = srv.notification_cycle(db)
    wall = time.time() - t0
    time.sleep(0.05); stop.set(); probe.join(timeout=5)
    worst = max(waits) if waits else 0.0
    check("интерактивная запись не ждёт конца цикла (ожидание ≤ %.1f с)" % LOCK_LIMIT_S,
          bool(waits) and worst <= LOCK_LIMIT_S, "max ожидание %.3f с, цикл %.3f с" % (worst, wall))
    # Фоновый планировщик сервера идёт параллельно набору и может забрать часть задач
    # раньше нас. Критерий приёмки — все задачи стенда получили уведомление ровно один раз
    # за сутки; на это даётся до трёх циклов, как и в работе планировщика (период 30 с).
    # Условие выхода — покрытие, а не счётчик «своих» доставок: часть задач мог доставить
    # параллельный цикл сервера.
    covered = notif_keys(db, ids)
    cycles = 1
    while len(covered) < N_TASKS and cycles < 3:
        cycles += 1
        time.sleep(0.2)
        got += srv.notification_cycle(db)
        covered = notif_keys(db, ids)
    check("цикл под нагрузкой доставил все уведомления",
          len({i for i, _t in covered} & set(ids)) == N_TASKS and len(covered) == N_TASKS,
          "доставлено циклов: %d, всего %s, покрыто %d из %d, дублей %d"
          % (cycles, got, len({i for i, _t in covered} & set(ids)), N_TASKS, len(covered) - N_TASKS))

    print("\n== E. Параллельный цикл планировщика сервера ==")
    # Детерминированная имитация того, что на стенде делает фоновый планировщик: соседний
    # цикл успевает доставить часть стенда раньше нашего. Прежние критерии («доставлено
    # циклом ≥ N» и «глобальная ревизия выросла ровно на 1») на такой картине падали —
    # ровно это и случилось в CI: «доставлено 200, уведомлений 250», «было 52459, стало
    # 52461». Теперь проверяются инварианты: покрытие задач и число публикаций своего цикла.
    par_ids = seed_tasks(srv, db, N_TASKS, first=N_TASKS + 10, prefix="nctp")
    r_before_par = rev_of(db)
    neigbour = srv.notification_cycle(db)          # это сделал бы планировщик сервера
    # 50 задач «пришли позже» — свой префикс, чтобы постановка не снимала уведомления
    # соседнего стенда (иначе наш цикл доставил бы и их, и картина была бы не та)
    extra_ids = seed_tasks(srv, db, 50, first=2 * N_TASKS + 10, prefix="nctq")
    counter_par = BumpCounter(db)
    mine = srv.notification_cycle(db)              # наш цикл при частично готовом стенде
    bumps_par = counter_par.take()
    r_after_par = rev_of(db)
    par_keys = notif_keys(db, par_ids + extra_ids)
    check("при параллельном цикле задачи стенда всё равно покрыты",
          len({i for i, _t in par_keys}) == N_TASKS + 50, "покрыто %d из %d, дублей %d"
          % (len({i for i, _t in par_keys}), N_TASKS + 50, len(par_keys) - len({i for i, _t in par_keys})))
    # Публикация одна на цикл: соседний цикл мог забрать часть задач, но наш публикует
    # ревизию один раз — и глобальная ревизия поэтому выросла на 2, а не на 1.
    check("свой цикл публикует ревизию один раз и при параллельном цикле", bumps_par == 1,
          "публикаций %s, доставлено %s" % (bumps_par, mine))
    # Для сравнения — что сказали бы прежние критерии на этой же картине.
    print("  (соседний цикл доставил %s; прежние критерии здесь: «доставлено %d ≥ %d» — %s; "
          "«ревизия %d → %d, ждали +1» — %s)"
          % (neigbour, mine, N_TASKS, mine >= N_TASKS, r_before_par, r_after_par,
             r_after_par == r_before_par + 1))
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            cur.execute("DELETE FROM notifications WHERE obj='Задача' AND obj_id = ANY(%s)",
                        (par_ids + extra_ids,))
            cur.execute("DELETE FROM tasks WHERE id = ANY(%s)", (par_ids + extra_ids,))
        conn.commit()
    finally:
        db.put(conn)

    print("\n== D. Типы уведомлений и очистка стенда ==")
    keys2 = notif_keys(db, ids)
    check("просроченные задачи дают уведомление task.overdue",
          all(t == "task.overdue" for _i, t in keys2) and len(keys2) >= N_TASKS)
    due_ids = seed_tasks(srv, db, 3, end_offset=1, first=N_TASKS)
    srv.notification_cycle(db)
    due_keys = notif_keys(db, due_ids)
    check("задача со сроком «завтра» даёт уведомление task.due",
          len(due_keys) == 3 and all(t == "task.due" for _i, t in due_keys), sorted(due_keys))
    # Пересмотр рисков: шаг 4 цикла читал колонку review, которой не было в выборке,
    # и весь цикл падал с KeyError, не доходя до очередей утверждения и очистки.
    rid = PREFIX + "r0001"
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            cur.execute("SELECT id FROM users WHERE role='exec' ORDER BY id LIMIT 1")
            owner = cur.fetchone()["id"]
            cur.execute("SELECT id FROM projects ORDER BY id LIMIT 1")
            pid = cur.fetchone()["id"]
            cur.execute("INSERT INTO risks(id,code,title,cat,project_id,p,i,strategy,owner,status,review) "
                        "VALUES(%s,'NCT-Р-1','Риск планировщика','Технические',%s,3,3,'Снижение',%s,'Открыт',%s) "
                        "ON CONFLICT (id) DO NOTHING", (rid, pid, owner, srv.D(-1)))
            cur.execute("DELETE FROM notifications WHERE obj='Риск' AND obj_id=%s", (rid,))
        conn.commit()
    finally:
        db.put(conn)
    srv.notification_cycle(db)
    conn = db.get()
    try:
        with cur_of(conn) as cur:
            cur.execute("SELECT type FROM notifications WHERE obj='Риск' AND obj_id=%s", (rid,))
            risk_notif = [r["type"] for r in cur.fetchall()]
            cur.execute("DELETE FROM notifications WHERE obj='Риск' AND obj_id=%s", (rid,))
            cur.execute("DELETE FROM risks WHERE id=%s", (rid,))
        conn.commit()
    finally:
        db.put(conn)
    check("наступивший срок пересмотра риска даёт уведомление risk.review",
          risk_notif == ["risk.review"], risk_notif)
    left_t, left_n = cleanup(srv, db)
    check("стенд удалён полностью (задачи и уведомления)", left_t == 0 and left_n == 0,
          "осталось задач %s, уведомлений %s" % (left_t, left_n))

    print("\nИТОГО: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())