#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборщик реестра трассируемости СУП-ИП 3.0 и документов завершения (этап 0).

Объединяет:
  * критерии приёмки, извлечённые из ТТ-2.docx (tools/tt2_extract.py);
  * курируемые системные требования, экраны M16/M17, дефекты, этапы (tools/trace_core.py);
  * ручные уточнения статусов (tools/trace_overlay.json);
  * свидетельства испытаний — реестр допущенных связей (tools/coverage_verified.json)
    для критериев и метки «TR: <ID>» / «FIX: BUG-xxx» в наборах tests/ для экранных
    и системных требований.

Результат:
  tools/traceability.json          — машинный реестр (проверяется tests/traceability_test.py);
  docs/МАТРИЦА-ТРЕБОВАНИЙ-ТТ-2.md  — матрица «требование → код → испытание → статус»;
  docs/РЕЕСТР-ДЕФЕКТОВ.md          — реестр дефектов с привязкой к исходникам;
  docs/ПЛАН-ЗАВЕРШЕНИЯ-СУП-ИП-3.0.md — дорожная карта завершения по выпускам.

Запуск:  python3 tools/trace_build.py [--version 1.20.0] [--commit HEAD]
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import tt2_extract as TX           # noqa: E402
import trace_core as TC            # noqa: E402

TESTS_DIR = os.path.join(ROOT, "sup-ip", "tests")
DOCS = os.path.join(ROOT, "docs")
OUT_JSON = os.path.join(HERE, "traceability.json")
OVERLAY = os.path.join(HERE, "trace_overlay.json")
COVER = os.path.join(HERE, "coverage_map.json")
REGISTRY = os.path.join(HERE, "coverage_verified.json")
ACCEPT = os.path.join(DOCS, "protocols", "acceptance-latest.json")
REFERENCE = os.path.join(DOCS, "protocols", "reference", "index.json")
SERVER = os.path.join(ROOT, "sup-ip", "server.py")

ST_OPEN = "Не подтверждено"
ST_DONE = "Подтверждено"
STATUSES = [ST_DONE, "Частично", ST_OPEN, "Дефект", "Не реализовано"]

SEC_WORDS = ("прав", "доступ", "целостн", "резерв", "восстанов", "безопас", "парол", "цикл",
             "запрет", "блокир", "утечк", "разгранич", "авториз", "аутентиф")
CALC_WORDS = ("расчёт", "расчет", "рассчит", "формул", "загрузк", "критическ", "пересчёт", "эталон")
UI_WORDS = ("отображ", "экран", "интерфейс", "виджет", "дашборд", "карточк", "представлен", "колонк")
PERF_WORDS = ("секунд", "нагрузк", "производитель", "одновремен")


def git_commit():
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode().strip()
    except Exception:
        return ""


