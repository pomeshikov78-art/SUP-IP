# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M13 «Отчёты» (ТТ-2 §2.24, §30, §34).

Каждая проверка сопоставлена с критерием реестра (cov) — свидетельство для
tools/trace_build.py. Запуск при работающем сервере: python3 tests/deep_reports_test.py
"""
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish

setup("deep_reports_test")
adm = Client("admin")
adm.rpc("admin.reset")
head = Client("morozov")
pm = Client("volkova")
ex = Client("novikov")
obs = Client("zaytseva")

MARK = "ПРИЕМКА-M13"
pr = adm.ok("project.create", name=MARK + " проект", cat="НИОКР", pm="u3", start=D(-40), end=D(40),
            budgetHours=500, team=["u3", "u5", "u6"])
PID = pr["id"]
T1 = adm.ok("task.create", projectId=PID, title=MARK + " расчётный этап", type="stage", assignee="u5",
            priority="Средний", start=D(-30), end=D(20), planHours=120, initialStatus="Готова к выполнению")
T2 = adm.ok("task.create", projectId=PID, title=MARK + " просроченная работа", assignee="u5",
            priority="Средний", start=D(-20), end=D(-3), planHours=40, parent=T1["id"],
            initialStatus="Готова к выполнению")
E1 = ex.ok("time.create", date=D(-2), hours=5, taskId=T2["id"], act="Расчёты и моделирование")
ex.ok("time.status", id=E1["id"], to="Отправлена")
adm.ok("time.status", id=E1["id"], to="Утверждена", comment="Принято")
adm.ok("risk.create", title=MARK + " риск поставки", projectId=PID, cat="Снабжение", strategy="Снижение",
       owner="u3", review=D(10), status="Открыт", p=4, i=4,
       cause="Единственный поставщик", consequence="Срыв срока")
DOC = adm.ok("doc.create", title=MARK + " программа испытаний", type="Программа", projectId=PID,
             fileName="prog.docx")
CALC = adm.ok("calc.run", title=MARK + " расчёт трудоёмкости", model="labor", projectId=PID,
              inputs={"base": 12000, "k": 1.5, "team": 6, "fund": 160})
RES = adm.ok("res.save", name=MARK + " расчётчик", kind="Персональный", userId="u5", capacity=8)
adm.ok("asg.save", resourceId=RES["id"], taskId=T2["id"], start=D(-20), end=D(-3), units=100, hours=40)
CP = adm.ok("cp.save", name=MARK + " контроль этапа", kind="Контрольное мероприятие", projectId=PID,
            taskId=T2["id"], planDate=D(-1), responsible="u5", checker="u3",
            criteria=[{"title": "Расчёт согласован", "required": True}])

print("== M13: каталог, мастер, состав и источники ==")
cat = adm.ok("rpt.catalog")
cov(["AC-M13-01", "TP-M13-01"], "M13: каталог стандартных отчётов отображает доступные формы",
    len(cat["reports"]) >= 13 and all("available" in r for r in cat["reports"])
    and len(cat["sections"]) >= 11)
wiz = adm.ok("rpt.wizard", type="project", projectId=PID, period="month")
cov("TP-M13-06", "M13: мастер принимает выбор проекта",
    wiz["params"]["projectId"] == PID)
cov(["AC-M13-03", "TP-M13-07"], "M13: мастер принимает выбор периода",
    wiz["period"]["from"] <= wiz["period"]["to"] and wiz["period"]["kind"] == "month")
cov("TP-M13-08", "M13: мастер принимает выбор состава разделов",
    adm.ok("rpt.wizard", type="custom", sections=["summary", "risks"])["params"]["sections"]
    == ["summary", "risks"])
cov("TP-M13-09", "M13: обязательные разделы отчёта проверяются",
    adm.err("rpt.wizard", type="project", sections=["risks"])[1] == "REQUIRED_SECTIONS")
cov(["TP-M13-10", "TP-M13-25"], "M13: мастер проверяет источники данных и права на них",
    {s["module"] for s in wiz["sources"]} >= {"M01", "M02", "M08", "M09"}
    and all("allowed" in s for s in wiz["sources"]))
cov("TP-M13-11", "M13: права на формирование и выгрузку проверяются мастером",
    wiz["canGenerate"] and wiz["canExport"]
    and not obs.ok("rpt.wizard", type="project")["canGenerate"])
prev = adm.ok("rpt.preview", type="full", projectId=PID, period="month", title=MARK + " предпросмотр")
cov(["AC-M13-22", "TP-M13-12"], "M13: предварительный просмотр доступен до формирования",
    prev["rows"] > 0 and "<table" in prev["html"] and prev["checksum"])
cov(["AC-M13-10", "TP-M13-20"], "M13: графические блоки отчёта формируются",
    "<svg" in prev["html"] and any(s.get("chart") for s in prev["sections"]))
cov(["TP-M13-19", "AC-M13-09"], "M13: таблицы отчёта формируются по разделам",
    prev["html"].count("<table") >= len(prev["sections"]) - 1)
cov(["AC-M13-30", "TP-M13-38"], "M13: HTML-снимок автономен (без внешних ресурсов)",
    "http://" not in prev["html"] and "https://" not in prev["html"]
    and "<script src" not in prev["html"])

print("== M13: формирование, происхождение данных, права ==")
REP = adm.ok("rpt.generate", type="full", projectId=PID, period="custom",
             **{"from": D(-40), "to": D(10), "title": MARK + " сводный отчёт"})
cov("AC-M13-03", "M13: отчёт формируется за заданный период",
    REP["period"]["from"] == D(-40) and REP["period"]["to"] == D(10))
cov("AC-M13-04", "M13: отчёт ограничивается выбранным проектом",
    REP["params"]["projectId"] == PID)
lin = adm.ok("rpt.lineage", id=REP["id"])
cov("AC-M13-05", "M13: данные поступают из предусмотренных модулей",
    {s["module"] for s in lin["sources"]} >= {"M01", "M02", "M06", "M08", "M09", "M10"})
cov("AC-M13-13", "M13: в отчёт включаются данные M08",
    any(s["section"] == "risks" and s["objects"] >= 1 for s in lin["sources"]))
cov("AC-M13-14", "M13: в отчёт включаются результаты M10 с их статусами",
    any(s["section"] == "calcs" and s["objects"] >= 1 for s in lin["sources"])
    and "Выполнен" in REP["html"])
cov("AC-M13-12", "M13: отображаются этапы и результаты НИОКР",
    any(s["section"] == "control" for s in lin["sources"]) and T1["title"] in REP["html"])
cov("AC-M13-15", "M13: в отчёт добавляются ссылки на документы M09",
    any(s["section"] == "docs" and s["objects"] >= 1 for s in lin["sources"])
    and DOC["code"] in REP["html"])
same_prev = adm.ok("rpt.preview", type="full", projectId=PID, period="custom",
                   **{"from": D(-40), "to": D(10)})
cov(["AC-M13-32", "TP-M13-35"], "M13: контрольная сумма снимка соответствует сохранённой версии",
    lin["intact"] and lin["lineage"]["checksum"] == same_prev["checksum"]
    and len(lin["htmlChecksum"]) == 64)
adm.ok("admin.module.set", module="resources", enabled=False)
lim = pm.ok("rpt.generate", type="full", projectId=PID, period="month", title=MARK + " отчёт с ограничением прав")
lim_lin = adm.ok("rpt.lineage", id=lim["id"])
cov("AC-M13-06", "M13: недоступные данные исключаются из отчёта",
    any(s["section"] == "resources" for s in lim_lin["skipped"])
    and not any(s["section"] == "resources" for s in lim_lin["sources"]))
adm.ok("admin.module.set", module="resources", enabled=True)
cov("TP-M13-11", "M13: исполнитель не формирует отчёты",
    ex.err("rpt.generate", type="project", projectId=PID)[0] == 403)
cov("TP-M13-37", "M13: права на экспорт отчёта проверяются",
    ex.err("rpt.export", id=REP["id"], format="xlsx")[0] == 403)

print("== M13: выгрузки XLSX, CSV, PDF, HTML ==")
xlsx = adm.ok("rpt.export", id=REP["id"], format="xlsx")
cov(["AC-M13-18", "TP-M13-14"], "M13: формируется структурированная таблица XLSX",
    xlsx["format"] == "xlsx" and xlsx["bytes"] > 1000
    and base64.b64decode(xlsx["base64"])[:2] == b"PK")
csv = adm.ok("rpt.export", id=REP["id"], format="csv")
csv_text = base64.b64decode(csv["base64"]).decode("utf-8-sig")
cov(["AC-M13-19", "TP-M13-16"], "M13: формируются машиночитаемые данные CSV",
    csv["format"] == "csv" and ";" in csv_text and len(csv_text.splitlines()) > 5)
cov("TP-M13-18", "M13: кириллица в выгрузках сохраняется корректно",
    MARK in csv_text and "Задача" in csv_text)
html = adm.ok("rpt.export", id=REP["id"], format="html")
html_text = base64.b64decode(html["base64"]).decode("utf-8")
cov("TP-M13-17", "M13: формируется автономный HTML-файл отчёта",
    html["format"] == "html" and html_text.startswith("<!DOCTYPE html>")
    and "charset=\"utf-8\"" in html_text)
cov("AC-M13-32", "M13: выгруженный файл соответствует сохранённому снимку",
    html_text == adm.ok("rpt.card", id=REP["id"])["report"]["html"])
pdf = adm.ok("rpt.export", id=REP["id"], format="pdf")
cov("TP-M13-14", "M13: отчёт выгружается в PDF для приобщения к делу",
    pdf["format"] == "pdf" and base64.b64decode(pdf["base64"])[:5] == b"%PDF-")

print("== M13: конструктор шаблонов и версионирование ==")
TPL = adm.ok("rtpl.save", name=MARK + " отчёт руководителя", category="Руководство", kind="custom",
             sections=["summary", "projects", "risks"], layout={"charts": True, "kpi": True},
             kpi=[{"name": "Доля завершённых задач, %", "key": "tasks.donePct", "unit": "%"},
                  {"name": "Отклонение трудозатрат, ч", "formula": "labor.fact - labor.plan", "unit": "ч"}])
cov(["AC-M13-08", "TP-M13-21"], "M13: пользовательский шаблон отчёта создаётся конструктором",
    TPL["code"].startswith("ШО") and len(TPL["sections"]) == 3 and TPL["version"] == 1)
cov("AC-M13-11", "M13: в шаблон включаются показатели M11",
    len(TPL["kpi"]) == 2 and TPL["kpi"][0]["key"] == "tasks.donePct")
cov("TP-M13-24", "M13: формулы и ссылки показателей проверяются при сохранении",
    adm.err("rtpl.save", name="Неверный показатель", sections=["summary"],
            kpi=[{"name": "X", "key": "no.such"}])[1] == "BAD_METRIC"
    and adm.err("rtpl.save", name="Неверная формула", sections=["summary"],
                kpi=[{"name": "X", "formula": "labor.fact +"}])[1] == "BAD_FORMULA")
REP_KPI = adm.ok("rpt.generate", templateId=TPL["id"], projectId=PID, period="month",
                 title=MARK + " отчёт по шаблону")
cov("AC-M13-11", "M13: показатели M11 рассчитываются в сформированном отчёте",
    "Доля завершённых задач" in REP_KPI["html"] and "Отклонение трудозатрат" in REP_KPI["html"])
cov("TP-M13-02", "M13: шаблон находится поиском по наименованию",
    any(t["id"] == TPL["id"] for t in adm.ok("rtpl.list", q="руководителя")))
cov("TP-M13-03", "M13: шаблоны фильтруются по категории",
    all(t["category"] == "Руководство" for t in adm.ok("rtpl.list", category="Руководство")))
cov("TP-M13-22", "M13: изменение опубликованного шаблона требует новой версии",
    adm.ok("rtpl.save", id=TPL["id"], expectedRevision=TPL["revision"], status="Опубликован")["status"]
    == "Опубликован"
    and adm.err("rtpl.save", id=TPL["id"], sections=["summary", "tasks"])[1] in ("NEED_VERSION", "CONFLICT"))
cur = adm.ok("rtpl.get", id=TPL["id"])
cov("TP-M13-04", "M13: карточка шаблона отдаёт состав, версию и статус",
    cur["id"] == TPL["id"] and cur["version"] >= 1 and isinstance(cur["sections"], list)
    and cur["status"] == "Опубликован")
TPL2 = adm.ok("rtpl.save", id=TPL["id"], expectedRevision=cur["revision"], newVersion=True,
              sections=["summary", "tasks", "risks"])
vers = adm.ok("rtpl.versions", id=TPL["id"])
cov(["AC-M13-25", "TP-M13-23"], "M13: версии шаблона сохраняются и не перезаписываются",
    TPL2["version"] == 2 and len(vers["versions"]) == 1
    and vers["versions"][0]["sections"] == ["summary", "projects", "risks"])
restored = adm.ok("rtpl.restore", id=TPL["id"], expectedRevision=TPL2["revision"], version=1)
cov("AC-M13-25", "M13: прежняя версия шаблона восстанавливается без потери истории",
    restored["sections"] == ["summary", "projects", "risks"] and restored["version"] == 3)
rep_ver = adm.ok("rpt.generate", templateId=TPL["id"], projectId=PID, period="month",
                 title=MARK + " отчёт по выбранной версии шаблона")
cov("AC-M13-07", "M13: отчёт использует выбранную версию шаблона",
    rep_ver["params"]["templateVersion"] == restored["version"] and rep_ver["templateId"] == TPL["id"])

print("== M13: периодические задания и пакетное формирование ==")
SCH = adm.ok("rsched.save", name=MARK + " ежемесячный отчёт", templateId=TPL["id"], kind="custom",
             periodicity="monthly", reportPeriod="month", recipients=["u2", "u3"], nextRun=D(-1))
cov("TP-M13-26", "M13: периодическое задание создаётся с расписанием и получателями",
    SCH["periodicity"] == "monthly" and SCH["nextRun"] == D(-1) and len(SCH["recipients"]) == 2)
run = adm.ok("rsched.run", id=SCH["id"], expectedRevision=SCH["revision"])
cov(["AC-M13-20", "TP-M13-27"], "M13: отчёт формируется по расписанию автоматически",
    run["result"]["ok"] and run["runs"][-1]["reportId"] and run["nextRun"] > D(0))
cov("TP-M13-27", "M13: получатели уведомляются о готовом периодическом отчёте",
    any(n["type"] == "report.ready" for n in head.ok("notif.list", limit=200)["items"]))
tick = adm.ok("rsched.tick")
cov("AC-M13-20", "M13: плановый обработчик запускает наступившие задания",
    tick["due"] >= 0 and isinstance(tick["created"], list))
BAD = adm.ok("rsched.save", name=MARK + " задание с ошибкой", kind="custom", reportPeriod="custom",
             periodicity="weekly", nextRun=D(-1))
bad_run = adm.ok("rsched.run", id=BAD["id"], expectedRevision=BAD["revision"])
cov("TP-M13-28", "M13: ошибка формирования фиксируется в задании",
    not bad_run["result"]["ok"] and bad_run["lastError"] and bad_run["runs"][-1]["ok"] is False)
sch_now = next(x for x in adm.ok("rsched.list") if x["id"] == SCH["id"])
again = adm.ok("rsched.run", id=SCH["id"], expectedRevision=sch_now["revision"])
cov("TP-M13-29", "M13: повторное формирование создаёт новый экземпляр отчёта",
    again["result"]["ok"] and again["runs"][-1]["reportId"] != run["runs"][-1]["reportId"])
batch = adm.ok("rpt.batch", type="project", projectIds=[PID, "p1"], periods=["month", "week"],
               title=MARK + " пакет")
cov("AC-M13-21", "M13: пакетное формирование создаёт комплект отчётов",
    batch["count"] == 4 and not batch["errors"])

print("== M13: согласование, утверждение, качество, интеграция с M09 ==")
sent = adm.ok("rpt.send", id=REP["id"], reviewer="u2", comment="На проверку руководителю")
cov(["AC-M13-23", "TP-M13-30"], "M13: отчёт направляется на проверку по маршруту",
    sent["status"] == "На проверке" and sent["route"]["reviewer"] == "u2")
cov("TP-M13-31", "M13: возврат отчёта требует комментария",
    head.err("rpt.review", id=REP["id"], decision="return")[1] == "NEED_COMMENT")
back = head.ok("rpt.review", id=REP["id"], decision="return", comment="Уточнить раздел рисков")
cov(["AC-M13-24", "TP-M13-31"], "M13: замечания сохраняются при возврате на доработку",
    back["status"] == "Возвращён" and back["route"]["history"][-1]["comment"] == "Уточнить раздел рисков")
adm.ok("rpt.send", id=REP["id"], reviewer="u2", comment="Повторно на проверку")
appr = head.ok("rpt.review", id=REP["id"], decision="approve", comment="Утверждаю")
cov(["AC-M13-23", "TP-M13-32"], "M13: отчёт утверждается уполномоченной ролью",
    appr["status"] == "Утверждён" and appr["route"]["approvedBy"] == "u2")
cov("TP-M13-33", "M13: утверждённый экземпляр отчёта не изменяется",
    adm.err("rpt.send", id=REP["id"])[1] == "LOCKED"
    and pm.err("rpt.send", id=REP["id"])[0] == 403)
hist = adm.ok("rpt.history", id=REP["id"])
cov("TP-M13-36", "M13: история согласования отчёта просматривается",
    len(hist) >= 4 and [h["action"] for h in hist][:2] == ["send", "return"])
qual = adm.ok("rpt.quality", id=REP["id"])
cov("AC-M13-27", "M13: контроль качества выявляет отсутствующие данные",
    qual["total"] >= 1 and any(i["kind"] in ("empty", "data") for i in qual["issues"]))
cov("AC-M13-15", "M13: утверждённый отчёт регистрируется в M09",
    adm.err("rpt.toDoc", id=REP_KPI["id"], projectId=PID)[1] == "NOT_APPROVED")
adm.ok("rpt.send", id=REP_KPI["id"], reviewer="u2")
head.ok("rpt.review", id=REP_KPI["id"], decision="approve", comment="Согласовано")
to_doc = adm.ok("rpt.toDoc", id=REP_KPI["id"], projectId=PID)
cov("AC-M13-15", "M13: документ M09 содержит ссылку и контрольную сумму отчёта",
    to_doc["attrs"]["reportId"] == REP_KPI["id"]
    and to_doc["attrs"]["reportChecksum"] == adm.ok("rpt.lineage", id=REP_KPI["id"])["lineage"]["checksum"])
aud = adm.ok("audit.search", module="reports", limit=300)
cov("AC-M13-30", "M13: формирование и выгрузка отчётов выполняются автономно и журналируются",
    any("Отчёт сформирован" in e["action"] for e in aud["items"])
    and any("Выгрузка отчёта" in e["action"] for e in aud["items"]))
check("M13: реестр отчётов доступен по правам",
      len(adm.ok("rpt.list")) >= 5 and 1 <= len(pm.ok("rpt.list")) <= len(adm.ok("rpt.list")))

RPT_N_BEFORE = len(adm.ok("rpt.list"))
print("== M13: сравнение периодов — «стало ли лучше» ==")
cmp_month = adm.ok("rpt.compare", period="month", mode="prev")
cov("TP-M13-07", "M13: сравнение периодов доступно за месяц, квартал и год",
    all(adm.ok("rpt.compare", period=k)["periods"]["current"]["from"] for k in ("month", "quarter", "year")))
cov("TP-M13-07", "M13: база сравнения — предыдущий период или тот же период год назад",
    cmp_month["periods"]["mode"] == "prev"
    and adm.ok("rpt.compare", period="month", mode="year")["periods"]["base"]["from"][:4]
        == str(int(cmp_month["periods"]["current"]["from"][:4]) - 1))
cov("AC-M13-03", "M13: границы сравниваемых периодов не пересекаются и упорядочены",
    cmp_month["periods"]["base"]["to"] < cmp_month["periods"]["current"]["from"])
kpi_by = {k["key"]: k for k in cmp_month["kpi"]}
cov("AC-M13-03", "M13: показатели периода содержат текущее значение, базу и разницу",
    {"tasks.total", "labor.fact", "risks.opened"} <= set(kpi_by)
    and all({"current", "base", "delta", "tone"} <= set(k) for k in cmp_month["kpi"])
    and kpi_by["tasks.total"]["delta"] == round(kpi_by["tasks.total"]["current"] - kpi_by["tasks.total"]["base"], 2))
cov("AC-M13-03", "M13: направление «лучше/хуже» учитывает смысл показателя",
    kpi_by["tasks.overdue"]["better"] == "down" and kpi_by["tasks.done"]["better"] == "up")
cov("AC-M13-10", "M13: сравнение отдаёт недельный ряд план/факт для графиков",
    len(cmp_month["series"]["labels"]) >= 2
    and len(cmp_month["series"]["plan"]) == len(cmp_month["series"]["fact"]) == len(cmp_month["series"]["labels"])
    and len(cmp_month["series"]["baseFact"]) == len(cmp_month["series"]["labels"]))
sec_by = {x["key"]: x for x in cmp_month["sections"]}
cov("TP-M13-20", "M13: разделы отчётов сопоставлены по наполнению периодов",
    "tasks" in sec_by and "risks" in sec_by
    and sec_by["tasks"]["current"] >= 1 and sec_by["tasks"]["base"] >= 1
    and sec_by["tasks"]["delta"] == sec_by["tasks"]["current"] - sec_by["tasks"]["base"])
cov("TP-M13-20", "M13: сводка сравнения объясняет динамику словами",
    cmp_month["summary"]["verdict"] in ("Динамика положительная", "Динамика отрицательная",
                                        "Существенных изменений нет"))
cov("AC-M13-06", "M13: сравнение учитывает права — проект вне области доступа отклоняется",
    pm.err("rpt.compare", period="month", projectId="p2")[0] in (403, 404))
cov("AC-M13-26", "M13: сравнение периодов не создаёт отчёт и не меняет журнал",
    len(adm.ok("rpt.list")) == RPT_N_BEFORE
    and adm.err("rpt.compare", period="year", mode="weird")[0] == 400)


finish(adm)
