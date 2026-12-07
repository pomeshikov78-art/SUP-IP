#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Реестр допущенных к учёту связей «требование → проверка» (L-07).

Задача реестра — не дать названию проверки в зелёном протоколе автоматически
подтверждать требование ТТ-2. Раньше `trace_build.py` считал требование
подтверждённым, если сопоставленная проверка присутствует в успешном протоколе.
Из-за этого покрытие доходило до 991 из 992, хотя по существу проверки
подтверждали примерно треть критериев (пример аудита: AC-M02-06 «изменение срока»
сопоставлено с проверкой «прогресс >100 отклонён»).

Правила отбора (зашиты в реестр и проверяются traceability_test.py):

  declared   — связь объявлена самим испытанием: имя проверки содержит ID требования
               и проверка зелёная в последнем протоколе приёмки. Это заявление автора
               испытания, а не совпадение по тексту.
  review     — решение ревью по конкретной связи (см. REVIEW ниже): подтверждено или
               отклонено с причиной.
  reject     — известная ложная связь: ID в имени проверки есть, но проверка
               проверяет другое требование.
  candidate  — всё остальное (в том числе связи, подобранные по сходству текста и
               оказавшиеся зелёными): к учёту не принимается. Кандидаты сохраняются,
               чтобы их разбирать отдельными задачами, и не попадают в «Подтверждено».

Правило «зелёная проверка есть → требование подтверждено» больше не действует:
именно оно давало 991 из 992 при фактическом покрытии около трети критериев.

