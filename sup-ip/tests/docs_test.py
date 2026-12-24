# -*- coding: utf-8 -*-
"""Проверка проектной документации BUG-016 и протокольной модели покрытия.
FIX: BUG-016
TR: AT-01
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / 'docs'
APP = ROOT / 'sup-ip'
PASS, FAIL = 0, 0


def check(name, cond, extra=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print('  ok  %s' % name)
    else:
        FAIL += 1
        print('FAIL  %s  %s' % (name, extra))


def read(p):
    return Path(p).read_text(encoding='utf-8')


def main():
    print('== BUG-016: проектная документация ==')
    arch = DOCS / 'АРХИТЕКТУРА.md'
    api = DOCS / 'РЕЕСТР-API.md'
    schema = DOCS / 'СХЕМА-БД.md'
    cards = DOCS / 'МОДУЛЬНЫЕ-КАРТЫ.md'
    for p in (arch, api, schema, cards):
        check('документ существует: %s' % p.name, p.exists())
    a = read(arch)
    for anchor in ('Компоненты', 'Поток данных', 'Границы доверия', 'Развёртывание', 'Ограничения'):
        check('архитектура содержит раздел «%s»' % anchor, anchor in a)
    server = read(APP / 'server.py')
    ops = set(re.findall(r'@reg\("([^"]+)"\)', server))
    deep_files = sorted(p for p in APP.glob('deep_*.py'))
    check('слой углубления подключён к ядру', 'import deepcore' in server and len(deep_files) >= 10,
          len(deep_files))
    for p in [APP / 'dashboards.py'] + deep_files:
        ops |= set(re.findall(r'@reg\([\'"]([^\'"]+)[\'"]\)', read(p)))
    reg = read(api)
    listed = set(re.findall(r'\| `([^`]+)` \| `\w+`', reg))
    check('реестр API покрывает все @reg-операции', ops <= listed, sorted(ops - listed)[:8])
    tables = set(re.findall(r'CREATE TABLE IF NOT EXISTS (\w+)', server))
    sch = read(schema)
    check('схема БД содержит все таблицы DDL', all('| `%s` |' % t in sch for t in tables),
          sorted(t for t in tables if '| `%s` |' % t not in sch))
    c = read(cards)
    for m in ['M%02d' % i for i in range(18)]:
        check('модульная карта %s' % m, ('## %s —' % m) in c)

    print('== Протокольная модель покрытия ==')
    cmap = ROOT / 'tools/coverage_map.json'
    check('coverage_map.json существует', cmap.exists())
    cm = json.loads(read(cmap))
    check('карта покрытия непуста', len(cm) > 100, len(cm))
    bad = [k for k, v in cm.items() if not v.get('suite') or not v.get('checks')]
    check('каждая запись карты имеет набор и проверки', not bad, bad[:5])
    runner = ROOT / 'tools/run_acceptance.py'
    check('runner приёмки существует', runner.exists())
    tb = read(ROOT / 'tools/trace_build.py')
    check('trace_build использует acceptance-latest.json', 'acceptance-latest.json' in tb)
    check('AC/TP не подтверждаются файловой TR-меткой', 'tok.startswith(("AC-", "TP-"))' in tb)
    print('== Критерий приёмки AT-19: комплект документов и версии ==')
    # TR: AT-19
    need = ['Руководство_пользователя.docx', 'Руководство_администратора.docx', 'ПМИ.docx',
            'ПРОТОКОЛ-ИСПЫТАНИЙ.docx', 'РЕЕСТР-ОГРАНИЧЕНИЙ.docx', 'ОТЧЁТ-О-ГОТОВНОСТИ.md',
            'СООТВЕТСТВИЕ-ТТ-2.md', 'РЕЕСТР-ОГРАНИЧЕНИЙ.md']
    check('AT-19: комплект документов поставки на месте',
          all((DOCS / n).exists() for n in need), [n for n in need if not (DOCS / n).exists()])
    ver = re.search(r'^VERSION = "([0-9.]+)"', read(APP / 'server.py'), re.M).group(1)
    check('AT-19: версия README совпадает со сборкой', ver in read(ROOT / 'README.md'), ver)
    check('AT-19: отчёты о готовности и соответствии ссылаются на текущую версию',
          all(ver in read(DOCS / n) for n in ('ОТЧЁТ-О-ГОТОВНОСТИ.md', 'СООТВЕТСТВИЕ-ТТ-2.md')), ver)
    check('AT-19: модульные карты пересобраны под текущую версию',
          ver in read(DOCS / 'МОДУЛЬНЫЕ-КАРТЫ.md').splitlines()[0],
          read(DOCS / 'МОДУЛЬНЫЕ-КАРТЫ.md').splitlines()[0])

    print('\nИТОГО: %d ok, %d FAIL' % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
