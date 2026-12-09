#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Испытания исправлений сводного реестра аудита (пункт 3 постановки, v1.39.0).

Проверяется то, что было замечаниями P1–P3:

  * P1  — в `static/services.js` нет `eval` и inline-обработчиков с подставленными данными:
          переходы идут через функции, клики — через делегированный слушатель по data-атрибутам;
  * P1  — HTTP-слой ограничивает одновременные запросы (503 при превышении) и время чтения;
  * P2  — HTTP 500 не раскрывает внутреннее исключение: клиенту код инцидента, подробности в журнал;
  * P2  — `api_num()` не падает с OverflowError: очень большие числа и длинные строки → 400;
  * P2  — `Content-Length` и `tail` разбираются единым валидатором: 400, а не 500;
  * P3  — статика кэшируется раздельно: JS/CSS с ETag и 304, документы — no-store, крупные файлы потоково;
  * P3  — версии зависимостей закреплены, CI ставит их из requirements-файлов.

Запуск при работающем сервере: python3 tests/audit_fixes_test.py --base http://127.0.0.1:8000
"""
import argparse
import importlib.util
import json
import os
import socket
import sys
import threading
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
SERVER = os.path.join(APP, 'server.py')
BASE = 'http://127.0.0.1:8000'
PASS = FAIL = 0


def check(name, cond, extra=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print('  ok  ' + name)
    else:
        FAIL += 1
        print('FAIL  ' + name + '  ' + str(extra)[:300])
    return bool(cond)


def load_server():
    """Загрузка server.py как модуля: нужны api_num/http_int/internal_error/Server."""
    path = os.path.join(APP, 'server.py')
    spec = importlib.util.spec_from_file_location('supip_server_audit', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules['supip_server_audit'] = mod
    spec.loader.exec_module(mod)
    return mod


class Client:
    def __init__(self):
        self.cookie = None

    def req(self, method, path, body=None, headers=None, raw=False):
        data = body
        if body is not None and not raw:
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None:
            r.add_header('Content-Type', 'application/json')
        if self.cookie:
            r.add_header('Cookie', self.cookie)
        for k, v in (headers or {}).items():
            r.add_header(k, v)
        try:
            resp = urllib.request.urlopen(r, timeout=60)
            status, hdrs, payload = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, hdrs, payload = e.code, e.headers, e.read()
        sc = hdrs.get('Set-Cookie')
        if sc and 'supip_sid=' in sc:
            self.cookie = 'supip_sid=' + sc.split('supip_sid=')[1].split(';')[0]
        try:
            return status, json.loads(payload.decode('utf-8')), hdrs
        except Exception:
            return status, payload, hdrs

    def login(self, login, password='demo'):
        return self.req('POST', '/api/login', {'login': login, 'password': password})


def err_code(j):
    return ((j or {}).get('error') or {}).get('code', '') if isinstance(j, dict) else ''


def test_server_units(S):
    print('== P2: числовые преобразования и HTTP-параметры (единицы модуля) ==')
    big = 10 ** 400
    try:
        S.api_num({'hours': big}, 'hours', label='Часы')
        check('api_num: огромное целое → RpcError, а не OverflowError', False, 'исключения нет')
    except S.RpcError as e:
        check('api_num: огромное целое → RpcError, а не OverflowError', e.code == 'NUMBER_RANGE', e.code)
    except OverfloError if False else Exception as e:            # noqa: F821 — защита от регресса
        check('api_num: огромное целое → RpcError, а не OverflowError', False, type(e).__name__)
    try:
        S.api_num({'hours': '9' * 200}, 'hours')
        check('api_num: строка-простыня из цифр отклоняется', False)
    except S.RpcError as e:
        check('api_num: строка-простыня из цифр отклоняется', e.code == 'NUMBER_RANGE', e.code)
    try:
        S.api_num({'hours': 'NaN'}, 'hours')
        check('api_num: NaN отклоняется', False)
    except S.RpcError as e:
        check('api_num: NaN отклоняется', e.code in ('VALIDATION', 'NUMBER_RANGE'), e.code)
    check('api_num: обычное число принимается', S.api_num({'hours': '12,5'}, 'hours') == 12.5)
    try:
        S.api_num({'hours': 'abc'}, 'hours')
        check('api_num: нечисловая строка → 400', False)
    except S.RpcError as e:
        check('api_num: нечисловая строка → 400', e.status == 400, e.status)

    check('http_int: корректное значение', S.http_int('42', 'Content-Length') == 42)
    for value, lo, hi, code in (('abc', 0, None, 'BAD_PARAM'), ('-1', 0, None, 'BAD_RANGE'),
                                ('999999', 0, 100, 'BAD_RANGE'), ('', 1, None, 'BAD_RANGE')):
        try:
            S.http_int(value, 'параметр', lo, hi)
            check('http_int: %r отклоняется' % value, False)
        except S.RpcError as e:
            check('http_int: %r отклоняется' % value, e.status == 400 and e.code == code, (e.status, e.code))

    print('== P2: HTTP 500 без утечки внутренних подробностей ==')
    got = {}

    class Fake:
        path = '/api/secret'

        def send_json(self, obj, status=200, **kw):
            got['obj'], got['status'] = obj, status

    S.App.internal_error(Fake(), 'GET', RuntimeError('SQL: password=supip host=db-01 file=/opt/app/server.py'))
    body = json.dumps(got.get('obj'), ensure_ascii=False)
    check('500: клиенту нейтральный текст и код инцидента',
          got.get('status') == 500 and (got['obj'].get('error') or {}).get('code') == 'INTERNAL'
          and bool((got['obj']['error'] or {}).get('incident')), got)
    check('500: внутренний текст не утекает',
          'password=supip' not in body and 'SQL' not in body and 'server.py' not in body, body)

    print('== P1: предел одновременных запросов ==')
    sent = {}

    class FakeSock:
        def settimeout(self, t):
            pass

        def sendall(self, data):
            sent['data'] = data

        def shutdown(self, how):
            sent['shutdown'] = True

        def close(self):
            sent['closed'] = True

    srv = S.Server.__new__(S.Server)
    srv._slots = threading.BoundedSemaphore(0)          # все слоты заняты
    srv.concurrency = 64                                # предел из настроек, как в __init__
    srv.process_request(FakeSock(), ('127.0.0.1', 12345))
    data = sent.get('data', b'')
    check('503 при превышении предела одновременных запросов',
          data.startswith(b'HTTP/1.1 503') and b'"BUSY"' in data and sent.get('shutdown')
          and b'Retry-After: 5' in data, data[:160])
    check('освободившийся слот возвращается в Server.process_request_thread',
          'self._slots.release()' in __import__('inspect').getsource(S.Server.process_request_thread))


def test_http(C):
    print('== P2: невалидные Content-Length и tail — 400, а не 500 ==')
    s, j, _ = C.req('GET', '/api/logs/supip.log?tail=abc')
    check('tail=abc → 400 BAD_PARAM', s == 400 and err_code(j) == 'BAD_PARAM', (s, err_code(j)))
    s, j, _ = C.req('GET', '/api/logs/supip.log?tail=-5')
    check('tail=-5 → 400 BAD_RANGE', s == 400 and err_code(j) == 'BAD_RANGE', (s, err_code(j)))
    s, j, _ = C.req('GET', '/api/logs/supip.log?tail=99999999')
    check('tail=99999999 → 400 BAD_RANGE', s == 400 and err_code(j) == 'BAD_RANGE', (s, err_code(j)))
    s, j, _ = C.req('GET', '/api/logs/supip.log?tail=5')
    check('tail=5 → выгрузка работает', s == 200, s)

    # Некорректный Content-Length проверяем сырым сокетом: urllib не даст его подделать.
    host, port = BASE.split('//')[1].split(':')[0], int(BASE.rsplit(':', 1)[1])
    req = ('POST /api/restore HTTP/1.1\r\nHost: %s:%d\r\nContent-Type: application/zip\r\n'
           'Content-Length: abc\r\nCookie: %s\r\nConnection: close\r\n\r\n' % (host, port, C.cookie or ''))
    raw = b''
    try:
        with socket.create_connection((host, port), timeout=15) as sk:
            sk.sendall(req.encode('ascii'))
            while True:
                chunk = sk.recv(65536)
                if not chunk:
                    break
                raw += chunk
    except OSError as e:
        raw = ('ОШИБКА СОЕДИНЕНИЯ: %s' % e).encode()
    text = raw.decode('utf-8', 'replace')
    check('Content-Length=abc в /api/restore → 400 BAD_LENGTH, не 500',
          ' 400 ' in text.split('\r\n')[0] and 'BAD_LENGTH' in text, text[:200])
    check('в ответе 400 нет текста исключения', 'Traceback' not in text and 'int()' not in text, text[:200])

    # P2 аудита v1.40.0: превышение лимита тела — 413 BODY_TOO_BIG, а не 400 BAD_RANGE
    # (http_int с верхней границей делал ветку 413 недостижимой).
    req = ('POST /api/rpc HTTP/1.1\r\nHost: %s:%d\r\nContent-Type: application/json\r\n'
           'Content-Length: %d\r\nCookie: %s\r\nConnection: close\r\n\r\n'
           % (host, port, 33 * 1024 * 1024, C.cookie or ''))
    raw = b''
    try:
        with socket.create_connection((host, port), timeout=15) as sk:
            sk.sendall(req.encode('ascii'))
            while True:
                chunk = sk.recv(65536)
                if not chunk:
                    break
                raw += chunk
    except OSError as e:
        raw = ('ОШИБКА СОЕДИНЕНИЯ: %s' % e).encode()
    text = raw.decode('utf-8', 'replace')
    check('Content-Length > MAX_BODY → 413 BODY_TOO_BIG, тело не читается',
          ' 413 ' in text.split('\r\n')[0] and 'BODY_TOO_BIG' in text, text[:200])

    print('== P3: раздельное кэширование статики ==')
    s, body, h = C.req('GET', '/services.js')
    etag = h.get('ETag')
    cache = (h.get('Cache-Control') or '')
    check('JS отдаётся с ETag и кэшируется', s == 200 and etag and 'public' in cache and 'max-age' in cache,
          (s, etag, cache))
    s2, _, h2 = C.req('GET', '/services.js', headers={'If-None-Match': etag})
    check('повторный запрос с ETag → 304', s2 == 304, s2)
    s3, _, h3 = C.req('GET', '/')
    check('документ интерфейса остаётся no-store',
          s3 == 200 and (h3.get('Cache-Control') or '') == 'no-store', (s3, h3.get('Cache-Control')))
    s4, _, h4 = C.req('GET', '/api/health')
    check('API остаётся no-store', (h4.get('Cache-Control') or '') == 'no-store', h4.get('Cache-Control'))


def test_static_sources():
    print('== P1: динамическое исполнение JS и inline-обработчики ==')
    js = open(os.path.join(APP, 'static', 'services.js'), encoding='utf-8').read()
    code = '\n'.join(line for line in js.splitlines() if not line.strip().startswith('*')
                     and not line.strip().startswith('/*'))
    check('в services.js нет eval/new Function', 'eval(' not in code and 'new Function' not in code)
    check('результаты поиска строятся по data-атрибутам',
          'data-kind="' in js and 'data-id="' in js and "onclick=\"Services.pick" not in js)
    # статический вызов Services.results() без аргументов безопасен; опасна подстановка значения
    check('история поиска без inline-обработчика с подстановкой запроса',
          'data-query="' in js and "Services.results('" not in js)
    check('клики обрабатывает делегированный слушатель', 'S.bindItems = function' in js
          and 'addEventListener' in js)
    check('переход по результату идёт через функцию интерфейса, а не строку кода',
          'uiFn(' in js and "return 'openProject(" not in js)

    print('== P3: закреплённые зависимости ==')
    req = open(os.path.join(APP, 'requirements.txt'), encoding='utf-8').read()
    ci = open(os.path.join(APP, 'requirements-ci.txt'), encoding='utf-8').read()
    wf = open(os.path.join(ROOT, '.github', 'workflows', 'build.yml'), encoding='utf-8').read()
    check('requirements.txt фиксирует версию (==)',
          all('==' in ln for ln in req.splitlines() if ln.strip() and not ln.startswith('#')), req)
    check('requirements-ci.txt фиксирует версии инструментов',
          all('==' in ln or ln.strip().startswith('-r ') for ln in ci.splitlines()
              if ln.strip() and not ln.startswith('#')))
    check('CI ставит зависимости из файлов требований',
          'pip install -r sup-ip/requirements.txt' in wf and 'pip install -r sup-ip/requirements-ci.txt' in wf)

    # Разделение монолита (P2): первый шаг вынесен и связан, а не скопирован.
    print('== P2: HTTP-слой вынесен из server.py ==')
    web = os.path.join(APP, 'supip_web.py')
    check('модуль supip_web.py существует', os.path.isfile(web))
    with open(web, encoding='utf-8') as f:
        web_src = f.read()
    with open(SERVER, encoding='utf-8') as f:
        srv_src = f.read()
    check('server.py делегирует отдачу статики модулю', 'supip_web.static_response(' in srv_src)
    check('сервер приложения наследует модульный Server', 'class Server(supip_web.Server)' in srv_src)
    check('словарь MIME один (в модуле)', 'MIME = supip_web.MIME' in srv_src and 'def static_response(' in web_src)
    check('предел одновременных запросов задаётся настройкой',
          'MAX_CONCURRENT_REQUESTS' in srv_src and 'BoundedSemaphore' in web_src)
    size = len(srv_src.splitlines())
    check('бюджет размера server.py соблюдён (<=12900 строк, снижается на каждом шаге)', size <= 12900, size)
    check('вынесенный модуль компактнее исходного фрагмента', len(web_src.splitlines()) <= 200,
          len(web_src.splitlines()))


def main():
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=BASE)
    BASE = ap.parse_args().base.rstrip('/')
    S = load_server()
    test_server_units(S)
    C = Client()
    s, j, _ = C.login('admin')
    if s != 200:
        print('Нет сервера/demo-входа: %s' % s)
        return 2
    test_http(C)
    test_static_sources()
    print('\nПункт 3 (аудит): ok %d, FAIL %d' % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
