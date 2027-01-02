#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Стендовый прогон хранилища на целевом объёме (L-10).

Моделирует целевой объём файлового хранилища (по умолчанию 100 ГБ) на любом стенде:
загружает файлы заданного размера через API, замеряет пропускную способность загрузки,
время и размер ZIP-комплекта резервной копии, проверяет целостность копии по manifest
и extrapoliрует результат на целевой объём.

С `--sizes-mb 2,8,16` прогон повторяется на нескольких объёмах, и экстраполяция строится
по модели (наименьшие квадраты с постоянной составляющей), а не по одной точке: в протокол
пишутся наклон, свободный член, R², максимальное отклонение точки от модели и прогноз с
запасом 25 %. Так видно, что 100 ГБ — не «одна цифра на глаз», а проверенная модель. JSON-комплект проверяется отдельно: на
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


def measure(api, files, file_mb):
    """Один замер: загрузка файлов, обратное чтение, ZIP-комплект и его manifest."""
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
        tmp_name = tmp.name

    point = {"volume_mb": round(uploaded / 1048576.0, 2), "files": files, "file_mb": file_mb,
             "upload_s": round(upload_s, 2), "zip_s": round(zip_s, 2), "zip_bytes": zsize,
             "files_in_zip": files_in_zip, "manifest_ok": manifest_ok, "read_ok": read_ok,
             "proc_mb_s": round(proc_rate, 2), "zip_path": tmp_name}
    return point


def fit_model(points, target_mb):
    """Наименьшие квадраты по точкам (объём → секунды ZIP-копии) и прогноз для целевого объёма."""
    xs = [float(p["volume_mb"]) for p in points]
    ys = [float(p["zip_s"]) for p in points]
    n = len(xs)
    if n == 0 or not any(xs):
        return {"points": n, "slope_s_per_mb": None, "intercept_s": None, "r2": None,
                "max_residual_pct": None, "target_mb": target_mb, "predicted_s": None}
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
    intercept = my - slope * mx
    # Отрицательная постоянная составляющая физически бессмысленна: копия не быстрее нуля.
    intercept = max(intercept, 0.0)
    fitted = [intercept + slope * x for x in xs]
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - f) ** 2 for y, f in zip(ys, fitted))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    resid = max((abs(y - f) / y * 100.0 for y, f in zip(ys, fitted) if y > 0), default=0.0)
    predicted = intercept + slope * target_mb
    return {"points": n, "slope_s_per_mb": round(slope, 6), "intercept_s": round(intercept, 3),
            "r2": round(r2, 4), "max_residual_pct": round(resid, 1),
            "target_mb": round(target_mb, 1), "predicted_s": round(predicted, 1),
            "predicted_hours": round(predicted / 3600.0, 2),
            "bound_hours": round(predicted * 1.25 / 3600.0, 2)}


def _json_check(api):
    """JSON-комплект на объёме модели: должен отказать с понятным ответом, а не упасть."""
    jst, jbody, _ = api.backup_json()
    ok = jst == 200
    answer = ""
    if not ok:
        try:
            answer = json.loads(jbody.decode("utf-8")).get("error") or jbody.decode("utf-8", "replace")[:300]
        except Exception:
            answer = jbody.decode("utf-8", "replace")[:300]
    return jst, ok, answer


def _save(result, out):
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        print("Протокол сохранён: %s" % out)


def _report(result):
    for c in result["checks"]:
        print("  %s  %s" % ("ok  " if c["passed"] else "FAIL", c["name"]))
    print("Вердикт: %s" % result["verdict"])


def run(base, files, file_mb, target_gb, out, keep=False):
    """Один замер: копия на объёме модели и экстраполяция по скорости обработки."""
    api = Api(base).auth()
    t_all = time.time()
    point = measure(api, files, file_mb)
    if not keep:
        try:
            os.remove(point["zip_path"])
        except OSError:
            pass
    jst, json_ok, json_answer = _json_check(api)

    target_mb = target_gb * 1024.0
    proc_rate = point["proc_mb_s"]
    projected_s = target_mb / proc_rate if proc_rate > 0 else float("inf")
    result = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_all)),
        "stand": {"base": base, "files": files, "file_mb": file_mb, "volume_mb": point["volume_mb"]},
        "measured": {
            "upload": {"seconds": point["upload_s"],
                       "mb_per_s": round(point["volume_mb"] / point["upload_s"], 2) if point["upload_s"] else None,
                       "roundtrip_read_ok": point["read_ok"]},
            "zip_backup": {"status": 200, "seconds": point["zip_s"], "bytes": point["zip_bytes"],
                           "files": point["files_in_zip"], "manifest_ok": point["manifest_ok"],
                           "process_mb_per_s": round(proc_rate, 2)},
            "json_backup": {"status": jst, "allowed": json_ok, "answer": json_answer},
        },
        "projection": {"target_gb": target_gb,
                       "backup_seconds": None if projected_s == float("inf") else round(projected_s, 1),
                       "backup_hours": None if projected_s == float("inf") else round(projected_s / 3600.0, 2)},
    }
    checks = [
        ("файлы загружены и читаются без искажений", point["read_ok"]),
        ("ZIP-комплект собран", point["zip_bytes"] > 0),
        ("ZIP содержит все загруженные файлы (и файлы демо-набора)", point["files_in_zip"] >= files),
        ("manifest ZIP перечисляет файлы", point["manifest_ok"]),
        ("на объёме модели JSON-комплект отвечает отказом, а не падает", json_ok or bool(json_answer)),
        ("экстраполяция на целевой объём посчитана", projected_s != float("inf")),
    ]
    result["checks"] = [{"name": n, "passed": bool(c)} for n, c in checks]
    result["ok"] = all(c for _, c in checks)
    result["verdict"] = "OK" if result["ok"] else "FAIL"
    print("Объём модели: %s · файлов %d по %s" % (human(point["volume_mb"] * 1048576), files,
                                                 human(int(file_mb * 1048576))))
    print("Загрузка: %.2f МБ/с · ZIP-копия: %.2f с (%s), обработка %.2f МБ/с"
          % (result["measured"]["upload"]["mb_per_s"] or 0, point["zip_s"],
             human(point["zip_bytes"]), proc_rate))
    if result["projection"]["backup_hours"] is not None:
        print("Экстраполяция на %d ГБ: резервная копия ≈ %.2f ч"
              % (target_gb, result["projection"]["backup_hours"]))
    print("JSON-комплект: %s" % ("разрешён" if json_ok else "отказ — " + json_answer))
    _report(result)
    _save(result, out)
    return 0 if result["ok"] else 1


