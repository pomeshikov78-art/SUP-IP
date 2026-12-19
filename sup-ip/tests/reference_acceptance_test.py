#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Испытания приёмки поставки на эталонном ПК (L-01).

CI проверяет установку только на Windows Server, а отдельного протокола на рабочей
станции Windows 10/11 x64 не было. Проверяется генератор такого протокола:
  • сценарий приёмки требует прав администратора и 64-битной ОС и отказывает
    с кодом 2, если предпосылки не выполнены (иначе протокол был бы недостоверным);
  • протокол содержит то, без чего его нельзя приложить к ПМИ: редакцию и сборку ОС,
    хеши установщиков, время начала и окончания, перечень проверок и вердикт;
  • протокол не содержит паролей: секреты передаются установщику, но в файл не попадают;
  • сценарии покрывают установку, восстановление, обновление поверх предыдущей версии,
    удаление и вариант «СУБД внутри установщика»;
  • CI формирует тот же машинночитаемый протокол, что и эталонный ПК.

Запуск: python3 tests/reference_acceptance_test.py
"""
import json
import os
import re
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
REF = os.path.join(APP, "installer", "reference_acceptance.ps1")
SILENT = os.path.join(APP, "tests", "installer_silent_acceptance.ps1")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "build.yml")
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


def braces_balanced(text):
    """Грубая проверка парности фигурных скобок вне строк и комментариев PowerShell."""
    depth = 0
    i = 0
    quote = None
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                # В PowerShell обратная кавычка экранирует символ внутри строки.
                if i > 0 and text[i - 1] == "`":
                    pass
                else:
                    quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1] == "\n"):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0


def main():
    print("== Генератор протокола приёмки на эталонном ПК (L-01) ==")
    check("скрипт приёмки на эталонном ПК существует", os.path.isfile(REF), REF)
    check("набор тихой приёмки установщика существует", os.path.isfile(SILENT), SILENT)
    ref = read(REF)
    silent = read(SILENT)

    # Параметры запуска: без них сценарий невозможно воспроизвести на другом ПК.
    for name in ("$Installer", "$FullInstaller", "$PreviousInstaller", "$OutDir", "$SkipFull"):
        check("параметр " + name + " объявлен", name in ref)

    # Предпосылки: приёмка без прав администратора невозможна — скрипт обязан отказать.
    check("проверяются права администратора",
          "WindowsBuiltInRole]::Administrator" in ref)
    check("отказ без прав администратора с кодом 2",
          re.search(r"if \(-not \$isAdmin\)[\s\S]{0,400}?exit 2", ref) is not None)
    check("проверяется 64-битная разрядность", "Is64BitOperatingSystem" in ref)
    check("проверяется редакция ОС (Windows 10/11 или Server)",
          "Windows 10|Windows 11" in ref and "Windows Server" in ref)
    check("проверяется свободное место на диске", "Get-PSDrive" in ref)
    check("проверяется сигнатура установщика (MZ)", "0x4D" in ref and "0x5A" in ref)

    # Протокол пригоден для приложения к ПМИ.
    for key in ('schema      = "sup-ip/reference-acceptance/1"', "startedUtc", "finishedUtc",
                "counts      =", "verdict     =", "checks      =", "scenarios   ="):
        check("протокол содержит поле " + key.split("=")[0].strip(), key in ref)
    check("в протокол пишется редакция и сборка ОС",
          "caption     = $caption" in ref and "build       = $build" in ref)
    check("в протокол пишутся SHA-256 установщиков",
          ref.count("sha256 = (Sha $") >= 3)
    check("протокол сохраняется в JSON и в текстовом виде",
          "ConvertTo-Json" in ref and "windows-reference-" in ref)

    # Сценарии приёмки.
    check("сценарий установки/восстановления/удаления вызывается",
          '"compact" "compact"' in ref or 'exist" "compact"' in ref)
    check("проверяется обновление поверх предыдущей версии",
          "PreviousInstaller" in ref and "версия изменилась после обновления" in ref)
    check("после обновления проверяется сохранность данных",
          "данные сохранены при обновлении" in ref)
    check("после обновления проверяется удаление",
          "после обновления удаление проходит" in ref)
    check("сценарий «СУБД внутри установщика» предусмотрен",
          '"auto" "full"' in ref and "SkipFull" in ref)
    check("проверяется здоровье сервера по HTTPS", "/api/health" in ref)
    check("в PowerShell 5.1 отключается только проверка цепочки сертификата",
          "ServerCertificateValidationCallback" in ref)

    # Секреты не попадают в протокол.
    proto_part = ref[ref.find("$proto = [ordered]@"):]
    check("пароли не включаются в протокол",
          "$AdminPassword" not in proto_part and "$SuperPassword" not in proto_part)
    check("секреты передаются только параметрами установщика",
          "/ADMINPASS=$AdminPassword" in ref and "/PGSUPERPASS=$SuperPassword" in ref)

    # Тот же машинночитаемый протокол формирует и CI-приёмка установщика.
    check("тихая приёмка умеет писать JSON-протокол",
          "[string]$JsonOut = " in silent and "sup-ip/installer-acceptance/1" in silent)
    check("тихая приёмка пишет хеш установщика и редакцию ОС",
          "sha256 = (Get-FileHash" in silent and "caption = [string]$osInfo.Caption" in silent)
    check("тихая приёмка помечает сценарий",
          "$Scenario = " in silent and "scenario = $Scenario" in silent)
    check("пароли не попадают в JSON тихой приёмки",
          "$AdminPassword" not in silent[silent.find("$proto = [ordered]@"):])

    # Синтаксическая целостность скриптов (без PowerShell в контейнере).
    check("фигурные скобки в скрипте эталонного ПК парны", braces_balanced(ref))
    check("фигурные скобки в скрипте тихой приёмки парны", braces_balanced(silent))
    check("скрипт эталонного ПК возвращает код 0 при успехе", ref.rstrip().endswith("exit 0"))

    # CI формирует протокол приёмки установщика и сохраняет его артефактом.
    wf = read(WORKFLOW)
    check("CI передаёт -JsonOut в приёмку установщика", "-JsonOut" in wf)
    check("CI сохраняет JSON-протокол артефактом", "windows-acceptance.json" in wf)

    # Набор включён в приёмку.
    check("набор включён в приёмочный прогон", "reference_acceptance_test.py" in read(ACCEPT))

    # Документация: инженер должен знать, как получить протокол.
    gen = os.path.join(ROOT, "tools", "make_docs.py")
    check("руководство администратора описывает приёмку на эталонном ПК",
          os.path.isfile(gen) and "reference_acceptance.ps1" in read(gen), "нет раздела в make_docs.py")

    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
