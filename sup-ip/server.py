#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП — программная система управления проектами инженерного подразделения.
Серверная часть (единое ядро + функциональные модули M00–M17), ТЗ редакция 3.0.

Стек: Python 3.10+ (только stdlib + psycopg2), PostgreSQL, REST/JSON, модульный монолит.
Автономная работа в локальной сети, до 10 одновременных пользователей.
Запуск:  python server.py --host 0.0.0.0 --port 80
БД:      параметры подключения — аргументы --pg-* или переменные SUPIP_PG* / стандартные PG*.
"""
import argparse, base64, calendar, configparser, datetime, hashlib, hmac, json, logging, logging.handlers, math, os, platform, re, secrets, shutil, ssl, subprocess, sys, threading, time, traceback, urllib.parse, urllib.request
import http.server, socketserver, ipaddress, socket, tempfile, zipfile, zlib, zlib
try:                                  # HTTP-слой: статика и пул потоков (первый шаг разделения)
    import supip_web
except ModuleNotFoundError:           # server.py грузят по пути (тесты, PyInstaller) — каталога нет в sys.path
    import importlib.util
    _web_spec = importlib.util.spec_from_file_location(
        "supip_web", os.path.join(os.path.dirname(os.path.abspath(__file__)), "supip_web.py"))
    supip_web = importlib.util.module_from_spec(_web_spec)
    _web_spec.loader.exec_module(supip_web)
    sys.modules.setdefault("supip_web", supip_web)
import collections
import contextvars
from http.cookies import SimpleCookie

try:
    import psycopg2, psycopg2.pool, psycopg2.extras
except ImportError:
    print("Требуется psycopg2:  python -m pip install psycopg2-binary"); sys.exit(1)

def _init_console():
    """Консоль Windows по умолчанию cp1252 и не кодирует кириллицу — CLI установки падал бы
       с UnicodeEncodeError. Принудительно UTF-8 (ТЗ §7.3: мастер установки в консоли)."""
    for stream in (sys.stdout, sys.stderr):
        try: stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception: pass

_init_console()

try:
    import docgen                      # генератор DOCX/XLSX/PDF (ТЗ §25), только stdlib
except ImportError:
    docgen = None

APP_NAME = "СУП-ИП"
VERSION = "1.67.0"
BASE_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
STATIC_DIR = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "static")
MAX_USERS_ONLINE = 10
MAX_BODY = 32 * 1024 * 1024
MAX_FILE = 25 * 1024 * 1024
MAX_RESTORE = 100 * 1024 * 1024 * 1024  # потоковый лимит комплекта восстановления (ТТ-2: 100 ГБ хранилища)
DAY = 86400
# ---------------- Пределы HTTP-слоя (P1/P3 аудита, вынесены в supip_web) ----------------
# Один поток на соединение без ограничений позволял удерживать потоки медленными
# запросами. Теперь: тайм-аут чтения сокета, отдельный (долгий) тайм-аут для загрузки
# комплекта восстановления и семафор одновременных запросов — лишние получают 503.
HTTP_READ_TIMEOUT = int(os.environ.get("SUPIP_HTTP_TIMEOUT", "30"))
HTTP_UPLOAD_TIMEOUT = int(os.environ.get("SUPIP_HTTP_UPLOAD_TIMEOUT", "900"))
MAX_CONCURRENT_REQUESTS = int(os.environ.get("SUPIP_HTTP_CONCURRENCY", "64"))
STREAM_LIMIT = 1024 * 1024          # статика крупнее 1 МиБ отдаётся потоково
STATIC_CACHE_MAX_AGE = 300         # версионированные JS/CSS: 5 минут + must-revalidate/ETag

# ---------------- Справочники и константы ядра ----------------
ROLES = {
    "admin": "Администратор", "head": "Руководитель подразделения",
    "pm": "Руководитель проекта", "exec": "Исполнитель", "observer": "Наблюдатель",
}
MODULES = {
    "dash": "M00", "portfolio": "M01", "tasks": "M02", "kanban": "M03", "gantt": "M04",
    "resources": "M05", "time": "M06", "control": "M07", "risks": "M08", "docs": "M09",
    "calcs": "M10", "analytics": "M11", "calendar": "M12", "reports": "M13",
    "admin": "M14", "journal": "M15", "meetings": "M16", "builder": "M17",
}
OPS = ["view", "create", "edit", "approve", "export", "delete"]
ALL = list(OPS); VIEW = ["view"]
BASE_PERMS = {
    "admin": {m: ALL for m in MODULES},
    "head": {"dash": ["view", "edit"], "portfolio": ALL, "tasks": ALL, "kanban": ["view", "edit"],
             "gantt": ["view", "edit", "export"], "calendar": ["view", "create", "edit"],
             "resources": ["view", "edit", "export"], "time": ["view", "create", "edit", "approve", "export"],
             "control": ["view", "create", "edit", "export"], "risks": ALL,
             "docs": ["view", "create", "edit", "approve", "export"], "calcs": ["view", "create", "edit", "approve", "export"],
             "analytics": ["view", "export"], "reports": ["view", "create", "approve", "export"],
             "meetings": ["view", "create", "edit", "approve", "export"], "builder": ["view", "edit", "approve", "export"],
             "admin": [], "journal": ["view", "export"]},
    "pm": {"dash": ["view", "edit"], "portfolio": ["view", "create", "edit", "export"],
           "tasks": ["view", "create", "edit", "approve", "export"], "kanban": ["view", "edit"],
           "gantt": ["view", "edit", "export"], "calendar": ["view", "create", "edit"],
           "resources": ["view", "export"], "time": ["view", "create", "edit", "approve", "export"],
           "control": ["view", "create", "edit"], "risks": ["view", "create", "edit", "export"],
           "docs": ["view", "create", "edit", "approve", "export"], "calcs": ["view", "create", "edit", "approve", "export"],
           "analytics": ["view", "export"], "reports": ["view", "create", "export"],
           "meetings": ["view", "create", "edit", "export"], "builder": ["view", "edit", "approve", "export"],
           "admin": [], "journal": ["view"]},
    "exec": {"dash": ["view", "edit"], "portfolio": VIEW, "tasks": ["view", "edit"], "kanban": ["view", "edit"],
             "gantt": VIEW, "calendar": ["view", "create"], "resources": VIEW,
             "time": ["view", "create", "edit"], "control": VIEW, "risks": ["view", "create"],
             "docs": ["view", "create"], "calcs": ["view", "create"], "analytics": VIEW, "reports": VIEW,
             "meetings": VIEW, "builder": ["view", "edit", "export"], "admin": [], "journal": []},
    "observer": {"dash": VIEW, "portfolio": VIEW, "tasks": VIEW, "kanban": VIEW, "gantt": VIEW,
                 "calendar": VIEW, "resources": [], "time": [], "control": VIEW, "risks": VIEW,
                 "docs": VIEW, "calcs": [], "analytics": VIEW, "reports": VIEW, "meetings": VIEW,
                 "builder": [], "admin": [], "journal": []},
}

# ---------------- M16 ТТ-2 §2.14: специализированные права совещаний (12) × роли (8) ----------------
# Права настраиваются независимо от должностной роли (наложения в meetperms администратора).
MEET_RIGHTS = [
    ("view",        "Просмотр совещаний"),
    ("create",      "Создание совещаний"),
    ("editCard",    "Редактирование карточек"),
    ("agenda",      "Формирование повестки"),
    ("protocolEdit","Редактирование протокола"),
    ("approveRoute","Согласование протокола"),
    ("approve",     "Утверждение протокола"),
    ("decisions",   "Регистрация решений"),
    ("directives",  "Создание поручений"),
    ("control",     "Контроль исполнения"),
    ("reports",     "Просмотр отчётов"),
    ("templates",   "Управление шаблонами"),
]
MR = [k for k, _ in MEET_RIGHTS]
ALLMR = list(MR); NONE = []
MEET_ROLES8 = {   # идентификатор -> отображаемое наименование (ТТ-2 §2.14)
    "admin": "Администратор", "head": "Руководитель подразделения", "chairman": "Председатель",
    "secretary": "Секретарь", "participant": "Участник", "assignee": "Исполнитель поручения",
    "controller": "Контролирующее лицо", "viewer": "Наблюдатель",
}
# Матрица по умолчанию; администратор неизменяем (как в общей матрице BASE_PERMS)
BASE_MEETPERMS = {
    "admin":      ALLMR,
    "head":       ["view", "create", "editCard", "agenda", "protocolEdit", "approveRoute", "approve",
                   "decisions", "directives", "control", "reports"],
    "chairman":   ["view", "create", "editCard", "agenda", "protocolEdit", "approveRoute", "decisions", "directives", "approve", "control", "reports"],
    "secretary":  ["view", "create", "editCard", "agenda", "protocolEdit", "approveRoute", "decisions", "directives", "reports"],
    "participant":["view", "agenda", "protocolEdit", "approveRoute", "reports"],
    "assignee":   ["view", "control", "reports"],
    "controller": ["view", "control", "reports"],
    "viewer":     ["view", "control", "reports"],
}
# Маппинг должностных ролей (5) на роль участия в совещаниях (8) — совместимость настроек (§7 план risk)
MEET_ROLE_MAP = {"admin": "admin", "head": "head", "pm": "chairman", "exec": "participant", "observer": "viewer"}

# ---------------- M14: расширяемая ролевая модель (этап 4, BUG-014) ----------------
# Пользовательская роль наследует ПОВЕДЕНИЕ базовой роли (pm/exec/observer) — объектные проверки
# и область доступа остаются прежними; матрица полномочий модулей настраивается независимо.
# Привилегированные поведения (admin/head) пользовательским ролям не выдаются.
# Настройки по умолчанию: матрица полномочий BASE_PERMS, справочники и пределы.
# Нужны чистой базе рабочего профиля: без них settings пуст, и guard отказывает даже
# администратору (так падало резервное копирование на свежей установке).
def default_settings():
    return {"wip": 8, "sessionMin": 30, "loadWarn": 85, "loadOver": 100,
            "dirControl": json.loads(json.dumps(DIR_CONTROL_DEF)),
            "dicts": json.loads(json.dumps(DEFAULT_DICTS)),
            "perms": json.loads(json.dumps(BASE_PERMS)),
            "widgets": {},
            "seq": {"proj": 1, "task": 1, "risk": 1, "doc": 1, "calc": 1, "report": 1, "meet": 1}}

CUSTOM_ROLE_BASES = ("pm", "exec", "observer")
def custom_roles_of(db, cur):
    return (db.settings(cur) or {}).get("customRoles", {}) or {}
def role_perms_of(db, cur, user):
    """Эффективная матрица полномочий модулей с учётом включения/отключения модулей.

    Отключение модуля скрывает его операции для всех ролей, кроме служебного admin,
    но не удаляет данные. Повторное включение восстанавливает прежнюю матрицу.
    """
    s = db.settings(cur) or {}
    cr = user.get("custom_role")
    perms = s["customRoles"][cr].get("perms", {}) if cr and cr in s.get("customRoles", {}) else s.get("perms", {}).get(user["role"], {})
    disabled = set(s.get("modulesDisabled") or [])
    if disabled:
        perms = {k: v for k, v in (perms or {}).items() if k not in disabled or k == "admin"}
    return perms
def role_label(db, cur, user):
    cr = user.get("custom_role")
    if cr:
        c = custom_roles_of(db, cur).get(cr)
        if c: return c["name"]
    return ROLES.get(user["role"], user["role"])
def resolve_role(db, cur, role_in):
    """role_in → (базовое поведение, id пользовательской роли|None)."""
    cr = custom_roles_of(db, cur)
    if role_in in cr: return cr[role_in]["base"], role_in
    if role_in in ROLES: return role_in, None
    raise RpcError("Неизвестная роль")

def meet_perms_of(db, cur):
    """Настройки прав M16 с backward-compatible миграцией из отсутствующих/общей матрицы.
    Чистая функция чтения: при отсутствии настроек возвращает базовую матрицу без записи
    (этап 3: снимок состояния выполняется в read-only транзакции). Сохранение — только
    через admin.meetperm/admin.meetperm.set, где матрица меняется явно."""
    s = db.settings(cur) or {}
    mp = s.get("meetperms")
    if not mp:
        mp = json.loads(json.dumps(BASE_MEETPERMS))
    return mp

def meet_role_of(user, m=None):
    """Роль участия в совещании (ТТ-2 §2.14): персональное назначение на совещание важнее должностной роли.
    Именно это обеспечивает требование «права настраиваются независимо от должностной роли»."""
    if m is not None:
        r = (m.get("meetRoles") or {}).get(user["id"])
        if r in MEET_ROLES8: return r
    return MEET_ROLE_MAP.get(user["role"], user["role"])

def mcan(db, cur, user, right, m=None):
    if m is not None and not meeting_visible(db, cur, user, m): return False
    """Проверка специализированного права M16: настройка роли + наложения участника + контекст объекта.
    Должностная роль пользователя маппится на роль участия (MEET_ROLE_MAP), затем берётся из матрицы 12×8."""
    roleid = meet_role_of(user, m)                            # участие в M16: 8 ролей (ТТ-2 §2.14)
    mp = meet_perms_of(db, cur)
    granted = right in (mp.get(roleid) or [])
    if roleid == "admin": granted = True
    if m is not None and m.get("meetRights"):
        ov = m["meetRights"].get(user["id"])
        if ov is not None: granted = right in ov          # персональное назначение на совещании
    if not granted: return False
    if m is not None and roleid != "admin":
        st = m.get("status")
        if right == "editCard" and st == "Проведено":
            return user["id"] in (m.get("chair"), m.get("secretary"))
        if right == "protocolEdit" and st == "Проведено":
            return user["id"] == m.get("secretary") or user["id"] == m.get("chair")
        if right == "approve" and m.get("chair") and user["id"] != m["chair"] and \
           user["id"] not in {x.get("userId") for x in ((m.get("protocol") or {}).get("route") or []) if x.get("role") == "Руководитель подразделения"}:
            return False
        if right == "approveRoute":
            pr = m.get("protocol") or {}
            cu = next((x for x in (pr.get("route") or []) if x.get("status") == "На согласовании"), None)
            if cu and user["id"] != cu.get("user"): return False
        if right == "control" and not granted:
            # MTG-15 (§18.1): исполнитель, соисполнитель, проверяющий или контролирующее лицо
            # поручения совещания имеет доступ к контролю исполнения его поручений
            granted = any(u["id"] in [t.get("assignee"), dir_of(t).get("checker"), dir_of(t).get("controller")]
                        + (dir_of(t).get("coassignees") or [])
                        for t in db.directives(cur)
                        if dir_of(t).get("meetingId") == m.get("id"))
    return True

def mguard(db, cur, user, right, m=None):
    if not mcan(db, cur, user, right, m):
        raise RpcError("Роль «%s» не имеет права M16 «%s». Проверка выполнена ядром (ТТ-2 §2.14)." %
                       (MEET_ROLES8.get(meet_role_of(user, m), user["role"]), dict(MEET_RIGHTS).get(right, right)),
                       title="403 · Недостаточно прав", status=403, code="FORBIDDEN")

# Комбинированная проверка: общая матрица модуля + специализированное право M16 (§2.14)
def mguard2(db, cur, user, op, right, m=None):
    guard(db, cur, user, "meetings", op, m); mguard(db, cur, user, right, m)

def meet_my(db, cur, user, m=None):
    """Персональная матрица прав M16 пользователя (для клиента: скрытие/блокировка действий, ТТ-2 §2.14)."""
    out = {}
    for k in MR:
        try: out[k] = mcan(db, cur, user, k, m)
        except Exception: out[k] = False
    return out
P_TRANS = {
    "Инициатива": ["Подготовка", "Отменён"], "Подготовка": ["Планирование", "Отменён"],
    "Планирование": ["Утверждён", "Отменён"], "Утверждён": ["Выполняется", "Приостановлен", "Отменён"],
    "Выполняется": ["Требует внимания", "Приостановлен", "Завершён"], "Требует внимания": ["Выполняется", "Приостановлен"],
    "Приостановлен": ["Выполняется", "Отменён"], "Завершён": ["Архивный"], "Отменён": ["Архивный"], "Архивный": [],
}
T_TRANS = {
    "Черновик": ["Новая", "Отменена"], "Новая": ["Запланирована", "Отменена"],
    "Запланирована": ["Готова к выполнению", "Новая", "Отменена"], "Готова к выполнению": ["В работе", "Отменена"],
    "В работе": ["Приостановлена", "Заблокирована", "На проверке"], "Приостановлена": ["В работе", "Отменена"],
    "Заблокирована": ["В работе", "Отменена"], "На проверке": ["Принята", "Возвращена на доработку"],
    "Возвращена на доработку": ["В работе"], "Принята": ["Закрыта"], "Закрыта": [], "Отменена": [],
}
EXEC_TRANS = {"Готова к выполнению": ["В работе"], "В работе": ["Приостановлена", "На проверке"],
              "Приостановлена": ["В работе"], "Возвращена на доработку": ["В работе"], "Заблокирована": ["В работе"]}
DONE_ST = ["Принята", "Закрыта"]
KB_COLS = {
    "plan": {"sts": ["Черновик", "Новая", "Запланирована"], "target": "Запланирована"},
    "todo": {"sts": ["Готова к выполнению"], "target": "Готова к выполнению"},
    "work": {"sts": ["В работе", "Возвращена на доработку", "Заблокирована"], "target": "В работе", "wip": True},
    "review": {"sts": ["На проверке"], "target": "На проверке"},
    "pause": {"sts": ["Приостановлена"], "target": "Приостановлена"},
    "done": {"sts": ["Принята", "Закрыта"], "target": "Принята"},
}
PROJ_TEMPLATES = {
    "none": [],
    "modern": [["Обследование объекта", 0.06, 0, 7], ["Разработка ТЗ", 0.10, 8, 18],
               ["Рабочая документация", 0.22, 19, 35], ["Поставка и монтаж", 0.30, 36, 55],
               ["Пусконаладка и испытания", 0.22, 56, 65], ["Передача документации", 0.10, 66, 70]],
    "nir": [["Аналитический обзор", 0.08, 0, 10], ["Аванпроект", 0.15, 11, 25],
            ["Моделирование", 0.25, 26, 50], ["Макетирование", 0.22, 51, 75],
            ["Испытания макета", 0.18, 76, 90], ["Отчёт о НИР", 0.12, 91, 100]],
}
DEFAULT_DICTS = {
    "activities": ["НИОКР", "ОКР", "Инженерное проектирование", "Разработка технической документации",
                   "Расчёты и моделирование", "Испытания", "Подготовка производства", "Сопровождение установочной партии",
                   "Эксплуатационные работы", "Аналитическая работа", "Подготовка отчётов", "Совещания",
                   "Согласования", "Административная деятельность", "Обучение", "Работа с документацией", "Иные работы"],
    "projCats": ["Разработка", "Модернизация", "НИОКР", "ОКР", "Автоматизация", "Сопровождение"],
    "taskTypes": ["Задача", "Этап", "Поручение", "Контрольная точка"],
    "riskCats": ["Технические", "Организационные", "Ресурсные", "Снабжение", "Информационная безопасность", "Финансовые"],
    "docTypes": ["Техническое задание", "Пояснительная записка", "Расчётная записка", "Конструкторская документация",
                 "Программа испытаний", "Протокол", "Акт", "Техническое описание", "Эксплуатационная документация", "Перечень"],
}

# ---------------- M10: расчётные модели (инженерные методики) ----------------
def _r2(x): return round(x, 2)
def CALC_LINK(v):
    fspl = 32.44 + 20*math.log10(v["f"]) + 20*math.log10(v["d"])
    prx = v["ptx"] + v["gtx"] + v["grx"] - fspl - v["lmisc"]
    margin = prx - v["sens"]
    ok = margin >= 10
    return {"outs": [
        {"k": "fspl", "n": "Потери в свободном пространстве (FSPL)", "u": "дБ", "v": _r2(fspl)},
        {"k": "prx", "n": "Расчётный уровень на входе приёмника", "u": "дБм", "v": _r2(prx)},
        {"k": "margin", "n": "Запас относительно чувствительности", "u": "дБ", "v": _r2(margin)}],
        "ok": ok, "verdict": "Условие выполнено: запас ≥ 10 дБ" if ok else "Условие НЕ выполнено: запас < 10 дБ — требуется корректировка трассы или оборудования",
        "formula": "FSPL = 32,44 + 20·lg(f[МГц]) + 20·lg(d[км]);  Pпр = Pпер + Gпер + Gпр − FSPL − Lпроч;  Запас = Pпр − Pчув"}
def CALC_COVERAGE(v):
    lmax = v["ptx"] + v["gtx"] + v["grx"] - v["lmisc"] - v["sens"]
    r = 10 ** ((lmax - 32.44 - 20*math.log10(v["f"])) / 20)
    cell = math.pi * r * r * 0.78
    n = math.ceil(v["area"] / cell)
    ok = n <= 64
    return {"outs": [
        {"k": "lmax", "n": "Допустимые суммарные потери", "u": "дБ", "v": round(lmax, 1)},
        {"k": "r", "n": "Расчётный радиус соты", "u": "км", "v": _r2(r)},
        {"k": "cell", "n": "Эффективная площадь соты (перекрытие 22%)", "u": "км²", "v": _r2(cell)},
        {"k": "n", "n": "Требуемое число базовых станций", "u": "шт", "v": n}],
        "ok": ok, "verdict": "Покрытие обеспечивается расчётным числом БС" if ok else "Требуется пересмотр параметров: слишком много БС",
        "formula": "Lmax = Pпер + Gбс + Gаб − Lзап − Pчув;  R = 10^((Lmax − 32,44 − 20·lg f)/20);  N = ⌈Sцель / (0,78·π·R²)⌉"}
def CALC_RELIABILITY(v):
    lam = (v["n1"]*v["l1"] + v["n2"]*v["l2"] + v["n3"]*v["l3"]) * 1e-6
    mtbf = 1 / lam
    p = math.exp(-lam * v["t"])
    kg = mtbf / (mtbf + v["mttr"])
    ok = p >= 0.9
    return {"outs": [
        {"k": "lam", "n": "Суммарная интенсивность отказов λΣ", "u": "·10⁻⁶ 1/ч", "v": _r2(lam*1e6)},
        {"k": "mtbf", "n": "Средняя наработка на отказ (MTBF)", "u": "ч", "v": round(mtbf)},
        {"k": "p", "n": "Вероятность безотказной работы P(t)", "u": "", "v": round(p, 4)},
        {"k": "kg", "n": "Коэффициент готовности Kг", "u": "", "v": round(kg, 5)}],
        "ok": ok, "verdict": "Требование по безотказности выполняется (P ≥ 0,9)" if ok else "Требование НЕ выполняется: P(t) < 0,9 — нужны резервирование или ЗИП",
        "formula": "λΣ = Σ nᵢ·λᵢ;  MTBF = 1/λΣ;  P(t) = e^(−λΣ·t);  Kг = MTBF/(MTBF + Tв)"}
def CALC_CAPACITY(v):
    c = v["b"] * math.log2(1 + 10 ** (v["snr"]/10))
    eff = c * v["eff"]; per = eff / v["users"]
    ok = per >= 2
    return {"outs": [
        {"k": "c", "n": "Предел Шеннона C", "u": "Мбит/с", "v": round(c, 1)},
        {"k": "eff", "n": "Эффективная скорость сектора", "u": "Мбит/с", "v": round(eff, 1)},
        {"k": "per", "n": "Средняя скорость на абонента", "u": "Мбит/с", "v": _r2(per)}],
        "ok": ok, "verdict": "Обеспечивается ≥ 2 Мбит/с на абонента" if ok else "Недостаточная скорость на абонента — расширить полосу или число секторов",
        "formula": "C = B·log₂(1 + 10^(SNR/10));  Cэф = C·η;  Cаб = Cэф / N"}
def CALC_LABOR(v):
    total = v["base"] * v["k"]
    stages = [["Аванпроект", 0.10], ["Эскизное проектирование", 0.15], ["Техническое проектирование", 0.25],
              ["Разработка КД", 0.30], ["Испытания и доводка", 0.20]]
    months = total / (v["team"] * v["fund"])
    outs = [{"k": "st%d" % i, "n": "Этап «%s» (%d%%)" % (n, round(p*100)), "u": "чел·ч", "v": round(total*p)}
            for i, (n, p) in enumerate(stages)]
    outs.append({"k": "total", "n": "Итоговая трудоёмкость", "u": "чел·ч", "v": round(total)})
    outs.append({"k": "months", "n": "Оценочная длительность", "u": "мес", "v": round(months, 1)})
    ok = months <= 18
    return {"outs": outs, "ok": ok,
            "verdict": "Срок укладывается в типовой цикл ОКР (≤ 18 мес)" if ok else "Длительность превышает типовой цикл — пересмотреть состав команды",
            "formula": "W = Wбаз·Kсл;  Wэтап = W·pэтап;  T = W / (Nком · Fмес)"}
def CALC_COST(v):
    fot = v["hours"] * v["rate"]; ovh = fot * v["over"] / 100
    sub = fot + ovh + v["mat"]; res = sub * v["risk"] / 100; total = sub + res
    return {"outs": [
        {"k": "fot", "n": "Фонд оплаты труда", "u": "₽", "v": round(fot)},
        {"k": "ovh", "n": "Накладные расходы", "u": "₽", "v": round(ovh)},
        {"k": "res", "n": "Резерв на риски", "u": "₽", "v": round(res)},
        {"k": "total", "n": "Итоговая стоимость", "u": "₽", "v": round(total)}],
        "ok": True, "verdict": "Смета сформирована и готова к согласованию",
        "formula": "ФОТ = W·ставка;  НР = ФОТ·p%;  Итог = (ФОТ + НР + Мат)·(1 + pрез%)"}
CALC_MODELS = {
    "link": {"name": "Бюджет радиолинии", "ver": "2.1", "run": CALC_LINK, "inputs": [
        ("f", "Частота", 30, 80000), ("d", "Длина пролёта", 0.1, 200), ("ptx", "Мощность передатчика", -10, 60),
        ("gtx", "Усиление антенны передачи", 0, 60), ("grx", "Усиление антенны приёма", 0, 60),
        ("lmisc", "Прочие потери", 0, 30), ("sens", "Чувствительность приёмника", -130, -30)]},
    "coverage": {"name": "Зона покрытия", "ver": "1.3", "run": CALC_COVERAGE, "inputs": [
        ("f", "Частота", 30, 80000), ("ptx", "Мощность передатчика", -10, 60), ("gtx", "Усиление антенны БС", 0, 40),
        ("grx", "Усиление антенны абонента", 0, 30), ("lmisc", "Запас на затенение", 0, 40),
        ("sens", "Чувствительность приёмника", -130, -30), ("area", "Целевая площадь", 0.1, 100000)]},
    "reliability": {"name": "Надёжность изделия (MTBF)", "ver": "1.0", "run": CALC_RELIABILITY, "inputs": [
        ("n1", "Группа 1: количество", 1, 100000), ("l1", "Группа 1: λ", 0.0001, 1000),
        ("n2", "Группа 2: количество", 0, 100000), ("l2", "Группа 2: λ", 0, 1000),
        ("n3", "Группа 3: количество", 0, 100000), ("l3", "Группа 3: λ", 0, 1000),
        ("t", "Время работы", 1, 1000000), ("mttr", "Время восстановления", 0.1, 1000)]},
    "capacity": {"name": "Пропускная способность канала", "ver": "1.1", "run": CALC_CAPACITY, "inputs": [
        ("b", "Полоса канала", 0.001, 2000), ("snr", "Отношение сигнал/шум", -10, 60),
        ("eff", "Эффективность протокола", 0.1, 1), ("users", "Число абонентов", 1, 10000)]},
    "labor": {"name": "Трудоёмкость этапов ОКР", "ver": "2.0", "run": CALC_LABOR, "inputs": [
        ("base", "Базовая трудоёмкость", 10, 1000000), ("k", "Коэффициент сложности", 0.5, 3),
        ("team", "Численность команды", 1, 100), ("fund", "Месячный фонд времени", 80, 200)]},
    "cost": {"name": "Стоимость работ", "ver": "1.2", "run": CALC_COST, "inputs": [
        ("hours", "Трудоёмкость работ", 1, 1000000), ("rate", "Средняя ставка", 1, 100000),
        ("over", "Накладные расходы", 0, 300), ("mat", "Материалы и покупные", 0, 1e9), ("risk", "Резерв на риски", 0, 100)]},
}

# ---------------- Утилиты дат ----------------
def today():
    d = datetime.date.today(); return d
def dISO(d): return d.isoformat()
def D(off): return dISO(today() + datetime.timedelta(days=off))
def parseD(s): return datetime.date.fromisoformat(s)
def diffD(a, b): return (parseD(a) - parseD(b)).days
def isWk(s): return parseD(s).weekday() >= 5
def workdays(a, b):
    n = 0; d = parseD(a)
    while d <= parseD(b):
        if d.weekday() < 5: n += 1
        d += datetime.timedelta(days=1)
    return max(n, 1)
def addWk(s, n):
    """Первый рабочий день после даты s, отстоящий на n рабочих дней (n>=0; 0 — дата без изменений)."""
    if n <= 0: return dISO(parseD(s))
    d = parseD(s); c = 0
    while c < n:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5: c += 1
    return dISO(d)
def shiftWk(s, n):
    """Сдвиг даты на n рабочих дней (знак любой): суббота/воскресенье пропускаются."""
    if not n: return dISO(parseD(s))
    d = parseD(s); st = 1 if n > 0 else -1; c = 0
    while c < abs(n):
        d += datetime.timedelta(days=st)
        if d.weekday() < 5: c += 1
    return dISO(d)
def dep_edge(d):
    """Дата связи по эталону M04 §1.6: (поле последователя, требуемая дата).

    Все лаги измеряются в рабочих днях проекта — единая шкала для FS/SS/FF/SF:
    FS — «начало ≥ первый рабочий день после окончания предшественника, + лаг»,
    SS — «начало ≥ начало предшественника, + лаг»,
    FF — «окончание ≥ окончание предшественника, + лаг»,
    SF — «окончание ≥ начало предшественника, + лаг».
    """
    typ = d.get("type") or "FS"; lag = d.get("lag") or 0
    if typ == "FS": return "start", shiftWk(addWk(d["_end"], 1), lag)
    if typ == "SS": return "start", shiftWk(d["_start"], lag)
    if typ == "FF": return "end", shiftWk(d["_end"], lag)
    return "end", shiftWk(d["_start"], lag)
def now_ms(): return int(time.time() * 1000)
def uid(p): return p + "_" + secrets.token_hex(5)

# ---------------- Пароли ----------------
def password_policy(password):
    if not isinstance(password, str) or len(password) < (4 if RUN_PROFILE == "demo" else 12):
        raise RpcError("Пароль: минимум 12 символов" if RUN_PROFILE != "demo" else "Демо-пароль: минимум 4 символа")
    if RUN_PROFILE != "demo":
        # Известные пароли ловятся и с цифровым хвостом: «password1234» подбирается первым
        # же словарным перебором, хотя формально состоит из букв и цифр.
        core = re.sub(r"[^a-zа-я]+", "", password.lower())
        if (password.lower() in {"demo", "supip", "password", "qwerty", "admin12345678"}
                or core in {"demo", "supip", "password", "qwerty", "admin"} or len(set(password)) < 6):
            raise RpcError("Запрещён известный или однообразный пароль")
        if not (re.search(r"[A-Za-zА-Яа-я]", password) and re.search(r"\d", password)):
            raise RpcError("Пароль должен содержать буквы и цифры")
    return True

def pass_hash(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 150000).hex()
    return salt, h
def pass_verify(pw, salt, h):
    return hmac.compare_digest(pass_hash(pw, salt)[1], h)

# ---------------- Слой БД (PostgreSQL) ----------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, login TEXT UNIQUE NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL,
  position TEXT NOT NULL DEFAULT '', capacity INT NOT NULL DEFAULT 8, color TEXT NOT NULL DEFAULT '#2563eb',
  blocked BOOLEAN NOT NULL DEFAULT FALSE, pass_salt TEXT NOT NULL, pass_hash TEXT NOT NULL,
  failed INT NOT NULL DEFAULT 0, lock_until BIGINT NOT NULL DEFAULT 0, absences JSONB NOT NULL DEFAULT '[]',
  department TEXT NOT NULL DEFAULT '', access_scope TEXT NOT NULL DEFAULT 'assigned', access_projects JSONB NOT NULL DEFAULT '[]',
  custom_role TEXT);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created BIGINT NOT NULL, last_seen BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS projects(
  id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, cat TEXT NOT NULL,
  status TEXT NOT NULL, pm TEXT REFERENCES users(id) ON DELETE SET NULL,
  start TEXT NOT NULL, "end" TEXT NOT NULL, budget_hours INT NOT NULL DEFAULT 0,
  team JSONB NOT NULL DEFAULT '[]', descr TEXT NOT NULL DEFAULT '',
  baseline JSONB NOT NULL DEFAULT '{}', baseline_at BIGINT, created_at BIGINT NOT NULL,
  archived_at BIGINT, archived_from TEXT NOT NULL DEFAULT '', revision BIGINT NOT NULL DEFAULT 1,
  attrs JSONB NOT NULL DEFAULT '{}', closure JSONB NOT NULL DEFAULT '{}', baselines JSONB NOT NULL DEFAULT '[]',
  links JSONB NOT NULL DEFAULT '[]', template_id TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS meetings(
  id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, title TEXT NOT NULL, type TEXT NOT NULL,
  date TEXT NOT NULL, mtime TEXT NOT NULL DEFAULT '', chair TEXT REFERENCES users(id) ON DELETE SET NULL,
  secretary TEXT REFERENCES users(id) ON DELETE SET NULL, attendees JSONB NOT NULL DEFAULT '[]',
  status TEXT NOT NULL, agenda JSONB NOT NULL DEFAULT '[]', decisions JSONB NOT NULL DEFAULT '[]',
  protocol JSONB NOT NULL DEFAULT '{}', materials JSONB NOT NULL DEFAULT '[]',
  projects JSONB NOT NULL DEFAULT '[]', recurrence JSONB NOT NULL DEFAULT '{}',
  plan_log JSONB NOT NULL DEFAULT '[]', series_id TEXT NOT NULL DEFAULT '',
  participants JSONB NOT NULL DEFAULT '[]', actual_composition JSONB NOT NULL DEFAULT '{}',
  requisites JSONB NOT NULL DEFAULT '{}', protocol_draft JSONB NOT NULL DEFAULT '{}',
  run JSONB NOT NULL DEFAULT '{}',
  meet_roles JSONB NOT NULL DEFAULT '{}', meet_rights JSONB NOT NULL DEFAULT '{}', revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_meetings_series ON meetings(series_id) WHERE series_id <> '';
CREATE INDEX IF NOT EXISTS ix_meetings_date ON meetings(date);
CREATE TABLE IF NOT EXISTS templates(
  id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'Пользовательский',
  meet_types JSONB NOT NULL DEFAULT '[]', version INT NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'Действует', is_default BOOLEAN NOT NULL DEFAULT FALSE,
  org TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
  blocks JSONB NOT NULL DEFAULT '[]', history JSONB NOT NULL DEFAULT '[]',
  author TEXT, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, updated_by TEXT, revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_templates_status ON templates(status);
CREATE TABLE IF NOT EXISTS risks(
  id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, title TEXT NOT NULL, cat TEXT NOT NULL,
  project_id TEXT REFERENCES projects(id) ON DELETE CASCADE, p INT NOT NULL, i INT NOT NULL,
  strategy TEXT NOT NULL, owner TEXT REFERENCES users(id) ON DELETE SET NULL, status TEXT NOT NULL,
  review TEXT NOT NULL, residual JSONB, descr TEXT NOT NULL DEFAULT '',
  measures JSONB NOT NULL DEFAULT '[]', history JSONB NOT NULL DEFAULT '[]', risk_events JSONB NOT NULL DEFAULT '[]', revision BIGINT NOT NULL DEFAULT 1,
  attrs JSONB NOT NULL DEFAULT '{}', links JSONB NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
  parent TEXT REFERENCES tasks(id) ON DELETE SET NULL, title TEXT NOT NULL, type TEXT NOT NULL DEFAULT 'task',
  status TEXT NOT NULL, priority TEXT NOT NULL, assignee TEXT REFERENCES users(id) ON DELETE SET NULL,
  start TEXT NOT NULL, "end" TEXT NOT NULL, plan_hours INT NOT NULL DEFAULT 0, progress INT NOT NULL DEFAULT 0,
  result TEXT NOT NULL DEFAULT '', block_reason TEXT NOT NULL DEFAULT '',
  deps JSONB NOT NULL DEFAULT '[]', comments JSONB NOT NULL DEFAULT '[]', descr TEXT NOT NULL DEFAULT '',
  created_at BIGINT NOT NULL, created_by TEXT, meeting_id TEXT REFERENCES meetings(id) ON DELETE SET NULL,
  risk_id TEXT REFERENCES risks(id) ON DELETE SET NULL, directive JSONB NOT NULL DEFAULT '{}', revision BIGINT NOT NULL DEFAULT 1,
  attrs JSONB NOT NULL DEFAULT '{}', coassignees JSONB NOT NULL DEFAULT '[]', acceptance JSONB NOT NULL DEFAULT '{}',
  attachments JSONB NOT NULL DEFAULT '[]', history JSONB NOT NULL DEFAULT '[]',
  actual_start TEXT NOT NULL DEFAULT '', actual_end TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS meeting_tasks(
  id TEXT PRIMARY KEY, meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  decision_id TEXT NOT NULL, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  ts BIGINT NOT NULL, by_user TEXT, UNIQUE(decision_id, task_id));
CREATE INDEX IF NOT EXISTS ix_meeting_tasks_m ON meeting_tasks(meeting_id);
CREATE INDEX IF NOT EXISTS ix_meeting_tasks_t ON meeting_tasks(task_id);
CREATE INDEX IF NOT EXISTS ix_tasks_proj ON tasks(project_id);
CREATE INDEX IF NOT EXISTS ix_tasks_assignee ON tasks(assignee);
CREATE INDEX IF NOT EXISTS ix_tasks_directive ON tasks(code) WHERE type='directive';
CREATE TABLE IF NOT EXISTS docs(
  id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, title TEXT NOT NULL, type TEXT NOT NULL,
  project_id TEXT REFERENCES projects(id) ON DELETE CASCADE, task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
  risk_id TEXT REFERENCES risks(id) ON DELETE SET NULL, meeting_id TEXT,
  status TEXT NOT NULL, author TEXT REFERENCES users(id) ON DELETE SET NULL, revision BIGINT NOT NULL DEFAULT 1,
  attrs JSONB NOT NULL DEFAULT '{}', route JSONB NOT NULL DEFAULT '{}', classifier JSONB NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS doc_versions(
  doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE, v INT NOT NULL, ts BIGINT NOT NULL,
  by_user TEXT, size BIGINT NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '',
  file_name TEXT NOT NULL, stored BOOLEAN NOT NULL DEFAULT FALSE, sha256 TEXT NOT NULL DEFAULT '', PRIMARY KEY(doc_id, v));
CREATE TABLE IF NOT EXISTS calcs(
  id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, title TEXT NOT NULL, model TEXT NOT NULL, ver TEXT NOT NULL,
  project_id TEXT REFERENCES projects(id) ON DELETE CASCADE, task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
  by_user TEXT, ts BIGINT NOT NULL, status TEXT NOT NULL, verified_by TEXT, verified_at BIGINT,
  inputs JSONB NOT NULL, outputs JSONB NOT NULL, runs JSONB NOT NULL DEFAULT '[]', revision BIGINT NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS time_entries(
  id TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
  task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL, project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
  date TEXT NOT NULL, hours REAL NOT NULL, act TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL, approved_by TEXT, revision BIGINT NOT NULL DEFAULT 1,
  attrs JSONB NOT NULL DEFAULT '{}', sheet_id TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_time_user_date ON time_entries(user_id, date);
CREATE TABLE IF NOT EXISTS cal_events(
  id TEXT PRIMARY KEY, title TEXT NOT NULL, date TEXT NOT NULL, mtime TEXT NOT NULL DEFAULT '',
  type TEXT NOT NULL DEFAULT 'Событие', participants JSONB NOT NULL DEFAULT '[]', note TEXT NOT NULL DEFAULT '', revision BIGINT NOT NULL DEFAULT 1,
  attrs JSONB NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS reports(
  id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, type TEXT NOT NULL, title TEXT NOT NULL,
  params JSONB NOT NULL DEFAULT '{}', ts BIGINT NOT NULL, by_user TEXT, status TEXT NOT NULL, html TEXT NOT NULL, revision BIGINT NOT NULL DEFAULT 1,
  lineage JSONB NOT NULL DEFAULT '{}', route JSONB NOT NULL DEFAULT '{}', template_id TEXT NOT NULL DEFAULT '', period JSONB NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY, ts BIGINT NOT NULL, cat TEXT NOT NULL, level TEXT NOT NULL,
  user_id TEXT NOT NULL, module TEXT NOT NULL, action TEXT NOT NULL,
  obj TEXT NOT NULL DEFAULT '', obj_id TEXT NOT NULL DEFAULT '', details JSONB NOT NULL DEFAULT '{}',
  seq BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE,
  correlation_id TEXT NOT NULL DEFAULT '', prev_hash TEXT NOT NULL DEFAULT '', hash TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_events_ts ON events(ts DESC);
CREATE TABLE IF NOT EXISTS audit_archives(
  id TEXT PRIMARY KEY, created_at BIGINT NOT NULL, created_by TEXT NOT NULL,
  from_ts BIGINT NOT NULL, to_ts BIGINT NOT NULL, reason TEXT NOT NULL DEFAULT '',
  events JSONB NOT NULL DEFAULT '[]', sha256 TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_audit_archives_to ON audit_archives(to_ts DESC);
CREATE TABLE IF NOT EXISTS settings(id INT PRIMARY KEY DEFAULT 1, data JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS dashboards(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id), name TEXT NOT NULL,
 description TEXT NOT NULL DEFAULT '', category TEXT NOT NULL, scope TEXT NOT NULL,
 project_id TEXT REFERENCES projects(id), department TEXT NOT NULL DEFAULT '', visibility TEXT NOT NULL,
 status TEXT NOT NULL, definition JSONB NOT NULL, versions JSONB NOT NULL DEFAULT '[]',
 acl JSONB NOT NULL DEFAULT '{}', favorites JSONB NOT NULL DEFAULT '[]', history JSONB NOT NULL DEFAULT '[]',
 published_version INT NOT NULL DEFAULT 0, definition_version INT NOT NULL DEFAULT 1,
 created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_dashboards_owner ON dashboards(owner);
CREATE TABLE IF NOT EXISTS metrics(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id), name TEXT NOT NULL,
 definition JSONB NOT NULL, source TEXT NOT NULL, unit TEXT NOT NULL DEFAULT '',
 version INT NOT NULL DEFAULT 1, public BOOLEAN NOT NULL DEFAULT FALSE,
 created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, revision BIGINT NOT NULL DEFAULT 1);

CREATE TABLE IF NOT EXISTS notifications(
  id TEXT PRIMARY KEY, ts BIGINT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  type TEXT NOT NULL, module TEXT NOT NULL, obj TEXT NOT NULL DEFAULT '', obj_id TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', channel TEXT NOT NULL DEFAULT 'web',
  status TEXT NOT NULL DEFAULT 'sent', error TEXT NOT NULL DEFAULT '', read_at BIGINT,
  dedupe TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS ix_notif_user ON notifications(user_id, ts DESC);
CREATE TABLE IF NOT EXISTS reminders(
  id TEXT PRIMARY KEY, owner_type TEXT NOT NULL, owner_id TEXT NOT NULL, user_id TEXT NOT NULL,
  offset_min INT NOT NULL, fire_at BIGINT NOT NULL, sent_at BIGINT, key TEXT NOT NULL UNIQUE,
  created_by TEXT, created_at BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_reminders_fire ON reminders(fire_at) WHERE sent_at IS NULL;
-- Сходимость для баз, созданных до схемы 15: колонки журнала добавляются до индекса.
ALTER TABLE events ADD COLUMN IF NOT EXISTS seq BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE;
ALTER TABLE events ADD COLUMN IF NOT EXISTS correlation_id TEXT NOT NULL DEFAULT '';
ALTER TABLE events ADD COLUMN IF NOT EXISTS prev_hash TEXT NOT NULL DEFAULT '';
ALTER TABLE events ADD COLUMN IF NOT EXISTS hash TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS ix_events_correlation ON events(correlation_id, seq);
"""

# ---------------- Углубление модулей M00–M13 (v1.30.0) ----------------
# Предметные реестры углублённых модулей. Единая форма записи: ключевые поля вынесены
# в колонки (поиск, фильтры, область доступа), полный состав карточки — в JSONB data.
# Владелец данных по-прежнему один — серверная БД; клиент получает проекцию по правам.
DEEP_SCHEMA = """
CREATE TABLE IF NOT EXISTS project_templates(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_project_templates_status ON project_templates(status);
CREATE TABLE IF NOT EXISTS boards(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_boards_project ON boards(project_id);
CREATE TABLE IF NOT EXISTS resources(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_resources_status ON resources(status);
CREATE TABLE IF NOT EXISTS res_calendars(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_res_calendars_owner ON res_calendars(owner);
CREATE TABLE IF NOT EXISTS assignments(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_assignments_project ON assignments(project_id);
CREATE TABLE IF NOT EXISTS res_scenarios(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_res_scenarios_status ON res_scenarios(status);
CREATE TABLE IF NOT EXISTS control_points(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_control_points_project ON control_points(project_id);
CREATE TABLE IF NOT EXISTS deviations(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_deviations_project ON deviations(project_id);
CREATE TABLE IF NOT EXISTS corr_actions(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_corr_actions_project ON corr_actions(project_id);
CREATE TABLE IF NOT EXISTS timesheets(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_timesheets_owner ON timesheets(owner);
CREATE TABLE IF NOT EXISTS calc_models(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_calc_models_status ON calc_models(status);
CREATE TABLE IF NOT EXISTS calc_datasets(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_calc_datasets_project ON calc_datasets(project_id);
CREATE TABLE IF NOT EXISTS report_templates(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_report_templates_status ON report_templates(status);
CREATE TABLE IF NOT EXISTS report_schedules(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_report_schedules_status ON report_schedules(status);
CREATE TABLE IF NOT EXISTS ui_prefs(
  user_id TEXT NOT NULL, module TEXT NOT NULL, data JSONB NOT NULL DEFAULT '{}',
  updated_at BIGINT NOT NULL, PRIMARY KEY(user_id, module));
ALTER TABLE projects ADD COLUMN IF NOT EXISTS attrs JSONB NOT NULL DEFAULT '{}';
ALTER TABLE projects ADD COLUMN IF NOT EXISTS closure JSONB NOT NULL DEFAULT '{}';
ALTER TABLE projects ADD COLUMN IF NOT EXISTS baselines JSONB NOT NULL DEFAULT '[]';
ALTER TABLE projects ADD COLUMN IF NOT EXISTS links JSONB NOT NULL DEFAULT '[]';
ALTER TABLE projects ADD COLUMN IF NOT EXISTS template_id TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS attrs JSONB NOT NULL DEFAULT '{}';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS coassignees JSONB NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS acceptance JSONB NOT NULL DEFAULT '{}';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS attachments JSONB NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS history JSONB NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS actual_start TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS actual_end TEXT NOT NULL DEFAULT '';
ALTER TABLE risks ADD COLUMN IF NOT EXISTS attrs JSONB NOT NULL DEFAULT '{}';
ALTER TABLE risks ADD COLUMN IF NOT EXISTS links JSONB NOT NULL DEFAULT '[]';
ALTER TABLE docs ADD COLUMN IF NOT EXISTS attrs JSONB NOT NULL DEFAULT '{}';
ALTER TABLE docs ADD COLUMN IF NOT EXISTS route JSONB NOT NULL DEFAULT '{}';
ALTER TABLE docs ADD COLUMN IF NOT EXISTS classifier JSONB NOT NULL DEFAULT '{}';
ALTER TABLE time_entries ADD COLUMN IF NOT EXISTS attrs JSONB NOT NULL DEFAULT '{}';
ALTER TABLE time_entries ADD COLUMN IF NOT EXISTS sheet_id TEXT NOT NULL DEFAULT '';
ALTER TABLE cal_events ADD COLUMN IF NOT EXISTS attrs JSONB NOT NULL DEFAULT '{}';
ALTER TABLE reports ADD COLUMN IF NOT EXISTS lineage JSONB NOT NULL DEFAULT '{}';
ALTER TABLE reports ADD COLUMN IF NOT EXISTS route JSONB NOT NULL DEFAULT '{}';
ALTER TABLE reports ADD COLUMN IF NOT EXISTS template_id TEXT NOT NULL DEFAULT '';
ALTER TABLE reports ADD COLUMN IF NOT EXISTS period JSONB NOT NULL DEFAULT '{}';
CREATE TABLE IF NOT EXISTS doc_kits(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_doc_kits_project ON doc_kits(project_id);
CREATE TABLE IF NOT EXISTS analytic_metrics(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_analytic_metrics_owner ON analytic_metrics(owner);
CREATE TABLE IF NOT EXISTS sync_ops(
  key TEXT PRIMARY KEY, op_id TEXT NOT NULL, user_id TEXT NOT NULL, module TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL, status TEXT NOT NULL, object_id TEXT NOT NULL DEFAULT '',
  result JSONB NOT NULL DEFAULT '{}', error JSONB NOT NULL DEFAULT '{}',
  ts BIGINT NOT NULL, client_ts BIGINT NOT NULL DEFAULT 0, resolved TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_sync_ops_user ON sync_ops(user_id, status, ts);
CREATE TABLE IF NOT EXISTS sys_protocols(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_sys_protocols_status ON sys_protocols(status);
CREATE TABLE IF NOT EXISTS search_saves(
  id TEXT PRIMARY KEY, owner TEXT, name TEXT NOT NULL DEFAULT '', query TEXT NOT NULL DEFAULT '',
  kinds JSONB NOT NULL DEFAULT '[]', filters JSONB NOT NULL DEFAULT '{}', shared BOOLEAN NOT NULL DEFAULT FALSE,
  created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_search_saves_owner ON search_saves(owner);
CREATE INDEX IF NOT EXISTS ix_search_saves_shared ON search_saves(shared) WHERE shared;
CREATE TABLE IF NOT EXISTS automation_rules(
  id TEXT PRIMARY KEY, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  project_id TEXT, owner TEXT, status TEXT NOT NULL DEFAULT '',
  data JSONB NOT NULL DEFAULT '{}', created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
  revision BIGINT NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_automation_rules_status ON automation_rules(status);
CREATE INDEX IF NOT EXISTS ix_automation_rules_owner ON automation_rules(owner);
CREATE TABLE IF NOT EXISTS rule_runs(
  id TEXT PRIMARY KEY, rule_id TEXT NOT NULL REFERENCES automation_rules(id) ON DELETE CASCADE,
  signature TEXT NOT NULL DEFAULT '', ts BIGINT NOT NULL, entity TEXT NOT NULL DEFAULT '',
  object_id TEXT NOT NULL DEFAULT '', trigger TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '',
  actions JSONB NOT NULL DEFAULT '[]', error TEXT NOT NULL DEFAULT '', user_id TEXT,
  duration_ms INT NOT NULL DEFAULT 0, UNIQUE(rule_id, signature));
CREATE INDEX IF NOT EXISTS ix_rule_runs_rule ON rule_runs(rule_id, ts DESC);
CREATE INDEX IF NOT EXISTS ix_rule_runs_ts ON rule_runs(ts DESC);
CREATE TABLE IF NOT EXISTS meeting_votes(
  id TEXT PRIMARY KEY, meeting_id TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT '', opened_by TEXT, opened_at BIGINT NOT NULL,
  closed_at BIGINT, data JSONB NOT NULL DEFAULT '{}',
  revision BIGINT NOT NULL DEFAULT 1, updated_at BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_meeting_votes_meeting ON meeting_votes(meeting_id, opened_at DESC);
CREATE INDEX IF NOT EXISTS ix_meeting_votes_status ON meeting_votes(status);
CREATE TABLE IF NOT EXISTS cost_rates(
  id TEXT PRIMARY KEY, scope TEXT NOT NULL DEFAULT '', ref TEXT NOT NULL DEFAULT '',
  rate NUMERIC NOT NULL DEFAULT 0, from_date TEXT NOT NULL DEFAULT '',
  currency TEXT NOT NULL DEFAULT 'RUB', created_at BIGINT NOT NULL, created_by TEXT,
  revision BIGINT NOT NULL DEFAULT 1, updated_at BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_cost_rates_scope ON cost_rates(scope, ref, from_date DESC);
"""
SCHEMA += DEEP_SCHEMA
DEEP_TABLES = ["project_templates", "boards", "resources", "res_calendars", "assignments", "res_scenarios",
               "control_points", "deviations", "corr_actions", "timesheets", "calc_models", "calc_datasets",
               "report_templates", "report_schedules", "ui_prefs", "doc_kits", "analytic_metrics",
               "sync_ops", "sys_protocols", "search_saves", "automation_rules", "rule_runs",
               "meeting_votes", "cost_rates"]
# kind -> (table, [(jsKey, column, type)])  type: t=text i=int f=real j=jsonb b=bool
ENT = {
 "project": ("projects", [("id","id","t"),("code","code","t"),("name","name","t"),("cat","cat","t"),("status","status","t"),
   ("pm","pm","t"),("start","start","t"),("end",'"end"',"t"),("budgetHours","budget_hours","i"),("team","team","j"),
   ("desc","descr","t"),("baseline","baseline","j"),("baselineAt","baseline_at","i"),("createdAt","created_at","i"),
   ("archivedAt","archived_at","i"),("archivedFrom","archived_from","t"),("revision","revision","i"),
   ("attrs","attrs","j"),("closure","closure","j"),("baselines","baselines","j"),("links","links","j"),("templateId","template_id","t")]),
 "task": ("tasks", [("id","id","t"),("code","code","t"),("projectId","project_id","t"),("parent","parent","t"),
   ("title","title","t"),("type","type","t"),("status","status","t"),("priority","priority","t"),("assignee","assignee","t"),
   ("start","start","t"),("end",'"end"',"t"),("planHours","plan_hours","i"),("progress","progress","i"),
   ("result","result","t"),("blockReason","block_reason","t"),("deps","deps","j"),("comments","comments","j"),
   ("desc","descr","t"),("createdAt","created_at","i"),("createdBy","created_by","t"),("meetingId","meeting_id","t"),("riskId","risk_id","t"),
   ("directive","directive","j"),("revision","revision","i"),
   ("attrs","attrs","j"),("coassignees","coassignees","j"),("acceptance","acceptance","j"),("attachments","attachments","j"),
   ("history","history","j"),("actualStart","actual_start","t"),("actualEnd","actual_end","t")]),
 "risk": ("risks", [("id","id","t"),("code","code","t"),("title","title","t"),("cat","cat","t"),("projectId","project_id","t"),
   ("p","p","i"),("i","i","i"),("strategy","strategy","t"),("owner","owner","t"),("status","status","t"),("review","review","t"),
   ("residual","residual","j"),("desc","descr","t"),("measures","measures","j"),("history","history","j"),("events","risk_events","j"),("revision","revision","i"),("attrs","attrs","j"),("links","links","j")]),
 "doc": ("docs", [("id","id","t"),("code","code","t"),("title","title","t"),("type","type","t"),("projectId","project_id","t"),
   ("taskId","task_id","t"),("riskId","risk_id","t"),("meetingId","meeting_id","t"),("status","status","t"),("author","author","t"),("revision","revision","i"),
   ("attrs","attrs","j"),("route","route","j"),("classifier","classifier","j")]),
 "calc": ("calcs", [("id","id","t"),("code","code","t"),("title","title","t"),("model","model","t"),("ver","ver","t"),
   ("projectId","project_id","t"),("taskId","task_id","t"),("by","by_user","t"),("ts","ts","i"),("status","status","t"),
   ("verifiedBy","verified_by","t"),("verifiedAt","verified_at","i"),("inputs","inputs","j"),("outputs","outputs","j"),("runs","runs","j"),("revision","revision","i")]),
 "time": ("time_entries", [("id","id","t"),("userId","user_id","t"),("taskId","task_id","t"),("projectId","project_id","t"),
   ("date","date","t"),("hours","hours","f"),("act","act","t"),("comment","comment","t"),("status","status","t"),("approvedBy","approved_by","t"),("revision","revision","i"),("attrs","attrs","j"),("sheetId","sheet_id","t")]),
 "meeting": ("meetings", [("id","id","t"),("code","code","t"),("title","title","t"),("type","type","t"),("date","date","t"),
   ("time","mtime","t"),("chair","chair","t"),("secretary","secretary","t"),("attendees","attendees","j"),
   ("status","status","t"),("agenda","agenda","j"),("decisions","decisions","j"),("protocol","protocol","j"),
   ("materials","materials","j"),("projects","projects","j"),("recurrence","recurrence","j"),
   ("planLog","plan_log","j"),("seriesId","series_id","t"),
   ("participants","participants","j"),("actual","actual_composition","j"),
   ("requisites","requisites","j"),("draft","protocol_draft","j"),("run","run","j"),
   ("meetRoles","meet_roles","j"),("meetRights","meet_rights","j"),("revision","revision","i")]),
 "template": ("templates", [("id","id","t"),("code","code","t"),("name","name","t"),("kind","kind","t"),
   ("meetTypes","meet_types","j"),("version","version","i"),("status","status","t"),("isDefault","is_default","b"),
   ("org","org","t"),("note","note","t"),("blocks","blocks","j"),("history","history","j"),
   ("author","author","t"),("createdAt","created_at","i"),("updatedAt","updated_at","i"),("updatedBy","updated_by","t"),("revision","revision","i")]),
 "calEvent": ("cal_events", [("id","id","t"),("title","title","t"),("date","date","t"),("time","mtime","t"),
   ("type","type","t"),("participants","participants","j"),("note","note","t"),("revision","revision","i"),("attrs","attrs","j")]),
 "report": ("reports", [("id","id","t"),("code","code","t"),("type","type","t"),("title","title","t"),("params","params","j"),
   ("ts","ts","i"),("by","by_user","t"),("status","status","t"),("html","html","t"),("revision","revision","i"),
   ("lineage","lineage","j"),("route","route","j"),("templateId","template_id","t"),("period","period","j")]),
}
ENT["dashboard"] = ("dashboards", [("id","id","t"),("owner","owner","t"),("name","name","t"),("description","description","t"),("category","category","t"),("scope","scope","t"),("projectId","project_id","t"),("department","department","t"),("visibility","visibility","t"),("status","status","t"),("definition","definition","j"),("versions","versions","j"),("acl","acl","j"),("favorites","favorites","j"),("history","history","j"),("publishedVersion","published_version","i"),("definitionVersion","definition_version","i"),("createdAt","created_at","i"),("updatedAt","updated_at","i"),("revision","revision","i")])
ENT["metric"] = ("metrics", [("id","id","t"),("owner","owner","t"),("name","name","t"),("definition","definition","j"),("source","source","t"),("unit","unit","t"),("version","version","i"),("public","public","b"),("createdAt","created_at","i"),("updatedAt","updated_at","i"),("revision","revision","i")])
STATE_KEYS = {"project":"projects","task":"tasks","risk":"risks","doc":"docs","calc":"calcs","time":"time",
              "meeting":"meetings","calEvent":"calEvents","report":"reports","template":"templates",
              "dashboard":"dashboards","metric":"metrics"}

# Поля углубления v1.30.0: в снимке состояния передаются только при непустом значении.
# Пустые контейнеры 10 000 задач добавляли ~1 МБ к снимку и ~40 % времени сборки,
# что выводило загрузку страницы за порог §9.1 (2 с) при 10 одновременных пользователях.
# Клиент читает эти поля как «отсутствие = пусто», карточка RPC *.card отдаёт их всегда.
SPARSE_STATE_FIELDS = {
    "project": frozenset(("attrs","closure","baselines","links","templateId")),
    "task": frozenset(("attrs","coassignees","acceptance","attachments","history","actualStart","actualEnd")),
    "risk": frozenset(("attrs","links")),
    "doc": frozenset(("attrs","route","classifier")),
    "time": frozenset(("attrs","sheetId")),
    "calEvent": frozenset(("attrs",)),
    "report": frozenset(("lineage","route","templateId","period")),
}


def sparse_state_obj(kind, obj):
    """Проекция сущности для снимка/дельты: пустые поля углубления не передаются.
    Правило едино для полного снимка и дельты — иначе слияние дельты на клиенте
    не воспроизводило бы полный снимок (проверяет tests/delta_test.py)."""
    sparse = SPARSE_STATE_FIELDS.get(kind)
    if not sparse:
        return obj
    return {k: v for k, v in obj.items() if not (k in sparse and not v)}

# Этап 3 (PERF-01/BUG-009): снимок состояния на целевом объёме (100 проектов / 10 000 задач,
# ТТ-2 §9.1) — это ~5 МБ JSON. Строить и сериализовать его заново на каждый RPC при 10
# одновременных пользователях означало сотни мегабайт пиковой памяти и срыв процесса.
# Поэтому: сырые строки кэшируются на ревизию и разделяются между пользователями,
# готовый JSON — на пару (пользователь, ревизия), число одновременных сборок ограничено.
STATE_CACHE_MAX = 4      # записей готового JSON в LRU (≈4 × 5 МБ на целевом объёме §9.1)
COLL_CACHE_MAX = 32      # расширенные коллекции снимка (M11 стоимость и др.) на (пользователь, ревизия)
_PHASE_LOG_S = float(os.environ.get("SUPIP_PHASE_LOG_S") or 0)
SLOW_LOG_S = float(os.environ.get("SUPIP_SLOW_LOG_S") or 1.0)   # порог журнала медленных запросов
POOL_WAIT_S = 20.0       # ожидание свободного соединения пула вместо мгновенного отказа
STATE_BUILD_PARALLEL = 2 # одновременных сборок снимка — по числу ядер (ограничение пиковой памяти)

class RawJSON:
    """Уже сериализованный фрагмент JSON: send_json вставляет его без повторного dumps."""
    __slots__ = ("data",)
    def __init__(self, data): self.data = data

# ---------------- M15: корреляция и целостность журнала ----------------
AUDIT_CTX = contextvars.ContextVar("supip_audit_context", default=None)
AUDIT_CHECKPOINT_LOCK = threading.Lock()

def audit_context(**kw):
    return AUDIT_CTX.set({k: str(v)[:100] for k, v in kw.items() if v})

def audit_context_reset(token):
    AUDIT_CTX.reset(token)

def audit_hash(prev, event):
    body = {k: event.get(k) for k in ("seq", "ts", "cat", "level", "user_id", "module", "action", "obj", "obj_id", "details", "correlation_id")}
    raw = json.dumps({"prev": prev, "event": body}, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def audit_checkpoint_path():
    return os.path.join(FILES_DIR, ".audit-checkpoint.json")

def audit_checkpoint():
    try:
        with open(audit_checkpoint_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("hash") else None
    except (OSError, ValueError):
        return None

def save_audit_checkpoint(row):
    # Контрольное значение хранится отдельно от таблицы events и входит в файловый состав
    # резервного комплекта. Это не защищает от согласованного изменения обоих хранилищ
    # администратором ОС; внешний неизменяемый архив задаётся политикой заказчика.
    os.makedirs(FILES_DIR, exist_ok=True)
    data = {"seq": int(row["seq"]), "hash": row["hash"], "ts": now_ms()}
    tmp = audit_checkpoint_path() + ".tmp-" + secrets.token_hex(4)
    with AUDIT_CHECKPOINT_LOCK:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, sort_keys=True); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, audit_checkpoint_path()); _fsync_dir(FILES_DIR)
    return data

def verify_audit_rows(rows, initial_prev=""):
    prev = initial_prev; checked = 0; errors = []
    for r in rows:
        if r.get("prev_hash") != prev:
            errors.append({"seq": int(r["seq"]), "reason": "PREVIOUS_HASH"})
        expected = audit_hash(r.get("prev_hash") or "", r)
        if r.get("hash") != expected:
            errors.append({"seq": int(r["seq"]), "reason": "EVENT_HASH"})
        prev = r.get("hash") or ""; checked += 1
    return {"ok": not errors, "checked": checked, "errors": errors, "headHash": prev}

class DB:
    def __init__(self, dsn):
        # 32 соединения: запрос берёт соединение на сессию и ещё одно на обработчик, поэтому
        # профиль §9.1 (10 пользователей) занимает до 20; 24 давали «pool exhausted» на пике.
        self.pool = psycopg2.pool.ThreadedConnectionPool(1, 32, dsn)   # этап 3: запас на параллельные чтения
        self.wlock = threading.Lock()
        self._state_lock = threading.Lock()
        self._state_cache = collections.OrderedDict()
        # Стоимость по проектам и прочие расширенные коллекции считаются по всем задачам сразу:
        # без кэша каждый сброс снимка (а он случается на каждую запись) повторял эту работу.
        self._coll_cache = collections.OrderedDict()
        # Справочники и хвост журнала: ключ — (вид, ревизия). Пользователи, роли, настройки и
        # права совещаний кэшируются по ревизии содержимого, события — по ревизии журнала.
        self._aux_cache = collections.OrderedDict()
        # «Ревизия содержимого»: последняя ревизия, которая изменила данные, а не только журнал.
        # Коллекции дельты кэшируются по ней, поэтому записи в журнал M15 не сбрасывают их у всех.
        self._content_rev = 0
        # Эпоха содержимого: счётчик, который двигается под блокировкой записи в момент
        # bump(), то есть ДО фиксации транзакции. Кэши коллекций дельты ключуются эпохой, а
        # не ревизией: ревизия становится видна читателю сразу после COMMIT, а сервер узнавал
        # о ней только в patch_rows_cache — в этом окне клиент получал свежую ревизию со
        # старыми коллекциями (например, прежний порог в настройках) и больше их не обновлял.
        self._content_epoch = 0
        # Эпоха журнала: двигается на любом bump() (в том числе на операциях, которые
        # пишут только журнал M15). Кэш событий ключуется ею — по той же причине, что и
        # коллекции: ревизия видна читателю до публикации содержимого сервером.
        self._journal_epoch = 0
        # Ревизия стоимости M11: комментарии и вложения часы не меняют, поэтому расчёт
        # стоимости (0,17 с на 10 000 задач) не повторяется на каждое обсуждение.
        self._cost_rev = 0
        self._pending_content = False
        # Этап 4: кольцевой журнал изменений по ревизиям для дельта-синхронизации.
        self._change_log = collections.OrderedDict()
        self._pending_changes = {}
        self._pending_safe = False   # (user_id, rev) -> bytes
        self._rows_cache = None                         # (rev, {kind: rows})
        self._frag_cache = None                         # (rev, {kind: {id: bytes JSON}})
        self._rows_dirty = False                        # строки изменены, кэш нужно перечитать/пропатчить
        self._rows_event = None                         # single-flight: загрузка строк одним потоком
        self._rows_loading_rev = None
        self._build_sem = threading.BoundedSemaphore(STATE_BUILD_PARALLEL)
        conn = self.get()
        try:
            with conn.cursor() as cur:
                cur.execute(SCHEMA)
                # Сходимость схемы: все DDL миграций идемпотентны (IF NOT EXISTS) и применяются
                # независимо от записанной версии — это чинит базы, где версия схемы опережала
                # фактический состав таблиц/колонок (ТТ-2 §7.6: обновление не должно ломать установку).
                for ver in sorted(MIGRATIONS):
                    for sql in MIGRATIONS[ver]:
                        if sql.lstrip().upper().startswith(("CREATE", "ALTER")):
                            cur.execute(sql)
                cur.execute("INSERT INTO meta(k,v) VALUES('rev','1') ON CONFLICT DO NOTHING")
                cur.execute("INSERT INTO meta(k,v) VALUES('schema',%s) ON CONFLICT DO NOTHING", (str(SCHEMA_VERSION),))
                # Настройки по умолчанию — часть схемы: без них матрица полномочий пуста и
                # guard отказывает даже администратору (свежая рабочая установка).
                cur.execute("INSERT INTO settings(id,data) VALUES(1,%s) ON CONFLICT (id) DO NOTHING",
                            (psycopg2.extras.Json(default_settings()),))
            conn.commit()
        finally: self.put(conn)
    def invalidate_state_cache(self):
        """Полный сброс кэша снимков (восстановление БД, пересоздание демо-набора).
        Безопасно и при откате транзакции — теряется только кэш, не корректность."""
        self._drop_rev_caches()
        with self._state_lock:
            self._state_cache.clear()
            self._coll_cache.clear()
            self._aux_cache = {}
            self._rows_cache = None
            self._rows_dirty = False
            self._frag_cache = None
            # Сырой SQL/восстановление не описаны поэлементно: клиент должен получить полный снимок.
            self._change_log.clear()
            self._pending_changes = {}
            self._pending_safe = False
    def _drop_rev_caches(self):
        """Сброс производных кэшей, ключованных ревизией (панель стоимости M11 и подобные).

        Ревизия БД после восстановления остаётся прежней, поэтому кэш «ревизия → снимок»
        продолжал отдавать состояние ДО восстановления: удалённый проект оставался в
        панели стоимости. Сбрасываем все такие кэши одним правилом, а не по списку.
        """
        try:
            for name, val in list(deepcore.G.items()):
                if name.endswith("_BY_REV") and isinstance(val, dict):
                    val.clear()
        except Exception:
            LOG.warning("Сброс производных кэшей не выполнен: %s", traceback.format_exc())

    def _invalidate_rows(self):
        """Сброс кэша строк/снимков после точечной записи сущности. Журнал дельты сохраняется."""
        with self._state_lock:
            self._state_cache.clear()
            self._coll_cache.clear()
            self._rows_cache = None
            self._rows_dirty = False
            self._frag_cache = None
            self._pending_content = True
    def _invalidate_json(self):
        """Сброс только готовых снимков: состав строк не изменился (например, запись аудита),
        но содержимое снимка изменилось. Строки справочников остаются в кэше."""
        with self._state_lock:
            self._state_cache.clear()
            # Хвост журнала кэшируется на ревизию, а запись в журнал ревизию не поднимает
            # (отказы прав и чтения пишутся отдельным соединением). Без сброса этого кэша
            # новый событие не попадало бы в снимок до следующей записи.
            self._aux_cache = {k: v for k, v in self._aux_cache.items()
                               if k[0] not in ("events", "events_tail")}
            # Коллекции дельты (каталог, права, настройки, панели) от журнала не зависят:
            # события передаются в дельте отдельным полем. Их кэш сохраняется.
    def get(self):
        """Соединение из пула с коротким ожиданием.

        Пик одновременных запросов не должен превращаться в ошибку «connection pool exhausted»:
        подождать освобождения дешевле, чем отказать пользователю. Ожидание ограничено, чтобы
        зависший обработчик не заблокировал сервер навсегда.
        """
        deadline = time.time() + POOL_WAIT_S
        t0 = time.time()
        while True:
            try:
                c = self.pool.getconn()
                if time.time() - t0 >= 0.2:
                    LOG.warning("Пул: соединение ожидалось %.2f с", time.time() - t0)
                return c
            except psycopg2.pool.PoolError:
                if time.time() >= deadline:
                    LOG.error("Пул соединений исчерпан: ожидание %.1f с истекло", POOL_WAIT_S)
                    raise
                time.sleep(0.02)
    def put(self, c): self.pool.putconn(c)
    def row2obj(self, kind, row):
        if kind in ("dashboard", "metric"):
            o = dict(row.get("definition") or {}); o["id"] = row["id"]; o["revision"] = row["revision"]
            if kind == "metric":
                for js,col,ty in ENT[kind][1]:
                    if col not in ("definition","id","revision"): o[js]=row[col]
                o["definition"] = row["definition"]
            return o
        _, fields = ENT[kind]
        o = {}
        for js, col, ty in fields:
            o[js] = row[col.strip('"')]
        return o
    def obj2row(self, kind, o):
        if kind in ("dashboard", "metric"):
            o = dict(o); definition = o.pop("definition") if kind == "metric" else {k:v for k,v in o.items() if k not in ("id","revision")}
            out={"id":o["id"],"revision":o.get("revision",1),"definition":psycopg2.extras.Json(definition)}
            for js,col,ty in ENT[kind][1]:
                if col not in out:
                    v=o.get(js)
                    if ty=="j": v=psycopg2.extras.Json(v if v is not None else ([] if js in ("versions","favorites","history") else {}))
                    if ty=="b": v=bool(v)
                    out[col]=v
            return out
        _, fields = ENT[kind]
        vals = {}
        for js, col, ty in fields:
            v = o.get(js)
            if ty == "t" and v is None and js in ("seriesId", "archivedFrom", "actualStart", "actualEnd",
                                                 "sheetId", "templateId"): v = ""   # записи прежних версий и новые текстовые поля
            if js == "revision" and v is None: v = 1
            if ty == "b": v = bool(v)
            if ty == "j": v = psycopg2.extras.Json(v if v is not None else ([] if js in ("team","deps","comments","measures","history","events","attendees","agenda","decisions","participants","runs",
                                                    "materials","projects","planLog","blocks","meetTypes","coassignees","attachments","baselines","links") else {}))
            vals[col.strip('"')] = v
        return vals
    def get_ent(self, cur, kind, id_):
        table, _ = ENT[kind]
        cur.execute(f"SELECT * FROM {table} WHERE id=%s", (id_,))
        r = cur.fetchone()
        if not r: return None
        o = self.row2obj(kind, r)
        if kind == "doc":
            cur.execute("SELECT v,ts,by_user,size,note,file_name,stored,sha256 FROM doc_versions WHERE doc_id=%s ORDER BY v", (id_,))
            o["versions"] = [{"v":x["v"],"ts":x["ts"],"by":x["by_user"],"size":x["size"],"note":x["note"],"name":x["file_name"],"stored":x["stored"],"sha256":x["sha256"]} for x in cur.fetchall()]
        return o
    def all_ent(self, cur, kind, order="code"):
        """Все сущности вида. Обычный курсор и только нужные столбцы: на 10 000 задач это
        втрое дешевле RealDictCursor + SELECT * (замер этапа 3: 0.306 с → 0.096 с)."""
        if kind in ("dashboard","metric"):
            cur.execute("SELECT * FROM "+ENT[kind][0]+" ORDER BY id")
            return [self.row2obj(kind,r) for r in cur.fetchall()]
        table, fields = ENT[kind]
        oc = order if order in [c.strip('"') for _,c,_ in fields] else "id"
        names = [js for js, _, _ in fields]
        with cur.connection.cursor() as pc:
            pc.execute('SELECT %s FROM %s ORDER BY %s' % (", ".join(c for _, c, _ in fields), table, oc))
            rows = [dict(zip(names, r)) for r in pc.fetchall()]
        if kind == "doc":
            cur.execute("SELECT doc_id,v,ts,by_user,size,note,file_name,stored,sha256 FROM doc_versions ORDER BY doc_id,v")
            vs = {}
            for x in cur.fetchall():
                vs.setdefault(x["doc_id"], []).append({"v":x["v"],"ts":x["ts"],"by":x["by_user"],"size":x["size"],"note":x["note"],"name":x["file_name"],"stored":x["stored"],"sha256":x["sha256"]})
            for o in rows: o["versions"] = vs.get(o["id"], [])
        return rows
    def directives(self, cur, order="code"):
        """Только поручения (type='directive'). На целевом объёме §9.1 (10 000 задач)
        реестры и отчёты M13/M15 выбирали все строки ради единиц поручений — отбор
        перенесён в SQL, где он поддержан частичным индексом ix_tasks_directive."""
        table, fields = ENT["task"]
        oc = order if order in [c.strip('"') for _, c, _ in fields] else "id"
        names = [js for js, _, _ in fields]
        with cur.connection.cursor() as pc:
            pc.execute("SELECT %s FROM %s WHERE type='directive' ORDER BY %s"
                       % (", ".join(c for _, c, _ in fields), table, oc))
            return [dict(zip(names, r)) for r in pc.fetchall()]
    def _invalidate_entity(self):
        """Сброс зависимых кэшей после изменения одной сущности.

        Кэш сырых строк не выбрасывается: он помечается грязным, и после фиксации
        транзакции строки правятся точечно (patch_rows_cache). Полное перечитывание
        10 000 задач на каждое сохранение — это 0,4 с на целевом объёме §9.1.
        """
        with self._state_lock:
            self._state_cache.clear()
            # Фрагменты JSON (по одному на сущность) не выбрасываем: при фиксации записи
            # patch_rows_cache переносит их на новую ревизию, снимая только изменённые.
            # Иначе каждая запись заставляла заново сериализовать 10 000 задач.
            # Кэш справочников (пользователи, роли, настройки, права совещаний) не чистим:
            # его ключ — ревизия содержимого, а запись её поднимает, поэтому на новой ревизии
            # справочники собираются заново.
            self._rows_dirty = True

    def save_ent(self, cur, kind, o, bump_rev=True):
        """Запись сущности. При обновлении ревизия растёт (оптимистичная блокировка, этап 3);
        bump_rev=False — техническая нормализация старых записей без изменения смысла данных."""
        table, fields = ENT[kind]
        vals = self.obj2row(kind, o)
        cols = [c for _,c,_ in fields]
        names = [c.strip('"') for c in cols]
        quoted = ", ".join(cols)
        ph = ", ".join(["%s"]*len(cols))
        upd = ", ".join(f"{c}=EXCLUDED.{c}" for c in cols if c not in ("id", "revision"))
        if bump_rev: upd += f", revision={table}.revision+1"
        cur.execute(f"INSERT INTO {table}({quoted}) VALUES({ph}) ON CONFLICT (id) DO UPDATE SET {upd}",
                    [vals[n] for n in names])
        cur.execute(f"SELECT revision FROM {table} WHERE id=%s", (o["id"],))
        r = cur.fetchone()
        if r: o["revision"] = r["revision"] if isinstance(r, dict) else r[0]
        self._invalidate_entity()
        self._pending_changes[(kind, o["id"])] = False
    def del_ent(self, cur, kind, id_):
        table, _ = ENT[kind]
        cur.execute(f"DELETE FROM {table} WHERE id=%s", (id_,))
        self._invalidate_entity()
        self._pending_changes[(kind, id_)] = True
    def settings(self, cur):
        cur.execute("SELECT data FROM settings WHERE id=1")
        r = cur.fetchone()
        return r["data"] if r else None
    def save_settings(self, cur, s):
        cur.execute("INSERT INTO settings(id,data) VALUES(1,%s) ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data", (psycopg2.extras.Json(s),))
        self._invalidate_rows()
    def bump(self, cur):
        cur.execute("UPDATE meta SET v=(v::bigint+1)::text WHERE k='rev' RETURNING v")
        v = int(cur.fetchone()["v"])
        with self._state_lock:
            self._change_log[v] = {"entities": self._pending_changes, "safe": self._pending_safe}
            while len(self._change_log) > 128: self._change_log.popitem(last=False)
            self._change_log[v]["content"] = bool(self._pending_changes or self._pending_content)
            if self._pending_content:
                # Двигаем эпоху до COMMIT: читатель, увидевший новую ревизию, обязан увидеть
                # и новую эпоху, иначе закэширует старые коллекции под новой ревизией.
                self._content_epoch += 1
            # Журнал меняется на любом bump(); читатель, увидевший новую ревизию, обязан
            # увидеть и новую эпоху журнала, иначе закэширует строки журнала без события.
            self._journal_epoch += 1
            self._pending_content = False
            self._pending_changes = {}
            self._pending_safe = False
        return v

    def begin_write(self, action):
        """Под wlock перед обработчиком записи: фиксирует класс операции для дельты."""
        with self._state_lock:
            self._pending_changes = {}
            self._pending_safe = action in DELTA_SAFE_ACTIONS
            # Содержимое меняет почти любая запись: модули углубления пишут собственные
            # таблицы напрямую, поэтому «нет save_ent» не значит «нет изменений».
            self._pending_content = action not in JOURNAL_ONLY_ACTIONS

    def delta_since(self, cur, user, known):
        """Дельта с ревизии known для пользователя. None => нужен полный снимок.
        Безопасно только если все ревизии в диапазоне описаны и не меняли видимость/структуру."""
        rev = self.rev(cur)
        if known == rev: return {"same": True, "rev": rev}
        if known is None or known <= 0 or known > rev: return None
        with self._state_lock:
            if not self._change_log: return None
            first = next(iter(self._change_log))
            if known < first - 1: return None
            entries = [self._change_log[r] for r in range(known + 1, rev + 1) if r in self._change_log]
            if len(entries) != rev - known: return None
            if any(not e["safe"] for e in entries): return None
            changed = {}
            for e in entries: changed.update(e["entities"])
        _t1 = time.time()
        perms = self.settings(cur)["perms"]
        role_perms = role_perms_of(self, cur, user)
        policy = access_policy(self, cur, user)
        _t2 = time.time()
        changed_out, removed_out = {}, {}
        changed_kinds = {kind for (kind, _id) in changed}
        for (kind, id_), deleted in changed.items():
            key = STATE_KEYS[kind]
            if deleted:
                removed_out.setdefault(key, []).append(id_)
                continue
            obj = self.get_ent(cur, kind, id_)
            if obj is None:
                removed_out.setdefault(key, []).append(id_)
                continue
            mod = {"project":"portfolio", "task":"tasks", "risk":"risks", "doc":"docs", "calc":"calcs",
                   "time":"time", "meeting":"meetings", "calEvent":"calendar", "report":"reports", "template":"meetings",
                   "dashboard":"builder", "metric":"builder"}[kind]
            if "view" not in role_perms.get(mod, []): continue
            if kind in ("dashboard","metric"):
                import dashboards as builder
                if not builder.visible(self,cur,user,obj) if kind=="dashboard" else obj not in builder.metric_rows(self,cur,user):
                    removed_out.setdefault(key,[]).append(id_); continue
                if kind=="dashboard": obj=builder.get(self,cur,user,id_)
            elif not object_visible(self, cur, user, kind, obj, policy):
                removed_out.setdefault(key, []).append(id_)
                continue
            if kind == "template": obj = tpl_pub(obj)
            changed_out.setdefault(key, []).append(sparse_state_obj(kind, obj))
        _t3 = time.time()
        cols = self._delta_collections(cur, user, policy, role_perms, rev, changed_kinds)
        _t4 = time.time()
        self._last_parts = (rev - known, _t2 - _t1, _t3 - _t2, _t4 - _t3,
                            len(changed_out), sum(len(v) for v in changed_out.values()))
        return {"same": False, "rev": rev, "changed": changed_out, "removed": removed_out, "collections": cols}

    def _cached_aux(self, cur, kind, loader, rev=None):
        """Строки, одинаковые для всех ролей, — одни на ревизию (журнал, каталог сотрудников).
        Фильтрация по правам идёт после чтения; само чтение 800 событий с jsonb повторялось
        на каждый ответ дельты каждому пользователю."""
        if rev is None: rev = self.rev(cur)
        cache = getattr(self, "_aux_cache", None)
        if cache is None:
            cache = self._aux_cache = {}
        hit = cache.get((kind, rev))
        if hit is not None:
            return hit
        hit = cache[(kind, rev)] = loader()
        while len(cache) > 32:
            cache.pop(next(iter(cache)))
        return hit

    def _events_rows(self, cur):
        def load():
            cur.execute("SELECT id,seq,ts,cat,level,user_id,module,action,obj,obj_id,details,correlation_id,prev_hash,hash FROM events ORDER BY seq DESC LIMIT 800")
            return cur.fetchall()
        return self._cached_aux(cur, "events", load, self._journal_epoch)

    def _events_tail(self, cur, user, role_perms):
        """Последние события журнала M15 для снимка: фильтр по правам модуля и по роли.
        Одна реализация на полный снимок и дельту — иначе дельта после операций, которые
        пишут только журнал (формирование отчёта), теряла бы новые события."""
        me_id = user["id"]
        # Фильтр по правам и роли — 800 строк на каждый запрос. Результат зависит только от
        # ревизии журнала и пользователя, поэтому кэшируется: в профиле §9.1 десять клиентов
        # пересобирали один и тот же список по десять раз за раунд.
        perms_key = (me_id, user["role"], tuple(sorted((m, tuple(v)) for m, v in role_perms.items())))
        def load_tail():
            return self._events_tail_uncached(self._events_rows(cur), user, role_perms)
        return self._cached_aux(cur, "events_tail", load_tail, (self._journal_epoch, perms_key))

    def _events_tail_uncached(self, rows, user, role_perms):
        me_id = user["id"]
        events = []
        for r in rows:
            if "view" not in role_perms.get(r["module"], []): continue
            if user["role"] not in ("admin", "head") and r["user_id"] != me_id: continue
            e = {"id":r["id"],"ts":r["ts"],"cat":r["cat"],"level":r["level"],"user":r["user_id"],"module":r["module"],
                 "action":r["action"],"obj":r["obj"],"objId":r["obj_id"],"details":r["details"],
                 "seq":r["seq"],"correlationId":r["correlation_id"],"prevHash":r["prev_hash"],"hash":r["hash"]}
            if user["role"] not in ("admin", "head"): e["details"] = {k:v for k,v in (e["details"] or {}).items() if k not in ("ip","login","password","token")}
            events.append(e)
        return events

    def _delta_collections(self, cur, user, policy, role_perms, rev, changed_kinds=None):
        """Малые коллекции полного снимка; сущности и meetingTasks в дельту не входят
        (безопасные операции не меняют связи совещание→задача).

        Дорогая часть (каталог сотрудников, матрица прав M16, настройки, роли, панели)
        зависит только от «ревизии содержимого»: операция может поднять ревизию, изменив
        лишь журнал M15 (например, формирование отчёта). Такая операция не должна заставлять
        все сессии заново собирать коллекции — иначе на профиле §9.1 десять отчётов в раунде
        превращались в десять полных пересборок у каждого клиента.
        """
        me_id = user["id"]
        # Стоимость M11 строится по задачам, проектам и списаниям. Если операция их не
        # касалась, клиент сохраняет прежнее значение.
        skip_cost = changed_kinds is not None and not (set(changed_kinds) & {"task", "project", "time"})
        core = self._delta_core(cur, user, policy, role_perms, skip_cost)
        s = dict(core)
        s["events"] = self._events_tail(cur, user, role_perms)
        items, unread = notif_list(self, cur, me_id, 100)
        s["notifications"], s["notifUnread"] = items, unread
        if user["role"] in ("admin", "head"):
            cur.execute("SELECT id,owner_type,owner_id,user_id,offset_min,fire_at,sent_at FROM reminders ORDER BY fire_at")
        else:
            cur.execute("SELECT id,owner_type,owner_id,user_id,offset_min,fire_at,sent_at FROM reminders WHERE user_id=%s ORDER BY fire_at", (me_id,))
        s["reminders"] = [dict(r) for r in cur.fetchall()]
        return s

    def _delta_core(self, cur, user, policy, role_perms, skip_cost):
        """Коллекции, зависящие от содержимого (не от журнала), с кэшем на (пользователь, содержимое)."""
        me_id = user["id"]
        epoch = self._content_epoch
        key = (me_id, epoch, bool(skip_cost))
        with self._state_lock:
            hit = self._coll_cache.get(key)
            if hit is not None:
                self._coll_cache.move_to_end(key)
                return hit
        s = {"v": 4, "me": me_id,
             "server": {"name": APP_NAME, "version": VERSION, "db": "PostgreSQL", "profile": RUN_PROFILE}}
        full_directory = user["role"] in ("admin", "head") or "edit" in role_perms.get("resources", [])
        users = []
        for x in self._cached_aux(cur, "users", lambda: self.users_public(cur), epoch):
            public = {k:x[k] for k in ("id","name","role","position","department","color")}
            public["customRole"] = x.get("customRole"); public["roleName"] = x.get("roleName")
            if full_directory or x["id"] == me_id:
                public.update(login=x["login"], capacity=x["capacity"], blocked=x["blocked"], absences=x["absences"], accessProjects=x.get("accessProjects", []))
            users.append(public)
        s["users"] = users
        s["access"] = {"scope": policy["scope"], "projects": sorted(policy["projects"]) if policy["projects"] is not None else None}
        s["roles"] = {**{k: {"name": v} for k, v in ROLES.items()},
                      **{k: {"name": c["name"], "base": c["base"]}
                         for k, c in self._cached_aux(cur, "roles", lambda: custom_roles_of(self, cur), epoch).items()}}
        full_settings = self._cached_aux(cur, "settings", lambda: self.settings(cur), epoch)
        if user["role"] == "admin": s["settings"] = full_settings
        else:
            s["settings"] = {k:full_settings[k] for k in ("wip","sessionMin","loadWarn","loadOver","dicts","dirControl","modulesDisabled","auditRetentionDays") if k in full_settings}
            s["settings"]["perms"] = {user["role"]: role_perms}
            _wp = full_settings.get("widgets", {})
            s["settings"]["widgets"] = {me_id: _wp[me_id]} if me_id in _wp else {}
            s["settings"]["notifPrefs"] = {me_id: full_settings.get("notifPrefs", {}).get(me_id, {})}
        s["meetperms"] = self._cached_aux(cur, "meetperms", lambda: meet_perms_of(self, cur), epoch)
        s["meetmy"] = meet_my(self, cur, user)
        s.update(self._builder_collections(cur, user, epoch, skip_cost=skip_cost))
        with self._state_lock:
            self._coll_cache[key] = s
            while len(self._coll_cache) > COLL_CACHE_MAX * 4:
                self._coll_cache.popitem(last=False)
        return s

    def _builder_collections(self, cur, user, rev=None, skip_cost=False):
        """Расширенные коллекции снимка с кэшем на (пользователь, ревизия).

        Коллекции зависят и от роли (видимость), и от данных, поэтому ключ двойной. Кэш
        сбрасывается там же, где сбрасывается снимок: любая запись меняет и коллекции.
        Без него стоимость M11 пересчитывалась по всем 10 000 задач на каждую запись.
        """
        if rev is None: rev = self.rev(cur)
        skip = ("cost",) if skip_cost else ()
        key = (user["id"], rev, bool(skip_cost))
        with self._state_lock:
            hit = self._coll_cache.get(key)
            if hit is not None:
                self._coll_cache.move_to_end(key)
                return dict(hit)
        import dashboards as builder
        import deepcore
        out = {"dashboards":[builder.get(self,cur,user,x["id"]) for x in self.all_ent(cur,"dashboard") if builder.visible(self,cur,user,x)],
               "metrics":builder.metric_rows(self,cur,user), "dashboardCatalog":builder.catalog(self,cur,user)}
        token = deepcore.SKIP_COLLECTIONS.set(frozenset(skip))
        try:
            for ext in STATE_EXTENSIONS:
                out.update(ext(self, cur, user))
        finally:
            deepcore.SKIP_COLLECTIONS.reset(token)
        with self._state_lock:
            self._coll_cache[key] = out
            while len(self._coll_cache) > COLL_CACHE_MAX:
                self._coll_cache.popitem(last=False)
        return dict(out)
    def rev(self, cur):
        cur.execute("SELECT v FROM meta WHERE k='rev'"); return int(cur.fetchone()["v"])
    def audit_backfill(self, cur):
        """Связывает события старых версий в порядке последовательности; идемпотентно."""
        cur.execute("SELECT * FROM events ORDER BY seq")
        rows = [dict(r) for r in cur.fetchall()]
        prev = ""; changed = 0
        for r in rows:
            if r.get("hash"):
                prev = r["hash"]; continue
            r["prev_hash"] = prev; r["hash"] = audit_hash(prev, r)
            cur.execute("UPDATE events SET prev_hash=%s, hash=%s WHERE id=%s", (prev, r["hash"], r["id"]))
            prev = r["hash"]; changed += 1
        return changed

    def audit(self, cur, cat, level, user_id, module, action, obj="", obj_id="", details=None):
        """Первичная запись M15. Ошибка журнала отклоняет операцию, а не теряется молча."""
        ctx = AUDIT_CTX.get() or {}
        details = dict(details or {}) if isinstance(details, dict) else {"value": details}
        for k in ("correlationId", "requestId", "sessionId"):
            if ctx.get(k): details.setdefault(k, ctx[k])
        details = mask_secrets(details)
        correlation = str(details.get("correlationId") or ctx.get("correlationId") or details.get("requestId") or "")[:100]
        try:
            # Цепочка сериализуется глобальной блокировкой записи сервера (db.wlock)
            # и блокировкой входа; номер выдаёт PostgreSQL.
            cur.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1")
            head = cur.fetchone(); prev = head["hash"] if head else ""
            cur.execute("""INSERT INTO events(id,ts,cat,level,user_id,module,action,obj,obj_id,details,correlation_id,prev_hash,hash)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'') RETURNING seq,ts""",
                        (uid("e"), now_ms(), cat, level, user_id or "system", module, action, obj, obj_id or "",
                         psycopg2.extras.Json(details), correlation, prev))
            row = cur.fetchone()
            event = {"seq": row["seq"], "ts": row["ts"], "cat": cat, "level": level, "user_id": user_id or "system",
                     "module": module, "action": action, "obj": obj, "obj_id": obj_id or "",
                     "details": details, "correlation_id": correlation}
            digest = audit_hash(prev, event)
            cur.execute("UPDATE events SET hash=%s WHERE seq=%s", (digest, row["seq"]))
        except psycopg2.Error as e:
            LOG.critical("M15 AUDIT_UNAVAILABLE: cat=%s module=%s action=%s error=%s", cat, module, action, e.pgcode or type(e).__name__)
            raise RpcError("Журнал аудита недоступен; операция не выполнена", "Журналирование", 503, "AUDIT_UNAVAILABLE")
        self._invalidate_json()
    def patch_rows_cache(self, cur, rev, action=None):
        """Переносит кэш строк на новую ревизию без перечитывания 10 000 задач.

        Запись меняет одну-две сущности, но сбрасывала кэш целиком: следующая дельта
        или снимок заново читали весь реестр (0,4 с на целевом объёме §9.1) — и это
        повторялось на каждое сохранение. Здесь строки правятся точечно: изменённые
        сущности перечитываются по id, остальные переиспользуются.
        Удаление/вставка в список — с сохранением порядка по коду (как в all_ent).
        Если вид неизвестен, кэш просто сбрасывается: корректность важнее скорости.
        """
        with self._state_lock:
            c = self._rows_cache
            pending = dict(self._pending_changes)
            safe = self._pending_safe
            entry = self._change_log.get(rev) or {}
            if not pending:
                # bump() уже перенёс состав изменений в журнал ревизий и очистил счётчик.
                pending = dict(entry.get("entities") or {})
                safe = bool(entry.get("safe")) or safe
            # Ревизия содержимого двигается только после фиксации транзакции: иначе другой
            # поток мог бы закэшировать коллекции по новой ревизии, увидев старые данные.
            if entry.get("content") or self._pending_content:
                self._content_rev = rev
                self._pending_content = False
                if action not in COST_NEUTRAL_ACTIONS:
                    self._cost_rev = rev
        if c is None:
            with self._state_lock:
                self._rows_dirty = True
            return
        prev_rev, prev_rows = c
        if prev_rev != rev - 1:
            return
        if not pending:
            # Операция не изменила ни одной сущности (например, отчёт или аудит):
            # строки те же, копировать их незачем — переносим кэш на новую ревизию.
            if safe or action in DELTA_SAFE_ACTIONS:
                with self._state_lock:
                    if self._rows_cache is c and not self._rows_dirty:
                        self._rows_cache = (rev, prev_rows)
            return
        rows = {k: list(v) for k, v in prev_rows.items()}
        for (kind, id_), deleted in pending.items():
            if kind not in rows:
                with self._state_lock:
                    if self._rows_cache is c:
                        self._rows_cache = None
                        self._rows_dirty = False
                return
            lst = rows[kind]
            i = next((j for j, o in enumerate(lst) if o.get("id") == id_), -1)
            if deleted:
                if i >= 0: del lst[i]
                continue
            obj = self.get_ent(cur, kind, id_)
            if obj is None:
                if i >= 0: del lst[i]
                continue
            if i >= 0:
                lst[i] = obj
            else:
                import bisect
                key = obj.get("code") or obj.get("id")
                pos = bisect.bisect_left([o.get("code") or o.get("id") for o in lst], key)
                lst.insert(pos, obj)
        with self._state_lock:
            if self._rows_cache is c:
                self._rows_cache = (rev, rows)
                self._rows_dirty = False
                fc = self._frag_cache
                if fc is not None and fc[0] == prev_rev:
                    moved = {}
                    for kind, frags in fc[1].items():
                        d = dict(frags)
                        for (k, id_), _del in pending.items():
                            if k == kind:
                                d.pop(id_, None)
                        moved[kind] = d
                    self._frag_cache = (rev, moved)
                else:
                    self._frag_cache = None

    def _state_rows(self, cur, rev):
        """Сырые строки справочников на ревизию — одни на всех пользователей.
        ACL применяется позже фильтром, поэтому совместное использование строк безопасно:
        снимок их не мутирует (tpl_pub/users_public/events строят новые словари)."""
        # Single-flight: строки на ревизию читает ОДИН поток, остальные ждут его результат.
        # Без этого 10 одновременных запросов читали бы по 10 000 строк каждый — пик памяти
        # в десятки раз больше объёма самих данных (на целевом объёме §9.1 процесс срывался).
        while True:
            owner = False
            with self._state_lock:
                c = self._rows_cache
                if c is not None and c[0] == rev and not self._rows_dirty:
                    return c[1]
                if self._rows_event is not None and self._rows_loading_rev == rev:
                    ev = self._rows_event
                else:
                    ev = threading.Event()
                    self._rows_event = ev
                    self._rows_loading_rev = rev
                    owner = True
            if not owner:
                ev.wait(timeout=60)
                continue
            try:
                rows = {kind: self.all_ent(cur, kind, order="code" if kind not in ("time", "report", "calEvent") else "id")
                        for kind in STATE_KEYS}
                with self._state_lock:
                    self._rows_cache = (rev, rows)
                    self._rows_dirty = False
                return rows
            finally:
                with self._state_lock:
                    self._rows_event = None
                    self._rows_loading_rev = None
                ev.set()
    def _frag_list(self, kind, rev, rows):
        """JSON массива сущностей из построчных фрагментов, общих для всех пользователей
        на ревизии. Сериализация 10 000 задач выполняется один раз, а не заново для каждого
        из 10 одновременных клиентов: под GIL это и было основной задержкой ответа."""
        with self._state_lock:
            c = self._frag_cache
            if c is None or c[0] != rev:
                c = (rev, {})
                self._frag_cache = c
            frags = c[1].get(kind)
            if frags is None:
                frags = c[1][kind] = {}
        sparse = SPARSE_STATE_FIELDS.get(kind)
        for o in rows:
            i = o["id"]
            if i not in frags:
                # Поля углубления v1.30.0 передаются в снимке только при непустом значении:
                # на целевом объёме §9.1 пустые контейнеры добавляли ~1 МБ к снимку
                # 10 000 задач и выводили загрузку страницы за порог 2 с. Карточка объекта
                # (RPC *.card) по-прежнему отдаёт полный состав полей.
                obj = sparse_state_obj(kind, o) if sparse else o
                frags[i] = json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")
        return b"[" + b",".join(frags[o["id"]] for o in rows) + b"]"
    def _encode_state(self, st, rev):
        """Сборка JSON снимка: крупные реестры — из кэша фрагментов, остальное обычным dumps."""
        lists = {v: k for k, v in STATE_KEYS.items()}
        parts = []
        for k, v in st.items():
            kb = json.dumps(k, ensure_ascii=False).encode("utf-8")
            if k in lists and isinstance(v, list):
                body = self._frag_list(lists[k], rev, v)
            else:
                body = json.dumps(v, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")
            parts.append(kb + b":" + body)
        return b"{" + b",".join(parts) + b"}"
    def state_json(self, cur, user):
        """Снимок состояния как готовые байты JSON с LRU-кэшем на (пользователь, ревизия).
        Повторные чтения при той же ревизии не пересобирают и не сериализуют 5 МБ заново."""
        rev = self.rev(cur)
        key = (user["id"], rev)
        with self._state_lock:
            hit = self._state_cache.get(key)
            if hit is not None:
                self._state_cache.move_to_end(key)
                return RawJSON(hit)
        with self._build_sem:
            with self._state_lock:
                hit = self._state_cache.get(key)
                if hit is not None:
                    self._state_cache.move_to_end(key)
                    return RawJSON(hit)
            st = self.state(cur, user["id"], user, rev=rev)
            raw = self._encode_state(st, rev)
            with self._state_lock:
                self._state_cache[key] = raw
                while len(self._state_cache) > STATE_CACHE_MAX:
                    self._state_cache.popitem(last=False)
            return RawJSON(raw)
    def users_public(self, cur):
        cur.execute("SELECT id,login,name,role,custom_role,position,department,capacity,color,blocked,absences,access_scope, access_projects FROM users ORDER BY id")
        rows = cur.fetchall()
        crs = custom_roles_of(self, cur)
        out = []
        for r in rows:
            d = dict(r, accessScope=r["access_scope"], accessProjects=r["access_projects"], customRole=r["custom_role"])
            d["roleName"] = crs[r["custom_role"]]["name"] if r["custom_role"] in crs else ROLES.get(r["role"], r["role"])
            out.append(d)
        return out
    def state(self, cur, me_id, user=None, rev=None):
        if user is None:
            cur.execute("SELECT * FROM users WHERE id=%s", (me_id,))
            row = cur.fetchone()
            if not row: raise RpcError("Пользователь не найден", "Доступ", 401, "NO_SESSION")
            user = dict(row)
        if rev is None: rev = self.rev(cur)
        s = {"v": 4, "rev": rev, "me": me_id,
             "server": {"name": APP_NAME, "version": VERSION, "db": "PostgreSQL", "profile": RUN_PROFILE}}
        policy = access_policy(self, cur, user)
        perms = self.settings(cur)["perms"]
        role_perms = role_perms_of(self, cur, user)
        visible = {}
        allrows = self._state_rows(cur, rev)
        for kind, key in STATE_KEYS.items():
            mod = {"project":"portfolio", "task":"tasks", "risk":"risks", "doc":"docs", "calc":"calcs",
                   "time":"time", "meeting":"meetings", "calEvent":"calendar", "report":"reports", "template":"meetings",
                   "dashboard":"builder", "metric":"builder"}[kind]
            rows = allrows[kind] if "view" in role_perms.get(mod, []) else []
            if kind not in ("dashboard","metric"):
                rows = [o for o in rows if object_visible(self, cur, user, kind, o, policy)]
            visible[kind] = {o["id"] for o in rows}
            s[key] = rows
        s["templates"] = [tpl_pub(t) for t in s["templates"]]
        # Каталог сотрудников: персональные сведения и логины не раскрываются всему портфелю.
        full_directory = user["role"] in ("admin", "head") or "edit" in perms.get(user["role"], {}).get("resources", [])
        users = []
        for x in self.users_public(cur):
            public = {k:x[k] for k in ("id","name","role","position","department","color")}
            public["customRole"] = x.get("customRole"); public["roleName"] = x.get("roleName")
            if full_directory or x["id"] == me_id:
                public.update(login=x["login"], capacity=x["capacity"], blocked=x["blocked"], absences=x["absences"], accessProjects=x.get("accessProjects", []))
            users.append(public)
        s["users"] = users
        s["access"] = {"scope": policy["scope"], "projects": sorted(policy["projects"]) if policy["projects"] is not None else None}
        s["roles"] = {**{k: {"name": v} for k, v in ROLES.items()},
                      **{k: {"name": c["name"], "base": c["base"]} for k, c in custom_roles_of(self, cur).items()}}
        s["events"] = self._events_tail(cur, user, role_perms)
        full_settings = self.settings(cur)
        if user["role"] == "admin": s["settings"] = full_settings
        else:
            s["settings"] = {k:full_settings[k] for k in ("wip","sessionMin","loadWarn","loadOver","dicts","dirControl") if k in full_settings}
            s["settings"]["perms"] = {user["role"]: role_perms}
            # Отсутствие ключа = профиль роли по умолчанию; пустой список = явный выбор пользователя.
            # Не подменяем отсутствие пустым списком: клиент иначе показывает пустой дашборд.
            _wp = full_settings.get("widgets", {})
            s["settings"]["widgets"] = {me_id: _wp[me_id]} if me_id in _wp else {}
            s["settings"]["notifPrefs"] = {me_id: full_settings.get("notifPrefs", {}).get(me_id, {})}
        # Матрица прав M16 — конфигурация ролей (не персональные данные): нужна клиенту
        # каждой роли для UX-зеркала mcan(); авторитетная проверка всё равно на сервере.
        s["meetperms"] = meet_perms_of(self, cur)
        s["meetmy"] = meet_my(self, cur, user)
        items, unread = notif_list(self, cur, me_id, 100)
        s["notifications"], s["notifUnread"] = items, unread
        if user["role"] in ("admin", "head"):
            cur.execute("SELECT id,owner_type,owner_id,user_id,offset_min,fire_at,sent_at FROM reminders ORDER BY fire_at")
        else:
            cur.execute("SELECT id,owner_type,owner_id,user_id,offset_min,fire_at,sent_at FROM reminders WHERE user_id=%s ORDER BY fire_at", (me_id,))
        s["reminders"] = [dict(r) for r in cur.fetchall()]
        cur.execute("SELECT id,meeting_id,decision_id,task_id,ts,by_user FROM meeting_tasks ORDER BY ts")
        s["meetingTasks"] = [dict(r) for r in cur.fetchall() if r["meeting_id"] in visible["meeting"] and r["task_id"] in visible["task"]]
        s.update(self._builder_collections(cur, user, self._content_epoch))
        return s

# ---------------- Демо-данные (эталонный набор) ----------------
def seed(db):
    conn = db.get()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT COUNT(*) AS n FROM users")
            if cur.fetchone()["n"] > 0: return False
            now = now_ms()
            users = [
                ("u1","admin","Соколов Артём","admin","Инженер-администратор",8,"#7c3aed","Инженерное подразделение"),
                ("u2","morozov","Морозов Дмитрий","head","Начальник инженерного подразделения",8,"#0e7490","Инженерное подразделение"),
                ("u3","volkova","Волкова Елена","pm","Руководитель проектов",8,"#2563eb","Группа управления проектами"),
                ("u4","lebedev","Лебедев Игорь","pm","Руководитель проектов",8,"#c026d3","Группа управления проектами"),
                ("u5","novikov","Новиков Сергей","exec","Инженер-конструктор",8,"#16a34a","Конструкторская группа"),
                ("u6","kozlova","Козлова Мария","exec","Инженер-расчётчик",8,"#ea580c","Расчётная группа"),
                ("u7","orlov","Орлов Павел","exec","Инженер-испытатель",8,"#0891b2","Группа испытаний"),
                ("u8","zaytseva","Зайцева Нина","observer","Специалист по качеству",8,"#64748b","Служба качества"),
            ]
            for id_,login,name,role,pos,cap,color,dept in users:
                salt,h = pass_hash("demo")
                abs_ = [{"from":D(6),"to":D(10),"reason":"Отпуск"}] if id_=="u7" else []
                cur.execute("INSERT INTO users(id,login,name,role,position,department,capacity,color,pass_salt,pass_hash,absences) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            (id_,login,name,role,pos,dept,cap,color,salt,h,psycopg2.extras.Json(abs_)))
            projects = [
                dict(id="p1",code="П-2026-01",name="Модернизация радиорелейной линии РРЛ-240",cat="Модернизация",status="Выполняется",pm="u3",start=D(-45),end=D(40),budgetHours=1200,team=["u3","u5","u6","u7"],desc="Модернизация действующей радиорелейной линии: замена приёмопередатчиков, пересчёт бюджета радиолинии, пусконаладка и приёмочные испытания.",baseline={},baselineAt=None,createdAt=now-45*DAY*1000),
                dict(id="p2",code="П-2026-02",name="Система мониторинга технологических параметров СМТП-3",cat="Разработка",status="Выполняется",pm="u4",start=D(-60),end=D(25),budgetHours=1600,team=["u4","u5","u6"],desc="Разработка аппаратно-программного комплекса сбора и визуализации технологических параметров производства.",baseline={},baselineAt=None,createdAt=now-60*DAY*1000),
                dict(id="p3",code="П-2026-03",name="Модуль помехозащищённого приёма МПП-7",cat="НИОКР",status="Требует внимания",pm="u3",start=D(-80),end=D(15),budgetHours=2000,team=["u3","u6","u7"],desc="НИОКР по созданию модуля адаптивной помехозащиты приёмного тракта. Выявлены отклонения по срокам алгоритмических работ.",baseline={},baselineAt=None,createdAt=now-80*DAY*1000),
                dict(id="p4",code="П-2026-04",name="Автоматизация контроля испытаний АКИ-12",cat="Автоматизация",status="Планирование",pm="u4",start=D(-10),end=D(90),budgetHours=900,team=["u4","u5"],desc="Автоматизация стендов контроля и испытаний: сбор измерений, протоколирование, интеграция с Excel.",baseline={},baselineAt=None,createdAt=now-10*DAY*1000),
                dict(id="p5",code="П-2026-05",name="Мобильный узел связи МУС-5",cat="Разработка",status="Инициатива",pm="u3",start=D(14),end=D(150),budgetHours=2400,team=["u3"],desc="Инициативная проработка мобильного узла связи на базе унифицированных модулей.",baseline={},baselineAt=None,createdAt=now-4*DAY*1000),
                dict(id="p6",code="П-2025-07",name="Модернизация АРМ диспетчера",cat="Модернизация",status="Завершён",pm="u4",start=D(-160),end=D(-20),budgetHours=800,team=["u4","u5"],desc="Проект завершён: АРМ модернизированы, документация передана, акт подписан.",baseline={},baselineAt=None,createdAt=now-160*DAY*1000),
            ]
            cur.execute("UPDATE users SET access_projects=%s WHERE id=%s", (psycopg2.extras.Json([p["id"] for p in projects]), "u8"))
            projects[0]["baseline"]={"t3":{"start":D(-27),"end":D(-2)},"t4":{"start":D(-1),"end":D(8)},"t5":{"start":D(9),"end":D(22)},"t6":{"start":D(24),"end":D(24)}}
            projects[0]["baselineAt"]=now-12*DAY*1000
            projects[2]["baseline"]={"t16":{"start":D(-50),"end":D(-12)},"t17":{"start":D(-45),"end":D(-6)},"t18":{"start":D(-4),"end":D(5)},"t19":{"start":D(-10),"end":D(-10)}}
            projects[2]["baselineAt"]=now-20*DAY*1000
            for p in projects: db.save_ent(cur,"project",p)
            tn=[0]
            def T(**kw):
                tn[0]+=1
                t=dict(id="t%d"%tn[0],code="З-%03d"%tn[0],parent=None,deps=[],comments=[],result="",blockReason="",progress=0,
                       createdAt=now-20*DAY*1000,createdBy="u3",meetingId=None,riskId=None,type="task",desc="")
                t.update(kw); return t
            tasks=[
                T(projectId="p1",title="Обследование трассы РРЛ-240",status="Закрыта",priority="Высокий",assignee="u5",start=D(-45),end=D(-36),planHours=60,progress=100,result="Акт обследования №14 подписан"),
                T(projectId="p1",title="Разработка ТЗ на модернизацию",status="Принята",priority="Критический",assignee="u3",start=D(-35),end=D(-28),planHours=80,progress=100,result="ТЗ согласовано с заказчиком",deps=[{"id":"t1","type":"FS","lag":0}]),
                T(projectId="p1",title="Расчёт бюджета модернизированной радиолинии",status="В работе",priority="Высокий",assignee="u6",start=D(-27),end=D(4),planHours=64,progress=65,deps=[{"id":"t2","type":"FS","lag":0}],comments=[{"user":"u3","ts":now-3*DAY*1000,"text":"Мария, к пятнице нужен предварительный запас по чувствительности для совещания."},{"user":"u6","ts":now-2*DAY*1000,"text":"Расчёт по модели v2.1 выполнен, запас 12,3 дБ. Проверяю вариант с дождевыми замираниями."}]),
                T(projectId="p1",title="Выбор и заказ приёмопередатчиков",status="Готова к выполнению",priority="Высокий",assignee="u5",start=D(5),end=D(14),planHours=48,deps=[{"id":"t3","type":"FS","lag":0}]),
                T(projectId="p1",title="Монтаж и пусконаладка оборудования",status="Запланирована",priority="Средний",assignee="u7",start=D(15),end=D(28),planHours=120,deps=[{"id":"t4","type":"FS","lag":0}]),
                T(projectId="p1",title="Приёмочные испытания РРЛ-240",type="milestone",status="Запланирована",priority="Критический",assignee="u3",start=D(30),end=D(30),planHours=0,deps=[{"id":"t5","type":"FS","lag":0}]),
                T(projectId="p1",title="Комплект эксплуатационной документации",status="Черновик",priority="Низкий",assignee="u5",start=D(20),end=D(38),planHours=64),
                T(projectId="p1",title="Утверждение ТЗ с заказчиком",type="milestone",status="Закрыта",priority="Критический",assignee="u3",start=D(-28),end=D(-28),planHours=0,result="Протокол согласования №3"),
                T(projectId="p2",title="Схема структурная комплекса СМТП-3",status="Принята",priority="Высокий",assignee="u5",start=D(-60),end=D(-42),planHours=110,progress=100,result="Схема утверждена, выпущена КД"),
                T(projectId="p2",title="Разработка протокола обмена с контроллерами",status="В работе",priority="Высокий",assignee="u5",start=D(-40),end=D(6),planHours=80,progress=70,deps=[{"id":"t9","type":"FS","lag":0}]),
                T(projectId="p2",title="ПО верхнего уровня: сбор и архивирование",status="В работе",priority="Средний",assignee="u6",start=D(-30),end=D(12),planHours=120,progress=45,comments=[{"user":"u4","ts":now-1*DAY*1000,"text":"Прошу выделить модуль экспорта в Excel отдельной задачей."}]),
                T(projectId="p2",title="Интеграционные испытания с OPC-сервером",status="Готова к выполнению",priority="Высокий",assignee="u6",start=D(13),end=D(20),planHours=80,deps=[{"id":"t10","type":"FS","lag":0},{"id":"t11","type":"FS","lag":0}]),
                T(projectId="p2",title="Промежуточная демонстрация заказчику",type="milestone",status="Запланирована",priority="Критический",assignee="u4",start=D(7),end=D(7),planHours=0),
                T(projectId="p2",title="Руководство оператора",status="Черновик",priority="Низкий",assignee="u5",start=D(14),end=D(24),planHours=40),
                T(projectId="p3",title="Аванпроект МПП-7: выбор архитектуры",status="Принята",priority="Критический",assignee="u3",start=D(-80),end=D(-55),planHours=160,progress=100,result="Аванпроект защищён на НТС"),
                T(projectId="p3",title="Разработка алгоритма адаптивной фильтрации",status="В работе",priority="Критический",assignee="u6",start=D(-50),end=D(-5),planHours=260,progress=80,deps=[{"id":"t15","type":"FS","lag":0}],comments=[{"user":"u6","ts":now-4*DAY*1000,"text":"Сходимость алгоритма на реальной записи неустойчива, нужен дополнительный цикл отладки."},{"user":"u3","ts":now-4*DAY*1000,"text":"Зафиксировала отклонение. Выносим на технический совет."}]),
                T(projectId="p3",title="Макетирование приёмного тракта",status="На проверке",priority="Высокий",assignee="u7",start=D(-45),end=D(-2),planHours=180,progress=90,result="Макет собран, протокол измерений приложен к расчёту",deps=[{"id":"t15","type":"SS","lag":5}]),
                T(projectId="p3",title="Климатические испытания макета",status="Заблокирована",priority="Высокий",assignee="u7",start=D(1),end=D(10),planHours=48,blockReason="Камера тепла/холода занята до конца недели",deps=[{"id":"t17","type":"FS","lag":0}]),
                T(projectId="p3",title="Защита аванпроекта (контрольная точка)",type="milestone",status="Запланирована",priority="Критический",assignee="u3",start=D(-3),end=D(-3),planHours=0),
                T(projectId="p3",title="Корректировка ТЗ по результатам моделирования",status="Запланирована",priority="Средний",assignee="u6",start=D(2),end=D(12),planHours=32,deps=[{"id":"t16","type":"FS","lag":0}]),
                T(projectId="p4",title="Обследование стендов и сбор требований",status="Готова к выполнению",priority="Высокий",assignee="u5",start=D(-5),end=D(8),planHours=24),
                T(projectId="p4",title="Техническое предложение по АКИ-12",status="Запланирована",priority="Средний",assignee="u4",start=D(9),end=D(25),planHours=100,deps=[{"id":"t21","type":"FS","lag":0}]),
                T(projectId="p4",title="Оценка трудоёмкости и стоимости",status="Новая",priority="Средний",assignee="u4",start=D(10),end=D(18),planHours=40),
                T(projectId="p5",title="Проработка облика МУС-5",status="Новая",priority="Средний",assignee="u3",start=D(14),end=D(35),planHours=120),
                T(projectId="p6",title="Модернизация рабочих мест (12 АРМ)",status="Закрыта",priority="Высокий",assignee="u5",start=D(-160),end=D(-40),planHours=420,progress=100,result="Все АРМ модернизированы"),
                T(projectId="p6",title="Обучение диспетчерского состава",status="Закрыта",priority="Средний",assignee="u4",start=D(-38),end=D(-22),planHours=60,progress=100,result="Проведено 4 группы, ведомости подписаны"),
                T(projectId="p1",title="Подготовить сравнительную таблицу поставщиков ППМ",status="В работе",priority="Высокий",assignee="u5",start=D(-7),end=D(2),planHours=16,progress=50,type="directive",meetingId="m1",
                  desc="Поручение по решению совещания СОВ-2026-041.\nФормулировка решения: подготовить сравнительную таблицу поставщиков ППМ к техническому совету.",
                  directive={"source":"Решение №1 совещания СОВ-2026-041 · пункт 3 повестки","criteria":"Таблица содержит не менее 3 поставщиков, сроки, цены и риски поставки; согласована с РП.",
                             "coassignees":["u3"],"postedAt":now-7*DAY*1000,"postedBy":"u2","postedDate":D(-7),
                             "meetingId":"m1","meetingCode":"СОВ-2026-041","decisionId":"md1","decisionN":1,"agendaN":3,
                             "protocolV":1,"protocolDoc":None,"dueHistory":[],"acceptance":None,"docs":[],"factDate":None,"comment":""}),
                T(projectId="p3",title="Уточнить требования по ЭМС для МПП-7",status="Готова к выполнению",priority="Высокий",assignee="u6",start=D(-7),end=D(-1),planHours=12,type="directive",meetingId="m1",
                  desc="Поручение по решению совещания СОВ-2026-041.\nФормулировка решения: уточнить требования по ЭМС для МПП-7 и направить в НИИ-экспертизы.",
                  directive={"source":"Решение №2 совещания СОВ-2026-041 · пункт 2 повестки","criteria":"Получены письменные требования по ЭМС, направлены в НИИ-экспертизы.",
                             "coassignees":[],"postedAt":now-7*DAY*1000,"postedBy":"u2","postedDate":D(-7),
                             "meetingId":"m1","meetingCode":"СОВ-2026-041","decisionId":"md2","decisionN":2,"agendaN":2,
                             "protocolV":1,"protocolDoc":None,"dueHistory":[],"acceptance":None,"docs":[],"factDate":None,"comment":""}),
            ]
            meetings=[
                dict(id="m1",code="СОВ-2026-041",title="Еженедельное планирование подразделения",type="Оперативное",date=D(-7),time="10:00",chair="u2",secretary="u3",attendees=["u2","u3","u4","u5","u6"],status="Протокол утверждён",
                     agenda=[{"n":1,"title":"Статус проектов портфеля","reporter":"u3"},{"n":2,"title":"Отклонение по алгоритму МПП-7","reporter":"u6"},{"n":3,"title":"Загрузка на ближайшие 2 недели","reporter":"u2"}],
                     decisions=[{"id":"md1","text":"Подготовить сравнительную таблицу поставщиков ППМ к техническому совету","resp":"u5","due":D(2),"taskId":"t27","taskIds":["t27"],"agendaN":3},{"id":"md2","text":"Уточнить требования по ЭМС для МПП-7 и направить в НИИ-экспертизы","resp":"u6","due":D(-1),"taskId":"t28","taskIds":["t28"],"agendaN":2}]),
                dict(id="m2",code="СОВ-2026-042",title="Технический совет по МПП-7",type="Техническое",date=D(2),time="14:00",chair="u2",secretary="u3",attendees=["u2","u3","u6","u7"],status="Запланировано",
                     agenda=[{"n":1,"title":"Результаты моделирования адаптивной фильтрации","reporter":"u6"},{"n":2,"title":"Меры по риску Р-02","reporter":"u3"},{"n":3,"title":"Перенос климатических испытаний","reporter":"u7"}],decisions=[]),
                dict(id="m3",code="СОВ-2026-043",title="Приёмка этапа СМТП-3",type="Приёмочное",date=D(7),time="11:00",chair="u2",secretary="u4",attendees=["u2","u4","u5","u6","u8"],status="Запланировано",
                     agenda=[{"n":1,"title":"Демонстрация сбора и архивирования данных","reporter":"u5"},{"n":2,"title":"Протокол обмена: статус согласования","reporter":"u5"}],decisions=[]),
            ]
            # §2.5: связанные проекты, предварительные материалы и история планирования
            for _m, _prj, _mats, _log in (
                (meetings[0], ["p1","p3"],
                 [{"id":"mm1","kind":"doc","docId":"d3","name":"Д-003 · Расчётная записка: бюджет радиолинии","url":"","note":"К вопросу 2","addedAt":now-8*DAY*1000,"addedBy":"u3"},
                  {"id":"mm2","kind":"link","docId":None,"name":"Сводка загрузки подразделения","url":"\\\\srv-files\\plan\\svodka.xlsx","note":"Обновляется еженедельно","addedAt":now-8*DAY*1000,"addedBy":"u3"}],
                 [{"ts":now-9*DAY*1000,"by":"u2","action":"move","from":{"date":D(-9),"time":"10:00"},"to":{"date":D(-7),"time":"10:00"},"reason":"Перенос по просьбе председателя"}]),
                (meetings[1], ["p3"],
                 [{"id":"mm3","kind":"doc","docId":"d6","name":"Д-006 · Аванпроект МПП-7 (пояснительная записка)","url":"","note":"Материал к вопросу 1","addedAt":now-2*DAY*1000,"addedBy":"u3"}], []),
                (meetings[2], ["p2"],
                 [{"id":"mm4","kind":"doc","docId":"d4","name":"Д-004 · Схема структурная СМТП-3","url":"","note":"Демонстрация на приёмке","addedAt":now-1*DAY*1000,"addedBy":"u4"}], []),
            ):
                _m["projects"] = _prj; _m["materials"] = _mats; _m["planLog"] = _log
            for m in meetings: db.save_ent(cur,"meeting",m)
            for t in tasks: db.save_ent(cur,"task",t)
            # связи решений с поручениями (техпроект §4.1: meeting_tasks — связь, а не параллельная система задач)
            for m in meetings:
                for d in m.get("decisions") or []:
                    for tid in dec_task_ids(d):
                        cur.execute("INSERT INTO meeting_tasks(id,meeting_id,decision_id,task_id,ts,by_user) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                    (uid("mt"), m["id"], d["id"], tid, now-7*DAY*1000, "u2"))
            risks=[
                dict(id="r1",code="Р-01",title="Срыв поставки радиомодулей основным поставщиком",cat="Снабжение",projectId="p1",p=4,i=5,strategy="Снижение",owner="u3",status="В обработке",review=D(7),residual={"p":3,"i":4},desc="Единственный поставщик ППМ подтверждает срок поставки с задержкой до 6 недель.",measures=[{"id":"rm1","title":"Провести квалификацию альтернативного поставщика","assignee":"u5","due":D(5),"done":False},{"id":"rm2","title":"Включить штрафные санкции в договор","assignee":"u3","due":D(-2),"done":True}],history=[{"ts":now-18*DAY*1000,"p":3,"i":5,"by":"u3"},{"ts":now-6*DAY*1000,"p":4,"i":5,"by":"u3"}],events=[]),
                dict(id="r2",code="Р-02",title="Недостижение требуемой чувствительности приёмного тракта",cat="Технические",projectId="p3",p=3,i=5,strategy="Снижение",owner="u6",status="В обработке",review=D(3),residual={"p":2,"i":5},desc="Моделирование показывает дефицит запаса по чувствительности при сильных помехах.",measures=[{"id":"rm3","title":"Отладка алгоритма адаптивной фильтрации на реальных записях","assignee":"u6","due":D(4),"done":False}],history=[{"ts":now-10*DAY*1000,"p":3,"i":5,"by":"u6"}],events=[{"ts":now-4*DAY*1000,"text":"На макете подтверждена неустойчивая сходимость алгоритма"}]),
                dict(id="r3",code="Р-03",title="Недостаточная точность модели распространения радиоволн",cat="Технические",projectId="p1",p=3,i=3,strategy="Снижение",owner="u6",status="Открыт",review=D(10),residual=None,desc="Модель не учитывает дифракцию на застройке вблизи трассы.",measures=[],history=[{"ts":now-9*DAY*1000,"p":3,"i":3,"by":"u6"}],events=[]),
                dict(id="r4",code="Р-04",title="Перегрузка инженера-испытателя в период приёмочных работ",cat="Ресурсные",projectId="p1",p=4,i=3,strategy="Снижение",owner="u2",status="В обработке",review=D(5),residual={"p":2,"i":3},desc="Пик испытаний РРЛ-240 совпадает с климатическими испытаниями МПП-7 и отпуском исполнителя.",measures=[{"id":"rm4","title":"Согласовать перенос климатических испытаний","assignee":"u3","due":D(2),"done":False}],history=[{"ts":now-7*DAY*1000,"p":4,"i":3,"by":"u2"}],events=[]),
                dict(id="r5",code="Р-05",title="Изменение требований заказчика к составу СМТП-3",cat="Организационные",projectId="p2",p=3,i=4,strategy="Принятие",owner="u4",status="Открыт",review=D(14),residual=None,desc="Заказчик анонсировал расширение перечня контролируемых параметров.",measures=[],history=[{"ts":now-12*DAY*1000,"p":3,"i":4,"by":"u4"}],events=[]),
                dict(id="r6",code="Р-06",title="Отказ оборудования при климатических испытаниях",cat="Технические",projectId="p3",p=2,i=4,strategy="Снижение",owner="u7",status="Открыт",review=D(8),residual=None,desc="Комплектующие индустриального диапазона могут не пройти испытания при −40 °C.",measures=[],history=[{"ts":now-8*DAY*1000,"p":2,"i":4,"by":"u7"}],events=[]),
                dict(id="r7",code="Р-07",title="Уязвимость протокола обмена при внешнем доступе",cat="Информационная безопасность",projectId="p2",p=2,i=4,strategy="Передача",owner="u5",status="В обработке",review=D(20),residual={"p":1,"i":4},desc="Штатный протокол контроллеров не имеет аутентификации.",measures=[{"id":"rm5","title":"Передать сегмент сбора в защищённый контур (зона ответственности ИТ-службы)","assignee":"u4","due":D(15),"done":False}],history=[{"ts":now-15*DAY*1000,"p":2,"i":4,"by":"u5"}],events=[]),
                dict(id="r8",code="Р-08",title="Задержка согласования конструкторской документации",cat="Организационные",projectId="p1",p=2,i=3,strategy="Снижение",owner="u3",status="Закрыт",review=D(-5),residual={"p":1,"i":2},desc="Риск снят: согласование КД проведено в нормативный срок.",measures=[{"id":"rm6","title":"Предварительное ревью КД до официальной подачи","assignee":"u3","due":D(-8),"done":True}],history=[{"ts":now-25*DAY*1000,"p":3,"i":3,"by":"u3"},{"ts":now-5*DAY*1000,"p":1,"i":2,"by":"u3"}],events=[]),
            ]
            for r in risks: db.save_ent(cur,"risk",r)
            docs=[
                ("d1","Д-001","ТЗ на модернизацию РРЛ-240","Техническое задание","p1","t2",None,"Утверждён","u3",[(1,-34,412000,"Первая редакция","TZ_RRL240_v1.docx"),(2,-30,436000,"Замечания заказчика учтены","TZ_RRL240_v2.docx"),(3,-28,441000,"Утверждённая редакция","TZ_RRL240_v3.docx")]),
                ("d2","Д-002","Программа и методика приёмочных испытаний","Программа испытаний","p1","t6",None,"На согласовании","u7",[(1,-9,280000,"Проект ПМИ","PMI_RRL240_v1.docx"),(2,-2,295000,"Добавлены проверки на замирания","PMI_RRL240_v2.docx")]),
                ("d3","Д-003","Расчётная записка: бюджет радиолинии","Расчётная записка","p1","t3","r3","Утверждён","u6",[(1,-3,150000,"По результатам расчёта Р-2026-014","RZ_raschet_radiolinii.pdf")]),
                ("d4","Д-004","Схема структурная СМТП-3","Конструкторская документация","p2","t9",None,"Утверждён","u5",[(1,-44,520000,"Выпущена по результатам этапа","SMTP3_shema_strukturnaya.pdf")]),
                ("d5","Д-005","Описание протокола обмена с контроллерами","Техническое описание","p2","t10","r7","На согласовании","u5",[(1,-5,190000,"Включён раздел по защищённому контуру","Protokol_obmena_v1.docx")]),
                ("d6","Д-006","Аванпроект МПП-7 (пояснительная записка)","Пояснительная записка","p3","t15","r2","Устарел","u3",[(1,-70,890000,"Редакция к защите аванпроекта","Avanproekt_MPP7_v1.pdf"),(2,-55,905000,"Замечания НТС","Avanproekt_MPP7_v2.pdf")]),
                ("d7","Д-007","Акт обследования трассы РРЛ-240 №14","Акт","p1","t1",None,"Утверждён","u5",[(1,-36,240000,"Подписан комиссией","Akt_obsledovaniya_14.pdf")]),
                ("d8","Д-008","Руководство оператора АРМ диспетчера","Эксплуатационная документация","p6",None,None,"Утверждён","u4",[(1,-24,610000,"Передано заказчику","RO_ARM_dispetchera.pdf")]),
                ("d9","Д-009","Перечень покупных изделий АКИ-12","Перечень","p4","t22",None,"Черновик","u5",[(1,-1,95000,"Предварительный состав","Perechen_AKI12.xlsx")]),
            ]
            for id_,code,title,typ,pid,tid,rid,st,author,vers in docs:
                db.save_ent(cur,"doc",dict(id=id_,code=code,title=title,type=typ,projectId=pid,taskId=tid,riskId=rid,status=st,author=author))
                for v,off,size,note,name in vers:
                    cur.execute("INSERT INTO doc_versions(doc_id,v,ts,by_user,size,note,file_name,stored) VALUES(%s,%s,%s,%s,%s,%s,%s,FALSE)",
                                (id_,v,now+off*DAY*1000,author,size,note,name))
            calcs=[
                dict(id="c1",code="Р-2026-014",title="Бюджет радиолинии РРЛ-240 (пролёт 25 км)",model="link",ver="2.1",projectId="p1",taskId="t3",by="u6",ts=now-3*DAY*1000,status="Проверен",verifiedBy="u3",verifiedAt=now-2*DAY*1000,inputs={"f":13000,"d":25,"ptx":25,"gtx":30,"grx":30,"lmisc":8,"sens":-78}),
                dict(id="c2",code="Р-2026-017",title="Надёжность приёмного тракта МПП-7",model="reliability",ver="1.0",projectId="p3",taskId="t17",by="u6",ts=now-2*DAY*1000,status="Выполнен",verifiedBy=None,verifiedAt=None,inputs={"n1":120,"l1":0.12,"n2":24,"l2":0.85,"n3":6,"l3":4.2,"t":720,"mttr":2}),
                dict(id="c3",code="Р-2026-019",title="Трудоёмкость ОКР по АКИ-12",model="labor",ver="2.0",projectId="p4",taskId="t23",by="u4",ts=now-1*DAY*1000,status="Выполнен",verifiedBy=None,verifiedAt=None,inputs={"base":1600,"k":1.25,"team":4,"fund":164}),
            ]
            for c in calcs:
                c["outputs"]=CALC_MODELS[c["model"]]["run"](c["inputs"])
                c["runs"]=[{"ts":c["ts"],"by":c["by"],"inputs":dict(c["inputs"]),"ok":c["outputs"]["ok"]}]
                db.save_ent(cur,"calc",c)
            acts=["Расчёты и моделирование","Инженерное проектирование","Разработка технической документации","Испытания","Совещания"]
            tmap={"u5":[("t10","p2",1),("t27","p1",3),("t21","p4",0)],"u6":[("t3","p1",0),("t16","p3",0),("t11","p2",1)],"u7":[("t17","p3",3),("t18","p3",3)]}
            ti=0
            for off in range(-14,0):
                day=D(off)
                if isWk(day): continue
                for u in ("u5","u6","u7"):
                    opts=tmap[u]; pick=opts[(-off)%len(opts)]
                    hrs=[6,4,5,7,3][(-off+ord(u[1]))%5]
                    ti+=1
                    st="Утверждена" if off<-4 else ("Отправлена" if off<-1 else "Черновик")
                    db.save_ent(cur,"time",dict(id="te%d"%ti,userId=u,taskId=pick[0],projectId=pick[1],date=day,hours=hrs,
                                act=acts[(pick[2]+(-off))%len(acts)],comment="",status=st,approvedBy="u2" if off<-4 else None))
            ti+=1
            db.save_ent(cur,"time",dict(id="te%d"%ti,userId="u3",taskId="t27",projectId="p1",date=D(-7),hours=2,act="Совещания",comment="Еженедельное планирование",status="Утверждена",approvedBy="u2"))
            db.save_ent(cur,"calEvent",dict(id="ce1",title="Согласование ТЗ АКИ-12 с заказчиком",date=D(4),time="15:00",type="Событие",participants=["u4","u2"],note="В переговорной №2"))
            db.save_ent(cur,"calEvent",dict(id="ce2",title="Инвентаризация измерительной лаборатории",date=D(12),time="09:00",type="Событие",participants=["u7","u1"],note=""))
            settings=default_settings()
            settings["seq"]={"proj":6,"task":28,"risk":8,"doc":9,"calc":20,"report":20,"meet":43}
            db.save_settings(cur,settings)
            # демонстрационный утверждённый протокол (ТЗ §2.9): отдельная редакция с файлами DOCX+PDF
            m1 = next(m for m in meetings if m["id"]=="m1")
            if docgen is not None:
                u_adm = {"id":"u1","login":"admin","name":"Соколов Артём","role":"admin"}
                reg = _protocol_register(db, cur, u_adm, m1, ["docx","pdf"], "Утверждённый протокол (демо-набор)")
                pr = protocol_default()
                pr.update(status="Утверждён", version=1, sentAt=now-7*DAY*1000, sentBy="u3",
                          approvedAt=now-6*DAY*1000, approvedBy="u2",
                          route=[{"user":"u3","role":"Секретарь","state":"Согласовано","ts":now-7*DAY*1000,"comment":""},
                                 {"user":"u2","role":"Председатель","state":"Согласовано","ts":now-6*DAY*1000,"comment":""}],
                          comments=[{"ts":now-7*DAY*1000,"by":"u3","kind":"Направление","text":"Протокол подготовлен секретарём"}])
                pr["versions"] = [{"v":1,"ts":now-6*DAY*1000,"by":"u2","note":"Утверждённый протокол (демо-набор)",
                                   "docId":reg["docId"],"docCode":reg["docCode"],"docV":reg["docV"],"files":reg["files"],
                                   "agenda":m1["agenda"],"decisions":m1["decisions"]}]
                m1["protocol"] = pr
                db.save_ent(cur,"meeting",m1)
                for t in tasks:
                    if t.get("meetingId")=="m1" and t.get("directive"):
                        t["directive"]["protocolDoc"] = {"docId":reg["docId"],"docCode":reg["docCode"],"docV":reg["docV"]}
                        db.save_ent(cur,"task",t)

            seed_events=[
                (-9,"SECURITY","info","u2","admin","Вход в систему","Сессия","",{"ip":"192.168.10.21"}),
                (-8,"BUSINESS","info","u3","portfolio","Создан проект","Проект","p5",{"name":"Мобильный узел связи МУС-5"}),
                (-6,"AUDIT","warning","u3","risks","Изменена оценка риска","Риск","r1",{"before":{"p":3,"i":5},"after":{"p":4,"i":5}}),
                (-5,"BUSINESS","info","u2","meetings","Утверждён протокол совещания","Совещание","m1",{"code":"СОВ-2026-041"}),
                (-4,"TECH","info","u1","admin","Резервное копирование выполнено","БД","",{"size":"42 МБ","duration":"8 с"}),
                (-3,"INTEGRATION","info","u6","calcs","Расчёт выполнен","Расчёт","c1",{"model":"Бюджет радиолинии v2.1"}),
                (-3,"INTEGRATION","info","u6","calcs","Экспорт результатов в Excel","Расчёт","c1",{"format":"CSV (Excel)","file":"R-2026-014.csv"}),
                (-2,"AUDIT","info","u3","calcs","Расчёт проверен","Расчёт","c1",{"verdict":"Проверен"}),
                (-2,"BUSINESS","warning","u4","gantt","Сохранён базовый план","Проект","p1",{"tasks":4}),
                (-1,"SECURITY","warning","u8","tasks","Отказано в операции (недостаточно прав)","Задача","t16",{"op":"edit","role":"observer"}),
                (-1,"BUSINESS","info","u6","time","Трудозатраты отправлены на утверждение","Трудозатраты","",{"entries":5,"hours":26}),
            ]
            for off,cat,level,u,mod,action,obj,oid,det in seed_events:
                cur.execute("INSERT INTO events(id,ts,cat,level,user_id,module,action,obj,obj_id,details) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            (uid("e"),now+off*DAY*1000,cat,level,u,mod,action,obj,oid,psycopg2.extras.Json(det)))
            db.audit_backfill(cur)
            db.bump(cur)
        conn.commit()
        return True
    finally: db.put(conn)

# ---------------- Ошибки и права ----------------
class RpcError(Exception):
    def __init__(self, message, title="Операция отклонена", status=400, code="VALIDATION"):
        super().__init__(message); self.title=title; self.status=status; self.code=code
class PermError(RpcError):
    def __init__(self, mod, op, role):
        super().__init__("Роль «%s» не имеет права «%s» в модуле %s. Проверка выполнена ядром." % (ROLES.get(role,role), {"view":"Просмотр","create":"Создание","edit":"Изменение","approve":"Утверждение","export":"Экспорт","delete":"Удаление"}.get(op,op), MODULES.get(mod,mod)),
                         title="403 · Недостаточно прав", status=403, code="FORBIDDEN")
        self.mod=mod; self.op=op


# ---------------- Единая валидация входов RPC (этап 3, BUG-009) ----------------
# Числовые строки из HTML-форм принимаются, но bool/NaN/Infinity/дроби для целых полей — нет.
# Диапазоны проверяются явно; молчаливый clamp заменён отказом 400 VALIDATION там, где
# пользователь ввёл недопустимое значение (кроме исторически clamp-полей ресурсов/системы).
_MISSING = object()

def api_int(p, key, default=None, lo=None, hi=None, label=None):
    v = p.get(key, _MISSING)
    if v is _MISSING or v is None:
        if v is None: raise RpcError("Поле «%s»: значение не может быть пустым" % (label or key))
        if default is None: raise RpcError("Не заполнено поле «%s»" % (label or key))
        return default
    if isinstance(v, bool): raise RpcError("Поле «%s»: ожидается целое число" % (label or key))
    if isinstance(v, float):
        if not math.isfinite(v) or not v.is_integer(): raise RpcError("Поле «%s»: ожидается целое число" % (label or key))
        v = int(v)
    elif isinstance(v, int): pass
    elif isinstance(v, str):
        t = v.strip()
        if not re.fullmatch(r"[+-]?\d+", t): raise RpcError("Поле «%s»: ожидается целое число" % (label or key))
        v = int(t)
    else: raise RpcError("Поле «%s»: ожидается целое число" % (label or key))
    if lo is not None and v < lo: raise RpcError("Поле «%s»: значение не меньше %s" % (label or key, lo))
    if hi is not None and v > hi: raise RpcError("Поле «%s»: значение не больше %s" % (label or key, hi))
    return v

def api_num(p, key, default=None, lo=None, hi=None, label=None):
    v = p.get(key, _MISSING)
    if v is _MISSING or v is None:
        if v is None: raise RpcError("Поле «%s»: значение не может быть пустым" % (label or key))
        if default is None: raise RpcError("Не заполнено поле «%s»" % (label or key))
        return default
    if isinstance(v, bool): raise RpcError("Поле «%s»: ожидается число" % (label or key))
    try:
        if isinstance(v, (int, float)): v = float(v)
        elif isinstance(v, str):
            text = v.strip().replace(",", ".")
            if len(text) > 64:          # строка-простыня не превращается в число
                raise ValueError("слишком длинное число")
            v = float(text)
        else: raise RpcError("Поле «%s»: ожидается число" % (label or key))
    except (OverflowError, ValueError) as e:
        # P2 аудита: очень большое целое (10**400) давало OverflowError → HTTP 500.
        raise RpcError("Поле «%s»: число вне допустимого диапазона" % (label or key),
                       "Проверка значений", 400, "NUMBER_RANGE") from e
    if not math.isfinite(v): raise RpcError("Поле «%s»: число должно быть конечным" % (label or key))
    if lo is not None and v < lo: raise RpcError("Поле «%s»: значение не меньше %s" % (label or key, lo))
    if hi is not None and v > hi: raise RpcError("Поле «%s»: значение не больше %s" % (label or key, hi))
    return v

def http_int(value, label, lo=0, hi=None, code="BAD_PARAM"):
    """Единый разбор целых из заголовков и query-параметров: 400 вместо 500.

    P2 аудита: int(Content-Length) в маршруте восстановления и int(tail) в выгрузке
    журналов были не защищены — нечисловое значение давало внутреннюю ошибку.
    """
    try:
        n = int(str(value).strip() or 0)
    except (TypeError, ValueError):
        raise RpcError("Некорректное значение «%s»" % label, "Запрос", 400, code)
    if n < lo or (hi is not None and n > hi):
        raise RpcError("Значение «%s» вне допустимого диапазона" % label, "Запрос", 400, "BAD_RANGE")
    return n


def api_str(p, key, default="", maxlen=4000, label=None, required=False):
    v = p.get(key, default)
    if v is None: v = ""
    if not isinstance(v, str): raise RpcError("Поле «%s»: ожидается строка" % (label or key))
    if required and not v.strip(): raise RpcError("Не заполнено поле «%s»" % (label or key))
    if len(v) > maxlen: raise RpcError("Поле «%s»: не длиннее %d символов" % (label or key, maxlen))
    return v

def api_list(p, key, default=None, maxlen=1000, label=None):
    v = p.get(key, default if default is not None else [])
    if v is None: v = []
    if not isinstance(v, list): raise RpcError("Поле «%s»: ожидается список" % (label or key))
    if len(v) > maxlen: raise RpcError("Поле «%s»: не более %d элементов" % (label or key, maxlen))
    return v

def validate_rpc_payload(action, payload):
    """Общая проверка формы запроса до обработчика: тип, глубина, конечность чисел."""
    if not isinstance(action, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", action):
        raise RpcError("Некорректное имя операции", "Запрос", 400, "BAD_ACTION")
    if payload is None: return {}
    if not isinstance(payload, dict): raise RpcError("Параметры операции должны быть объектом", "Запрос", 400, "BAD_PAYLOAD")
    def walk(v, depth):
        if depth > 24: raise RpcError("Слишком глубокая структура параметров", "Запрос", 400, "PAYLOAD_TOO_DEEP")
        if isinstance(v, float) and not math.isfinite(v): raise RpcError("Параметры содержат неконечное число", "Запрос", 400, "BAD_NUMBER")
        if isinstance(v, dict):
            if len(v) > 500: raise RpcError("Слишком много параметров", "Запрос", 400, "PAYLOAD_TOO_WIDE")
            for k, x in v.items():
                if not isinstance(k, str) or len(k) > 200: raise RpcError("Некорректный ключ параметра", "Запрос", 400, "BAD_KEY")
                walk(x, depth + 1)
        elif isinstance(v, list):
            if len(v) > 5000: raise RpcError("Слишком длинный список параметров", "Запрос", 400, "PAYLOAD_TOO_LONG")
            for x in v: walk(x, depth + 1)
        elif isinstance(v, str) and len(v) > 2_000_000:
            raise RpcError("Строковый параметр слишком длинный", "Запрос", 400, "PAYLOAD_TOO_LONG")
    walk(payload, 0)
    return payload

def access_policy(db, cur, user):
    """Единая область доступа. Явные назначения хранятся в учётной записи, не в UI.
    admin/head — система; pm — свои проекты; exec/observer — команда/явное назначение.
    Новая учётная запись без назначения не получает доступ ко всему портфелю."""
    if user["role"] in ("admin", "head"): return {"scope": "system", "projects": None}
    cur.execute("SELECT access_projects FROM users WHERE id=%s", (user["id"],))
    r = cur.fetchone()
    explicit = set(r["access_projects"] or []) if r else set()
    cur.execute("SELECT id, pm, team FROM projects")
    rows = cur.fetchall()
    managed = {r["id"] for r in rows if r["pm"] == user["id"]}
    member = {r["id"] for r in rows if user["id"] in (r["team"] or [])}
    projects = explicit | managed | (member if user["role"] in ("exec", "observer") else set())
    return {"scope": "projects", "projects": projects, "managed": managed}

def validate_access_projects(db, cur, ids):
    if not isinstance(ids, list) or any(not isinstance(x, str) for x in ids): raise RpcError("Область доступа: список идентификаторов проектов")
    ids = list(dict.fromkeys(ids))
    if ids:
        cur.execute("SELECT id FROM projects WHERE id=ANY(%s)", (ids,))
        if {r["id"] for r in cur.fetchall()} != set(ids): raise RpcError("В области доступа указан несуществующий проект")
    return ids

def project_visible(db, cur, user, pid, policy=None):
    if not pid: return False
    a = policy or access_policy(db, cur, user)
    return a["projects"] is None or pid in a["projects"]

def task_participant(task, user_id):
    dr = task.get("directive") or {}
    return user_id in [task.get("assignee"), task.get("createdBy"), dr.get("checker"), dr.get("controller")] + (dr.get("coassignees") or [])

def meeting_visible(db, cur, user, meeting, policy=None):
    a = policy or access_policy(db, cur, user)
    if a["projects"] is None: return True
    uid_ = user["id"]
    if uid_ in [meeting.get("chair"), meeting.get("secretary")] + (meeting.get("attendees") or []): return True
    if uid_ in (meeting.get("meetRoles") or {}): return True
    projects = meeting.get("projects") or []
    if not projects:
        # Совещание без привязки к проекту видно участникам и пользователям с назначенной областью доступа;
        # новая учётная запись без назначений его не получает.
        return a["projects"] is None or bool(a["projects"])
    return any(project_visible(db, cur, user, pid, a) for pid in projects)

def object_visible(db, cur, user, kind, obj, policy=None):
    a = policy or access_policy(db, cur, user)
    if kind == "project": return project_visible(db, cur, user, obj["id"], a)
    if kind == "meeting": return meeting_visible(db, cur, user, obj, a)
    if kind == "template": return "view" in (db.settings(cur).get("perms", {}).get(user["role"], {}).get("meetings", []))
    if kind == "calEvent": return a["projects"] is None or user["id"] in (obj.get("participants") or [])
    if kind == "report": return a["projects"] is None or obj.get("by") == user["id"]
    if kind == "doc" and obj.get("meetingId"):
        m = db.get_ent(cur, "meeting", obj["meetingId"])
        return bool(m) and meeting_visible(db, cur, user, m, a)
    if kind == "time":
        if obj.get("userId") == user["id"]: return True
        if "approve" not in db.settings(cur)["perms"].get(user["role"], {}).get("time", []): return False
        # Непроектные трудозатраты (правка №5 ТЗ) не привязаны к проекту: их утверждает
        # уполномоченный согласующий, а не руководитель проекта.
        return project_visible(db, cur, user, obj.get("projectId"), a) if obj.get("projectId") else True
    if kind == "task":
        if not project_visible(db, cur, user, obj.get("projectId"), a): return False
        return user["role"] != "exec" or task_participant(obj, user["id"])
    return project_visible(db, cur, user, obj.get("projectId"), a)

def can(db, cur, user, mod, op, obj=None):
    perms = role_perms_of(db, cur, user)
    if op not in perms.get(mod, []): return False
    role = user["role"]
    # Архивный проект доступен для просмотра/выгрузки и архивных операций, но не для рабочих изменений.
    if op not in ("view", "export", "delete") and obj:
        pid = obj.get("id") if mod == "portfolio" and "pm" in obj else obj.get("projectId")
        if pid:
            pr = db.get_ent(cur, "project", pid)
            if pr and pr.get("status") == "Архивный": return False
    if role in ("admin", "head"): return True
    if obj:
                # Для проверок целевого проекта используется projectId, для карточки проекта — id.
        if mod == "portfolio" and "pm" in obj and "team" in obj:
            if not project_visible(db, cur, user, obj["id"]): return False
            if role == "pm" and op != "view" and obj.get("pm") != user["id"]: return False
        elif mod == "meetings" and "chair" in obj:
            if not meeting_visible(db, cur, user, obj): return False
        elif mod == "calendar" and "participants" in obj:
            if not object_visible(db, cur, user, "calEvent", obj): return False
            if op != "view" and user["id"] not in obj.get("participants", []): return False
        elif mod == "reports" and "html" in obj:
            if not object_visible(db, cur, user, "report", obj): return False
            if op == "approve" and role != "pm": return False
        elif mod in ("tasks", "risks", "docs", "calcs", "time") and ("projectId" in obj or "meetingId" in obj):
            kind = {"tasks":"task", "risks":"risk", "docs":"doc", "calcs":"calc", "time":"time"}[mod]
            if not object_visible(db, cur, user, kind, obj): return False
            if role == "pm" and op != "view":
                pr = db.get_ent(cur, "project", obj["projectId"])
                if not pr or pr["pm"] != user["id"]: return False
            if role == "exec":
                if mod == "tasks" and not task_participant(obj, user["id"]): return False
                if mod == "time" and obj.get("userId") != user["id"]: return False
        if mod == "time" and obj.get("userId") and op in ("create", "edit", "approve"):
            if obj["userId"] != user["id"] and (op in ("create", "edit") or role == "exec"): return False
            if op == "approve" and obj["userId"] == user["id"]: return False
    return True

def guard(db, cur, user, mod, op, obj=None):
    if not can(db, cur, user, mod, op, obj):
        raise PermError(mod, op, user["role"])

# ---------------- RPC: вспомогательные ----------------
HANDLERS = {}
# Точки расширения снимка состояния: углублённые модули добавляют свои проекции (по правам пользователя).
STATE_EXTENSIONS = []
def reg(name):
    def deco(fn):
        def handler(db,cur,u,p):
            q=dict(p or {}); q["_action"]=name; return fn(db,cur,u,q)
        HANDLERS[name]=handler; return fn
    return deco
def req(p, *keys):
    for k in keys:
        v = p.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            raise RpcError("Не заполнено обязательное поле: %s" % k, "Проверка входных данных")
def get_req(db, cur, kind, id_):
    o = db.get_ent(cur, kind, id_)
    if not o: raise RpcError("Объект не найден: %s" % id_, "Объект не найден", 404, "NOT_FOUND")
    return o
def next_seq(db, cur, key):
    s = db.settings(cur); s["seq"][key] = s["seq"].get(key, 0) + 1; db.save_settings(cur, s)
    return s["seq"][key]
def check_time(s, name="время"):
    """Время события в формате ЧЧ:ММ с реальными часами и минутами (ТЗ §2.5)."""
    if not re.match(r"^\d{1,2}:\d{2}$", str(s or "")):
        raise RpcError("Некорректное %s: ожидается ЧЧ:ММ" % name)
    hh, mm = [int(x) for x in str(s).split(":")]
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise RpcError("Некорректное %s: часы 00–23, минуты 00–59" % name)
    return "%02d:%02d" % (hh, mm)

def check_date(s, name="дата"):
    try: parseD(s)
    except Exception: raise RpcError("Некорректная %s: %s" % (name, s))
def msg(title, sub="", tone="ok"): return {"tone": tone, "title": title, "sub": sub}
def trans_path(from_st, to_st, exec_mode=False):
    graph = EXEC_TRANS if exec_mode else T_TRANS
    if from_st == to_st: return []
    q = [[from_st]]; seen = {from_st}
    while q:
        path = q.pop(0); last = path[-1]
        if len(path) > 3: continue
        for nx in graph.get(last, []):
            if nx == to_st: return path[1:] + [nx]
            if nx not in seen: seen.add(nx); q.append(path + [nx])
    return None
def apply_task_status(t, s):
    t["status"] = s
    if s == "В работе" and t["progress"] == 0: t["progress"] = 10
    if s == "На проверке": t["progress"] = 90
    if s == "Возвращена на доработку": t["progress"] = 60
    if s in DONE_ST: t["progress"] = 100
    if t.get("type") == "directive":
        dr = t.get("directive") or {}
        dr["stateAt"] = now_ms()          # контроль «без обновления состояния» (ТЗ §2.11.1)
        t["directive"] = dr
WIDGET_KEYS = ["kpi_portfolio","kpi_tasks","kpi_overdue","kpi_load","kpi_risks","kpi_meetings","chart_proj_status",
               "chart_hours_trend","chart_load","list_my_tasks","list_deviations","list_milestones","list_directives",
               "list_meetings","matrix_risks","cal_week"]

# ---------------- M01: проекты ----------------
@reg("project.create")
def h_proj_create(db, cur, u, p):
    guard(db, cur, u, "portfolio", "create")
    req(p, "name", "start", "end", "budgetHours", "pm", "cat")
    check_date(p["start"]); check_date(p["end"])
    if p["end"] <= p["start"]: raise RpcError("Дата окончания должна быть позже даты начала")
    n = next_seq(db, cur, "proj")
    team_in = p.get("team") or []
    if isinstance(team_in, str): team_in = [team_in]
    team = list(dict.fromkeys([p["pm"]] + [x for x in team_in if x and x != p["pm"]]))
    cur.execute("SELECT id FROM users WHERE id=ANY(%s) AND NOT blocked", (team,))
    if {r["id"] for r in cur.fetchall()} != set(team): raise RpcError("Руководитель и команда должны быть действующими пользователями")
    proj = dict(id=uid("p"), code="П-%d-%02d" % (today().year, n), name=p["name"].strip()[:300], cat=p["cat"],
                status="Инициатива", pm=p["pm"], start=p["start"], end=p["end"],
                budgetHours=api_int(p,"budgetHours",lo=1,hi=10_000_000,label="Бюджет часов"), team=team,
                desc=p.get("desc", "")[:4000], baseline={}, baselineAt=None, createdAt=now_ms())
    db.save_ent(cur, "project", proj)
    stages = PROJ_TEMPLATES.get(p.get("template", "none"), [])
    prev = None
    for i, (title, share, a, b) in enumerate(stages):
        tn = next_seq(db, cur, "task")
        t = dict(id=uid("t"), code="З-%03d" % tn, projectId=proj["id"], parent=None, title=title,
                 status="Новая" if i == 0 else "Черновик", priority="Высокий" if i < 2 else "Средний",
                 assignee=(team_in[0] if team_in else p["pm"]), start=D(a), end=D(b), planHours=round(proj["budgetHours"] * share),
                 progress=0, deps=[{"id": prev, "type": "FS", "lag": 0}] if prev else [], comments=[], result="",
                 blockReason="", createdAt=now_ms(), createdBy=u["id"], meetingId=None, riskId=None, type="task", desc="")
        db.save_ent(cur, "task", t); prev = t["id"]
    db.audit(cur, "BUSINESS", "info", u["id"], "portfolio", "Создан проект", "Проект", proj["id"],
             {"name": proj["name"], "template": p.get("template", "none"), "stages": len(stages)})
    return proj, msg("Проект создан" + (" · этапы шаблона добавлены в M02" if stages else ""), proj["code"])

@reg("project.update")
def h_proj_update(db, cur, u, p):
    pr = get_req(db, cur, "project", p["id"]); guard(db, cur, u, "portfolio", "edit", pr)
    before = {k: pr[k] for k in ("name", "start", "end", "status")}
    for k in ("name", "cat", "pm", "start", "end", "desc"):
        if k in p: pr[k] = p[k]
    if "pm" in p:
        cur.execute("SELECT 1 FROM users WHERE id=%s AND NOT blocked", (pr["pm"],))
        if not cur.fetchone(): raise RpcError("Руководитель проекта не найден или заблокирован")
        if u["role"] == "pm" and pr["pm"] != u["id"]: raise PermError("portfolio", "edit", u["role"])
        pr["team"] = list(dict.fromkeys([pr["pm"]] + (pr.get("team") or [])))
    guard(db, cur, u, "portfolio", "edit", pr)
    if "budgetHours" in p: pr["budgetHours"] = api_int(p,"budgetHours",lo=1,hi=10_000_000,label="Бюджет часов")
    check_date(pr["start"]); check_date(pr["end"])
    if pr["end"] <= pr["start"]: raise RpcError("Дата окончания должна быть позже даты начала")
    db.save_ent(cur, "project", pr)
    db.audit(cur, "AUDIT", "info", u["id"], "portfolio", "Проект изменён", "Проект", pr["id"], {"before": before, "after": {k: pr[k] for k in before}})
    return pr, msg("Проект обновлён", pr["code"])

@reg("project.status")
def h_proj_status(db, cur, u, p):
    pr = get_req(db, cur, "project", p["id"]); guard(db, cur, u, "portfolio", "edit", pr)
    to = p["to"]
    if to not in P_TRANS.get(pr["status"], []):
        raise RpcError("Workflow не разрешает переход «%s» → «%s»" % (pr["status"], to), "Недопустимый переход")
    if to == "Завершён":
        cur.execute("SELECT COUNT(*) AS n FROM tasks WHERE project_id=%s AND status NOT IN ('Принята','Закрыта','Отменена')", (pr["id"],))
        n = cur.fetchone()["n"]
        if n: raise RpcError("Открытых задач: %d. Закройте или отмените их (контроль целостности, ТЗ M01 §14)." % n, "Проект нельзя завершить")
    before = pr["status"]; pr["status"] = to
    db.save_ent(cur, "project", pr)
    db.audit(cur, "BUSINESS", "info", u["id"], "portfolio", "Статус проекта изменён", "Проект", pr["id"], {"before": before, "after": to, "code": pr["code"]})
    return pr, msg("Статус: «%s» → «%s»" % (before, to), pr["code"])

@reg("project.baseline")
def h_proj_baseline(db, cur, u, p):
    pr = get_req(db, cur, "project", p["id"]); guard(db, cur, u, "gantt", "edit", pr)
    cur.execute("SELECT id,start,\"end\" FROM tasks WHERE project_id=%s AND status<>'Отменена'", (pr["id"],))
    pr["baseline"] = {r["id"]: {"start": r["start"], "end": r["end"]} for r in cur.fetchall()}
    pr["baselineAt"] = now_ms()
    db.save_ent(cur, "project", pr)
    db.audit(cur, "BUSINESS", "info", u["id"], "gantt", "Сохранён базовый план", "Проект", pr["id"], {"code": pr["code"], "tasks": len(pr["baseline"])})
    return pr, msg("Базовый план сохранён", "Снимок сроков зафиксирован; сравнение доступно на ганте и в M07")

@reg("project.delete")
def h_proj_delete(db, cur, u, p):
    """Архивирование проекта (BUG-011): зависимые объекты, файлы и история сохраняются."""
    pr = get_req(db, cur, "project", p["id"]); guard(db, cur, u, "portfolio", "delete", pr)
    if pr.get("status") == "Архивный": raise RpcError("Проект уже в архиве")
    before = pr["status"]
    pr["status"] = "Архивный"; pr["archivedAt"] = now_ms(); pr["archivedFrom"] = before
    db.save_ent(cur, "project", pr)
    db.audit(cur, "AUDIT", "warning", u["id"], "portfolio", "Проект архивирован", "Проект", pr["id"],
             {"code": pr["code"], "name": pr["name"], "from": before, "event": "PROJECT_ARCHIVED"})
    return pr, msg("Проект архивирован", pr["code"] + " · задачи, риски, документы, расчёты и история сохранены; возврат из архива доступен администратору")

@reg("project.unarchive")
def h_proj_unarchive(db, cur, u, p):
    pr = get_req(db, cur, "project", p["id"]); guard(db, cur, u, "portfolio", "delete", pr)
    if pr.get("status") != "Архивный": raise RpcError("Проект не в архиве")
    to = pr.get("archivedFrom") or "Отменён"
    if to not in P_TRANS: to = "Отменён"
    before = pr["status"]
    pr["status"] = to; pr["archivedAt"] = None; pr["archivedFrom"] = ""
    db.save_ent(cur, "project", pr)
    db.audit(cur, "AUDIT", "info", u["id"], "portfolio", "Проект возвращён из архива", "Проект", pr["id"],
             {"code": pr["code"], "from": before, "to": to, "event": "PROJECT_UNARCHIVED"})
    return pr, msg("Проект возвращён из архива", pr["code"] + " · статус «%s»" % to)

# ---------------- M02/M04: граф зависимостей и иерархия (этап 4, BUG-008) ----------------
DEP_TYPES = ("FS", "SS", "FF", "SF")
MAX_LAG = 365
MAX_WBS_DEPTH = 20

def normalize_deps(deps):
    """Приводит зависимости к {id, type∈FS/SS/FF/SF, lag∈[-365,365]}; без дублей."""
    if not isinstance(deps, list): raise RpcError("Зависимости должны быть списком", "Запрос", 400, "VALIDATION")
    if len(deps) > 500: raise RpcError("Слишком много зависимостей (максимум 500)", "Запрос", 400, "VALIDATION")
    out, seen = [], set()
    for d in deps:
        if not isinstance(d, dict): raise RpcError("Зависимость должна быть объектом {id, type, lag}", "Запрос", 400, "VALIDATION")
        did = d.get("id")
        if not isinstance(did, str) or not did: raise RpcError("Зависимость: не указан идентификатор задачи", "Запрос", 400, "VALIDATION")
        if did in seen: raise RpcError("Зависимость %s указана дважды" % did, "Запрос", 400, "VALIDATION")
        seen.add(did)
        typ = d.get("type", "FS")
        if typ not in DEP_TYPES: raise RpcError("Тип связи должен быть одним из FS/SS/FF/SF", "Запрос", 400, "VALIDATION")
        lag = api_int(d, "lag", default=0, lo=-MAX_LAG, hi=MAX_LAG, label="Лаг, дней")
        out.append({"id": did, "type": typ, "lag": lag})
    return out

def project_graph(db, cur, project_id):
    cur.execute("SELECT id, deps, parent FROM tasks WHERE project_id=%s", (project_id,))
    rows = cur.fetchall()
    dep = {r["id"]: [d["id"] for d in (r["deps"] or []) if isinstance(d, dict) and d.get("id")] for r in rows}
    par = {r["id"]: r["parent"] for r in rows}
    return dep, par

def check_dep_cycle(dep, task_id, new_deps):
    """DAG-валидация: proposed-зависимость не должна создавать цикл (итеративный DFS)."""
    g = dict(dep); nid = task_id or "__new__"
    g[nid] = [d["id"] for d in new_deps]
    WHITE, GREY, BLACK = 0, 1, 2
    color = {k: WHITE for k in g}
    for start in g:
        if color[start] != WHITE: continue
        color[start] = GREY
        stack = [(start, iter(g.get(start, [])))]
        while stack:
            node, it = stack[-1]; advanced = False
            for nb in it:
                if nb not in g: continue
                if color[nb] == GREY:
                    raise RpcError("Циклическая зависимость задач недопустима (граф должен быть DAG, ТЗ M02/M04)",
                                   "Цикл в графе зависимостей", 400, "CYCLE")
                if color[nb] == WHITE:
                    color[nb] = GREY; stack.append((nb, iter(g.get(nb, [])))); advanced = True; break
            if not advanced:
                color[node] = BLACK; stack.pop()

def check_parent_cycle(par, task_id, new_parent):
    """WBS-валидация: родительская цепочка без циклов и с ограничением глубины."""
    p = dict(par); nid = task_id or "__new__"
    p[nid] = new_parent
    seen = set(); node = nid; depth = 0
    while node:
        if node in seen:
            raise RpcError("Циклическая иерархия задач (WBS) недопустима", "Цикл в иерархии задач", 400, "CYCLE")
        seen.add(node); depth += 1
        if depth > MAX_WBS_DEPTH:
            raise RpcError("Превышена максимальная глубина иерархии задач (%d уровней)" % MAX_WBS_DEPTH, "Иерархия задач", 400, "VALIDATION")
        node = p.get(node)

def gantt_critical_path(db, cur, project_id):
    """Критический путь (CPM, связи FS с лагом): самый длинный путь в DAG по длительности."""
    cur.execute('SELECT id, code, title, start, "end", deps FROM tasks WHERE project_id=%s', (project_id,))
    rows = cur.fetchall()
    tasks = {r["id"]: r for r in rows}
    if not tasks: return {"path": [], "critical": [], "durationDays": 0, "tasks": []}
    dur = {i: (diffD(r["end"], r["start"]) + 1 if r["start"] and r["end"] else 0) for i, r in tasks.items()}
    preds = {i: [d for d in (r["deps"] or []) if isinstance(d, dict) and d.get("id") in tasks] for i, r in tasks.items()}
    indeg = {i: 0 for i in tasks}; succ = {i: [] for i in tasks}
    for i, ds in preds.items():
        for d in ds:
            succ[d["id"]].append(i); indeg[i] += 1
    q = collections.deque([i for i in tasks if indeg[i] == 0]); order = []
    while q:
        n = q.popleft(); order.append(n)
        for m in succ[n]:
            indeg[m] -= 1
            if indeg[m] == 0: q.append(m)
    if len(order) != len(tasks):
        raise RpcError("Граф зависимостей содержит цикл — критический путь не рассчитывается", "Цикл в графе", 400, "CYCLE")
    ef = {}; pred_best = {}
    for n in order:
        best = 0; bp = None
        for d in preds[n]:
            cand = ef.get(d["id"], 0) + ((d.get("lag") or 0) if d.get("type", "FS") == "FS" else 0)
            if cand > best: best = cand; bp = d["id"]
        ef[n] = best + dur[n]; pred_best[n] = bp
    end_node = max(tasks, key=lambda i: ef[i])
    path = []; n = end_node
    while n is not None:
        path.append(n); n = pred_best[n]
    path.reverse()
    return {"path": path, "critical": path, "durationDays": ef[end_node],
            "tasks": [{"id": i, "code": tasks[i]["code"], "title": tasks[i]["title"],
                       "durationDays": dur[i], "earlyFinish": ef[i]} for i in path]}

# ---------------- M02: задачи ----------------
def task_data_validate(db, cur, p, existing=None, user=None):
    req(p, "title", "projectId", "start", "end", "assignee", "priority")
    check_date(p["start"]); check_date(p["end"])
    pr = get_req(db, cur, "project", p["projectId"])
    typ = p.get("type", "task")
    end = p["start"] if typ == "milestone" else p["end"]
    if end < p["start"]: raise RpcError("Окончание не может быть раньше начала")
    if user:
        guard(db, cur, user, "tasks", "edit" if existing else "create", {"projectId": pr["id"]})
        if existing and user["role"] == "exec":
            protected = ("projectId","assignee","parent","deps","planHours","start","end","type","priority")
            if any(k in p and p[k] != existing.get(k) for k in protected):
                raise PermError("tasks", "edit", user["role"])
    cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (p["assignee"],))
    if not cur.fetchone(): raise RpcError("Исполнитель не найден или заблокирован")
    dep_graph, par_graph = project_graph(db, cur, pr["id"])
    parent = p.get("parent")
    if parent:
        pt = get_req(db, cur, "task", parent)
        if pt["projectId"] != pr["id"]: raise RpcError("Родительская задача должна принадлежать тому же проекту")
        if existing and parent == existing["id"]: raise RpcError("Задача не может быть своим родителем")
        if user: guard(db, cur, user, "tasks", "view", pt)
        check_parent_cycle(par_graph, existing["id"] if existing else None, parent)
    deps = normalize_deps(p.get("deps", []))
    for d in deps:
        dt = get_req(db, cur, "task", d["id"])
        if dt["projectId"] != p["projectId"]: raise RpcError("Зависимость должна ссылаться на задачу того же проекта")
        if existing and d["id"] == existing["id"]: raise RpcError("Задача не может зависеть от самой себя")
        if user: guard(db, cur, user, "tasks", "view", dt)
    check_dep_cycle(dep_graph, existing["id"] if existing else None, deps)
    return dict(title=p["title"].strip()[:300], projectId=p["projectId"], type=typ, assignee=p["assignee"],
                priority=p["priority"], start=p["start"], end=end,
                planHours=0 if typ == "milestone" else api_int(p,"planHours",default=0,lo=0,hi=1_000_000,label="Плановые часы"),
                desc=p.get("desc", "")[:4000], deps=deps, parent=p.get("parent"))

@reg("task.create")
def h_task_create(db, cur, u, p):
    data = task_data_validate(db, cur, p, user=u)
    guard(db, cur, u, "tasks", "create", {"projectId": p["projectId"]})
    st = p.get("initialStatus", "Черновик")
    if st not in ("Черновик", "Новая", "Запланирована", "Готова к выполнению"): st = "Черновик"
    tn = next_seq(db, cur, "task")
    t = dict(id=uid("t"), code="З-%03d" % tn, status=st, progress=0, result="", blockReason="", comments=[],
             createdAt=now_ms(), createdBy=u["id"], meetingId=None, riskId=None, **data)
    db.save_ent(cur, "task", t)
    if t.get("assignee") and t["assignee"] != u["id"]:
        notify(db, cur, t["assignee"], "task.assigned", "Назначена задача: %s" % t["title"],
               "%s · срок %s · постановщик %s" % (t["code"], _fd(t["end"]), u["name"]), "Задача", t["id"],
               dedupe="task.assigned:%s:%s" % (t["assignee"], t["id"]))
    db.audit(cur, "BUSINESS", "info", u["id"], "tasks", "Создана задача", "Задача", t["id"], {"title": t["title"], "project": p["projectId"]})
    return t, msg("Задача создана в M02", "Она сразу доступна в канбане, ганте и календаре")

@reg("task.update")
def h_task_update(db, cur, u, p):
    t = get_req(db, cur, "task", p["id"]); guard(db, cur, u, "tasks", "edit", t)
    data = task_data_validate(db, cur, p, t, user=u)
    before = {k: t[k] for k in ("title", "start", "end", "assignee", "priority")}
    t.update(data)
    db.save_ent(cur, "task", t)
    if t.get("assignee") and t["assignee"] != before.get("assignee") and t["assignee"] != u["id"]:
        notify(db, cur, t["assignee"], "task.assigned", "Вам передана задача: %s" % t["title"],
               "%s · срок %s · передал %s" % (t["code"], _fd(t["end"]), u["name"]), "Задача", t["id"],
               dedupe="task.assigned:%s:%s:%s" % (t["assignee"], t["id"], now_ms()))
    db.audit(cur, "AUDIT", "info", u["id"], "tasks", "Задача изменена", "Задача", t["id"], {"before": before, "after": {k: t[k] for k in before}})
    return t, msg("Задача обновлена", t["code"])

@reg("task.status")
def h_task_status(db, cur, u, p):
    req(p, "id", "to")
    t = get_req(db, cur, "task", p["id"]); guard(db, cur, u, "tasks", "edit", t)
    to = p["to"]
    if to not in T_TRANS.get(t["status"], []):
        raise RpcError("Workflow: «%s» → «%s» запрещён (ТЗ M02 §1.9.1)" % (t["status"], to), "Недопустимый переход")
    if u["role"] == "exec" and to not in EXEC_TRANS.get(t["status"], []):
        raise PermError("tasks", "edit", u["role"])
    if to == "Принята": guard(db, cur, u, "tasks", "approve", t)
    if to == "На проверке":
        res = (p.get("result") or t.get("result") or "").strip()
        if not res: raise RpcError("Перевод в «На проверке» требует описания результата — обязательное поле workflow.", "Результат выполнения обязателен", 400, "NEED_RESULT")
        t["result"] = res[:4000]
    if to == "Заблокирована":
        br = (p.get("blockReason") or t.get("blockReason") or "").strip()
        if not br: raise RpcError("Укажите причину блокировки.", "Причина блокировки обязательна", 400, "NEED_BLOCK_REASON")
        t["blockReason"] = br[:1000]
    before = t["status"]; apply_task_status(t, to)
    db.save_ent(cur, "task", t)
    db.audit(cur, "BUSINESS", "info", u["id"], "tasks", "Статус задачи изменён", "Задача", t["id"], {"code": t["code"], "before": before, "after": to})
    return t, msg("«%s» → «%s»" % (before, to), t["code"] + " · изменение видно в канбане, ганте и на дашборде")

@reg("task.progress")
def h_task_progress(db, cur, u, p):
    t = get_req(db, cur, "task", p["id"]); guard(db, cur, u, "tasks", "edit", t)
    t["progress"] = api_int(p,"value",lo=0,hi=100,label="Процент выполнения")
    if t.get("type") == "directive":
        dr = dir_of(t); dr["stateAt"] = now_ms(); t["directive"] = dr
    db.save_ent(cur, "task", t)
    db.audit(cur, "AUDIT", "info", u["id"], "tasks", "Прогресс задачи изменён", "Задача", t["id"], {"code": t["code"], "progress": t["progress"]})
    return t, msg("Прогресс: %d%%" % t["progress"], t["code"])

@reg("task.comment")
def h_task_comment(db, cur, u, p):
    t = get_req(db, cur, "task", p["id"]); guard(db, cur, u, "tasks", "edit", t)
    req(p, "text")
    t["comments"].append({"user": u["id"], "ts": now_ms(), "text": p["text"][:2000]})
    db.save_ent(cur, "task", t)
    db.audit(cur, "AUDIT", "info", u["id"], "tasks", "Комментарий к задаче", "Задача", t["id"], {"code": t["code"]})
    return t, msg("Комментарий добавлен", t["code"])

@reg("task.delete")
def h_task_delete(db, cur, u, p):
    t = get_req(db, cur, "task", p["id"]); guard(db, cur, u, "tasks", "delete", t)
    cur.execute("SELECT id,deps FROM tasks WHERE project_id=%s AND id<>%s", (t["projectId"], t["id"]))
    for r in cur.fetchall():
        nd = [d for d in r["deps"] if d["id"] != t["id"]]
        if len(nd) != len(r["deps"]):
            ot = db.get_ent(cur, "task", r["id"]); ot["deps"] = nd; db.save_ent(cur, "task", ot)
    if t.get("meetingId"):
        cur.execute("DELETE FROM meeting_tasks WHERE task_id=%s", (t["id"],))
        m = db.get_ent(cur, "meeting", t["meetingId"])
        if m:
            for d in m.get("decisions") or []:
                ids = [x for x in dec_task_ids(d) if x != t["id"]]
                if ids != dec_task_ids(d):
                    d["taskIds"] = ids; d["taskId"] = ids[0] if ids else None
            db.save_ent(cur, "meeting", m)
    db.del_ent(cur, "task", t["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "tasks", "Задача удалена", "Задача", t["id"], {"code": t["code"], "title": t["title"]})
    return True, msg("Задача удалена", "Записи трудозатрат сохранены в M06 как история")

# ---------------- M03: канбан ----------------
@reg("kanban.move")
def h_kanban_move(db, cur, u, p):
    t = get_req(db, cur, "task", p["id"]); guard(db, cur, u, "tasks", "edit", t)
    col = KB_COLS.get(p["col"])
    if not col: raise RpcError("Неизвестная колонка")
    if t["status"] in col["sts"]: return t, None
    is_exec = u["role"] == "exec"
    path = trans_path(t["status"], col["target"], is_exec)
    if path is None:
        raise RpcError("«%s» → «%s»%s" % (t["status"], col["target"], " недоступен для роли Исполнитель" if is_exec else " не входит в допустимые переходы"), "Переход запрещён workflow", 400, "FORBIDDEN_TRANSITION")
    if "Принята" in path: guard(db, cur, u, "tasks", "approve", t)
    if col.get("wip"):
        s = db.settings(cur)
        cur.execute("SELECT COUNT(*) AS n FROM tasks WHERE status = ANY(%s) AND id<>%s", (col["sts"], t["id"]))
        n = cur.fetchone()["n"]
        if n >= s["wip"]:
            db.audit(cur, "BUSINESS", "warning", u["id"], "kanban", "Отклонено перемещение: WIP-лимит", "Задача", t["id"], {"limit": s["wip"]})
            raise RpcError("Уже %d из %d задач. Завершите начатое или измените лимит в M14." % (n, s["wip"]), "WIP-лимит колонки «В работе»", 400, "WIP_FULL")
    if "На проверке" in path:
        res = (p.get("result") or t.get("result") or "").strip()
        if not res: raise RpcError("Колонка «На проверке» требует описание результата.", "Результат выполнения обязателен", 400, "NEED_RESULT")
        t["result"] = res[:4000]
    before = t["status"]
    for s in path: apply_task_status(t, s)
    db.save_ent(cur, "task", t)
    db.audit(cur, "BUSINESS", "info", u["id"], "kanban", "Канбан: перемещение карточки", "Задача", t["id"],
             {"code": t["code"], "before": before, "after": t["status"], "chain": [before] + path})
    sub = ("Цепочка переходов: " + " → ".join([before] + path)) if len(path) > 1 else t["code"]
    return t, msg("«%s» → «%s»" % (before, t["status"]), sub)

# ---------------- M04: гант ----------------
def gantt_affected(db, cur, t, delta):
    new_end = dISO(parseD(t["end"]) + datetime.timedelta(days=delta))
    new_start = dISO(parseD(t["start"]) + datetime.timedelta(days=delta))
    out = []
    cur.execute("SELECT id FROM tasks WHERE project_id=%s", (t["projectId"],))
    for r in cur.fetchall():
        x = db.get_ent(cur, "task", r["id"])
        if not x.get("end"): continue
        for d in x["deps"]:
            if d["id"] != t["id"]: continue
            pred = dict(d); pred["_start"] = new_start; pred["_end"] = new_end
            field, need_date = dep_edge(pred)
            if diffD(need_date, x[field]) > 0: out.append({"taskId": x["id"], "dep": d})
    return out

@reg("gantt.impact")
def h_gantt_impact(db, cur, u, p):
    t = get_req(db, cur, "task", p["id"]); guard(db, cur, u, "gantt", "view", t)
    if not t.get("end"): raise RpcError("У поручения не установлен срок исполнения — задайте его в карточке (ТЗ §2.11.1)", "Гант")
    delta = api_int(p,"delta",lo=-365,hi=365,label="Сдвиг, дней")
    if abs(delta) > 365: raise RpcError("Сдвиг слишком велик")
    aff = gantt_affected(db, cur, t, delta)
    return {"affected": aff, "newStart": dISO(parseD(t["start"]) + datetime.timedelta(days=delta)),
            "newEnd": dISO(parseD(t["end"]) + datetime.timedelta(days=delta))}, None

@reg("gantt.critical")
def h_gantt_critical(db, cur, u, p):
    pr = get_req(db, cur, "project", api_str(p, "projectId", required=True, label="Проект"))
    guard(db, cur, u, "gantt", "view", pr)
    return gantt_critical_path(db, cur, pr["id"]), None

@reg("gantt.shift")
def h_gantt_shift(db, cur, u, p):
    t = get_req(db, cur, "task", p["id"])
    pr = get_req(db, cur, "project", t["projectId"]); guard(db, cur, u, "gantt", "edit", pr)
    if not t.get("end"): raise RpcError("У поручения не установлен срок исполнения — задайте его в карточке (ТЗ §2.11.1)", "Гант")
    delta = api_int(p,"delta",lo=-365,hi=365,label="Сдвиг, дней")
    if abs(delta) > 365: raise RpcError("Сдвиг слишком велик")
    before = {"start": t["start"], "end": t["end"]}
    shifted = []
    def shift(task, dd):
        if not task.get("end"): return          # поручение без срока не сдвигается (контроль §2.11.1)
        task["start"] = dISO(parseD(task["start"]) + datetime.timedelta(days=dd))
        task["end"] = dISO(parseD(task["end"]) + datetime.timedelta(days=dd))
        db.save_ent(cur, "task", task); shifted.append(task["code"])
    shift(t, delta)
    if p.get("cascade"):
        queue = [t["id"]]; seen = {t["id"]}
        while queue:
            ct = db.get_ent(cur, "task", queue.pop(0))
            if not ct.get("end"): continue      # поручение без срока в каскаде не участвует
            cur.execute("SELECT id FROM tasks WHERE project_id=%s", (ct["projectId"],))
            for r in cur.fetchall():
                if r["id"] in seen: continue
                x = db.get_ent(cur, "task", r["id"])
                if not x.get("end"): continue
                for d in x["deps"]:
                    if d["id"] != ct["id"]: continue
                    pred = dict(d); pred["_start"] = ct["start"]; pred["_end"] = ct["end"]
                    field, need_date = dep_edge(pred)
                    gap = diffD(need_date, x[field])
                    if gap > 0:
                        # последователь ставится ровно на требуемую дату эталона, длительность сохраняется
                        dur = diffD(x["end"], x["start"])
                        if field == "start":
                            x["start"] = need_date; x["end"] = dISO(parseD(need_date) + datetime.timedelta(days=dur))
                        else:
                            x["end"] = need_date; x["start"] = dISO(parseD(need_date) - datetime.timedelta(days=dur))
                        db.save_ent(cur, "task", x); shifted.append(x["code"])
                        seen.add(x["id"]); queue.append(x["id"])
    db.audit(cur, "BUSINESS", "warning", u["id"], "gantt", "Сроки изменены на диаграмме Ганта", "Задача", t["id"],
             {"code": t["code"], "before": before, "after": {"start": t["start"], "end": t["end"]}, "delta": delta, "cascade": bool(p.get("cascade")), "shifted": shifted})
    return t, msg("Сроки сдвинуты на %+d дн" % delta, ("Каскад: " + ", ".join(shifted)) if len(shifted) > 1 else "Базовый план сохранён без изменений")

# ---------------- M06: трудозатраты ----------------
@reg("time.create")
def h_time_create(db, cur, u, p):
    req(p, "date", "hours", "taskId", "act")
    check_date(p["date"])
    hours = api_num(p,"hours",lo=0.001,hi=12,label="Часы")
    if not (0 < hours <= 12): raise RpcError("Часы: от 0,5 до 12 в одной записи")
    if p["date"] > dISO(today()): raise RpcError("Нельзя списывать часы на будущую дату")
    t = get_req(db, cur, "task", p["taskId"])
    guard(db, cur, u, "time", "create", {"projectId": t["projectId"], "userId": u["id"]})
    if not task_participant(t, u["id"]) and u["role"] not in ("admin","head"):
        raise PermError("time", "create", u["role"])
    e = dict(id=uid("te"), userId=u["id"], taskId=t["id"], projectId=t["projectId"], date=p["date"], hours=hours,
             act=p["act"], comment=p.get("comment", "")[:500], status="Черновик", approvedBy=None)
    db.save_ent(cur, "time", e)
    db.audit(cur, "BUSINESS", "info", u["id"], "time", "Списаны трудозатраты", "Трудозатраты", e["id"], {"hours": hours, "task": t["code"], "date": p["date"]})
    return e, msg("%s ч записано на %s" % (hours, t["code"]), "Черновик → отправьте на утверждение")

@reg("time.update")
def h_time_update(db, cur, u, p):
    e = get_req(db, cur, "time", p["id"]); guard(db, cur, u, "time", "edit", e)
    if e["status"] != "Черновик": raise RpcError("Изменять можно только записи в статусе «Черновик»")
    hours = api_num(p,"hours",default=e["hours"],lo=0.001,hi=12,label="Часы")
    if not (0 < hours <= 12): raise RpcError("Часы: от 0,5 до 12")
    if p.get("date"):
        check_date(p["date"])
        if p["date"] > dISO(today()): raise RpcError("Нельзя списывать часы на будущую дату")
        e["date"] = p["date"]
    if e["userId"] != u["id"]: raise PermError("time", "edit", u["role"])
    if "projectId" in p and p["projectId"] != e["projectId"]: raise RpcError("Проект трудозатрат определяется задачей и не изменяется отдельно")
    if p.get("taskId"):
        t = get_req(db, cur, "task", p["taskId"])
        guard(db, cur, u, "time", "create", {"projectId": t["projectId"], "userId": u["id"]})
        if not task_participant(t, u["id"]) and u["role"] not in ("admin","head"): raise PermError("time", "edit", u["role"])
        e["taskId"] = t["id"]; e["projectId"] = t["projectId"]
    e["hours"] = hours
    if p.get("act"): e["act"] = p["act"]
    e["comment"] = p.get("comment", e["comment"])[:500]
    db.save_ent(cur, "time", e)
    db.audit(cur, "AUDIT", "info", u["id"], "time", "Запись трудозатрат изменена", "Трудозатраты", e["id"], {"hours": hours})
    return e, msg("Запись обновлена")

@reg("time.status")
def h_time_status(db, cur, u, p):
    e = get_req(db, cur, "time", p["id"]); to = p["to"]
    if to in ("Утверждена", "Отклонена"):
        if e["status"] != "Отправлена": raise RpcError("Утверждать можно записи в статусе «Отправлена»")
        guard(db, cur, u, "time", "approve", e)
        if e["userId"] == u["id"]: raise RpcError("Нельзя утверждать собственные трудозатраты", "Разделение обязанностей", 403, "SELF_APPROVAL")
        e["approvedBy"] = u["id"] if to == "Утверждена" else None
    elif to == "Отправлена":
        if e["status"] != "Черновик": raise RpcError("Отправить можно только черновик")
        guard(db, cur, u, "time", "edit", e)
    else: raise RpcError("Недопустимый статус")
    e["status"] = to
    db.save_ent(cur, "time", e)
    notify(db, cur, e["userId"], "time.result", "Трудозатраты %s" % to.lower(),
           "%s · %s ч · %s" % (_fd(e["date"]), e["hours"], u["name"]), "Трудозатраты", e["id"],
           dedupe="time.result:%s:%s" % (e["id"], to))
    db.audit(cur, "BUSINESS", "info", u["id"], "time", "Трудозатраты: " + to.lower(), "Трудозатраты", e["id"], {"hours": e["hours"], "status": to})
    return e, msg("Запись " + to.lower())

@reg("time.sendWeek")
def h_time_send_week(db, cur, u, p):
    guard(db, cur, u, "time", "edit", {"userId": u["id"]})
    req(p, "mon")
    check_date(p["mon"])
    we = dISO(parseD(p["mon"]) + datetime.timedelta(days=6))
    cur.execute("SELECT id FROM time_entries WHERE user_id=%s AND status='Черновик' AND date>=%s AND date<=%s", (u["id"], p["mon"], we))
    ids = [r["id"] for r in cur.fetchall()]
    if not ids: raise RpcError("Нет черновиков за выбранную неделю", "Нечего отправлять")
    total = 0
    for id_ in ids:
        e = db.get_ent(cur, "time", id_); e["status"] = "Отправлена"; total += e["hours"]; db.save_ent(cur, "time", e)
    notify_many(db, cur, [x for x in _approvers(db, cur, "time") if x != u["id"]], "time.approval",
                "Трудозатраты на утверждение: %s ч" % round(total, 1),
                "%s · %d записей за неделю %s" % (u["name"], len(ids), _fd(p["mon"])), "Очередь", "time",
                dedupe_suffix="week:%s:%s" % (u["id"], p["mon"]))
    db.audit(cur, "BUSINESS", "info", u["id"], "time", "Трудозатраты отправлены на утверждение", "Трудозатраты", "", {"entries": len(ids), "hours": total})
    return True, msg("%d записей отправлено (%s ч)" % (len(ids), total))

@reg("time.delete")
def h_time_delete(db, cur, u, p):
    e = get_req(db, cur, "time", p["id"]); guard(db, cur, u, "time", "edit", e)
    if e["status"] != "Черновик": raise RpcError("Удалять можно только черновики")
    db.del_ent(cur, "time", e["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "time", "Запись трудозатрат удалена", "Трудозатраты", e["id"], {"hours": e["hours"]})
    return True, msg("Запись удалена")

# ---------------- M08: риски ----------------
@reg("risk.create")
def h_risk_create(db, cur, u, p):
    guard(db, cur, u, "risks", "create", {"projectId": p.get("projectId")})
    req(p, "title", "projectId", "cat", "strategy", "owner", "review", "status")
    pv, iv = api_int(p,"p",lo=1,hi=5,label="P"), api_int(p,"i",lo=1,hi=5,label="I")
    if not (1 <= pv <= 5 and 1 <= iv <= 5): raise RpcError("P и I: значения 1–5")
    check_date(p["review"])
    n = next_seq(db, cur, "risk")
    r = dict(id=uid("r"), code="Р-%02d" % n, title=p["title"].strip()[:300], cat=p["cat"], projectId=p["projectId"],
             p=pv, i=iv, strategy=p["strategy"], owner=p["owner"], status=p["status"], review=p["review"],
             residual=None, desc=p.get("desc", "")[:4000], measures=[], events=[],
             history=[{"ts": now_ms(), "p": pv, "i": iv, "by": u["id"]}])
    db.save_ent(cur, "risk", r)
    db.audit(cur, "BUSINESS", "info", u["id"], "risks", "Зарегистрирован риск", "Риск", r["id"], {"title": r["title"], "score": pv * iv})
    return r, msg("Риск зарегистрирован", "Балл %d" % (pv * iv))

@reg("risk.update")
def h_risk_update(db, cur, u, p):
    r = get_req(db, cur, "risk", p["id"]); guard(db, cur, u, "risks", "edit", r)
    pv, iv = api_int(p,"p",default=r["p"],lo=1,hi=5,label="P"), api_int(p,"i",default=r["i"],lo=1,hi=5,label="I")
    if not (1 <= pv <= 5 and 1 <= iv <= 5): raise RpcError("P и I: значения 1–5")
    changed = (pv != r["p"] or iv != r["i"])
    before = {"p": r["p"], "i": r["i"]}
    if changed: r["history"].append({"ts": now_ms(), "p": pv, "i": iv, "by": u["id"]})
    for k in ("title", "cat", "projectId", "strategy", "owner", "status", "review", "desc"):
        if k in p: r[k] = p[k]
    guard(db, cur, u, "risks", "edit", r)
    check_date(r["review"])
    r["p"], r["i"] = pv, iv
    db.save_ent(cur, "risk", r)
    db.audit(cur, "AUDIT", "warning" if changed else "info", u["id"], "risks",
             "Изменена оценка риска" if changed else "Риск изменён", "Риск", r["id"],
             {"before": before, "after": {"p": pv, "i": iv}, "score": pv * iv} if changed else {"code": r["code"]})
    return r, msg("Риск обновлён", r["code"])

@reg("risk.measure.add")
def h_risk_measure_add(db, cur, u, p):
    r = get_req(db, cur, "risk", p["id"]); guard(db, cur, u, "risks", "edit", r)
    req(p, "title", "assignee", "due"); check_date(p["due"])
    r["measures"].append({"id": uid("rm"), "title": p["title"][:300], "assignee": p["assignee"], "due": p["due"], "done": False})
    db.save_ent(cur, "risk", r)
    db.audit(cur, "AUDIT", "info", u["id"], "risks", "Добавлено мероприятие по риску", "Риск", r["id"], {"code": r["code"]})
    return r, msg("Мероприятие добавлено")

@reg("risk.measure.toggle")
def h_risk_measure_toggle(db, cur, u, p):
    r = get_req(db, cur, "risk", p["id"]); guard(db, cur, u, "risks", "edit", r)
    m = next((x for x in r["measures"] if x["id"] == p["mid"]), None)
    if not m: raise RpcError("Мероприятие не найдено")
    m["done"] = not m["done"]
    db.save_ent(cur, "risk", r)
    db.audit(cur, "AUDIT", "info", u["id"], "risks", "Мероприятие выполнено" if m["done"] else "Мероприятие возвращено в работу",
             "Риск", r["id"], {"code": r["code"], "measure": m["title"]})
    return r, msg("Мероприятие выполнено" if m["done"] else "Мероприятие в работе", "Статус риска не меняется автоматически")

@reg("risk.event.add")
def h_risk_event_add(db, cur, u, p):
    r = get_req(db, cur, "risk", p["id"]); guard(db, cur, u, "risks", "edit", r)
    req(p, "text")
    r["events"].append({"ts": now_ms(), "text": p["text"][:1000]})
    db.save_ent(cur, "risk", r)
    db.audit(cur, "AUDIT", "warning", u["id"], "risks", "Зарегистрировано риск-событие", "Риск", r["id"], {"code": r["code"]})
    return r, msg("Риск-событие зарегистрировано")

@reg("risk.realize")
def h_risk_realize(db, cur, u, p):
    r = get_req(db, cur, "risk", p["id"]); guard(db, cur, u, "risks", "edit", r)
    r["status"] = "Реализовался"
    r["events"].append({"ts": now_ms(), "text": "Риск отмечен как реализовавшийся"})
    db.save_ent(cur, "risk", r)
    db.audit(cur, "BUSINESS", "error", u["id"], "risks", "Риск реализовался", "Риск", r["id"], {"code": r["code"], "title": r["title"]})
    return r, msg("Риск переведён в «Реализовался»", "", "warn")

@reg("risk.residual")
def h_risk_residual(db, cur, u, p):
    r = get_req(db, cur, "risk", p["id"]); guard(db, cur, u, "risks", "edit", r)
    pv, iv = api_int(p,"p",lo=1,hi=5,label="P"), api_int(p,"i",lo=1,hi=5,label="I")
    if not (1 <= pv <= 5 and 1 <= iv <= 5): raise RpcError("P и I: значения 1–5")
    r["residual"] = {"p": pv, "i": iv}
    db.save_ent(cur, "risk", r)
    db.audit(cur, "AUDIT", "info", u["id"], "risks", "Оценён остаточный риск", "Риск", r["id"], {"code": r["code"], "residual": r["residual"]})
    return r, msg("Остаточная оценка сохранена")

@reg("risk.delete")
def h_risk_delete(db, cur, u, p):
    r = get_req(db, cur, "risk", p["id"]); guard(db, cur, u, "risks", "delete", r)
    db.del_ent(cur, "risk", r["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "risks", "Риск удалён", "Риск", r["id"], {"code": r["code"]})
    return True, msg("Риск удалён")

# ---------------- M09: документы ----------------
@reg("doc.create")
def h_doc_create(db, cur, u, p):
    guard(db, cur, u, "docs", "create", {"projectId": p.get("projectId")})
    req(p, "title", "type", "projectId", "fileName")
    n = next_seq(db, cur, "doc")
    if p.get("taskId"):
        t = get_req(db, cur, "task", p["taskId"])
        if t["projectId"] != p["projectId"]: raise RpcError("Задача документа принадлежит другому проекту")
        guard(db, cur, u, "tasks", "view", t)
    if p.get("riskId"):
        r = get_req(db, cur, "risk", p["riskId"])
        if r["projectId"] != p["projectId"]: raise RpcError("Риск документа принадлежит другому проекту")
        guard(db, cur, u, "risks", "view", r)
    d = dict(id=uid("d"), code="Д-%03d" % n, title=p["title"].strip()[:300], type=p["type"], projectId=p["projectId"],
             taskId=p.get("taskId") or None, riskId=p.get("riskId") or None, status="Черновик", author=u["id"])
    db.save_ent(cur, "doc", d)
    cur.execute("INSERT INTO doc_versions(doc_id,v,ts,by_user,size,note,file_name,stored) VALUES(%s,1,%s,%s,%s,%s,%s,FALSE)",
                (d["id"], now_ms(), u["id"], api_int(p,"fileSize",default=0,lo=0,hi=10**12,label="Размер файла"), p.get("note", "Первая редакция")[:500], p["fileName"][:200]))
    db.audit(cur, "BUSINESS", "info", u["id"], "docs", "Документ загружен", "Документ", d["id"], {"title": d["title"], "file": p["fileName"]})
    return d, msg("Документ добавлен в хранилище", d["code"] + " · v1")

@reg("doc.version")
def h_doc_version(db, cur, u, p):
    d = get_req(db, cur, "doc", p["id"]); guard(db, cur, u, "docs", "create", d)
    req(p, "fileName")
    v = len(d["versions"]) + 1
    cur.execute("INSERT INTO doc_versions(doc_id,v,ts,by_user,size,note,file_name,stored) VALUES(%s,%s,%s,%s,%s,%s,%s,FALSE)",
                (d["id"], v, now_ms(), u["id"], api_int(p,"fileSize",default=0,lo=0,hi=10**12,label="Размер файла"), p.get("note", "Обновлённая редакция")[:500], p["fileName"][:200]))
    d["status"] = "Черновик"
    db.save_ent(cur, "doc", d)
    d = db.get_ent(cur, "doc", d["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "docs", "Загружена новая версия документа", "Документ", d["id"], {"code": d["code"], "v": v})
    return d, msg("Версия v%d загружена" % v, "Статус сброшен в «Черновик» — требуется повторное согласование")

@reg("doc.status")
def h_doc_status(db, cur, u, p):
    d = get_req(db, cur, "doc", p["id"]); to = p["to"]
    if to not in ("Черновик", "На согласовании", "Утверждён", "Устарел"): raise RpcError("Недопустимый статус")
    guard(db, cur, u, "docs", "approve" if to == "Утверждён" else "edit", d)
    d["status"] = to
    db.save_ent(cur, "doc", d)
    if to == "На согласовании":
        notify_many(db, cur, [x for x in _approvers(db, cur, "docs") if x != u["id"]], "doc.approval",
                    "На согласование: %s" % d["title"], "%s · %s" % (d["code"], u["name"]), "Документ", d["id"])
    elif to == "Утверждён" and d.get("author"):
        notify(db, cur, d["author"], "doc.approved", "Документ утверждён: %s" % d["title"],
               "%s · утвердил %s" % (d["code"], u["name"]), "Документ", d["id"],
               dedupe="doc.approved:%s" % d["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "docs", "Документ: " + to, "Документ", d["id"], {"code": d["code"], "status": to})
    return d, msg("Статус документа: «%s»" % to)

@reg("doc.delete")
def h_doc_delete(db, cur, u, p):
    d = get_req(db, cur, "doc", p["id"]); guard(db, cur, u, "docs", "delete", d)
    db.del_ent(cur, "doc", d["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "docs", "Документ удалён", "Документ", d["id"], {"code": d["code"]})
    return True, msg("Документ удалён")

# ---------------- M10: расчёты ----------------
def calc_pack_sha(obj):
    """Контрольная сумма пакета параметров/результатов расчёта (тот же алгоритм, что в M10-углублении)."""
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:32]

def calc_stamp(outputs, vals, m):
    """Фиксация в результате расчёта контрольных сумм входа/выхода и версий модели и ядра.

    Без этого протокол расчёта печатал «—» вместо контрольных сумм, а проверка целостности
    (calc.checksum) опиралась на пересчёт, а не на сохранённые значения.
    """
    out = dict(outputs)
    out["inputSha"] = calc_pack_sha(vals)
    out["outputSha"] = calc_pack_sha(outputs.get("outs") or {})
    out["engineVersion"] = m["ver"]
    out["modelVersion"] = m["ver"]
    return out

def calc_validate(model_key, inputs):
    m = CALC_MODELS.get(model_key)
    if not m: raise RpcError("Неизвестная расчётная модель")
    vals = {}
    for k, name, lo, hi in m["inputs"]:
        v = api_num(inputs, k, lo=lo, hi=hi, label=name)
        vals[k] = v
    return m, vals

@reg("calc.run")
def h_calc_run(db, cur, u, p):
    guard(db, cur, u, "calcs", "create", {"projectId": p.get("projectId")})
    req(p, "title", "model", "projectId")
    m, vals = calc_validate(p["model"], p.get("inputs", {}))
    outputs = calc_stamp(m["run"](vals), vals, m)
    n = next_seq(db, cur, "calc")
    c = dict(id=uid("c"), code="Р-%d-%03d" % (today().year, n), title=p["title"].strip()[:300], model=p["model"],
             ver=m["ver"], projectId=p["projectId"], taskId=p.get("taskId") or None, by=u["id"], ts=now_ms(),
             status="Выполнен", verifiedBy=None, verifiedAt=None, inputs=vals, outputs=outputs,
             runs=[{"ts": now_ms(), "by": u["id"], "inputs": dict(vals), "ok": outputs["ok"]}])
    db.save_ent(cur, "calc", c)
    notify_many(db, cur, [x for x in _approvers(db, cur, "calcs") if x != u["id"]], "calc.verify",
                "Расчёт ожидает проверки: %s" % c["title"], "%s · %s" % (c["code"], m["name"]), "Расчёт", c["id"])
    db.audit(cur, "INTEGRATION", "info", u["id"], "calcs", "Расчёт выполнен", "Расчёт", c["id"], {"model": m["name"] + " v" + m["ver"], "ok": outputs["ok"]})
    return c, msg("Расчёт выполнен", outputs["verdict"], "ok" if outputs["ok"] else "warn")

@reg("calc.verify")
def h_calc_verify(db, cur, u, p):
    c = get_req(db, cur, "calc", p["id"]); guard(db, cur, u, "calcs", "approve", c)
    if c["status"] != "Выполнен": raise RpcError("Проверять можно расчёты в статусе «Выполнен»")
    c["status"] = "Проверен"; c["verifiedBy"] = u["id"]; c["verifiedAt"] = now_ms()
    db.save_ent(cur, "calc", c)
    db.audit(cur, "AUDIT", "info", u["id"], "calcs", "Расчёт проверен", "Расчёт", c["id"], {"code": c["code"]})
    return c, msg("Расчёт проверен и принят", "Результат можно использовать как основание технических решений")

@reg("calc.rerun")
def h_calc_rerun(db, cur, u, p):
    c = get_req(db, cur, "calc", p["id"]); guard(db, cur, u, "calcs", "create", c)
    m, vals = calc_validate(c["model"], p.get("inputs", {}))
    c["inputs"] = vals; c["outputs"] = calc_stamp(m["run"](vals), vals, m)
    c["ts"] = now_ms(); c["by"] = u["id"]
    c["status"] = "Выполнен"; c["verifiedBy"] = None; c["verifiedAt"] = None
    c["runs"].append({"ts": now_ms(), "by": u["id"], "inputs": dict(vals), "ok": c["outputs"]["ok"]})
    db.save_ent(cur, "calc", c)
    db.audit(cur, "INTEGRATION", "info", u["id"], "calcs", "Повторный запуск расчёта", "Расчёт", c["id"], {"code": c["code"], "run": len(c["runs"])})
    return c, msg("Расчёт пересчитан", c["outputs"]["verdict"], "ok" if c["outputs"]["ok"] else "warn")

@reg("calc.delete")
def h_calc_delete(db, cur, u, p):
    c = get_req(db, cur, "calc", p["id"]); guard(db, cur, u, "calcs", "delete", c)
    db.del_ent(cur, "calc", c["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "calcs", "Расчёт удалён", "Расчёт", c["id"], {"code": c["code"]})
    return True, msg("Расчёт удалён")

# ---------------- M16: совещания ----------------
@reg("meeting.create")
def h_meeting_create(db, cur, u, p):
    guard(db, cur, u, "meetings", "create"); mguard(db, cur, u, "create")
    req(p, "title", "type", "date", "time", "chair", "secretary")
    check_date(p["date"]); p["time"] = check_time(p["time"])
    rule = rec_validate(p.get("recurrence") or {}, p["date"])
    projects = _meet_projects_validate(db, cur, p.get("projects") or [], u)
    series_id = uid("ms") if rule["freq"] != "none" else ""
    rec = dict(rule, seriesId=series_id, seriesN=1, master=bool(series_id), skipped=[])
    n = next_seq(db, cur, "meet")
    m = dict(id=uid("m"), code="СОВ-%d-%03d" % (today().year, n), title=p["title"].strip()[:300], type=p["type"],
             date=p["date"], time=p["time"], chair=p["chair"], secretary=p["secretary"],
             attendees=p.get("attendees", []), status="Запланировано", agenda=[], decisions=[],
             protocol=protocol_default(), materials=[], projects=projects, recurrence=rec,
             seriesId=series_id, planLog=[], participants=[], actual={})
    for x in part_norm(m, u["id"]):        # §2.7: состав участников; приглашения рассылает создание совещания
        x["invite"] = "Направлено"; x["invitedAt"] = now_ms(); x["invitedBy"] = u["id"]
        _part_hist(x, u["id"], "invite", **{"from": "Не направлено", "to": "Направлено",
                                            "note": "Приглашение при создании совещания"})
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Создано совещание", "Совещание", m["id"],
             {"title": m["title"], "date": m["date"], "projects": projects, "recurrence": rec_text(rec),
              "event": "MEETING_CREATED"})
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Совещание запланировано", "Совещание", m["id"],
             {"code": m["code"], "date": m["date"], "time": m["time"], "event": "MEETING_SCHEDULED"})
    invite = list(dict.fromkeys([m["chair"], m["secretary"]] + (m["attendees"] or [])))
    notify_many(db, cur, [x for x in invite if x != u["id"]], "meeting.invite",
                "Приглашение: %s" % m["title"], "%s · %s %s" % (m["code"], _fd(m["date"]), m["time"]),
                "Совещание", m["id"], dedupe_suffix="invite")
    reminders_set(db, cur, "meeting", m, invite, DEFAULT_REMINDERS, u["id"])
    made = _series_generate(db, cur, m, horizon=D(MEET_SERIES_HORIZON), by=u["id"]) if series_id else []
    return m, msg("Совещание создано", "Приглашения разосланы, напоминания: за 1 день и за 1 час"
                  + (" · %s, создано карточек серии: %d" % (rec_text(rec), len(made)) if made else ""))

@reg("meeting.update")
def h_meeting_update(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    before = {k: m[k] for k in ("date", "time", "chair", "secretary", "attendees")}
    if "date" in p: check_date(p["date"])
    if "time" in p: p["time"] = check_time(p["time"])
    for k in ("title", "type", "date", "time", "chair", "secretary", "attendees"):
        if k in p: m[k] = p[k]
    if (before["date"], before["time"]) != (m["date"], m["time"]):
        _meet_log(m, u["id"], "move", **{"from": {"date": before["date"], "time": before["time"]},
                                        "to": {"date": m["date"], "time": m["time"]},
                                        "reason": (p.get("reason") or "Изменение параметров совещания").strip()[:500]})
    elif any(before[k] != m[k] for k in ("chair", "secretary", "attendees")):
        _meet_log(m, u["id"], "params", note="Изменены председатель, секретарь или состав участников")
    was_members = set([before["chair"], before["secretary"]] + (before["attendees"] or []))
    for x in part_norm(m, u["id"]):        # §2.7: состав участников следует за полями совещания
        if x["userId"] not in was_members:
            x["invite"] = "Направлено"; x["invitedAt"] = now_ms(); x["invitedBy"] = u["id"]
            _part_hist(x, u["id"], "invite", **{"from": "Не направлено", "to": "Направлено",
                                                "note": "Приглашение при изменении состава"})
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Совещание изменено", "Совещание", m["id"],
             {"code": m["code"],
              "changed": [k for k in ("title", "type", "date", "time", "chair", "secretary", "attendees")
                          if before.get(k) != m.get(k)],
              "event": "MEETING_UPDATED"})
    invite = list(dict.fromkeys([m["chair"], m["secretary"]] + (m.get("attendees") or [])))
    was = set([before["chair"], before["secretary"]] + (before["attendees"] or []))
    added = [x for x in invite if x not in was and x != u["id"]]
    if added:
        notify_many(db, cur, added, "meeting.invite", "Приглашение: %s" % m["title"],
                    "%s · %s %s" % (m["code"], _fd(m["date"]), m["time"]), "Совещание", m["id"],
                    dedupe_suffix="invite")
    moved = (before["date"], before["time"]) != (m["date"], m["time"])
    if moved or set(invite) != was:
        # перенос совещания или изменение состава: напоминания пересчитываются от новой даты (ТЗ §2.5, M12 §8.2)
        offs = sorted({r["offset_min"] for r in reminders_of(db, cur, "meeting", m["id"])}) or DEFAULT_REMINDERS
        reminders_set(db, cur, "meeting", m, invite, offs, u["id"])
    if moved:
        notify_many(db, cur, [x for x in invite if x != u["id"]], "meeting.reminder",
                    "Совещание перенесено: %s" % m["title"],
                    "%s · новое время %s %s" % (m["code"], _fd(m["date"]), m["time"]), "Совещание", m["id"],
                    dedupe_suffix="move:%s:%s" % (m["date"], m["time"]))
    return m, msg("Совещание обновлено", "Участники оповещены, напоминания пересчитаны" if (moved or added) else "")

@reg("meeting.conduct")
def h_meeting_conduct(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    if m["status"] == MEET_CANCELLED: raise RpcError("Отменённое совещание нельзя провести — возобновите его")
    if m["date"] > dISO(today()): raise RpcError("Нельзя провести совещание раньше его даты")
    m["status"] = "Проведено"
    pr = prot_of(m)
    if pr["status"] == "Подготовка": pr["status"] = "Черновик"   # ТЗ §2.9: черновик протокола после проведения
    m["protocol"] = pr
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Совещание проведено", "Совещание", m["id"],
             {"code": m["code"], "event": "MEETING_COMPLETED"})
    return m, msg("Статус: «Проведено»", "Зафиксируйте решения и утвердите протокол")

@reg("meeting.approve")
def h_meeting_approve(db, cur, u, p):
    """Утверждение протокола (совместимость с M16 §2.8): единый контур §2.9 с версией и историей."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "approve", m); mguard(db, cur, u, "approve", m)
    if m["status"] != "Проведено": raise RpcError("Утверждать можно протокол проведённого совещания")
    _protocol_approve(db, cur, u, m, p.get("note", ""))
    return m, msg("Протокол утверждён", "Сохранена отдельная версия, участники оповещены")

# ---------------- M16 ТТ-2 §2.14: права участия на конкретном совещании ----------------
# Требование «права должны настраиваться независимо от должностной роли» реализовано двумя уровнями:
#   1) матрица 12 прав × 8 ролей участия (admin.meetperm) — общая настройка модуля;
#   2) персональное назначение роли участия и точечные наложения прав на конкретном совещании
#      (meeting.rights.*): назначенная роль участия перекрывает маппинг должностной роли.
MEET_RIGHTS_ASSIGNABLE = [k for k in MR]           # роль «Администратор» персонально не назначается

def meet_rights_users(db, cur, m):
    """Круг лиц совещания: председатель, секретарь, участники состава (§2.7) и приглашённые."""
    ids = list(dict.fromkeys([x for x in [m.get("chair"), m.get("secretary")]
                              + [x.get("userId") for x in parts_of(m)] + (m.get("attendees") or []) if x]))
    if not ids: return []
    cur.execute("SELECT id, name, role, position FROM users WHERE id = ANY(%s)", (ids,))
    rows = {r["id"]: r for r in cur.fetchall()}
    return [rows[i] for i in ids if i in rows]

def meet_rights_view(db, cur, m):
    """Представление экрана «Права участия» (MTG-04): роль участия и действующие права каждого лица."""
    mp = meet_perms_of(db, cur)
    assign, over = m.get("meetRoles") or {}, m.get("meetRights") or {}
    users = []
    for r in meet_rights_users(db, cur, m):
        urow = dict(r)
        roleid = meet_role_of(urow, m)
        eff = [k for k in MR if mcan(db, cur, urow, k, m)]
        users.append({"id": r["id"], "name": r["name"], "jobRole": r["role"], "position": r["position"],
                      "meetRole": roleid, "assigned": assign.get(r["id"], ""),
                      "override": over.get(r["id"]), "rights": eff,
                      "chair": r["id"] == m.get("chair"), "secretary": r["id"] == m.get("secretary")})
    return {"meetingId": m["id"], "code": m["code"], "roles": MEET_ROLES8,
            "rights": [{"id": k, "name": v} for k, v in MEET_RIGHTS], "map": MEET_ROLE_MAP,
            "matrix": mp, "users": users,
            "editable": m["status"] not in (MEET_CANCELLED,)}

def _meet_rights_guard(db, cur, u, m):
    guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    if m.get("status") == MEET_CANCELLED:
        raise RpcError("Совещание отменено — сначала возобновите его (кнопка «Возобновить»)")
    return m

def _meet_rights_user(db, cur, m, user_id):
    req_p = user_id
    if not req_p: raise RpcError("Не указан пользователь (userId)")
    cur.execute("SELECT id, name, role FROM users WHERE id=%s", (req_p,))
    r = cur.fetchone()
    if not r: raise RpcError("Пользователь не найден: %s" % req_p, "Права M16", 404, "NOT_FOUND")
    if req_p not in [x["id"] for x in meet_rights_users(db, cur, m)]:
        raise RpcError("Пользователь не входит в состав совещания — добавьте его в участники (MTG-05)")
    return r

@reg("meeting.rights.get")
def h_meeting_rights_get(db, cur, u, p):
    """Экран «Права участия» (ТТ-2 §2.14): матрица роли×права применительно к конкретному совещанию."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    return meet_rights_view(db, cur, m), None

@reg("meeting.rights.set")
def h_meeting_rights_set(db, cur, u, p):
    """Назначение роли участия на совещании независимо от должностной роли (§2.14). role=\"\" — снять назначение."""
    m = get_req(db, cur, "meeting", p["id"]); _meet_rights_guard(db, cur, u, m)
    target = _meet_rights_user(db, cur, m, p.get("userId"))
    role = (p.get("role") or "").strip()
    if role and role not in MEET_ROLES8: raise RpcError("Неизвестная роль совещаний: %s" % role)
    if role == "admin": raise RpcError("Роль «Администратор» персонально не назначается")
    assign = dict(m.get("meetRoles") or {})
    old = assign.get(target["id"], "")
    if role: assign[target["id"]] = role
    else: assign.pop(target["id"], None)
    if old == role: raise RpcError("Роль участия не изменилась")
    m["meetRoles"] = assign
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "SECURITY", "warning", u["id"], "meetings", "Назначена роль участия в совещании",
             "Совещание", m["id"], {"code": m["code"], "userId": target["id"], "from": old, "to": role,
                                    "jobRole": target["role"], "event": "MEETING_RIGHTS_ROLE_SET"})
    return meet_rights_view(db, cur, m), msg("Роль участия обновлена",
        "%s · %s" % (target["name"], MEET_ROLES8.get(role, "по должностной роли")))

@reg("meeting.rights.override")
def h_meeting_rights_override(db, cur, u, p):
    """Точечное наложение права M16 конкретному участнику совещания (независимо от роли, §2.14)."""
    m = get_req(db, cur, "meeting", p["id"]); _meet_rights_guard(db, cur, u, m)
    target = _meet_rights_user(db, cur, m, p.get("userId"))
    right, on = p.get("right"), bool(p.get("on"))
    if right not in MR: raise RpcError("Неизвестное право совещаний: %s" % right)
    if target["role"] == "admin": raise RpcError("Права роли «Администратор» неизменяемы")
    over = dict(m.get("meetRights") or {})
    lst = list(over.get(target["id"]) or [k for k in MR if mcan(db, cur, dict(target), k, m)])
    had = right in lst
    if on and not had: lst.append(right)
    if not on and had: lst.remove(right)
    if had == on: raise RpcError("Право «%s» уже %s" % (dict(MEET_RIGHTS)[right], "включено" if on else "отключено"))
    if on and "view" not in lst: lst.append("view")
    over[target["id"]] = sorted(set(lst), key=MR.index)
    m["meetRights"] = over
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "SECURITY", "warning", u["id"], "meetings", "Изменены персональные права на совещание",
             "Совещание", m["id"], {"code": m["code"], "userId": target["id"], "right": right, "on": on,
                                    "event": "MEETING_RIGHTS_CHANGED"})
    return meet_rights_view(db, cur, m), msg("Персональные права обновлены",
        "%s · %s — %s" % (target["name"], dict(MEET_RIGHTS)[right], "включено" if on else "отключено"))

@reg("meeting.rights.clear")
def h_meeting_rights_clear(db, cur, u, p):
    """Сброс персональных настроек участника: возврат к роли по должности и матрице 12×8."""
    m = get_req(db, cur, "meeting", p["id"]); _meet_rights_guard(db, cur, u, m)
    target = _meet_rights_user(db, cur, m, p.get("userId"))
    assign, over = dict(m.get("meetRoles") or {}), dict(m.get("meetRights") or {})
    if target["id"] not in assign and target["id"] not in over:
        raise RpcError("Персональные настройки прав не заданы")
    assign.pop(target["id"], None); over.pop(target["id"], None)
    m["meetRoles"], m["meetRights"] = assign, over
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "SECURITY", "warning", u["id"], "meetings", "Сброшены персональные права на совещание",
             "Совещание", m["id"], {"code": m["code"], "userId": target["id"], "event": "MEETING_RIGHTS_CLEARED"})
    return meet_rights_view(db, cur, m), msg("Персональные настройки сброшены",
        "%s · права по матрице роли «%s»" % (target["name"], MEET_ROLES8.get(meet_role_of(dict(target), m), "")))


# ---------------- M16 §2.6: формирование повестки (экранные требования MTG-06) ----------------
AGENDA_ST = ("Подготовлен", "Включён в повестку", "Рассматривается", "Рассмотрен", "Перенесён", "Снят с рассмотрения")
AGENDA_OPEN = ("Подготовлен", "Включён в повестку", "Рассматривается")   # нерассмотренные вопросы
AGENDA_TRANS = {
    "Подготовлен":          ("Включён в повестку", "Снят с рассмотрения"),
    "Включён в повестку":   ("Подготовлен", "Рассматривается", "Рассмотрен", "Снят с рассмотрения"),
    "Рассматривается":      ("Включён в повестку", "Рассмотрен", "Снят с рассмотрения"),
    "Рассмотрен":           ("Рассматривается",),
    "Перенесён":            (),
    "Снят с рассмотрения":  ("Подготовлен", "Включён в повестку"),
}
AGENDA_ITEMS_MAX = 60
AGENDA_MAT_MAX = 10
AGENDA_TASKS_MAX = 20
AGENDA_DUR_MAX = 480
AGENDA_ACT = {"add": "Добавлен", "edit": "Изменён", "move": "Изменён порядок", "status": "Статус рассмотрения",
              "mat+": "Прикреплён материал", "mat-": "Откреплён материал",
              "carryOut": "Перенесён на другое совещание", "carryIn": "Перенесён с другого совещания"}

def agenda_of(m):
    return m.get("agenda") if isinstance(m.get("agenda"), list) else []

def agenda_norm(m):
    """Приводит вопросы повестки к структуре §2.6: записи прежних версий дополняются полями,
       порядковый номер всегда соответствует порядку в списке."""
    items = agenda_of(m)
    for i, a in enumerate(items):
        if not a.get("id"): a["id"] = uid("aq")
        for k, v in (("content", ""), ("prep", ""), ("durationMin", 0), ("projectId", ""), ("stageId", ""),
                     ("riskId", ""), ("expected", ""), ("fact", ""), ("comment", ""),
                     ("status", "Включён в повестку")):
            if k not in a: a[k] = v
        for k in ("taskIds", "materials", "history"):
            if not isinstance(a.get(k), list): a[k] = []
        for k in ("carryFrom", "carryTo", "statusAt", "statusBy"):
            if k not in a: a[k] = None
        a["n"] = i + 1
    m["agenda"] = items
    return items

def agenda_find(m, p):
    """Вопрос выбирается по устойчивому идентификатору либо по порядковому номеру."""
    items = agenda_norm(m)
    if p.get("itemId"):
        a = next((x for x in items if x["id"] == p["itemId"]), None)
        if not a: raise RpcError("Вопрос повестки не найден: %s" % p["itemId"], "Повестка", 404, "NOT_FOUND")
        return items, a
    if p.get("n") is not None:
        try: n = api_int(p,"n",lo=1,label="Номер вопроса")
        except (TypeError, ValueError): raise RpcError("Порядковый номер вопроса — целое число")
        a = next((x for x in items if x["n"] == n), None)
        if not a: raise RpcError("Пункт повестки не найден: %s" % n, "Повестка", 404, "NOT_FOUND")
        return items, a
    raise RpcError("Не указан вопрос повестки (itemId или n)")

def _agenda_hist(a, by, action, **kw):
    h = a.get("history") if isinstance(a.get("history"), list) else []
    rec = {"ts": now_ms(), "by": by, "action": action}
    rec.update(kw)
    h.append(rec)
    a["history"] = h[-50:]
    return rec

def _agenda_user(db, cur, id_, what):
    if not id_: return ""
    cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (id_,))
    if not cur.fetchone(): raise RpcError("%s не найден или заблокирован: %s" % (what, id_))
    return id_

def agenda_total_min(m):
    return sum(int(a.get("durationMin") or 0) for a in agenda_of(m))

def _agenda_fields(db, cur, m, p, a):
    """Поля вопроса повестки (§2.6, MTG-06 9.2) с проверкой связей и диапазонов."""
    if "title" in p:
        t = str(p["title"] or "").strip()
        if not t: raise RpcError("Не заполнено наименование вопроса")
        a["title"] = t[:300]
    if "content" in p: a["content"] = str(p["content"] or "").strip()[:4000]
    if "reporter" in p: a["reporter"] = _agenda_user(db, cur, p["reporter"], "Докладчик")
    if "prep" in p: a["prep"] = _agenda_user(db, cur, p["prep"], "Ответственный за подготовку")
    if "durationMin" in p:
        dur = api_int(p,"durationMin",default=0,lo=0,hi=AGENDA_DUR_MAX,label="Продолжительность, мин")
        if not (0 <= dur <= AGENDA_DUR_MAX):
            raise RpcError("Планируемая продолжительность: 0…%d минут" % AGENDA_DUR_MAX)
        a["durationMin"] = dur
    if "projectId" in p:
        pid = p["projectId"] or ""
        if pid: get_req(db, cur, "project", pid)
        if a.get("projectId") and pid != a["projectId"]:
            a["stageId"] = ""; a["taskIds"] = []      # связи прежнего проекта снимаются
        a["projectId"] = pid
    if "stageId" in p:
        sid = p["stageId"] or ""
        if sid:
            t = get_req(db, cur, "task", sid)
            if a.get("projectId") and t.get("projectId") != a["projectId"]:
                raise RpcError("Этап не принадлежит выбранному проекту")
        a["stageId"] = sid
    if "taskIds" in p:
        ids = []
        for tid_ in list(dict.fromkeys(p["taskIds"] or [])):
            if not tid_: continue
            t = get_req(db, cur, "task", tid_)
            if a.get("projectId") and t.get("projectId") != a["projectId"]:
                raise RpcError("Задача %s не принадлежит выбранному проекту" % t.get("code", tid_))
            ids.append(tid_)
        if len(ids) > AGENDA_TASKS_MAX: raise RpcError("Связанных задач — не более %d" % AGENDA_TASKS_MAX)
        a["taskIds"] = ids
    if "riskId" in p:
        rid = p["riskId"] or ""
        if rid: get_req(db, cur, "risk", rid)
        a["riskId"] = rid
    for k, lim in (("expected", 1000), ("fact", 2000), ("comment", 1000)):
        if k in p: a[k] = str(p[k] or "").strip()[:lim]
    return a

def _agenda_new(db, cur, u, m, p):
    a = {"id": uid("aq"), "n": len(agenda_of(m)) + 1, "title": "", "content": "", "reporter": "",
         "prep": "", "durationMin": 0, "projectId": "", "stageId": "", "taskIds": [], "riskId": "",
         "materials": [], "expected": "", "fact": "", "comment": "",
         "status": p.get("status") or "Включён в повестку", "carryFrom": None, "carryTo": None,
         "statusAt": now_ms(), "statusBy": u["id"], "history": []}
    if a["status"] not in ("Подготовлен", "Включён в повестку"):
        raise RpcError("Новый вопрос включается в повестку со статусом «Подготовлен» или «Включён в повестку»")
    _agenda_fields(db, cur, m, p, a)
    if not a.get("reporter"): raise RpcError("Не указан докладчик")
    return a

def _agenda_decisions(m, a):
    return [d for d in (m.get("decisions") or [])
            if d.get("agendaId") == a["id"] or (not d.get("agendaId") and d.get("agendaN") == a["n"])]

def _agenda_sync_links(db, cur, m, old_n):
    """Порядок вопросов изменился — ссылки решений и поручений переводятся на новые номера."""
    by_id = {a["id"]: a for a in agenda_of(m)}
    by_old = {v: k for k, v in old_n.items()}
    for d in m.get("decisions") or []:
        aid = d.get("agendaId") or by_old.get(d.get("agendaN"))
        if aid and aid in by_id:
            d["agendaId"] = aid
            d["agendaN"] = by_id[aid]["n"]
    cur.execute("SELECT id FROM tasks WHERE directive->>'meetingId' = %s", (m["id"],))
    for r in cur.fetchall():
        t = db.get_ent(cur, "task", r["id"])
        dr = t.get("directive") or {}
        aid = dr.get("agendaId") or by_old.get(dr.get("agendaN"))
        if aid and aid in by_id:
            dr["agendaId"] = aid
            dr["agendaN"] = by_id[aid]["n"]
            t["directive"] = dr
            db.save_ent(cur, "task", t)

@reg("meeting.agenda.add")
def h_meeting_agenda(db, cur, u, p):
    """Вопрос повестки со всеми полями §2.6 (наименование, содержание, докладчик, ответственный
       за подготовку, проект, этап, задачи, риск, продолжительность, ожидаемый результат)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items = agenda_norm(m)
    if len(items) >= AGENDA_ITEMS_MAX: raise RpcError("Вопросов повестки — не более %d" % AGENDA_ITEMS_MAX)
    req(p, "title", "reporter")
    a = _agenda_new(db, cur, u, m, p)
    items.append(a)
    _agenda_hist(a, u["id"], "add", note="Вопрос %s: %s" % (a["n"], a["title"]))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Добавлен вопрос повестки", "Совещание", m["id"],
             {"code": m["code"], "n": a["n"], "itemId": a["id"], "title": a["title"],
              "durationMin": a["durationMin"], "event": "MEETING_AGENDA_ADDED"})
    return m, msg("Вопрос добавлен", "№%s · %s · план %s мин" % (a["n"], a["title"], a["durationMin"] or "—"))

@reg("meeting.agenda.update")
def h_meeting_agenda_update(db, cur, u, p):
    """Изменение вопроса повестки (§2.6): содержание, ответственные, связи, продолжительность."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "agenda", m); meet_active(m)
    items, a = agenda_find(m, p)
    if a["status"] == "Перенесён":
        raise RpcError("Вопрос перенесён на другое совещание — изменяйте его в карточке-получателе")
    was = {k: a.get(k) for k in ("title", "content", "reporter", "prep", "durationMin", "projectId",
                                 "stageId", "taskIds", "riskId", "expected", "fact", "comment")}
    _agenda_fields(db, cur, m, p, a)
    changed = [k for k in was if was[k] != a.get(k)]
    if not changed: raise RpcError("Поля вопроса не изменились")
    _agenda_hist(a, u["id"], "edit", note="Изменены поля: " + ", ".join(changed))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Изменён вопрос повестки", "Совещание", m["id"],
             {"code": m["code"], "n": a["n"], "itemId": a["id"], "fields": changed,
              "event": "MEETING_AGENDA_UPDATED", "events": ["MEETING_AGENDA_UPDATED", "AGENDA_UPDATED"]})
    return m, msg("Вопрос изменён", "Поля: %s" % ", ".join(changed))

@reg("meeting.agenda.move")
def h_meeting_agenda_move(db, cur, u, p):
    """Изменение порядка вопросов (§2.6): позиция или направление; порядок сохраняется в истории."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items, a = agenda_find(m, p)
    old_n = {x["id"]: x["n"] for x in items}
    order_was = [x["n"] for x in items]
    i = items.index(a)
    if p.get("to") is not None:
        try: to = api_int(p,"to",lo=1,label="Новая позиция") - 1
        except (TypeError, ValueError): raise RpcError("Новая позиция вопроса — целое число")
        if not (0 <= to < len(items)): raise RpcError("Новая позиция вопроса: 1…%d" % len(items))
    elif p.get("dir") in ("up", "down"):
        to = i - 1 if p["dir"] == "up" else i + 1
        if not (0 <= to < len(items)):
            raise RpcError("Вопрос уже %s в повестке" % ("первый" if p["dir"] == "up" else "последний"))
    else:
        raise RpcError("Укажите новую позицию (to) или направление (dir: up|down)")
    if to == i: raise RpcError("Порядок вопросов не изменился")
    items.pop(i); items.insert(to, a)
    for k, x in enumerate(items): x["n"] = k + 1
    _agenda_hist(a, u["id"], "move", **{"from": old_n[a["id"]], "to": a["n"]})
    _agenda_sync_links(db, cur, m, old_n)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Изменён порядок вопросов повестки",
             "Совещание", m["id"], {"code": m["code"], "itemId": a["id"], "from": old_n[a["id"]], "to": a["n"],
                                    "orderWas": order_was, "order": [x["n"] for x in items],
                                    "titles": [x["title"] for x in items], "event": "MEETING_AGENDA_REORDERED"})
    return m, msg("Порядок изменён", "Вопрос «%s»: №%s → №%s" % (a["title"], old_n[a["id"]], a["n"]))

@reg("meeting.agenda.remove")
def h_meeting_agenda_remove(db, cur, u, p):
    """Удаление вопроса из повестки: вопрос с решениями снимается с рассмотрения, а не удаляется."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items, a = agenda_find(m, p)
    if _agenda_decisions(m, a):
        raise RpcError("По вопросу зарегистрированы решения — снимите его с рассмотрения вместо удаления")
    old_n = {x["id"]: x["n"] for x in items}
    items.remove(a)
    for k, x in enumerate(items): x["n"] = k + 1
    _agenda_sync_links(db, cur, m, old_n)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "warning", u["id"], "meetings", "Вопрос удалён из повестки", "Совещание", m["id"],
             {"code": m["code"], "n": a["n"], "itemId": a["id"], "title": a["title"],
              "event": "MEETING_AGENDA_REMOVED"})
    return m, msg("Вопрос удалён", "Осталось вопросов: %d" % len(items))

@reg("meeting.agenda.status")
def h_meeting_agenda_status(db, cur, u, p):
    """Статус рассмотрения вопроса (§2.6, MTG-06 9.3): шесть статусов с правилами переходов."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items, a = agenda_find(m, p)
    req(p, "status")
    st = p["status"]
    if st not in AGENDA_ST:
        raise RpcError("Неизвестный статус рассмотрения: %s (допустимо: %s)" % (st, ", ".join(AGENDA_ST)))
    if st == a["status"]: raise RpcError("Вопрос уже в статусе «%s»" % st)
    if st == "Перенесён":
        raise RpcError("Перенос выполняется операцией «Перенести нерассмотренные» (meeting.agenda.carryOver)")
    if st not in AGENDA_TRANS.get(a["status"], ()):
        raise RpcError("Переход «%s» → «%s» недопустим" % (a["status"], st))
    if st in ("Рассматривается", "Рассмотрен") and m["date"] > D(0):
        raise RpcError("Рассмотрение вопроса отмечается не раньше даты совещания (%s)" % _fd(m["date"]))
    if "fact" in p: a["fact"] = str(p["fact"] or "").strip()[:2000]
    if st == "Рассмотрен":
        fact = (a.get("fact") or "").strip()
        decs = _agenda_decisions(m, a)
        if len(fact) < 3:
            if decs: fact = "Рассмотрен: зарегистрировано решений — %d" % len(decs)
            else: raise RpcError("Зафиксируйте фактический результат рассмотрения (не менее 3 символов)")
        a["fact"] = fact[:2000]
    reason = str(p.get("reason") or "").strip()[:500]
    if st == "Снят с рассмотрения":
        if len(reason) < 3:
            raise RpcError("Укажите основание снятия вопроса с рассмотрения (не менее 3 символов)")
        a["comment"] = (("Снят с рассмотрения: " + reason) if not a.get("comment")
                        else (a["comment"] + " · Снят: " + reason))[:1000]
    if p.get("comment"): a["comment"] = str(p["comment"]).strip()[:1000]
    was = a["status"]
    a["status"] = st; a["statusAt"] = now_ms(); a["statusBy"] = u["id"]
    _agenda_hist(a, u["id"], "status", **{"from": was, "to": st, "reason": reason})
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Статус рассмотрения вопроса изменён",
             "Совещание", m["id"], {"code": m["code"], "n": a["n"], "itemId": a["id"], "from": was, "to": st,
                                    "reason": reason, "event": "MEETING_AGENDA_STATUS"})
    return m, msg("Статус вопроса: %s" % st, "Вопрос №%s · %s" % (a["n"], a["title"]))

@reg("meeting.agenda.materials.add")
def h_meeting_agenda_mat_add(db, cur, u, p):
    """Материалы вопроса (§2.6, MTG-07): документ M09 с фиксацией версии либо ссылка ЛВС."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items, a = agenda_find(m, p)
    mats = a["materials"]
    if len(mats) >= AGENDA_MAT_MAX: raise RpcError("Материалов к вопросу — не более %d" % AGENDA_MAT_MAX)
    note = (p.get("note") or "").strip()[:300]
    if p.get("docId"):
        d = get_req(db, cur, "doc", p["docId"])
        guard(db, cur, u, "docs", "view", d)
        if any(x.get("docId") == d["id"] for x in mats):
            raise RpcError("Этот документ уже прикреплён к вопросу")
        ver = max([v["v"] for v in (d.get("versions") or [])], default=1)
        item = {"id": uid("am"), "kind": "doc", "docId": d["id"], "docV": ver,
                "name": "%s · %s" % (d["code"], d["title"]), "url": "", "note": note,
                "addedAt": now_ms(), "addedBy": u["id"]}
    else:
        req(p, "name", "url")
        url = p["url"].strip()[:500]
        if re.match(r"^\s*(javascript|data|vbscript):", url, re.I): raise RpcError("Недопустимая схема ссылки")
        if any(x.get("url") == url for x in mats): raise RpcError("Эта ссылка уже прикреплена к вопросу")
        item = {"id": uid("am"), "kind": "link", "docId": None, "docV": None,
                "name": p["name"].strip()[:200], "url": url, "note": note,
                "addedAt": now_ms(), "addedBy": u["id"]}
    mats.append(item)
    _agenda_hist(a, u["id"], "mat+", note=item["name"])
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Прикреплён материал к вопросу повестки",
             "Совещание", m["id"], {"code": m["code"], "n": a["n"], "itemId": a["id"], "material": item["name"],
                                    "kind": item["kind"], "docV": item["docV"],
                                    "event": "MEETING_AGENDA_MATERIAL_ADDED"})
    return m, msg("Материал прикреплён", "Вопрос №%s · материалов: %d%s"
                  % (a["n"], len(mats), " · версия документа %s" % item["docV"] if item["docV"] else ""))

@reg("meeting.agenda.materials.remove")
def h_meeting_agenda_mat_del(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items, a = agenda_find(m, p)
    req(p, "materialId")
    keep = [x for x in a["materials"] if x.get("id") != p["materialId"]]
    if len(keep) == len(a["materials"]): raise RpcError("Материал не найден в списке вопроса")
    a["materials"] = keep
    _agenda_hist(a, u["id"], "mat-", note=str(p["materialId"]))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Материал откреплён от вопроса повестки",
             "Совещание", m["id"], {"code": m["code"], "n": a["n"], "materialId": p["materialId"],
                                    "event": "MEETING_AGENDA_MATERIAL_REMOVED"})
    return m, msg("Материал откреплён", "Вопрос №%s · материалов: %d" % (a["n"], len(keep)))

def _agenda_next_meeting(db, cur, m):
    """Ближайшее запланированное совещание после исходного; приоритет — та же регулярная серия."""
    sid = (m.get("recurrence") or {}).get("seriesId") or ""
    cards = [x for x in db.all_ent(cur, "meeting", "date")
             if x["id"] != m["id"] and x.get("status") == "Запланировано" and x.get("date", "") >= m["date"]]
    same = [x for x in cards if sid and (x.get("recurrence") or {}).get("seriesId") == sid]
    pool = same or cards
    return pool[0] if pool else None

@reg("meeting.agenda.carryOver")
def h_meeting_agenda_carry(db, cur, u, p):
    """Перенос нерассмотренных вопросов на следующее совещание (§2.6)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    if m["status"] == MEET_CANCELLED:
        raise RpcError("Из отменённого совещания вопросы не переносятся — сначала возобновите его")
    items = agenda_norm(m)
    reason = str(p.get("reason") or "").strip()[:500]
    if len(reason) < 3: raise RpcError("Укажите основание переноса вопросов (не менее 3 символов)")
    sel_ids = p.get("itemIds") or []
    sel_ns = p.get("ns") or []
    if sel_ids or sel_ns:
        picked = []
        for aid in sel_ids:
            a = next((x for x in items if x["id"] == aid), None)
            if not a: raise RpcError("Вопрос повестки не найден: %s" % aid, "Повестка", 404, "NOT_FOUND")
            picked.append(a)
        for n in sel_ns:
            _items, a = agenda_find(m, {"n": n})
            if a not in picked: picked.append(a)
        for a in picked:
            if a["status"] not in AGENDA_OPEN:
                raise RpcError("Вопрос №%s уже «%s» — переносится только нерассмотренный вопрос" % (a["n"], a["status"]))
    else:
        picked = [a for a in items if a["status"] in AGENDA_OPEN]
    if not picked: raise RpcError("Нерассмотренных вопросов нет — переносить нечего")
    created = None
    if p.get("targetId"):
        target = get_req(db, cur, "meeting", p["targetId"])
        if target["id"] == m["id"]: raise RpcError("Нельзя перенести вопросы в то же совещание")
        if target["status"] != "Запланировано":
            raise RpcError("Перенос возможен только в запланированное совещание (получатель: %s)" % target["status"])
        if target["date"] < m["date"]:
            raise RpcError("Совещание-получатель раньше исходного (%s)" % _fd(m["date"]))
    elif p.get("newDate"):
        check_date(p["newDate"])
        if p["newDate"] < m["date"]: raise RpcError("Дата нового совещания раньше исходного (%s)" % _fd(m["date"]))
        created, _m = h_meeting_create(db, cur, u, {
            "title": (p.get("newTitle") or ("%s · перенесённые вопросы" % m["title"]))[:300],
            "type": m["type"], "date": p["newDate"], "time": p.get("newTime") or m["time"],
            "chair": m["chair"], "secretary": m["secretary"], "attendees": m.get("attendees") or [],
            "projects": mprojects_of(m)})
        target = created
    else:
        target = _agenda_next_meeting(db, cur, m)
        if not target:
            raise RpcError("Следующего запланированного совещания нет — укажите получателя (targetId) "
                           "или дату нового совещания (newDate)")
    t_items = agenda_norm(target)
    if len(t_items) + len(picked) > AGENDA_ITEMS_MAX:
        raise RpcError("В повестке получателя не хватит места: не более %d вопросов" % AGENDA_ITEMS_MAX)
    moved = []
    for a in picked:
        copy = json.loads(json.dumps(a))
        copy["id"] = uid("aq"); copy["n"] = len(t_items) + 1
        copy["status"] = "Включён в повестку"; copy["fact"] = ""
        copy["statusAt"] = now_ms(); copy["statusBy"] = u["id"]
        copy["carryFrom"] = {"meetingId": m["id"], "code": m["code"], "n": a["n"], "date": m["date"],
                             "ts": now_ms(), "by": u["id"], "reason": reason}
        copy["carryTo"] = None
        copy["history"] = [{"ts": now_ms(), "by": u["id"], "action": "carryIn",
                            "note": "Перенесён из %s (вопрос №%s): %s" % (m["code"], a["n"], reason)}]
        t_items.append(copy)
        a["status"] = "Перенесён"; a["statusAt"] = now_ms(); a["statusBy"] = u["id"]
        a["carryTo"] = {"meetingId": target["id"], "code": target["code"], "n": copy["n"],
                        "date": target["date"], "ts": now_ms(), "by": u["id"], "reason": reason}
        _agenda_hist(a, u["id"], "carryOut", note="Перенесён в %s, вопрос №%s" % (target["code"], copy["n"]),
                     reason=reason)
        moved.append({"from": a["n"], "to": copy["n"], "itemId": copy["id"], "title": a["title"]})
    db.save_ent(cur, "meeting", m)
    db.save_ent(cur, "meeting", target)
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Нерассмотренные вопросы перенесены",
             "Совещание", m["id"], {"code": m["code"], "target": target["code"], "targetId": target["id"],
                                    "count": len(moved), "items": moved, "reason": reason,
                                    "created": bool(created), "event": "MEETING_AGENDA_CARRIED_OVER"})
    invite = list(dict.fromkeys([target["chair"], target["secretary"]] + (target.get("attendees") or [])))
    notify_many(db, cur, [x for x in invite if x != u["id"]], "meeting.agenda",
                "Перенесены вопросы повестки: %s" % target["title"],
                "%s · из %s перенесено вопросов: %d · %s" % (target["code"], m["code"], len(moved), reason),
                "Совещание", target["id"], dedupe_suffix="carry:%s:%d" % (m["id"], now_ms()))
    return {"moved": len(moved), "items": moved, "source": m, "target": target,
            "targetId": target["id"], "targetCode": target["code"], "created": bool(created)}, \
        msg("Вопросы перенесены", "%d вопр. → %s (%s)%s"
            % (len(moved), target["code"], _fd(target["date"]), " · совещание создано" if created else ""))

@reg("meeting.agenda.list")
def h_meeting_agenda_list(db, cur, u, p):
    """Повестка с итогами: плановое время, состав статусов, нерассмотренные вопросы."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    items = agenda_norm(m)
    db.save_ent(cur, "meeting", m, bump_rev=False)
    counts = {s: sum(1 for a in items if a["status"] == s) for s in AGENDA_ST}
    return {"meetingId": m["id"], "code": m["code"], "items": items, "totalMin": agenda_total_min(m),
            "counts": counts, "open": [a["n"] for a in items if a["status"] in AGENDA_OPEN],
            "nextMeeting": (lambda t: {"id": t["id"], "code": t["code"], "date": t["date"]} if t else None)(
                _agenda_next_meeting(db, cur, m))}, None


# ---------------- M16 §2.7: участники совещания (экранные требования MTG-05) ----------------
PART_ROLES = ("Председатель", "Секретарь", "Докладчик", "Участник", "Эксперт", "Наблюдатель", "Контролирующее лицо")
PART_FIXED = ("Председатель", "Секретарь")          # задаются полями совещания, а не ролью участника
INVITE_ST = ("Не направлено", "Направлено", "Подтверждено", "Отклонено", "Требует уточнения")
INVITE_ANSWERS = ("Подтверждено", "Отклонено", "Требует уточнения")
PART_ST = ("Не определено", "Присутствовал", "Отсутствовал", "Подключился дистанционно", "Участвовал частично")
PART_PRESENT = ("Присутствовал", "Подключился дистанционно", "Участвовал частично")
PART_MAX = 50
PART_HIST_MAX = 50
PART_ACT = {"add": "Добавлен в состав", "edit": "Изменены сведения", "invite": "Приглашение направлено",
            "response": "Ответ на приглашение", "attendance": "Отмечено фактическое участие",
            "bulk": "Массовое изменение статуса", "remove": "Исключён из состава"}

def parts_of(m):
    return m.get("participants") if isinstance(m.get("participants"), list) else []

def _part_hist(part, by, action, **kw):
    h = part.get("history") if isinstance(part.get("history"), list) else []
    rec = {"ts": now_ms(), "by": by, "action": action}
    rec.update(kw)
    h.append(rec)
    part["history"] = h[-PART_HIST_MAX:]
    return rec

def _part_new(user_id, role, by, required=False, comment=""):
    return {"id": uid("mp"), "userId": user_id, "role": role, "required": bool(required),
            "invite": "Не направлено", "invitedAt": None, "invitedBy": "", "respondedAt": None,
            "responseNote": "", "participation": "Не определено", "participationAt": None,
            "participationBy": "", "comment": str(comment or "").strip()[:500],
            "addedAt": now_ms(), "addedBy": by, "history": []}

def part_norm(m, by="system"):
    """Состав участников приводится к структуре §2.7/MTG-05: председатель и секретарь всегда
       в составе, записи прежних версий (только attendees) дополняются полями."""
    old = {x.get("userId"): x for x in parts_of(m) if x.get("userId")}
    members = list(dict.fromkeys([x for x in [m.get("chair"), m.get("secretary")] + (m.get("attendees") or []) if x]))
    items = []
    for uid_ in members:
        role = "Председатель" if uid_ == m.get("chair") else ("Секретарь" if uid_ == m.get("secretary") else "Участник")
        x = old.get(uid_)
        if not x:
            x = _part_new(uid_, role, by, required=role in PART_FIXED)
            _part_hist(x, by, "add", note="Включён в состав участников")
        x.setdefault("id", uid("mp"))
        x["userId"] = uid_
        if role in PART_FIXED: x["role"] = role                     # роль председателя/секретаря не переопределяется
        elif x.get("role") not in PART_ROLES or x.get("role") in PART_FIXED: x["role"] = "Участник"
        x["required"] = True if role in PART_FIXED else bool(x.get("required"))
        if x.get("invite") not in INVITE_ST: x["invite"] = "Не направлено"
        if x.get("participation") not in PART_ST: x["participation"] = "Не определено"
        for k, lim in (("comment", 500), ("responseNote", 500)):
            x[k] = str(x.get(k) or "")[:lim]
        for k in ("invitedAt", "respondedAt", "participationAt"):
            if x.get(k) is not None and not isinstance(x.get(k), (int, float)): x[k] = None
        for k in ("invitedBy", "participationBy", "addedBy"):
            x[k] = str(x.get(k) or "")
        if not isinstance(x.get("history"), list): x["history"] = []
        items.append(x)
    m["participants"] = items
    m["attendees"] = members                                        # единый состав для напоминаний и оповещений
    return items

def part_find(m, p):
    items = part_norm(m)
    key = p.get("pid") or p.get("participantId")
    if key:
        x = next((a for a in items if a["id"] == key), None)
        if not x: raise RpcError("Участник не найден в составе совещания: %s" % key, "Участники", 404, "NOT_FOUND")
        return items, x
    if p.get("userId"):
        x = next((a for a in items if a["userId"] == p["userId"]), None)
        if not x: raise RpcError("Сотрудник %s не включён в состав совещания" % p["userId"], "Участники", 404, "NOT_FOUND")
        return items, x
    raise RpcError("Не указан участник совещания (pid или userId)")

def part_pick(m, p):
    """Выборка участников для массовых операций: pid/userId, all либо фильтр по статусу."""
    items = part_norm(m)
    ids = list(p.get("pids") or []) + list(p.get("userIds") or [])
    if ids:
        picked = []
        for key in ids:
            x = next((a for a in items if a["id"] == key or a["userId"] == key), None)
            if not x: raise RpcError("Участник не найден в составе совещания: %s" % key, "Участники", 404, "NOT_FOUND")
            if x not in picked: picked.append(x)
        return items, picked
    if p.get("all"): return items, list(items)
    flt = p.get("filter") or ""
    if flt:
        picked = [a for a in items if a["invite"] == flt or a["participation"] == flt
                  or (flt == "Обязательные" and a["required"])]
        if not picked: raise RpcError("По условию «%s» участников не найдено" % flt)
        return items, picked
    raise RpcError("Укажите участников (pids/userIds), all=true либо условие отбора (filter)")

def _part_user(db, cur, user_id):
    cur.execute("SELECT id,name,position,department,blocked FROM users WHERE id=%s", (user_id,))
    r = cur.fetchone()
    if not r: raise RpcError("Сотрудник не найден в справочнике: %s" % user_id, "Участники", 404, "NOT_FOUND")
    if r["blocked"]: raise RpcError("Сотрудник заблокирован и не может участвовать: %s" % r["name"])
    return r

def _part_started(m):
    """Фактическое участие регистрируется после проведения совещания (§2.7) либо в день совещания."""
    if m.get("status") == MEET_CANCELLED:
        raise RpcError("У отменённого совещания фактический состав не регистрируется")
    if m.get("status") in ("Проведено", "Протокол утверждён"): return True
    if m.get("date", "") <= dISO(today()): return True
    raise RpcError("Фактическое участие регистрируется после проведения совещания (%s)" % _fd(m["date"]))

def _part_counts(items):
    return {"invite": {s: sum(1 for a in items if a["invite"] == s) for s in INVITE_ST},
            "participation": {s: sum(1 for a in items if a["participation"] == s) for s in PART_ST},
            "required": sum(1 for a in items if a["required"]),
            "present": sum(1 for a in items if a["participation"] in PART_PRESENT),
            "unknown": sum(1 for a in items if a["participation"] == "Не определено")}

def _part_reminders(db, cur, m, by):
    """Напоминания пересчитываются на актуальный состав участников (M12 §8.2)."""
    if m.get("status") == MEET_CANCELLED: return 0
    return reminders_set(db, cur, "meeting", m, [a["userId"] for a in parts_of(m)], DEFAULT_REMINDERS, by)

@reg("meeting.participants.list")
def h_meeting_parts_list(db, cur, u, p):
    """Состав участников с приглашениями, подтверждением и фактическим участием (MTG-05 8.1)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    items = part_norm(m, u["id"])
    db.save_ent(cur, "meeting", m, bump_rev=False)
    users = {x["id"]: x for x in db.users_public(cur)}
    rows = [dict(a, name=(users.get(a["userId"]) or {}).get("name", ""),
                 position=(users.get(a["userId"]) or {}).get("position", ""),
                 department=(users.get(a["userId"]) or {}).get("department", ""),
                 systemRole=(users.get(a["userId"]) or {}).get("role", "")) for a in items]
    return {"meetingId": m["id"], "code": m["code"], "items": rows, "counts": _part_counts(items),
            "actual": m.get("actual") or {}, "total": len(items),
            "canAttendance": m.get("status") != MEET_CANCELLED and (
                m.get("status") in ("Проведено", "Протокол утверждён") or m.get("date", "") <= dISO(today())),
            "roles": list(PART_ROLES), "inviteStates": list(INVITE_ST), "participationStates": list(PART_ST)}, None

@reg("meeting.participants.add")
def h_meeting_parts_add(db, cur, u, p):
    """Добавление участников из единого справочника сотрудников (§2.7, MTG-05 8.4)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items = part_norm(m, u["id"])
    ids = [x for x in ([p["userId"]] if p.get("userId") else []) + list(p.get("userIds") or []) if x]
    if not ids: raise RpcError("Не выбран сотрудник из справочника")
    role = p.get("role") or "Участник"
    if role not in PART_ROLES: raise RpcError("Неизвестная роль на совещании: %s (допустимо: %s)" % (role, ", ".join(PART_ROLES)))
    if role in PART_FIXED:
        raise RpcError("Роль «%s» задаётся полем совещания, а не составом участников" % role)
    added = []
    for uid_ in dict.fromkeys(ids):
        usr = _part_user(db, cur, uid_)
        if any(a["userId"] == uid_ for a in items):
            raise RpcError("%s уже включён в состав совещания" % usr["name"])
        if len(items) >= PART_MAX: raise RpcError("Участников совещания — не более %d" % PART_MAX)
        x = _part_new(uid_, role, u["id"], required=p.get("required"), comment=p.get("comment"))
        _part_hist(x, u["id"], "add", note="Добавлен из справочника: %s · %s" % (usr["name"], role))
        items.append(x)
        added.append({"userId": uid_, "name": usr["name"], "role": role})
    m["participants"] = items
    m["attendees"] = [a["userId"] for a in items]
    _meet_log(m, u["id"], "params", note="Добавлены участники: " + ", ".join(x["name"] for x in added))
    db.save_ent(cur, "meeting", m)
    _part_reminders(db, cur, m, u["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Добавлены участники совещания", "Совещание", m["id"],
             {"code": m["code"], "added": added, "role": role, "total": len(items),
              "event": "MEETING_PARTICIPANT_ADDED"})
    return m, msg("Участники добавлены", "%d чел. · всего в составе: %d" % (len(added), len(items)))

@reg("meeting.participants.update")
def h_meeting_parts_update(db, cur, u, p):
    """Изменение роли на совещании, обязательности и комментария (MTG-05 8.1, 8.4)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items, x = part_find(m, p)
    was = {k: x.get(k) for k in ("role", "required", "comment")}
    if "role" in p:
        role = p["role"]
        if role not in PART_ROLES: raise RpcError("Неизвестная роль на совещании: %s" % role)
        if role in PART_FIXED: raise RpcError("Роль «%s» задаётся полем совещания" % role)
        if x["userId"] in (m.get("chair"), m.get("secretary")):
            raise RpcError("Роль председателя и секретаря изменяется в карточке совещания")
        x["role"] = role
    if "required" in p:
        if x["userId"] in (m.get("chair"), m.get("secretary")) and not p["required"]:
            raise RpcError("Председатель и секретарь — обязательные участники совещания")
        x["required"] = bool(p["required"])
    if "comment" in p: x["comment"] = str(p["comment"] or "").strip()[:500]
    changed = [k for k in was if was[k] != x.get(k)]
    if not changed: raise RpcError("Сведения об участнике не изменились")
    _part_hist(x, u["id"], "edit", note="Изменены поля: " + ", ".join(changed))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Изменены сведения об участнике", "Совещание", m["id"],
             {"code": m["code"], "userId": x["userId"], "fields": changed,
              "role": x["role"], "required": x["required"], "event": "MEETING_PARTICIPANT_UPDATED"})
    return m, msg("Сведения об участнике изменены", "Поля: %s" % ", ".join(changed))

@reg("meeting.participants.remove")
def h_meeting_parts_remove(db, cur, u, p):
    """Исключение из состава: председателя и секретаря исключить нельзя, отмеченное участие сохраняется."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    items, x = part_find(m, p)
    if x["userId"] in (m.get("chair"), m.get("secretary")):
        raise RpcError("Председателя и секретаря нельзя исключить из состава — измените их в карточке совещания")
    if x["participation"] != "Не определено":
        raise RpcError("Фактическое участие уже отмечено («%s») — состав сохраняется в протоколе; "
                       "отметьте «Отсутствовал» вместо исключения" % x["participation"])
    items.remove(x)
    m["participants"] = items
    m["attendees"] = [a["userId"] for a in items]
    _meet_log(m, u["id"], "params", note="Исключён участник: %s" % _uname(db, cur, x["userId"]))
    db.save_ent(cur, "meeting", m)
    _part_reminders(db, cur, m, u["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "meetings", "Участник исключён из состава совещания",
             "Совещание", m["id"], {"code": m["code"], "userId": x["userId"], "role": x["role"],
                                    "event": "MEETING_PARTICIPANT_REMOVED"})
    return m, msg("Участник исключён", "В составе: %d чел." % len(items))

@reg("meeting.participants.invite")
def h_meeting_parts_invite(db, cur, u, p):
    """Направление приглашений (MTG-05 8.2, 8.4): статус «Направлено» и уведомление сотруднику."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    if m.get("status") != "Запланировано":
        raise RpcError("Приглашения направляются на запланированное совещание (сейчас: %s)" % m["status"])
    items, picked = part_pick(m, p)
    note = str(p.get("note") or "").strip()[:500]
    sent = []
    for x in picked:
        was = x["invite"]
        x["invite"] = "Направлено"; x["invitedAt"] = now_ms(); x["invitedBy"] = u["id"]
        x["respondedAt"] = None; x["responseNote"] = note
        _part_hist(x, u["id"], "invite", **{"from": was, "to": "Направлено", "note": note})
        sent.append(x["userId"])
    db.save_ent(cur, "meeting", m)
    n = notify_many(db, cur, [x for x in sent if x != u["id"]], "meeting.invite",
                    "Приглашение: %s" % m["title"],
                    "%s · %s %s%s" % (m["code"], _fd(m["date"]), m.get("time") or "", " · " + note if note else ""),
                    "Совещание", m["id"], dedupe_suffix="invite:%d" % now_ms())
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Направлены приглашения участникам", "Совещание", m["id"],
             {"code": m["code"], "count": len(sent), "users": sent, "delivered": n, "note": note,
              "event": "MEETING_PARTICIPANTS_INVITED"})
    return {"sent": len(sent), "delivered": n, "meeting": m}, \
        msg("Приглашения направлены", "%d участн. · уведомлений доставлено: %d" % (len(sent), n))

@reg("meeting.participants.respond")
def h_meeting_parts_respond(db, cur, u, p):
    """Подтверждение участия: отвечает сам участник, секретарь может отметить за него (MTG-05 8.2)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m); meet_active(m)
    items = part_norm(m, u["id"])
    target = p.get("userId") or u["id"]
    if target != u["id"]:
        guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)                 # за другого — только с правом редактирования
    x = next((a for a in items if a["userId"] == target), None)
    if not x: raise RpcError("Сотрудник не включён в состав совещания", "Участники", 404, "NOT_FOUND")
    st = p.get("status")
    if st not in INVITE_ANSWERS:
        raise RpcError("Ответ на приглашение: %s" % ", ".join(INVITE_ANSWERS))
    if x["invite"] == "Не направлено":
        raise RpcError("Приглашение не направлено — сначала отправьте его участнику")
    note = str(p.get("note") or "").strip()[:500]
    if st == "Требует уточнения" and len(note) < 3:
        raise RpcError("Укажите, что требует уточнения (не менее 3 символов)")
    was = x["invite"]
    x["invite"] = st; x["respondedAt"] = now_ms(); x["responseNote"] = note
    _part_hist(x, u["id"], "response", **{"from": was, "to": st, "note": note})
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Ответ на приглашение зарегистрирован",
             "Совещание", m["id"], {"code": m["code"], "userId": target, "from": was, "to": st, "note": note,
                                    "event": "MEETING_INVITE_RESPONSE"})
    notify_many(db, cur, [z for z in [m.get("chair"), m.get("secretary")] if z and z != u["id"]],
                "meeting.invite.response", "Ответ на приглашение: %s" % m["title"],
                "%s · %s: %s%s" % (m["code"], _uname(db, cur, target), st, " · " + note if note else ""),
                "Совещание", m["id"], dedupe_suffix="resp:%s:%d" % (target, now_ms()))
    return m, msg("Ответ зарегистрирован: %s" % st, _uname(db, cur, target))

@reg("meeting.participants.attendance")
def h_meeting_parts_attendance(db, cur, u, p):
    """Отметка фактического участия (MTG-05 8.3): только по факту, не по открытию карточки."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    _part_started(m)
    items, x = part_find(m, p)
    st = p.get("participation") or p.get("status")
    if st not in PART_ST:
        raise RpcError("Неизвестный статус участия: %s (допустимо: %s)" % (st, ", ".join(PART_ST)))
    if st == x["participation"] and "comment" not in p:
        raise RpcError("Участник уже отмечен как «%s»" % st)
    was = x["participation"]
    x["participation"] = st; x["participationAt"] = now_ms(); x["participationBy"] = u["id"]
    if "comment" in p: x["comment"] = str(p["comment"] or "").strip()[:500]
    _part_hist(x, u["id"], "attendance", **{"from": was, "to": st})
    if m.get("actual"): m["actual"] = {}                            # снимок состава устарел — требуется перерегистрация
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Отмечено фактическое участие", "Совещание", m["id"],
             {"code": m["code"], "userId": x["userId"], "from": was, "to": st,
              "event": "MEETING_PARTICIPATION"})
    return m, msg("Участие отмечено: %s" % st, _uname(db, cur, x["userId"]))

@reg("meeting.participants.bulk")
def h_meeting_parts_bulk(db, cur, u, p):
    """Массовое изменение статуса приглашения или участия — с обязательным подтверждением (MTG-05 8.4)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    invite = p.get("invite"); part = p.get("participation")
    if bool(invite) == bool(part):
        raise RpcError("Укажите одно изменение: статус приглашения (invite) либо участия (participation)")
    if invite and invite not in INVITE_ST: raise RpcError("Неизвестный статус приглашения: %s" % invite)
    if invite == "Не направлено": raise RpcError("Массово можно направлять приглашения, а не отзывать их")
    if invite in INVITE_ANSWERS: raise RpcError("Ответ на приглашение регистрирует сам участник (meeting.participants.respond)")
    if part and part not in PART_ST: raise RpcError("Неизвестный статус участия: %s" % part)
    if part: _part_started(m)
    else:
        meet_active(m)
        if m.get("status") != "Запланировано":
            raise RpcError("Приглашения направляются на запланированное совещание (сейчас: %s)" % m["status"])
    items, picked = part_pick(m, p)
    field = "invite" if invite else "participation"
    new = invite or part
    targets = [x for x in picked if x[field] != new]
    if not targets: raise RpcError("Выбранные участники уже в статусе «%s»" % new)
    if not p.get("confirm"):
        raise RpcError("Массовое изменение статуса требует подтверждения: %d участн. → «%s»"
                       % (len(targets), new), "Подтвердите операцию", 409, "NEED_CONFIRM")
    note = str(p.get("comment") or p.get("note") or "").strip()[:500]
    changed = []
    for x in targets:
        was = x[field]
        x[field] = new
        if field == "invite":
            x["invitedAt"] = now_ms(); x["invitedBy"] = u["id"]; x["respondedAt"] = None
        else:
            x["participationAt"] = now_ms(); x["participationBy"] = u["id"]
        if note: x["comment"] = note
        _part_hist(x, u["id"], "bulk", **{"from": was, "to": new, "field": field, "note": note})
        changed.append({"userId": x["userId"], "from": was, "to": new})
    if field == "participation" and m.get("actual"): m["actual"] = {}
    db.save_ent(cur, "meeting", m)
    delivered = 0
    if field == "invite":
        delivered = notify_many(db, cur, [x["userId"] for x in changed if x["userId"] != u["id"]],
                                "meeting.invite", "Приглашение: %s" % m["title"],
                                "%s · %s %s" % (m["code"], _fd(m["date"]), m.get("time") or ""),
                                "Совещание", m["id"], dedupe_suffix="invite:%d" % now_ms())
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Массовое изменение статуса участников",
             "Совещание", m["id"], {"code": m["code"], "field": field, "to": new, "count": len(changed),
                                    "changed": changed, "event": "MEETING_PARTICIPANTS_BULK"})
    return {"changed": len(changed), "field": field, "to": new, "delivered": delivered, "meeting": m}, \
        msg("Статус изменён у %d участн." % len(changed), "%s → «%s»" % ("Приглашение" if field == "invite" else "Участие", new))

@reg("meeting.participants.actual")
def h_meeting_parts_actual(db, cur, u, p):
    """Регистрация фактического состава участников после проведения совещания (§2.7)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    if m.get("status") not in ("Проведено", "Протокол утверждён"):
        raise RpcError("Фактический состав регистрируется после проведения совещания (сейчас: %s)" % m["status"])
    items = part_norm(m, u["id"])
    pending = [a for a in items if a["required"] and a["participation"] == "Не определено"]
    if pending:
        raise RpcError("Не отмечено участие обязательных участников: %s"
                       % ", ".join(_uname(db, cur, a["userId"]) for a in pending))
    users = {x["id"]: x for x in db.users_public(cur)}
    def row(a):
        usr = users.get(a["userId"]) or {}
        return {"userId": a["userId"], "name": usr.get("name", ""), "position": usr.get("position", ""),
                "department": usr.get("department", ""), "role": a["role"], "required": a["required"],
                "participation": a["participation"], "comment": a["comment"]}
    counts = _part_counts(items)
    snap = {"at": now_ms(), "by": u["id"], "note": str(p.get("note") or "").strip()[:500],
            "total": len(items), "counts": counts,
            "present": [row(a) for a in items if a["participation"] in PART_PRESENT],
            "absent": [row(a) for a in items if a["participation"] == "Отсутствовал"],
            "unknown": [row(a) for a in items if a["participation"] == "Не определено"],
            "all": [row(a) for a in items]}
    m["actual"] = snap
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Зарегистрирован фактический состав участников",
             "Совещание", m["id"], {"code": m["code"], "total": snap["total"], "present": len(snap["present"]),
                                    "absent": len(snap["absent"]), "unknown": len(snap["unknown"]),
                                    "event": "MEETING_ACTUAL_COMPOSITION"})
    return {"actual": snap, "meeting": m}, \
        msg("Фактический состав зарегистрирован", "участвовали: %d · отсутствовали: %d · не определено: %d"
            % (len(snap["present"]), len(snap["absent"]), len(snap["unknown"])))

@reg("admin.user.profile")
def h_user_profile(db, cur, u, p):
    """Единый справочник сотрудников (§2.7, M05 §3.5): ФИО, должность, подразделение."""
    guard(db, cur, u, "admin", "edit")
    req(p, "id")
    cur.execute("SELECT id,name,position,department FROM users WHERE id=%s", (p["id"],))
    r = cur.fetchone()
    if not r: raise RpcError("Сотрудник не найден", "Справочник", 404, "NOT_FOUND")
    was = dict(r)
    vals = {}
    if "accessProjects" in p:
        projects = validate_access_projects(db, cur, p["accessProjects"])
        cur.execute("UPDATE users SET access_projects=%s WHERE id=%s", (psycopg2.extras.Json(projects), p["id"]))
        cur.execute("DELETE FROM sessions WHERE user_id=%s", (p["id"],))
        db.audit(cur, "SECURITY", "warning", u["id"], "admin", "Изменена область доступа", "Пользователь", p["id"], {"projects": projects})
        if not any(k in p for k in ("name","position","department")): return True, msg("Область доступа сохранена", "Сессии пользователя пересоздаются при входе")
    for k, lim in (("name", 100), ("position", 100), ("department", 100)):
        if k in p:
            v = str(p[k] or "").strip()[:lim]
            if k == "name" and not v: raise RpcError("Не заполнено ФИО сотрудника")
            vals[k] = v
    changed = [k for k in vals if vals[k] != was.get(k)]
    if not changed: raise RpcError("Сведения о сотруднике не изменились")
    cur.execute("UPDATE users SET %s WHERE id=%%s" % ", ".join("%s=%%s" % k for k in vals),
                tuple(vals[k] for k in vals) + (p["id"],))
    db.audit(cur, "AUDIT", "info", u["id"], "admin", "Изменены сведения о сотруднике", "Пользователь", p["id"],
             {"fields": changed, "values": vals, "event": "USER_PROFILE_UPDATED"})
    return True, msg("Сведения о сотруднике сохранены", "Поля: %s" % ", ".join(changed))

DIRECTIVE_PRIORITIES = ("Критический", "Высокий", "Средний", "Низкий")

def dec_task_ids(d):
    """Связи решения с поручениями: одно решение может порождать несколько задач (ТЗ §2.10)."""
    ids = d.get("taskIds")
    if isinstance(ids, list) and ids: return [x for x in ids if x]
    return [d["taskId"]] if d.get("taskId") else []

def _directive_links(db, cur, m, d):
    """Ссылки поручения на совещание, протокол и пункт решения (ТЗ §2.10)."""
    pr = prot_of(m)
    n = next((i + 1 for i, x in enumerate(m.get("decisions") or []) if x["id"] == d["id"]), None)
    ver = next((v for v in reversed(pr["versions"]) if v["v"] == pr["version"]), None)
    return {"meetingId": m["id"], "meetingCode": m["code"], "decisionId": d["id"], "decisionN": n,
            "agendaN": d.get("agendaN"), "protocolV": pr["version"] or None,
            "protocolDoc": ({"docId": ver["docId"], "docCode": ver["docCode"], "docV": ver["docV"]} if ver else None)}

def _directive_from_decision(db, cur, u, m, d, p=None):
    """Создание поручения из решения совещания: задача M02 со всеми полями ТЗ §2.10."""
    guard(db, cur, u, "tasks", "create")
    p = p or {}
    assignee = p.get("assignee") or d.get("resp")
    if not assignee: raise RpcError("Не указан исполнитель поручения", "Поручение")
    cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (assignee,))
    if not cur.fetchone(): raise RpcError("Исполнитель не найден или заблокирован: %s" % assignee, "Поручение")
    co = []
    for uid_ in (p.get("coassignees") or [])[:10]:
        if uid_ == assignee or uid_ in co: continue
        cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (uid_,))
        if not cur.fetchone(): raise RpcError("Соисполнитель не найден: %s" % uid_, "Поручение")
        co.append(uid_)
    due = p.get("due") or d.get("due")
    if not due: raise RpcError("Не указан срок исполнения поручения", "Поручение")
    check_date(due, "дата срока поручения")
    priority = p.get("priority") or "Высокий"
    if priority not in DIRECTIVE_PRIORITIES: raise RpcError("Недопустимый приоритет: %s" % priority, "Поручение")
    pid = p.get("projectId")
    if pid:
        pr_ = get_req(db, cur, "project", pid)
        if pr_["status"] in ("Архивный", "Отменён", "Завершён"):
            raise RpcError("Проект закрыт для новых поручений: %s (%s)" % (pr_["code"], pr_["status"]), "Поручение")
    else:
        cur.execute("SELECT id FROM projects WHERE pm=%s AND status NOT IN ('Архивный','Отменён','Завершён') ORDER BY code LIMIT 1", (assignee,))
        r = cur.fetchone()
        if not r:
            cur.execute("SELECT id FROM projects WHERE status NOT IN ('Архивный','Отменён','Завершён') ORDER BY code LIMIT 1")
            r = cur.fetchone()
        if not r: raise RpcError("Нет доступного проекта для поручения")
        pid = r["id"]
    links = _directive_links(db, cur, m, d)
    title = (p.get("title") or d["text"]).strip()[:300]
    if not title: raise RpcError("Не заполнено наименование поручения", "Поручение")
    src = (p.get("source") or "Решение №%s совещания %s от %s%s" % (
        links["decisionN"], m["code"], _fd(m["date"]),
        " · пункт %s повестки" % links["agendaN"] if links.get("agendaN") else ""))[:500]
    desc = (p.get("desc") or ("Поручение по решению совещания %s.\nФормулировка решения: %s" % (m["code"], d["text"])))[:4000]
    criteria = (p.get("criteria") or "")[:2000]
    posted = today()
    tn = next_seq(db, cur, "task")
    t = dict(id=uid("t"), code="З-%03d" % tn, projectId=pid, parent=None, title=title, type="directive",
             status="Готова к выполнению", priority=priority, assignee=assignee, start=dISO(posted), end=due,
             planHours=api_int(p,"planHours",default=8,lo=0,hi=1_000_000,label="Плановые часы"), progress=0, deps=[], comments=[], result="",
             blockReason="", createdAt=now_ms(), createdBy=u["id"], meetingId=m["id"], riskId=None, desc=desc,
             directive=dict(source=src, criteria=criteria, coassignees=co, postedAt=now_ms(), postedBy=u["id"],
                            postedDate=dISO(posted), dueHistory=[], acceptance=None, docs=[], factDate=None,
                            comment="", **links))
    db.save_ent(cur, "task", t)
    cur.execute("INSERT INTO meeting_tasks(id,meeting_id,decision_id,task_id,ts,by_user) VALUES(%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (decision_id,task_id) DO NOTHING",
                (uid("mt"), m["id"], d["id"], t["id"], now_ms(), u["id"]))
    ids = dec_task_ids(d) + [t["id"]]
    d["taskIds"] = ids
    d["taskId"] = ids[0]
    notify(db, cur, assignee, "directive.assigned", "Поручение: %s" % t["title"],
           "%s · по решению совещания %s · срок %s" % (t["code"], m["code"], _fd(t["end"])),
           "Поручение", t["id"], dedupe="directive.assigned:%s:%s" % (assignee, t["id"]))
    for uid_ in co:
        if uid_ != u["id"]:
            notify(db, cur, uid_, "directive.assigned", "Соисполнитель поручения: %s" % t["title"],
                   "%s · совещание %s · срок %s" % (t["code"], m["code"], _fd(t["end"])),
                   "Поручение", t["id"], dedupe="directive.coassigned:%s:%s" % (uid_, t["id"]))
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Создано поручение из решения совещания", "Совещание", m["id"],
             {"meeting": m["code"], "task": t["code"], "decision": links["decisionN"], "assignee": assignee,
              "coassignees": co, "due": due, "source": src, "event": "MEETING_DIRECTIVE_CREATED",
              "events": ["MEETING_DIRECTIVE_CREATED", "MEETING_TASK_CREATED"]})
    LOG.info("Поручение %s создано из решения №%s совещания %s (исполнитель %s, срок %s)",
             t["code"], links["decisionN"], m["code"], assignee, due)
    return t

@reg("meeting.decision.add")
def h_meeting_decision(db, cur, u, p):
    """Регистрация решения совещания (MTG-11 §14.1): самостоятельный номер, тип, статус, срок."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "decisions", m)
    d = _dec_register(db, cur, u, m, p)
    t = None
    if p.get("createTask"): t = _directive_from_decision(db, cur, u, m, d, p)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Зафиксировано решение", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "type": d["type"], "status": d["status"],
              "resp": d["resp"], "due": d["due"], "agendaN": d["agendaN"],
              "event": "MEETING_DECISION_REGISTERED"})
    _dec_notify(db, cur, m, d, "decision.registered", "Решение %s: %s" % (d["code"], d["type"]),
                "%s · совещание %s · срок %s" % (d["text"][:120], m["code"], _fd(d["due"])))
    LOG.info("Решение %s зарегистрировано на совещании %s (тип %s, срок %s)",
             d["code"], m["code"], d["type"], d["due"])
    return m, msg("Поручение создано в M02" if t else "Решение зарегистрировано",
                  ("%s · контроль срока — в M07 и на дашборде" % d["code"]) if t else
                  ("%s · реестр решений MTG-11" % d["code"]))

@reg("meeting.decision.toTask")
def h_meeting_decision_task(db, cur, u, p):
    """Преобразование решения в поручение. Повторное создание — только с явным подтверждением (ТЗ §2.10)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "directives", m)
    d = next((x for x in m["decisions"] if x["id"] == p["did"]), None)
    if not d: raise RpcError("Решение не найдено")
    existing = [x for x in dec_task_ids(d) if db.get_ent(cur, "task", x)]
    if existing and not p.get("confirm"):
        codes = ", ".join(db.get_ent(cur, "task", x)["code"] for x in existing)
        raise RpcError("По этому решению уже создано поручение (%s). Создание ещё одного требует явного подтверждения."
                       % codes, "409 · Требуется подтверждение", 409, "NEED_CONFIRM")
    t = _directive_from_decision(db, cur, u, m, d, p)
    db.save_ent(cur, "meeting", m)
    return m, msg("Поручение создано в M02", "Контроль срока — в M07 и на дашборде")

@reg("meeting.decision.update")
def h_meeting_decision_update(db, cur, u, p):
    """Правка решения не создаёт поручение повторно (ТЗ §2.10): связи сохраняются."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "decisions", m)
    d = dec_of(m, p.get("did") or p.get("decisionId") or "")
    if not d: raise RpcError("Решение не найдено")
    if d["status"] in ("Исполнено", "Отменено"):
        raise RpcError("Решение в статусе «%s» не изменяется: оформите новое решение" % d["status"], "Карточка решения")
    changed = _dec_fields(db, cur, u, m, d, p)
    if not changed: raise RpcError("Поля решения не изменились")
    material = [k for k in changed if k in DEC_MATERIAL_FIELDS]
    auto = ""
    if material and d["status"] in ("Принято", "Действует"):
        auto = _dec_status(db, cur, u, m, d, "Изменено",
                           reason="Изменены существенные условия: " + ", ".join(material))
    d["taskIds"] = [x for x in dec_task_ids(d) if db.get_ent(cur, "task", x)]
    d["taskId"] = d["taskIds"][0] if d["taskIds"] else None
    _dec_hist(d, u["id"], "update", fields=changed, note="Изменены поля решения")
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Решение изменено", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "fields": changed, "tasks": len(d["taskIds"]),
              "status": d["status"], "event": "MEETING_DECISION_UPDATED"})
    return m, msg("Решение изменено", "Созданные поручения сохранены, повторное создание не выполняется")
@reg("meeting.delete")
def h_meeting_delete(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "delete", m)
    db.del_ent(cur, "meeting", m["id"])
    db.audit(cur, "AUDIT", "warning", u["id"], "meetings", "Совещание удалено", "Совещание", m["id"], {"code": m["code"]})
    return True, msg("Совещание удалено", "Созданные поручения остались в M02")

# ---------------- M16 §2.5: планирование совещаний ----------------
# ТЗ §2.5: создание совещания, дата и время, повестка, участники, председатель и секретарь,
# предварительные материалы, связанные проекты, изменение параметров, перенос, отмена,
# отображение в общем календаре и регулярные совещания с повторением по расписанию.
# Каждое фактически проведённое мероприятие серии имеет самостоятельную карточку
# и отдельный протокол (§2.5, абз. посл.).

MEET_FREQ = ("none", "daily", "weekly", "monthly")
MEET_FREQ_NAMES = {"none": "Без повторения", "daily": "Ежедневно", "weekly": "Еженедельно", "monthly": "Ежемесячно"}
MEET_MATERIALS_MAX = 20
MEET_PROJECTS_MAX = 20
MEET_SERIES_HORIZON = 30      # дней вперёд: горизонт автоматического создания дат серии
MEET_SERIES_MAX = 60          # предел карточек за одну операцию (защита от runaway)
MEET_CANCELLED = "Отменено"
WEEKDAY_NAMES = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MEET_PLAN_ACT = {"move": "Перенос", "cancel": "Отмена", "restore": "Возобновление",
                 "params": "Изменение параметров", "series": "Регулярность",
                 "skip": "Пропуск даты", "projects": "Связанные проекты"}

def _ri(v, d=0):
    try: return int(v)
    except Exception: return d

def rec_of(m):
    """Правило повторения совещания (для записей прежних версий — значения по умолчанию)."""
    r = {"freq": "none", "interval": 1, "weekdays": [], "monthDay": 0, "until": "", "count": 0,
         "seriesId": "", "seriesN": 1, "master": False, "skipped": []}
    r.update(m.get("recurrence") or {})
    if r.get("freq") not in MEET_FREQ: r["freq"] = "none"
    r["interval"] = max(1, _ri(r.get("interval"), 1))
    r["weekdays"] = sorted({w for w in (_ri(x) for x in (r.get("weekdays") or [])) if 1 <= w <= 7})
    r["monthDay"] = _ri(r.get("monthDay"))
    r["count"] = _ri(r.get("count"))
    r["seriesN"] = max(1, _ri(r.get("seriesN"), 1))
    r["master"] = bool(r.get("master"))
    r["until"] = r.get("until") or ""
    r["seriesId"] = r.get("seriesId") or ""
    if not isinstance(r.get("skipped"), list): r["skipped"] = []
    return r

def plan_of(m):
    """Журнал планирования: переносы, отмены, возобновления, изменение параметров, серии."""
    return m.get("planLog") if isinstance(m.get("planLog"), list) else []

def materials_of(m):
    return m.get("materials") if isinstance(m.get("materials"), list) else []

def mprojects_of(m):
    return m.get("projects") if isinstance(m.get("projects"), list) else []

def meet_active(m):
    if m.get("status") == MEET_CANCELLED:
        raise RpcError("Совещание отменено — сначала возобновите его (кнопка «Возобновить»)", "Совещание отменено")
    return m

def rec_text(r):
    """Человекочитаемое описание расписания (карточка, реестр, протокол)."""
    if r["freq"] == "none": return MEET_FREQ_NAMES["none"]
    iv = r["interval"]
    if r["freq"] == "daily":
        s = "Каждые %d дн" % iv if iv > 1 else "Ежедневно"
    elif r["freq"] == "weekly":
        s = "Каждые %d нед" % iv if iv > 1 else "Еженедельно"
        if r["weekdays"]: s += ": " + ", ".join(WEEKDAY_NAMES[w - 1] for w in r["weekdays"])
    else:
        s = "Каждые %d мес" % iv if iv > 1 else "Ежемесячно"
        if r["monthDay"]: s += ", %d числа" % r["monthDay"]
    if r["until"]: s += " · до %s" % _fd(r["until"])
    if r["count"]: s += " · всего %d" % r["count"]
    return s

def rec_validate(p, base_date=None):
    """Проверка правила повторения (§2.5: повторение по заданному расписанию)."""
    if p is None: p = {}
    if not isinstance(p, dict): raise RpcError("Расписание задаётся объектом: периодичность, интервал, окончание")
    if p.get("freq") is not None and p.get("freq") not in MEET_FREQ:
        raise RpcError("Неизвестная периодичность: %s (допустимо: %s)" % (p.get("freq"), ", ".join(MEET_FREQ)))
    r = rec_of({"recurrence": p})
    if r["freq"] == "none":
        return {"freq": "none", "interval": 1, "weekdays": [], "monthDay": 0, "until": "", "count": 0}
    if r["interval"] > 30: raise RpcError("Интервал повторения — от 1 до 30")
    if r["freq"] == "weekly" and not r["weekdays"]:
        r["weekdays"] = [parseD(base_date).isoweekday()] if base_date else [1]
    if r["freq"] == "monthly":
        if not r["monthDay"]: r["monthDay"] = parseD(base_date).day if base_date else 1
        if not 1 <= r["monthDay"] <= 31: raise RpcError("День месяца — от 1 до 31")
    if r["until"]:
        check_date(r["until"], "дата окончания серии")
        if base_date and r["until"] < base_date:
            raise RpcError("Дата окончания серии раньше даты первого совещания")
    if r["count"] and not 1 <= r["count"] <= 104:
        raise RpcError("Число совещаний серии — от 1 до 104")
    return {"freq": r["freq"], "interval": r["interval"], "weekdays": r["weekdays"],
            "monthDay": r["monthDay"], "until": r["until"], "count": r["count"]}

def rec_next_date(date_s, r):
    """Следующая дата после date_s по правилу повторения."""
    f, iv = r["freq"], max(1, r["interval"])
    d = parseD(date_s)
    if f == "daily": return dISO(d + datetime.timedelta(days=iv))
    if f == "weekly":
        wds = sorted(set(r["weekdays"] or [d.isoweekday()]))
        cw = d.isoweekday()
        nxt = [w for w in wds if w > cw]
        if nxt: return dISO(d + datetime.timedelta(days=nxt[0] - cw))
        return dISO(d + datetime.timedelta(days=7 * iv - (cw - wds[0])))
    if f == "monthly":
        day = r["monthDay"] or d.day
        y, mo = d.year, d.month + iv
        while mo > 12: y += 1; mo -= 12
        last = calendar.monthrange(y, mo)[1]
        return dISO(datetime.date(y, mo, min(day, last)))
    return None

def rec_dates(start, r, existing, limit, horizon=None):
    """Даты серии после start: без повторов, с учётом пропуска, окончания и горизонта."""
    out, d, guard_n = [], start, 0
    skip = {s.get("date") for s in (r.get("skipped") or []) if isinstance(s, dict)}
    while len(out) < limit and guard_n < 500:
        guard_n += 1
        nd = rec_next_date(d, r)
        if not nd: break
        d = nd
        if r.get("until") and nd > r["until"]: break
        if horizon and nd > horizon: break
        if nd in existing or nd in skip: continue
        out.append(nd)
    return out

def series_cards(db, cur, series_id):
    if not series_id: return []
    cur.execute("SELECT * FROM meetings WHERE series_id=%s ORDER BY date, code", (series_id,))
    return [db.row2obj("meeting", r) for r in cur.fetchall()]

def _meet_occurrence(db, cur, master, date_s, n, by):
    """Самостоятельная карточка очередного совещания серии: своя повестка и свой протокол."""
    r = rec_of(master)
    seq = next_seq(db, cur, "meet")
    m = dict(id=uid("m"), code="СОВ-%d-%03d" % (parseD(date_s).year, seq), title=master["title"],
             type=master["type"], date=date_s, time=master["time"], chair=master["chair"],
             secretary=master["secretary"], attendees=list(master.get("attendees") or []),
             status="Запланировано", agenda=[dict(a) for a in (master.get("agenda") or [])],
             decisions=[], protocol=protocol_default(),
             materials=[dict(x) for x in materials_of(master)], projects=list(mprojects_of(master)),
             recurrence=dict(r, master=False, seriesN=n, skipped=[]), seriesId=r["seriesId"],
             planLog=[{"ts": now_ms(), "by": by, "action": "series", "date": date_s,
                       "note": "Совещание №%d серии %s" % (n, master["code"])}])
    db.save_ent(cur, "meeting", m)
    invite = list(dict.fromkeys([m["chair"], m["secretary"]] + m["attendees"]))
    notify_many(db, cur, [x for x in invite if x != by], "meeting.invite",
                "Приглашение: %s" % m["title"],
                "%s · %s %s · серия %s" % (m["code"], _fd(m["date"]), m["time"], master["code"]),
                "Совещание", m["id"], dedupe_suffix="invite")
    reminders_set(db, cur, "meeting", m, invite, DEFAULT_REMINDERS, by)
    db.audit(cur, "BUSINESS", "info", by, "meetings", "Создано очередное совещание серии",
             "Совещание", m["id"], {"code": m["code"], "series": r["seriesId"], "n": n,
                                    "date": date_s, "event": "MEETING_SERIES_OCCURRENCE"})
    return m

def _series_generate(db, cur, master, limit=None, horizon=None, by="system"):
    """Создание недостающих карточек серии (идемпотентно: существующие даты не дублируются)."""
    r = rec_of(master)
    if r["freq"] == "none" or not r["master"] or not r["seriesId"]: return []
    cards = series_cards(db, cur, r["seriesId"])
    have = {c["date"] for c in cards}
    cap = MEET_SERIES_MAX if limit is None else max(0, min(MEET_SERIES_MAX, _ri(limit)))
    if r["count"]: cap = min(cap, max(0, r["count"] - len(cards)))
    if cap <= 0: return []
    dates = rec_dates(master["date"], r, have, cap, horizon)
    n = max([rec_of(c)["seriesN"] for c in cards] or [1])
    made = []
    for d in dates:
        n += 1
        made.append(_meet_occurrence(db, cur, master, d, n, by))
    return made

def meeting_series_cycle(db, cur):
    """Планировщик: ближайшие даты регулярных совещаний материализуются отдельными карточками."""
    cur.execute("SELECT * FROM meetings WHERE series_id<>'' AND status<>%s ORDER BY date", (MEET_CANCELLED,))
    rows = [db.row2obj("meeting", r) for r in cur.fetchall()]
    made = 0
    for m in rows:
        r = rec_of(m)
        if not r["master"] or r["freq"] == "none": continue
        made += len(_series_generate(db, cur, m, horizon=D(MEET_SERIES_HORIZON), by="system"))
        if made >= MEET_SERIES_MAX: break
    if made:
        LOG.info("Регулярные совещания: создано карточек %d (горизонт %d дн)", made, MEET_SERIES_HORIZON)
        db.audit(cur, "BUSINESS", "info", "system", "meetings",
                 "Регулярные совещания: создано карточек %d" % made, "Совещание", "",
                 {"count": made, "horizon": MEET_SERIES_HORIZON, "event": "MEETING_SERIES_AUTO"})
    return {"created": made}

def _meet_projects_validate(db, cur, ids, user=None):
    out = []
    for pid in list(dict.fromkeys(ids or [])):
        if not pid: continue
        pr = get_req(db, cur, "project", pid)
        if user: guard(db, cur, user, "portfolio", "view", pr)
        out.append(pid)
    if len(out) > MEET_PROJECTS_MAX:
        raise RpcError("Связанных проектов — не более %d" % MEET_PROJECTS_MAX)
    return out

def _meet_log(m, by, action, **kw):
    log = plan_of(m)
    rec = {"ts": now_ms(), "by": by, "action": action}
    rec.update(kw)
    log.append(rec)
    m["planLog"] = log[-100:]
    return rec

@reg("meeting.materials.add")
def h_meeting_material_add(db, cur, u, p):
    """Предварительные материалы совещания (§2.5): документ M09 либо ссылка (ЛВС/внешний ресурс)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    mats = materials_of(m)
    if len(mats) >= MEET_MATERIALS_MAX:
        raise RpcError("Материалов к совещанию — не более %d" % MEET_MATERIALS_MAX)
    note = (p.get("note") or "").strip()[:300]
    mat_type = _mat_check_type(p.get("type") or "Иной документ")
    author = _mat_check_user(db, cur, p.get("author")) or u["id"]
    item_id = _mat_check_item(m, p.get("itemId") or "")
    if p.get("docId"):
        d = get_req(db, cur, "doc", p["docId"])
        if any(x.get("docId") == d["id"] for x in mats):
            raise RpcError("Этот документ уже прикреплён к совещанию")
        # MTG-07 §10.3: фиксируется КОНКРЕТНАЯ версия документа M09
        vs = [v["v"] for v in (d.get("versions") or [])]
        latest = max(vs) if vs else 1
        doc_v = p.get("docV")
        if doc_v is not None:
            try: doc_v = int(doc_v)
            except (TypeError, ValueError): raise RpcError("Версия документа — целое число")
            if doc_v not in vs:
                raise RpcError("Версия документа не найдена: %s" % doc_v, "Материалы", 404, "NOT_FOUND")
        else:
            doc_v = latest
        item = {"id": uid("mm"), "kind": "doc", "docId": d["id"], "docV": doc_v,
                "name": "%s · %s" % (d["code"], d["title"]),
                "url": "", "note": note, "addedAt": now_ms(), "addedBy": u["id"]}
    elif p.get("fileName"):
        # MTG-07 §10.3 «загрузить новый файл»: материал создаётся, затем файл грузится на сервер
        fn = str(p["fileName"]).strip()[:200]
        if not fn: raise RpcError("Не указано имя файла материала")
        item = {"id": uid("mm"), "kind": "file", "docId": None, "docV": None,
                "name": (p.get("name") or fn).strip()[:200], "fileName": fn, "stored": False, "size": 0,
                "url": "", "note": note, "addedAt": now_ms(), "addedBy": u["id"]}
    else:
        req(p, "name", "url")
        url = p["url"].strip()[:500]
        if re.match(r"^\s*(javascript|data|vbscript):", url, re.I):
            raise RpcError("Недопустимая схема ссылки")
        if any(x.get("url") == url for x in mats):
            raise RpcError("Эта ссылка уже прикреплена к совещанию")
        item = {"id": uid("mm"), "kind": "link", "docId": None, "docV": None,
                "name": p["name"].strip()[:200],
                "url": url, "note": note, "addedAt": now_ms(), "addedBy": u["id"]}
    item.update({"type": mat_type, "author": author, "itemId": item_id, "status": "Актуален",
                 "v": 1, "history": []})
    _mat_hist(item, u["id"], "add", note="Материал добавлен: %s" % item["name"])
    mats.append(item); m["materials"] = mats
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Прикреплён материал к совещанию",
             "Совещание", m["id"], {"code": m["code"], "material": item["name"], "kind": item["kind"],
                                    "materialId": item["id"], "type": item["type"], "docV": item.get("docV"),
                                    "itemId": item_id, "event": "MEETING_MATERIAL_ADDED"})
    invite = list(dict.fromkeys([m["chair"], m["secretary"]] + (m.get("attendees") or [])))
    notify_many(db, cur, [x for x in invite if x != u["id"]], "meeting.materials",
                "Материалы к совещанию: %s" % m["title"],
                "%s · %s · %s" % (m["code"], item["name"], _fd(m["date"])), "Совещание", m["id"],
                dedupe_suffix="mat:%s" % item["id"])
    return m, msg("Материал прикреплён", "Участники оповещены · всего материалов: %d" % len(mats))

@reg("meeting.materials.remove")
def h_meeting_material_remove(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    req(p, "materialId")
    mats = mat_norm(m)
    keep = [x for x in mats if x.get("id") != p["materialId"]]
    if len(keep) == len(mats): raise RpcError("Материал не найден в списке совещания")
    m["materials"] = keep
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Материал откреплён от совещания",
             "Совещание", m["id"], {"code": m["code"], "materialId": p["materialId"],
                                    "event": "MEETING_MATERIAL_REMOVED"})
    return m, msg("Материал откреплён", "Осталось материалов: %d" % len(keep))

@reg("meeting.projects.set")
def h_meeting_projects_set(db, cur, u, p):
    """Регистрация связанных проектов совещания (§2.5)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    ids = _meet_projects_validate(db, cur, p.get("projects") or [], u)
    was = set(mprojects_of(m))
    m["projects"] = ids
    _meet_log(m, u["id"], "projects", note="Связанные проекты: %d" % len(ids))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Зарегистрированы связанные проекты",
             "Совещание", m["id"], {"code": m["code"], "projects": ids, "added": sorted(set(ids) - was),
                                    "event": "MEETING_PROJECTS"})
    return m, msg("Связанные проекты сохранены", "Проектов: %d" % len(ids))

@reg("meeting.reschedule")
def h_meeting_reschedule(db, cur, u, p):
    """Перенос совещания с основанием, историей и пересчётом напоминаний (§2.5, M12 §8.2)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    if run_of(m)["status"] == "Идёт":
        raise RpcError("Совещание проводится — завершите рассмотрение (MTG-08), затем переносите")
    req(p, "date", "reason")
    if m["status"] != "Запланировано":
        raise RpcError("Переносить можно только запланированное совещание")
    check_date(p["date"])
    reason = p["reason"].strip()[:500]
    if len(reason) < 3: raise RpcError("Укажите основание переноса (не менее 3 символов)")
    new_time = check_time(p.get("time") or m["time"])
    if (p["date"], new_time) == (m["date"], m["time"]):
        raise RpcError("Дата и время не изменились — перенос не требуется")
    was = {"date": m["date"], "time": m["time"]}
    m["date"], m["time"] = p["date"], new_time
    _meet_log(m, u["id"], "move", **{"from": was, "to": {"date": m["date"], "time": m["time"]}, "reason": reason})
    db.save_ent(cur, "meeting", m)
    invite = list(dict.fromkeys([m["chair"], m["secretary"]] + (m.get("attendees") or [])))
    offs = sorted({r["offset_min"] for r in reminders_of(db, cur, "meeting", m["id"])}) or DEFAULT_REMINDERS
    reminders_set(db, cur, "meeting", m, invite, offs, u["id"])
    notify_many(db, cur, [x for x in invite if x != u["id"]], "meeting.moved",
                "Совещание перенесено: %s" % m["title"],
                "%s · %s %s (было %s %s) · %s" % (m["code"], _fd(m["date"]), m["time"],
                                                  _fd(was["date"]), was["time"], reason),
                "Совещание", m["id"], dedupe_suffix="move:%s:%s" % (m["date"], m["time"]))
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Совещание перенесено",
             "Совещание", m["id"], {"code": m["code"], "from": was, "to": {"date": m["date"], "time": m["time"]},
                                    "reason": reason, "event": "MEETING_RESCHEDULED"})
    return m, msg("Совещание перенесено", "%s %s · участники оповещены, напоминания пересчитаны"
                  % (_fd(m["date"]), m["time"]))

@reg("meeting.cancel")
def h_meeting_cancel(db, cur, u, p):
    """Отмена совещания с основанием: статус, снятие напоминаний, оповещение (§2.5)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    if run_of(m)["status"] == "Идёт":
        raise RpcError("Совещание проводится — завершите рассмотрение (MTG-08), затем отменяйте")
    req(p, "reason")
    reason = p["reason"].strip()[:500]
    if len(reason) < 3: raise RpcError("Укажите основание отмены (не менее 3 символов)")
    if m["status"] == MEET_CANCELLED: raise RpcError("Совещание уже отменено")
    if m["status"] != "Запланировано":
        raise RpcError("Отменить можно только запланированное совещание")
    was = {"date": m["date"], "time": m["time"], "status": m["status"]}
    m["status"] = MEET_CANCELLED
    _meet_log(m, u["id"], "cancel", **{"from": was, "reason": reason})
    db.save_ent(cur, "meeting", m)
    cur.execute("DELETE FROM reminders WHERE owner_type='meeting' AND owner_id=%s", (m["id"],))
    invite = list(dict.fromkeys([m["chair"], m["secretary"]] + (m.get("attendees") or [])))
    notify_many(db, cur, [x for x in invite if x != u["id"]], "meeting.cancelled",
                "Совещание отменено: %s" % m["title"],
                "%s · %s %s · %s" % (m["code"], _fd(m["date"]), m["time"], reason),
                "Совещание", m["id"], dedupe_suffix="cancel")
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Совещание отменено",
             "Совещание", m["id"], {"code": m["code"], "date": m["date"], "reason": reason,
                                    "event": "MEETING_CANCELLED"})
    return m, msg("Совещание отменено", "Напоминания сняты, участники оповещены · основание в истории планирования")

@reg("meeting.restore")
def h_meeting_restore(db, cur, u, p):
    """Возобновление отменённого совещания (§2.5: изменение параметров и возврат в расписание)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    if m["status"] != MEET_CANCELLED: raise RpcError("Возобновить можно только отменённое совещание")
    reason = (p.get("reason") or "Возобновлено по решению председателя").strip()[:500]
    if p.get("date"):
        check_date(p["date"]); m["date"] = p["date"]
    if p.get("time"):
        m["time"] = check_time(p["time"])
    m["status"] = "Запланировано"
    _meet_log(m, u["id"], "restore", reason=reason, date=m["date"])
    db.save_ent(cur, "meeting", m)
    invite = list(dict.fromkeys([m["chair"], m["secretary"]] + (m.get("attendees") or [])))
    reminders_set(db, cur, "meeting", m, invite, DEFAULT_REMINDERS, u["id"])
    notify_many(db, cur, [x for x in invite if x != u["id"]], "meeting.moved",
                "Совещание возобновлено: %s" % m["title"],
                "%s · %s %s" % (m["code"], _fd(m["date"]), m["time"]), "Совещание", m["id"],
                dedupe_suffix="restore:%s" % m["date"])
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Совещание возобновлено",
             "Совещание", m["id"], {"code": m["code"], "date": m["date"], "reason": reason,
                                    "event": "MEETING_RESTORED"})
    return m, msg("Совещание возобновлено", "Напоминания восстановлены, участники оповещены")

@reg("meeting.series.update")
def h_meeting_series_update(db, cur, u, p):
    """Изменение расписания регулярного совещания (головная карточка серии)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    r = rec_of(m)
    if r["seriesId"] and not r["master"]:
        raise RpcError("Расписание изменяется в головной карточке серии %s" % r["seriesId"])
    rule = rec_validate(p.get("rule"), m["date"])
    if rule["freq"] == "none":
        r.update(rule); r["master"] = False
        m["recurrence"] = r
        _meet_log(m, u["id"], "series", note="Повторение отключено")
        db.save_ent(cur, "meeting", m)
        db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Повторение совещания отключено",
                 "Совещание", m["id"], {"code": m["code"], "event": "MEETING_SERIES_OFF"})
        return m, msg("Повторение отключено", "Созданные совещания серии сохранены")
    if not r["seriesId"]:
        r["seriesId"] = uid("ms"); m["seriesId"] = r["seriesId"]
    r.update(rule); r["master"] = True; r.setdefault("seriesN", 1)
    m["recurrence"] = r
    _meet_log(m, u["id"], "series", note="Расписание: " + rec_text(r))
    changed = []
    if p.get("applyToFuture"):
        for c in series_cards(db, cur, r["seriesId"]):
            if c["id"] == m["id"] or c["date"] <= m["date"] or c["status"] != "Запланировано": continue
            cr = rec_of(c); cr.update(rule); cr["master"] = False
            c["recurrence"] = cr
            c["time"] = m["time"]; c["chair"] = m["chair"]; c["secretary"] = m["secretary"]
            c["attendees"] = list(m.get("attendees") or [])
            _meet_log(c, u["id"], "series", note="Расписание серии изменено: " + rec_text(r))
            db.save_ent(cur, "meeting", c)
            changed.append(c["code"])
    db.save_ent(cur, "meeting", m)
    made = _series_generate(db, cur, m, by=u["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Изменено расписание регулярного совещания",
             "Совещание", m["id"], {"code": m["code"], "rule": rule, "created": len(made),
                                    "updated": changed, "event": "MEETING_SERIES_UPDATED"})
    return m, msg("Расписание сохранено", rec_text(r) + (" · создано карточек: %d" % len(made) if made else "")
                  + (" · обновлено будущих: %d" % len(changed) if changed else ""))

@reg("meeting.series.generate")
def h_meeting_series_generate(db, cur, u, p):
    """Создание очередных совещаний серии отдельными карточками (§2.5)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    r = rec_of(m)
    if not r["master"] or r["freq"] == "none":
        raise RpcError("Совещание не является головной карточкой регулярной серии")
    cnt = p.get("count")
    if cnt is not None and _ri(cnt) < 1: raise RpcError("Число создаваемых совещаний — не менее 1")
    made = _series_generate(db, cur, m, limit=cnt,
                            horizon=None if cnt is not None else D(MEET_SERIES_HORIZON), by=u["id"])
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Созданы очередные совещания серии",
             "Совещание", m["id"], {"code": m["code"], "count": len(made),
                                    "dates": [x["date"] for x in made], "event": "MEETING_SERIES_GENERATED"})
    return {"meeting": m, "created": [{"id": x["id"], "code": x["code"], "date": x["date"]} for x in made]}, \
        msg("Совещания серии созданы", "Новых карточек: %d · у каждой своя повестка и протокол" % len(made))

@reg("meeting.series.skip")
def h_meeting_series_skip(db, cur, u, p):
    """Пропуск даты серии: существующая карточка отменяется, будущая дата не создаётся (§2.5)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    r = rec_of(m)
    if not r["master"]: raise RpcError("Пропуск даты выполняется в головной карточке серии")
    req(p, "date", "reason")
    check_date(p["date"])
    reason = p["reason"].strip()[:500]
    if len(reason) < 3: raise RpcError("Укажите основание пропуска (не менее 3 символов)")
    if p["date"] <= m["date"]: raise RpcError("Пропустить можно только дату после головного совещания")
    cards = [c for c in series_cards(db, cur, r["seriesId"]) if c["date"] == p["date"] and c["id"] != m["id"]]
    skipped = [s for s in (r.get("skipped") or []) if isinstance(s, dict) and s.get("date") != p["date"]]
    skipped.append({"date": p["date"], "reason": reason, "ts": now_ms(), "by": u["id"]})
    r["skipped"] = skipped[-100:]
    m["recurrence"] = r
    _meet_log(m, u["id"], "skip", date=p["date"], reason=reason)
    db.save_ent(cur, "meeting", m)
    cancelled = []
    for c in cards:
        if c["status"] != "Запланировано": continue
        c["status"] = MEET_CANCELLED
        _meet_log(c, u["id"], "cancel", reason="Пропуск по расписанию: " + reason, date=c["date"])
        db.save_ent(cur, "meeting", c)
        cur.execute("DELETE FROM reminders WHERE owner_type='meeting' AND owner_id=%s", (c["id"],))
        inv = list(dict.fromkeys([c["chair"], c["secretary"]] + (c.get("attendees") or [])))
        notify_many(db, cur, [x for x in inv if x != u["id"]], "meeting.cancelled",
                    "Совещание отменено: %s" % c["title"],
                    "%s · %s · пропуск по расписанию: %s" % (c["code"], _fd(c["date"]), reason),
                    "Совещание", c["id"], dedupe_suffix="skip")
        cancelled.append(c["code"])
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Пропущена дата регулярного совещания",
             "Совещание", m["id"], {"code": m["code"], "date": p["date"], "reason": reason,
                                    "cancelled": cancelled, "event": "MEETING_SERIES_SKIP"})
    return m, msg("Дата серии пропущена", p["date"] + (" · отменено карточек: %d" % len(cancelled) if cancelled
                                                       else " · совещание на эту дату создаваться не будет"))

@reg("meeting.series.list")
def h_meeting_series_list(db, cur, u, p):
    """Состав серии: каждое проведённое мероприятие — самостоятельная карточка и протокол."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    r = rec_of(m)
    sid = r["seriesId"] or m.get("seriesId") or ""
    cards = series_cards(db, cur, sid)
    items = [{"id": c["id"], "code": c["code"], "date": c["date"], "time": c["time"], "status": c["status"],
              "n": rec_of(c)["seriesN"], "master": rec_of(c)["master"], "protocol": prot_of(c)["status"],
              "protocolVersion": prot_of(c)["version"], "decisions": len(c.get("decisions") or []),
              "agenda": len(c.get("agenda") or [])} for c in cards]
    return {"seriesId": sid, "rule": r, "text": rec_text(r), "items": items,
            "planned": len([x for x in items if x["status"] == "Запланировано"]),
            "held": len([x for x in items if x["status"] != "Запланировано" and x["status"] != MEET_CANCELLED]),
            "cancelled": len([x for x in items if x["status"] == MEET_CANCELLED])}, None
# ---------------- Реестр поручений и контроль исполнения (ТЗ M16 §2.11, §19.5–19.6) ----------------
# Поручение — задача M02 (единая система задач). Реестр является представлением задач типа
# «поручение» с производным статусом, синхронизированным со статусом задачи, и отдельным
# контролем принятия результата руководителем: технически закрытая задача не означает,
# что решение совещания исполнено и принято.

# MTG-13 §16.4: десять состояний поручения. Просрочка — вычисляемый признак, а не статус.
DIRECTIVE_STATUSES = ["Черновик", "Назначено", "Принято исполнителем", "В работе", "На проверке",
                      "Возвращено на доработку", "Исполнено", "Закрыто", "Приостановлено", "Отменено"]
DIRECTIVE_ACCEPT = ("Принято", "На доработку")
DIRECTIVE_VERDICTS = ("Принято", "На доработку", "Отклонено")     # §17.4: принимает / возвращает / отклоняет
DIR_DONE_ST = ("Исполнено", "Закрыто")                           # исполнение состоялось
DIR_IDLE_ST = ("Черновик", "Назначено", "Принято исполнителем")   # работа не начата
DIR_FIN_ST = ("Исполнено", "Закрыто", "Отменено")                 # проверки контроля не выполняются
# Совместимость с наименованиями реестра до v1.18.0 (§2.11 → §16.4): фильтры принимают прежние имена
DIR_ST_ALIAS = {"Не начато": "Назначено", "Ожидает информации": "В работе",
                "Ожидает подтверждения": "Исполнено", "Выполнено": "Исполнено"}
DIR_VIEWS = [("all", "Все поручения"), ("mine", "Мои поручения"), ("dept", "Поручения подразделения"),
             ("overdue", "Просроченные"), ("review", "Ожидающие проверки"),
             ("returned", "Возвращённые"), ("closed", "Закрытые"), ("active", "В исполнении")]

def dir_of(t):
    """Реквизиты поручения из карточки задачи (для записей прежних версий — значения по умолчанию)."""
    d = {"source": "", "criteria": "", "coassignees": [], "postedAt": None, "postedBy": None,
         "postedDate": None, "meetingId": None, "meetingCode": "", "decisionId": None, "decisionN": None,
         "agendaN": None, "protocolV": None, "protocolDoc": None, "dueHistory": [], "acceptance": None,
         "docs": [], "factDate": None, "comment": "", "controller": None, "stateAt": None,
         # MTG-14 §17.1–17.4: карточка поручения, фиксация исполнения и подтверждение
         "expected": "", "checker": None, "requireDocs": False, "separate": True,
         "taken": None, "plan": [], "worklog": [], "comments": [], "obstacle": None,
         "obstacleLog": [], "submissions": [], "reviews": [], "reschedule": [],
         "originalDue": None, "closed": None, "rejected": None, "paused": None}
    d.update(t.get("directive") or {})
    for k in ("coassignees", "dueHistory", "docs", "plan", "worklog", "comments",
              "obstacleLog", "submissions", "reviews", "reschedule"):
        if not isinstance(d.get(k), list): d[k] = []
    if not d.get("originalDue"): d["originalDue"] = t.get("end") or None
    return d

def directive_overdue(t):
    """Просрочка вычисляется автоматически (ТЗ §19.6): срок прошёл, работа не завершена."""
    return bool(t.get("end")) and t["end"] < dISO(today()) and t["status"] not in DONE_ST + ["Отменена"]

def directive_status(t):
    """Состояние поручения §16.4 — производное от статуса задачи M02 (правка №1: без параллельного
    workflow) и отметок исполнителя/проверяющего. Просрочка в статус не выносится (§16.4)."""
    dr = dir_of(t)
    st = t["status"]
    if st == "Отменена": return "Отменено"
    if st == "Закрыта": return "Закрыто" if dr.get("closed") else "Исполнено"
    if st == "Принята": return "Исполнено"
    if st == "На проверке": return "На проверке"
    if st == "Возвращена на доработку": return "Возвращено на доработку"
    if st == "Приостановлена": return "Приостановлено"
    if st in ("В работе", "Заблокирована"): return "В работе"
    if dr.get("taken"): return "Принято исполнителем"
    if st == "Черновик" or not t.get("assignee"): return "Черновик"
    return "Назначено"

def directive_row(db, cur, t):
    """Строка реестра поручений со всеми полями ТЗ §2.11."""
    dr = dir_of(t)
    m = db.get_ent(cur, "meeting", dr.get("meetingId")) if dr.get("meetingId") else None
    dec = next((x for x in (m.get("decisions") or []) if x["id"] == dr.get("decisionId")), None) if m else None
    pr = prot_of(m) if m else {}
    return {"id": t["id"], "code": t["code"], "meetingId": dr.get("meetingId"),
            "meetingCode": (m or {}).get("code") or dr.get("meetingCode") or "",
            "meetingTitle": (m or {}).get("title", ""), "meetingDate": (m or {}).get("date"),
            "protocolV": dr.get("protocolV") or pr.get("version"), "protocolStatus": pr.get("status"),
            "decisionN": dr.get("decisionN"), "decisionText": (dec or {}).get("text", ""),
            "agendaN": dr.get("agendaN"), "title": t["title"], "projectId": t["projectId"],
            "assignee": t["assignee"], "coassignees": dr["coassignees"], "postedDate": dr.get("postedDate"),
            "postedBy": dr.get("postedBy"), "due": t["end"], "status": directive_status(t),
            "taskStatus": t["status"], "progress": 100 if t["status"] in DONE_ST else t["progress"],
            "factDate": dr.get("factDate"), "result": t.get("result", ""), "comment": dr.get("comment", ""),
            "criteria": dr.get("criteria", ""), "source": dr.get("source", ""), "priority": t["priority"],
            "docs": dr["docs"], "dueHistory": dr["dueHistory"], "acceptance": dr.get("acceptance"),
            "controller": dr.get("controller"), "stateAt": directive_state_ts(t),
            "checker": dr.get("checker"), "expected": dr.get("expected", ""),
            "requireDocs": bool(dr.get("requireDocs")), "separate": bool(dr.get("separate", True)),
            "taken": dr.get("taken"), "obstacle": dr.get("obstacle"), "paused": dr.get("paused"),
            "plan": dr["plan"], "worklog": dr["worklog"], "comments": dr["comments"],
            "submissions": dr["submissions"], "reviews": dr["reviews"], "reschedule": dr["reschedule"],
            "originalDue": dr.get("originalDue"), "closed": dr.get("closed"), "rejected": dr.get("rejected"),
            "author": dr.get("postedBy") or t.get("createdBy"), "protocolDoc": dr.get("protocolDoc"),
            "overdue": directive_overdue(t),
            "accepted": (dr.get("acceptance") or {}).get("verdict") == "Принято",
            "assigneeDept": _user_dept(db, cur, t.get("assignee")),
            "pendingReschedule": sum(1 for x in dr["reschedule"] if x.get("state") == "На рассмотрении"),
            "planDone": sum(1 for x in dr["plan"] if x.get("done")), "planTotal": len(dr["plan"]),
            "idleDays": int((now_ms() - directive_state_ts(t)) / (DAY * 1000)),
            "overdueDays": diffD(dISO(today()), t["end"]) if directive_overdue(t) and t.get("end") else 0}

def _user_dept(db, cur, uid_):
    """Подразделение пользователя — для фильтра «поручения подразделения» (§16.3)."""
    if not uid_: return ""
    return next((x.get("department", "") for x in db.users_public(cur) if x["id"] == uid_), "")

def _directive_req(db, cur, u, p, op="edit"):
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    guard(db, cur, u, "tasks", op, t)
    return t

def _directive_notify(db, cur, t, dr, type_, title, body, extra=()):
    """Состав получателей определяется настройкой контроля поручений (ТЗ §2.11.1)."""
    rec = directive_recipients(db, cur, t, dr) + list(extra)
    for uid_ in dict.fromkeys([x for x in rec if x]):
        notify(db, cur, uid_, type_, title, body, "Поручение", t["id"],
               dedupe="%s:%s:%s:%s" % (type_, uid_, t["id"], now_ms()))

@reg("directive.list")
def h_directive_list(db, cur, u, p):
    """Реестр поручений MTG-13 (§16.2–16.3): представления-фильтры и отбор по совещанию, проекту,
    ответственному, проверяющему, сроку, дате постановки и состоянию."""
    guard(db, cur, u, "meetings", "view")
    rows = [directive_row(db, cur, t) for t in db.directives(cur) if object_visible(db, cur, u, "task", t) and (not t.get("meetingId") or meeting_visible(db, cur, u, db.get_ent(cur, "meeting", t["meetingId"]) or {}))]
    f = p or {}
    view = f.get("view") or "all"
    if view not in dict(DIR_VIEWS): raise RpcError("Неизвестное представление реестра: %s" % view, "Реестр поручений")
    dept = f.get("dept") or _user_dept(db, cur, u["id"])
    if view == "mine" or f.get("mine"):
        rows = [r for r in rows if u["id"] in [r["assignee"], r["checker"], r["controller"]] + r["coassignees"]]
    if view == "dept" or f.get("dept"):
        rows = [r for r in rows if r["assigneeDept"] and r["assigneeDept"] == dept]
    if view == "overdue" or f.get("overdue"): rows = [r for r in rows if r["overdueDays"] > 0]
    if view == "review" or f.get("review"):
        rows = [r for r in rows if r["status"] == "На проверке" or (r["status"] == "Исполнено" and not r["accepted"])]
    if view == "returned" or f.get("returned"): rows = [r for r in rows if r["status"] == "Возвращено на доработку"]
    if view == "closed" or f.get("closed"): rows = [r for r in rows if r["status"] in ("Закрыто", "Исполнено")]
    if view == "active": rows = [r for r in rows if r["status"] not in DIR_FIN_ST]
    if f.get("meetingId"): rows = [r for r in rows if r["meetingId"] == f["meetingId"]]
    if f.get("projectId"): rows = [r for r in rows if r["projectId"] == f["projectId"]]
    if f.get("assignee"): rows = [r for r in rows if r["assignee"] == f["assignee"] or f["assignee"] in r["coassignees"]]
    if f.get("checker"): rows = [r for r in rows if r["checker"] == f["checker"] or r["controller"] == f["checker"]]
    if f.get("priority"): rows = [r for r in rows if r["priority"] == f["priority"]]
    if f.get("status"):
        want = f["status"]
        if want == "Просрочено": rows = [r for r in rows if r["overdueDays"] > 0]   # просрочка — признак, не статус
        else:
            want = DIR_ST_ALIAS.get(want, want)
            if want not in DIRECTIVE_STATUSES: raise RpcError("Неизвестное состояние поручения: %s" % f["status"], "Реестр поручений")
            rows = [r for r in rows if r["status"] == want]
    if f.get("from"): rows = [r for r in rows if (r["due"] or "") >= f["from"]]
    if f.get("to"): rows = [r for r in rows if (r["due"] or "") <= f["to"]]
    if f.get("postedFrom"): rows = [r for r in rows if (r["postedDate"] or "") >= f["postedFrom"]]
    if f.get("postedTo"): rows = [r for r in rows if (r["postedDate"] or "") <= f["postedTo"]]
    if f.get("q"):
        q = f["q"].lower()
        rows = [r for r in rows if q in (r["title"] + " " + r["decisionText"] + " " + r["code"]).lower()]
    return {"rows": rows, "total": len(rows), "view": view, "dept": dept,
            "views": [{"id": k, "name": v} for k, v in DIR_VIEWS],
            "statuses": list(DIRECTIVE_STATUSES),
            "byStatus": {s: sum(1 for r in rows if r["status"] == s) for s in DIRECTIVE_STATUSES}}, None

@reg("directive.update")
def h_directive_update(db, cur, u, p):
    """Карточка поручения: соисполнители, критерии, комментарий, результат, дата фактического исполнения."""
    t = _directive_req(db, cur, u, p)
    dr = dir_of(t)
    touched = False
    if "assignee" in p:
        aid = p["assignee"] or None
        if aid:
            cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (aid,))
            if not cur.fetchone(): raise RpcError("Исполнитель не найден или заблокирован: %s" % aid, "Поручение")
            dr["coassignees"] = [c for c in dr["coassignees"] if c != aid]
        if aid != t.get("assignee"): touched = True
        t["assignee"] = aid          # снятие исполнителя выявляется контролем §2.11.1
    if "due" in p:
        nd = p["due"] or None
        if nd:
            check_date(nd, "дата срока поручения")
            if t.get("end") and nd != t["end"]:
                raise RpcError("Изменение установленного срока выполняется продлением с основанием (directive.extend)",
                               "Поручение")
            if not t.get("end"):
                dr["dueHistory"].append({"ts": now_ms(), "by": u["id"], "from": None, "to": nd,
                                         "reason": "Установлен срок исполнения поручения"})
        elif t.get("end"):
            dr["dueHistory"].append({"ts": now_ms(), "by": u["id"], "from": t["end"], "to": None,
                                     "reason": "Срок исполнения снят — поручение подлежит контролю §2.11.1"})
        if (nd or "") != (t.get("end") or ""): touched = True
        t["end"] = nd or ""            # снятый срок хранится пустым значением (NOT NULL в схеме)
        if nd and (t.get("start") or "") > nd: t["start"] = nd
    if "controller" in p:
        cid = p["controller"] or None
        if cid:
            cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (cid,))
            if not cur.fetchone(): raise RpcError("Контролирующее лицо не найдено: %s" % cid, "Поручение")
        dr["controller"] = cid
    if "coassignees" in p:
        co = []
        for uid_ in (p.get("coassignees") or [])[:10]:
            if uid_ == t["assignee"] or uid_ in co: continue
            cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (uid_,))
            if not cur.fetchone(): raise RpcError("Соисполнитель не найден: %s" % uid_, "Поручение")
            co.append(uid_)
        dr["coassignees"] = co
    if "criteria" in p: dr["criteria"] = (p["criteria"] or "")[:2000]
    if "expected" in p: dr["expected"] = (p["expected"] or "")[:2000]      # §17.1 ожидаемый результат
    if "requireDocs" in p: dr["requireDocs"] = bool(p["requireDocs"])      # §17.4 обязательность материалов
    if "separate" in p: dr["separate"] = bool(p["separate"])               # §17.4 разделение полномочий
    if "checker" in p:                                                     # §17.1 проверяющий
        vid = p["checker"] or None
        if vid:
            cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (vid,))
            if not cur.fetchone(): raise RpcError("Проверяющий не найден или заблокирован: %s" % vid, "Поручение")
            if dr.get("separate", True) and vid == (dr.get("postedBy") or t.get("createdBy")):
                raise RpcError("Автор поручения не может быть проверяющим при разделении полномочий (§17.4)", "Поручение")
        dr["checker"] = vid
    if "priority" in p:
        if p["priority"] not in DIRECTIVE_PRIORITIES:
            raise RpcError("Недопустимый приоритет: %s" % p["priority"], "Поручение")
        if p["priority"] != t.get("priority"): touched = True
        t["priority"] = p["priority"]
    if "comment" in p: dr["comment"] = (p["comment"] or "")[:2000]
    if "result" in p: t["result"] = (p["result"] or "")[:4000]
    if "factDate" in p:
        fd = p["factDate"] or None
        if fd:
            check_date(fd, "дата фактического исполнения")
            if fd > dISO(today()): raise RpcError("Дата фактического исполнения не может быть в будущем", "Поручение")
        dr["factDate"] = fd
    if "progress" in p:
        v = api_int(p,"progress",lo=0,hi=100,label="Процент выполнения")
        if not 0 <= v <= 100: raise RpcError("Процент выполнения: 0…100", "Поручение")
        if v != t["progress"]: touched = True
        t["progress"] = v
    if touched or any(k in p for k in ("result", "factDate")): dr["stateAt"] = now_ms()
    t["directive"] = dr
    db.save_ent(cur, "task", t)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Карточка поручения изменена", "Поручение", t["id"],
             {"code": t["code"], "status": directive_status(t), "event": "MEETING_DIRECTIVE_UPDATED"})
    return directive_row(db, cur, t), msg("Поручение обновлено", "Реестр M16 и карточка задачи M02 синхронизированы")

@reg("directive.extend")
def h_directive_extend(db, cur, u, p):
    """Продление срока: фиксируется в истории с инициатором и основанием (ТЗ §19.6)."""
    t = _directive_req(db, cur, u, p)
    dr = dir_of(t)
    m = _dir_meeting(db, cur, dr)
    if not (u["role"] in ("admin", "head") or (m and u["id"] == m.get("chair")) or u["id"] == _dir_author(t, dr)):
        raise RpcError("Изменение срока требует разрешения руководителя: исполнитель направляет запрос переноса "
                       "(directive.reschedule.request, §17.3)", "403 · Недостаточно прав", 403, "FORBIDDEN")
    req(p, "due", "reason"); check_date(p["due"], "дата нового срока")
    reason = (p["reason"] or "").strip()
    if not reason: raise RpcError("Основание продления обязательно", "Поручение")
    if p["due"] <= t["end"]: raise RpcError("Новый срок должен быть позже текущего (%s)" % _fd(t["end"]), "Поручение")
    if t["status"] in DONE_ST + ["Отменена"]: raise RpcError("Срок завершённого поручения не продлевается", "Поручение")
    old = t["end"]
    dr["dueHistory"].append({"ts": now_ms(), "by": u["id"], "from": old, "to": p["due"], "reason": reason[:1000]})
    t["end"] = p["due"]; t["directive"] = dr
    db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, "directive.extended", "Срок поручения продлён: %s" % t["title"],
                      "%s · %s → %s · %s" % (t["code"], _fd(old), _fd(p["due"]), reason[:150]))
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Срок поручения продлён", "Поручение", t["id"],
             {"code": t["code"], "from": old, "to": p["due"], "reason": reason[:300], "event": "MEETING_DIRECTIVE_EXTENDED"})
    return directive_row(db, cur, t), msg("Срок продлён до %s" % _fd(p["due"]), "Продление зафиксировано в истории с основанием")

@reg("directive.accept")
def h_directive_accept(db, cur, u, p):
    """Приёмка результата руководителем (§2.11 / §17.4): принятие результата и закрытие поручения.
    Вызов сохранён для совместимости; раздельные действия проверяющего — directive.review и directive.close."""
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    guard(db, cur, u, "meetings", "approve", t)
    dr = dir_of(t); m = _dir_meeting(db, cur, dr)
    mguard(db, cur, u, "control", m)
    _dir_separation(db, cur, u, t, dr)
    verdict = p.get("verdict")
    if verdict not in DIRECTIVE_ACCEPT: raise RpcError("Укажите результат приёмки: Принято или На доработку", "Поручение")
    comment = (p.get("comment") or "").strip()[:2000]
    if verdict == "На доработку" and not comment:
        raise RpcError("Возврат на доработку требует комментария", "Поручение")
    if t["status"] == "На проверке":
        tone, title, sub = _dir_apply_review(db, cur, u, t, dr, verdict, comment)
        dr = dir_of(t)
    elif verdict == "Принято" and t["status"] in DONE_ST:
        rec = {"ts": now_ms(), "by": u["id"], "verdict": verdict, "comment": comment}
        dr["reviews"].append(rec); dr["acceptance"] = dict(rec)
        if not dr.get("factDate"): dr["factDate"] = dISO(today())
        _dir_touch(t, dr); db.save_ent(cur, "task", t)
        tone, sub = "ok", "%s · результат принят руководителем" % t["code"]
    else:
        raise RpcError("Принять можно поручение, переданное на проверку (статус задачи «%s»)" % t["status"], "Поручение")
    if verdict == "Принято" and p.get("close", True):
        return _dir_close(db, cur, u, t, dir_of(t), comment)
    return directive_row(db, cur, t), msg("Результат поручения: " + verdict, sub, tone)

@reg("directive.attach")
def h_directive_attach(db, cur, u, p):
    """Документы, подтверждающие выполнение поручения (связь с M09, без копирования данных)."""
    t = _directive_req(db, cur, u, p)
    dr = dir_of(t)
    d = get_req(db, cur, "doc", p["docId"]); guard(db, cur, u, "docs", "view", d)
    if any(x["docId"] == d["id"] for x in dr["docs"]): raise RpcError("Документ уже приложен к поручению", "Поручение")
    if len(dr["docs"]) >= 20: raise RpcError("Не более 20 подтверждающих документов", "Поручение")
    v = max([x["v"] for x in (d.get("versions") or [])] or [0])
    dr["docs"].append({"docId": d["id"], "code": d["code"], "title": d["title"], "v": v, "ts": now_ms(), "by": u["id"]})
    t["directive"] = dr
    db.save_ent(cur, "task", t)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "К поручению приложен подтверждающий документ", "Поручение", t["id"],
             {"code": t["code"], "doc": d["code"], "event": "MEETING_DIRECTIVE_DOC_ATTACHED"})
    return directive_row(db, cur, t), msg("Документ приложен", d["code"] + " · " + d["title"])

@reg("directive.detach")
def h_directive_detach(db, cur, u, p):
    t = _directive_req(db, cur, u, p)
    dr = dir_of(t)
    n = len(dr["docs"])
    dr["docs"] = [x for x in dr["docs"] if x["docId"] != p.get("docId")]
    if len(dr["docs"]) == n: raise RpcError("Документ не найден среди приложенных", "Поручение")
    t["directive"] = dr
    db.save_ent(cur, "task", t)
    db.audit(cur, "AUDIT", "warning", u["id"], "meetings", "Подтверждающий документ откреплён от поручения", "Поручение", t["id"],
             {"code": t["code"], "doc": p.get("docId")})
    return directive_row(db, cur, t), msg("Документ откреплён", "Сам документ остался в M09")
# ---------------- MTG-14 §17: карточка поручения, фиксация исполнения и подтверждение ----------------
# Поручение остаётся задачей M02 (правка №1 ТЗ): параллельный workflow не создаётся, состояния
# §16.4 выводятся из статуса задачи и отметок исполнителя/проверяющего. Все реквизиты карточки
# хранятся в поле directive задачи — единый владелец данных не нарушается.

DIR_TABS = [("main", "Основные сведения"), ("exec", "Исполнение"), ("results", "Результаты"),
            ("docs", "Документы"), ("review", "Проверка"), ("history", "История")]
DIR_WORK_ST = ("Новая", "Запланирована", "Готова к выполнению", "В работе", "Заблокирована",
               "Возвращена на доработку", "Приостановлена")

def _dir_meeting(db, cur, dr):
    return db.get_ent(cur, "meeting", dr.get("meetingId")) if dr.get("meetingId") else None

def _dir_author(t, dr):
    """Автор поручения — постановщик из решения совещания (§17.4: разделение полномочий)."""
    return dr.get("postedBy") or t.get("createdBy")

def _dir_is_exec(t, dr, u):
    return u["id"] == t.get("assignee") or u["id"] in (dr.get("coassignees") or [])

def _dir_checkers(t, dr, m):
    """Круг проверяющих: назначенный проверяющий, контролирующее лицо, председатель совещания."""
    return [x for x in (dr.get("checker"), dr.get("controller"), (m or {}).get("chair")) if x]

def _dir_separation(db, cur, u, t, dr):
    if dr.get("separate", True) and u["id"] == _dir_author(t, dr):
        raise RpcError("Автор поручения не может быть независимым проверяющим: для поручения требуется "
                       "разделение полномочий (§17.4)", "403 · Недостаточно прав", 403, "FORBIDDEN")

def _dir_exec_req(db, cur, u, p, need_open=True):
    """Действия исполнителя §17.3: исполнитель, соисполнитель либо контролирующее лицо."""
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    dr = dir_of(t); m = _dir_meeting(db, cur, dr)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    if not (_dir_is_exec(t, dr, u) or u["role"] in ("admin", "head")):
        raise RpcError("Фиксация исполнения доступна исполнителю или соисполнителю поручения (§17.3)",
                       "403 · Недостаточно прав", 403, "FORBIDDEN")
    if need_open and t["status"] in DONE_ST + ["Отменена"]:
        raise RpcError("Поручение завершено или отменено — фиксация исполнения недоступна", "Поручение")
    return t, dr, m

def _dir_review_req(db, cur, u, p):
    """Подтверждение исполнения §17.4: проверяющий, контролирующее лицо, председатель, руководитель."""
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    dr = dir_of(t); m = _dir_meeting(db, cur, dr)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "control", m)
    if not (u["id"] in _dir_checkers(t, dr, m) or u["role"] in ("admin", "head")):
        raise RpcError("Проверку выполняет проверяющий, контролирующее лицо, председатель совещания "
                       "или руководитель подразделения (§17.4)", "403 · Недостаточно прав", 403, "FORBIDDEN")
    _dir_separation(db, cur, u, t, dr)
    return t, dr, m

def _dir_touch(t, dr):
    dr["stateAt"] = now_ms()
    t["directive"] = dr

def _dir_log(db, cur, u, t, dr, action, details, cat="AUDIT", level="info", event=None):
    d = dict(details); d["code"] = t["code"]
    if event: d["event"] = event
    db.audit(cur, cat, level, u["id"], "meetings", action, "Поручение", t["id"], d)

@reg("directive.card")
def h_directive_card(db, cur, u, p):
    """Карточка поручения MTG-14 (§17.1–17.2): шесть вкладок и полный состав реквизитов."""
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    dr = dir_of(t); m = _dir_meeting(db, cur, dr)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    row = directive_row(db, cur, t)
    acc = dr.get("acceptance") or {}
    is_exec = _dir_is_exec(t, dr, u)
    try: ctrl = mcan(db, cur, u, "control", m)
    except Exception: ctrl = False
    can_exec = is_exec or u["role"] in ("admin", "head")
    can_review = (u["id"] in _dir_checkers(t, dr, m) or u["role"] in ("admin", "head")) and ctrl and \
                 not (dr.get("separate", True) and u["id"] == _dir_author(t, dr))
    can_decide = u["role"] in ("admin", "head") or (m and u["id"] == m.get("chair"))
    opened = t["status"] not in DONE_ST + ["Отменена"]
    hist = []
    if dr.get("postedAt") or dr.get("postedDate"):
        hist.append({"ts": dr.get("postedAt") or 0, "kind": "posted", "by": dr.get("postedBy"),
                     "title": "Поручение поставлено по решению совещания",
                     "text": "%s · решение №%s" % (dr.get("meetingCode") or "", dr.get("decisionN") or "—")})
    if dr.get("taken"):
        hist.append({"ts": dr["taken"].get("ts") or 0, "kind": "taken", "by": dr["taken"].get("by"),
                     "title": "Поручение принято исполнителем", "text": ""})
    for x in dr["plan"]:
        hist.append({"ts": x.get("ts") or 0, "kind": "plan", "by": x.get("by"),
                     "title": "План выполнения: " + x.get("title", ""), "text": _fd(x.get("due")) or ""})
    for x in dr["worklog"]:
        hist.append({"ts": x.get("ts") or 0, "kind": "work", "by": x.get("by"),
                     "title": "Ход работ", "text": x.get("text", "")})
    for x in dr["comments"]:
        hist.append({"ts": x.get("ts") or 0, "kind": "comment", "by": x.get("by"),
                     "title": "Комментарий", "text": x.get("text", "")})
    for x in dr["submissions"]:
        hist.append({"ts": x.get("ts") or 0, "kind": "submit", "by": x.get("by"),
                     "title": "Направлено на проверку", "text": x.get("result", "")})
    for x in dr["reviews"]:
        hist.append({"ts": x.get("ts") or 0, "kind": "review", "by": x.get("by"),
                     "title": "Проверка результата: " + x.get("verdict", ""), "text": x.get("comment", "")})
    for x in dr["reschedule"]:
        hist.append({"ts": x.get("ts") or 0, "kind": "resched", "by": x.get("by"),
                     "title": "Запрос переноса срока: %s → %s" % (_fd(x.get("from")), _fd(x.get("to"))),
                     "text": x.get("reason", "")})
        if x.get("decidedAt"):
            hist.append({"ts": x["decidedAt"], "kind": "resched", "by": x.get("decidedBy"),
                         "title": "Перенос срока: " + x.get("state", ""), "text": x.get("decisionComment", "")})
    for x in dr["dueHistory"]:
        hist.append({"ts": x.get("ts") or 0, "kind": "due", "by": x.get("by"),
                     "title": "Срок изменён: %s → %s" % (_fd(x.get("from")), _fd(x.get("to"))),
                     "text": x.get("reason", "")})
    for x in dr["obstacleLog"]:
        hist.append({"ts": x.get("ts") or 0, "kind": "obstacle", "by": x.get("by"),
                     "title": "Препятствие снято" if x.get("cleared") else "Сообщено о препятствии",
                     "text": x.get("text", "")})
    if dr.get("closed"):
        hist.append({"ts": dr["closed"].get("ts") or 0, "kind": "closed", "by": dr["closed"].get("by"),
                     "title": "Поручение закрыто", "text": dr["closed"].get("comment", "")})
    hist.sort(key=lambda x: x["ts"], reverse=True)
    return {"id": t["id"], "code": t["code"], "status": row["status"], "row": row,
            "tabs": [{"id": k, "name": v} for k, v in DIR_TABS],
            "main": {"id": t["id"], "code": t["code"], "title": t["title"], "decisionId": dr.get("decisionId"),
                     "decisionN": dr.get("decisionN"), "decisionText": row["decisionText"],
                     "meetingId": dr.get("meetingId"), "meetingCode": row["meetingCode"],
                     "protocolV": row["protocolV"], "protocolDoc": dr.get("protocolDoc"),
                     "postedDate": dr.get("postedDate"), "postedBy": dr.get("postedBy"),
                     "due": t["end"], "originalDue": dr.get("originalDue"), "assignee": t["assignee"],
                     "coassignees": dr["coassignees"], "checker": dr.get("checker"),
                     "controller": dr.get("controller"), "priority": t["priority"],
                     "priorities": list(DIRECTIVE_PRIORITIES), "criteria": dr.get("criteria", ""),
                     "expected": dr.get("expected", ""), "status": row["status"], "taskStatus": t["status"],
                     "comment": dr.get("comment", ""), "requireDocs": bool(dr.get("requireDocs")),
                     "separate": bool(dr.get("separate", True)), "projectId": t["projectId"]},
            "exec": {"taken": dr.get("taken"), "plan": dr["plan"], "worklog": dr["worklog"],
                     "comments": dr["comments"], "obstacle": dr.get("obstacle"),
                     "progress": row["progress"], "reschedule": dr["reschedule"],
                     "paused": dr.get("paused"), "canExec": can_exec and opened},
            "results": {"result": t.get("result", ""), "factDate": dr.get("factDate"),
                        "expected": dr.get("expected", ""), "criteria": dr.get("criteria", ""),
                        "submissions": dr["submissions"], "docs": dr["docs"],
                        "requireDocs": bool(dr.get("requireDocs")), "overdue": row["overdue"],
                        "overdueDays": row["overdueDays"]},
            "docs": {"items": dr["docs"], "required": bool(dr.get("requireDocs")),
                     "canAttach": can_exec and opened, "limit": 20},
            "review": {"checker": dr.get("checker"), "checkers": _dir_checkers(t, dr, m),
                       "separate": bool(dr.get("separate", True)), "author": _dir_author(t, dr),
                       "acceptance": dr.get("acceptance"), "reviews": dr["reviews"],
                       "rejected": dr.get("rejected"), "closed": dr.get("closed"),
                       "canReview": bool(can_review) and t["status"] == "На проверке",
                       "canClose": bool(can_review) and t["status"] in DONE_ST and not dr.get("closed"),
                       "verdicts": list(DIRECTIVE_VERDICTS)},
            "history": {"items": hist, "dueHistory": dr["dueHistory"], "originalDue": dr.get("originalDue"),
                        "stateAt": row["stateAt"], "idleDays": row["idleDays"]},
            "rights": {"exec": bool(can_exec and opened), "review": bool(can_review),
                       "decide": bool(can_decide), "edit": mcan(db, cur, u, "editCard", m),
                       "isExec": is_exec, "control": bool(ctrl)}}, None

@reg("directive.take")
def h_directive_take(db, cur, u, p):
    """§17.3: исполнителя принимает поручение — состояние «Принято исполнителем» (§16.4)."""
    t, dr, m = _dir_exec_req(db, cur, u, p)
    if not _dir_is_exec(t, dr, u):
        raise RpcError("Принять поручение может только исполнитель или соисполнитель (§17.3)",
                       "403 · Недостаточно прав", 403, "FORBIDDEN")
    if not t.get("assignee"): raise RpcError("Поручение не назначено: исполнитель не определён", "Поручение")
    if dr.get("taken"): raise RpcError("Поручение уже принято исполнителем", "Поручение")
    if t["status"] == "Черновик": raise RpcError("Черновик поручения не может быть принят: требуется постановка", "Поручение")
    dr["taken"] = {"by": u["id"], "ts": now_ms()}
    if t["status"] in ("Новая", "Запланирована"): apply_task_status(t, "Готова к выполнению")
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, "directive.taken", "Поручение принято исполнителем: %s" % t["title"],
                      "%s · %s" % (t["code"], _uname(db, cur, u["id"])), extra=[_dir_author(t, dr)])
    _dir_log(db, cur, u, t, dr, "Поручение принято исполнителем", {"assignee": t["assignee"]},
             event="MEETING_DIRECTIVE_TAKEN")
    return directive_row(db, cur, t), msg("Поручение принято", "Состояние: Принято исполнителем (§16.4)")

@reg("directive.plan")
def h_directive_plan(db, cur, u, p):
    """§17.3: план выполнения поручения — перечень шагов со сроками и отметкой выполнения."""
    t, dr, m = _dir_exec_req(db, cur, u, p)
    steps = p.get("steps")
    if not isinstance(steps, list): raise RpcError("План выполнения передаётся списком шагов", "Поручение")
    if len(steps) > 20: raise RpcError("Не более 20 шагов плана выполнения", "Поручение")
    old = {x["id"]: x for x in dr["plan"]}
    out = []
    for i, x in enumerate(steps):
        if not isinstance(x, dict): raise RpcError("Шаг плана должен быть объектом", "Поручение")
        title = (x.get("title") or "").strip()[:200]
        if not title: raise RpcError("Шаг плана №%d: не указана формулировка" % (i + 1), "Поручение")
        due = x.get("due") or None
        if due: check_date(due, "дата шага плана")
        sid = x.get("id") or "ps%d" % (i + 1)
        prev = old.get(sid) or {}
        out.append({"id": sid, "title": title, "due": due, "done": bool(x.get("done")),
                    "ts": prev.get("ts") or now_ms(), "by": prev.get("by") or u["id"]})
    dr["plan"] = out
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _dir_log(db, cur, u, t, dr, "План выполнения поручения изменён",
             {"steps": len(out), "done": sum(1 for x in out if x["done"])}, event="MEETING_DIRECTIVE_PLAN")
    return directive_row(db, cur, t), msg("План выполнения сохранён", "Шагов: %d" % len(out))

@reg("directive.worklog")
def h_directive_worklog(db, cur, u, p):
    """§17.3: сообщение о ходе работ с необязательным процентом выполнения."""
    t, dr, m = _dir_exec_req(db, cur, u, p)
    req(p, "text")
    text = (p["text"] or "").strip()[:2000]
    if not text: raise RpcError("Сообщение о ходе работ не может быть пустым", "Поручение")
    prog = None
    if p.get("progress") is not None:
        prog = api_int(p,"progress",lo=0,hi=100,label="Процент выполнения")
        if not 0 <= prog <= 100: raise RpcError("Процент выполнения: 0…100", "Поручение")
        t["progress"] = prog
    if t["status"] in ("Новая", "Запланирована", "Готова к выполнению"): apply_task_status(t, "В работе")
    dr["worklog"].append({"ts": now_ms(), "by": u["id"], "text": text, "progress": prog})
    dr["worklog"] = dr["worklog"][-500:]
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _dir_log(db, cur, u, t, dr, "Ход работ по поручению", {"text": text[:300], "progress": prog},
             cat="BUSINESS", event="MEETING_DIRECTIVE_PROGRESS")
    return directive_row(db, cur, t), msg("Ход работ зафиксирован", text[:120])

@reg("directive.comment")
def h_directive_comment(db, cur, u, p):
    """§17.3: комментарий к поручению (обсуждение исполнения)."""
    t, dr, m = _dir_exec_req(db, cur, u, p, need_open=False)
    req(p, "text")
    text = (p["text"] or "").strip()[:2000]
    if not text: raise RpcError("Комментарий не может быть пустым", "Поручение")
    dr["comments"].append({"ts": now_ms(), "by": u["id"], "text": text})
    dr["comments"] = dr["comments"][-500:]
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, "directive.comment", "Комментарий к поручению: %s" % t["title"],
                      "%s · %s" % (t["code"], text[:150]))
    _dir_log(db, cur, u, t, dr, "Комментарий к поручению", {"text": text[:300]})
    return directive_row(db, cur, t), msg("Комментарий добавлен", text[:120])

@reg("directive.result")
def h_directive_result(db, cur, u, p):
    """§17.3: приложение результата исполнения (без направления на проверку)."""
    t, dr, m = _dir_exec_req(db, cur, u, p)
    if "result" in p: t["result"] = (p["result"] or "")[:4000]
    if "factDate" in p:
        fd = p["factDate"] or None
        if fd:
            check_date(fd, "дата фактического исполнения")
            if fd > dISO(today()): raise RpcError("Дата фактического исполнения не может быть в будущем", "Поручение")
        dr["factDate"] = fd
    if "comment" in p: dr["comment"] = (p["comment"] or "")[:2000]
    for did in (p.get("docIds") or [])[:20]:
        d = get_req(db, cur, "doc", did); guard(db, cur, u, "docs", "view", d)
        if any(x["docId"] == d["id"] for x in dr["docs"]): continue
        if len(dr["docs"]) >= 20: raise RpcError("Не более 20 подтверждающих документов", "Поручение")
        v = max([x["v"] for x in (d.get("versions") or [])] or [0])
        dr["docs"].append({"docId": d["id"], "code": d["code"], "title": d["title"], "v": v,
                           "ts": now_ms(), "by": u["id"]})
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _dir_log(db, cur, u, t, dr, "Результат исполнения поручения зафиксирован",
             {"result": (t.get("result") or "")[:300], "factDate": dr.get("factDate"), "docs": len(dr["docs"])},
             event="MEETING_DIRECTIVE_RESULT")
    return directive_row(db, cur, t), msg("Результат зафиксирован", "Направление на проверку — отдельное действие (§17.4)")

@reg("directive.submit")
def h_directive_submit(db, cur, u, p):
    """§17.4: направление на проверку. Обязательны результат, дата исполнения, комментарий
    и подтверждающие материалы, если они обязательны для поручения."""
    t, dr, m = _dir_exec_req(db, cur, u, p)
    if not _dir_is_exec(t, dr, u) and u["role"] not in ("admin", "head"):
        raise RpcError("Направить поручение на проверку может исполнитель или соисполнитель (§17.3)",
                       "403 · Недостаточно прав", 403, "FORBIDDEN")
    if t["status"] == "На проверке": raise RpcError("Поручение уже направлено на проверку", "Поручение")
    if t["status"] not in DIR_WORK_ST:
        raise RpcError("Направить на проверку можно поручение в работе (состояние задачи «%s»)" % t["status"], "Поручение")
    if "result" in p: t["result"] = (p["result"] or "")[:4000]
    if "factDate" in p and p["factDate"]:
        check_date(p["factDate"], "дата фактического исполнения")
        if p["factDate"] > dISO(today()): raise RpcError("Дата фактического исполнения не может быть в будущем", "Поручение")
        dr["factDate"] = p["factDate"]
    if "comment" in p: dr["comment"] = (p["comment"] or "")[:2000]
    miss = []
    if not (t.get("result") or "").strip(): miss.append("результат")
    if not dr.get("factDate"): miss.append("дата исполнения")
    if not (dr.get("comment") or "").strip(): miss.append("комментарий")
    if dr.get("requireDocs") and not dr["docs"]: miss.append("подтверждающие материалы")
    if miss:
        raise RpcError("Для направления на проверку заполните: %s (§17.4)" % ", ".join(miss), "Поручение")
    apply_task_status(t, "На проверке")
    dr["submissions"].append({"ts": now_ms(), "by": u["id"], "result": t["result"],
                              "factDate": dr.get("factDate"), "comment": dr.get("comment", ""),
                              "docs": [x["docId"] for x in dr["docs"]]})
    dr["rejected"] = None
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, "directive.submitted", "Поручение направлено на проверку: %s" % t["title"],
                      "%s · %s" % (t["code"], (t.get("result") or "")[:150]),
                      extra=[x for x in _dir_checkers(t, dr, m)])
    _dir_log(db, cur, u, t, dr, "Поручение направлено на проверку",
             {"factDate": dr.get("factDate"), "docs": len(dr["docs"])},
             cat="BUSINESS", event="MEETING_DIRECTIVE_SUBMITTED")
    return directive_row(db, cur, t), msg("Направлено на проверку", "Проверяющий: %s" %
                                         (_uname(db, cur, dr.get("checker")) or "руководитель / председатель"))

@reg("directive.reschedule.request")
def h_directive_resched_req(db, cur, u, p):
    """§17.3: запрос переноса срока. Срок не меняется до разрешения руководителя."""
    t, dr, m = _dir_exec_req(db, cur, u, p)
    req(p, "due", "reason"); check_date(p["due"], "дата нового срока")
    reason = (p["reason"] or "").strip()[:1000]
    if not reason: raise RpcError("Основание переноса срока обязательно", "Поручение")
    if not t.get("end"): raise RpcError("Срок поручения не установлен — перенос не требуется", "Поручение")
    if p["due"] <= t["end"]: raise RpcError("Новый срок должен быть позже текущего (%s)" % _fd(t["end"]), "Поручение")
    if any(x.get("state") == "На рассмотрении" for x in dr["reschedule"]):
        raise RpcError("Запрос переноса срока уже находится на рассмотрении", "Поручение")
    rq = {"id": "rs%d" % (len(dr["reschedule"]) + 1), "ts": now_ms(), "by": u["id"],
          "from": t["end"], "to": p["due"], "reason": reason, "state": "На рассмотрении",
          "decidedBy": None, "decidedAt": None, "decisionComment": ""}
    dr["reschedule"].append(rq)
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, "directive.resched.request",
                      "Запрошен перенос срока поручения: %s" % t["title"],
                      "%s · %s → %s · %s" % (t["code"], _fd(rq["from"]), _fd(rq["to"]), reason[:120]),
                      extra=[(m or {}).get("chair")])
    _dir_log(db, cur, u, t, dr, "Запрошен перенос срока поручения",
             {"from": rq["from"], "to": rq["to"], "reason": reason[:300], "requestId": rq["id"]},
             cat="BUSINESS", level="warning", event="MEETING_DIRECTIVE_RESCHEDULE_REQUESTED")
    return directive_row(db, cur, t), msg("Запрос переноса направлен", "Срок не изменён до разрешения руководителя (§17.3)")

@reg("directive.reschedule.decide")
def h_directive_resched_decide(db, cur, u, p):
    """§17.3: разрешение переноса срока руководителем. Первоначальный срок сохраняется в истории."""
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    dr = dir_of(t); m = _dir_meeting(db, cur, dr)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "control", m)
    if not (u["role"] in ("admin", "head") or (m and u["id"] == m.get("chair"))):
        raise RpcError("Перенос срока разрешает руководитель подразделения или председатель совещания (§17.3)",
                       "403 · Недостаточно прав", 403, "FORBIDDEN")
    rq = next((x for x in dr["reschedule"] if x["id"] == p.get("requestId")), None)
    if not rq: raise RpcError("Запрос переноса срока не найден", "Поручение")
    if rq["state"] != "На рассмотрении": raise RpcError("Запрос уже рассмотрен: " + rq["state"], "Поручение")
    approve = bool(p.get("approve"))
    comment = (p.get("comment") or "").strip()[:1000]
    if not approve and not comment: raise RpcError("Отказ в переносе срока требует комментария", "Поручение")
    rq.update({"state": "Разрешено" if approve else "Отклонено", "decidedBy": u["id"],
               "decidedAt": now_ms(), "decisionComment": comment})
    if approve:
        if not dr.get("originalDue"): dr["originalDue"] = rq["from"]
        dr["dueHistory"].append({"ts": now_ms(), "by": u["id"], "from": rq["from"], "to": rq["to"],
                                 "reason": "Перенос по запросу исполнителя: " + rq["reason"],
                                 "requestId": rq["id"], "requestedBy": rq["by"]})
        t["end"] = rq["to"]
        if (t.get("start") or "") > t["end"]: t["start"] = t["end"]
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr,
                      "directive.resched.approved" if approve else "directive.resched.rejected",
                      ("Перенос срока разрешён: " if approve else "В переносе срока отказано: ") + t["title"],
                      "%s · %s" % (t["code"], comment[:150] or (_fd(rq["from"]) + " → " + _fd(rq["to"]))),
                      extra=[rq["by"]])
    _dir_log(db, cur, u, t, dr, "Перенос срока поручения: " + rq["state"],
             {"from": rq["from"], "to": rq["to"], "requestId": rq["id"], "comment": comment[:300],
              "originalDue": dr.get("originalDue")},
             cat="BUSINESS", level="info" if approve else "warning",
             event="MEETING_DIRECTIVE_RESCHEDULE_APPROVED" if approve else "MEETING_DIRECTIVE_RESCHEDULE_REJECTED")
    return directive_row(db, cur, t), msg("Перенос срока: " + rq["state"],
                                         ("Новый срок %s · первоначальный %s сохранён в истории" %
                                          (_fd(t["end"]), _fd(dr.get("originalDue")))) if approve else comment[:150],
                                         "ok" if approve else "warn")

@reg("directive.obstacle")
def h_directive_obstacle(db, cur, u, p):
    """§17.3: сообщение о препятствии исполнению (и снятие препятствия)."""
    t, dr, m = _dir_exec_req(db, cur, u, p, need_open=not p.get("clear"))
    if p.get("clear"):
        if not dr.get("obstacle"): raise RpcError("Препятствие по поручению не зарегистрировано", "Поручение")
        dr["obstacleLog"].append(dict(dr["obstacle"], cleared=True, clearedBy=u["id"], clearedAt=now_ms()))
        dr["obstacle"] = None
        if t["status"] == "Заблокирована": apply_task_status(t, "В работе")
        _dir_touch(t, dr); db.save_ent(cur, "task", t)
        _dir_log(db, cur, u, t, dr, "Препятствие исполнению поручения снято", {},
                 event="MEETING_DIRECTIVE_OBSTACLE_CLEARED")
        return directive_row(db, cur, t), msg("Препятствие снято", "Поручение возвращено в работу")
    req(p, "text")
    text = (p["text"] or "").strip()[:2000]
    if not text: raise RpcError("Описание препятствия обязательно", "Поручение")
    if dr.get("obstacle"): raise RpcError("Препятствие уже зарегистрировано — снимите его или дополните ход работ", "Поручение")
    dr["obstacle"] = {"ts": now_ms(), "by": u["id"], "text": text}
    dr["obstacleLog"].append({"ts": now_ms(), "by": u["id"], "text": text, "cleared": False})
    if t["status"] in ("В работе", "Готова к выполнению", "Возвращена на доработку"):
        apply_task_status(t, "Заблокирована"); t["blockReason"] = text[:500]
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, "directive.obstacle", "Препятствие исполнению поручения: %s" % t["title"],
                      "%s · %s" % (t["code"], text[:150]), extra=[(m or {}).get("chair")])
    _dir_log(db, cur, u, t, dr, "Сообщено о препятствии исполнению поручения", {"text": text[:300]},
             cat="BUSINESS", level="warning", event="MEETING_DIRECTIVE_OBSTACLE")
    return directive_row(db, cur, t), msg("Препятствие зарегистрировано", text[:120], "warn")

def _dir_apply_review(db, cur, u, t, dr, verdict, comment):
    """§17.4: принимает результат / возвращает на доработку (с замечаниями) / отклоняет."""
    rec = {"ts": now_ms(), "by": u["id"], "verdict": verdict, "comment": comment}
    dr["reviews"].append(rec); dr["acceptance"] = dict(rec)
    if verdict == "Принято":
        if not dr.get("factDate"): dr["factDate"] = dISO(today())
        apply_task_status(t, "Принята")
        dr["rejected"] = None
        ev, tone, ntype = "MEETING_DIRECTIVE_ACCEPTED", "ok", "directive.accepted"
        title = "Поручение принято: %s" % t["title"]
        sub = "%s · результат принят проверяющим" % t["code"]
    elif verdict == "На доработку":
        apply_task_status(t, "Возвращена на доработку")
        dr["factDate"] = None
        ev, tone, ntype = "MEETING_DIRECTIVE_REWORK", "warn", "directive.rework"
        title = "Поручение возвращено на доработку: %s" % t["title"]
        sub = "%s · %s" % (t["code"], comment[:150])
    else:
        apply_task_status(t, "В работе")
        dr["factDate"] = None; dr["rejected"] = dict(rec)
        ev, tone, ntype = "MEETING_DIRECTIVE_REJECTED", "err", "directive.rejected"
        title = "Результат поручения отклонён: %s" % t["title"]
        sub = "%s · %s" % (t["code"], comment[:150])
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, ntype, title, sub)
    db.audit(cur, "BUSINESS", "info" if verdict == "Принято" else "warning", u["id"], "meetings",
             "Проверка результата поручения: " + verdict, "Поручение", t["id"],
             {"code": t["code"], "verdict": verdict, "comment": comment, "event": ev})
    return tone, title, sub

@reg("directive.review")
def h_directive_review(db, cur, u, p):
    """§17.4: проверка результата проверяющим — Принято / На доработку / Отклонено."""
    t, dr, m = _dir_review_req(db, cur, u, p)
    verdict = p.get("verdict")
    if verdict not in DIRECTIVE_VERDICTS:
        raise RpcError("Укажите решение проверки: Принято, На доработку или Отклонено (§17.4)", "Поручение")
    comment = (p.get("comment") or "").strip()[:2000]
    if verdict in ("На доработку", "Отклонено") and not comment:
        raise RpcError("Возврат и отклонение требуют замечаний (§17.4)", "Поручение")
    if t["status"] != "На проверке":
        raise RpcError("Проверка возможна для поручения, направленного на проверку (состояние «%s»)" %
                       directive_status(t), "Поручение")
    tone, title, sub = _dir_apply_review(db, cur, u, t, dr, verdict, comment)
    return directive_row(db, cur, t), msg("Результат поручения: " + verdict, sub, tone)

def _dir_close(db, cur, u, t, dr, comment):
    if dr.get("closed"): raise RpcError("Поручение уже закрыто", "Поручение")
    if t["status"] not in DONE_ST:
        raise RpcError("Закрыть можно поручение с принятым результатом (состояние «%s»)" % directive_status(t), "Поручение")
    dr["closed"] = {"by": u["id"], "ts": now_ms(), "comment": comment}
    apply_task_status(t, "Закрыта")
    if not (t.get("result") or "").strip(): t["result"] = comment
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, "directive.closed", "Поручение закрыто: %s" % t["title"],
                      "%s · исполнение подтверждено, поручение закрыто" % t["code"])
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Поручение закрыто", "Поручение", t["id"],
             {"code": t["code"], "comment": comment, "event": "MEETING_DIRECTIVE_CLOSED",
              "events": ["MEETING_DIRECTIVE_CLOSED", "MEETING_TASK_COMPLETED"]})
    return directive_row(db, cur, t), msg("Поручение закрыто", "%s · состояние «Закрыто» (§16.4)" % t["code"])

@reg("directive.close")
def h_directive_close(db, cur, u, p):
    """§17.4: закрытие поручения проверяющим после принятия результата."""
    t, dr, m = _dir_review_req(db, cur, u, p)
    return _dir_close(db, cur, u, t, dr, (p.get("comment") or "").strip()[:2000])

@reg("directive.pause")
def h_directive_pause(db, cur, u, p):
    """§16.4: приостановка поручения с основанием (состояние «Приостановлено»)."""
    t, dr, m = _dir_exec_req(db, cur, u, p)
    req(p, "reason")
    if t["status"] == "Приостановлена": raise RpcError("Поручение уже приостановлено", "Поручение")
    if t["status"] not in DIR_WORK_ST: raise RpcError("Приостановить можно поручение в работе", "Поручение")
    reason = (p["reason"] or "").strip()[:1000]
    apply_task_status(t, "Приостановлена")
    dr["paused"] = {"by": u["id"], "ts": now_ms(), "reason": reason}
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _dir_log(db, cur, u, t, dr, "Поручение приостановлено", {"reason": reason[:300]},
             cat="BUSINESS", level="warning", event="MEETING_DIRECTIVE_PAUSED")
    return directive_row(db, cur, t), msg("Поручение приостановлено", reason[:120], "warn")

@reg("directive.resume")
def h_directive_resume(db, cur, u, p):
    """§16.4: возобновление приостановленного поручения."""
    t, dr, m = _dir_exec_req(db, cur, u, p)
    if t["status"] != "Приостановлена": raise RpcError("Поручение не приостановлено", "Поручение")
    apply_task_status(t, "В работе")
    dr["paused"] = None
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _dir_log(db, cur, u, t, dr, "Поручение возобновлено", {}, event="MEETING_DIRECTIVE_RESUMED")
    return directive_row(db, cur, t), msg("Поручение возобновлено", "Состояние: В работе")

@reg("directive.cancel")
def h_directive_cancel(db, cur, u, p):
    """§16.4: отмена поручения постановщиком, председателем или руководителем."""
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    dr = dir_of(t); m = _dir_meeting(db, cur, dr)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "directives", m)
    if not (u["id"] == _dir_author(t, dr) or u["role"] in ("admin", "head") or (m and u["id"] == m.get("chair"))):
        raise RpcError("Отменить поручение может постановщик, председатель совещания или руководитель",
                       "403 · Недостаточно прав", 403, "FORBIDDEN")
    req(p, "reason")
    if t["status"] == "Отменена": raise RpcError("Поручение уже отменено", "Поручение")
    if t["status"] == "Закрыта": raise RpcError("Закрытое поручение не отменяется", "Поручение")
    reason = (p["reason"] or "").strip()[:1000]
    apply_task_status(t, "Отменена")
    dr["comment"] = ((dr.get("comment") or "") + "\nОтмена: " + reason).strip()[:2000]
    _dir_touch(t, dr); db.save_ent(cur, "task", t)
    _directive_notify(db, cur, t, dr, "directive.cancelled", "Поручение отменено: %s" % t["title"],
                      "%s · %s" % (t["code"], reason[:150]))
    _dir_log(db, cur, u, t, dr, "Поручение отменено", {"reason": reason[:300]},
             cat="BUSINESS", level="warning", event="MEETING_DIRECTIVE_CANCELLED")
    return directive_row(db, cur, t), msg("Поручение отменено", reason[:120], "warn")

# ---------------- Контроль сроков и отчётность по поручениям (ТЗ M16 §2.11.1–2.11.2) ----------------
# Система автоматически выявляет шесть категорий отклонений по поручениям и рассылает уведомления
# настраиваемому кругу получателей: исполнитель, соисполнители, председатель, секретарь,
# руководитель подразделения, контролирующее лицо. Отчётность — семь видов отчётов (§2.11.2),
# каждый выгружается в DOCX/XLSX/PDF/CSV/HTML и сохраняется снимком в реестре отчётов M13.

DIR_CHECKS = [("dueSoon", "Приближается срок исполнения"), ("overdue", "Просрочено"),
              ("noAssignee", "Без исполнителя"), ("noDue", "Без установленного срока"),
              ("stale", "Без обновления состояния"), ("needReview", "Требует проверки результата")]
DIR_RECIPIENTS = [("assignee", "Исполнитель"), ("coassignees", "Соисполнители"),
                  ("chair", "Председатель совещания"), ("secretary", "Секретарь совещания"),
                  ("head", "Руководитель подразделения"), ("controller", "Контролирующее лицо")]
DIR_CHECK_NOTIF = {"dueSoon": "directive.due", "overdue": "directive.overdue",
                   "noAssignee": "directive.noassignee", "noDue": "directive.nodue",
                   "stale": "directive.stale", "needReview": "directive.review"}
DIR_CONTROL_DEF = {"dueSoonDays": 3, "staleDays": 7, "controller": None,
                   "recipients": {k: True for k, _ in DIR_RECIPIENTS},
                   "checks": {k: True for k, _ in DIR_CHECKS}}

def dir_control_cfg(db, cur):
    """Действующая настройка контроля сроков (значения по умолчанию — для записей прежних версий)."""
    c = (db.settings(cur) or {}).get("dirControl") or {}
    rec, chk = c.get("recipients") or {}, c.get("checks") or {}
    try: soon = int(c.get("dueSoonDays", DIR_CONTROL_DEF["dueSoonDays"]))
    except Exception: soon = DIR_CONTROL_DEF["dueSoonDays"]
    try: stale = int(c.get("staleDays", DIR_CONTROL_DEF["staleDays"]))
    except Exception: stale = DIR_CONTROL_DEF["staleDays"]
    out = {"dueSoonDays": max(1, min(30, soon)), "staleDays": max(1, min(90, stale)),
           "controller": c.get("controller") or None,
           "recipients": {k: bool(rec.get(k, True)) for k, _ in DIR_RECIPIENTS},
           "checks": {k: bool(chk.get(k, True)) for k, _ in DIR_CHECKS}}
    out["escalation"] = dir_esc_cfg(c)          # §18.5: уровни эскалации
    return out

def _active_ids(db, cur):
    cur.execute("SELECT id FROM users WHERE NOT blocked")
    return {r["id"] for r in cur.fetchall()}

def _head_ids(db, cur):
    cur.execute("SELECT id FROM users WHERE role='head' AND NOT blocked ORDER BY id")
    return [r["id"] for r in cur.fetchall()]

def directive_state_ts(t):
    """Момент последнего обновления состояния поручения: статус, процент, результат, срок, приёмка."""
    dr = dir_of(t)
    ts = [t.get("createdAt") or 0, dr.get("stateAt") or 0, (dr.get("acceptance") or {}).get("ts") or 0]
    ts += [h.get("ts") or 0 for h in dr["dueHistory"]]
    return max(ts)

def directive_issues(db, cur, t, cfg=None, active=None):
    """Категории отклонений поручения (ТЗ §2.11.1). Завершённые и отменённые не проверяются."""
    st = directive_status(t)
    if st in DIR_FIN_ST: return []
    cfg = cfg or dir_control_cfg(db, cur)
    active = _active_ids(db, cur) if active is None else active
    dr = dir_of(t)
    today_s = dISO(today())
    found = []
    if not t.get("assignee") or t["assignee"] not in active: found.append("noAssignee")
    if not t.get("end"):
        found.append("noDue")
    elif directive_overdue(t):
        found.append("overdue")
    elif diffD(t["end"], today_s) <= cfg["dueSoonDays"]:
        found.append("dueSoon")
    if now_ms() - directive_state_ts(t) > cfg["staleDays"] * DAY * 1000: found.append("stale")
    if st == "На проверке" or (st == "Исполнено" and not dir_of(t).get("closed")): found.append("needReview")
    return [k for k, _ in DIR_CHECKS if k in found and cfg["checks"].get(k, True)]

def directive_recipients(db, cur, t, dr, cfg=None, active=None):
    """Круг получателей уведомлений по поручению — согласно настройке (ТЗ §2.11.1)."""
    cfg = cfg or dir_control_cfg(db, cur)
    active = _active_ids(db, cur) if active is None else active
    rec = cfg["recipients"]
    m = db.get_ent(cur, "meeting", dr.get("meetingId")) if dr.get("meetingId") else None
    out = []
    if rec.get("assignee"): out.append(t.get("assignee"))
    if rec.get("coassignees"): out += list(dr.get("coassignees") or [])
    if rec.get("chair") and m: out.append(m.get("chair"))
    if rec.get("secretary") and m: out.append(m.get("secretary"))
    heads = _head_ids(db, cur)
    if rec.get("head"): out += heads
    if rec.get("controller"): out.append(dr.get("controller") or cfg.get("controller") or (heads[0] if heads else None))
    return [x for x in dict.fromkeys([y for y in out if y]) if x in active]

def _directive_control_msg(db, cur, t, check):
    """Заголовок и текст уведомления для категории отклонения."""
    dr = dir_of(t)
    if check == "dueSoon":
        return ("Приближается срок поручения: %s" % t["title"],
                "%s · срок %s · осталось %d дн" % (t["code"], _fd(t["end"]), diffD(t["end"], dISO(today()))))
    if check == "overdue":
        return ("Поручение просрочено: %s" % t["title"],
                "%s · срок %s · просрочка %d дн" % (t["code"], _fd(t["end"]), diffD(dISO(today()), t["end"])))
    if check == "noAssignee":
        return ("Поручение без исполнителя: %s" % t["title"],
                "%s · требуется назначить ответственного исполнителя" % t["code"])
    if check == "noDue":
        return ("Поручение без срока исполнения: %s" % t["title"],
                "%s · требуется установить срок исполнения" % t["code"])
    if check == "stale":
        d = int((now_ms() - directive_state_ts(t)) / (DAY * 1000))
        return ("Поручение без обновления состояния: %s" % t["title"],
                "%s · состояние не обновлялось %d дн · требуется контроль исполнения" % (t["code"], d))
    return ("Поручение требует проверки результата: %s" % t["title"],
            "%s · результат заявлен исполнителем и ожидает приёмки руководителем" % t["code"])

def _audit_overdue_once(db, cur, t, today_s):
    """Событие MEETING_TASK_OVERDUE (ТЗ §2.13) — не чаще одного раза в сутки на поручение."""
    day_start = int(time.mktime(today().timetuple())) * 1000
    cur.execute("SELECT 1 FROM events WHERE obj_id=%s AND action=%s AND ts>=%s LIMIT 1",
                (t["id"], "Выявлена просрочка поручения", day_start))
    if cur.fetchone(): return False
    db.audit(cur, "BUSINESS", "warning", "system", "meetings", "Выявлена просрочка поручения", "Поручение", t["id"],
             {"code": t["code"], "due": t["end"], "days": diffD(today_s, t["end"]),
              "assignee": t.get("assignee"), "event": "MEETING_TASK_OVERDUE"})
    return True

def directive_control_cycle(db, cur):
    """Проход контроля сроков поручений: выявление отклонений и рассылка (ТЗ §2.11.1)."""
    cfg = dir_control_cfg(db, cur)
    active = _active_ids(db, cur)
    today_s = dISO(today())
    by = {k: 0 for k, _ in DIR_CHECKS}
    found = {k: 0 for k, _ in DIR_CHECKS}
    by_level = {k: 0 for k, _ in DIR_ESC_LEVELS}
    delivered = escalated = due_today = tasks = 0
    users = db.users_public(cur)
    for t in db.directives(cur):
        tasks += 1
        due_today += _due_today_check(db, cur, t, cfg, active, today_s)
        iss = directive_issues(db, cur, t, cfg, active)
        if not iss: continue
        dr = dir_of(t)
        rec = directive_recipients(db, cur, t, dr, cfg, active)
        for k in iss:
            found[k] += 1
            title, body = _directive_control_msg(db, cur, t, k)
            n = notify_many(db, cur, rec, DIR_CHECK_NOTIF[k], title, body, "Поручение", t["id"], dedupe_suffix=today_s)
            by[k] += n
            delivered += n
            if k == "overdue" and n: _audit_overdue_once(db, cur, t, today_s)
        if "overdue" in iss:                      # §18.4/§18.5: эскалация по правилам уровней
            esc = dir_escalation(db, cur, t, dir_of(t), cfg, users)
            n = _esc_notify(db, cur, t, dir_of(t), esc, cfg)
            if n:
                escalated += 1; by_level[esc["level"]] += n; delivered += n
    return {"delivered": delivered, "byCheck": by, "found": found, "tasks": tasks,
            "escalated": escalated, "byLevel": by_level, "dueToday": due_today,
            "recipients": cfg["recipients"], "dueSoonDays": cfg["dueSoonDays"], "staleDays": cfg["staleDays"],
            "escalation": cfg["escalation"]}

@reg("directive.control")
def h_directive_control(db, cur, u, p):
    """Контроль исполнения поручений MTG-15 (§18.1–18.5): представления, контрольная таблица,
    индикаторы состояния срока, контрольные правила и уровни эскалации."""
    guard(db, cur, u, "meetings", "view")
    scope = dir_control_scope(db, cur, u)          # §18.1: исполнителю — представление «мои поручения»
    if scope is not None and not scope: mguard(db, cur, u, "control")
    cfg = dir_control_cfg(db, cur)
    active = _active_ids(db, cur)
    users = db.users_public(cur)
    f = p or {}
    view = f.get("view") or ("mine" if scope is not None else "issues")
    if view not in dict(DIR_CTL_VIEWS): raise RpcError("Неизвестное представление контроля: %s" % view, "Контроль поручений")
    rows, ind_all = [], {k: 0 for k, _ in DIR_INDICATORS}
    for t in db.directives(cur):
        if not object_visible(db, cur, u, "task", t): continue
        m = db.get_ent(cur, "meeting", t.get("meetingId")) if t.get("meetingId") else None
        if m and not meeting_visible(db, cur, u, m): continue
        if scope is not None and t["id"] not in scope: continue
        r = directive_control_row(db, cur, t, cfg, active, users)
        if r["indicator"]: ind_all[r["indicator"]] += 1
        if view == "issues" and not r["issues"]: continue
        if view == "mine" and u["id"] not in [r["assignee"], r["checker"], r["controller"]] + r["coassignees"]: continue
        if view == "overdue" and r["indicator"] != "overdue": continue
        if view == "soon" and r["indicator"] != "soon": continue
        if view == "review" and r["status"] != "На проверке": continue
        if view == "returned" and r["status"] != "Возвращено на доработку": continue
        if view == "closed" and r["status"] not in ("Закрыто", "Исполнено"): continue
        if f.get("check") and f["check"] not in r["issues"]: continue
        if f.get("indicator") and r["indicator"] != f["indicator"]: continue
        if f.get("meetingId") and r["meetingId"] != f["meetingId"]: continue
        if f.get("projectId") and r["projectId"] != f["projectId"]: continue
        if f.get("assignee") and r["assignee"] != f["assignee"] and f["assignee"] not in r["coassignees"]: continue
        rows.append(r)
    return {"rows": rows, "total": len(rows), "cfg": cfg, "view": view,
            "scope": "mine" if scope is not None else "all",
            "views": [{"key": k, "name": n} for k, n in DIR_CTL_VIEWS],
            "columns": ["Поручение", "Проект", "Ответственный", "Срок", "Остаток дней", "Состояние",
                        "Прогресс", "Последнее обновление", "Проверяющий", "Замечания"],
            "indicators": [{"key": k, "name": n, "count": ind_all[k]} for k, n in DIR_INDICATORS],
            "rules": [{"key": k, "name": n} for k, n in DIR_RULES18],
            "escalation": {"enabled": cfg["escalation"]["enabled"],
                           "levels": [dict(lv, count=sum(1 for r in rows if r["escLevel"] == lv["key"]))
                                      for lv in cfg["escalation"]["levels"]]},
            "checks": [{"key": k, "name": n, "on": cfg["checks"][k],
                        "count": sum(1 for r in rows if k in r["issues"])} for k, n in DIR_CHECKS],
            "recipientKinds": [{"key": k, "name": n, "on": cfg["recipients"][k]} for k, n in DIR_RECIPIENTS]}, None

@reg("directive.controlConfig")
def h_directive_control_config(db, cur, u, p):
    """Настройка контроля: пороги, состав проверок и состав получателей уведомлений (ТЗ §2.11.1)."""
    guard(db, cur, u, "meetings", "view")
    cfg = dir_control_cfg(db, cur)
    # Диспетчер добавляет в payload служебный ключ _action, поэтому «пустой запрос»
    # определяется по отсутствию содержательных полей: иначе чтение настройки требовало
    # прав администратора и секретарь получал 403 (ТЗ §2.11.1 — чтение доступно по view).
    if not [k for k in p if not k.startswith("_")]: return cfg, None
    guard(db, cur, u, "admin", "edit")
    s = db.settings(cur)
    c = dict(cfg)
    if "dueSoonDays" in p:
        try: v = int(p["dueSoonDays"])
        except Exception: raise RpcError("Порог приближения срока: целое число дней", "Контроль поручений")
        if not 1 <= v <= 30: raise RpcError("Порог приближения срока: 1…30 дней", "Контроль поручений")
        c["dueSoonDays"] = v
    if "staleDays" in p:
        try: v = int(p["staleDays"])
        except Exception: raise RpcError("Порог отсутствия обновлений: целое число дней", "Контроль поручений")
        if not 1 <= v <= 90: raise RpcError("Порог отсутствия обновлений: 1…90 дней", "Контроль поручений")
        c["staleDays"] = v
    if "recipients" in p:
        rec = dict(c["recipients"])
        for k, v in (p["recipients"] or {}).items():
            if k not in c["recipients"]: raise RpcError("Неизвестный получатель: %s" % k, "Контроль поручений")
            rec[k] = bool(v)
        if not any(rec.values()): raise RpcError("Должен остаться хотя бы один получатель уведомлений", "Контроль поручений")
        c["recipients"] = rec
    if "checks" in p:
        chk = dict(c["checks"])
        for k, v in (p["checks"] or {}).items():
            if k not in chk: raise RpcError("Неизвестная проверка: %s" % k, "Контроль поручений")
            chk[k] = bool(v)
        if not any(chk.values()): raise RpcError("Должна остаться хотя бы одна проверка контроля сроков", "Контроль поручений")
        c["checks"] = chk
    if "controller" in p:
        cid = p["controller"] or None
        if cid:
            cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (cid,))
            if not cur.fetchone(): raise RpcError("Контролирующее лицо не найдено: %s" % cid, "Контроль поручений")
        c["controller"] = cid
    if "escalation" in p:
        e = p["escalation"] or {}
        if not isinstance(e, dict): raise RpcError("Настройка эскалации передаётся объектом", "Контроль поручений")
        cur_esc = dir_esc_cfg(c)
        lv_src = {x.get("key"): x for x in (e.get("levels") or []) if isinstance(x, dict)}
        for k in lv_src:
            if k not in dict(DIR_ESC_LEVELS): raise RpcError("Неизвестный уровень эскалации: %s" % k, "Контроль поручений")
        levels = []
        for lv in cur_esc["levels"]:
            x = lv_src.get(lv["key"]) or {}
            on = bool(x.get("on", lv["on"]))
            try: d = int(x.get("afterDays", lv["afterDays"]))
            except Exception: raise RpcError("Задержка уровня «%s»: целое число дней" % lv["name"], "Контроль поручений")
            if not 0 <= d <= 365: raise RpcError("Задержка уровня «%s»: 0…365 дней" % lv["name"], "Контроль поручений")
            levels.append({"key": lv["key"], "on": on, "afterDays": d})
        enabled = bool(e.get("enabled", cur_esc["enabled"]))
        if enabled and not any(x["on"] for x in levels):
            raise RpcError("Должен остаться хотя бы один уровень эскалации", "Контроль поручений")
        c["escalation"] = {"enabled": enabled, "levels": levels}
    c["escalation"] = dir_esc_cfg(c)
    s["dirControl"] = c
    db.save_settings(cur, s)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Изменены настройки контроля поручений", "Система", "",
             {"dueSoonDays": c["dueSoonDays"], "staleDays": c["staleDays"], "controller": c["controller"],
              "recipients": [k for k, v in c["recipients"].items() if v],
              "checks": [k for k, v in c["checks"].items() if v],
              "escalation": {"enabled": c["escalation"]["enabled"],
                             "levels": [x["key"] for x in c["escalation"]["levels"] if x["on"]]},
              "event": "MEETING_DIRECTIVE_CONTROL_CONFIG"})
    return c, msg("Настройки контроля сохранены", "Пороги и состав получателей применяются планировщиком немедленно")

@reg("directive.controlNotify")
def h_directive_control_notify(db, cur, u, p):
    """Внеочередной проход контроля сроков с рассылкой (руководитель, председатель)."""
    guard(db, cur, u, "meetings", "approve")
    res = directive_control_cycle(db, cur)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Выполнен контроль сроков поручений", "Система", "",
             {"delivered": res["delivered"], "found": res["found"], "event": "MEETING_DIRECTIVE_CONTROL_RUN"})
    return res, msg("Контроль сроков выполнен", "Отклонений выявлено: %d · уведомлений доставлено: %d"
                    % (sum(res["found"].values()), res["delivered"]))

# ---------------- MTG-15 §18: контроль исполнения поручений и эскалация ----------------
# Экран контроля (§18.1–18.4): представления, контрольная таблица, индикаторы состояния срока,
# контрольные правила. Эскалация (§18.5) — настраиваемые уровни получателей; ответственный
# и срок поручения эскалацией НЕ изменяются.

DIR_CTL_VIEWS = [("issues", "Отклонения"), ("all", "Все поручения"), ("mine", "Мои поручения"),
                 ("overdue", "Просроченные"), ("soon", "Ближайшие сроки"), ("review", "На проверке"),
                 ("returned", "Возвращённые"), ("closed", "Закрытые")]
DIR_INDICATORS = [("ok", "Срок не наступил"), ("soon", "Срок приближается"), ("overdue", "Просрочено"),
                  ("review", "Ожидает проверки"), ("returned", "Возвращено"), ("paused", "Приостановлено")]
DIR_ESC_LEVELS = [("assignee", "Исполнитель"), ("supervisor", "Непосредственный руководитель"),
                  ("pm", "Руководитель проекта"), ("head", "Руководитель подразделения")]
DIR_ESC_AFTER = {"assignee": 0, "supervisor": 3, "pm": 7, "head": 14}
DIR_RULES18 = [
    ("remind", "За установленный период до срока направляется напоминание"),
    ("dueCheck", "При наступлении срока система проверяет статус"),
    ("overdueEvent", "При просрочке формируется событие"),
    ("notifyAssignee", "Ответственный получает уведомление"),
    ("escalate", "Руководитель получает уведомление согласно правилам эскалации"),
    ("reviewNotOnlyDue", "При направлении на проверку срок — не единственный критерий оценки"),
    ("returnReason", "Возврат на доработку фиксирует причину и дату"),
    ("closeConfirm", "Закрытие поручения требует подтверждения результата"),
]

def dir_my_ids(db, cur, u):
    """§18.1 «мои поручения»: поручения, где пользователь исполнитель, соисполнитель,
    проверяющий или контролирующее лицо."""
    out = set()
    for t in db.directives(cur):
        dr = dir_of(t)
        if u["id"] in [t.get("assignee"), dr.get("checker"), dr.get("controller")] + (dr.get("coassignees") or []):
            out.add(t["id"])
    return out

def dir_control_scope(db, cur, u):
    """Область контроля MTG-15 (§18.1): None — все поручения (настроенная роль M16 «Контроль исполнения»),
    иначе — только собственные поручения пользователя. Пустое множество — доступа нет."""
    roleid = meet_role_of(u)
    mp = meet_perms_of(db, cur)
    if roleid == "admin" or "control" in (mp.get(roleid) or []): return None
    return dir_my_ids(db, cur, u)

def dir_esc_cfg(c):
    """Нормализация настройки эскалации (§18.5): четыре уровня, включённость и задержка в днях."""
    e = (c or {}).get("escalation") or {}
    src = {x.get("key"): x for x in (e.get("levels") or []) if isinstance(x, dict)}
    levels = []
    for k, name in DIR_ESC_LEVELS:
        x = src.get(k) or {}
        try: d = int(x.get("afterDays", DIR_ESC_AFTER[k]))
        except Exception: d = DIR_ESC_AFTER[k]
        levels.append({"key": k, "name": name, "on": bool(x.get("on", True)), "afterDays": max(0, min(365, d))})
    return {"enabled": bool(e.get("enabled", True)), "levels": levels}

def directive_indicator(t, cfg):
    """Индикатор состояния срока (§18.3). Завершённые и отменённые поручения не оцениваются."""
    st = directive_status(t)
    if st in DIR_FIN_ST: return None
    if st == "Возвращено на доработку": return "returned"
    if st == "На проверке": return "review"
    if st == "Приостановлено": return "paused"
    if directive_overdue(t): return "overdue"
    if t.get("end") and diffD(t["end"], dISO(today())) <= cfg["dueSoonDays"]: return "soon"
    return "ok"

def _dir_remarks(t, dr):
    """Замечания для контрольной таблицы (§18.2): возврат, отклонение или препятствие."""
    rej = dr.get("rejected") or {}
    acc = dr.get("acceptance") or {}
    if rej.get("comment"): return rej["comment"], "Отклонение", rej.get("ts")
    if acc.get("verdict") in ("На доработку", "Отклонено") and acc.get("comment"):
        return acc["comment"], "Возврат на доработку", acc.get("ts")
    if dr.get("obstacle"): return dr["obstacle"].get("text", ""), "Препятствие", dr["obstacle"].get("ts")
    return "", None, None

def _dir_supervisor(db, cur, t, dr, cfg, users=None):
    """Непосредственный руководитель (§18.5): руководитель подразделения исполнителя,
    при его отсутствии — проверяющий, контролирующее лицо либо настройка контроля."""
    users = users if users is not None else db.users_public(cur)
    dept = _user_dept(db, cur, t.get("assignee"))
    same = [x["id"] for x in users if x["role"] == "head" and not x["blocked"] and dept and x["department"] == dept]
    if same: return same[0]
    if dr.get("checker") or dr.get("controller") or cfg.get("controller"):
        return dr.get("checker") or dr.get("controller") or cfg.get("controller")
    m = db.get_ent(cur, "meeting", dr.get("meetingId")) if dr.get("meetingId") else None
    chair = (m or {}).get("chair")
    if chair and any(x["id"] == chair and x["role"] in ("head", "admin") for x in users): return chair
    return next((x["id"] for x in users if x["role"] == "head" and not x["blocked"]), None)

def dir_esc_targets(db, cur, t, dr, cfg, users=None):
    """Получатели по каждому уровню эскалации (§18.5)."""
    users = users if users is not None else db.users_public(cur)
    heads = [x["id"] for x in users if x["role"] == "head" and not x["blocked"]]
    proj = db.get_ent(cur, "project", t["projectId"]) if t.get("projectId") else None
    m = db.get_ent(cur, "meeting", dr.get("meetingId")) if dr.get("meetingId") else None
    pm = (proj or {}).get("pm") or (m or {}).get("chair")
    sup = _dir_supervisor(db, cur, t, dr, cfg, users)
    return {"assignee": [x for x in [t.get("assignee")] if x],
            "supervisor": [x for x in [sup] if x],
            "pm": [x for x in [pm] if x],
            "head": heads}

def dir_escalation(db, cur, t, dr, cfg, users=None):
    """Текущий уровень эскалации по просрочке (§18.5) и цепочка уровней с получателями."""
    esc = dir_esc_cfg(cfg)
    days = diffD(dISO(today()), t["end"]) if directive_overdue(t) and t.get("end") else 0
    targets = dir_esc_targets(db, cur, t, dr, cfg, users)
    active = _active_ids(db, cur)
    chain, cur_level, n = [], None, 0
    for i, lv in enumerate(esc["levels"]):
        rec = [x for x in dict.fromkeys(targets.get(lv["key"]) or []) if x in active]
        reached = bool(esc["enabled"] and lv["on"] and days >= lv["afterDays"] and directive_overdue(t))
        chain.append({"key": lv["key"], "name": lv["name"], "on": lv["on"], "afterDays": lv["afterDays"],
                      "recipients": rec, "reached": reached, "n": i + 1})
        if reached: cur_level, n = lv, i + 1
    return {"enabled": esc["enabled"], "days": days, "required": bool(directive_overdue(t)),
            "level": (cur_level or {}).get("key"), "levelN": n, "name": (cur_level or {}).get("name"),
            "recipients": [x for x in dict.fromkeys(targets.get((cur_level or {}).get("key")) or []) if x in active],
            "chain": chain, "state": dr.get("escalation"), "history": dr.get("escHistory") or []}

def directive_control_row(db, cur, t, cfg, active, users=None):
    """Строка контрольной таблицы MTG-15 (§18.2) с индикатором, замечаниями и уровнем эскалации."""
    r = directive_row(db, cur, t)
    dr = dir_of(t)
    iss = directive_issues(db, cur, t, cfg, active)
    rem, kind, at = _dir_remarks(t, dr)
    proj = db.get_ent(cur, "project", t["projectId"]) if t.get("projectId") else None
    esc = dir_escalation(db, cur, t, dr, cfg, users)
    r.update({"issues": iss, "indicator": directive_indicator(t, cfg),
              "daysLeft": diffD(t["end"], dISO(today())) if t.get("end") else None,
              "stateAt": directive_state_ts(t),
              "projectCode": (proj or {}).get("code", ""), "projectName": (proj or {}).get("name", ""),
              "remarks": rem, "remarksKind": kind, "remarksAt": at,
              "evaluation": "Срок и результат" if r["status"] in ("На проверке", "Исполнено") else "Срок",
              "escLevel": esc["level"], "escLevelN": esc["levelN"], "escLevelName": esc["name"],
              "escRecipients": esc["recipients"], "escDays": esc["days"],
              "recipients": directive_recipients(db, cur, t, dr, cfg, active)})
    r["idleDays"] = int((now_ms() - r["stateAt"]) / (DAY * 1000))
    return r

def _esc_notify(db, cur, t, dr, esc, cfg, reason="Просрочка исполнения поручения"):
    """Рассылка по достигнутому уровню эскалации (§18.5). Ответственный и срок не изменяются."""
    if not esc["level"] or not esc["recipients"]: return 0
    before = dict(dr.get("escalation") or {})
    n = notify_many(db, cur, esc["recipients"], "directive.escalated",
                    "Эскалация уровня %d: %s" % (esc["levelN"], t["title"]),
                    "%s · %s · просрочка %d дн · %s" % (t["code"], esc["name"], esc["days"], reason[:120]),
                    "Поручение", t["id"], dedupe_suffix="%s:%s" % (esc["level"], dISO(today())))
    if not n: return 0
    dr["escalation"] = {"level": esc["level"], "levelN": esc["levelN"], "name": esc["name"],
                        "ts": now_ms(), "days": esc["days"], "recipients": esc["recipients"]}
    if before.get("level") != esc["level"]:
        dr["escHistory"] = (dr.get("escHistory") or [])[-19:] + [dict(dr["escalation"], reason=reason[:300])]
    t["directive"] = dr
    db.save_ent(cur, "task", t)
    db.audit(cur, "BUSINESS", "warning", "system", "meetings", "Эскалация по поручению", "Поручение", t["id"],
             {"code": t["code"], "level": esc["level"], "levelN": esc["levelN"], "days": esc["days"],
              "recipients": esc["recipients"], "assignee": t.get("assignee"), "due": t.get("end"),
              "event": "MEETING_DIRECTIVE_ESCALATED"})
    return n

def _due_today_check(db, cur, t, cfg, active, today_s):
    """§18.4: при наступлении срока система проверяет статус и уведомляет ответственного."""
    if t.get("end") != today_s: return 0
    st = directive_status(t)
    if st in DIR_FIN_ST: return 0
    dr = dir_of(t)
    rec = directive_recipients(db, cur, t, dr, cfg, active)
    n = notify_many(db, cur, rec, "directive.duetoday", "Наступил срок поручения: %s" % t["title"],
                    "%s · состояние «%s» · проверка исполнения по сроку" % (t["code"], st),
                    "Поручение", t["id"], dedupe_suffix=today_s)
    if n:
        db.audit(cur, "BUSINESS", "info", "system", "meetings", "Проверка состояния поручения при наступлении срока",
                 "Поручение", t["id"], {"code": t["code"], "status": st, "due": t["end"],
                                       "event": "MEETING_DIRECTIVE_DUE_CHECK"})
    return n

@reg("directive.escalation.get")
def h_directive_escalation_get(db, cur, u, p):
    """Цепочка эскалации поручения (§18.5): уровни, получатели, текущий уровень и история."""
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    dr = dir_of(t); m = _dir_meeting(db, cur, dr)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    cfg = dir_control_cfg(db, cur)
    esc = dir_escalation(db, cur, t, dr, cfg)
    esc.update({"id": t["id"], "code": t["code"], "title": t["title"], "assignee": t.get("assignee"),
                "due": t.get("end"), "status": directive_status(t),
                "canEscalate": u["role"] in ("admin", "head") or (m and u["id"] == m.get("chair")),
                "note": "Эскалация не изменяет ответственного и срок поручения (§18.5)"})
    return esc, None

@reg("directive.escalate")
def h_directive_escalate(db, cur, u, p):
    """Ручная эскалация руководителем (§18.5): подъём на следующий включённый уровень."""
    t = get_req(db, cur, "task", p["id"])
    if t.get("type") != "directive": raise RpcError("Задача не является поручением совещания", "Поручение")
    dr = dir_of(t); m = _dir_meeting(db, cur, dr)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "control", m)
    if not (u["role"] in ("admin", "head") or (m and u["id"] == m.get("chair"))):
        raise RpcError("Эскалацию выполняет руководитель подразделения или председатель совещания (§18.5)",
                       "403 · Недостаточно прав", 403, "FORBIDDEN")
    if directive_status(t) in DIR_FIN_ST:
        raise RpcError("Завершённое или отменённое поручение не эскалируется", "Поручение")
    cfg = dir_control_cfg(db, cur)
    esc = dir_esc_cfg(cfg)
    if not esc["enabled"]: raise RpcError("Эскалация отключена настройкой контроля", "Поручение")
    comment = (p.get("comment") or "").strip()[:1000]
    targets = dir_esc_targets(db, cur, t, dr, cfg)
    active = _active_ids(db, cur)
    levels = [x for x in esc["levels"] if x["on"]]
    if not levels: raise RpcError("Все уровни эскалации отключены настройкой", "Поручение")
    want = p.get("level")
    if want:
        if want not in dict(DIR_ESC_LEVELS): raise RpcError("Неизвестный уровень эскалации: %s" % want, "Поручение")
        lv = next((x for x in levels if x["key"] == want), None)
        if not lv: raise RpcError("Уровень «%s» отключён настройкой" % dict(DIR_ESC_LEVELS)[want], "Поручение")
    else:
        cur_key = (dr.get("escalation") or {}).get("level")
        idx = next((i for i, x in enumerate(levels) if x["key"] == cur_key), -1)
        if idx + 1 >= len(levels): raise RpcError("Достигнут высший уровень эскалации: %s" % levels[-1]["name"], "Поручение")
        lv = levels[idx + 1]
    rec = [x for x in dict.fromkeys(targets.get(lv["key"]) or []) if x in active]
    if not rec: raise RpcError("Для уровня «%s» не определены получатели" % lv["name"], "Поручение")
    n = notify_many(db, cur, rec, "directive.escalated", "Эскалация: %s" % t["title"],
                    "%s · %s · %s" % (t["code"], lv["name"], comment[:150] or "ручная эскалация руководителем"),
                    "Поручение", t["id"], dedupe_suffix="%s:%s:%s" % (lv["key"], dISO(today()), now_ms()))
    dr["escalation"] = {"level": lv["key"], "levelN": [k for k, _ in DIR_ESC_LEVELS].index(lv["key"]) + 1,
                        "name": lv["name"], "ts": now_ms(),
                        "days": diffD(dISO(today()), t["end"]) if directive_overdue(t) and t.get("end") else 0,
                        "recipients": rec, "manual": True, "by": u["id"]}
    dr["escHistory"] = (dr.get("escHistory") or [])[-19:] + [dict(dr["escalation"], reason=comment[:300])]
    t["directive"] = dr                      # ответственный и срок НЕ изменяются (§18.5)
    db.save_ent(cur, "task", t)
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Ручная эскалация по поручению", "Поручение", t["id"],
             {"code": t["code"], "level": lv["key"], "recipients": rec, "comment": comment[:300],
              "assignee": t.get("assignee"), "due": t.get("end"), "event": "MEETING_DIRECTIVE_ESCALATED"})
    return directive_row(db, cur, t), msg("Эскалация: " + lv["name"],
                                         "Уведомлено получателей: %d · ответственный и срок не изменены" % n, "warn")

# ---- Отчётность по поручениям (ТЗ §2.11.2): семь видов отчётов ----
DIRECTIVE_REPORTS = [("registry", "Реестр всех поручений"), ("overdue", "Перечень просроченных поручений"),
                     ("assignees", "Отчёт по исполнителям"), ("meetings", "Отчёт по совещаниям"),
                     ("projects", "Отчёт по проектам"), ("period", "Отчёт по исполнению за период"),
                     ("unfulfilled", "Отчёт по неисполненным решениям")]
DIR_REPORT_NAMES = dict(DIRECTIVE_REPORTS)

def _dir_report_filter(db, cur, rows, f):
    if f.get("meetingId"): rows = [r for r in rows if r["meetingId"] == f["meetingId"]]
    if f.get("projectId"): rows = [r for r in rows if r["projectId"] == f["projectId"]]
    if f.get("assignee"): rows = [r for r in rows if r["assignee"] == f["assignee"] or f["assignee"] in r["coassignees"]]
    if f.get("from"): rows = [r for r in rows if (r["due"] or "") >= f["from"]]
    if f.get("to"): rows = [r for r in rows if (r["due"] or "") <= f["to"]]
    return rows

def _dir_pct(done, total):
    return int(round(100.0 * done / total)) if total else 0

def _dir_hours(db, cur, ids):
    if not ids: return 0.0
    cur.execute("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries WHERE task_id = ANY(%s) AND status<>'Отклонена'",
                (list(ids),))
    return round(float(cur.fetchone()["h"]), 1)

def _dir_report_meta(db, cur, f):
    m = []
    if f.get("from") or f.get("to"): m.append(("Период", "%s — %s" % (_fd(f.get("from")), _fd(f.get("to")))))
    if f.get("meetingId"):
        mm = db.get_ent(cur, "meeting", f["meetingId"])
        m.append(("Совещание", (mm or {}).get("code", f["meetingId"])))
    if f.get("projectId"): m.append(("Проект", _pname(db, cur, f["projectId"])))
    if f.get("assignee"): m.append(("Исполнитель", _uname(db, cur, f["assignee"])))
    return m or [("Отбор", "Все поручения")]

def directive_report_data(db, cur, u, kind, params=None):
    """Данные отчёта по поручениям: сводные показатели, таблица и диаграмма (ТЗ §2.11.2)."""
    if kind not in DIR_REPORT_NAMES:
        raise RpcError("Неизвестный вид отчёта по поручениям: %s" % kind, "Отчётность", 404, "UNKNOWN_REPORT")
    f = dict(params or {})
    if kind == "period":
        f.setdefault("from", D(-30)); f.setdefault("to", dISO(today()))
        if f.get("from") and f.get("to"):
            check_date(f["from"], "дата начала периода"); check_date(f["to"], "дата окончания периода")
            if f["from"] > f["to"]: raise RpcError("Начало периода позже его окончания", "Отчётность")
    tasks = [t for t in db.directives(cur) if object_visible(db, cur, u, "task", t)]
    tasks = [t for t in tasks if not t.get("meetingId") or meeting_visible(db, cur, u, db.get_ent(cur, "meeting", t["meetingId"]) or {})]
    rows = [directive_row(db, cur, t) for t in tasks]
    tmap = {t["id"]: t for t in tasks}
    name = DIR_REPORT_NAMES[kind]
    columns, data, summary, chart = [], [], [], None
    today_s = dISO(today())

    if kind in ("registry", "overdue"):
        sel = _dir_report_filter(db, cur, rows, f)
        if kind == "overdue":
            sel = sorted([r for r in sel if r["overdueDays"] > 0], key=lambda r: -r["overdueDays"])
            columns = ["№", "Поручение", "Совещание", "Исполнитель", "Срок", "Просрочка, дн", "Статус", "%", "Контролирующее лицо"]
            for r in sel:
                ctl = r.get("controller") or dir_control_cfg(db, cur).get("controller")
                data.append([r["code"], r["title"], r["meetingCode"], _uname(db, cur, r["assignee"]) or "— не назначен —",
                             _fd(r["due"]), r["overdueDays"], r["status"], r["progress"], _uname(db, cur, ctl)])
            days = [r["overdueDays"] for r in sel]
            summary = [("Просроченных поручений", len(sel)),
                       ("Максимальная просрочка, дн", max(days) if days else 0),
                       ("Средняя просрочка, дн", round(sum(days) / len(days), 1) if days else 0),
                       ("Без исполнителя", sum(1 for r in sel if not r["assignee"])),
                       ("Срок продлевался", sum(1 for r in sel if r["dueHistory"]))]
            if sel:
                top = sel[:8]
                chart = {"type": "bar", "labels": [r["code"] for r in top],
                         "values": [r["overdueDays"] for r in top], "unit": "дн", "title": "Наибольшие просрочки"}
        else:
            columns = ["№", "Совещание", "Протокол", "Решение", "Поручение", "Исполнитель", "Соисполнители",
                       "Срок", "Статус", "%", "Дата факта", "Результат", "Документы"]
            for r in sel:
                data.append([r["code"], r["meetingCode"], ("ред. %s" % r["protocolV"]) if r["protocolV"] else "—",
                             (("№%s · " % r["decisionN"]) if r["decisionN"] else "") + (r["decisionText"] or r["title"]),
                             r["title"], _uname(db, cur, r["assignee"]) or "— не назначен —",
                             ", ".join(_uname(db, cur, c) for c in r["coassignees"]) or "—",
                             _fd(r["due"]) or "— не установлен —", r["status"], r["progress"],
                             _fd(r["factDate"]) or "—", r["result"] or "—",
                             ", ".join(x["code"] for x in r["docs"]) or "—"])
            summary = [("Всего поручений", len(sel))] + \
                      [(s, sum(1 for r in sel if r["status"] == s)) for s in DIRECTIVE_STATUSES
                       if any(r["status"] == s for r in sel)] + \
                      [("Средний процент выполнения", _dir_pct(sum(r["progress"] for r in sel), 100 * len(sel)) if sel else 0)]
            chart = {"type": "pie", "labels": [s for s in DIRECTIVE_STATUSES if any(r["status"] == s for r in sel)],
                     "values": [sum(1 for r in sel if r["status"] == s) for s in DIRECTIVE_STATUSES
                                if any(r["status"] == s for r in sel)], "unit": "шт", "title": "Состояния поручений"}

    elif kind == "assignees":
        sel = _dir_report_filter(db, cur, rows, f)
        columns = ["Исполнитель", "Должность", "Всего", "Выполнено", "В работе", "На проверке", "Просрочено",
                   "Не начато", "Дисциплина, %", "Средняя просрочка, дн"]
        groups = {}
        for r in sel: groups.setdefault(r["assignee"] or "", []).append(r)
        for uid_, gr in sorted(groups.items(), key=lambda kv: _uname(db, cur, kv[0]) or "я"):
            done = sum(1 for r in gr if r["status"] in DIR_DONE_ST)
            over = [r["overdueDays"] for r in gr if r["overdueDays"] > 0]
            data.append([_uname(db, cur, uid_) or "— без исполнителя —", _role_of(db, cur, uid_), len(gr), done,
                         sum(1 for r in gr if r["status"] == "В работе"),
                         sum(1 for r in gr if r["status"] == "На проверке"),
                         len(over), sum(1 for r in gr if r["status"] in DIR_IDLE_ST),
                         _dir_pct(done, len(gr)), round(sum(over) / len(over), 1) if over else 0])
        summary = [("Исполнителей в отчёте", len(data)), ("Поручений", len(sel)),
                   ("Исполнено и принято", sum(1 for r in sel if r["status"] in DIR_DONE_ST)),
                   ("Исполнительская дисциплина, %", _dir_pct(sum(1 for r in sel if r["status"] in DIR_DONE_ST), len(sel)))]
        if data:
            chart = {"type": "bar", "labels": [r[0] for r in data], "values": [r[2] for r in data],
                     "unit": "шт", "title": "Поручений по исполнителям"}

    elif kind == "meetings":
        sel = _dir_report_filter(db, cur, rows, f)
        columns = ["Совещание", "Дата", "Протокол", "Решений", "Поручений", "Выполнено", "Просрочено", "Не начато", "Исполнение, %"]
        meetings = [m for m in db.all_ent(cur, "meeting", order="code")
                    if not f.get("meetingId") or m["id"] == f["meetingId"]]
        no_task = 0
        for m in meetings:
            gr = [r for r in sel if r["meetingId"] == m["id"]]
            decs = m.get("decisions") or []
            no_task += sum(1 for d in decs if not [x for x in dec_task_ids(d) if x in tmap])
            if not gr and not decs: continue
            if f.get("from") and (m.get("date") or "") < f["from"]: continue
            if f.get("to") and (m.get("date") or "") > f["to"]: continue
            done = sum(1 for r in gr if r["status"] in DIR_DONE_ST)
            pr = prot_of(m)
            data.append([m["code"] + " · " + m["title"], _fd(m["date"]),
                         ("ред. %s" % pr["version"]) if pr.get("version") else "не утверждён",
                         len(decs), len(gr), done, sum(1 for r in gr if r["overdueDays"] > 0),
                         sum(1 for r in gr if r["status"] in DIR_IDLE_ST), _dir_pct(done, len(gr))])
        summary = [("Совещаний в отчёте", len(data)), ("Поручений", len(sel)),
                   ("Решений без поручений", no_task),
                   ("Исполнено и принято", sum(1 for r in sel if r["status"] in DIR_DONE_ST))]

    elif kind == "projects":
        sel = _dir_report_filter(db, cur, rows, f)
        columns = ["Проект", "Наименование", "Поручений", "Выполнено", "В работе", "Просрочено", "Исполнение, %", "Трудозатраты, ч"]
        groups = {}
        for r in sel: groups.setdefault(r["projectId"] or "", []).append(r)
        for pid, gr in sorted(groups.items(), key=lambda kv: (db.get_ent(cur, "project", kv[0]) or {}).get("code", "")):
            pj = db.get_ent(cur, "project", pid) or {}
            done = sum(1 for r in gr if r["status"] in DIR_DONE_ST)
            data.append([pj.get("code", "—"), pj.get("name", "Проект не указан"), len(gr), done,
                         sum(1 for r in gr if r["status"] == "В работе"),
                         sum(1 for r in gr if r["overdueDays"] > 0), _dir_pct(done, len(gr)),
                         _dir_hours(db, cur, [r["id"] for r in gr])])
        summary = [("Проектов в отчёте", len(data)), ("Поручений", len(sel)),
                   ("Трудозатраты по поручениям, ч", _dir_hours(db, cur, [r["id"] for r in sel])),
                   ("Исполнение, %", _dir_pct(sum(1 for r in sel if r["status"] in DIR_DONE_ST), len(sel)))]

    elif kind == "period":
        lo, hi = f["from"], f["to"]
        sel = [r for r in rows if (lo <= (r["postedDate"] or "") <= hi) or (lo <= (r["factDate"] or "") <= hi)
               or (lo <= (r["due"] or "") <= hi)]
        sel = _dir_report_filter(db, cur, sel, {"meetingId": f.get("meetingId"), "projectId": f.get("projectId"),
                                               "assignee": f.get("assignee")})
        columns = ["№", "Поручение", "Исполнитель", "Постановка", "Срок", "Дата факта", "Статус", "%", "Продлений срока"]
        for r in sel:
            data.append([r["code"], r["title"], _uname(db, cur, r["assignee"]) or "— не назначен —",
                         _fd(r["postedDate"]), _fd(r["due"]) or "—", _fd(r["factDate"]) or "—",
                         r["status"], r["progress"], len(r["dueHistory"])])
        posted = [r for r in rows if lo <= (r["postedDate"] or "") <= hi]
        fact = [r for r in rows if lo <= (r["factDate"] or "") <= hi]
        accepted = [r for r in rows if (r.get("acceptance") or {}).get("verdict") == "Принято"
                    and lo <= dISO(datetime.date.fromtimestamp((r["acceptance"]["ts"] or 0) / 1000)) <= hi]
        ext = sum(1 for r in rows for h in r["dueHistory"]
                  if lo <= dISO(datetime.date.fromtimestamp((h.get("ts") or 0) / 1000)) <= hi)
        in_time = sum(1 for r in fact if (r["due"] or "") >= (r["factDate"] or ""))
        late = [r for r in rows if r["overdueDays"] > 0 and (r["due"] or "") <= hi]
        summary = [("Период", "%s — %s" % (_fd(lo), _fd(hi))), ("Поставлено поручений", len(posted)),
                   ("Исполнено (дата факта)", len(fact)), ("Принято руководителем", len(accepted)),
                   ("Исполнено в срок", in_time), ("Дисциплина исполнения, %", _dir_pct(in_time, len(fact))),
                   ("Просрочено на конец периода", len(late)), ("Продлений срока за период", ext)]
        if fact or posted:
            chart = {"type": "bar", "labels": ["Поставлено", "Исполнено", "Принято", "Просрочено"],
                     "values": [len(posted), len(fact), len(accepted), len(late)], "unit": "шт",
                     "title": "Исполнение за период"}

    else:  # unfulfilled — неисполненные решения совещаний (в том числе без созданных поручений)
        columns = ["Совещание", "Дата", "№ решения", "Решение", "Ответственный", "Срок решения",
                   "Поручение", "Состояние поручения", "Просрочка, дн"]
        meetings = [m for m in db.all_ent(cur, "meeting", order="code")
                    if not f.get("meetingId") or m["id"] == f["meetingId"]]
        no_task = 0
        for m in meetings:
            if f.get("from") and (m.get("date") or "") < f["from"]: continue
            if f.get("to") and (m.get("date") or "") > f["to"]: continue
            for i, d in enumerate(m.get("decisions") or []):
                ts = [tmap[x] for x in dec_task_ids(d) if x in tmap]
                if f.get("projectId") and not any(t["projectId"] == f["projectId"] for t in ts): continue
                if f.get("assignee") and not any(t["assignee"] == f["assignee"] or
                                                 f["assignee"] in dir_of(t)["coassignees"] for t in ts): continue
                if not ts:
                    if f.get("projectId") or f.get("assignee"): continue
                    no_task += 1
                    data.append([m["code"], _fd(m["date"]), i + 1, d.get("text", ""),
                                 _uname(db, cur, d.get("resp")) or "— не назначен —", _fd(d.get("due")),
                                 "— не создано —", "Поручение не создано",
                                 diffD(today_s, d["due"]) if d.get("due") and d["due"] < today_s else 0])
                    continue
                for t in ts:
                    st = directive_status(t)
                    if st in DIR_FIN_ST: continue
                    r = directive_row(db, cur, t)
                    data.append([m["code"], _fd(m["date"]), i + 1, d.get("text", ""),
                                 _uname(db, cur, t["assignee"]) or "— не назначен —", _fd(d.get("due")),
                                 t["code"] + " · " + t["title"], st, r["overdueDays"]])
        summary = [("Неисполненных решений", len(data)), ("Из них без поручения", no_task),
                   ("Просроченных поручений", sum(1 for r in data if isinstance(r[8], int) and r[8] > 0)),
                   ("Совещаний в отчёте", len(meetings))]

    return {"kind": kind, "name": name, "title": name, "params": f, "columns": columns, "rows": data,
            "summary": summary, "chart": chart, "total": len(data), "ts": now_ms(), "by": u["id"],
            "meta": _dir_report_meta(db, cur, f)}

def directive_report_html(rep):
    """HTML-снимок отчёта для реестра M13 (данные фиксируются на момент формирования)."""
    def esc(s):
        return (str("" if s is None else s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    h = ["<h1>%s</h1>" % esc(rep["title"])]
    h.append('<div class="rmeta">СУП-ИП · сформировано %s</div>'
             % datetime.datetime.fromtimestamp(rep["ts"] / 1000).strftime("%d.%m.%Y %H:%M"))
    h.append("<h2>Сводные показатели</h2><table><tbody>")
    for k, v in rep["summary"]: h.append("<tr><td>%s</td><td>%s</td></tr>" % (esc(k), esc(v)))
    h.append("</tbody></table>")
    h.append("<h2>%s</h2><table><thead><tr>" % esc(rep["name"]))
    h += ["<th>%s</th>" % esc(c) for c in rep["columns"]]
    h.append("</tr></thead><tbody>")
    for r in rep["rows"]:
        h.append("<tr>" + "".join("<td>%s</td>" % esc(c) for c in r) + "</tr>")
    h.append("</tbody></table>")
    if not rep["rows"]: h.append("<p>По заданному отбору записей нет.</p>")
    return "".join(h)

@reg("directive.report")
def h_directive_report(db, cur, u, p):
    """Отчёт по поручениям (ТЗ §2.11.2). save=true — снимок в реестре отчётов M13."""
    guard(db, cur, u, "meetings", "view"); mguard(db, cur, u, "reports")
    kind = (p or {}).get("kind") or "registry"
    rep = directive_report_data(db, cur, u, kind, p or {})
    saved = None
    if (p or {}).get("save"):
        guard(db, cur, u, "reports", "create")
        n = next_seq(db, cur, "report")
        saved = dict(id=uid("rp"), code="ОТ-%03d" % n, type=rep["name"], title=rep["title"], params=rep["params"],
                     ts=now_ms(), by=u["id"], status="Сформирован", html=directive_report_html(rep))
        db.save_ent(cur, "report", saved)
        db.audit(cur, "BUSINESS", "info", u["id"], "reports", "Сформирован отчёт по поручениям", "Отчёт", saved["id"],
                 {"kind": kind, "code": saved["code"], "rows": rep["total"]})
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Сформирован отчёт по поручениям", "Поручение", kind,
             {"kind": kind, "name": rep["name"], "rows": rep["total"], "params": rep["params"],
              "event": "MEETING_DIRECTIVE_REPORT"})
    return {"report": rep, "saved": saved, "kinds": [{"key": k, "name": n} for k, n in DIRECTIVE_REPORTS]}, \
        msg("Отчёт сформирован: %s" % rep["name"], "Записей: %d%s" % (rep["total"], " · снимок сохранён в M13" if saved else ""))

@reg("directive.reportKinds")
def h_directive_report_kinds(db, cur, u, p):
    guard(db, cur, u, "meetings", "view")
    return {"kinds": [{"key": k, "name": n} for k, n in DIRECTIVE_REPORTS]}, None

# ---------------- M13: отчёты ----------------
@reg("report.save")
def h_report_save(db, cur, u, p):
    guard(db, cur, u, "reports", "create")
    req(p, "type", "title", "html")
    if len(p["html"]) > 2_000_000: raise RpcError("Отчёт слишком велик")
    n = next_seq(db, cur, "report")
    r = dict(id=uid("rp"), code="ОТ-%03d" % n, type=p["type"], title=p["title"][:300], params=p.get("params", {}),
             ts=now_ms(), by=u["id"], status="Сформирован", html=p["html"])
    db.save_ent(cur, "report", r)
    db.audit(cur, "BUSINESS", "info", u["id"], "reports", "Сформирован отчёт", "Отчёт", r["id"], {"type": p["title"]})
    return r, msg("Отчёт сформирован", "Сохранён в реестре как снимок данных")

@reg("report.approve")
def h_report_approve(db, cur, u, p):
    r = get_req(db, cur, "report", p["id"]); guard(db, cur, u, "reports", "approve", r)
    if u["role"] not in ("admin", "head"): raise PermError("reports", "approve", u["role"])
    r["status"] = "Утверждён"
    db.save_ent(cur, "report", r)
    db.audit(cur, "AUDIT", "info", u["id"], "reports", "Отчёт утверждён", "Отчёт", r["id"], {"code": r["code"]})
    return r, msg("Отчёт утверждён")

# ---------------- M12: календарь ----------------
@reg("calendar.create")
def h_cal_create(db, cur, u, p):
    guard(db, cur, u, "calendar", "create")
    req(p, "title", "date"); check_date(p["date"])
    e = dict(id=uid("ce"), title=p["title"][:300], date=p["date"], time=p.get("time", ""), type="Событие",
             participants=p.get("participants", [u["id"]]), note=p.get("note", "")[:500])
    db.save_ent(cur, "calEvent", e)
    db.audit(cur, "BUSINESS", "info", u["id"], "calendar", "Создано событие календаря", "Событие", e["id"], {"title": e["title"]})
    reminders_set(db, cur, "calEvent", e, e["participants"] or [u["id"]], DEFAULT_REMINDERS, u["id"])
    return e, msg("Событие добавлено в календарь", "Напоминания участникам: за 1 день и за 1 час")

@reg("calendar.delete")
def h_cal_delete(db, cur, u, p):
    guard(db, cur, u, "calendar", "edit")
    e = get_req(db, cur, "calEvent", p["id"])
    db.del_ent(cur, "calEvent", e["id"])
    db.audit(cur, "AUDIT", "info", u["id"], "calendar", "Событие календаря удалено", "Событие", e["id"], {})
    return True, msg("Событие удалено")

# ---------------- M05: ресурсы ----------------
@reg("resource.update")
def h_resource_update(db, cur, u, p):
    guard(db, cur, u, "resources", "edit")
    req(p, "userId")
    cur.execute("SELECT * FROM users WHERE id=%s", (p["userId"],))
    row = cur.fetchone()
    if not row: raise RpcError("Пользователь не найден")
    cap = api_int(p,"capacity",default=row["capacity"],lo=1,hi=12,label="Доступность, ч/день")
    absences = row["absences"]
    if p.get("clearAbsences"): absences = []
    elif p.get("absence"):
        a = p["absence"]
        check_date(a["from"]); check_date(a["to"])
        if a["to"] < a["from"]: raise RpcError("Период недоступности задан неверно")
        absences = absences + [{"from": a["from"], "to": a["to"], "reason": a.get("reason", "Недоступен")[:100]}]
    cur.execute("UPDATE users SET capacity=%s, absences=%s WHERE id=%s", (cap, psycopg2.extras.Json(absences), p["userId"]))
    db.audit(cur, "AUDIT", "info", u["id"], "resources", "Параметры ресурса изменены", "Ресурс", p["userId"], {"capacity": cap, "absence": p.get("absence")})
    return True, msg("Параметры ресурса сохранены", "Матрица загрузки пересчитана")

# ---------------- M14: администрирование ----------------
@reg("admin.role.list")
def h_role_list(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    crs = custom_roles_of(db, cur)
    cur.execute("SELECT custom_role, COUNT(*) AS n FROM users WHERE custom_role IS NOT NULL GROUP BY custom_role")
    used = {r["custom_role"]: r["n"] for r in cur.fetchall()}
    builtin = [{"id": k, "name": v, "base": k, "builtin": True, "users": 0} for k, v in ROLES.items()]
    custom = [{"id": k, "name": c["name"], "base": c["base"], "builtin": False,
               "perms": c.get("perms", {}), "users": used.get(k, 0)} for k, c in crs.items()]
    return {"builtin": builtin, "custom": custom, "bases": [{"id": b, "name": ROLES[b]} for b in CUSTOM_ROLE_BASES]}, None

@reg("admin.role.create")
def h_role_create(db, cur, u, p):
    guard(db, cur, u, "admin", "create")
    name = api_str(p, "name", required=True, maxlen=100, label="Наименование роли").strip()
    base = p.get("base")
    if base not in CUSTOM_ROLE_BASES: raise RpcError("Базовая роль должна быть одной из: %s" % ", ".join(CUSTOM_ROLE_BASES))
    if not name: raise RpcError("Наименование роли обязательно")
    s = db.settings(cur)
    crs = s.setdefault("customRoles", {})
    if any(c["name"].lower() == name.lower() for c in crs.values()) or name.lower() in (v.lower() for v in ROLES.values()):
        raise RpcError("Роль с таким наименованием уже существует")
    rid = uid("role")
    crs[rid] = {"name": name, "base": base, "perms": {m: list(BASE_PERMS[base].get(m, [])) for m in MODULES}}
    db.save_settings(cur, s)
    db.audit(cur, "SECURITY", "info", u["id"], "admin", "Создана пользовательская роль", "Роль", rid, {"name": name, "base": base})
    return {"id": rid, "name": name, "base": base}, msg("Роль создана", name + " · поведение: " + ROLES[base])

@reg("admin.role.update")
def h_role_update(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    rid = api_str(p, "id", required=True, label="Роль")
    s = db.settings(cur); crs = s.get("customRoles", {})
    if rid not in crs: raise RpcError("Пользовательская роль не найдена", "Роль", 404, "NOT_FOUND")
    name = api_str(p, "name", default=crs[rid]["name"], maxlen=100, label="Наименование роли").strip()
    if not name: raise RpcError("Наименование роли обязательно")
    if any(k != rid and c["name"].lower() == name.lower() for k, c in crs.items()):
        raise RpcError("Роль с таким наименованием уже существует")
    crs[rid]["name"] = name
    db.save_settings(cur, s)
    db.audit(cur, "SECURITY", "info", u["id"], "admin", "Переименована пользовательская роль", "Роль", rid, {"name": name})
    return {"id": rid, "name": name}, msg("Роль переименована", name)

@reg("admin.role.delete")
def h_role_delete(db, cur, u, p):
    guard(db, cur, u, "admin", "delete")
    rid = api_str(p, "id", required=True, label="Роль")
    s = db.settings(cur); crs = s.get("customRoles", {})
    if rid not in crs: raise RpcError("Пользовательская роль не найдена", "Роль", 404, "NOT_FOUND")
    cur.execute("SELECT COUNT(*) AS n FROM users WHERE custom_role=%s", (rid,))
    if cur.fetchone()["n"]: raise RpcError("Роль назначена пользователям — сначала измените их роль")
    name = crs.pop(rid)["name"]
    db.save_settings(cur, s)
    db.audit(cur, "SECURITY", "warning", u["id"], "admin", "Удалена пользовательская роль", "Роль", rid, {"name": name})
    return True, msg("Роль удалена", name)

@reg("admin.user.create")
def h_user_create(db, cur, u, p):
    guard(db, cur, u, "admin", "create")
    req(p, "name", "login", "role")
    base, custom = resolve_role(db, cur, p["role"])
    cur.execute("SELECT COUNT(*) AS n FROM users")
    if cur.fetchone()["n"] >= MAX_USERS_ONLINE: raise RpcError("Лимит 10 пользователей (ограничение лицензии по ТЗ)")
    cur.execute("SELECT 1 FROM users WHERE login=%s", (p["login"].strip().lower(),))
    if cur.fetchone(): raise RpcError("Логин уже занят")
    colors = ["#2563eb", "#16a34a", "#ea580c", "#7c3aed", "#0891b2", "#c026d3", "#ca8a04"]
    password = p.get("password") or ("demo" if RUN_PROFILE == "demo" else "")
    password_policy(password)
    salt, h = pass_hash(password)
    access_projects = validate_access_projects(db, cur, p.get("accessProjects") or [])
    id_ = uid("u")
    cur.execute("INSERT INTO users(id,login,name,role,custom_role,position,department,capacity,color,pass_salt,pass_hash,access_projects) VALUES(%s,%s,%s,%s,%s,%s,%s,8,%s,%s,%s,%s)",
                (id_, p["login"].strip().lower(), p["name"].strip()[:100], base, custom, p.get("position", "Инженер")[:100],
                 (p.get("department") or "Инженерное подразделение")[:100],
                 colors[secrets.randbelow(len(colors))], salt, h, psycopg2.extras.Json(access_projects)))
    db.audit(cur, "SECURITY", "info", u["id"], "admin", "Создана учётная запись", "Пользователь", id_, {"login": p["login"], "role": p["role"]})
    return True, msg("Пользователь создан", "Назначьте область доступа; пароль не выводится в журнал")

@reg("admin.user.role")
def h_user_role(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    if p["id"] == u["id"]: raise RpcError("Нельзя менять роль собственной учётной записи")
    base, custom = resolve_role(db, cur, p["role"])
    cur.execute("SELECT role,custom_role FROM users WHERE id=%s", (p["id"],))
    old=cur.fetchone()
    if not old: raise RpcError("Пользователь не найден", "Пользователь", 404, "NOT_FOUND")
    cur.execute("UPDATE users SET role=%s, custom_role=%s WHERE id=%s RETURNING id", (base, custom, p["id"]))
    cur.execute("DELETE FROM sessions WHERE user_id=%s", (p["id"],))
    label = custom_roles_of(db, cur)[custom]["name"] if custom else ROLES[base]
    st=db.settings(cur); hist=st.setdefault("assignmentHistory",[])
    hist.append({"ts":now_ms(),"by":u["id"],"userId":p["id"],"before":{"role":old["role"],"customRole":old["custom_role"]},"after":{"role":base,"customRole":custom}})
    st["assignmentHistory"]=hist[-500:]; db.save_settings(cur,st)
    db.audit(cur, "SECURITY", "warning", u["id"], "admin", "Изменена роль пользователя", "Пользователь", p["id"], {"role": p["role"], "base": base, "before": {"role":old["role"],"customRole":old["custom_role"]}})
    return True, msg("Роль изменена: " + label)

@reg("admin.user.block")
def h_user_block(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    if p["id"] == u["id"]: raise RpcError("Нельзя блокировать собственную учётную запись")
    cur.execute("UPDATE users SET blocked=NOT blocked WHERE id=%s RETURNING blocked, name", (p["id"],))
    r = cur.fetchone()
    if not r: raise RpcError("Пользователь не найден")
    if r["blocked"]: cur.execute("DELETE FROM sessions WHERE user_id=%s", (p["id"],))
    db.audit(cur, "SECURITY", "warning", u["id"], "admin",
             "Учётная запись заблокирована" if r["blocked"] else "Учётная запись разблокирована", "Пользователь", p["id"], {"user": r["name"]})
    return True, msg(r["name"] + ": " + ("заблокирована" if r["blocked"] else "разблокирована"))

@reg("admin.user.password")
def h_user_password(db, cur, u, p):
    """Пароль сотрудника задаёт администратор (настройка учётной записи, забытый пароль)."""
    guard(db, cur, u, "admin", "edit")
    req(p, "id", "password")
    password_policy(p["password"])
    cur.execute("SELECT login, name FROM users WHERE id=%s", (p["id"],))
    target = cur.fetchone()
    if not target: raise RpcError("Пользователь не найден", "Пользователь", 404, "NOT_FOUND")
    # Пароль, совпадающий с логином, подбирается первым же запросом: отклоняем и здесь,
    # а не только в интерфейсе — API доступен напрямую.
    if p["password"].strip().lower() == (target["login"] or "").strip().lower():
        raise RpcError("Пароль не должен совпадать с логином", "Пароль", 400, "WEAK_PASSWORD")
    salt, h = pass_hash(p["password"])
    cur.execute("UPDATE users SET pass_salt=%s, pass_hash=%s, failed=0, lock_until=0 WHERE id=%s RETURNING id", (salt, h, p["id"]))
    if not cur.fetchone(): raise RpcError("Пользователь не найден", "Пользователь", 404, "NOT_FOUND")
    # Прежние сессии завершаются: смена пароля должна отключать того, кто знал старый.
    cur.execute("DELETE FROM sessions WHERE user_id=%s", (p["id"],))
    db.audit(cur, "SECURITY", "warning", u["id"], "admin", "Сброшен пароль пользователя", "Пользователь", p["id"], {})
    return True, msg("Пароль изменён", "Передайте пароль сотруднику: %s. Все сессии учётной записи завершены." % target["name"])

@reg("auth.password")
def h_auth_password(db, cur, u, p):
    req(p, "old", "new")
    password_policy(p["new"])
    if p["old"] == p["new"]: raise RpcError("Новый пароль должен отличаться от текущего")
    cur.execute("SELECT pass_salt, pass_hash FROM users WHERE id=%s", (u["id"],))
    r = cur.fetchone()
    if not pass_verify(p["old"], r["pass_salt"], r["pass_hash"]): raise RpcError("Текущий пароль указан неверно")
    salt, h = pass_hash(p["new"])
    cur.execute("UPDATE users SET pass_salt=%s, pass_hash=%s WHERE id=%s", (salt, h, u["id"]))
    cur.execute("DELETE FROM sessions WHERE user_id=%s", (u["id"],))
    db.audit(cur, "SECURITY", "info", u["id"], "admin", "Пользователь сменил пароль", "Пользователь", u["id"], {})
    return True, msg("Пароль изменён", "Все сессии завершены; войдите с новым паролем")

@reg("admin.perm")
def h_admin_perm(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    role, mod, op, on = p["role"], p["module"], p["op"], bool(p["on"])
    crs = custom_roles_of(db, cur)
    if role in crs:
        if mod not in MODULES or op not in OPS: raise RpcError("Некорректные параметры")
        s = db.settings(cur)
        cperms = s["customRoles"][role].setdefault("perms", {})
        cur_set = set(cperms.get(mod, []))
        cur_set.add(op) if on else cur_set.discard(op)
        if cur_set & {"create", "edit", "approve"}: cur_set.add("view")
        cperms[mod] = sorted(cur_set, key=OPS.index)
        db.save_settings(cur, s)
        db.audit(cur, "SECURITY", "info", u["id"], "admin", "Изменены права пользовательской роли", "Роль", role,
                 {"module": mod, "op": op, "on": on})
        return True, msg("Права роли обновлены", crs[role]["name"] + " · " + MODULES[mod])
    if role == "admin": raise RpcError("Роль Администратор неизменяема")
    if role not in ROLES or mod not in MODULES or op not in OPS: raise RpcError("Некорректные параметры")
    s = db.settings(cur)
    cur_set = set(s["perms"][role].get(mod, []))
    cur_set.add(op) if on else cur_set.discard(op)
    if cur_set & {"create", "edit", "approve"}: cur_set.add("view")
    s["perms"][role][mod] = sorted(cur_set, key=OPS.index)
    db.save_settings(cur, s)
    # ТТ-2 §2.14: модуль «Совещания» связан со специализированной матрицей M16 — синхронизация по умолчанию
    sync_m = ""
    if mod == "meetings":
        mp = meet_perms_of(db, cur)
        mrole = MEET_ROLE_MAP.get(role, "viewer")          # ключ матрицы M16 — роль участия (§2.14)
        base = BASE_MEETPERMS.get(mrole, [])
        link = {"view": ["view"], "create": ["create"], "edit": ["editCard"], "approve": ["approve"],
                "export": ["reports"], "delete": []}[op]
        changed = False
        # точечное снятие/установка соответствующего базового права роли (без перезаписи персональных настроек других прав)
        for mr in link:
            lst = mp.setdefault(mrole, list(base))
            if on and mr not in lst: lst.append(mr); changed = True
            if not on and mr in lst: lst.remove(mr); changed = True
        if changed:
            s = db.settings(cur); s["meetperms"] = mp; db.save_settings(cur, s)
            sync_m = " · синхронизировано с матрицей M16"
    db.audit(cur, "SECURITY", "warning", u["id"], "admin", "Изменена матрица прав", "Права", role, {"role": role, "module": mod, "op": op, "on": on})
    return True, msg("Права обновлены: %s · %s%s" % (ROLES[role], MODULES[mod], sync_m))

@reg("admin.meetperm")
def h_admin_meetperm(db, cur, u, p):
    """Матрица прав M16 (§2.14): 12 прав × 8 ролей, настраивается независимо от должностной роли."""
    guard(db, cur, u, "admin", "edit")
    role, right, on = p["role"], p["right"], bool(p["on"])
    if role not in MEET_ROLES8: raise RpcError("Неизвестная роль совещаний: %s" % role)
    if right not in MR: raise RpcError("Неизвестное право совещаний: %s" % right)
    if role == "admin": raise RpcError("Роль Администратор неизменяема")
    mp = meet_perms_of(db, cur)
    cur_set = set(mp.get(role, []))
    cur_set.add(right) if on else cur_set.discard(right)
    if cur_set & {"create", "editCard", "agenda", "protocolEdit", "approveRoute", "approve",
                  "decisions", "directives", "control", "templates"}:
        cur_set.add("view")
    mp[role] = sorted(cur_set, key=MR.index)
    s = db.settings(cur); s["meetperms"] = mp; db.save_settings(cur, s)
    db.audit(cur, "SECURITY", "warning", u["id"], "meetings", "Изменена матрица прав совещаний",
             "Права M16", role, {"role": role, "right": right, "on": on})
    return mp, msg("Права M16 обновлены: %s · %s" % (MEET_ROLES8[role], dict(MEET_RIGHTS)[right]))

@reg("admin.meetperm.get")
def h_admin_meetperm_get(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    return {"roles": MEET_ROLES8, "rights": [{"id": k, "name": v} for k, v in MEET_RIGHTS],
            "map": MEET_ROLE_MAP, "matrix": meet_perms_of(db, cur)}, msg("Матрица прав M16")

@reg("admin.dict.add")
def h_dict_add(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    s = db.settings(cur)
    if p["dict"] not in s["dicts"]: raise RpcError("Неизвестный справочник")
    req(p, "value")
    s["dicts"][p["dict"]].append(p["value"][:100])
    db.save_settings(cur, s)
    db.audit(cur, "AUDIT", "info", u["id"], "admin", "Справочник пополнен", "Справочник", p["dict"], {"value": p["value"]})
    return True, msg("Элемент добавлен")

@reg("admin.dict.remove")
def h_dict_remove(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    s = db.settings(cur)
    if p["dict"] not in s["dicts"]: raise RpcError("Неизвестный справочник")
    idx = api_int(p,"index",lo=0,label="Индекс")
    if idx >= len(s["dicts"][p["dict"]]): raise RpcError("Индекс вне справочника")
    v = s["dicts"][p["dict"]].pop(idx)
    db.save_settings(cur, s)
    db.audit(cur, "AUDIT", "warning", u["id"], "admin", "Элемент справочника удалён", "Справочник", p["dict"], {"value": v})
    return True, msg("Элемент удалён", "Существующие записи сохраняют прежнее значение")

@reg("admin.sys")
def h_admin_sys(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    s = db.settings(cur)
    s["wip"] = api_int(p,"wip",default=s["wip"],lo=1,hi=20,label="WIP-лимит")
    s["sessionMin"] = api_int(p,"sessionMin",default=s["sessionMin"],lo=5,hi=480,label="Тайм-аут сессии, мин")
    s["loadWarn"] = api_int(p,"loadWarn",default=s["loadWarn"],lo=50,hi=100,label="Порог предупреждения, %")
    s["loadOver"] = api_int(p,"loadOver",default=s["loadOver"],lo=80,hi=200,label="Порог перегрузки, %")
    s["auditRetentionDays"] = api_int(p,"auditRetentionDays",default=s.get("auditRetentionDays",365),lo=30,hi=3650,label="Хранение журнала, дн")
    keys=("wip","sessionMin","loadWarn","loadOver","auditRetentionDays")
    before={k:db.settings(cur).get(k) for k in keys}
    after={k:s[k] for k in keys}
    if before!=after:
        hist=s.setdefault("settingsHistory",[])
        hist.append({"ts":now_ms(),"by":u["id"],"before":before,"after":after})
        s["settingsHistory"]=hist[-200:]
    db.save_settings(cur, s)
    db.audit(cur, "AUDIT", "info", u["id"], "admin", "Системные параметры изменены", "Система", "", after)
    return True, msg("Параметры сохранены", "WIP-лимит, пороги загрузки и политика журнала применяются немедленно")

@reg("admin.settings.history")
def h_admin_settings_history(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    s=db.settings(cur) or {}
    return {"items": list(reversed(s.get("settingsHistory",[])))[:200]}, None

@reg("admin.sessions")
def h_admin_sessions(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    cur.execute("SELECT s.token,s.user_id,s.created,s.last_seen,u.login,u.name FROM sessions s JOIN users u ON u.id=s.user_id ORDER BY s.last_seen DESC")
    items=[]
    for r in cur.fetchall():
        items.append({"id":hashlib.sha256(r["token"].encode()).hexdigest(),"userId":r["user_id"],"login":r["login"],
                      "name":r["name"],"created":r["created"],"lastSeen":r["last_seen"]})
    return {"items":items}, None

@reg("admin.session.revoke")
def h_admin_session_revoke(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    sid=str(p.get("id") or "")
    if not re.fullmatch(r"[0-9a-f]{64}",sid): raise RpcError("Некорректный идентификатор сессии")
    cur.execute("SELECT token,user_id FROM sessions")
    target=None
    for r in cur.fetchall():
        if hashlib.sha256(r["token"].encode()).hexdigest()==sid: target=r; break
    if not target: raise RpcError("Сессия не найдена","Сессии",404,"NOT_FOUND")
    cur.execute("DELETE FROM sessions WHERE token=%s",(target["token"],))
    db.audit(cur,"SECURITY","warning",u["id"],"admin","Сессия завершена администратором","Сессия",target["user_id"],{"sessionId":sid})
    return True, msg("Сессия завершена")

@reg("admin.org")
def h_admin_org(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    s=db.settings(cur) or {}
    org=s.get("org") or {}
    if not org:
        cur.execute("SELECT DISTINCT department FROM users WHERE department<>'' ORDER BY department")
        org={"departments":[r["department"] for r in cur.fetchall()],"groups":[]}
    return {"departments":org.get("departments",[]),"groups":org.get("groups",[])}, None

@reg("admin.org.save")
def h_admin_org_save(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    deps=p.get("departments"); groups=p.get("groups")
    if not isinstance(deps,list) or not isinstance(groups,list): raise RpcError("departments и groups должны быть списками")
    def clean(xs):
        out=[]
        for x in xs:
            v=str(x or "").strip()[:100]
            if v and v not in out: out.append(v)
        return out[:200]
    s=db.settings(cur); before=s.get("org") or {}
    s["org"]={"departments":clean(deps),"groups":clean(groups)}
    db.save_settings(cur,s)
    db.audit(cur,"AUDIT","info",u["id"],"admin","Оргструктура изменена","Оргструктура","",{"before":before,"after":s["org"]})
    return s["org"], msg("Оргструктура сохранена")

@reg("admin.modules")
def h_admin_modules(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    s=db.settings(cur) or {}; disabled=set(s.get("modulesDisabled") or [])
    return {"items":[{"key":k,"code":v,"enabled":k not in disabled} for k,v in MODULES.items()]}, None

@reg("admin.module.set")
def h_admin_module_set(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    mod=str(p.get("module") or "")
    if mod not in MODULES: raise RpcError("Неизвестный модуль")
    if mod=="admin": raise RpcError("Служебный модуль admin нельзя отключить")
    enabled=bool(p.get("enabled"))
    s=db.settings(cur); disabled=set(s.get("modulesDisabled") or [])
    disabled.discard(mod) if enabled else disabled.add(mod)
    s["modulesDisabled"]=sorted(disabled)
    db.save_settings(cur,s)
    db.invalidate_state_cache()
    db.audit(cur,"SECURITY","warning",u["id"],"admin","Модуль включён" if enabled else "Модуль отключён","Модуль",mod,{"enabled":enabled,"dataRetained":True})
    return {"module":mod,"enabled":enabled}, msg("Модуль %s" % ("включён" if enabled else "отключён"), "Данные сохранены")

@reg("admin.services")
def h_admin_services(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    cur.execute("SELECT 1")
    db_ok=cur.fetchone() is not None
    sched=any(getattr(t,"name","")=="notif-scheduler" and t.is_alive() for t in threading.enumerate())
    return {"items":[
        {"name":"HTTP/RPC-сервер","status":"running","detail":"%s:%s" % (getattr(db,"host",""),getattr(db,"port",""))},
        {"name":"PostgreSQL","status":"running" if db_ok else "error","detail":"соединение проверено"},
        {"name":"Планировщик уведомлений","status":"running" if sched else "stopped","detail":"интервал 30 с"},
        {"name":"Файловые журналы","status":"running" if LOG_STATE.get("ready") else "error","detail":LOG_DIR},
        {"name":"TLS","status":"enabled" if TLS_ON else "disabled","detail":"профиль %s" % RUN_PROFILE},
    ]}, None

@reg("admin.assignment.history")
def h_admin_assignment_history(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    s=db.settings(cur) or {}
    items=s.get("assignmentHistory",[])
    if p.get("userId"): items=[x for x in items if x.get("userId")==p["userId"]]
    return {"items":list(reversed(items))[:200]}, None

@reg("admin.logs")
def h_admin_logs(db, cur, u, p):
    """Файловые журналы для M14: список, последние строки, каталог и уровень (ТЗ §15)."""
    guard(db, cur, u, "admin", "view")
    files = log_files()
    name = p.get("name") or "supip.log"
    lines = log_tail(name, p.get("lines", 300)) if any(f["name"] == name for f in files) else []
    return {"files": files, "name": name, "lines": lines, "dir": LOG_DIR,
            "level": LOG_STATE["level"], "exists": any(f["name"] == name for f in files)}, None

# ---------------- M15: каталог событий (этап 3, LOG-01) ----------------
# Каталог категорий и типовых событий по модулям: используется журналом M15 для фильтров
# и расшифровки, а также испытаниями полноты аудита (audit_test.py).
EVENT_CATALOG = {
    "AUDIT": {"name": "Изменения данных", "desc": "Создание, изменение и удаление записей; before/after в деталях",
              "modules": ["portfolio", "tasks", "risks", "docs", "calcs", "time", "meetings", "calendar", "resources", "admin", "builder"]},
    "BUSINESS": {"name": "Бизнес-операции", "desc": "Workflow статусов, совещания, поручения, экспорт, отчёты",
                 "modules": ["portfolio", "tasks", "meetings", "docs", "reports", "time", "risks", "calcs"]},
    "TECH": {"name": "Системные события", "desc": "Запуск, миграции, диагностика, ошибки сервера и интерфейса",
             "modules": ["admin", "dash", "meetings"]},
    "SECURITY": {"name": "Безопасность и доступ", "desc": "Вход, отказы прав, смена паролей и ролей, блокировки",
                 "modules": ["admin", "dash", "portfolio", "tasks", "meetings", "docs", "reports"]},
    "INTEGRATION": {"name": "Обмен и интеграция", "desc": "Экспорт документов, расчёты, клиентские события обмена",
                    "modules": ["docs", "reports", "calcs", "dash", "portfolio", "tasks", "meetings"]},
}
EVENT_KINDS = [
    ("AUDIT", "portfolio", "Создан проект / Проект изменён / Проект удалён"),
    ("AUDIT", "tasks", "Задача изменена / Статус задачи изменён / Прогресс задачи изменён"),
    ("AUDIT", "risks", "Оценка риска изменена / Мероприятие риска / Риск реализован"),
    ("AUDIT", "time", "Трудозатраты изменены / Статус трудозатрат"),
    ("AUDIT", "meetings", "Совещание изменено / Решение изменено / Карточка поручения изменена"),
    ("BUSINESS", "meetings", "Создано совещание / Зафиксировано решение / Создано поручение / Протокол утверждён"),
    ("BUSINESS", "docs", "Документ загружен / Загружена новая версия / Статус документа"),
    ("BUSINESS", "reports", "Сформирован отчёт / Выгружен документ"),
    ("SECURITY", "admin", "Вход в систему / Отказано в операции / Сброшен пароль / Изменена роль"),
    ("TECH", "admin", "Миграции БД применены / Диагностика / Демо-данные восстановлены"),
    ("INTEGRATION", "calcs", "Расчёт выполнен / Расчёт проверен"),
]

@reg("audit.catalog")
def h_audit_catalog(db, cur, u, p):
    """Каталог событий M15: категории, уровни, модули и типовые события с фактическими счётчиками."""
    guard(db, cur, u, "journal", "view")
    cur.execute("SELECT cat, module, COUNT(*) AS n FROM events GROUP BY cat, module")
    counts = {}
    for r in cur.fetchall():
        counts.setdefault(r["cat"], {})[r["module"]] = r["n"]
    cur.execute("SELECT COUNT(*) AS n FROM events")
    total = cur.fetchone()["n"]
    return {"categories": EVENT_CATALOG, "levels": ["info", "warning", "error"],
            "modules": MODULES, "kinds": [{"cat": c, "module": m, "actions": a} for c, m, a in EVENT_KINDS],
            "counts": counts, "total": total,
            "retention": "Журнал в БД — последние 800 событий в состоянии клиента; архивные копии не удаляют первичные записи; файловые журналы — ротация 10 МБ × 5"}, None

def _audit_event_out(r, u, db, cur):
    perms = role_perms_of(db, cur, u) or {}
    if "view" not in perms.get(r["module"], []): return None
    if u["role"] not in ("admin", "head") and r["user_id"] != u["id"]: return None
    d = r.get("details") or {}
    if u["role"] not in ("admin", "head"):
        d = {k:v for k,v in d.items() if k not in ("ip","login","password","token")}
    return {"id": r["id"], "seq": r["seq"], "ts": r["ts"], "cat": r["cat"], "level": r["level"],
            "user": r["user_id"], "module": r["module"], "action": r["action"], "obj": r["obj"],
            "objId": r["obj_id"], "details": d, "correlationId": r.get("correlation_id") or "",
            "prevHash": r.get("prev_hash") or "", "hash": r.get("hash") or ""}

def _audit_where(p, alias="e"):
    where=[]; args=[]
    if p.get("from"): where.append(alias+".ts >= %s"); args.append(api_int(p,"from",lo=0,label="from"))
    if p.get("to"): where.append(alias+".ts <= %s"); args.append(api_int(p,"to",lo=0,label="to"))
    if p.get("cat"): where.append(alias+".cat = %s"); args.append(str(p["cat"])[:30])
    if p.get("module"): where.append(alias+".module = %s"); args.append(str(p["module"])[:30])
    if p.get("user"): where.append(alias+".user_id = %s"); args.append(str(p["user"])[:50])
    if p.get("level"): where.append(alias+".level = %s"); args.append(str(p["level"])[:20])
    if p.get("correlationId"): where.append(alias+".correlation_id = %s"); args.append(str(p["correlationId"])[:100])
    if p.get("q"):
        where.append("(alias.action ILIKE %s OR alias.obj ILIKE %s OR alias.obj_id ILIKE %s OR alias.details::text ILIKE %s)".replace("alias",alias))
        q="%"+str(p["q"])[:200]+"%"; args += [q,q,q,q]
    return (" WHERE "+" AND ".join(where) if where else ""), args

@reg("audit.search")
def h_audit_search(db, cur, u, p):
    guard(db, cur, u, "journal", "view")
    limit = api_int(p, "limit", default=200, lo=1, hi=1000, label="limit")
    where, args = _audit_where(p)
    cur.execute("SELECT * FROM events e"+where+" ORDER BY e.seq DESC LIMIT %s", args+[limit])
    items=[]
    for r in cur.fetchall():
        o=_audit_event_out(dict(r),u,db,cur)
        if o: items.append(o)
    archives=[]
    if p.get("includeArchives"):
        cur.execute("SELECT * FROM audit_archives ORDER BY to_ts DESC LIMIT 100")
        for a in cur.fetchall():
            evs=a["events"] if isinstance(a["events"],list) else json.loads(a["events"])
            if _sha_bytes(json.dumps(evs,ensure_ascii=False,sort_keys=True,default=str).encode()) != a["sha256"]:
                raise RpcError("Архивная копия повреждена: %s" % a["id"], "Журнал", 409, "AUDIT_ARCHIVE_CORRUPT")
            for r in evs:
                # применяем те же фильтры к снимку
                ok=True
                for k,col in (("cat","cat"),("module","module"),("user","user_id"),("level","level"),("correlationId","correlation_id")):
                    if p.get(k) and str(r.get(col,"")) != str(p[k]): ok=False
                if p.get("from") and r.get("ts",0)<int(p["from"]): ok=False
                if p.get("to") and r.get("ts",0)>int(p["to"]): ok=False
                if p.get("q") and str(p["q"]).lower() not in json.dumps(r,ensure_ascii=False).lower(): ok=False
                if not ok: continue
                o=_audit_event_out(r,u,db,cur)
                if o: o["archiveId"]=a["id"]; archives.append(o)
    return {"items": items, "archives": archives, "limit": limit}, None

@reg("audit.chain")
def h_audit_chain(db, cur, u, p):
    guard(db, cur, u, "journal", "view")
    cid=str(p.get("correlationId") or "")[:100]
    eid=str(p.get("eventId") or "")[:50]
    if not cid and not eid: raise RpcError("Укажите correlationId или eventId")
    if eid:
        cur.execute("SELECT correlation_id FROM events WHERE id=%s",(eid,))
        r=cur.fetchone()
        if not r: raise RpcError("Событие не найдено","Журнал",404,"NOT_FOUND")
        cid=r["correlation_id"]
    if not cid: raise RpcError("У события нет correlationId","Журнал",409,"NO_CORRELATION")
    cur.execute("SELECT * FROM events WHERE correlation_id=%s ORDER BY seq",(cid,))
    items=[o for r in cur.fetchall() if (o:=_audit_event_out(dict(r),u,db,cur))]
    return {"correlationId":cid,"items":items,"complete":bool(items)}, None

@reg("audit.integrity")
def h_audit_integrity(db, cur, u, p):
    guard(db, cur, u, "journal", "view")
    lo=api_int(p,"fromSeq",default=1,lo=1,label="fromSeq")
    hi=api_int(p,"toSeq",default=0,lo=0,label="toSeq")
    cur.execute("SELECT * FROM events WHERE seq>=%s"+(" AND seq<=%s" if hi else "")+" ORDER BY seq", [lo]+([hi] if hi else []))
    rows=[dict(r) for r in cur.fetchall()]
    initial=""
    if lo>1:
        cur.execute("SELECT hash FROM events WHERE seq<%s ORDER BY seq DESC LIMIT 1",(lo,))
        r=cur.fetchone(); initial=r["hash"] if r else ""
    v=verify_audit_rows(rows,initial)
    cp=audit_checkpoint(); cp_ok=True; cp_reason=""
    if cp:
        cur.execute("SELECT seq,hash FROM events WHERE seq=%s",(cp["seq"],))
        r=cur.fetchone()
        if not r or r["hash"]!=cp["hash"]: cp_ok=False; cp_reason="CHECKPOINT_MISMATCH"
    else: cp_reason="CHECKPOINT_ABSENT"
    v["checkpoint"]={"present":bool(cp),"ok":cp_ok,"reason":cp_reason,"seq":cp.get("seq") if cp else None}
    v["ok"]=v["ok"] and cp_ok
    if v["ok"] and rows and u["role"] in ("admin","head"): save_audit_checkpoint(rows[-1])
    db.audit(cur,"TECH","info" if v["ok"] else "error",u["id"],"journal","Проверка целостности журнала","Журнал","",{"checked":v["checked"],"ok":v["ok"],"errors":v["errors"][:20]})
    return v, msg("Целостность журнала проверена" if v["ok"] else "Обнаружено нарушение целостности", "%d записей" % v["checked"], "ok" if v["ok"] else "warn")

@reg("audit.archive")
def h_audit_archive(db, cur, u, p):
    guard(db, cur, u, "admin", "edit")
    s=db.settings(cur); days=api_int(s,"auditRetentionDays",default=365,lo=30,hi=3650,label="auditRetentionDays") if isinstance(s,dict) else 365
    cutoff=now_ms()-days*DAY*1000
    before=api_int(p,"beforeTs",default=cutoff,lo=0,label="beforeTs") if p.get("beforeTs") is not None else cutoff
    reason=str(p.get("reason") or "").strip()[:300]
    if before>cutoff and not reason: raise RpcError("Для архивации свежее политики хранения укажите reason")
    cur.execute("SELECT * FROM events WHERE ts<=%s ORDER BY seq",(before,))
    rows=[dict(r) for r in cur.fetchall()]
    if not rows: return {"id":None,"count":0}, msg("Нет событий для архивации")
    raw=json.dumps(rows,ensure_ascii=False,sort_keys=True,default=str).encode("utf-8")
    aid=uid("aa")
    cur.execute("INSERT INTO audit_archives(id,created_at,created_by,from_ts,to_ts,reason,events,sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                (aid,now_ms(),u["id"],rows[0]["ts"],rows[-1]["ts"],reason or "Политика хранения",psycopg2.extras.Json(rows),_sha_bytes(raw)))
    if rows: save_audit_checkpoint(rows[-1])
    db.audit(cur,"TECH","info",u["id"],"journal","Создана архивная копия журнала","Журнал",aid,{"count":len(rows),"beforeTs":before,"reason":reason,"primaryRetained":True})
    return {"id":aid,"count":len(rows),"fromTs":rows[0]["ts"],"toTs":rows[-1]["ts"],"primaryRetained":True}, msg("Архивная копия создана","Первичные записи сохранены")

@reg("audit.archives")
def h_audit_archives(db, cur, u, p):
    guard(db, cur, u, "journal", "view")
    cur.execute("SELECT id,created_at,created_by,from_ts,to_ts,reason,sha256,jsonb_array_length(events) AS n FROM audit_archives ORDER BY created_at DESC LIMIT 200")
    return {"items":[dict(r) for r in cur.fetchall()]}, None

@reg("admin.diag")
def h_admin_diag(db, cur, u, p):
    guard(db, cur, u, "admin", "view")
    cur.execute("SELECT COUNT(*) AS n FROM tasks t LEFT JOIN projects pr ON t.project_id=pr.id WHERE t.project_id IS NOT NULL AND pr.id IS NULL")
    orphan_tasks = cur.fetchone()["n"]
    cur.execute("SELECT COUNT(*) AS n FROM time_entries")
    ntime = cur.fetchone()["n"]
    checks = [("Соединение с PostgreSQL", True), ("Ссылочная целостность задач", orphan_tasks == 0),
              ("Записи трудозатрат доступны", ntime >= 0), ("Матрица прав заполнена", len(db.settings(cur)["perms"]) == 5),
              ("Матрица прав M16 12×8", len(meet_perms_of(db, cur)) == 8 and all(len(v) <= 12 for v in meet_perms_of(db, cur).values()) and set(meet_perms_of(db, cur)) == set(MEET_ROLES8))]
    for name, okv in checks:
        db.audit(cur, "TECH", "info" if okv else "error", u["id"], "admin", "Диагностика: " + name, "Система", "", {"ok": okv})
    bad = sum(1 for _, okv in checks if not okv)
    return {"checks": checks}, msg("Диагностика завершена", "%d проверок, ошибок: %d · отчёт в журнале TECH" % (len(checks), bad), "ok" if not bad else "warn")

@reg("admin.reset")
def h_admin_reset(db, cur, u, p):
    if RUN_PROFILE != "demo": raise RpcError("Сброс к демо-набору запрещён в рабочем профиле", "Безопасность", 403, "DEMO_ONLY")
    guard(db, cur, u, "admin", "delete")
    db.invalidate_state_cache()
    cur.execute("SELECT token, user_id, created FROM sessions")
    keep_sessions = cur.fetchall()
    for tbl in DEEP_TABLES + ["dashboards","metrics","notifications","reminders","meeting_tasks","doc_versions","docs","calcs","time_entries","tasks","risks","meetings","projects","cal_events","reports","audit_archives","events","settings","templates","users"]:
        cur.execute("DELETE FROM " + tbl)
    cur.execute("DELETE FROM sessions WHERE user_id NOT IN (SELECT id FROM users)")
    try: os.remove(audit_checkpoint_path())
    except OSError: pass
    conn = cur.connection
    conn.commit()
    seed(db)
    ensure_base_templates(db)
    # Файловое хранилище приводится в соответствие с БД: файлы удалённых записей
    # (осиротевшие) не должны накапливаться между прогонами и раздувать резервную копию.
    purged = purge_orphan_files(db, cur)
    for s in keep_sessions:
        cur.execute("SELECT 1 FROM users WHERE id=%s AND NOT blocked", (s["user_id"],))
        if cur.fetchone():
            cur.execute("INSERT INTO sessions(token,user_id,created,last_seen) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        (s["token"], s["user_id"], s["created"], now_ms()))
    cur.execute("SELECT 1 FROM users WHERE id=%s", (u["id"],))
    if not cur.fetchone(): raise RpcError("Демо-данные восстановлены; войдите заново", "Сессия сброшена", 401, "RESEED")
    db.audit(cur, "TECH", "warning", u["id"], "admin", "Демо-данные восстановлены из эталонного набора", "БД", "",
             {"orphanFilesPurged": purged})
    return True, msg("Демо-данные восстановлены", "База пересоздана из эталонного набора")

# ---------------- M17: конструктор дашбордов ----------------
@reg("builder.set")
def h_builder_set(db, cur, u, p):
    guard(db, cur, u, "builder", "edit")
    keys = p.get("keys", [])
    if not isinstance(keys, list) or any(k not in WIDGET_KEYS for k in keys):
        raise RpcError("Некорректный состав виджетов", "Некорректный состав виджетов", 400, "PANEL_INVALID")
    # Главный дашборд нельзя закрыть полностью и нельзя собрать из повторов: иначе панель
    # молча пустеет или дублирует один и тот же виджет (AT-17).
    if not keys:
        raise RpcError("Оставьте на панели хотя бы один виджет", "Панель не может быть пустой", 400, "PANEL_EMPTY")
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise RpcError("Виджеты не должны повторяться: %s" % ", ".join(dup), "Повтор виджетов на панели", 400, "PANEL_DUPLICATE")
    s = db.settings(cur); s["widgets"][u["id"]] = keys; db.save_settings(cur, s)
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Изменён состав дашборда", "Дашборд", u["id"], {"keys": keys})
    return True, msg("Панель сохранена", "Главный дашборд M00 обновлён")

@reg("builder.preset")
def h_builder_preset(db, cur, u, p):
    guard(db, cur, u, "builder", "edit")
    s = db.settings(cur); s["widgets"].pop(u["id"], None); db.save_settings(cur, s)
    db.audit(cur, "AUDIT", "info", u["id"], "builder", "Восстановлен профиль роли", "Дашборд", u["id"], {"role": u["role"]})
    return True, msg("Применён профиль роли «%s»" % ROLES[u["role"]], "Персональные настройки сброшены")

# ---------------- Журналирование клиентских событий (экспорт, печать, ошибки UI) ----------------
@reg("client.log")
def h_client_log(db, cur, u, p):
    cat = p.get("cat", "INTEGRATION")
    if cat not in ("TECH", "INTEGRATION", "AUDIT"): raise RpcError("Категория недоступна клиенту")
    level = p.get("level", "info")
    if level not in ("info", "warning", "error"): level = "info"
    mod = p.get("module", "dash")
    if mod not in MODULES: mod = "dash"
    details = p.get("details") or {}
    if not isinstance(details, dict): raise RpcError("details должен быть объектом")
    if p.get("correlationId"): details["correlationId"] = str(p["correlationId"])[:100]
    db.audit(cur, cat, level, u["id"], mod, str(p.get("action", ""))[:300], str(p.get("obj", ""))[:100], str(p.get("objId", ""))[:50], details)
    return True, None

# ---------------- Экспорт документов: DOCX / XLSX / PDF / CSV / HTML (ТЗ §25) ----------------
# Генератор — docgen.py (только stdlib, встроенные шрифты, кириллица). Право «export»
# проверяется сервером для каждого документа; событие фиксируется в M15.

EXPORT_KINDS = {
    "portfolio": ("portfolio", "Портфель проектов"),
    "project":   ("portfolio", "Паспорт проекта"),
    "tasks":     ("tasks", "Реестр задач"),
    "gantt":     ("gantt", "Календарный график"),
    "resources": ("resources", "Загрузка ресурсов"),
    "time":      ("time", "Табель трудозатрат"),
    "risks":     ("risks", "Реестр рисков"),
    "calc":      ("calcs", "Протокол расчёта"),
    "meeting":   ("meetings", "Протокол совещания"),
    "directives": ("meetings", "Отчёт по поручениям"),
    "decisions": ("meetings", "Реестр решений"),
    "decision":  ("meetings", "Карточка решения"),
    "report":    ("reports", "Отчёт"),
    "journal":   ("journal", "Журнал событий"),
    "dashboard": ("analytics", "Панель показателей"),
}
EXPORT_FORMATS = ("docx", "xlsx", "pdf", "csv", "html")

def _fd(s):
    """Дата в русском формате для документов."""
    try: return datetime.date.fromisoformat(str(s)).strftime("%d.%m.%Y")
    except Exception: return str(s or "")

def _uname(db, cur, user_id):
    if not user_id: return ""
    cur.execute("SELECT name FROM users WHERE id=%s", (user_id,))
    r = cur.fetchone()
    return r["name"] if r else ""

def _pname(db, cur, pid):
    if not pid: return ""
    cur.execute("SELECT code, name FROM projects WHERE id=%s", (pid,))
    r = cur.fetchone()
    return "%s · %s" % (r["code"], r["name"]) if r else ""

def _proj_progress(db, cur, pid):
    cur.execute("SELECT COALESCE(SUM(plan_hours*progress),0) AS a, COALESCE(SUM(plan_hours),0) AS b FROM tasks WHERE project_id=%s", (pid,))
    r = cur.fetchone()
    return int(round(r["a"] / r["b"])) if r["b"] else 0

def _proj_hours(db, cur, pid):
    cur.execute("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries WHERE project_id=%s AND status<>'Отклонена'", (pid,))
    return round(float(cur.fetchone()["h"]), 1)

def _export_meta(db, cur, u, extra=None):
    m = [("Система", "%s v%s" % (APP_NAME, VERSION)),
         ("Сформировал", "%s (%s)" % (u["name"], ROLES.get(u["role"], u["role"]))),
         ("Дата формирования", datetime.datetime.now().strftime("%d.%m.%Y %H:%M"))]
    return m + list(extra or [])

def scoped_ent(db, cur, user, kind, order="code"):
    return [o for o in db.all_ent(cur, kind, order) if object_visible(db, cur, user, kind, o)]

def build_export(db, cur, u, kind, id_="", params=None):
    """Строит документ в единой модели docgen.Document. Право export проверяется здесь же."""
    params = params or {}
    if kind not in EXPORT_KINDS: raise RpcError("Неизвестный вид документа: %s" % kind, "Экспорт", 404, "UNKNOWN_EXPORT")
    mod, label = EXPORT_KINDS[kind]
    guard(db, cur, u, mod, "export")
    if docgen is None: raise RpcError("Генератор документов недоступен (docgen.py)", "Экспорт", 500, "NO_DOCGEN")
    D = docgen.Document

    if kind == "portfolio":
        projects = scoped_ent(db, cur, u, "project")
        d = D("Портфель проектов инженерного подразделения", subtitle="Реестр проектов с показателями хода выполнения",
              meta=_export_meta(db, cur, u, [("Проектов", len(projects))]))
        d.toc = True
        rows = []
        for p in projects:
            rows.append([p["code"], p["name"], p["cat"], p["status"], _uname(db, cur, p["pm"]),
                         _fd(p["start"]), _fd(p["end"]), _proj_progress(db, cur, p["id"]),
                         p["budgetHours"], _proj_hours(db, cur, p["id"])])
        d.h1("1. Реестр проектов")
        d.table(["Код", "Наименование", "Категория", "Статус", "Руководитель", "Начало", "Окончание",
                 "Прогресс, %", "План, чел·ч", "Факт, чел·ч"], rows,
                widths=[1, 3, 1.4, 1.4, 1.6, 1, 1, 0.9, 0.9, 0.9],
                aligns=[None, None, None, None, None, None, None, "right", "right", "right"],
                title="Портфель", total=["Итого", "", "", "", "", "", "", "",
                                         sum(p["budgetHours"] for p in projects),
                                         round(sum(_proj_hours(db, cur, p["id"]) for p in projects), 1)])
        act = [p for p in projects if p["status"] in ("Выполняется", "Требует внимания", "Приостановлен")]
        d.h1("2. Структура портфеля")
        by_status = {}
        for p in projects: by_status[p["status"]] = by_status.get(p["status"], 0) + 1
        d.chart("pie", list(by_status), list(by_status.values()), title="Проекты по статусам", unit="шт")
        d.chart("bar", [p["code"] for p in act], [_proj_progress(db, cur, p["id"]) for p in act],
                title="Прогресс активных проектов", unit="%")
        d.h1("3. Основания и примечания")
        d.p("Данные выгружены из единой базы СУП-ИП (PostgreSQL). Прогресс проекта рассчитан как средневзвешенный "
            "по плановой трудоёмкости задач; фактические трудозатраты — сумма подтверждённых списаний M06.")
        return d, "portfel_proektov"

    if kind == "project":
        p = db.get_ent(cur, "project", id_)
        if not p: raise RpcError("Проект не найден", "Экспорт", 404, "NOT_FOUND")
        guard(db, cur, u, "portfolio", "export", p)
        tasks = [t for t in scoped_ent(db, cur, u, "task") if t["projectId"] == id_]
        risks = [r for r in scoped_ent(db, cur, u, "risk") if r["projectId"] == id_]
        docs_ = [x for x in scoped_ent(db, cur, u, "doc") if x["projectId"] == id_]
        calcs = [c for c in scoped_ent(db, cur, u, "calc") if c["projectId"] == id_]
        d = D("Паспорт проекта %s" % p["code"], subtitle=p["name"],
              meta=_export_meta(db, cur, u, [("Код проекта", p["code"]), ("Категория", p["cat"]), ("Статус", p["status"])]))
        d.toc = True
        d.h1("1. Общие сведения")
        d.kv([("Наименование", p["name"]), ("Категория", p["cat"]), ("Статус", p["status"]),
              ("Руководитель проекта", _uname(db, cur, p["pm"])),
              ("Начало", _fd(p["start"])), ("Окончание", _fd(p["end"])),
              ("Бюджет трудоёмкости, чел·ч", p["budgetHours"]),
              ("Команда", ", ".join(_uname(db, cur, x) for x in (p["team"] or []))),
              ("Прогресс, %", _proj_progress(db, cur, id_)), ("Факт трудозатрат, чел·ч", _proj_hours(db, cur, id_))])
        if p["desc"]: d.p(p["desc"])
        if p.get("baseline"):
            b = p["baseline"]
            d.h2("1.1. Базовый план")
            d.kv([("Начало (базовый план)", _fd(b.get("start"))), ("Окончание (базовый план)", _fd(b.get("end"))),
                  ("Зафиксирован", datetime.datetime.fromtimestamp((p.get("baselineAt") or 0) / 1000).strftime("%d.%m.%Y %H:%M") if p.get("baselineAt") else "")])
        d.h1("2. Задачи проекта")
        d.table(["Код", "Задача", "Тип", "Статус", "Исполнитель", "Начало", "Окончание", "План, ч", "Прогресс, %"],
                [[t["code"], t["title"], t["type"], t["status"], _uname(db, cur, t["assignee"]),
                  _fd(t["start"]), _fd(t["end"]), t["planHours"], t["progress"]] for t in tasks],
                widths=[1, 3, 1, 1.4, 1.6, 1, 1, 0.8, 0.9],
                aligns=[None, None, None, None, None, None, None, "right", "right"],
                total=["Итого", "", "", "", "", "", "", sum(t["planHours"] for t in tasks), ""])
        d.h1("3. Риски проекта")
        d.table(["Код", "Риск", "P", "I", "Балл", "Стратегия", "Владелец", "Статус"],
                [[r["code"], r["title"], r["p"], r["i"], r["p"] * r["i"], r["strategy"],
                  _uname(db, cur, r["owner"]), r["status"]] for r in risks],
                widths=[1, 3, 0.5, 0.5, 0.6, 1.4, 1.6, 1.2],
                aligns=[None, None, "right", "right", "right", None, None, None])
        d.h1("4. Документы и расчёты")
        d.table(["Код", "Наименование", "Тип", "Статус", "Версий"],
                [[x["code"], x["title"], x["type"], x["status"], len(x.get("versions") or [])] for x in docs_],
                widths=[1, 3.4, 1.4, 1.4, 0.7], title="Документы (M09)")
        d.table(["Код", "Расчёт", "Модель", "Версия", "Статус"],
                [[c["code"], c["title"], c["model"], c["ver"], c["status"]] for c in calcs],
                widths=[1, 3, 2, 0.8, 1.2], title="Инженерные расчёты (M10)")
        d.signatures([("Руководитель проекта", _uname(db, cur, p["pm"])), ("Согласовано", "")])
        return d, "passport_%s" % p["code"]

    if kind == "tasks":
        tasks = scoped_ent(db, cur, u, "task")
        if params.get("projectId"): tasks = [t for t in tasks if t["projectId"] == params["projectId"]]
        if params.get("status"): tasks = [t for t in tasks if t["status"] == params["status"]]
        if params.get("assignee"): tasks = [t for t in tasks if t["assignee"] == params["assignee"]]
        scope = _pname(db, cur, params.get("projectId")) if params.get("projectId") else "Все доступные проекты"
        d = D("Реестр задач", subtitle=scope, meta=_export_meta(db, cur, u, [("Задач", len(tasks))]))
        d.h1("1. Задачи")
        d.table(["Код", "Задача", "Проект", "Тип", "Статус", "Приоритет", "Исполнитель",
                 "Начало", "Окончание", "План, ч", "Прогресс, %"],
                [[t["code"], t["title"], (db.get_ent(cur, "project", t["projectId"]) or {}).get("code", ""),
                  t["type"], t["status"], t["priority"], _uname(db, cur, t["assignee"]),
                  _fd(t["start"]), _fd(t["end"]), t["planHours"], t["progress"]] for t in tasks],
                widths=[0.9, 3, 0.9, 0.9, 1.3, 1, 1.5, 0.9, 0.9, 0.7, 0.8],
                aligns=[None] * 9 + ["right", "right"],
                total=["Итого", "", "", "", "", "", "", "", "", sum(t["planHours"] for t in tasks), ""])
        by_status = {}
        for t in tasks: by_status[t["status"]] = by_status.get(t["status"], 0) + 1
        d.h1("2. Распределение по статусам")
        d.chart("bar", list(by_status), list(by_status.values()), title="Задачи по статусам", unit="шт")
        overdue = [t for t in tasks if t.get("end") and t["end"] < dISO(today()) and t["status"] not in ("Завершена", "Отменена", "Проверена")]
        if overdue:
            d.h1("3. Просроченные задачи")
            d.table(["Код", "Задача", "Исполнитель", "Срок", "Просрочка, дн"],
                    [[t["code"], t["title"], _uname(db, cur, t["assignee"]), _fd(t["end"]),
                      diffD(dISO(today()), t["end"])] for t in overdue],
                    widths=[1, 3.4, 1.8, 1, 1], aligns=[None, None, None, None, "right"])
        return d, "reestr_zadach"

    if kind == "gantt":
        pid = params.get("projectId") or id_
        projects = scoped_ent(db, cur, u, "project")
        if pid: projects = [p for p in projects if p["id"] == pid]
        d = D("Календарный график работ", subtitle="Диаграмма Ганта · план и факт",
              meta=_export_meta(db, cur, u, [("Проектов", len(projects))]))
        for p in projects:
            tasks = sorted([t for t in scoped_ent(db, cur, u, "task") if t["projectId"] == p["id"]], key=lambda t: t["start"])
            if not tasks: continue
            d.h1("%s · %s" % (p["code"], p["name"]))
            d.kv([("Сроки проекта", "%s — %s" % (_fd(p["start"]), _fd(p["end"]))),
                  ("Статус", p["status"]), ("Прогресс, %", _proj_progress(db, cur, p["id"]))])
            d.table(["Код", "Работа", "Исполнитель", "Начало", "Окончание", "Длит., дн", "Прогресс, %", "Предшественники"],
                    [[t["code"], t["title"], _uname(db, cur, t["assignee"]), _fd(t["start"]), _fd(t["end"]),
                      max(1, diffD(t["end"], t["start"]) + 1) if t.get("end") else "—", t["progress"],
                      ", ".join((db.get_ent(cur, "task", x["id"] if isinstance(x, dict) else x) or {}).get("code", "")
                                for x in (t["deps"] or []))] for t in tasks],
                    widths=[0.9, 3, 1.5, 0.9, 0.9, 0.7, 0.8, 1.2],
                    aligns=[None, None, None, None, None, "right", "right", None],
                    title="График работ")
            d.chart("bar", [t["code"] for t in tasks], [max(1, diffD(t["end"], t["start"]) + 1) if t.get("end") else 0 for t in tasks],
                    title="Длительность работ", unit="дн")
            d.pagebreak()
        return d, "kalendarnyy_grafik"

    if kind == "resources":
        # Персональные absence-данные доступны только своим обладателям и управляющим ресурсами.
        users = [x for x in db.users_public(cur) if x["role"] in ("exec", "pm", "head")]
        if u["role"] not in ("admin", "head"):
            users = [x for x in users if x["id"] == u["id"] or any(x["id"] in (p.get("team") or []) for p in scoped_ent(db, cur, u, "project"))]
        visible_tasks = scoped_ent(db, cur, u, "task")
        visible_time = scoped_ent(db, cur, u, "time", "id")
        d = D("Загрузка ресурсов подразделения", subtitle="Плановая загрузка и фактические трудозатраты",
              meta=_export_meta(db, cur, u, [("Сотрудников", len(users))]))
        rows = []
        for x in users:
            active = [t for t in visible_tasks if t["assignee"] == x["id"] and t["status"] not in ("Завершена","Отменена")]
            plan = sum(t["planHours"] for t in active)
            fact = round(sum(e["hours"] for e in visible_time if e["userId"] == x["id"]), 1)
            n = len(active)
            rows.append([x["name"], x["position"], ROLES.get(x["role"], x["role"]), x["capacity"], n, plan, fact])
        d.h1("1. Ресурсный лист")
        d.table(["Сотрудник", "Должность", "Роль", "Норма, ч/дн", "Активных задач", "План, чел·ч", "Факт, чел·ч"], rows,
                widths=[2, 2, 1.6, 1, 1, 1, 1], aligns=[None, None, None, "right", "right", "right", "right"],
                total=["Итого", "", "", "", sum(r[4] for r in rows), sum(r[5] for r in rows), round(sum(r[6] for r in rows), 1)])
        d.chart("bar", [r[0].split()[0] for r in rows], [r[5] for r in rows], title="Плановая загрузка", unit="чел·ч")
        return d, "zagruzka_resursov"

    if kind == "time":
        entries = scoped_ent(db, cur, u, "time", "id")
        if params.get("from"): entries = [e for e in entries if e["date"] >= params["from"]]
        if params.get("to"): entries = [e for e in entries if e["date"] <= params["to"]]
        if params.get("userId"): entries = [e for e in entries if e["userId"] == params["userId"]]
        if u["role"] == "exec": entries = [e for e in entries if e["userId"] == u["id"]]
        entries.sort(key=lambda e: (e["date"], e["userId"]))
        period = "%s — %s" % (_fd(params.get("from") or (entries[0]["date"] if entries else dISO(today()))),
                              _fd(params.get("to") or dISO(today())))
        d = D("Табель учёта трудозатрат", subtitle="Период: " + period,
              meta=_export_meta(db, cur, u, [("Записей", len(entries)),
                                             ("Всего часов", round(sum(e["hours"] for e in entries), 1))]))
        d.h1("1. Списания трудозатрат")
        d.table(["Дата", "Сотрудник", "Проект", "Задача", "Вид деятельности", "Часы", "Статус", "Комментарий"],
                [[_fd(e["date"]), _uname(db, cur, e["userId"]),
                  (db.get_ent(cur, "project", e["projectId"]) or {}).get("code", ""),
                  (db.get_ent(cur, "task", e["taskId"]) or {}).get("code", ""),
                  e["act"], e["hours"], e["status"], e["comment"]] for e in entries],
                widths=[1, 1.8, 0.9, 0.9, 1.8, 0.6, 1.2, 2],
                aligns=[None, None, None, None, None, "right", None, None],
                total=["Итого", "", "", "", "", round(sum(e["hours"] for e in entries), 1), "", ""])
        by_user = {}
        for e in entries: by_user[_uname(db, cur, e["userId"])] = by_user.get(_uname(db, cur, e["userId"]), 0) + e["hours"]
        d.h1("2. Распределение по сотрудникам")
        d.chart("bar", [k.split()[0] for k in by_user], [round(v, 1) for v in by_user.values()],
                title="Трудозатраты по сотрудникам", unit="ч")
        d.signatures([("Руководитель подразделения", ""), ("Бухгалтерия", "")])
        return d, "tabel_trudozatrat"

    if kind == "risks":
        risks = scoped_ent(db, cur, u, "risk")
        if params.get("projectId"): risks = [r for r in risks if r["projectId"] == params["projectId"]]
        d = D("Реестр рисков", subtitle="Инженерные и организационные риски подразделения",
              meta=_export_meta(db, cur, u, [("Рисков", len(risks))]))
        d.h1("1. Реестр")
        d.table(["Код", "Риск", "Категория", "Проект", "P", "I", "Балл", "Стратегия", "Владелец", "Статус", "Пересмотр"],
                [[r["code"], r["title"], r["cat"], (db.get_ent(cur, "project", r["projectId"]) or {}).get("code", ""),
                  r["p"], r["i"], r["p"] * r["i"], r["strategy"], _uname(db, cur, r["owner"]), r["status"], _fd(r["review"])] for r in risks],
                widths=[0.9, 3, 1.2, 0.9, 0.4, 0.4, 0.5, 1.2, 1.5, 1.2, 0.9],
                aligns=[None, None, None, None, "right", "right", "right", None, None, None, None])
        crit = [r for r in risks if r["p"] * r["i"] >= 15]
        d.h1("2. Критические риски (балл ≥ 15)")
        if crit:
            for r in crit:
                d.h2("%s · %s (балл %d)" % (r["code"], r["title"], r["p"] * r["i"]))
                if r["desc"]: d.p(r["desc"])
                ms = r.get("measures") or []
                if ms:
                    d.table(["Мероприятие", "Ответственный", "Срок", "Состояние"],
                            [[m.get("text", ""), _uname(db, cur, m.get("resp")), _fd(m.get("due")),
                              "выполнено" if m.get("done") else "в работе"] for m in ms],
                            widths=[3.4, 1.6, 1, 1])
        else:
            d.p("Критических рисков не зарегистрировано.")
        d.chart("pie", ["Низкий", "Средний", "Высокий", "Критический"],
                [sum(1 for r in risks if r["p"] * r["i"] < 6),
                 sum(1 for r in risks if 6 <= r["p"] * r["i"] < 12),
                 sum(1 for r in risks if 12 <= r["p"] * r["i"] < 15),
                 sum(1 for r in risks if r["p"] * r["i"] >= 15)],
                title="Профиль рисков", unit="шт")
        return d, "reestr_riskov"

    if kind == "calc":
        c = db.get_ent(cur, "calc", id_)
        if not c: raise RpcError("Расчёт не найден", "Экспорт", 404, "NOT_FOUND")
        guard(db, cur, u, "calcs", "export", c)
        if not c: raise RpcError("Расчёт не найден", "Экспорт", 404, "NOT_FOUND")
        model = CALC_MODELS.get(c["model"], {})
        labels = {k: n for k, n, lo, hi in model.get("inputs", [])}
        ranges = {k: (lo, hi) for k, n, lo, hi in model.get("inputs", [])}
        outs = c["outputs"] or {}
        d = D("Протокол инженерного расчёта %s" % c["code"], subtitle=c["title"],
              meta=_export_meta(db, cur, u, [("Методика", model.get("name", c["model"])),
                                             ("Версия методики", c["ver"]),
                                             ("Проект", _pname(db, cur, c["projectId"])),
                                             ("Статус", c["status"])]))
        d.toc = True
        d.h1("1. Исходные данные")
        d.table(["Параметр", "Обозначение", "Значение", "Допустимый диапазон"],
                [[labels.get(k, k), k, v, "%s … %s" % ranges[k] if k in ranges else ""]
                 for k, v in (c["inputs"] or {}).items()],
                widths=[3, 1, 1, 1.4], aligns=[None, None, "right", None])
        d.h1("2. Результаты расчёта")
        d.table(["Показатель", "Обозначение", "Значение", "Единица"],
                [[o.get("n", o.get("k")), o.get("k"), o.get("v"), o.get("u", "")] for o in outs.get("outs", [])],
                widths=[3, 1, 1, 0.8], aligns=[None, None, "right", None])
        d.kv([("Заключение методики", outs.get("verdict", "")),
              ("Условие выполнено", "да" if outs.get("ok") else "нет")])
        if outs.get("formula"):
            d.h1("3. Формулы методики")
            d.p(outs["formula"])
        runs = c.get("runs") or []
        if runs:
            d.h1("4. История выполнения")
            d.table(["№", "Дата", "Пользователь", "Примечание"],
                    [[i + 1, datetime.datetime.fromtimestamp(r.get("ts", 0) / 1000).strftime("%d.%m.%Y %H:%M"),
                      _uname(db, cur, r.get("by")), r.get("note", "")] for i, r in enumerate(runs)],
                    widths=[0.5, 1.5, 2, 3])
        d.h1("5. Проверка и подписи")
        d.kv([("Проверил", _uname(db, cur, c.get("verifiedBy"))),
              ("Дата проверки", datetime.datetime.fromtimestamp(c["verifiedAt"] / 1000).strftime("%d.%m.%Y %H:%M")
               if c.get("verifiedAt") else "не проверен")])
        d.signatures([("Выполнил", _uname(db, cur, c.get("by"))), ("Проверил", _uname(db, cur, c.get("verifiedBy")))])
        return d, "raschet_%s" % c["code"]

    if kind == "meeting":
        m = db.get_ent(cur, "meeting", id_)
        if not m: raise RpcError("Совещание не найдено", "Экспорт", 404, "NOT_FOUND")
        guard(db, cur, u, "meetings", "export", m); mguard(db, cur, u, "reports", m)
        d = meeting_protocol_doc(db, cur, u, m)
        return d, "protokol_%s" % m["code"]

    if kind == "directives":
        rep = directive_report_data(db, cur, u, params.get("kind") or "registry", params)
        d = D(rep["title"], subtitle="Отчётность по поручениям совещаний (ТЗ M16 §2.11.2)",
              meta=_export_meta(db, cur, u, [("Вид отчёта", rep["name"]), ("Записей", rep["total"])] + rep["meta"]))
        d.toc = True
        d.h1("1. Сводные показатели")
        d.kv(rep["summary"])
        d.h1("2. " + rep["name"])
        if rep["rows"]:
            d.table(rep["columns"], rep["rows"], title=rep["name"])
        else:
            d.p("По заданному отбору записей нет.")
        if rep.get("chart"):
            ch = rep["chart"]
            d.h1("3. Графическое представление")
            d.chart(ch["type"], ch["labels"], ch["values"], title=ch.get("title", ""), unit=ch.get("unit", ""))
        d.note("Отчёт сформирован из реестра поручений M16. Статус поручения синхронизирован со связанной задачей M02; "
               "статус «Выполнено» устанавливается только после приёмки результата руководителем (ТЗ §2.11).")
        d.signatures([("Составил", u["name"]), ("Проверил", "")])
        return d, "poryucheniya_%s" % rep["kind"]

    if kind == "decisions":
        rep = h_meeting_decisions_list(db, cur, u, params)[0]
        rows = rep["rows"]
        d = D("Реестр решений совещаний", subtitle="MTG-11 · самостоятельные идентификаторы решений, связь с повесткой и протоколом",
              meta=_export_meta(db, cur, u, [("Решений", rep["total"]), ("Действующих", rep["stats"]["active"]),
                                             ("Исполнено", rep["stats"]["done"]), ("Просрочено", rep["stats"]["overdue"]),
                                             ("Поручений создано", rep["stats"]["tasks"])]))
        d.toc = True
        d.h1("1. Сводка по статусам")
        d.kv([(k, v) for k, v in rep["byStatus"].items()])
        d.h1("2. Реестр решений")
        if rows:
            d.table(["ID решения", "№ протокола", "Дата", "Совещание", "Вопрос", "Формулировка решения",
                     "Тип", "Ответственный", "Срок", "Статус", "Поручений"],
                    [[r["code"], r["protocolNumber"], _fd(r["adoptedAt"]), r["meetingCode"],
                      ("№%s %s" % (r["agendaN"], r["itemTitle"])) if r["agendaN"] else "—",
                      r["text"], r["type"], r["respName"], _fd(r["due"]), r["status"], r["tasksCount"]]
                     for r in rows],
                    widths=[1.2, 1.1, 0.9, 1.1, 1.6, 3.2, 1.2, 1.4, 0.9, 1.1, 0.7],
                    aligns=[None, None, None, None, None, None, None, None, None, None, "right"],
                    title="Решения", total=["Итого", "", "", "", "", "", "", "", "", "", sum(r["tasksCount"] for r in rows)])
        else:
            d.p("По заданному отбору решений нет.")
        d.note("Статус «Исполнено» присваивается только при выполнении всех обязательных действий по решению "
               "либо при наличии подтверждённого результата (MTG-11 §14.4).")
        d.signatures([("Составил", u["name"]), ("Проверил", "")])
        return d, "reestr_resheniy"

    if kind == "decision":
        m, dec = _dec_find(db, cur, {"decisionId": id_ or params.get("decisionId"), "id": params.get("meetingId")})
        guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
        c = dec_card(db, cur, m, dec)
        d = D("Решение %s" % c["code"], subtitle="Карточка решения MTG-12 · совещание %s" % m["code"],
              meta=_export_meta(db, cur, u, [("Статус", c["status"]), ("Тип", c["type"]),
                                             ("Ответственный", c["respName"]), ("Срок", _fd(c["due"])),
                                             ("Поручений", c["tasksCount"])]))
        d.h1("1. Основные сведения")
        d.kv([("ID решения", c["id"]), ("Номер", c["code"]), ("Совещание", "%s · %s" % (m["code"], m.get("title", ""))),
              ("Протокол", "%s от %s%s" % (c["protocolNumber"], _fd(c["protocolDate"]),
                                           " · редакция %s" % c["protocolV"] if c["protocolV"] else "")),
              ("Вопрос повестки", ("№%s %s" % (c["agendaN"], c["itemTitle"])) if c["agendaN"] else "не привязан"),
              ("Формулировка", c["text"]), ("Основание", c["basis"] or "—"),
              ("Дата принятия", _fd(c["adoptedAt"])), ("Дата вступления в силу", _fd(c["effectiveFrom"]) or "—"),
              ("Ответственный", c["respName"]), ("Участники исполнения", ", ".join(c["participantsNames"]) or "—"),
              ("Срок", _fd(c["due"])), ("Критерии результата", c["criteria"] or "—"),
              ("Статус", c["status"]), ("Результат", c["result"] or "—")])
        d.h1("2. Поручения")
        if c["taskRows"]:
            d.table(["Поручение", "Наименование", "Исполнитель", "Срок", "Состояние", "Выполнение, %"],
                    [[t["code"], t["title"], t["assigneeName"], _fd(t["due"]), t["dirStatus"], t["progress"]]
                     for t in c["taskRows"]], aligns=[None, None, None, None, None, "right"])
        else:
            d.p("Поручения по решению не созданы.")
        d.h1("3. Связанные объекты")
        d.kv([("Проекты", ", ".join("%s %s" % (x["code"], x["name"]) for x in c["projectRows"]) or "—"),
              ("Задачи", ", ".join("%s %s" % (x["code"], x["title"]) for x in c["linkRows"]) or "—"),
              ("Риски", ", ".join("%s %s" % (x["code"], x["title"]) for x in c["riskRows"]) or "—")])
        d.h1("4. Документы")
        if c["docRows"]:
            d.table(["Документ", "Вид", "Версия", "Примечание"],
                    [[x["name"], "Документ M09" if x["kind"] == "doc" else "Ссылка: %s" % x["url"],
                      x["docV"] or "—", x["note"] or "—"] for x in c["docRows"]])
        else:
            d.p("Документы к решению не приложены.")
        d.h1("5. История")
        if c["historyRows"]:
            d.table(["Дата и время", "Кто", "Действие", "Сведения"],
                    [[datetime.datetime.fromtimestamp(x["ts"] / 1000).strftime("%d.%m.%Y %H:%M"),
                      x["byName"], x["action"],
                      x.get("note") or ("%s → %s" % (x.get("from", ""), x.get("to", "")) if x["action"] == "status" else "")]
                     for x in c["historyRows"]])
        else:
            d.p("История решения пуста.")
        d.signatures([("Ответственный", c["respName"]), ("Проверил", "")])
        return d, "reshenie_%s" % c["code"]

    if kind == "report":
        r = db.get_ent(cur, "report", id_)
        if not r: raise RpcError("Отчёт не найден", "Экспорт", 404, "NOT_FOUND")
        guard(db, cur, u, "reports", "export", r)
        d = D(r["title"], subtitle="Отчёт %s · снимок данных от %s" %
              (r["code"], datetime.datetime.fromtimestamp(r["ts"] / 1000).strftime("%d.%m.%Y %H:%M")),
              meta=_export_meta(db, cur, u, [("Вид отчёта", r["type"]), ("Код отчёта", r["code"]),
                                             ("Статус", r["status"]), ("Автор снимка", _uname(db, cur, r["by"]))]))
        d.blocks.extend(docgen.blocks_from_html(r["html"]))
        d.note("Документ сформирован из сохранённого снимка отчёта (M13). Данные соответствуют моменту формирования снимка.")
        return d, "otchet_%s" % r["code"]

    if kind == "journal":
        if u["role"] not in ("admin", "head"): raise RpcError("Выгрузка журнала доступна администратору и руководителю", "Экспорт", 403, "FORBIDDEN")
        cur.execute("SELECT ts,cat,level,user_id,module,action,obj,obj_id,details FROM events ORDER BY ts DESC LIMIT 5000")
        rows = cur.fetchall()
        d = D("Журнал событий системы", subtitle="Выгрузка M15 · последние %d событий" % len(rows),
              meta=_export_meta(db, cur, u, [("Событий", len(rows))]))
        d.table(["Время", "Категория", "Уровень", "Пользователь", "Модуль", "Действие", "Объект", "ID"],
                [[datetime.datetime.fromtimestamp(e["ts"] / 1000).strftime("%d.%m.%Y %H:%M:%S"),
                  e["cat"], e["level"], _uname(db, cur, e["user_id"]) or e["user_id"],
                  MODULES.get(e["module"], e["module"]), e["action"], e["obj"], e["obj_id"]] for e in rows],
                widths=[1.5, 1, 0.7, 1.5, 0.6, 3, 1, 0.9], title="События")
        return d, "zhurnal_sobytiy"

    if kind == "dashboard":
        widgets = params.get("widgets") or []
        title = params.get("title") or "Панель показателей"
        d = D(title, subtitle="Выгрузка настроенной панели (M17)",
              meta=_export_meta(db, cur, u, [("Виджетов", len(widgets))]))
        for w in widgets:
            wt = w.get("type")
            d.h1(w.get("title") or "Виджет")
            if wt == "kpi":
                d.kv([(w.get("title") or "Показатель", w.get("value"))])
            elif wt in ("bar", "line", "pie"):
                d.chart(wt, w.get("labels") or [], w.get("values") or [], title=w.get("title") or "", unit=w.get("unit") or "")
            elif wt == "table":
                d.table(w.get("head") or [], w.get("rows") or [], title="")
            elif wt == "html":
                d.blocks.extend(docgen.blocks_from_html(w.get("html") or ""))
            else:
                d.p(w.get("text") or "")
        d.note("Значения рассчитаны из единого состояния СУП-ИП с учётом прав пользователя.")
        return d, "panel_pokazateley"

    raise RpcError("Вид документа не реализован: %s" % kind, "Экспорт", 500, "NOT_IMPLEMENTED")


def _pr_sec_requisites(d, db, cur, u, m, ctx):
    """Общие сведения (§2.8.2 п.1)"""
    att = m.get("attendees") or []
    decs = m.get("decisions") or []
    ag = m.get("agenda") or []
    rq = req_of(db, cur, m)
    prj_codes = []
    for pid in mprojects_of(m):
        pr = db.get_ent(cur, "project", pid)
        prj_codes.append("%s · %s" % (pr["code"], pr["name"]) if pr else pid)
    d.kv([("Организация", rq["org"]), ("Подразделение", rq["department"] or "—"),
          ("Наименование", m["title"]), ("Номер протокола", rq["number"]),
          ("Дата протокола", _fd(rq["date"])), ("Место проведения", rq["place"] or "не указано"),
          ("Формат проведения", rq["format"]), ("Организатор", _uname(db, cur, rq["organizer"]) or "—"),
          ("Вид совещания", m["type"]),
          ("Дата и время", "%s %s" % (_fd(m["date"]), m.get("time") or "")),
          ("Председатель", _uname(db, cur, m["chair"])), ("Секретарь", _uname(db, cur, m["secretary"])),
          ("Связанные проекты", "; ".join(prj_codes) or "не зарегистрированы"),
          ("Повторение", rec_text(rec_of(m)))])
    mats = materials_of(m)
    if mats:
        d.h2("Предварительные материалы (§2.5)")
        d.table(["Материал", "Вид / ссылка", "Примечание"],
                [[x.get("name", ""), "Документ M09" if x.get("kind") == "doc" else x.get("url", ""),
                  x.get("note") or "—"] for x in mats], widths=[3, 2.2, 1.6])
    pl = plan_of(m)
    if pl:
        d.h2("Планирование: переносы, отмены, изменения (§2.5)")
        d.table(["Дата и время", "Кто", "Действие", "Основание"],
                [[datetime.datetime.fromtimestamp(x["ts"] / 1000).strftime("%d.%m.%Y %H:%M"),
                  _uname(db, cur, x.get("by")), MEET_PLAN_ACT.get(x.get("action"), x.get("action", "")),
                  (x.get("reason") or x.get("note") or "—") +
                  (" (%s %s → %s %s)" % (_fd(x["from"]["date"]), x["from"].get("time", ""),
                                         _fd(x["to"]["date"]), x["to"].get("time", ""))
                   if x.get("from") and x.get("to") else "")] for x in pl],
                widths=[1.3, 1.5, 1.4, 2.6])

def _pr_sec_participants(d, db, cur, u, m, ctx):
    """Присутствовали (§2.8.2 п.2, §2.7)"""
    att = m.get("attendees") or []
    decs = m.get("decisions") or []
    ag = m.get("agenda") or []
    rq = req_of(db, cur, m)
    parts = part_norm(m)
    if parts:
        usr = {x["id"]: x for x in db.users_public(cur)}
        d.table(["ФИО", "Должность", "Подразделение", "Роль на совещании", "Обязательность", "Приглашение", "Фактическое участие"],
                [[(usr.get(a["userId"]) or {}).get("name", a["userId"]),
                  (usr.get(a["userId"]) or {}).get("position", "—"),
                  (usr.get(a["userId"]) or {}).get("department", "") or "—",
                  a["role"], "обязательный" if a["required"] else "необязательный",
                  a["invite"], a["participation"]] for a in parts],
                widths=[1.5, 1.5, 1.4, 1.1, 0.9, 1.0, 1.3])
        cnt = _part_counts(parts)
        d.p("Всего в составе: %d чел. · участвовали: %d · отсутствовали: %d · участие не определено: %d."
            % (len(parts), cnt["present"], cnt["participation"]["Отсутствовал"], cnt["unknown"]))
        snap = m.get("actual") or {}
        if snap.get("at"):
            d.p("Фактический состав зарегистрирован %s (%s).%s"
                % (datetime.datetime.fromtimestamp(snap["at"] / 1000).strftime("%d.%m.%Y %H:%M"),
                   _uname(db, cur, snap.get("by")), (" " + snap["note"]) if snap.get("note") else ""))
        absent = [a for a in parts if a["participation"] == "Отсутствовал"]
        if absent:
            d.p("Приглашены, но не участвовали: " + "; ".join(
                "%s (%s)%s" % (_uname(db, cur, a["userId"]), a["role"],
                               " — " + a["comment"] if a.get("comment") else "") for a in absent))
        unclear = [a for a in parts if a["invite"] in ("Отклонено", "Требует уточнения")]
        if unclear:
            d.p("Ответы на приглашения: " + "; ".join(
                "%s — %s%s" % (_uname(db, cur, a["userId"]), a["invite"],
                               " (" + a["responseNote"] + ")" if a.get("responseNote") else "") for a in unclear))
    elif att: d.list(["%s — %s" % (_uname(db, cur, a), _role_of(db, cur, a)) for a in att], numbered=True)
    else: d.p("Состав участников не зарегистрирован.")

def _pr_sec_agenda(d, db, cur, u, m, ctx):
    """Повестка дня (§2.8.2 п.3)"""
    att = m.get("attendees") or []
    decs = m.get("decisions") or []
    ag = m.get("agenda") or []
    rq = req_of(db, cur, m)
    ag = m.get("agenda") or []
    if ag:
        d.table(["№", "Вопрос", "Докладчик", "Ответственный за подготовку", "План, мин", "Статус"],
                [[a.get("n", i + 1), a.get("title", ""), _uname(db, cur, a.get("reporter")),
                  _uname(db, cur, a.get("prep")) if a.get("prep") else "—",
                  a.get("durationMin") or "—", a.get("status") or "Включён в повестку"]
                 for i, a in enumerate(ag)],
                widths=[0.4, 2.6, 1.3, 1.5, 0.7, 1.2])
        d.p("Планируемая продолжительность рассмотрения: %d мин." % agenda_total_min(m))
    else: d.p("Вопросы повестки не зарегистрированы.")

def _pr_sec_discussion(d, db, cur, u, m, ctx):
    """Рассмотрение вопросов (§2.8.2 п.4)"""
    att = m.get("attendees") or []
    decs = m.get("decisions") or []
    ag = m.get("agenda") or []
    rq = req_of(db, cur, m)
    if ag:
        for a in ag:
            d.h2("Вопрос %s. %s" % (a.get("n", ""), a.get("title", "")))
            d.p("Докладчик: %s.%s" % (_uname(db, cur, a.get("reporter")),
                (" Ответственный за подготовку: %s." % _uname(db, cur, a.get("prep"))) if a.get("prep") else ""))
            if a.get("content"): d.p("Содержание: %s" % a["content"])
            links = []
            if a.get("projectId"):
                links.append("проект %s" % ((db.get_ent(cur, "project", a["projectId"]) or {}).get("code") or a["projectId"]))
            if a.get("stageId"):
                links.append("этап %s" % ((db.get_ent(cur, "task", a["stageId"]) or {}).get("code") or a["stageId"]))
            if a.get("taskIds"):
                links.append("задачи: " + ", ".join((db.get_ent(cur, "task", t) or {}).get("code", t) for t in a["taskIds"]))
            if a.get("riskId"):
                links.append("риск %s" % ((db.get_ent(cur, "risk", a["riskId"]) or {}).get("code") or a["riskId"]))
            if links: d.p("Связи: " + "; ".join(links) + ".")
            if a.get("materials"):
                d.table(["Материал", "Вид", "Примечание"],
                        [[x.get("name", ""), ("документ M09, версия %s" % x["docV"]) if x.get("kind") == "doc"
                          else ("ссылка: %s" % x.get("url", "")), x.get("note") or "—"] for x in a["materials"]],
                        widths=[3.0, 2.4, 1.6])
            if a.get("expected"): d.p("Ожидаемый результат: %s" % a["expected"])
            d.p("Статус рассмотрения: %s." % (a.get("status") or "Включён в повестку"))
            if a.get("fact"): d.p("Фактический результат: %s" % a["fact"])
            if a.get("carryTo"):
                d.p("Вопрос перенесён на совещание %s (%s), вопрос №%s. Основание: %s"
                    % (a["carryTo"].get("code", ""), _fd(a["carryTo"].get("date")),
                       a["carryTo"].get("n", ""), a["carryTo"].get("reason", "")))
            if a.get("carryFrom"):
                d.p("Вопрос перенесён с совещания %s (%s), вопрос №%s. Основание: %s"
                    % (a["carryFrom"].get("code", ""), _fd(a["carryFrom"].get("date")),
                       a["carryFrom"].get("n", ""), a["carryFrom"].get("reason", "")))
            if a.get("comment"): d.p("Комментарий: %s" % a["comment"])
            if a.get("summary"): d.p("Краткое содержание доклада: %s" % a["summary"])
            if a.get("positions"): d.p("Основные позиции: %s" % a["positions"])
            d.p("Обсуждение: %s" % (a.get("discussion") or "зафиксировано в решениях по вопросу."))
            if a.get("remarks"): d.p("Основные замечания и предложения: %s" % a["remarks"])
            if a.get("proposals"): d.p("Предложения: %s" % a["proposals"])
            if a.get("dissent"): d.p("Разногласия: %s" % a["dissent"])
            if a.get("problems"): d.p("Выявленные проблемы: %s" % a["problems"])
            if a.get("outcome"): d.p("Итог рассмотрения: %s" % a["outcome"])
            if a.get("startedAt") and a.get("finishedAt"):
                d.p("Время рассмотрения: %s — %s (%d с)."
                    % (datetime.datetime.fromtimestamp(a["startedAt"] / 1000).strftime("%H:%M:%S"),
                       datetime.datetime.fromtimestamp(a["finishedAt"] / 1000).strftime("%H:%M:%S"),
                       int((a["finishedAt"] - a["startedAt"]) / 1000)))
            qdecs = [x for x in decs if x.get("agendaN") == a.get("n") or x.get("itemId") == a.get("id")]
            if qdecs:
                d.p("Решения по вопросу: " + "; ".join(x.get("text", "") for x in qdecs))
    else:
        d.p("Материалы обсуждения не зарегистрированы.")

def _pr_sec_decisions(d, db, cur, u, m, ctx):
    """Принятые решения (§2.8.2 п.5)"""
    att = m.get("attendees") or []
    decs = m.get("decisions") or []
    ag = m.get("agenda") or []
    rq = req_of(db, cur, m)
    if decs:
        rows = []
        for i, x in enumerate(decs):
            tids = dec_task_ids(x)
            ts = [db.get_ent(cur, "task", tid) for tid in tids]
            ts = [t for t in ts if t]
            co = sorted({c for t in ts for c in ((t.get("directive") or {}).get("coassignees") or [])})
            crit = "; ".join((t.get("directive") or {}).get("criteria", "") for t in ts
                             if (t.get("directive") or {}).get("criteria")) or "—"
            ctrl = "; ".join("%s (%d%%)" % (t["status"], t["progress"]) for t in ts) or "поручение не создано"
            prj = ", ".join((db.get_ent(cur, "project", t.get("projectId")) or {}).get("code", "") for t in ts) or "—"
            rows.append([i + 1, x.get("text", ""), _uname(db, cur, x.get("resp")),
                         ", ".join(_uname(db, cur, c) for c in co) or "—", _fd(x.get("due")),
                         prj, ", ".join(t["code"] for t in ts) or "—", crit, ctrl])
        d.table(["№", "Формулировка решения", "Ответственный", "Соисполнители", "Срок", "Проект",
                 "Задача/поручение", "Критерий завершения", "Статус контроля"], rows,
                widths=[0.4, 2.4, 1.1, 1.1, 0.8, 0.8, 0.9, 1.6, 1.2], title="Реестр решений")
    else: d.p("Решения не зарегистрированы.")

def _pr_sec_tasks(d, db, cur, u, m, ctx):
    """Контроль исполнения (§2.8.2 п.6)"""
    att = m.get("attendees") or []
    decs = m.get("decisions") or []
    ag = m.get("agenda") or []
    rq = req_of(db, cur, m)
    rows = []
    for x in decs:
        ts = [db.get_ent(cur, "task", tid) for tid in dec_task_ids(x)]
        ts = [t for t in ts if t]
        if ts:
            for t in ts:
                dr = t.get("directive") or {}
                over = diffD(dISO(today()), t["end"]) if t.get("end") and t["end"] < dISO(today()) and t["status"] not in DONE_ST + ["Отменена"] else 0
                rows.append([t["code"], t["title"], _uname(db, cur, t["assignee"]),
                             ", ".join(_uname(db, cur, c) for c in dr.get("coassignees") or []) or "—",
                             _fd(t["end"]), t["status"], t["progress"], over])
        else:
            rows.append(["—", x.get("text", ""), _uname(db, cur, x.get("resp")), "—", _fd(x.get("due")), "поручение не создано", 0, 0])
    d.table(["Поручение", "Содержание", "Исполнитель", "Соисполнители", "Срок", "Состояние", "Прогресс, %", "Просрочка, дн"], rows,
            widths=[0.8, 2.6, 1.3, 1.3, 0.8, 1.2, 0.7, 0.8], aligns=[None, None, None, None, None, None, "right", "right"])
    crit = [[(db.get_ent(cur, "task", tid) or {}).get("code", ""),
             ((db.get_ent(cur, "task", tid) or {}).get("directive") or {}).get("criteria", "") or "—"]
            for x in decs for tid in dec_task_ids(x)]
    if crit:
        d.h2("Критерии завершения поручений")
        d.table(["Поручение", "Критерии завершения"], crit, widths=[1, 5.5])

def _pr_sec_signatures(d, db, cur, u, m, ctx):
    """Подписи (§2.8.2 п.7)"""
    att = m.get("attendees") or []
    decs = m.get("decisions") or []
    ag = m.get("agenda") or []
    rq = req_of(db, cur, m)
    d.signatures([("Председатель совещания", _uname(db, cur, m["chair"])),
                  ("Секретарь совещания", _uname(db, cur, m["secretary"]))])

def _pr_sec_attachments(d, db, cur, u, m, ctx):
    """Приложения (§2.8.2 п.8)"""
    att = m.get("attendees") or []
    decs = m.get("decisions") or []
    ag = m.get("agenda") or []
    rq = req_of(db, cur, m)
    atts = draft_of(m)["attachments"]
    if atts:
        d.table(["№", "Приложение", "Вид", "Примечание"],
                [[i + 1, x.get("name", ""),
                  ("документ M09 %s, версия %s" % (x.get("docCode", ""), x.get("docV"))) if x.get("kind") == "doc"
                  else ("ссылка: %s" % (x.get("url") or "—")), x.get("note") or "—"] for i, x in enumerate(atts)],
                widths=[0.4, 3.0, 2.2, 1.6], title="Приложения к протоколу")
    docs_ = [x for x in db.all_ent(cur, "doc") if x.get("taskId") in [x2.get("taskId") for x2 in decs if x2.get("taskId")]]
    if docs_:
        d.h2("Документы поручений")
        d.table(["Код", "Документ", "Тип", "Статус"],
                [[x["code"], x["title"], x["type"], x["status"]] for x in docs_], widths=[1, 3.4, 1.4, 1.4])
    if not atts and not docs_:
        d.p("Приложения не зарегистрированы.")

PROTOCOL_SECTION_BUILDERS = {
    "requisites": _pr_sec_requisites,
    "participants": _pr_sec_participants,
    "agenda": _pr_sec_agenda,
    "discussion": _pr_sec_discussion,
    "decisions": _pr_sec_decisions,
    "tasks": _pr_sec_tasks,
    "signatures": _pr_sec_signatures,
    "attachments": _pr_sec_attachments,
}

def meeting_protocol_doc(db, cur, u, m):
    """Протокол совещания: состав, наименования и порядок разделов задаёт шаблон (§2.8, MTG-09/MTG-10).
    Данные совещания подставляются автоматически; ручные правки черновика добавляются к разделам."""
    tpl = tpl_for_meeting(db, cur, m)
    rq = req_of(db, cur, m)
    ctx = tpl_context(db, cur, m, rq)
    secs = protocol_sections(db, cur, m, tpl)
    blocks = (tpl or {}).get("blocks") or []
    hdr = tpl_render(next((b["text"] for b in blocks if b["type"] == "header"), ""), ctx)
    ftr = tpl_render(next((b["text"] for b in blocks if b["type"] == "footer"), ""), ctx)
    d = docgen.Document("Протокол совещания %s" % m["code"], subtitle=m["title"],
                        meta=[("Организация", rq["org"]), ("Номер протокола", rq["number"]),
                              ("Дата протокола", _fd(rq["date"])), ("Вид совещания", m["type"]),
                              ("Дата совещания", "%s %s" % (_fd(m["date"]), m.get("time") or "")),
                              ("Место / формат", "%s · %s" % (rq["place"] or "не указано", rq["format"])),
                              ("Председатель", _uname(db, cur, m["chair"])), ("Секретарь", _uname(db, cur, m["secretary"])),
                              ("Организатор", _uname(db, cur, rq["organizer"]) or "—"),
                              ("Шаблон", "%s · %s (версия %s)" % ((tpl or {}).get("code", "—"),
                                                                  (tpl or {}).get("name", "стандартная структура"),
                                                                  (tpl or {}).get("version", 1))),
                              ("Статус", m["status"]), ("Сформировал", u["name"]),
                              ("Дата формирования", datetime.datetime.now().strftime("%d.%m.%Y %H:%M"))],
                        org=hdr or rq["org"], footer=ftr or None)
    d.toc = True
    d.page_numbers = any(b["type"] == "numbering" for b in blocks) if blocks else True
    for s in secs:
        t = s["type"]
        if t in ("header", "footer", "numbering"): continue
        if t == "title":
            d.h2(tpl_render(s["text"] or s["title"], ctx)); continue
        d.h1(s["title"])
        if s["auto"] and t in PROTOCOL_SECTION_BUILDERS:
            PROTOCOL_SECTION_BUILDERS[t](d, db, cur, u, m, ctx)
        if s["body"]: d.p(tpl_render(s["body"], ctx))
        if t == "text" and s["text"]: d.p(tpl_render(s["text"], ctx))
    dr = draft_of(m)
    if dr["conclusion"]:
        d.h1("Заключение")
        d.p(dr["conclusion"])
    return d

def _role_of(db, cur, user_id):
    if not user_id: return ""
    cur.execute("SELECT role, position FROM users WHERE id=%s", (user_id,))
    r = cur.fetchone()
    return (r["position"] or ROLES.get(r["role"], "")) if r else ""

@reg("meeting.protocol")
def h_meeting_protocol(db, cur, u, p):
    """Формирование протокола: DOCX + PDF регистрируются в M09 как версии документа (ТЗ §2.8, §2.12)."""
    m = get_req(db, cur, "meeting", p["id"])
    guard(db, cur, u, "meetings", "export", m); mguard(db, cur, u, "protocolEdit", m)
    guard(db, cur, u, "docs", "create")
    fmts = [f for f in (p.get("formats") or ["docx", "pdf"])]
    reg = _protocol_register(db, cur, u, m, fmts,
                             "Протокол совещания · представления: %s" % ", ".join(f.upper() for f in fmts))
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Сформирован протокол совещания", "Совещание", m["id"],
             {"code": m["code"], "doc": reg["docCode"], "v": reg["docV"], "formats": fmts,
              "event": "MEETING_PROTOCOL_CREATED"})
    return {"docId": reg["docId"], "version": reg["docV"], "files": reg["files"],
            "template": tpl_snapshot(tpl_for_meeting(db, cur, m)), "requisites": req_of(db, cur, m)}, msg(
        "Протокол сформирован (версия %d)" % reg["docV"], "DOCX и PDF зарегистрированы в M09 · событие в M15")

# ---------------- Маршрут согласования и версии протокола (ТЗ M16 §2.9) ----------------
# Статусы протокола, настраиваемый маршрут (секретарь → председатель → руководитель → иные
# согласующие), регистрация даты направления, согласующего, результата и замечаний.
# Утверждённый протокол сохраняется отдельной версией (DOCX+PDF в M09 + снимок содержания);
# изменение утверждённого протокола возможно только через новую редакцию с сохранением истории.

PROTOCOL_STATUSES = ["Черновик", "Подготовлен", "На проверке", "Возвращён", "На согласовании", "Согласован", "На утверждении", "Утверждён", "Архивный", "Аннулирован"]
PROTOCOL_ROLES = ["Секретарь", "Председатель", "Руководитель подразделения", "Согласующий"]
PROTOCOL_EDITABLE = ("Черновик", "Подготовлен", "Возвращён")

def protocol_default():
    return {"status": "Черновик", "route": [], "sentAt": None, "sentBy": None,
            "approvedAt": None, "approvedBy": None, "publishedAt": None,
            "version": 0, "versions": [], "comments": []}

def prot_of(m):
    """Состояние протокола совещания (для записей прежних версий — значения по умолчанию)."""
    p = dict(protocol_default())
    p.update(m.get("protocol") or {})
    p["status"] = {"Подготовка":"Черновик","Направлен на согласование":"На согласовании","На доработке":"Возвращён","Опубликован":"Утверждён"}.get(p["status"],p["status"])
    p.setdefault("history", []); p.setdefault("agreedSections", {}); p.setdefault("dueAt", None)
    p["initiator"] = p.get("sentBy")
    for k in ("route", "versions", "comments"):
        if not isinstance(p.get(k), list): p[k] = []
    return p

def _prot_step_pending(pr):
    for i, s in enumerate(pr["route"]):
        if s.get("state") == "Ожидает": return i, s
    return None, None

def _prot_comment(pr, u, kind, text):
    pr["comments"].append({"ts": now_ms(), "by": u["id"], "kind": kind, "text": (text or "")[:1000]})
    pr["comments"] = pr["comments"][-100:]

def _prot_default_route(db, cur, m):
    """Типовой маршрут: секретарь → председатель → руководитель подразделения (ТЗ §2.9)."""
    route = []
    if m.get("secretary"): route.append({"user": m["secretary"], "role": "Организатор"})
    if m.get("chair") and m["chair"] != m.get("secretary"): route.append({"user": m["chair"], "role": "Председатель"})
    for usr in db.users_public(cur):
        if usr["role"] == "head" and not usr["blocked"] and usr["id"] not in [x["user"] for x in route]:
            route.append({"user": usr["id"], "role": "Руководитель подразделения"}); break
    return route

def _prot_notify_step(db, cur, m, pr, step):
    notify(db, cur, step["user"], "protocol.review", "Протокол на согласование: %s" % m["title"],
           "%s · роль в маршруте: %s" % (m["code"], step.get("role", "Согласующий")), "Совещание", m["id"],
           dedupe="protocol.review:%s:%s:%s:%s" % (m["id"], step["user"], pr["version"], pr.get("sentAt")))

def _protocol_register(db, cur, u, m, fmts, note):
    """Формирование файлов протокола и регистрация версии в M09 (общий код для §2.8 и §2.9)."""
    if docgen is None: raise RpcError("Генератор документов недоступен", "Экспорт", 500, "NO_DOCGEN")
    d = meeting_protocol_doc(db, cur, u, m)
    cur.execute("SELECT id FROM docs WHERE task_id IS NULL AND title=%s", ("Протокол совещания %s" % m["code"],))
    r = cur.fetchone()
    if r:
        doc = db.get_ent(cur, "doc", r["id"])
        if not doc.get("meetingId"):
            doc["meetingId"] = m["id"]; db.save_ent(cur, "doc", doc)
    else:
        n = next_seq(db, cur, "doc")
        doc = dict(id=uid("d"), code="ДОК-%03d" % n, title="Протокол совещания %s" % m["code"], type="Протокол",
                   projectId=None, taskId=None, riskId=None, meetingId=m["id"], status="Проект", author=u["id"], versions=[])
        db.save_ent(cur, "doc", doc)
    v = max([x["v"] for x in (doc.get("versions") or [])] or [0]) + 1
    for fmt in fmts:
        if fmt not in ("docx", "pdf", "xlsx", "html"): raise RpcError("Недопустимый формат протокола: %s" % fmt)
    os.makedirs(FILES_DIR, exist_ok=True)
    stored, primary = [], None
    for i, fmt in enumerate(fmts):
        data = docgen.render(d, fmt)
        fname = "protokol_%s_v%d.%s" % (m["code"], v, fmt)
        path = file_path(doc["id"], v) if i == 0 else file_path(doc["id"], v) + "." + fmt
        with open(path, "wb") as f: f.write(data)
        if i == 0: primary = (fname, len(data))
        stored.append({"fmt": fmt, "name": fname, "size": len(data)})
    cur.execute("INSERT INTO doc_versions(doc_id,v,ts,by_user,size,note,file_name,stored) VALUES(%s,%s,%s,%s,%s,%s,%s,TRUE) "
                "ON CONFLICT (doc_id,v) DO UPDATE SET ts=EXCLUDED.ts, size=EXCLUDED.size, note=EXCLUDED.note, "
                "file_name=EXCLUDED.file_name, stored=TRUE",
                (doc["id"], v, now_ms(), u["id"], primary[1], note, primary[0]))
    db.audit(cur, "AUDIT", "info", u["id"], "docs", "Зарегистрирована версия документа", "Документ", doc["id"],
             {"v": v, "source": "M16"})
    return {"docId": doc["id"], "docCode": doc["code"], "docV": v, "files": stored}

@reg("protocol.route.config")
def h_protocol_route_config(db,cur,u,p):
    guard(db,cur,u,"admin","edit"); s=db.settings(cur)
    routes=s.setdefault("protocolRoutes",{}); routes[p["meetingType"]]=p["route"]
    db.save_settings(cur,s); return routes,msg("Маршрут для типа совещания сохранён")

@reg("protocol.card")
def h_protocol_card(db,cur,u,p):
    m=get_req(db,cur,"meeting",p["id"]); guard(db,cur,u,"meetings","view",m); pr=prot_of(m)
    idx,step=_prot_step_pending(pr)
    return {"version":pr["version"]+1,"initiator":pr.get("sentBy"),"currentApprover":(step or {}).get("user"),
      "route":pr["route"],"sentAt":pr["sentAt"],"dueAt":pr.get("dueAt"),"status":pr["status"],
      "result":pr.get("approvedBy"),"comments":pr["comments"],"history":pr["history"]},None

@reg("protocol.submitApproval")
def h_protocol_submit_approval(db,cur,u,p):
    m=get_req(db,cur,"meeting",p["id"]); mguard2(db,cur,u,"edit","protocolEdit",m); pr=prot_of(m)
    if pr["status"]!="Согласован": raise RpcError("Протокол должен быть согласован")
    pr["status"]="На утверждении"; pr["history"].append({"ts":now_ms(),"by":u["id"],"to":pr["status"]})
    m["protocol"]=pr; db.save_ent(cur,"meeting",m); return pr,None

@reg("protocol.prepare")
@reg("protocol.cancel")
def h_protocol_lifecycle(db,cur,u,p):
    m=get_req(db,cur,"meeting",p["id"]); mguard2(db,cur,u,"edit","protocolEdit",m); pr=prot_of(m)
    if pr["status"] not in PROTOCOL_EDITABLE: raise RpcError("Статус не допускает переход")
    if p.get("_action")=="protocol.cancel" and not p.get("reason"): raise RpcError("Причина аннулирования обязательна")
    pr["status"]="Подготовлен" if p.get("_action")=="protocol.prepare" else "Аннулирован"
    pr["history"].append({"ts":now_ms(),"by":u["id"],"to":pr["status"],"reason":p.get("reason","")})
    m["protocol"]=pr; db.save_ent(cur,"meeting",m); return pr,None

@reg("protocol.reapprove")
def h_protocol_reapprove(db,cur,u,p):
    m=get_req(db,cur,"meeting",p["id"]); mguard2(db,cur,u,"edit","protocolEdit",m); pr=prot_of(m)
    secs=protocol_sections(db,cur,m); old=pr.get("agreedSections",{})
    changed=[x["key"] for x in secs if old.get(x["key"])!=hashlib.sha256(protocol_plain(db,cur,m,[x]).encode()).hexdigest()]
    if not changed: return {"changed":[],"required":False},None
    for step in pr["route"]:
        if not step.get("sections") or set(changed)&set(step["sections"]): step.update(state="Ожидает",ts=None,comment="")
    pr["status"]="Возвращён"; pr["changedSections"]=changed
    pr["history"].append({"ts":now_ms(),"by":u["id"],"to":"Возвращён","changed":changed})
    m["protocol"]=pr; db.save_ent(cur,"meeting",m)
    db.audit(cur,"BUSINESS","warning",u["id"],"meetings","Изменены согласованные разделы протокола","Совещание",m["id"],{"changed":changed,"event":"meeting.protocol.returned"})
    return {"changed":changed,"required":True},None

@reg("protocol.route")
def h_protocol_route(db, cur, u, p):
    """Настройка маршрута согласования (ТЗ §2.9): состав и порядок согласующих."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "protocolEdit", m)
    pr = prot_of(m)
    if pr["status"] not in PROTOCOL_EDITABLE:
        raise RpcError("Маршрут нельзя менять в статусе «%s»" % pr["status"], "Протокол")
    route = []
    for item in (p.get("route") or [])[:8]:
        uid_ = item.get("user") if isinstance(item, dict) else item
        if not uid_: continue
        cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (uid_,))
        if not cur.fetchone(): raise RpcError("Согласующий не найден: %s" % uid_)
        if uid_ in [x["user"] for x in route]: continue
        role = (item.get("role") if isinstance(item, dict) else None) or "Согласующий"
        if role not in PROTOCOL_ROLES + ["Организатор", "Участник", "Уполномоченное лицо"]: role = "Согласующий"
        route.append({"user": uid_, "role": role, "sections": list(dict.fromkeys(item.get("sections",[]))) if isinstance(item,dict) else [], "state": "Ожидает", "ts": None, "comment": ""})
    pr["route"] = route
    pr.pop("agreedSections",None); pr.pop("changedSections",None)
    m["protocol"] = pr
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Настроен маршрут согласования протокола", "Совещание", m["id"],
             {"code": m["code"], "route": [x["user"] for x in route], "event": "MEETING_PROTOCOL_ROUTE_SET"})
    return m, msg("Маршрут согласования сохранён", "Согласующих: %d" % len(route))

@reg("protocol.send")
def h_protocol_send(db, cur, u, p):
    """Направление протокола на согласование: фиксируется дата, маршрут и первый согласующий."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "protocolEdit", m)
    if m["status"] not in ("Проведено", "Протокол утверждён"):
        raise RpcError("Направить можно протокол проведённого совещания", "Протокол")
    pr = prot_of(m)
    if pr["status"] not in PROTOCOL_EDITABLE:
        raise RpcError("Протокол уже в статусе «%s»" % pr["status"], "Протокол")
    if not pr["route"]:
        configured=(db.settings(cur).get("protocolRoutes") or {}).get(m["type"])
        pr["route"] = [dict(x, state="Ожидает", ts=None, comment="") for x in (configured or _prot_default_route(db, cur, m))]
    if not pr["route"]: raise RpcError("Маршрут согласования пуст: назначьте согласующих", "Протокол")
    partial=bool(pr.get("changedSections"))
    for s in pr["route"]:
        if not partial or not s.get("sections") or set(pr["changedSections"])&set(s["sections"]): s.update(state="Ожидает", ts=None, comment="")
    pr["status"] = "На проверке" if pr["route"][0].get("role") in ("Организатор","Секретарь") else "На согласовании"
    pr["sentAt"] = now_ms(); pr["sentBy"] = u["id"]; pr["initiator"] = u["id"]
    pr["dueAt"] = p.get("dueAt") or now_ms() + 3 * DAY * 1000
    pr["history"].append({"ts":now_ms(),"by":u["id"],"from":"Черновик","to":pr["status"],"version":pr["version"]+1,"route":json.loads(json.dumps(pr["route"]))})
    _prot_comment(pr, u, "Направление", p.get("note", ""))
    m["protocol"] = pr
    db.save_ent(cur, "meeting", m)
    _prot_notify_step(db, cur, m, pr, pr["route"][0])
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Протокол направлен на согласование", "Совещание", m["id"],
             {"code": m["code"], "route": [x["user"] for x in pr["route"]], "event": "MEETING_PROTOCOL_SENT_FOR_APPROVAL"})
    return m, msg("Протокол направлен на согласование", "Первый согласующий: %s" % _uname(db, cur, pr["route"][0]["user"]))

@reg("protocol.review")
def h_protocol_review(db, cur, u, p):
    """Результат согласования: «Согласовано» либо «Замечания» (возврат на доработку)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "approveRoute", m)
    pr = prot_of(m)
    if pr["status"] not in ("На проверке", "На согласовании"):
        raise RpcError("Протокол не на согласовании (статус «%s»)" % pr["status"], "Протокол")
    idx, step = _prot_step_pending(pr)
    if not step: raise RpcError("Все согласующие уже дали результат", "Протокол")
    if step["user"] != u["id"] and u["role"] != "admin":
        raise RpcError("Сейчас очередь согласующего: %s" % _uname(db, cur, step["user"]),
                       "403 · Не ваша очередь согласования", 403, "FORBIDDEN")
    decision = p.get("decision")
    if decision not in ("Согласовано", "Замечания"): raise RpcError("Укажите результат: Согласовано или Замечания")
    comment = (p.get("comment") or "")[:1000]
    if decision == "Замечания" and not comment.strip():
        raise RpcError("Замечания должны содержать текст", "Протокол")
    step.update(state=decision, ts=now_ms(), comment=comment)
    previous = pr["status"]
    _prot_comment(pr, u, decision, comment)
    if decision == "Замечания":
        pr["status"] = "Возвращён"
        for uid_ in dict.fromkeys([m.get("secretary"), pr.get("sentBy")]):
            if uid_ and uid_ != u["id"]:
                notify(db, cur, uid_, "protocol.rework", "Протокол возвращён на доработку: %s" % m["title"],
                       "%s · %s: %s" % (m["code"], u["name"], comment[:200]), "Совещание", m["id"],
                       dedupe="protocol.rework:%s:%s:%s" % (m["id"], uid_, now_ms()))
        msg_ = msg("Протокол возвращён на доработку", "Замечания направлены секретарю")
        ev = "MEETING_PROTOCOL_REWORK"
    else:
        nxt_idx, nxt = _prot_step_pending(pr)
        if nxt:
            _prot_notify_step(db, cur, m, pr, nxt)
            msg_ = msg("Согласовано", "Следующий согласующий: %s" % _uname(db, cur, nxt["user"]))
        else:
            pr["status"] = "На утверждении"
            for uid_ in dict.fromkeys([m.get("chair"), m.get("secretary")]):
                if uid_ and uid_ != u["id"]:
                    notify(db, cur, uid_, "protocol.approved", "Протокол согласован: %s" % m["title"],
                           "%s · готов к утверждению" % m["code"], "Совещание", m["id"],
                           dedupe="protocol.agreed:%s:%s:%s" % (m["id"], uid_, pr["version"]))
            msg_ = msg("Протокол согласован", "Все согласующие дали положительный результат")
        ev = "MEETING_PROTOCOL_AGREED"
    if decision == "Согласовано" and idx == 0 and previous == "На проверке": pr["status"] = "На согласовании"
    pr["history"].append({"ts":now_ms(),"by":u["id"],"from":previous,"to":pr["status"],"decision":decision,"comment":comment,"step":idx+1})
    m["protocol"] = pr
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Согласование протокола: " + decision, "Совещание", m["id"],
             {"code": m["code"], "step": idx + 1, "comment": comment, "event": ev})
    return m, msg_

def _protocol_approve(db, cur, u, m, note=""):
    """Утверждение протокола: отдельная версия с файлами и снимком содержания (ТЗ §2.9)."""
    pr = prot_of(m)
    if pr["status"] not in ("Согласован", "На утверждении"):
        raise RpcError("Утвердить можно согласованный протокол (статус «%s»)" % pr["status"], "Протокол")
    if pr["route"] and pr["status"] not in ("Согласован", "На утверждении"):
        raise RpcError("Протокол должен пройти маршрут согласования", "Протокол")
    reg = _protocol_register(db, cur, u, m, ["docx", "pdf"],
                             "Утверждённый протокол %s · редакция %d" % (m["code"], pr["version"] + 1))
    pr["version"] += 1
    # снимок редакции (MTG-09): шаблон и его версия, реквизиты, разделы, контрольная сумма.
    # Изменение шаблона в дальнейшем не меняет ранее выпущенные протоколы.
    tpl = tpl_for_meeting(db, cur, m)
    rq = req_of(db, cur, m)
    secs = protocol_sections(db, cur, m, tpl)
    plain = protocol_plain(db, cur, m, secs)
    pr["versions"].append({"v": pr["version"], "ts": now_ms(), "by": u["id"], "note": (note or "")[:500],
                           "docId": reg["docId"], "docCode": reg["docCode"], "docV": reg["docV"], "files": reg["files"],
                           "agenda": json.loads(json.dumps(m.get("agenda") or [])),
                           "decisions": json.loads(json.dumps(m.get("decisions") or [])),
                           "template": tpl_snapshot(tpl), "requisites": rq,
                           "sections": [{k: s[k] for k in ("key", "type", "title", "body", "auto", "required")} for s in secs],
                           "attachments": json.loads(json.dumps(draft_of(m)["attachments"])),
                           "conclusion": draft_of(m)["conclusion"],
                           "checksum": hashlib.sha256(plain.encode("utf-8")).hexdigest()})
    pr["status"] = "Утверждён"
    pr["agreedSections"] = {s["key"]:hashlib.sha256(protocol_plain(db,cur,m,[s]).encode()).hexdigest() for s in secs}
    pr["history"].append({"ts":now_ms(),"by":u["id"],"to":"Утверждён","version":pr["version"]})
    pr["approvedAt"] = now_ms(); pr["approvedBy"] = u["id"]
    m["protocol"] = pr
    m["status"] = "Протокол утверждён"
    db.save_ent(cur, "meeting", m)
    notify_many(db, cur, [x for x in dict.fromkeys([m["chair"], m["secretary"]] + (m.get("attendees") or [])) if x != u["id"]],
                "protocol.approved", "Протокол утверждён: %s" % m["title"],
                "%s · редакция %d" % (m["code"], pr["version"]), "Совещание", m["id"],
                dedupe_suffix="approved:%d" % pr["version"])
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Утверждён протокол совещания", "Совещание", m["id"],
             {"code": m["code"], "version": pr["version"], "doc": reg["docCode"], "decisions": len(m["decisions"]),
              "event": "MEETING_PROTOCOL_APPROVED"})
    LOG.info("Протокол %s утверждён (редакция %d, документ %s v%d)", m["code"], pr["version"], reg["docCode"], reg["docV"])
    return reg

@reg("protocol.approve")
def h_protocol_approve(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "approve", m); mguard(db, cur, u, "approve", m)
    if m["status"] not in ("Проведено", "Протокол утверждён"):
        raise RpcError("Утверждать можно протокол проведённого совещания", "Протокол")
    reg = _protocol_approve(db, cur, u, m, p.get("note", ""))
    pr = prot_of(m)
    return {"meeting": m, "version": pr["version"], "docId": reg["docId"], "files": reg["files"]}, msg(
        "Протокол утверждён (редакция %d)" % pr["version"], "Версия сохранена в M09, участники оповещены")

@reg("protocol.newVersion")
def h_protocol_new_version(db, cur, u, p):
    """Новая редакция утверждённого протокола: история предыдущих редакций сохраняется."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    pr = prot_of(m)
    if pr["status"] not in ("Утверждён", "Архивный"):
        raise RpcError("Новая редакция создаётся из утверждённого протокола", "Протокол")
    pr["status"] = "Черновик"
    pr["sentAt"] = None; pr["sentBy"] = None; pr["approvedAt"] = None; pr["approvedBy"] = None; pr["publishedAt"] = None
    for s in pr["route"]: s.update(state="Ожидает", ts=None, comment="")
    _prot_comment(pr, u, "Новая редакция", p.get("note", ""))
    m["protocol"] = pr
    m["status"] = "Проведено"
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "warning", u["id"], "meetings", "Создана новая редакция протокола", "Совещание", m["id"],
             {"code": m["code"], "prevVersion": pr["version"], "event": "MEETING_PROTOCOL_VERSION_CREATED"})
    return m, msg("Создана новая редакция", "Утверждённая редакция %d сохранена в истории" % pr["version"])

@reg("protocol.publish")
def h_protocol_publish(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "approve", m); mguard(db, cur, u, "approve", m)
    pr = prot_of(m)
    if pr["status"] != "Утверждён": raise RpcError("Опубликовать можно утверждённый протокол", "Протокол")
    pr["publishedAt"] = now_ms()
    m["protocol"] = pr
    db.save_ent(cur, "meeting", m)
    notify_many(db, cur, [x for x in dict.fromkeys([m["chair"], m["secretary"]] + (m.get("attendees") or [])) if x != u["id"]],
                "protocol.published", "Протокол опубликован: %s" % m["title"],
                "%s · редакция %d" % (m["code"], pr["version"]), "Совещание", m["id"],
                dedupe_suffix="published:%d" % pr["version"])
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Протокол опубликован", "Совещание", m["id"],
             {"code": m["code"], "version": pr["version"], "event": "MEETING_PROTOCOL_PUBLISHED"})
    return m, msg("Протокол опубликован", "Участники оповещены")

@reg("protocol.archive")
def h_protocol_archive(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "approve", m); mguard(db, cur, u, "protocolEdit", m)
    pr = prot_of(m)
    if pr["status"] != "Утверждён": raise RpcError("В архив переводится утверждённый протокол", "Протокол")
    pr["status"] = "Архивный"
    m["protocol"] = pr
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Протокол переведён в архив", "Совещание", m["id"],
             {"code": m["code"], "version": pr["version"], "event": "MEETING_PROTOCOL_ARCHIVED"})
    return m, msg("Протокол в архиве", "История редакций сохранена")

# ================= ТЗ §2.8: формирование протокола, библиотека шаблонов, редактор =================
# §2.8.1 — библиотека шаблонов (6 базовых + пользовательские, версии, признак «по умолчанию»).
# §2.8.2 — структура протокола: общие сведения, присутствовали, повестка, рассмотрение вопросов,
#          решения, контроль исполнения, подписи, приложения.
# §2.8.3 — редактор: автозаполнение, ручная правка, добавление/удаление разделов, приложения,
#          предпросмотр, черновик и итоговый документ (DOCX/PDF в M09).
# MTG-10 — конструктор шаблонов: блоки, переменные meeting.*, копирование, архив, восстановление версии.

TPL_KINDS = ["Рабочее совещание", "Техническое совещание", "Оперативное совещание", "Совещание по проекту",
             "Научно-техническое совещание", "Контроль исполнения поручений", "Пользовательский"]
TPL_STATUSES = ["Действует", "Архивный"]
PROTOCOL_FORMATS = ["Очное", "Дистанционное", "Смешанное"]
DEFAULT_ORG = "Инженерное подразделение"
TPL_MAX_BLOCKS = 40
TPL_MAX_SECTIONS = 60
# тип блока -> (наименование по MTG-10 §13.4, обязательный раздел §2.8.2)
TPL_BLOCK_TYPES = {
    "title":        ("Текстовый заголовок", False),
    "requisites":   ("Реквизиты совещания", True),
    "participants": ("Таблица участников", True),
    "agenda":       ("Список вопросов повестки", True),
    "discussion":   ("Блок обсуждения", False),
    "decisions":    ("Блок решения", True),
    "tasks":        ("Таблица поручений", False),
    "attachments":  ("Приложения", False),
    "signatures":   ("Подписи", True),
    "text":         ("Текстовый блок", False),
    "header":       ("Верхний колонтитул", False),
    "footer":       ("Нижний колонтитул", False),
    "numbering":    ("Нумерация страниц", False),
}
TPL_REQUIRED_BLOCKS = [k for k, v in TPL_BLOCK_TYPES.items() if v[1]]
TPL_SINGLE_BLOCKS = ["header", "footer", "numbering", "title"]
# переменные шаблона (MTG-10 §13.5) — логические поля, не код
TPL_VARS = ["meeting.number", "meeting.date", "meeting.title", "meeting.location", "meeting.chairperson",
            "meeting.secretary", "meeting.organizer", "meeting.participants", "meeting.agenda",
            "meeting.decisions", "meeting.assignments", "meeting.attachments",
            "protocol.number", "protocol.date", "organization"]
TPL_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")

def tpl_block(type_, title="", text="", options=None, key=None):
    label, required = TPL_BLOCK_TYPES[type_]
    return {"id": key or uid("tb"), "type": type_, "title": title or label, "text": text or "",
            "options": dict(options or {}), "required": required}

def _base_blocks(n, extra=(), footer="", dec_opts=None, task_opts=None, disc_opts=None):
    """Базовый состав блоков: 8 разделов §2.8.2 + заголовок, колонтитул и нумерация страниц."""
    k = lambda t: "t%d-%s" % (n, t)
    b = [tpl_block("title", "Протокол совещания", "Протокол № {{protocol.number}} от {{protocol.date}}", key=k("title")),
         tpl_block("requisites", "1. Общие сведения", key=k("requisites")),
         tpl_block("participants", "2. Присутствовали", key=k("participants")),
         tpl_block("agenda", "3. Повестка дня", key=k("agenda")),
         tpl_block("discussion", "4. Рассмотрение вопросов", options=disc_opts, key=k("discussion")),
         tpl_block("decisions", "5. Принятые решения", options=dec_opts, key=k("decisions")),
         tpl_block("tasks", "6. Контроль исполнения", options=task_opts, key=k("tasks")),
         tpl_block("signatures", "7. Подписи", key=k("signatures")),
         tpl_block("attachments", "8. Приложения", key=k("attachments"))]
    for i, (title, text) in enumerate(extra):
        b.append(tpl_block("text", title, text, key="t%d-x%d" % (n, i + 1)))
    b.append(tpl_block("footer", "Нижний колонтитул",
                       footer or "{{organization}} · протокол № {{protocol.number}} от {{protocol.date}}", key=k("footer")))
    b.append(tpl_block("numbering", "Нумерация страниц", key=k("numbering")))
    return b

def base_templates():
    """Шесть базовых шаблонов протокола (ТЗ §2.8.1)."""
    return [
        dict(id="tpl1", code="ШАБ-001", name="Протокол рабочего совещания", kind="Рабочее совещание",
             meetTypes=["Оперативное", "Приёмочное"], isDefault=True, org=DEFAULT_ORG,
             note="Базовый шаблон рабочего совещания подразделения.",
             blocks=_base_blocks(1, extra=[("9. Заключение",
                  "По итогам совещания {{meeting.number}} сформировано поручений: {{meeting.assignments}}.")])),
        dict(id="tpl2", code="ШАБ-002", name="Протокол технического совещания", kind="Техническое совещание",
             meetTypes=["Техническое"], isDefault=False, org=DEFAULT_ORG,
             note="Технические решения, замечания к документации и результаты рассмотрения.",
             blocks=_base_blocks(2, extra=[("9. Технические замечания", "")],
                                 dec_opts={"criteria": True, "coassignees": True})),
        dict(id="tpl3", code="ШАБ-003", name="Протокол оперативного совещания", kind="Оперативное совещание",
             meetTypes=["Оперативное"], isDefault=False, org=DEFAULT_ORG,
             note="Краткая форма: сжатое изложение обсуждения и акцент на поручениях.",
             blocks=_base_blocks(3, disc_opts={"short": True}, task_opts={"overdue": True})),
        dict(id="tpl4", code="ШАБ-004", name="Протокол совещания по проекту", kind="Совещание по проекту",
             meetTypes=["Совещание с заказчиком"], isDefault=False, org=DEFAULT_ORG,
             note="Проектные совещания: состояние проекта, сроки, риски, поручения.",
             blocks=_base_blocks(4, extra=[("9. Состояние проекта", ""), ("10. Риски и ограничения", "")])),
        dict(id="tpl5", code="ШАБ-005", name="Протокол научно-технического совещания", kind="Научно-техническое совещание",
             meetTypes=[], isDefault=False, org=DEFAULT_ORG,
             note="НТС: рассмотрение научно-технических вопросов и обоснование выводов.",
             blocks=_base_blocks(5, extra=[("9. Научно-технические выводы", "")],
                                 dec_opts={"criteria": True})),
        dict(id="tpl6", code="ШАБ-006", name="Протокол совещания по контролю исполнения поручений",
             kind="Контроль исполнения поручений", meetTypes=[], isDefault=False, org=DEFAULT_ORG,
             note="Контроль исполнения: состояние поручений, просрочки, корректирующие решения.",
             blocks=_base_blocks(6, extra=[("9. Сводка по просроченным поручениям", "")],
                                 task_opts={"overdue": True, "criteria": True})),
    ]

def tpl_check_vars(text, where="текст блока"):
    for v in TPL_VAR_RE.findall(str(text or "")):
        if v not in TPL_VARS:
            raise RpcError("Неизвестная переменная «%s» (%s). Допустимые: %s" % (v, where, ", ".join(TPL_VARS)),
                           "Шаблон протокола")

def tpl_norm(blocks):
    """Проверка и нормализация состава блоков шаблона (MTG-10 §13.4)."""
    if not isinstance(blocks, list) or not blocks:
        raise RpcError("Шаблон должен содержать хотя бы один блок", "Шаблон протокола")
    if len(blocks) > TPL_MAX_BLOCKS:
        raise RpcError("В шаблоне не более %d блоков" % TPL_MAX_BLOCKS, "Шаблон протокола")
    out, seen, ids = [], {}, set()
    for b in blocks:
        if not isinstance(b, dict): raise RpcError("Некорректное описание блока шаблона", "Шаблон протокола")
        t = b.get("type")
        if t not in TPL_BLOCK_TYPES:
            raise RpcError("Неизвестный тип блока: %s. Допустимые: %s" % (t, ", ".join(TPL_BLOCK_TYPES)),
                           "Шаблон протокола")
        if t in TPL_SINGLE_BLOCKS and seen.get(t):
            raise RpcError("Блок «%s» может быть в шаблоне только один" % TPL_BLOCK_TYPES[t][0], "Шаблон протокола")
        seen[t] = seen.get(t, 0) + 1
        title = str(b.get("title") or TPL_BLOCK_TYPES[t][0]).strip()[:200]
        text = str(b.get("text") or "")[:4000]
        opts = b.get("options") or {}
        if not isinstance(opts, dict) or len(opts) > 10:
            raise RpcError("Некорректные параметры блока «%s»" % title, "Шаблон протокола")
        tpl_check_vars(title, "заголовок блока"); tpl_check_vars(text)
        id_ = str(b.get("id") or uid("tb"))
        if id_ in ids: raise RpcError("Повторяющийся идентификатор блока: %s" % id_, "Шаблон протокола")
        ids.add(id_)
        out.append({"id": id_, "type": t, "title": title, "text": text,
                    "options": {str(k)[:40]: opts[k] for k in opts}, "required": TPL_BLOCK_TYPES[t][1]})
    missing = [TPL_BLOCK_TYPES[t][0] for t in TPL_REQUIRED_BLOCKS if not seen.get(t)]
    if missing:
        raise RpcError("В шаблоне отсутствуют обязательные разделы (§2.8.2): %s" % "; ".join(missing),
                       "Шаблон протокола")
    return out

def tpl_pub(t, full=False):
    """Публичное представление шаблона (каталог MTG-10)."""
    r = {k: t.get(k) for k in ("id", "code", "name", "kind", "meetTypes", "version", "status", "isDefault",
                               "org", "note", "author", "createdAt", "updatedAt", "updatedBy")}
    r["blocksCount"] = len(t.get("blocks") or [])
    r["versionsCount"] = len(t.get("history") or [])
    if full:
        r["blocks"] = t.get("blocks") or []
        r["history"] = [{k: h.get(k) for k in ("v", "ts", "by", "note")} for h in (t.get("history") or [])]
    return r

def tpl_snapshot(t):
    return {"id": t["id"], "code": t["code"], "name": t["name"], "version": t.get("version", 1),
            "kind": t.get("kind", "")} if t else {}

def _tpl_seed_cur(db, cur):
    """Создание отсутствующих базовых шаблонов на переданном курсоре (идемпотентно)."""
    added = 0
    for t in base_templates():
        cur.execute("SELECT 1 FROM templates WHERE id=%s OR code=%s", (t["id"], t["code"]))
        if cur.fetchone(): continue
        now = now_ms()
        cur.execute("INSERT INTO templates(id,code,name,kind,meet_types,version,status,is_default,org,note,"
                    "blocks,history,author,created_at,updated_at,updated_by) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (t["id"], t["code"], t["name"], t["kind"], psycopg2.extras.Json(t["meetTypes"]), 1,
                     "Действует", t["isDefault"], t["org"], t["note"],
                     psycopg2.extras.Json(tpl_norm(t["blocks"])), psycopg2.extras.Json([]),
                     "u1", now, now, "u1"))
        added += 1
    if added:
        db.bump(cur)
        db.invalidate_state_cache()
        LOG.info("Библиотека шаблонов протокола: создано базовых шаблонов — %d", added)
    return added

def ensure_base_templates(db):
    """Базовые шаблоны §2.8.1 создаются однократно (идемпотентно)."""
    conn = db.get()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            added = _tpl_seed_cur(db, cur)
        conn.commit()
        return added
    finally: db.put(conn)

def tpl_for_meeting(db, cur, m):
    """Выбор шаблона: реквизиты совещания → шаблон по виду совещания → «по умолчанию» → первый действующий."""
    rq = m.get("requisites") or {}
    if rq.get("templateId"):
        t = db.get_ent(cur, "template", rq["templateId"])
        if t and t["status"] == "Действует": return t
    acts = [t for t in db.all_ent(cur, "template") if t["status"] == "Действует"]
    acts.sort(key=lambda t: t["code"])
    for t in acts:
        if m.get("type") in (t.get("meetTypes") or []): return t
    for t in acts:
        if t.get("isDefault"): return t
    return acts[0] if acts else None

def req_of(db, cur, m):
    """Реквизиты протокола с автозаполнением (§2.8.2 п.1, §2.8.3 автозаполнение)."""
    rq = dict(m.get("requisites") or {})
    s = db.settings(cur)
    num = rq.get("number") or ("П-%s" % str(m.get("code", "")).replace("СОВ-", ""))
    return {"org": rq.get("org") or s.get("orgName") or DEFAULT_ORG,
            "department": rq.get("department") or "",
            "place": rq.get("place") or "",
            "format": rq.get("format") if rq.get("format") in PROTOCOL_FORMATS else "Очное",
            "organizer": rq.get("organizer") or m.get("secretary") or "",
            "number": num, "date": rq.get("date") or m.get("date") or dISO(today()),
            "templateId": rq.get("templateId") or ""}

def tpl_context(db, cur, m, rq=None):
    """Значения переменных meeting.* / protocol.* для подстановки в шаблон (MTG-10 §13.5)."""
    rq = rq or req_of(db, cur, m)
    parts = part_norm(m)
    ag = m.get("agenda") or []
    decs = m.get("decisions") or []
    tasks = [t for x in decs for t in dec_task_ids(x)]
    atts = (m.get("draft") or {}).get("attachments") or []
    return {
        "meeting.number": m.get("code", ""), "meeting.date": _fd(m.get("date")),
        "meeting.title": m.get("title", ""), "meeting.location": rq.get("place") or "не указано",
        "meeting.chairperson": _uname(db, cur, m.get("chair")), "meeting.secretary": _uname(db, cur, m.get("secretary")),
        "meeting.organizer": _uname(db, cur, rq.get("organizer")) or "не назначен",
        "meeting.participants": "; ".join(_uname(db, cur, a["userId"]) for a in parts) or "состав не зарегистрирован",
        "meeting.agenda": "; ".join("%s. %s" % (a.get("n", i + 1), a.get("title", "")) for i, a in enumerate(ag)) or "повестка не сформирована",
        "meeting.decisions": "; ".join(x.get("text", "") for x in decs) or "решения не зарегистрированы",
        "meeting.assignments": str(len(tasks)),
        "meeting.attachments": "; ".join(x.get("name", "") for x in atts) or "приложения не зарегистрированы",
        "protocol.number": rq.get("number", ""), "protocol.date": _fd(rq.get("date")),
        "organization": rq.get("org") or DEFAULT_ORG,
    }

def tpl_render(text, ctx):
    return TPL_VAR_RE.sub(lambda mo: str(ctx.get(mo.group(1), mo.group(0))), str(text or ""))

def draft_of(m):
    d = dict(m.get("draft") or {})
    for k in ("sections", "attachments"):
        if not isinstance(d.get(k), list): d[k] = []
    d.setdefault("conclusion", ""); d.setdefault("note", "")
    return d

def protocol_sections(db, cur, m, tpl=None):
    """Разделы протокола: состав из шаблона + правки черновика (§2.8.3)."""
    tpl = tpl if tpl is not None else tpl_for_meeting(db, cur, m)
    blocks = (tpl or {}).get("blocks") or _base_blocks(0)
    dr = draft_of(m)
    saved = {s.get("key"): s for s in dr["sections"] if isinstance(s, dict)}
    out, keys = [], set()
    for b in blocks:
        auto = b["type"] not in ("text", "title", "header", "footer", "numbering")
        s = {"key": b["id"], "type": b["type"], "title": b["title"], "text": b.get("text", ""),
             "required": b["required"], "options": b.get("options") or {}, "auto": auto,
             "body": "", "custom": False}
        sv = saved.get(b["id"])
        if sv:
            s["title"] = str(sv.get("title") or s["title"])[:200]
            s["body"] = str(sv.get("body") or "")[:20000]
            if not s["required"] and auto: s["auto"] = bool(sv.get("auto", True))
        out.append(s); keys.add(b["id"])
    for sv in dr["sections"]:
        if not isinstance(sv, dict) or sv.get("key") in keys: continue
        out.append({"key": sv.get("key"), "type": "text", "title": str(sv.get("title") or "Раздел")[:200],
                    "text": "", "required": False, "options": {}, "auto": False,
                    "body": str(sv.get("body") or "")[:20000], "custom": True})
    return out[:TPL_MAX_SECTIONS]

def protocol_plain(db, cur, m, secs=None, ctx=None):
    """Текстовое представление протокола (предпросмотр MTG-09 и контрольная сумма версии)."""
    rq = req_of(db, cur, m)
    ctx = ctx or tpl_context(db, cur, m, rq)
    secs = secs if secs is not None else protocol_sections(db, cur, m)
    lines = ["%s. Протокол № %s от %s" % (rq["org"], rq["number"], _fd(rq["date"])), m.get("title", "")]
    for s in secs:
        if s["type"] in ("header", "footer", "numbering"): continue
        if s["type"] == "title":
            lines.append(tpl_render(s["text"] or s["title"], ctx)); continue
        lines.append(s["title"])
        if s["auto"]: lines.append(_section_plain(db, cur, m, s, rq))
        if s["body"]: lines.append(s["body"])
        if s["type"] == "text" and s["text"]: lines.append(tpl_render(s["text"], ctx))
    dr = draft_of(m)
    if dr["conclusion"]: lines += ["Заключение", dr["conclusion"]]
    return "\n".join(x for x in lines if x)

def _section_plain(db, cur, m, s, rq):
    """Краткое автозаполнение раздела для текстового предпросмотра."""
    t = s["type"]
    if t == "requisites":
        return "; ".join("%s: %s" % (k, v) for k, v in [
            ("Организация", rq["org"]), ("Подразделение", rq["department"] or "—"),
            ("Наименование", m.get("title", "")), ("Номер протокола", rq["number"]),
            ("Дата протокола", _fd(rq["date"])), ("Дата совещания", _fd(m.get("date"))),
            ("Место", rq["place"] or "—"), ("Формат", rq["format"]),
            ("Председатель", _uname(db, cur, m.get("chair"))), ("Секретарь", _uname(db, cur, m.get("secretary"))),
            ("Организатор", _uname(db, cur, rq["organizer"]) or "—")])
    if t == "participants":
        parts = part_norm(m)
        return "; ".join("%s (%s, %s)" % (_uname(db, cur, a["userId"]), a["role"], a["participation"])
                         for a in parts) or "Состав участников не зарегистрирован."
    if t == "agenda":
        ag = m.get("agenda") or []
        return "; ".join("%s. %s — %s" % (a.get("n", i + 1), a.get("title", ""), _uname(db, cur, a.get("reporter")))
                         for i, a in enumerate(ag)) or "Вопросы повестки не зарегистрированы."
    if t == "discussion":
        ag = m.get("agenda") or []
        out = []
        for a in ag:
            out.append("Вопрос %s. %s: %s" % (a.get("n", ""), a.get("title", ""),
                       a.get("discussion") or a.get("summary") or a.get("fact") or "обсуждение не зафиксировано"))
            if a.get("summary"): out.append("Краткое содержание доклада: %s" % a["summary"])
            if a.get("positions"): out.append("Основные позиции: %s" % a["positions"])
            if a.get("remarks"): out.append("Замечания и предложения: %s" % a["remarks"])
            if a.get("proposals"): out.append("Предложения: %s" % a["proposals"])
            if a.get("dissent"): out.append("Разногласия: %s" % a["dissent"])
            if a.get("problems"): out.append("Выявленные проблемы: %s" % a["problems"])
            if a.get("outcome"): out.append("Итог рассмотрения: %s" % a["outcome"])
        return "\n".join(out) or "Материалы обсуждения не зарегистрированы."
    if t == "decisions":
        decs = m.get("decisions") or []
        return "; ".join("%s (ответственный %s, срок %s)" % (x.get("text", ""), _uname(db, cur, x.get("resp")),
                         _fd(x.get("due"))) for x in decs) or "Решения не зарегистрированы."
    if t == "tasks":
        rows = []
        for x in m.get("decisions") or []:
            for tid in dec_task_ids(x):
                t2 = db.get_ent(cur, "task", tid)
                if t2: rows.append("%s %s — %s, %s, %d%%" % (t2["code"], t2["title"],
                                   _uname(db, cur, t2["assignee"]), _fd(t2["end"]), t2["progress"]))
        return "; ".join(rows) or "Поручения не созданы."
    if t == "signatures":
        return "Председатель: %s; секретарь: %s" % (_uname(db, cur, m.get("chair")), _uname(db, cur, m.get("secretary")))
    if t == "attachments":
        atts = draft_of(m)["attachments"]
        return "; ".join("%s%s" % (x.get("name", ""), " (версия %s)" % x["docV"] if x.get("docV") else "")
                         for x in atts) or "Приложения не зарегистрированы."
    return ""

def _prot_editable(m):
    pr = prot_of(m)
    if pr["status"] not in PROTOCOL_EDITABLE:
        raise RpcError("Протокол в статусе «%s» не редактируется: создайте новую редакцию (MTG-09)" % pr["status"],
                       "Протокол", 409, "PROTOCOL_LOCKED")
    return pr

def _draft_touch(m, u, pr=None):
    dr = draft_of(m)
    dr["updatedAt"] = now_ms(); dr["updatedBy"] = u["id"]
    tpl = m.get("_tpl_cache")
    if tpl: dr["templateId"] = tpl["id"]; dr["templateV"] = tpl.get("version", 1)
    m["draft"] = dr
    if pr is not None and pr["status"] == "Подготовка":
        pr["status"] = "Черновик"; m["protocol"] = pr
    return dr

# ---------------- Каталог и конструктор шаблонов (MTG-10) ----------------

@reg("template.list")
def h_template_list(db, cur, u, p):
    guard(db, cur, u, "meetings", "view")
    items = db.all_ent(cur, "template")
    if p.get("status"):
        if p["status"] not in TPL_STATUSES: raise RpcError("Неизвестный статус шаблона: %s" % p["status"])
        items = [t for t in items if t["status"] == p["status"]]
    if p.get("kind"): items = [t for t in items if t["kind"] == p["kind"]]
    if p.get("meetType"): items = [t for t in items if p["meetType"] in (t.get("meetTypes") or [])]
    items.sort(key=lambda t: t["code"])
    return {"items": [tpl_pub(t) for t in items], "kinds": TPL_KINDS, "blockTypes": TPL_BLOCK_TYPES,
            "variables": TPL_VARS, "default": next((t["id"] for t in items if t.get("isDefault")), "")}, msg(
        "Шаблонов: %d" % len(items), "Библиотека шаблонов протокола · ТЗ §2.8.1")

@reg("template.get")
def h_template_get(db, cur, u, p):
    guard(db, cur, u, "meetings", "view")
    t = get_req(db, cur, "template", p["id"])
    return tpl_pub(t, full=True), msg("Шаблон %s" % t["code"], "%s · версия %d" % (t["name"], t["version"]))

def _tpl_code(db, cur):
    """Следующий свободный код шаблона (базовые шаблоны занимают ШАБ-001…ШАБ-006)."""
    used = {x["code"] for x in db.all_ent(cur, "template")}
    n = next_seq(db, cur, "template")
    while ("ШАБ-%03d" % n) in used: n += 1
    s = db.settings(cur); s["seq"]["template"] = n; db.save_settings(cur, s)
    return "ШАБ-%03d" % n

def _tpl_save_new(db, cur, u, t):
    t = dict(t)
    t.update(id=t.get("id") or uid("tpl"), code=_tpl_code(db, cur), version=1, status="Действует",
             isDefault=bool(t.get("isDefault")), author=u["id"], createdAt=now_ms(),
             updatedAt=now_ms(), updatedBy=u["id"], history=[], blocks=tpl_norm(t.get("blocks") or []))
    if t["isDefault"]:
        for o in db.all_ent(cur, "template"):
            if o.get("isDefault"):
                o["isDefault"] = False; db.save_ent(cur, "template", o)
    db.save_ent(cur, "template", t)
    return t

@reg("template.create")
def h_template_create(db, cur, u, p):
    """Создание шаблона администратором (§2.8.1)."""
    guard(db, cur, u, "admin", "edit"); mguard(db, cur, u, "templates")
    req(p, "name")
    name = str(p["name"]).strip()[:200]
    kind = p.get("kind") or "Пользовательский"
    if kind not in TPL_KINDS: raise RpcError("Неизвестный вид шаблона: %s" % kind, "Шаблон протокола")
    mts = p.get("meetTypes") or []
    if not isinstance(mts, list) or len(mts) > 10: raise RpcError("Некорректный список видов совещаний", "Шаблон протокола")
    for x in db.all_ent(cur, "template"):
        if x["name"].lower() == name.lower(): raise RpcError("Шаблон с таким названием уже существует", "Шаблон протокола")
    blocks = p.get("blocks")
    if blocks is None:
        blocks = _base_blocks(0)
    t = _tpl_save_new(db, cur, u, dict(name=name, kind=kind, meetTypes=mts, org=str(p.get("org") or DEFAULT_ORG)[:200],
                                      note=str(p.get("note") or "")[:1000], blocks=blocks, isDefault=p.get("isDefault")))
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Создан шаблон протокола", "Шаблон", t["id"],
             {"code": t["code"], "name": t["name"], "blocks": len(t["blocks"]), "event": "PROTOCOL_TEMPLATE_CREATED"})
    return tpl_pub(t, full=True), msg("Шаблон создан: %s" % t["code"], "%s · блоков: %d" % (t["name"], len(t["blocks"])))

@reg("template.copy")
def h_template_copy(db, cur, u, p):
    """Копирование шаблона (MTG-10): новая запись версии 1."""
    guard(db, cur, u, "admin", "edit"); mguard(db, cur, u, "templates")
    src = get_req(db, cur, "template", p["id"])
    name = str(p.get("name") or ("%s (копия)" % src["name"])).strip()[:200]
    for x in db.all_ent(cur, "template"):
        if x["name"].lower() == name.lower(): raise RpcError("Шаблон с таким названием уже существует", "Шаблон протокола")
    blocks = json.loads(json.dumps(src["blocks"]))
    t = _tpl_save_new(db, cur, u, dict(name=name, kind=src["kind"], meetTypes=list(src.get("meetTypes") or []),
                                      org=src.get("org") or DEFAULT_ORG,
                                      note=str(p.get("note") or ("Копия шаблона %s" % src["code"]))[:1000],
                                      blocks=blocks, isDefault=False))
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Скопирован шаблон протокола", "Шаблон", t["id"],
             {"code": t["code"], "source": src["code"], "event": "PROTOCOL_TEMPLATE_COPIED"})
    return tpl_pub(t, full=True), msg("Шаблон скопирован: %s" % t["code"], "Источник: %s" % src["code"])

@reg("template.update")
def h_template_update(db, cur, u, p):
    """Изменение шаблона: версия +1, предыдущая сохраняется в истории.
    Ранее сформированные протоколы не изменяются (в версии хранится снимок шаблона)."""
    guard(db, cur, u, "admin", "edit"); mguard(db, cur, u, "templates")
    t = get_req(db, cur, "template", p["id"])
    if t["status"] != "Действует": raise RpcError("Архивный шаблон не редактируется: восстановите его", "Шаблон протокола")
    before = tpl_pub(t)
    prev_blocks = json.loads(json.dumps(t.get("blocks") or []))
    if p.get("name") is not None:
        name = str(p["name"]).strip()[:200]
        if not name: raise RpcError("Не заполнено название шаблона", "Шаблон протокола")
        for x in db.all_ent(cur, "template"):
            if x["id"] != t["id"] and x["name"].lower() == name.lower():
                raise RpcError("Шаблон с таким названием уже существует", "Шаблон протокола")
        t["name"] = name
    if p.get("kind") is not None:
        if p["kind"] not in TPL_KINDS: raise RpcError("Неизвестный вид шаблона: %s" % p["kind"], "Шаблон протокола")
        t["kind"] = p["kind"]
    if p.get("meetTypes") is not None:
        if not isinstance(p["meetTypes"], list) or len(p["meetTypes"]) > 10:
            raise RpcError("Некорректный список видов совещаний", "Шаблон протокола")
        t["meetTypes"] = p["meetTypes"]
    if p.get("org") is not None: t["org"] = str(p["org"])[:200]
    if p.get("note") is not None: t["note"] = str(p["note"])[:1000]
    if p.get("blocks") is not None: t["blocks"] = tpl_norm(p["blocks"])
    t["history"] = (t.get("history") or []) + [{"v": t["version"], "ts": now_ms(), "by": u["id"],
                                               "note": str(p.get("note") or "Изменение шаблона")[:500],
                                               "blocks": prev_blocks,
                                               "name": before["name"], "kind": before["kind"],
                                               "meetTypes": before["meetTypes"], "org": before["org"]}]
    t["history"] = t["history"][-50:]
    t["version"] += 1
    t["updatedAt"] = now_ms(); t["updatedBy"] = u["id"]
    db.save_ent(cur, "template", t)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Изменён шаблон протокола", "Шаблон", t["id"],
             {"code": t["code"], "version": t["version"], "event": "PROTOCOL_TEMPLATE_UPDATED"})
    return tpl_pub(t, full=True), msg("Шаблон обновлён (версия %d)" % t["version"],
                                      "Ранее выпущенные протоколы не изменяются")

@reg("template.default")
def h_template_default(db, cur, u, p):
    """Признак «шаблон по умолчанию» — единственный в библиотеке."""
    guard(db, cur, u, "admin", "edit"); mguard(db, cur, u, "templates")
    t = get_req(db, cur, "template", p["id"])
    if t["status"] != "Действует": raise RpcError("Архивный шаблон не может быть шаблоном по умолчанию", "Шаблон протокола")
    for o in db.all_ent(cur, "template"):
        if o.get("isDefault") != (o["id"] == t["id"]):
            o["isDefault"] = (o["id"] == t["id"]); o["updatedAt"] = now_ms(); o["updatedBy"] = u["id"]
            db.save_ent(cur, "template", o)
    t = get_req(db, cur, "template", t["id"])
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Изменён шаблон протокола по умолчанию", "Шаблон", t["id"],
             {"code": t["code"], "event": "PROTOCOL_TEMPLATE_DEFAULT"})
    return tpl_pub(t), msg("Шаблон по умолчанию: %s" % t["code"], t["name"])

@reg("template.archive")
def h_template_archive(db, cur, u, p):
    guard(db, cur, u, "admin", "edit"); mguard(db, cur, u, "templates")
    t = get_req(db, cur, "template", p["id"])
    if t["status"] == "Архивный": raise RpcError("Шаблон уже в архиве", "Шаблон протокола")
    if t.get("isDefault"):
        raise RpcError("Шаблон по умолчанию нельзя архивировать: назначьте другой шаблон", "Шаблон протокола")
    used = [m["code"] for m in db.all_ent(cur, "meeting")
            if (m.get("requisites") or {}).get("templateId") == t["id"]]
    if used and not p.get("confirm"):
        raise RpcError("Шаблон выбран в совещаниях: %s. Подтвердите архивирование." % ", ".join(used[:5]),
                       "Требуется подтверждение", 409, "NEED_CONFIRM")
    t["status"] = "Архивный"; t["updatedAt"] = now_ms(); t["updatedBy"] = u["id"]
    db.save_ent(cur, "template", t)
    db.audit(cur, "AUDIT", "warning", u["id"], "meetings", "Шаблон протокола переведён в архив", "Шаблон", t["id"],
             {"code": t["code"], "event": "PROTOCOL_TEMPLATE_ARCHIVED"})
    return tpl_pub(t), msg("Шаблон в архиве", "Ранее выпущенные протоколы сохранены")

@reg("template.restore")
def h_template_restore(db, cur, u, p):
    guard(db, cur, u, "admin", "edit"); mguard(db, cur, u, "templates")
    t = get_req(db, cur, "template", p["id"])
    if t["status"] != "Архивный": raise RpcError("Шаблон не в архиве", "Шаблон протокола")
    t["status"] = "Действует"; t["updatedAt"] = now_ms(); t["updatedBy"] = u["id"]
    db.save_ent(cur, "template", t)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Шаблон протокола восстановлен из архива", "Шаблон", t["id"],
             {"code": t["code"], "event": "PROTOCOL_TEMPLATE_RESTORED"})
    return tpl_pub(t), msg("Шаблон восстановлен", t["name"])

@reg("template.rollback")
def h_template_rollback(db, cur, u, p):
    """Восстановление предыдущей версии шаблона (MTG-10)."""
    guard(db, cur, u, "admin", "edit"); mguard(db, cur, u, "templates")
    t = get_req(db, cur, "template", p["id"])
    hist = t.get("history") or []
    if not hist: raise RpcError("У шаблона нет сохранённых предыдущих версий", "Шаблон протокола")
    v = p.get("v")
    h = next((x for x in hist if x["v"] == v), None) if v else hist[-1]
    if not h: raise RpcError("Версия шаблона не найдена: %s" % v, "Шаблон протокола", 404, "NOT_FOUND")
    t["history"] = hist + [{"v": t["version"], "ts": now_ms(), "by": u["id"],
                            "note": "Откат к версии %d" % h["v"],
                            "blocks": json.loads(json.dumps(t["blocks"])), "name": t["name"],
                            "kind": t["kind"], "meetTypes": t["meetTypes"], "org": t["org"]}]
    t["blocks"] = tpl_norm(h.get("blocks") or t["blocks"])
    t["name"] = h.get("name") or t["name"]; t["kind"] = h.get("kind") or t["kind"]
    t["meetTypes"] = h.get("meetTypes") or t["meetTypes"]; t["org"] = h.get("org") or t["org"]
    t["version"] += 1; t["updatedAt"] = now_ms(); t["updatedBy"] = u["id"]
    db.save_ent(cur, "template", t)
    db.audit(cur, "AUDIT", "warning", u["id"], "meetings", "Восстановлена версия шаблона протокола", "Шаблон", t["id"],
             {"code": t["code"], "from": h["v"], "version": t["version"], "event": "PROTOCOL_TEMPLATE_ROLLBACK"})
    return tpl_pub(t, full=True), msg("Восстановлена версия %d" % h["v"], "Текущая версия шаблона: %d" % t["version"])

@reg("template.preview")
def h_template_preview(db, cur, u, p):
    """Предпросмотр шаблона: на данных совещания либо на демонстрационном наборе."""
    guard(db, cur, u, "meetings", "view")
    t = get_req(db, cur, "template", p["id"])
    if p.get("meetingId"):
        m = get_req(db, cur, "meeting", p["meetingId"])
        rq = req_of(db, cur, m)
        secs = protocol_sections(db, cur, m, t)
        ctx = tpl_context(db, cur, m, rq)
        plain = protocol_plain(db, cur, m, secs, ctx)
        code = m["code"]
    else:
        rq = {"org": t.get("org") or DEFAULT_ORG, "department": "", "place": "Каб. 214", "format": "Очное",
              "organizer": "", "number": "П-ДЕМО-001", "date": dISO(today())}
        ctx = {"meeting.number": "СОВ-ДЕМО-001", "meeting.date": _fd(dISO(today())),
               "meeting.title": "Демонстрационное совещание", "meeting.location": rq["place"],
               "meeting.chairperson": "Морозов Дмитрий", "meeting.secretary": "Волкова Елена",
               "meeting.organizer": "Волкова Елена", "meeting.participants": "Морозов Дмитрий; Волкова Елена",
               "meeting.agenda": "1. Демонстрационный вопрос", "meeting.decisions": "1. Демонстрационное решение",
               "meeting.assignments": "1", "meeting.attachments": "Приложение 1 (демо)",
               "protocol.number": rq["number"], "protocol.date": _fd(rq["date"]), "organization": rq["org"]}
        secs = [{"key": b["id"], "type": b["type"], "title": b["title"], "text": b["text"],
                 "required": b["required"], "options": b["options"], "body": "", "custom": False,
                 "auto": b["type"] not in ("text", "title", "header", "footer", "numbering")} for b in t["blocks"]]
        lines = ["%s. Протокол № %s от %s" % (rq["org"], rq["number"], _fd(rq["date"])), ctx["meeting.title"]]
        for s in secs:
            if s["type"] in ("header", "footer", "numbering"): continue
            if s["type"] == "title": lines.append(tpl_render(s["text"] or s["title"], ctx)); continue
            lines.append(s["title"])
            if s["type"] == "text": lines.append(tpl_render(s["text"], ctx) or "—")
            else: lines.append("[%s]" % TPL_BLOCK_TYPES[s["type"]][0])
        plain = "\n".join(lines); code = "демо"
    return {"template": tpl_pub(t), "plain": plain, "code": code,
            "blocks": [{"title": s["title"], "type": s["type"], "text": tpl_render(s["text"], ctx),
                        "required": s["required"]} for s in secs],
            "header": tpl_render(next((b["text"] for b in t["blocks"] if b["type"] == "header"), ""), ctx),
            "footer": tpl_render(next((b["text"] for b in t["blocks"] if b["type"] == "footer"), ""), ctx)}, msg(
        "Предпросмотр шаблона %s" % t["code"], "Данные: %s" % code)

# ---------------- Реквизиты протокола и редактор черновика (MTG-09) ----------------

@reg("meeting.requisites")
def h_meeting_requisites(db, cur, u, p):
    """Реквизиты протокола: организация/подразделение, место, формат, организатор, номер, дата, шаблон."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    _prot_editable(m)
    rq = req_of(db, cur, m)
    for k in ("org", "department", "place", "number"):
        if p.get(k) is not None:
            lim = 200 if k != "number" else 50
            rq[k] = str(p[k]).strip()[:lim]
    if not rq["org"]: raise RpcError("Не заполнено наименование организации", "Реквизиты протокола")
    if not rq["number"]: raise RpcError("Не заполнен номер протокола", "Реквизиты протокола")
    if p.get("format") is not None:
        if p["format"] not in PROTOCOL_FORMATS:
            raise RpcError("Неизвестный формат проведения: %s. Допустимые: %s" % (p["format"], ", ".join(PROTOCOL_FORMATS)),
                           "Реквизиты протокола")
        rq["format"] = p["format"]
    if p.get("date") is not None:
        check_date(p["date"], "дата протокола"); rq["date"] = p["date"]
    if p.get("organizer") is not None:
        if p["organizer"]:
            cur.execute("SELECT 1 FROM users WHERE id=%s AND NOT blocked", (p["organizer"],))
            if not cur.fetchone(): raise RpcError("Организатор не найден в справочнике сотрудников", "Реквизиты протокола")
        rq["organizer"] = p["organizer"]
    if p.get("templateId") is not None:
        if p["templateId"]:
            t = get_req(db, cur, "template", p["templateId"])
            if t["status"] != "Действует": raise RpcError("Выбран архивный шаблон", "Реквизиты протокола")
        rq["templateId"] = p["templateId"]
    for x in db.all_ent(cur, "meeting"):
        if x["id"] != m["id"] and req_of(db, cur, x)["number"] == rq["number"]:
            raise RpcError("Номер протокола %s уже занят совещанием %s" % (rq["number"], x["code"]), "Реквизиты протокола")
    m["requisites"] = rq
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Изменены реквизиты протокола", "Совещание", m["id"],
             {"code": m["code"], "number": rq["number"], "template": rq["templateId"], "event": "MEETING_REQUISITES_CHANGED"})
    return {"meeting": m, "requisites": rq, "template": tpl_snapshot(tpl_for_meeting(db, cur, m))}, msg(
        "Реквизиты протокола сохранены", "Протокол № %s от %s" % (rq["number"], _fd(rq["date"])))

@reg("meeting.protocol.draft.get")
def h_protocol_draft_get(db, cur, u, p):
    """Черновик протокола: автозаполнение по шаблону + сохранённые правки (§2.8.3)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    tpl = tpl_for_meeting(db, cur, m)
    rq = req_of(db, cur, m)
    secs = protocol_sections(db, cur, m, tpl)
    ctx = tpl_context(db, cur, m, rq)
    dr = draft_of(m)
    return {"sections": secs, "conclusion": dr["conclusion"], "attachments": dr["attachments"],
            "requisites": rq, "template": tpl_snapshot(tpl), "context": ctx,
            "updatedAt": dr.get("updatedAt"), "updatedBy": dr.get("updatedBy"),
            "status": prot_of(m)["status"], "editable": prot_of(m)["status"] in PROTOCOL_EDITABLE,
            "blockTypes": TPL_BLOCK_TYPES, "variables": TPL_VARS}, msg(
        "Черновик протокола", "Шаблон %s · разделов: %d" % ((tpl or {}).get("code", "—"), len(secs)))

@reg("meeting.protocol.draft.save")
def h_protocol_draft_save(db, cur, u, p):
    """Сохранение черновика: ручная правка заголовков и текста разделов, автозаполнение вкл/выкл."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    pr = prot_of(m)
    if pr["status"] not in PROTOCOL_EDITABLE + ("Согласован",): raise RpcError("Редактирование запрещено; создайте новую редакцию","Протокол",409,"PROTOCOL_LOCKED")
    before_sections=protocol_sections(db,cur,m)
    tpl = tpl_for_meeting(db, cur, m)
    cur_secs = {s["key"]: s for s in protocol_sections(db, cur, m, tpl)}
    dr = draft_of(m)
    if p.get("sections") is not None:
        if not isinstance(p["sections"], list) or len(p["sections"]) > TPL_MAX_SECTIONS:
            raise RpcError("Некорректный состав разделов черновика", "Протокол")
        saved = {s.get("key"): s for s in dr["sections"] if isinstance(s, dict)}
        for s in p["sections"]:
            if not isinstance(s, dict) or not s.get("key"):
                raise RpcError("Не указан ключ раздела", "Протокол")
            key = s["key"]
            if key not in cur_secs: raise RpcError("Раздел не найден: %s" % key, "Протокол", 404, "NOT_FOUND")
            base = cur_secs[key]
            title = str(s.get("title") if s.get("title") is not None else base["title"]).strip()[:200]
            if not title: raise RpcError("Не заполнено наименование раздела", "Протокол")
            body = str(s.get("body") or "")[:20000]
            auto = bool(s.get("auto", base["auto"]))
            if base["required"] and not auto and base["auto"]:
                raise RpcError("Обязательный раздел «%s» нельзя отключить от данных совещания (§2.8.2)" % base["title"],
                               "Протокол")
            if not auto and not body and base["auto"]:
                raise RpcError("Раздел «%s» без автозаполнения требует текста" % title, "Протокол")
            tpl_check_vars(body, "текст раздела")
            rec = dict(saved.get(key) or {}); rec.update(key=key, title=title, body=body, auto=auto)
            saved[key] = rec
        dr["sections"] = list(saved.values())
    if p.get("conclusion") is not None:
        dr["conclusion"] = str(p["conclusion"])[:5000]
    if p.get("note") is not None: dr["note"] = str(p["note"])[:1000]
    m["draft"] = dr
    m["_tpl_cache"] = tpl
    _draft_touch(m, u, pr)
    m.pop("_tpl_cache", None)
    after_sections=protocol_sections(db,cur,m,tpl)
    if pr["status"]=="Согласован":
        old=pr.get("agreedSections") or {x["key"]:hashlib.sha256(protocol_plain(db,cur,m,[x]).encode()).hexdigest() for x in before_sections}
        changed=[x["key"] for x in after_sections if old.get(x["key"])!=hashlib.sha256(protocol_plain(db,cur,m,[x]).encode()).hexdigest()]
        if changed:
            for step in pr["route"]:
                if not step.get("sections") or set(changed)&set(step["sections"]): step.update(state="Ожидает",ts=None,comment="")
            pr["status"]="Возвращён"; pr["changedSections"]=changed
            pr["history"].append({"ts":now_ms(),"by":u["id"],"to":"Возвращён","changed":changed})
            m["protocol"]=pr
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Сохранён черновик протокола", "Совещание", m["id"],
             {"code": m["code"], "sections": len(dr["sections"]), "event": "MEETING_PROTOCOL_DRAFT_SAVED"})
    return {"meeting": m, "sections": protocol_sections(db, cur, m, tpl), "status": prot_of(m)["status"]}, msg(
        "Черновик протокола сохранён", "Разделов с правками: %d" % len(dr["sections"]))

@reg("meeting.protocol.section.add")
def h_protocol_section_add(db, cur, u, p):
    """Добавление раздела протокола вручную (§2.8.3)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    pr = _prot_editable(m)
    req(p, "title")
    title = str(p["title"]).strip()[:200]
    body = str(p.get("body") or "")[:20000]
    tpl_check_vars(body, "текст раздела")
    dr = draft_of(m)
    if len(protocol_sections(db, cur, m)) >= TPL_MAX_SECTIONS:
        raise RpcError("В протоколе не более %d разделов" % TPL_MAX_SECTIONS, "Протокол")
    for s in dr["sections"]:
        if s.get("title", "").lower() == title.lower():
            raise RpcError("Раздел с таким наименованием уже есть", "Протокол")
    key = uid("ps")
    dr["sections"].append({"key": key, "title": title, "body": body, "auto": False, "custom": True,
                           "addedAt": now_ms(), "addedBy": u["id"]})
    m["draft"] = dr
    _draft_touch(m, u, pr)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Добавлен раздел протокола", "Совещание", m["id"],
             {"code": m["code"], "title": title, "event": "MEETING_PROTOCOL_SECTION_ADDED"})
    return {"meeting": m, "key": key, "sections": protocol_sections(db, cur, m)}, msg(
        "Раздел добавлен", title)

@reg("meeting.protocol.section.remove")
def h_protocol_section_remove(db, cur, u, p):
    """Удаление раздела протокола: обязательные разделы §2.8.2 удалить нельзя."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    pr = _prot_editable(m)
    req(p, "key")
    secs = {s["key"]: s for s in protocol_sections(db, cur, m)}
    s = secs.get(p["key"])
    if not s: raise RpcError("Раздел не найден: %s" % p["key"], "Протокол", 404, "NOT_FOUND")
    if s["required"]:
        raise RpcError("Раздел «%s» обязателен по §2.8.2 и не удаляется" % s["title"], "Протокол")
    if not s["custom"]:
        raise RpcError("Раздел «%s» задан шаблоном %s: измените шаблон (MTG-10)" % (s["title"], (tpl_for_meeting(db, cur, m) or {}).get("code", "")),
                       "Протокол")
    dr = draft_of(m)
    dr["sections"] = [x for x in dr["sections"] if x.get("key") != p["key"]]
    m["draft"] = dr
    _draft_touch(m, u, pr)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Удалён раздел протокола", "Совещание", m["id"],
             {"code": m["code"], "title": s["title"], "event": "MEETING_PROTOCOL_SECTION_REMOVED"})
    return {"meeting": m, "sections": protocol_sections(db, cur, m)}, msg("Раздел удалён", s["title"])

@reg("meeting.protocol.attach")
def h_protocol_attach(db, cur, u, p):
    """Приложение к протоколу (§2.8.2 п.8): документ M09 с фиксацией версии либо ссылка."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    pr = _prot_editable(m)
    dr = draft_of(m)
    if len(dr["attachments"]) >= 20: raise RpcError("Не более 20 приложений к протоколу", "Протокол")
    att = {"id": uid("pa"), "addedAt": now_ms(), "addedBy": u["id"], "note": str(p.get("note") or "")[:500]}
    if p.get("docId"):
        doc = get_req(db, cur, "doc", p["docId"])
        guard(db, cur, u, "docs", "view", doc)
        vs = doc.get("versions") or []
        v = p.get("docV") or (max(x["v"] for x in vs) if vs else 1)
        if vs and not any(x["v"] == v for x in vs):
            raise RpcError("Версия документа не найдена: %s" % v, "Приложение", 404, "NOT_FOUND")
        if any(x.get("docId") == doc["id"] and x.get("docV") == v for x in dr["attachments"]):
            raise RpcError("Документ %s версии %s уже приложен" % (doc["code"], v), "Приложение")
        att.update(kind="doc", docId=doc["id"], docCode=doc["code"], docV=v,
                   name=str(p.get("name") or doc["title"])[:200])
    else:
        req(p, "name")
        att.update(kind="link", name=str(p["name"]).strip()[:200], url=str(p.get("url") or "")[:500])
        if not att["name"]: raise RpcError("Не заполнено наименование приложения", "Приложение")
        if any(x.get("name", "").lower() == att["name"].lower() for x in dr["attachments"]):
            raise RpcError("Приложение с таким наименованием уже есть", "Приложение")
    dr["attachments"].append(att)
    m["draft"] = dr
    _draft_touch(m, u, pr)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Добавлено приложение к протоколу", "Совещание", m["id"],
             {"code": m["code"], "name": att["name"], "event": "MEETING_PROTOCOL_ATTACHMENT_ADDED"})
    return {"meeting": m, "attachment": att, "attachments": dr["attachments"]}, msg("Приложение добавлено", att["name"])

@reg("meeting.protocol.detach")
def h_protocol_detach(db, cur, u, p):
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    pr = _prot_editable(m)
    req(p, "attId")
    dr = draft_of(m)
    att = next((x for x in dr["attachments"] if x["id"] == p["attId"]), None)
    if not att: raise RpcError("Приложение не найдено: %s" % p["attId"], "Приложение", 404, "NOT_FOUND")
    dr["attachments"] = [x for x in dr["attachments"] if x["id"] != p["attId"]]
    m["draft"] = dr
    _draft_touch(m, u, pr)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "warning", u["id"], "meetings", "Удалено приложение протокола", "Совещание", m["id"],
             {"code": m["code"], "name": att["name"], "event": "MEETING_PROTOCOL_ATTACHMENT_REMOVED"})
    return {"meeting": m, "attachments": dr["attachments"]}, msg("Приложение удалено", att["name"])

@reg("meeting.protocol.preview")
def h_protocol_preview(db, cur, u, p):
    """Предпросмотр протокола без регистрации файла (§2.8.3, MTG-09)."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    tpl = tpl_for_meeting(db, cur, m)
    rq = req_of(db, cur, m)
    secs = protocol_sections(db, cur, m, tpl)
    ctx = tpl_context(db, cur, m, rq)
    plain = protocol_plain(db, cur, m, secs, ctx)
    out = {"plain": plain, "sections": secs, "requisites": rq, "template": tpl_snapshot(tpl),
           "checksum": hashlib.sha256(plain.encode("utf-8")).hexdigest()[:16],
           "status": prot_of(m)["status"]}
    if p.get("html"):
        if docgen is None: raise RpcError("Генератор документов недоступен", "Экспорт", 500, "NO_DOCGEN")
        out["html"] = docgen.html_bytes(meeting_protocol_doc(db, cur, u, m)).decode("utf-8")
    return out, msg("Предпросмотр протокола", "Шаблон %s · разделов: %d" % ((tpl or {}).get("code", "—"), len(secs)))

@reg("meeting.agenda.discussion")
def h_agenda_discussion(db, cur, u, p):
    """Рассмотрение вопроса (§2.8.2 п.4): обсуждение, замечания и предложения, выявленные проблемы."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m)
    ag = m.get("agenda") or []
    a = None
    if p.get("itemId"): a = next((x for x in ag if x["id"] == p["itemId"]), None)
    elif p.get("n") is not None: a = next((x for x in ag if x.get("n") == p["n"]), None)
    else: raise RpcError("Не указан вопрос повестки (n или itemId)", "Проверка входных данных")
    if not a: raise RpcError("Вопрос повестки не найден", "Повестка", 404, "NOT_FOUND")
    for k, lim, label in (("discussion", 4000, "обсуждение"), ("remarks", 2000, "замечания и предложения"),
                          ("problems", 2000, "выявленные проблемы")):
        if p.get(k) is not None:
            a[k] = str(p[k])[:lim]
    if not (a.get("discussion") or a.get("remarks") or a.get("problems")):
        raise RpcError("Заполните хотя бы одно поле: обсуждение, замечания или проблемы", "Рассмотрение вопроса")
    a["history"] = (a.get("history") or []) + [{"ts": now_ms(), "by": u["id"], "action": "discussion",
                                                "note": "Зафиксировано рассмотрение вопроса"}]
    a["history"] = a["history"][-50:]
    m["agenda"] = ag
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Зафиксировано обсуждение вопроса", "Совещание", m["id"],
             {"code": m["code"], "n": a.get("n"), "event": "MEETING_AGENDA_DISCUSSION"})
    return {"meeting": m, "item": a}, msg("Рассмотрение вопроса зафиксировано", "Вопрос %s. %s" % (a.get("n"), a.get("title")))

# ---------------- M16 MTG-07: материалы совещания (экранные требования §10) ----------------
# Комплект материалов к вопросам повестки: документ M09 с ФИКСАЦИЕЙ версии, загруженный файл
# или ссылка ЛВС. Тип, автор, дата добавления, версия, связанный вопрос и статус — по §10.1.
MEET_MAT_TYPES = ("Доклад", "Презентация", "Технический отчёт", "Расчёт", "Проект решения", "Справка",
                  "Протокол предыдущего совещания", "Фотография", "Схема", "Иной документ")
MEET_MAT_ST = ("Актуален", "Требует обновления", "Устарел")
MEET_MAT_KINDS = {"doc": "Документ M09", "file": "Загруженный файл", "link": "Ссылка ЛВС"}


def mat_norm(m):
    """Приводит материалы к структуре MTG-07 §10.1 (записи прежних версий дополняются полями)."""
    mats = materials_of(m)
    for x in mats:
        if not x.get("id"): x["id"] = uid("mm")
        if x.get("kind") not in MEET_MAT_KINDS: x["kind"] = "doc" if x.get("docId") else "link"
        for k, v in (("name", ""), ("url", ""), ("note", ""), ("type", "Иной документ"),
                     ("status", "Актуален"), ("itemId", ""), ("fileName", "")):
            if not isinstance(x.get(k), str): x[k] = v
        if x["type"] not in MEET_MAT_TYPES: x["type"] = "Иной документ"
        if x["status"] not in MEET_MAT_ST: x["status"] = "Актуален"
        if not x.get("author"): x["author"] = x.get("addedBy")
        for k, v in (("addedAt", now_ms()), ("v", 1), ("size", 0)):
            if not isinstance(x.get(k), int): x[k] = v
        if not isinstance(x.get("docV"), int): x["docV"] = None
        if not isinstance(x.get("docId"), str): x["docId"] = None
        if not isinstance(x.get("stored"), bool): x["stored"] = False
        if not isinstance(x.get("history"), list): x["history"] = []
    m["materials"] = mats
    return mats


def _mat_hist(x, by, action, **kw):
    h = x.get("history") if isinstance(x.get("history"), list) else []
    rec = {"ts": now_ms(), "by": by, "action": action}
    rec.update(kw)
    x["history"] = (h + [rec])[-30:]


def _mat_find(m, p):
    mats = mat_norm(m)
    mid = p.get("materialId") or p.get("mid")
    if not mid: raise RpcError("Не указан материал (materialId)")
    x = next((y for y in mats if y["id"] == mid), None)
    if not x: raise RpcError("Материал не найден: %s" % mid, "Материалы", 404, "NOT_FOUND")
    return mats, x


def _mat_doc_latest(db, cur, doc_id):
    d = db.get_ent(cur, "doc", doc_id) if doc_id else None
    if not d: return None, None
    vs = [v["v"] for v in (d.get("versions") or [])]
    return d, (max(vs) if vs else 1)


def _mat_check_type(v):
    if v not in MEET_MAT_TYPES:
        raise RpcError("Неизвестный тип материала: %s. Допустимые: %s" % (v, ", ".join(MEET_MAT_TYPES)))
    return v


def _mat_check_user(db, cur, uid_):
    if not uid_: return None
    cur.execute("SELECT 1 FROM users WHERE id=%s", (uid_,))
    if not cur.fetchone(): raise RpcError("Автор материала не найден в справочнике сотрудников")
    return uid_


def _mat_check_item(m, item_id):
    if not item_id: return ""
    if not any(a["id"] == item_id for a in agenda_norm(m)):
        raise RpcError("Вопрос повестки не найден: %s" % item_id, "Повестка", 404, "NOT_FOUND")
    return item_id


def mat_view(db, cur, m, x):
    """Строка таблицы материалов §10.1 + фактическая актуальность зафиксированной версии."""
    d, latest = _mat_doc_latest(db, cur, x.get("docId")) if x["kind"] == "doc" else (None, None)
    fixed = x.get("docV")
    if x["kind"] == "doc":
        actual = bool(d) and (fixed is None or latest is None or fixed >= latest)
    elif x["kind"] == "file":
        actual = bool(x.get("stored"))
    else:
        actual = True
    a = next((y for y in agenda_of(m) if y.get("id") == x.get("itemId")), None)
    return dict(x, authorName=_uname(db, cur, x.get("author")), addedByName=_uname(db, cur, x.get("addedBy")),
                kindName=MEET_MAT_KINDS[x["kind"]], docCode=(d or {}).get("code", ""),
                docTitle=(d or {}).get("title", ""), latestV=latest, actual=actual,
                itemN=(a or {}).get("n"), itemTitle=(a or {}).get("title", ""),
                missing=(x["kind"] == "doc" and not d))


def _mat_stats(db, cur, m):
    mats = mat_norm(m)
    views = [mat_view(db, cur, m, x) for x in mats]
    return {"total": len(mats),
            "docs": len([x for x in mats if x["kind"] == "doc"]),
            "files": len([x for x in mats if x["kind"] == "file"]),
            "links": len([x for x in mats if x["kind"] == "link"]),
            "linked": len([x for x in mats if x.get("itemId")]),
            "outdated": len([x for x in views if not x["actual"]]),
            "nostored": len([x for x in mats if x["kind"] == "file" and not x["stored"]])}


@reg("meeting.materials.list")
def h_meeting_material_list(db, cur, u, p):
    """Таблица материалов MTG-07 §10.1 с фильтрами по типу, статусу, источнику и вопросу."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    mats = mat_norm(m)
    rows = [mat_view(db, cur, m, x) for x in mats]
    if p.get("type"):
        _mat_check_type(p["type"]); rows = [x for x in rows if x["type"] == p["type"]]
    if p.get("status"):
        if p["status"] not in MEET_MAT_ST: raise RpcError("Неизвестный статус материала: %s" % p["status"])
        rows = [x for x in rows if x["status"] == p["status"]]
    if p.get("kind"):
        if p["kind"] not in MEET_MAT_KINDS: raise RpcError("Неизвестный источник материала: %s" % p["kind"])
        rows = [x for x in rows if x["kind"] == p["kind"]]
    if p.get("itemId"): rows = [x for x in rows if x.get("itemId") == p["itemId"]]
    if p.get("unlinked"): rows = [x for x in rows if not x.get("itemId")]
    if p.get("outdated"): rows = [x for x in rows if not x["actual"]]
    if p.get("q"):
        q = str(p["q"]).strip().lower()
        rows = [x for x in rows if q in (x["name"] + " " + x.get("note", "") + " " + x.get("docCode", "")).lower()]
    return {"meetingId": m["id"], "code": m["code"], "items": rows, "types": list(MEET_MAT_TYPES),
            "statuses": list(MEET_MAT_ST), "kinds": MEET_MAT_KINDS, "stats": _mat_stats(db, cur, m),
            "agenda": [{"id": a["id"], "n": a["n"], "title": a["title"]} for a in agenda_norm(m)]}, None


@reg("meeting.materials.update")
def h_meeting_material_update(db, cur, u, p):
    """Изменение реквизитов материала §10.1: название, тип, автор, статус, примечание, вопрос."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    mats, x = _mat_find(m, p)
    was = {k: x.get(k) for k in ("name", "type", "author", "status", "note", "itemId")}
    if "name" in p:
        name = str(p["name"] or "").strip()[:200]
        if not name: raise RpcError("Не заполнено название материала")
        x["name"] = name
    if "type" in p: x["type"] = _mat_check_type(p["type"])
    if "status" in p:
        if p["status"] not in MEET_MAT_ST: raise RpcError("Неизвестный статус материала: %s" % p["status"])
        x["status"] = p["status"]
    if "author" in p: x["author"] = _mat_check_user(db, cur, p["author"])
    if "itemId" in p: x["itemId"] = _mat_check_item(m, p["itemId"])
    if "note" in p: x["note"] = str(p["note"] or "").strip()[:300]
    changed = [k for k in was if was[k] != x.get(k)]
    if not changed: raise RpcError("Реквизиты материала не изменились")
    _mat_hist(x, u["id"], "edit", note="Изменены поля: " + ", ".join(changed))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Изменён материал совещания", "Совещание", m["id"],
             {"code": m["code"], "materialId": x["id"], "material": x["name"], "fields": changed,
              "event": "MEETING_MATERIAL_UPDATED"})
    return {"meeting": m, "material": mat_view(db, cur, m, x)}, \
        msg("Материал изменён", "Поля: %s" % ", ".join(changed))


@reg("meeting.materials.link")
def h_meeting_material_link(db, cur, u, p):
    """Связывание материала с вопросом повестки (§10.3). Пустой itemId — снятие связи."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    mats, x = _mat_find(m, p)
    item_id = _mat_check_item(m, p.get("itemId") or "")
    if x.get("itemId") == item_id:
        raise RpcError("Материал уже связан с этим вопросом" if item_id else "Материал не связан с вопросом")
    was = x.get("itemId")
    x["itemId"] = item_id
    a = next((y for y in agenda_of(m) if y.get("id") == item_id), None)
    _mat_hist(x, u["id"], "link", note=("Вопрос %s" % a["n"]) if a else "Связь снята")
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Материал связан с вопросом повестки",
             "Совещание", m["id"], {"code": m["code"], "materialId": x["id"], "material": x["name"],
                                    "itemId": item_id, "was": was, "n": (a or {}).get("n"),
                                    "event": "MEETING_MATERIAL_LINKED"})
    return {"meeting": m, "material": mat_view(db, cur, m, x)}, \
        msg("Материал связан с вопросом" if a else "Связь с вопросом снята",
            ("№%s · %s" % (a["n"], a["title"])) if a else x["name"])


@reg("meeting.materials.check")
def h_meeting_material_check(db, cur, u, p):
    """Проверка актуальности версий (§10.3): обновление исходного документа не меняет комплект незаметно."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    mats = mat_norm(m)
    report, changed = [], []
    for x in mats:
        v = mat_view(db, cur, m, x)
        if x["kind"] == "doc" and x.get("docV") is None and v["latestV"]:
            x["docV"] = v["latestV"]          # записи прежних версий: фиксируем текущую версию M09
            _mat_hist(x, u["id"], "fix", note="Зафиксирована версия %s" % x["docV"])
            v = mat_view(db, cur, m, x)
        st = "Актуален" if v["actual"] else "Требует обновления"
        if x["status"] == "Устарел": st = "Устарел"
        if x["status"] != st:
            x["status"] = st; changed.append(x["id"])
            _mat_hist(x, u["id"], "check", note="Статус: %s" % st)
        report.append({"id": x["id"], "name": x["name"], "kind": x["kind"], "docCode": v["docCode"],
                       "docV": x.get("docV"), "latestV": v["latestV"], "actual": v["actual"],
                       "status": x["status"], "stored": x["stored"], "missing": v["missing"]})
    if changed: db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Проверена актуальность материалов совещания",
             "Совещание", m["id"], {"code": m["code"], "total": len(mats),
                                    "outdated": len([x for x in report if not x["actual"]]),
                                    "changed": changed, "event": "MEETING_MATERIAL_VERSION_CHECKED"})
    outdated = [x for x in report if not x["actual"]]
    return {"meetingId": m["id"], "items": report, "outdated": len(outdated), "changed": changed,
            "stats": _mat_stats(db, cur, m)}, \
        msg("Актуальность проверена", "Материалов: %d · требуют обновления: %d" % (len(report), len(outdated)))


@reg("meeting.materials.refresh")
def h_meeting_material_refresh(db, cur, u, p):
    """Явное обновление зафиксированной версии документа M09 (§10.3) — комплект меняется осознанно."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "editCard", m); meet_active(m)
    mats, x = _mat_find(m, p)
    if x["kind"] != "doc": raise RpcError("Обновление версии доступно для материала из M09")
    d, latest = _mat_doc_latest(db, cur, x.get("docId"))
    if not d: raise RpcError("Исходный документ M09 не найден", "Материалы", 404, "NOT_FOUND")
    want = p.get("version")
    if want is not None:
        try: want = int(want)
        except (TypeError, ValueError): raise RpcError("Версия документа — целое число")
        if not any(v["v"] == want for v in (d.get("versions") or [])):
            raise RpcError("Версия документа не найдена: %s" % want, "Материалы", 404, "NOT_FOUND")
    else:
        want = latest
    if x.get("docV") == want: raise RpcError("Материал уже зафиксирован на версии %s" % want)
    was = x.get("docV")
    x["docV"] = want; x["v"] = x.get("v", 1) + 1; x["status"] = "Актуален"
    x["name"] = "%s · %s" % (d["code"], d["title"])
    _mat_hist(x, u["id"], "refresh", note="Версия %s → %s" % (was, want))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Обновлена версия материала совещания",
             "Совещание", m["id"], {"code": m["code"], "materialId": x["id"], "doc": d["code"],
                                    "from": was, "to": want, "event": "MEETING_MATERIAL_VERSION_REFRESHED"})
    invite = list(dict.fromkeys([m["chair"], m["secretary"]] + (m.get("attendees") or [])))
    notify_many(db, cur, [y for y in invite if y != u["id"]], "meeting.materials",
                "Обновлён материал: %s" % m["title"],
                "%s · %s · версия %s" % (m["code"], x["name"], want), "Совещание", m["id"],
                dedupe_suffix="refresh:%s:%s" % (x["id"], want))
    return {"meeting": m, "material": mat_view(db, cur, m, x)}, \
        msg("Версия материала обновлена", "%s · версия %s → %s" % (d["code"], was, want))


def store_material_file(db, user, mid, mat_id, v, name, body):
    """Загрузка файла материала (MTG-07 §10.3 «загрузить новый файл»): хранилище data/files."""
    with db.wlock:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                m = get_req(db, cur, "meeting", mid)
                guard(db, cur, user, "meetings", "edit", m); mguard(db, cur, user, "editCard", m); meet_active(m)
                mats, x = _mat_find(m, {"materialId": mat_id})
                if x["kind"] != "file": raise RpcError("Файл загружается только для материала вида «Загруженный файл»")
                if int(v) != x.get("v", 1): raise RpcError("Версия материала не найдена: %s" % v, "Материалы", 404, "NOT_FOUND")
                if len(body) > MAX_FILE: raise RpcError("Файл больше 25 МБ", "Файл", 413, "FILE_TOO_BIG")
                if not body: raise RpcError("Пустой файл не загружается")
                sha = hashlib.sha256(body).hexdigest()
                # Материал лежит внутри сущности совещания: без сброса кэша строк ответ на
                # загрузку возвращал прежний материал (stored=false, size=0), а клиент,
                # опрашивающий состояние по ревизии, не видел файл до следующей записи.
                db.invalidate_state_cache()
                x["fileName"] = (name or x["fileName"] or "material.bin")[:200]
                x["size"] = len(body); x["stored"] = True; x["status"] = "Актуален"; x["sha256"] = sha
                if not x.get("name"): x["name"] = x["fileName"]
                _mat_hist(x, user["id"], "upload", note="Файл %s (%d Б)" % (x["fileName"], len(body)))
                db.save_ent(cur, "meeting", m)
                db.audit(cur, "BUSINESS", "info", user["id"], "meetings", "Загружен файл материала совещания",
                         "Совещание", m["id"], {"code": m["code"], "materialId": x["id"], "name": x["fileName"],
                                                "size": len(body), "v": x["v"],
                                                "event": "MEETING_MATERIAL_FILE_UPLOADED"})
                db.bump(cur)
                atomic_publish_file(file_path(x["id"], x["v"]), body, conn.commit)
                return db.state_json(cur, user)
        except Exception:
            conn.rollback(); raise
        finally:
            db.put(conn)


def read_material_file(db, cur, user, mid, mat_id, v):
    """Скачивание/просмотр файла материала (§10.3): право просмотра совещаний."""
    m = get_req(db, cur, "meeting", mid)
    guard(db, cur, user, "meetings", "view", m)
    mats, x = _mat_find(m, {"materialId": mat_id})
    if x["kind"] != "file": raise RpcError("У материала нет загруженного файла")
    if int(v) != x.get("v", 1): raise RpcError("Версия материала не найдена: %s" % v, "Материалы", 404, "NOT_FOUND")
    pth = file_path(x["id"], x["v"])
    if not x.get("stored"):
        raise RpcError("Файл материала не загружен на сервер", "Материалы", 404, "NOT_FOUND")
    if not os.path.isfile(pth):
        raise RpcError("Файл материала отсутствует в хранилище", "Материалы", 404, "FILE_MISSING")
    with open(pth, "rb") as f: data = f.read()
    sha = x.get("sha256") or ""
    if sha and hashlib.sha256(data).hexdigest() != sha:
        raise RpcError("Файл материала повреждён: контрольная сумма не совпадает", "Материалы", 409, "FILE_CORRUPT")
    return data, x.get("fileName") or "material.bin"


# ---------------- M16 MTG-08: рабочая форма проведения совещания ----------------
# Экран секретаря и председателя: слева вопросы, в центре рассмотрение, справа решения и поручения.
# Черновик по каждому вопросу хранится на сервере — потеря связи не теряет введённый текст (§11.3).
RUN_ST = ("Не начато", "Идёт", "Завершено")
RUN_FIELDS = (("summary", 4000, "Краткое содержание доклада"),
              ("positions", 4000, "Основные позиции"),
              ("discussion", 4000, "Обсуждение"),
              ("remarks", 2000, "Замечания"),
              ("proposals", 2000, "Предложения"),
              ("dissent", 2000, "Разногласия"),
              ("problems", 2000, "Выявленные проблемы"),
              ("outcome", 2000, "Итог рассмотрения"))
RUN_FIELD_KEYS = tuple(k for k, _, _ in RUN_FIELDS)
RUN_ACT = {"start": "Совещание начато", "goto": "Переход к вопросу", "draft": "Черновик рассмотрения",
           "commit": "Рассмотрение зафиксировано", "done": "Вопрос рассмотрен", "finish": "Совещание завершено"}


def run_of(m):
    """Состояние хода совещания (для записей прежних версий — значения по умолчанию)."""
    r = m.get("run") if isinstance(m.get("run"), dict) else {}
    if r.get("status") not in RUN_ST: r["status"] = "Не начато"
    for k in ("startedAt", "finishedAt"):
        if not isinstance(r.get(k), int): r[k] = None
    for k in ("startedBy", "finishedBy", "current"):
        if not isinstance(r.get(k), str): r[k] = ""
    if not isinstance(r.get("log"), list): r["log"] = []
    m["run"] = r
    return r


def run_item_norm(a):
    """Поля рассмотрения вопроса: черновик, время начала и завершения (§11.3, §11.4)."""
    for k in RUN_FIELD_KEYS:
        if not isinstance(a.get(k), str): a[k] = ""
    d = a.get("draft") if isinstance(a.get("draft"), dict) else {}
    if not isinstance(d.get("fields"), dict): d["fields"] = {}
    lims = {k: lim for k, lim, _ in RUN_FIELDS}
    d["fields"] = {k: str(v)[:lims[k]] for k, v in d["fields"].items() if k in lims}
    if not isinstance(d.get("ts"), int): d["ts"] = None
    if not isinstance(d.get("by"), str): d["by"] = ""
    a["draft"] = d
    for k in ("startedAt", "finishedAt"):
        if not isinstance(a.get(k), int): a[k] = None
    if not isinstance(a.get("consideredBy"), str): a["consideredBy"] = ""
    return a


def _run_log(m, by, action, **kw):
    r = run_of(m)
    rec = {"ts": now_ms(), "by": by, "action": action}
    rec.update(kw)
    r["log"] = (r["log"] + [rec])[-100:]
    return r


def _run_open_items(m):
    return [a for a in agenda_norm(m) if a["status"] in AGENDA_OPEN]


def _run_item_fields(a):
    return {k: a.get(k) or "" for k in RUN_FIELD_KEYS}


def _run_sec(a):
    if a.get("startedAt") and a.get("finishedAt") and a["finishedAt"] >= a["startedAt"]:
        return int((a["finishedAt"] - a["startedAt"]) / 1000)
    return None


def _run_status(db, cur, m, a, st, by, reason=""):
    """Переход статуса рассмотрения по правилам §2.6 (единый контур с MTG-06)."""
    if a["status"] == st: return False
    if st not in AGENDA_TRANS.get(a["status"], ()):
        raise RpcError("Переход «%s» → «%s» недопустим для вопроса №%s" % (a["status"], st, a["n"]),
                       "Ход совещания")
    was = a["status"]
    a["status"] = st; a["statusAt"] = now_ms(); a["statusBy"] = by
    _agenda_hist(a, by, "status", **{"from": was, "to": st, "reason": reason})
    return True


def _run_item_view(db, cur, m, a):
    run_item_norm(a)
    mats = [mat_view(db, cur, m, x) for x in mat_norm(m) if x.get("itemId") == a["id"]]
    mats += [{"id": y.get("id"), "name": y.get("name", ""), "kind": y.get("kind", "doc"),
              "type": "Материал вопроса", "docV": y.get("docV"), "docId": y.get("docId"),
              "url": y.get("url", ""), "note": y.get("note", ""), "fromAgenda": True}
             for y in (a.get("materials") or [])]
    decs = _agenda_decisions(m, a)
    tasks = []
    for d in decs:
        for tid in dec_task_ids(d):
            t = db.get_ent(cur, "task", tid)
            if t: tasks.append({"id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"],
                                "assignee": t["assignee"], "assigneeName": _uname(db, cur, t["assignee"]),
                                "due": t["end"], "decisionId": d["id"]})
    return {"id": a["id"], "n": a["n"], "title": a["title"], "status": a["status"],
            "reporter": a.get("reporter"), "reporterName": _uname(db, cur, a.get("reporter")),
            "prep": a.get("prep"), "prepName": _uname(db, cur, a.get("prep")) if a.get("prep") else "",
            "content": a.get("content") or "", "expected": a.get("expected") or "",
            "durationMin": a.get("durationMin") or 0, "fact": a.get("fact") or "",
            "fields": _run_item_fields(a), "draft": a["draft"],
            "startedAt": a["startedAt"], "finishedAt": a["finishedAt"], "sec": _run_sec(a),
            "consideredBy": a["consideredBy"], "consideredByName": _uname(db, cur, a.get("consideredBy")),
            "materials": mats,
            "decisions": [{"id": d["id"], "n": (m["decisions"].index(d) + 1), "text": d["text"],
                           "resp": d.get("resp"), "respName": _uname(db, cur, d.get("resp")),
                           "due": d.get("due"), "taskIds": dec_task_ids(d)} for d in decs],
            "tasks": tasks}


def _run_view(db, cur, m):
    r = run_of(m)
    items = [_run_item_view(db, cur, m, a) for a in agenda_norm(m)]
    cur_item = next((x for x in items if x["id"] == r.get("current")), None)
    done = [x for x in items if x["status"] == "Рассмотрен"]
    return {"meetingId": m["id"], "code": m["code"], "title": m["title"], "date": m["date"],
            "time": m.get("time", ""), "status": m["status"], "run": r,
            "current": cur_item, "items": items,
            "fields": [{"key": k, "label": lbl, "max": lim} for k, lim, lbl in RUN_FIELDS],
            "stats": {"total": len(items), "done": len(done), "open": len(_run_open_items(m)),
                      "drafts": len([x for x in items if x["draft"]["fields"]]),
                      "decisions": len(m.get("decisions") or []),
                      "tasks": len({t["id"] for x in items for t in x["tasks"]}),
                      "sec": sum(x["sec"] or 0 for x in items),
                      "plannedMin": sum(x["durationMin"] for x in items)},
            "editable": m["status"] not in ("Проведено", "Протокол утверждён", MEET_CANCELLED)}


def _run_guard_edit(db, cur, u, m):
    guard(db, cur, u, "meetings", "edit", m); mguard(db, cur, u, "agenda", m); meet_active(m)
    if m["status"] in ("Проведено", "Протокол утверждён"):
        raise RpcError("Совещание уже проведено — ход рассмотрения не изменяется", "Ход совещания")
    return m


@reg("meeting.run.state")
def h_meeting_run_state(db, cur, u, p):
    """Рабочая форма проведения MTG-08: вопросы, рассмотрение, материалы, решения и поручения."""
    m = get_req(db, cur, "meeting", p["id"]); guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    return _run_view(db, cur, m), None


@reg("meeting.run.start")
def h_meeting_run_start(db, cur, u, p):
    """«Начать» (§11.4): фиксируется время начала, первый вопрос переводится в рассмотрение."""
    m = get_req(db, cur, "meeting", p["id"]); _run_guard_edit(db, cur, u, m)
    r = run_of(m)
    if r["status"] == "Идёт": raise RpcError("Совещание уже проводится")
    if m["date"] > D(0):
        raise RpcError("Нельзя начать совещание раньше его даты (%s)" % _fd(m["date"]))
    items = agenda_norm(m)
    if not items: raise RpcError("Повестка пуста — добавьте вопросы перед проведением (MTG-06)")
    open_items = _run_open_items(m)
    if not open_items: raise RpcError("Все вопросы уже рассмотрены или сняты — начинать рассмотрение не требуется")
    r["status"] = "Идёт"; r["startedAt"] = now_ms(); r["startedBy"] = u["id"]
    r["finishedAt"] = None; r["finishedBy"] = ""
    a = open_items[0]
    run_item_norm(a)
    _run_status(db, cur, m, a, "Рассматривается", u["id"], "Начато рассмотрение")
    if not a["startedAt"]: a["startedAt"] = now_ms()
    a["consideredBy"] = u["id"]
    r["current"] = a["id"]
    _run_log(m, u["id"], "start", note="Вопросов к рассмотрению: %d" % len(open_items))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Совещание начато (рабочая форма MTG-08)",
             "Совещание", m["id"], {"code": m["code"], "items": len(open_items), "current": a["id"],
                                    "event": "MEETING_RUN_STARTED"})
    return _run_view(db, cur, m), msg("Совещание начато", "Вопрос №%s · %s" % (a["n"], a["title"]))


@reg("meeting.run.goto")
def h_meeting_run_goto(db, cur, u, p):
    """«Следующий вопрос» / «Предыдущий вопрос» (§11.4) либо выбор вопроса в списке слева."""
    m = get_req(db, cur, "meeting", p["id"]); _run_guard_edit(db, cur, u, m)
    r = run_of(m)
    if r["status"] != "Идёт": raise RpcError("Совещание не начато — нажмите «Начать»")
    items = agenda_norm(m)
    open_items = _run_open_items(m)
    direction = (p.get("dir") or "").lower()
    if direction in ("next", "prev"):
        if not open_items: raise RpcError("Открытых вопросов не осталось")
        cur_n = next((x["n"] for x in items if x["id"] == r.get("current")), 0)
        if direction == "next":
            cand = [x for x in open_items if x["n"] > cur_n]
            if not cand: raise RpcError("Это последний вопрос повестки")
            a = cand[0]
        else:
            cand = [x for x in open_items if x["n"] < cur_n]
            if not cand: raise RpcError("Это первый вопрос повестки")
            a = cand[-1]
    else:
        items, a = agenda_find(m, p)
        if a["status"] not in AGENDA_OPEN:
            raise RpcError("Вопрос №%s в статусе «%s» — рассмотрение не открывается" % (a["n"], a["status"]))
    run_item_norm(a)
    started = _run_status(db, cur, m, a, "Рассматривается", u["id"], "Переход к вопросу")
    if not a["startedAt"]: a["startedAt"] = now_ms()
    a["consideredBy"] = a["consideredBy"] or u["id"]
    r["current"] = a["id"]
    _run_log(m, u["id"], "goto", n=a["n"], itemId=a["id"], dir=direction or "pick")
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Рабочая форма: переход к вопросу",
             "Совещание", m["id"], {"code": m["code"], "n": a["n"], "itemId": a["id"], "started": started,
                                    "event": "MEETING_RUN_ITEM_STARTED" if started else "MEETING_RUN_GOTO"})
    return _run_view(db, cur, m), msg("Вопрос №%s" % a["n"], a["title"])


def _run_draft_set(db, cur, u, m, a, fields):
    """Запись текста в черновик вопроса (§11.3). Совещание изменяется в памяти, сохраняет вызывающий."""
    run_item_norm(a)
    saved = []
    for k, lim, label in RUN_FIELDS:
        if k in fields:
            v = str(fields[k] if fields[k] is not None else "")
            if len(v) > lim: raise RpcError("Поле «%s» — не более %d символов" % (label, lim))
            if a["draft"]["fields"].get(k, "") != v:
                a["draft"]["fields"][k] = v; saved.append(k)
    if saved:
        a["draft"]["ts"] = now_ms(); a["draft"]["by"] = u["id"]
    return saved


def _run_commit(db, cur, u, m, a, fields=None, strict=True):
    """Перенос черновика в поля рассмотрения вопроса. Работает с тем же объектом совещания,
       что и вызывающий обработчик (повторное чтение из БД потеряло бы внесённые изменения)."""
    run_item_norm(a)
    if fields: _run_draft_set(db, cur, u, m, a, fields)
    draft = a["draft"]["fields"]
    if not draft:
        if strict: raise RpcError("Черновик пуст — заполните хотя бы одно поле рассмотрения")
        return []
    changed = []
    for k, lim, label in RUN_FIELDS:
        if k in draft and (a.get(k) or "") != draft[k]:
            a[k] = draft[k]; changed.append(k)
    a["draft"] = {"fields": {}, "ts": now_ms(), "by": u["id"]}
    if not changed:
        if strict: raise RpcError("Поля рассмотрения не изменились")
        return []
    a["consideredBy"] = u["id"]
    _agenda_hist(a, u["id"], "discussion", note="Зафиксировано рассмотрение (MTG-08): " + ", ".join(changed))
    _run_log(m, u["id"], "commit", n=a["n"], itemId=a["id"], fields=changed)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Зафиксировано рассмотрение вопроса",
             "Совещание", m["id"], {"code": m["code"], "n": a["n"], "itemId": a["id"], "fields": changed,
                                    "event": "MEETING_AGENDA_DISCUSSION",
                                    "events": ["MEETING_AGENDA_DISCUSSION", "MEETING_RUN_ITEM_SAVED"]})
    return changed


@reg("meeting.run.draft")
def h_meeting_run_draft(db, cur, u, p):
    """Автосохранение черновика рассмотрения по вопросу (§11.3): текст не теряется при обрыве связи."""
    m = get_req(db, cur, "meeting", p["id"]); _run_guard_edit(db, cur, u, m)
    items, a = agenda_find(m, p)
    fields = p.get("fields") if isinstance(p.get("fields"), dict) else {k: p[k] for k in RUN_FIELD_KEYS if k in p}
    if not fields: raise RpcError("Не переданы поля рассмотрения")
    saved = _run_draft_set(db, cur, u, m, a, fields)
    if not saved:
        return {"meetingId": m["id"], "itemId": a["id"], "draft": a["draft"], "saved": []}, None
    db.save_ent(cur, "meeting", m)
    LOG.debug("Черновик рассмотрения %s вопрос %s: %s", m["code"], a["n"], ", ".join(saved))
    # без всплывающего сообщения: автосохранение выполняется часто, статус показывает клиент
    return {"meetingId": m["id"], "itemId": a["id"], "draft": a["draft"], "saved": saved,
            "meeting": m}, None


@reg("meeting.run.commit")
def h_meeting_run_commit(db, cur, u, p):
    """Фиксация рассмотрения: черновик переносится в поля вопроса с записью в историю."""
    m = get_req(db, cur, "meeting", p["id"]); _run_guard_edit(db, cur, u, m)
    items, a = agenda_find(m, p)
    fields = p.get("fields") if isinstance(p.get("fields"), dict) else None
    changed = _run_commit(db, cur, u, m, a, fields)
    db.save_ent(cur, "meeting", m)
    return _run_view(db, cur, m), msg("Рассмотрение зафиксировано", "Вопрос №%s · полей: %d" % (a["n"], len(changed)))


@reg("meeting.run.item.done")
def h_meeting_run_item_done(db, cur, u, p):
    """«Отметить рассмотренным» (§11.4): статус, время завершения, фактический результат."""
    m = get_req(db, cur, "meeting", p["id"]); _run_guard_edit(db, cur, u, m)
    items, a = agenda_find(m, p)
    run_item_norm(a)
    fields = p.get("fields") if isinstance(p.get("fields"), dict) else None
    if fields or a["draft"]["fields"]:
        _run_commit(db, cur, u, m, a, fields, strict=False)
    filled = [k for k in RUN_FIELD_KEYS if (a.get(k) or "").strip()]
    decs = _agenda_decisions(m, a)
    if not filled and not decs:
        raise RpcError("Зафиксируйте итог рассмотрения или решение по вопросу №%s" % a["n"],
                       "Ход совещания")
    if m["date"] > D(0):
        raise RpcError("Рассмотрение отмечается не раньше даты совещания (%s)" % _fd(m["date"]))
    if not (a.get("fact") or "").strip():
        a["fact"] = (a.get("outcome") or a.get("summary") or
                     ("Рассмотрен: зарегистрировано решений — %d" % len(decs)))[:2000]
    _run_status(db, cur, m, a, "Рассмотрен", u["id"], "Отмечен рассмотренным (MTG-08)")
    a["finishedAt"] = now_ms(); a["consideredBy"] = a["consideredBy"] or u["id"]
    if not a["startedAt"]: a["startedAt"] = a["finishedAt"]
    r = run_of(m)
    _run_log(m, u["id"], "done", n=a["n"], itemId=a["id"], sec=_run_sec(a))
    # фокус остаётся на рассмотренном вопросе: «Следующий вопрос» переводит к следующему открытому
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Вопрос отмечен рассмотренным",
             "Совещание", m["id"], {"code": m["code"], "n": a["n"], "itemId": a["id"], "sec": _run_sec(a),
                                    "event": "MEETING_RUN_ITEM_DONE",
                                    "events": ["MEETING_RUN_ITEM_DONE", "AGENDA_UPDATED"]})
    return _run_view(db, cur, m), \
        msg("Вопрос №%s рассмотрен" % a["n"],
            ("Время рассмотрения: %d с" % _run_sec(a)) if _run_sec(a) is not None else a["title"])


@reg("meeting.run.finish")
def h_meeting_run_finish(db, cur, u, p):
    """«Завершить» (§11.4): нерассмотренные вопросы требуют подтверждения, статус «Проведено»."""
    m = get_req(db, cur, "meeting", p["id"]); _run_guard_edit(db, cur, u, m)
    r = run_of(m)
    if r["status"] != "Идёт": raise RpcError("Совещание не начато — завершать нечего")
    open_items = _run_open_items(m)
    drafts = [a for a in agenda_norm(m) if run_item_norm(a)["draft"]["fields"]]
    if (drafts or open_items) and not p.get("confirm"):
        reasons = []
        if open_items:
            reasons.append("Не рассмотрены вопросы: %s"
                           % ", ".join("№%s %s" % (a["n"], a["title"]) for a in open_items))
        if drafts:
            reasons.append("Не зафиксированы черновики рассмотрения (вопросы %s)"
                           % ", ".join(str(a["n"]) for a in drafts))
        raise RpcError(". ".join(reasons) + ". Подтвердите завершение совещания"
                       + (" с фиксацией черновиков." if drafts else "."),
                       "409 · Требуется подтверждение", 409, "NEED_CONFIRM")
    if p.get("commitDrafts"):
        for a in drafts: _run_commit(db, cur, u, m, a, strict=False)
    r["status"] = "Завершено"; r["finishedAt"] = now_ms(); r["finishedBy"] = u["id"]; r["current"] = ""
    m["status"] = "Проведено"
    pr = prot_of(m)
    if pr["status"] == "Подготовка": pr["status"] = "Черновик"
    m["protocol"] = pr
    _run_log(m, u["id"], "finish", note="Не рассмотрено: %d" % len(open_items),
             sec=int((r["finishedAt"] - (r["startedAt"] or r["finishedAt"])) / 1000))
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Совещание завершено (рабочая форма MTG-08)",
             "Совещание", m["id"], {"code": m["code"], "done": len([a for a in m["agenda"] if a["status"] == "Рассмотрен"]),
                                    "open": len(open_items), "event": "MEETING_COMPLETED",
                                    "events": ["MEETING_COMPLETED", "MEETING_RUN_FINISHED"]})
    LOG.info("Совещание %s завершено: рассмотрено вопросов %d, не рассмотрено %d",
             m["code"], len([a for a in m["agenda"] if a["status"] == "Рассмотрен"]), len(open_items))
    return _run_view(db, cur, m), \
        msg("Совещание завершено", "Статус «Проведено» · черновик протокола готов (MTG-09)")

# ---------------- M16 MTG-11/MTG-12: реестр решений и карточка решения ----------------
# ТТ-2, экранные требования §14 (MTG-11) и §15 (MTG-12): решение имеет самостоятельный
# идентификатор и номер, связь с вопросом повестки и протоколом, тип, статус, ответственного,
# срок, поручения, документы, связанные объекты, комментарии и историю.

DEC_TYPES = ("Организационное", "Техническое", "Проектное", "Ресурсное", "Финансовое",
             "Кадровое", "Контрольное", "Информационное", "Иное")
DEC_ST = ("Проект", "На согласовании", "Принято", "Действует", "Изменено", "Отменено", "Исполнено")
# допустимые переходы статуса решения (MTG-11 §14.4)
DEC_TRANS = {
    "Проект": ("На согласовании", "Принято", "Отменено"),
    "На согласовании": ("Принято", "Проект", "Отменено"),
    "Принято": ("Действует", "Изменено", "Отменено", "Исполнено"),
    "Действует": ("Изменено", "Отменено", "Исполнено"),
    "Изменено": ("Действует", "Отменено", "Исполнено"),
    "Исполнено": (),
    "Отменено": (),
}
DEC_ACTIVE = ("Проект", "На согласовании", "Принято", "Действует", "Изменено")
DEC_LIMITS = {"text": 2000, "basis": 2000, "criteria": 2000, "result": 2000,
              "comment": 2000, "reason": 500, "note": 300, "name": 200}
DEC_DOCS_MAX = 20
DEC_PROJECTS_MAX = 20
DEC_TASKS_MAX = 20
DEC_RISKS_MAX = 10
DEC_PARTS_MAX = 10
DEC_HIST_MAX = 100
DEC_COMMENT_MAX = 200
DEC_LINK_KINDS = {"project": ("projects", DEC_PROJECTS_MAX, "проект"),
                  "task": ("tasks", DEC_TASKS_MAX, "задача"),
                  "risk": ("risks", DEC_RISKS_MAX, "риск")}
# существенные условия: их правка переводит принятое решение в статус «Изменено» (MTG-11 §14.4)
DEC_MATERIAL_FIELDS = ("text", "due", "resp", "criteria")


def dec_norm(m):
    """Приводит решения совещания к структуре MTG-11/MTG-12 (записи прежних версий дополняются)."""
    ds = m.get("decisions") if isinstance(m.get("decisions"), list) else []
    for i, d in enumerate(ds):
        if not d.get("id"): d["id"] = uid("md")
        d["n"] = i + 1
        for k, v in (("code", ""), ("text", ""), ("type", "Иное"), ("status", "Принято"),
                     ("resp", ""), ("due", ""), ("basis", ""), ("adoptedAt", ""), ("effectiveFrom", ""),
                     ("criteria", ""), ("result", ""), ("resultBy", ""), ("statusBy", ""),
                     ("createdBy", ""), ("itemId", "")):
            if not isinstance(d.get(k), str): d[k] = v
        if d["type"] not in DEC_TYPES: d["type"] = "Иное"
        if d["status"] not in DEC_ST: d["status"] = "Принято"
        for k in ("taskIds", "participants", "projects", "tasks", "risks", "docs", "comments", "history"):
            if not isinstance(d.get(k), list): d[k] = []
        if not isinstance(d.get("agendaN"), int): d["agendaN"] = None
        for k in ("createdAt", "statusAt", "resultAt"):
            if not isinstance(d.get(k), int): d[k] = None
        if not d["adoptedAt"]: d["adoptedAt"] = m.get("date") or ""
        if not d["code"]: d["code"] = "%s-Р%d" % (m.get("code", "СОВ"), d["n"])
        if not d["itemId"] and d["agendaN"]:
            a = next((x for x in (m.get("agenda") or []) if x.get("n") == d["agendaN"]), None)
            if a: d["itemId"] = a.get("id") or ""
        if not d["taskIds"] and d.get("taskId"): d["taskIds"] = [d["taskId"]]
        d["taskId"] = d["taskIds"][0] if d["taskIds"] else None
    m["decisions"] = ds
    return ds


def dec_of(m, did):
    return next((x for x in dec_norm(m) if x["id"] == did), None)


def _dec_find(db, cur, p):
    """Решение выбирается по самостоятельному идентификатору — в совещании или во всём реестре."""
    did = p.get("decisionId") or p.get("did")
    if not did: raise RpcError("Не указано решение (decisionId)", "Проверка входных данных")
    if p.get("id"):
        m = get_req(db, cur, "meeting", p["id"])
        d = dec_of(m, did)
        if not d: raise RpcError("Решение не найдено в совещании: %s" % did, "Решения", 404, "NOT_FOUND")
        return m, d
    for m in db.all_ent(cur, "meeting", order="code"):
        d = dec_of(m, did)
        if d: return m, d
    raise RpcError("Решение не найдено: %s" % did, "Решения", 404, "NOT_FOUND")


def _dec_hist(d, by, action, **kw):
    rec = {"ts": now_ms(), "by": by, "action": action}
    rec.update(kw)
    d["history"] = (d["history"] + [rec])[-DEC_HIST_MAX:]
    return rec


def _dec_guard(db, cur, u, m, op="edit"):
    guard(db, cur, u, "meetings", op, m)
    return m


def _dec_tasks(db, cur, d):
    return [t for t in (db.get_ent(cur, "task", x) for x in dec_task_ids(d)) if t]


def _dec_ready(db, cur, d):
    """Готовность к статусу «Исполнено» (MTG-11 §14.4): все обязательные действия выполнены
       либо зафиксирован подтверждённый результат."""
    tasks = _dec_tasks(db, cur, d)
    active = [t for t in tasks if t["status"] != "Отменена"]
    undone = [t for t in active if t["status"] not in DONE_ST]
    res = (d.get("result") or "").strip()
    can = bool(active and not undone) or bool(res)
    if can:
        why = ("Все поручения исполнены: %d из %d" % (len(active), len(active))) if active and not undone \
            else "Зафиксирован подтверждённый результат исполнения"
    elif undone:
        why = "Не исполнены поручения: %s" % ", ".join("%s (%s)" % (t["code"], t["status"]) for t in undone)
    else:
        why = "Поручения не созданы и результат не подтверждён — зафиксируйте результат исполнения решения"
    return {"tasks": len(tasks), "active": len(active), "done": len(active) - len(undone),
            "open": [{"id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"],
                      "assignee": t["assignee"], "due": t["end"]} for t in undone],
            "result": res, "canComplete": can, "reason": why}


def _dec_overdue(d):
    return bool(d.get("due")) and d["due"] < dISO(today()) and d["status"] in DEC_ACTIVE


def _dec_protocol(db, cur, m):
    pr = prot_of(m)
    rq = req_of(db, cur, m)
    ver = next((v for v in reversed(pr["versions"]) if v["v"] == pr["version"]), None)
    return {"number": rq["number"], "date": rq["date"], "version": pr["version"] or None,
            "status": pr["status"],
            "doc": ({"docId": ver["docId"], "docCode": ver["docCode"], "docV": ver["docV"]} if ver else None)}


def dec_row(db, cur, m, d):
    """Строка реестра решений со всеми столбцами MTG-11 §14.2."""
    tasks = _dec_tasks(db, cur, d)
    ready = _dec_ready(db, cur, d)
    a = next((x for x in (m.get("agenda") or []) if x.get("n") == d.get("agendaN")), None)
    pr = _dec_protocol(db, cur, m)
    return {"id": d["id"], "code": d["code"], "n": d["n"], "text": d["text"], "type": d["type"],
            "status": d["status"], "resp": d["resp"], "respName": _uname(db, cur, d["resp"]),
            "due": d["due"], "adoptedAt": d["adoptedAt"], "effectiveFrom": d["effectiveFrom"],
            "meetingId": m["id"], "meetingCode": m["code"], "meetingTitle": m.get("title", ""),
            "meetingDate": m.get("date"), "meetingStatus": m.get("status"),
            "protocolNumber": pr["number"], "protocolDate": pr["date"], "protocolV": pr["version"],
            "protocolStatus": pr["status"], "protocolDoc": pr["doc"],
            "agendaN": d["agendaN"], "itemId": d["itemId"] or (a or {}).get("id", ""),
            "itemTitle": (a or {}).get("title", ""),
            "tasksCount": len(tasks), "tasksDone": ready["done"], "tasksOpen": len(ready["open"]),
            "overdue": _dec_overdue(d),
            "overdueDays": diffD(dISO(today()), d["due"]) if _dec_overdue(d) else 0,
            "docsCount": len(d["docs"]), "commentsCount": len(d["comments"]),
            "projectsCount": len(d["projects"]), "linksCount": len(d["tasks"]) + len(d["risks"]),
            "canComplete": ready["canComplete"], "readyReason": ready["reason"],
            "statusAt": d["statusAt"], "statusBy": d["statusBy"],
            "createdAt": d["createdAt"], "createdBy": d["createdBy"]}


def dec_card(db, cur, m, d):
    """Карточка решения MTG-12: все поля и данные пяти вкладок."""
    row = dec_row(db, cur, m, d)
    tasks = _dec_tasks(db, cur, d)
    row.update({
        "basis": d["basis"], "criteria": d["criteria"], "result": d["result"],
        "resultAt": d["resultAt"], "resultBy": d["resultBy"],
        "resultByName": _uname(db, cur, d["resultBy"]),
        "participants": d["participants"],
        "participantsNames": [_uname(db, cur, x) for x in d["participants"]],
        "readiness": _dec_ready(db, cur, d),
        "transitions": list(DEC_TRANS.get(d["status"], ())),
        "editable": m.get("status") != MEET_CANCELLED,
        "taskRows": [{"id": t["id"], "code": t["code"], "title": t["title"], "status": t["status"],
                      "dirStatus": directive_status(t) if t.get("type") == "directive" else t["status"],
                      "assignee": t["assignee"], "assigneeName": _uname(db, cur, t["assignee"]),
                      "due": t["end"], "progress": 100 if t["status"] in DONE_ST else t["progress"],
                      "overdue": directive_overdue(t), "projectId": t["projectId"],
                      "criteria": dir_of(t).get("criteria", "")} for t in tasks],
        "projectRows": [{"id": x, "code": (db.get_ent(cur, "project", x) or {}).get("code", x),
                         "name": (db.get_ent(cur, "project", x) or {}).get("name", ""),
                         "status": (db.get_ent(cur, "project", x) or {}).get("status", ""),
                         "missing": db.get_ent(cur, "project", x) is None} for x in d["projects"]],
        "linkRows": [{"id": x, "code": (db.get_ent(cur, "task", x) or {}).get("code", x),
                      "title": (db.get_ent(cur, "task", x) or {}).get("title", ""),
                      "status": (db.get_ent(cur, "task", x) or {}).get("status", ""),
                      "missing": db.get_ent(cur, "task", x) is None} for x in d["tasks"]],
        "riskRows": [{"id": x, "code": (db.get_ent(cur, "risk", x) or {}).get("code", x),
                      "title": (db.get_ent(cur, "risk", x) or {}).get("title", ""),
                      "level": (db.get_ent(cur, "risk", x) or {}).get("level", ""),
                      "missing": db.get_ent(cur, "risk", x) is None} for x in d["risks"]],
        "docRows": [dict(x, authorName=_uname(db, cur, x.get("addedBy")),
                         docCode=(db.get_ent(cur, "doc", x["docId"]) or {}).get("code", "") if x.get("docId") else "")
                    for x in d["docs"]],
        "commentRows": [dict(x, byName=_uname(db, cur, x.get("by"))) for x in d["comments"]],
        "historyRows": [dict(x, byName=_uname(db, cur, x.get("by"))) for x in reversed(d["history"])],
    })
    return row


def _dec_user(db, cur, uid_, label="Ответственный"):
    cur.execute("SELECT id FROM users WHERE id=%s AND NOT blocked", (uid_,))
    if not cur.fetchone(): raise RpcError("%s не найден или заблокирован: %s" % (label, uid_))
    return uid_


def _dec_notify(db, cur, m, d, type_, title, body):
    for uid_ in dict.fromkeys([d["resp"]] + list(d["participants"])):
        if uid_:
            notify(db, cur, uid_, type_, title, body, "Решение", d["id"],
                   dedupe="%s:%s:%s:%s" % (type_, uid_, d["id"], now_ms()))


def _dec_fields(db, cur, u, m, d, p):
    """Правка полей карточки решения (MTG-12). Возвращает список изменённых полей."""
    vals = {}
    for k in ("text", "basis", "criteria", "result"):
        if k in p:
            v = str(p[k] if p[k] is not None else "").strip()
            if len(v) > DEC_LIMITS[k]:
                raise RpcError("Поле «%s» — не более %d символов" % (k, DEC_LIMITS[k]))
            if k == "text" and not v: raise RpcError("Не заполнена формулировка решения")
            vals[k] = v
    if "type" in p:
        if p["type"] not in DEC_TYPES:
            raise RpcError("Неизвестный тип решения: %s. Допустимые: %s" % (p["type"], ", ".join(DEC_TYPES)))
        vals["type"] = p["type"]
    if "resp" in p: vals["resp"] = _dec_user(db, cur, p["resp"]) if p["resp"] else ""
    if "due" in p:
        if p["due"]: check_date(p["due"], "дата срока решения")
        vals["due"] = p["due"] or ""
    for k, label in (("adoptedAt", "дата принятия"), ("effectiveFrom", "дата вступления в силу")):
        if k in p:
            if p[k]: check_date(p[k], label)
            vals[k] = p[k] or ""
    if "participants" in p:
        parts = []
        for x in (p["participants"] or [])[:DEC_PARTS_MAX]:
            if x and x not in parts: parts.append(_dec_user(db, cur, x, "Участник исполнения"))
        if len(p["participants"] or []) > DEC_PARTS_MAX:
            raise RpcError("Участников исполнения — не более %d" % DEC_PARTS_MAX)
        vals["participants"] = parts
    if "agendaN" in p or "itemId" in p:
        items = m.get("agenda") or []
        a = None
        if p.get("itemId"):
            a = next((x for x in items if x.get("id") == p["itemId"]), None)
            if not a: raise RpcError("Вопрос повестки не найден: %s" % p["itemId"], "Повестка", 404, "NOT_FOUND")
        elif p.get("agendaN") is not None:
            a = next((x for x in items if x.get("n") == api_int(p,"agendaN",lo=1,label="Номер вопроса")), None)
            if not a: raise RpcError("Пункт повестки не найден: %s" % p["agendaN"])
        vals["agendaN"] = a["n"] if a else None
        vals["itemId"] = (a.get("id") or "") if a else ""
    eff = vals.get("effectiveFrom", d["effectiveFrom"])
    adopted = vals.get("adoptedAt", d["adoptedAt"])
    if eff and adopted and eff < adopted:
        raise RpcError("Дата вступления в силу не может быть раньше даты принятия решения (%s)" % _fd(adopted))
    changed = [k for k, v in vals.items() if d.get(k) != v]
    for k in changed: d[k] = vals[k]
    return changed


def _dec_status(db, cur, u, m, d, to, reason="", result=None):
    """Переход статуса решения по правилам MTG-11 §14.4."""
    if to not in DEC_ST:
        raise RpcError("Неизвестный статус решения: %s. Допустимые: %s" % (to, ", ".join(DEC_ST)))
    was = d["status"]
    if to == was: raise RpcError("Решение уже в статусе «%s»" % to)
    if to not in DEC_TRANS.get(was, ()):
        raise RpcError("Переход «%s» → «%s» недопустим. Из статуса «%s» доступны: %s"
                       % (was, to, was, ", ".join(DEC_TRANS[was]) or "переходы отсутствуют"),
                       "Статус решения")
    reason = str(reason or "").strip()[:DEC_LIMITS["reason"]]
    if to in ("Отменено", "Изменено") and not reason:
        raise RpcError("Укажите основание %s решения" % ("отмены" if to == "Отменено" else "изменения"))
    if result is not None:
        res = str(result).strip()
        if len(res) > DEC_LIMITS["result"]: raise RpcError("Результат — не более %d символов" % DEC_LIMITS["result"])
        if res:
            d["result"] = res; d["resultAt"] = now_ms(); d["resultBy"] = u["id"]
    if to == "Исполнено":
        ready = _dec_ready(db, cur, d)
        if not ready["canComplete"]:
            raise RpcError("Статус «Исполнено» недоступен: %s" % ready["reason"], "Статус решения")
    if to == "Принято" and not d["adoptedAt"]:
        d["adoptedAt"] = m.get("date") or dISO(today())
    if to == "Действует" and not d["effectiveFrom"]:
        d["effectiveFrom"] = d["adoptedAt"] or dISO(today())
    d["status"] = to; d["statusAt"] = now_ms(); d["statusBy"] = u["id"]
    _dec_hist(d, u["id"], "status", **{"from": was, "to": to, "reason": reason})
    return was


@reg("meeting.decisions.list")
def h_meeting_decisions_list(db, cur, u, p):
    """Реестр решений MTG-11: все решения совещаний с фильтрами и сводкой."""
    guard(db, cur, u, "meetings", "view")
    f = p or {}
    for k, vals, label in (("type", DEC_TYPES, "тип решения"), ("status", DEC_ST, "статус решения")):
        if f.get(k) and f[k] not in vals:
            raise RpcError("Неизвестный %s: %s. Допустимые: %s" % (label, f[k], ", ".join(vals)))
    rows = []
    for m in db.all_ent(cur, "meeting", order="code"):
        if not meeting_visible(db, cur, u, m): continue
        for d in dec_norm(m):
            rows.append(dec_row(db, cur, m, d))
    total_all = len(rows)
    if f.get("meetingId"): rows = [r for r in rows if r["meetingId"] == f["meetingId"]]
    if f.get("type"): rows = [r for r in rows if r["type"] == f["type"]]
    if f.get("status"): rows = [r for r in rows if r["status"] == f["status"]]
    if f.get("resp"): rows = [r for r in rows if r["resp"] == f["resp"]]
    if f.get("itemId"): rows = [r for r in rows if r["itemId"] == f["itemId"]]
    if f.get("projectId"):
        rows = [r for r in rows
                if f["projectId"] in (dec_of(get_req(db, cur, "meeting", r["meetingId"]), r["id"]) or {}).get("projects", [])]
    if f.get("from"): rows = [r for r in rows if (r["due"] or "") >= f["from"]]
    if f.get("to"): rows = [r for r in rows if (r["due"] or "") <= f["to"]]
    if f.get("adoptedFrom"): rows = [r for r in rows if (r["adoptedAt"] or "") >= f["adoptedFrom"]]
    if f.get("adoptedTo"): rows = [r for r in rows if (r["adoptedAt"] or "") <= f["adoptedTo"]]
    if f.get("overdue"): rows = [r for r in rows if r["overdue"]]
    if f.get("noTasks"): rows = [r for r in rows if not r["tasksCount"]]
    if f.get("ready"): rows = [r for r in rows if r["canComplete"] and r["status"] in DEC_ACTIVE]
    if f.get("active"): rows = [r for r in rows if r["status"] in DEC_ACTIVE]
    if f.get("q"):
        q = str(f["q"]).lower()
        rows = [r for r in rows if q in (" ".join([r["code"], r["text"], r["meetingCode"], r["meetingTitle"],
                                                  r["itemTitle"], r["protocolNumber"]])).lower()]
    rows.sort(key=lambda r: (r["meetingDate"] or "", r["meetingCode"], r["n"]), reverse=True)
    return {"rows": rows, "total": len(rows), "all": total_all,
            "types": list(DEC_TYPES), "statuses": list(DEC_ST),
            "byStatus": {s: sum(1 for r in rows if r["status"] == s) for s in DEC_ST},
            "byType": {t: sum(1 for r in rows if r["type"] == t) for t in DEC_TYPES},
            "stats": {"total": len(rows), "active": sum(1 for r in rows if r["status"] in DEC_ACTIVE),
                      "done": sum(1 for r in rows if r["status"] == "Исполнено"),
                      "cancelled": sum(1 for r in rows if r["status"] == "Отменено"),
                      "overdue": sum(1 for r in rows if r["overdue"]),
                      "noTasks": sum(1 for r in rows if not r["tasksCount"]),
                      "ready": sum(1 for r in rows if r["canComplete"] and r["status"] in DEC_ACTIVE),
                      "tasks": sum(r["tasksCount"] for r in rows)}}, None


@reg("meeting.decisions.get")
def h_meeting_decisions_get(db, cur, u, p):
    """Карточка решения MTG-12: основные сведения, поручения, связи, документы, история."""
    m, d = _dec_find(db, cur, p)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    return dec_card(db, cur, m, d), None


@reg("meeting.decisions.update")
def h_meeting_decisions_update(db, cur, u, p):
    """Правка карточки решения. Существенные условия принятого решения переводят его в «Изменено»."""
    m, d = _dec_find(db, cur, p); _dec_guard(db, cur, u, m)
    if d["status"] in ("Исполнено", "Отменено"):
        raise RpcError("Решение в статусе «%s» не изменяется: оформите новое решение" % d["status"], "Карточка решения")
    changed = _dec_fields(db, cur, u, m, d, p)
    if not changed: raise RpcError("Поля решения не изменились")
    material = [k for k in changed if k in DEC_MATERIAL_FIELDS]
    auto = ""
    if material and d["status"] in ("Принято", "Действует"):
        auto = _dec_status(db, cur, u, m, d, "Изменено",
                           reason="Изменены существенные условия: " + ", ".join(material))
    _dec_hist(d, u["id"], "update", fields=changed, note="Изменены поля карточки решения")
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Изменена карточка решения", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "fields": changed, "status": d["status"],
              "event": "MEETING_DECISION_UPDATED",
              "events": ["MEETING_DECISION_UPDATED"] + (["MEETING_DECISION_CHANGED"] if auto else [])})
    return {"meeting": m, "decision": dec_card(db, cur, m, d)}, \
        msg("Решение изменено", "Полей: %d%s" % (len(changed), " · статус «Изменено»" if auto else ""))


@reg("meeting.decisions.status")
def h_meeting_decisions_status(db, cur, u, p):
    """Статус решения (MTG-11 §14.4). «Исполнено» — только при выполненных обязательных действиях."""
    m, d = _dec_find(db, cur, p); _dec_guard(db, cur, u, m)
    req(p, "to")
    was = _dec_status(db, cur, u, m, d, p["to"], p.get("reason"), p.get("result"))
    db.save_ent(cur, "meeting", m)
    ev = {"Исполнено": "MEETING_DECISION_COMPLETED", "Отменено": "MEETING_DECISION_CANCELLED",
          "Изменено": "MEETING_DECISION_CHANGED"}.get(d["status"], "MEETING_DECISION_STATUS")
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Статус решения изменён", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "from": was, "to": d["status"],
              "reason": p.get("reason") or "", "event": ev,
              "events": [ev, "MEETING_DECISION_UPDATED"]})
    _dec_notify(db, cur, m, d, "decision.status", "Решение %s: %s" % (d["code"], d["status"]),
                "%s · совещание %s%s" % (d["text"][:120], m["code"],
                                         " · основание: " + p["reason"] if p.get("reason") else ""))
    LOG.info("Решение %s совещания %s: статус %s → %s", d["code"], m["code"], was, d["status"])
    return {"meeting": m, "decision": dec_card(db, cur, m, d)}, \
        msg("Статус решения: %s" % d["status"], "%s · было «%s»" % (d["code"], was))


@reg("meeting.decisions.check")
def h_meeting_decisions_check(db, cur, u, p):
    """Проверка готовности решения к статусу «Исполнено» (обязательные действия и результат)."""
    m, d = _dec_find(db, cur, p)
    guard(db, cur, u, "meetings", "view", m); mguard(db, cur, u, "view", m)
    r = _dec_ready(db, cur, d)
    r.update({"decisionId": d["id"], "code": d["code"], "status": d["status"],
              "transitions": list(DEC_TRANS.get(d["status"], ()))})
    return r, None


@reg("meeting.decisions.comment")
def h_meeting_decisions_comment(db, cur, u, p):
    """Комментарий к решению (MTG-12)."""
    m, d = _dec_find(db, cur, p); _dec_guard(db, cur, u, m)
    text = str(p.get("text") or "").strip()
    if not text: raise RpcError("Не заполнен текст комментария")
    if len(text) > DEC_LIMITS["comment"]: raise RpcError("Комментарий — не более %d символов" % DEC_LIMITS["comment"])
    c = {"id": uid("dc"), "ts": now_ms(), "by": u["id"], "text": text}
    d["comments"] = (d["comments"] + [c])[-DEC_COMMENT_MAX:]
    _dec_hist(d, u["id"], "comment", note=text[:120])
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Комментарий к решению", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "event": "MEETING_DECISION_COMMENT"})
    return {"meeting": m, "decision": dec_card(db, cur, m, d), "comment": c}, \
        msg("Комментарий добавлен", d["code"])


@reg("meeting.decisions.link")
def h_meeting_decisions_link(db, cur, u, p):
    """Связанные объекты решения (MTG-12): проекты, задачи, риски."""
    m, d = _dec_find(db, cur, p); _dec_guard(db, cur, u, m)
    kind = p.get("kind")
    if kind not in DEC_LINK_KINDS:
        raise RpcError("Неизвестный вид связи: %s. Допустимые: %s" % (kind, ", ".join(DEC_LINK_KINDS)))
    field, limit, label = DEC_LINK_KINDS[kind]
    tid = p.get("targetId") or p.get("target")
    if not tid: raise RpcError("Не указан объект связи (targetId)")
    target = get_req(db, cur, kind, tid)
    guard(db, cur, u, {"project":"portfolio", "task":"tasks", "risk":"risks"}[kind], "view", target)
    if tid in d[field]: raise RpcError("Этот %s уже связан с решением" % label)
    if len(d[field]) >= limit: raise RpcError("Связанных объектов вида «%s» — не более %d" % (label, limit))
    d[field].append(tid)
    _dec_hist(d, u["id"], "link", kind=kind, target=tid, note="Добавлена связь: %s" % label)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Решение связано с объектом", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "kind": kind, "target": tid,
              "event": "MEETING_DECISION_LINKED"})
    return {"meeting": m, "decision": dec_card(db, cur, m, d)}, msg("Связь добавлена", label.capitalize())


@reg("meeting.decisions.unlink")
def h_meeting_decisions_unlink(db, cur, u, p):
    m, d = _dec_find(db, cur, p); _dec_guard(db, cur, u, m)
    kind = p.get("kind")
    if kind not in DEC_LINK_KINDS: raise RpcError("Неизвестный вид связи: %s" % kind)
    field, limit, label = DEC_LINK_KINDS[kind]
    tid = p.get("targetId") or p.get("target")
    if tid not in d[field]: raise RpcError("Связь не найдена: %s" % tid, "Решения", 404, "NOT_FOUND")
    d[field].remove(tid)
    _dec_hist(d, u["id"], "unlink", kind=kind, target=tid, note="Снята связь: %s" % label)
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Связь решения снята", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "kind": kind, "target": tid,
              "event": "MEETING_DECISION_UNLINKED"})
    return {"meeting": m, "decision": dec_card(db, cur, m, d)}, msg("Связь снята", label.capitalize())


@reg("meeting.decisions.attach")
def h_meeting_decisions_attach(db, cur, u, p):
    """Документы решения (MTG-12): документ M09 с фиксацией версии либо ссылка ЛВС."""
    m, d = _dec_find(db, cur, p); _dec_guard(db, cur, u, m)
    if len(d["docs"]) >= DEC_DOCS_MAX: raise RpcError("Документов решения — не более %d" % DEC_DOCS_MAX)
    note = str(p.get("note") or "").strip()[:DEC_LIMITS["note"]]
    if p.get("docId"):
        doc = get_req(db, cur, "doc", p["docId"])
        vs = [v["v"] for v in (doc.get("versions") or [])] or [1]
        dv = p.get("docV")
        if dv is not None:
            try: dv = int(dv)
            except (TypeError, ValueError): raise RpcError("Версия документа — целое число")
            if dv not in vs: raise RpcError("Версия документа не найдена: %s" % dv, "Документы", 404, "NOT_FOUND")
        else:
            dv = max(vs)
        if any(x.get("docId") == doc["id"] and x.get("docV") == dv for x in d["docs"]):
            raise RpcError("Документ %s версии %d уже приложен к решению" % (doc["code"], dv))
        name = (p.get("name") or "%s · %s" % (doc["code"], doc["title"]))[:DEC_LIMITS["name"]]
        item = {"id": uid("dd"), "kind": "doc", "docId": doc["id"], "docV": dv, "name": name,
                "url": "", "note": note, "addedAt": now_ms(), "addedBy": u["id"]}
    else:
        req(p, "name", "url")
        url = str(p["url"]).strip()[:500]
        if re.match(r"^\s*(javascript|data|vbscript):", url, re.I): raise RpcError("Недопустимая схема ссылки")
        if any(x.get("url") == url for x in d["docs"]): raise RpcError("Эта ссылка уже приложена к решению")
        item = {"id": uid("dd"), "kind": "link", "docId": None, "docV": None,
                "name": str(p["name"]).strip()[:DEC_LIMITS["name"]], "url": url, "note": note,
                "addedAt": now_ms(), "addedBy": u["id"]}
    d["docs"].append(item)
    _dec_hist(d, u["id"], "attach", note="Приложен документ: %s" % item["name"])
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "К решению приложен документ", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "doc": item["name"], "docV": item["docV"],
              "event": "MEETING_DECISION_DOC_ATTACHED"})
    return {"meeting": m, "decision": dec_card(db, cur, m, d), "doc": item}, \
        msg("Документ приложен", item["name"])


@reg("meeting.decisions.detach")
def h_meeting_decisions_detach(db, cur, u, p):
    m, d = _dec_find(db, cur, p); _dec_guard(db, cur, u, m)
    aid = p.get("attachId") or p.get("docRowId")
    x = next((y for y in d["docs"] if y["id"] == aid), None)
    if not x: raise RpcError("Приложение решения не найдено: %s" % aid, "Решения", 404, "NOT_FOUND")
    d["docs"].remove(x)
    _dec_hist(d, u["id"], "detach", note="Откреплён документ: %s" % x["name"])
    db.save_ent(cur, "meeting", m)
    db.audit(cur, "BUSINESS", "info", u["id"], "meetings", "Документ решения откреплён", "Совещание", m["id"],
             {"code": m["code"], "decision": d["code"], "doc": x["name"],
              "event": "MEETING_DECISION_DOC_DETACHED"})
    return {"meeting": m, "decision": dec_card(db, cur, m, d)}, msg("Документ откреплён", x["name"])


def _dec_register(db, cur, u, m, p):
    """Регистрация решения совещания со сквозным номером (MTG-11 §14.1)."""
    req(p, "text", "resp", "due"); check_date(p["due"], "дата срока решения")
    agenda_n = p.get("agendaN")
    item_id = ""
    if p.get("itemId"):
        a = next((x for x in (m.get("agenda") or []) if x.get("id") == p["itemId"]), None)
        if not a: raise RpcError("Вопрос повестки не найден: %s" % p["itemId"], "Повестка", 404, "NOT_FOUND")
        agenda_n, item_id = a["n"], a["id"]
    if agenda_n is not None:
        agenda_n = int(agenda_n)
        a = next((x for x in (m.get("agenda") or []) if x.get("n") == agenda_n), None)
        if not a: raise RpcError("Пункт повестки не найден: %s" % agenda_n)
        item_id = a.get("id") or ""
    dtype = p.get("type") or "Иное"
    if dtype not in DEC_TYPES:
        raise RpcError("Неизвестный тип решения: %s. Допустимые: %s" % (dtype, ", ".join(DEC_TYPES)))
    status = p.get("status") or "Принято"
    if status not in DEC_ST:
        raise RpcError("Неизвестный статус решения: %s. Допустимые: %s" % (status, ", ".join(DEC_ST)))
    _dec_user(db, cur, p["resp"])
    n = next_seq(db, cur, "decision")
    adopted = p.get("adoptedAt") or m.get("date") or dISO(today())
    check_date(adopted, "дата принятия решения")
    eff = p.get("effectiveFrom") or ""
    if eff:
        check_date(eff, "дата вступления в силу")
        if eff < adopted: raise RpcError("Дата вступления в силу не может быть раньше даты принятия решения")
    parts = []
    for x in (p.get("participants") or [])[:DEC_PARTS_MAX]:
        if x and x not in parts: parts.append(_dec_user(db, cur, x, "Участник исполнения"))
    d = {"id": uid("md"), "code": "Р-%s-%03d" % (datetime.date.today().year, n),
         "text": str(p["text"]).strip()[:DEC_LIMITS["text"]], "type": dtype, "status": status,
         "resp": p["resp"], "due": p["due"], "taskId": None, "taskIds": [],
         "agendaN": agenda_n, "itemId": item_id,
         "basis": str(p.get("basis") or "").strip()[:DEC_LIMITS["basis"]],
         "criteria": str(p.get("criteria") or "").strip()[:DEC_LIMITS["criteria"]],
         "adoptedAt": adopted, "effectiveFrom": eff, "participants": parts,
         "projects": [], "tasks": [], "risks": [], "docs": [], "comments": [], "history": [],
         "result": "", "resultAt": None, "resultBy": "",
         "createdAt": now_ms(), "createdBy": u["id"], "statusAt": now_ms(), "statusBy": u["id"]}
    if not d["text"]: raise RpcError("Не заполнена формулировка решения")
    m["decisions"].append(d)
    dec_norm(m)
    _dec_hist(d, u["id"], "register", note="Решение зарегистрировано: %s" % d["code"], status=status)
    for pid in (p.get("projects") or [])[:DEC_PROJECTS_MAX]:
        get_req(db, cur, "project", pid)
        if pid not in d["projects"]: d["projects"].append(pid)
    return d

# ---------------- Центр уведомлений и напоминаний (ТЗ M12 §8, M16 §2.11.1) ----------------
# Единый контур доставки: уведомления хранятся на сервере (кому, тип, дата, канал, статус,
# ошибка, дата прочтения), повторная доставка одного и того же события исключается ключом
# dedupe. Напоминания — настраиваемые интервалы для событий календаря и совещаний.

NOTIF_TYPES = {
    "task.assigned":      ("Назначена задача", "tasks"),
    "task.due":           ("Приближается срок задачи", "tasks"),
    "task.overdue":       ("Задача просрочена", "tasks"),
    "directive.assigned": ("Назначено поручение совещания", "meetings"),
    "directive.due":      ("Приближается срок поручения", "meetings"),
    "directive.overdue":  ("Поручение просрочено", "meetings"),
    "directive.stale":    ("Поручение без обновления состояния", "meetings"),
    "directive.noassignee": ("Поручение без исполнителя", "meetings"),
    "directive.nodue":    ("Поручение без установленного срока", "meetings"),
    "directive.review":   ("Поручение требует проверки результата", "meetings"),
    "directive.extended": ("Срок поручения продлён", "meetings"),
    "directive.accepted": ("Результат поручения принят", "meetings"),
    "directive.rework":   ("Поручение возвращено на доработку", "meetings"),
    "directive.taken":    ("Поручение принято исполнителем", "meetings"),
    "directive.comment":  ("Комментарий к поручению", "meetings"),
    "directive.submitted": ("Поручение направлено на проверку", "meetings"),
    "directive.rejected": ("Результат поручения отклонён", "meetings"),
    "directive.closed":   ("Поручение закрыто", "meetings"),
    "directive.cancelled": ("Поручение отменено", "meetings"),
    "directive.obstacle": ("Препятствие исполнению поручения", "meetings"),
    "directive.resched.request": ("Запрошен перенос срока поручения", "meetings"),
    "directive.resched.approved": ("Перенос срока поручения разрешён", "meetings"),
    "directive.resched.rejected": ("В переносе срока поручения отказано", "meetings"),
    "directive.escalated": ("Эскалация по поручению", "meetings"),
    "directive.duetoday":  ("Наступил срок поручения — проверено состояние", "meetings"),
    "meeting.reminder":   ("Напоминание о совещании", "calendar"),
    "event.reminder":     ("Напоминание о событии календаря", "calendar"),
    "meeting.invite":     ("Приглашение на совещание", "meetings"),
    "meeting.invite.response": ("Ответ на приглашение", "meetings"),
    "meeting.moved":      ("Перенос совещания", "meetings"),
    "meeting.cancelled":  ("Отмена совещания", "meetings"),
    "meeting.materials":  ("Материалы к совещанию", "meetings"),
    "meeting.agenda":     ("Перенос вопросов повестки", "meetings"),
    "decision.registered": ("Зарегистрировано решение совещания", "meetings"),
    "decision.status":    ("Изменён статус решения", "meetings"),
    "protocol.review":    ("Протокол направлен на согласование", "meetings"),
    "protocol.approved":  ("Протокол утверждён", "meetings"),
    "protocol.rework":    ("Протокол возвращён на доработку", "meetings"),
    "protocol.published": ("Протокол опубликован", "meetings"),
    "time.approval":      ("Трудозатраты ожидают утверждения", "time"),
    "time.result":        ("Трудозатраты рассмотрены", "time"),
    "doc.approval":       ("Документ на согласовании", "docs"),
    "doc.approved":       ("Документ утверждён", "docs"),
    "calc.verify":        ("Расчёт ожидает проверки", "calcs"),
    "risk.review":        ("Наступил срок пересмотра риска", "risks"),
}
# типовые интервалы напоминаний (ТЗ M12 §8.2), минуты до события
REMINDER_OFFSETS = [(0, "В момент начала"), (60, "За 1 час"), (1440, "За 1 день"),
                    (4320, "За 3 дня"), (10080, "За 7 дней"), (20160, "За 14 дней")]
DEFAULT_REMINDERS = [1440, 60]
NOTIF_CHANNEL = "web"          # автономная ЛВС: внутренний центр уведомлений (ТЗ §8.3)
NOTIF_KEEP_DAYS = 90

def notif_prefs(db, cur, user_id):
    s = db.settings(cur) or {}
    return (s.get("notifPrefs") or {}).get(user_id, {})

def notify(db, cur, user_id, type_, title, body="", obj="", obj_id="", dedupe=None, ts=None):
    """Доставка уведомления во внутренний центр (идемпотентно по ключу dedupe)."""
    if not user_id or user_id == "system": return None
    if type_ not in NOTIF_TYPES: return None
    prefs = notif_prefs(db, cur, user_id)
    if prefs.get(type_) is False: return None
    module = NOTIF_TYPES[type_][1]
    key = dedupe or "%s:%s:%s:%s" % (type_, user_id, obj_id or title, dISO(today()))
    nid = uid("n")
    cur.execute(
        "INSERT INTO notifications(id,ts,user_id,type,module,obj,obj_id,title,body,channel,status,error,read_at,dedupe) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'sent','',NULL,%s) ON CONFLICT (dedupe) DO NOTHING",
        (nid, ts or now_ms(), user_id, type_, module, obj, obj_id or "", title[:300], body[:1000], NOTIF_CHANNEL, key))
    return nid if cur.rowcount else None

def notify_many(db, cur, user_ids, type_, title, body="", obj="", obj_id="", dedupe_suffix=""):
    n = 0
    for uid_ in dict.fromkeys([x for x in user_ids if x]):
        if notify(db, cur, uid_, type_, title, body, obj, obj_id,
                  dedupe=("%s:%s:%s:%s" % (type_, uid_, obj_id, dedupe_suffix or dISO(today())))): n += 1
    return n

def event_dt(date_s, time_s):
    """Дата/время события → миллисекунды (локальное время сервера)."""
    try: d = parseD(date_s)
    except Exception: return None
    hh, mm = 9, 0
    if time_s and re.match(r"^\d{1,2}:\d{2}$", str(time_s)):
        hh, mm = [int(x) for x in str(time_s).split(":")]
    return int(time.mktime(datetime.datetime(d.year, d.month, d.day, min(hh, 23), min(mm, 59)).timetuple())) * 1000

def reminders_set(db, cur, owner_type, obj, user_ids, offsets, by_user):
    """Замена набора напоминаний события (ТЗ M12 §8.2: несколько напоминаний на событие)."""
    base = event_dt(obj.get("date"), obj.get("time"))
    if base is None: raise RpcError("У события не задана дата")
    offs = sorted({api_int({"o": o},"o",lo=0,hi=60*24*60,label="Смещение напоминания, мин") for o in api_list({"offsets": offsets},"offsets",maxlen=100,label="Напоминания")})
    cur.execute("DELETE FROM reminders WHERE owner_type=%s AND owner_id=%s", (owner_type, obj["id"]))
    made = 0
    for uid_ in dict.fromkeys([x for x in user_ids if x]):
        for off in offs:
            key = "%s:%s:%s:%d" % (owner_type, obj["id"], uid_, off)
            cur.execute("INSERT INTO reminders(id,owner_type,owner_id,user_id,offset_min,fire_at,sent_at,key,created_by,created_at) "
                        "VALUES(%s,%s,%s,%s,%s,%s,NULL,%s,%s,%s) ON CONFLICT (key) DO NOTHING",
                        (uid("rm"), owner_type, obj["id"], uid_, off, base - off * 60_000, key, by_user, now_ms()))
            made += 1
    db.audit(cur, "AUDIT", "info", by_user, "calendar", "Настроены напоминания события",
             "Событие" if owner_type == "calEvent" else "Совещание", obj["id"],
             {"offsets": offs, "users": len(set(user_ids)), "count": made, "event": "calendar.reminder.created"})
    return made

def reminders_of(db, cur, owner_type, owner_id):
    cur.execute("SELECT id,owner_type,owner_id,user_id,offset_min,fire_at,sent_at FROM reminders "
                "WHERE owner_type=%s AND owner_id=%s ORDER BY offset_min DESC", (owner_type, owner_id))
    return [dict(r) for r in cur.fetchall()]

def notif_list(db, cur, user_id, limit=100, unread_only=False):
    q = "SELECT id,ts,type,module,obj,obj_id,title,body,channel,status,error,read_at FROM notifications WHERE user_id=%s"
    if unread_only: q += " AND read_at IS NULL"
    q += " ORDER BY ts DESC LIMIT %s"
    cur.execute(q, (user_id, int(limit)))
    rows = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT COUNT(*) AS n FROM notifications WHERE user_id=%s AND read_at IS NULL", (user_id,))
    return rows, cur.fetchone()["n"]

@reg("notif.list")
def h_notif_list(db, cur, u, p):
    items, unread = notif_list(db, cur, u["id"], api_int(p,"limit",default=100,lo=1,hi=1000,label="Лимит"), bool(p.get("unread")))
    return {"items": items, "unread": unread, "prefs": notif_prefs(db, cur, u["id"]),
            "types": [{"key": k, "name": v[0], "module": v[1]} for k, v in NOTIF_TYPES.items()]}, None

@reg("notif.read")
def h_notif_read(db, cur, u, p):
    if p.get("all"):
        cur.execute("UPDATE notifications SET read_at=%s WHERE user_id=%s AND read_at IS NULL", (now_ms(), u["id"]))
    else:
        ids = [str(x) for x in (p.get("ids") or [])][:200]
        if not ids: raise RpcError("Не указаны уведомления")
        cur.execute("UPDATE notifications SET read_at=%s WHERE user_id=%s AND id = ANY(%s) AND read_at IS NULL",
                    (now_ms(), u["id"], ids))
    n = cur.rowcount
    items, unread = notif_list(db, cur, u["id"])
    return {"read": n, "unread": unread}, msg("Отмечено прочитанным: %d" % n) if n else None

@reg("notif.prefs")
def h_notif_prefs(db, cur, u, p):
    s = db.settings(cur) or {}
    prefs = s.setdefault("notifPrefs", {}).setdefault(u["id"], {})
    for k, v in (p.get("prefs") or {}).items():
        if k in NOTIF_TYPES: prefs[k] = bool(v)
    db.save_settings(cur, s)
    db.audit(cur, "AUDIT", "info", u["id"], "admin", "Изменены настройки уведомлений", "Пользователь", u["id"],
             {"off": [k for k, v in prefs.items() if v is False]})
    return prefs, msg("Настройки уведомлений сохранены", "Отключённые типы не доставляются")

@reg("reminder.set")
def h_reminder_set(db, cur, u, p):
    ot = p.get("ownerType")
    if ot not in ("meeting", "calEvent"): raise RpcError("Напоминания доступны для совещаний и событий календаря")
    obj = get_req(db, cur, "meeting" if ot == "meeting" else "calEvent", p.get("ownerId"))
    guard(db, cur, u, "meetings" if ot == "meeting" else "calendar", "edit", obj)
    if ot == "meeting":
        users = list(dict.fromkeys(([obj.get("chair"), obj.get("secretary")] + (obj.get("attendees") or []))))
    else:
        users = obj.get("participants") or [u["id"]]
    users = p.get("users") or users
    n = reminders_set(db, cur, ot, obj, users, p.get("offsets", DEFAULT_REMINDERS), u["id"])
    return {"count": n, "reminders": reminders_of(db, cur, ot, obj["id"])}, msg(
        "Напоминания настроены (%d)" % n, "Доставка — во внутренний центр уведомлений")

@reg("reminder.list")
def h_reminder_list(db, cur, u, p):
    ot = p.get("ownerType", "meeting")
    if ot not in ("meeting", "calEvent"): raise RpcError("Неизвестный тип события")
    obj = get_req(db, cur, "meeting" if ot == "meeting" else "calEvent", p.get("ownerId"))
    guard(db, cur, u, "meetings" if ot == "meeting" else "calendar", "view", obj)
    if ot == "meeting": mguard(db, cur, u, "view", obj)
    return reminders_of(db, cur, ot, p["ownerId"]), None

@reg("reminder.remove")
def h_reminder_remove(db, cur, u, p):
    cur.execute("SELECT owner_type, owner_id FROM reminders WHERE id=%s", (p.get("id"),))
    r = cur.fetchone()
    if not r: raise RpcError("Напоминание не найдено")
    obj = get_req(db, cur, "meeting" if r["owner_type"] == "meeting" else "calEvent", r["owner_id"])
    guard(db, cur, u, "meetings" if r["owner_type"] == "meeting" else "calendar", "edit", obj)
    cur.execute("DELETE FROM reminders WHERE id=%s", (p["id"],))
    db.audit(cur, "AUDIT", "info", u["id"], "calendar", "Напоминание удалено", "Событие", r["owner_id"], {})
    return True, msg("Напоминание удалено")

@reg("notif.tick")
def h_notif_tick(db, cur, u, p):
    """Немедленный цикл планировщика (M14 «Диагностика», приёмочные испытания)."""
    guard(db, cur, u, "admin", "edit")
    n = notification_cycle_cur(db, cur)
    db.audit(cur, "TECH", "info", u["id"], "admin", "Внеочередной цикл планировщика уведомлений", "Система", "", {"delivered": n})
    return {"delivered": n}, msg("Планировщик отработал", "Доставлено уведомлений: %d" % n)

def _approvers(db, cur, module):
    """Кому адресовать уведомления о необходимости утверждения (по матрице прав)."""
    s = db.settings(cur) or {}
    perms = s.get("perms") or BASE_PERMS
    out = []
    for usr in db.users_public(cur):
        if usr["blocked"]: continue
        if "approve" in (perms.get(usr["role"], {}).get(module) or []): out.append(usr["id"])
    return out

def notification_reminders_cur(db, cur):
    """Шаг 1 цикла планировщика: напоминания событий и совещаний. Стоимость не зависит
    от числа задач (выборка напоминаний ограничена LIMIT 200)."""
    delivered = 0
    now = now_ms()
    # 1. Напоминания событий и совещаний
    cur.execute("SELECT * FROM reminders WHERE sent_at IS NULL AND fire_at<=%s ORDER BY fire_at LIMIT 200", (now,))
    for r in cur.fetchall():
        if r["owner_type"] == "meeting":
            cur.execute("SELECT id,code,title,date,mtime,status FROM meetings WHERE id=%s", (r["owner_id"],))
            m = cur.fetchone()
            if not m or m["status"] in ("Отменено", "Протокол утверждён"):
                cur.execute("UPDATE reminders SET sent_at=%s WHERE id=%s", (now, r["id"])); continue
            title = "Совещание %s %s: %s" % (_fd(m["date"]), m["mtime"] or "", m["title"])
            body = "%s · напоминание %s" % (m["code"], dict(REMINDER_OFFSETS).get(r["offset_min"], "за %d мин" % r["offset_min"]))
            type_ = "meeting.reminder"; obj = "Совещание"
        else:
            cur.execute("SELECT id,title,date,mtime FROM cal_events WHERE id=%s", (r["owner_id"],))
            e = cur.fetchone()
            if not e:
                cur.execute("UPDATE reminders SET sent_at=%s WHERE id=%s", (now, r["id"])); continue
            title = "Событие %s %s: %s" % (_fd(e["date"]), e["mtime"] or "", e["title"])
            body = "Напоминание %s" % dict(REMINDER_OFFSETS).get(r["offset_min"], "за %d мин" % r["offset_min"])
            type_ = "event.reminder"; obj = "Событие"
        got = notify(db, cur, r["user_id"], type_, title, body, obj, r["owner_id"], dedupe=r["key"])
        cur.execute("UPDATE reminders SET sent_at=%s WHERE id=%s", (now, r["id"]))
        if got:
            delivered += 1
            db.audit(cur, "BUSINESS", "info", "system", "calendar", "Доставлено напоминание",
                     obj, r["owner_id"], {"user": r["user_id"], "offset": r["offset_min"],
                                          "event": "calendar.reminder.sent"})
    return delivered

def notification_tasks_cur(db, cur, after_id=None, limit=None):
    """Шаг 2 цикла: сроки обычных задач M02 (поручения совещаний проверяются отдельным
    контуром §2.11.1). after_id/limit — курсорная страница: фоновый планировщик обходит
    задачи короткими транзакциями и не удерживает блокировку записи на всём объёме
    (ТТ-2 §9.1 — 10 000 задач). Полный обход без limit используется вызовом из M14."""
    delivered = 0
    today_s = dISO(today()); tomorrow = D(1)
    # Дедупликация перенесена в запрос: ключ уведомления суточный (type:assignee:id:дата),
    # поэтому уже доставленные за сегодня задачи не выбираются вовсе. Иначе цикл на целевом
    # объёме §9.1 выполнял 10 000 холостых INSERT ... ON CONFLICT DO NOTHING (~5 с) каждые 30 с,
    # отнимая процессор у интерактивных операций. Результат тот же, что и у ON CONFLICT.
    q = ("SELECT t.id,t.code,t.title,t.status,t.assignee,t.\"end\",t.type,t.meeting_id,t.created_at FROM tasks t "
         "WHERE t.status NOT IN ('Завершена','Отменена','Проверена') AND t.assignee IS NOT NULL "
         "AND COALESCE(t.type,'task')<>'directive' AND COALESCE(t.\"end\",'')<>'' "
         "AND NOT EXISTS (SELECT 1 FROM notifications n "
         "WHERE n.dedupe = 'task.overdue:'||t.assignee||':'||t.id||':'||%s "
         "OR n.dedupe = 'task.due:'||t.assignee||':'||t.id||':'||%s)")
    params = [today_s, today_s]
    if after_id:
        q += " AND t.id>%s"; params.append(after_id)
    q += " ORDER BY t.id"
    if limit:
        q += " LIMIT %s"; params.append(int(limit))
    cur.execute(q, params)
    rows = cur.fetchall()
    for t in rows:
        if t["end"] < today_s:
            days = diffD(today_s, t["end"])
            if notify(db, cur, t["assignee"], "task.overdue", "Просрочено: %s" % t["title"],
                      "%s · просрочка %d дн" % (t["code"], days), "Задача", t["id"]):
                delivered += 1
        elif t["end"] <= tomorrow:
            if notify(db, cur, t["assignee"], "task.due", "Срок истекает: %s" % t["title"],
                      "%s · срок %s" % (t["code"], _fd(t["end"])), "Задача", t["id"]):
                delivered += 1
    return {"delivered": delivered, "n": len(rows), "last": rows[-1]["id"] if rows else None}

def notification_rest_cur(db, cur):
    """Шаги 3–6 цикла: контроль поручений, серии совещаний, пересмотр рисков,
    очереди утверждения и очистка прочитанных уведомлений."""
    delivered = 0
    now = now_ms(); today_s = dISO(today())
    # 3. Контроль сроков поручений: шесть проверок и настраиваемый состав получателей (ТЗ §2.11.1)
    delivered += directive_control_cycle(db, cur)["delivered"]
    # 3а. Регулярные совещания: ближайшие даты серии — отдельными карточками (ТЗ §2.5)
    meeting_series_cycle(db, cur)
    # 4. Пересмотр рисков
    cur.execute("SELECT id,code,title,owner,review FROM risks WHERE status<>'Закрыт' AND review<=%s AND owner IS NOT NULL", (today_s,))
    for r in cur.fetchall():
        notify(db, cur, r["owner"], "risk.review", "Пересмотр риска: %s" % r["title"],
               "%s · срок пересмотра %s" % (r["code"], _fd(r["review"])), "Риск", r["id"])
    # 5. Очереди утверждения (ежедневная сводка, без повторов)
    cur.execute("SELECT COUNT(*) AS n FROM time_entries WHERE status='Отправлена'")
    n = cur.fetchone()["n"]
    if n:
        notify_many(db, cur, _approvers(db, cur, "time"), "time.approval",
                    "Трудозатраты ожидают утверждения: %d" % n, "Модуль M06 · Учёт трудозатрат", "Очередь", "time")
    cur.execute("SELECT COUNT(*) AS n FROM docs WHERE status='На согласовании'")
    n = cur.fetchone()["n"]
    if n:
        notify_many(db, cur, _approvers(db, cur, "docs"), "doc.approval",
                    "Документы на согласовании: %d" % n, "Модуль M09 · Документы", "Очередь", "docs")
    cur.execute("SELECT COUNT(*) AS n FROM calcs WHERE status='Выполнен'")
    n = cur.fetchone()["n"]
    if n:
        notify_many(db, cur, _approvers(db, cur, "calcs"), "calc.verify",
                    "Расчёты ожидают проверки: %d" % n, "Модуль M10 · Инженерные расчёты", "Очередь", "calcs")
    # 6. Хранение: очистка старых прочитанных уведомлений
    cur.execute("DELETE FROM notifications WHERE read_at IS NOT NULL AND ts < %s", (now - NOTIF_KEEP_DAYS * DAY * 1000,))
    return delivered

def notification_cycle_cur(db, cur):
    """Полное тело цикла планировщика на переданном курсоре — одна транзакция.
    Используется внеочередным вызовом из M14 («Диагностика», notif.tick), где весь цикл
    обязан пройти в транзакции вызывающего обработчика. Фоновый планировщик вызывает
    шаги по отдельности (notification_cycle), чтобы не держать блокировку записи."""
    delivered = notification_reminders_cur(db, cur)
    delivered += notification_tasks_cur(db, cur)["delivered"]
    delivered += notification_rest_cur(db, cur)
    return delivered

# Шаг 2 фонового цикла обходится страницами по NOTIF_CYCLE_BATCH задач: на целевом объёме
# ТТ-2 §9.1 (10 000 задач) сплошной обход удерживал глобальную блокировку записи ~5 с,
# и интерактивное сохранение карточки выходило за порог 2 с (класс save).
NOTIF_CYCLE_BATCH = int(os.environ.get("SUPIP_NOTIF_BATCH") or 100)
NOTIF_CYCLE_PAUSE = float(os.environ.get("SUPIP_NOTIF_PAUSE") or 0.05)

def notification_step(db, fn, publish=False, prior=0):
    """Один шаг фонового цикла — отдельная короткая транзакция под блокировкой записи.
    Между шагами блокировка освобождается, поэтому очередь интерактивных записей
    рассасывается, а не ждёт конца всего цикла. Ревизия публикуется один раз за цикл
    (publish=True на последнем шаге): иначе каждая страница задач сбрасывала бы кэш
    снимков и заставляла читателей пересобирать их десятки раз за цикл."""
    with db.wlock:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                got = fn(db, cur)
                own = got.get("delivered") if isinstance(got, dict) else got
                # prior — доставленное предыдущими шагами цикла: ревизию публикует последний
                # шаг, и он обязан учесть доставку всех страниц, а не только свою.
                changed = prior + own if publish else own
                # Этап 4: цикл меняет только коллекции уведомлений/напоминаний и safe-поля
                # поручений; журнал дельты сохраняем, иначе каждый цикл сбрасывал бы дельту в full.
                db._pending_safe = True
                if publish:
                    if changed: db.bump(cur)
                    db._invalidate_rows()
                conn.commit()
            return got
        except Exception:
            conn.rollback()
            raise
        finally:
            db.put(conn)

def notification_cycle(db, batch=NOTIF_CYCLE_BATCH, pause=NOTIF_CYCLE_PAUSE):
    """Один цикл планировщика: доставка напоминаний и контроль сроков (ТЗ M12 §8.4, M16 §2.11.1).
    Выполняется короткими транзакциями: напоминания → страницы задач → прочие проверки."""
    delivered = 0
    try:
        delivered += notification_step(db, notification_reminders_cur)
        after = None
        while True:
            page = notification_step(db, lambda d, c: notification_tasks_cur(d, c, after_id=after, limit=batch))
            delivered += page["delivered"]
            if page["n"] < batch or not page["last"]: break
            after = page["last"]
            time.sleep(pause)      # уступаем блокировку записи интерактивным операциям
        delivered += notification_step(db, notification_rest_cur, publish=True, prior=delivered)
    except Exception as e:
        LOG.error("Планировщик уведомлений: сбой цикла: %s\n%s", e, traceback.format_exc())
        try:
            def _fail(db_, cur_):
                db_.audit(cur_, "TECH", "error", "system", "calendar", "Ошибка планировщика уведомлений: %s" % e,
                          "Система", "", {"event": "calendar.reminder.failed"})
                return delivered      # доставленное до сбоя публикуем ревизией
            notification_step(db, _fail, publish=True)
        except Exception: pass
    if delivered: LOG.info("Планировщик уведомлений: доставлено %d", delivered)
    return delivered

def trim_memory():
    """Возврат свободных страниц ОС (glibc). Сборка снимков на целевом объёме §9.1
    выделяет мегабайтные буферы; без возврата арены allocator'а удерживают пик RSS
    и в стеснённом по памяти контуре процесс становится целью OOM-killer."""
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6")
        if hasattr(libc, "malloc_trim"): libc.malloc_trim(0)
    except Exception:
        pass

def sched_period(default=30):
    """Интервал фонового цикла, с. Стенд испытаний ставит редкий цикл: параллельные циклы
    планировщика считали ревизии и доставленные уведомления одновременно с наборами, и
    проверки «ревизия опубликована один раз за цикл» плавали."""
    try:
        v = int(os.environ.get("SUPIP_SCHED_PERIOD", default))
    except ValueError:
        return default
    return v if v >= 5 else default


def notification_worker(db, period=30):
    """Фоновый планировщик уведомлений и календарных триггеров правил (M00–M15)."""
    LOG.info("Планировщик уведомлений запущен (интервал %d с)", period)
    cycle = 0
    while True:
        try: notification_cycle(db)
        except Exception as e: LOG.error("Планировщик: необработанная ошибка: %s", e)
        cycle += 1
        if RULES_TICK is not None and cycle % 10 == 0:
            try: RULES_TICK(db)
            except Exception as e: LOG.error("Правила автоматизации: ошибка календарных триггеров: %s", e)
        trim_memory()
        time.sleep(period)

# ---------------- Диспетчер RPC ----------------
# Этап 3 (BUG-009): чтения не берут глобальную блокировку записи и не увеличивают ревизию.
# Список явный: обработчик считается чтением, только если он не меняет данные и не пишет аудит.
READ_ACTIONS = {
    "gantt.impact", "gantt.critical", "admin.role.list", "meeting.rights.get", "meeting.series.list", "directive.list", "directive.card",
    "directive.control", "directive.escalation.get", "directive.reportKinds", "admin.meetperm.get",
    "admin.logs", "template.list", "template.get", "template.preview", "meeting.protocol.draft.get",
    "meeting.protocol.preview", "meeting.materials.list", "meeting.run.state", "meeting.decisions.list",
    "meeting.decisions.get", "meeting.decisions.check", "notif.list", "reminder.list", "audit.catalog",
}
# Этап 4: операции, после которых можно ответить дельтой без полного снимка.
# Они меняют содержимое уже видимой сущности или служебные коллекции, но не область доступа,
# состав команды, исполнителя, привязки совещаний и не структуру дерева задач.
DELTA_SAFE_ACTIONS = {
    "task.comment", "task.progress", "task.status",
    "directive.comment", "directive.worklog", "directive.plan", "directive.result",
    "directive.take", "directive.submit", "directive.review", "directive.close",
    "directive.cancel", "directive.pause", "directive.resume", "directive.obstacle",
    "directive.reschedule.request", "directive.reschedule.decide", "directive.extend",
    "directive.escalate", "directive.report", "resource.update", "builder.set", "builder.preset",
    "notif.prefs", "admin.sys", "client.log",
    # Отчёт по поручениям ничего не меняет, кроме собственного снимка (save=true) и записи
    # журнала M15. Раньше он поднимал ревизию и возвращал полный снимок ~5 МБ на каждый вызов:
    # на целевом объёме §9.1 десять вызовов отчёта съедали весь бюджет задержек профиля.
    "directive.report",
}
# Операции, которые меняют только журнал M15: их ревизия не считается изменением содержимого,
# поэтому кэш коллекций дельты (каталог, права, настройки, панели) остаётся годным у всех сессий.
JOURNAL_ONLY_ACTIONS = {"directive.report"}
# Операции, которые не меняют исходные данные стоимости (часы, прогресс, ставки):
# обсуждение задачи. Стоимость M11 пересчитывается на ревизию содержимого — если
# комментарий её не двигает, десять сессий §9.1 не платят 0,17 с за каждое сообщение.
COST_NEUTRAL_ACTIONS = {"task.comment"}

# Префикс операции → сущность для оптимистичной блокировки (expectedRevision).
REV_KIND = {"project": "project", "task": "task", "risk": "risk", "time": "time", "meeting": "meeting",
            "doc": "doc", "calc": "calc", "template": "template", "calendar": "calEvent", "report": "report",
            "directive": "task", "kanban": "task", "gantt": "task"}

SECRET_KEY_RE = re.compile(r"(password|passwd|pass_hash|pass_salt|token|secret|dsn|cookie|authorization)", re.I)
def mask_secrets(v):
    """Маскирование секретов в полезной нагрузке аудита (ТТ-2 §15: журналы без секретов)."""
    if isinstance(v, dict):
        return {k: ("***" if SECRET_KEY_RE.search(str(k)) else mask_secrets(x)) for k, x in v.items()}
    if isinstance(v, list): return [mask_secrets(x) for x in v]
    if isinstance(v, str): return re.sub(r"(password=)\S+", r"\1***", v)
    return v

def _state_snapshot(db, user):
    conn = db.get()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            st = db.state_json(cur, user)
        conn.commit()
        return st
    finally:
        db.put(conn)

def _audit_short(db, cat, level, user_id, module, action, obj="", obj_id="", details=None):
    """Короткая запись аудита отдельным соединением (отказы/ошибки на пути чтения)."""
    with db.wlock:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                db.audit(cur, cat, level, user_id, module, action, obj, obj_id, details)
                conn.commit()
        finally:
            db.put(conn)

def check_revision(db, cur, action, payload):
    """Оптимистичная блокировка: если клиент прислал expectedRevision и запись уже изменена
    другим пользователем — отказ 409 CONFLICT до применения изменений (этап 3)."""
    exp = payload.get("expectedRevision")
    if exp is None: return
    kind = REV_KIND.get(action.split(".")[0])
    id_ = payload.get("id")
    if not kind or not id_: return
    exp = api_int(payload, "expectedRevision", lo=1, label="Ожидаемая ревизия")
    obj = db.get_ent(cur, kind, id_)
    if obj is None: return
    cur_rev = obj.get("revision") or 1
    if cur_rev != exp:
        raise RpcError("Запись уже изменена другим пользователем (ревизия %d вместо %d). Данные обновлены — повторите действие."
                       % (cur_rev, exp), "409 · Конфликт версий", 409, "CONFLICT")

def dispatch(db, user, action, payload):
    _t0 = time.time()
    ctx = payload.get("auditContext") if isinstance(payload, dict) else None
    ctx = ctx if isinstance(ctx, dict) else {}
    cid = str(ctx.get("correlationId") or ctx.get("requestId") or secrets.token_hex(12))[:100]
    ctx_token = audit_context(correlationId=cid, requestId=str(ctx.get("requestId") or cid)[:100],
                              sessionId=str(ctx.get("sessionId") or "")[:100])
    try:
        return _dispatch_inner(db, user, action, payload, cid)
    finally:
        audit_context_reset(ctx_token)
        _dt = time.time() - _t0
        if _dt >= SLOW_LOG_S:
            LOG.warning("Медленная операция: %s · %s · %.2f с", action, user.get("login"), _dt)

def _dispatch_inner(db, user, action, payload, correlation_id):
    delta_req = isinstance(payload, dict) and payload.pop("_delta", False)
    client_rev = payload.pop("_rev", None) if isinstance(payload, dict) else None
    payload = validate_rpc_payload(action, payload)
    h = HANDLERS.get(action)
    if not h:
        LOG.warning("RPC %s: неизвестная операция (пользователь %s)", action, user.get("login"))
        raise RpcError("Неизвестная операция: %s" % action, "Неизвестная операция", 404, "UNKNOWN_ACTION")
    t0 = time.time()
    if action in READ_ACTIONS:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                try:
                    result, m = h(db, cur, user, payload)
                    conn.commit()
                    LOG.info("RPC %s · %s · OK (чтение) · %.0f мс", action, user.get("login"), (time.time() - t0) * 1000)
                    # Чтение не меняет данные: полный снимок (~5 МБ на целевом объёме §9.1)
                    # не передаётся — клиент обновляет состояние поллингом /api/state?rev.
                    return {"ok": True, "result": result, "msg": m}
                except PermError as e:
                    conn.rollback()
                    LOG.warning("RPC %s · %s · ОТКАЗ ПРАВ (%s/%s)", action, user.get("login"), e.mod, e.op)
                    _audit_short(db, "SECURITY", "warning", user["id"], e.mod, "Отказано в операции (недостаточно прав)",
                                 "Операция", action, {"op": e.op, "role": user["role"], "action": action})
                    return {"ok": False, "error": {"code": e.code, "title": e.title, "message": str(e)},
                            "state": _state_snapshot(db, user), "status": 403}
                except RpcError as e:
                    conn.rollback()
                    LOG.warning("RPC %s · %s · ошибка %s: %s", action, user.get("login"), e.code, e)
                    return {"ok": False, "error": {"code": e.code, "title": e.title, "message": str(e)},
                            "state": _state_snapshot(db, user), "status": e.status}
                except Exception as e:
                    conn.rollback()
                    LOG.error("RPC %s · %s · ВНУТРЕННЯЯ ОШИБКА: %s\n%s", action, user.get("login"), e, traceback.format_exc())
                    _audit_short(db, "TECH", "error", user["id"], "dash", "Ошибка операции %s: %s" % (action, e), "Операция", action, {})
                    return {"ok": False, "error": {"code": "INTERNAL", "title": "Внутренняя ошибка",
                            "message": "Внутренняя ошибка сервера. Обратитесь к администратору."},
                            "state": _state_snapshot(db, user), "status": 500}
        finally:
            db.put(conn)
    # Запись: под глобальной блокировкой выполняется только сама мутация и фиксация транзакции.
    # Сборка снимка состояния (на целевом объёме §9.1 — ~5 МБ) вынесена из-под блокировки:
    # иначе сериализация ответа выстраивала всех пишущих пользователей в одну очередь.
    conn = db.get()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            try:
                rev_before = db.rev(cur)
                t_enter = time.time()
                with db.wlock:
                    t_locked = time.time()
                    check_revision(db, cur, action, payload)
                    db.begin_write(action)
                    result, m = h(db, cur, user, payload or {})
                    db.bump(cur)
                    conn.commit()
                t_done = time.time()
                db.patch_rows_cache(cur, db.rev(cur), action)
                t_patch = time.time()
                LOG.info("RPC %s · %s · OK · %.0f мс", action, user.get("login"), (time.time() - t0) * 1000)
                if delta_req:
                    try: known = int(client_rev) if client_rev is not None else rev_before
                    except (TypeError, ValueError): known = rev_before
                    delta = db.delta_since(cur, user, known)
                    if _PHASE_LOG_S and time.time() - t0 >= _PHASE_LOG_S:
                        _p = getattr(db, "_last_parts", None) or ()
                        LOG.warning("Фазы %s · ждали блокировку %.2f · мутация %.2f · патч %.2f · дельта %.2f · %s",
                                    action, t_locked - t_enter, t_done - t_locked, t_patch - t_done,
                                    time.time() - t_patch, _p)
                    if delta is not None and not delta.get("same"):
                        return {"ok": True, "result": result, "msg": m, "rev": delta["rev"], "delta": delta}
                return {"ok": True, "result": result, "msg": m, "rev": db.rev(cur), "state": db.state_json(cur, user)}
            except PermError as e:
                LOG.warning("RPC %s · %s · ОТКАЗ ПРАВ (%s/%s)", action, user.get("login"), e.mod, e.op)
                with db.wlock:
                    conn.rollback()
                    db.audit(cur, "SECURITY", "warning", user["id"], e.mod, "Отказано в операции (недостаточно прав)",
                             "Операция", action, {"op": e.op, "role": user["role"], "action": action})
                    conn.commit()
                return {"ok": False, "error": {"code": e.code, "title": e.title, "message": str(e)},
                        "state": db.state_json(cur, user), "status": 403}
            except RpcError as e:
                LOG.warning("RPC %s · %s · ошибка %s: %s", action, user.get("login"), e.code, e)
                with db.wlock:
                    conn.rollback()
                return {"ok": False, "error": {"code": e.code, "title": e.title, "message": str(e)},
                        "state": db.state_json(cur, user), "status": e.status}
            except Exception as e:
                LOG.error("RPC %s · %s · ВНУТРЕННЯЯ ОШИБКА: %s\n%s", action, user.get("login"), e, traceback.format_exc())
                with db.wlock:
                    conn.rollback()
                    db.audit(cur, "TECH", "error", user["id"], "dash", "Ошибка операции %s: %s" % (action, e), "Операция", action, {})
                    conn.commit()
                return {"ok": False, "error": {"code": "INTERNAL", "title": "Внутренняя ошибка",
                        "message": "Внутренняя ошибка сервера. Обратитесь к администратору."},
                        "state": db.state_json(cur, user), "status": 500}
    finally:
        db.put(conn)

# ---------------- Сессии и аутентификация ----------------
DATA_DIR = os.path.join(BASE_DIR, "data")
FILES_DIR = os.path.join(DATA_DIR, "files")

# L-10: JSON-комплект собирается в памяти (файлы кодируются base64), поэтому на целевом
# объёме файлов он неприменим: для больших хранилищ есть ZIP-комплект, который пишется
# потоком. Предел настраивается на стенде (SUPIP_BACKUP_JSON_LIMIT_MB).
BACKUP_JSON_LIMIT_MB = int(os.environ.get("SUPIP_BACKUP_JSON_LIMIT_MB", "512"))


def backup_json_allowed(files_bytes):
    """Допустим ли JSON-комплект при таком объёме файлов (L-10): предел в мегабайтах."""
    return int(files_bytes) <= BACKUP_JSON_LIMIT_MB * 1024 * 1024
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
# Служебная учётная запись для операций обслуживания (копия, откат) вне сеанса пользователя.
SYSTEM_USER = {"id": "system", "login": "system", "name": "Служба обслуживания", "role": "admin"}
COOKIE = "supip_sid"
TLS_ON = False
RUN_PROFILE = "production"

# ---------------- Замок автономности (ТТ-2 §8, критерий AT-08) ----------------
# В изолированном контуре сервер не имеет права обращаться наружу. Замок не доказывает
# автономность «на слово»: он ставится на исходящие соединения и считает попытки,
# а показатель виден в /api/health — по нему испытание и проверяет контур.
NET_GUARD = os.environ.get("SUPIP_NET_GUARD", "") == "1"
NET_ATTEMPTS = []
NET_ALLOW = ("127.", "::1", "localhost", "0.0.0.0")


def net_guard_install():
    """Запрет исходящих соединений вне контура; попытки учитываются, а не теряются."""
    if not NET_GUARD:
        return 0
    orig_connect = socket.socket.connect
    orig_connect_ex = socket.socket.connect_ex

    def allowed(address):
        try:
            host = address[0]
        except Exception:
            return True          # путь/абстрактный адрес — не сетевой выход
        if not isinstance(host, str):
            return True
        return host.startswith(NET_ALLOW)

    def connect(self, address):
        if not allowed(address):
            NET_ATTEMPTS.append(str(address))
            raise OSError("исходящее соединение вне контура запрещено (AT-08): %s" % (address,))
        return orig_connect(self, address)

    def connect_ex(self, address):
        if not allowed(address):
            NET_ATTEMPTS.append(str(address))
            return 1             # ошибка соединения без исключения — как у недоступного узла
        return orig_connect_ex(self, address)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    return 1


def net_guard_report():
    return {"enabled": NET_GUARD, "attempts": len(NET_ATTEMPTS),
            "last": NET_ATTEMPTS[-1] if NET_ATTEMPTS else ""}

# ---------------- Файловые журналы (ТЗ §15: контроль, разбор ошибок и противоречий) ----------------
# Журнал не зависит от БД: он пишется и тогда, когда PostgreSQL недоступен, — поэтому причины
# сбоя установки/запуска видны даже при отказе СУБД. Файлы: supip.log (работа), setup.log
# (мастер установки), installer.log (журнал NSIS-установщика, копируется им же).
LOG_DIR = os.path.join(DATA_DIR, "logs")
LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_KEEP = 5
LOG = logging.getLogger("supip")
SETUP_LOG = logging.getLogger("supip.setup")
LOG_STATE = {"ready": False, "dir": LOG_DIR, "level": "INFO"}
LOG_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}\.log(\.[0-9]{1,2})?$")

def log_init(level=None, log_dir=None, max_mb=None, keep=None):
    """Инициализация файловых журналов с ротацией. Вызывается при любом режиме запуска."""
    global LOG_DIR
    LOG_DIR = os.path.abspath(log_dir or LOG_DIR)
    level = (level or LOG_STATE["level"] or "INFO").upper()
    if level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"): level = "INFO"
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
    except Exception as e:
        sys.stderr.write("Не удалось создать каталог журналов %s: %s\n" % (LOG_DIR, e))
        return None
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    for logger, fname in ((LOG, "supip.log"), (SETUP_LOG, "setup.log")):
        for h in list(logger.handlers):
            logger.removeHandler(h); h.close()
        logger.setLevel(level); logger.propagate = False
        try:
            fh = logging.handlers.RotatingFileHandler(os.path.join(LOG_DIR, fname),
                                                      maxBytes=int((max_mb or LOG_MAX_BYTES / 1048576) * 1048576),
                                                      backupCount=int(keep or LOG_KEEP), encoding="utf-8")
            fh.setFormatter(fmt); logger.addHandler(fh)
        except Exception as e:
            sys.stderr.write("Не удалось открыть журнал %s: %s\n" % (fname, e))
        ch = logging.StreamHandler(sys.stderr)      # в консоль — только предупреждения и ошибки
        ch.setLevel(logging.WARNING); ch.setFormatter(fmt); logger.addHandler(ch)
    LOG_STATE.update(ready=True, dir=LOG_DIR, level=level)
    return os.path.join(LOG_DIR, "supip.log")

def log_mask(dsn):
    """Пароли в журнал не пишутся."""
    return re.sub(r"(password=)\S+", r"\1***", dsn or "")

def log_files():
    """Список доступных журналов (только каталог журналов, без обхода путей)."""
    out = []
    try:
        for n in sorted(os.listdir(LOG_DIR)):
            if not LOG_NAME_RE.match(n): continue
            p = os.path.join(LOG_DIR, n)
            if not os.path.isfile(p): continue
            st = os.stat(p)
            out.append({"name": n, "size": st.st_size, "mtime": int(st.st_mtime * 1000)})
    except Exception:
        pass
    return out

def decode_log_bytes(data):
    """Журналы разных источников: UTF-16LE с BOM (установщик Windows), UTF-8 (сервер),
       ANSI cp1251/cp866 (журналы прежних версий). Без этого M14 показывал «кракозябры»."""
    if data[:2] == b"\xff\xfe": return data[2:].decode("utf-16-le", "replace")
    if data[:2] == b"\xfe\xff": return data[2:].decode("utf-16-be", "replace")
    if data[:3] == b"\xef\xbb\xbf": return data[3:].decode("utf-8", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for enc in ("cp1251", "cp866"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")

def log_charset(head):
    """Кодировка для выгрузки журнала по HTTP (иначе браузер читает UTF-16 как UTF-8)."""
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"): return "utf-16"
    return "utf-8"

def log_tail(name, lines=300):
    """Последние строки журнала (защита от обхода каталога и от чтения произвольных файлов)."""
    if not LOG_NAME_RE.match(name or ""): raise RpcError("Недопустимое имя журнала", "Журналы", 400, "BAD_LOG_NAME")
    p = os.path.join(LOG_DIR, name)
    if not os.path.isfile(p): raise RpcError("Журнал не найден: %s" % name, "Журналы", 404, "NO_LOG")
    n = max(1, min(int(lines or 300), 5000))
    with open(p, "rb") as f:
        head = f.read(2)
        f.seek(0, os.SEEK_END); size = f.tell()
        block = min(size, 512 * 1024)
        start = size - block
        utf16 = head in (b"\xff\xfe", b"\xfe\xff")
        if utf16 and start % 2: start += 1        # не разрывать кодовую единицу UTF-16
        if start <= 2: start = 0
        f.seek(start)
        data = f.read()
        if start > 0 and utf16: data = head + data
        if start > 0 and not utf16:
            # хвост большого журнала начинается с середины строки: обрезаем до первой полной
            # строки ДО распознавания кодировки — иначе разрезанный символ UTF-8 приводил
            # к ложному определению cp1251/cp866 и «кракозябрам» во всём хвосте
            nl = data.find(b"\n")
            if nl >= 0: data = data[nl + 1:]
    text = decode_log_bytes(data)
    rows = text.splitlines()
    if start > 0 and utf16 and rows: rows = rows[1:]   # первая строка блока может быть неполной
    return rows[-n:]

class ReportList(list):
    """Отчёт мастера установки: каждая строка сразу пишется в setup.log."""
    def append(self, s):
        super().append(s)
        SETUP_LOG.info("%s", s)

def session_user(db, token):
    """Возвращает публичную запись пользователя по токену сессии; продлевает idle-таймер."""
    if not token: return None
    conn = db.get()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT s.user_id, s.last_seen, u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=%s", (token,))
            r = cur.fetchone()
            if not r: conn.commit(); return None
            idle_min = (db.settings(cur) or {}).get("sessionMin", 60)
            if now_ms() - r["last_seen"] > idle_min * 60_000 or r["blocked"]:
                cur.execute("DELETE FROM sessions WHERE token=%s", (token,)); conn.commit(); return None
            cur.execute("UPDATE sessions SET last_seen=%s WHERE token=%s", (now_ms(), token)); conn.commit()
            u = {k: r[k] for k in ("id","login","name","role","custom_role","position","capacity","color","blocked","absences")}
            crs = custom_roles_of(db, cur)
            u["roleName"] = crs[u["custom_role"]]["name"] if u.get("custom_role") in crs else ROLES.get(u["role"], u["role"])
            return u
    finally:
        db.put(conn)

def do_login(db, login, password, ip):
    cid = secrets.token_hex(12)
    tok = audit_context(correlationId=cid, requestId=cid)
    try:
        return _login_inner(db, login, password, ip)
    finally:
        audit_context_reset(tok)

def _login_inner(db, login, password, ip):
    if login is not None and not isinstance(login, str): raise RpcError("Логин должен быть строкой", "Запрос", 400, "BAD_LOGIN")
    if password is not None and not isinstance(password, str): raise RpcError("Пароль должен быть строкой", "Запрос", 400, "BAD_PASSWORD")
    login = (login or "").strip().lower(); password = password or ""
    with db.wlock:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM users WHERE login=%s", (login,))
                u = cur.fetchone()
                if not u:
                    db.audit(cur, "SECURITY", "warning", "system", "admin", "Неуспешный вход: неизвестный логин", "Сессия", "", {"login": login, "ip": ip})
                    conn.commit()
                    LOG.warning("ВХОД отклонён: неизвестный логин '%s' с %s", login, ip)
                    raise RpcError("Неверный логин или пароль", "Вход отклонён", 401, "BAD_CREDENTIALS")
                if u["blocked"]:
                    db.audit(cur, "SECURITY", "warning", u["id"], "admin", "Вход отклонён: учётная запись заблокирована", "Сессия", u["id"], {"ip": ip})
                    conn.commit(); raise RpcError("Учётная запись заблокирована администратором", "Вход отклонён", 403, "BLOCKED")
                if u["lock_until"] > now_ms():
                    secs = math.ceil((u["lock_until"] - now_ms()) / 1000)
                    conn.commit(); raise RpcError("Слишком много неудачных попыток. Повторите через %d с." % secs, "Временная блокировка", 429, "LOCKED")
                if not pass_verify(password, u["pass_salt"], u["pass_hash"]):
                    failed = u["failed"] + 1; lock = 0
                    if failed >= 3: lock = now_ms() + 60_000; failed = 0
                    cur.execute("UPDATE users SET failed=%s, lock_until=%s WHERE id=%s", (failed, lock, u["id"]))
                    db.audit(cur, "SECURITY", "warning", u["id"], "admin",
                             "Неуспешный вход: неверный пароль" + (" · блокировка 60 с" if lock else ""), "Сессия", u["id"], {"ip": ip, "attempt": failed or 3})
                    conn.commit()
                    LOG.warning("ВХОД отклонён: неверный пароль '%s' с %s%s", login, ip, " · блокировка 60 с" if lock else "")
                    raise RpcError("Неверный логин или пароль" + (" · вход заблокирован на 60 с" if lock else " · осталось попыток: %d" % (3 - failed)),
                                   "Вход отклонён", 401, "BAD_CREDENTIALS")
                s = db.settings(cur) or {}
                idle = s.get("sessionMin", 60) * 60_000
                cur.execute("DELETE FROM sessions WHERE last_seen < %s", (now_ms() - idle,))
                cur.execute("SELECT DISTINCT user_id FROM sessions")
                active = {r["user_id"] for r in cur.fetchall()}
                if u["id"] not in active and len(active) >= MAX_USERS_ONLINE:
                    conn.commit(); raise RpcError("Достигнут лимит %d одновременных пользователей (ТЗ §2). Попробуйте позже." % MAX_USERS_ONLINE,
                                                  "Лимит сессий", 429, "SESSION_LIMIT")
                token = secrets.token_hex(24)
                cur.execute("INSERT INTO sessions(token,user_id,created,last_seen) VALUES(%s,%s,%s,%s)", (token, u["id"], now_ms(), now_ms()))
                cur.execute("UPDATE users SET failed=0, lock_until=0 WHERE id=%s", (u["id"],))
                db.audit(cur, "SECURITY", "info", u["id"], "admin", "Вход в систему", "Сессия", u["id"], {"ip": ip, "role": u["role"]})
                LOG.info("ВХОД: %s (%s) с %s", u["login"], u["role"], ip)
                db.bump(cur); conn.commit()
                state = db.state_json(cur, u)
                return token, state
        finally:
            db.put(conn)

def do_logout(db, token, user):
    if not token: return
    with db.wlock:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("DELETE FROM sessions WHERE token=%s", (token,))
                if user: db.audit(cur, "SECURITY", "info", user["id"], "admin", "Выход из системы", "Сессия", user["id"], {})
                db.bump(cur); conn.commit()
        finally:
            db.put(conn)

# ---------------- Файлы документов (M09) ----------------
def file_path(doc_id, v):
    safe = re.sub(r"[^A-Za-z0-9_\-]", "", doc_id)
    return os.path.join(FILES_DIR, "%s_v%d.bin" % (safe, int(v)))

def _fsync_dir(path):
    try:
        fd = os.open(path, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    except OSError:
        pass

def atomic_publish_file(path, body, commit):
    """Атомарная публикация файла версии (BUG-007).

    Полный файл пишется во временный объект и fsync; только затем os.replace публикует его.
    Метаданные БД фиксируются тем же commit. При сбое commit или публикации прежний файл
    восстанавливается, новый не остаётся опубликованным. Прерывание записи не повреждает
    уже опубликованную версию.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp-" + secrets.token_hex(6)
    old = path + ".old-" + secrets.token_hex(6)
    had_old = os.path.isfile(path)
    published = False
    try:
        with open(tmp, "wb") as f:
            f.write(body); f.flush(); os.fsync(f.fileno())
        if had_old:
            os.replace(path, old)
        os.replace(tmp, path)
        _fsync_dir(os.path.dirname(path))
        published = True
        commit()
        if had_old and os.path.isfile(old): os.remove(old)
        _fsync_dir(os.path.dirname(path))
    except Exception:
        try:
            if published:
                if had_old and os.path.isfile(old): os.replace(old, path)
                elif os.path.isfile(path): os.remove(path)
                _fsync_dir(os.path.dirname(path))
        finally:
            if os.path.isfile(tmp): os.remove(tmp)
        raise
    finally:
        if os.path.isfile(tmp):
            try: os.remove(tmp)
            except OSError: pass

def store_file(db, user, doc_id, v, name, body):
    with db.wlock:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                d = db.get_ent(cur, "doc", doc_id)
                if not d: raise RpcError("Документ не найден", "Файл", 404, "NOT_FOUND")
                guard(db, cur, user, "docs", "edit", d)
                if not any(x["v"] == v for x in d["versions"]): raise RpcError("Версия документа не найдена", "Файл", 404, "NOT_FOUND")
                if len(body) > MAX_FILE: raise RpcError("Файл больше 25 МБ", "Файл", 413, "FILE_TOO_BIG")
                if not body: raise RpcError("Пустой файл не загружается")
                sha = hashlib.sha256(body).hexdigest()
                db.invalidate_state_cache()
                cur.execute("UPDATE doc_versions SET stored=TRUE, size=%s, file_name=%s, sha256=%s WHERE doc_id=%s AND v=%s",
                            (len(body), (name or "file.bin")[:200], sha, doc_id, v))
                db.audit(cur, "BUSINESS", "info", user["id"], "docs", "Загружен файл версии документа", "Документ", doc_id,
                         {"code": d["code"], "v": v, "name": name, "size": len(body), "sha256": sha})
                db.bump(cur)
                atomic_publish_file(file_path(doc_id, v), body, conn.commit)
                return db.state_json(cur, user)
        except Exception:
            conn.rollback(); raise
        finally:
            db.put(conn)

def read_file_bytes(db, cur, user, doc_id, v, fmt=None):
    d = db.get_ent(cur, "doc", doc_id)
    if not d: raise RpcError("Документ не найден", "Файл", 404, "NOT_FOUND")
    guard(db, cur, user, "docs", "view", d)
    ver = next((x for x in d["versions"] if x["v"] == v), None)
    if not ver: raise RpcError("Версия не найдена", "Файл", 404, "NOT_FOUND")
    p = file_path(doc_id, v)
    if ver["stored"]:
        if not os.path.isfile(p):
            raise RpcError("Файл версии отсутствует в хранилище", "Файл", 404, "FILE_MISSING")
        with open(p, "rb") as f: data = f.read()
        sha = ver.get("sha256") or ""
        if sha and hashlib.sha256(data).hexdigest() != sha:
            raise RpcError("Файл версии повреждён: контрольная сумма не совпадает", "Файл", 409, "FILE_CORRUPT")
        if fmt and fmt in ("docx", "pdf", "xlsx", "html"):
            alt = p + "." + fmt
            if os.path.isfile(alt):
                with open(alt, "rb") as f:
                    return f.read(), re.sub(r"\.[A-Za-z0-9]+$", "", ver["name"]) + "." + fmt, False
        return data, ver["name"], False
    demo = ("%s · демонстрационный файл\n\nДокумент: %s — %s\nВерсия: %d от %s\nСтатус: %s\n\n"
            "Это эталонный демо-файл из начального набора данных.\nРеальные файлы загружаются через карточку документа (M09) "
            "и хранятся на сервере в каталоге data/files.\n" % (APP_NAME, d["code"], d["title"], v,
            datetime.datetime.fromtimestamp(ver["ts"]/1000).strftime("%d.%m.%Y %H:%M"), d["status"])).encode("utf-8")
    return demo, re.sub(r"\.[A-Za-z0-9]+$", "", ver["name"]) + "_demo.txt", True

# ---------------- Резервное копирование (M14) ----------------
BACKUP_TABLES = ["dashboards","metrics","users","projects","meetings","risks","tasks","docs","doc_versions","calcs","time_entries","cal_events","reports","events","settings",
                 "notifications","reminders","meeting_tasks","templates","audit_archives"] + DEEP_TABLES
# копии прежних версий (13 таблиц) восстанавливаются: новые таблицы считаются пустыми
BACKUP_REQUIRED = ["users","projects","meetings","risks","tasks","docs","doc_versions","calcs","time_entries","cal_events","reports","events","settings"]

def _backup_config():
    """Конфигурация для комплекта без секретов (BUG-005): DSN маскируется, ключи TLS не копируются."""
    cfg = load_config()
    return {"host": cfg.get("host", ""), "port": cfg.get("port", ""), "profile": cfg.get("profile", "production"),
            "seed": cfg.get("seed", "0"), "dsn": log_mask(cfg.get("dsn", "")),
            "log_level": cfg.get("log_level", "INFO"), "log_max_mb": cfg.get("log_max_mb", "10"),
            "log_keep": cfg.get("log_keep", "5")}

def _sha_bytes(b): return hashlib.sha256(b).hexdigest()

def _sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""): h.update(chunk)
    return h.hexdigest()

def _stored_file_base(cur):
    """Базовые имена файлов, на которые ссылается БД.

    Два владельца файлов хранилища: опубликованные версии документов (doc_versions.stored)
    и загруженные файлы материалов совещаний (meetings.materials[].stored, MTG-07 §10.3).
    Оба учитываются: иначе файл материала считался осиротевшим, выпадал из резервной копии
    и удалялся очисткой — после восстановления материал отдавал 404.
    """
    def _base(ident, v):
        return "%s_v%d.bin" % (re.sub(r"[^A-Za-z0-9_\-]", "", str(ident)), int(v))
    cur.execute("SELECT doc_id, v FROM doc_versions WHERE stored")
    out = {_base(r["doc_id"], r["v"]) for r in cur.fetchall()}
    cur.execute("SELECT materials FROM meetings")
    for r in cur.fetchall():
        for x in (r["materials"] or []):
            if isinstance(x, dict) and x.get("stored") and x.get("id"):
                out.add(_base(x["id"], x.get("v", 1)))
    return out

def _backup_files(cur=None):
    """Опубликованные файлы хранилища (документы, материалы, производные форматы).

    Если передан курсор, включаются только файлы, на которые ссылается БД: осиротевшие
    файлы (после удаления документов или сброса демо-набора) в комплект не входят —
    иначе копия раздувается мусором и не проходит по памяти на целевом стенде.
    """
    out = []
    if not os.path.isdir(FILES_DIR): return out
    base = _stored_file_base(cur) if cur is not None else None
    for root, _dirs, names in os.walk(FILES_DIR):
        for n in sorted(names):
            full = os.path.join(root, n)
            if not os.path.isfile(full) or ".tmp-" in n or ".old-" in n: continue
            rel = os.path.relpath(full, FILES_DIR).replace(os.sep, "/")
            # Служебные файлы хранилища (контрольная точка цепочки журнала) входят в комплект всегда.
            service = n.startswith(".") and n != ".probe"
            if base is not None and not service and rel.split(".bin", 1)[0] + ".bin" not in base: continue
            out.append({"name": rel, "size": os.path.getsize(full), "sha256": _sha_file(full), "path": full})
    return sorted(out, key=lambda x: x["name"])

def _backup_tables(cur):
    tables = {}
    for t in BACKUP_TABLES:
        cur.execute("SELECT * FROM " + t)
        tables[t] = [dict(r) for r in cur.fetchall()]
    return tables

def purge_orphan_files(db, cur):
    """Удаляет файлы хранилища, на которые не ссылается ни одна опубликованная версия.

    Вызывается при сбросе демо-набора и обслуживании хранилища: без этого файлы
    удалённых документов накапливаются и попадают в резервную копию.
    """
    if not os.path.isdir(FILES_DIR): return 0
    base = _stored_file_base(cur)
    removed = 0
    for root, _dirs, names in os.walk(FILES_DIR):
        for n in names:
            if ".tmp-" in n or ".old-" in n or n.startswith("."): continue
            rel = os.path.relpath(os.path.join(root, n), FILES_DIR).replace(os.sep, "/")
            if rel.split(".bin", 1)[0] + ".bin" in base: continue
            try:
                os.remove(os.path.join(root, n)); removed += 1
            except OSError:
                pass
    if removed:
        LOG.warning("Хранилище файлов: удалено %d осиротевших файлов (нет ссылок в БД)", removed)
    return removed

def make_backup(db, user):
    """JSON-комплект (совместимость API/тестов): БД + файлы + конфигурация + manifest SHA-256."""
    with db.wlock:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                guard(db, cur, user, "admin", "export")
                tables = _backup_tables(cur)
                cfg = _backup_config()
                files = _backup_files(cur)
                total_files = sum(f["size"] for f in files)
                if not backup_json_allowed(total_files):
                    raise RpcError("Копия JSON ограничена %d МБ: файлов %d на %.1f МБ. "
                                   "Используйте ZIP-комплект (/api/backup?format=zip): он пишется потоком "
                                   "и пригоден для целевого объёма хранилища."
                                   % (BACKUP_JSON_LIMIT_MB, len(files), total_files / 1048576.0),
                                   "Резервирование", 413, "BACKUP_TOO_LARGE")
                tables_raw = json.dumps(tables, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
                cfg_raw = json.dumps(cfg, ensure_ascii=False, sort_keys=True).encode("utf-8")
                manifest = {"format": "supip-backup", "version": 1, "app": APP_NAME, "appVersion": VERSION,
                            "schema": SCHEMA_VERSION, "tables": _sha_bytes(tables_raw), "config": _sha_bytes(cfg_raw),
                            "files": {f["name"]: {"size": f["size"], "sha256": f["sha256"]} for f in files}}
                data = {"app": APP_NAME, "version": VERSION, "ts": now_ms(), "rev": db.rev(cur),
                        "schema": SCHEMA_VERSION, "tables": tables, "config": cfg,
                        "files": [{"name": f["name"], "size": f["size"], "sha256": f["sha256"],
                                   "data": base64.b64encode(open(f["path"], "rb").read()).decode("ascii")} for f in files],
                        "manifest": manifest}
                LOG.info("Резервная копия создана пользователем %s (%d таблиц, %d файлов)", user.get("login"), len(BACKUP_TABLES), len(files))
                db.audit(cur, "TECH", "info", user["id"], "admin", "Создана резервная копия комплекта (JSON)", "БД", "",
                         {"rows": {t: len(tables[t]) for t in BACKUP_TABLES}, "files": len(files)})
                db.bump(cur); conn.commit()
                return data
        finally:
            db.put(conn)

def make_backup_zip(db, user, path):
    """Потоковый ZIP-комплект для CLI/UI/больших хранилищ: tables.json, config.json, manifest.json, files/."""
    with db.wlock:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                guard(db, cur, user, "admin", "export")
                tables = _backup_tables(cur)
                cfg = _backup_config()
                files = _backup_files(cur)
                tables_raw = json.dumps(tables, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
                cfg_raw = json.dumps(cfg, ensure_ascii=False, sort_keys=True).encode("utf-8")
                manifest = {"format": "supip-backup-zip", "version": 1, "app": APP_NAME, "appVersion": VERSION,
                            "schema": SCHEMA_VERSION, "ts": now_ms(), "rev": db.rev(cur),
                            "tables": _sha_bytes(tables_raw), "config": _sha_bytes(cfg_raw),
                            "files": {f["name"]: {"size": f["size"], "sha256": f["sha256"]} for f in files}}
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
                tmp = path + ".tmp-" + secrets.token_hex(6)
                with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                    z.writestr("tables.json", tables_raw)
                    z.writestr("config.json", cfg_raw)
                    z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8"))
                    for f in files:
                        z.write(f["path"], "files/" + f["name"])
                os.replace(tmp, path)
                db.audit(cur, "TECH", "info", user["id"], "admin", "Создана резервная копия комплекта (ZIP)", "БД", "",
                         {"rows": {t: len(tables[t]) for t in BACKUP_TABLES}, "files": len(files), "path": os.path.basename(path)})
                db.bump(cur); conn.commit()
                return manifest
        finally:
            db.put(conn)

def _zip_bundle(tables, cfg, files, path, schema=None, kind=None):
    """Запись ZIP-комплекта (tables/config/manifest/files) с SHA-256 в manifest."""
    tables_raw = json.dumps(tables, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    cfg_raw = json.dumps(cfg, ensure_ascii=False, sort_keys=True).encode("utf-8")
    manifest = {"format": "supip-backup-zip", "version": 1, "app": APP_NAME, "appVersion": VERSION,
                "schema": SCHEMA_VERSION if schema is None else int(schema), "ts": now_ms(),
                "tables": _sha_bytes(tables_raw), "config": _sha_bytes(cfg_raw),
                "files": {f["name"]: {"size": f["size"], "sha256": f["sha256"]} for f in files}}
    if kind:
        manifest["kind"] = kind
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp-" + secrets.token_hex(6)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("tables.json", tables_raw)
        z.writestr("config.json", cfg_raw)
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        for f in files:
            z.write(f["path"], "files/" + f["name"])
    os.replace(tmp, path)
    return manifest


def pre_migrate_backup(db, cur, schema_from):
    """Копия «до миграции» (L-05): данные, файлы и конфигурация без аудита и смены ревизии.

    Создаётся ДО применения миграций, поэтому откат к ней возвращает состояние
    прежней версии без участия человека: `SUP-IP.exe --rollback-db <файл>`.
    """
    tables = _backup_tables(cur)
    cfg = _backup_config()
    files = _backup_files(cur)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(BACKUP_DIR, "pre-migrate-schema%d-%s.zip" % (schema_from, stamp))
    manifest = _zip_bundle(tables, cfg, files, path, schema=schema_from, kind="pre-migrate")
    return path, manifest


def rollback_db(db, path):
    """Откат БД, файлов и конфигурации к комплекту (L-05).

    Порядок: проверка комплекта → копия текущего состояния («до отката») →
    восстановление → метка схемы приводится к версии копии, чтобы следующий
    запуск программы применил миграции заново. Код возврата разбирается в CLI.
    """
    if not path or not os.path.isfile(path):
        raise RpcError("Файл резервной копии не найден: %s" % (path or "—"), "Откат БД", 400, "BACKUP_BAD")
    manifest = {}
    is_zip = zipfile.is_zipfile(path)
    if is_zip:
        with zipfile.ZipFile(path) as z:
            if "manifest.json" not in z.namelist():
                raise RpcError("В комплекте нет manifest.json — это не копия СУП-ИП", "Откат БД", 400, "BACKUP_BAD")
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
    else:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            raise RpcError("Некорректный файл резервной копии (ожидается ZIP или JSON комплекта)",
                           "Откат БД", 400, "BACKUP_BAD")
        manifest = data.get("manifest") or {}
    schema = int(manifest.get("schema") or 0)
    if schema > SCHEMA_VERSION:
        raise RpcError("Копия снята более новой версией (схема %d > %d): откат несовместим"
                       % (schema, SCHEMA_VERSION), "Откат БД", 409, "BACKUP_VERSION")
    os.makedirs(BACKUP_DIR, exist_ok=True)
    safety = os.path.join(BACKUP_DIR, "before-rollback-%s.zip" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    # Копия текущего состояния: сам откат тоже обратим.
    make_backup_zip(db, dict(SYSTEM_USER), safety)
    if is_zip:
        restore_backup_zip(db, dict(SYSTEM_USER), path, token=None)
    else:
        with open(path, encoding="utf-8") as f:
            restore_backup(db, dict(SYSTEM_USER), json.load(f), token=None)
    conn = db.get()
    try:
        with conn.cursor() as cur:
            if schema > 0:
                cur.execute("INSERT INTO meta(k,v) VALUES('schema',%s) ON CONFLICT (k) DO UPDATE SET v=%s",
                            (str(schema), str(schema)))
            cur.execute("INSERT INTO meta(k,v) VALUES('rollback_at',%s) ON CONFLICT (k) DO UPDATE SET v=%s",
                        (str(now_ms()), str(now_ms())))
            cur.execute("INSERT INTO meta(k,v) VALUES('rollback_from',%s) ON CONFLICT (k) DO UPDATE SET v=%s",
                        (os.path.basename(path), os.path.basename(path)))
        conn.commit()
    finally:
        db.put(conn)
    LOG.warning("Откат БД выполнен к копии %s (схема %s, версия %s); копия прежнего состояния: %s",
                os.path.basename(path), schema, manifest.get("appVersion"), os.path.basename(safety))
    return {"schema": schema, "appVersion": manifest.get("appVersion"), "safety": safety,
            "files": len(manifest.get("files") or {})}


def _validate_restore_tables(tables):
    if not isinstance(tables, dict): raise RpcError("Некорректный файл резервной копии", "Восстановление")
    if any(t not in tables or not isinstance(tables[t], list) for t in BACKUP_REQUIRED):
        raise RpcError("В копии отсутствуют обязательные таблицы", "Восстановление")
    for t in BACKUP_TABLES: tables.setdefault(t, [])
    rows = sorted(tables["events"], key=lambda r: int(r.get("seq") or 0))
    if rows and rows[0].get("hash"):
        v = verify_audit_rows(rows)
        if not v["ok"]: raise RpcError("Цепочка журнала в копии повреждена", "Восстановление", 409, "BACKUP_CORRUPT")
    return tables

def _verify_json_bundle(data):
    """Проверка manifest/SHA-256 до любых изменений БД и файлов."""
    tables = _validate_restore_tables(data.get("tables"))
    man = data.get("manifest")
    if not man:
        # Копии прежних версий (только таблицы) принимаются для совместимости, но комплект неполный.
        return tables, None, [], True
    if man.get("format") != "supip-backup": raise RpcError("Неизвестный формат комплекта", "Восстановление")
    tables_raw = json.dumps(tables, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    if _sha_bytes(tables_raw) != man.get("tables"): raise RpcError("Контрольная сумма таблиц не совпадает", "Восстановление", 409, "BACKUP_CORRUPT")
    cfg = data.get("config") or {}
    cfg_raw = json.dumps(cfg, ensure_ascii=False, sort_keys=True).encode("utf-8")
    if _sha_bytes(cfg_raw) != man.get("config"): raise RpcError("Контрольная сумма конфигурации не совпадает", "Восстановление", 409, "BACKUP_CORRUPT")
    files = data.get("files") or []
    seen = set()
    for f in files:
        name = f.get("name") or ""
        if not name or name.startswith("/") or ".." in name.split("/") or name in seen:
            raise RpcError("Недопустимое имя файла в комплекте", "Восстановление")
        seen.add(name)
        raw = base64.b64decode(f.get("data") or "", validate=True)
        meta = (man.get("files") or {}).get(name)
        if not meta or len(raw) != meta.get("size") or _sha_bytes(raw) != meta.get("sha256"):
            raise RpcError("Файл комплекта повреждён: %s" % name, "Восстановление", 409, "BACKUP_CORRUPT")
        f["_raw"] = raw
    if set(seen) != set((man.get("files") or {}).keys()):
        raise RpcError("Состав файлов комплекта не совпадает с manifest", "Восстановление", 409, "BACKUP_CORRUPT")
    return tables, cfg, files, False

def _stage_files(files, target):
    os.makedirs(target, exist_ok=True)
    for f in files:
        dest = os.path.join(target, f["name"])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        raw = f.get("_raw")
        if raw is None:
            with open(f["path"], "rb") as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
        else:
            with open(dest, "wb") as out: out.write(raw)
        if _sha_file(dest) != f["sha256"]:
            raise RpcError("Файл восстановлен с ошибкой: %s" % f["name"], "Восстановление", 500, "RESTORE_FILE")

def _swap_files_dir(staged):
    """Публикация каталога файлов с возможностью отката при сбое commit БД."""
    old = FILES_DIR + ".old-" + secrets.token_hex(6)
    had = os.path.isdir(FILES_DIR)
    if had: os.replace(FILES_DIR, old)
    try:
        os.replace(staged, FILES_DIR)
        _fsync_dir(DATA_DIR)
    except Exception:
        if had and os.path.isdir(old): os.replace(old, FILES_DIR)
        raise
    return old if had else None

def _rollback_files_dir(old):
    if old and os.path.isdir(old):
        if os.path.isdir(FILES_DIR): shutil.rmtree(FILES_DIR, ignore_errors=True)
        os.replace(old, FILES_DIR)
        _fsync_dir(DATA_DIR)

def _insert_backup_rows(cur, tables):
    def ins(t, row):
        row = {k: (psycopg2.extras.Json(v) if isinstance(v, (dict, list)) else v) for k, v in row.items()}
        cols = ", ".join('"%s"' % k for k in row)
        ph = ", ".join(["%s"] * len(row))
        cur.execute("INSERT INTO %s(%s) VALUES(%s)" % (t, cols, ph), list(row.values()))
    # Явный порядок зависимостей: определения и связи удаляются до владельцев.
    for t in ["meeting_votes","cost_rates","rule_runs","automation_rules","search_saves","sync_ops","sys_protocols","doc_kits","analytic_metrics",
              "project_templates","boards","resources","res_calendars","assignments","res_scenarios","control_points","deviations","corr_actions","timesheets","calc_models","calc_datasets","report_templates","report_schedules","ui_prefs",
              "sessions","dashboards","metrics","meeting_tasks","doc_versions","notifications","reminders","audit_archives",
              "calcs","time_entries","docs","tasks","risks","cal_events","reports","events","templates","meetings","projects","users","settings"]:
        cur.execute("DELETE FROM " + t)
    cur.execute("SET CONSTRAINTS ALL DEFERRED")
    for t in ["users","projects","meetings","risks"]:
        for row in tables[t]: ins(t, row)
    # Отложенные FK допускают любой порядок строк и взаимные ссылки parent/meeting/risk.
    # Целостность всего набора проверяется PostgreSQL при COMMIT, без отключения проверок.
    for row in tables["tasks"]: ins("tasks", row)
    for t in ["docs","meeting_tasks","doc_versions","calcs","time_entries","cal_events","reports","events","settings","reminders","notifications","templates","metrics","dashboards","audit_archives","project_templates","boards","resources","res_calendars","assignments","res_scenarios","control_points","deviations","corr_actions","timesheets","calc_models","calc_datasets","report_templates","report_schedules","ui_prefs","doc_kits","analytic_metrics","sync_ops","sys_protocols","search_saves","automation_rules","rule_runs","meeting_votes","cost_rates"]:
        for row in tables.get(t,[]): ins(t, row)
    # setval нeтранзакционен: не понижаем счётчик ниже текущего last_value,
    # иначе откат восстановления оставил бы коллизии seq для новых событий.
    cur.execute("SELECT pg_get_serial_sequence('events','seq') AS sn")
    seqname = cur.fetchone()["sn"]
    if seqname:
        cur.execute("SELECT COALESCE(MAX(seq),0) AS mx FROM events")
        mx = cur.fetchone()["mx"]
        cur.execute("SELECT last_value AS lv FROM %s" % seqname)
        lv = cur.fetchone()["lv"]
        cur.execute("SELECT setval(%s, GREATEST(%s, %s), true)", (seqname, max(mx, 1), lv))

def _finish_restore(db, cur, conn, user, token, tables, ts, legacy):
    cur.execute("UPDATE meta SET v=(v::bigint+1)::text WHERE k='rev'")
    db.invalidate_state_cache()
    LOG.warning("БД ВОССТАНОВЛЕНА из копии пользователем %s (копия от %s)", user.get("login"), ts)
    db.audit(cur, "SECURITY", "warning", user["id"], "admin", "БД восстановлена из резервной копии", "БД", "",
             {"backupTs": ts, "legacy": legacy, "rows": {t: len(tables[t]) for t in BACKUP_TABLES}})
    if _tpl_seed_cur(db, cur): pass  # базовые шаблоны для копий прежних версий — в той же транзакции
    cur.execute("SELECT 1 FROM users WHERE id=%s AND NOT blocked", (user["id"],))
    alive = cur.fetchone() is not None
    if alive and token:
        cur.execute("INSERT INTO sessions(token,user_id,created,last_seen) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (token, user["id"], now_ms(), now_ms()))
    return alive

def restore_backup(db, user, data, token=None):
    """Восстановление JSON-комплекта: проверка manifest до изменений, единая транзакция БД, откат файлов."""
    if not isinstance(data, dict) or "tables" not in data: raise RpcError("Некорректный файл резервной копии", "Восстановление")
    tables, cfg, files, legacy = _verify_json_bundle(data)
    with db.wlock:
        conn = db.get()
        staged = None; old = None
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                guard(db, cur, user, "admin", "delete")
                if files:
                    staged = tempfile.mkdtemp(prefix="restore-", dir=DATA_DIR)
                    _stage_files(files, staged)
                    old = _swap_files_dir(staged); staged = None
                db.invalidate_state_cache()
                _insert_backup_rows(cur, tables)
                alive = _finish_restore(db, cur, conn, user, token, tables, data.get("ts"), legacy)
                conn.commit()
                if old: shutil.rmtree(old, ignore_errors=True)
                return {"relogin": not alive, "legacy": legacy, "config": cfg}
        except Exception:
            conn.rollback()
            _rollback_files_dir(old)
            LOG.error("Восстановление БД не выполнено: %s", traceback.format_exc())
            raise
        finally:
            if staged: shutil.rmtree(staged, ignore_errors=True)
            db.put(conn)

def restore_backup_zip(db, user, path, token=None):
    """Восстановление ZIP-комплекта с потоковой проверкой SHA-256 и атомарной публикацией файлов."""
    try:
        z = zipfile.ZipFile(path, "r")
    except Exception:
        raise RpcError("Некорректный ZIP-комплект", "Восстановление", 400, "BACKUP_BAD")
    with z:
        names = set(z.namelist())
        if not {"tables.json", "config.json", "manifest.json"} <= names:
            raise RpcError("В ZIP-комплекте нет tables/config/manifest", "Восстановление")
        man = json.loads(z.read("manifest.json").decode("utf-8"))
        if man.get("format") != "supip-backup-zip": raise RpcError("Неизвестный формат ZIP-комплекта", "Восстановление")
        tables_raw = z.read("tables.json")
        if _sha_bytes(tables_raw) != man.get("tables"): raise RpcError("Контрольная сумма таблиц не совпадает", "Восстановление", 409, "BACKUP_CORRUPT")
        cfg_raw = z.read("config.json")
        if _sha_bytes(cfg_raw) != man.get("config"): raise RpcError("Контрольная сумма конфигурации не совпадает", "Восстановление", 409, "BACKUP_CORRUPT")
        tables = _validate_restore_tables(json.loads(tables_raw.decode("utf-8")))
        cfg = json.loads(cfg_raw.decode("utf-8"))
        fmeta = man.get("files") or {}
        files = []
        for name, meta in fmeta.items():
            zn = "files/" + name
            if name.startswith("/") or ".." in name.split("/") or zn not in names:
                raise RpcError("Недопустимый состав файлов комплекта", "Восстановление")
            info = z.getinfo(zn)
            if info.file_size != meta.get("size"): raise RpcError("Размер файла комплекта не совпадает: %s" % name, "Восстановление", 409, "BACKUP_CORRUPT")
            files.append({"name": name, "size": meta["size"], "sha256": meta["sha256"], "path": None, "_zip": zn})
        extra = {n for n in names if n.startswith("files/") and not n.endswith("/")} - {"files/" + n for n in fmeta}
        if extra: raise RpcError("В комплекте есть файлы вне manifest", "Восстановление", 409, "BACKUP_CORRUPT")
        with db.wlock:
            conn = db.get()
            staged = None; old = None
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    guard(db, cur, user, "admin", "delete")
                    staged = tempfile.mkdtemp(prefix="restore-", dir=DATA_DIR)
                    for f in files:
                        dest = os.path.join(staged, f["name"])
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        h = hashlib.sha256()
                        with z.open(f["_zip"]) as src, open(dest, "wb") as out:
                            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                                h.update(chunk); out.write(chunk)
                        if h.hexdigest() != f["sha256"]:
                            raise RpcError("Файл комплекта повреждён: %s" % f["name"], "Восстановление", 409, "BACKUP_CORRUPT")
                    old = _swap_files_dir(staged); staged = None
                    db.invalidate_state_cache()
                    _insert_backup_rows(cur, tables)
                    alive = _finish_restore(db, cur, conn, user, token, tables, man.get("ts"), False)
                    conn.commit()
                    if old: shutil.rmtree(old, ignore_errors=True)
                    return {"relogin": not alive, "legacy": False, "config": cfg}
            except Exception:
                conn.rollback()
                _rollback_files_dir(old)
                LOG.error("Восстановление ZIP не выполнено: %s", traceback.format_exc())
                raise
            finally:
                if staged: shutil.rmtree(staged, ignore_errors=True)
                db.put(conn)

# ---------------- HTTP-слой ----------------
MIME = supip_web.MIME   # единый словарь типов; историческое имя сохранено для совместимости


class App(http.server.BaseHTTPRequestHandler):
    server_version = "SUP-IP/" + VERSION
    db = None

    def log_message(self, fmt, *args):
        line = "%s - %s" % (self.address_string(), fmt % args)
        # первый аргумент может быть не строкой (HTTPStatus из send_error) — приводим к тексту
        first = str(args[0]) if args else ""
        if "/api/state" in first:
            LOG.debug("HTTP %s", line)          # поллинг состояния — только в режиме DEBUG
        else:
            LOG.info("HTTP %s", line)

    # --- утилиты ответа ---
    def _log_slow(self, method, path, t0, action=None):
        """Медленный запрос — в журнал: без этого «плавающие» задержки §9.1 нечем объяснить."""
        dt = time.time() - t0
        if dt >= SLOW_LOG_S:
            LOG.warning("Медленный запрос: %s %s%s · %.2f с", method, path,
                        (" · " + action) if action else "", dt)

    def setup(self):
        super().setup()
        # P1 аудита: без тайм-аута чтения медленный клиент удерживал поток бесконечно.
        try: self.connection.settimeout(HTTP_READ_TIMEOUT)
        except OSError: pass

    def internal_error(self, method, e):
        """HTTP 500 без утечки внутренних подробностей (P2 аудита).

        Клиент получает нейтральный текст и код инцидента, по которому администратор
        находит полную запись (сообщение, traceback) в защищённом журнале.
        """
        inc = os.urandom(6).hex()
        LOG.error("%s %s · ВНУТРЕННЯЯ ОШИБКА [%s]: %s\n%s", method, self.path, inc, e, traceback.format_exc())
        try:
            self.send_json({"ok": False, "error": {"code": "INTERNAL", "title": "Ошибка сервера",
                                                   "incident": inc,
                                                   "message": "Внутренняя ошибка сервера. Код инцидента %s — "
                                                              "сообщите администратору." % inc}}, 500)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _headers(self, status, ctype, length, extra=None, cache=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cache-Control", cache or "no-store")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers()

    def send_json(self, obj, status=200, cookie=None, clear_cookie=False):
        raw = obj.get("state") if isinstance(obj, dict) else None
        if isinstance(raw, RawJSON):
            # Снимок уже сериализован и разделён между запросами — не дампим его повторно.
            head = {k: v for k, v in obj.items() if k != "state"}
            prefix = json.dumps(head, ensure_ascii=False, default=str)
            body = ((prefix[:-1] + ',"state":') if head else '{"state":').encode("utf-8") + raw.data + b"}"
        else:
            body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        extra = {}
        if isinstance(obj, dict) and isinstance(obj.get("rev"), int): extra["X-SUP-IP-Rev"] = str(obj["rev"])
        if cookie:
            extra["Set-Cookie"] = "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=86400%s" % (COOKIE, cookie, "; Secure" if TLS_ON else "")
        if clear_cookie:
            extra["Set-Cookie"] = "%s=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0" % COOKIE
        self._headers(status, "application/json; charset=utf-8", len(body), extra)
        self.wfile.write(body)

    def token(self):
        try:
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return c[COOKIE].value if COOKIE in c else None
        except Exception:
            return None

    def body(self):
        n = http_int(self.headers.get("Content-Length") or 0, "Content-Length", 0, MAX_BODY, "BAD_LENGTH")
        if n > MAX_BODY: raise RpcError("Тело запроса слишком велико", "Запрос", 413, "BODY_TOO_BIG")
        return self.rfile.read(n) if n else b""

    def body_json(self):
        raw = self.body()
        try: return json.loads(raw.decode("utf-8"), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c))) if raw else {}
        except Exception: raise RpcError("Некорректный JSON", "Запрос", 400, "BAD_JSON")

    def need_user(self):
        u = session_user(self.db, self.token())
        if not u: raise RpcError("Сессия не найдена или истекла. Войдите заново.", "Требуется вход", 401, "NO_SESSION")
        return u

    # --- маршруты ---
    def do_GET(self):
        t0 = time.time()
        try:
            path = urllib.parse.urlparse(self.path).path
            if path.startswith("/api/"):
                try:
                    return self.api_get(path)
                finally:
                    self._log_slow("GET", path, t0)
            return self.serve_static(path)
        except RpcError as e:
            self.send_json({"ok": False, "error": {"code": e.code, "title": e.title, "message": str(e)}}, e.status)
        except (BrokenPipeError, ConnectionResetError): pass
        except socket.timeout:
            self.send_json({"ok": False, "error": {"code": "TIMEOUT", "title": "Время ожидания истекло",
                                                   "message": "Запрос не передан полностью за %d с" % HTTP_READ_TIMEOUT}}, 408)
        except Exception as e:
            self.internal_error("GET", e)

    def check_post_origin(self):
        origin = self.headers.get("Origin")
        expected = ("https://" if TLS_ON else "http://") + self.headers.get("Host", "")
        if origin and origin != expected:
            raise RpcError("Межсайтовый запрос отклонён", "Безопасность", 403, "CSRF_ORIGIN")
        referer = self.headers.get("Referer")
        if not origin and referer and not referer.startswith(expected + "/"):
            raise RpcError("Межсайтовый запрос отклонён", "Безопасность", 403, "CSRF_ORIGIN")

    def do_POST(self):
        t0 = time.time()
        try:
            self.check_post_origin()
            path = urllib.parse.urlparse(self.path).path
            db = self.db
            if path == "/api/login":
                if (self.headers.get("Content-Type") or "").split(";")[0].lower() != "application/json": raise RpcError("Требуется application/json", "Запрос", 415, "JSON_REQUIRED")
                p = self.body_json()
                token, state = do_login(db, p.get("login"), p.get("password"), self.client_address[0])
                return self.send_json({"ok": True, "state": state}, cookie=token)
            if path == "/api/logout":
                u = session_user(db, self.token())
                do_logout(db, self.token(), u)
                return self.send_json({"ok": True}, clear_cookie=True)
            u = self.need_user()
            if path == "/api/rpc":
                if (self.headers.get("Content-Type") or "").split(";")[0].lower() != "application/json": raise RpcError("Требуется application/json", "Запрос", 415, "JSON_REQUIRED")
                p = self.body_json()
                res = dispatch(db, u, p.get("action", ""), p.get("payload") or {})
                status = 200 if res.get("ok") else res.pop("status", 400)
                return self.send_json(res, status)
            if path == "/api/export":
                if (self.headers.get("Content-Type") or "").split(";")[0].lower() != "application/json": raise RpcError("Требуется application/json", "Запрос", 415, "JSON_REQUIRED")
                return self.export_response(db, u, self.body_json())
            m = re.match(r"^/api/files/([A-Za-z0-9_\-]+)/(\d+)$", path)
            if m:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                name = (q.get("name") or [self.headers.get("X-File-Name", "file.bin")])[0]
                try: name = urllib.parse.unquote(name)
                except Exception: pass
                state = store_file(db, u, m.group(1), int(m.group(2)), name, self.body())
                return self.send_json({"ok": True, "state": state, "msg": msg("Файл загружен на сервер", "Версия сохранена в хранилище data/files")})
            m = re.match(r"^/api/mfiles/([A-Za-z0-9_\-]+)/([A-Za-z0-9_\-]+)/(\d+)$", path)
            if m:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                name = (q.get("name") or [self.headers.get("X-File-Name", "material.bin")])[0]
                try: name = urllib.parse.unquote(name)
                except Exception: pass
                state = store_material_file(db, u, m.group(1), m.group(2), int(m.group(3)), name, self.body())
                return self.send_json({"ok": True, "state": state,
                                       "msg": msg("Файл материала загружен", "Хранилище data/files · версия зафиксирована")})
            if path == "/api/restore":
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].lower()
                if ctype not in ("application/json", "application/zip", "application/octet-stream"):
                    raise RpcError("Требуется application/json или application/zip", "Запрос", 415, "RESTORE_TYPE")
                n = http_int(self.headers.get("Content-Length") or 0, "Content-Length", 1,
                             MAX_RESTORE, "BAD_LENGTH")
                try: self.connection.settimeout(HTTP_UPLOAD_TIMEOUT)
                except OSError: pass
                if n > MAX_RESTORE: raise RpcError("Комплект восстановления слишком велик", "Восстановление", 413, "BODY_TOO_BIG")
                # Комплект (БД+файлы) может превышать MAX_BODY обычных RPC — принимаем потоково до MAX_RESTORE.
                tmp = tempfile.NamedTemporaryFile(prefix="restore-upload-", suffix=".bin", dir=DATA_DIR, delete=False)
                try:
                    left = n
                    while left:
                        chunk = self.rfile.read(min(1024 * 1024, left))
                        if not chunk: raise RpcError("Комплект восстановления передан не полностью", "Восстановление", 400, "BACKUP_TRUNCATED")
                        tmp.write(chunk); left -= len(chunk)
                    tmp.flush(); os.fsync(tmp.fileno()); tmp.close()
                    if ctype == "application/json":
                        with open(tmp.name, "r", encoding="utf-8") as f: data = json.load(f)
                        res = restore_backup(db, u, data, self.token())
                    else:
                        # Повреждённый архив (обрезанный файл, битая CRC) — это отказ в
                        # восстановлении, а не внутренняя ошибка: сообщаем код и не
                        # трогаем данные (zipfile поднимает исключение при чтении).
                        try:
                            res = restore_backup_zip(db, u, tmp.name, self.token())
                        except (zipfile.BadZipFile, zlib.error, EOFError) as e:
                            raise RpcError("ZIP-комплект повреждён: %s" % e, "Восстановление", 409, "BACKUP_CORRUPT")
                finally:
                    try: os.remove(tmp.name)
                    except OSError: pass
                return self.send_json({"ok": True, "relogin": res["relogin"], "legacy": res.get("legacy", False),
                                       "msg": msg("Комплект восстановлен", "БД, файлы и конфигурация проверены; клиенты получат обновлённое состояние")},
                                      clear_cookie=res["relogin"])
            raise RpcError("Неизвестный маршрут", "API", 404, "NOT_FOUND")
        except RpcError as e:
            self.send_json({"ok": False, "error": {"code": e.code, "title": e.title, "message": str(e)}}, e.status,
                           clear_cookie=(e.code == "NO_SESSION"))
        except (BrokenPipeError, ConnectionResetError): pass
        except socket.timeout:
            self.send_json({"ok": False, "error": {"code": "TIMEOUT", "title": "Время ожидания истекло",
                                                   "message": "Запрос не передан полностью за %d с" % HTTP_READ_TIMEOUT}}, 408)
        except Exception as e:
            self.internal_error("POST", e)

    def export_response(self, db, u, p):
        """Выгрузка документа (ТЗ §25): DOCX/XLSX/PDF/CSV/HTML с серверной проверкой прав и аудитом."""
        kind = p.get("kind") or ""
        fmt = (p.get("fmt") or "docx").lower()
        if fmt not in EXPORT_FORMATS:
            raise RpcError("Недопустимый формат: %s" % fmt, "Экспорт", 400, "BAD_FORMAT")
        params = dict(p.get("params") or {})
        for k, v in p.items():
            if k not in ("kind", "id", "fmt", "params"): params.setdefault(k, v)
        with db.wlock:
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    try:
                        d, base = build_export(db, cur, u, kind, p.get("id") or "", params)
                        data = docgen.render(d, fmt)
                        mod, label = EXPORT_KINDS[kind]
                        db.audit(cur, "BUSINESS", "info", u["id"], mod,
                                 "Выгружен документ: %s (%s)" % (label, fmt.upper()), "Документ", p.get("id") or "",
                                 {"kind": kind, "fmt": fmt, "size": len(data), "title": d.title})
                        db.bump(cur); conn.commit()
                    except PermError as e:
                        conn.rollback()
                        db.audit(cur, "SECURITY", "warning", u["id"], e.mod, "Отказано в выгрузке документа (недостаточно прав)",
                                 "Документ", kind, {"op": e.op, "role": u["role"], "fmt": fmt})
                        conn.commit(); raise
                    except Exception:
                        conn.rollback(); raise
            finally:
                db.put(conn)
        fname = "%s.%s" % (base, fmt)
        self._headers(200, MIME.get("." + fmt, "application/octet-stream"), len(data),
                      {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(fname)})
        self.wfile.write(data)

    def api_get(self, path):
        db = self.db
        if path == "/api/logs":
            u = self.need_user()
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    guard(db, cur, u, "admin", "view")
                conn.commit()
            finally: db.put(conn)
            return self.send_json({"ok": True, "dir": LOG_DIR, "level": LOG_STATE["level"], "files": log_files()})
        if path.startswith("/api/logs/"):
            u = self.need_user()
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    guard(db, cur, u, "admin", "export")
                conn.commit()
            finally: db.put(conn)
            name = urllib.parse.unquote(path[len("/api/logs/"):])
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            tail = http_int((q.get("tail") or ["0"])[0], "tail", 0, 20000)
            if tail:
                body = "\n".join(log_tail(name, tail)).encode("utf-8")
            else:
                if not LOG_NAME_RE.match(name or ""): raise RpcError("Недопустимое имя журнала", "Журналы", 400, "BAD_LOG_NAME")
                fp = os.path.join(LOG_DIR, name)
                if not os.path.isfile(fp): raise RpcError("Журнал не найден", "Журналы", 404, "NO_LOG")
                with open(fp, "rb") as f: body = f.read()
            LOG.info("Журнал %s выгружен пользователем %s (%d байт)", name, u.get("login"), len(body))
            self._headers(200, "text/plain; charset=%s" % log_charset(body[:2]), len(body),
                          {"Content-Disposition": 'attachment; filename="%s"' % name})
            return self.wfile.write(body)
        if path == "/api/formats":
            self.need_user()
            av = docgen.available() if docgen else {}
            return self.send_json({"ok": True, "formats": av, "kinds": {k: v[1] for k, v in EXPORT_KINDS.items()}})
        if path == "/api/export":
            u = self.need_user()
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return self.export_response(db, u, {k: v[0] for k, v in q.items()})
        if path == "/api/health":
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("SELECT COUNT(DISTINCT user_id) AS n FROM sessions WHERE last_seen > %s", (now_ms() - 60*60_000,))
                    online = cur.fetchone()["n"]; rev = db.rev(cur)
                conn.commit()
            finally: db.put(conn)
            return self.send_json({"ok": True, "app": APP_NAME, "version": VERSION, "db": "PostgreSQL", "rev": rev,
                                   "online": online, "tls": TLS_ON, "time": now_ms(),
                                   "netGuard": net_guard_report()})
        if path == "/api/bootstrap":
            u = session_user(db, self.token())
            base = {"ok": True, "server": {"name": APP_NAME, "version": VERSION, "db": "PostgreSQL", "tls": TLS_ON, "profile": RUN_PROFILE}}
            if not u: return self.send_json(dict(base, authed=False))
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    state = db.state_json(cur, u)
                conn.commit()
            finally: db.put(conn)
            return self.send_json(dict(base, authed=True, state=state))
        if path == "/api/state":
            u = self.need_user()
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try: known = int((q.get("rev") or ["0"])[0])
            except ValueError: raise RpcError("Некорректный параметр rev", "Запрос", 400, "BAD_REV")
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    rev = db.rev(cur)
                    if rev == known:
                        conn.commit(); return self.send_json({"ok": True, "same": True, "rev": rev})
                    if self.headers.get("X-SUP-IP-Sync") == "delta" and known > 0:
                        delta = db.delta_since(cur, u, known)
                        if delta is not None and not delta.get("same"):
                            conn.commit(); return self.send_json({"ok": True, "same": False, "rev": rev, "delta": delta})
                    state = db.state_json(cur, u)
                conn.commit()
            finally: db.put(conn)
            return self.send_json({"ok": True, "same": False, "rev": rev, "state": state})
        m = re.match(r"^/api/files/([A-Za-z0-9_\-]+)/(\d+)$", path)
        if m:
            u = self.need_user()
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    fmt = (q.get("fmt") or [None])[0]
                    data, name, is_demo = read_file_bytes(db, cur, u, m.group(1), int(m.group(2)), fmt)
                    if not is_demo:
                        db.audit(cur, "AUDIT", "info", u["id"], "docs", "Скачан файл документа", "Документ", m.group(1), {"v": int(m.group(2)), "name": name})
                        conn.commit()
                    else: conn.commit()
            finally: db.put(conn)
            ctype = MIME.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
            quoted = urllib.parse.quote(name)
            self._headers(200, ctype, len(data), {"Content-Disposition": "attachment; filename*=UTF-8''" + quoted})
            return self.wfile.write(data)
        m = re.match(r"^/api/mfiles/([A-Za-z0-9_\-]+)/([A-Za-z0-9_\-]+)/(\d+)$", path)
        if m:
            u = self.need_user()
            conn = db.get()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    data, name = read_material_file(db, cur, u, m.group(1), m.group(2), int(m.group(3)))
                    db.audit(cur, "AUDIT", "info", u["id"], "meetings", "Скачан файл материала совещания",
                             "Совещание", m.group(1), {"materialId": m.group(2), "v": int(m.group(3)), "name": name})
                    conn.commit()
            finally: db.put(conn)
            ctype = MIME.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
            quoted = urllib.parse.quote(name)
            self._headers(200, ctype, len(data), {"Content-Disposition": "attachment; filename*=UTF-8''" + quoted})
            return self.wfile.write(data)
        if path == "/api/backup":
            u = self.need_user()
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            fmt = (q.get("format") or ["json"])[0].lower()
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            if fmt == "zip":
                fname = "supip-backup-%s.zip" % stamp
                tmp = tempfile.NamedTemporaryFile(prefix="backup-", suffix=".zip", dir=DATA_DIR, delete=False)
                tmp.close()
                try:
                    make_backup_zip(db, u, tmp.name)
                    size = os.path.getsize(tmp.name)
                    self._headers(200, "application/zip", size,
                                  {"Content-Disposition": 'attachment; filename="%s"' % fname})
                    with open(tmp.name, "rb") as f:
                        shutil.copyfileobj(f, self.wfile)
                finally:
                    try: os.remove(tmp.name)
                    except OSError: pass
                return
            if fmt != "json": raise RpcError("Формат копии: json или zip", "Резервирование", 400, "BAD_FORMAT")
            data = make_backup(db, u)
            body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
            fname = "supip-backup-%s.json" % stamp
            self._headers(200, "application/json; charset=utf-8", len(body),
                          {"Content-Disposition": 'attachment; filename="%s"' % fname})
            return self.wfile.write(body)
        raise RpcError("Неизвестный маршрут", "API", 404, "NOT_FOUND")

    def serve_static(self, path):
        """Отдача интерфейса вынесена в supip_web.static_response (см. модуль и его тесты)."""
        return supip_web.static_response(self, path, STATIC_DIR, STREAM_LIMIT, STATIC_CACHE_MAX_AGE)

class Server(supip_web.Server):
    """Сервер приложения: пул потоков и предел одновременных запросов — в supip_web.Server."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("concurrency", MAX_CONCURRENT_REQUESTS)
        super().__init__(*args, **kwargs)


def main():
    global TLS_ON, CONFIG_PATH
    ap = argparse.ArgumentParser(description="СУП-ИП — сервер управления проектами (PostgreSQL)")
    ap.add_argument("--profile", choices=("production", "demo"), help="рабочий профиль (HTTPS, без демо) или изолированный демо-стенд")
    ap.add_argument("--host", help="адрес прослушивания (по умолчанию 0.0.0.0 — вся ЛВС)")
    ap.add_argument("--port", type=int, help="порт (по умолчанию из supip.ini или 8000)")
    ap.add_argument("--dsn", help="строка подключения PostgreSQL")
    ap.add_argument("--cert", help="PEM-сертификат для HTTPS")
    ap.add_argument("--key", help="PEM-ключ для HTTPS")
    ap.add_argument("--config", help="путь к supip.ini (по умолчанию рядом с EXE/скриптом)")
    ap.add_argument("--no-seed", action="store_true", help="не заполнять демо-данные при пустой БД")
    ap.add_argument("--install", action="store_true", help="мастер установки и настройки (ТЗ §7.3)")
    ap.add_argument("--preflight", action="store_true",
                    help="проверки совместимости площадки установки (ТЗ §7.2) и выход")
    ap.add_argument("--preflight-json", action="store_true", help="то же в машиночитаемом виде")
    ap.add_argument("--allow-legacy-win10", action="store_true",
                    help="разрешить Windows 10 старше 22H2 при проверке совместимости")
    ap.add_argument("--install-auto", metavar="INI", help="автоматическая установка по параметрам из INI (для установщика)")
    ap.add_argument("--service", metavar="ACTION", help="служба Windows: install|remove|start|stop|restart|status|run")
    ap.add_argument("--migrate", action="store_true", help="применить миграции БД и выйти")
    ap.add_argument("--backup-now", action="store_true", help="создать резервную копию и выйти")
    ap.add_argument("--rollback-db", metavar="FILE",
                    help="откатить БД, файлы и конфигурацию к ZIP/JSON-комплекту (копия «до отката» создаётся автоматически)")
    ap.add_argument("--health", action="store_true", help="диагностика: БД, файловое хранилище, порт")
    ap.add_argument("--version", action="store_true", help="показать версию и выйти")
    ap.add_argument("--selftest", action="store_true", help="проверка целостности поставки (без БД): клиент, зависимости, ресурсы")
    ap.add_argument("--log-level", metavar="LEVEL", help="уровень файлового журнала: DEBUG|INFO|WARNING|ERROR")
    ap.add_argument("--log-dir", metavar="DIR", help="каталог журналов (по умолчанию data/logs)")
    args = ap.parse_args()
    log_init(args.log_level, args.log_dir)
    if net_guard_install():
        LOG.info("Замок автономности включён: исходящие соединения вне контура запрещены (AT-08)")
    LOG.info("Режим запуска: %s · версия %s · Python %s · %s",
             log_mask(" ".join(sys.argv[1:])) or "сервер", VERSION, platform.python_version(), platform.platform())
    if args.version:
        print("%s %s (%s, Python %s)" % (APP_NAME, VERSION, "EXE" if getattr(sys, "frozen", False) else "script", platform.python_version()))
        sys.exit(0)
    if args.selftest:
        sys.exit(selftest())
    if args.config: CONFIG_PATH = os.path.abspath(args.config)
    if args.preflight or args.preflight_json:
        p = load_config() if not args.port else {"port": args.port}
        sys.exit(run_preflight_cli(args, p))
    if args.install or args.install_auto:
        if not LOG_STATE["ready"]:
            log_init()
        try:
            sys.exit(run_install(args.install_auto))
        except SystemExit:
            raise
        except Exception as e:
            SETUP_LOG.error("Мастер установки: необработанная ошибка\n%s", traceback.format_exc())
            print("ОШИБКА: установка прервана внутренней ошибкой: %s" % e)
            print("Подробности в журнале настройки: %s" % os.path.join(LOG_DIR, "setup.log"))
            sys.exit(4)
    if args.service:
        sys.exit(service_command(args.service))
    cfg = load_config()
    if args.profile: cfg["profile"] = args.profile
    if os.environ.get("SUPIP_PROFILE"): cfg["profile"] = os.environ["SUPIP_PROFILE"]
    if not args.log_level and (cfg.get("log_level") or cfg.get("log_dir")):
        log_init(cfg.get("log_level"), args.log_dir or cfg.get("log_dir"),
                 float(cfg.get("log_max_mb") or 10), int(cfg.get("log_keep") or 5))
    host = args.host or cfg["host"]
    port = args.port or int(os.environ.get("SUPIP_PORT", cfg["port"]))
    dsn = args.dsn or os.environ.get("SUPIP_DSN", cfg["dsn"])
    cert = args.cert or cfg["cert"] or None
    key = args.key or cfg["key"] or None
    global RUN_PROFILE
    # Обслуживающие команды (копия, откат) работают без профиля запуска и сертификатов:
    # они выполняются на остановленной службе и не поднимают сервер.
    offline = args.backup_now or bool(args.rollback_db)
    offline_cmd = "--rollback-db" if args.rollback_db else "--backup-now"
    # Сообщение о сбое остаётся предметным: администратор ищет в журнале именно свою команду.
    offline_msg = "Откат не выполнен" if args.rollback_db else "Резервная копия не создана"
    try:
        RUN_PROFILE = 'demo' if offline else validate_runtime(cfg, host, cert, key)
    except RpcError as e:
        if offline:
            LOG.warning("Команда %s не выполнена: конфигурация недоступна (%s)", offline_cmd, str(e))
            print("%s: %s\nПри первой установке это нормально — данных ещё нет; при обновлении проверьте конфигурацию и PostgreSQL." % (offline_msg, str(e)))
            print("Журнал: %s" % os.path.join(LOG_DIR, "supip.log")); sys.exit(3)
        LOG.critical("Конфигурация запуска отклонена: %s", str(e))
        print("Не удалось запустить сервер: %s\nЗапустите мастер установки: SUP-IP.exe --install (или run.bat)." % str(e))
        print("Журнал: %s" % os.path.join(LOG_DIR, "supip.log")); sys.exit(2)
    os.makedirs(FILES_DIR, exist_ok=True)
    LOG.info("Подключение к PostgreSQL: %s", log_mask(dsn))
    try:
        db = DB(dsn)
    except Exception as e:
        if offline:
            LOG.warning("Команда %s не выполнена: PostgreSQL недоступен (%s)", offline_cmd, e)
            print("%s: PostgreSQL недоступен.\n"
                  "При первой установке это нормально — данных ещё нет; при обновлении проверьте службу PostgreSQL." % offline_msg)
            print("Журнал: %s" % os.path.join(LOG_DIR, "supip.log"))
            sys.exit(3)
        LOG.critical("PostgreSQL недоступен: %s\n%s", e, traceback.format_exc())
        print("Не удалось подключиться к PostgreSQL: %s\nЗапустите мастер установки: SUP-IP.exe --install (или run.bat)." % e)
        print("Журнал: %s" % os.path.join(LOG_DIR, "supip.log"))
        sys.exit(2)
    applied = migrate(db)
    LOG.info("Схема БД: версия %s%s", SCHEMA_VERSION, "; применены миграции %s" % applied if applied else "")
    if args.health:
        ok = True
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT COUNT(*) AS n FROM users"); n = cur.fetchone()["n"]
                cur.execute("SELECT v FROM meta WHERE k='schema'"); sv = cur.fetchone()["v"]
            conn.commit()
            print("БД: OK (PostgreSQL, пользователей: %d, схема: %s)" % (n, sv))
        except Exception as e:
            print("БД: ОШИБКА %s" % e); ok = False
        finally:
            db.put(conn)
        try:
            probe = os.path.join(FILES_DIR, ".probe")
            open(probe, "w").write("ok"); os.remove(probe)
            print("Файловое хранилище: OK (%s)" % FILES_DIR)
        except Exception as e:
            print("Файловое хранилище: ОШИБКА %s" % e); ok = False
        scheme = "https" if (cert and key) else "http"
        probe_host = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
        ready, info = server_health_probe(scheme, probe_host, port)
        if ready:
            print("Сервер: ОТВЕЧАЕТ %s://%s:%s/api/health (версия %s, БД %s)"
                  % (scheme, probe_host, port, info.get("version", "?"), info.get("db", "?")))
        else:
            print("Сервер: НЕ ОТВЕЧАЕТ %s://%s:%s (%s)" % (scheme, probe_host, port, info.get("error", "нет ответа")))
        print(port_status_line(port, socket_bind_probe(host, port), ready))
        # ТЗ §7.4: состояние службы и последние ошибки журнала — часть диагностики,
        # а не только приглашение «запустите службу».
        st = service_state()
        print("Служба Windows: %s" % service_state_text(st))
        if st is not None:
            print("Автозапуск службы: %s" % ("настроен (SERVICE_AUTO_START)" if st in (1, 4)
                                              else "проверьте: sc qc %s" % SVC_NAME))
        errs = recent_log_errors(5)
        if errs:
            print("Последние ошибки журнала:")
            for line in errs:
                print("  " + line)
        else:
            print("Ошибки в журнале: нет")
        rc = health_exit_code(ok, ok, ready)
        if rc == 4:
            print("Подсказка: запустите службу командой SUP-IP.exe --service start (или sc start SUP-IP).")
            print("Разбор: %s и %s" % (os.path.join(LOG_DIR, "setup.log"), os.path.join(LOG_DIR, "supip.log")))
        LOG.info("Проверка работоспособности: БД=%s, хранилище=%s, сервер=%s → код %d",
                 "OK" if ok else "ОШИБКА", "OK" if ok else "ОШИБКА", "отвечает" if ready else "нет ответа", rc)
        sys.exit(rc)
    if args.backup_now:
        conn = db.get()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM users WHERE role='admin' AND NOT blocked ORDER BY id LIMIT 1")
                admin = cur.fetchone()
            conn.commit()
        finally:
            db.put(conn)
        if not admin:
            print("Резервная копия не создана: нет действующего администратора."); sys.exit(3)
        os.makedirs(os.path.join(DATA_DIR, "backups"), exist_ok=True)
        p = os.path.join(DATA_DIR, "backups", "supip-backup-%s.zip" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
        make_backup_zip(db, dict(admin), p)
        print("Резервный комплект (БД + файлы + конфигурация + SHA-256): %s" % p)
        sys.exit(0)
    if args.rollback_db:
        try:
            res = rollback_db(db, args.rollback_db)
        except RpcError as e:
            print("Откат не выполнен: %s" % e)
            print("Код %d. Журнал: %s" % (2 if e.status == 400 else 3, os.path.join(LOG_DIR, "supip.log")))
            sys.exit(2 if e.status == 400 else 3)
        except Exception as e:
            LOG.error("Откат БД не выполнен: %s", traceback.format_exc())
            print("Откат не выполнен: %s" % e)
            print("Код 4. Журнал: %s" % os.path.join(LOG_DIR, "supip.log"))
            sys.exit(4)
        print("Откат выполнен: данные, файлы и конфигурация из комплекта %s" % os.path.basename(args.rollback_db))
        print("  схема БД в копии: %s · версия программы в копии: %s · файлов: %d"
              % (res["schema"], res["appVersion"], res["files"]))
        print("  копия состояния до отката: %s" % res["safety"])
        print("  следующий запуск применит миграции до текущей схемы (%d) и снова снимет копию." % SCHEMA_VERSION)
        sys.exit(0)
    if args.migrate:
        print("Миграции применены; схема актуальна."); sys.exit(0)
    if not args.no_seed and cfg.get("seed", "1") == "1": seed(db)
    ensure_base_templates(db)
    App.db = db
    srv = Server((host, port), App)
    scheme = "http"
    if cert and key:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        TLS_ON = True; scheme = "https"
    print("=" * 62)
    print("  %s v%s — сервер запущен" % (APP_NAME, VERSION))
    print("  СУБД: PostgreSQL · хранилище файлов: %s" % FILES_DIR)
    print("  Адрес: %s://%s:%d  (веб-клиенты ЛВС — по IP этого ПК)" % (scheme, host, port))
    print("  Демо-вход: u1…u8, пароль demo (u1 — администратор)")
    print("  Центр уведомлений: планировщик запущен (интервал %d с)" % sched_period())
    print("  Журнал работы: %s" % os.path.join(LOG_DIR, "supip.log"))
    print("=" * 62)
    LOG.info("СЕРВЕР ЗАПУЩЕН: %s://%s:%d · файловое хранилище %s · журнал %s (уровень %s)",
             scheme, host, port, FILES_DIR, LOG_DIR, LOG_STATE["level"])
    if not os.environ.get("SUPIP_NO_SCHED"):
        threading.Thread(target=notification_worker, args=(db, sched_period()), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановка сервера…")
        LOG.info("Остановка сервера по сигналу пользователя")
    except Exception as e:
        LOG.critical("Аварийная остановка сервера: %s\n%s", e, traceback.format_exc())
        raise
    finally:
        srv.server_close()
        LOG.info("СЕРВЕР ОСТАНОВЛЕН")

# ================= Установка и настройка через EXE (ТЗ §7) =================
CONFIG_PATH = os.path.join(BASE_DIR, "supip.ini")
SCHEMA_VERSION = 20   # 20 — голосование по решениям M16 и ставки стоимости M11 (v1.32.0); 19 — сохранённые поиски и правила автоматизации (v1.31.0); 18 — очередь синхронизации и протоколы испытаний (v1.30.0); 17 — комплекты документов M09 и показатели M11 (v1.30.0); 16 — углубление M00–M13 (v1.30.0); 15 — корреляция/цепочка/архив M15; 2 — уведомления (v1.4.0), 3 — маршрут протокола (v1.5.0), 4 — поручения (v1.6.0), 5 — планирование совещаний (v1.10.0), 6 — участники совещания (v1.13.0), 7 — шаблоны протокола (v1.14.0), 8 — ход проведения (v1.15.0), 9 — права участия M16 (v1.17.0)
MIGRATIONS = {   # {версия: [SQL, ...]} — применяется по порядку при старте/обновлении
    2: [  # v1.4.0: центр уведомлений и напоминаний
        """CREATE TABLE IF NOT EXISTS notifications(
             id TEXT PRIMARY KEY, ts BIGINT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
             type TEXT NOT NULL, module TEXT NOT NULL, obj TEXT NOT NULL DEFAULT '', obj_id TEXT NOT NULL DEFAULT '',
             title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', channel TEXT NOT NULL DEFAULT 'web',
             status TEXT NOT NULL DEFAULT 'sent', error TEXT NOT NULL DEFAULT '', read_at BIGINT,
             dedupe TEXT NOT NULL UNIQUE)""",
        "CREATE INDEX IF NOT EXISTS ix_notif_user ON notifications(user_id, ts DESC)",
        """CREATE TABLE IF NOT EXISTS reminders(
             id TEXT PRIMARY KEY, owner_type TEXT NOT NULL, owner_id TEXT NOT NULL, user_id TEXT NOT NULL,
             offset_min INT NOT NULL, fire_at BIGINT NOT NULL, sent_at BIGINT, key TEXT NOT NULL UNIQUE,
             created_by TEXT, created_at BIGINT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS ix_reminders_fire ON reminders(fire_at) WHERE sent_at IS NULL",
    ],
    3: [  # v1.5.0: маршрут согласования и версии протокола (ТЗ M16 §2.9)
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS protocol JSONB NOT NULL DEFAULT '{}'",
    ],
    4: [  # v1.6.0: поручения совещаний (ТЗ M16 §2.10, техпроект §4.1)
        "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS directive JSONB NOT NULL DEFAULT '{}'",
        """CREATE TABLE IF NOT EXISTS meeting_tasks(
             id TEXT PRIMARY KEY, meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
             decision_id TEXT NOT NULL, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
             ts BIGINT NOT NULL, by_user TEXT, UNIQUE(decision_id, task_id))""",
        "CREATE INDEX IF NOT EXISTS ix_meeting_tasks_m ON meeting_tasks(meeting_id)",
        "CREATE INDEX IF NOT EXISTS ix_meeting_tasks_t ON meeting_tasks(task_id)",
    ],
    5: [  # v1.10.0: планирование совещаний (ТЗ M16 §2.5)
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS materials JSONB NOT NULL DEFAULT '[]'",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS projects JSONB NOT NULL DEFAULT '[]'",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS recurrence JSONB NOT NULL DEFAULT '{}'",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS plan_log JSONB NOT NULL DEFAULT '[]'",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS series_id TEXT NOT NULL DEFAULT ''",
        "CREATE INDEX IF NOT EXISTS ix_meetings_series ON meetings(series_id) WHERE series_id <> ''",
        "CREATE INDEX IF NOT EXISTS ix_meetings_date ON meetings(date)",
    ],
    6: [  # v1.13.0: участники совещания (ТЗ M16 §2.7, MTG-05) и подразделение в справочнике сотрудников
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS department TEXT NOT NULL DEFAULT ''",
        "UPDATE users SET department='Инженерное подразделение' WHERE department=''",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS participants JSONB NOT NULL DEFAULT '[]'",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS actual_composition JSONB NOT NULL DEFAULT '{}'",
    ],
    7: [  # v1.14.0: библиотека шаблонов протокола, реквизиты и черновик (ТЗ M16 §2.8, MTG-09/MTG-10)
        """CREATE TABLE IF NOT EXISTS templates(
             id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'Пользовательский',
             meet_types JSONB NOT NULL DEFAULT '[]', version INT NOT NULL DEFAULT 1,
             status TEXT NOT NULL DEFAULT 'Действует', is_default BOOLEAN NOT NULL DEFAULT FALSE,
             org TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
             blocks JSONB NOT NULL DEFAULT '[]', history JSONB NOT NULL DEFAULT '[]',
             author TEXT, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, updated_by TEXT)""",
        "CREATE INDEX IF NOT EXISTS ix_templates_status ON templates(status)",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS requisites JSONB NOT NULL DEFAULT '{}'",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS protocol_draft JSONB NOT NULL DEFAULT '{}'",
    ],
    8: [  # v1.15.0: рабочая форма проведения совещания (MTG-08) и материалы (MTG-07)
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS run JSONB NOT NULL DEFAULT '{}'",
    ],
    9: [  # v1.17.0: персональные роли участия и права M16 на совещании (ТТ-2 §2.14)
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS meet_roles JSONB NOT NULL DEFAULT '{}'",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS meet_rights JSONB NOT NULL DEFAULT '{}'",
    ],
    10: [
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS access_scope TEXT NOT NULL DEFAULT 'assigned'",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS access_projects JSONB NOT NULL DEFAULT '[]'",
    ],
    11: [  # v1.22.0: архив проектов и контрольные суммы файлов (BUG-005/006/007/011)
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS archived_at BIGINT",
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS archived_from TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE doc_versions ADD COLUMN IF NOT EXISTS sha256 TEXT NOT NULL DEFAULT ''",
    ],
    12: [  # v1.23.0: ревизии записей для оптимистичной блокировки (этап 3, конкурентное редактирование)
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE risks ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE meetings ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE time_entries ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE docs ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE calcs ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE templates ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE cal_events ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        "ALTER TABLE reports ADD COLUMN IF NOT EXISTS revision BIGINT NOT NULL DEFAULT 1",
        # Отбор поручений в SQL (PERF-01): реестры/отчёты M13/M15 не сканируют все задачи.
        "CREATE INDEX IF NOT EXISTS ix_tasks_directive ON tasks(code) WHERE type='directive'",
    ],
    13: [  # v1.26.0: расширяемая ролевая модель M14 (BUG-014) — пользовательские роли
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS custom_role TEXT",
    ],
}

MIGRATIONS[14] = [x.strip() for x in SCHEMA.split(';') if x.strip().startswith(('CREATE TABLE IF NOT EXISTS dashboards','CREATE TABLE IF NOT EXISTS metrics','CREATE INDEX IF NOT EXISTS ix_dashboards'))]
# Восстановление полного набора проверяет ссылки на COMMIT, в том числе циклы parent.
MIGRATIONS[14] += [
    "ALTER TABLE tasks ALTER CONSTRAINT tasks_parent_fkey DEFERRABLE INITIALLY IMMEDIATE",
    "ALTER TABLE tasks ALTER CONSTRAINT tasks_meeting_id_fkey DEFERRABLE INITIALLY IMMEDIATE",
    "ALTER TABLE tasks ALTER CONSTRAINT tasks_risk_id_fkey DEFERRABLE INITIALLY IMMEDIATE",
    "ALTER TABLE docs ALTER CONSTRAINT docs_task_id_fkey DEFERRABLE INITIALLY IMMEDIATE",
]

MIGRATIONS[15] = [
    "ALTER TABLE events ADD COLUMN IF NOT EXISTS seq BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE",
    "ALTER TABLE events ADD COLUMN IF NOT EXISTS correlation_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE events ADD COLUMN IF NOT EXISTS prev_hash TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE events ADD COLUMN IF NOT EXISTS hash TEXT NOT NULL DEFAULT ''",
    "CREATE INDEX IF NOT EXISTS ix_events_correlation ON events(correlation_id, seq)",
    """CREATE TABLE IF NOT EXISTS audit_archives(
         id TEXT PRIMARY KEY, created_at BIGINT NOT NULL, created_by TEXT NOT NULL,
         from_ts BIGINT NOT NULL, to_ts BIGINT NOT NULL, reason TEXT NOT NULL DEFAULT '',
         events JSONB NOT NULL DEFAULT '[]', sha256 TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_audit_archives_to ON audit_archives(to_ts DESC)",
]

# v1.30.0: реестры углублённых модулей M00–M13 и полный состав карточек предметных сущностей.
# DDL идемпотентен и совпадает с базовой схемой символ в символ (проверяется tests/schema_test.py).
_M17 = ('doc_kits', 'analytic_metrics')
_M18 = ('sync_ops', 'sys_protocols')
_M19 = ('search_saves', 'automation_rules', 'rule_runs')
_M20 = ('meeting_votes', 'cost_rates')
MIGRATIONS[16] = [x.strip() for x in DEEP_SCHEMA.split(';') if x.strip() and not any(t in x for t in _M17 + _M18 + _M19 + _M20)]
MIGRATIONS[17] = [x.strip() for x in DEEP_SCHEMA.split(';') if x.strip() and any(t in x for t in _M17)]
MIGRATIONS[18] = [x.strip() for x in DEEP_SCHEMA.split(';') if x.strip() and any(t in x for t in _M18)]
# v1.31.0: сквозной поиск (сохранённые поиски) и правила автоматизации с журналом срабатываний.
MIGRATIONS[19] = [x.strip() for x in DEEP_SCHEMA.split(';') if x.strip() and any(t in x for t in _M19)]
# v1.32.0: кворум и голосование по решениям совещаний (M16) и стоимостная модель (M11).
MIGRATIONS[20] = [x.strip() for x in DEEP_SCHEMA.split(';') if x.strip() and any(t in x for t in _M20)]

def migrate(db):
    """Миграции схемы БД (ТЗ §7.6: обновление выполняет миграции)."""
    conn = db.get()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT v FROM meta WHERE k='schema'")
            r = cur.fetchone(); cur_ver = int(r["v"]) if r else 0
            applied = []
            pending = [v for v in sorted(MIGRATIONS) if v > cur_ver]
            if pending and cur_ver > 0:
                # L-05: обновление схемы без копии «до миграции» не начинается —
                # иначе откат возможен только вручную и не всегда.
                path, _man = pre_migrate_backup(db, cur, cur_ver)
                LOG.info("Копия перед миграцией %s создана: %s", pending, path)
            for ver in sorted(MIGRATIONS):
                if ver > cur_ver:
                    for sql in MIGRATIONS[ver]: cur.execute(sql)
                    cur.execute("UPDATE meta SET v=%s WHERE k='schema'", (str(ver),))
                    applied.append(ver)
            n_chain = db.audit_backfill(cur)
            if n_chain: LOG.info("M15: построена цепочка целостности для %d прежних событий", n_chain)
            cur.execute("INSERT INTO settings(id,data) VALUES(1,%s) ON CONFLICT (id) DO NOTHING",
                        (psycopg2.extras.Json(default_settings()),))
            if cur.rowcount:
                LOG.info("БД: созданы настройки по умолчанию (матрица полномочий, справочники, пределы)")
            if applied:
                db.audit(cur, "TECH", "info", "system", "admin", "Миграции БД применены: %s" % applied, "БД", "", {"schema": max(applied), "auditBackfill": n_chain})
            conn.commit()
            return applied
    finally:
        db.put(conn)

def load_config(path=None):
    """Конфигурация supip.ini (рядом с EXE/скриптом). CLI и env имеют приоритет."""
    cfg = {"host": "0.0.0.0", "port": "8000",
           "dsn": "host=127.0.0.1 port=5432 dbname=supip user=supip password=supip",
           "cert": "", "key": "", "seed": "0", "profile": "production",
           "log_level": "INFO", "log_dir": "", "log_max_mb": "10", "log_keep": "5"}
    p = path or CONFIG_PATH
    if os.path.isfile(p):
        cp = configparser.ConfigParser()
        cp.read(p, encoding="utf-8")
        if cp.has_section("server"):
            for k in ("host", "port", "dsn", "cert", "key", "seed", "profile"):
                if cp.has_option("server", k): cfg[k] = cp.get("server", k)
        if cp.has_section("logs"):
            for k in ("log_level", "log_dir", "log_max_mb", "log_keep"):
                opt = k[4:]
                if cp.has_option("logs", opt): cfg[k] = cp.get("logs", opt)
    return cfg

# Стандартные пароли СУБД запрещены в рабочем профиле (ТЗ §7.4): проверка общая для
# запуска службы и мастера установки, чтобы ошибка выявлялась до изменения базы.
WEAK_DB_SECRETS = ("supip", "demo", "password")

def check_dsn_secret(dsn):
    for bad in WEAK_DB_SECRETS:
        if re.search(r"password=['\"]?%s['\"]?(\s|$)" % bad, dsn or ""):
            raise RpcError("Стандартный пароль PostgreSQL запрещён в рабочем профиле",
                           "Конфигурация", 500, "DEFAULT_SECRET")
    return True

def validate_runtime(cfg, host, cert, key):
    profile = cfg.get("profile", "production")
    if profile not in ("production", "demo"): raise RpcError("Профиль сервера: production или demo", "Конфигурация", 500, "BAD_PROFILE")
    if profile == "production":
        if not cert or not key: raise RpcError("Рабочий профиль требует --cert и --key (HTTPS)", "Конфигурация", 500, "HTTPS_REQUIRED")
        if not os.path.isfile(cert) or not os.path.isfile(key): raise RpcError("Сертификат или ключ HTTPS не найден", "Конфигурация", 500, "TLS_FILES")
        if cfg.get("seed") == "1": raise RpcError("Демо-данные запрещены в рабочем профиле", "Конфигурация", 500, "DEMO_SEED")
        check_dsn_secret(cfg.get("dsn", ""))
    elif host not in ("127.0.0.1", "::1", "localhost"):
        LOG.warning("Демо-профиль опубликован на %s: использовать только в изолированном испытательном контуре", host)
    return profile

def save_config(cfg, path=None):
    cp = configparser.ConfigParser()
    cp["server"] = {k: v for k, v in cfg.items() if not k.startswith("log_")}
    cp["logs"] = {"level": cfg.get("log_level", "INFO"), "dir": cfg.get("log_dir", ""),
                  "max_mb": str(cfg.get("log_max_mb", "10")), "keep": str(cfg.get("log_keep", "5"))}
    with open(path or CONFIG_PATH, "w", encoding="utf-8") as f:
        f.write("# СУП-ИП — конфигурация сервера (создана мастером установки)\n")
        f.write("# [logs] — файловые журналы: level=DEBUG|INFO|WARNING|ERROR, dir, max_mb, keep\n")
        cp.write(f)

def _gen_cert(cert_path, key_path, cn):
    """Самоподписанный сертификат для HTTPS ЛВС: cryptography → openssl → отказ."""
    try:
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
        now = datetime.datetime.utcnow()
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=825))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(cn), x509.DNSName("localhost")]), critical=False)
                .sign(key, hashes.SHA256()))
        with open(key_path, "wb") as f:
            f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
        with open(cert_path, "wb") as f: f.write(cert.public_bytes(serialization.Encoding.PEM))
        return True
    except ImportError:
        pass
    try:
        r = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-keyout", key_path, "-out", cert_path, "-days", "825", "-subj", "/CN=" + cn],
                           capture_output=True, timeout=60)
        return r.returncode == 0
    except Exception:
        return False

def _pg_ensure(dsn_super, app_db, app_user, app_pass, report):
    """Создание роли и БД приложения через суперпользователя PostgreSQL (идемпотентно)."""
    conn = psycopg2.connect(dsn_super)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (app_user,))
            if not cur.fetchone():
                cur.execute("CREATE USER %s PASSWORD %%s" % psycopg2.extensions.quote_ident(app_user, cur), (app_pass,))
                report.append("Роль PostgreSQL «%s» создана" % app_user)
            else:
                cur.execute("ALTER USER %s PASSWORD %%s" % psycopg2.extensions.quote_ident(app_user, cur), (app_pass,))
                report.append("Роль PostgreSQL «%s» существует (пароль обновлён)" % app_user)
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (app_db,))
            if not cur.fetchone():
                cur.execute("CREATE DATABASE %s OWNER %s" % (psycopg2.extensions.quote_ident(app_db, cur), psycopg2.extensions.quote_ident(app_user, cur)))
                report.append("База данных «%s» создана" % app_db)
            else:
                report.append("База данных «%s» существует" % app_db)
    finally:
        conn.close()

def install_app_pass(value):
    """Пароль роли БД для мастера установки: (пароль, заменён ли заданный).

    install.ini от установщика раньше содержал стандартный `app_pass=supip`; рабочий
    профиль такой пароль запрещает (DEFAULT_SECRET), и установка обрывалась. Теперь
    стандартный или слишком короткий пароль заменяется сгенерированным — он попадает
    в saved-конфигурацию, а в журнал нет."""
    v = (value or "").strip()
    if not v or v.lower() in WEAK_DB_SECRETS or len(v) < 12 or len(set(v)) < 4:
        return secrets.token_urlsafe(24), bool(v)
    return v, False


def install_abort(report, code, text):
    """Прервать установку с диагностикой: строка в setup.log, отчёт и понятный код возврата.

    Раньше часть отказов (например, пароль администратора не прошёл политику) только
    печаталась в консоль: журнал v1.37.0 обрывался на проверках площадки, и причину
    остановки установки установить было нельзя."""
    msg = "ОШИБКА: " + text
    report.append(msg)
    SETUP_LOG.error("%s", text)
    try:
        path = install_report_write(report)
        report.append("Отчёт: %s" % path)
    except Exception as e:  # отчёт — диагностика, а не условие установки
        SETUP_LOG.warning("Отчёт об установке не сохранён: %s", e)
    print("\n".join(report))
    return code


def install_report_write(lines):
    os.makedirs(DATA_DIR, exist_ok=True)
    p = os.path.join(DATA_DIR, "install-report.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write("СУП-ИП v%s — отчёт об установке (%s)\n\n" % (VERSION, datetime.datetime.now().strftime("%d.%m.%Y %H:%M:%S")))
        f.write("\n".join(lines) + "\n")
    return p

def ensure_initial_admin(db, password):
    password_policy(password)
    conn = db.get()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT id FROM users WHERE login='admin'")
            r = cur.fetchone()
            salt, h = pass_hash(password)
            if r:
                cur.execute("UPDATE users SET pass_salt=%s, pass_hash=%s, role='admin', blocked=FALSE WHERE id=%s", (salt,h,r["id"]))
                id_=r["id"]
            else:
                id_=uid("u")
                cur.execute("INSERT INTO users(id,login,name,role,position,department,pass_salt,pass_hash) VALUES(%s,'admin','Администратор','admin','Администратор','',%s,%s)", (id_,salt,h))
            cur.execute("DELETE FROM sessions WHERE user_id=%s", (id_,))
            db.audit(cur,"SECURITY","info","system","admin","Первичная настройка администратора","Пользователь",id_,{})
            conn.commit()
            return id_
    except Exception:
        conn.rollback(); raise
    finally: db.put(conn)

def preflight_paths():
    """Кандидаты расположения installer/preflight.py, в порядке поиска.

    В сборке PyInstaller `--onefile` поставка распаковывается в sys._MEIPASS, поэтому
    рядом с EXE модуля нет: сначала смотрим ресурсы EXE, затем каталог программы
    (офлайн-поставка и скриптовый запуск) и, наконец, каталог самого server.py."""
    cands = []
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        cands.append(os.path.join(meipass, "installer", "preflight.py"))
    cands.append(os.path.join(BASE_DIR, "installer", "preflight.py"))
    here = os.path.dirname(os.path.abspath(__file__))
    if here != BASE_DIR:
        cands.append(os.path.join(here, "installer", "preflight.py"))
    out = []
    for p in cands:
        if p not in out:
            out.append(p)
    return out


def load_preflight():
    """Загрузить проверки совместимости из installer/preflight.py (без установки пакета)."""
    import importlib.util
    paths = preflight_paths()
    path = next((p for p in paths if os.path.isfile(p)), None)
    if path is None:
        LOG.warning("Проверки совместимости: модуль не найден; искали: %s", ", ".join(paths))
        return None
    try:
        spec = importlib.util.spec_from_file_location("supip_preflight", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        LOG.info("Проверки совместимости загружены: %s", path)
        return mod
    except Exception as e:
        LOG.warning("Проверки совместимости не загружены: %s", e)
        return None

def preflight_run(opts):
    """(проверки, сводка) по правилам ТЗ §7.2. Без модуля — одна проверка-предупреждение."""
    pf = load_preflight()
    if pf is None:
        chk = [{"id": "preflight", "title": "Проверки совместимости", "level": "warn",
                "detail": "модуль installer/preflight.py отсутствует в поставке",
                "blocking": False}]
        return chk, {"total": 1, "ok": 0, "warn": 1, "error": 0, "blocking": 0,
                     "blocking_ids": [], "passed": True}
    checks = pf.collect(opts)
    return checks, pf.summarize(checks)

def preflight_lines(checks):
    pf = load_preflight()
    if pf is None:
        return ["[ПРЕДУПРЕЖДЕНИЕ] Проверки совместимости: модуль не найден"]
    return pf.format_lines(checks)

def run_preflight_cli(args, cfg):
    """Команда --preflight: отчёт по площадке установки (ТЗ §7.2) и код возврата."""
    opts = {"root": BASE_DIR, "target": BASE_DIR,
            "port": args.port or int(cfg.get("port") or 8443),
            "bind": args.host or cfg.get("host") or "0.0.0.0",
            "dsn": args.dsn or cfg.get("dsn") or "",
            "cert": args.cert or cfg.get("cert") or "",
            "key": args.key or cfg.get("key") or "",
            "allow_legacy_win10": bool(getattr(args, "allow_legacy_win10", False))}
    checks, summary = preflight_run(opts)
    if getattr(args, "preflight_json", False):
        print(json.dumps({"version": VERSION, "checks": checks, "summary": summary},
                         ensure_ascii=False, indent=1))
    else:
        print("%s v%s — проверки совместимости площадки установки (ТЗ §7.2)" % (APP_NAME, VERSION))
        print("\n".join(preflight_lines(checks)))
        print("\nИтог: проверок %(total)d · OK %(ok)d · предупреждений %(warn)d · ошибок %(error)d"
              % summary)
        if not summary["passed"]:
            print("Установку продолжать нельзя: " + ", ".join(summary["blocking_ids"]))
        print("Журнал: %s" % os.path.join(LOG_DIR, "supip.log"))
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "preflight.txt"), "w", encoding="utf-8") as f:
            f.write("СУП-ИП v%s — проверки совместимости (%s)\n\n" % (VERSION, datetime.datetime.now().strftime("%d.%m.%Y %H:%M:%S")))
            f.write("\n".join(preflight_lines(checks)) + "\n")
            f.write("\nИтог: %(total)d проверок, ошибок %(error)d, предупреждений %(warn)d\n" % summary)
    except Exception as e:
        LOG.warning("Отчёт предварительных проверок не сохранён: %s", e)
    LOG.info("Проверки совместимости: %(total)d · OK %(ok)d · предупреждений %(warn)d · ошибок %(error)d" % summary)
    return 0 if summary["passed"] else 2

def run_install(auto_path=None):
    """Мастер установки/настройки (ТЗ §7.3). Интерактивный или автоматический (--install-auto ini).
       Каждая строка отчёта сразу пишется в data/logs/setup.log — журнал сохраняется и при сбое."""
    if not LOG_STATE["ready"]: log_init()
    report = ReportList()
    SETUP_LOG.info("=== Мастер установки СУП-ИП v%s (режим: %s) ===", VERSION, "автоматический" if auto_path else "интерактивный")
    report.append("Версия: %s · Python %s · %s" % (VERSION, platform.python_version(), platform.platform()))
    print("=" * 64)
    print("  СУП-ИП v%s — мастер установки и настройки" % VERSION)
    print("=" * 64)
    auto = None
    if auto_path:
        cp = configparser.ConfigParser(); cp.read(auto_path, encoding="utf-8")
        auto = dict(cp["install"]) if cp.has_section("install") else {}
    def ask(key, prompt, default, secret=False):
        if auto is not None: return auto.get(key, default)
        suffix = " [%s]" % default if default else ""
        try:
            v = input("%s%s: " % (prompt, suffix)).strip()
        except EOFError:
            v = ""
        return v or default
    # 1. Проверка совместимости (ТЗ §7.2)
    if sys.platform == "win32":
        wv = sys.getwindowsversion()
        ok = wv.major >= 10
        report.append("ОС: Windows %d.%d x%s — %s" % (wv.major, wv.build, "64" if platform.machine().endswith("64") else "32", "совместима" if ok else "ТРЕБУЕТСЯ Windows 10/11 x64"))
        if not ok: return install_abort(report, 2, "требуется Windows 10/11 x64")
    else:
        report.append("ОС: %s (режим разработки; целевая платформа — Windows 10/11 x64)" % platform.system())
    free_gb = shutil.disk_usage(BASE_DIR).free / 2**30
    report.append("Свободно на диске: %.1f ГБ — %s" % (free_gb, "достаточно" if free_gb >= 1 else "МАЛО (<1 ГБ)"))
    if free_gb < 1: return install_abort(report, 2, "недостаточно дискового пространства (<1 ГБ)")
    # 2. Параметры
    pg_host = ask("pg_host", "Адрес PostgreSQL", "127.0.0.1")
    pg_port = ask("pg_port", "Порт PostgreSQL", "5432")
    pg_super = ask("pg_super", "Суперпользователь PostgreSQL", "postgres")
    pg_super_pass = ask("pg_super_pass", "Пароль суперпользователя PostgreSQL", "", secret=True)
    app_db = ask("app_db", "Имя БД приложения", "supip")
    app_user = ask("app_user", "Роль приложения", "supip")
    app_pass = ask("app_pass", "Пароль роли приложения", secrets.token_urlsafe(18))
    app_pass, app_pass_replaced = install_app_pass(app_pass)
    port = ask("port", "Порт веб-сервера", "8443" if sys.platform == "win32" else "8000")
    bind = ask("host", "Адрес прослушивания (0.0.0.0 — вся ЛВС)", "0.0.0.0")
    https = True  # рабочий профиль не допускает HTTP
    # 2а. Проверки совместимости площадки (ТЗ §7.2): версия и разрядность ОС, права,
    # возможность создания служб, компоненты, свободное место, порт, состав поставки.
    # Блокирующие расхождения останавливают мастер до любых изменений в БД.
    checks, pf = preflight_run({"root": BASE_DIR, "target": BASE_DIR, "port": port, "bind": bind,
                                "dsn": "", "allow_legacy_win10": bool(auto and auto.get("allow_legacy_win10") == "1")})
    report.append(" ")
    report.append("Проверки совместимости площадки установки (ТЗ §7.2):")
    for line in preflight_lines(checks):
        report.append("  " + line)
    report.append("Итог проверок: %(total)d · OK %(ok)d · предупреждений %(warn)d · ошибок %(error)d" % pf)
    if not pf["passed"]:
        report.append("ОШИБКА: установку продолжать нельзя (нет условий: %s)" % ", ".join(pf["blocking_ids"]))
        report.append("Отчёт: %s" % install_report_write(report))
        print("\n".join(report))
        return 2
    admin_pass = ask("admin_pass", "Пароль администратора приложения (логин admin)", "")
    try:
        password_policy(admin_pass)
    except RpcError as e:
        return install_abort(report, 2, "пароль администратора не принят политикой (%s). "
                                        "Задайте не короче 12 символов, буквы и цифры" % e)
    try:
        check_dsn_secret("host=%s port=%s dbname=%s user=%s password=%s" % (pg_host, pg_port, app_db, app_user, app_pass))
    except RpcError as e:
        return install_abort(report, 2, "конфигурация БД: %s. Задайте пароль роли приложения "
                                        "(app_pass), отличный от стандартного" % e)
    if app_pass_replaced:
        report.append("Пароль роли PostgreSQL: стандартный или короткий заменён сгенерированным "
                      "(сохранён в файле конфигурации)")
    # 3. Роль и БД
    dsn_super = "host=%s port=%s dbname=postgres user=%s password=%s" % (pg_host, pg_port, pg_super, pg_super_pass)
    try:
        _pg_ensure(dsn_super, app_db, app_user, app_pass, report)
    except Exception as e:
        SETUP_LOG.error("PostgreSQL: %s\n%s", e, traceback.format_exc())
        report.append("ОШИБКА PostgreSQL: %s" % e)
        report.append("Журнал настройки: %s" % os.path.join(LOG_DIR, "setup.log"))
        print("\n".join(report)); print("\nПроверьте, что служба PostgreSQL запущена и пароль суперпользователя верен.")
        install_report_write(report); return 3
    # 4. Схема, миграции, демо-данные
    dsn = "host=%s port=%s dbname=%s user=%s password=%s" % (pg_host, pg_port, app_db, app_user, app_pass)
    db = DB(dsn)
    applied = migrate(db)
    report.append("Схема БД создана/проверена (версия %d)%s" % (SCHEMA_VERSION, "; миграции: %s" % applied if applied else ""))
    seeded = False  # production: пустая БД, демо-набор не создаётся
    report.append("Демо-данные: отключены (рабочий профиль)")
    tpl_added = ensure_base_templates(db)
    report.append("Библиотека шаблонов протокола: %s" % ("создано базовых шаблонов — %d" % tpl_added if tpl_added else "базовые шаблоны присутствуют"))
    # 5. Первичный администратор: отдельная учётная запись, без демо-набора.
    ensure_initial_admin(db, admin_pass)
    report.append("Учётная запись администратора: admin (пароль задан мастером)")
    # 6. Файловое хранилище
    os.makedirs(FILES_DIR, exist_ok=True)
    os.makedirs(os.path.join(DATA_DIR, "backups"), exist_ok=True)
    report.append("Файловое хранилище: %s" % FILES_DIR)
    # 7. HTTPS
    cert = key = ""
    if https:
        cert_dir = os.path.join(DATA_DIR, "cert"); os.makedirs(cert_dir, exist_ok=True)
        cert, key = os.path.join(cert_dir, "cert.pem"), os.path.join(cert_dir, "key.pem")
        if not (os.path.isfile(cert) and os.path.isfile(key)):
            cn = ask("cn", "Имя сервера для сертификата (CN)", platform.node() or "supip-server")
            if _gen_cert(cert, key, cn):
                report.append("HTTPS: самоподписанный сертификат создан (%s)" % cert)
            else:
                report.append("ОШИБКА HTTPS: сертификат не создан; запуск рабочего профиля запрещён")
                install_report_write(report); return 5
        else:
            report.append("HTTPS: использован существующий сертификат")
    else:
        report.append("HTTPS: отключён мастером (включите: --cert/--key или supip.ini)")
    # 7a. Проверка итоговой конфигурации теми же правилами, что применяет служба при запуске:
    # слабый пароль БД или отсутствие TLS должны выявляться мастером, а не аварийным
    # завершением службы уже после «успешной» установки.
    try:
        validate_runtime({"profile": "production", "seed": "0", "dsn": dsn}, bind, cert, key)
        report.append("Проверка конфигурации: рабочий профиль допустим (TLS, пароль БД)")
    except RpcError as e:
        report.append("ОШИБКА конфигурации: %s" % e)
        report.append("Исправьте параметры (app_pass — не стандартный пароль) и повторите установку")
        print("\n".join(report))
        install_report_write(report)
        return 2
    # 8. Конфигурация
    cfg = {"host": bind, "port": str(port), "dsn": dsn, "cert": cert, "key": key, "seed": "0", "profile": "production",
           "log_level": LOG_STATE["level"], "log_dir": LOG_DIR}
    save_config(cfg)
    report.append("Конфигурация сохранена: %s" % CONFIG_PATH)
    report.append("Файловые журналы: %s (уровень %s)" % (LOG_DIR, LOG_STATE["level"]))
    # 9. Брандмауэр и служба (Windows)
    service_started = False
    service_requested = False
    if sys.platform == "win32":
        try:
            r = subprocess.run(["netsh", "advfirewall", "firewall", "add", "rule", "name=SUP-IP",
                                "dir=in", "action=allow", "protocol=TCP", "localport=%s" % port], capture_output=True, timeout=30)
            report.append("Брандмауэр: правило для TCP %s — %s" % (port, "добавлено" if r.returncode == 0 else "не добавлено (нужны права администратора)"))
        except Exception as e:
            report.append("Брандмауэр: %s" % e)
        if ask("service", "Установить службу Windows с автозапуском (1/0)", "1") in ("1", "да", "yes"):
            service_requested = True
            rc = service_command("install", cfg)
            service_started = rc == 0
            state = service_state_text(service_state())
            report.append("Служба Windows: %s" % ("установлена и запущена (состояние: %s)" % state if rc == 0
                                                  else "НЕ ЗАПУЩЕНА (состояние: %s) — см. вывод выше и журнал %s"
                                                       % (state, os.path.join(LOG_DIR, "supip.log"))))
            if rc != 0:
                SETUP_LOG.error("Служба Windows не поднята: состояние %s", state)
    else:
        report.append("Служба Windows: пропущено (не Windows); используйте systemd/run.sh")
    # 10. Проверка работоспособности
    conn = db.get()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1"); cur.fetchone()
        conn.commit(); report.append("Проверка БД: соединение OK")
    finally:
        db.put(conn)
    scheme = "https" if cert else "http"
    probe_host = "127.0.0.1" if bind in ("0.0.0.0", "", "::") else bind
    if service_started:
        ready, info = wait_server_ready(scheme, probe_host, int(port), wait_s=40)
        if ready:
            report.append("Проверка запуска сервера: отвечает %s://%s:%s/api/health · версия %s · БД %s"
                          % (scheme, probe_host, port, info.get("version", "?"), info.get("db", "?")))
            SETUP_LOG.info("Служба поднята: сервер отвечает на %s://%s:%s", scheme, probe_host, port)
        else:
            report.append("Проверка запуска сервера: НЕТ ОТВЕТА за 40 с (%s). Проверьте службу командой "
                          "sc query SUP-IP и журнал %s" % (info.get("error", "нет ответа"), os.path.join(LOG_DIR, "supip.log")))
            SETUP_LOG.warning("Служба установлена, но сервер не ответил за 40 с: %s", info.get("error"))
    else:
        ready, info = server_health_probe(scheme, probe_host, int(port))
        report.append("Проверка запуска сервера: %s" % (
            "сервер уже отвечает (%s://%s:%s)" % (scheme, probe_host, port) if ready
            else "пропущено — служба не устанавливалась; запустите сервер и проверьте: SUP-IP.exe --health"))
    try:
        probe = socket_bind_probe(bind, int(port))
        report.append(port_status_line(port, probe, ready))
    except Exception as e:
        report.append("Проверка порта: %s" % e)
    report.append("")
    rc = setup_exit_code(service_requested, service_started, ready)
    if rc:
        report.append("ВНИМАНИЕ: настройка выполнена, но сервер не поднялся (код %d). Разбор: %s и %s"
                      % (rc, os.path.join(LOG_DIR, "setup.log"), os.path.join(LOG_DIR, "supip.log")))
        report.append("Действия: SUP-IP.exe --service status · SUP-IP.exe --service start · SUP-IP.exe --health")
    report.append("ГОТОВО. Запуск: %s" % ("SUP-IP.exe (служба)" if sys.platform == "win32" else "python3 server.py"))
    report.append("Клиенты в ЛВС: %s://<IP-этого-ПК>:%s" % (scheme, port))
    report.append("Вход: admin / (пароль мастера)")
    report.append("Журнал настройки: %s" % os.path.join(LOG_DIR, "setup.log"))
    p = install_report_write(report)
    print("\n".join(report))
    print("\nОтчёт об установке: %s" % p)
    if rc:
        SETUP_LOG.warning("=== Настройка завершена, но сервер не отвечает (код %d) ===", rc)
    else:
        SETUP_LOG.info("=== Установка завершена успешно ===")
    return rc

def recent_log_errors(limit=5):
    """Последние строки ERROR/CRITICAL из файлового журнала (ТЗ §7.4: журналирование ошибок)."""
    import glob
    out = []
    try:
        files = sorted(glob.glob(os.path.join(LOG_DIR, "supip.log*")))
        for path in files[-2:]:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if " ERROR " in line or " CRITICAL " in line:
                            out.append(line.strip()[:200])
            except OSError:
                continue
    except Exception:
        return []
    return out[-limit:]

def server_health_probe(scheme, host, port, timeout=3):
    """Проверка фактического ответа сервера (/api/health). Самоподписанный сертификат мастера
       не проверяется по доверию — важен сам факт ответа службы."""
    url = "%s://%s:%s/api/health" % (scheme, host or "127.0.0.1", port)
    try:
        if scheme == "https":
            ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
            r = urllib.request.urlopen(url, timeout=timeout, context=ctx)
        else:
            r = urllib.request.urlopen(url, timeout=timeout)
        j = json.loads(r.read().decode("utf-8"))
        if j.get("ok"): return True, j
        return False, {"error": "сервер ответил, но состояние не OK", "url": url}
    except Exception as e:
        return False, {"error": str(e), "url": url}

def wait_server_ready(scheme, host, port, wait_s=40, interval=1.0):
    """Служба Windows поднимается асинхронно: ждём фактического ответа сервера (ТЗ §7, §15)."""
    deadline = time.time() + max(1, wait_s)
    okk, info = server_health_probe(scheme, host, port)
    while not okk and time.time() < deadline:
        time.sleep(interval)
        okk, info = server_health_probe(scheme, host, port)
    return okk, info

def port_status_line(port, free, ready):
    """Однозначная трактовка состояния порта: занят своей службой — это норма, а не ошибка."""
    if ready:
        return ("Проверка порта %s: занят службой СУП-ИП (ожидаемо)" % port if not free
                else "Проверка порта %s: сервер отвечает (состояние порта подтверждено ответом)" % port)
    return ("Проверка порта %s: свободен — сервер НЕ запущен (служба не подняла порт)" % port if free
            else "Проверка порта %s: ЗАНЯТ другим процессом — освободите порт или измените supip.ini" % port)

def socket_bind_probe(bind, port):
    """Проверка занятости порта. На Windows SO_REUSEADDR разрешает связывание уже занятого
       порта, поэтому проба всегда сообщала «свободен» — используем исключительный режим."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((bind if bind != "0.0.0.0" else "", port)); return True
    except OSError:
        return False
    finally:
        s.close()

def selftest():
    """Проверка целостности поставки без обращения к БД (ТЗ §15.3: испытания установки).
       Используется сборкой EXE и мастером установки: SUP-IP.exe --selftest."""
    ok = True
    if not LOG_STATE["ready"]: log_init()
    SETUP_LOG.info("=== Самотестирование поставки СУП-ИП v%s ===", VERSION)
    print("СУП-ИП %s — самотестирование поставки" % VERSION)
    idx = os.path.join(STATIC_DIR, "index.html")
    try:
        size = os.path.getsize(idx)
        body = open(idx, encoding="utf-8").read(4096)
        good = size > 100_000 and "<html" in body.lower()
        print("  Веб-клиент static/index.html: %s (%.0f КБ)" % ("OK" if good else "ПОВРЕЖДЁН", size / 1024))
        ok = ok and good
    except Exception as e:
        print("  Веб-клиент: ОШИБКА %s" % e); ok = False
    print("  psycopg2: OK (%s)" % psycopg2.__version__)
    for mod, need, why in (("cryptography", False, "HTTPS без openssl"),
                           ("win32serviceutil", sys.platform == "win32", "служба Windows"),
                           ("docgen", False, "экспорт DOCX/XLSX/PDF")):
        try:
            __import__(mod); print("  %s: OK — %s" % (mod, why))
        except ImportError:
            print("  %s: %s — %s" % (mod, "ОШИБКА" if need else "нет (необязательно)", why))
            ok = ok and not need
    if docgen is not None:
        av = docgen.available()
        print("  Форматы документов: %s" % ", ".join(k.upper() for k, v in av.items() if v))
        # L-06: проверяется не только наличие шрифтов, но и совпадение с эталоном
        # (SHA-256): иной файл меняет метрики и вид PDF.
        fr = docgen.font_report()
        if not fr["pdf"]:
            print("  Шрифты assets/fonts: ОШИБКА — PDF недоступен (нет: %s)"
                  % ", ".join(fr["missing"])); ok = False
        elif not fr["ok"]:
            print("  Шрифты assets/fonts: ВНИМАНИЕ — отличаются от эталона: %s"
                  % ", ".join(fr["changed"]))
        else:
            print("  Шрифты assets/fonts: OK — эталон DejaVu, SHA-256 совпадает")
        for warn in fr.get("warnings") or ():
            print("  Шрифты: ВНИМАНИЕ — %s" % warn)
    try:
        os.makedirs(FILES_DIR, exist_ok=True)
        probe = os.path.join(FILES_DIR, ".selftest")
        open(probe, "w").write("ok"); os.remove(probe)
        print("  Каталог данных: OK (%s)" % DATA_DIR)
    except Exception as e:
        print("  Каталог данных: ОШИБКА %s" % e); ok = False
    print("ИТОГ: %s" % ("поставка исправна" if ok else "ЕСТЬ ОШИБКИ"))
    print("Журнал: %s" % os.path.join(LOG_DIR, "setup.log"))
    SETUP_LOG.info("Самотестирование: %s", "поставка исправна" if ok else "ЕСТЬ ОШИБКИ")
    return 0 if ok else 1

# ---------------- Служба Windows (ТЗ §7.4: автозапуск, контролируемый перезапуск) ----------------
SVC_NAME = "SUP-IP"
SVC_DISPLAY = "СУП-ИП — сервер управления проектами"
SVC_DESC = "СУП-ИП: веб-сервер управления проектами инженерного подразделения (PostgreSQL)"
SVC_STATES = {1: "остановлена", 2: "запускается", 3: "останавливается", 4: "работает",
              5: "продолжает запуск", 6: "продолжает остановку", 7: "приостановлена"}

def _svc_code(e):
    """Код ошибки Windows из исключения pywin32: (1073, 'CreateService', '…') → 1073."""
    c = getattr(e, "winerror", None)
    if isinstance(c, int): return c
    m = re.search(r"\((\d+),", str(e))
    if m: return int(m.group(1))
    m = re.search(r"\b(1056|1060|1062|1073)\b", str(e))
    return int(m.group(1)) if m else None

def _svc_absent(e):
    """Служба не установлена (winerror 1060) — для stop/remove это штатная ситуация."""
    return _svc_code(e) == 1060

def _svc_exists(e):
    """Служба уже установлена (winerror 1073) — при обновлении её нужно перенастроить, а не падать."""
    return _svc_code(e) == 1073

def _svc_running(e):
    """Служба уже запущена (winerror 1056) — для start это штатная ситуация."""
    return _svc_code(e) == 1056

def _svc_stopped(e):
    """Служба не запущена (winerror 1062) — для stop это штатная ситуация."""
    return _svc_code(e) == 1062

def service_state(name=SVC_NAME):
    """Состояние службы Windows (число win32service.SERVICE_*), None — службы нет или не Windows."""
    if sys.platform != "win32": return None
    try:
        import win32serviceutil
        return int(win32serviceutil.QueryServiceStatus(name)[1])
    except Exception:
        return None

def service_state_text(state):
    return SVC_STATES.get(state, "не установлена" if state is None else "состояние %s" % state)

def service_install(exe, exe_args):
    """Установка службы с автозапуском; при обновлении поверх прежней версии служба
       уже существует (CreateService → 1073) — она перенастраивается на новый EXE и запускается.
       Возвращает (код, пояснение для отчёта)."""
    import win32serviceutil, win32service
    name = SVC_NAME
    binpath = '"%s" %s' % (exe, exe_args)
    existed = False
    try:
        win32serviceutil.InstallService(None, name, SVC_DISPLAY,
                                        startType=win32service.SERVICE_AUTO_START,
                                        exeName=exe, exeArgs=exe_args, description=SVC_DESC)
        LOG.info("Служба Windows: создана (%s)", binpath)
    except Exception as e:
        if not _svc_exists(e):
            LOG.error("Служба Windows: установка отклонена: %s", e)
            hint = " Запустите установщик от имени администратора." if _svc_code(e) == 5 else ""
            print("Служба: %s.%s" % (e, hint))
            return 1, "не установлена: %s" % e
        existed = True
        LOG.info("Служба Windows: уже установлена (1073) — обновляю конфигурацию на %s", binpath)
    if existed:
        # sc config понимает путь с пробелами и обновляет автозапуск у существующей службы
        for args, what in ((["sc", "config", name, "binPath=", binpath, "start=", "auto"], "путь и автозапуск"),
                           (["sc", "description", name, SVC_DESC], "описание")):
            r = subprocess.run(args, capture_output=True)
            if r.returncode != 0:
                out = (r.stdout or b"").decode("cp866", "replace") + (r.stderr or b"").decode("cp866", "replace")
                LOG.error("Служба Windows: не удалось обновить %s (код %s): %s", what, r.returncode, out.strip())
                print("Служба: не удалось обновить %s (sc, код %s)" % (what, r.returncode))
                return 1, "не обновлена: %s" % what
        LOG.info("Служба Windows: конфигурация обновлена (%s)", binpath)
    subprocess.run(["sc", "failure", name, "reset=", "86400", "actions=", "restart/5000/restart/5000/restart/5000"],
                   capture_output=True)
    if existed and service_state() == 4:          # служба уже работает — перезапуск на новый EXE
        try:
            win32serviceutil.StopService(name)
            LOG.info("Служба Windows: остановлена для перезапуска новой версии")
        except Exception as e:
            if not _svc_stopped(e): LOG.warning("Служба Windows: остановка перед перезапуском: %s", e)
    try:
        win32serviceutil.StartService(name)
    except Exception as e:
        if _svc_running(e):
            LOG.info("Служба Windows: уже запущена (1056)")
        else:
            LOG.error("Служба Windows: запуск отклонён: %s", e)
            print("Служба: %s" % e)
            return 1, "установлена, но не запустилась: %s" % e
    deadline = time.time() + 20
    st = service_state()
    while st not in (4, 1) and time.time() < deadline:
        time.sleep(1); st = service_state()
    note = ("обновлена (уже была установлена)" if existed else "установлена") + ", состояние: " + service_state_text(st)
    LOG.info("Служба Windows: %s", note)
    if st != 4:
        print("Служба: %s. Журнал: %s" % (note, os.path.join(LOG_DIR, "supip.log")))
        return 1, note
    print("Служба: %s." % note)
    return 0, note

def health_exit_code(db_ok, files_ok, server_ready):
    """Код возврата --health: 0 — всё исправно, 1 — БД/хранилище неисправны,
       4 — сервер не отвечает (служба не поднята). Ложный «успех» скрывать нельзя (ТЗ §15)."""
    if not (db_ok and files_ok): return 1
    return 0 if server_ready else 4

def setup_exit_code(service_requested, service_started, server_ready):
    """Код возврата мастера настройки: 4 — служба запрошена, но сервер не поднялся."""
    if not service_requested: return 0
    if not service_started: return 4
    return 0 if server_ready else 4

def service_command(action, cfg=None):
    if not LOG_STATE["ready"]: log_init()
    LOG.info("Служба Windows: команда '%s'", action)
    if sys.platform != "win32":
        print("Служба Windows доступна только на Windows. На Linux используйте systemd или run.sh."); return 1
    try:
        import win32serviceutil, win32service, servicemanager  # noqa
    except ImportError:
        print("Для службы нужен pywin32: python -m pip install pywin32 (входит в EXE-сборку)."); return 1
    name = SVC_NAME
    exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(sys.argv[0])
    exe_args = '--service run --config "%s"' % CONFIG_PATH
    if action == "install":
        rc, _note = service_install(exe, exe_args)
        return rc
    if action == "status":
        st = service_state()
        print("Служба Windows: %s" % service_state_text(st))
        return 0 if st == 4 else 4
    if action == "remove":
        try:
            try: win32serviceutil.StopService(name)
            except Exception: pass
            win32serviceutil.RemoveService(name); return 0
        except Exception as e:
            if _svc_absent(e):
                LOG.info("Служба Windows не установлена — удаление не требуется")
                print("Служба не установлена — удаление не требуется."); return 0
            print("Служба: %s" % e); return 1
    if action in ("start", "stop", "restart"):
        try:
            if action == "restart":
                try: win32serviceutil.StopService(name)
                except Exception as e:
                    if not (_svc_absent(e) or _svc_stopped(e)): raise
                win32serviceutil.StartService(name)
            elif action == "start": win32serviceutil.StartService(name)
            else: win32serviceutil.StopService(name)
            LOG.info("Служба Windows: команда '%s' выполнена (состояние: %s)", action, service_state_text(service_state()))
            return 0
        except Exception as e:
            if _svc_absent(e) and action in ("stop", "restart"):
                LOG.info("Служба Windows не установлена — остановка не требуется")
                print("Служба не установлена — остановка не требуется."); return 0
            if _svc_running(e) and action in ("start", "restart"):
                LOG.info("Служба Windows уже запущена — повторный запуск не требуется")
                print("Служба уже запущена."); return 0
            if _svc_stopped(e) and action == "stop":
                LOG.info("Служба Windows не запущена — остановка не требуется")
                print("Служба не запущена — остановка не требуется."); return 0
            print("Служба: %s" % e); return 1
    if action == "run":
        import servicemanager, win32serviceutil
        cfg = cfg or load_config()
        class SupipService(win32serviceutil.ServiceFramework):
            _svc_name_ = name
            _svc_display_name_ = "СУП-ИП — сервер управления проектами"
            def SvcStop(self):
                self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
                LOG.info("Служба Windows: получен запрос остановки")
                if self._srv: threading.Thread(target=self._srv.shutdown, daemon=True).start()
            def SvcDoRun(self):
                self._srv = None
                # Диспетчер служб останавливает процесс, если запуск не подтверждён за 30 с:
                # сообщаем о работе сразу, тяжёлую инициализацию выполняем следом.
                try: self.ReportServiceStatus(win32service.SERVICE_RUNNING)
                except Exception: pass
                log_init(cfg.get("log_level"), cfg.get("log_dir"),
                         float(cfg.get("log_max_mb") or 10), int(cfg.get("log_keep") or 5))
                LOG.info("Служба Windows: запуск сервера СУП-ИП v%s", VERSION)
                try:
                    db = DB(cfg["dsn"])
                    migrate(db)
                    validate_runtime(cfg, cfg["host"], cfg["cert"] or None, cfg["key"] or None)
                    if cfg.get("profile") == "demo" and cfg.get("seed") == "1": seed(db)
                    ensure_base_templates(db)
                    App.db = db
                    srv = Server((cfg["host"], int(cfg["port"])), App)
                    if cfg.get("cert") and cfg.get("key"):
                        global TLS_ON
                        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                        ctx.load_cert_chain(cfg["cert"], cfg["key"])
                        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
                        TLS_ON = True
                    self._srv = srv
                    threading.Thread(target=notification_worker, args=(db,), daemon=True).start()
                    LOG.info("Служба Windows: сервер слушает %s:%s", cfg["host"], cfg["port"])
                    srv.serve_forever()
                except Exception as e:
                    LOG.critical("Служба Windows: аварийное завершение: %s\n%s", e, traceback.format_exc())
                    servicemanager.LogErrorMsg("СУП-ИП: %s (журнал: %s)" % (e, os.path.join(LOG_DIR, "supip.log")))
        servicemanager.PrepareToHostSingle(SupipService)
        servicemanager.StartServiceCtrlDispatcher()
        return 0
    print("Неизвестное действие службы: %s" % action); return 1

if BASE_DIR not in sys.path: sys.path.insert(0, BASE_DIR)
import dashboards
dashboards.init(globals())
# Углубление функциональных модулей M01–M13 (ТТ-2): общий слой + модульные расширения
RULES_TICK = None
import deepcore, deep_plan, deep_res, deep_ctrl, deep_labor, deep_docs, deep_reports, deep_cal, deep_files, deep_calc, deep_analytics, deep_sync, deep_sys
import deep_search, deep_rules, deep_vote, deep_cost
deepcore.init(globals())
for _deep in (deep_plan, deep_res, deep_ctrl, deep_labor, deep_docs, deep_reports, deep_cal, deep_files, deep_calc, deep_analytics, deep_sync, deep_sys, deep_search, deep_rules, deep_vote, deep_cost):
    _deep.init(globals())
    READ_ACTIONS.update(_deep.READS)
STATE_EXTENSIONS.append(deepcore.state_collections)
READ_ACTIONS.update({"admin.services","admin.assignment.history","admin.settings.history","admin.sessions","admin.org","admin.modules","audit.search","audit.chain","audit.archives","dashboard.catalog","dashboard.get","dashboard.preview","dashboard.versions","dashboard.diagnostics","metric.catalog","metric.list","metric.evaluate","protocol.card"})

if __name__ == "__main__":
    main()


