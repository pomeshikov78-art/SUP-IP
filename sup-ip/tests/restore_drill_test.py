#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Испытания учебного восстановления из копии (AT-05, AT-06).

Критерии приёмки требуют не «наличия кнопки восстановления», а доказательств:
  • AT-05 — копия проходит проверку и тестовое восстановление;
  • AT-06 — БД, файлы, версии и конфигурация сверены; частичного состояния нет.

Набор прогоняет учебное восстановление на живом сервере (tools/restore_drill.py)
и проверяет протокол прогона, а также то, что сервер устроен так, как заявлено:
  • восстановление сверяет manifest до изменений (иначе копия «пройдёт» проверку,
    уже испортив данные);
  • файлы публикуются атомарно и откатываются при ошибке;
  • повреждённый и обрезанный архивы дают код отказа, а не внутреннюю ошибку;
  • производные кэши (панель стоимости), ключованные ревизией, сбрасываются —
    иначе после восстановления в интерфейсе остаются удалённые проекты.

Свидетельство критериев AT-05 и AT-06.
TR: AT-05
TR: AT-06

Запуск (нужен работающий сервер): python3 tests/restore_drill_test.py [--base URL]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
TOOL = os.path.join(ROOT, "tools", "restore_drill.py")
SERVER = os.path.join(APP, "server.py")
ACCEPT = os.path.join(ROOT, "tools", "run_acceptance.py")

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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()

    print("== Учебное восстановление из копии (AT-05, AT-06) ==")
    check("инструмент учебного восстановления существует", os.path.isfile(TOOL), TOOL)

    out = os.path.join(tempfile.mkdtemp(prefix="drill-test-"), "restore-drill.json")
    p = subprocess.run([sys.executable, TOOL, "--base", a.base.rstrip("/"), "--out", out],
                       capture_output=True, text=True, timeout=900)
    text = (p.stdout or "") + (p.stderr or "")
    check("прогон завершился успешно", p.returncode == 0, text[-400:])
    failed_lines = [l for l in text.splitlines() if l.strip().startswith("FAIL")]
    check("в прогоне нет провалов", not failed_lines and "Вердикт: OK" in text, failed_lines[:3])
    check("протокол прогона записан", os.path.isfile(out), out)
    proto = {}
    if os.path.isfile(out):
        proto = json.loads(read(out))

    check("схема протокола прогона", proto.get("schema") == "sup-ip/restore-drill/1", proto.get("schema"))
    check("вердикт прогона OK", proto.get("verdict") == "OK", proto.get("verdict"))
    check("в протоколе ноль провалов", (proto.get("counts") or {}).get("fail") == 0, proto.get("counts"))

    # AT-05: сам комплект и его проверка.
    b = proto.get("backup") or {}
    check("AT-05: зафиксирован размер и хеш комплекта",
          int(b.get("bytes") or 0) > 1000 and bool(re.match(r"^[0-9a-f]{64}$", b.get("sha256") or "")),
          b.get("sha256"))
    check("AT-05: зафиксирована контрольная сумма таблиц", bool(re.match(r"^[0-9a-f]{64}$", b.get("tablesSha256") or "")))
    check("AT-05: зафиксирована контрольная сумма конфигурации",
          bool(re.match(r"^[0-9a-f]{64}$", b.get("configSha256") or "")))
    check("AT-05: комплект содержит файлы хранилища", int(b.get("files") or 0) > 0, b.get("files"))

    # AT-06: восстановление сверено с исходным состоянием.
    r = proto.get("restore") or {}
    check("AT-06: число записей после восстановления совпало", r.get("recordsMatch") is True, r)
    check("AT-06: содержимое таблиц совпало построчно", r.get("contentMatch") is True, r)
    check("AT-06: файлы хранилища совпали", r.get("filesMatch") is True, r)
    check("AT-06: конфигурация совпала", r.get("configMatch") is True, r)
    check("AT-06: восстановление сообщает состояние сессии", "relogin" in r, r.get("relogin"))
    m = proto.get("mutations") or {}
    check("изменение между копией и восстановлением было внесено",
          isinstance(m.get("projectId"), str) and (m.get("projectsAfter") or 0) > (m.get("projectsBefore") or 0), m)

    # AT-06: частичного состояния нет — оба вида повреждения отвергнуты без изменений.
    c = proto.get("corruption") or {}
    check("AT-06: подменённый комплект отвергнут кодом повреждения", c.get("code") == "BACKUP_CORRUPT", c.get("code"))
    check("AT-06: HTTP-код отказа в диапазоне 4xx", 400 <= int(c.get("httpStatus") or 0) < 500, c.get("httpStatus"))
    check("AT-06: после отказа записи не изменились", c.get("recordsUnchanged") is True)
    check("AT-06: после отказа файлы не изменились", c.get("filesUnchanged") is True)
    check("AT-06: обрезанный архив отвергнут без внутренней ошибки",
          int(c.get("truncatedHttpStatus") or 500) < 500, c.get("truncatedHttpStatus"))
    # Обрезанный архив не открывается как ZIP вовсе — это BACKUP_BAD; повреждение
    # внутри валидного архива — BACKUP_CORRUPT. Оба кода — отказ, а не 500.
    check("AT-06: код отказа по обрезанному архиву — повреждение",
          c.get("truncatedCode") in ("BACKUP_CORRUPT", "BACKUP_BAD"), c.get("truncatedCode"))

    checks = proto.get("checks") or []
    check("в протоколе не меньше 20 проверок", len(checks) >= 20, len(checks))
    check("все проверки протокола пройдены", all(ch.get("ok") is True for ch in checks))

    # Устройство сервера: проверки до изменений, атомарная публикация файлов, сброс кэшей.
    srv = read(SERVER)
    check("восстановление сверяет manifest до изменений",
          "manifest.json" in srv and "BACKUP_CORRUPT" in srv)
    check("файлы публикуются атомарно с откатом",
          "_swap_files_dir" in srv and "_rollback_files_dir" in srv)
    check("восстановление выполняется одной транзакцией",
          "restore_backup_zip" in srv and "conn.rollback()" in srv)
    check("повреждённый архив превращается в код отказа, а не во внутреннюю ошибку",
          "zipfile.BadZipFile" in srv and "zlib.error" in srv)
    check("сброс восстановления чистит производные кэши, ключованные ревизией",
          "_drop_rev_caches" in srv and '_BY_REV' in srv)
    check("кэш стоимости действительно попадает под сброс",
          os.path.isfile(os.path.join(APP, "deep_cost.py")) and
          "COST_BY_REV" in read(os.path.join(APP, "deep_cost.py")))

    # Набор входит в приёмку и связан с критериями.
    self_txt = read(os.path.abspath(__file__))
    check("набор помечен как свидетельство AT-05", re.search(r"^TR: AT-05$", self_txt, flags=re.M) is not None)
    check("набор помечен как свидетельство AT-06", re.search(r"^TR: AT-06$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "restore_drill_test.py" in read(ACCEPT))

    # Инструмент отказывает, если сервер недоступен (иначе протокол был бы фиктивным).
    bad = subprocess.run([sys.executable, TOOL, "--base", "http://127.0.0.1:1", "--out", ""],
                         capture_output=True, text=True, timeout=120)
    check("без доступного сервера прогон не выдаёт вердикт",
          bad.returncode != 0 and "Вердикт: OK" not in ((bad.stdout or "") + (bad.stderr or "")),
          bad.returncode)

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
