#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Регрессии аудита v1.40.0 (выпуск 1.41.0): юнит-проверки БЕЗ стенда и PostgreSQL.

P1: read_body — абсолютный бюджет, минимальная скорость, обрыв; семафор восстановлений.
P2: 413 отдельно от 400; модель прав M16 (mcan); контракт run_acceptance (rc ⇔ ok,
    байтовый TimeoutExpired.stdout).
P3: ETag различает замену файла того же размера в той же секунде.

Запуск: python3 tests/p1_p2_regression_test.py   (нужен только psycopg2 для импорта server)
"""
import importlib.util
import io
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)

PASS = FAIL = 0


def check(name, cond, extra=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print('  ok  ' + name)
    else:
        FAIL += 1
        print('FAIL  ' + name + '  ' + str(extra))


import supip_web  # noqa: E402


class FakeSock:
    def __init__(self):
        self.timeouts = []

    def settimeout(self, t):
        self.timeouts.append(t)


class DripReader:
    """Отдаёт по chunk байт с паузой pause — имитация медленного клиента."""

    def __init__(self, data, chunk=1, pause=0.0):
        self.data, self.pos, self.chunk, self.pause = data, 0, chunk, pause

    def read(self, n):
        if self.pause:
            time.sleep(self.pause)
        if self.pos >= len(self.data):
            return b''
        out = self.data[self.pos:self.pos + min(n, self.chunk)]
        self.pos += len(out)
        return out


print('== P1: read_body — абсолютный бюджет, скорость, обрыв ==')
sock = FakeSock()
got = supip_web.read_body(sock, io.BytesIO(b'x' * 1000), 1000, time.monotonic() + 5)
check('обычное чтение принимает ровно n байт', got == 1000, got)
check('пер-чтение тайм-аут ограничен остатком бюджета', sock.timeouts and all(t <= 5.01 for t in sock.timeouts))
try:
    supip_web.read_body(FakeSock(), io.BytesIO(b'x' * 10), 100, time.monotonic() + 5)
    check('обрыв тела → BodyError TRUNCATED', False)
except supip_web.BodyError as e:
    check('обрыв тела → BodyError TRUNCATED', e.code == 'TRUNCATED', e.code)
try:
    # Клиент передаёт по байту каждые 30 мс; абсолютный бюджет 100 мс исчерпывается
    # раньше, чем тело (100 байт) будет принято — пауза между чтениями мала.
    supip_web.read_body(FakeSock(), DripReader(b'x' * 100, 1, 0.03), 100, time.monotonic() + 0.1)
    check('медленная передача → BodyError TIMEOUT по абсолютному бюджету', False)
except supip_web.BodyError as e:
    check('медленная передача → BodyError TIMEOUT по абсолютному бюджету', e.code == 'TIMEOUT', e.code)
try:
    supip_web.read_body(FakeSock(), DripReader(b'x' * 100, 1, 0.01), 100,
                        time.monotonic() + 10, min_rate=10**6, grace=0)
    check('скорость ниже минимума → BodyError RATE_TOO_LOW', False)
except supip_web.BodyError as e:
    check('скорость ниже минимума → BodyError RATE_TOO_LOW', e.code == 'RATE_TOO_LOW', e.code)
buf = bytearray()
supip_web.read_body(FakeSock(), io.BytesIO(b'abcdef'), 6, time.monotonic() + 5, consume=buf.extend)
check('consume получает все куски (потоковая запись)', bytes(buf) == b'abcdef')

print('== P1: семафор восстановлений и упразднение SUPIP_HTTP_UPLOAD_TIMEOUT ==')
import server  # noqa: E402

check('предел параллельных восстановлений по умолчанию 2', server.RESTORE_CONCURRENCY == 2)
a = server.RESTORE_SEM.acquire(blocking=False)
b = server.RESTORE_SEM.acquire(blocking=False)
c = server.RESTORE_SEM.acquire(blocking=False)
check('третий параллельный restore не получает слот', a and b and not c)
server.RESTORE_SEM.release()
server.RESTORE_SEM.release()
check('HTTP_UPLOAD_TIMEOUT упразднён (заменён размер-зависимым бюджетом)',
      not hasattr(server, 'HTTP_UPLOAD_TIMEOUT'))
check('бюджет ordinary-тела ограничен сверху', server.HTTP_BODY_MAX_S == 120)

print('== P2: 413 отдельно от 400 (body) ==')


def mkhandler(cl, data=b''):
    h = object.__new__(server.App)
    h.headers = {'Content-Length': cl}
    h.connection = FakeSock()
    h.rfile = io.BytesIO(data)
    return h


for cl, status, code in (('abc', 400, 'BAD_LENGTH'), ('-5', 400, 'BAD_RANGE'),
                         (str(server.MAX_BODY + 1), 413, 'BODY_TOO_BIG')):
    try:
        mkhandler(cl).body()
        check('Content-Length=%s → %d %s' % (cl, status, code), False)
    except server.RpcError as e:
        check('Content-Length=%s → %d %s' % (cl, status, code),
              e.status == status and e.code == code, (e.status, e.code))
check('корректное малое тело читается', mkhandler('4', b'abcd').body() == b'abcd')
h = mkhandler(str(server.MAX_BODY + 1), b'x' * 100)
try:
    h.body()
except server.RpcError:
    pass
check('413 не читает тело (rfile не тронут)', h.rfile.tell() == 0, h.rfile.tell())

print('== P2: модель прав M16 (mcan) ==')
# Подменяем видимость и матрицу: проверяем именно порядок разрешения, а не БД.
server.meeting_visible = lambda db, cur, user, m, policy=None: True
MP = {'participant': ['view'], 'assignee': ['view', 'control']}
server.meet_perms_of = lambda db, cur: MP
MEET_CALLS = []


class FakeDB:
    def __init__(self, directives):
        self._d = directives

    def directives(self, cur, order='code', meeting_id=None):
        MEET_CALLS.append(meeting_id)
        return [t for t in self._d
                if meeting_id is None or (t.get('directive') or {}).get('meetingId') == meeting_id]


def task(assignee=None, checker=None, controller=None, co=None, mid='m1'):
    return {'assignee': assignee,
            'directive': {'meetingId': mid, 'checker': checker, 'controller': controller,
                          'coassignees': co or []}}


def meeting(**kw):
    m = {'id': 'm1', 'meetRoles': {'u9': 'participant', 'u8': 'participant'}}
    m.update(kw)
    return m


U9 = {'id': 'u9', 'role': 'exec'}
U8 = {'id': 'u8', 'role': 'exec'}
db = FakeDB([task(assignee='u9')])
check('исполнитель назначен → control разрешён (матрица participant права не даёт)',
      server.mcan(db, None, U9, 'control', meeting()) is True)
check('отбор поручений передан в SQL-слой по meetingId', 'm1' in MEET_CALLS, MEET_CALLS)
check('не связанный с поручением пользователь → отказ',
      server.mcan(db, None, U8, 'control', meeting()) is False)
for role, t in (('соисполнитель', task(co=['u9'])), ('проверяющий', task(checker='u9')),
                ('контролёр', task(controller='u9'))):
    check('%s назначен → control разрешён' % role,
          server.mcan(FakeDB([t]), None, U9, 'control', meeting()) is True)
check('поручение другого совещания не даёт права',
      server.mcan(FakeDB([task(assignee='u9', mid='m2')]), None, U9, 'control', meeting()) is False)
check('персональный запрет абсолютен (назначение не отменяет)',
      server.mcan(db, None, U9, 'control', meeting(meetRights={'u9': []})) is False)
check('матрица роли даёт право без назначения',
      server.mcan(FakeDB([]), None, U9, 'control', meeting(meetRoles={'u9': 'assignee'})) is True)
check('назначение не расширяет другие права (editCard)',
      server.mcan(db, None, U9, 'editCard', meeting()) is False)
server.meeting_visible = lambda db, cur, user, m, policy=None: False
check('невидимое совещание → отказ даже для назначенного',
      server.mcan(db, None, U9, 'control', meeting()) is False)
server.meeting_visible = lambda db, cur, user, m, policy=None: True

print('== P3: ETag различает замену файла того же размера в той же секунде ==')


class FakeHandler:
    def __init__(self):
        self.headers = {}
        self.sent = []
        self.body = b''
        self.wfile = self

    def write(self, b):
        self.body += b

    def _headers(self, status, ctype, length, extra=None, cache=None):
        self.sent.append((status, extra or {}, cache))

    def date_time_string(self, t=None):
        return 'Date'


with tempfile.TemporaryDirectory() as td:
    p = os.path.join(td, 'a.js')
    base = 1_700_000_000 * 10**9   # фиксированная секунда: детерминированный тест
    with open(p, 'wb') as f:
        f.write(b'aaaa')
    os.utime(p, ns=(base, base + 500_000_000))
    h1 = FakeHandler()
    supip_web.static_response(h1, '/a.js', td)
    etag1 = h1.sent[0][1].get('ETag')
    with open(p, 'wb') as f:
        f.write(b'bbbb')           # тот же размер, та же секунда
    os.utime(p, ns=(base, base + 500_001_000))
    h2 = FakeHandler()
    supip_web.static_response(h2, '/a.js', td)
    etag2 = h2.sent[0][1].get('ETag')
    check('ETag различает замену того же размера в той же секунде', etag1 != etag2, (etag1, etag2))
    h3 = FakeHandler()
    h3.headers = {'If-None-Match': etag2}
    supip_web.static_response(h3, '/a.js', td)
    check('актуальный If-None-Match → 304', h3.sent[0][0] == 304)
    h4 = FakeHandler()
    h4.headers = {'If-None-Match': etag1}
    supip_web.static_response(h4, '/a.js', td)
    check('устаревший If-None-Match → 200 с новым содержимым',
          h4.sent[0][0] == 200 and h4.body == b'bbbb', h4.sent[0][0])

print('== P2: контракт run_acceptance (rc ⇔ ok всего протокола, байты TimeoutExpired) ==')
spec = importlib.util.spec_from_file_location('run_acceptance', os.path.join(ROOT, 'tools', 'run_acceptance.py'))
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)
_argv = sys.argv
try:
    with tempfile.TemporaryDirectory() as td:
        # A: объединение с упавшим сохранённым набором при --only успешного.
        out = os.path.join(td, 'p.json')
        prev = {'started_at': 'prev', 'excluded': [], 'suites': {
            'bad_suite.py': {'command': ['x'], 'returncode': 1, 'passed': 0, 'failed': 1,
                             'seconds': 0, 'ran_at': '', 'log_tail': 'FAIL  x',
                             'checks': [{'name': 'x', 'passed': False, 'detail': ''}]}}}
        with open(out, 'w', encoding='utf-8') as f:
            json.dump(prev, f)
        ra.DEFAULT_SUITES = [('good_suite.py', [sys.executable, '-c', "print('  ok  one')"])]
        sys.argv = ['run_acceptance.py', '--out', out, '--only', 'good_suite.py']
        rc = ra.main()
        d = json.load(open(out, encoding='utf-8'))
        check('--only: упавший сохранённый набор → rc ≠ 0', rc != 0, rc)
        check('--only: ok протокола False', d['ok'] is False)
        # B: тайм-аут набора — обработчик не падает на байтовом stdout.
        out2 = os.path.join(td, 'p2.json')
        ra.DEFAULT_SUITES = [('slow_suite.py', [sys.executable, '-c',
                             "import time; print('  ok  partial', flush=True); time.sleep(30)"])]
        sys.argv = ['run_acceptance.py', '--out', out2, '--timeout', '1']
        rc = ra.main()
        d = json.load(open(out2, encoding='utf-8'))
        s = d['suites']['slow_suite.py']
        check('тайм-аут набора обработан без TypeError (rc=-1)', s['returncode'] == -1, s['returncode'])
        check('TIMEOUT записан в протокол', 'TIMEOUT' in s['log_tail'])
        check('rc ≠ 0 при тайм-ауте', rc != 0, rc)
        # C: полностью успешный прогон → rc 0.
        out3 = os.path.join(td, 'p3.json')
        ra.DEFAULT_SUITES = [('good_suite.py', [sys.executable, '-c', "print('  ok  one')"])]
        sys.argv = ['run_acceptance.py', '--out', out3]
        rc = ra.main()
        d = json.load(open(out3, encoding='utf-8'))
        check('успешный прогон → rc 0 и ok True', rc == 0 and d['ok'] is True, (rc, d['ok']))
finally:
    sys.argv = _argv

print('\nИТОГ: %d ok, %d FAIL' % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
