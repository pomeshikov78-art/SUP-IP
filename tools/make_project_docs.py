#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Генерация проектной документации BUG-016 из исходников сервера.

Создаёт:
  docs/АРХИТЕКТУРА.md
  docs/РЕЕСТР-API.md
  docs/СХЕМА-БД.md
  docs/МОДУЛЬНЫЕ-КАРТЫ.md

Источник — весь серверный контур: ядро server.py, конструктор панелей dashboards.py
и слой углубления модулей deepcore.py + deep_*.py (v1.30.0). Реестр API показывает
для каждой операции не только обработчик, но и требуемое право (guard) и файл:строку,
поэтому по нему можно проверить разграничение доступа, не читая исходники целиком.

Запуск: python3 tools/make_project_docs.py
"""
# Консоль Windows по умолчанию cp1251/cp1252: без переключения на UTF-8 русский вывод
# падает с UnicodeEncodeError (сборка документации в Windows-приёмке CI).
import sys
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'sup-ip'
DOCS = ROOT / 'docs'
SERVER = (APP / 'server.py').read_text(encoding='utf-8')
SCHEMA = SERVER
MIGR = re.findall(r'CREATE TABLE IF NOT EXISTS\s+(\w+)', SERVER)

# Серверные файлы в порядке подключения (server.py → dashboards.py → deep_*).
DEEP_ORDER = ['deepcore', 'deep_plan', 'deep_res', 'deep_ctrl', 'deep_labor', 'deep_docs',
              'deep_reports', 'deep_cal', 'deep_files', 'deep_calc', 'deep_analytics',
              'deep_sync', 'deep_sys', 'deep_search', 'deep_rules', 'deep_vote', 'deep_cost']
SOURCES = ['server.py', 'dashboards.py'] + [f + '.py' for f in DEEP_ORDER]
TEXT = {f: (APP / f).read_text(encoding='utf-8') for f in SOURCES if (APP / f).is_file()}

REG = re.compile(r'@reg\([\'"]([^\'"]+)[\'"]\)')
GUARD = re.compile(r'(?:C\.)?m?guard\(\s*db\s*,\s*cur\s*,\s*u\s*,\s*[\'"](\w+)[\'"]\s*,\s*[\'"](\w+)[\'"]')
CAN = re.compile(r'(?:C\.)?m?can\(\s*db\s*,\s*cur\s*,\s*u\s*,\s*[\'"](\w+)[\'"]\s*,\s*[\'"](\w+)[\'"]')

# Модуль ТТ-2 → файлы углубления, префиксы операций, данные, наборы испытаний.
MODULES_DEEP = {
    'M00': (['dashboards.py', 'static/dashboards.js', 'static/deep.js', 'static/services.js', 'deep_search.py'], ['dashboard', 'metric', 'dash', 'search'],
            'dashboards, metrics, ui_prefs, settings.widgets, sessions',
            ['builder_test.py', 'deep_ui_test.js', 'e2e.js']),
    'M01': (['deep_plan.py'], ['proj', 'ptpl'],
            'projects, project_templates, ui_prefs',
            ['deep_plan_test.py', 'api_test.py']),
    'M02': (['deep_plan.py'], ['task'],
            'tasks (полный состав разделов 1–7), ui_prefs',
            ['deep_plan_test.py', 'deep_sync_test.py', 'api_test.py']),
    'M03': (['deep_plan.py'], ['board'],
            'boards, tasks.status, settings.wip',
            ['deep_plan_test.py', 'deep_ui_test.js']),
    'M04': (['deep_plan.py', 'raster.py'], ['gantt'],
            'tasks.start/end/deps, projects.baseline/baselines, ui_prefs',
            ['deep_plan_test.py', 'graph_test.py', 'deep_ui_test.js']),
    'M05': (['deep_res.py'], ['res', 'rcal', 'asg', 'scn'],
            'resources, res_calendars, assignments, res_scenarios, users.capacity/absences, time_entries',
            ['deep_res_test.py', 'acceptance_gaps_test.py']),
    'M06': (['deep_labor.py'], ['time', 'sheet'],
            'time_entries (в т.ч. непроектные), timesheets',
            ['deep_labor_test.py']),
    'M07': (['deep_ctrl.py'], ['cp', 'dev', 'ca', 'ctl'],
            'control_points, deviations, corr_actions, tasks, projects, events',
            ['deep_ctrl_test.py']),
    'M08': (['deep_ctrl.py'], ['risk'],
            'risks (матрица 5×5, остаточный риск, мероприятия)',
            ['deep_ctrl_test.py', 'security_test.py']),
    'M09': (['deep_docs.py', 'deep_files.py'], ['doc'],
            'docs, doc_versions, doc_kits, data/files/{docId}_v{v}.bin',
            ['deep_docs_test.py']),
    'M10': (['deep_docs.py', 'deep_calc.py'], ['model', 'ds', 'calc'],
            'calcs, calc_models, calc_datasets',
            ['deep_docs_test.py']),
    'M11': (['deep_analytics.py', 'deep_cost.py'], ['an', 'cost'],
            'analytic_metrics, dashboards, metrics, calc_datasets, cost_rates',
            ['deep_analytics_test.py', 'deep_cost_test.py']),
    'M12': (['deep_cal.py', 'deep_res.py'], ['cal'],
            'cal_events, reminders, res_calendars',
            ['deep_res_test.py', 'deep_ui_test.js']),
    'M13': (['deep_reports.py'], ['rpt', 'rtpl', 'rsched'],
            'reports, report_templates, report_schedules, notifications',
            ['deep_reports_test.py']),
    'M14': (['deep_sys.py', 'deep_sync.py', 'deep_rules.py', 'deployment.py'], ['sys', 'admin', 'sync', 'net', 'rule'],
            'users, settings, sessions, sync_ops, sys_protocols, automation_rules, rule_runs, резервные комплекты',
            ['deep_sys_test.py', 'deep_sync_test.py', 'deep_rules_test.py', 'acceptance_m14_m15_test.py', 'deployment_test.py']),
    'M15': (['deep_sys.py'], ['audit', 'client', 'sys'],
            'events (SHA-256 цепочка), audit_archives, sys_protocols',
            ['deep_sys_test.py', 'audit_test.py', 'log_test.py']),
    'M16': (['static/deep.js', 'deep_vote.py'], ['meeting', 'directive', 'vote'],
            'meetings, meeting_tasks, templates, meeting_votes',
            ['deep_ui_test.js', 'deep_vote_test.py', 'e2e.js']),
    'M17': (['dashboards.py', 'static/dashboards.js'], ['dashboard', 'metric', 'protocol'],
            'dashboards, metrics',
            ['builder_test.py', 'builder_e2e.js']),
}


def ops():
    """(операция, обработчик, право, файл:строка, назначение) по всем серверным файлам."""
    out = []
    for f, src in TEXT.items():
        marks = list(REG.finditer(src))
        for i, m in enumerate(marks):
            op = m.group(1)
            after = src[m.end():]
            fm = re.search(r'def\s+(\w+)\s*\(', after)
            fn = fm.group(1) if fm else '?'
            # Несколько @reg подряд навешиваются на один обработчик — тело ищем
            # после всех декораторов, до следующего @reg.
            hstart = m.end() + (fm.start() if fm else 0)
            nxt = next((mm.start() for mm in marks if mm.start() > hstart), len(src))
            body = src[hstart:min(nxt, hstart + 4000)]
            dm = re.search(r'def\s+\w+\s*\([^)]*\):\s*\n\s*"""([^\n]*)', body)
            doc = dm.group(1).strip().rstrip('"').strip() if dm else ''
            gm = GUARD.search(body) or CAN.search(body)
            right = '%s/%s' % (gm.group(1), gm.group(2)) if gm else '—'
            line = src[:m.start()].count('\n') + 1
            out.append((op, fn, right, '%s:%d' % (f, line), doc))
    return out


