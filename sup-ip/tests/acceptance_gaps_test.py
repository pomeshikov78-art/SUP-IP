# -*- coding: utf-8 -*-
"""Целевые приёмочные проверки непокрытых критериев ТТ-2 M00–M15.

Запуск при работающем сервере:
    python3 tests/acceptance_gaps_test.py [--base http://127.0.0.1:8000]

Каждая проверка именуется идентификатором критерия, чтобы протокол
приёмки и реестр трассируемости могли ссылаться на конкретный результат,
а не на факт участия набора в теме. В конце восстанавливается эталонный
набор (admin.reset).
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

BASE = 'http://127.0.0.1:8000'
PASS, FAIL = 0, 0


def check(name, cond, extra=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print('  ok  %s' % name)
    else:
        FAIL += 1
        print('FAIL  %s  %s' % (name, extra))


class Client:
    def __init__(self):
        self.cookie = None

    def req(self, method, path, body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None:
            r.add_header('Content-Type', 'application/json')
        if self.cookie:
            r.add_header('Cookie', self.cookie)
        try:
            resp = urllib.request.urlopen(r, timeout=30)
            status, headers, payload = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, headers, payload = e.code, e.headers, e.read()
        sc = headers.get('Set-Cookie')
        if sc and 'supip_sid=' in sc:
            v = sc.split('supip_sid=')[1].split(';')[0]
            self.cookie = 'supip_sid=' + v if v else None
        if 'application/json' in (headers.get('Content-Type') or ''):
            return status, json.loads(payload.decode())
        return status, payload

    def login(self, login, pw='demo'):
        return self.req('POST', '/api/login', {'login': login, 'password': pw})

    def rpc(self, action, **payload):
        return self.req('POST', '/api/rpc', {'action': action, 'payload': payload})

    def state(self):
        s, j = self.req('GET', '/api/state')
        return j.get('state', {})


def err(j):
    return (j or {}).get('error', {}).get('code', '')


def main():
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=BASE)
    ap.add_argument('--live', action='store_true', help='совместимость с runner')
    BASE = ap.parse_args().base.rstrip('/')

    adm = Client()
    s, j = adm.login('admin')
    if s != 200:
        print('Сервер недоступен или вход не выполнен: %s %s' % (s, j))
        return 2
    adm.rpc('admin.reset')
    st = adm.state()
    pid = st['projects'][0]['id']
    tid = next(t['id'] for t in st['tasks'] if t['projectId'] == pid and t.get('type') != 'directive')
    uid = st['me']

    print('== M01: проект, базовый план, архив ==')
    s, j = adm.rpc('project.create', name='')
    check('AC-M01-14 пустое наименование проекта отклонено', s == 400, j)
    s, j = adm.rpc('project.status', id=pid, to='Несуществующий')
    check('AC-M01-07 недопустимый статус проекта отклонён', s == 400, j)
    s, j = adm.rpc('project.baseline', id=pid)
    check('AC-M01-06 базовый план проекта сохранён', s == 200 and j['result'].get('baseline'), j)
    base = adm.state()['projects'][0].get('baseline', {})
    adm.rpc('task.update', id=tid, title=adm.state()['tasks'][0]['title'] + ' ·')
    base2 = next(p for p in adm.state()['projects'] if p['id'] == pid).get('baseline', {})
    check('AC-M11-19 базовый план не меняется при правке задачи', base == base2)
    s, j = adm.rpc('project.unarchive', id=pid)
    check('AC-M01-08 возврат неархивного проекта отклонён', s == 400, j)
    s, j = adm.rpc('project.delete', id='no-such')
    check('TP-M01-08 удаление несуществующего проекта → 404', s == 404, j)

    print('== M02: задачи, прогресс, удаление ==')
    s, j = adm.rpc('task.progress', id=tid, value=101)
    check('прогресс >100 отклонён (валидация M02)', s == 400, j)
    s, j = adm.rpc('task.progress', id=tid, value=-1)
    check('отрицательный прогресс отклонён (валидация M02)', s == 400, j)
    s, j = adm.rpc('task.comment', id=tid, text='')
    check('TP-M02-17 пустой комментарий отклонён', s == 400, j)
    s, j = adm.rpc('task.status', id=tid, to='Несуществующий')
    check('AC-M02-07 недопустимый статус задачи отклонён', s == 400, j)
    s, j = adm.rpc('task.create', projectId=pid, title='Веха приёмки', type='milestone', assignee=uid, priority='Средний',
                   start='2026-12-10', end='2026-12-12', planHours=5)
    ok = s == 200 and j['result']['end'] == j['result']['start'] and j['result']['planHours'] == 0
    check('веха нормализует end и hours (данные для шкалы M04)', ok, j)
    vid = j.get('result', {}).get('id') if s == 200 else None
    if vid:
        s, j = adm.rpc('task.delete', id=vid)
        check('TP-M02-10 задача удалена', s == 200, j)
    s, j = adm.rpc('task.delete', id='no-such')
    check('TP-M02-10 удаление несуществующей задачи → 404', s == 404, j)

    print('== M05: ресурсы ==')
    s, j = adm.rpc('resource.update', userId=uid, capacity=0)
    check('capacity вне диапазона отклонена (валидация M05)', s == 400, j)
    s, j = adm.rpc('resource.update', userId=uid, absence={'from': '2026-12-10', 'to': '2026-12-01'})
    check('TP-M05-11 период недоступности to<from отклонён', s == 400, j)
    s, j = adm.rpc('resource.update', userId=uid, capacity=8, clearAbsences=True)
    check('параметры ресурса сохранены (M05)', s == 200, j)

    print('== M06: трудозатраты ==')
    s, j = adm.rpc('time.create', taskId=tid, date='2026-12-01', hours=2, act='Разработка', comment='приёмка')
    eid = j.get('result', {}).get('id') if s == 200 else None
    check('AC-M06-01 запись трудозатрат создана', s == 200 and eid, j)
    if eid:
        s, j = adm.rpc('time.delete', id=eid)
        check('AC-M06-13 черновик трудозатрат удалён', s == 200, j)
        s, j = adm.rpc('time.delete', id=eid)
        check('повторное удаление трудозатрат → 404 (M06)', s == 404, j)
    s, j = adm.rpc('time.sendWeek', mon='2026-12-07')
    check('TP-M06-12 отправка недели без черновиков отклонена', s == 400, j)

    print('== M08: риски ==')
    s, j = adm.rpc('risk.create', projectId=pid, title='Приёмочный риск', cat='Технические', p=3, i=4, owner=uid,
                   strategy='Снижение', review='2026-12-15', status='Открыт',
                   cause='Неопределённость требований', consequence='Срыв срока этапа')
    rid = j.get('result', {}).get('id') if s == 200 else None
    check('AC-M08-01 риск создан', s == 200 and rid, j)
    if rid:
        s, j = adm.rpc('risk.residual', id=rid, p=6, i=2)
        check('AC-M08-12 остаточный риск p вне диапазона отклонён', s == 400, j)
        s, j = adm.rpc('risk.residual', id=rid, p=2, i=2)
        check('AC-M08-12 остаточный риск рассчитан отдельно', s == 200 and j['result']['residual'] == {'p': 2, 'i': 2}, j)
        s, j = adm.rpc('risk.delete', id=rid)
        check('TP-M08-19 риск удалён', s == 200, j)

    print('== M09: документы ==')
    s, j = adm.rpc('doc.create', title='Приёмочный документ', type='Отчёт', projectId=pid, fileName='gap.txt')
    did = j.get('result', {}).get('id') if s == 200 else None
    check('AC-M09-05 карточка документа создана', s == 200 and did, j)
    if did:
        s, j = adm.rpc('doc.status', id=did, to='Несуществующий')
        check('AC-M09-15 недопустимый статус документа отклонён', s == 400, j)
        s, j = adm.rpc('doc.delete', id=did)
        check('TP-M09-33 документ удалён', s == 200, j)

    print('== M10: расчёты ==')
    good = {'f': 5000, 'd': 10, 'ptx': 20, 'gtx': 20, 'grx': 20, 'lmisc': 5, 'sens': -90}
    s, j = adm.rpc('calc.run', model='link', title='Приёмочный расчёт', projectId=pid, inputs=good)
    cid = j.get('result', {}).get('id') if s == 200 else None
    check('AC-M10-01 расчёт создан', s == 200 and cid, j)
    if cid:
        s, j = adm.rpc('calc.rerun', id=cid, inputs=dict(good, f=-1))
        check('AC-M10-07 повторный запуск с невалидным вводом отклонён', s == 400, j)
        s, j = adm.rpc('calc.delete', id=cid)
        check('расчёт удалён (M10)', s == 200, j)

    print('== M12: календарь ==')
    s, j = adm.rpc('calendar.create', title='Приёмка', date='2026-13-40')
    check('AC-M12-06 некорректная дата события отклонена', s == 400, j)
    s, j = adm.rpc('calendar.create', title='Приёмка', date='2026-12-10')
    ce = j.get('result', {}).get('id') if s == 200 else None
    check('TP-M12-12 событие создано', s == 200 and ce, j)
    if ce:
        s, j = adm.rpc('calendar.delete', id=ce)
        check('TP-M12-14 событие удалено', s == 200, j)

    print('== M13: отчёты ==')
    s, j = adm.rpc('report.save', type='registry', title='Приёмка', html='<p>x</p>')
    rp = j.get('result', {}).get('id') if s == 200 else None
    check('снимок отчёта сохранён (M13)', s == 200 and rp, j)
    if rp:
        s, j = adm.rpc('report.approve', id=rp)
        check('отчёт утверждён администратором (M13)', s == 200, j)
    s, j = adm.rpc('report.save', type='registry', title='x', html='x' * 2_000_001)
    check('слишком большой отчёт отклонён (M13)', s == 400, j)

    print('== M14/M15: роли и журнал ==')
    obs = Client(); obs.login('zaytseva')
    s, j = obs.rpc('admin.logs')
    check('файловые журналы недоступны наблюдателю', s == 403, j)
    s, j = obs.rpc('audit.catalog')
    check('каталог аудита недоступен наблюдателю', s == 403, j)
    s, j = adm.rpc('audit.catalog')
    check('каталог аудита доступен администратору', s == 200, j)

    adm.rpc('admin.reset')
    print('\nИТОГО: %d ok, %d FAIL' % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
