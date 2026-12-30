#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания модульных чек-листов M00–M15 (критерий AT-10).

Критерий: «чек-листы модулей закрыты; нет P0/P1». Чек-лист модуля — это закреплённые
за модулем в модульной карте наборы испытаний. Проверяется, что чек-лист не декларация:

  • карта модуля полная: код, данные, операции API, наборы испытаний; файлы наборов
    существуют, операции зарегистрированы в сервере, таблицы описаны в схеме PostgreSQL;
  • каждый модуль M00–M15 имеет испытанный чек-лист: его наборы входят в протокол
    приёмки, все они зелёные и дают содержательное число проверок;
  • в реестре дефектов нет открытых дефектов P0/P1, а у закрытых есть свидетельство;
  • в реестре требований нет проваленных критериев, а у каждого модуля есть требования;
  • протокол приёмки в целом зелёный — иначе «чек-лист закрыт» недоказуем.

Свидетельство критерия AT-10.
TR: AT-10

Запуск: python3 tests/module_checklists_test.py (сервер не требуется, нужен протокол приёмки)
"""
import glob
import json
import os
import re
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
CARDS = os.path.join(ROOT, "docs", "МОДУЛЬНЫЕ-КАРТЫ.md")
TRACE = os.path.join(ROOT, "tools", "traceability.json")
PROTOCOL = os.path.join(ROOT, "docs", "protocols", "acceptance-latest.json")
SERVER = os.path.join(APP, "server.py")
ACCEPT = os.path.join(ROOT, "tools", "run_acceptance.py")
MODULES = ["M%02d" % i for i in range(16)]        # AT-10 охватывает M00–M15

ok = 0
fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        print("  FAIL " + name + ("  " + str(extra) if extra else ""))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def cards():
    """Модульные карты: {Mxx: {поле: строка}}; поля русские, как в документе."""
    txt = read(CARDS)
    out, cur, field = {}, None, None
    for line in txt.splitlines():
        m = re.match(r"^## (M\d\d) — (.+)$", line)
        if m:
            cur = m.group(1)
            out[cur] = {"name": m.group(2), "ops": "", "data": "", "tests": "", "code": ""}
            field = None
            continue
        if cur:
            f = re.match(r"^- (Код|Данные|Операции API \(\d+\)|Испытания): (.+)$", line)
            if f:
                key = {"Код": "code", "Данные": "data", "Испытания": "tests"}.get(f.group(1), "ops")
                out[cur][key] = f.group(2)
    return out


def main():
    global ok, fail
    print("== Модульные чек-листы M00–M15 (AT-10) ==")
    version = re.search(r'^VERSION = "([\d.]+)"', read(SERVER), flags=re.M).group(1)

    check("документ модульных карт существует", os.path.isfile(CARDS))
    check("протокол приёмки существует", os.path.isfile(PROTOCOL))
    check("реестр требований существует", os.path.isfile(TRACE))
    if not (os.path.isfile(CARDS) and os.path.isfile(PROTOCOL) and os.path.isfile(TRACE)):
        print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
        return 1

    cm = cards()
    check("карты содержат все 18 модулей M00–M17", all(m in cm for m in ["M%02d" % i for i in range(18)]),
          sorted(cm))
    check("версия в шапке карт совпадает со сборкой", version in read(CARDS).splitlines()[0],
          read(CARDS).splitlines()[0])

    # 1. Полнота карт: код, данные, операции, испытания.
    empty = [m for m, c in cm.items() if not (c["code"] and c["data"] and c["ops"] and c["tests"])]
    check("у каждой карты заполнены код, данные, операции и испытания", not empty, empty)

    # 2. Файлы наборов существуют.
    missing = []
    for m, c in cm.items():
        for path in re.findall(r"`([^`]+\.(?:py|js))`", c["tests"]):
            if not os.path.isfile(os.path.join(ROOT, path)):
                missing.append((m, path))
    check("все наборы испытаний из карт существуют", not missing, missing[:5])

    # 3. Операции API карт зарегистрированы в сервере.
    regs = set()
    for path in glob.glob(os.path.join(APP, "*.py")):
        regs |= set(re.findall(r"""@reg\(["']([^"']+)["']\)""", read(path)))
    unknown = []
    for m, c in cm.items():
        for op in re.findall(r"`([a-z][a-zA-Z]*(?:\.[a-zA-Z]+)+)`", c["ops"]):
            if op not in regs:
                unknown.append((m, op))
    check("все операции API из карт зарегистрированы в сервере", not unknown, unknown[:5])

    # 4. Таблицы карт описаны в схеме PostgreSQL.
    ddl = "".join(read(p) for p in glob.glob(os.path.join(APP, "*.py")))
    tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+)", ddl))
    no_table = []
    for m, c in cm.items():
        for token in re.split(r",\s*", c["data"]):
            base = re.split(r"[ .(]", token.strip())[0]
            if base and re.match(r"^[a-z_]+$", base) and base not in tables:
                no_table.append((m, base))
    check("все таблицы из карт описаны в схеме БД", not no_table, no_table[:5])

    # 5. Протокол приёмки: зелёный и покрывает чек-листы.
    proto = json.loads(read(PROTOCOL))
    suites = proto.get("suites") or {}
    # Признак ok в файле протокола выставляется только после последнего набора, а этот
    # набор сам идёт последним — поэтому зелёность считается по результатам наборов.
    # Собственная запись из протокола исключается: набор не судит себя (при дополняющем
    # прогоне `--only` в протоколе остаётся его прежний результат). Наборы-судьи протокола
    # (отчёт о готовности, снимок выпуска, контрольные суммы снимка) тоже исключаются: они
    # судят доказательства, а не сборку, и сами ждут зелёного вердикта этого набора.
    # Единый список наборов-судей: те, что проверяют снимок и его доказательства, а не сборку.
    JUDGES = ("readiness_report_test.py", "release_snapshot_test.py", "release_checksums_test.py",
              "release_history_test.py", "acceptance_pack_test.py", "acceptance_criteria_test.py",
              "evidence_diff_test.py")
    self_name = os.path.basename(__file__)
    others = {n: s for n, s in suites.items() if n != self_name and n not in JUDGES}
    check("протокол приёмки зелёный", bool(others) and all(
        s.get("failed", 0) == 0 for s in others.values()),
          [n for n, s in others.items() if s.get("failed")])

    checklist = {}
    for m in MODULES:
        names = [os.path.basename(p) for p in re.findall(r"`([^`]+\.(?:py|js))`", cm.get(m, {}).get("tests", ""))]
        checklist[m] = names
    uncovered = [m for m in MODULES if not checklist[m]]
    check("у каждого модуля M00–M15 в карте есть чек-лист испытаний", not uncovered, uncovered)
    absent = sorted({(m, n) for m in MODULES for n in checklist[m] if n not in suites})
    check("все наборы чек-листов входят в протокол приёмки", not absent, absent[:5])
    thin = [(m, n, suites[n].get("passed")) for m in MODULES for n in checklist[m]
            if n in suites and (suites[n].get("passed") or 0) < 3]
    check("каждый набор чек-листа даёт содержательный результат (≥3 проверок)", not thin, thin[:5])
    failed_suites = sorted({n for m in MODULES for n in checklist[m]
                            if n in suites and suites[n].get("failed")})
    check("ни один набор чек-листа не провален", not failed_suites, failed_suites)
    no_checks = [m for m in MODULES if sum((suites.get(n) or {}).get("passed", 0) for n in checklist[m]) < 5]
    check("чек-лист каждого модуля даёт не менее пяти проверок", not no_checks, no_checks)

    # 6. Реестр дефектов: нет открытых P0/P1, у закрытых есть свидетельство.
    tr = json.loads(read(TRACE))
    defects = tr.get("defects") or []
    open_bad = [d["id"] for d in defects
                if d.get("priority") in ("P0", "P1") and (d.get("status") or "") not in ("Закрыт", "Отклонён")]
    check("нет открытых дефектов P0/P1", not open_bad, open_bad)
    no_ev = [d["id"] for d in defects if (d.get("status") or "") == "Закрыт" and not (
        d.get("evidence") or d.get("test") or d.get("closure"))]
    check("у каждого закрытого дефекта есть свидетельство", not no_ev, no_ev)
    check("реестр дефектов прочитан целиком", len(defects) >= 10, len(defects))

    # 7. Реестр требований: нет проваленных критериев, у модулей есть требования.
    reqs = tr.get("requirements") or []
    failed_req = [r["id"] for r in reqs if (r.get("status") or "") in ("Провалено", "Провален")]
    check("в реестре требований нет проваленных критериев", not failed_req, failed_req[:5])
    no_reqs = [m for m in MODULES if not any(r.get("module") == m for r in reqs)]
    check("у каждого модуля M00–M15 есть требования ТТ-2", not no_reqs, no_reqs)
    confirmed = sum(1 for r in reqs if r.get("status") == "Подтверждено")
    check("реестр требований заполнен", len(reqs) >= 900 and confirmed >= 100, (len(reqs), confirmed))
    check("статусы требований из допустимого набора",
          {r.get("status") for r in reqs} <= {"Подтверждено", "Не подтверждено", "Частично", "Не применимо"},
          {r.get("status") for r in reqs})

    # 8. В протоколе нет падений по модульным наборам в целом.
    total_failed = sum(s.get("failed", 0) for s in others.values())
    check("суммарно в протоколе нет падений", total_failed == 0, total_failed)
    check("протокол покрывает не менее 55 наборов", len(suites) >= 55, len(suites))

    # 9. Метка и включение в прогон.
    self_txt = read(os.path.abspath(__file__))
    check("набор помечен как свидетельство AT-10",
          re.search(r"^TR: AT-10$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "module_checklists_test.py" in read(ACCEPT))

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