def acceptance_runs():
    """Последний протокол: suite → {имя проверки: пройдена}. Только rc=0."""
    if not os.path.isfile(ACCEPT):
        return {}
    try:
        data = json.load(open(ACCEPT, encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for suite, info in data.get("suites", {}).items():
        if info.get("returncode") != 0:
            continue
        out[suite] = {c["name"]: bool(c["passed"]) for c in info.get("checks", [])}
    return out


def build_version():
    """Версия сборки из sup-ip/server.py — какие протоколы эталонного ПК засчитываются."""
    try:
        txt = open(SERVER, encoding="utf-8").read()
    except Exception:
        return ""
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', txt, re.M)
    return m.group(1) if m else ""


def reference_protocols():
    """Принятые протоколы эталонного ПК Windows (L-01).

    Запись появляется только после импорта: tools/import_reference_protocol.py
    проверяет схему, вердикт, редакцию и сборку ОС, SHA-256 установщиков и шаги
    сценария. Поэтому индекс — единственный источник свидетельства AT-18.
    """
    if not os.path.isfile(REFERENCE):
        return []
    try:
        data = json.load(open(REFERENCE, encoding="utf-8"))
    except Exception:
        return []
    out = []
    for r in data.get("records") or []:
        if not isinstance(r, dict) or r.get("verdict") != "OK":
            continue
        if (r.get("counts") or {}).get("fail"):
            continue
        out.append(r)
    return out


def reference_confirms(version=None):
    """Подтверждает ли AT-18 протокол эталонного ПК именно этой сборки."""
    ver = version if version is not None else build_version()
    return any((r.get("version") or "") == ver for r in reference_protocols())


def coverage_map():
    if not os.path.isfile(COVER):
        return {}
    return json.load(open(COVER, encoding="utf-8"))


def cover_specs(spec):
    """Все пары (набор, проверки) записи карты: основная + дополнительные («also»).

    Сборщик tools/coverage_sync.py добавляет «also», когда одно требование
    подтверждается несколькими наборами (API-испытание + экранная проверка).
    Требование подтверждается только при прохождении проверок ВСЕХ наборов.
    """
    out = [(spec["suite"], list(spec.get("checks") or []))]
    for extra in spec.get("also") or []:
        out.append((extra["suite"], list(extra.get("checks") or [])))
    return out


def coverage_registry():
    """Реестр допущенных связей: какие требования подтверждаются проверками поимённо."""
    if not os.path.isfile(REGISTRY):
        return {}
    try:
        return json.load(open(REGISTRY, encoding="utf-8"))
    except Exception:
        return {}


def evidence():
    """Свидетельства требований.

    Критерии подтверждаются только реестром допущенных связей: связь должна быть
    объявлена в имени проверки (или допущена ревью) и зелёной в последнем протоколе.
    Наличие сопоставленной зелёной проверки само по себе свидетельством не является.
    Экранные и системные требования подтверждаются меткой «TR: <ID>» в наборе tests/.
    """
    ev = {}
    reg, runs = coverage_registry(), acceptance_runs()
    if os.path.isdir(TESTS_DIR):
        for fn in sorted(os.listdir(TESTS_DIR)):
            if not (fn.endswith(".py") or fn.endswith(".js")):
                continue
            try:
                txt = open(os.path.join(TESTS_DIR, fn), encoding="utf-8").read()
            except Exception:
                continue
            # Метка читается до конца строки: иначе «FIX: BUG-016\nTR» съедает
            # следующую метку и требование теряет свидетельство (AT-01 в docs_test.py).
            for m in re.finditer(r"\b(?:TR|FIX):[ \t]*([^\n]+)", txt):
                # Пояснение после «#» отбрасывается: там ID упоминаются в тексте
                # («TR: SYS-02 # SYS-03 требует Windows-протокола») и свидетельством не являются.
                for tok in re.split(r"[,\s]+", m.group(1).split("#")[0].strip()):
                    tok = tok.strip().rstrip(".;:")
                    if re.match(r"^(?:AC|TP|ST|SYS|SEC|DATA|OPS|PERF|LOG|MTG|DASH|BUG|AT)-[A-Za-z0-9.\-]+$", tok):
                        if tok.startswith(("AC-", "TP-")):
                            continue
                        # Критерий приёмки AT-* засчитывается только набором, который
                        # зелёный в последнем протоколе: метка в непройденном файле —
                        # не свидетельство (правило L-07 распространено на AT).
                        if tok.startswith("AT-") and fn not in runs:
                            continue
                        ev.setdefault(tok, [])
                        if fn not in ev[tok]:
                            ev[tok].append(fn)
    for rid, item in (reg.get("admitted") or {}).items():
        parts = item.get("parts") or ([{"suite": item.get("suite") or "",
                                        "checks": list(item.get("checks") or [])}]
                                      if item.get("checks") else [])
        if not parts:
            if item.get("rule") == "review":
                ev.setdefault(rid, []).append("ревью связей")
            continue
        ok, suites = True, []
        for part in parts:
            suite, checks = part.get("suite") or "", list(part.get("checks") or [])
            got = runs.get(suite)
            if not checks or got is None or not all(got.get(c) is True for c in checks):
                ok = False          # связь допущена, но проверки в последнем прогоне не зелёные
                break
            suites.append(suite)
        if ok:
            for suite in suites:
                if suite not in ev.setdefault(rid, []):
                    ev[rid].append(suite)
    # AT-18 закрывается только принятым протоколом эталонного ПК текущей сборки (L-01).
    # Проверка доказательной базы (windows_protocol_test.py) и Windows-прогон CI
    # подтверждают сценарий, но приёмку поставки на ПК заказчика не заменяют.
    ref = [r for r in reference_protocols() if (r.get("version") or "") == build_version()]
    if ref:
        ev["AT-18"] = ["протокол эталонного ПК: " + (ref[0].get("file") or "")]
    else:
        ev.pop("AT-18", None)
    return ev


def method_of(c):
    t = (c.get("check", "") + " " + c.get("expect", "")).lower()
    if any(w in t for w in PERF_WORDS):
        return "Нагрузочное испытание"
    if any(w in t for w in CALC_WORDS):
        return "Расчётный эталон + API-испытание"
    if c.get("module") in ("M00", "M03", "M17", "VIS") or any(w in t for w in UI_WORDS):
        return "E2E (интерфейс) + API-испытание"
    if c.get("module") == "SYS":
        return "Системное испытание по ПМИ"
    return "API-испытание"


def priority_of(c):
    t = (c.get("check", "") + " " + c.get("expect", "")).lower()
    if any(w in t for w in SEC_WORDS):
        return "P0"
    if c.get("module") == "VIS":
        return "P2"
    return "P1"


def build(version, commit):
    crit = TX.criteria(TX.docx_lines())
    crit = [c for c in crit if not c["id"].startswith("ST-9-")]   # 15.9 — классификация дефектов, не испытание
    ev = evidence()
    overlay = {}
    if os.path.isfile(OVERLAY):
        overlay = json.load(open(OVERLAY, encoding="utf-8"))
    reqs = []

    registry = coverage_registry()
    cand = registry.get("candidates") or {}
    rejected = registry.get("rejected") or {}

    def finish(r):
        o = overlay.get(r["id"], {})
        r.update({k: v for k, v in o.items() if k in ("status", "tests", "note", "release", "priority")})
        e = ev.get(r["id"], [])
        if r.get("kind") == "criteria":
            spec = coverage_map().get(r["id"])
            if spec:
                names = []
                for _, checks in cover_specs(spec):
                    for c in checks:
                        if c not in names:
                            names.append(c)
                r["checks"] = names
                r["protocol"] = os.path.basename(ACCEPT)
        if r.get("kind") == "criteria":
            item = (registry.get("admitted") or {}).get(r["id"])
            if item:
                r["coverage"] = {"rule": item.get("rule", ""), "reason": item.get("reason", "")}
            elif r["id"] in rejected:
                r["coverage"] = {"rule": "reject", "reason": rejected[r["id"]]}
            elif r["id"] in cand:
                r["coverage"] = {"rule": "candidate", "reason": cand[r["id"]].get("reason", "")}
                if not r.get("note"):
                    r["note"] = "Связь-кандидат: %s" % cand[r["id"]].get("reason", "")
        if e:
            r["evidence"] = e
            r["status"] = ST_DONE
            r["tests"] = sorted(set(r.get("tests", []) + e))
        r.setdefault("tests_planned", [])
        r.setdefault("evidence", [])
        r.setdefault("tests", [])
        r.setdefault("release", "")
        r.setdefault("note", "")
        return r

    for s in TC.SYSTEM:
        r = dict(s)
        r.setdefault("kind", "system")
        r["verify"] = s.get("verify", "Испытание по ПМИ")
        reqs.append(finish(r))
    for mid, name, st, api, tests, rel in TC.MTG:
        reqs.append(finish(dict(id=mid, module="M16", kind="screen", area="Экраны M16", priority="P1",
                                title=name, tt2="ТТ-2, M16 §12 «Состав экранов», %s" % mid, status=st,
                                api=api, tables=TC.MODULES["M16"]["tables"], tests=tests,
                                verify="E2E (интерфейс) + API-испытание", release=rel)))
    for did, name in TC.DASH:
        reqs.append(finish(dict(id=did, module="M17", kind="screen", area="Экраны M17", priority="P1",
                                title=name, tt2="ТТ-2, M17 §24 «Состав экранов», %s" % did,
                                status="Не реализовано", api=[], tables=["settings"], tests=[],
                                verify="E2E (интерфейс) + API-испытание", release="v1.27.0")))
    for c in crit:
        mod = c["module"]
        mm = TC.MODULES.get(mod, {})
        reqs.append(finish(dict(id=c["id"], module=mod, kind="criteria", area="Критерии приёмки",
                                priority=priority_of(c), title=c["check"], tt2=c["section"],
                                expect=c["expect"], src_line=c["line"], form=c["form"],
                                status=ST_OPEN, api=mm.get("api", [])[:6], tables=mm.get("tables", []),
                                tests=[], view=mm.get("view", ""), verify=method_of(c))))
    reqs.sort(key=lambda r: (r["module"], r["id"]))
    defects = []
    for d in TC.DEFECTS:
        d = dict(d)
        e = ev.get(d["id"], [])
        d["evidence"] = e
        d["status"] = "Закрыт" if e else "Открыт"
        defects.append(d)
    stats = {}
    for r in reqs:
        s = stats.setdefault(r["module"], dict(total=0, done=0, partial=0, open=0, defect=0, absent=0))
        s["total"] += 1
        key = {ST_DONE: "done", "Частично": "partial", ST_OPEN: "open",
               "Дефект": "defect", "Не реализовано": "absent"}[r["status"]]
        s[key] += 1
    reg = dict(app="СУП-ИП", version=version, schema=1,
               baseline=dict(commit=commit, source="uploads/ТТ-2.docx", criteria=len(crit)),
               modules=TC.MODULES, requirements=reqs, defects=defects,
               stages=TC.STAGES,
               acceptance=[dict(id=a, object=b, criterion=c, method=d, priority=e, release=f,
                                evidence=ev.get(a, []), status=(ST_DONE if ev.get(a) else "Открыт"))
                           for a, b, c, d, e, f in TC.ACCEPT],
               tasks=[dict(id=a, stage=b, title=c, priority=d) for a, b, c, d in TC.TASKS],
               stats=stats,
               coverage=dict(
                   registry="tools/coverage_verified.json",
                   protocol=os.path.basename(ACCEPT),
                   rules=(registry.get("rules") or {}),
                   admitted=len(registry.get("admitted") or {}),
                   rejected=len(registry.get("rejected") or {}),
                   candidates=len(registry.get("candidates") or {}),
                   by_rule=sorted({v.get("rule", "") for v in (registry.get("admitted") or {}).values()})),
               totals=dict(requirements=len(reqs),
                           confirmed=sum(1 for r in reqs if r["status"] == ST_DONE),
                           candidates=sum(1 for r in reqs if (r.get("coverage") or {}).get("rule") == "candidate"),
                           acceptance_done=sum(1 for a in TC.ACCEPT if ev.get(a[0])),
                           defects=len(defects),
                           defects_open=sum(1 for d in defects if d["status"] == "Открыт"),
                           p0_open=sum(1 for d in defects if d["status"] == "Открыт" and d["priority"] == "P0")))
    return reg


def digest(reg):
    payload = json.dumps({"r": [[r["id"], r["status"], r.get("tests", [])] for r in reg["requirements"]],
                          "d": [[d["id"], d["status"]] for d in reg["defects"]],
                          "v": reg["version"]}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def render_matrix(reg):
    t = reg["totals"]
    L = ["# Матрица трассируемости требований ТТ-2 · СУП-ИП %s" % reg["version"], "",
         "<!-- generated by tools/trace_build.py; trace-hash: %s -->" % digest(reg), "",
         "Источник требований: `uploads/ТТ-2.docx` (ред. 3.0 + 3.1 + техпроект M00–M17).",
         "Реестр: `tools/traceability.json`. Проверка: `sup-ip/tests/traceability_test.py`.", "",
         "Каждое требование имеет идентификатор, ссылку на пункт ТТ-2, привязку к модулю, операциям API,",
         "таблицам БД и экрану, метод проверки и статус. Статус «Подтверждено» присваивается только по",
         "реестру допущенных связей `tools/coverage_verified.json`: связь объявлена в имени проверки",
         "(или допущена ревью с причиной) и зелёная в последнем протоколе. Для экранных и системных",
         "требований свидетельством служит метка `TR: <ID>` в наборе `sup-ip/tests/`.", "",
         "## 1. Сводка", "",
         "| Показатель | Значение |", "|---|---|",
         "| Требований в реестре | %d |" % t["requirements"],
         "| Подтверждено испытаниями | %d (%.1f %%) |" % (t["confirmed"], 100.0 * t["confirmed"] / max(1, t["requirements"])),
         "| Критериев приёмки из ТТ-2 | %d |" % reg["baseline"]["criteria"],
         "| Допущено связей реестром | %d |" % (reg.get("coverage") or {}).get("admitted", 0),
         "| Связей-кандидатов к разбору | %d |" % (reg.get("coverage") or {}).get("candidates", 0),
         "| Дефектов открыто | %d (P0: %d) |" % (t["defects_open"], t["p0_open"]),
         "| Baseline commit | `%s` |" % reg["baseline"]["commit"][:12], "",
         "## 2. Покрытие по модулям", "",
         "| Модуль | Наименование | Требований | Подтверждено | Частично | Не подтверждено | Дефект | Не реализовано |",
         "|---|---|---:|---:|---:|---:|---:|---:|"]
    for mid in sorted(reg["stats"]):
        s = reg["stats"][mid]
        name = TC.MODULES.get(mid, {}).get("name", {"SYS": "Системные требования", "VIS": "Визуальный интерфейс"}.get(mid, mid))
        L.append("| %s | %s | %d | %d | %d | %d | %d | %d |" %
                 (mid, name, s["total"], s["done"], s["partial"], s["open"], s["defect"], s["absent"]))
    L += ["", "## 3. Привязка модулей к реализации", "",
          "| Модуль | Экран (Views) | Операции API | Таблицы БД | Наборы испытаний |", "|---|---|---|---|---|"]
    for mid, m in TC.MODULES.items():
        L.append("| %s %s | `Views.%s` | %s | %s | %s |" %
                 (mid, m["name"], m["view"], ", ".join("`%s`" % a for a in m["api"][:6]) or "—",
                  ", ".join("`%s`" % x for x in m["tables"]) or "—",
                  ", ".join(m["tests"]) or "—"))
    L += ["", "## 4. Системные требования плана завершения", "",
          "| ID | Область | Требование | Основание ТТ-2 | Приоритет | Статус | Выпуск |", "|---|---|---|---|---|---|---|"]
    for r in reg["requirements"]:
        if r.get("kind") == "system":
            L.append("| %s | %s | %s | %s | %s | %s | %s |" %
                     (r["id"], r["area"], r["title"], r["tt2"], r["priority"], r["status"], r.get("release", "")))
    L += ["", "## 5. Экранные требования M16 и M17", "",
          "| ID | Экран | Статус | Операции API | Испытания | Выпуск |", "|---|---|---|---|---|---|"]
    for r in reg["requirements"]:
        if r.get("kind") == "screen":
            L.append("| %s | %s | %s | %s | %s | %s |" %
                     (r["id"], r["title"], r["status"], ", ".join("`%s`" % a for a in r["api"]) or "—",
                      ", ".join(r["tests"]) or "—", r.get("release", "")))
    L += ["", "## 6. Критерии приёмки ТТ-2 по модулям", "",
          "Полный перечень извлечён из документа автоматически; `строка` — позиция в текстовой выгрузке ТТ-2.", ""]
    for mid in sorted(reg["stats"]):
        rows = [r for r in reg["requirements"] if r["module"] == mid and r.get("kind") == "criteria"]
        if not rows:
            continue
        name = TC.MODULES.get(mid, {}).get("name", {"SYS": "Системные испытания", "VIS": "Визуальный интерфейс"}.get(mid, mid))
        L += ["### %s · %s (%d)" % (mid, name, len(rows)), "",
              "| ID | Проверка | Ожидаемый результат | Метод | Приоритет | Статус | Связь | Свидетельство |",
              "|---|---|---|---|---|---|---|---|"]
        for r in rows:
            cov = (r.get("coverage") or {}).get("rule") or "—"
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" %
                     (r["id"], r["title"].replace("|", "/"), (r.get("expect") or "").replace("|", "/"),
                      r["verify"], r["priority"], r["status"], cov,
                      ", ".join(r["evidence"]) or "—"))
        L.append("")
    return "\n".join(L) + "\n"


def render_defects(reg):
    L = ["# Реестр дефектов и технического долга · СУП-ИП %s" % reg["version"], "",
         "<!-- generated by tools/trace_build.py; trace-hash: %s -->" % digest(reg), "",
         "Дефекты аудита ТТ-2 перепроверены на baseline `%s`. Привязка дана к фрагментам исходного кода;" % reg["baseline"]["commit"][:12],
         "наличие фрагмента проверяется набором `sup-ip/tests/traceability_test.py`.", "",
         "Дефект считается закрытым только при наличии метки `FIX: BUG-xxx` в наборе испытаний,",
         "подтверждающей критерий закрытия.", "",
         "| ID | Приоритет | Компонент | Описание | Статус | Выпуск | Испытание |",
         "|---|---|---|---|---|---|---|"]
    for d in reg["defects"]:
        L.append("| %s | %s | %s | %s | %s | %s | %s |" %
                 (d["id"], d["priority"], d["component"], d["title"], d["status"], d["release"], d["test"]))
    L += ["", "## Подробно", ""]
    for d in reg["defects"]:
        L += ["### %s · %s · %s" % (d["id"], d["priority"], d["component"]), "",
              "**Наблюдение.** %s" % d["title"], "",
              "**Привязка к исходникам:**", ""]
        for f, a in d["where"]:
            L.append("* `%s` — `%s`" % (f, a))
        L += ["", "**Исправление.** %s" % d["fix"], "",
              "**Критерий закрытия.** %s" % d["closure"], "",
              "**Испытание:** `%s` · **Выпуск:** %s · **Статус:** %s%s" %
              (d["test"], d["release"], d["status"],
               (" · свидетельство: " + ", ".join(d["evidence"])) if d["evidence"] else ""), ""]
    return "\n".join(L) + "\n"


def render_plan(reg):
    t = reg["totals"]
    L = ["# План завершения СУП-ИП 3.0 · дорожная карта генерации · ред. %s" % reg["version"], "",
         "<!-- generated by tools/trace_build.py; trace-hash: %s -->" % digest(reg), "",
         "Основание: ТТ-2.docx (ред. 3.0 + 3.1 + техпроект M00–M17), аудит ТТ-2 и план завершения",
         "«SUP_IP_3_0_Plan_zaversheniya_i_priemki» (листы «Матрица требований», «Реестр дефектов»,",
         "«Дорожная карта», «План работ», «Приёмка»).", "",
         "Принцип завершения: существующий модульный монолит сохраняется, наращивание интерфейсов",
         "приостановлено до закрытия дефектов P0. Каждый этап выпускается отдельной версией с README,",
         "наборами испытаний и записью в CHANGELOG.", "",
         "## 1. Baseline", "",
         "| Поле | Значение |", "|---|---|",
         "| Версия на момент фиксации | %s |" % reg["version"],
         "| Commit | `%s` |" % reg["baseline"]["commit"],
         "| Источник требований | `uploads/ТТ-2.docx` |",
         "| Требований в реестре | %d |" % t["requirements"],
         "| Подтверждено испытаниями | %d |" % t["confirmed"],
         "| Дефектов открыто | %d, из них P0: %d |" % (t["defects_open"], t["p0_open"]), "",
         "## 2. Этапы и выпуски", "",
         "| № | Этап | Выпуск | Приоритет | Критерий завершения |", "|---|---|---|---|---|"]
    for s in reg["stages"]:
        L.append("| %d | %s | %s | %s | %s |" % (s["n"], s["name"], s["release"], s["priority"], s["done"]))
    L += ["", "## 3. Состав этапов", ""]
    for s in reg["stages"]:
        L += ["### Этап %d · %s → %s" % (s["n"], s["name"], s["release"]), "",
              "**Работы.** %s" % s["works"], "",
              "**Результат.** %s" % s["result"], "",
              "**Критерий завершения.** %s" % s["done"], "",
              "**Задачи:** %s%s" % (", ".join(s["tasks"]),
                                    (" · **дефекты:** " + ", ".join(s["defects"])) if s.get("defects") else ""), ""]
    L += ["## 4. Приёмочные критерии", "",
          "| ID | Объект | Критерий | Метод | Приоритет | Выпуск | Статус |", "|---|---|---|---|---|---|---|"]
    for a in reg["acceptance"]:
        L.append("| %s | %s | %s | %s | %s | %s | %s |" %
                 (a["id"], a["object"], a["criterion"], a["method"], a["priority"], a["release"],
                  a["status"] + ((" (" + ", ".join(a["evidence"]) + ")") if a["evidence"] else "")))
    L += ["", "## 5. План работ", "", "| ID | Этап | Работа | Приоритет |", "|---|---|---|---|"]
    for k in reg["tasks"]:
        L.append("| %s | %d | %s | %s |" % (k["id"], k["stage"], k["title"], k["priority"]))
    L += ["", "## 6. Правило приёмки", "",
          "Обязательный объём не принимается при незакрытых дефектах P0/P1. Для каждого требования",
          "необходимы: реализация, испытание, результат и протокол. Статус «Подтверждено» в матрице",
          "присваивается по реестру допущенных связей: имя проверки объявляет ID требования и проверка",
          "зелёная в последнем протоколе либо связь допущена решением ревью; заявление в README",
          "свидетельством не считается.", "",
          "Численные пороги (ТТ-2 §9.1): открытие типовой страницы, карточки проекта и задачи — до 2 с;",
          "поиск — до 3 с; сохранение объекта — до 2 с; стандартный отчёт — до 10 с; канбан — до 3 с;",
          "гант типового проекта — до 5 с. Профиль: до 10 одновременных пользователей, 100 проектов,",
          "10 000 задач, 100 ГБ файлового хранилища. RPO ≤ 24 ч, RTO ≤ 4 ч (§8.4).", ""]
    return "\n".join(L) + "\n"


def _server_version():
    """Версия берётся из программы, а не из константы: заголовки документов не отстают
    от релиза (до этого реестр и матрица оставались на версии этапа 0)."""
    try:
        path = os.path.join(ROOT, "sup-ip", "server.py")
        with open(path, encoding="utf-8") as f:
            return re.search(r'^VERSION\s*=\s*"([^"]+)"', f.read(), re.M).group(1)
    except Exception:
        return "0.0.0"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=_server_version())
    ap.add_argument("--commit", default=None)
    ap.add_argument("--out", default=DOCS)
    a = ap.parse_args()
    reg = build(a.version, a.commit or git_commit())
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=1)
    os.makedirs(a.out, exist_ok=True)
    for name, text in (("МАТРИЦА-ТРЕБОВАНИЙ-ТТ-2.md", render_matrix(reg)),
                       ("РЕЕСТР-ДЕФЕКТОВ.md", render_defects(reg)),
                       ("ПЛАН-ЗАВЕРШЕНИЯ-СУП-ИП-3.0.md", render_plan(reg))):
        with open(os.path.join(a.out, name), "w", encoding="utf-8") as f:
            f.write(text)
    t = reg["totals"]
    print("Реестр трассируемости: %d требований, подтверждено %d (%.1f %%), кандидатов %d" %
          (t["requirements"], t["confirmed"], 100.0 * t["confirmed"] / max(1, t["requirements"]),
           t.get("candidates", 0)))
    print("Дефектов: %d, открыто %d (P0: %d)" % (t["defects"], t["defects_open"], t["p0_open"]))
    print("Документы: %s" % ", ".join(os.listdir(a.out)))


if __name__ == "__main__":
    main()
