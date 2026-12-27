#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""СУП-ИП. Свидетельства критерия AT-18: приёмка на эталонном ПК Windows (ограничение L-01).

До этого набора протокол `installer/reference_acceptance.ps1` оставался файлом «на руках»:
в репозитории не было ни инструмента приёма протокола, ни правила, по которому
трассируемость засчитывает AT-18. Проверяются два звена этого пути.

1. `tools/import_reference_protocol.py` принимает протокол только пригодного качества:
   схема, вердикт, сборка и редакция ОС, разрядность, имя ПК, время прогона, SHA-256
   установщиков, ключевые шаги сценария и совпадение сборки с текущей версией. Любое
   отклонение — отказ с причиной и кодом возврата 2, без записи в хранилище.
2. `tools/trace_build.py` засчитывает AT-18 только по записи индекса принятых
   протоколов для текущей сборки; метка «TR: AT-18» и Windows-прогон CI критерий
   не закрывают.

Запуск: python3 tests/reference_import_test.py (файлы репозитория, без БД и сети).
"""
import copy
import json
import os
import re
import subprocess
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
TOOLS = os.path.join(ROOT, "tools")
IMPORTER = os.path.join(TOOLS, "import_reference_protocol.py")
sys.path.insert(0, TOOLS)
import import_reference_protocol as IMP      # noqa: E402
import trace_build as TB                      # noqa: E402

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


VERSION = IMP.build_version()


def valid_protocol(version=None):
    """Протокол эталонного ПК в том виде, в каком его пишет reference_acceptance.ps1."""
    ver = version or VERSION
    checks = [
        {"name": "скрипт запущен с правами администратора", "ok": True, "detail": ""},
        {"name": "операционная система определена", "ok": True, "detail": "Windows 11 Pro"},
        {"name": "разрядность 64 бита", "ok": True, "detail": ""},
        {"name": "редакция ОС — Windows 10/11", "ok": True, "detail": ""},
        {"name": "свободного места на диске достаточно", "ok": True, "detail": ""},
        {"name": "сигнатура установщика (MZ)", "ok": True, "detail": ""},
        {"name": "тихая установка завершилась", "ok": True, "detail": "код 0"},
        {"name": "служба SUP-IP зарегистрирована", "ok": True, "detail": ""},
        {"name": "служба запущена", "ok": True, "detail": ""},
        {"name": "сервер отвечает по /api/health", "ok": True, "detail": "200"},
        {"name": "версия в реестре совпадает с именем установщика", "ok": True, "detail": ver},
        {"name": "вход администратора", "ok": True, "detail": ""},
        {"name": "порт прослушивается", "ok": True, "detail": "8443"},
        {"name": "HTTPS-сертификат принят", "ok": True, "detail": ""},
        {"name": "восстановление /REPAIR прошло", "ok": True, "detail": ""},
        {"name": "данные сохранились после /REPAIR", "ok": True, "detail": ""},
        {"name": "запуск без параметров отклонён код 4", "ok": True, "detail": ""},
        {"name": "неверный пароль администратора отклонён", "ok": True, "detail": ""},
        {"name": "удаление проходит", "ok": True, "detail": ""},
        {"name": "данные сохранены после удаления", "ok": True, "detail": ""},
        {"name": "повторная установка поверх данных", "ok": True, "detail": ""},
        {"name": "журнал установки записан", "ok": True, "detail": ""},
        {"name": "журнал сервера записан", "ok": True, "detail": ""},
        {"name": "резервная копия создаётся", "ok": True, "detail": ""},
        {"name": "откат из копии проходит", "ok": True, "detail": ""},
        {"name": "деинсталляция оставляет данные", "ok": True, "detail": ""},
        {"name": "сценарий «compact» завершился без провалов", "ok": True, "detail": "код 0"},
    ]
    return {
        "schema": "sup-ip/reference-acceptance/1",
        "version": ver,
        "kind": "приёмка поставки на эталонном ПК (L-01)",
        "os": {"caption": "Microsoft Windows 11 Pro", "version": "10.0.22631",
               "build": "22631", "arch": "64-bit", "workstation": True},
        "host": {"computer": "REF-WS-01", "powershell": "5.1.22621.2506"},
        "installers": {
            "compact": {"path": "C:\\artifacts\\SUP-IP-Setup-%s.exe" % ver,
                        "sha256": "a" * 64},
            "full": {"path": "C:\\artifacts\\SUP-IP-Setup-full-%s.exe" % ver,
                     "sha256": "b" * 64},
            "previous": {"path": "C:\\artifacts\\SUP-IP-Setup-1.55.0.exe",
                         "sha256": "c" * 64},
        },
        "startedUtc": "2027-01-15T08:00:00.0000000Z",
        "finishedUtc": "2027-01-15T08:42:00.0000000Z",
        "counts": {"ok": len(checks), "fail": 0},
        "verdict": "OK",
        "checks": checks,
        "scenarios": [{"schema": "sup-ip/installer-acceptance/1", "scenario": "compact",
                       "appVersion": ver, "verdict": "OK", "checks": []}],
    }


def write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def import_cli(*args):
    p = subprocess.run([sys.executable, IMPORTER] + list(args), capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main():
    print("== AT-18: приём протокола эталонного ПК (L-01) ==")
    check("версия сборки читается из sup-ip/server.py", re.match(r"^\d+\.\d+\.\d+$", VERSION or "") is not None,
          VERSION)
    check("инструмент импорта существует", os.path.isfile(IMPORTER))
    check("скрипт приёмки пишет версию сборки",
          'version     = $appVer' in open(os.path.join(APP, "installer", "reference_acceptance.ps1"),
                                          encoding="utf-8").read())
    check("сценарий установки пишет версию приложения",
          "appVersion =" in open(os.path.join(APP, "tests", "installer_silent_acceptance.ps1"),
                                encoding="utf-8").read())

    # ---------- Приём пригодного протокола ----------
    print("== Приём пригодного протокола ==")
    tmp = tempfile.mkdtemp(prefix="supip-ref-")
    # Исходный протокол заказчика и хранилище свидетельств — разные каталоги:
    # импорт не должен зависеть от того, куда заказчик сохранил файл.
    refdir = os.path.join(tmp, "reference")
    src = os.path.join(tmp, "windows-reference-2027-01-15.json")
    write(src, valid_protocol())
    check("пригодный протокол принимается целиком",
          IMP.check_protocol(valid_protocol(), VERSION) == [], IMP.check_protocol(valid_protocol(), VERSION))
    rc, out = import_cli("--file", src, "--out", refdir)
    check("импорт пригодного протокола завершается кодом 0", rc == 0, out[-400:])
    stored = os.path.join(refdir, "windows-reference-2027-01-15.json")
    check("протокол сохранён в хранилище", os.path.isfile(stored))
    check("решение о приёмке записано рядом с протоколом",
          os.path.isfile(os.path.join(refdir, "windows-reference-2027-01-15.accepted.json")))
    acc = json.load(open(os.path.join(refdir, "windows-reference-2027-01-15.accepted.json"), encoding="utf-8"))
    check("запись приёмки содержит схему, сборку и хеш файла",
          acc.get("schema") == "sup-ip/reference-protocol/1" and acc.get("version") == VERSION
          and re.match(r"^[0-9a-f]{64}$", acc.get("file_sha256") or "") is not None, acc.get("version"))
    check("в записи приёмки зафиксированы ПК, ОС и счётчики",
          acc.get("host") == "REF-WS-01" and "Windows 11" in (acc.get("os") or "")
          and acc.get("counts") == {"ok": len(valid_protocol()["checks"]), "fail": 0}, acc.get("counts"))
    idx = json.load(open(os.path.join(refdir, "index.json"), encoding="utf-8"))
    check("индекс принятых протоколов содержит одну запись",
          idx.get("schema") == "sup-ip/reference-protocols/1" and len(idx.get("records") or []) == 1,
          idx.get("schema"))
    rc, out = import_cli("--file", src, "--out", refdir, "--list")
    check("--list показывает принятый протокол и подтверждение AT-18",
          rc == 0 and "REF-WS-01" in out and "подтверждён" in out, out[-300:])
    rc, out = import_cli("--file", src, "--out", refdir, "--dry-run")
    check("--dry-run не создаёт новых записей",
          rc == 0 and len(json.load(open(os.path.join(refdir, "index.json"), encoding="utf-8"))["records"]) == 1)
    rc, out = import_cli("--file", src, "--out", refdir)
    check("повторный импорт того же файла не дублирует запись",
          rc == 0 and len(json.load(open(os.path.join(refdir, "index.json"), encoding="utf-8"))["records"]) == 1,
          out[-200:])

    # Второй протокол той же датой (другой ПК) не перезаписывает первый.
    other = valid_protocol()
    other["host"]["computer"] = "REF-WS-02"
    other["checks"][0]["name"] = "скрипт запущен с правами администратора (ПК 2)"
    second = os.path.join(tmp, "second.json")
    write(second, other)
    rc, out = import_cli("--file", second, "--out", refdir)
    names = sorted(n for n in os.listdir(refdir) if n.startswith("windows-reference-2027-01-15") and n.endswith(".json")
                   and not n.endswith(".accepted.json"))
    check("протокол второго ПК сохраняется отдельным файлом",
          rc == 0 and "windows-reference-2027-01-15-2.json" in names, names)
    idx = json.load(open(os.path.join(refdir, "index.json"), encoding="utf-8"))
    check("индекс ведёт оба ПК", len(idx["records"]) == 2 and
          {r.get("host") for r in idx["records"]} == {"REF-WS-01", "REF-WS-02"},
          [r.get("host") for r in idx["records"]])

    # ---------- Отказы: протокол не подтверждает AT-18 ----------
    print("== Отказы непригодных протоколов ==")

    def refused_proto(label, bad, needle):
        reasons = IMP.check_protocol(bad, VERSION)
        good = bool(reasons) and any(needle.lower() in r.lower() for r in reasons)
        check(label, good, reasons)
        return bad

    def refused(label, mutate, needle):
        bad = valid_protocol()
        mutate(bad)
        return refused_proto(label, bad, needle)

    def drop(name):
        """Убирает все проверки с шагом в названии: сценарий без него критерий не доказывает."""
        def mutate(p):
            p["checks"] = [c for c in p["checks"] if name not in c["name"].lower()]
        return mutate

    refused("чужая схема протокола отклоняется",
            lambda p: p.update(schema="sup-ip/reference-acceptance/0"), "схема")
    refused("вердикт FAIL отклоняется", lambda p: p.update(verdict="FAIL"), "вердикт")
    refused("провалы в счётчиках отклоняются",
            lambda p: p["counts"].update(fail=2), "провал")
    refused("короткий перечень проверок отклоняется",
            lambda p: p["checks"].__delitem__(slice(0, 10)), "проверок")
    refused("непройденная проверка отклоняется",
            lambda p: p["checks"][5].update(ok=False), "непройденные")
    refused("отсутствие шага установки отклоняется", drop("установк"), "шага «установка»")
    refused("отсутствие регистрации службы отклоняется", drop("служба"), "регистрация службы")
    refused("отсутствие проверки /api/health отклоняется", drop("/api/health"), "health")
    refused("отсутствие восстановления отклоняется", drop("/repair"), "восстановление /repair")
    refused("отсутствие отказа по коду 4 отклоняется", drop("код 4"), "отказ при неполных параметрах")
    refused("отсутствие проверки сохранности данных отклоняется",
            drop("данные сохранены"), "сохранение данных при удалении")
    refused("Windows Server не считается эталонным ПК",
            lambda p: p["os"].update(caption="Microsoft Windows Server 2022 Standard"), "windows 10/11")
    refused("32-битная ОС отклоняется", lambda p: p["os"].update(arch="32-bit"), "64-bit")
    refused("старая сборка ОС отклоняется", lambda p: p["os"].update(build="17763"), "19041")
    refused("серверная редакция ОС (workstation=false) отклоняется",
            lambda p: p["os"].update(workstation=False), "рабочей станции")
    refused("отсутствие имени компьютера отклоняется",
            lambda p: p["host"].update(computer=""), "компьютера")
    refused("отсутствие времени окончания отклоняется",
            lambda p: p.update(finishedUtc=""), "время")
    refused("окончание раньше начала отклоняется",
            lambda p: p.update(finishedUtc="2027-01-15T07:00:00Z"), "раньше начала")
    refused("слишком долгая приёмка отклоняется",
            lambda p: p.update(finishedUtc="2027-01-15T22:00:00Z"), "часов")
    refused("отсутствие SHA-256 установщика отклоняется",
            lambda p: p["installers"]["compact"].update(sha256=""), "sha-256")
    refused("испорченный SHA-256 отклоняется",
            lambda p: p["installers"]["compact"].update(sha256="не хеш"), "sha-256")
    old_proto = valid_protocol("1.40.0")
    old_proto["installers"] = {
        "compact": {"path": "C:\\artifacts\\SUP-IP-Setup-1.40.0.exe", "sha256": "a" * 64},
        "full": {"path": "C:\\artifacts\\SUP-IP-Setup-full-1.40.0.exe", "sha256": "b" * 64},
        "previous": {"path": "C:\\artifacts\\SUP-IP-Setup-1.39.0.exe", "sha256": "c" * 64},
    }
    refused_proto("протокол другой сборки отклоняется", old_proto, "относится к сборке")
    refused("отсутствие сценария установки отклоняется",
            lambda p: p.update(scenarios=[{"scenario": "full"}]), "сценария установки")

    # Отказ по CLI: ничего не записывается.
    bad = valid_protocol()
    bad["os"]["caption"] = "Microsoft Windows Server 2019 Standard"
    bad_path = os.path.join(tmp, "bad.json")
    write(bad_path, bad)
    out_dir = os.path.join(tmp, "refused")
    rc, out = import_cli("--file", bad_path, "--out", out_dir)
    check("CLI отказывает непригодному протоколу с кодом 2", rc == 2, out[-200:])
    check("при отказе каталог свидетельств не создаётся",
          not os.path.isdir(out_dir) or not os.listdir(out_dir), os.listdir(out_dir) if os.path.isdir(out_dir) else [])
    check("причина отказа названа заказчику", "Windows 10/11" in out, out[-300:])
    rc, out = import_cli("--file", os.path.join(tmp, "нет-такого.json"), "--out", out_dir)
    check("отсутствующий файл протокола отклоняется", rc != 0 and "не найден" in out, out[-200:])

    # ---------- Засчитывание AT-18 в реестре ----------
    print("== Засчитывание AT-18 в реестре ==")
    saved = TB.REFERENCE
    single = os.path.join(tmp, "trace-index.json")
    data = json.load(open(os.path.join(refdir, "index.json"), encoding="utf-8"))
    data["records"] = [r for r in data["records"] if r.get("host") == "REF-WS-01"]
    write(single, data)
    try:
        check("без протокола эталонного ПК AT-18 не подтверждён", TB.reference_confirms() is False)
        TB.REFERENCE = single
        check("принятый протокол текущей сборки подтверждает AT-18", TB.reference_confirms() is True)
        check("протокол другой сборки AT-18 не подтверждает", TB.reference_confirms("1.40.0") is False)
        bad_rec = copy.deepcopy(data)
        bad_rec["records"][0]["verdict"] = "FAIL"
        write(single, bad_rec)
        check("запись с вердиктом FAIL не засчитывается",
              TB.reference_confirms() is False and TB.reference_protocols() == [], TB.reference_protocols())
        bad_rec = copy.deepcopy(data)
        bad_rec["records"][0]["counts"] = {"ok": 27, "fail": 3}
        write(single, bad_rec)
        check("запись с провалами не засчитывается", TB.reference_confirms() is False)
        write(single, data)
        check("AT-18 в свидетельствах появляется только по принятому протоколу",
              TB.evidence().get("AT-18") == ["протокол эталонного ПК: windows-reference-2027-01-15.json"],
              TB.evidence().get("AT-18"))
    finally:
        TB.REFERENCE = saved
    check("в репозитории AT-18 остаётся открытым без протокола заказчика",
          TB.reference_confirms() is False and TB.evidence().get("AT-18") is None,
          TB.evidence().get("AT-18"))

    # ---------- Документация ----------
    print("== Документация ==")
    readme = open(os.path.join(APP, "README.md"), encoding="utf-8").read()
    check("руководство описывает импорт протокола эталонного ПК",
          "import_reference_protocol.py" in readme)
    lim = open(os.path.join(ROOT, "tools", "limitations.json"), encoding="utf-8").read()
    check("ограничение L-01 ссылается на импорт протокола",
          "import_reference_protocol.py" in lim)
    acc = open(os.path.join(ROOT, "tools", "run_acceptance.py"), encoding="utf-8").read()
    check("набор включён в приёмочный прогон", "reference_import_test.py" in acc)

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
