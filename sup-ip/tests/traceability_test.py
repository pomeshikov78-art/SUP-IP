#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания трассируемости требований ТТ-2 (этап 0 дорожной карты завершения).
Автономный набор — сервер и БД не требуются:  python3 tests/traceability_test.py

Проверяется:
  * полнота реестра: ID, модуль, приоритет, основание ТТ-2, метод проверки у каждого требования;
  * существование всех ссылок на код: операции RPC, таблицы схемы, экраны Views, наборы испытаний;
  * привязка дефектов к фрагментам исходников (перепроверка наблюдений аудита);
  * свидетельства: «Подтверждено» у критерия только по реестру допущенных связей
    (tools/coverage_verified.json), у экранов и системных требований — по меткам TR:/FIX:;
  * реестр допущенных связей: связи объявлены в проверках или допущены ревью, кандидаты
    не засчитываются, порог ≥95 % действует только для M00, M01 и M17;
  * согласованность документов завершения с машинным реестром (trace-hash);
  * покрытие M00–M17, MTG-01…18, DASH-01…17, AT-01…20, T-001…030, этапов 0…7.
TR: AT-01
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, os.path.join(ROOT, "tools"))

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        print("  FAIL " + name + ("  " + str(extra) if extra else ""))


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def main():
    import trace_build as TB
    import trace_core as TC
    import tt2_extract as TX

    reg_path = os.path.join(ROOT, "tools", "traceability.json")
    check("реестр tools/traceability.json существует", os.path.isfile(reg_path))
    if not os.path.isfile(reg_path):
        print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
        sys.exit(1)
    reg = json.loads(read(reg_path))
    server = read(os.path.join(APP, "server.py"))
    ui = read(os.path.join(APP, "static", "index.html"))
    actions = set(re.findall(r'@reg\("([^"]+)"\)', server))
    # Операции объявляются не только в ядре: dashboards.py — конструктор M17,
    # deep_*.py — слой углубления и сквозных сервисов (поиск, правила).
    for extra in sorted(os.listdir(APP)):
        if extra.endswith(".py") and (extra == "dashboards.py" or extra.startswith("deep_")):
            actions |= set(re.findall(r"@reg\(['\"]([^'\"]+)['\"]\)", read(os.path.join(APP, extra))))
    tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS ([a-z_]+)", server))
    views = set(re.findall(r"Views\.([a-z]+)\s*=\s*function", ui))
    dash_js = read(os.path.join(APP, "static", "dashboards.js")) if os.path.isfile(os.path.join(APP, "static", "dashboards.js")) else ""
    views |= set(re.findall(r"Views\.([a-z]+)\s*=\s*function", dash_js))
    testfiles = set(os.listdir(HERE))
    reqs = reg["requirements"]
    byid = {r["id"]: r for r in reqs}

    print("== Структура реестра ==")
    check("версия реестра указана", bool(reg.get("version")), reg.get("version"))
    check("baseline commit зафиксирован (40 символов)", len(reg["baseline"]["commit"]) == 40,
          reg["baseline"]["commit"])
    check("источник требований — ТТ-2.docx", reg["baseline"]["source"].endswith("ТТ-2.docx"))
    check("требований не менее 900", len(reqs) >= 900, len(reqs))
    check("идентификаторы требований уникальны", len(byid) == len(reqs))
    check("все 18 модулей M00–M17 в реестре",
          all("M%02d" % i in reg["modules"] for i in range(18)))
    srv_mods = dict(re.findall(r'"([a-z]+)":\s*"(M\d\d)"', server))
    check("модули соответствуют MODULES сервера", set(reg["modules"]) == set(srv_mods.values()),
          sorted(set(reg["modules"]) ^ set(srv_mods.values())))
    bad = [r["id"] for r in reqs if not r.get("title")]
    check("у каждого требования есть формулировка", not bad, bad[:5])
    bad = [r["id"] for r in reqs if not r.get("tt2")]
    check("у каждого требования есть основание ТТ-2", not bad, bad[:5])
    bad = [r["id"] for r in reqs if not r.get("verify")]
    check("у каждого требования есть метод проверки", not bad, bad[:5])
    bad = [r["id"] for r in reqs if r.get("priority") not in ("P0", "P1", "P2")]
    check("приоритет P0/P1/P2 у каждого требования", not bad, bad[:5])
    bad = [r["id"] for r in reqs if r.get("status") not in TB.STATUSES]
    check("допустимый статус у каждого требования", not bad, bad[:5])
    bad = [r["id"] for r in reqs if r.get("module") not in list(reg["modules"]) + ["SYS", "VIS"]]
    check("модуль требования известен", not bad, bad[:5])

    print("== Ссылки на реализацию ==")
    bad = sorted({a for r in reqs for a in r.get("api", []) if a not in actions})
    check("все операции API существуют в server.py", not bad, bad[:8])
    bad = sorted({t for r in reqs for t in r.get("tables", []) if t not in tables})
    check("все таблицы есть в схеме PostgreSQL", not bad, bad[:8])
    bad = sorted({f for r in reqs for f in r.get("tests", []) if f not in testfiles})
    check("все назначенные наборы испытаний существуют", not bad, bad[:8])
    planned = sorted({f for r in reqs for f in r.get("tests_planned", [])})
    check("плановые наборы испытаний не выданы за существующие",
          all(f not in testfiles or f in {x for r in reqs for x in r.get("tests", [])} for f in planned), planned)
    check("плановые наборы назначены требованиям P0",
          all(r.get("tests") or r.get("tests_planned") for r in reqs
              if r.get("kind") == "system" and r["priority"] == "P0"))
    bad = sorted({r.get("view") for r in reqs if r.get("view") and r["view"] not in views})
    check("все экраны Views реализованы в интерфейсе", not bad, bad[:8])
    for mid, m in reg["modules"].items():
        check("%s: экран Views.%s" % (mid, m["view"]), m["view"] in views)
    bad = [mid for mid, m in reg["modules"].items() if any(a not in actions for a in m["api"])]
    check("операции API в карте модулей существуют", not bad, bad)
    bad = [mid for mid, m in reg["modules"].items() if any(t not in tables for t in m["tables"])]
    check("таблицы в карте модулей существуют", not bad, bad)
    bad = [mid for mid, m in reg["modules"].items() if any(f not in testfiles for f in m["tests"])]
    check("наборы испытаний в карте модулей существуют", not bad, bad)

    print("== Полнота извлечения критериев ТТ-2 ==")
    lines = TX.docx_lines()
    crit = [c for c in TX.criteria(lines) if not c["id"].startswith("ST-9-")]
    check("критериев приёмки извлечено не менее 900", len(crit) >= 900, len(crit))
    check("число критериев в реестре совпадает с источником",
          reg["baseline"]["criteria"] == len(crit), (reg["baseline"]["criteria"], len(crit)))
    missing = [c["id"] for c in crit if c["id"] not in byid]
    check("каждый критерий ТТ-2 присутствует в реестре", not missing, missing[:5])
    wrong = [c["id"] for c in crit if c["id"] in byid and byid[c["id"]]["title"] != c["check"]]
    check("формулировки критериев совпадают с ТТ-2", not wrong, wrong[:5])
    lined = [c["id"] for c in crit if c["id"] in byid and byid[c["id"]].get("src_line") != c["line"]]
    check("ссылки на строки источника актуальны", not lined, lined[:5])
    for mid in ["M%02d" % i for i in range(16)]:
        n = sum(1 for r in reqs if r["module"] == mid and r.get("kind") == "criteria")
        check("%s: критерии приёмки в реестре (%d)" % (mid, n), n >= 10)
    check("системные испытания главы 15 ТТ-2 в реестре",
          sum(1 for r in reqs if r["id"].startswith("ST-")) >= 75)
    check("критерии визуального интерфейса в реестре",
          sum(1 for r in reqs if r["module"] == "VIS") >= 20)

    print("== Экраны M16 и M17 ==")
    for i in range(1, 19):
        k = "MTG-%02d" % i
        check("%s в реестре" % k, k in byid)
    for i in range(1, 18):
        k = "DASH-%02d" % i
        check("%s в реестре" % k, k in byid)
    mtg_names = dict(re.findall(r"^(MTG-\d\d)\n(.+)$", "\n".join(lines), re.M))
    bad = [k for k, v in mtg_names.items() if k in byid and byid[k]["title"] != v.strip()]
    check("наименования экранов MTG совпадают с ТТ-2", not bad, bad[:5])
    dash_names = dict(re.findall(r"^(DASH-\d\d)\n(.+)$", "\n".join(lines), re.M))
    bad = [k for k, v in dash_names.items() if k in byid and byid[k]["title"] != v.strip()]
    check("наименования экранов DASH совпадают с ТТ-2", not bad, bad[:5])

    print("== Системные требования плана завершения ==")
    for s in TC.SYSTEM:
        check("%s в реестре" % s["id"], s["id"] in byid)
    check("у требований P0 указан выпуск закрытия",
          all(r.get("release") for r in reqs if r.get("kind") == "system" and r["priority"] == "P0"))

    print("== Реестр дефектов: привязка к исходникам ==")
    defects = {d["id"]: d for d in reg["defects"]}
    check("16 дефектов аудита в реестре", len(defects) == 16, len(defects))
    for d in reg["defects"]:
        check("%s: приоритет указан" % d["id"], d["priority"] in ("P0", "P1", "P2"))
        check("%s: критерий закрытия задан" % d["id"], bool(d.get("closure")))
        check("%s: испытание закрытия назначено" % d["id"], bool(d.get("test")))
        check("%s: выпуск исправления назначен" % d["id"], bool(d.get("release")))
        for f, anchor in d["where"]:
            p = os.path.join(ROOT, f)
            exists = os.path.isfile(p)
            check("%s: файл %s" % (d["id"], f), exists)
            if exists:
                check("%s: фрагмент «%s…»" % (d["id"], anchor[:38]), anchor in read(p))
    check("дефект связан с требованием реестра",
          all(d["req"] in byid for d in reg["defects"]),
          [d["id"] for d in reg["defects"] if d["req"] not in byid])

    print("== Свидетельства испытаний ==")
    ev = TB.evidence()
    acc_ids = {a["id"] for a in reg["acceptance"]}
    unknown = [k for k in ev if k not in byid and k not in defects and k not in acc_ids]
    check("метки TR:/FIX: ссылаются на известные ID", not unknown, unknown[:8])
    bad = [r["id"] for r in reqs if r["status"] == TB.ST_DONE and not r["evidence"]]
    check("«Подтверждено» только при наличии свидетельства", not bad, bad[:5])
    bad = [r["id"] for r in reqs if r["evidence"] and r["status"] != TB.ST_DONE]
    check("свидетельство даёт статус «Подтверждено»", not bad, bad[:5])
    bad = [d["id"] for d in reg["defects"] if d["status"] == "Закрыт" and not d["evidence"]]
    check("дефект «Закрыт» только при наличии испытания", not bad, bad[:5])
    for r in reqs:
        for f in r["evidence"]:
            if f not in testfiles:
                check("свидетельство %s существует" % f, False)
    check("свидетельства указывают на существующие наборы",
          all(f in testfiles for r in reqs for f in r["evidence"]))
    cm = TB.coverage_map()
    cm_suites = {s for v in cm.values() for s, _ in TB.cover_specs(v)}
    check("карта покрытия AC/TP ссылается на существующие наборы",
          all(s in testfiles for s in cm_suites), sorted(cm_suites - testfiles))
    check("каждое сопоставление карты содержит конкретные проверки",
          all(all(ch for _, ch in TB.cover_specs(v)) for v in cm.values()))
    bad = [r["id"] for r in reqs if r.get("kind") == "criteria" and r["status"] == TB.ST_DONE
           and not r.get("checks")]
    check("подтверждённый критерий имеет конкретные проверки", not bad, bad[:5])
    sys03 = byid.get("SYS-03", {})
    check("SYS-03 не подтверждён без Windows-протокола",
          sys03.get("status") != TB.ST_DONE or any("windows" in f.lower() for f in sys03.get("evidence", [])),
          sys03.get("evidence"))

    print("== Реестр допущенных связей (L-07) ==")
    regp = os.path.join(ROOT, "tools", "coverage_verified.json")
    check("реестр допущенных связей tools/coverage_verified.json существует", os.path.isfile(regp))
    cov = json.load(open(regp, encoding="utf-8")) if os.path.isfile(regp) else {}
    check("схема реестра допущенных связей актуальна", cov.get("schema") == 2, cov.get("schema"))
    adm = cov.get("admitted") or {}
    cand = cov.get("candidates") or {}
    rej = cov.get("rejected") or {}
    check("реестр допускает связи только объявлением в проверке или решением ревью",
          {v.get("rule") for v in adm.values()} <= {"declared", "review"},
          sorted({str(v.get("rule")) for v in adm.values()}))
    check("у каждой допущенной связи указана причина и набор",
          all(v.get("reason") and (v.get("checks") or v.get("rule") == "review") for v in adm.values()),
          [k for k, v in adm.items() if not v.get("reason")][:5])
    check("реестр ссылается на последний протокол приёмки",
          cov.get("protocol") == "docs/protocols/acceptance-latest.json", cov.get("protocol"))
    # Критерии приёмки AC-/TP- подтверждаются только реестром; системные критерии ST-/MTG-
    # (глава 15 ТТ-2) — меткой TR в наборе испытаний, как экранные и системные требования.
    bad = [r["id"] for r in reqs if r.get("kind") == "criteria" and r["status"] == TB.ST_DONE
           and r["id"].startswith(("AC-", "TP-")) and r["id"] not in adm]
    check("«Подтверждено» у критерия AC/TP только по допущенной связи", not bad, bad[:5])
    bad = [rid for rid in rej if byid.get(rid, {}).get("status") == TB.ST_DONE]
    check("отклонённые ложные связи не подтверждены", not bad, bad[:5])
    bad = [rid for rid, v in cand.items() if v.get("checks") and rid.startswith(("AC-", "TP-"))
           and byid.get(rid, {}).get("status") == TB.ST_DONE]
    check("кандидаты не засчитаны как подтверждённые", not bad, bad[:5])
    # AC-M02-06 (изменение срока → запись в историю): прежняя ложная связь «прогресс >100»
    # переименована и больше не сопоставляется; критерий подтверждается только проверкой
    # записи новой даты в историю задачи (deep_plan_test), а не валидацией прогресса.
    ac06_checks = (adm.get("AC-M02-06") or {}).get("checks") or []
    check("AC-M02-06 подтверждён проверкой истории срока, а не валидацией прогресса",
          byid.get("AC-M02-06", {}).get("status") == TB.ST_DONE
          and any("истори" in c.lower() for c in ac06_checks)
          and not any("прогресс" in c.lower() for c in ac06_checks),
          ac06_checks[:3])
    check("сводка реестра согласована с требованиями",
          (reg.get("coverage") or {}).get("admitted") == len(adm)
          and reg["totals"]["confirmed"] == sum(1 for r in reqs if r["status"] == TB.ST_DONE),
          ((reg.get("coverage") or {}).get("admitted"), len(adm), reg["totals"]["confirmed"]))

    def share(mod):
        rs = [r for r in reqs if r.get("module") == mod]
        return 100.0 * sum(1 for r in rs if r["status"] == TB.ST_DONE) / max(1, len(rs))

    for mod in ("M00", "M01", "M17"):
        check("%s: подтверждено не менее 95 %%" % mod, share(mod) >= 95.0, round(share(mod), 1))
    others = [m for m in reg["stats"] if m not in ("M00", "M01", "M17")
              and any(r.get("kind") == "criteria" for r in reqs if r.get("module") == m)]
    # Порог 95 % заявлен для M00, M01 и M17. Остальные модули могут превышать его
    # только честно: каждый подтверждённый критерий AC/TP опирается на объявленную
    # (declared) или проверенную ревью (review) связь, а не на кандидатов и совпадения
    # по тексту. Кандидаты и отклонённые связи не засчитываются (стражи выше).
    high = [m for m in others if share(m) >= 95.0]
    bad_high = [r["id"] for m in high for r in reqs
                if r.get("module") == m and r.get("kind") == "criteria"
                and r["status"] == TB.ST_DONE and r["id"].startswith(("AC-", "TP-"))
                and (adm.get(r["id"]) or {}).get("rule") not in ("declared", "review")]
    check("покрытие ≥95 % вне M00/M01/M17 подтверждено только объявленными связями",
          not bad_high, bad_high[:5])

    print("== Дорожная карта и приёмка ==")
    stages = reg["stages"]
    check("этапов дорожной карты 8 (0…7)", [s["n"] for s in stages] == list(range(8)))
    check("у каждого этапа указан выпуск", all(s.get("release") for s in stages))
    check("у каждого этапа указан критерий завершения", all(s.get("done") for s in stages))
    acc = {a["id"]: a for a in reg["acceptance"]}
    check("приёмочных критериев 20", len(acc) == 20, len(acc))
    check("AT-01…AT-20 присутствуют", all("AT-%02d" % i in acc for i in range(1, 21)))
    check("у каждого критерия приёмки есть метод", all(a.get("method") for a in acc.values()))
    check("приёмочный критерий «Подтверждено» только по свидетельству",
          all(a["status"] != TB.ST_DONE or a["evidence"] for a in acc.values()))
    # Свидетельство AT-01 берётся из зелёных наборов протокола (docs_test.py и этот набор),
    # поэтому проверка не требует собственной «зелёности» — иначе получается замкнутый круг:
    # набор падает из-за того, что его ещё нет в протоколе.
    check("AT-01 трассируемость подтверждена свидетельством протокола",
          acc["AT-01"]["status"] == TB.ST_DONE and bool(acc["AT-01"]["evidence"])
          and "TR: AT-01" in read(os.path.abspath(__file__)))
    tasks = {t["id"]: t for t in reg["tasks"]}
    check("работ T-001…T-030 — 30", len(tasks) == 30, len(tasks))
    check("все работы привязаны к этапу", all(0 <= t["stage"] <= 7 for t in tasks.values()))
    covered = {t for s in stages for t in s["tasks"]}
    check("каждая работа включена в этап", set(tasks) == covered, sorted(set(tasks) ^ covered))
    dcovered = {d for s in stages for d in s.get("defects", [])}
    check("каждый дефект включён в этап", set(defects) == dcovered, sorted(set(defects) ^ dcovered))
    p0 = [d["id"] for d in reg["defects"] if d["priority"] == "P0"]
    early = {d for s in stages if s["n"] <= 2 for d in s.get("defects", [])}
    check("все дефекты P0 закрываются на этапах 0–2", all(d in early for d in p0),
          [d for d in p0 if d not in early])

    print("== Согласованность документов ==")
    docs = {"МАТРИЦА-ТРЕБОВАНИЙ-ТТ-2.md": TB.render_matrix(reg),
            "РЕЕСТР-ДЕФЕКТОВ.md": TB.render_defects(reg),
            "ПЛАН-ЗАВЕРШЕНИЯ-СУП-ИП-3.0.md": TB.render_plan(reg)}
    for name, text in docs.items():
        p = os.path.join(ROOT, "docs", name)
        check("документ %s существует" % name, os.path.isfile(p))
        if os.path.isfile(p):
            cur = read(p)
            check("%s: соответствует реестру" % name, cur == text,
                  "запустите python3 tools/trace_build.py")
            m = re.search(r"trace-hash: ([0-9a-f]{16})", cur)
            check("%s: контрольная сумма реестра" % name, bool(m) and m.group(1) == TB.digest(reg))
    check("сводка реестра совпадает с подсчётом",
          reg["totals"]["requirements"] == len(reqs) and
          reg["totals"]["confirmed"] == sum(1 for r in reqs if r["status"] == TB.ST_DONE))
    for mid, s in reg["stats"].items():
        rows = [r for r in reqs if r["module"] == mid]
        if s["total"] != len(rows):
            check("статистика %s" % mid, False, (s["total"], len(rows)))
    check("статистика по модулям сходится",
          all(s["total"] == sum(1 for r in reqs if r["module"] == mid) for mid, s in reg["stats"].items()))

    # TR: AT-20
    check("AT-20: реестр дефектов без открытых P0, отклонения согласованы", reg["totals"]["p0_open"] == 0,
          reg["totals"])

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    print("Требований: %d · подтверждено: %d · дефектов открыто: %d (P0: %d)" %
          (reg["totals"]["requirements"], reg["totals"]["confirmed"],
           reg["totals"]["defects_open"], reg["totals"]["p0_open"]))
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
