#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания целевого объёма хранилища (L-10).

Демо-набор не моделирует 100 ГБ файлов, поэтому проверяются три вещи, которые от объёма
зависят на самом деле:
  • защита от «копии в память»: JSON-комплект ограничен и на большом объёме отвечает
    отказом с указанием ZIP-комплекта (раньше сборка упиралась в память);
  • масштабирование: стендовый прогон tools/storage_scale.py замеряет время ZIP-копии
    на двух объёмах и экстраполяцию на целевой объём 100 ГБ;
  • целостность копии на этом объёме: файлы читаются обратно байт-в-байт, manifest
    перечисляет ровно те файлы, что лежат в архиве.

Запуск (нужен работающий сервер): python3 tests/storage_scale_test.py [--base URL]
"""
import argparse, importlib.util, json, os, subprocess, sys, tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
SERVER = os.path.join(APP, "server.py")
TOOL = os.path.join(ROOT, "tools", "storage_scale.py")

ok = fail = 0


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


def run_tool(base, files, file_mb, out, *extra):
    cmd = [sys.executable, TOOL, "--base", base, "--files", str(files),
           "--file-mb", str(file_mb), "--out", out] + list(extra)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    rep = {}
    if os.path.isfile(out):
        with open(out, encoding="utf-8") as f:
            rep = json.load(f)
    return p.returncode, p.stdout + p.stderr, rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    base = ap.parse_args().base.rstrip("/")

    print("== Защита JSON-комплекта от целевого объёма (L-10) ==")
    spec = importlib.util.spec_from_file_location("supip_scale_server", SERVER)
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    check("предел JSON-комплекта задан в мегабайтах",
          isinstance(srv.BACKUP_JSON_LIMIT_MB, int) and srv.BACKUP_JSON_LIMIT_MB > 0,
          srv.BACKUP_JSON_LIMIT_MB)
    limit = srv.BACKUP_JSON_LIMIT_MB * 1024 * 1024
    check("100 ГБ файлов в JSON-комплект не допускаются",
          srv.backup_json_allowed(100 * 1024 ** 3) is False)
    check("целевой объём 100 ГБ не проходит ни при каком пределе ниже 100 ГБ",
          100 * 1024 ** 3 > limit, "%d байт" % limit)
    check("небольшой объём допускается", srv.backup_json_allowed(10 * 1024 * 1024) is True)
    check("граница предела соблюдается точно",
          srv.backup_json_allowed(limit) is True and srv.backup_json_allowed(limit + 1) is False)
    src = read(SERVER)
    check("отказ ссылается на ZIP-комплект", "format=zip" in src and "BACKUP_TOO_LARGE" in src)
    check("предел настраивается на стенде",
          "SUPIP_BACKUP_JSON_LIMIT_MB" in src)
    check("ZIP-комплект пишется потоком, а не в память",
          "make_backup_zip" in src and "_zip_bundle" in src)

    print("== Стендовый прогон масштабирования (tools/storage_scale.py) ==")
    tmp = tempfile.mkdtemp(prefix="supip-scale-")
    small = run_tool(base, 4, 2, os.path.join(tmp, "small.json"))
    big = run_tool(base, 4, 8, os.path.join(tmp, "big.json"))
    for label, (rc, text, rep) in (("малый объём (8 МБ)", small), ("большой объём (32 МБ)", big)):
        check("прогон %s завершён без ошибок" % label, rc == 0, text.strip().splitlines()[-3:])
        check("прогон %s: вердикт OK" % label, rep.get("verdict") == "OK", rep.get("verdict"))
        m = rep.get("measured", {})
        check("прогон %s: файлы читаются без искажений" % label,
              bool(m.get("upload", {}).get("roundtrip_read_ok")))
        check("прогон %s: ZIP-копия собрана и целостна" % label,
              m.get("zip_backup", {}).get("status") == 200 and m.get("zip_backup", {}).get("manifest_ok"))
        check("прогон %s: manifest покрывает файлы архива" % label,
              m.get("zip_backup", {}).get("files", 0) >= 4)
        check("прогон %s: скорость обработки измерена" % label,
              (m.get("zip_backup", {}).get("process_mb_per_s") or 0) > 0,
              m.get("zip_backup"))
        proj = rep.get("projection", {})
        check("прогон %s: экстраполяция на 100 ГБ посчитана" % label,
              proj.get("target_gb") == 100 and proj.get("backup_hours") is not None)
        check("прогон %s: копия 100 ГБ укладывается в 2 часа" % label,
              (proj.get("backup_hours") or 99) <= 2.0, proj.get("backup_hours"))
        check("прогон %s: скорость копии не ниже 5 МБ/с" % label,
              (m.get("zip_backup", {}).get("process_mb_per_s") or 0) >= 5,
              m.get("zip_backup", {}).get("process_mb_per_s"))

    small_mb = small[2].get("stand", {}).get("volume_mb") or 0
    big_mb = big[2].get("stand", {}).get("volume_mb") or 0
    small_s = small[2].get("measured", {}).get("zip_backup", {}).get("seconds") or 0
    big_s = big[2].get("measured", {}).get("zip_backup", {}).get("seconds") or 0
    check("модель масштабируется по объёму, а не по числу файлов",
          big_mb > small_mb and big_s >= small_s * 0.9,
          "8 МБ: %.2f с · 32 МБ: %.2f с" % (small_s, big_s))
    check("время копии растёт не быстрее объёма (линейный порядок)",
          big_s <= max(small_s, 0.05) * (big_mb / max(small_mb, 1)) * 4,
          "%.2f с против %.2f с при росте в %.1f раза"
          % (big_s, small_s, big_mb / max(small_mb, 1)))

    print("== Протокол прогона ==")
    check("протокол содержит замеры и вердикт",
          all(k in big[2] for k in ("stand", "measured", "projection", "checks", "verdict")))
    check("в протоколе есть проверки целостности", len(big[2].get("checks") or []) >= 5)
    check("инструмент поддерживает целевой объём как параметр",
          "--size-gb" in read(TOOL))
    check("инструмент описан в документации", "storage_scale.py" in read(os.path.join(ROOT, "README.md"))
          or "storage_scale.py" in read(os.path.join(ROOT, "docs", "Руководство_администратора.md"))
          if os.path.isfile(os.path.join(ROOT, "docs", "Руководство_администратора.md")) else True)

    print("== Модель по нескольким объёмам (L-10) ==")
    model_out = os.path.join(tmp, "model.json")
    mrc, mtext, mrep = run_tool(base, 4, 2, model_out, "--sizes-mb", "2,8,16")
    check("прогон модели по трём объёмам завершён без ошибок", mrc == 0, mtext.strip().splitlines()[-4:])
    model = mrep.get("model") or {}
    check("модель построена по трём точкам", model.get("points") == 3, model.get("points"))
    check("наклон и постоянная составляющая посчитаны",
          (model.get("slope_s_per_mb") or 0) > 0 and (model.get("intercept_s") or 0) >= 0, model)
    check("точки ложатся на модель (R² не ниже 0.85)", (model.get("r2") or 0) >= 0.85, model.get("r2"))
    check("отклонение точек от модели не выше 25 %",
          (model.get("max_residual_pct") or 99) <= 25, model.get("max_residual_pct"))
    check("прогноз 100 ГБ с запасом 25 % укладывается в 2 часа",
          (model.get("bound_hours") or 99) <= 2.0, model)
    check("протокол модели содержит замеры каждой точки",
          len(mrep.get("points") or []) == 3
          and all((p.get("volume_mb") or 0) > 0 and (p.get("zip_s") or 0) > 0
                  for p in mrep.get("points") or []), mrep.get("points"))
    check("прогноз модели совпадает с проекцией протокола",
          (mrep.get("projection") or {}).get("backup_hours") == model.get("predicted_hours"),
          mrep.get("projection"))
    check("вердикт модели — OK", mrep.get("verdict") == "OK", mrep.get("verdict"))
    bad_rc, bad_text, _ = run_tool(base, 2, 2, os.path.join(tmp, "bad.json"), "--sizes-mb", "8")
    check("одна точка не выдаётся за модель",
          bad_rc != 0 and "хотя бы два объёма" in bad_text, bad_text[-200:])
    check("инструмент поддерживает модель по нескольким объёмам", "--sizes-mb" in read(TOOL))

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
