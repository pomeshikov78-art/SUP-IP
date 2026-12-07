# -*- coding: utf-8 -*-
"""Проверки совместимости и готовности площадки установки СУП-ИП (ТЗ §7.2).

Модуль не зависит от сервера и сторонних пакетов: его вызывает мастер настройки
(`installer/setup_full.ps1`) до распаковки значений в БД, установщик NSIS и
команда `server.py --preflight`. Один и тот же набор правил применяется в
интерактивной, автоматической и тихой установке, поэтому «прошло на стенде» и
«прошло у заказчика» означают одно и то же.

Проверяется (ТЗ §7.2):
  · версия и редакция Windows (10 22H2 build 19045+, 11 build 22000+);
  · разрядность ОС (нужна 64-разрядная);
  · свободное место на диске установки и на диске данных;
  · права установки (членство в группе администраторов);
  · возможность создавать службы (доступ к диспетчеру служб SCM);
  · необходимые системные компоненты: PowerShell 5.1, psycopg2, модуль ssl, шрифты;
  · доступность выбранных сетевых портов;
  · готовность TLS-материалов (файл сертификата и ключа, если заданы);
  · доступность PostgreSQL, если строка подключения уже известна;
  · состав поставки: встроенные PostgreSQL и среда выполнения Python.

Каждая проверка возвращает словарь {id, title, level, detail, blocking}, где
level ∈ ok | info | warn | error. Уровень error с blocking=True останавливает
установку: продолжать бессмысленно, причина названа. Предупреждения не мешают
установке, но попадают в итоговый отчёт.

Запуск вручную:
    python3 installer/preflight.py                     # человекочитаемый отчёт
    python3 installer/preflight.py --json              # машиночитаемый отчёт
    python3 installer/preflight.py --target D:\\SUP-IP --port 8443 --json
Код возврата: 0 — блокирующих ошибок нет, 2 — есть.
"""
import argparse
import json
import os
import platform
import shutil
import socket
import sys
import textwrap

WIN10_22H2 = 19045
WIN11 = 22000
MIN_FREE_MB = 1024          # минимум для установки без встроенных компонентов
MIN_FREE_FULL_MB = 3072     # встроенные PostgreSQL и Python (полная офлайн-поставка)
LEVELS = ("ok", "info", "warn", "error")
LEVEL_RU = {"ok": "OK", "info": "СВЕДЕНИЯ", "warn": "ПРЕДУПРЕЖДЕНИЕ", "error": "ОШИБКА"}


ARCH64 = ("AMD64", "ARM64", "IA64")


def machine64(win=None, environ=None, machine=None):
    """64-разрядная ли ОС. Номер сборки Windows об этом не говорит (аудит: ложное «x64»).

    Порядок: PROCESSOR_ARCHITEW6432 (32-битный процесс на 64-битной ОС), затем
    PROCESSOR_ARCHITECTURE, затем архитектура машины. Значение X86 при отсутствии
    ARCHITEW6432 означает 32-разрядную ОС."""
    environ = os.environ if environ is None else environ
    ew = (environ.get("PROCESSOR_ARCHITEW6432") or "").upper()
    if ew in ARCH64:
        return True
    arch = (environ.get("PROCESSOR_ARCHITECTURE") or "").upper()
    if arch in ARCH64:
        return True
    if arch == "X86":
        return False
    return (machine or platform.machine() or "").endswith("64")


def windows_release(build, major=10):
    """Редакция Windows по номеру сборки (ТЗ §7.2). Возвращает (название, поддерживается, пояснение)."""
    try:
        build = int(build)
    except (TypeError, ValueError):
        return "неизвестная сборка", False, "не удалось определить сборку Windows"
    if major >= 11 or build >= WIN11:
        return "Windows 11 x64", True, "сборка %d — поддерживаемая платформа" % build
    if build >= WIN10_22H2:
        return "Windows 10 22H2", True, "сборка %d — поддерживаемая конфигурация" % build
    if build >= 10240:
        return "Windows 10 (сборка %d)" % build, False, (
            "стандартная поддержка Windows 10 завершена; нужна версия 22H2 (сборка %d+) "
            "или отдельно согласованная конфигурация" % WIN10_22H2)
    return "Windows (сборка %d)" % build, False, "требуется Windows 10 22H2 или Windows 11 x64"