def tables():
    out = []
    for m in re.finditer(r'CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\);', SCHEMA, re.S):
        name, body = m.groups()
        cols = []
        for line in body.splitlines():
            line = line.strip().rstrip(',')
            mm = re.match(r'"?(\w+)"?\s+([A-Z]+[\w() ,]*)', line)
            if mm and mm.group(1).upper() not in ('PRIMARY', 'FOREIGN', 'UNIQUE', 'CONSTRAINT', 'CHECK'):
                cols.append((mm.group(1), mm.group(2).strip()))
        out.append((name, cols))
    return out


def main():
    DOCS.mkdir(exist_ok=True)
    ver = re.search(r'VERSION\s*=\s*"([^"]+)"', SERVER).group(1)
    schema_ver = re.search(r'SCHEMA_VERSION\s*=\s*(\d+)', SERVER).group(1)
    ops_ = ops()
    tabs = tables()
    deep_tables = re.search(r'DEEP_TABLES\s*=\s*\[(.*?)\]', SERVER, re.S)
    deep_tables = re.findall(r'"(\w+)"', deep_tables.group(1)) if deep_tables else []
    (DOCS / 'АРХИТЕКТУРА.md').write_text(f"""# Архитектура СУП-ИП {ver}

## Назначение
СУП-ИП — автономная система управления проектами, поручениями, документами,
рисками, расчётами, аналитикой и эксплуатацией. Сервер не требует внешних
облачных сервисов; клиент — статическое SPA, обслуживаемое тем же процессом.

## Компоненты
| Компонент | Файл | Ответственность |
|---|---|---|
| HTTP/RPC-сервер | `sup-ip/server.py` | сессии, ACL, RPC, экспорт, журналы, планировщик |
| Схема и миграции | `sup-ip/server.py` (SCHEMA/MIGRATIONS, версия {schema_ver}) | PostgreSQL, версия схемы, convergence |
| Общий слой углубления | `sup-ip/deepcore.py` | реестр сущностей, права, ревизии, массовые операции, аудит, настройки представлений |
| Углубление M01–M04 | `sup-ip/deep_plan.py` | шаблоны проектов, ЖЦ/архив, состав задач, доски, график, критический путь |
| Углубление M05/M12 | `sup-ip/deep_res.py`, `sup-ip/deep_cal.py` | ресурсы, календари, назначения, сценарии, конфликты, календарь событий |
| Углубление M07/M08 | `sup-ip/deep_ctrl.py` | контрольные точки, отклонения, корректирующие мероприятия, эскалация, риски 5×5 |
| Углубление M06 | `sup-ip/deep_labor.py` | трудозатраты, непроектные активности, табели, согласование, импорт/экспорт |
| Углубление M09/M10 | `sup-ip/deep_docs.py`, `sup-ip/deep_files.py`, `sup-ip/deep_calc.py` | классификатор, маршруты, файлы/версии, модели расчётов, наборы данных, очередь расчётов |
| Углубление M11/M13 | `sup-ip/deep_analytics.py`, `sup-ip/deep_reports.py` | показатели и формулы, каталог отчётов, мастер, шаблоны, расписания, происхождение данных |
| Растровый вывод графика | `sup-ip/raster.py` | PNG диаграммы Ганта без внешних библиотек |
| Синхронизация и офлайн | `sup-ip/deep_sync.py` | очередь операций, идемпотентность, конфликты, дельта-выдача |
| Системные испытания | `sup-ip/deep_sys.py` | стенд, самопроверка установки, протоколы СИ, нагрузочные замеры |
| Клиентское ядро | `sup-ip/static/index.html` | состояние, дельта-синхронизация, маршрутизация |
| Экранные модули | `sup-ip/static/index.html`, `sup-ip/static/dashboards.js`, `sup-ip/static/deep.js` | M00–M17, конструктор панелей, углублённые экраны, очередь офлайн |
| Генерация документов | `sup-ip/docgen.py` | DOCX/XLSX/PDF/CSV/HTML без внешних зависимостей |
| Эксплуатация | `sup-ip/deployment.py`, `sup-ip/installer/` | снимки, откат, NSIS, служба Windows |
| Испытания | `sup-ip/tests/`, `tools/run_acceptance.py` | API/E2E/нагрузка/протоколы |

## Поток данных
1. Браузер вызывает `/api/login`, `/api/state`, `/api/rpc`.
2. Сервер проверяет сессию, Origin/Referer, матрицу прав и ревизию объекта.
3. Изменения сохраняются в PostgreSQL и файловом хранилище атомарно.
4. События пишутся в журнал M15 с correlation ID и SHA-256 цепочкой; планировщик формирует уведомления.
5. Клиент получает полную или дельта-выдачу и обновляет экраны.
6. При потере связи клиент складывает операции в очередь (`static/deep.js`), а после
   восстановления передаёт их `sync.push` пачками до 50 с идемпотентностью по `opId`;
   конфликты ревизий возвращаются клиенту и разрешаются через `sync.resolve`.

## Границы доверия
- Все мутации проходят через ACL и валидацию payload.
- Углублённые модули не выполняют произвольный SQL: выборки идут через `deepcore`
  с проекцией прав, а массовые операции проверяют право на каждый объект.
- Секреты не попадают в журналы и резервные комплекты.
- Восстановление проверяет SHA-256 и откатывает БД/файлы при сбое.
- Production-профиль запрещает demo-набор, стандартные пароли и отсутствие TLS.

## Развёртывание
- Windows: NSIS-установщик, служба, автоперезапуск, резервная копия перед обновлением.
- Linux/systemd: тот же исполняемый контур, служба и журналы.
- Резервное копирование: JSON/ZIP-комплект таблиц, конфигурации и файлов.
- Откат: снимок программы/конфигурации; схема БД не понижается автоматически.

## Ограничения текущей приёмки
- Windows install/upgrade/rollback проверяется отдельным Windows-контуром CI;
  локальный Linux-прогон не подменяет это испытание.
- Нагрузочный контур фиксирует CPU/memory/cgroup в протоколе.
- Экранная приёмка углубления выполняется набором `tests/deep_ui_test.js` на реальном
  клиентском коде в Node VM с моделью DOM: пиксельная геометрия не проверяется,
  вместо неё проверяются правила адаптивной вёрстки 1920×1080 и 1366×768.
- Полнота критериев ТТ-2 подтверждается только протоколом конкретных проверок.
""", encoding='utf-8')

    lines = [f'# Реестр API СУП-ИП {ver}', '',
             'Источник: декораторы `@reg` в серверном контуре — `sup-ip/server.py`,',
             '`sup-ip/dashboards.py`, `sup-ip/deep_*.py` (слой углубления M00–M15).',
             'Транспорт: `POST /api/rpc` с телом `{"action": ..., "payload": ...}`.',
             'Чтения: `GET /api/state`, `GET /api/state/delta`, `GET /api/health`.',
             'Колонка «Право» — первая проверка `guard`/`can` в обработчике (модуль/действие);',
             '«—» означает проверку внутри вызываемых функций модуля.', '',
             f'Всего операций: **{len(ops_)}**.', '',
             '| Файл | Операций |', '|---|---:|']
    for f in TEXT:
        n = sum(1 for o in ops_ if o[3].startswith(f + ':'))
        lines.append(f'| `{f}` | {n} |')
    lines += ['', '## Операции', '',
              '| Операция | Обработчик | Право | Источник | Краткое назначение |',
              '|---|---|---|---|---|']
    for op, fn, right, src, doc in sorted(ops_, key=lambda o: o[0]):
        lines.append(f'| `{op}` | `{fn}` | `{right}` | `{src}` | {doc or "—"} |')
    (DOCS / 'РЕЕСТР-API.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    lines = [f'# Схема БД СУП-ИП {ver}', '',
             f'Источник: DDL в `sup-ip/server.py` (SCHEMA + DEEP_SCHEMA + MIGRATIONS), версия схемы {schema_ver}.', '',
             f'Таблиц: **{len(tabs)}**, из них слой углубления: **{len(deep_tables)}**.', '',
             '| Таблица | Слой | Колонки |', '|---|---|---|']
    for name, cols in tabs:
        layer = 'углубление' if name in deep_tables else 'ядро'
        lines.append(f'| `{name}` | {layer} | ' + ', '.join(f'`{c}` {t}' for c, t in cols) + ' |')
    (DOCS / 'СХЕМА-БД.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    # Нумерация модулей берётся из авторитетного MODULES сервера, а не из отдельной копии.
    mm = re.search(r'MODULES\s*=\s*\{(.*?)\}', SERVER, re.S).group(1)
    pairs = re.findall(r'"(\w+)"\s*:\s*"(M\d+)"', mm)
    names = {
        'M00': 'Дашборд', 'M01': 'Портфель проектов', 'M02': 'Задачи', 'M03': 'Канбан',
        'M04': 'Диаграмма Ганта', 'M05': 'Ресурсы', 'M06': 'Трудозатраты', 'M07': 'Контроль',
        'M08': 'Риски', 'M09': 'Документы', 'M10': 'Инженерные расчёты', 'M11': 'Аналитика',
        'M12': 'Календарь', 'M13': 'Отчётность', 'M14': 'Администрирование', 'M15': 'Журнал событий',
        'M16': 'Совещания и поручения', 'M17': 'Конструктор панелей',
    }
    lines = [f'# Модульные карты СУП-ИП {ver}', '',
             'Каждая карта связывает модуль ТТ-2 с кодом, данными, операциями API и наборами испытаний.',
             'Реестр требований: `tools/traceability.json`, протокол: `docs/protocols/acceptance-latest.json`.', '']
    for key, mid in pairs:
        files, prefixes, data, tests = MODULES_DEEP.get(mid, ([], [], key, []))
        code = ['server.py', 'static/index.html'] + files
        own = sorted({o[0] for o in ops_ if o[0].split('.')[0] in prefixes})
        lines += [f'## {mid} — {names.get(mid, key)}',
                  '- Код: ' + ', '.join(f'`{f}`' for f in code),
                  f'- Данные: `{data}`',
                  '- Операции API (%d): %s' % (len(own), ', '.join(f'`{o}`' for o in own) or '—'),
                  '- Испытания: ' + (', '.join(f'`sup-ip/tests/{t}`' for t in tests) or '—'),
                  '- Протокол: `docs/protocols/acceptance-latest.json`, карта покрытия `tools/coverage_map.json`',
                  '- Критерии: `tools/traceability.json`, модуль ' + mid, '']
    (DOCS / 'МОДУЛЬНЫЕ-КАРТЫ.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('Созданы АРХИТЕКТУРА, РЕЕСТР-API (%d операций), СХЕМА-БД (%d таблиц), МОДУЛЬНЫЕ-КАРТЫ'
          % (len(ops_), len(tabs)))


if __name__ == '__main__':
    main()