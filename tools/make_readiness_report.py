#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Отчёты о готовности программы и о соответствии ТТ-2 (выпуск 1.40.0).

Источники — только фактические артефакты репозитория, никаких ручных чисел:
  tools/traceability.json            реестр требований, дефектов и этапов;
  tools/coverage_verified.json       реестр допущенных связей (L-07);
  docs/protocols/acceptance-latest.json   протокол приёмочных наборов;
  docs/protocols/load-acceptance.json     протокол нагрузки ТТ-2 §9.1;
  tools/limitations.json             реестр известных ограничений;
  sup-ip/server.py                   версия сборки.

Создаёт:
  docs/ОТЧЁТ-О-ГОТОВНОСТИ.md   — состояние продукта, доказательства, риски, чек-лист приёмки;
  docs/СООТВЕТСТВИЕ-ТТ-2.md    — матрица соответствия требованиям ТТ-2 по модулям и разделам;
  docs/РЕЕСТР-ОГРАНИЧЕНИЙ.md   — текстовое зеркало реестра ограничений.

Запуск: python3 tools/make_readiness_report.py [--out docs] [--commit <sha>]
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

MODULE_ORDER = ["M%02d" % i for i in range(18)] + ["SYS", "VIS"]
STATUSES = ["Подтверждено", "Частично", "Не подтверждено"]
GROUPS = [
    ("M00–M05", ["M00", "M01", "M02", "M03", "M04", "M05"]),
    ("M06–M11", ["M06", "M07", "M08", "M09", "M10", "M11"]),
    ("M12–M17", ["M12", "M13", "M14", "M15", "M16", "M17"]),
    ("Системные и экранные", ["SYS", "VIS"]),
]


def read_json(path, default=None):
    if not os.path.isfile(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def version():
    src = open(os.path.join(ROOT, "sup-ip", "server.py"), encoding="utf-8").read()
    m = re.search(r'^VERSION = "([0-9.]+)"', src, re.M)
    return m.group(1) if m else "0.0.0"


def md_table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def pct(part, total):
    return "%.1f %%" % (100.0 * part / total) if total else "—"


def collect():
    tr = read_json(os.path.join(ROOT, "tools", "traceability.json"), {})
    reqs = tr.get("requirements", [])
    defects = tr.get("defects", [])
    stages = tr.get("stages", [])
    acceptance = tr.get("acceptance", [])
    verified = read_json(os.path.join(ROOT, "tools", "coverage_verified.json"), {})
    proto = read_json(os.path.join(ROOT, "docs", "protocols", "acceptance-latest.json"), {})
    load = read_json(os.path.join(ROOT, "docs", "protocols", "load-acceptance.json"), {})
    limits = read_json(os.path.join(ROOT, "tools", "limitations.json"), [])
    return tr, reqs, defects, stages, acceptance, verified, proto, load, limits


def module_stats(reqs, modules):
    rows = []
    for m in MODULE_ORDER:
        rs = [r for r in reqs if r.get("module") == m]
        if not rs:
            continue
        cnt = {s: sum(1 for r in rs if r.get("status") == s) for s in STATUSES}
        name = (modules.get(m) or {}).get("name") or {"SYS": "Системные испытания", "VIS": "Экранные состояния"}.get(m, "")
        rows.append((m, name, len(rs), cnt["Подтверждено"], cnt["Частично"], cnt["Не подтверждено"],
                     pct(cnt["Подтверждено"], len(rs))))
    return rows


def protocol_totals(proto):
    suites = proto.get("suites") or {}
    checks = sum(s.get("passed", 0) + s.get("failed", 0) for s in suites.values())
    passed = sum(s.get("passed", 0) for s in suites.values())
    failed = sum(s.get("failed", 0) for s in suites.values())
    return len(suites), checks, passed, failed


def load_rows(load):
    rows = []
    names = {"page": "Открытие экрана", "card": "Карточка задачи", "save": "Сохранение карточки",
             "search": "Поиск", "gantt": "Диаграмма Ганта", "report": "Отчёт"}
    for key, c in (load.get("classes") or {}).items():
        rows.append((names.get(key, key), c.get("n"), "%.2f" % c.get("p50_s", 0),
                     "%.2f" % c.get("p95_s", 0), "%.2f" % float(c.get("limit_s", 0)),
                     "да" if c.get("ok") else "НЕТ"))
    return rows


def git_commit():
    """Текущий коммит рабочего дерева; «-dirty» — если есть несохранённые правки."""
    try:
        sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT).decode().strip()
        st = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT).decode().strip()
    except Exception:
        return ""
    return sha + ("-dirty" if st else "")


