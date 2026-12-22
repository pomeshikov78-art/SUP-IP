#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Учебное восстановление (restore drill) для критериев AT-05 и AT-06.

Критерии требуют не «наличия кнопки восстановления», а проверки:
  • AT-05 — копия проходит проверку и тестовое восстановление;
  • AT-06 — БД, файлы, версии и конфигурация сверены, частичного состояния нет.

Прогон делает это на живом сервере: снимает ZIP-комплект, вносит изменения,
восстанавливается из комплекта и сверяет состояние с исходным; затем пробует
восстановить заведомо повреждённый комплект и убеждается, что сервер отказал,
а данные остались ровно такими, какими были до попытки.

Запуск (нужен работающий сервер с демо-профилем):
  python3 tools/restore_drill.py --out docs/protocols/restore-drill.json
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

DEFAULT_BASE = os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000")


class Api:
    def __init__(self, base, login="admin", password="demo"):
        self.base = base.rstrip("/")
        self.cookie = ""
        self.login_name, self.password = login, password

    def _open(self, req):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers or {})

    def req(self, method, path, data=None, ctype="application/json"):
        headers = {}
        body = None
        if data is not None:
            body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
            headers["Content-Type"] = ctype
        if self.cookie:
            headers["cookie"] = self.cookie
        st, payload, hdrs = self._open(urllib.request.Request(self.base + path, data=body,
                                                              headers=headers, method=method))
        sc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie")
        if sc:
            self.cookie = sc.split(";")[0]
        return st, payload

    def auth(self):
        st, body = self.req("POST", "/api/login", {"login": self.login_name, "password": self.password})
        if st != 200:
            raise SystemExit("вход не выполнен: %s %s" % (st, body[:200]))
        return self

    def rpc(self, action, **payload):
        st, body = self.req("POST", "/api/rpc", {"action": action, "payload": payload})
        data = json.loads(body.decode("utf-8"))
        if st != 200 or not data.get("ok"):
            raise SystemExit("RPC %s: %s %s" % (action, st, data.get("error")))
        return data.get("result")

    def state(self):
        st, body = self.req("GET", "/api/state")
        if st != 200:
            raise SystemExit("состояние не получено: %s" % st)
        data = json.loads(body.decode("utf-8"))
        # Ответ обёрнут: {"ok": true, "rev": N, "state": {...}} — работаем с содержимым.
        return data.get("state") if isinstance(data, dict) and "state" in data else data

    def backup_zip(self):
        st, body = self.req("GET", "/api/backup?format=zip")
        if st != 200:
            raise SystemExit("комплект не получен: %s %s" % (st, body[:200]))
        return body

    def restore(self, blob, ctype="application/zip"):
        return self.req("POST", "/api/restore", blob, ctype=ctype)


def counts(state):
    """Число записей по таблицам состояния: по нему видно частичное восстановление."""
    out = {}
    for k, v in (state or {}).items():
        if isinstance(v, list):
            out[k] = len(v)
    return out


def files_of(state):
    """Файлы хранилища из состояния: «документ/версия» → пара (размер, sha256).

    Файлы живут версиями документов; в состояние попадают только реально
    сохранённые в data/files (признак stored), поэтому сравнение по ним и есть
    проверка «файлы совпали с исходными».
    """
    out = {}
    for doc in state.get("docs") or []:
        if not isinstance(doc, dict):
            continue
        for ver in doc.get("versions") or []:
            if isinstance(ver, dict) and ver.get("stored"):
                out["%s/%s" % (doc.get("id"), ver.get("v"))] = [ver.get("size"), ver.get("sha256")]
    return out


def config_of(state):
    cfg = dict(state.get("settings") or {})
    cfg.pop("session", None)
    return cfg


def looks_like_state(state):
    """Отсекает ответ-ошибку вместо состояния."""
    return isinstance(state, dict) and "tasks" in state and "docs" in state


# Таблицы, которые обязаны совпасть после восстановления. Журнал событий и
# уведомления сюда не входят: само восстановление пишет в них запись, и это
# нормальное поведение, а не расхождение. Производные таблицы (cost, metrics)
# пересчитываются из проектов и тоже сравниваются отдельно — по содержимому.
STABLE = ("projects", "tasks", "docs", "users", "risks", "calcs", "time", "meetings",
          "calEvents", "templates", "meetingTasks", "cost")


def stable_counts(state):
    return {k: len(state.get(k) or []) for k in STABLE if isinstance(state.get(k), list)}


