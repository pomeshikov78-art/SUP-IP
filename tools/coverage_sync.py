#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборщик карты покрытия «требование ТТ-2 → набор → конкретные проверки».

Наборы углубления (sup-ip/tests/deep_*.py, deep_ui_test.js) сами публикуют свои
соответствия в sup-ip/tests/coverage/<набор>.json — их формирует проверка
`cov(ids, name, cond)` из tests/deep_lib.py (Python) и tests/deep_ui_test.js (Node).
Этот сборщик переносит их в общий реестр tools/coverage_map.json, который читает
tools/trace_build.py: критерий AC/TP подтверждается только если ВСЕ сопоставленные
проверки прошли в протоколе docs/protocols/acceptance-latest.json.

Формат записи карты (обратно совместимый):
    {"suite": "основной_набор.py", "checks": ["имя проверки", ...],
     "also":  [{"suite": "другой_набор.js", "checks": [...]}, ...]}
Поле «also» появилось в v1.30.0: одно требование может подтверждаться несколькими
наборами (например API-испытание + экранная проверка), и тогда требуются все они.

Запуск из корня репозитория:
    python3 tools/coverage_sync.py                 # собрать и записать
    python3 tools/coverage_sync.py --check         # только проверить (для CI)
    python3 tools/coverage_sync.py --protocol docs/protocols/acceptance-latest.json
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TESTS = os.path.join(ROOT, "sup-ip", "tests")
COVER_DIR = os.path.join(TESTS, "coverage")
MAP = os.path.join(HERE, "coverage_map.json")
REG = os.path.join(HERE, "traceability.json")
ACCEPT = os.path.join(ROOT, "docs", "protocols", "acceptance-latest.json")


