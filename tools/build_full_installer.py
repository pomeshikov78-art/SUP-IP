#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборка единого установщика «всё в одном»: dist/SUP-IP-Setup-full-Arena.exe.

Установщик = нативная оболочка installer/full/setup_full.c (Windows x64, собирается
кросс-компилятором Zig из окружения) + встроенная поставка + 32-байтовый след.

Состав поставки:
  · сервер и веб-клиент (sup-ip/*, кроме данных, журналов и кэшей);
  · документация (docs/*, README.md, CHANGELOG.md, планы и оценка ТТ-2);
  · средства сборки и сопровождения (tools/*), наборы испытаний (sup-ip/tests/*);
  · сценарии установки и удаления (installer/setup_full.ps1, installer/uninstall.ps1);
  · дополнительно, если присутствуют: installer/wheels/*.whl (офлайн-пакеты Python),
    installer/runtime/python/** (встроенный Python), installer/postgresql-setup.exe.

Запуск:
  python3 tools/build_full_installer.py            # собрать установщик
  python3 tools/build_full_installer.py --check    # разобрать готовый файл и сверить SHA-256
  python3 tools/build_full_installer.py --stub-only  # только оболочка (без поставки)

Переменные окружения: ZIG — путь к zig; SOURCE_DATE_EPOCH — воспроизводимость меток.
"""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'sup-ip'
DIST = ROOT / 'dist'
WORK = DIST / 'build'
EXE_NAME = 'SUP-IP-Setup-full-Arena.exe'
MAGIC = b'SUP-IP-FULL-01\0\0'
FOOTER = 32
# Закреплённый источник и контрольная сумма офлайн-пакета PostgreSQL (P1 аудита v1.40.0):
# подменённый или битый пакет отклоняется до упаковки, а не по размеру на площадке.
PG_URL = 'https://get.enterprisedb.com/postgresql/postgresql-16.4-1-windows-x64.exe'
PG_SHA256 = 'f4bf0ac4b33471f18aad7d1d9cc52613003f3a3a612aae167366bf7f7840b2bc'

SKIP_DIRS = {'data', '__pycache__', '.pytest_cache', 'node_modules', '.mypy_cache',
             '.ruff_cache', '.git', 'coverage_tmp', '.venv', 'venv'}
SKIP_EXT = {'.pyc', '.pyo', '.log', '.tmp'}
SKIP_NAMES = {'.DS_Store', 'Thumbs.db'}


def version() -> str:
    src = (APP / 'server.py').read_text(encoding='utf-8')
    import re
    return re.search(r'^VERSION\s*=\s*"([^"]+)"', src, re.M).group(1)


def schema_version() -> int:
    import re
    src = (APP / 'server.py').read_text(encoding='utf-8')
    return int(re.search(r'^SCHEMA_VERSION\s*=\s*(\d+)', src, re.M).group(1))


def iter_tree(base: Path, prefix: str):
    """Файлы каталога с относительными путями и отсечением служебных данных."""
    if not base.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if p.suffix in SKIP_EXT or name in SKIP_NAMES:
                continue
            rel = p.relative_to(base).as_posix()
            yield p, f"{prefix}/{rel}" if prefix else rel


def map_app(rel: str) -> str:
    """Пути приложения — в корне поставки; собственные README и docs не затеняют
    корневые документы проекта (README.md, docs/) и раскладываются отдельно."""
    if rel == 'README.md':
        return 'APP-README.md'
    if rel.startswith('docs/'):
        return 'app-docs/' + rel[len('docs/'):]
    if rel.startswith('installer/full/'):
        # Сценарии установки лежат в поставке как installer\setup_full.ps1 — их и запускает оболочка.
        return 'installer/' + rel[len('installer/full/'):]
    return rel


def collect(profile='sources_kit'):
    """[(путь на диске, путь внутри поставки)] в порядке упаковки."""
    items = []
    # Крупные компоненты (wheels, runtime/python, postgresql-setup.exe) добавляются
    # явно ниже из installer/ — исключаем их из общего обхода sup-ip/, иначе путь
    # попадает в поставку дважды и сборка падает на контроле уникальности.
    _explicit = ('installer/wheels/', 'installer/runtime/')
    for disk, rel in iter_tree(APP, ''):  # server.py, static/, tests/, ...
        m = map_app(rel)
        if m.startswith(_explicit) or m == 'installer/postgresql-setup.exe':
            continue
        items.append((disk, m))
    items += list(iter_tree(ROOT / 'docs', 'docs'))
    items += list(iter_tree(ROOT / 'tools', 'tools'))
    items += list(iter_tree(ROOT / 'versions', 'versions'))
    for name in ('README.md', 'CHANGELOG.md', 'ОЦЕНКА-РЕАЛИЗАЦИИ-ТТ-2.md', 'ПЛАН-РЕАЛИЗАЦИИ-ТТ-2.md'):
        p = ROOT / name
        if p.is_file():
            items.append((p, name))
    # Необязательные крупные компоненты: только если их положили в installer/.
    for extra, prefix in ((APP / 'installer' / 'wheels', 'installer/wheels'),
                          (APP / 'installer' / 'runtime', 'installer/runtime')):
        if extra.is_dir():
            got = list(iter_tree(extra, prefix))
            print(f"  + {prefix}: файлов {len(got)}")
            items += got
    pg = APP / 'installer' / 'postgresql-setup.exe'
    if pg.is_file():
        digest = sha256(pg)
        if digest != PG_SHA256:
            raise SystemExit("postgresql-setup.exe повреждён или подменён: SHA-256 %s != закреплённого %s"
                             % (digest, PG_SHA256))
        items.append((pg, 'installer/postgresql-setup.exe'))
        print("  + installer/postgresql-setup.exe (офлайн-установка PostgreSQL, SHA-256 сверен)")
    if profile == 'standalone_offline':
        # P1 аудита v1.40.0: автономный профиль не допускает системных зависимостей —
        # отсутствие обязательного компонента останавливает сборку с понятной причиной.
        missing = []
        if not any(r.startswith('installer/runtime/python/') for _, r in items):
            missing.append('Python (installer/runtime/python)')
        if not any(r.startswith('installer/wheels/') for _, r in items):
            missing.append('wheels (installer/wheels)')
        if not pg.is_file():
            missing.append('PostgreSQL (installer/postgresql-setup.exe)')
        if missing:
            raise SystemExit("Профиль standalone_offline: обязательные компоненты отсутствуют: "
                             + '; '.join(missing)
                             + ". Положите их в installer/ или собирайте профиль sources_kit.")
    # Уникальность путей внутри поставки.
    seen = {}
    out = []
    for disk, rel in items:
        if rel in seen:
            raise SystemExit(f"Дублирующийся путь в поставке: {rel} ({disk} и {seen[rel]})")
        seen[rel] = disk
        out.append((disk, rel))
    return out


def write_payload(f, items, hasher=None):
    """Потоковая упаковка поставки в открытый файл: файлы читаются порциями по 1 МиБ,
    поэтому автономный профиль с PostgreSQL (~360 МБ) не требует памяти на весь payload.
    Формат записи не меняется: <HQ len(name),len(data)> + name + data. Возвращает размер."""
    total = 0
    for disk, rel in items:
        name = rel.encode('utf-8')
        if len(name) > 512:
            raise SystemExit(f"Слишком длинный путь в поставке: {rel}")
        dlen = disk.stat().st_size
        hdr = struct.pack('<HQ', len(name), dlen)
        f.write(hdr)
        f.write(name)
        if hasher is not None:
            hasher.update(hdr)
            hasher.update(name)
        with open(disk, 'rb') as src:
            while True:
                b = src.read(1 << 20)
                if not b:
                    break
                f.write(b)
                if hasher is not None:
                    hasher.update(b)
        total += 10 + len(name) + dlen
    return total


def payload_bytes(items):
    """Совместимая обёртка для малых наборов (испытания формата): упаковка в память."""
    import io
    buf = io.BytesIO()
    total = write_payload(buf, items)
    return buf.getvalue(), total


def find_zig():
    cand = [os.environ.get('ZIG'), str(ROOT / 'tools' / 'zig' / 'zig'),
            '/tmp/supip-tools/ziglang/zig', 'zig']
    for c in cand:
        if c and (Path(c).is_file() or c == 'zig'):
            try:
                subprocess.run([c, version_flag()], capture_output=True, check=True, timeout=120)
                return c
            except Exception:
                continue
    return None


def version_flag():
    return 'version'


def build_stub(force=False):
    src = APP / 'installer' / 'full' / 'setup_full.c'
    if not src.is_file():
        raise SystemExit(f"нет исходника оболочки: {src}")
    WORK.mkdir(parents=True, exist_ok=True)
    out = WORK / 'setup_full_stub.exe'
    if out.is_file() and not force and out.stat().st_mtime >= src.stat().st_mtime:
        return out
    zig = find_zig()
    if not zig:
        raise SystemExit("Не найден кросс-компилятор Zig. Укажите ZIG=/путь/к/zig "
                         "(оболочка собирается под Windows x64: -target x86_64-windows-gnu).")
    cmd = [zig, 'cc', '-target', 'x86_64-windows-gnu', '-O2', '-municode',
           '-Wall', '-Wextra', '-o', str(out), str(src)]
    print("  компиляция:", ' '.join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout, r.stderr)
        raise SystemExit("Ошибка компиляции оболочки установщика")
    if r.stderr.strip():
        print("  предупреждения компилятора:\n" + r.stderr.strip())
    return out


def sha256(path: Path, limit=None):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def build(profile='sources_kit'):
    ver, sch = version(), schema_version()
    print(f"СУП-ИП {ver} · схема БД {sch} · сборка единого установщика")
    items = collect(profile)
    print(f"  файлов в поставке: {len(items)}")
    stub = build_stub()
    stub_data = stub.read_bytes()
    if stub_data[:2] != b'MZ':
        raise SystemExit("Оболочка не является исполняемым файлом Windows (нет сигнатуры MZ)")
    offset = len(stub_data)
    DIST.mkdir(parents=True, exist_ok=True)
    out = DIST / EXE_NAME
    h = hashlib.sha256()
    with open(out, 'wb') as f:
        f.write(stub_data)
        h.update(stub_data)
        psize = write_payload(f, items, h)
        f.write(MAGIC)
        h.update(MAGIC)
        foot = struct.pack('<QQ', offset, psize)
        f.write(foot)
        h.update(foot)
    print(f"  размер поставки: {psize / 2**20:.2f} МиБ (без сжатия: файлы распаковываются как есть)")
    assert out.stat().st_size == offset + psize + FOOTER
    digest = h.hexdigest()
    (DIST / (EXE_NAME + '.sha256')).write_text(f"{digest}  {EXE_NAME}\n", encoding='utf-8')
    manifest = {
        'product': 'СУП-ИП', 'version': ver, 'schemaVersion': sch, 'profile': profile,
        'file': EXE_NAME, 'size': out.stat().st_size, 'sha256': digest,
        'payloadOffset': offset, 'payloadSize': psize,
        'files': len(items),
        'pythonBundled': any(r.startswith('installer/runtime/python/') for _, r in items),
        'wheelsBundled': any(r.startswith('installer/wheels/') for _, r in items),
        'postgresBundled': any(r == 'installer/postgresql-setup.exe' for _, r in items),
        'entries': {rel: sha256(disk) for disk, rel in items},
    }
    (DIST / (EXE_NAME + '.manifest.json')).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f"  готово: dist/{EXE_NAME}")
    print(f"  размер: {out.stat().st_size / 2**20:.2f} МиБ · SHA-256 {digest}")
    if manifest['pythonBundled'] and manifest['postgresBundled']:
        print("  автономная установка: Python и PostgreSQL включены в пакет")
    else:
        missing = [n for n, ok in (('Python (installer/runtime/python)', manifest['pythonBundled']),
                                   ('PostgreSQL (installer/postgresql-setup.exe)', manifest['postgresBundled']))
                   if not ok]
        print("  не включено: " + '; '.join(missing) + " — установщик использует системные компоненты")
    check(out)
    return out


def check(path, required=True):
    """Разбор готового установщика; required — сверять обязательный состав поставки."""
    path = Path(path)
    size = path.stat().st_size
    with open(path, 'rb') as f:
        head = f.read(2)
        f.seek(size - FOOTER)
        footer = f.read(FOOTER)
        if head != b'MZ':
            raise SystemExit("нет сигнатуры MZ")
        if footer[:16] != MAGIC:
            raise SystemExit("нет сигнатуры встроенной поставки")
        off, length = struct.unpack('<QQ', footer[16:])
        if off + length + FOOTER != size:
            raise SystemExit("размеры в следе не совпадают с файлом")
        f.seek(off)
        # Потоковый разбор: тело каждого файла хешируется порциями по 1 МиБ и не
        # удерживается в памяти — автономный профиль (~360 МБ PostgreSQL) проверяется
        # без загрузки всего payload в ОЗУ.
        entries = []
        pos = 0
        while pos < length:
            nlen, dlen = struct.unpack('<HQ', f.read(10))
            pos += 10
            rel = f.read(nlen).decode('utf-8')
            pos += nlen
            hh = hashlib.sha256()
            remaining = dlen
            while remaining:
                b = f.read(min(1 << 20, remaining))
                if not b:
                    raise SystemExit("поставка оборвана: " + rel)
                hh.update(b)
                remaining -= len(b)
            pos += dlen
            entries.append((rel, hh.hexdigest(), dlen))
    # Path('...exe').with_suffix → заменяет .exe; собираем имя вручную.
    manifest_path = path.parent / (path.name + '.manifest.json')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.is_file() else {}
    bad = [rel for rel, digest, _ in entries
           if manifest.get('entries', {}).get(rel, digest) != digest]
    print(f"  проверка: файлов {len(entries)} · совпало с описью {len(entries) - len(bad)} · расхождений {len(bad)}")
    if bad:
        raise SystemExit("повреждённые файлы поставки: " + ', '.join(bad[:5]))
    names = {rel for rel, _, _ in entries}
    for need in (('server.py', 'static/index.html', 'installer/setup_full.ps1',
                  'installer/uninstall.ps1', 'installer/preflight.py',
                  'requirements.txt', 'run.bat') if required else ()):
        if need not in names:
            raise SystemExit(f"в поставке нет обязательного файла: {need}")
    return entries


def main():
    ap = argparse.ArgumentParser(description='Сборка единого установщика СУП-ИП для Windows')
    ap.add_argument('--check', metavar='EXE', nargs='?', const=str(DIST / EXE_NAME),
                    help='проверить готовый установщик (разбор поставки и сверка SHA-256)')
    ap.add_argument('--stub-only', action='store_true', help='собрать только оболочку')
    ap.add_argument('--profile', choices=('sources_kit', 'standalone_offline'), default='sources_kit',
                    help='профиль поставки: standalone_offline требует Python/wheels/PostgreSQL внутри')
    a = ap.parse_args()
    if a.check:
        print(f"Проверка: {a.check}")
        check(Path(a.check))
        print("ГОТОВО: установщик целостен")
        return 0
    if a.stub_only:
        print(f"Оболочка: {build_stub(force=True)}")
        return 0
    build(a.profile)
    print("ГОТОВО")
    return 0


if __name__ == '__main__':
    sys.exit(main())