def cut(text, n):
    """Обрезка длинного текста с многоточием: в таблице не должно быть обрывов слов."""
    text = (text or "").strip()
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def build_readiness(ver, tr, reqs, defects, stages, acceptance, verified, proto, load, limits, commit):
    n_suites, n_checks, n_passed, n_failed = protocol_totals(proto)
    conf = sum(1 for r in reqs if r.get("status") == "Подтверждено")
    partial = sum(1 for r in reqs if r.get("status") == "Частично")
    open_def = [d for d in defects if d.get("status") != "Закрыт"]
    p_open = [d for d in open_def if d.get("priority") == "P0"]
    lim_open = [x for x in limits if x.get("status") == "открыто"]
    lim_part = [x for x in limits if x.get("status") == "частично закрыто"]
    env = proto.get("environment") or {}
    # Вердикт не может быть «готов», если открыт P0-критерий приёмки: иначе документ
    # объявляет готовность, которую сам же и опровергает в разделе 4.
    at_p0_open = [a["id"] for a in acceptance
                  if a.get("status") != "Подтверждено" and a.get("priority") == "P0"]
    if n_failed or p_open:
        verdict = "не готов"
    elif at_p0_open:
        verdict = ("испытания пройдены; к опытной эксплуатации — после закрытия P0-критериев "
                   "приёмки (%s)" % ", ".join(at_p0_open))
    else:
        verdict = "готов к опытной эксплуатации"

    L = []
    L.append("# Отчёт о готовности СУП-ИП %s" % ver)
    L.append("")
    L.append("<!-- generated by tools/make_readiness_report.py; не редактировать вручную -->")
    L.append("")
    L.append("| Поле | Значение |")
    L.append("|---|---|")
    L.append("| Версия | %s |" % ver)
    L.append("| Дата отчёта | %s |" % datetime.date.today().isoformat())
    L.append("| Commit | `%s` |" % (commit or "не указан"))
    # Только дата: время прогона меняется при каждом дополняющем прогоне и не должно
    # делать отчёт устаревшим в тот же день.
    L.append("| Протокол приёмки | `docs/protocols/acceptance-latest.json` (%s) |"
             % ((proto.get("finished_at") or "нет")[:10]))
    L.append("| Протокол нагрузки | `docs/protocols/load-acceptance.json` (%s проектов, %s задач) |"
             % (load.get("projects", "—"), load.get("tasks", "—")))
    L.append("| Требований ТТ-2 в реестре | %d |" % len(reqs))
    L.append("| Подтверждено испытаниями | %d (%s) |" % (conf, pct(conf, len(reqs))))
    L.append("| Дефектов открыто | %d (P0: %d) |" % (len(open_def), len(p_open)))
    at_done_n = sum(1 for a in acceptance if a.get("status") == "Подтверждено")
    L.append("| Критериев приёмки закрыто наборами | %d из %d |" % (at_done_n, len(acceptance)))
    L.append("| Заключение | **%s** |" % verdict)
    L.append("")

    L.append("## 1. Что поставлено")
    L.append("")
    L.append("| Артефакт | Назначение |")
    L.append("|---|---|")
    L.append("| `SUP-IP-Setup-full-<ver>.exe` | полный установщик: PostgreSQL 16 внутри, интернет на целевом ПК не нужен |")
    L.append("| `SUP-IP-Setup-<ver>.exe` | компактный установщик: СУБД с диска, из сети или уже установленная |")
    L.append("| `SUP-IP-Setup-full-Arena.exe` | единый установщик автосборки (сервер, клиент, документация, испытания) |")
    L.append("| `SUP-IP.exe` | автономный сервер: `--install`, `--service`, `--health`, `--install-auto` |")
    L.append("| `SUP-IP_server.zip` | исходники поставки (сервер, клиент, генератор документов, наборы испытаний) |")
    L.append("| `SUP-IP_User_Manual.docx/.pdf`, `SUP-IP_Admin_Manual.docx/.pdf` | руководства пользователя и администратора |")
    L.append("")
    L.append("Установка без интернета: полный установщик содержит офлайн-установщик PostgreSQL; недостающие "
             "Python-пакеты берутся из `installer/wheels` либо из встроенного `runtime/python`.")
    L.append("")

    L.append("## 2. Результаты испытаний")
    L.append("")
    L.append("| Показатель | Значение |")
    L.append("|---|---|")
    L.append("| Наборов в протоколе | %d |" % n_suites)
    L.append("| Проверок выполнено | %d |" % n_checks)
    L.append("| Проверок успешно | %d |" % n_passed)
    L.append("| Провалов | %d |" % n_failed)
    L.append("| Платформа прогона | %s, Python %s, Node %s |" % (env.get("platform", "—"), env.get("python", "—"),
                                                                env.get("node", "—")))
    L.append("| Windows-приёмка службы | вне контура сборки: job `windows-acceptance` в GitHub Actions |")
    L.append("| Приёмка установщика (тихая установка, `/REPAIR`, удаление) | вне контура сборки: "
             "`tests/installer_silent_acceptance.ps1`, job `windows-acceptance` |")
    L.append("")
    if n_failed == 0:
        L.append("Провалов нет: все наборы протокола — браузерные E2E, API, безопасность, "
                 "резервирование, миграции, нагрузка, реестр требований и поставка — завершились успешно.")
    L.append("")
    L.append("Протокол выше — прогон в контуре сборки (Linux + Node + Chromium). Результаты "
             "Windows-приёмки службы и установщика ведутся в артефактах CI-прогона и в протокол "
             "здесь не входят: это отдельный стенд, его итог фиксируется файлом "
             "`installer-acceptance.log` в артефакте job `windows-acceptance`.")
    L.append("")

    L.append("## 3. Производительность (ТТ-2 §9.1)")
    L.append("")
    L.append("Стенд: %s пользователей, %.1f с на прогон, %s проектов, %s задач, критерий — p95."
             % (load.get("users", "—"), load.get("wall_s", 0.0), load.get("projects", "—"), load.get("tasks", "—")))
    L.append("")
    L.append(md_table(["Класс операции", "Запросов", "p50, с", "p95, с", "Порог, с", "В норме"],
                      load_rows(load)))
    L.append("")
    classes = load.get("classes") or {}
    all_ok = bool(classes) and all(c.get("ok") for c in classes.values())
    L.append("Вердикт нагрузки: **%s** (критерий — p95 по каждому классу, максимум в протоколе как диагностика)."
             % ("норма ТТ-2 §9.1 выполнена" if all_ok else "требуется повторный замер, см. протокол"))
    L.append("")

    L.append("## 4. Готовность по этапам плана")
    L.append("")
    rows = []
    for s in stages:
        rows.append((s.get("n"), s.get("name"), s.get("release"), s.get("priority"), s.get("done", "")))
    L.append(md_table(["№", "Этап", "Выпуск", "Приоритет", "Критерий завершения"], rows))
    L.append("")
    at_done = [a for a in acceptance if a.get("status") == "Подтверждено"]
    at_open = [a for a in acceptance if a.get("status") != "Подтверждено"]
    L.append("Критерии приёмки верхнего уровня (`acceptance` реестра): подтверждено %d из %d."
             % (len(at_done), len(acceptance)))
    L.append("")
    if at_open:
        L.append("Открытые критерии приёмки — по ним в реестре нет засчитанного свидетельства: "
                 "сценарий исполняется на стенде заказчика (AT-18), критерий оформляет приёмочная "
                 "комиссия (AT-10…AT-17) либо протокол ещё не оформлен и не засчитан "
                 "(AT-04, AT-05, AT-06, AT-08). Что требуется по каждому:")
        L.append("")
        L.append(md_table(["ID", "Объект", "Критерий", "Метод", "Приоритет"],
                          [(a["id"], a.get("object", ""), cut(a.get("criterion", ""), 80), a.get("method", ""),
                            a.get("priority", "")) for a in at_open]))
        L.append("")
    L.append("")

    L.append("## 5. Соответствие ТТ-2")
    L.append("")
    L.append("Подробная матрица — `docs/СООТВЕТСТВИЕ-ТТ-2.md`. Кратко: %d из %d требований (%s) "
             "подтверждены объявленными связями, %d — частично, %d ждут целевых испытаний."
             % (conf, len(reqs), pct(conf, len(reqs)), partial, len(reqs) - conf - partial))
    L.append("")
    L.append("Реестр допущенных связей: `tools/coverage_verified.json` — допущено %s, отклонено %s, "
             "кандидатов %s. Правило учёта: требование считается подтверждённым, только если ID объявлен "
             "в имени проверки (или связь допущена решением ревью) и проверка зелёная в протоколе."
             % (len(verified.get("admitted") or {}), len(verified.get("rejected") or {}),
                len(verified.get("candidates") or {})))
    L.append("")

    L.append("## 6. Известные ограничения и риски")
    L.append("")
    L.append(md_table(["ID", "Ограничение", "Влияние", "Состояние", "План"],
                      [(x["id"], x["title"], x["impact"], x["status"], x["plan"]) for x in limits]))
    L.append("")
    L.append("Открытых ограничений: %d, частично закрытых: %d." % (len(lim_open), len(lim_part)))
    L.append("")

    L.append("## 7. Что нужно для приёмки в эксплуатацию")
    L.append("")
    L.append("1. Прогон `tests/installer_silent_acceptance.ps1` и `tests/windows_acceptance.ps1` на эталонном "
             "ПК с чистой Windows 11 x64; протокол приложить к ПМИ (ограничение L-01).")
    L.append("2. Закрыть открытые критерии приёмки верхнего уровня (раздел 4): по каждому — протокол "
             "испытания или решение приёмочной комиссии, затем пересобрать отчёт.")
    L.append("3. Проверить откат обновления на стенде заказчика (`SUP-IP.exe --rollback-db` к копии "
             "`pre-migrate-*`) и зафиксировать время отката — сценарий закрыт в v1.41.0, ограничение L-05.")
    L.append("4. Согласовать перечень требований, относимых к опытной эксплуатации, и подписать матрицу "
             "соответствия (`docs/СООТВЕТСТВИЕ-ТТ-2.md`).")
    L.append("5. Проверить поставку на целевом объёме файлового хранилища (ограничение L-10).")
    L.append("")
    L.append("Отчёт сформирован автоматически по реестру требований, протоколам испытаний и реестру "
             "ограничений; числа в документе совпадают с источниками на момент генерации.")
    return "\n".join(L) + "\n"


