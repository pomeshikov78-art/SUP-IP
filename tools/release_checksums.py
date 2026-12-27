#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Контрольные суммы активов релиза: SHA256SUMS.txt рядом с установщиками и протоколами.

Правило выпуска: к релизу прикладываются файлы за номером версии (`acceptance-v<версия>.json|.md`,
`load-target-v<версия>.json`, `README-v<версия>.md`), а вместе с ними — список SHA-256. Скачанный
архив проверяется одной командой, и подмена любого актива видна без доверия к странице релиза.

Имена активов — латиница без пробелов: GitHub отбрасывает не-ASCII символы в именах и
кириллические имена сталкиваются (HTTP 422 already_exists), поэтому кириллица в имени — ошибка.

Запуск:
  python3 tools/release_checksums.py --asset SUP-IP.exe=sup-ip/dist/SUP-IP.exe \
      --asset acceptance-v1.60.0.json=docs/protocols/acceptance-v1.60.0.json --out SHA256SUMS.txt
  python3 tools/release_checksums.py ... --check      # сверить уже выгруженный список
"""
import argparse
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def asset_name_problem(name):
    """Причина, по которой имя актива не годится для Release; None — годится."""
    if not name:
        return "пустое имя актива"
    if not name.isascii():
        return "имя актива не латиница: %s" % name
    if any(c in name for c in " \t/\\?%*:|\"<>"):
        return "имя актива содержит недопустимый символ: %s" % name
    return None


def parse_assets(pairs):
    """[(имя, путь)] из аргументов «имя=путь» с проверкой имён и повторов."""
    out, seen, problems = [], set(), []
    for pair in pairs:
        if "=" not in pair:
            problems.append("актив задан не как имя=путь: %s" % pair)
            continue
        name, path = pair.split("=", 1)
        if name in seen:
            problems.append("актив указан дважды: %s" % name)
            continue
        problem = asset_name_problem(name)
        if problem:
            problems.append(problem)
            continue
        seen.add(name)
        out.append((name, path))
    return out, problems


def build_sums(assets):
    """Строки списка сумм; отсутствующие файлы — отдельным списком причин."""
    lines, missing = [], []
    for name, path in assets:
        if not os.path.isfile(path):
            missing.append("%s (нет файла %s)" % (name, path))
            continue
        lines.append("%s  %s" % (sha256(path), name))
    lines.sort(key=lambda l: l.split("  ", 1)[1])
    return lines, missing


def read_sums(path):
    sums = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split("  ", 1)
            if len(parts) != 2:
                raise SystemExit("строка списка сумм не разобрана: %r" % line)
            sums[parts[1]] = parts[0]
    return sums


def check(path, assets):
    """Причины расхождения выгруженного списка с файлами релиза; пусто — совпадает."""
    if not os.path.isfile(path):
        return ["список сумм не найден: %s" % path]
    try:
        have = read_sums(path)
    except SystemExit as exc:
        return [str(exc)]
    lines, missing = build_sums(assets)
    if missing:
        return ["нет файлов активов: %s" % ", ".join(missing)]
    want = dict((l.split("  ", 1)[1], l.split("  ", 1)[0]) for l in lines)
    bad = []
    for name in sorted(set(want) - set(have)):
        bad.append("актив не попал в список: %s" % name)
    for name in sorted(set(have) - set(want)):
        bad.append("в списке лишний актив: %s" % name)
    for name in sorted(set(want) & set(have)):
        if want[name] != have[name]:
            bad.append("сумма не совпадает: %s (%s ≠ %s)" % (name, have[name][:12], want[name][:12]))
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asset", action="append", default=[], metavar="ИМЯ=ПУТЬ",
                    help="актив релиза и путь к нему на диске (можно повторять)")
    ap.add_argument("--out", default="SHA256SUMS.txt", help="файл списка сумм")
    ap.add_argument("--check", action="store_true", help="сверить существующий список с файлами")
    a = ap.parse_args()

    assets, problems = parse_assets(a.asset)
    if problems:
        print("Список сумм не собран (%d %s):" % (len(problems), "причина" if len(problems) == 1 else "причины"))
        for p in problems:
            print("  - " + p)
        return 2

    if a.check:
        bad = check(a.out, assets)
        if bad:
            print("Контрольные суммы не сходятся (%d):" % len(bad))
            for b in bad:
                print("  - " + b)
            return 1
        print("Контрольные суммы сходятся: %d активов ← %s" % (len(assets), os.path.relpath(a.out, ROOT)))
        return 0

    lines, missing = build_sums(assets)
    if missing:
        print("Список сумм не собран — нет файлов активов (%d):" % len(missing))
        for m in missing:
            print("  - " + m)
        return 2
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("Контрольные суммы: %d активов → %s" % (len(lines), os.path.relpath(a.out, ROOT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
