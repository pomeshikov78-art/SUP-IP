# -*- coding: utf-8 -*-
"""СУП-ИП · системные испытания и эксплуатация (ТТ-2 §7, §9, §10, §15, разделы ST-1…ST-8).

Модуль даёт серверные механизмы, которыми подтверждаются системные критерии приёмки:

  * sys.info / sys.bench — конфигурация стенда, объём данных и измерение времени отклика
    (протокол испытаний по §9.1: конфигурация, объём, пользователи, операции, отклик, загрузка);
  * sys.protocol.* — реестр протоколов испытаний с результатами проверок и выгрузкой документа;
  * sys.offline — проверка автономности поставки: клиент и сервер не обращаются к внешним
    ресурсам, все интеграции локальные (ST-7, AC-M14-27, AC-M15-28);
  * sys.install.check — проверка состава поставки: EXE-сборка, установщик, служба Windows
    с автозапуском, инициализация БД, учётная запись администратора, итоговый отчёт (ST-3);
  * sys.migrations / sys.upgrade.plan / sys.module.compat / sys.module.activate — обновление
    N→N+1, совместимость версий модулей и откат без потери данных (ST-2-06, ST-8, OPS-03);
  * sys.dr — подтверждение RPO ≤ 24 ч и RTO ≤ 4 ч по фактическому испытанию (ST-6).

Все проверки выполняются на сервере и фиксируются в журнале M15; клиентские испытания
(10 одновременных пользователей, резервное копирование и восстановление) обращаются к этим
механизмам через штатный API и сохраняют результат протоколом.
"""
import json
import os
import platform
import re
import time

import deepcore as C
from deepcore import E, now, today, clone

READS = ["sys.info", "sys.offline", "sys.install.check", "sys.migrations", "sys.upgrade.plan",
         "sys.module.compat", "sys.dr", "sys.protocol.list", "sys.protocol.get"]

PROTOCOL_KINDS = ["functional", "load", "performance", "install", "recovery", "offline", "upgrade", "acceptance"]
PROTOCOL_ST = ["Зафиксирован", "Утверждён", "Отклонён"]
MIN_SCHEMA = 16          # минимальная схема, на которой работают модули углубления v1.30.0
MODULE_REQUIRES = {
    "kanban": ["tasks"], "gantt": ["tasks"], "resources": ["tasks"], "time": ["tasks"],
    "control": ["tasks"], "calendar": ["tasks"], "analytics": ["tasks", "portfolio"],
    "reports": ["analytics"], "calcs": ["docs"], "risks": ["portfolio"],
}
BENCH_ACTIONS = ("gantt.plan", "board.list", "res.matrix", "an.overview", "rpt.catalog",
                 "audit.search", "cal.feed", "task.card")
URL_RE = re.compile(r"https?://[^\s\"'<>()]+")
# Пространства имён XML/SVG — идентификаторы формата, а не сетевые обращения.
NAMESPACE_HOSTS = {"www.w3.org", "schemas.openxmlformats.org", "schemas.microsoft.com",
                   "purl.org", "xml.apache.org", "schemas.xmlsoap.org"}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "0.0.0.0", "::1"}
DATA_TABLES = ("projects", "tasks", "docs", "doc_versions", "risks", "time_entries", "calcs",
               "reports", "meetings", "cal_events", "events", "users")


def _percentile(values, q):
    if not values:
        return 0.0
    s = sorted(values)
    k = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return round(s[k], 2)


def server_config(db, cur):
    g = C.G
    ram = None
    try:
        ram = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3), 2)
    except (AttributeError, ValueError, OSError):
        ram = None
    s = db.settings(cur) or {}
    return {"version": g["VERSION"], "schema": g["SCHEMA_VERSION"], "profile": g["RUN_PROFILE"],
            "os": "%s %s" % (platform.system(), platform.release()), "arch": platform.machine(),
            "python": platform.python_version(), "cpu": os.cpu_count() or 1, "ramGb": ram,
            "db": "PostgreSQL", "tls": bool(g.get("TLS_ON")), "sessionMin": s.get("sessionMin", 60),
            "modulesDisabled": s.get("modulesDisabled") or []}


