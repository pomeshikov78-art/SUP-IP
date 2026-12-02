#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Генерация проектной документации BUG-016 из исходников сервера.

Создаёт:
  docs/АРХИТЕКТУРА.md
  docs/РЕЕСТР-API.md
  docs/СХЕМА-БД.md
  docs/МОДУЛЬНЫЕ-КАРТЫ.md

Запуск: python3 tools/make_project_docs.py
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'sup-ip'
DOCS = ROOT / 'docs'
SERVER = (APP / 'server.py').read_text(encoding='utf-8')
SCHEMA = SERVER
MIGR = re.findall(r'CREATE TABLE IF NOT EXISTS\s+(\w+)', SERVER)


def ops():
    out = []
    for m in re.finditer(r'@reg\("([^"]+)"\)', SERVER):
        op = m.group(1)
        rest = SERVER[m.end():m.end() + 400]
        fm = re.search(r'def\s+(\w+)\s*\(', rest)
        fn = fm.group(1) if fm else '?'
        dm = re.search(r'def\s+\w+\s*\([^)]*\):\s*\n\s*"""([^\n]*)', rest)
        doc = dm.group(1).strip() if dm else ''
        out.append((op, fn, doc))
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
    ops_ = ops()
    tabs = tables()
    (DOCS / 'АРХИТЕКТУРА.md').write_text(f"""# Архитектура СУП-ИП {ver}

## Назначение
СУП-ИП — автономная система управления проектами, поручениями, документами,
рисками, расчётами, аналитикой и эксплуатацией. Сервер не требует внешних
облачных сервисов; клиент — статическое SPA, обслуживаемое тем же процессом.

## Компоненты
| Компонент | Файл | Ответственность |
|---|---|---|
| HTTP/RPC-сервер | `sup-ip/server.py` | сессии, ACL, RPC, экспорт, журналы, планировщик |
| Схема и миграции | `sup-ip/schema.sql`, `sup-ip/migrations/` | PostgreSQL, версия схемы, convergence |
| Клиентское ядро | `sup-ip/static/app.js`, `sup-ip/static/core.js` | состояние, дельта-синхронизация, маршрутизация |
| Экранные модули | `sup-ip/static/m*.js`, `dashboards.js` | M00–M17, конструктор панелей |
| Генерация документов | `sup-ip/docgen.py` | DOCX/XLSX/PDF/CSV/HTML без внешних зависимостей |
| Эксплуатация | `sup-ip/deployment.py`, `sup-ip/installer/` | снимки, откат, NSIS, служба Windows |
| Испытания | `sup-ip/tests/`, `tools/run_acceptance.py` | API/E2E/нагрузка/протоколы |

## Поток данных
1. Браузер вызывает `/api/login`, `/api/state`, `/api/rpc`.
2. Сервер проверяет сессию, Origin/Referer, матрицу прав и ревизию объекта.
3. Изменения сохраняются в PostgreSQL и файловом хранилище атомарно.
4. События пишутся в журнал M15; планировщик формирует уведомления M14.
5. Клиент получает полную или дельта-выдачу и обновляет экраны.

## Границы доверия
- Все мутации проходят через ACL и валидацию payload.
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
- Полнота критериев ТТ-2 подтверждается только протоколом конкретных проверок.
""", encoding='utf-8')

    lines = [f'# Реестр API СУП-ИП {ver}', '',
             'Источник: декораторы `@reg` в `sup-ip/server.py`.',
             'Транспорт: `POST /api/rpc` с телом `{"action": ..., "payload": ...}`.',
             'Чтения: `GET /api/state`, `GET /api/state/delta`, `GET /api/health`.', '',
             '| Операция | Обработчик | Краткое назначение |', '|---|---|---|']
    for op, fn, doc in ops_:
        lines.append(f'| `{op}` | `{fn}` | {doc or "—"} |')
    (DOCS / 'РЕЕСТР-API.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    lines = [f'# Схема БД СУП-ИП {ver}', '', 'Источник: DDL в `sup-ip/server.py` (SCHEMA + MIGRATIONS).', '',
             '| Таблица | Колонки |', '|---|---|']
    for name, cols in tabs:
        lines.append(f'| `{name}` | ' + ', '.join(f'`{c}` {t}' for c, t in cols) + ' |')
    (DOCS / 'СХЕМА-БД.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    mods = {
        'M00': ('Пользователи и доступ', 'server.py, static/m00.js', 'users, sessions, roles'),
        'M01': ('Портфель проектов', 'server.py, static/m01.js', 'projects'),
        'M02': ('Задачи и графики', 'server.py, static/m02.js, graph.js', 'tasks'),
        'M03': ('Ресурсы', 'server.py, static/m03.js', 'users.capacity/absences'),
        'M04': ('Трудозатраты', 'server.py, static/m04.js', 'time_entries'),
        'M05': ('Бюджеты', 'server.py, static/m05.js', 'projects.budgetHours'),
        'M06': ('Контроль', 'server.py, static/m06.js', 'tasks, projects, events'),
        'M07': ('Контроль отклонений', 'server.py, static/m07.js', 'events, notifications'),
        'M08': ('Риски', 'server.py, static/m08.js', 'risks'),
        'M09': ('Документы', 'server.py, static/m09.js, docgen.py', 'docs, doc_versions, files'),
        'M10': ('Расчёты', 'server.py, static/m10.js', 'calcs'),
        'M11': ('Аналитика', 'server.py, static/m11.js, dashboards.js', 'settings, snapshots'),
        'M12': ('Календарь', 'server.py, static/m12.js', 'calendar_events'),
        'M13': ('Отчётность', 'server.py, static/m13.js, docgen.py', 'reports'),
        'M14': ('Уведомления и эксплуатация', 'server.py, static/m14.js, deployment.py', 'notifications, events'),
        'M15': ('Аудит и журналы', 'server.py, static/m15.js', 'events'),
        'M16': ('Совещания и поручения', 'server.py, static/m16.js', 'meetings, tasks.directive'),
        'M17': ('Панели руководителя', 'dashboards.py, static/dashboards.js', 'settings.dashboards'),
    }
    lines = [f'# Модульные карты СУП-ИП {ver}', '']
    for mid, (name, files, data) in mods.items():
        lines += [f'## {mid} — {name}', f'- Код: `{files}`', f'- Данные: `{data}`',
                  '- Испытания: `sup-ip/tests/`, протокол `docs/protocols/acceptance-latest.json`',
                  '- Критерии: `tools/traceability.json`, модуль ' + mid, '']
    (DOCS / 'МОДУЛЬНЫЕ-КАРТЫ.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('Созданы АРХИТЕКТУРА, РЕЕСТР-API, СХЕМА-БД, МОДУЛЬНЫЕ-КАРТЫ')


if __name__ == '__main__':
    main()
