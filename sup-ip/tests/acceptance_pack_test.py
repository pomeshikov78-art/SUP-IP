#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Комплект приёмки выпуска — один архив для комиссии (AT-19).

К релизу приложены установщики, протокол, сводка и снимок нагрузки, но комиссия получает их
по отдельности. Набор проверяет `tools/make_acceptance_pack.py` — архив
`SUP-IP_acceptance-pack-v<версия>.zip` с методикой испытаний, протоколом, доказательствами за
номером версии, составом и суммами внутри.

1. Комплект собирается: методика (ПМИ), протокол испытаний, снимок протокола приёмки и его
   сводка, снимок нагрузки, сводный документ доказательств, реестр ограничений, руководства,
   README за номером версии и `СОСТАВ-КОМПЛЕКТА.md`.
2. Состав честен: размер и SHA-256 каждого файла в `СОСТАВ-КОМПЛЕКТА.md` совпадают с файлами
   в архиве; архив читается стандартным ZIP.
3. Сборка детерминирована: два прогона дают побайтово одинаковый архив (сумма в
   `SHA256SUMS.txt` сверяема).
4. Комплект не собирается, если доказательства не сходятся: красный протокол, README другой
   версии, нет снимка протокола за номером версии (код 2, без записи архива).
5. Правило в репозитории: конвейер публикует комплект и включает его в список сумм релиза.

TR: AT-19
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(ROOT, "sup-ip")
TOOLS = os.path.join(ROOT, "tools")
TOOL = os.path.join(TOOLS, "make_acceptance_pack.py")
PROTOCOLS = os.path.join(ROOT, "docs", "protocols")
VERSIONS = os.path.join(ROOT, "versions")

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


def version():
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', read(os.path.join(APP, "server.py")), re.M)
    return m.group(1) if m else ""


def run(*args):
    p = subprocess.run([sys.executable, TOOL] + list(args), capture_output=True, text=True, cwd=ROOT)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def pack(tmp, *extra):
    return run("--version", version(), "--out", tmp, *extra)


