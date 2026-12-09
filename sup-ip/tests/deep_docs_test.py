# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M09 «Документы» и M10 «Инженерные расчёты».

Основание: ТТ-2 §2.22, §26 (M09), §2.23, §29 (M10).
Каждая проверка сопоставлена с критерием реестра (cov) — свидетельство для
tools/trace_build.py. Запуск при работающем сервере: python3 tests/deep_docs_test.py
"""
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish

setup("deep_docs_test")
adm = Client("admin")
adm.rpc("admin.reset")
head = Client("morozov")
pm = Client("volkova")
ex = Client("novikov")
ex2 = Client("kozlova")
outsider = Client("orlov")
obs = Client("zaytseva")

MARK = "ПРИЕМКА-M09-M10"
pr = adm.ok("project.create", name=MARK + " проект", cat="НИОКР", pm="u3", start=D(-30), end=D(60),
            budgetHours=400, team=["u3", "u5", "u6"])
PID = pr["id"]
TASK = adm.ok("task.create", projectId=PID, title=MARK + " расчётный этап", assignee="u5",
              priority="Средний", start=D(-20), end=D(20), planHours=80, initialStatus="Готова к выполнению")
RISK = adm.ok("risk.create", title=MARK + " риск отказа тракта", projectId=PID, cat="Технические",
              strategy="Снижение", owner="u3", review=D(10), status="Открыт", p=4, i=4,
              cause="Отсутствие входного фильтра", consequence="Срыв испытаний")

PDF_B64 = adm.ok("doc.export", format="pdf")["base64"] if False else None
TXT = ("%s · программа и методика испытаний\nРаздел 1. Калибровка антенного тракта\n"
       "Раздел 2. Проверка чувствительности приёмника\n" % MARK).encode("utf-8")
TXT_B64 = base64.b64encode(TXT).decode()
PNG_B64 = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

print("== M09: регистрация, форматы, размеры, пакетная загрузка ==")
fmt = adm.ok("doc.formats")
cov("AC-M09-03", "M09: справочник допустимых форматов и лимит размера опубликованы",
    "pdf" in fmt["formats"] and "exe" not in fmt["formats"] and fmt["maxSizeMb"] > 0)
D1 = adm.ok("doc.create", title=MARK + " ПМИ", type="Методика", projectId=PID, fileName="pmi.txt",
            fileSize=len(TXT))
cov(["AC-M09-06", "TP-M09-02"], "M09: документ регистрируется с присвоением номера",
    D1["code"].startswith("Д-") and D1["status"] == "Черновик")
cov(["AC-M09-11", "TP-M09-27"], "M09: документ связан с проектом M01",
    D1["projectId"] == PID)
up1 = adm.ok("doc.upload", id=D1["id"], v=1, name="pmi.txt", base64=TXT_B64)
cov("TP-M09-25", "M09: текстовый файл версии сохраняется с контрольной суммой",
    up1["version"]["size"] == len(TXT) and len(up1["version"]["sha256"]) == 64)
cov(["AC-M09-03", "TP-M09-09"], "M09: недопустимый формат файла отклоняется",
    adm.err("doc.upload", id=D1["id"], v=1, name="setup.exe", base64=TXT_B64)[1] == "BAD_FORMAT"
    and adm.err("doc.create", title="Скрипт", type="Прочее", projectId=PID, fileName="run.bat")[1]
    == "BAD_FORMAT")
cov(["AC-M09-04", "TP-M09-08"], "M09: превышение лимита размера выявляется",
    adm.err("doc.create", title="Большой файл", type="Прочее", projectId=PID, fileName="big.pdf",
            fileSize=40 * 1024 * 1024)[1] == "FILE_TOO_LARGE")
reg = adm.ok("doc.export", format="pdf")
D_PDF = adm.ok("doc.create", title=MARK + " реестр (PDF)", type="Реестр", projectId=PID,
               fileName="registry.pdf", fileSize=len(reg["base64"]))
adm.ok("doc.upload", id=D_PDF["id"], v=1, name="registry.pdf", base64=reg["base64"])
cov("TP-M09-03", "M09: загрузка PDF выполняется",
    adm.ok("doc.preview", id=D_PDF["id"])["kind"] == "pdf")
reg_docx = adm.ok("doc.export", format="docx")
D_DOCX = adm.ok("doc.create", title=MARK + " реестр (DOCX)", type="Реестр", projectId=PID,
                fileName="registry.docx", fileSize=len(reg_docx["base64"]))
adm.ok("doc.upload", id=D_DOCX["id"], v=1, name="registry.docx", base64=reg_docx["base64"])
cov("TP-M09-04", "M09: загрузка DOCX выполняется",
    adm.ok("doc.preview", id=D_DOCX["id"])["format"] == "docx")
reg_xlsx = adm.ok("doc.export", format="xlsx")
D_XLSX = adm.ok("doc.create", title=MARK + " реестр (XLSX)", type="Реестр", projectId=PID,
                fileName="registry.xlsx", fileSize=len(reg_xlsx["base64"]))
adm.ok("doc.upload", id=D_XLSX["id"], v=1, name="registry.xlsx", base64=reg_xlsx["base64"])
cov("TP-M09-05", "M09: загрузка XLSX выполняется",
    adm.ok("doc.preview", id=D_XLSX["id"])["format"] == "xlsx")
D_IMG = adm.ok("doc.create", title=MARK + " схема стенда", type="Схема", projectId=PID,
               fileName="stand.png", fileSize=100)
adm.ok("doc.upload", id=D_IMG["id"], v=1, name="stand.png", base64=PNG_B64)
cov("TP-M09-06", "M09: загрузка изображения выполняется",
    adm.ok("doc.preview", id=D_IMG["id"])["kind"] == "image")
batch = adm.ok("doc.batch", projectId=PID, items=[
    {"title": MARK + " пояснительная записка", "type": "Пояснительная записка", "fileName": "pz.docx",
     "fileSize": 2048, "classifier": {"cipher": "ПЗ-01", "category": "Проектная", "stage": "Разработка"}},
    {"title": MARK + " таблица измерений", "type": "Протокол", "fileName": "meas.csv",
     "base64": base64.b64encode("Канал;Уровень\n1;-72\n2;-75".encode()).decode()},
    {"title": MARK + " недопустимый файл", "type": "Прочее", "fileName": "tool.exe", "fileSize": 10}])
cov(["AC-M09-02", "TP-M09-07"], "M09: пакетная загрузка обрабатывает файлы и ведёт протокол ошибок",
    len(batch["created"]) == 2 and len(batch["errors"]) == 1 and batch["errors"][0]["n"] == 3)

print("== M09: карточка, классификатор, версии ==")
adm.ok("doc.attrs", id=D1["id"], data={"cipher": "ПМИ-01", "category": "Испытательная", "stage": "Разработка",
                                       "grif": "Открытый", "author": "u5", "checker": "u3", "approver": "u2",
                                       "keywords": ["испытания", "калибровка"], "reviewDate": D(60),
                                       "sheets": 12, "department": "Отдел испытаний"})
card = adm.ok("doc.card", id=D1["id"])
cov("TP-M09-02", "M09: карточка документа содержит классификатор и полные реквизиты",
    card["classifier"]["cipher"] == "ПМИ-01" and card["attrs"]["sheets"] == "12")
cov("TP-M09-16", "M09: статус документа изменяется по правилам модуля",
    adm.ok("doc.status", id=D1["id"], to="На согласовании")["status"] == "На согласовании")
adm.ok("doc.status", id=D1["id"], to="Черновик")
v2 = adm.ok("doc.version", id=D1["id"], fileName="pmi_v2.txt", fileSize=len(TXT) + 100)
adm.ok("doc.upload", id=D1["id"], v=2, name="pmi_v2.txt",
       base64=base64.b64encode(TXT + b"\nRev.2\n").decode())
cov("TP-M09-13", "M09: история версий документа сохраняется",
    len(v2["versions"]) == 2 and v2["status"] == "Черновик")
cmp_ = adm.ok("doc.compare", id=D1["id"], v1=1, v2=2)
cov("TP-M09-15", "M09: сравнение метаданных версий показывает различия",
    not cmp_["same"] and any(d["field"] == "size" for d in cmp_["diffs"]))
hist = adm.ok("doc.history", id=D1["id"])
cov(["AC-M09-21", "TP-M09-39"], "M09: операции с документом фиксируются в журнале M15",
    hist["total"] >= 3 and len(hist["versions"]) == 2
    and any("файл" in e["action"].lower() for e in hist["events"]))
cov("TP-M09-40", "M09: одновременное изменение карточки разрешается по ревизии",
    adm.err("doc.attrs", id=D1["id"], data={"note": "устаревшая правка"},
            expectedRevision=card["doc"]["revision"])[0] == 409)

print("== M09: маршрут согласования ==")
cov("TP-M09-17", "M09: маршрут согласования создаётся с ролями и сроками",
    len(adm.ok("doc.route.set", id=D1["id"], mode="sequential",
               steps=[{"role": "Проверяющий", "user": "u3", "deadline": D(2)},
                      {"role": "Утверждающий", "user": "u2", "deadline": D(5)}])["route"]["steps"]) == 2)
cov("TP-M09-18", "M09: без маршрута документ не направляется на согласование",
    adm.err("doc.route.send", id=D_XLSX["id"])[1] == "NO_ROUTE")
sent = adm.ok("doc.route.send", id=D1["id"])
cov("TP-M09-18", "M09: документ направляется по маршруту с уведомлениями",
    sent["status"] == "На согласовании" and sent["route"]["steps"][0]["status"] == "На согласовании")
cov("TP-M09-19", "M09: замечания требуют комментария",
    pm.err("doc.route.decide", id=D1["id"], decision="remarks")[1] == "NEED_COMMENT")
back = pm.ok("doc.route.decide", id=D1["id"], decision="remarks", comment="Уточнить раздел 2")
cov("TP-M09-19", "M09: возврат на доработку фиксируется в маршруте",
    back["status"] == "Возвращён" and back["route"]["history"][-1]["decision"] == "remarks")
adm.ok("doc.route.send", id=D1["id"], newRound=True)
pm.ok("doc.route.decide", id=D1["id"], decision="approve", comment="Проверено")
step2 = head.ok("doc.route.decide", id=D1["id"], decision="approve", comment="Согласовано")
cov("TP-M09-18", "M09: последовательный маршрут проходится по шагам",
    step2["route"]["steps"][1]["status"] == "Согласовано" and step2["status"] == "Согласован")
cov("TP-M09-20", "M09: утверждение недоступно до прохождения всех шагов",
    adm.err("doc.route.approve", id=D_XLSX["id"])[1] in ("ROUTE_INCOMPLETE", "NO_ROUTE"))
appr = head.ok("doc.route.approve", id=D1["id"], comment="Утверждаю")
cov("TP-M09-20", "M09: документ утверждается уполномоченной ролью",
    appr["status"] == "Утверждён" and appr["route"]["approvedBy"] == "u2")
cov("TP-M09-14", "M09: утверждённая версия не перезаписывается",
    adm.err("doc.version", id=D1["id"], fileName="pmi_v3.txt")[1] == "VERSION_LOCKED"
    and adm.err("doc.upload", id=D1["id"], v=2, name="pmi_v2.txt", base64=TXT_B64)[1] == "VERSION_LOCKED")
cov("TP-M09-14", "M09: новая версия утверждённого документа загружается явно",
    len(adm.ok("doc.version", id=D1["id"], fileName="pmi_v3.txt", newVersion=True)["versions"]) == 3)
accepted = head.ok("doc.accept", id=D1["id"], comment="Принят в состав КД")
cov("TP-M09-02", "M09: приёмка документа проверяет классификатор, версию и маршрут",
    accepted["status"] == "Действует" and accepted["attrs"]["acceptance"]["version"] == 3)

print("== M09: предпросмотр, поиск, устаревание, архив ==")
pv_txt = adm.ok("doc.preview", id=D1["id"], v=1)
cov(["AC-M09-16", "TP-M09-25"], "M09: предпросмотр текстового файла открывается",
    pv_txt["kind"] == "text" and "Калибровка" in pv_txt["text"])
pv_img = adm.ok("doc.preview", id=D_IMG["id"])
cov(["AC-M09-16", "TP-M09-24"], "M09: предпросмотр изображения открывается",
    pv_img["kind"] == "image" and pv_img["base64"] == PNG_B64)
pv_pdf = adm.ok("doc.preview", id=D_PDF["id"])
cov(["AC-M09-16", "TP-M09-23"], "M09: предпросмотр PDF открывается",
    pv_pdf["kind"] == "pdf" and pv_pdf["base64"].startswith("JVBERi"))
cov("AC-M09-17", "M09: при просмотре старой версии выдаётся предупреждение",
    pv_txt["stale"] and any("более новая версия" in r for r in pv_txt["reasons"]))
adm.ok("doc.attrs", id=D_IMG["id"], data={"reviewDate": D(-3)})
stale = adm.ok("doc.stale")
cov("AC-M09-17", "M09: реестр устаревших документов выявляет просроченный пересмотр",
    any(x["id"] == D_IMG["id"] for x in stale["items"]))
found = adm.ok("doc.search", q="ПМИ", projectId=PID)
cov(["AC-M09-14", "TP-M09-21"], "M09: поиск по метаданным находит документ",
    found["total"] >= 1 and any(x["id"] == D1["id"] for x in found["items"]))
cov("TP-M09-21", "M09: поиск фильтруется по классификатору и типу",
    adm.ok("doc.search", type="Методика", stage="Разработка", projectId=PID)["total"] >= 1
    and adm.ok("doc.search", q="несуществующий документ", projectId=PID)["total"] == 0)
cov("TP-M09-22", "M09: полнотекстовый поиск требует включённого компонента",
    adm.err("doc.search", q="калибровка", mode="fulltext")[1] == "FULLTEXT_DISABLED")
adm.ok("doc.search.config", fulltext=True)
ft = adm.ok("doc.search", q="чувствительности", mode="fulltext")
cov("TP-M09-22", "M09: полнотекстовый поиск находит документ по содержимому файла",
    ft["total"] >= 1 and any(x.get("where") == "fulltext" for x in ft["items"]))
arch = adm.ok("doc.archive", id=D_IMG["id"], reason="Замена схемы")
cov("AC-M09-19", "M09: архивирование сохраняет документ, версии и файлы",
    arch["status"] == "Архивный" and len(arch["versions"]) == 1)
rest = adm.ok("doc.restore", id=D_IMG["id"])
cov("AC-M09-20", "M09: документ восстанавливается из архива с прежним статусом",
    rest["status"] == arch["attrs"]["archive"]["from"])

print("== M09: связи, комплекты, выгрузка, резервная копия, права ==")
cov("TP-M09-27", "M09: связь документа с проектом сохраняется",
    any(x["kind"] == "project" for x in adm.ok("doc.link", id=D1["id"], kind="project", targetId=PID)["links"]))
cov("TP-M09-28", "M09: связь документа с задачей M02 сохраняется",
    any(x["kind"] == "task" and x["id"] == TASK["id"]
        for x in adm.ok("doc.link", id=D1["id"], kind="task", targetId=TASK["id"])["links"]))
cov("TP-M09-29", "M09: связь документа с риском M08 сохраняется",
    any(x["kind"] == "risk" and x["id"] == RISK["id"]
        for x in adm.ok("doc.link", id=D1["id"], kind="risk", targetId=RISK["id"])["links"]))
CP = adm.ok("cp.save", name=MARK + " контроль документации", kind="Контрольное мероприятие", projectId=PID,
            taskId=TASK["id"], planDate=D(5), responsible="u5", checker="u3",
            criteria=[{"title": "ПМИ согласована", "required": True}])
cov("TP-M09-30", "M09: связь документа с контрольной точкой M07 сохраняется",
    any(x["kind"] == "controlPoint" and x["id"] == CP["id"]
        for x in adm.ok("doc.link", id=D1["id"], kind="controlPoint", targetId=CP["id"])["links"]))
cov("TP-M09-28", "M09: связь с объектом другого проекта отклоняется",
    adm.err("doc.link", id=D1["id"], kind="task", targetId="t1")[1] in ("CROSS_PROJECT", "NOT_FOUND"))
kit = adm.ok("doc.kit.save", name=MARK + " комплект КД", projectId=PID,
             required=[{"type": "Методика", "title": "ПМИ"}, {"type": "Протокол испытаний"}])
cov("TP-M09-31", "M09: комплект документов формируется по составу позиций",
    len(kit["kit"]["required"]) == 2 and kit["kit"]["code"].startswith("КД"))
chk = adm.ok("doc.kit.check", id=kit["kit"]["id"])
cov("TP-M09-32", "M09: проверка комплектности выявляет отсутствующие документы",
    not chk["complete"] and chk["present"] == 1 and len(chk["missing"]) == 1)
cov("TP-M09-32", "M09: некомплект блокирует закрытие комплекта",
    adm.err("doc.kit.close", id=kit["kit"]["id"])[1] == "KIT_INCOMPLETE")
D_PROT = adm.ok("doc.create", title=MARK + " протокол испытаний", type="Протокол испытаний",
                projectId=PID, fileName="prot.pdf", fileSize=len(reg["base64"]))
adm.ok("doc.upload", id=D_PROT["id"], v=1, name="prot.pdf", base64=reg["base64"])
adm.ok("doc.status", id=D_PROT["id"], to="Утверждён")
kit2 = adm.ok("doc.kit.save", id=kit["kit"]["id"], expectedRevision=kit["kit"]["revision"],
              required=[{"type": "Методика", "title": "ПМИ"}, {"type": "Протокол испытаний"}])
cov("TP-M09-32", "M09: комплект считается укомплектованным при действующих документах",
    kit2["check"]["complete"] and kit2["kit"]["status"] == "Укомплектован")
cov("TP-M09-31", "M09: укомплектованный комплект закрывается",
    adm.ok("doc.kit.close", id=kit["kit"]["id"])["status"] == "Закрыт")
exp = adm.ok("doc.export", format="xlsx", projectId=PID)
cov("TP-M09-35", "M09: реестр документов выгружается в файл",
    exp["format"] == "xlsx" and exp["rows"] >= 5 and len(exp["base64"]) > 500)
bk = adm.ok("doc.backup", id=D1["id"])
cov("TP-M09-37", "M09: резервная копия файлов документа формируется с контрольной суммой",
    bk["files"] >= 1 and len(bk["sha256"]) == 64)
restore = adm.ok("doc.files.restore", data=bk["base64"])
cov("TP-M09-38", "M09: файлы восстанавливаются из резервной копии",
    len(restore["restored"]) == bk["files"] and not restore["errors"])
cov("TP-M09-36", "M09: наблюдатель не изменяет документы",
    obs.err("doc.upload", id=D1["id"], v=1, name="x.txt", base64=TXT_B64)[0] == 403
    and obs.err("doc.archive", id=D1["id"])[0] == 403)
cov("TP-M09-36", "M09: исполнитель не утверждает документ",
    ex.err("doc.route.approve", id=D1["id"])[0] == 403)
aud = adm.ok("audit.search", module="docs", limit=400)
cov("TP-M09-39", "M09: события документов присутствуют в журнале M15",
    any("Пакетная загрузка" in e["action"] for e in aud["items"])
    and any("восстановлены" in e["action"] for e in aud["items"]))

print("== M10: каталог моделей, паспорт, верификация ==")
cat = adm.ok("model.catalog")
cov("TP-M10-02", "M10: каталог содержит базовые ядра и пользовательские модели",
    len(cat["builtin"]) >= 6 and "custom" in cat)
BASE = next(m for m in cat["builtin"] if m["kernel"] == "labor")
INS = {"base": 12000, "k": 1.5, "team": 6, "fund": 160}
etalon = adm.ok("calc.run", title=MARK + " эталонный расчёт", model="labor", projectId=PID, inputs=INS)
EXPECT = {o["k"]: o["v"] for o in etalon["outputs"]["outs"] if o["k"] in ("total", "months")}
cov("TP-M10-05", "M10: числовые параметры расчёта принимаются и сохраняются",
    etalon["inputs"]["base"] == 12000 and etalon["status"] == "Выполнен")
MODEL = adm.ok("model.save", name=MARK + " трудоёмкость ОКР (адаптированная)", kernel="labor", version="1.0",
               purpose="Оценка трудоёмкости этапов ОКР для проектов подразделения",
               source="Методика предприятия М-07",
               inputs=[{"key": "base", "name": "Базовая трудоёмкость", "min": 100, "max": 200000, "unit": "ч"},
                       {"key": "k", "min": 0.5, "max": 2.5}, {"key": "team", "min": 1, "max": 50},
                       {"key": "fund", "min": 80, "max": 200}],
               reference={"inputs": INS, "expected": EXPECT, "tolerance": 0.01})
cov("TP-M10-04", "M10: пользовательская модель создаётся на проверенном ядре",
    MODEL["kernel"] == "labor" and MODEL["status"] == "Черновик")
passport = adm.ok("model.get", id=MODEL["id"])
cov("TP-M10-03", "M10: паспорт модели содержит назначение, параметры и эталон",
    passport["purpose"] and len(passport["inputs"]) == 4 and passport["reference"]["expected"])
cov("AC-M10-02", "M10: неверифицированная модель не запускается",
    adm.err("model.run", modelId=MODEL["id"], inputs=INS, projectId=PID, title="Ранний запуск")[1]
    == "MODEL_NOT_VERIFIED")
ver = adm.ok("model.verify", id=MODEL["id"])
cov("AC-M10-02", "M10: модель верифицируется по эталонному примеру",
    ver["status"] == "Верифицирована" and ver["verification"]["ok"])
MODEL2 = adm.ok("model.save", id=MODEL["id"], version="1.1",
                expectedRevision=adm.ok("model.get", id=MODEL["id"])["revision"],
                kernel="labor", name=MODEL["name"],
                reference={"inputs": INS, "expected": EXPECT, "tolerance": 0.01})
adm.ok("model.verify", id=MODEL2["id"])
mver = adm.ok("model.versions", id=MODEL["id"])
cov("TP-M10-04", "M10: версии модели сохраняются в истории",
    MODEL2["version"] == "1.1" and len(mver["history"]) >= 2)

print("== M10: исходные данные, импорт Excel, контроль параметров ==")
DS = adm.ok("ds.save", name=MARK + " набор исходных данных", projectId=PID, modelId=MODEL["id"],
            source="Ведомость трудоёмкости М-07", units="ч",
            columns=["base", "k", "team", "fund"], rows=[[12000, 1.5, 6, 160], [15000, 1.2, 8, 160]])
cov("TP-M10-22", "M10: исходные данные сохраняются с источником и контрольной суммой",
    DS["source"] and len(DS["checksum"]) == 32 and len(DS["rows"]) == 2)
cov(["AC-M10-04", "TP-M10-07"], "M10: отсутствующие обязательные параметры выявляются",
    adm.err("model.run", modelId=MODEL["id"], inputs={"base": 12000}, projectId=PID,
            title="Неполные параметры")[0] == 400)
cov("TP-M10-08", "M10: выход параметра за диапазон модели отклоняется",
    adm.err("model.run", modelId=MODEL["id"], inputs=dict(INS, k=9), projectId=PID,
            title="Вне диапазона")[0] == 400)
cov(["AC-M10-06", "TP-M10-10"], "M10: несовместимые единицы измерения блокируются",
    adm.err("model.run", modelId=MODEL["id"], inputs=INS, projectId=PID, title="Чужая размерность",
            units={"base": "кг"})[1] == "UNIT_MISMATCH")
cov("TP-M10-09", "M10: шаблон Excel содержит единицы и диапазоны параметров",
    adm.ok("calc.excel", modelId=MODEL["id"], format="xlsx")["rows"] == 4)
imp_src = "Базовая трудоёмкость\tСложность\tКоманда\tФонд\n12000\t1,5\t6\t160\n15000\t1,2\t8\t160\n20000\t1,0\n"
prev = adm.ok("ds.preview", data=imp_src, modelId=MODEL["id"],
              mapping={"Базовая трудоёмкость": "base", "Сложность": "k", "Команда": "team", "Фонд": "fund"})
cov("TP-M10-12", "M10: предварительный просмотр импорта показывает строки до записи",
    prev["total"] == 2 and len(prev["rows"]) == 2)
cov("TP-M10-13", "M10: столбцы файла сопоставляются параметрам модели",
    prev["rows"][0]["base"] == 12000 and prev["mapping"]["Сложность"] == "k")
cov("TP-M10-14", "M10: ошибки импорта отображаются построчно",
    any(e.get("line") == 4 for e in prev["errors"]) and prev["critical"])
IMP = adm.ok("ds.import", name=MARK + " импорт Excel", projectId=PID, modelId=MODEL["id"], data=imp_src,
             source="Выгрузка Excel: ведомость трудоёмкости")
cov("TP-M10-11", "M10: импорт табличной выгрузки Excel выполняется",
    len(IMP["dataset"]["rows"]) == 2 and IMP["dataset"]["columns"][0] == "Базовая трудоёмкость")
cov("TP-M10-14", "M10: протокол ошибок импорта сохраняется",
    len(IMP["errors"]) == 1 and IMP["errors"][0]["line"] == 4)
cov("TP-M10-15", "M10: запуск на непроверенных исходных данных запрещён",
    adm.err("model.run", modelId=MODEL["id"], inputs=INS, projectId=PID, title="Непроверенные данные",
            datasetId=DS["id"])[1] == "DATASET_NOT_CHECKED")
val = adm.ok("ds.validate", id=DS["id"])
cov("TP-M10-07", "M10: набор исходных данных проверяется по модели",
    val["ok"] and val["rows"] == 2)
DS_TXT = adm.ok("ds.save", name=MARK + " набор с текстом", projectId=PID, modelId=MODEL["id"],
                columns=["base", "k", "team", "fund"], rows=[["много", 1.5, 6, 160]])
cov("TP-M10-06", "M10: текстовые значения в числовых параметрах выявляются проверкой",
    any(p["code"] == "TYPE" for p in adm.ok("ds.validate", id=DS_TXT["id"])["problems"]))

print("== M10: расчёт по модели, происхождение, контрольные суммы ==")
RUN = adm.ok("model.run", modelId=MODEL["id"], inputs=INS, projectId=PID, taskId=TASK["id"],
             title=MARK + " расчёт трудоёмкости", datasetId=DS["id"], units={"base": "ч"})
cov("AC-M10-11", "M10: успешный расчёт сохраняет результаты",
    RUN["status"] == "Выполнен" and RUN["outputs"]["ok"] is not None)
cov("AC-M10-08", "M10: источник исходных параметров сохраняется в расчёте",
    RUN["outputs"]["sources"]["dataset"] == DS["code"] and RUN["outputs"]["datasetId"] == DS["id"])
cov("TP-M10-23", "M10: версия модели фиксируется в расчёте",
    RUN["outputs"]["modelVersion"] == "1.1" and RUN["outputs"]["modelId"] == MODEL["id"])
cov("TP-M10-24", "M10: версия расчётного ядра фиксируется в расчёте",
    RUN["outputs"]["engineVersion"] == BASE["version"])
cov("TP-M10-22", "M10: исходные данные расчёта сохраняются в карточке",
    adm.ok("calc.card", id=RUN["id"])["calc"]["inputs"]["team"] == 6)
cs = adm.ok("calc.checksum", id=RUN["id"])
cov("AC-M10-16", "M10: контрольные суммы входных и выходных пакетов проверяются",
    cs["inputsOk"] and cs["outputsOk"] and cs["datasetOk"] and len(cs["inputSha"]) == 32)
cov("TP-M10-29", "M10: воспроизводимость расчёта подтверждается повторным прогоном",
    adm.ok("calc.reproduce", id=RUN["id"])["same"])
cov("TP-M10-26", "M10: карточка расчёта отдаёт результат, модель и набор данных",
    adm.ok("calc.card", id=RUN["id"])["dataset"]["id"] == DS["id"])
pdf = adm.ok("calc.export", id=RUN["id"], format="pdf")
cov("TP-M10-27", "M10: протокол расчёта формируется в PDF",
    pdf["format"] == "pdf" and pdf["base64"].startswith("JVBERi"))
xlsx = adm.ok("calc.export", id=RUN["id"], format="xlsx")
cov("TP-M10-28", "M10: результаты расчёта выгружаются в XLSX",
    xlsx["format"] == "xlsx" and xlsx["rows"] >= 8)
cov("TP-M10-25", "M10: протокол расчёта содержит паспорт, данные и результаты",
    pdf["rows"] >= 10)

print("== M10: очередь заданий, лимит, отмена, пакет, ошибки ==")
cfg = adm.ok("calc.queue.set", maxParallel=1, timeoutMs=30000)
J1 = adm.ok("calc.submit", modelId=MODEL["id"], inputs=INS, projectId=PID, title=MARK + " задание 1")
J2 = adm.ok("calc.submit", modelId=MODEL["id"], inputs=INS, projectId=PID, title=MARK + " задание 2")
cov("TP-M10-01", "M10: расчётное задание создаётся и ставится в очередь",
    J1["status"] == "В очереди" and J1["code"].startswith("Р-"))
q = adm.ok("calc.queue")
cov("AC-M10-10", "M10: при превышении лимита задания ожидают в очереди",
    q["limit"] == cfg["maxParallel"] and q["queued"] == 2)
tick = adm.ok("calc.tick")
cov("AC-M10-10", "M10: очередь исполняется в пределах лимита параллельных заданий",
    tick["processed"] == 1 and tick["waiting"] == 1)
cov("TP-M10-17", "M10: статус задания отображается по этапам жизненного цикла",
    adm.ok("calc.stages", id=J1["id"])["status"] == "Выполнен")
stages = adm.ok("calc.stages", id=J1["id"])["stages"]
cov("TP-M10-18", "M10: этапы исполнения задания фиксируются",
    len(stages) >= 3 and stages[-1]["stage"] == "Результат сохранён")
cov("AC-M10-13", "M10: задание в очереди отменяется",
    adm.ok("calc.cancel", id=J2["id"], reason="Изменены исходные данные")["status"] == "Отменён")
cov("AC-M10-13", "M10: исполненное задание повторно не отменяется",
    adm.err("calc.cancel", id=J1["id"])[1] == "BAD_STATE")
J_ERR = adm.ok("calc.submit", modelId=MODEL["id"], inputs={"base": 12000}, projectId=PID,
               title=MARK + " задание с ошибкой")
adm.ok("calc.tick")
err_card = adm.ok("calc.stages", id=J_ERR["id"])
cov(["AC-M10-12", "TP-M10-20"], "M10: ошибка расчёта фиксируется и отображается",
    err_card["status"] == "Ошибка" and "Частота" not in err_card["error"] and err_card["error"])
J_TO = adm.ok("calc.submit", modelId=MODEL["id"], inputs=INS, projectId=PID,
              title=MARK + " задание с нулевым бюджетом", timeoutMs=0)
adm.ok("calc.tick")
cov("TP-M10-19", "M10: превышение бюджета времени задания обрабатывается",
    adm.ok("calc.stages", id=J_TO["id"])["status"] == "Тайм-аут")
batch = adm.ok("calc.batch", projectId=PID, run=True, items=[
    {"modelId": MODEL["id"], "inputs": INS, "title": MARK + " пакет 1"},
    {"modelId": MODEL["id"], "inputs": dict(INS, base=20000), "title": MARK + " пакет 2"},
    {"modelId": "builtin:missing", "inputs": INS, "title": MARK + " пакет с ошибкой"}])
cov("AC-M10-24", "M10: пакет независимых заданий исполняется с протоколом ошибок",
    len(batch["created"]) == 2 and all(c["status"] == "Выполнен" for c in batch["created"])
    and len(batch["errors"]) == 1)
cov("AC-M10-26", "M10: неразрешённый исполняемый компонент не запускается",
    adm.err("calc.run", title="Внешний компонент", model="os.system", projectId=PID, inputs={})[0] == 400
    and adm.err("model.save", name="Внешнее ядро", kernel="shell")[0] == 400)
services = adm.ok("admin.services")["items"]
cov("AC-M10-25", "M10: расчёт выполняется автономно, без внешних сервисов",
    all(s["name"] in ("HTTP/RPC-сервер", "PostgreSQL", "Планировщик уведомлений", "Файловые журналы", "TLS")
        for s in services) and batch["created"][0]["status"] == "Выполнен")

print("== M10: проверка, приёмка, связи, документирование, архив, права ==")
cov("AC-M10-19", "M10: исполнитель не принимает расчёт",
    ex.err("calc.accept", id=RUN["id"])[0] == 403)
cov("AC-M10-18", "M10: результат передаётся проверяющему с уведомлением",
    any(n["type"] == "calc.verify" for n in head.ok("notif.list", limit=200)["items"]))
cov("TP-M10-30", "M10: непринятый расчёт не передаётся в M09",
    adm.err("calc.toDoc", id=RUN["id"])[1] == "NOT_VERIFIED")
verified = head.ok("calc.verify", id=RUN["id"])
cov(["AC-M10-18", "TP-M10-31"], "M10: проверка результата выполняется уполномоченной ролью независимо от автора",
    verified["status"] == "Проверен" and verified["verifiedBy"] == "u2"
    and verified["verifiedBy"] != RUN.get("by"))
accepted = head.ok("calc.accept", id=RUN["id"], comment="Результат принят как основание решения")
cov("AC-M10-19", "M10: утверждение расчёта доступно только уполномоченной роли",
    accepted["status"] == "Принят" and accepted["outputs"]["acceptance"]["acceptedBy"] == "u2")
cov(["AC-M10-21", "TP-M10-33"], "M10: расчёт связывается с техническим риском M08",
    any(x["kind"] == "risk" and x["id"] == RISK["id"]
        for x in adm.ok("calc.link", id=RUN["id"], kind="risk", targetId=RISK["id"])["links"]))
to_doc = adm.ok("calc.toDoc", id=RUN["id"])
cov("AC-M10-22", "M10: протокол расчёта сохраняется через M09",
    to_doc["doc"]["type"] == "Протокол" and to_doc["doc"]["versions"][0]["stored"])
cov("TP-M10-34", "M10: расчёт связывается с документом M09",
    any(x["kind"] == "doc" and x["id"] == to_doc["doc"]["id"]
        for x in adm.ok("calc.link", id=RUN["id"], kind="doc", targetId=to_doc["doc"]["id"])["links"]))
cov("AC-M10-27", "M10: пользователь не получает доступ к чужому закрытому расчёту",
    outsider.err("calc.card", id=RUN["id"])[0] in (403, 404)
    and obs.err("calc.card", id=RUN["id"])[0] in (403, 404)
    and not any(c["id"] == RUN["id"] for c in outsider.ok("calc.queue")["jobs"]))
cov("TP-M10-30", "M10: наблюдатель не запускает расчёты",
    obs.err("model.run", modelId=MODEL["id"], inputs=INS, projectId=PID, title="Нет прав")[0] == 403)
arch = adm.ok("calc.archive", id=RUN["id"], reason="Завершение этапа")
cov("AC-M10-28", "M10: архивный расчёт сохраняет историю и результаты",
    arch["status"] == "Архивный" and arch["outputs"]["archive"]["runs"] >= 1
    and len(adm.ok("calc.card", id=RUN["id"])["calc"]["outputs"]["outs"]) >= 5)
aud2 = adm.ok("audit.search", module="calcs", limit=400)
cov(["AC-M10-23", "TP-M10-35"], "M10: значимые действия расчётов зарегистрированы в M15",
    any("очередь" in e["action"] for e in aud2["items"])
    and any("Протокол расчёта передан" in e["action"] for e in aud2["items"]))
check("M09/M10: набор не оставляет незавершённых заданий",
      adm.ok("calc.queue")["queued"] == 0)

finish(adm)