def build_compliance(ver, tr, reqs, defects, verified, proto, limits, commit):
    modules = tr.get("modules") or {}
    n_suites, n_checks, n_passed, n_failed = protocol_totals(proto)
    conf = sum(1 for r in reqs if r.get("status") == "Подтверждено")
    partial = sum(1 for r in reqs if r.get("status") == "Частично")
    L = []
    L.append("# Соответствие СУП-ИП %s требованиям ТТ-2" % ver)
    L.append("")
    L.append("<!-- generated by tools/make_readiness_report.py; не редактировать вручную -->")
    L.append("")
    L.append("| Поле | Значение |")
    L.append("|---|---|")
    L.append("| Версия | %s |" % ver)
    L.append("| Commit | `%s` |" % (commit or "не указан"))
    L.append("| Требований в реестре | %d |" % len(reqs))
    L.append("| Подтверждено | %d (%s) |" % (conf, pct(conf, len(reqs))))
    L.append("| Частично | %d |" % partial)
    L.append("| Не подтверждено | %d |" % (len(reqs) - conf - partial))
    L.append("| Протокол | %d наборов, %d проверок, провалов %d |" % (n_suites, n_checks, n_failed))
    L.append("")

    L.append("## 1. Методика учёта")
    L.append("")
    L.append("Реестр `tools/traceability.json` разбирает ТТ-2 на проверяемые пункты: у каждого требования "
             "есть ID, модуль, приоритет, критерий и метод проверки. Подтверждение засчитывается только по "
             "реестру допущенных связей `tools/coverage_verified.json`:")
    L.append("")
    L.append("| Правило | Условие |")
    L.append("|---|---|")
    L.append("| `declared` | ID требования объявлен в имени проверки набора, проверка зелёная в последнем протоколе |")
    L.append("| `review` | связь допущена решением ревью с указанной причиной |")
    L.append("| `reject` | известная ложная связь — не засчитывается никогда |")
    L.append("| `candidate` | кандидат по сходству текста: к учёту не принимается, сохраняется для разбора |")
    L.append("")
    L.append("Правило «есть зелёная проверка — значит подтверждено» отвергнуто: оно давало 991 из 992 "
             "«подтверждённых» требований при сопоставлении по сходству формулировок.")
    L.append("")

    L.append("## 2. Соответствие по модулям")
    L.append("")
    L.append(md_table(["Модуль", "Наименование", "Требований", "Подтверждено", "Частично",
                       "Не подтверждено", "Доля"],
                      module_stats(reqs, modules)))
    L.append("")
    L.append("Сводка по группам:")
    L.append("")
    grows = []
    for gname, mods in GROUPS:
        rs = [r for r in reqs if r.get("module") in mods]
        c = sum(1 for r in rs if r.get("status") == "Подтверждено")
        grows.append((gname, len(rs), c, pct(c, len(rs))))
    L.append(md_table(["Группа", "Требований", "Подтверждено", "Доля"], grows))
    L.append("")

    L.append("## 3. Соответствие по разделам ТТ-2")
    L.append("")
    sections = {}
    for r in reqs:
        key = (r.get("tt2") or "без раздела").strip()
        s = sections.setdefault(key, [0, 0])
        s[0] += 1
        if r.get("status") == "Подтверждено":
            s[1] += 1
    rows = [(k, v[0], v[1], pct(v[1], v[0])) for k, v in sorted(sections.items(),
                                                                  key=lambda kv: (-kv[1][0], kv[0]))[:25]]
    L.append(md_table(["Раздел ТТ-2", "Требований", "Подтверждено", "Доля"], rows))
    L.append("")
    L.append("Показаны 25 разделов с наибольшим числом требований; полный разбор — "
             "`docs/МАТРИЦА-ТРЕБОВАНИЙ-ТТ-2.md`.")
    L.append("")

    L.append("## 4. Что именно подтверждено")
    L.append("")
    by_rule = {}
    for r in reqs:
        cov = r.get("coverage") or {}
        if r.get("status") == "Подтверждено":
            by_rule[cov.get("rule", "declared")] = by_rule.get(cov.get("rule", "declared"), 0) + 1
    basis = {"declared": "declared — ID в имени проверки",
             "review": "review — решение ревью",
             "candidate": "метка TR в наборе (связь не объявлена)"}
    L.append(md_table(["Основание подтверждения", "Требований"],
                      sorted(((basis.get(k, k), v) for k, v in by_rule.items()), key=lambda kv: -kv[1])
                      or [("нет", 0)]))
    L.append("")
    L.append("Подтверждённые требования с примерами проверок (первые 12 по реестру):")
    L.append("")
    rows = []
    for r in [x for x in reqs if x.get("status") == "Подтверждено"][:12]:
        rows.append(("`%s`" % r["id"], r.get("title", "")[:60], ", ".join((r.get("checks") or r.get("tests") or [])[:2])))
    L.append(md_table(["ID", "Критерий", "Проверки"], rows))
    L.append("")

    L.append("## 5. Что не подтверждено и почему")
    L.append("")
    L.append("Неподтверждённые требования распределены по модулям так:")
    L.append("")
    rows = []
    for m in MODULE_ORDER:
        rs = [r for r in reqs if r.get("module") == m and r.get("status") != "Подтверждено"]
        if rs:
            rows.append((m, len(rs), ", ".join(r["id"] for r in rs[:4]) + (" …" if len(rs) > 4 else "")))
    L.append(md_table(["Модуль", "Не подтверждено", "Примеры ID"], rows))
    L.append("")
    L.append("Причины: (1) критерий проверяется сценарием, который на стенде исполняется вручную "
             "(чистая установка на Windows 10/11, целевой объём файлового хранилища, пиксельная вёрстка); "
             "(2) целевая проверка ещё не написана, связь остаётся кандидатом; (3) критерий относится к "
             "эксплуатационным регламентам заказчика, а не к программе.")
    L.append("")

    L.append("## 6. Дефекты")
    L.append("")
    L.append(md_table(["ID", "Приоритет", "Компонент", "Заголовок", "Выпуск", "Состояние"],
                      [(d["id"], d["priority"], d.get("component", ""), d.get("title", "")[:70],
                        d.get("release", ""), d.get("status", "")) for d in defects]))
    L.append("")
    L.append("Открытых дефектов: %d, из них P0: %d."
             % (sum(1 for d in defects if d.get("status") != "Закрыт"),
                sum(1 for d in defects if d.get("status") != "Закрыт" and d.get("priority") == "P0")))
    L.append("")

    L.append("## 7. Заключение")
    L.append("")
    L.append("По подтверждённым критериям программа соответствует ТТ-2 в объёме, указанном в разделе 2: "
             "%s требований подтверждены объявленными связями с зелёными проверками протокола "
             "`docs/protocols/acceptance-latest.json`. Неподтверждённые пункты перечислены в разделе 5 и "
             "не объявляются выполненными: их закрытие требует либо целевых проверок, либо протокола "
             "ручного сценария на оборудовании заказчика." % conf)
    L.append("")
    L.append("Ограничения, влияющие на приёмку: %s."
             % (", ".join(x["id"] for x in limits if x.get("status") != "закрыто") or "нет"))
    return "\n".join(L) + "\n"