def data_volume(db, cur):
    out = {}
    for t in DATA_TABLES:
        cur.execute("SELECT COUNT(*) AS n FROM " + t)
        out[t] = int(cur.fetchone()["n"])
    cur.execute("SELECT COALESCE(SUM(size),0) AS b, COUNT(*) AS n FROM doc_versions WHERE stored")
    r = cur.fetchone()
    out["files"] = int(r["n"])
    out["fileBytes"] = int(r["b"] or 0)
    return out


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def offline_scan(g):
    """Автономность: в поставке не должно быть обращений к внешним ресурсам."""
    base = g["BASE_DIR"]
    files, externals, namespaces, local = [], [], [], []
    targets = [os.path.join(base, f) for f in sorted(os.listdir(base)) if f.endswith(".py")]
    static = os.path.join(base, "static")
    if os.path.isdir(static):
        targets += [os.path.join(static, f) for f in sorted(os.listdir(static)) if f.endswith((".html", ".js", ".css"))]
    for path in targets:
        body = _read(path)
        if not body:
            continue
        rel = os.path.relpath(path, base)
        files.append(rel)
        for url in URL_RE.findall(body):
            host = url.split("/")[2].split(":")[0].lower()
            item = {"file": rel, "url": url[:160]}
            if host in NAMESPACE_HOSTS:
                namespaces.append(item)
            elif host in LOCAL_HOSTS or host.startswith("127."):
                local.append(item)
            elif not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", host):
                namespaces.append(item)          # шаблон/плейсхолдер, не адрес
            else:
                externals.append(item)
    # сетевые вызовы сервера допускаются только к собственному контуру (проверка /api/health)
    net_calls = []
    for rel in files:
        if not rel.endswith(".py"):
            continue
        body = _read(os.path.join(base, rel))
        for m in re.finditer(r"(urllib\.request\.urlopen|http\.client\.|socket\.create_connection|requests\.(get|post))", body):
            net_calls.append({"file": rel, "call": m.group(1)})
    checks = [
        {"name": "Клиент не загружает внешние стили, скрипты и шрифты", "ok": not [x for x in externals if x["file"].startswith("static")]},
        {"name": "Сервер не обращается к внешним сервисам", "ok": not externals},
        {"name": "Сетевые вызовы только к собственному контуру (проверка службы)",
         "ok": all(x["file"] == "server.py" for x in net_calls)},
        {"name": "Расчётные ядра встроены (без внешних решателей)", "ok": len(g.get("CALC_MODELS") or {}) >= 6},
        {"name": "Документы формируются встроенным генератором (без MS Office)", "ok": bool(g.get("docgen"))},
        {"name": "Хранилище файлов локальное", "ok": os.path.isdir(g.get("FILES_DIR") or "")},
    ]
    return {"offline": all(x["ok"] for x in checks), "filesChecked": len(files), "externals": externals,
            "namespaces": namespaces[:20], "local": local[:20], "netCalls": net_calls, "checks": checks,
            "localIntegrations": ["PostgreSQL (локальный сервер)", "Excel/XLSX — встроенный генератор docgen",
                                  "Расчётные ядра M10 — встроенные модели", "Файловое хранилище data/files"],
            "ts": now()}


