#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
СУП-ИП. Хэши и версии документов M09, версии и параметры моделей M10 (критерий AT-13).

Свидетельство критерия AT-13 «Хэши, версии, параметры и результаты доступны»:
набор доказывает, что по каждому объекту можно получить исходные данные, версию,
контрольную сумму и результат — и что эти значения не «пересчитываются на глаз»,
а действительно хранятся, сверяются и передаются дальше.

Документы (M09):
1. Загрузка версии через RPC фиксирует файл в хранилище, размер и SHA-256 содержимого.
2. Скачивание возвращает те же байты; постороннему пользователю файл недоступен,
   участнику проекта — доступен.
3. Новая редакция не перезаписывает прежнюю: метаданные v1 (размер, хэш) неизменны,
   сравнение версий показывает различие контрольных сумм.
4. Утверждённая версия защищена от перезаписи (VERSION_LOCKED); явная новая версия
   загружается с новым хэшем.
5. История документа содержит все версии и события загрузки; событие в журнале M15
   хранит SHA-256 файла.
6. Резервная копия файлов несёт контрольные суммы, копия ограничивается документом,
   подмена содержимого отклоняется (FILE_CORRUPT), восстановление возвращает хэши
   и файл после него скачивается без искажений.

Расчёты (M10):
7. Модель выбирается из каталога, верифицируется по эталону, её версия повышается
   до 1.1 — версия модели и версия расчётного ядра различаются и обе фиксируются.
8. Штатный расчёт сохраняет параметры, результат, версии модели и ядра, а также
   контрольные суммы входа и выхода; проверка целостности сверяет их с сохранёнными.
9. Протокол расчёта (CSV/PDF) печатает контрольные суммы, передаётся в M09 только
   после проверки, документ связан с расчётом; журнал M15 фиксирует все действия.

TR: AT-13
FIX: BUG-019