def load(path, default=None):
    if not os.path.isfile(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def specs(entry):
    """Все пары (набор, проверки) записи карты: основная + дополнительные."""
    out = [(entry["suite"], list(entry.get("checks") or []))]
    for extra in entry.get("also") or []:
        out.append((extra["suite"], list(extra.get("checks") or [])))
    return out


def known_ids():
    reg = load(REG, {}) or {}
    ids = {r["id"] for r in reg.get("requirements", [])}
    ids |= {d["id"] for d in reg.get("defects", [])}
    ids |= {a["id"] for a in reg.get("acceptance", [])}
    return ids


def collect():
    """rid → {набор: [проверки]} из карт всех наборов."""
    got, problems = {}, []
    if not os.path.isdir(COVER_DIR):
        return got, ["нет каталога sup-ip/tests/coverage — запустите наборы углубления"]
    for fn in sorted(os.listdir(COVER_DIR)):
        if not fn.endswith(".json"):
            continue
        data = load(os.path.join(COVER_DIR, fn), {}) or {}
        for rid, spec in sorted(data.items()):
            suite, checks = spec.get("suite"), spec.get("checks") or []
            if not suite or not checks:
                problems.append("%s: %s — пустая запись" % (fn, rid))
                continue
            if not os.path.isfile(os.path.join(TESTS, suite)):
                problems.append("%s: %s — набор %s не существует" % (fn, rid, suite))
                continue
            if os.path.splitext(fn)[0] != os.path.splitext(suite)[0]:
                problems.append("%s: %s — набор %s не соответствует файлу карты" % (fn, rid, suite))
            slot = got.setdefault(rid, {})
            names = slot.setdefault(suite, [])
            for c in checks:
                if c not in names:
                    names.append(c)
    return got, problems


def make_entry(pairs):
    entry = {"suite": pairs[0][0], "checks": list(pairs[0][1])}
    if len(pairs) > 1:
        entry["also"] = [{"suite": s, "checks": list(c)} for s, c in pairs[1:]]
    return entry


def merge(current, got):
    """Обновляет карту по картам наборов.

    Сопоставления наборов, опубликовавших свою карту (sup-ip/tests/coverage/*.json),
    приводятся к текущему содержимому: добавляются новые проверки и удаляются
    устаревшие — иначе реестр ссылался бы на проверки, которых в наборе уже нет.
    Сопоставления прочих наборов (ручные, исторические) сохраняются без изменений.
    """
    refresh = {s for by_suite in got.values() for s in by_suite}
    out, added, changed, removed = {}, 0, 0, 0
    for rid, entry in current.items():
        pairs = []
        for suite, checks in specs(entry):
            if suite in refresh:
                fresh = (got.get(rid) or {}).get(suite)
                if fresh is None:
                    removed += 1
                    continue
                checks = list(fresh)
            pairs.append((suite, checks))
        have = {s for s, _ in pairs}
        for suite, checks in sorted((got.get(rid) or {}).items()):
            if suite not in have:
                pairs.append((suite, checks))
                have.add(suite)
        if not pairs:
            continue
        new = make_entry(pairs)
        if new != entry:
            changed += 1
        out[rid] = new
    for rid in sorted(set(got) - set(out)):
        out[rid] = make_entry(sorted(got[rid].items()))
        added += 1
    return out, added, changed, removed


def verify(cmap, protocol_path):
    """Каждая сопоставленная проверка должна присутствовать в протоколе и пройти."""
    problems, missing, failed = [], [], []
    runs = {}
    data = load(protocol_path)
    if data is None:
        return ["протокол %s не найден" % protocol_path], [], []
    for suite, info in (data.get("suites") or {}).items():
        runs[suite] = {c["name"]: bool(c["passed"]) for c in info.get("checks", [])}
        if info.get("returncode") != 0:
            runs[suite] = {}
    for rid, entry in sorted(cmap.items()):
        for suite, checks in specs(entry):
            got = runs.get(suite)
            if got is None:
                missing.append("%s → %s (набор не запускался)" % (rid, suite))
                continue
            for c in checks:
                if c not in got:
                    problems.append("%s → %s: проверки «%s» нет в протоколе" % (rid, suite, c))
                elif not got[c]:
                    failed.append("%s → %s: «%s»" % (rid, suite, c))
    return problems, missing, failed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="не записывать карту, только проверить")
    ap.add_argument("--protocol", default=ACCEPT, help="протокол приёмки для сверки имён проверок")
    ap.add_argument("--strict", action="store_true", help="считать ошибкой незапущенный набор")
    args = ap.parse_args()

    ids = known_ids()
    got, problems = collect()
    unknown = sorted(set(got) - ids) if ids else []
    if unknown:
        problems.append("неизвестные ID требований: %s" % ", ".join(unknown[:10]))
    current = load(MAP, {}) or {}
    cmap, added, changed, removed = merge(current, got)

    print("Карт наборов: %d, требований в них: %d" % (
        len([f for f in os.listdir(COVER_DIR) if f.endswith(".json")]) if os.path.isdir(COVER_DIR) else 0,
        len(got)))
    print("Карта покрытия: %d записей (+%d новых, %d изменено, %d устаревших сопоставлений снято)"
          % (len(cmap), added, changed, removed))
    multi = sum(1 for v in cmap.values() if v.get("also"))
    print("Требований с несколькими наборами: %d" % multi)
    suites = sorted({s for v in cmap.values() for s, _ in specs(v)})
    print("Наборов в карте: %d" % len(suites))

    if args.protocol:
        bad, missing, failed = verify(cmap, args.protocol)
        problems += bad
        if failed:
            problems.append("не прошли сопоставленные проверки: %s" % "; ".join(failed[:5]))
        if missing:
            note = "нет в протоколе: %d сопоставлений (%s…)" % (len(missing), missing[0])
            if args.strict:
                problems.append(note)
            else:
                print("ПРЕДУПРЕЖДЕНИЕ: " + note)

    if problems:
        print("\nПРОБЛЕМЫ:")
        for p in problems:
            print("  · " + p)
    if args.check:
        print("\nРежим проверки: карта не изменена")
        return 1 if problems else 0
    if problems:
        print("\nКарта не записана из-за проблем")
        return 1
    with open(MAP, "w", encoding="utf-8") as f:
        json.dump(cmap, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("\nЗаписано: tools/coverage_map.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())