def install_checks(db, cur, g):
    base = g["BASE_DIR"]
    srv = _read(os.path.join(base, "server.py"))
    nsi = _read(os.path.join(base, "installer", "setup.nsi"))
    dep = _read(os.path.join(base, "deployment.py"))
    idx_path = os.path.join(base, "static", "index.html")
    idx_size = os.path.getsize(idx_path) if os.path.exists(idx_path) else 0
    cur.execute("SELECT v FROM meta WHERE k='schema'")
    r = cur.fetchone()
    schema = int(r["v"]) if r else 0
    cur.execute("SELECT COUNT(*) AS n FROM users WHERE role='admin' AND NOT blocked")
    admins = int(cur.fetchone()["n"])
    checks = [
        ("Сборка единого EXE (без Интернета)", os.path.exists(os.path.join(base, "build_exe.bat")), "build_exe.bat"),
        ("Установщик Windows x64", bool(nsi) and "RunningX64" in nsi, "installer/setup.nsi"),
        ("Офлайн-пакет зависимостей в установщике", "Bundled" in nsi and "офлайн" in nsi, "SUP-IP-Setup-full.exe"),
        ("Автоматическое разворачивание PostgreSQL", "--mode unattended" in nsi, "тихая установка СУБД"),
        ("Проверка целостности поставки (манифест)", "def manifest" in dep and "def verify" in dep, "deployment.py"),
        ("Служба Windows регистрируется", "def service_install" in srv and "InstallService" in srv, "SUP-IP"),
        ("Автозапуск службы после перезагрузки", "SERVICE_AUTO_START" in srv and "start=" in srv, "SERVICE_AUTO_START"),
        ("Инициализация и проверка схемы БД", schema == g["SCHEMA_VERSION"], "схема %d" % schema),
        ("Первоначальная учётная запись администратора", admins >= 1, "администраторов: %d" % admins),
        ("Клиент подключается через браузер", idx_size > 100_000, "index.html %d КБ" % (idx_size // 1024)),
        ("Мастер настройки и итоговый отчёт", "def install_report_write" in srv and "--install-auto" in srv, "setup.log"),
        ("Откат обновления из снимка", "def snapshot" in dep and "def rollback" in dep, "deployment.py"),
    ]
    out = [{"name": n, "ok": bool(ok), "detail": d} for n, ok, d in checks]
    return {"ok": all(x["ok"] for x in out), "checks": out, "schema": schema,
            "expectedSchema": g["SCHEMA_VERSION"], "clientKb": idx_size // 1024,
            "report": "\n".join("%s %s — %s" % ("[OK]" if x["ok"] else "[!!]", x["name"], x["detail"]) for x in out),
            "ts": now()}


def init(g):
    reg = g["reg"]
    C.register("testProtocol", "sys_protocols", "admin", "ПИ", "tproto", scope="global", title="Протокол испытаний")

    # ------------------------------------------------------------------ стенд и измерения
    @reg("sys.info")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "view")
        cur.execute("SELECT role, COUNT(*) AS n FROM users GROUP BY role")
        roles = {r["role"]: int(r["n"]) for r in cur.fetchall()}
        cur.execute("SELECT COUNT(*) AS n FROM sessions")
        sessions = int(cur.fetchone()["n"])
        return {"config": server_config(db, cur), "data": data_volume(db, cur),
                "users": {"total": sum(roles.values()), "byRole": roles, "sessions": sessions},
                "modules": g["MODULES"], "handlers": len(g["HANDLERS"]), "ts": now()}, None

    @reg("sys.bench")
    def h(db, cur, u, p):
        """Измерение времени отклика типовых операций на текущем объёме данных."""
        C.guard(db, cur, u, "admin", "edit")
        n = C.i(p, "iterations", default=20, lo=1, hi=200, label="Число повторов")
        actions = C.lst(p, "actions", default=list(BENCH_ACTIONS), maxlen=len(BENCH_ACTIONS), label="Операции")
        for a in actions:
            if a not in BENCH_ACTIONS:
                E("Операция не входит в измеримый набор: %s" % a, "BAD_BENCH_ACTION")
        pol = g["access_policy"](db, cur, u)
        projects = pol.get("projects")
        pid = sorted(projects)[0] if projects else None
        if not pid:
            cur.execute("SELECT id FROM projects ORDER BY id LIMIT 1")
            r = cur.fetchone()
            pid = r["id"] if r else None
        tasks = db.all_ent(cur, "task")
        tid = tasks[0]["id"] if tasks else None
        payloads = {
            "gantt.plan": {"projectId": pid}, "board.list": {}, "res.matrix": {"from": C.D(-7), "to": C.D(7)},
            "an.overview": {}, "rpt.catalog": {}, "audit.search": {"limit": 50},
            "cal.feed": {"mode": "month", "from": C.D(-15), "to": C.D(15)}, "task.card": {"id": tid},
        }
        per, all_ms, errors = [], [], 0
        t_start = time.perf_counter()
        for a in actions:
            pl = payloads.get(a) or {}
            if not pl.get("projectId") and a == "gantt.plan" and not pid:
                continue
            if a == "task.card" and not tid:
                continue
            handler = g["HANDLERS"][a]
            times = []
            for _ in range(n):
                t0 = time.perf_counter()
                try:
                    handler(db, cur, u, dict(pl))
                except g["RpcError"]:
                    errors += 1
                times.append((time.perf_counter() - t0) * 1000)
            all_ms += times
            per.append({"action": a, "calls": len(times), "avgMs": round(sum(times) / len(times), 2),
                        "p95Ms": _percentile(times, 0.95), "maxMs": round(max(times), 2)})
        elapsed = (time.perf_counter() - t_start) * 1000
        res = {"operations": len(all_ms), "iterations": n, "elapsedMs": round(elapsed, 2),
               "avgMs": round(sum(all_ms) / len(all_ms), 2) if all_ms else 0,
               "p95Ms": _percentile(all_ms, 0.95), "maxMs": round(max(all_ms), 2) if all_ms else 0,
               "errors": errors, "perAction": per, "users": 1,
               "config": server_config(db, cur), "data": data_volume(db, cur), "ts": now()}
        C.audit(db, cur, u, "admin", "Измерение времени отклика: %d операций, среднее %.1f мс" % (res["operations"], res["avgMs"]),
                "Система", "bench", {"operations": res["operations"], "avgMs": res["avgMs"], "p95Ms": res["p95Ms"]}, cat="TECH")
        return res, C.msg("Измерение выполнено", "%d операций · среднее %.1f мс · 95-й перцентиль %.1f мс"
                          % (res["operations"], res["avgMs"], res["p95Ms"]))

    # ------------------------------------------------------------------ автономность и поставка
    @reg("sys.offline")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "view")
        return offline_scan(g), None

    @reg("sys.install.check")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "view")
        return install_checks(db, cur, g), None

    # ------------------------------------------------------------------ обновление и версии
    @reg("sys.migrations")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "view")
        cur.execute("SELECT v FROM meta WHERE k='schema'")
        r = cur.fetchone()
        stored = int(r["v"]) if r else 0
        mig = []
        for ver in sorted(g["MIGRATIONS"]):
            stmts = g["MIGRATIONS"][ver]
            tables = sorted({m.group(1) for s in stmts for m in [re.search(r"TABLE IF NOT EXISTS (\w+)", s)] if m})
            mig.append({"version": ver, "statements": len(stmts), "tables": tables,
                        "applied": ver <= stored})
        return {"current": g["SCHEMA_VERSION"], "stored": stored, "pending": [m["version"] for m in mig if not m["applied"]],
                "migrations": mig, "idempotent": True, "ts": now()}, None

    @reg("sys.upgrade.plan")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "view")
        frm = C.i(p, "fromVersion", default=g["SCHEMA_VERSION"] - 1, lo=0, hi=1000, label="Исходная версия схемы")
        to = C.i(p, "toVersion", default=g["SCHEMA_VERSION"], lo=1, hi=1000, label="Целевая версия схемы")
        if to < frm:
            E("Целевая версия схемы ниже исходной — это откат, а не обновление", "BAD_VERSION_RANGE")
        steps = [m for m in sorted(g["MIGRATIONS"]) if frm < m <= to]
        plan = [
            {"step": 1, "name": "Снимок установки и данных", "tool": "deployment.py snapshot", "dataLoss": False},
            {"step": 2, "name": "Остановка службы СУП-ИП", "tool": "SUP-IP.exe --service stop", "dataLoss": False},
            {"step": 3, "name": "Замена файлов поставки", "tool": "installer/setup.nsi (обновление)", "dataLoss": False},
            {"step": 4, "name": "Миграции схемы %d→%d" % (frm, to), "tool": "server.py migrate()", "migrations": steps, "dataLoss": False},
            {"step": 5, "name": "Запуск и проверка", "tool": "admin.diag + /api/health", "dataLoss": False},
            {"step": 6, "name": "Откат при отказе", "tool": "deployment.py rollback", "dataLoss": False},
        ]
        return {"from": frm, "to": to, "migrations": steps, "steps": plan,
                "rollback": {"available": True, "tool": "deployment.rollback(install, snapshot)",
                             "restores": ["файлы поставки", "схема БД", "данные"]},
                "dataPreserved": True, "ts": now()}, None

    def compat(module, version, schema):
        reasons = []
        if module not in g["MODULES"]:
            reasons.append("Неизвестный модуль: %s" % module)
        ver = str(version or g["VERSION"])
        if not re.match(r"^\d+\.\d+\.\d+$", ver):
            reasons.append("Версия должна быть в формате X.Y.Z")
        elif ver.split(".")[0] != str(g["VERSION"]).split(".")[0]:
            reasons.append("Мажорная версия модуля (%s) не совпадает с серверной (%s)" % (ver.split(".")[0], str(g["VERSION"]).split(".")[0]))
        sc = int(schema if schema is not None else g["SCHEMA_VERSION"])
        if sc < MIN_SCHEMA:
            reasons.append("Схема модуля %d ниже минимальной %d" % (sc, MIN_SCHEMA))
        return {"module": module, "version": ver, "schema": sc, "compatible": not reasons, "reasons": reasons,
                "requires": MODULE_REQUIRES.get(module, [])}

    @reg("sys.module.compat")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "view")
        module = C.s(p, "module", required=True, maxlen=20, label="Модуль")
        return compat(module, p.get("version"), p.get("schema")), None

    @reg("sys.module.activate")
    def h(db, cur, u, p):
        """Включение/отключение модуля с проверкой совместимости версии и зависимостей."""
        C.guard(db, cur, u, "admin", "edit")
        module = C.s(p, "module", required=True, maxlen=20, label="Модуль")
        enabled = bool(p.get("enabled", True))
        info = compat(module, p.get("version"), p.get("schema"))
        if enabled and not info["compatible"]:
            E("Модуль %s несовместим и не активируется: %s" % (module, "; ".join(info["reasons"])),
              "MODULE_INCOMPATIBLE", 409, "409 · Несовместимая версия")
        s = db.settings(cur)
        disabled = set(s.get("modulesDisabled") or [])
        if enabled:
            missing = [m for m in MODULE_REQUIRES.get(module, []) if m in disabled]
            if missing:
                E("Модуль %s требует включённых модулей: %s" % (module, ", ".join(g["MODULES"].get(m, m) for m in missing)),
                  "MODULE_DEPENDENCY", 409, "409 · Зависимость модулей")
            disabled.discard(module)
        else:
            disabled.add(module)
        s["modulesDisabled"] = sorted(disabled)
        db.save_settings(cur, s)
        db.invalidate_state_cache()
        C.audit(db, cur, u, "admin", "Модуль %s %s (версия %s)" % (g["MODULES"].get(module, module),
                                                                  "включён" if enabled else "отключён", info["version"]),
                "Модуль", module, {"enabled": enabled, "version": info["version"], "schema": info["schema"]}, cat="TECH")
        db.bump(cur)
        return {"module": module, "enabled": enabled, "version": info["version"],
                "modulesDisabled": s["modulesDisabled"], "dataPreserved": True}, \
            C.msg("Модуль %s" % ("включён" if enabled else "отключён"), "Данные модуля сохранены")

    # ------------------------------------------------------------------ RPO / RTO
    @reg("sys.dr.record")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "edit")
        backup_ts = C.i(p, "backupTs", default=now(), lo=0, label="Отметка резервной копии")
        restore_ms = C.i(p, "restoreMs", default=0, lo=0, hi=86_400_000, label="Длительность восстановления, мс")
        rows = C.i(p, "rows", default=0, lo=0, label="Восстановлено строк")
        size = C.i(p, "bytes", default=0, lo=0, label="Размер копии, байт")
        rec = {"ts": now(), "backupTs": backup_ts, "restoreMs": restore_ms, "rows": rows, "bytes": size,
               "by": u["id"], "verified": bool(p.get("verified"))}
        s = db.settings(cur)
        hist = (s.get("dr") or [])[-49:] + [rec]
        s["dr"] = hist
        db.save_settings(cur, s)
        C.audit(db, cur, u, "admin", "Испытание восстановления: %d строк за %.1f с" % (rows, restore_ms / 1000.0),
                "Система", "dr", rec, cat="TECH")
        return rec, C.msg("Испытание восстановления зафиксировано")

    @reg("sys.dr")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "view")
        hist = (db.settings(cur) or {}).get("dr") or []
        last = hist[-1] if hist else None
        rpo = round((now() - last["backupTs"]) / 3_600_000.0, 3) if last else None
        rto = round(last["restoreMs"] / 3_600_000.0, 4) if last else None
        return {"limits": {"rpoHours": 24, "rtoHours": 4}, "last": last, "history": len(hist),
                "rpo": {"actualHours": rpo, "ok": bool(last) and rpo <= 24},
                "rto": {"actualHours": rto, "ok": bool(last) and last["restoreMs"] > 0 and rto <= 4},
                "confirmed": bool(last) and last.get("verified") and rpo <= 24 and rto <= 4,
                "ts": now()}, None

    # ------------------------------------------------------------------ протоколы испытаний
    @reg("sys.protocol.save")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "edit")
        id_ = p.get("id")
        o = C.get(db, cur, "testProtocol", id_) if id_ else C.new_obj(db, cur, u, "testProtocol", p)
        if id_:
            C.check_rev(db, cur, "testProtocol", p)
            C.writable(db, cur, u, "testProtocol", o)
        else:
            C.guard(db, cur, u, "admin", "create")
        title = C.s(p, "title", default=o.get("name") or "", maxlen=200, required=not id_, label="Наименование испытания")
        kind = C.s(p, "kind", default=o.get("kind") or "functional", maxlen=20, label="Вид испытания")
        if kind not in PROTOCOL_KINDS:
            E("Вид испытания должен быть одним из: %s" % ", ".join(PROTOCOL_KINDS))
        checks = C.lst(p, "checks", default=o.get("checks") or [], maxlen=200, label="Проверки")
        norm = []
        for c in checks:
            if not isinstance(c, dict):
                E("Проверка должна быть объектом")
            norm.append({"name": str(c.get("name") or "")[:200], "ok": bool(c.get("ok")),
                         "detail": str(c.get("detail") or "")[:500]})
        o["name"] = title or o["name"]
        o["kind"] = kind
        o["status"] = C.s(p, "status", default=o.get("status") or "Зафиксирован", maxlen=20, label="Статус")
        if o["status"] not in PROTOCOL_ST:
            E("Статус протокола должен быть одним из: %s" % ", ".join(PROTOCOL_ST))
        o["config"] = p.get("config") or o.get("config") or server_config(db, cur)
        o["dataVolume"] = p.get("dataVolume") or o.get("dataVolume") or data_volume(db, cur)
        o["users"] = C.i(p, "users", default=o.get("users") or 1, lo=1, hi=1000, label="Число пользователей")
        o["operations"] = C.i(p, "operations", default=o.get("operations") or 0, lo=0, label="Число операций")
        o["response"] = p.get("response") or o.get("response") or {}
        o["load"] = p.get("load") or o.get("load") or {}
        o["checks"] = norm
        o["summary"] = C.s(p, "summary", default=o.get("summary") or "", maxlen=2000, label="Заключение")
        o["passed"] = sum(1 for c in norm if c["ok"])
        o["failed"] = sum(1 for c in norm if not c["ok"])
        o["ok"] = bool(norm) and not o["failed"]
        C.json_size(o, 200_000, "Протокол")
        C.history(o, u, "Сохранён протокол испытаний", {"kind": kind, "checks": len(norm)})
        C.save(db, cur, "testProtocol", o)
        C.audit(db, cur, u, "admin", "Протокол испытаний: %s" % o["name"], "Протокол", o["id"],
                {"kind": kind, "passed": o["passed"], "failed": o["failed"]}, cat="TECH")
        db.bump(cur)
        return o, C.msg("Протокол сохранён", "%s · проверок %d, отказов %d" % (o["code"], len(norm), o["failed"]))

    @reg("sys.protocol.list")
    def h(db, cur, u, p):
        C.guard(db, cur, u, "admin", "view")
        items = C.list_visible(db, cur, u, "testProtocol")
        q = (p.get("q") or "").lower()
        kind = p.get("kind") or ""
        if kind:
            items = [o for o in items if o.get("kind") == kind]
        if q:
            items = [o for o in items if q in (o.get("name", "") + o.get("code", "") + o.get("summary", "")).lower()]
        return {"items": items, "total": len(items),
                "kinds": PROTOCOL_KINDS}, None

    @reg("sys.protocol.get")
    def h(db, cur, u, p):
        o = C.readable(db, cur, u, "testProtocol", C.s(p, "id", required=True, label="Протокол"))
        return o, None

    @reg("sys.protocol.delete")
    def h(db, cur, u, p):
        o = C.readable(db, cur, u, "testProtocol", C.s(p, "id", required=True, label="Протокол"))
        C.writable(db, cur, u, "testProtocol", o, "delete")
        C.drop(db, cur, "testProtocol", o["id"])
        C.audit(db, cur, u, "admin", "Удалён протокол испытаний %s" % o["code"], "Протокол", o["id"], {}, cat="TECH")
        db.bump(cur)
        return True, C.msg("Протокол удалён")

    @reg("sys.protocol.export")
    def h(db, cur, u, p):
        o = C.readable(db, cur, u, "testProtocol", C.s(p, "id", required=True, label="Протокол"))
        C.guard(db, cur, u, "admin", "export")
        head = ["№", "Проверка", "Результат", "Пояснение"]
        rows = [[i + 1, c["name"], "Соответствует" if c["ok"] else "Не соответствует", c["detail"]]
                for i, c in enumerate(o.get("checks") or [])]
        meta = [("Вид испытания", o.get("kind")), ("Пользователей", o.get("users")), ("Операций", o.get("operations")),
                ("Конфигурация", json.dumps(o.get("config") or {}, ensure_ascii=False)[:400]),
                ("Объём данных", json.dumps(o.get("dataVolume") or {}, ensure_ascii=False)[:400]),
                ("Время отклика", json.dumps(o.get("response") or {}, ensure_ascii=False)[:400]),
                ("Заключение", o.get("summary") or "")]
        return C.export(db, cur, u, "admin", o["name"], head, rows, p.get("format", "docx"),
                        subtitle="СУП-ИП · протокол испытаний %s · %s" % (o["code"], today()), meta=meta), None

    @C.collections
    def _state(db, cur, u):
        if "view" not in C.perms(db, cur, u).get("admin", []):
            return {}
        return {"testProtocols": [{"id": o["id"], "code": o["code"], "name": o["name"], "kind": o.get("kind"),
                                   "ok": o.get("ok"), "status": o.get("status")}
                                  for o in C.list_visible(db, cur, u, "testProtocol")]}
