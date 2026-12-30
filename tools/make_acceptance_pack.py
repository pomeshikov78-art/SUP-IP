#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Комплект приёмки выпуска: один архив для комиссии — `SUP-IP_acceptance-pack-v<версия>.zip`.

К релизу прикладываются установщики, протокол приёмки, сводка, снимок нагрузки и сводный
документ доказательств. Комиссии нужен один архив: методика испытаний (ПМИ), протокол
испытаний, ограничения, руководства и доказательства — за номером версии, с составом и
суммами внутри. Архив собирается детерминированно (порядок и время файлов фиксированы),
поэтому повторная сборка даёт тот же файл, а его SHA-256 попадает в `SHA256SUMS.txt`.

Комплект не собирается, если доказательства не сходятся: протокол приёмки красный или
устарел по версии, нет снимка протокола за номером версии, README описывает другую версию.

Запуск:
  python3 tools/make_acceptance_pack.py                    # комплект текущей версии
  python3 tools/make_acceptance_pack.py --version 1.63.0 --out dist
"""
import argparse
import hashlib
import json
import os
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
try:  # наборы-судьи протокола (снимок, суммы, комплект, отчёт) не судят сборку
    from snapshot_release import SNAPSHOT_SUITES as JUDGE_SUITES
except Exception:  # инструмент снимка недоступен — судим по всем наборам
    JUDGE_SUITES = ()
SERVER = os.path.join(ROOT, "sup-ip", "server.py")
PROTOCOLS = os.path.join(ROOT, "docs", "protocols")
DOCS = os.path.join(ROOT, "docs")
VERSIONS = os.path.join(ROOT, "versions")

# Время внутри архива фиксировано: детерминированный ZIP ↔ повторяемая сборка и сверяемая сумма.
ZIP_STAMP = (2026, 1, 1, 0, 0, 0)

# Состав комплекта: (путь на диске, имя внутри архива). Порядок — порядок чтения комиссией.
BASE = [
    (os.path.join(DOCS, "ПМИ.docx"), "ПМИ.docx"),
    (os.path.join(DOCS, "ПМИ.pdf"), "ПМИ.pdf"),
    (os.path.join(DOCS, "ПРОТОКОЛ-ИСПЫТАНИЙ.docx"), "ПРОТОКОЛ-ИСПЫТАНИЙ.docx"),
    (os.path.join(DOCS, "ПРОТОКОЛ-ИСПЫТАНИЙ.pdf"), "ПРОТОКОЛ-ИСПЫТАНИЙ.pdf"),
    (os.path.join(DOCS, "ПРОТОКОЛЫ-ВЫПУСКОВ.md"), "ПРОТОКОЛЫ-ВЫПУСКОВ.md"),
    (os.path.join(DOCS, "КРИТЕРИИ-ПРИЁМКИ.md"), "КРИТЕРИИ-ПРИЁМКИ.md"),
    (os.path.join(DOCS, "СООТВЕТСТВИЕ-ТТ-2.md"), "СООТВЕТСТВИЕ-ТТ-2.md"),
    (os.path.join(DOCS, "ОТЧЁТ-О-ГОТОВНОСТИ.md"), "ОТЧЁТ-О-ГОТОВНОСТИ.md"),
    (os.path.join(DOCS, "РЕЕСТР-ОГРАНИЧЕНИЙ.md"), "РЕЕСТР-ОГРАНИЧЕНИЙ.md"),
    (os.path.join(DOCS, "РЕЕСТР-ОГРАНИЧЕНИЙ.docx"), "РЕЕСТР-ОГРАНИЧЕНИЙ.docx"),
    (os.path.join(DOCS, "РЕЕСТР-ОГРАНИЧЕНИЙ.pdf"), "РЕЕСТР-ОГРАНИЧЕНИЙ.pdf"),
    (os.path.join(DOCS, "Руководство_пользователя.docx"), "Руководство_пользователя.docx"),
    (os.path.join(DOCS, "Руководство_пользователя.pdf"), "Руководство_пользователя.pdf"),
    (os.path.join(DOCS, "Руководство_администратора.docx"), "Руководство_администратора.docx"),
    (os.path.join(DOCS, "Руководство_администратора.pdf"), "Руководство_администратора.pdf"),
    (os.path.join(PROTOCOLS, "releases.json"), "protocols/releases.json"),
]

# Доказательства выпуска: обязательные (без них комплекта нет) и по наличию.
REQUIRED_VERSIONED = ["acceptance-v{ver}.json", "acceptance-v{ver}.md",
                      "evidence-diff-v{ver}.md"]
OPTIONAL_VERSIONED = ["load-target-v{ver}.json", "reference-v{ver}.json"]


def build_version():
    try:
        txt = open(SERVER, encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', txt, re.M)
    return m.group(1) if m else ""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(1 << 20)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def protocol_problems(path):
    """Причины, по которым доказательства не годятся для комплекта приёмки."""
    if not os.path.isfile(path):
        return ["нет снимка протокола приёмки: %s" % os.path.relpath(path, ROOT)]
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception as exc:
        return ["снимок протокола не разобран: %s" % exc]
    suites = data.get("suites") or {}
    judges = {n: s for n, s in suites.items() if n in JUDGE_SUITES}
    build = {n: s for n, s in suites.items() if n not in JUDGE_SUITES}
    fails = sum((s.get("failed") or 0) for s in build.values())
    bad_rc = sorted(n for n, s in build.items() if (s.get("returncode") or 0) != 0)
    bad = []
    if not build:
        bad.append("в протоколе нет наборов, судящих сборку")
    if fails:
        bad.append("в протоколе провалы: %d" % fails)
    if bad_rc:
        bad.append("наборы с ненулевым кодом: %s" % ", ".join(bad_rc[:5]))
    if data.get("ok") is not True and not fails and not bad_rc and not judges:
        bad.append("итог протокола приёмки — FAIL")
    return bad


def readme_problems(version, path=None):
    path = path or os.path.join(VERSIONS, "README-v%s.md" % version)
    if not os.path.isfile(path):
        return ["нет README за номером версии: versions/README-v%s.md" % version]
    head = open(path, encoding="utf-8").read(400)
    m = re.search(r"\*\*Версия (\d+\.\d+\.\d+)", head)
    if not m:
        return ["в шапке README нет версии"]
    if m.group(1) != version:
        return ["README описывает версию %s, комплект — %s" % (m.group(1), version)]
    return []


def collect(version):
    """[(путь, имя в архиве)] комплекта; отсутствующие обязательные — отдельным списком."""
    items, missing = [], []
    for disk, name in BASE:
        if os.path.isfile(disk):
            items.append((disk, name))
        else:
            missing.append(os.path.relpath(disk, ROOT))
    for mask in REQUIRED_VERSIONED:
        disk = os.path.join(PROTOCOLS, mask.format(ver=version))
        if os.path.isfile(disk):
            items.append((disk, "protocols/" + mask.format(ver=version)))
        else:
            missing.append(os.path.relpath(disk, ROOT))
    for mask in OPTIONAL_VERSIONED:
        disk = os.path.join(PROTOCOLS, mask.format(ver=version))
        if os.path.isfile(disk):
            items.append((disk, "protocols/" + mask.format(ver=version)))
    readme = os.path.join(VERSIONS, "README-v%s.md" % version)
    if os.path.isfile(readme):
        items.append((readme, "README-v%s.md" % version))
    return items, missing


def manifest_text(version, items):
    """Состав комплекта: что внутри, сколько весит и с какой суммой — читается без распаковки."""
    rows = ["| Файл | Размер, КиБ | SHA-256 (первые 16) |", "|---|---:|---|"]
    for disk, name in items:
        rows.append("| `%s` | %.1f | `%s` |" %
                    (name, os.path.getsize(disk) / 1024.0, sha256_file(disk)[:16]))
    return "\n".join([
        "# Комплект приёмки СУП-ИП %s" % version,
        "",
        "<!-- generated by tools/make_acceptance_pack.py; не редактировать вручную -->",
        "",
        "Состав комплекта приёмки: программа и методика испытаний (ПМИ), протокол испытаний,",
        "доказательства выпуска за номером версии (снимок протокола приёмки, сводка, снимок",
        "нагрузки), перечень критериев приёмки с доказательствами, сводный документ доказательств,",
        "соответствие ТТ-2, отчёт о готовности, реестр ограничений и эксплуатационные руководства.",
        "",
        "Файлы: **%d**, суммарный размер: **%.1f МиБ**." %
        (len(items), sum(os.path.getsize(d) for d, _ in items) / (1024.0 * 1024.0)),
        "",
    ] + rows + [
        "",
        "Проверка целостности комплекта: `python3 tools/verify_release.py --dir <папка>` для активов",
        "релиза либо сверка строк таблицы с файлами вручную. Архив собран детерминированно:",
        "повторная сборка даёт тот же файл.",
        "",
    ])


def write_zip(out_path, entries):
    """Детерминированный ZIP: фиксированные порядок, время и права."""
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=ZIP_STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)


def build(version, out_path, dry=False, protocol=None, readme=None):
    """Сборка комплекта; [(причины отказа)] — если доказательства не годятся."""
    protocol = protocol or os.path.join(PROTOCOLS, "acceptance-v%s.json" % version)
    bad = protocol_problems(protocol) + readme_problems(version, readme)
    if bad:
        return bad, []
    items, missing = collect(version)
    if missing:
        return ["в комплекте нет обязательных документов: %s" % ", ".join(missing)], []
    entries = []
    for disk, name in items:
        with open(disk, "rb") as f:
            entries.append((name, f.read()))
    entries.append(("СОСТАВ-КОМПЛЕКТА.md", manifest_text(version, items).encode("utf-8")))
    entries.sort(key=lambda e: e[0])
    if not dry:
        write_zip(out_path, entries)
    return [], items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=build_version(), help="номер версии (по умолчанию из sup-ip/server.py)")
    ap.add_argument("--out", default=os.path.join("dist", ""), help="каталог для архива")
    ap.add_argument("--dry-run", action="store_true", help="проверить состав, не собирая архив")
    ap.add_argument("--protocol", default="", help="снимок протокола приёмки (для испытаний)")
    ap.add_argument("--readme", default="", help="README за номером версии (для испытаний)")
    a = ap.parse_args()

    version = a.version
    if not re.match(r"^\d+\.\d+\.\d+$", version or ""):
        print("неизвестная версия: %r" % version)
        return 2
    name = "SUP-IP_acceptance-pack-v%s.zip" % version
    out_path = os.path.join(ROOT, a.out, name) if not os.path.isabs(a.out) else os.path.join(a.out, name)
    bad, items = build(version, out_path, dry=a.dry_run,
                       protocol=a.protocol or None, readme=a.readme or None)
    if bad:
        print("Комплект приёмки не собран (%d %s):" % (len(bad), "причина" if len(bad) == 1 else "причины"))
        for b in bad:
            print("  - " + b)
        return 2
    print("Комплект приёмки %s: файлов %d, %.1f МиБ → %s" %
          (version, len(items) + 1,
           sum(os.path.getsize(d) for d, _ in items) / (1024.0 * 1024.0),
           os.path.relpath(out_path, ROOT)))
    if a.dry_run:
        print("--dry-run: архив не записан")
        return 0
    print("SHA-256: %s" % sha256_file(out_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
