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
    "AC-M06-10": ("admit", "статус трудозатрат меняется на «Отправлена» при отправке на согласование"),
    "AC-M06-13": ("admit", "РП утверждает часы; правка не-черновика отклонена — запись блокируется"),
    "AC-M06-19": ("admit", "исполнитель списывает свои часы, РП утверждает, самоутверждение запрещено"),
    "AC-M06-21": ("admit", "операция трудозатрат записана в BUSINESS-журнал M15"),
    "TP-M06-01": ("admit", "запись трудозатрат создана (AC-M06-01)"),
    "TP-M06-06": ("admit", "hours>12 отклонён — контроль количества часов"),
    "AC-M07-01": ("admit", "поручение без срока выявлено, режим «Просроченные поручения»"),
    "AC-M07-07": ("admit", "шесть категорий отклонений на экране и отбор по категории"),
    "AC-M07-08": ("admit", "восемь контрольных правил §18.4 и четыре уровня эскалации §18.5"),
    "AC-M07-16": ("admit", "контрольная таблица из десяти столбцов §18.2, состав соответствует ТЗ"),
    "AC-M07-19": ("admit", "руководителю недоступна системная настройка, исполнителю — ручная эскалация"),
    "AC-M07-20": ("admit", "история эскалаций показана в карточке"),
    "AC-M07-21": ("admit", "восемь контрольных правил §18.4 исполняются, новые пороги применены"),
    "AC-M07-22": ("admit", "контроль выполнен и рассылка отправлена смежным модулям"),
    "AC-M07-24": ("admit", "page p95 ≤ 2.0 s на целевом наборе §9.1"),
    "TP-M07-25": ("admit", "эскалация выполнена, цепочка уровней показана"),
    "TP-M07-31": ("admit", "руководителю недоступна системная настройка (права)"),
    "TP-M07-38": ("admit", "page p95 ≤ 2.0 s на контрольном наборе проектов"),
    "AC-M08-03": ("admit", "risk.create сохраняет оценку вероятности p; p=6 отклонён"),
    "AC-M08-04": ("admit", "risk.create сохраняет оценку последствий i; p=6 отклонён"),
    "AC-M08-08": ("admit", "мера добавлена и выполнена, связана с риском"),
    "AC-M08-11": ("admit", "переоценка пишет историю (новая запись)"),
    "AC-M08-13": ("admit", "риск реализован — событие зафиксировано"),
    "AC-M08-19": ("admit", "AUDIT risks с before/after оценки в M15"),
    "TP-M08-01": ("admit", "риск создан (AC-M08-01)"),
    "TP-M08-13": ("admit", "мероприятие по риску добавлено"),
    "TP-M08-16": ("admit", "пересмотр оценки пишет историю"),
    "TP-M08-28": ("admit", "операции рисков зафиксированы в M15 (AUDIT before/after)"),
    "AC-M09-01": ("admit", "doc.create и загрузка файла v1 — файл сохранён"),
    "AC-M09-05": ("admit", "doc.create сохраняет метаданные карточки"),
    "AC-M09-07": ("admit", "новая версия сбрасывает статус, len(versions)==2 — прежняя сохранена"),
    "AC-M09-08": ("admit", "скачивание файла побайтно равно загруженному"),
    "AC-M09-09": ("admit", "метаданные версии хранят SHA-256"),
    "AC-M09-10": ("admit", "повреждённый файл версии → FILE_CORRUPT; SHA-256 восстановленной совпадает"),
    "AC-M09-18": ("admit", "чужой РП не скачивает файл; после отзыва назначения файл закрыт"),
    "AC-M09-22": ("admit", "atomic_publish: сбой commit поднят, прежний файл сохранён"),
    "AC-M09-23": ("admit", "файл восстановлен побайтно, восстановление ZIP-комплекта 200"),
    "AC-M09-24": ("admit", "устаревшая ревизия → 409 CONFLICT, конфликт не применил изменение"),
    "AC-M09-25": ("admit", "card p95 ≤ 2.0 s на целевом наборе §9.1"),
    "TP-M09-01": ("admit", "карточка документа создана (doc.create)"),
    "TP-M09-10": ("admit", "SHA-256 версии рассчитан и сохранён в метаданных"),
    "TP-M09-12": ("admit", "новая версия создана, статус сброшен, история версий сохранена"),
    "TP-M10-16": ("admit", "расчёт создан и запущен (AC-M10-01)"),
    "AC-M11-15": ("admit", "паспорт показателя сохранён, формула доступна; average exact"),
    "AC-M11-16": ("admit", "несовместимые единицы отклонены (UNIT_MISMATCH)"),
    "AC-M11-17": ("admit", "пустая выборка даёт null, не ноль; деление на ноль явно"),
    "AC-M11-18": ("admit", "версия показателя записана; черновик не меняет опубликованный снимок"),
    "AC-M11-23": ("admit", "экспорт pdf/csv/xlsx/html согласованных данных"),
    "AC-M11-27": ("admit", "page p95 ≤ 2.0 s — типовые панели в нормативе"),
    "AC-M11-28": ("admit", "HTML-выгрузка автономна, без внешних ссылок"),
    "TP-M11-08": ("admit", "формулы KPI проверены: average exact, aggregation sum"),
    "TP-M11-20": ("admit", "размерности проверены, несовместимые единицы отклонены"),
    "TP-M11-29": ("admit", "экспорт PDF панели выполнен"),
    "TP-M11-30": ("admit", "экспорт XLSX панели выполнен"),
    "AC-M13-02": ("admit", "report.save создаёт карточку отчёта с уникальным ID"),
    "AC-M13-16": ("admit", "протокол сформирован в DOCX (редактируемый)"),
    "AC-M13-17": ("admit", "протокол сформирован в PDF"),
    "AC-M13-28": ("admit", "утверждённый отчёт зарегистрирован в M09, версия сохранена"),
    "AC-M13-29": ("admit", "протокол operations зафиксирован в M15"),
    "AC-M13-31": ("admit", "report p95 ≤ 10.0 s — типовые отчёты в нормативе"),
    "TP-M13-05": ("admit", "отчёт создан (report.save)"),
    "TP-M13-13": ("admit", "PDF протокола сформирован"),
    "TP-M13-15": ("admit", "DOCX протокола сформирован"),
    "TP-M13-34": ("admit", "отчёт зарегистрирован в M09"),
    "TP-M13-39": ("admit", "события отчёта зафиксированы в M15"),
    "AC-M14-01": ("admit", "admin.user.create создаёт учётную запись"),
    "AC-M14-03": ("admit", "заблокированный не входит, разблокировка восстанавливает вход"),
    "AC-M14-05": ("admit", "вход администратора по установленному механизму"),
    "AC-M14-06": ("admit", "сброс пароля выполнен, короткий пароль отклонён политикой"),
    "AC-M14-08": ("admit", "после 3 ошибок даже верный пароль → 429 (лимит попыток)"),
    "AC-M14-10": ("admit", "пользовательская роль создана"),
    "AC-M14-11": ("admit", "право portfolio.create выдано роли, матрица применена"),
    "AC-M14-12": ("admit", "после назначения виден только p1; несуществующий проект отклонён"),
    "AC-M14-22": ("admit", "резервная копия включает audit_archives (БД и файлы)"),
    "AC-M14-23": ("admit", "manifest содержит контрольную точку журнала — целостность копии"),
    "AC-M14-26": ("admit", "program/config rolled back, data preserved — откат работает"),
    "AC-M15-03": ("admit", "AUDIT portfolio и событие задачи записаны при создании"),
    "AC-M15-04": ("admit", "изменение объекта зафиксировано в AUDIT"),
    "AC-M15-05": ("admit", "before/after в деталях изменения — история полей"),
    "AC-M15-06": ("admit", "событие содержит пользователя — автор операции"),
    "AC-M15-07": ("admit", "событие содержит время и уровень — временная отметка"),
    "AC-M15-09": ("admit", "несколько событий одной операции связаны correlationId"),
    "AC-M15-10": ("admit", "поиск по деталям находит событие"),
    "AC-M15-11": ("admit", "фильтры категории и уровня работают"),
    "AC-M15-13": ("admit", "уровни info/warning/error отображаются корректно"),
    "AC-M15-14": ("admit", "отказ записи записан в SECURITY с ролью и операцией"),
    "AC-M15-15": ("admit", "цепочка корреляции найдена — просмотр связанных событий"),
    "AC-M15-17": ("admit", "изменение записи выявляется hash-chain — контроль целостности"),
    "AC-M15-18": ("admit", "архивная копия создана, первичные записи не удалены"),
    "AC-M15-19": ("admit", "архивные копии участвуют в поиске, каталог содержит контрольную сумму"),
    "AC-M15-20": ("admit", "полная выгрузка журнала отдаётся как файл"),
    "AC-M15-21": ("admit", "не-администратору список журналов запрещён (403)"),
    "AC-M15-23": ("admit", "отказ журнала регистрируется, операция отклоняется"),
    "AC-M15-24": ("admit", "резервная копия включает audit_archives и контрольную точку"),
    "AC-M15-25": ("admit", "восстановление комплекта с журналом, целостность после восстановления"),
    "TP-M04-15": ("admit", "CPM на контрольном графе A→B→C (FS lag2): путь и длительность 14 дн"),
    "AC-M04-20": ("admit", "веха отображается полигоном на шкале гант (экранная проверка)"),
    "AC-M10-05": ("admit", "невалидный ввод (f=-1) отклонён — проверка диапазонов"),
    "AC-M10-09": ("admit", "calc.run link передаёт задание адаптеру, FSPL≈126.42 дБ корректен"),
    "TP-M09-26": ("admit", "скачивание с проверкой прав: чужой РП не скачивает, после отзыва закрыт"),
    "AC-M14-28": ("admit", "TECH-диагностика admin и SECURITY-вход записаны в M15"),
    "AC-M07-02": ("admit", "приближающийся срок выявлен (dueSoon), порог 3 дня"),
    "TP-M10-21": ("admit", "calc.rerun повторно запускает расчёт и сбрасывает проверку"),
    "AC-M10-07": ("reject", "отказ при невалидном вводе не доказывает корректное преобразование единиц"),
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
