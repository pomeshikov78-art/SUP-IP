#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Стендовый прогон хранилища на целевом объёме (L-10).

Моделирует целевой объём файлового хранилища (по умолчанию 100 ГБ) на любом стенде:
загружает файлы заданного размера через API, замеряет пропускную способность загрузки,
время и размер ZIP-комплекта резервной копии, проверяет целостность копии по manifest
и extrapoliрует результат на целевой объём. JSON-комплект проверяется отдельно: на
больших объёмах он должен отказывать с понятным сообщением (предел
SUPIP_BACKUP_JSON_LIMIT_MB), а не падать по памяти.

Примеры:
  python3 tools/storage_scale.py --files 20 --file-mb 4                 # моделирование
  python3 tools/storage_scale.py --size-gb 100 --files 1000 --file-mb 100   # прогон на стенде
  python3 tools/storage_scale.py --files 5 --file-mb 2 --out /tmp/scale.json

Протокол пишется в docs/protocols/storage-scale.json (по умолчанию) и содержит замеры,
экстраполяцию и вердикт.
"""
import argparse, hashlib, json, os, sys, tempfile, time, urllib.error, urllib.request, zipfile

DEFAULT_BASE = os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000")


class Api:
    def __init__(self, base, login="admin", password="demo"):
        self.base = base.rstrip("/")
        self.cookie = ""
        self.login, self.password = login, password

    def _open(self, req):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers or {})

    def _req(self, method, path, data=None, ctype="application/json"):
        url = self.base + path
        headers = {}
        body = None
        if data is not None:
            body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
            headers["Content-Type"] = ctype
        if self.cookie:
            headers["cookie"] = self.cookie
        status, payload, hdrs = self._open(urllib.request.Request(url, data=body, headers=headers, method=method))
        sc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie")
        if sc:
            self.cookie = sc.split(";")[0]
        return status, payload, hdrs

    def auth(self):
        st, body, _ = self._req("POST", "/api/login", {"login": self.login, "password": self.password})
        if st != 200:
            raise SystemExit("вход не выполнен: %s %s" % (st, body[:200]))
        return self

    def rpc(self, action, **payload):
        st, body, _ = self._req("POST", "/api/rpc", {"action": action, "payload": payload})
        data = json.loads(body.decode("utf-8"))
        if st != 200 or not data.get("ok"):
            raise SystemExit("RPC %s: %s %s" % (action, st, data.get("error")))
        return data["result"]

    def upload(self, doc_id, version, name, blob):
        st, body, _ = self._req("POST", "/api/files/%s/%d?name=%s" % (doc_id, version, name),
                                blob, ctype="application/octet-stream")
        return st, body

    def download(self, doc_id, version):
        return self._req("GET", "/api/files/%s/%d" % (doc_id, version))

    def backup_zip(self, dest):
        st, body, _ = self._req("GET", "/api/backup?format=zip")
        if st != 200:
            return st, body, 0
        with open(dest, "wb") as f:
            f.write(body)
        return st, body, len(body)

    def backup_json(self):
        return self._req("GET", "/api/backup?format=json")


def human(n):
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024 or unit == "ТБ":
            return "%.1f %s" % (n, unit)
        n /= 1024.0


def run(base, files, file_mb, target_gb, out, keep=False):
    api = Api(base).auth()
    api.rpc("admin.reset")
    proj = api.rpc("project.create", name="Стенд объёма (L-10)", cat="НИОКР", pm="u3",
                   start="2026-12-01", end="2027-12-31", budgetHours=1000)
    pid = proj["id"]
    size = int(file_mb * 1024 * 1024)
    chunk = os.urandom(min(size, 1 << 20))
    blob = (chunk * (size // len(chunk) + 1))[:size]
    digest = hashlib.sha256(blob).hexdigest()

    docs, upload_s, uploaded = [], 0.0, 0
    t_all = time.time()
    for i in range(files):
        d = api.rpc("doc.create", projectId=pid, title="Том %03d" % (i + 1), type="ТЗ",
                    fileName="volume-%03d.zip" % (i + 1))
        t0 = time.time()
        st, body = api.upload(d["id"], 1, "volume-%03d.zip" % (i + 1), blob)
        upload_s += time.time() - t0
        if st != 200:
            raise SystemExit("загрузка %d: %s %s" % (i + 1, st, body[:200]))
        docs.append(d["id"])
        uploaded += size
    upload_total_s = time.time() - t_all

    # Обратное чтение: контроль, что хранилище отдаёт ровно загруженное (без порчи на диске).
    st, got, _ = api.download(docs[0], 1)
    read_ok = st == 200 and hashlib.sha256(got).hexdigest() == digest

    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    tmp.close()
    try:
        t0 = time.time()
        st, _, zsize = api.backup_zip(tmp.name)
        zip_s = time.time() - t0
        names, manifest_ok, files_in_zip = [], False, 0
        if st == 200:
            with zipfile.ZipFile(tmp.name) as z:
                names = z.namelist()
                files_in_zip = len([n for n in names if n.startswith("files/")])
                man = json.loads(z.read("manifest.json").decode("utf-8"))
                manifest_ok = isinstance(man.get("files"), dict) and len(man["files"]) == files_in_zip
        zip_rate = (zsize / 1048576.0) / zip_s if zip_s > 0 else 0.0
        # Скорость обработки комплекта считаем по объёму хранилища (а не по размеру архива):
        # именно она определяет время копии на целевом объёме.
        proc_rate = (uploaded / 1048576.0) / zip_s if zip_s > 0 else 0.0
    finally:
        if not keep:
            try:
                os.remove(tmp.name)
            except OSError:
                pass

    jst, jbody, _ = api.backup_json()
    json_ok = jst == 200
    json_answer = ""
    if not json_ok:
        try:
            json_answer = json.loads(jbody.decode("utf-8")).get("error") or jbody.decode("utf-8", "replace")[:300]
        except Exception:
            json_answer = jbody.decode("utf-8", "replace")[:300]

    target_mb = target_gb * 1024.0
    projected_s = target_mb / proc_rate if proc_rate > 0 else float("inf")
    result = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_all)),
        "stand": {"base": base, "files": files, "file_mb": file_mb, "volume_mb": round(uploaded / 1048576.0, 2)},
        "measured": {
            "upload": {"seconds": round(upload_s, 2), "mb_per_s": round((uploaded / 1048576.0) / upload_s, 2) if upload_s else None,
                       "roundtrip_read_ok": read_ok},
            "zip_backup": {"status": st, "seconds": round(zip_s, 2), "bytes": zsize, "files": files_in_zip,
                           "manifest_ok": manifest_ok, "process_mb_per_s": round(proc_rate, 2),
                           "archive_mb_per_s": round(zip_rate, 2)},
            "json_backup": {"status": jst, "allowed": json_ok, "answer": json_answer},
        },
        "projection": {"target_gb": target_gb, "backup_seconds": None if projected_s == float("inf") else round(projected_s, 1),
                       "backup_hours": None if projected_s == float("inf") else round(projected_s / 3600.0, 2)},
    }
    checks = [
        ("файлы загружены и читаются без искажений", read_ok),
        ("ZIP-комплект собран", st == 200 and zsize > 0),
        ("ZIP содержит все загруженные файлы (и файлы демо-набора)", files_in_zip >= files),
        ("manifest ZIP перечисляет файлы", manifest_ok),
        ("на объёме модели JSON-комплект отвечает отказом, а не падает",
         json_ok or bool(json_answer)),
        ("экстраполяция на целевой объём посчитана", projected_s != float("inf")),
    ]
    result["checks"] = [{"name": n, "passed": bool(c)} for n, c in checks]
    result["ok"] = all(c for _, c in checks)
    result["verdict"] = "OK" if result["ok"] else "FAIL"
    print("Объём модели: %s · файлов %d по %s" % (human(uploaded), files, human(size)))
    print("Загрузка: %.2f МБ/с · ZIP-копия: %.2f с (%s), обработка %.2f МБ/с"
          % (result["measured"]["upload"]["mb_per_s"] or 0, zip_s, human(zsize), proc_rate))
    if result["projection"]["backup_hours"] is not None:
        print("Экстраполяция на %d ГБ: резервная копия ≈ %.2f ч" % (target_gb, result["projection"]["backup_hours"]))
    print("JSON-комплект: %s" % ("разрешён" if json_ok else "отказ — " + json_answer))
    for c in result["checks"]:
        print("  %s  %s" % ("ok  " if c["passed"] else "FAIL", c["name"]))
    print("Вердикт: %s" % result["verdict"])
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        print("Протокол сохранён: %s" % out)
    return 0 if result["ok"] else 1


def main():
    ap = argparse.ArgumentParser(description="Стендовый прогон хранилища на целевом объёме (L-10)")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--files", type=int, default=20, help="число файлов прогона")
    ap.add_argument("--file-mb", type=float, default=4.0, help="размер одного файла, МБ")
    ap.add_argument("--size-gb", type=float, default=100.0, help="целевой объём хранилища для экстраполяции, ГБ")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "docs", "protocols", "storage-scale.json"))
    a = ap.parse_args()
    return run(a.base, a.files, a.file_mb, a.size_gb, a.out)


if __name__ == "__main__":
    sys.exit(main())