def main():
    print("== Комплект приёмки выпуска ==")
    ver = version()
    check("инструмент комплекта существует", os.path.isfile(TOOL))
    check("версия сборки читается", bool(re.match(r"^\d+\.\d+\.\d+$", ver or "")), ver)
    check("набор включён в приёмочный прогон", "acceptance_pack_test.py" in read(os.path.join(TOOLS, "run_acceptance.py")))

    tmp = tempfile.mkdtemp(prefix="supip-pack-")
    out1, out2 = os.path.join(tmp, "a"), os.path.join(tmp, "b")
    name = "SUP-IP_acceptance-pack-v%s.zip" % ver
    rc, text = pack(out1)
    check("комплект собирается", rc == 0 and os.path.isfile(os.path.join(out1, name)), text[-400:])
    path = os.path.join(out1, name)
    if not (rc == 0 and os.path.isfile(path)):
        print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
        return 1
    check("имя архива содержит номер версии", ver in name)
    check("сборка печатает SHA-256 комплекта",
          re.search(r"SHA-256: [0-9a-f]{64}", text) is not None, text[-200:])

    # ---------- Состав ----------
    print("== Состав комплекта ==")
    z = zipfile.ZipFile(path)
    names = z.namelist()
    need = ["ПМИ.docx", "ПМИ.pdf", "ПРОТОКОЛ-ИСПЫТАНИЙ.docx", "ПРОТОКОЛ-ИСПЫТАНИЙ.pdf",
            "ПРОТОКОЛЫ-ВЫПУСКОВ.md", "КРИТЕРИИ-ПРИЁМКИ.md", "СООТВЕТСТВИЕ-ТТ-2.md",
            "ОТЧЁТ-О-ГОТОВНОСТИ.md",
            "РЕЕСТР-ОГРАНИЧЕНИЙ.md", "Руководство_пользователя.docx",
            "Руководство_администратора.pdf", "protocols/releases.json",
            "protocols/acceptance-v%s.json" % ver, "protocols/acceptance-v%s.md" % ver,
            "README-v%s.md" % ver, "СОСТАВ-КОМПЛЕКТА.md"]
    missing = [n for n in need if n not in names]
    check("в комплекте методика, критерии, протокол, доказательства и руководства", not missing, missing[:5])
    check("снимок нагрузки текущего выпуска в комплекте",
          "protocols/load-target-v%s.json" % ver in names)
    check("архив стандартный (читается zipfile)", z.testzip() is None)
    check("нет пустых файлов", all(z.getinfo(n).file_size > 0 for n in names),
          [n for n in names if z.getinfo(n).file_size == 0])
    check("состав отсортирован (детерминированный порядок)", names == sorted(names), names[:3])

    # ---------- Состав честен ----------
    print("== Состав и суммы внутри архива ==")
    manifest = z.read("СОСТАВ-КОМПЛЕКТА.md").decode("utf-8")
    rows = re.findall(r"^\| `([^`]+)` \| ([\d.]+) \| `([0-9a-f]{16})` \|$", manifest, re.M)
    check("состав перечисляет каждый файл архива",
          {r[0] for r in rows} == {n for n in names if n != "СОСТАВ-КОМПЛЕКТА.md"},
          sorted({n for n in names if n != "СОСТАВ-КОМПЛЕКТА.md"} - {r[0] for r in rows})[:5])
    bad_sum = []
    for fname, size_kib, prefix in rows:
        data = z.read(fname)
        if hashlib.sha256(data).hexdigest()[:16] != prefix:
            bad_sum.append(fname)
        if abs(len(data) / 1024.0 - float(size_kib)) > 0.2:
            bad_sum.append(fname + " (размер)")
    check("размер и сумма каждого файла совпадают с составом", not bad_sum, bad_sum[:5])
    check("состав называет выпуск и суммарный размер",
          ("Комплект приёмки СУП-ИП %s" % ver) in manifest and "суммарный размер" in manifest)
    check("состав собран генератором, а не руками",
          "generated by tools/make_acceptance_pack.py" in manifest)

    # ---------- Детерминированность ----------
    print("== Детерминированность ==")
    rc2, text2 = pack(out2)
    same = rc2 == 0 and open(path, "rb").read() == open(os.path.join(out2, name), "rb").read()
    check("два прогона дают побайтово одинаковый архив", same, text2[-200:])
    if same:
        h = hashlib.sha256(open(path, "rb").read()).hexdigest()
        check("SHA-256 комплекта повторяем", ("SHA-256: %s" % h) in text, h)

    # ---------- Отказы ----------
    print("== Отказы непригодным доказательствам ==")
    red_path = os.path.join(tmp, "red.json")
    with open(red_path, "w", encoding="utf-8") as f:
        json.dump({"ok": False, "suites": {"a_test.py": {"passed": 1, "failed": 2, "returncode": 1}}}, f)
    bad_out = os.path.join(tmp, "red")
    rc, text = run("--version", ver, "--out", bad_out, "--protocol", red_path)
    check("красный протокол не попадает в комплект", rc == 2 and "провалы" in text, text[-300:])
    check("при отказе архив не записан", not os.path.isfile(os.path.join(bad_out, name)))

    # Наборы-судьи протокола (снимок, суммы, комплект, отчёт) не судят сборку: их провал
    # в снимке не блокирует комплект — иначе правило «комплект только по зелёному протоколу»
    # неразрешимо, пока сам комплект отсутствует.
    judge_only = os.path.join(tmp, "judge.json")
    with open(judge_only, "w", encoding="utf-8") as f:
        json.dump({"ok": False, "suites": {
            "api_test.py": {"passed": 92, "failed": 0, "returncode": 0},
            "acceptance_pack_test.py": {"passed": 3, "failed": 1, "returncode": 1}}}, f)
    rc, text = run("--version", ver, "--out", os.path.join(tmp, "judge"), "--protocol", judge_only)
    check("провал набора-судьи не блокирует комплект", rc == 0, text[-300:])

    build_red = os.path.join(tmp, "build_red.json")
    with open(build_red, "w", encoding="utf-8") as f:
        json.dump({"ok": False, "suites": {
            "api_test.py": {"passed": 91, "failed": 0, "returncode": 1},
            "acceptance_pack_test.py": {"passed": 1, "failed": 2, "returncode": 1}}}, f)
    rc, text = run("--version", ver, "--out", os.path.join(tmp, "build_red"), "--protocol", build_red)
    check("набор сборки с ненулевым кодом блокирует комплект",
          rc == 2 and "ненулевым кодом" in text, text[-300:])

    old_readme = os.path.join(tmp, "README-old.md")
    with open(old_readme, "w", encoding="utf-8") as f:
        f.write("# СУП-ИП\n\n**Версия 1.0.0 · старое**\n")
    rc, text = run("--version", ver, "--out", os.path.join(tmp, "old"), "--readme", old_readme)
    check("README другой версии не принимается", rc == 2 and "1.0.0" in text, text[-300:])

    rc, text = run("--version", "1.0.0", "--out", os.path.join(tmp, "nosnap"))
    check("без снимка протокола за номером версии комплекта нет",
          rc == 2 and "нет снимка протокола" in text, text[-300:])

    dry = os.path.join(tmp, "dry")
    rc, text = pack(dry, "--dry-run")
    check("--dry-run проверяет состав, но не пишет архив",
          rc == 0 and "не записан" in text and not os.path.isfile(os.path.join(dry, name)), text[-200:])

    # ---------- Правило в репозитории ----------
    print("== Правило в репозитории ==")
    wf = read(os.path.join(ROOT, ".github", "workflows", "build.yml"))
    rel = wf[wf.index("- name: Публикация Release"):]
    nxt = rel.find("\n      - name:", 1)
    if nxt > 0:
        rel = rel[:nxt]
    check("конвейер собирает комплект приёмки", "make_acceptance_pack.py" in rel, rel[-400:])
    check("комплект прикладывается к релизу и входит в список сумм",
          "acceptance-pack" in rel and "SHA256SUMS.txt" in rel)
    check("комплект описан в README", "make_acceptance_pack.py" in read(os.path.join(ROOT, "README.md")))
    self_txt = read(os.path.abspath(__file__))
    check("набор помечен как свидетельство AT-19", re.search(r"^TR: AT-19$", self_txt, re.M) is not None)

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