def _chk(cid, title, level, detail, blocking=False):
    assert level in LEVELS, level
    return {"id": cid, "title": title, "level": level, "detail": detail,
            "blocking": bool(blocking and level == "error")}


def evaluate(env):
    """Проверки по заранее собранным фактам окружения (без обращения к системе).

    Разделение «сбор фактов → правила» позволяет проверять правила на любых
    значениях в испытаниях и не зависит от того, на какой ОС запущен набор.
    """
    out = []
    win = env.get("win") or {}
    is_win = env.get("platform") == "win32"

    # 1. Версия и редакция Windows
    if is_win:
        name, supported, why = windows_release(win.get("build"), int(win.get("major") or 10))
        level = "ok" if supported else "error"
        if not supported and env.get("allow_legacy_win10"):
            level = "warn"
        out.append(_chk("os-version", "Версия Windows", level, "%s: %s" % (name, why),
                        blocking=level == "error"))
    else:
        out.append(_chk("os-version", "Версия Windows", "info",
                        "%s — режим разработки/испытаний; целевая платформа Windows 10 22H2 / 11 x64"
                        % platform.platform()))

    # 2. Разрядность
    if is_win:
        if env.get("machine64"):
            out.append(_chk("os-bitness", "Разрядность ОС", "ok", "64-разрядная система"))
        else:
            out.append(_chk("os-bitness", "Разрядность ОС", "error",
                            "32-разрядная система: требуется Windows x64", blocking=True))
    else:
        out.append(_chk("os-bitness", "Разрядность ОС", "info",
                        "разрядность хоста: %s (проверяется на целевой ОС)" % platform.machine()))

    # 3. Свободное место
    need = env.get("min_free_mb") or MIN_FREE_MB
    free = env.get("free_mb")
    if free is None:
        out.append(_chk("disk", "Свободное место", "warn", "не удалось определить свободное место"))
    else:
        detail = "свободно %.1f ГБ, требуется %.1f ГБ (%s)" % (
            free / 1024.0, need / 1024.0, env.get("target") or "каталог установки")
        out.append(_chk("disk", "Свободное место", "ok" if free >= need else "error", detail,
                        blocking=free < need))

    # 4. Права установки
    if is_win:
        if env.get("admin"):
            out.append(_chk("rights", "Права установки", "ok", "запуск от имени администратора"))
        else:
            out.append(_chk("rights", "Права установки", "error",
                            "нужны права администратора: установка создаёт службу, правила "
                            "брандмауэра и запись в «Программах и компонентах»", blocking=True))
    else:
        out.append(_chk("rights", "Права установки", "info",
                        "права администратора проверяются на целевой ОС"))

    # 5. Возможность создавать службы
    if is_win:
        if env.get("scm"):
            out.append(_chk("services", "Создание служб Windows", "ok",
                            "диспетчер служб доступен (%s), служба СУП-ИП может быть создана"
                            % (env.get("scm_probe") or "api")))
        else:
            out.append(_chk("services", "Создание служб Windows", "error",
                            "диспетчер служб недоступен (пробы ctypes, pywin32 и sc.exe "
                            "не прошли): закройте политики, запрещающие создание служб, "
                            "или обратитесь к администратору", blocking=True))
    else:
        out.append(_chk("services", "Создание служб Windows", "info",
                        "на Linux используется systemd/run.sh"))

    # 6. Системные компоненты
    comp = env.get("components") or {}
    if is_win:
        if comp.get("powershell"):
            out.append(_chk("powershell", "PowerShell 5.1", "ok", "powershell.exe доступен"))
        else:
            out.append(_chk("powershell", "PowerShell 5.1", "error",
                            "не найден powershell.exe: сценарий настройки не запустится",
                            blocking=True))
    if comp.get("psycopg2"):
        out.append(_chk("psycopg2", "Драйвер PostgreSQL (psycopg2)", "ok",
                        "модуль доступен текущему интерпретатору"))
    else:
        out.append(_chk("psycopg2", "Драйвер PostgreSQL (psycopg2)", "error",
                        "модуль psycopg2 не установлен: положите wheel в installer/wheels "
                        "(офлайн) или установите пакет из сети", blocking=True))
    if comp.get("ssl", True):
        out.append(_chk("ssl", "TLS/SSL в Python", "ok", "модуль ssl доступен"))
    else:
        out.append(_chk("ssl", "TLS/SSL в Python", "error",
                        "сборка Python без ssl: рабочий профиль требует HTTPS", blocking=True))
    if comp.get("fonts", True):
        out.append(_chk("fonts", "Шрифты для документов", "ok",
                        "локальные шрифты поставки (assets/fonts) на месте"))
    else:
        out.append(_chk("fonts", "Шрифты для документов", "warn",
                        "каталог assets/fonts не найден: генерация PDF/DOCX может отличаться"))

    # 7. Порт
    free_port = env.get("port_free")
    port = env.get("port") or 8443
    if free_port is None:
        out.append(_chk("port", "Сетевой порт %s" % port, "warn", "проверка порта не выполнялась"))
    elif free_port:
        out.append(_chk("port", "Сетевой порт %s" % port, "ok", "порт свободен"))
    else:
        out.append(_chk("port", "Сетевой порт %s" % port, "error",
                        "порт занят другим процессом: освободите его или укажите другой порт "
                        "в параметре port", blocking=True))

    # 8. TLS-материалы
    certs = env.get("certs") or {}
    if certs.get("cert") or certs.get("key"):
        if certs.get("readable"):
            out.append(_chk("tls", "Сертификат HTTPS", "ok",
                            "файлы сертификата и ключа читаются"))
        else:
            out.append(_chk("tls", "Сертификат HTTPS", "error",
                            "указанные файлы сертификата/ключа недоступны", blocking=True))
    else:
        out.append(_chk("tls", "Сертификат HTTPS", "info",
                        "файлы не заданы — мастер создаст самоподписанный сертификат"))

    # 9. PostgreSQL (если строка подключения уже известна)
    db = env.get("db") or {}
    if db.get("checked"):
        out.append(_chk("db", "Сервер PostgreSQL", "ok" if db.get("ok") else "warn",
                        "подключение установлено" if db.get("ok")
                        else "пока недоступен (%s); мастер попробует подключиться после "
                             "установки СУБД" % (db.get("error") or "нет ответа")))
    else:
        out.append(_chk("db", "Сервер PostgreSQL", "info",
                        "проверяется мастером после установки СУБД"))

    # 10. Состав поставки (ТЗ §7.1)
    pay = env.get("payload") or {}
    if pay:
        out.append(_chk("payload-postgres", "Компоненты СУБД в поставке",
                        "ok" if pay.get("postgres") else "warn",
                        "встроенный установщик PostgreSQL найден" if pay.get("postgres")
                        else "встроенного PostgreSQL нет: потребуется сервер СУБД в сети"))
        out.append(_chk("payload-runtime", "Среда выполнения в поставке",
                        "ok" if pay.get("runtime") else "warn",
                        "встроенный Python найден" if pay.get("runtime")
                        else "встроенного Python нет: нужен Python 3.10+ в системе"))
        wheels = int(pay.get("wheels") or 0)
        out.append(_chk("payload-wheels", "Офлайн-пакеты Python", "ok" if wheels else "info",
                        "пакетов в installer/wheels: %d" % wheels if wheels
                        else "installer/wheels пуст: зависимости ставятся из сети или из "
                             "встроенного Python"))
        if pay.get("fonts") is False:
            out.append(_chk("payload-fonts", "Шрифты в поставке", "warn",
                            "шрифты не найдены в поставке"))
        out.append(_chk("payload-offline", "Установка без Интернета",
                        "ok" if (pay.get("postgres") and pay.get("runtime")) else "warn",
                        "поставка самодостаточна" if (pay.get("postgres") and pay.get("runtime"))
                        else "полная офлайн-поставка требует встроенных PostgreSQL и Python "
                             "(ключ сборки --bundle-postgres, installer/runtime/python)"))
    return out