def stable_hashes(state):
    """Хеш содержимого устойчивых таблиц: ловит изменение строк при том же их числе."""
    out = {}
    for k in STABLE:
        rows = state.get(k)
        if isinstance(rows, list):
            blob = json.dumps(rows, ensure_ascii=False, sort_keys=True).encode("utf-8")
            out[k] = hashlib.sha256(blob).hexdigest()[:16]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--login", default="admin")
    ap.add_argument("--password", default="demo")
    ap.add_argument("--out", default=os.path.join("docs", "protocols", "restore-drill.json"))
    a = ap.parse_args()

    started = time.time()
    checks = []
    ok_count = 0
    fail_count = 0

    def check(name, cond, detail=""):
        nonlocal ok_count, fail_count
        if cond:
            ok_count += 1
            print("  ok    " + name)
        else:
            fail_count += 1
            print("  FAIL  " + name + ("  " + str(detail) if detail else ""))
        checks.append({"name": name, "ok": bool(cond), "detail": str(detail)})

    api = Api(a.base, a.login, a.password).auth()

    print("== Исходное состояние ==")
    before = api.state()
    check("состояние получено", looks_like_state(before))
    c_before, f_before, cfg_before = counts(before), files_of(before), config_of(before)
    s_before, h_before = stable_counts(before), stable_hashes(before)
    check("в состоянии есть задачи и документы", c_before.get("tasks", 0) > 0 and c_before.get("docs", 0) > 0,
          {"tasks": c_before.get("tasks"), "docs": c_before.get("docs")})

    print("== AT-05: копия проходит проверку и тестовое восстановление ==")
    blob = api.backup_zip()
    check("ZIP-комплект получен", len(blob) > 1000, "%d байт" % len(blob))
    tmpdir = tempfile.mkdtemp(prefix="drill-")
    zpath = os.path.join(tmpdir, "backup.zip")
    with open(zpath, "wb") as f:
        f.write(blob)
    with zipfile.ZipFile(zpath) as z:
        names = set(z.namelist())
        man = json.loads(z.read("manifest.json").decode("utf-8"))
        check("комплект содержит tables/config/manifest", {"tables.json", "config.json", "manifest.json"} <= names)
        check("формат комплекта опознан", man.get("format") == "supip-backup-zip", man.get("format"))
        tables_raw = z.read("tables.json")
        check("контрольная сумма таблиц сходится",
              hashlib.sha256(tables_raw).hexdigest() == man.get("tables"))
        fmeta = man.get("files") or {}
        listed = set(fmeta)
        stored = {n[len("files/"):] for n in names if n.startswith("files/") and not n.endswith("/")}
        check("manifest перечисляет ровно файлы архива", listed == stored, "%d/%d" % (len(listed), len(stored)))
        bad_hash = [n for n, m in fmeta.items()
                    if n in stored and hashlib.sha256(z.read("files/" + n)).hexdigest() != m.get("sha256")]
        check("SHA-256 всех файлов комплекта совпадает с manifest", not bad_hash, bad_hash[:3])
    backup_sha = hashlib.sha256(blob).hexdigest()
    backup_ts = man.get("ts")

    print("== Внесение изменений после копии ==")
    proj = api.rpc("project.create", name="DRILL-%d" % int(started), code="DRL%d" % int(started % 1000),
                   status="active", cat="внедрение", pm="u3", team=["u3"],
                   start="2026-01-01", end="2026-06-30", budgetHours=10,
                   desc="Учебное восстановление (AT-05/AT-06)")
    proj_id = (proj or {}).get("id")
    after_mut = api.state()
    c_mut = counts(after_mut)
    marker_present = any((p or {}).get("name") == "DRILL-%d" % int(started) for p in after_mut.get("projects") or [])
    check("изменение внесено после копии", marker_present and c_mut.get("projects", 0) > c_before.get("projects", 0),
          "%s → %s" % (c_before.get("projects"), c_mut.get("projects")))

    print("== Восстановление из комплекта ==")
    st, body = api.restore(blob)
    res = {}
    try:
        res = json.loads(body.decode("utf-8"))
    except Exception:
        pass
    check("восстановление принято сервером", st == 200 and res.get("ok") is True, "%s %s" % (st, body[:160]))
    api.auth()   # восстановление может потребовать повторного входа
    after = api.state()
    c_after, f_after, cfg_after = counts(after), files_of(after), config_of(after)
    s_after, h_after = stable_counts(after), stable_hashes(after)
    check("состояние после восстановления получено", looks_like_state(after))
    diff = {k: (s_before.get(k), s_after.get(k)) for k in set(s_before) | set(s_after)
            if s_before.get(k) != s_after.get(k)}
    check("AT-06: число записей по таблицам данных совпало с исходным", not diff, diff)
    hdiff = [k for k in h_before if h_before.get(k) != h_after.get(k)]
    check("AT-06: содержимое таблиц данных совпало построчно", not hdiff, hdiff)
    check("изменение после копии отменено",
          not any((p or {}).get("name") == "DRILL-%d" % int(started) for p in after.get("projects") or []))
    fdiff = {k: (f_before.get(k), f_after.get(k)) for k in set(f_before) | set(f_after)
             if f_before.get(k) != f_after.get(k)}
    check("AT-06: файлы хранилища совпали с исходными", not fdiff, list(fdiff)[:3])
    check("AT-06: конфигурация совпала с исходной", cfg_before == cfg_after,
          [k for k in set(cfg_before) | set(cfg_after) if cfg_before.get(k) != cfg_after.get(k)][:5])
    check("AT-06: восстановление сообщает о необходимости повторного входа или о сохранении сессии",
          "relogin" in res, res.get("relogin"))

    print("== AT-06: отказ при повреждённом комплекте не оставляет частичного состояния ==")
    before_bad = api.state()
    c_bad0, f_bad0 = counts(before_bad), files_of(before_bad)
    s_bad0, h_bad0 = stable_counts(before_bad), stable_hashes(before_bad)
    # Комплект подменён «аккуратно»: ZIP-архив валиден, но содержимое tables.json
    # изменено — значит сработать должна именно сверка с manifest, а не разбор архива.
    bad_path = os.path.join(tmpdir, "tampered.zip")
    with zipfile.ZipFile(zpath) as src, zipfile.ZipFile(bad_path, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "tables.json":
                tampered = json.loads(data.decode("utf-8"))
                first = next((t for t in tampered if isinstance(tampered[t], list) and tampered[t]), None)
                if first:
                    tampered[first].pop()
                data = json.dumps(tampered, ensure_ascii=False).encode("utf-8")
            dst.writestr(item, data)
    st2, body2 = api.restore(open(bad_path, "rb").read())
    err = {}
    try:
        err = json.loads(body2.decode("utf-8")).get("error") or {}
    except Exception:
        pass
    ok2 = False
    try:
        ok2 = bool(json.loads(body2.decode("utf-8")).get("ok"))
    except Exception:
        ok2 = False
    check("подменённый комплект отвергнут", st2 >= 400 and not ok2, "%s %s" % (st2, body2[:160]))
    check("причина отказа — повреждение комплекта",
          err.get("code") in ("BACKUP_CORRUPT", "BACKUP_BAD", "BACKUP_TRUNCATED"), err.get("code"))
    api.auth()
    after_bad = api.state()
    c_bad1, f_bad1 = counts(after_bad), files_of(after_bad)
    s_bad1, h_bad1 = stable_counts(after_bad), stable_hashes(after_bad)
    check("AT-06: после отказа записи не изменились", s_bad0 == s_bad1,
          {k: (s_bad0.get(k), s_bad1.get(k)) for k in set(s_bad0) | set(s_bad1) if s_bad0.get(k) != s_bad1.get(k)})
    check("AT-06: после отказа содержимое таблиц не изменилось",
          [k for k in h_bad0 if h_bad0.get(k) != h_bad1.get(k)] == [],
          [k for k in h_bad0 if h_bad0.get(k) != h_bad1.get(k)])
    check("AT-06: после отказа файлы не изменились", f_bad0 == f_bad1)

    # Второй вид повреждения — обрезанный архив: сервер обязан отказать кодом, а не упасть.
    trunc = blob[:max(64, len(blob) // 3)]
    st3, body3 = api.restore(trunc)
    ok3 = False
    try:
        ok3 = bool(json.loads(body3.decode("utf-8")).get("ok"))
    except Exception:
        ok3 = False
    err3 = {}
    try:
        err3 = json.loads(body3.decode("utf-8")).get("error") or {}
    except Exception:
        pass
    check("обрезанный архив отвергнут без внутренней ошибки", st3 < 500 and not ok3, "%s %s" % (st3, body3[:120]))
    check("причина отказа по обрезанному архиву — повреждение комплекта",
          err3.get("code") in ("BACKUP_CORRUPT", "BACKUP_BAD", "BACKUP_TRUNCATED"), err3.get("code"))
    after_tr = api.state()
    check("AT-06: после обрезанного архива записи не изменились", stable_counts(after_tr) == s_bad0)

    finished = time.time()
    verdict = "OK" if fail_count == 0 else "FAIL"
    proto = {
        "schema": "sup-ip/restore-drill/1",
        "kind": "учебное восстановление из копии (AT-05, AT-06)",
        "base": a.base,
        "startedUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "finishedUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(finished)),
        "durationSec": round(finished - started, 2),
        "counts": {"ok": ok_count, "fail": fail_count},
        "verdict": verdict,
        "backup": {
            "bytes": len(blob),
            "sha256": backup_sha,
            "ts": backup_ts,
            "tablesSha256": man.get("tables"),
            "configSha256": man.get("config"),
            "files": len(fmeta),
        },
        "mutations": {"projectsBefore": c_before.get("projects"), "projectsAfter": c_mut.get("projects"),
                      "projectId": proj_id},
        "restore": {"recordsMatch": not diff, "contentMatch": not hdiff,
                    "filesMatch": not fdiff, "configMatch": cfg_before == cfg_after,
                    "relogin": res.get("relogin")},
        "corruption": {"httpStatus": st2, "code": err.get("code"),
                       "recordsUnchanged": s_bad0 == s_bad1, "filesUnchanged": f_bad0 == f_bad1,
                       "truncatedHttpStatus": st3, "truncatedCode": err3.get("code")},
        "stableTables": list(STABLE),
        "checks": checks,
    }
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(proto, f, ensure_ascii=False, indent=1)
        print("Протокол сохранён: %s" % a.out)
    print("\nВердикт: %s (%d ok, %d FAIL)" % (verdict, ok_count, fail_count))
    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
