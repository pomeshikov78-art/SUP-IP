# -*- coding: utf-8 -*-
"""Общий слой приёмочных наборов углубления M00–M13.

Особенность: проверка `cov(ids, name, cond)` одновременно печатает строку протокола
и регистрирует соответствие «требование ТТ-2 → конкретная проверка набора»
в файл tests/coverage/<набор>.json. Сборщик tools/coverage_sync.py переносит эти
соответствия в tools/coverage_map.json, а tools/trace_build.py подтверждает
требование только если все сопоставленные проверки прошли в последнем прогоне.

Запуск наборов: при работающем сервере (демо-профиль), в конце — admin.reset.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
COVER_DIR = os.path.join(HERE, "coverage")
BASE = "http://127.0.0.1:8000"
PASS = FAIL = 0
COVER = {}
SUITE = "suite"


def setup(suite, argv=None):
    global BASE, SUITE
    SUITE = suite
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=BASE)
    args = ap.parse_args(argv if argv is not None else sys.argv[1:])
    BASE = args.base.rstrip("/")
    return BASE


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, extra))
    return bool(cond)


def cov(ids, name, cond, extra=""):
    """Проверка + привязка к требованиям реестра (свидетельство для trace_build).

    ID требования включается в имя проверки: правило «declared» реестра
    (tools/coverage_review.py) засчитывает связь только тогда, когда испытание
    само объявило её в имени проверки, — это заявление автора испытания,
    а не совпадение по тексту.
    """
    ids_l = [ids] if isinstance(ids, str) else list(ids)
    label = "/".join(ids_l) + " · " + name
    res = check(label, cond, extra)
    for rid in ids_l:
        spec = COVER.setdefault(rid, {"suite": SUITE + ".py", "checks": []})
        if label not in spec["checks"]:
            spec["checks"].append(label)
    return res


def finish(reset_client=None):
    if reset_client is not None:
        reset_client.rpc("admin.reset")
    os.makedirs(COVER_DIR, exist_ok=True)
    with open(os.path.join(COVER_DIR, SUITE + ".json"), "w", encoding="utf-8") as f:
        json.dump(COVER, f, ensure_ascii=False, indent=1, sort_keys=True)
    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    print("Карта покрытия: tests/coverage/%s.json (%d требований)" % (SUITE, len(COVER)))
    sys.exit(1 if FAIL else 0)


class Client:
    def __init__(self, login=None, pw="demo"):
        self.cookie = None
        self.me = None
        if login:
            s, j = self.login(login, pw)
            if s != 200:
                raise RuntimeError("вход %s не выполнен: %s" % (login, j))

    def req(self, method, path, body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None:
            r.add_header("Content-Type", "application/json")
        if self.cookie:
            r.add_header("Cookie", self.cookie)
        try:
            resp = urllib.request.urlopen(r, timeout=60)
            status, headers, payload = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, headers, payload = e.code, e.headers, e.read()
        sc = headers.get("Set-Cookie")
        if sc and "supip_sid=" in sc:
            v = sc.split("supip_sid=")[1].split(";")[0]
            self.cookie = "supip_sid=" + v if v else None
        if "application/json" in (headers.get("Content-Type") or ""):
            return status, json.loads(payload.decode())
        return status, payload

    def login(self, login, pw="demo"):
        s, j = self.req("POST", "/api/login", {"login": login, "password": pw})
        if s == 200:
            self.me = j["state"]["me"]
        return s, j

    def rpc(self, action, **payload):
        return self.req("POST", "/api/rpc", {"action": action, "payload": payload})

    def ok(self, action, **payload):
        """Успешный вызов: возвращает результат (при ошибке — None и печать причины)."""
        s, j = self.rpc(action, **payload)
        if s != 200 or not j.get("ok"):
            print("      · %s → %s %s" % (action, s, j.get("error")))
            return None
        return j.get("result")

    def err(self, action, **payload):
        """Ожидаемый отказ: возвращает (статус, код) либо (200, None)."""
        s, j = self.rpc(action, **payload)
        return s, (j.get("error") or {}).get("code")

    def state(self):
        s, j = self.req("GET", "/api/state")
        return j.get("state") or {}


def rev(o):
    return {"expectedRevision": o.get("revision")}


def D(offset):
    import datetime
    return (datetime.date.today() + datetime.timedelta(days=offset)).isoformat()
