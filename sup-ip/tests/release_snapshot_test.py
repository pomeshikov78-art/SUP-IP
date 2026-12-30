#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Снимки выпуска: файлы сохраняются за новым номером версии.

Правило выпуска («README и протоколы — под номером версии») держалось вручную и
разошлось: к 1.57.0 копии README оставались только по 1.39.0, протоколы приёмки —
по 1.30.0, и доказательства выпусков приходилось искать в истории git. Набор
проверяет инструмент `tools/snapshot_release.py` и само правило.

1. Снимок создаётся только по пригодным данным: протокол приёмки зелёный и свежее
   исходников, протокол нагрузки с вердиктом OK, README с версией текущей сборки.
2. Файлы получают имена с номером версии: `versions/README-v<версия>.md`,
   `docs/protocols/acceptance-v<версия>.json`, `load-target-v<версия>.json`,
   `reference-v<версия>.json` (только при принятом протоколе эталонного ПК).
3. Оглавление `docs/protocols/releases.json` связывает выпуск со снимками; повторный
   снимок не дублирует запись.
4. Непригодные данные — отказ с кодом 2 и без записи файлов; `--dry-run` ничего не меняет.
5. Правило подключено к релиз-операции и выполняется для текущего выпуска.

Запуск: python3 tests/release_snapshot_test.py (файлы репозитория и git-теги, без БД и сети).
"""
import json
import os
import re
import subprocess
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
TOOLS = os.path.join(ROOT, "tools")
SNAP = os.path.join(TOOLS, "snapshot_release.py")
ACCEPT = os.path.join(ROOT, "docs", "protocols", "acceptance-latest.json")
PROTOCOLS = os.path.join(ROOT, "docs", "protocols")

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


def version():
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', open(os.path.join(APP, "server.py"), encoding="utf-8").read(), re.M)
    return m.group(1) if m else ""


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def green_protocol():
    real = json.load(open(ACCEPT, encoding="utf-8"))
    proto = {"started_at": real.get("started_at"), "finished_at": real.get("finished_at"),
             "ok": True, "suites": {"a_test.py": {"passed": 3, "failed": 0, "returncode": 0},
                                    "b_test.py": {"passed": 2, "failed": 0, "returncode": 0}}}
    return proto


def run(env, *args):
    p = subprocess.run([sys.executable, SNAP] + list(args), capture_output=True, text=True, cwd=env["root"])
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def make_env():
    tmp = tempfile.mkdtemp(prefix="supip-snap-")
    root = os.path.join(tmp, "repo")
    os.makedirs(os.path.join(root, "sup-ip"), exist_ok=True)
    os.makedirs(os.path.join(root, "tools"), exist_ok=True)
    ver = version()
    with open(os.path.join(root, "sup-ip", "server.py"), "w", encoding="utf-8") as f:
        f.write('VERSION = "%s"\n' % ver)
    with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as f:
        f.write("# СУП-ИП\n\n**Версия %s · клиент-серверная реализация**\n" % ver)
    acc = os.path.join(tmp, "acceptance-latest.json")
    write(acc, green_protocol())
    load = os.path.join(tmp, "load-acceptance.json")
    write(load, {"verdict": "OK", "classes": {}})
    return {"root": root, "tmp": tmp, "ver": ver, "accept": acc, "load": load,
            "out": os.path.join(tmp, "protocols"), "versions": os.path.join(tmp, "versions")}


def main():
    print("== Снимки выпуска: файлы за номером версии ==")
    ver = version()
    check("инструмент снимков существует", os.path.isfile(SNAP))
    check("версия сборки читается", bool(re.match(r"^\d+\.\d+\.\d+$", ver or "")), ver)
    release_txt = open(os.path.join(TOOLS, "release.py"), encoding="utf-8").read()
    check("релиз-операция делает снимок выпуска", "snapshot_release.py" in release_txt)
    acc_txt = open(os.path.join(TOOLS, "run_acceptance.py"), encoding="utf-8").read()
    check("набор включён в приёмочный прогон", "release_snapshot_test.py" in acc_txt)

    # ---------- Снимок пригодного выпуска ----------
    print("== Снимок пригодного выпуска ==")
    env = make_env()
    rc, out = run(env, "--protocol", env["accept"], "--load", env["load"], "--readme",
                  os.path.join(env["root"], "README.md"), "--out", env["out"], "--versions-dir",
                  env["versions"], "--no-fresh-check")
    check("снимок пригодного выпуска создаётся", rc == 0, out[-400:])
    check("README сохранён под номером версии",
          os.path.isfile(os.path.join(env["versions"], "README-v%s.md" % env["ver"])))
    check("протокол приёмки сохранён под номером версии",
          os.path.isfile(os.path.join(env["out"], "acceptance-v%s.json" % env["ver"])))
    check("протокол нагрузки сохранён под номером версии",
          os.path.isfile(os.path.join(env["out"], "load-target-v%s.json" % env["ver"])))
    check("протокол эталонного ПК не выдумывается без принятого протокола",
          not os.path.isfile(os.path.join(env["out"], "reference-v%s.json" % env["ver"])))
    idx = json.load(open(os.path.join(env["out"], "releases.json"), encoding="utf-8"))
    check("оглавление снимков содержит выпуск",
          idx.get("schema") == "sup-ip/release-protocols/1"
          and [r.get("version") for r in idx["releases"]] == [env["ver"]], idx.get("releases"))
    check("оглавление ссылается на снимки выпуска",
          idx["releases"][0]["acceptance"] == "acceptance-v%s.json" % env["ver"]
          and idx["releases"][0]["load"] == "load-target-v%s.json" % env["ver"], idx["releases"][0])
    saved = json.load(open(os.path.join(env["out"], "acceptance-v%s.json" % env["ver"]), encoding="utf-8"))
    check("снимок протокола совпадает с исходным протоколом", saved.get("ok") is True and len(saved.get("suites") or {}) == 2)
    summary_path = os.path.join(env["out"], "acceptance-v%s.md" % env["ver"])
    check("рядом со снимком лежит сводка выпуска", os.path.isfile(summary_path))
    if os.path.isfile(summary_path):
        summary = open(summary_path, encoding="utf-8").read()
        check("сводка называет версию и вердикт",
              ("СУП-ИП %s" % env["ver"]) in summary and "**OK**" in summary, summary[:200])
        check("сводка считает наборы и проверки",
              "Наборов: 2 · проверок: 5 · провалов: 0" in summary, summary[:400])
        check("сводка содержит таблицу наборов",
              summary.count("| a_test.py |") == 1 and summary.count("| b_test.py |") == 1)
    check("оглавление описывает счётчики выпуска",
          idx["releases"][0].get("suites") == 2 and idx["releases"][0].get("checks") == 5
          and idx["releases"][0].get("failures") == 0 and idx["releases"][0].get("verdict") == "OK",
          idx["releases"][0])
    rc, out = run(env, "--protocol", env["accept"], "--load", env["load"], "--readme",
                  os.path.join(env["root"], "README.md"), "--out", env["out"], "--versions-dir",
                  env["versions"], "--no-fresh-check")
    idx = json.load(open(os.path.join(env["out"], "releases.json"), encoding="utf-8"))
    check("повторный снимок не дублирует запись", rc == 0 and len(idx["releases"]) == 1, len(idx["releases"]))

    # Повторное оформление уже сохранённого снимка: файлы берутся из самого снимка
    # (--protocol acceptance-v<версия>.json, --readme versions/README-v<версия>.md).
    rc, out = run(env, "--protocol", os.path.join(env["out"], "acceptance-v%s.json" % env["ver"]),
                  "--load", os.path.join(env["out"], "load-target-v%s.json" % env["ver"]),
                  "--readme", os.path.join(env["versions"], "README-v%s.md" % env["ver"]),
                  "--out", env["out"], "--versions-dir", env["versions"], "--no-fresh-check")
    check("повторный снимок из своих же файлов не падает", rc == 0, out[-300:])
    idx = json.load(open(os.path.join(env["out"], "releases.json"), encoding="utf-8"))
    check("повторный снимок из своих же файлов не дублирует запись",
          len(idx["releases"]) == 1, len(idx["releases"]))

    # ---------- Отказы ----------
    print("== Отказы непригодным данным ==")
    red = green_protocol()
    red["ok"] = False
    red["suites"]["b_test.py"] = {"passed": 1, "failed": 2, "returncode": 1}
    red_path = os.path.join(env["tmp"], "red.json")
    write(red_path, red)
    out2 = os.path.join(env["tmp"], "out-red")
    rc, out = run(env, "--protocol", red_path, "--load", env["load"], "--readme",
                  os.path.join(env["root"], "README.md"), "--out", out2, "--versions-dir",
                  os.path.join(env["tmp"], "v-red"), "--no-fresh-check")
    check("красный протокол приёмки не сохраняется", rc == 2, out[-300:])
    check("при отказе снимки не записаны",
          not os.path.isdir(out2) or not os.listdir(out2), os.listdir(out2) if os.path.isdir(out2) else [])
    check("причина отказа названа — провалившиеся наборы", "b_test.py" in out, out[-300:])

    load_bad = os.path.join(env["tmp"], "load-bad.json")
    write(load_bad, {"verdict": "FAIL"})
    rc, out = run(env, "--protocol", env["accept"], "--load", load_bad, "--readme",
                  os.path.join(env["root"], "README.md"), "--out", os.path.join(env["tmp"], "o3"),
                  "--versions-dir", os.path.join(env["tmp"], "v3"), "--no-fresh-check")
    check("протокол нагрузки с вердиктом FAIL не сохраняется", rc == 2 and "нагрузки" in out, out[-300:])

    other_readme = os.path.join(env["tmp"], "README-old.md")
    open(other_readme, "w", encoding="utf-8").write("# СУП-ИП\n\n**Версия 1.0.0 · старое**\n")
    rc, out = run(env, "--protocol", env["accept"], "--load", env["load"], "--readme", other_readme,
                  "--out", os.path.join(env["tmp"], "o4"), "--versions-dir", os.path.join(env["tmp"], "v4"),
                  "--no-fresh-check")
    check("README другой версии не сохраняется под текущим номером", rc == 2 and "1.0.0" in out, out[-300:])

    stale = green_protocol()
    stale["started_at"] = "2020-01-01T00:00:00Z"
    stale_path = os.path.join(env["tmp"], "stale.json")
    write(stale_path, stale)
    rc, out = run(env, "--protocol", stale_path, "--load", env["load"], "--readme",
                  os.path.join(env["root"], "README.md"), "--out", os.path.join(env["tmp"], "o5"),
                  "--versions-dir", os.path.join(env["tmp"], "v5"))
    check("устаревший прогон не подписывается текущей версией", rc == 2 and "устарел" in out, out[-300:])
    rc, out = run(env, "--protocol", stale_path, "--load", env["load"], "--readme",
                  os.path.join(env["root"], "README.md"), "--out", os.path.join(env["tmp"], "o5"),
                  "--versions-dir", os.path.join(env["tmp"], "v5"), "--no-fresh-check")
    check("--no-fresh-check допускает архивный протокол осознанно", rc == 0, out[-300:])
    rc, out = run(env, "--protocol", env["accept"], "--load", env["load"], "--readme",
                  os.path.join(env["root"], "README.md"), "--out", os.path.join(env["tmp"], "o6"),
                  "--versions-dir", os.path.join(env["tmp"], "v6"), "--no-fresh-check", "--dry-run")
    check("--dry-run не записывает снимки",
          rc == 0 and not os.path.isdir(os.path.join(env["tmp"], "o6")))

    # ---------- Принятый протокол эталонного ПК ----------
    print("== Снимок с протоколом эталонного ПК ==")
    refdir = os.path.join(env["root"], "docs", "protocols", "reference")
    write(os.path.join(refdir, "index.json"), {
        "schema": "sup-ip/reference-protocols/1",
        "records": [{"schema": "sup-ip/reference-protocol/1", "file": "windows-reference-2027-01-15.json",
                     "version": env["ver"], "verdict": "OK", "counts": {"ok": 27, "fail": 0},
                     "os": "Microsoft Windows 11 Pro", "host": "REF-WS-01"}]})
    # Снимок ищет индекс по пути репозитория, поэтому сверяем на копии инструмента в env["root"].
    for tool_name in ("snapshot_release.py", "evidence_diff.py"):
        # Снимок сравнивает доказательства с прошлым выпуском — инструмент нужен рядом с копией.
        with open(os.path.join(env["root"], "tools", tool_name), "w", encoding="utf-8") as f:
            f.write(open(os.path.join(TOOLS, tool_name), encoding="utf-8").read())
    p = subprocess.run([sys.executable, os.path.join(env["root"], "tools", "snapshot_release.py"),
                        "--protocol", env["accept"], "--load", env["load"], "--readme",
                        os.path.join(env["root"], "README.md"), "--out", env["out"],
                        "--versions-dir", env["versions"], "--no-fresh-check"],
                       capture_output=True, text=True, cwd=env["root"])
    check("снимок с принятым протоколом эталонного ПК создаётся", p.returncode == 0,
          (p.stdout + p.stderr)[-400:])
    check("индекс эталонного ПК сохранён под номером версии",
          os.path.isfile(os.path.join(env["out"], "reference-v%s.json" % env["ver"])))
    check("сводка упоминает снимок нагрузки",
          "load-target-v%s.json" % env["ver"] in open(os.path.join(env["out"], "acceptance-v%s.md" % env["ver"]),
                                                      encoding="utf-8").read())
    idx = json.load(open(os.path.join(env["out"], "releases.json"), encoding="utf-8"))
    check("оглавление фиксирует протокол эталонного ПК выпуска",
          idx["releases"][0].get("reference") == "reference-v%s.json" % env["ver"]
          and idx["releases"][0].get("referenceProtocols") == ["windows-reference-2027-01-15.json"],
          idx["releases"][0])
    check("AT-18 в снимке отражён как принятый", "принят протокол эталонного ПК" in p.stdout, p.stdout[-200:])

    # ---------- Восстановление README по тегам ----------
    print("== Восстановление копий README по тегам ==")
    rc, out = run(env, "--backfill-readme", "--dry-run", "--versions-dir", env["versions"])
    check("--backfill-readme в --dry-run не пишет файлы", rc == 0, out[-300:])
    rc, out = run({"root": ROOT}, "--backfill-readme", "--dry-run")
    check("в репозитории есть теги для восстановления копий README",
          rc == 0 and ("README по тегам" in out), out[-300:])

    # ---------- Дополняющий прогон протокола ----------
    print("== Дополняющий прогон протокола ==")
    # Протокол дополняется перезапуском части наборов (--only). Общий интервал прогона
    # при этом не сужается: иначе сводка выпуска заявляет прогон 67 наборов за секунды.
    merge_acc = os.path.join(env["tmp"], "merge.json")
    write(merge_acc, {"started_at": "2026-01-01T10:00:00Z", "finished_at": "2026-01-01T10:30:00Z",
                      "environment": {}, "excluded": [],
                      "suites": {"a_test.py": {"returncode": 0, "passed": 1, "failed": 0,
                                               "checks": []}}})
    p = subprocess.run([sys.executable, os.path.join(TOOLS, "run_acceptance.py"),
                        "--out", merge_acc, "--only", "нет_такого_набора.py"],
                       capture_output=True, text=True, cwd=ROOT)
    merged = json.load(open(merge_acc, encoding="utf-8"))
    check("дополняющий прогон сохраняет начало общего прогона",
          merged.get("started_at") == "2026-01-01T10:00:00Z", merged.get("started_at"))
    check("дополняющий прогон не сужает интервал протокола",
          (merged.get("finished_at") or "") >= "2026-01-01T10:30:00Z", merged.get("finished_at"))
    check("дополняющий прогон отмечает, откуда взяты остальные наборы",
          merged.get("merged_from") == "2026-01-01T10:00:00Z" and "a_test.py" in (merged.get("suites") or {}),
          merged.get("merged_from"))

    # ---------- Правило в репозитории ----------
    print("== Правило выпуска в репозитории ==")
    cur_readme = os.path.join(ROOT, "versions", "README-v%s.md" % ver)
    check("текущий выпуск имеет копию README под своим номером", os.path.isfile(cur_readme),
          os.path.relpath(cur_readme, ROOT))
    if os.path.isfile(cur_readme):
        head = open(cur_readme, encoding="utf-8").read(400)
        check("копия README соответствует текущей версии", ("**Версия %s" % ver) in head, head[:120])
    cur_acc = os.path.join(PROTOCOLS, "acceptance-v%s.json" % ver)
    check("текущий выпуск имеет снимок протокола приёмки", os.path.isfile(cur_acc),
          os.path.relpath(cur_acc, ROOT))
    cur_md = os.path.join(PROTOCOLS, "acceptance-v%s.md" % ver)
    check("текущий выпуск имеет сводку протокола", os.path.isfile(cur_md), os.path.relpath(cur_md, ROOT))
    if os.path.isfile(cur_md):
        md = open(cur_md, encoding="utf-8").read()
        check("сводка текущего выпуска называет версию", ("СУП-ИП %s" % ver) in md, md[:160])
        check("сводка текущего выпуска содержит таблицу наборов", md.count("\n| ") >= 20, md.count("\n| "))
    workflow = open(os.path.join(ROOT, ".github", "workflows", "build.yml"), encoding="utf-8").read()
    check("релиз публикует снимок протокола под номером версии",
          'docs/protocols/acceptance-v$v.json' in workflow and 'docs/protocols/acceptance-v$v.md' in workflow)
    rel_idx = os.path.join(PROTOCOLS, "releases.json")
    check("оглавление снимков выпусков ведётся в репозитории", os.path.isfile(rel_idx))
    if os.path.isfile(rel_idx):
        data = json.load(open(rel_idx, encoding="utf-8"))
        vers = [r.get("version") for r in data.get("releases") or []]
        check("оглавление содержит текущий выпуск", ver in vers, vers)
        check("оглавление упорядочено по версиям",
              vers == sorted(vers, key=lambda v: tuple(int(x) for x in (v or "0").split(".")[:3])), vers)
        missing = [r.get("acceptance") for r in data["releases"]
                   if r.get("acceptance") and not os.path.isfile(os.path.join(PROTOCOLS, r["acceptance"]))]
        check("каждый выпуск оглавления подтверждён снимком протокола", not missing, missing[:5])
        check("снимки выпусков описаны счётчиками",
              all((r.get("checks") or 0) > 0 and r.get("verdict") in ("OK", "FAIL")
                  for r in data["releases"]), data["releases"][:2])
        hist = data.get("history") or []
        check("история выпусков восстановлена по тегам", len(hist) >= 10, len(hist))
        check("история не дублирует выпуски со снимками",
              not ({h.get("version") for h in hist} & {r.get("version") for r in data["releases"]}),
              sorted({h.get("version") for h in hist} & {r.get("version") for r in data["releases"]}))
        old_hist = [h for h in hist if h.get("version") == "1.57.0"]
        check("история описывает выпуск 1.57.0 вердиктом и числом проверок",
              bool(old_hist) and old_hist[0].get("verdict") == "OK" and (old_hist[0].get("checks") or 0) > 1000,
              old_hist[:1])
        check("история ссылается на тег и коммит",
              all(h.get("tag") and h.get("commit") for h in hist), hist[:2])
        miss_readme = [v for v in vers if not os.path.isfile(os.path.join(ROOT, "versions", "README-v%s.md" % v))]
        check("каждый выпуск оглавления имеет копию README", not miss_readme, miss_readme[:5])

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
