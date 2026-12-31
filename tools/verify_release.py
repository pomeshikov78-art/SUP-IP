#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка скачанного релиза СУП-ИП: суммы, протокол приёмки и номер версии.

Релиз подтверждается сам: рядом с установщиками лежат `SHA256SUMS.txt`, снимок протокола
приёмки `acceptance-v<версия>.json`, его сводка `acceptance-v<версия>.md`, документ сравнения
доказательств `evidence-diff-v<версия>.md`, комплект приёмки `SUP-IP_acceptance-pack-v<версия>.zip`
и снимок README за номером версии. Проверка отвечает на вопрос заказчика «это тот самый выпуск и он принят?»
без доверия к странице релиза: все файлы сверяются по суммам, вердикт протокола читается из
файлов, номер версии сверяется в протоколе, сводке и README.

Запуск (папка со скачанными активами релиза):
  python3 tools/verify_release.py --dir ~/Загрузки/СУП-ИП-1.61.0
  python3 tools/verify_release.py --dir . --version 1.61.0 --sums SHA256SUMS.txt

Коды возврата: 0 — сходится, 1 — расхождения, 2 — нечего проверять (нет файлов).
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def build_version():
    try:
        txt = open(os.path.join(ROOT, "sup-ip", "server.py"), encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', txt, re.M)
    return m.group(1) if m else ""


def read_sums(path):
    """{имя актива: сумма} из списка формата `sha256sum -c`."""
    sums, bad = {}, []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split("  ", 1)
            if len(parts) != 2 or not re.match(r"^[0-9a-f]{64}$", parts[0]):
                bad.append(line)
                continue
            sums[parts[1]] = parts[0]
    return sums, bad


def sha256(path, chunk=1 << 20):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def check_release(folder, version, sums_name="SHA256SUMS.txt"):
    """[(проверка, сходится, пояснение)] и общий вердикт. Ничего не печатает."""
    rows = []

    def add(name, cond, detail=""):
        rows.append((name, bool(cond), detail))

    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        return rows, ["папка не найдена: %s" % folder]
    sums_path = os.path.join(folder, sums_name)
    if not os.path.isfile(sums_path):
        return rows, ["список сумм не найден: %s" % sums_name]
    sums, bad_lines = read_sums(sums_path)
    add("список сумм разобран", not bad_lines, "; ".join(bad_lines[:3]))
    add("список сумм не пуст", bool(sums), len(sums))

    present = sorted(n for n in os.listdir(folder)
                     if os.path.isfile(os.path.join(folder, n)) and n != sums_name)
    missing = sorted(set(sums) - set(present))
    extra = sorted(set(present) - set(sums))
    add("все активы списка скачаны", not missing, ", ".join(missing[:5]))
    add("лишних файлов нет", not extra, ", ".join(extra[:5]))

    broken = [n for n in sorted(set(sums) & set(present))
              if sha256(os.path.join(folder, n)) != sums[n]]
    add("суммы файлов сходятся", not broken, ", ".join(broken[:5]))

    acc = os.path.join(folder, "acceptance-v%s.json" % version)
    proto = {}
    add("снимок протокола приёмки на месте", os.path.isfile(acc), acc)
    if os.path.isfile(acc):
        try:
            proto = json.load(open(acc, encoding="utf-8"))
        except Exception as exc:
            add("снимок протокола разобран", False, str(exc))
        suites = proto.get("suites") or {}
        fails = sum((s.get("failed") or 0) for s in suites.values())
        rc = sum(1 for s in suites.values() if (s.get("returncode") or 0) != 0)
        add("протокол приёмки зелёный", proto.get("ok") is True and fails == 0 and rc == 0,
            "наборов %d, провалов %d" % (len(suites), fails))
        add("протокол не пуст", len(suites) > 0, len(suites))

    summary = os.path.join(folder, "acceptance-v%s.md" % version)
    add("сводка протокола на месте", os.path.isfile(summary), summary)
    if os.path.isfile(summary):
        text = open(summary, encoding="utf-8").read()
        head = text.splitlines()[0] if text.strip() else ""
        add("сводка называет этот выпуск", ("СУП-ИП %s" % version) in head, head)
        add("сводка подтверждает вердикт OK", "вердикт: **OK**" in text,
            [l for l in text.splitlines() if "вердикт" in l][:1])
        m = re.search(r"Наборов: (\d+) · проверок: (\d+) · провалов: (\d+)", text)
        if m and proto.get("suites"):
            suites = proto["suites"]
            want = (len(suites), sum((s.get("passed") or 0) for s in suites.values()),
                    sum((s.get("failed") or 0) for s in suites.values()))
            got = tuple(int(x) for x in m.groups())
            add("счётчики сводки совпадают со снимком протокола", got == want,
                "%s ≠ %s" % (got, want))

    readme = os.path.join(folder, "README-v%s.md" % version)
    add("снимок README за номером версии на месте", os.path.isfile(readme), readme)
    if os.path.isfile(readme):
        head = open(readme, encoding="utf-8").read(400)
        add("README описывает этот выпуск", ("**Версия %s" % version) in head, head[:120])

    load = os.path.join(folder, "load-target-v%s.json" % version)
    if os.path.isfile(load):
        try:
            data = json.load(open(load, encoding="utf-8"))
        except Exception:
            data = {}
        add("снимок нагрузки с вердиктом OK", data.get("verdict") == "OK", data.get("verdict"))

    # Документ сравнения доказательств: выпуск не потерял ни одной проверки против прошлого.
    # Читается независимо от сводки — это отдельное доказательство, а не украшение.
    diff = os.path.join(folder, "evidence-diff-v%s.md" % version)
    add("документ сравнения доказательств на месте", os.path.isfile(diff), diff)
    if os.path.isfile(diff):
        text = open(diff, encoding="utf-8").read()
        add("документ сравнения называет этот выпуск",
            ("выпуска %s" % version) in text or ("выпуск **%s**" % version) in text, text[:120])
        add("документ сравнения не фиксирует регресс",
            "REGRESSION" not in text,
            [l for l in text.splitlines() if "Вердикт сравнения" in l][:1])
        add("документ сравнения собран генератором",
            "generated by tools/evidence_diff.py" in text)

    # Комплект приёмки: то, что передаётся комиссии. Внутри — тот же документ сравнения.
    pack = os.path.join(folder, "SUP-IP_acceptance-pack-v%s.zip" % version)
    add("комплект приёмки на месте", os.path.isfile(pack), pack)
    if os.path.isfile(pack):
        try:
            import zipfile
            with zipfile.ZipFile(pack) as z:
                names = z.namelist()
                add("комплект читается как архив", z.testzip() is None)
        except Exception as exc:
            names = []
            add("комплект читается как архив", False, str(exc))
        add("в комплекте есть документ сравнения",
            "protocols/evidence-diff-v%s.md" % version in names, names[:5])
        add("в комплекте есть протокол этого выпуска",
            "protocols/acceptance-v%s.json" % version in names, names[:5])

    # Доказательства должны быть приложены к релизу и перечислены в списке сумм: пропавший
    # из списка актив не проверяется по сумме, а значит и не подтверждается.
    need_assets = ["acceptance-v%s.json" % version, "acceptance-v%s.md" % version,
                   "evidence-diff-v%s.md" % version, "README-v%s.md" % version]
    not_in_sums = [n for n in need_assets if n not in sums]
    add("доказательства перечислены в списке сумм", not not_in_sums, ", ".join(not_in_sums))

    add("активов в списке сумм не меньше четырёх", len(sums) >= 4, len(sums))
    return rows, []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=".", help="папка со скачанными активами релиза")
    ap.add_argument("--version", default=build_version(), help="номер версии (по умолчанию из sup-ip/server.py)")
    ap.add_argument("--sums", default="SHA256SUMS.txt", help="имя файла со суммами")
    a = ap.parse_args()

    if not re.match(r"^\d+\.\d+\.\d+$", a.version or ""):
        print("неизвестная версия: %r" % a.version)
        return 2
    rows, fatal = check_release(a.dir, a.version, a.sums)
    if fatal:
        print("Проверка невозможна (%d):" % len(fatal))
        for f in fatal:
            print("  - " + f)
        return 2
    bad = [r for r in rows if not r[1]]
    for name, good, detail in rows:
        print("%s %s%s" % ("ok  " if good else "FAIL", name, ("  " + str(detail)) if detail and not good else ""))
    print("\nИТОГ: %s — выпуск %s, проверок %d, расхождений %d" %
          ("принят" if not bad else "не подтверждён", a.version, len(rows), len(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
