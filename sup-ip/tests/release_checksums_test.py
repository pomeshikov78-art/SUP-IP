#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Контрольные суммы активов релиза (AT-19: комплект поставки и его целостность).

Релиз 1.59.0 прикладывал к себе протокол, сводку и снимок нагрузки, но проверить
скачанное было нечем: подмена любого файла на странице релиза видна только по размеру.
Набор проверяет `tools/release_checksums.py` — список SHA-256 рядом с активами релиза.

1. Список сумм собирается по парам «имя актива = путь»: SHA-256 содержимого, порядок по
   имени, формат `сумма  имя` (его понимает `sha256sum -c`).
2. Имя актива — латиница без пробелов и разделителей: GitHub отбрасывает не-ASCII символы
   и кириллические имена сталкиваются (HTTP 422).
3. Отсутствующий файл актива и повтор имени — отказ (код 2), а не «сумма пустого файла».
4. `--check` сверяет выгруженный список с файлами: подмена, лишний или пропавший актив
   называются поимённо (код 1).
5. Правило в репозитории: конвейер собирает суммы тем же инструментом, прикладывает
   `SHA256SUMS.txt` и снимок README за номером версии к релизу.

TR: AT-19
"""
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(ROOT, "sup-ip")
TOOLS = os.path.join(ROOT, "tools")
SUMS = os.path.join(TOOLS, "release_checksums.py")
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
    p = subprocess.run([sys.executable, SUMS] + list(args), capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main():
    print("== Контрольные суммы активов релиза ==")
    ver = version()
    check("инструмент контрольных сумм существует", os.path.isfile(SUMS))
    check("версия сборки читается", bool(re.match(r"^\d+\.\d+\.\d+$", ver or "")), ver)
    acc = open(os.path.join(TOOLS, "run_acceptance.py"), encoding="utf-8").read()
    check("набор включён в приёмочный прогон", "release_checksums_test.py" in acc)

    tmp = tempfile.mkdtemp(prefix="supip-sums-")
    a1 = os.path.join(tmp, "acceptance-v1.2.3.json")
    a2 = os.path.join(tmp, "SUP-IP.exe")
    with open(a1, "w", encoding="utf-8") as f:
        f.write('{"ok": true}\n')
    with open(a2, "wb") as f:
        f.write(b"MZ\x00binary payload")
    out = os.path.join(tmp, "SHA256SUMS.txt")

    # ---------- Сборка списка ----------
    print("== Сборка списка ==")
    rc, text = run("--asset", "acceptance-v1.2.3.json=" + a1, "--asset", "SUP-IP.exe=" + a2, "--out", out)
    check("список сумм собирается", rc == 0 and os.path.isfile(out), text[-300:])
    lines = read(out).strip().splitlines() if os.path.isfile(out) else []
    check("по строке на актив", len(lines) == 2, lines)
    check("формат понимает sha256sum -c",
          all(re.match(r"^[0-9a-f]{64}  [A-Za-z0-9._-]+$", l) for l in lines), lines)
    check("порядок по имени актива", [l.split("  ", 1)[1] for l in lines] == ["SUP-IP.exe", "acceptance-v1.2.3.json"], lines)
    import hashlib
    want = hashlib.sha256(open(a2, "rb").read()).hexdigest()
    got = dict((l.split("  ", 1)[1], l.split("  ", 1)[0]) for l in lines)
    check("сумма считается по содержимому файла", got.get("SUP-IP.exe") == want, got.get("SUP-IP.exe"))

    # ---------- Отказы ----------
    print("== Отказы непригодным данным ==")
    rc, text = run("--asset", "Протокол-приёмки.json=" + a1, "--out", os.path.join(tmp, "as1.txt"))
    check("кириллическое имя актива отвергается", rc == 2 and "латиница" in text, text[-300:])
    rc, text = run("--asset", "SUP-IP.exe=" + a2, "--asset", "SUP-IP.exe=" + a1,
                   "--out", os.path.join(tmp, "as2.txt"))
    check("повтор имени актива отвергается", rc == 2 and "дважды" in text, text[-300:])
    rc, text = run("--asset", "SUP-IP.exe=" + a2, "--asset", "missing.exe=" + os.path.join(tmp, "нет.exe"),
                   "--out", os.path.join(tmp, "as3.txt"))
    check("отсутствующий файл актива не подменяется пустой суммой",
          rc == 2 and "missing.exe" in text and not os.path.isfile(os.path.join(tmp, "as3.txt")), text[-300:])
    rc, text = run("--asset", "SUP-IP.exe", "--out", os.path.join(tmp, "as4.txt"))
    check("актив без пары «имя=путь» отвергается", rc == 2 and "имя=путь" in text, text[-300:])

    # ---------- Сверка ----------
    print("== Сверка выгруженного списка ==")
    args = ["--asset", "acceptance-v1.2.3.json=" + a1, "--asset", "SUP-IP.exe=" + a2, "--out", out]
    rc, text = run(*(args + ["--check"]))
    check("неизменённые файлы сходятся с списком", rc == 0 and "сходятся" in text, text[-300:])
    with open(a2, "ab") as f:
        f.write(b"\x00tampered")
    rc, text = run(*(args + ["--check"]))
    check("подмена файла видна по сумме", rc == 1 and "сумма не совпадает: SUP-IP.exe" in text, text[-300:])
    zero = os.path.join(tmp, "zero.json")
    with open(zero, "w", encoding="utf-8") as f:
        f.write("{}\n")
    rc, text = run("--asset", "acceptance-v1.2.3.json=" + a1, "--asset", "SUP-IP.exe=" + zero,
                   "--out", out, "--check")
    check("поимённо называется разошедшийся актив", rc == 1 and "SUP-IP.exe" in text, text[-300:])
    rc, text = run("--asset", "acceptance-v1.2.3.json=" + a1, "--asset", "SUP-IP.exe=" + a2,
                   "--asset", "extra.zip=" + a1, "--out", out, "--check")
    check("актив вне выгруженного списка называется", rc == 1 and "не попал в список: extra.zip" in text, text[-300:])
    rc, text = run("--asset", "acceptance-v1.2.3.json=" + a1, "--out", os.path.join(tmp, "нет.txt"), "--check")
    check("отсутствие выгруженного списка — отказ", rc == 1 and "не найден" in text, text[-300:])

    # ---------- Правило в репозитории ----------
    print("== Правило в репозитории ==")
    cur = os.path.join(PROTOCOLS, "acceptance-v%s.json" % ver)
    sums_cur = os.path.join(tmp, "current.txt")
    assets = ["--asset", "acceptance-v%s.json=%s" % (ver, cur),
              "--asset", "acceptance-v%s.md=%s" % (ver, os.path.join(PROTOCOLS, "acceptance-v%s.md" % ver)),
              "--asset", "load-target-v%s.json=%s" % (ver, os.path.join(PROTOCOLS, "load-target-v%s.json" % ver)),
              "--asset", "README-v%s.md=%s" % (ver, os.path.join(VERSIONS, "README-v%s.md" % ver))]
    rc, text = run(*(assets + ["--out", sums_cur]))
    check("суммы текущего выпуска считаются по его файлам", rc == 0, text[-300:])
    if rc == 0:
        names = [l.split("  ", 1)[1] for l in read(sums_cur).strip().splitlines()]
        check("в суммах выпуска протокол, сводка, нагрузка и README за номером версии",
              names == ["README-v%s.md" % ver, "acceptance-v%s.json" % ver,
                        "acceptance-v%s.md" % ver, "load-target-v%s.json" % ver], names)
        rc, text = run(*(assets + ["--out", sums_cur, "--check"]))
        check("суммы текущего выпуска сходятся с файлами", rc == 0, text[-200:])
    wf = read(os.path.join(ROOT, ".github", "workflows", "build.yml"))
    rel = wf[wf.index("- name: Публикация Release"):]
    nxt = rel.find("\n      - name:", 1)
    if nxt > 0:
        rel = rel[:nxt]
    check("конвейер считает суммы тем же инструментом",
          "tools/release_checksums.py" in rel and "--asset" in rel, rel[-400:])
    check("конвейер прикладывает список сумм к релизу",
          "SHA256SUMS.txt" in rel and "gh release upload" in rel)
    check("конвейер прикладывает снимок README за номером версии",
          "versions/README-v$v.md" in rel, rel[-400:])
    check("конвейер прикладывает документ сравнения доказательств",
          "docs/protocols/evidence-diff-v$v.md" in rel, rel[-400:])
    check("конвейер требует документ сравнения в списке сумм",
          'evidence-diff-v$v.md$' in rel, rel[-400:])
    idx = json.load(open(os.path.join(PROTOCOLS, "releases.json"), encoding="utf-8"))
    check("выпуск в оглавлении подтверждён снимком протокола",
          any(r.get("version") == ver and (r.get("checks") or 0) > 0 for r in idx.get("releases") or []),
          [r.get("version") for r in idx.get("releases") or []])
    self_txt = read(os.path.abspath(__file__))
    check("набор помечен как свидетельство AT-19", re.search(r"^TR: AT-19$", self_txt, re.M) is not None)

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
