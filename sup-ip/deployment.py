#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline release verification and file-level upgrade rollback (stage 6).
DB backup/restore remains server.py --backup-now / admin.restoreBackup; this tool
never touches data/. Rollback restores program files only; schema downgrade is
forbidden unless the recorded schema equals the current schema.
"""
import argparse, hashlib, json, os, shutil, sys, tempfile
PROGRAM_FILES = ('SUP-IP.exe', 'README.md', 'CHANGELOG.md', 'supip.ini')

def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''): h.update(b)
    return h.hexdigest()

def manifest(root):
    root = os.path.abspath(root)
    files = {}
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in ('data', 'rollback', '__pycache__', '.git'))
        for n in sorted(names):
            if n == 'manifest.json': continue
            p = os.path.join(base, n); rel = os.path.relpath(p, root).replace(os.sep, '/')
            files[rel] = {'size': os.path.getsize(p), 'sha256': sha(p)}
    return {'format': 'supip-release-manifest', 'version': 1, 'files': files}

def write_manifest(root, out=None):
    m = manifest(root); p = out or os.path.join(root, 'manifest.json')
    with open(p, 'w', encoding='utf-8') as f: json.dump(m, f, ensure_ascii=False, indent=2)
    return m

def verify(root, manifest_path=None):
    p = manifest_path or os.path.join(root, 'manifest.json')
    with open(p, encoding='utf-8') as f: m = json.load(f)
    if m.get('format') != 'supip-release-manifest': raise ValueError('Unknown manifest format')
    errors = []
    for rel, meta in m['files'].items():
        if rel.startswith('/') or '..' in rel.split('/'): errors.append(rel + ': unsafe path'); continue
        f = os.path.join(root, rel)
        if not os.path.isfile(f): errors.append(rel + ': missing'); continue
        if os.path.getsize(f) != meta['size'] or sha(f) != meta['sha256']: errors.append(rel + ': checksum/size mismatch')
    return errors

def outside_install(install, out, pathmod=None):
    """Каталог отката обязан быть вне каталога установки.

    os.path.commonpath на Windows бросает ValueError для путей на разных дисках
    (установка на D:, временный каталог на C:) — такие пути заведомо вне установки,
    поэтому проверка не должна падать (BUS-02: снимок перед обновлением).
    """
    pm = pathmod or os.path
    try:
        return pm.commonpath([pm.abspath(install), pm.abspath(out)]) != pm.abspath(install)
    except ValueError:
        return True

def snapshot(install, out, schema=None):
    install, out = os.path.abspath(install), os.path.abspath(out)
    if not outside_install(install, out): raise ValueError('Rollback directory must be outside install directory')
    os.makedirs(out, exist_ok=True)
    copied = []
    for n in PROGRAM_FILES:
        src = os.path.join(install, n)
        if os.path.isfile(src): shutil.copy2(src, os.path.join(out, n)); copied.append(n)
    if 'SUP-IP.exe' not in copied and 'server.py' not in copied:
        src = os.path.join(install, 'server.py')
        if os.path.isfile(src): shutil.copy2(src, os.path.join(out, 'server.py')); copied.append('server.py')
    meta = {'format': 'supip-program-rollback', 'version': 1, 'files': copied, 'schema': schema,
            'hashes': {n: sha(os.path.join(out, n)) for n in copied}}
    with open(os.path.join(out, 'rollback.json'), 'w', encoding='utf-8') as f: json.dump(meta, f, indent=2)
    return meta

def rollback(install, snap, current_schema=None):
    if isinstance(snap, dict):
        raise TypeError('rollback(install, snap_dir): нужен каталог снимка, а не метаданные snapshot()')
    with open(os.path.join(snap, 'rollback.json'), encoding='utf-8') as f: meta = json.load(f)
    if meta.get('format') != 'supip-program-rollback': raise ValueError('Unknown rollback format')
    if meta.get('schema') is not None and current_schema is not None and meta['schema'] != current_schema:
        raise ValueError('Schema downgrade is not automatic: restore the pre-upgrade DB backup first')
    for n in meta['files']:
        if n not in PROGRAM_FILES + ('server.py',) or '/' in n or '\\' in n: raise ValueError('Unsafe rollback entry')
        p = os.path.join(snap, n)
        if sha(p) != meta['hashes'][n]: raise ValueError('Rollback snapshot corrupted: ' + n)
    for n in meta['files']:
        dst = os.path.join(install, n); tmp = dst + '.rollback-tmp'
        shutil.copy2(os.path.join(snap, n), tmp); os.replace(tmp, dst)
    return meta['files']

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)
    m = sub.add_parser('manifest'); m.add_argument('root'); m.add_argument('--out')
    v = sub.add_parser('verify'); v.add_argument('root'); v.add_argument('--manifest')
    s = sub.add_parser('snapshot'); s.add_argument('install'); s.add_argument('out'); s.add_argument('--schema', type=int)
    r = sub.add_parser('rollback'); r.add_argument('install'); r.add_argument('snapshot'); r.add_argument('--current-schema', type=int)
    a = ap.parse_args()
    try:
        if a.cmd == 'manifest': x = write_manifest(a.root, a.out); print('Manifest: %d files' % len(x['files']))
        elif a.cmd == 'verify':
            e = verify(a.root, a.manifest)
            for x in e: print('FAIL', x)
            print('Offline bundle: %s' % ('OK' if not e else 'CORRUPT'))
            return 1 if e else 0
        elif a.cmd == 'snapshot': print('Program snapshot:', ', '.join(snapshot(a.install, a.out, a.schema)['files']))
        else: print('Program rollback:', ', '.join(rollback(a.install, a.snapshot, a.current_schema)))
    except (OSError, ValueError, KeyError) as e:
        print('ERROR:', e); return 2
    return 0
if __name__ == '__main__': sys.exit(main())
