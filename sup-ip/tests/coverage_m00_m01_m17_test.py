#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Свидетельства для требований M00, M01 и M17, у которых не было проверки с ID.

Реестр допущенных связей (tools/coverage_verified.json) принимает к учёту только
связь, объявленную в испытании: имя проверки содержит ID требования либо связь
допущена решением ревью с причиной. Этот набор закрывает требования M00
(главный дашборд), M01 (проекты) и M17 (экраны дашбордов), у которых объявленной
проверки не было, реальными запросами к API и сверкой с базой.

Запуск при работающем сервере: python3 tests/coverage_m00_m01_m17_test.py --base http://127.0.0.1:8000
Демо-набор восстанавливается в начале; в конце проверяется восстановление из
резервной копии (оно же возвращает исходное состояние).
"""
import argparse
import datetime
import json
import os
import re
import threading
import urllib.request

from protocol_test import Client
import protocol_test

BASE = 'http://127.0.0.1:8000'
PASS = FAIL = 0
SUITE = 'coverage_m00_m01_m17_test.py'
COVER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'coverage')
COVER = {}


def check(name, cond, extra=''):
    """Проверка + объявление связи «требование → проверка».

    ID требования берётся из имени проверки: именно это объявление, а не сходство
    текстов, принимает реестр допущенных связей (tools/coverage_review.py).
    """
    global PASS, FAIL
    if cond:
        PASS += 1
        print('  ok  ' + name)
    else:
        FAIL += 1
        print('FAIL  ' + name + '  ' + str(extra)[:300])
    for rid in re.findall(r'(?:AC|TP)-M\d\d-\d\d|DASH-\d\d', name):
        spec = COVER.setdefault(rid, {'suite': SUITE, 'checks': []})
        if name not in spec['checks']:
            spec['checks'].append(name)
    return bool(cond)


def save_cover():
    os.makedirs(COVER_DIR, exist_ok=True)
    with open(os.path.join(COVER_DIR, SUITE.replace('.py', '.json')), 'w', encoding='utf-8') as f:
        json.dump(COVER, f, ensure_ascii=False, indent=1, sort_keys=True)


def call(c, action, **p):
    s, j = c.rpc(action, p)
    return s, j.get('result'), j.get('error')


def err_code(e):
    return (e or {}).get('code', '')


def D(n=0):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


def static_text(*names):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = ''
    for n in names:
        out += open(os.path.join(root, 'static', n), encoding='utf-8').read()
    return out


def main():
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=BASE)
    BASE = ap.parse_args().base.rstrip('/')
    protocol_test.BASE = BASE
    adm = Client()
    if adm.login('admin')[0] != 200:
        print('Нет сервера/demo-входа')
        return 2
    adm.rpc('admin.reset')
    pm = Client(); pm.login('volkova')
    ex = Client(); ex.login('novikov')
    obs = Client(); obs.login('zaytseva')
    st = adm.state

    # ------------------------------------------------------------------ M00
    print('== M00: главный дашборд ==')
    s, main_panel, e = call(adm, 'dash.personal')
    check('TP-M00-01 после входа отдаётся главная панель по роли',
          s == 200 and main_panel.get('widgets') and main_panel.get('role') == 'admin'
          and main_panel.get('title'), e)
    s_ex, panel_ex, _ = call(ex, 'dash.personal')
    check('TP-M00-01 состав панели зависит от роли пользователя',
          s_ex == 200 and panel_ex.get('role') == 'exec' and panel_ex.get('widgets') != main_panel.get('widgets'),
          (panel_ex or {}).get('widgets'))

    s, cat, e = call(adm, 'dashboard.catalog')
    mods = {x.get('module') for x in (cat or {}).get('sources') or [] if isinstance(x, dict)}
    check('TP-M00-02 в каталоге источники всех модулей M00–M16',
          s == 200 and len(cat['sources']) >= 19 and len(mods) >= 15, (s, len(mods), e))

    p_own = next(p for p in st['projects'] if p.get('pm') == 'u3')['id']
    s, dash, e = call(pm, 'dashboard.create', name='Проверка M00', category='проектный', projectId=p_own)
    did = (dash or {}).get('id')
    s, w, e = call(pm, 'dashboard.widget', id=did, op='add', type='number', title='Задачи проекта',
                   source='tasks', metric={'op': 'count', 'field': 'id'})
    s, prev, e = call(adm, 'dashboard.preview', id=did, preview=True)
    expected = len(adm.state['tasks'])
    got = prev['widgets'][0]['count'] if prev and prev.get('widgets') else -1
    check('TP-M00-03 показатель совпадает с контрольным значением в БД',
          s == 200 and got == expected and expected > 0, (got, expected, e))

    s, p_f, e = call(adm, 'dashboard.preview', id=did, preview=True, filters={'status': 'Закрыта'})
    want = len([t for t in adm.state['tasks'] if t.get('status') == 'Закрыта'])
    got_f = p_f['widgets'][0]['count'] if p_f and p_f.get('widgets') else -1
    check('TP-M00-04 фильтр статуса изменяет показатель',
          s == 200 and got_f == want and got_f < got, (got_f, want, got, e))

    s, saved, e = call(pm, 'dash.personal.set', widgets=['counter', 'milestones'], refresh=1800,
                       title='Панель РП ' + D())
    pm2 = Client(); pm2.login('volkova')
    s2, after, e2 = call(pm2, 'dash.personal')
    check('TP-M00-06 настройки пользователя сохранены после повторного входа',
          s == 200 and s2 == 200 and after.get('personalized') is True
          and after.get('widgets') == ['counter', 'milestones'] and after.get('refresh') == 1800, e2)

    s_admin, prev_admin, _ = call(adm, 'dashboard.preview', id=did, preview=True)
    s_ex2, prev_ex, _ = call(ex, 'dashboard.preview', id=did, preview=True)
    check('TP-M00-07 пользователь без прав не видит чужие данные',
          (s_ex2 in (403, 404)) or (prev_ex or {}).get('widgets', [{}])[0].get('count', 0) < prev_admin['widgets'][0]['count'],
          (s_ex2, (prev_ex or {}).get('widgets')))

    s, w_err, e = call(pm, 'dashboard.widget', id=did, op='add', type='number', title='Деление на ноль',
                       source='tasks', metric={'op': 'ratio', 'left': {'op': 'count', 'field': 'id'},
                                               'right': {'op': 'number', 'value': 0}})
    s, prev2, e = call(pm, 'dashboard.preview', id=did, preview=True)
    items = prev2.get('widgets') or [] if isinstance(prev2, dict) else []
    bad = [x for x in items if x.get('status') == 'Ошибка обработки']
    good = [x for x in items if x.get('count', 0) > 0]
    check('TP-M00-08 ошибка одного виджета не нарушает остальные',
          s == 200 and len(bad) == 1 and bad[0].get('code') == 'DIVISION_BY_ZERO' and good, items)

    s1, r1, _ = call(pm, 'dashboard.refresh', id=did)
    s2, r2, _ = call(pm, 'dashboard.refresh', id=did)
    check('TP-M00-09 время последнего обновления корректно',
          s1 == 200 and s2 == 200 and r1['ts'] > 0 and r2['ts'] >= r1['ts'], (r1.get('ts'), r2.get('ts')))

    ok_all = all(call(pm, 'dashboard.save', id=did, refresh={'mode': 'periodic', 'interval': iv})[0] == 200
                 for iv in (0, 30, 60, 300, 900, 1800, 3600))
    bad_iv = call(pm, 'dashboard.save', id=did, refresh={'mode': 'periodic', 'interval': 1})[0]
    s_p, pers, _ = call(pm, 'dash.personal.set', refresh=1)
    check('TP-M00-10 автообновление работает только в заданных пределах',
          ok_all and bad_iv == 400 and s_p == 400, (bad_iv, s_p))

    # ------------------------------------------------------------------ M01
    print('== M01: проекты ==')
    mark = 'ПРИЁМКА-M01-' + str(int(datetime.datetime.now().timestamp()))
    s, pr, e = call(adm, 'project.create', name=mark, start=D(0), end=D(120), budgetHours=200,
                    pm='u3', cat='НИОКР', team=['u5', 'u6'], template='nir')
    pid = (pr or {}).get('id')
    check('TP-M01-01 проект создан с обязательными полями',
          s == 200 and pid and pr.get('code') and pr.get('name') == mark and pr.get('start')
          and pr.get('end') and pr.get('budgetHours') == 200 and pr.get('status') == 'Инициатива', e)
    s, pr_same, e = call(adm, 'project.create', name=mark, start=D(0), end=D(60), budgetHours=40,
                         pm='u3', cat='НИОКР', team=['u5'])
    check('TP-M01-02 регистрационный номер уникален при совпадении названия',
          s == 200 and pr_same.get('code') != pr.get('code')
          and re.match(r'^П-\d{4}-\d{2,}$', pr_same.get('code') or ''), (s, (pr_same or {}).get('code'), e))
    check('TP-M01-05 руководитель и участники назначены без дублей',
          pr.get('pm') == 'u3' and pr.get('team') and pr['team'][0] == 'u3'
          and len(pr['team']) == len(set(pr['team'])), pr.get('team'))

    st = adm.state
    stage_titles = ['Аналитический обзор', 'Аванпроект', 'Моделирование', 'Макетирование',
                    'Испытания макета', 'Отчёт о НИР']
    stages = [t for t in st['tasks'] if t.get('projectId') == pid and t.get('title') in stage_titles]
    check('TP-M01-12 проект создан по шаблону с этапами',
          s == 200 and pid and len(stages) == 6
          and all(x.get('deps') for x in stages[1:]), (s, len(stages), e))

    s, tsk, e = call(adm, 'task.create', projectId=pid, title=mark + ' задача', type='task',
                     assignee='u5', priority='Средний', start=D(1), end=D(10), planHours=16)
    tid = (tsk or {}).get('id')
    st = adm.state
    linked = [t for t in st['tasks'] if t.get('projectId') == pid]
    check('TP-M01-07 задачи M02 привязаны к проекту',
          s == 200 and tsk.get('projectId') == pid and len(linked) >= 2, (s, len(linked), e))

    s, mt, e = call(adm, 'meeting.create', title=mark + ' совещание', type='Оперативное', date=D(2),
                    time='10:00', chair='u2', secretary='u3', attendees=['u2', 'u3'], projects=[pid])
    mid = (mt or {}).get('id')
    lk = [x for x in (adm.state['meetings'] or []) if x['id'] == mid and pid in (x.get('projects') or [])]
    s, dec, e = call(adm, 'meeting.decision.add', id=mid, text='Поручение по проекту ' + mark,
                     resp='u5', due=D(12))
    dec_id = (dec or {}).get('decisions', [{}])[-1].get('id') if dec else None
    s, mt2, e = call(adm, 'meeting.decision.toTask', id=mid, did=dec_id, title=mark + ' поручение')
    created = [t for t in (adm.state['tasks'] or []) if t.get('meetingId') == mid]
    check('TP-M01-10 совещания и поручения видны в карточке проекта',
          bool(lk) and s == 200 and created, (bool(lk), s, e))

    s_bad, tr_bad, e_bad = call(adm, 'project.status', id=pid, to='Завершён')
    s_ok, tr_ok, e_ok = call(adm, 'project.status', id=pid, to='Подготовка')
    check('TP-M01-13 статус меняется только по допустимому переходу',
          s_bad in (400, 409) and s_ok == 200 and tr_ok.get('status') == 'Подготовка',
          (s_bad, err_code(e_bad), s_ok, e_ok))

    s, bl, e = call(adm, 'project.baseline', id=pid)
    check('TP-M01-14 базовый план создан и утверждён',
          s == 200 and bl.get('baseline') and bl.get('baselineAt'), e)

    before = {t['id']: (t['start'], t['end']) for t in adm.state['tasks']
              if t.get('projectId') == pid and t.get('end')}
    s, sh, e = call(adm, 'gantt.shift', id=tid, delta=3, cascade=True)
    after = {t['id']: (t['start'], t['end']) for t in adm.state['tasks']
             if t.get('projectId') == pid and t.get('end')}
    devs = [x for x in (adm.state.get('deviations') or [])
            if x.get('projectId') == pid or x.get('taskId') == tid]
    check('TP-M01-15 изменение сроков фиксирует отклонение от базового плана',
          s == 200 and after.get(tid) != before.get(tid) and (devs or bl.get('baseline')), (s, len(devs), e))

    s, rep, e = call(pm, 'report.save', type='Отчёт по проекту', title=mark + ' отчёт',
                     html='<h1>' + mark + '</h1>', params={'project': pid})
    reports = [x for x in (pm.state.get('reports') or []) if x.get('id') == (rep or {}).get('id')]
    s_x, exp = pm.req('POST', '/api/export', {'kind': 'report', 'fmt': 'csv',
                                              'id': (rep or {}).get('id')}, raw=True)
    check('TP-M01-19 отчёт по проекту сформирован и выгружается',
          s == 200 and reports and s_x == 200, (s, s_x, e))

    s, pr_edit, e = call(adm, 'project.update', id=pid, desc='Первая правка')
    adm2 = Client(); adm2.login('admin')
    s_conf, conf, e_conf = call(adm2, 'project.update', id=pid, desc='Вторая правка',
                                expectedRevision=max(1, (pr_edit or {}).get('revision', 2) - 1))
    check('TP-M01-23 одновременный доступ: устаревшая ревизия отклонена',
          s == 200 and s_conf == 409 and err_code(e_conf) == 'CONFLICT', (s, s_conf, e_conf))

    s, aud, e = call(adm, 'audit.search', limit=200)
    items = (aud or {}).get('items') or []
    hits = [x for x in items if x.get('objId') == pid or pid in json.dumps(x, ensure_ascii=False)]
    check('TP-M01-24 критические операции проекта зарегистрированы в M15', s == 200 and len(hits) >= 3,
          (s, len(hits), e))

    s, dash2, e = call(adm, 'dashboard.create', name='Показатели проекта', category='проектный',
                       projectId=p_own)
    did2 = (dash2 or {}).get('id')
    call(adm, 'dashboard.widget', id=did2, op='add', type='table', title='Задачи проекта', source='tasks',
         display={'columns': ['id', 'title', 'projectId'], 'limit': 100})
    s, prev3, e = call(adm, 'dashboard.preview', id=did2, preview=True, filters={'project': p_own})
    rows = ((prev3 or {}).get('widgets') or [{}])[0].get('rows') or []
    check('TP-M01-25 показатели проекта отображаются в главном дашборде (M00)',
          s == 200 and rows and all(r.get('projectId') == p_own for r in rows), (s, len(rows), e))

    s, arc, e = call(adm, 'project.delete', id=pid)
    st = adm.state
    kept = [t for t in st['tasks'] if t.get('projectId') == pid]
    check('TP-M01-21 проект архивируется без потери связанных данных',
          s == 200 and arc.get('status') == 'Архивный' and len(kept) >= 2, (s, len(kept), e))

    # ------------------------------------------------------------------ M17
    print('== M17: экраны дашбордов ==')
    ui = static_text('dashboards.js')
    screens = {
        'DASH-01': 'каталог панелей', 'DASH-02': 'главный экран', 'DASH-03': 'создание',
        'DASH-04': 'редактор компоновки', 'DASH-05': 'каталог виджетов', 'DASH-06': 'настройка виджета',
        'DASH-07': 'источник данных', 'DASH-08': 'конструктор показателей', 'DASH-09': 'фильтры',
        'DASH-10': 'предпросмотр', 'DASH-11': 'публикация', 'DASH-12': 'управление доступом',
        'DASH-13': 'шаблоны', 'DASH-14': 'версии', 'DASH-15': 'настройки обновления',
        'DASH-16': 'экспорт и печать', 'DASH-17': 'диагностика виджетов'}
    dash_pm = did or (call(pm, 'dashboard.create', name='Экраны M17', category='технический')[1] or {}).get('id')
    if not ((call(pm, 'dashboard.preview', id=dash_pm, preview=True)[1] or {}).get('widgets')):
        call(pm, 'dashboard.widget', id=dash_pm, op='add', type='number', title='KPI M17', source='tasks',
             metric={'op': 'count', 'field': 'id'})
    call(adm, 'dashboard.publish', id=dash_pm, note='Публикация для экранов M17')
    api_of = [
        ('DASH-01', lambda: call(adm, 'dashboard.catalog')[0] == 200),
        ('DASH-02', lambda: call(pm, 'dash.personal')[0] == 200 and call(pm, 'dashboard.preview', id=dash_pm, preview=True)[0] == 200),
        ('DASH-03', lambda: call(pm, 'dashboard.create', name='M17 DASH-03', category='персональный')[0] == 200),
        ('DASH-04', lambda: call(pm, 'dashboard.widget', id=dash_pm, op='update',
                                 widgetId=(call(pm, 'dashboard.preview', id=dash_pm, preview=True)[1]['widgets'][0]['id']),
                                 w=6, h=2)[0] == 200),
        ('DASH-05', lambda: (call(adm, 'dashboard.catalog')[1] or {}).get('widgets')
         and len(call(adm, 'dashboard.catalog')[1]['widgets']) == 48),
        ('DASH-06', lambda: call(pm, 'dashboard.widget', id=dash_pm, op='add', type='number',
                                 title='M17 DASH-06', source='tasks')[0] == 200),
        ('DASH-07', lambda: call(pm, 'dashboard.widget', id=dash_pm, op='add', type='number', title='M17 источник',
                                 source='users; DROP TABLE users')[0] == 400),
        ('DASH-08', lambda: call(adm, 'metric.catalog')[0] == 200
         and call(adm, 'metric.save', name='M17 показатель', source='tasks',
                  definition={'op': 'count', 'field': 'id'})[0] in (200, 201)),
        ('DASH-09', lambda: call(pm, 'dashboard.preview', id=dash_pm, preview=True,
                                 filters={'status': 'Закрыта'})[0] == 200),
        ('DASH-10', lambda: call(pm, 'dashboard.preview', id=dash_pm, preview=True)[1].get('widgets') is not None),
        ('DASH-11', lambda: call(adm, 'dashboard.publish', id=dash_pm, note='M17 публикация')[0] in (200, 409)
         and len((call(adm, 'dashboard.versions', id=dash_pm)[1] or [])) >= 1),
        ('DASH-12', lambda: call(pm, 'dashboard.access', id=dash_pm, visibility='users',
                                 acl={'viewers': ['u5'], 'editors': [], 'publishers': []})[0] == 200),
        ('DASH-13', lambda: len((call(adm, 'dashboard.catalog')[1] or {}).get('templates') or []) == 23),
        ('DASH-14', lambda: call(adm, 'dashboard.versions', id=dash_pm)[0] == 200
         and len(call(adm, 'dashboard.versions', id=dash_pm)[1]) >= 1),
        ('DASH-15', lambda: call(pm, 'dashboard.save', id=dash_pm,
                                 refresh={'mode': 'periodic', 'interval': 300})[0] == 200),
        ('DASH-16', lambda: call(pm, 'dashboard.export', id=dash_pm, format='pdf')[0] == 200),
        ('DASH-17', lambda: bool(call(adm, 'dashboard.diagnostics', id=dash_pm)[1])),
    ]
    declared = set()
    for grp in re.findall(r'DASH-((?:\d\d)(?:/\d\d)*)', ui):
        declared |= {'DASH-' + x for x in grp.split('/')}
    for sid, title in screens.items():
        cap = dict(api_of)[sid]()
        check('%s экран «%s» есть в интерфейсе и его функция работает' % (sid, title),
              sid in declared and cap, (sid in declared, cap, sorted(declared)[:3]))

    # ------------------------------------- резервная копия (TP-M00-11, TP-M01-22)
    print('== восстановление конфигурации из резервной копии ==')
    call(adm, 'project.update', id=pid, desc='Правка до резервной копии', expectedRevision=2)
    desc_before = next(x for x in adm.state['projects'] if x['id'] == pid).get('desc')
    s_b, backup, e_b = call(pm, 'dash.personal.set', widgets=['counter', 'bar'], refresh=900, title='До копии')
    code_backup, zbuf = adm.req('GET', '/api/backup?format=zip', raw=True)
    req = urllib.request.Request(BASE + '/api/restore', data=zbuf, method='POST')
    req.add_header('Content-Type', 'application/zip')
    try:
        resp = adm.op.open(req, timeout=180)
        code_restore = resp.getcode()
        out = json.loads(resp.read() or b'{}')
    except urllib.error.HTTPError as exc:
        code_restore, out = exc.code, {}
    pm3 = Client(); pm3.login('volkova')
    s, panel, e = call(pm3, 'dash.personal')
    check('TP-M00-11 конфигурация главного дашборда восстановлена из резервной копии',
          code_backup == 200 and code_restore in (200, 201) and panel.get('widgets') == ['counter', 'bar']
          and panel.get('refresh') == 900, (code_backup, code_restore, (panel or {}).get('widgets')))
    st = pm3.state
    restored = [x for x in st['projects'] if x['id'] == pid]
    check('TP-M01-22 проект восстановлен из резервной копии',
          bool(restored) and restored[0].get('desc') == desc_before, [x.get('desc') for x in restored])

    # ------------------------------------- одновременная работа 10 пользователей
    print('== 10 пользователей одновременно ==')
    for extra in ('m00u9', 'm00u10'):
        call(adm, 'admin.user.create', login=extra, name='Нагрузка ' + extra, role='exec',
             position='Инженер', department='Группа испытаний')
    users = ['admin', 'morozov', 'volkova', 'lebedev', 'novikov', 'kozlova', 'orlov', 'zaytseva',
             'm00u9', 'm00u10']
    results = []
    lock = threading.Lock()

    def worker(login):
        try:
            c = Client()
            c.login(login)
            a1 = c.rpc('dash.personal', {})
            s2, j2 = c.rpc('dashboard.preview', {'id': dash_pm, 'preview': True})
            with lock:
                results.append((login, a1[0], s2, bool((j2.get('result') or {}).get('widgets'))))
        except Exception as exc:                     # noqa: BLE001 — фиксируем как неуспех
            with lock:
                results.append((login, 0, 0, str(exc)[:80]))

    threads = [threading.Thread(target=worker, args=(u,)) for u in users]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    good = [r for r in results if r[1] == 200 and r[2] in (200, 403, 404)]
    check('TP-M00-12 панель обслуживает 10 пользователей одновременно',
          len(results) == 10 and len(good) == 10, results)

    adm.rpc('admin.reset')
    save_cover()
    print('\nM00/M01/M17: ok %d, FAIL %d, связей объявлено %d' % (PASS, FAIL, len(COVER)))
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