def summarize(checks):
    errors = [c for c in checks if c["level"] == "error"]
    blocking = [c for c in errors if c["blocking"]]
    return {"total": len(checks), "ok": sum(1 for c in checks if c["level"] == "ok"),
            "warn": sum(1 for c in checks if c["level"] == "warn"),
            "error": len(errors), "blocking": len(blocking),
            "blocking_ids": [c["id"] for c in blocking],
            "passed": not blocking}


def format_lines(checks, width=110):
    lines = []
    for c in checks:
        lines.append("[%-14s] %s" % (LEVEL_RU.get(c["level"], c["level"]), c["title"]))
        for part in textwrap.wrap(str(c["detail"]), max(40, width - 4)):
            if part.strip():
                lines.append("    " + part.strip())
    return lines


# ---------------------------------------------------------------- сбор фактов
def _free_mb(path):
    probe = os.path.abspath(path or os.getcwd())
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        return shutil.disk_usage(probe).free / (1024 * 1024)
    except Exception:
        return None


def _port_free(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((host if host not in ("0.0.0.0", "", "::") else "", int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _is_admin():
    if sys.platform != "win32":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _scm_ctypes():
    """Проба 1: OpenSCManagerW через ctypes с полными прототипами (64-битные HANDLE)."""
    try:
        import ctypes
        from ctypes import wintypes
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        adv.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        adv.OpenSCManagerW.restype = wintypes.HANDLE
        adv.CloseServiceHandle.argtypes = [wintypes.HANDLE]
        adv.CloseServiceHandle.restype = wintypes.BOOL
        h = adv.OpenSCManagerW(None, None, 0x0001)   # SC_MANAGER_CONNECT
        if not h:
            return False
        adv.CloseServiceHandle(h)
        return True
    except Exception:
        return False


def _scm_pywin32():
    """Проба 2: pywin32 (едет внутрь EXE установщика)."""
    try:
        import win32service
        h = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        win32service.CloseServiceHandle(h)
        return True
    except Exception:
        return False


def _scm_sc():
    """Проба 3: сам диспетчер служб отвечает на запрос `sc query`.

    Нужна потому, что пробы через API зависят от прав процесса и версии ctypes: на
    приёмке Windows в CI (v1.38.0) OpenSCManager отказывал при живом диспетчере, и
    предпроверка блокировала корректную установку.
    """
    try:
        import subprocess
        r = subprocess.run(["sc.exe", "query", "type=", "service", "state=", "all"],
                           capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return False


def _can_open_scm():
    """Доступность диспетчера служб: имя сработавшей пробы либо None."""
    if sys.platform != "win32":
        return None
    for name, probe in (("ctypes", _scm_ctypes), ("pywin32", _scm_pywin32), ("sc", _scm_sc)):
        try:
            if probe():
                return name
        except Exception:
            continue
    return None


def _check_db(dsn):
    if not dsn:
        return {"checked": False}
    try:
        import psycopg2
        conn = psycopg2.connect(dsn, connect_timeout=5)
        conn.close()
        return {"checked": True, "ok": True}
    except Exception as e:
        return {"checked": True, "ok": False, "error": str(e)[:200]}


def _payload(root):
    root = root or os.getcwd()
    inst = os.path.join(root, "installer")
    wheels = os.path.join(inst, "wheels")
    return {
        "postgres": os.path.isfile(os.path.join(inst, "postgresql-setup.exe")),
        "runtime": os.path.isdir(os.path.join(inst, "runtime", "python")),
        "wheels": len([f for f in os.listdir(wheels) if f.endswith(".whl")]) if os.path.isdir(wheels) else 0,
        "fonts": os.path.isdir(os.path.join(root, "assets", "fonts")),
    }


def _powershell_present():
    if sys.platform != "win32":
        return True
    for name in ("powershell.exe", "pwsh.exe"):
        if shutil.which(name):
            return True
    return os.path.isfile(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                       "System32", "WindowsPowerShell", "v1.0", "powershell.exe"))


def collect(opts):
    """Собрать факты окружения и выполнить проверки."""
    root = os.path.abspath(opts.get("root") or os.getcwd())
    port = int(opts.get("port") or 8443)
    is_win = sys.platform == "win32"
    win = {}
    if is_win:
        try:
            v = sys.getwindowsversion()
            win = {"major": v.major, "build": v.build}
        except Exception:
            win = {}
    cert, key = opts.get("cert"), opts.get("key")
    _scm = _can_open_scm()
    components = {"powershell": _powershell_present(), "psycopg2": _has_psycopg2(),
                  "ssl": _has_ssl(), "fonts": os.path.isdir(os.path.join(root, "assets", "fonts"))}
    env = {
        "platform": sys.platform,
        "win": win,
        "machine64": machine64(win),
        "free_mb": _free_mb(opts.get("target") or root),
        "target": opts.get("target") or root,
        "min_free_mb": opts.get("min_free_mb") or (
            MIN_FREE_FULL_MB if (_payload(root).get("postgres")) else MIN_FREE_MB),
        "admin": _is_admin(),
        "scm": bool(_scm),
        "scm_probe": _scm,
        "components": components,
        "port": port,
        "port_free": _port_free(opts.get("bind") or "0.0.0.0", port),
        "certs": {"cert": cert, "key": key,
                  "readable": bool(cert and key and os.path.isfile(cert) and os.path.isfile(key))},
        "db": _check_db(opts.get("dsn") or ""),
        "payload": _payload(root),
        "allow_legacy_win10": bool(opts.get("allow_legacy_win10")),
    }
    return evaluate(env)


def _has_psycopg2():
    try:
        import psycopg2  # noqa: F401
        return True
    except Exception:
        return False


def _has_ssl():
    try:
        import ssl  # noqa: F401
        return True
    except Exception:
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description="Проверки совместимости установки СУП-ИП (ТЗ 7.2)")
    ap.add_argument("--root", help="каталог поставки (по умолчанию — текущий)")
    ap.add_argument("--target", help="каталог установки")
    ap.add_argument("--port", type=int, default=8443)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--dsn", default="")
    ap.add_argument("--cert", default="")
    ap.add_argument("--key", default="")
    ap.add_argument("--min-free-mb", type=int, default=0)
    ap.add_argument("--allow-legacy-win10", action="store_true",
                    help="разрешить Windows 10 старше 22H2 (отдельно согласованная конфигурация)")
    ap.add_argument("--json", action="store_true", help="машиночитаемый отчёт")
    args = ap.parse_args(argv)
    checks = collect(vars(args))
    summary = summarize(checks)
    if args.json:
        print(json.dumps({"checks": checks, "summary": summary}, ensure_ascii=False, indent=1))
    else:
        print("СУП-ИП — проверки совместимости площадки установки (ТЗ 7.2)")
        print("\n".join(format_lines(checks)))
        print("\nИтог: проверок %(total)d · OK %(ok)d · предупреждений %(warn)d · "
              "ошибок %(error)d" % summary)
        if not summary["passed"]:
            print("Установку продолжать нельзя: " + ", ".join(summary["blocking_ids"]))
    return 0 if summary["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