Запуск: python3 tools/coverage_review.py [--write]
Результат: tools/coverage_verified.json и отчёт docs/ОТЧЁТ-ПОКРЫТИЕ-ТРЕБОВАНИЙ.md
"""
import argparse
import collections
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACE = os.path.join(ROOT, "tools", "traceability.json")
COVER = os.path.join(ROOT, "tools", "coverage_map.json")
OUT = os.path.join(ROOT, "tools", "coverage_verified.json")
REPORT = os.path.join(ROOT, "docs", "ОТЧЁТ-ПОКРЫТИЕ-ТРЕБОВАНИЙ.md")
ACCEPT = os.path.join(ROOT, "docs", "protocols", "acceptance-latest.json")

# Ручные решения ревью: «проверка называет требование, но по смыслу — другое».
# 16 связей, где имя проверки содержит ID требования, а совпадения по смыслу нет
# (или оно есть, хотя тексты не пересекаются словами). Разобраны вручную.
REVIEW = {
    "AC-M02-06": ("reject", "проверка «прогресс >100 отклонён» не доказывает изменение срока и запись новой даты в историю"),
    "TP-M02-06": ("reject", "проверка «отрицательный прогресс отклонён» не проверяет загрузку назначенного сотрудника"),
    "AC-M05-04": ("reject", "проверка «capacity вне диапазона отклонена» — это валидация, а не расчёт ёмкости"),
    "AC-M05-14": ("reject", "сохранение параметров ресурса не доказывает пересчёт загрузки при изменении доступности"),
    "TP-M06-13": ("reject", "повторное удаление с 404 не подтверждает подтверждение записи о трудозатратах"),
    "AC-M10-07": ("reject", "отказ при невалидном вводе не доказывает корректное преобразование единиц"),
    "TP-M10-21": ("reject", "удаление расчёта не подтверждает повторный запуск расчёта"),
    "AC-M13-07": ("reject", "сохранение снимка отчёта не доказывает использование выбранной версии шаблона"),
    "AC-M13-09": ("reject", "утверждение отчёта администратором не доказывает формирование табличных блоков"),
    "TP-M13-04": ("reject", "отклонение слишком большого отчёта не подтверждает просмотр карточки шаблона"),
    "TP-M06-05": ("admit", "проверка будущей даты трудозатрат — это и есть проверка даты"),
    "TP-M06-16": ("admit", "запрет самоутверждения трудозатрат — контроль разделения полномочий"),
    "TP-M01-16": ("admit", "прогресс по трудоёмкости — расчёт процента выполнения по выбранной методике"),
    "TP-M04-06": ("admit", "веха на шкале — отображение контрольной точки на диаграмме Ганта"),
    "AC-M12-26": ("admit", "запись операции календаря в M15 — журналирование изменений"),
    "AC-M03-09": ("admit", "наблюдателю недоступно создание на доске — запрет операции без прав"),
}

STOP = set("""после перед через должен должна должно должны быть было были есть для или если когда
также того этого этом этой этим при чем что как все всех весь только более менее между кроме нужно
можно нельзя требуется требуются возможен возможность либо чтобы них свой своя свои своих данный
данная данные значение значений""".split())


def stems(text, n=4):
    """Ключи для сравнения «по смыслу»: первые 4 символа значимых слов."""
    return {w[:n] for w in re.findall(r"[A-Za-zА-Яа-яЁё0-9]{4,}", (text or "").lower()) if w not in STOP}


def norm(s):
    return re.sub(r"\s+", " ", s or "").lower()


def load(path, default=None):
    if not os.path.isfile(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def specs(spec):
    """Все пары (набор, проверки) записи карты покрытия: основная и дополнительные."""
    out = [(spec.get("suite", ""), list(spec.get("checks") or []))]
    for extra in spec.get("also") or []:
        out.append((extra.get("suite", ""), list(extra.get("checks") or [])))
    return out


def latest_passed():
    """Имена проверок, прошедших в последнем протоколе приёмки (только rc=0)."""
    a = load(ACCEPT, {}) or {}
    passed = set()
    for suite in (a.get("suites") or {}).values():
        if suite.get("returncode") not in (0, None):
            continue
        for c in suite.get("checks") or []:
            if c.get("passed"):
                passed.add(c.get("name"))
    return passed


def build():
    trace = load(TRACE, {}) or {}
    reqs = {r["id"]: r for r in trace.get("requirements") or []}
    cmap = load(COVER, {}) or {}
    passed = latest_passed()
    admitted, rejected, candidates = {}, {}, {}
    for rid, spec in sorted(cmap.items()):
        r = reqs.get(rid)
        if not r:
            continue
        parts = [{"suite": suite, "checks": list(cs)} for suite, cs in specs(spec) if cs]
        checks = [c for _, cs in specs(spec) for c in cs]
        green = bool(checks) and all(c in passed for c in checks)
        named = any(norm(rid) in norm(c) for c in checks)
        review = REVIEW.get(rid)
        if review and review[0] == "reject":
            rejected[rid] = review[1]
            continue
        if review and review[0] == "admit":
            admitted[rid] = {"rule": "review", "suite": spec.get("suite", ""),
                             "checks": checks, "parts": parts, "reason": review[1]}
            continue
        if named and green:
            admitted[rid] = {"rule": "declared", "suite": spec.get("suite", ""), "checks": checks,
                             "parts": parts,
                             "reason": "ID требования объявлен в имени проверки, проверка зелёная"}
            continue
        # Кандидат: связь есть, но она не объявлена испытанием или не подтверждена прогоном.
        rt = stems(r.get("title", "") + " " + r.get("expect", ""))
        mismatch = False
        for c in checks:
            if norm(rid) in norm(c):
                mismatch = bool(rt) and not (rt & stems(norm(c).replace(norm(rid), " ")))
                break
        if not checks:
            reason = "сопоставленных проверок нет"
        elif not green:
            reason = "проверки не зелёные в последнем протоколе"
        elif named:
            reason = "ID назван, но смысл проверки расходится — на разбор"
        else:
            reason = "связь не объявлена в имени проверки (подобрана по тексту)"
        candidates[rid] = {"suite": spec.get("suite", ""), "checks": checks, "reason": reason,
                           "suspicious": mismatch}
    return dict(schema=2,
                generated_by="tools/coverage_review.py",
                protocol="docs/protocols/acceptance-latest.json",
                rules={
                    "declared": "ID требования объявлен в имени проверки; проверка зелёная",
                    "review": "решение ревью по связи (см. tools/coverage_review.py, REVIEW)",
                    "reject": "известная ложная связь — к учёту не принимается",
                    "candidate": "связь-кандидат: к учёту не принимается, разбирается отдельно",
                },
                review={k: {"verdict": v[0], "reason": v[1]} for k, v in sorted(REVIEW.items())},
                admitted=admitted, rejected=rejected, candidates=candidates)


def module_counts(reg, trace):
    """Сколько требований каждого вида и модуля допущено к учёту."""
    reqs = {r["id"]: r for r in trace.get("requirements") or []}
    out = collections.defaultdict(lambda: collections.Counter())
    for rid, r in reqs.items():
        key = (r.get("module", ""), r.get("kind", ""))
        out[key]["total"] += 1
        if rid in reg["admitted"]:
            out[key]["admitted"] += 1
        elif rid in reg["rejected"]:
            out[key]["rejected"] += 1
        elif rid in reg["candidates"]:
            out[key]["candidate"] += 1
    return out


def render_report(reg, trace):
    reqs = {r["id"]: r for r in trace.get("requirements") or []}
    cnt = module_counts(reg, trace)
    lines = ["# Отчёт о покрытии требований ТТ-2 (реестр допущенных связей)", "",
             "<!-- generated by tools/coverage_review.py -->", "",
             "Покрытие считается только по **реестру допущенных связей** (`tools/coverage_verified.json`).",
             "Связь попадает в реестр, если её объявило само испытание (ID требования в имени проверки,",
             "проверка зелёная в протоколе `%s`) либо её допускает решение ревью с причиной." % reg["protocol"],
             "Остальные сопоставления — **кандидаты**: они сохраняются, но в подтверждённые не засчитываются.", "",
             "## Сводка", "",
             "| Показатель | Значение |", "|---|---|",
             "| Требований всего | %d |" % len(reqs),
             "| Допущено к учёту | %d |" % len(reg["admitted"]),
             "| Отклонено как ложные связи | %d |" % len(reg["rejected"]),
             "| Кандидатов к разбору | %d |" % len(reg["candidates"]),
             "| Кандидатов с расхождением по смыслу | %d |"
             % sum(1 for v in reg["candidates"].values() if v.get("suspicious")), "",
             "| Допущено по объявлению в проверке | %d |"
             % sum(1 for v in reg["admitted"].values() if v.get("rule") == "declared"),
             "| Допущено по решению ревью | %d |"
             % sum(1 for v in reg["admitted"].values() if v.get("rule") == "review"), ""]
    suspicious = [(rid, v) for rid, v in reg["candidates"].items() if v.get("suspicious")]
    if suspicious:
        lines += ["## Кандидаты, где имя проверки называет требование, а смысл расходится", "",
                  "| Требование | Текст требования | Проверка |", "|---|---|---|"]
        for rid, v in suspicious:
            r = reqs.get(rid, {})
            lines.append("| %s | %s — %s | %s |" % (rid, r.get("title", ""), r.get("expect", ""),
                                                    ", ".join(v["checks"])[:120]))
        lines.append("")
    lines += ["## Покрытие по модулям", "",
              "| Модуль | Требований | Допущено | Отклонено | Кандидатов |", "|---|---|---|---|---|"]
    mods = sorted({m for m, _ in cnt})
    for m in mods:
        t = sum(cnt[(m, k)]["total"] for k in ("criteria", "screen", "system", "visual"))
        a = sum(cnt[(m, k)]["admitted"] for k in ("criteria", "screen", "system", "visual"))
        rj = sum(cnt[(m, k)]["rejected"] for k in ("criteria", "screen", "system", "visual"))
        c = sum(cnt[(m, k)]["candidate"] for k in ("criteria", "screen", "system", "visual"))
        lines.append("| %s | %d | %d | %d | %d |" % (m, t, a, rj, c))
    lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="записать реестр и отчёт")
    a = ap.parse_args()
    trace = load(TRACE, {}) or {}
    reg = build()
    reqs = len(trace.get("requirements") or [])
    print("Реестр допущенных связей: требований %d · допущено %d · отклонено %d · кандидатов %d"
          % (reqs, len(reg["admitted"]), len(reg["rejected"]), len(reg["candidates"])))
    if not a.write:
        print("(пробный расчёт; для записи добавьте --write)")
        return 0
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=1)
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write(render_report(reg, trace))
    print("Записано: tools/coverage_verified.json, docs/ОТЧЁТ-ПОКРЫТИЕ-ТРЕБОВАНИЙ.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
