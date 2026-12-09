#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Испытания единого установщика «всё в одном» (v1.31.0).

Проверяется то, что можно проверить без Windows и без кросс-компилятора:
  · формат встроенной поставки — упаковка и разбор, совпадение SHA-256 каждого файла;
  · состав поставки — сервер, клиент, документация, наборы испытаний, сценарии установки;
  · согласованность оболочки (installer/full/setup_full.c) и формата: сигнатура, 32-байтовый
    след, смещение и размер, запуск сценария setup_full.ps1;
  · сценарии настройки и удаления — вызов мастера --install-auto, ярлыки, запись в реестре,
    удаление без затрагивания посторонних процессов;
  · готовый файл dist/SUP-IP-Setup-full-Arena.exe — если он собран, он разбирается обратно
    и сверяется с описью.

Запуск: python3 tests/installer_full_test.py
"""
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
TESTS = Path(__file__).resolve().parent
APP = TESTS.parent
REPO = APP.parent
TOOL = REPO / 'tools' / 'build_full_installer.py'
STUB_C = APP / 'installer' / 'full' / 'setup_full.c'
SETUP_PS1 = APP / 'installer' / 'full' / 'setup_full.ps1'
UNINSTALL_PS1 = APP / 'installer' / 'full' / 'uninstall.ps1'

ok = 0
fail = 0
notes = []


def check(name, cond, detail=''):
    global ok, fail
    if cond:
        ok += 1
        print('  ok  ' + name)
    else:
        fail += 1
        print('  FAIL ' + name + (('  ' + str(detail)) if detail else ''))


def src(path):
    return path.read_text(encoding='utf-8')


print('== A. Формат встроенной поставки ==')
import build_full_installer as B  # noqa: E402

check('сигнатура следа — 16 байт', len(B.MAGIC) == 16, len(B.MAGIC))
check('размер следа — 32 байта', B.FOOTER == 32, B.FOOTER)
check('имя установщика — SUP-IP-Setup-full-Arena.exe', B.EXE_NAME == 'SUP-IP-Setup-full-Arena.exe', B.EXE_NAME)
ver_on_disk = B.version()
check('версия сборки читается из server.py', re.match(r'^\d+\.\d+\.\d+$', ver_on_disk) is not None, ver_on_disk)

with tempfile.TemporaryDirectory() as td:
    fake = Path(td)
    (fake / 'sub').mkdir()
    (fake / 'a.txt').write_text('первый файл', encoding='utf-8')
    (fake / 'sub' / 'б.bin').write_bytes(b'\x00\x01\x02' * 100)
    items = [(fake / 'a.txt', 'a.txt'), (fake / 'sub' / 'б.bin', 'sub/б.bin')]
    payload, size = B.payload_bytes(items)
    check('упаковка: размер поставки совпадает с суммой записей', size == len(payload), (size, len(payload)))
    # Разбор тем же порядком, что и в оболочке: uint16 длина имени, uint64 длина данных.
    pos, got = 0, []
    while pos < len(payload):
        nlen, dlen = struct.unpack_from('<HQ', payload, pos)
        pos += 10
        name = payload[pos:pos + nlen].decode('utf-8')
        pos += nlen
        body = payload[pos:pos + dlen]
        pos += dlen
        got.append((name, hashlib.sha256(body).hexdigest()))
    check('разбор: имена файлов с UTF-8 и вложенными каталогами',
          [n for n, _ in got] == ['a.txt', 'sub/б.bin'], [n for n, _ in got])
    check('разбор: содержимое совпадает (SHA-256)',
          got[0][1] == hashlib.sha256('первый файл'.encode('utf-8')).hexdigest())
    check('разбор: все записи прочитаны до конца', pos == len(payload), (pos, len(payload)))

    # Сборка «мини-установщика»: заглушка + поставка + след, затем проверка разборom.
    stub = fake / 'stub.exe'
    stub.write_bytes(b'MZ' + b'\x90' * 1022)
    dist = fake / 'out.exe'
    data = stub.read_bytes()
    with open(dist, 'wb') as f:
        f.write(data)
        f.write(payload)
        f.write(B.MAGIC)
        f.write(struct.pack('<QQ', len(data), len(payload)))
    check('след: смещение и размер согласованы с файлом',
          dist.stat().st_size == len(data) + len(payload) + B.FOOTER)
    entries = B.check(dist, required=False)
    check('проверка собранного файла возвращает все записи', len(entries) == 2, len(entries))

print('== B. Состав поставки ==')
items = B.collect()
names = {rel for _, rel in items}
for need in ('server.py', 'static/index.html', 'static/services.js', 'static/deep.js',
             'dashboards.py', 'deep_search.py', 'deep_rules.py', 'run.bat', 'requirements.txt',
             'installer/setup_full.ps1', 'installer/uninstall.ps1',
             'docs/РЕЕСТР-API.md', 'tools/build_full_installer.py',
             'tests/deep_search_test.py', 'tests/deep_rules_test.py',
             'tests/deep_services_ui_test.js', 'CHANGELOG.md', 'README.md'):
    check('в поставке есть ' + need, need in names)
check('поставка не содержит данных стенда (sup-ip/data)', not any(r.startswith('data/') for r in names),
      [r for r in names if r.startswith('data/')][:3])
check('поставка не содержит кэшей Python', not any('__pycache__' in r or r.endswith('.pyc') for r in names))
check('документация проекта не затенена README приложения',
      'APP-README.md' in names and 'README.md' in names)
check('сценарии установки разложены как installer/*.ps1',
      'installer/setup_full.ps1' in names and 'installer/full/setup_full.ps1' not in names)
check('пути поставки уникальны', len(names) == len(items), (len(names), len(items)))
# Регрессия: wheels/runtime/postgresql-setup.exe добавляются явно и не должны
# дублироваться общим обходом sup-ip/ (баг приводил к падению сборки standalone_offline).
_whl = APP / 'installer' / 'wheels' / '_regress.whl'
_rt = APP / 'installer' / 'runtime' / 'python' / '_regress.txt'
_whl.parent.mkdir(parents=True, exist_ok=True)
_rt.parent.mkdir(parents=True, exist_ok=True)
_whl.write_bytes(b'PK\x03\x04regress')
_rt.write_text('regress', encoding='utf-8')
try:
    _items2 = B.collect()
    _names2 = [rel for _, rel in _items2]
    check('крупные компоненты не дублируются при наличии wheels/runtime',
          len(set(_names2)) == len(_names2),
          [r for r in set(_names2) if _names2.count(r) > 1][:3])
    check('wheels и runtime попадают в поставку ровно один раз',
          _names2.count('installer/wheels/_regress.whl') == 1
          and _names2.count('installer/runtime/python/_regress.txt') == 1)
finally:
    _whl.unlink(missing_ok=True)
    _rt.unlink(missing_ok=True)

print('== C. Оболочка установщика ==')
c = src(STUB_C)
check('оболочка распаковывает записи формата (uint16 + uint64)',
      'rd16(' in c and 'rd64(' in c and 'unsigned short nlen' in c)
check('оболочка ищет след в конце файла', 'FOOTER_SIZE' in c and 'fsize.QuadPart - FOOTER_SIZE' in c)
check('оболочка проверяет сигнатуру поставки', 'memcmp(footer, MAGIC, 16)' in c)
check('оболочка сверяет размеры со следом', 'off + size + FOOTER_SIZE' in c)
check('оболочка запускает сценарий настройки',
      'setup_full.ps1' in c and 'ExecutionPolicy Bypass' in c)
check('оболочка поддерживает тихую установку и свой каталог',
      '/S' in c and '/D=' in c and 'ProgramFiles' in c)
check('оболочка сообщает об ошибках пользователю через MessageBoxW', 'MessageBoxW' in c)
check('оболочка возвращает код сценария настройки', 'GetExitCodeProcess' in c)

print('== D. Сценарий настройки ==')
p = src(SETUP_PS1)
check('сценарий требует Python 3.10+', 'py 3.10+' in p or 'Python 3.10+' in p)
check('сценарий ставит зависимости из локального набора', 'installer\\wheels' in p and '--no-index' in p)
check('сценарий ставит PostgreSQL из встроенного установщика',
      'postgresql-setup.exe' in p and '--mode", "unattended' in p.replace("'", '"'))
check('сценарий вызывает штатный мастер установки', '--install-auto' in p)
check('сценарий удаляет временный INI с паролями',
      'Remove-Item $autoIni' in p and 'install-auto.ini' in p)
check('сценарий создаёт ярлык «СУП-ИП»', 'WScript.Shell' in p and 'СУП-ИП.lnk' in p)
check('сценарий пишет запись «Программы и компоненты»',
      'CurrentVersion\\Uninstall\\SUP-IP' in p and 'UninstallString' in p)
check('сценарий передаёт удаление отдельному сценарию', 'installer\\uninstall.ps1' in p)
check('сценарий пишет журнал установки в data\\logs', 'data\\logs' in p and 'setup.log' in p)

print('== E. Сценарий удаления ==')
u = src(UNINSTALL_PS1)
check('удаление останавливает только сервер своего каталога',
      'CommandLine' in u and "like \"*$Root*server.py*\"" in u)
check('удаление снимает ярлыки и запись реестра',
      'Remove-Item $lnk' in u and 'Uninstall\\SUP-IP' in u)
check('удаление умеет сохранять данные', '-KeepData' in u and '"data"' in u)

print('== F. Готовый установщик (если собран) ==')
dist_exe = REPO / 'dist' / 'SUP-IP-Setup-full-Arena.exe'
if dist_exe.is_file():
    check('файл начинается с сигнатуры PE', dist_exe.read_bytes()[:2] == b'MZ')
    manifest_path = REPO / 'dist' / 'SUP-IP-Setup-full-Arena.exe.manifest.json'
    check('опись поставки рядом с установщиком', manifest_path.is_file())
    if manifest_path.is_file():
        man = json.loads(manifest_path.read_text(encoding='utf-8'))
        check('опись содержит версию и схему', man.get('version') == ver_on_disk and
              isinstance(man.get('schemaVersion'), int), (man.get('version'), man.get('schemaVersion')))
        check('опись содержит SHA-256 всех файлов',
              len(man.get('entries', {})) == man.get('files'), (len(man.get('entries', {})), man.get('files')))
        try:
            entries = B.check(dist_exe)
            check('поставка разбирается и совпадает с описью', len(entries) == man['files'], len(entries))
        except SystemExit as e:
            check('поставка разбирается и совпадает с описью', False, str(e))
    h = hashlib.sha256(dist_exe.read_bytes()).hexdigest()
    sha_file = REPO / 'dist' / 'SUP-IP-Setup-full-Arena.exe.sha256'
    check('контрольная сумма в .sha256 совпадает', sha_file.is_file() and h in sha_file.read_text(encoding='utf-8'),
          h)
    # P1 аудита v1.40.0: потолок 60 МиБ структурно несовместим с автономной поставкой
    # (один PostgreSQL ~350 МБ). Размер проверяется по профилю манифеста.
    prof = 'sources_kit'
    if manifest_path.is_file():
        prof = json.loads(manifest_path.read_text(encoding='utf-8')).get('profile', 'sources_kit')
    mib = dist_exe.stat().st_size / 2**20
    if prof == 'standalone_offline':
        check('автономная поставка: размер ≥ 250 МиБ (Python и PostgreSQL внутри)', mib >= 250, round(mib, 2))
        check('автономная поставка: компоненты включены', man.get('pythonBundled') and
              man.get('wheelsBundled') and man.get('postgresBundled'),
              (man.get('pythonBundled'), man.get('wheelsBundled'), man.get('postgresBundled')))
    else:
        check('размер установщика в пределах 5–60 МиБ', 5 <= mib <= 60, round(mib, 2))
else:
    notes.append('dist/SUP-IP-Setup-full-Arena.exe не собран — проверки готового файла пропущены')

# Сборка установщика целиком проверяется отдельным шагом CI (нужен кросс-компилятор Zig).
zig = os.environ.get('ZIG') or next((z for z in ('/tmp/supip-tools/ziglang/zig',) if Path(z).is_file()), None)
if zig:
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / 'stub.exe'
        r = subprocess.run([zig, 'cc', '-target', 'x86_64-windows-gnu', '-O2', '-municode',
                            '-o', str(out), str(STUB_C)], capture_output=True, text=True)
        check('оболочка собирается под Windows x64 без ошибок', r.returncode == 0, r.stderr[:400])
        if out.is_file():
            check('оболочка — исполняемый файл Windows (MZ)', out.read_bytes()[:2] == b'MZ')
else:
    notes.append('кросс-компилятор Zig не найден — компиляция оболочки пропущена')

print('== G. Защиты от регрессий установщика (P1/P2 аудита v1.40.0) ==')
nsi = (REPO / 'sup-ip' / 'installer' / 'setup.nsi').read_text(encoding='utf-8')
check('все отказы секций через FAILMSG (голых MessageBox MB_ICONSTOP нет)',
      nsi.count('MessageBox MB_ICONSTOP') == 1, nsi.count('MessageBox MB_ICONSTOP'))
check('журнал команды маскируется (MASK_SECRETS в RUN, URUN и выводе)',
      nsi.count('!insertmacro MASK_SECRETS') >= 4, nsi.count('!insertmacro MASK_SECRETS'))
check('временный bat с секретами удаляется', nsi.count('Delete "$TEMP\\supip-cmd.bat"') >= 2)
check('install.ini удаляется сразу после мастера',
      'Delete "$INSTDIR\\install.ini"\n  ${If} $0 == 4' in nsi)
_i = nsi.find('Function .onInstFailed')
check('install.ini удаляется при отказе (.onInstFailed)',
      _i >= 0 and 'Delete "$INSTDIR\\install.ini"' in nsi[_i:_i + 400])
check('/REPAIR не требует паролей в тихом режиме', '${If} $Repair != "1"' in nsi)
check('порты проверяются на «только цифры»', 'Function IsDigits' in nsi)
check('код 6 документирован (отказ мастера настройки)', '6 — отказ мастера настройки' in nsi)
_ps1 = (REPO / 'sup-ip' / 'installer' / 'full' / 'setup_full.ps1').read_text(encoding='utf-8')
check('setup_full.ps1 не подставляет дефолтный пароль supip', '$PgSuperPass = "supip"' not in _ps1)
_acc = (REPO / 'sup-ip' / 'tests' / 'installer_silent_acceptance.ps1').read_text(encoding='utf-8')
check('приёмка ищет утечку superpassword', 'superpassword' in _acc)
check('приёмка проверяет /REPAIR без паролей', 'без /PGSUPERPASS' in _acc)
check('приёмка проверяет негативные коды 2', 'недопустимый /PGMODE отклонён' in _acc)

print()
for n in notes:
    print('  пропуск: ' + n)
print('ИТОГ: %d ok, %d FAIL' % (ok, fail))
sys.exit(1 if fail else 0)
