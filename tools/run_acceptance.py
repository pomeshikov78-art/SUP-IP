#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Запуск наборов приёмочных испытаний с протоколом по каждой проверке.

В отличие от простого суммирования ok/FAIL, сохраняет имя каждой проверки,
набор, код возврата и окружение. Реестр трассируемости использует этот
протокол вместе с tools/coverage_map.json: критерий подтверждается только
если все сопоставленные проверки реально прошли в последнем прогоне.

Запуск из корня репозитория:
    python3 tools/run_acceptance.py --out docs/protocols/acceptance-v1.30.0.json
    python3 tools/run_acceptance.py --only api_test.py,graph_test.py
"""
import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'sup-ip'
PY = sys.executable or 'python3'
NODE = os.environ.get('NODE', 'node')

DEFAULT_SUITES = [
    ('builder_test.py', [PY, 'tests/builder_test.py']),
    ('coverage_m00_m01_m17_test.py', [PY, 'tests/coverage_m00_m01_m17_test.py']),
    ('builder_e2e.js', [NODE, 'tests/builder_e2e.js']),
    ('e2e_flow_test.py', [PY, 'tests/e2e_flow_test.py']),
    ('protocol_test.py', [PY, 'tests/protocol_test.py']),
    ('delta_test.py', [PY, 'tests/delta_test.py']),
    ('api_test.py', [PY, 'tests/api_test.py']),
    ('graph_test.py', [PY, 'tests/graph_test.py']),
    ('validation_test.py', [PY, 'tests/validation_test.py']),
    ('export_test.py', [PY, 'tests/export_test.py']),
    ('audit_test.py', [PY, 'tests/audit_test.py']),
    ('log_test.py', [PY, 'tests/log_test.py']),
    ('cache_test.py', [PY, 'tests/cache_test.py']),
    ('schema_test.py', [PY, 'tests/schema_test.py']),
    ('security_test.py', [PY, 'tests/security_test.py']),
    ('concurrency_test.py', [PY, 'tests/concurrency_test.py']),
    ('notif_cycle_test.py', [PY, 'tests/notif_cycle_test.py']),
    ('integrity_test.py', [PY, 'tests/integrity_test.py']),
    ('docgen_test.py', [PY, 'tests/docgen_test.py']),
    # L-06: комплектность и целостность шрифтов PDF (эталон DejaVu, SHA-256).
    ('fonts_test.py', [PY, 'tests/fonts_test.py']),
    ('setup_test.py', [PY, 'tests/setup_test.py']),
    ('deployment_test.py', [PY, 'tests/deployment_test.py']),
    # L-10: целевой объём хранилища — защита JSON-копии, масштабирование ZIP, целостность.
    ('storage_scale_test.py', [PY, 'tests/storage_scale_test.py']),
    # L-01: приёмка поставки на эталонном ПК — генератор протокола Windows 10/11 x64.
    ('reference_acceptance_test.py', [PY, 'tests/reference_acceptance_test.py']),
    # AT-05/AT-06: учебное восстановление — сверка с копией и отсутствие частичного состояния.
    ('restore_drill_test.py', [PY, 'tests/restore_drill_test.py']),
    # AT-08: автономность контура — замок исходящих соединений и рабочий сценарий без выхода наружу.
    ('airgap_test.py', [PY, 'tests/airgap_test.py']),
    # Настройка паролей пользователей администратором (М14): выдача и смена пароля.
    ('user_password_test.py', [PY, 'tests/user_password_test.py']),
    # AT-04: безопасные настройки по умолчанию — HTTPS, секреты, cookie, блокировка перебора.
    ('security_defaults_test.py', [PY, 'tests/security_defaults_test.py']),
    # AT-14: каталог событий M15 покрывает обязательные операции (категории, цепочка хешей).
    ('audit_catalog_test.py', [PY, 'tests/audit_catalog_test.py']),
    # AT-15: связи, статусы, ответственные, сроки и аудит M16 сохранены.
    ('meeting_links_test.py', [PY, 'tests/meeting_links_test.py']),
    # Откат БД/файлов одной командой (L-05): проверяется на живой БД, поэтому DSN
    # берётся из окружения так же, как в schema_test.py и integrity_test.py.
    ('rollback_test.py', [PY, 'tests/rollback_test.py']),
    ('templates_test.py', [PY, 'tests/templates_test.py']),
    ('docs_test.py', [PY, 'tests/docs_test.py']),
    # Реестр требований и дефектов проверяется в общем протоколе: критерий AT-20
    # (реестр дефектов) засчитывается только зелёным набором, а не меткой в файле.
    # Нагрузка идёт ДО отчётов о готовности: критерий AT-09 подтверждается набором
    # load_test.py, а отчёт видит только уже исполненные наборы протокола — при обратном
    # порядке AT-09 «не подкреплён» в каждом прогоне (L-11/приёмка 1.42.0).
    ('load_test.py', [PY, 'tests/load_test.py', '--seed', '--dsn', os.environ.get('SUPIP_DSN', 'dbname=supip user=supip password=supip host=127.0.0.1'), '--out', str(ROOT / 'docs/protocols/load-acceptance.json')]),
    ('traceability_test.py', [PY, 'tests/traceability_test.py']),
    ('acceptance_gaps_test.py', [PY, 'tests/acceptance_gaps_test.py']),
    ('acceptance_m14_m15_test.py', [PY, 'tests/acceptance_m14_m15_test.py']),
    ('acceptance_core_test.py', [PY, 'tests/acceptance_core_test.py']),
    ('acceptance_ui_test.js', [NODE, 'tests/acceptance_ui_test.js']),
    # L-09: пиксельная геометрия раскладки на целевых разрешениях 1366×768 и 1920×1080.
    ('geometry_ui_test.js', [NODE, 'tests/geometry_ui_test.js']),
    ('e2e.js', [NODE, 'tests/e2e.js']),
    # Наборы углубления M00–M15 (v1.30.0): API-испытания модулей + экранная
    # приёмка на реальном клиентском коде в Node VM (без браузера).
    ('deep_plan_test.py', [PY, 'tests/deep_plan_test.py']),
    ('deep_res_test.py', [PY, 'tests/deep_res_test.py']),
    ('deep_ctrl_test.py', [PY, 'tests/deep_ctrl_test.py']),
    ('deep_labor_test.py', [PY, 'tests/deep_labor_test.py']),
    ('deep_docs_test.py', [PY, 'tests/deep_docs_test.py']),
    ('deep_analytics_test.py', [PY, 'tests/deep_analytics_test.py']),
    ('deep_reports_test.py', [PY, 'tests/deep_reports_test.py']),
    ('deep_sync_test.py', [PY, 'tests/deep_sync_test.py']),
    ('deep_sys_test.py', [PY, 'tests/deep_sys_test.py']),
    ('deep_ui_test.js', [NODE, 'tests/deep_ui_test.js']),
    # Наборы сквозных сервисов (v1.31.0): поиск по M00–M17 и правила автоматизации.
    ('deep_search_test.py', [PY, 'tests/deep_search_test.py']),
    ('deep_rules_test.py', [PY, 'tests/deep_rules_test.py']),
    ('deep_services_ui_test.js', [NODE, 'tests/deep_services_ui_test.js']),
    # Голосование M16 и стоимостная модель M11 (v1.32.0).
    ('deep_vote_test.py', [PY, 'tests/deep_vote_test.py']),
    ('deep_cost_test.py', [PY, 'tests/deep_cost_test.py']),
    ('install_preflight_test.py', [PY, 'tests/install_preflight_test.py']),
    ('installer_full_test.py', [PY, 'tests/installer_full_test.py']),
    # AT-11: типы связей M04 (FS/SS/FF/SF) сверены с расчётным эталоном.
    ('gantt_links_test.py', [PY, 'tests/gantt_links_test.py']),
    # AT-12: сквозной сценарий M06 → M07 с ролями и историей.
    ('flow_m06_m07_test.py', [PY, 'tests/flow_m06_m07_test.py']),
    # AT-13: хэши и версии документов M09, версии и параметры моделей M10.
    ('hash_version_test.py', [PY, 'tests/hash_version_test.py']),
    # AT-16: сквозной сценарий конструктора дашбордов DASH-01…17 и права доступа.
    ('dashboards_e2e_test.py', [PY, 'tests/dashboards_e2e_test.py']),
    # AT-17: персонализация главного дашборда M00 — сохранение, валидация и права роли.
    ('dashboards_personal_e2e_test.py', [PY, 'tests/dashboards_personal_e2e_test.py']),
    # AT-18 (L-01): приём протокола эталонного ПК Windows и засчитывание критерия.
    ('reference_import_test.py', [PY, 'tests/reference_import_test.py']),
    # Правило выпуска: README и протоколы сохраняются за номером версии (снимки выпуска).
    ('release_snapshot_test.py', [PY, 'tests/release_snapshot_test.py']),
    # AT-19: активы релиза подтверждены контрольными суммами (SHA256SUMS.txt).
    ('release_checksums_test.py', [PY, 'tests/release_checksums_test.py']),
    # AT-19: скачанный релиз проверяется по суммам и протоколу приёмки (verify_release.py).
    ('release_verify_test.py', [PY, 'tests/release_verify_test.py']),
    # AT-19: сводный документ доказательств выпусков выводится из оглавления снимков.
    ('release_history_test.py', [PY, 'tests/release_history_test.py']),
    # AT-19: комплект приёмки выпуска — один архив для комиссии (методика + доказательства).
    ('acceptance_pack_test.py', [PY, 'tests/acceptance_pack_test.py']),
    # AT-19: перечень критериев приёмки AT-01…AT-20 с доказательствами из снимка выпуска.
    ('acceptance_criteria_test.py', [PY, 'tests/acceptance_criteria_test.py']),
    # AT-19: доказательства выпуска не убывают — сравнение снимков по именам проверок.
    ('evidence_diff_test.py', [PY, 'tests/evidence_diff_test.py']),
    # AT-10: модульные чек-листы M00–M15 закрыты, открытых P0/P1 нет.
    # Набор читает протокол приёмки, поэтому идёт после содержательных наборов; собственную
    # запись он не судит (при дополняющем прогоне `--only` в протоколе остаётся прежний результат).
    ('module_checklists_test.py', [PY, 'tests/module_checklists_test.py']),
    # Отчёт о готовности сверяет подтверждённые AT-критерии с зелёными наборами протокола,
    # поэтому идёт последним: к этому моменту записаны все наборы, включая свидетельства
    # AT-10 (module_checklists_test.py), AT-11/AT-12 (gantt_links_test.py, flow_m06_m07_test.py),
    # AT-13 (hash_version_test.py), AT-16 (dashboards_e2e_test.py),
    # AT-17 (dashboards_personal_e2e_test.py), AT-18 (reference_import_test.py) и
    # снимки выпуска (release_snapshot_test.py).
    ('readiness_report_test.py', [PY, 'tests/readiness_report_test.py']),
]

LINE = re.compile(r'^\s*(ok|FAIL)\s+(.+?)\s*$')


def parse(text):
    checks = []
    for line in text.splitlines():
        m = LINE.match(line)
        if not m:
            continue
        status, rest = m.groups()
        # Имя проверки отделено от пояснения двумя пробелами; сами имена
        # тоже могут содержать пробелы, поэтому режем только по первому
        # двойному пробелу после имени. В наших наборах ok-строки не имеют
        # хвоста, FAIL-строки имеют "  — причина".
        name = rest.split('  ')[0].strip()
        checks.append({'name': name, 'passed': status == 'ok',
                       'detail': rest[len(name):].strip(' —')})
    return checks


def environment():
    env = {'platform': platform.platform(), 'python': sys.version.split()[0],
           'node': os.environ.get('NODE_VERSION', ''),
           'cpu_count': os.cpu_count(),
           'cgroup_memory_max': _read('/sys/fs/cgroup/memory.max')
               or _read('/sys/fs/cgroup/memory/memory.limit_in_bytes'),
           'cgroup_cpu_max': _read('/sys/fs/cgroup/cpu.max')
               or _read('/sys/fs/cgroup/cpu/cpu.cfs_quota_us'),
           'cgroup_cpuset': _read('/sys/fs/cgroup/cpuset.cpus.effective')
               or _read('/sys/fs/cgroup/cpuset/cpuset.cpus')}
    try:
        env['node'] = subprocess.check_output([NODE, '--version'], text=True).strip()
    except Exception:
        pass
    return env


def stand_sched_period():
    """Интервал фонового цикла планировщика на стенде — по последней записи журнала.

    Цикл с интервалом 30 с идёт параллельно наборам и добавляет собственные публикации
    ревизии и доставки уведомлений: наборы это переносят (считают свой процесс и покрытие),
    но замеры §9.1 на загруженной машине получают лишний шум. Для чистых замеров стенд
    поднимают с `SUPIP_SCHED_PERIOD` (например, 21600)."""
    log = APP / 'data' / 'logs' / 'supip.log'
    try:
        text = log.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    found = re.findall(r'Планировщик уведомлений запущен \(интервал (\d+) с\)', text)
    return int(found[-1]) if found else None


def _read(p):
    try:
        return Path(p).read_text().strip()
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--only', default='', help='имена наборов через запятую')
    ap.add_argument('--exclude', default='',
                    help='наборы, которые не запускаются на этой машине (например, UI/E2E без '
                         'puppeteer); попадают в протокол отдельным списком и в конвейере CI')
    ap.add_argument('--timeout', type=int, default=1800)
    args = ap.parse_args()
    only = set(x.strip() for x in args.only.split(',') if x.strip())
    exclude = set(x.strip() for x in args.exclude.split(',') if x.strip())
    suites = [(n, c) for n, c in DEFAULT_SUITES
              if (not only or n in only) and n not in exclude]
    period = stand_sched_period()
    prev_finished = ''    # конец более раннего прогона при дополнении протокола
    out = {'started_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
           'environment': environment(), 'stand': {'sched_period_s': period},
           'suites': {}, 'excluded': sorted(exclude)}
    if period is not None and period < 300:
        print('ВНИМАНИЕ: планировщик стенда работает с интервалом %d с — его циклы идут '
              'параллельно наборам (наборы это переносят, но замеры §9.1 шумят). '
              'Для чистых замеров: SUPIP_SCHED_PERIOD=21600.' % period, flush=True)
    if only and Path(args.out).exists():
        prev = json.loads(Path(args.out).read_text(encoding='utf-8'))
        # Дополняющий прогон (например, нагрузка на изолированном стенде): результаты
        # остальных наборов берутся из предыдущего протокола, excluded сохраняется.
        out['suites'] = prev.get('suites', {})
        out['excluded'] = prev.get('excluded', []) or out['excluded']
        out['merged_from'] = prev.get('started_at')
        # Общий прогон не сужается до последнего дополнения: протокол — свидетельство
        # выпуска, и его интервал должен охватывать все наборы, а не только перезапущенные.
        if prev.get('started_at'):
            out['started_at'] = prev['started_at']
        if prev.get('finished_at'):
            prev_finished = prev['finished_at']
        print('Дополнение протокола %s: наборы %s' % (prev.get('started_at'), ', '.join(sorted(only))),
              flush=True)
    failed = 0
    for name, cmd in suites:
        t0 = time.time()
        print('=== %s ===' % name, flush=True)
        try:
            r = subprocess.run(cmd, cwd=APP, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=args.timeout)
            text, rc = r.stdout, r.returncode
        except subprocess.TimeoutExpired as e:
            text = (e.stdout or '') + '\nTIMEOUT'
            rc = -1
        checks = parse(text)
        if name == 'load_test.py':
            lp = ROOT / 'docs/protocols/load-acceptance.json'
            if lp.exists():
                rep = json.loads(lp.read_text(encoding='utf-8'))
                checks = [{'name': '%s p95 ≤ %ss' % (cls, info['limit_s']),
                           'passed': bool(info['ok']),
                           'detail': 'p95=%.3f max=%.3f' % (info['p95_s'], info['max_s'])}
                          for cls, info in rep.get('classes', {}).items()]
                checks.append({'name': 'verdict OK', 'passed': rep.get('verdict') == 'OK', 'detail': ''})
        bad = sum(1 for c in checks if not c['passed'])
        ok = sum(1 for c in checks if c['passed'])
        out['suites'][name] = {'command': cmd, 'returncode': rc,
                               'passed': ok, 'failed': bad,
                               'seconds': round(time.time() - t0, 1),
                               'ran_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                               'checks': checks, 'log_tail': text[-4000:]}
        failed += bad + (1 if rc else 0)
        print('%s: %d ok, %d FAIL, rc=%d, %.1fs' % (name, ok, bad, rc,
                                                    time.time() - t0), flush=True)
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                  encoding='utf-8')
    out['finished_at'] = max(filter(None, [prev_finished,
                                           time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())]))
    out['ok'] = all(i['returncode'] == 0 and i['failed'] == 0 for i in out['suites'].values())
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2),
                              encoding='utf-8')
    print('ИТОГО: %s → %s' % ('OK' if not failed else 'FAIL', args.out))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