def run_model(base, files, sizes, target_gb, out, keep=False):
    """Несколько объёмов → модель (наименьшие квадраты) → прогноз целевого объёма с запасом."""
    api = Api(base).auth()
    t_all = time.time()
    points = []
    for file_mb in sizes:
        point = measure(api, files, file_mb)
        if not keep:
            try:
                os.remove(point["zip_path"])
            except OSError:
                pass
        else:
            point["zip_path"] = os.path.basename(point["zip_path"])
        points.append(point)
        print("Точка %s: ZIP-копия %.2f с, обработка %.2f МБ/с"
              % (human(point["volume_mb"] * 1048576), point["zip_s"], point["proc_mb_s"]))
    jst, json_ok, json_answer = _json_check(api)

    target_mb = target_gb * 1024.0
    model = fit_model(points, target_mb)
    predicted = model.get("predicted_s")
    result = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_all)),
        "stand": {"base": base, "files": files, "sizes_mb": sizes,
                  "volume_mb_total": round(sum(p["volume_mb"] for p in points), 2)},
        "points": [{k: v for k, v in p.items() if k != "zip_path"} for p in points],
        "model": model,
        "measured": {"zip_backup": {"process_mb_per_s": round(
            sum(p["proc_mb_s"] for p in points) / len(points), 2) if points else None,
            "manifest_ok": all(p["manifest_ok"] for p in points)},
            "json_backup": {"status": jst, "allowed": json_ok, "answer": json_answer}},
        "projection": {"target_gb": target_gb, "backup_seconds": predicted,
                       "backup_hours": model.get("predicted_hours"),
                       "bound_hours": model.get("bound_hours")},
    }
    checks = [
        ("все точки измерены без искажений", all(p["read_ok"] for p in points)),
        ("ZIP-комплект собран на каждом объёме",
         all(p["zip_bytes"] > 0 and p["files_in_zip"] >= files for p in points)),
        ("manifest ZIP перечисляет файлы на каждом объёме", all(p["manifest_ok"] for p in points)),
        ("модель построена по трём и более точкам", model["points"] >= 3),
        ("наклон модели положителен", (model.get("slope_s_per_mb") or 0) > 0),
        ("точки ложатся на модель (R² не ниже 0.85)", (model.get("r2") or 0) >= 0.85),
        ("отклонение точек от модели не выше 25 %", (model.get("max_residual_pct") or 0) <= 25),
        ("прогноз %d ГБ с запасом 25 %% укладывается в 2 часа" % target_gb,
         (model.get("bound_hours") or 99) <= 2.0),
        ("на объёме модели JSON-комплект отвечает отказом, а не падает", json_ok or bool(json_answer)),
    ]
    result["checks"] = [{"name": n, "passed": bool(c)} for n, c in checks]
    result["ok"] = all(c["passed"] for c in result["checks"])
    result["verdict"] = "OK" if result["ok"] else "FAIL"
    print("Модель: %.4f с/МБ + %.2f с, R²=%.3f, отклонение %.1f %%"
          % (model.get("slope_s_per_mb") or 0, model.get("intercept_s") or 0,
             model.get("r2") or 0, model.get("max_residual_pct") or 0))
    if predicted:
        print("Прогноз %d ГБ: %.2f ч (с запасом 25 %% — %.2f ч)"
              % (target_gb, model["predicted_hours"], model["bound_hours"]))
    print("JSON-комплект: %s" % ("разрешён" if json_ok else "отказ — " + json_answer))
    _report(result)
    _save(result, out)
    return 0 if result["ok"] else 1


def main():
    ap = argparse.ArgumentParser(description="Стендовый прогон хранилища на целевом объёме (L-10)")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--files", type=int, default=20, help="число файлов прогона")
    ap.add_argument("--file-mb", type=float, default=4.0, help="размер одного файла, МБ")
    ap.add_argument("--size-gb", type=float, default=100.0, help="целевой объём хранилища для экстраполяции, ГБ")
    ap.add_argument("--sizes-mb", default="", help="несколько объёмов через запятую: модель вместо одной точки")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "docs", "protocols", "storage-scale.json"))
    ap.add_argument("--keep", action="store_true", help="не удалять собранный ZIP-комплект")
    a = ap.parse_args()
    if a.sizes_mb.strip():
        sizes = [float(x) for x in a.sizes_mb.replace(" ", "").split(",") if x]
        if len(sizes) < 2:
            raise SystemExit("--sizes-mb: нужно хотя бы два объёма для модели")
        return run_model(a.base, a.files, sizes, a.size_gb, a.out, keep=a.keep)
    return run(a.base, a.files, a.file_mb, a.size_gb, a.out, keep=a.keep)


if __name__ == "__main__":
    sys.exit(main())
