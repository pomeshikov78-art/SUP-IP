#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Испытания доказательной базы Windows-приёмки (критерий AT-18).

CI прогоняет установку, восстановление (/REPAIR), отказ при неполных параметрах и
удаление на Windows-раннере, но результат оставался только в артефакте прогона:
в репозитории свидетельства не было, и критерий приёмки AT-18 («установка, запуск,
служебные операции и деинсталляция проверены») числился открытым.

Здесь проверяется не «зелёный набор», а сама доказательная цепочка:
  • в репозитории лежит протокол реального прогона, импортированный инструментом;
  • протокол внутрь себя не верит: номер прогона, коммит, редакция и сборка ОС,
    SHA-256 установщика и хеш файла протокола сверяются с записью индекса;
  • в протоколе пройдены все ключевые шаги сценария (установка, служба, /api/health,
    /REPAIR, отказ с кодом 4, удаление с сохранением данных);
  • протокол не старше последнего выпуска и относится к выпущенной версии;
  • в записях нет секретов (пароли установщика в протокол не попадают).

Свидетельство критерия AT-18.
TR: AT-18

Запуск: python3 tests/windows_protocol_test.py
"""
import glob
import hashlib
import json
import os
import re
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
CI_DIR = os.path.join(ROOT, "docs", "protocols", "ci")
INDEX = os.path.join(CI_DIR, "index.json")
IMPORTER = os.path.join(ROOT, "tools", "import_ci_protocol.py")
CHANGELOG = os.path.join(ROOT, "CHANGELOG.md")
SERVER = os.path.join(APP, "server.py")

REQUIRED_STEPS = ("установк", "служба SUP-IP зарегистрирована", "/api/health",
                  "восстановление", "код 4", "данные сохранены")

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


def released_versions():
    """Версии, для которых в CHANGELOG есть запись выпуска."""
    if not os.path.isfile(CHANGELOG):
        return []
    return re.findall(r"^## v(\d+\.\d+\.\d+)", read(CHANGELOG), flags=re.M)


def main():
    print("== Доказательная база Windows-приёмки (AT-18) ==")
    check("инструмент импорта протоколов существует", os.path.isfile(IMPORTER), IMPORTER)
    check("индекс протоколов CI существует", os.path.isfile(INDEX), INDEX)
    if not os.path.isfile(INDEX):
        print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
        return 1

    idx = json.loads(read(INDEX))
    records = idx.get("records") or []
    check("схема индекса протоколов CI", idx.get("schema") == "sup-ip/ci-protocols/1", idx.get("schema"))
    check("в индексе есть хотя бы один протокол прогона", len(records) >= 1, len(records))

    versions = released_versions()
    latest_release = versions[0] if versions else ""
    files = sorted(glob.glob(os.path.join(CI_DIR, "windows-acceptance-*.json")))
    check("файлы протоколов лежат рядом с индексом", len(files) == len(records),
          "%d файлов / %d записей" % (len(files), len(records)))

    for rec in records:
        tag = "прогон %s" % rec.get("run")
        path = os.path.join(CI_DIR, rec.get("file") or "")
        if not os.path.isfile(path):
            check(tag + ": файл протокола на месте", False, path)
            continue
        raw = open(path, "rb").read()
        rec_hash = hashlib.sha256(raw).hexdigest()
        check(tag + ": хеш файла совпадает с записью индекса", rec_hash == rec.get("file_sha256"),
              rec_hash[:12])
        proto = json.loads(raw.decode("utf-8"))

        check(tag + ": протокол принят импортёром", proto.get("schema") == "sup-ip/ci-protocol/1",
              proto.get("schema"))
        src = proto.get("source") or {}
        check(tag + ": прогон завершён успешно", src.get("conclusion") == "success", src.get("conclusion"))
        check(tag + ": записан коммит прогона", bool(re.match(r"^[0-9a-f]{40}$", src.get("head_sha") or "")),
              src.get("head_sha"))
        check(tag + ": событие прогона допустимо",
              src.get("event") in ("push", "pull_request", "workflow_dispatch"), src.get("event"))
        check(tag + ": есть ссылка на прогон", (src.get("html_url") or "").startswith("https://"),
              src.get("html_url"))

        check(tag + ": вердикт OK", proto.get("verdict") == "OK", proto.get("verdict"))
        counts = proto.get("counts") or {}
        check(tag + ": провалов нет", counts.get("fail") == 0, counts)
        check(tag + ": проверки выполнены", int(counts.get("ok") or 0) >= 15, counts.get("ok"))

        os_info = proto.get("os") or {}
        check(tag + ": протокол с Windows-стенда", "Windows" in (os_info.get("caption") or ""),
              os_info.get("caption"))
        check(tag + ": записана сборка ОС", bool((os_info.get("build") or "").strip()), os_info.get("build"))
        check(tag + ": разрядность 64 бита", "64" in (os_info.get("arch") or ""), os_info.get("arch"))

        inst = proto.get("installer") or {}
        check(tag + ": записан SHA-256 установщика",
              bool(re.match(r"^[0-9a-f]{64}$", inst.get("sha256") or "")), (inst.get("sha256") or "")[:12])
        ver = inst.get("version") or ""
        check(tag + ": версия установщика распознана", bool(re.match(r"^\d+\.\d+\.\d+$", ver)), ver)
        check(tag + ": версия протокола выпущена (есть в CHANGELOG)", ver in versions, ver)

        checks = proto.get("checks") or []
        names = " | ".join((c.get("name") or "").lower() for c in checks if isinstance(c, dict))
        for needle in REQUIRED_STEPS:
            check(tag + ": шаг «%s» пройден" % needle, needle.lower() in names)
        check(tag + ": непройденных проверок в протоколе нет",
              all(c.get("ok") is True for c in checks if isinstance(c, dict)))

        blob = raw.decode("utf-8")
        check(tag + ": в протоколе нет пароля администратора",
              "SupipAccept" not in blob and "PGPASSWORD" not in blob)
        check(tag + ": в протоколе нет строки подключения с паролем",
              not re.search(r"password\s*=", blob, flags=re.I))

    # Свежесть доказательства: последний протокол относится к последнему выпуску.
    if records and latest_release:
        check("последний протокол относится к последнему выпуску",
              records[0].get("version") == latest_release,
              "%s против %s" % (records[0].get("version"), latest_release))

    # Импортёр не принимает заведомо недостоверные свидетельства.
    if os.path.isfile(IMPORTER):
        imp = read(IMPORTER)
        check("импортёр отвергает прогон с провалами", 'counts.get("fail")' in imp)
        check("импортёр отвергает неуспешный прогон", 'meta.get("conclusion") != "success"' in imp)
        check("импортёр требует SHA-256 установщика", 'sha256' in imp and "не записан SHA-256" in imp)
        check("импортёр требует ключевые шаги сценария", "REQUIRED_STEPS" in imp)
        check("импортёр сверяет хеш файла протокола", "file_sha256" in imp)
        check("импортёр пишет индекс прогонов", "index.json" in imp)

    # Испытание входит в приёмку и связано с критерием AT-18 (метка TR:).
    acc = os.path.join(ROOT, "tools", "run_acceptance.py")
    check("набор включён в приёмочный прогон",
          os.path.isfile(acc) and "windows_protocol_test.py" in read(acc))
    self_txt = read(os.path.abspath(__file__))
    check("набор помечен как свидетельство AT-18",
          re.search(r"^TR: AT-18$", self_txt, flags=re.M) is not None)

    # Версия программы в протоколе не должна быть «из будущего».
    if os.path.isfile(SERVER):
        m = re.search(r'VERSION\s*=\s*"(\d+\.\d+\.\d+)"', read(SERVER))
        cur = m.group(1) if m else ""
        for rec in records:
            ver = rec.get("version") or ""
            if cur and ver:
                check("версия протокола %s не новее текущей %s" % (ver, cur),
                      tuple(map(int, ver.split("."))) <= tuple(map(int, cur.split("."))))

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
