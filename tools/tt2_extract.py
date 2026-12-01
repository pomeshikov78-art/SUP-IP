#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Извлечение текста и критериев приёмки из ТТ-2.docx (этап 0 дорожной карты завершения).

Только стандартная библиотека: документ DOCX разбирается как ZIP + XML,
абзацы и ячейки таблиц выгружаются в порядке следования в документе.

Извлекаются:
  * AC-Mxx-NN — нумерованные критерии приёмки модулей (часть I, «Критерии приёмки Mxx»);
  * TP-Mxx-NN — перечни проверяемых условий техпроекта (часть II);
  * TP-VIS-NN — критерии приёмки визуального интерфейса;
  * ST-s-NN   — системные испытания базового ТЗ (п. 15.1…15.9).

Использование:
    python3 tools/tt2_extract.py --docx uploads/ТТ-2.docx --text tt2.txt
    python3 tools/tt2_extract.py --criteria            # JSON критериев в stdout
"""
import argparse
import json
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DOCX = os.path.join(ROOT, "uploads", "ТТ-2.docx")

HDR = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+)?Критерии приёмки\s*(.*)$")
NEXT = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+\S|ЧАСТЬ\s|ПРИЛОЖЕНИЕ\s|МОДУЛЬ\s|Вкладка\s)")
NUM = re.compile(r"^\d{1,3}$")
SKIP = ("№", "Проверка", "Критерий приёмки", "Ожидаемый результат", "Проверяемое требование", "Испытание")


def docx_lines(path=DOCX):
    """Строки документа: абзацы верхнего уровня и ячейки таблиц по порядку."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(W + "body")
    out = []

    def ptext(p):
        return "".join(t.text or "" for t in p.iter(W + "t")).strip()

    for el in body:
        if el.tag == W + "p":
            out.append(ptext(el))
        elif el.tag == W + "tbl":
            for tr in el.findall(W + "tr"):
                for tc in tr.findall(W + "tc"):
                    for p in tc.findall(W + "p"):
                        out.append(ptext(p))
    return out


def _block(lines, start, limit=260):
    j = start
    block = []
    while j < len(lines) and j < start + limit:
        s = lines[j].strip()
        if s and NEXT.match(s) and not NUM.match(s):
            break
        block.append((j, s))
        j += 1
    return block, j


def _parse(block, section, idfmt, module):
    """Нумерованная таблица либо перечень условий → список критериев."""
    res = []
    nums = [k for k, (ln, s) in enumerate(block) if NUM.match(s)]
    if len(nums) >= 5:
        k = nums[0]
        while k + 2 < len(block):
            ln, s = block[k]
            if not NUM.match(s):
                break
            check, expect = block[k + 1][1], block[k + 2][1]
            if not check or NUM.match(check):
                break
            res.append(dict(id=idfmt % int(s), module=module, source="ТТ-2", section=section,
                            n=int(s), check=check, expect=expect, line=ln + 1, form="table"))
            k += 3
    else:
        n = 0
        for ln, s in block:
            if not s or len(s) < 12 or s in SKIP:
                continue
            n += 1
            res.append(dict(id=idfmt % n, module=module, source="ТТ-2", section=section,
                            n=n, check=s.rstrip(".;"), expect=s, line=ln + 1, form="list"))
    return res


def criteria(lines):
    """Все критерии приёмки документа с устойчивыми ID и ссылкой на строку источника."""
    res = []
    i = 0
    while i < len(lines):
        raw = lines[i].strip()
        m = HDR.match(raw)
        if not m:
            i += 1
            continue
        title = m.group(1).strip().rstrip(":")
        # «Критерии приёмки» без номера и без модуля — ячейка таблицы модели данных, не раздел
        if not title and not re.match(r"^\d", raw):
            i += 1
            continue
        mods = ["M" + x for x in re.findall(r"\bM(\d{2})\b", title)]
        block, j = _block(lines, i + 1)
        if mods:
            for md in mods:
                kind = "AC" if any(c["form"] == "table" for c in _parse(block, raw, "%d", md)) else "TP"
                res += _parse(block, raw, kind + "-" + md + "-%02d", md)
        elif "визуального интерфейса" in title:
            res += _parse(block, raw, "TP-VIS-%02d", "VIS")
        elif re.match(r"^15\.\s*Критерии приёмки\s*$", raw):
            # глава 15 базового ТЗ: системные испытания 15.1…15.9
            k = i + 1
            while k < len(lines) and not re.match(r"^16\.\s", lines[k].strip()):
                sm = re.match(r"^15\.(\d+)\.\s+(.*)$", lines[k].strip())
                if sm:
                    sub, stitle = int(sm.group(1)), sm.group(2).strip()
                    sb, k2 = _block(lines, k + 1)
                    res += _parse(sb, "15.%d. %s" % (sub, stitle), "ST-%d-%%02d" % sub, "SYS")
                    k = max(k2, k + 1)
                else:
                    k += 1
            j = k
        i = max(j, i + 1)
    seen = {}
    for r in res:
        base = r["id"]
        seen[base] = seen.get(base, 0) + 1
        if seen[base] > 1:
            r["id"] = "%s.%d" % (base, seen[base])
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--docx", default=DOCX)
    ap.add_argument("--text", help="сохранить полный текст документа в файл")
    ap.add_argument("--criteria", action="store_true", help="вывести критерии приёмки в JSON")
    a = ap.parse_args()
    lines = docx_lines(a.docx)
    if a.text:
        with open(a.text, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print("Текст ТТ-2: %d строк → %s" % (len(lines), a.text))
    cr = criteria(lines)
    if a.criteria:
        json.dump(cr, sys.stdout, ensure_ascii=False, indent=1)
        print()
    else:
        by = {}
        for c in cr:
            by[c["module"]] = by.get(c["module"], 0) + 1
        print("Критериев приёмки: %d" % len(cr))
        for k in sorted(by):
            print("  %-5s %d" % (k, by[k]))


if __name__ == "__main__":
    main()