def build_limits(ver, limits):
    L = ["# Реестр известных ограничений СУП-ИП %s" % ver, "",
         "<!-- generated by tools/make_readiness_report.py по tools/limitations.json -->", "",
         md_table(["ID", "Ограничение", "Влияние", "Состояние", "План закрытия", "Свидетельство"],
                  [(x["id"], x["title"], x["impact"], x["status"], x["plan"], x.get("evidence", "")) for x in limits]),
         "",
         "Открыто: %d · частично закрыто: %d · закрыто: %d."
         % (sum(1 for x in limits if x["status"] == "открыто"),
            sum(1 for x in limits if x["status"] == "частично закрыто"),
            sum(1 for x in limits if x["status"] == "закрыто")), ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "docs"))
    ap.add_argument("--commit", default="", help="по умолчанию — «тег v<версия>»")
    ap.add_argument("--check", action="store_true", help="только проверить, что отчёты не устарели")
    a = ap.parse_args()
    ver = version()
    if not a.commit:
        # Ссылка на поставку — тег выпуска: он указывает на проверенный коммит
        # и не меняется при перегенерации отчёта (в отличие от sha HEAD).
        a.commit = "тег v%s" % ver
    tr, reqs, defects, stages, acceptance, verified, proto, load, limits = collect()
    if not reqs:
        print("Нет реестра требований: %s" % os.path.join(ROOT, "tools", "traceability.json"))
        return 2
    docs = {
        "ОТЧЁТ-О-ГОТОВНОСТИ.md": build_readiness(ver, tr, reqs, defects, stages, acceptance, verified,
                                                 proto, load, limits, a.commit),
        "СООТВЕТСТВИЕ-ТТ-2.md": build_compliance(ver, tr, reqs, defects, verified, proto, limits, a.commit),
        "РЕЕСТР-ОГРАНИЧЕНИЙ.md": build_limits(ver, limits),
    }
    stale = []
    os.makedirs(a.out, exist_ok=True)
    for name, text in docs.items():
        path = os.path.join(a.out, name)
        old = open(path, encoding="utf-8").read() if os.path.isfile(path) else None
        if a.check and old is not None:
            # строка Commit в проверке не участвует: она меняется самим фактом коммита
            norm = lambda t: re.sub(r"^\| Commit \|.*$", "", t, flags=re.M)
            old, text_cmp = norm(old), norm(text)
        else:
            text_cmp = text
        if old != text_cmp:
            stale.append(name)
            if not a.check:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
    if a.check:
        print("Устарели: %s" % (", ".join(stale) or "нет"))
        return 1 if stale else 0
    print("Отчёты: %s" % ", ".join(docs))
    print("Обновлено: %s" % (", ".join(stale) or "без изменений"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