Запуск при работающем сервере: python3 tests/hash_version_test.py [--base URL]
"""
import argparse
import base64
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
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


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pack_sha(obj):
    """Тот же алгоритм, что в M10: sha256 от json-представления с сортировкой ключей."""
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     default=str).encode()).hexdigest()[:32]


class Client:
    def __init__(self, base):
        self.base = base
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.state = None
        self.user = {}

    def req(self, method, path, data=None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        r = urllib.request.Request(self.base + path, data=body, method=method,
                                   headers={"Content-Type": "application/json"} if body else {})
        try:
            resp = self.op.open(r, timeout=180)
            return resp.getcode(), json.loads(resp.read())
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read())
            except Exception:
                return e.code, {}

    def get_bytes(self, path):
        """Скачивание файла: тело ответа — бинарные данные, а не JSON."""
        r = urllib.request.Request(self.base + path)
        try:
            resp = self.op.open(r, timeout=180)
            return resp.getcode(), resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), {}

    def login(self, login, password="demo"):
        c, j = self.req("POST", "/api/login", {"login": login, "password": password})
        self.state = j.get("state")
        me = (self.state or {}).get("me")
        self.user = {"id": me} if isinstance(me, str) else (me or {})
        return c, j

    def rpc(self, action, payload=None):
        c, j = self.req("POST", "/api/rpc", {"action": action, "payload": payload or {}})
        if j.get("state"):
            self.state = j["state"]
        return c, j

    def ok(self, action, **payload):
        c, j = self.rpc(action, payload)
        assert c == 200 and j.get("ok"), (action, c, j.get("error"))
        return j.get("result")

    def err(self, action, **payload):
        c, j = self.rpc(action, payload)
        return c, ((j.get("error") or {}).get("code") or ""), j


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("SUPIP_BASE", "http://127.0.0.1:8000"))
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("== Хэши и версии документов M09, версии и параметры моделей M10 (AT-13) ==")
    adm = Client(base)
    st, _ = adm.login("admin")
    check("вход администратора", st == 200, st)
    adm.ok("admin.reset")

    pm = Client(base)                        # u3 — руководитель проекта (docs/calcs approve)
    ex = Client(base)                        # u5 — исполнитель, участник проекта
    guest = Client(base)                     # u6 — исполнитель вне проекта
    for cl, lg in ((pm, "volkova"), (ex, "novikov"), (guest, "kozlova")):
        c, _ = cl.login(lg)
        check("вход %s" % lg, c == 200, c)
    PM, EX = pm.user["id"], ex.user["id"]

    # ---------- Подготовка: проект с участником и документ ----------
    pr = pm.ok("project.create", name="Хэши и версии M09/M10", code="HASH-01", cat="внедрение",
               pm=PM, team=[PM, EX], start="2026-01-12", end="2026-02-20", budgetHours=40,
               desc="Свидетельство AT-13")
    PID = pr["id"]
    B1 = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + b"v1:" + b"A" * 240 + b"\n%%EOF\n"
    B2 = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + b"v2:" + b"B" * 320 + b"\n%%EOF\n"
    doc = pm.ok("doc.create", title="Техническое описание изделия", type="Техническое описание",
                projectId=PID, fileName="spec.pdf", fileSize=len(B1))
    DOC = doc["id"]
    check("документ создан в статусе «Черновик»", doc.get("status") == "Черновик", doc.get("status"))
    check("документ получил регистрационный код", bool(re.match(r"^Д-\d+$", doc.get("code") or "")), doc.get("code"))

    # ---------- 1. Загрузка версии: файл, размер, SHA-256 ----------
    print("== M09: загрузка версии и контрольная сумма файла ==")
    up1 = pm.ok("doc.upload", id=DOC, v=1, name="spec.pdf", base64=base64.b64encode(B1).decode())
    v1_info = up1["version"]
    check("AC-M09-07 новая версия фиксируется с файлом в хранилище",
          v1_info.get("v") == 1 and v1_info.get("size") == len(B1)
          and (up1["doc"]["versions"] or [{}])[0].get("stored") is True, v1_info)
    check("TP-M09-10 SHA-256 файла версии рассчитывается при загрузке",
          v1_info.get("sha256") == sha(B1) and len(v1_info.get("sha256") or "") == 64, v1_info.get("sha256"))
    check("формат файла версии определён по расширению",
          v1_info.get("format") == "pdf" and v1_info.get("mime") == "application/pdf", v1_info)
    v1_card = pm.ok("doc.card", id=DOC)["versions"][0]
    check("AC-M09-09 контрольная сумма хранится в метаданных версии",
          v1_card.get("sha256") == sha(B1) and v1_card.get("size") == len(B1), v1_card)

    # ---------- 2. Скачивание и права ----------
    print("== M09: скачивание версии и проверка прав ==")
    st, data, headers = pm.get_bytes("/api/files/%s/1" % DOC)
    check("AC-M09-08 файл версии скачивается и совпадает с загруженным",
          st == 200 and data == B1 and headers.get("Content-Type") == "application/pdf",
          (st, len(data), headers.get("Content-Type")))
    st, data, _ = ex.get_bytes("/api/files/%s/1" % DOC)
    check("TP-M09-26 участник проекта скачивает файл документа", st == 200 and data == B1, (st, len(data)))
    st, _, _ = guest.get_bytes("/api/files/%s/1" % DOC)
    check("TP-M09-26 посторонний пользователь файл документа не скачивает", st == 403, st)

    # ---------- 3. Новая редакция не перезаписывает прежнюю ----------
    print("== M09: новая редакция и сравнение версий ==")
    ver2 = pm.ok("doc.version", id=DOC, fileName="spec.pdf", fileSize=len(B2), note="Ревизия 2")
    v2_new = next(v for v in ver2["versions"] if int(v["v"]) == 2)
    check("TP-M09-12 версия создаётся операцией doc.version и получает файл",
          int(v2_new["v"]) == 2 and v2_new["size"] == len(B2) and v2_new.get("stored") is False, v2_new)
    up2 = pm.ok("doc.upload", id=DOC, v=2, name="spec.pdf", base64=base64.b64encode(B2).decode())
    check("AC-M09-07 новая редакция получает собственный SHA-256",
          up2["version"].get("v") == 2 and up2["version"].get("sha256") == sha(B2)
          and up2["version"]["sha256"] != v1_info["sha256"], up2["version"].get("sha256"))
    vers = pm.ok("doc.card", id=DOC)["versions"]
    v1_after = next(v for v in vers if int(v["v"]) == 1)
    check("AC-M09-07 прежняя версия не меняется при загрузке новой",
          v1_after.get("sha256") == sha(B1) and v1_after.get("size") == len(B1), v1_after)
    cmp_ = pm.ok("doc.compare", id=DOC, v1=1, v2=2)
    fields = [d["field"] for d in cmp_["diffs"]]
    check("TP-M09-15 сравнение версий показывает различие контрольных сумм",
          "sha256" in fields and "size" in fields and cmp_["same"] is False, fields)
    check("TP-M09-15 сравнение версий считает разницу размеров",
          cmp_["sizeDelta"] == len(B2) - len(B1), cmp_["sizeDelta"])

    # ---------- 4. Запрет перезаписи утверждённой версии ----------
    print("== M09: защита утверждённой версии ==")
    pm.ok("doc.status", id=DOC, to="Утверждён")
    st, code, _ = pm.err("doc.upload", id=DOC, v=1, name="spec.pdf",
                         base64=base64.b64encode(B1).decode())
    check("TP-M09-14 утверждённая версия не перезаписывается (VERSION_LOCKED)",
          st == 409 and code == "VERSION_LOCKED", (st, code))
    B2b = B2 + b"rev3\n"
    up3 = pm.ok("doc.upload", id=DOC, v=2, name="spec.pdf",
                base64=base64.b64encode(B2b).decode(), newVersion=True)
    check("TP-M09-14 явная новая версия после утверждения загружается",
          up3["version"].get("sha256") == sha(B2b), up3["version"].get("sha256"))
    check("TP-M09-14 после явной загрузки утверждённая v1 не изменилась",
          next(v for v in pm.ok("doc.card", id=DOC)["versions"] if int(v["v"]) == 1).get("sha256") == sha(B1))

    # ---------- 5. История документа и журнал ----------
    print("== M09: история документа и журнал M15 ==")
    hist = pm.ok("doc.history", id=DOC)
    check("AC-M09-21 история документа содержит все версии",
          sorted(int(v["v"]) for v in hist["versions"]) == [1, 2], [v["v"] for v in hist["versions"]])
    actions = [e.get("action") or "" for e in hist["events"]]
    check("AC-M09-21 история документа содержит события загрузки и утверждения",
          "Загружен файл версии документа" in actions and "Документ: Утверждён" in actions, actions[:8])
    ev = pm.ok("audit.search", module="docs", limit=200)
    up_events = [e for e in ev.get("items") or [] if e.get("objId") == DOC
                 and (e.get("action") or "") == "Загружен файл версии документа"]
    check("AC-M09-21 событие загрузки в журнале M15 хранит SHA-256 файла",
          bool(up_events) and any((e.get("details") or {}).get("sha256") in (sha(B1), sha(B2), sha(B2b))
                                  for e in up_events), len(up_events))

    # ---------- 6. Резервная копия файлов и проверка целостности ----------
    print("== M09: резервная копия файлов, целостность и восстановление ==")
    bk = pm.ok("doc.backup", id=DOC)
    raw = base64.b64decode(bk["base64"])
    pack = json.loads(raw.decode("utf-8"))
    check("AC-M09-23 резервная копия файлов несёт контрольную сумму пакета",
          bk.get("sha256") == sha(raw) and bk.get("files", 0) >= 1, (bk.get("files"), bk.get("sha256")))
    files = pack.get("files") or []
    check("TP-M09-37 копия ограничена документом и хранит SHA-256 каждой версии",
          files and all(f["docId"] == DOC for f in files)
          and all(f["sha256"] == sha(base64.b64decode(f["base64"])) for f in files),
          [(f["v"], f["sha256"][:8]) for f in files])
    bad = dict(pack)
    bad_files = [dict(f) for f in files]
    bad_files[0]["base64"] = base64.b64encode(b"tampered-content").decode()
    bad["files"] = bad_files
    res = pm.ok("doc.files.restore",
                data=base64.b64encode(json.dumps(bad, ensure_ascii=False).encode("utf-8")).decode())
    errs = [e for e in res.get("errors") or [] if "сумма" in (e.get("message") or "")]
    check("AC-M09-10 подмена содержимого в копии отклоняется проверкой целостности",
          bool(errs) and not any(r["docId"] == DOC and r["v"] == bad_files[0]["v"]
                                 for r in res.get("restored") or []), res.get("errors"))
    res2 = pm.ok("doc.files.restore", data=bk["base64"])
    check("TP-M09-38 восстановление файлов из копии возвращает контрольные суммы",
          len(res2.get("restored") or []) == len(files) and not res2.get("errors")
          and all(r["sha256"] == sha(base64.b64decode(f["base64"]))
                  for r, f in zip(sorted(res2["restored"], key=lambda x: int(x["v"])),
                                  sorted(files, key=lambda x: int(x["v"])))), res2.get("errors"))
    st, data, _ = pm.get_bytes("/api/files/%s/1" % DOC)
    check("AC-M09-08 после восстановления файл скачивается без искажений",
          st == 200 and data == B1, (st, len(data)))

    # ---------- 7. Модель: каталог, эталон, версии ----------
    print("== M10: выбор модели, верификация и версии ==")
    cat = pm.ok("model.catalog")
    BASE = next(m for m in cat["builtin"] if m["kernel"] == "labor")
    check("AC-M10-02 расчётная модель выбирается из каталога",
          BASE["status"] == "Верифицирована" and BASE.get("builtin") is True
          and any(k["key"] == "base" for k in BASE["inputs"]), BASE.get("code"))
    INS = {"base": 12000, "k": 1.5, "team": 6, "fund": 160}
    etalon = pm.ok("calc.run", title="Эталон трудоёмкости ОКР", model="labor", projectId=PID, inputs=INS)
    EXPECT = {o["k"]: o["v"] for o in etalon["outputs"]["outs"]}
    model = pm.ok("model.save", name="Трудоёмкость ОКР (адаптированная методика)", kernel="labor",
                  version="1.0", purpose="Оценка трудоёмкости этапов ОКР",
                  reference={"inputs": INS, "expected": EXPECT, "tolerance": 0.01})
    MODEL = model["id"]
    mv1 = pm.ok("model.verify", id=MODEL)
    check("AC-M10-02 модель верифицируется по эталонному примеру",
          mv1.get("status") == "Верифицирована" and (mv1.get("verification") or {}).get("ok") is True,
          mv1.get("status"))
    pm.ok("model.save", id=MODEL, version="1.1", purpose="Уточнённая методика (ревизия 1.1)")
    mv2 = pm.ok("model.verify", id=MODEL)
    vs = pm.ok("model.versions", id=MODEL)
    hist_actions = [h.get("action") or "" for h in vs.get("history") or []]
    check("TP-M10-23 версия модели повышается и сохраняется в истории",
          mv2.get("version") == "1.1" and vs.get("version") == "1.1"
          and hist_actions.count("Модель сохранена") >= 2
          and hist_actions.count("Верификация модели") >= 2, hist_actions)
    run = pm.ok("model.run", modelId=MODEL, inputs=INS, projectId=PID,
                title="Трудоёмкость ОКР по модели 1.1")
    outs = run["outputs"]
    check("TP-M10-23 в расчёте фиксируется версия модели",
          outs.get("modelVersion") == "1.1" and run.get("ver") == "1.1", (outs.get("modelVersion"), run.get("ver")))
    check("TP-M10-24 в расчёте фиксируется версия расчётного ядра",
          outs.get("engineVersion") == BASE["version"] == "2.0" and outs.get("kernel") == "labor",
          (outs.get("engineVersion"), BASE["version"]))
    check("TP-M10-24 версия модели и версия ядра различаются и обе доступны",
          outs.get("modelVersion") != outs.get("engineVersion"), (outs.get("modelVersion"), outs.get("engineVersion")))

    # ---------- 8. Параметры, результаты и контрольные суммы расчёта ----------
    print("== M10: параметры, результаты и контрольные суммы ==")
    calc = pm.ok("calc.run", title="Бюджет радиолинии", model="link", projectId=PID,
                 inputs={"f": 2400, "d": 30, "ptx": 30, "gtx": 32, "grx": 30, "lmisc": 2, "sens": -110})
    CALC = calc["id"]
    co = calc["outputs"]
    check("AC-M10-16 расчёт сохраняет параметры и результат",
          calc["inputs"]["d"] == 30 and len(co.get("outs") or []) == 3 and bool(co.get("verdict")),
          (calc["inputs"], len(co.get("outs") or [])))
    check("AC-M10-16 расчёт сохраняет контрольные суммы входа и выхода",
          co.get("inputSha") == pack_sha(calc["inputs"]) and co.get("outputSha") == pack_sha(co.get("outs") or [])
          and len(co.get("inputSha") or "") == 32 and len(co.get("outputSha") or "") == 32, co.get("inputSha"))
    check("AC-M10-16 расчёт сохраняет версию ядра",
          co.get("engineVersion") == "2.1" and co.get("modelVersion") == "2.1", co.get("engineVersion"))
    cs = pm.ok("calc.checksum", id=CALC)
    check("AC-M10-16 проверка целостности сверяет сохранённые контрольные суммы",
          cs["storedInputSha"] == co["inputSha"] and cs["storedOutputSha"] == co["outputSha"]
          and cs["inputSha"] == co["inputSha"] and cs["outputSha"] == co["outputSha"]
          and cs["inputsOk"] is True and cs["outputsOk"] is True, cs)
    check("AC-M10-16 проверка целостности возвращает версии модели и ядра",
          cs.get("engineVersion") == "2.1" and cs.get("modelVersion") == "2.1", cs.get("engineVersion"))
    rep = pm.ok("calc.reproduce", id=CALC)
    check("TP-M10-29 воспроизводимость подтверждается повторным прогоном ядра",
          rep.get("same") is True and not rep.get("diffs")
          and rep.get("engineVersion") == "2.1" and rep.get("runs") == 1, rep)
    card = pm.ok("calc.card", id=CALC)
    check("TP-M10-22 исходные данные сохраняются в карточке расчёта",
          card["calc"]["inputs"]["f"] == 2400 and card["calc"]["inputs"]["sens"] == -110, card["calc"]["inputs"])
    check("TP-M10-26 карточка расчёта отдаёт результат и историю запусков",
          len(card["calc"]["outputs"]["outs"]) == 3 and len(card.get("runs") or []) == 1, len(card.get("runs") or []))
    rerun = pm.ok("calc.rerun", id=CALC,
                  inputs={"f": 2400, "d": 40, "ptx": 30, "gtx": 32, "grx": 30, "lmisc": 2, "sens": -110})
    check("TP-M10-26 повторный запуск сохраняет прежний прогон и меняет контрольную сумму",
          len(rerun["runs"]) == 2 and rerun["runs"][0]["inputs"]["d"] == 30
          and rerun["outputs"]["outputSha"] != co["outputSha"], len(rerun["runs"]))
    cs2 = pm.ok("calc.checksum", id=CALC)
    check("AC-M10-16 после повторного запуска проверка целостности сходится с новыми данными",
          cs2["storedInputSha"] == rerun["outputs"]["inputSha"]
          and cs2["storedOutputSha"] == rerun["outputs"]["outputSha"]
          and cs2["inputsOk"] is True and cs2["outputsOk"] is True, cs2)

    # ---------- 9. Протокол расчёта: контрольные суммы внутри ----------
    print("== M10: протокол расчёта с контрольными суммами ==")
    csv_out = pm.ok("calc.export", id=CALC, format="csv")
    csv_txt = base64.b64decode(csv_out["base64"]).decode("utf-8", "replace")
    check("AC-M10-16 протокол расчёта содержит контрольные суммы входа и выхода",
          rerun["outputs"]["inputSha"] in csv_txt and rerun["outputs"]["outputSha"] in csv_txt,
          [l for l in csv_txt.splitlines() if "сумм" in l][:2])
    check("AC-M10-16 протокол расчёта не подменяет суммы прочерком",
          "Контрольная сумма входа;—" not in csv_txt.replace(",", ";"), "прочерк вместо суммы")
    pdf_out = pm.ok("calc.export", id=CALC, format="pdf")
    pdf_raw = base64.b64decode(pdf_out["base64"])
    check("TP-M10-27 протокол расчёта формируется в PDF",
          pdf_raw[:5] == b"%PDF-" and pdf_out.get("rows", 0) > 0, (pdf_raw[:5], pdf_out.get("rows")))
    st, code, _ = pm.err("calc.toDoc", id=CALC, projectId=PID)
    check("AC-M10-22 в M09 передаётся только проверенный расчёт (NOT_VERIFIED)",
          st == 409 and code == "NOT_VERIFIED", (st, code))
    pm.ok("calc.verify", id=CALC)
    todoc = pm.ok("calc.toDoc", id=CALC, projectId=PID)
    pdoc = todoc["doc"]
    pver = (pdoc.get("versions") or [{}])[0]
    check("TP-M10-25 протокол расчёта сохраняется в M09 отдельным документом",
          pdoc.get("status") == "Черновик" and pver.get("stored") is True
          and pver.get("name", "").endswith(".pdf"), (pdoc.get("code"), pver.get("name")))
    check("TP-M10-25 документ протокола хранит SHA-256 файла", len(pver.get("sha256") or "") == 64, pver.get("sha256"))
    links = pm.ok("doc.links", id=pdoc["id"])
    check("AC-M10-22 документ протокола связан с расчётом",
          any(l["kind"] == "calc" and l["id"] == CALC for l in links.get("links") or []), links.get("links"))
    check("AC-M10-22 расчёт хранит ссылку на документ протокола",
          pm.ok("calc.card", id=CALC)["calc"]["outputs"].get("docId") == pdoc["id"],
          pm.ok("calc.card", id=CALC)["calc"]["outputs"].get("docId"))
    st, data, _ = pm.get_bytes("/api/files/%s/1" % pdoc["id"])
    check("TP-M10-25 файл протокола скачивается и является PDF",
          st == 200 and data[:5] == b"%PDF-" and sha(data) == pver["sha256"], (st, data[:5]))

    # ---------- 10. Журнал M15: события расчёта ----------
    print("== M15: события расчёта и документа ==")
    cev = pm.ok("audit.search", module="calcs", limit=200)
    cacts = [e.get("action") or "" for e in cev.get("items") or []]
    check("AC-M10-23 журнал M15 фиксирует выполнение и проверку расчёта",
          "Расчёт выполнен" in cacts and "Расчёт проверен" in cacts, cacts[:8])
    check("TP-M10-35 журнал M15 фиксирует повторный запуск и передачу протокола в M09",
          "Повторный запуск расчёта" in cacts and "Протокол расчёта передан в M09" in cacts, cacts[:10])
    integ = adm.ok("audit.integrity", fromSeq=1)
    check("журнал M15 целостен после операций с хэшами и версиями", integ.get("ok") is True, integ.get("errors"))

    # ---------- 11. Свидетельство ----------
    print("== Свидетельство ==")
    self_txt = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("набор помечен как свидетельство AT-13",
          re.search(r"^TR: AT-13$", self_txt, flags=re.M) is not None)
    check("набор включён в приёмочный прогон",
          os.path.isfile(ACCEPT) and "hash_version_test.py" in open(ACCEPT, encoding="utf-8").read())

    adm.ok("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
