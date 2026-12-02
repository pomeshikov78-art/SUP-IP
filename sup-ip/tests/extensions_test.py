# -*- coding: utf-8 -*-
"""Сквозные регрессионные проверки расширений M00–M13.

Запуск при работающем демо-сервере:
    python3 tests/extensions_test.py [--base http://127.0.0.1:8000]
Тест изолированно сбрасывает демо-набор до и после прохода.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
PASS = 0
FAIL = 0


def check(name, condition, extra=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print("  ok  " + name)
    else:
        FAIL += 1
        detail = str(extra)
        print("FAIL  %s  %s" % (name, detail[:700] + ("…" if len(detail) > 700 else "")))


class Client:
    def __init__(self):
        self.cookie = None

    def req(self, method, path, body=None, raw=False, ctype="application/json"):
        data = None if body is None else (body if raw else json.dumps(body, ensure_ascii=False).encode("utf-8"))
        request = urllib.request.Request(BASE + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", ctype)
        if self.cookie:
            request.add_header("Cookie", self.cookie)
        try:
            response = urllib.request.urlopen(request, timeout=30)
            status, headers, payload = response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            status, headers, payload = exc.code, exc.headers, exc.read()
        cookie = headers.get("Set-Cookie") or ""
        if "supip_sid=" in cookie:
            value = cookie.split("supip_sid=", 1)[1].split(";", 1)[0]
            self.cookie = "supip_sid=" + value if value else None
        if "application/json" in (headers.get("Content-Type") or ""):
            return status, json.loads(payload.decode("utf-8"))
        return status, payload

    def login(self, login, password="demo"):
        return self.req("POST", "/api/login", {"login": login, "password": password})

    def rpc(self, rpc_action, **payload):
        return self.req("POST", "/api/rpc", {"action": rpc_action, "payload": payload})


def result(response):
    return response[1].get("result") or {}


def error_code(response):
    return (response[1].get("error") or {}).get("code")


def main():
    global BASE
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=BASE)
    args = parser.parse_args()
    BASE = args.base.rstrip("/")

    admin = Client()
    admin.login("admin")
    admin.rpc("admin.reset")
    try:
        print("== M00: состояние, показатели, фильтры и layout ==")
        status, state_response = admin.req("GET", "/api/state")
        state = state_response["state"]
        expected_ext = {"metrics", "dashboardFilters", "dashboardLayouts", "projectTemplates", "deviationRecords", "docRoutes", "calcInputSets", "reportDefinitions", "reportSchedules"}
        check("state.ext содержит реестры расширений", status == 200 and expected_ext <= set(state.get("ext") or {}), list((state.get("ext") or {}).keys()))
        status, page = admin.req("GET", "/")
        check("SPA подключает modules_ext.js", status == 200 and b'/modules_ext.js' in page)
        status, script = admin.req("GET", "/modules_ext.js")
        check("статический модуль отдаётся как JavaScript", status == 200 and b"App.extMetricModal" in script)

        response = admin.rpc("ext.save", kind="dashboard_filter", title="Небезопасный фильтр", status="Активен", payload={"source": "tasks", "filters": [{"field": "title;DROP TABLE tasks", "op": "eq", "value": "x"}]})
        check("произвольное поле фильтра отклонено", response[0] == 400 and error_code(response) == "VALIDATION", response[1])
        response = admin.rpc("ext.save", kind="dashboard_filter", title="Активные задачи", status="Активен", payload={"source": "tasks", "filters": [{"field": "status", "op": "eq", "value": "В работе"}]})
        check("сохранённый фильтр создан", response[0] == 200, response[1].get("error"))
        filter_id = result(response)["id"]
        response = admin.rpc("ext.save", kind="dashboard_metric", title="Активные задачи M00", status="Активен", payload={"definition": {"source": "tasks", "aggregation": "count", "filters": [], "savedFilterId": filter_id}})
        check("показатель с savedFilterId создан", response[0] == 200, response[1].get("error"))
        metric_id = result(response)["id"]
        response = admin.rpc("metric.preview", id=metric_id)
        check("metric.preview реально применяет сохранённый фильтр", response[0] == 200 and result(response).get("count") == len([t for t in state["tasks"] if t["status"] == "В работе"]), response[1])
        response = admin.rpc("metric.preview", definition={"source": "tasks", "aggregation": "sum", "field": "progress; SELECT pg_sleep(5)", "filters": []})
        check("агрегация произвольного выражения запрещена", response[0] == 400, response[1])
        response = admin.rpc("ext.save", kind="dashboard_layout", title="Персональная панель", status="Активна", payload={"intervalSec": 30, "defaultFilterId": filter_id})
        check("layout дашборда сохранён", response[0] == 200, response[1].get("error"))
        response = admin.rpc("builder.set", keys=["kpi_portfolio", "metric:" + metric_id])
        check("builder.set принимает серверный пользовательский показатель", response[0] == 200, response[1].get("error"))

        print("== M01–M05: шаблоны, atomic bulk, WIP, Гант и ресурсы ==")
        pm = Client()
        pm.login("volkova")
        response = pm.rpc("ext.save", kind="project_template", title="Шаблон интеграционного проекта", status="Действует", payload={"tasks": [
            {"title": "Проектирование", "startOffset": 0, "endOffset": 5, "planHours": 80, "type": "task"},
            {"title": "Испытания", "startOffset": 6, "endOffset": 10, "planHours": 80, "type": "task"},
            {"title": "Приёмка", "startOffset": 11, "endOffset": 11, "planHours": 0, "type": "milestone"},
        ]})
        check("пользовательский шаблон проекта создан", response[0] == 200, response[1].get("error"))
        template_id = result(response)["id"]
        response = pm.rpc("project.template.apply", templateId=template_id, name="Проект расширений", start="2026-12-01", end="2026-12-31", budgetHours=500, pm="u3", cat="НИОКР", team=["u5", "u6"], desc="Тест M00–M13")
        check("шаблон атомарно создаёт обычный проект и задачи", response[0] == 200 and len(result(response).get("tasks") or []) == 3, response[1])
        project = result(response)["project"]
        tasks = result(response)["tasks"]
        project_id = project["id"]
        response = pm.rpc("project.bulk", ids=[project_id, "missing-project"], action="update", cat="Продуктовый")
        check("project.bulk отклоняет группу с ошибочным элементом", response[0] in (400, 404), response[1])
        _, current = pm.req("GET", "/api/state")
        unchanged = next(p for p in current["state"]["projects"] if p["id"] == project_id)
        check("project.bulk откатил изменение первого проекта", unchanged["cat"] == project["cat"], unchanged["cat"])
        response = pm.rpc("task.bulk", ids=[tasks[0]["id"], "missing-task"], action="update", priority="Высокий")
        check("task.bulk отклоняет группу с ошибочным элементом", response[0] in (400, 404), response[1])
        _, current = pm.req("GET", "/api/state")
        unchanged = next(t for t in current["state"]["tasks"] if t["id"] == tasks[0]["id"])
        check("task.bulk откатил изменение первой задачи", unchanged["priority"] == tasks[0]["priority"], unchanged["priority"])

        response = pm.rpc("ext.save", kind="kanban_config", title="WIP нового проекта", status="Активна", projectId=project_id, payload={"columns": [{"key": "work", "title": "В работе", "visible": True, "wip": 1}]})
        check("персональный WIP сохранён", response[0] == 200, response[1].get("error"))
        for task in tasks[:2]:
            for next_status in ("Новая", "Запланирована", "Готова к выполнению"):
                pm.rpc("task.status", id=task["id"], to=next_status)
        response = pm.rpc("task.status", id=tasks[0]["id"], to="В работе")
        check("первая задача входит в WIP-колонку", response[0] == 200, response[1].get("error"))
        response = pm.rpc("task.status", id=tasks[1]["id"], to="В работе")
        check("вторая задача получает отдельный WIP_LIMIT", response[0] == 409 and error_code(response) == "WIP_LIMIT", response[1])
        response = pm.rpc("gantt.summary", projectId=project_id)
        check("gantt.summary возвращает CPM и контекстные KPI", response[0] == 200 and "kpi" in result(response) and "critical" in result(response), response[1])
        response = pm.rpc("resource.plan", **{"from": "2026-12-01", "to": "2026-12-15"})
        check("resource.plan строит матрицу и прогноз", response[0] == 200 and result(response).get("matrix") and "forecast" in result(response), response[1])
        response = pm.rpc("resource.assign", taskId=tasks[1]["id"], userId="u5")
        check("назначение проверяет прогноз после добавления задачи", response[0] == 409 and error_code(response) == "RESOURCE_OVERLOAD", response[1])
        response = pm.rpc("resource.assign", taskId=tasks[1]["id"], userId="u5", allowOverload=True)
        check("перегрузка допускается только явным разрешением", response[0] == 200 and result(response).get("assignee") == "u5", response[1])

        print("== M06: непроектные часы, видимость и атомарный импорт ==")
        executor = Client()
        executor.login("novikov")
        response = executor.rpc("time.create", date="2026-12-02", hours=2, act="Администрирование", comment="Непроектная активность")
        check("непроектная запись создаётся без taskId/projectId", response[0] == 200 and not result(response).get("taskId") and not result(response).get("projectId"), response[1])
        nonproject_id = result(response).get("id")
        other = Client()
        other.login("kozlova")
        _, other_state = other.req("GET", "/api/state")
        check("непроектные часы не видны другому исполнителю", nonproject_id not in {x["id"] for x in other_state["state"]["time"]})
        _, before_state = executor.req("GET", "/api/state")
        before_count = len(before_state["state"]["time"])
        response = executor.rpc("time.import", rows=[{"date": "2026-12-02", "hours": 1, "act": "Администрирование"}, {"date": "2026-12-02", "hours": 99, "act": "Администрирование"}])
        check("импорт часов с ошибкой строки отклонён IMPORT_ROW", response[0] == 400 and error_code(response) == "IMPORT_ROW", response[1])
        _, after_state = executor.req("GET", "/api/state")
        check("импорт часов атомарно откачен", len(after_state["state"]["time"]) == before_count, (before_count, len(after_state["state"]["time"])))
        response = admin.rpc("time.export", **{"from": "2026-12-01", "to": "2026-12-31"})
        check("CSV трудозатрат содержит непроектную активность", response[0] == 200 and "Непроектная активность" in result(response).get("content", ""), response[1])

        print("== M07: отклонения, мероприятия, вехи и этапы ==")
        response = pm.rpc("ext.save", kind="control_deviation", title="Отклонение испытаний", status="Новое", projectId=project_id, ownerId="u5", payload={"severity": "Высокая", "due": "2026-12-03"})
        check("самостоятельное отклонение создано", response[0] == 200, response[1].get("error"))
        deviation_id = result(response)["id"]
        response = pm.rpc("ext.save", kind="corrective_action", title="Повторить испытания", status="Запланировано", projectId=project_id, ownerId="u5", payload={"deviationId": deviation_id, "due": "2026-12-05"})
        check("корректирующее мероприятие связано с отклонением", response[0] == 200 and result(response)["payload"]["deviationId"] == deviation_id, response[1])
        response = pm.rpc("control.deviation.status", id=deviation_id, to="В работе")
        check("workflow отклонения меняет статус", response[0] == 200 and result(response).get("status") == "В работе", response[1])
        response = pm.rpc("ext.save", kind="control_milestone", title="Контрольная веха", status="Запланирована", projectId=project_id, payload={"date": "2026-12-20"})
        check("веха контроля создана", response[0] == 200, response[1].get("error"))
        response = pm.rpc("ext.save", kind="rd_stage", title="Этап ОКР", status="Активен", projectId=project_id, payload={"due": "2026-12-25"})
        check("этап ОКР создан", response[0] == 200, response[1].get("error"))

        print("== M09: последовательный маршрут и статус документа ==")
        response = pm.rpc("doc.create", title="Протокол испытаний", type="Протокол", projectId=project_id, fileName="protocol.txt", fileSize=4)
        doc_id = result(response)["id"]
        status, _ = pm.req("POST", "/api/files/%s/1?name=protocol.txt" % doc_id, b"test", raw=True, ctype="application/octet-stream")
        check("файл документа зарегистрирован", status == 200)
        response = pm.rpc("doc.route.start", docId=doc_id, steps=[{"userId": "u2"}, {"userId": "u1"}])
        check("маршрут из двух последовательных шагов запущен", response[0] == 200 and result(response)["payload"]["current"] == 0, response[1])
        route_id = result(response)["id"]
        response = pm.rpc("doc.status", id=doc_id, to="Утверждён")
        check("прямой статус заблокирован активным маршрутом", response[0] == 409 and error_code(response) == "ROUTE_ACTIVE", response[1])
        response = admin.rpc("doc.route.decide", routeId=route_id, decision="approve")
        check("второй согласующий не может перескочить очередь", response[0] == 403, response[1])
        head = Client()
        head.login("morozov")
        response = head.rpc("doc.route.decide", routeId=route_id, decision="approve", comment="Проверено")
        check("первый шаг переводит маршрут ко второму", response[0] == 200 and result(response)["payload"]["current"] == 1, response[1])
        response = admin.rpc("doc.route.decide", routeId=route_id, decision="approve", comment="Утверждено")
        check("последний шаг завершает маршрут", response[0] == 200 and result(response).get("status") == "Согласован", response[1])
        _, docs_state = admin.req("GET", "/api/state")
        doc = next(x for x in docs_state["state"]["docs"] if x["id"] == doc_id)
        check("маршрут реально утвердил документ M09", doc["status"] == "Утверждён", doc["status"])

        print("== M10: управляемый набор исходных данных ==")
        response = pm.rpc("calc.model.catalog")
        model = result(response)["models"][0]
        inputs = {x["key"]: x["min"] for x in model["inputs"]}
        response = pm.rpc("ext.save", kind="calc_input_set", title="Исходные данные испытаний", status="Проверен", projectId=project_id, payload={"model": model["key"], "inputs": inputs})
        check("набор исходных данных проходит calc_validate", response[0] == 200, response[1].get("error"))
        input_set_id = result(response)["id"]
        response = pm.rpc("calc.input.apply", inputSetId=input_set_id, title="Расчёт из управляемого набора")
        check("набор запускает существующий calc.run", response[0] == 200 and result(response).get("model") == model["key"], response[1])
        response = pm.rpc("calc.input.export", inputSetId=input_set_id)
        check("набор исходных данных экспортируется CSV", response[0] == 200 and result(response).get("fileName", "").endswith(".csv"), response[1])

        print("== M12: события, конфликты, CSV и ICS ==")
        event_data = dict(title="Совместный разбор", date="2026-12-10", time="10:00", durationMin=60, participants=["u3", "u5"], projectId=project_id)
        response = pm.rpc("calendar.create", **event_data)
        check("событие с длительностью и проектом создано", response[0] == 200 and result(response).get("durationMin") == 60, response[1])
        first_event = result(response)["id"]
        response = pm.rpc("calendar.create", **dict(event_data, title="Пересекающееся событие", time="10:30"))
        check("пересечение возвращает CALENDAR_CONFLICT", response[0] == 409 and error_code(response) == "CALENDAR_CONFLICT", response[1])
        response = pm.rpc("calendar.create", **dict(event_data, title="Пересекающееся событие", time="10:30", allowConflicts=True))
        check("разрешение конфликта требует обоснование", response[0] == 400, response[1])
        response = pm.rpc("calendar.create", **dict(event_data, title="Разрешённое пересечение", time="10:30", allowConflicts=True, resolution="Совместное участие согласовано"))
        check("обоснованное пересечение сохранено", response[0] == 200, response[1].get("error"))
        response = pm.rpc("calendar.move", id=first_event, date="2026-12-10", time="10:45", durationMin=60)
        check("перенос на пересекающееся время возвращает CALENDAR_CONFLICT", response[0] == 409 and error_code(response) == "CALENDAR_CONFLICT", response[1])
        response = pm.rpc("calendar.move", id=first_event, date="2026-12-10", time="10:45", durationMin=60,
                          allowConflicts=True, resolution="Перенос согласован со всеми участниками")
        check("перенос с обоснованным разрешением сохранён", response[0] == 200 and result(response).get("time") == "10:45", response[1])
        response = pm.rpc("calendar.export", format="ics", **{"from": "2026-12-01", "to": "2026-12-31"})
        ics = result(response).get("content", "")
        check("ICS экспорт содержит VEVENT и DTSTAMP", response[0] == 200 and "BEGIN:VEVENT" in ics and "DTSTAMP:" in ics, response[1])
        response = other.rpc("calendar.import", events=ics, allowConflicts=True, resolution="Пересечения перенесены из исходного календаря")
        check("ICS импорт создаёт события атомарно", response[0] == 200 and result(response).get("count", 0) >= 2, response[1])
        _, cal_state = other.req("GET", "/api/state")
        before_cal = len(cal_state["state"]["calEvents"])
        response = other.rpc("calendar.import", events=[{"title": "CSV valid", "date": "2026-12-12", "time": "09:00"}, {"title": "CSV invalid", "date": "bad", "time": "10:00"}])
        check("ошибочный календарный импорт отклонён", response[0] == 400, response[1])
        _, cal_state_after = other.req("GET", "/api/state")
        check("календарный импорт откатил всю группу", len(cal_state_after["state"]["calEvents"]) == before_cal)

        print("== M13: шаблон, lineage, расписание, согласование и M09 ==")
        response = pm.rpc("ext.save", kind="report_template", title="Только риски", status="Действует", payload={"sections": ["risks", "sources"]})
        template_report_id = result(response).get("id")
        check("шаблон отчёта создан", response[0] == 200, response[1].get("error"))
        response = pm.rpc("ext.save", kind="report_definition", title="Риски проекта расширений", status="Действует", projectId=project_id, payload={"reportType": "summary", "templateId": template_report_id, "params": {"projectId": project_id}})
        definition_id = result(response).get("id")
        check("определение отчёта создано", response[0] == 200, response[1].get("error"))
        response = pm.rpc("report.definition.run", definitionId=definition_id)
        report = result(response)
        check("шаблон реально управляет разделами HTML", response[0] == 200 and "Риски" in report.get("html", "") and "Портфель проектов" not in report.get("html", ""), response[1])
        check("отчёт M13 хранит lineage шаблона и ревизии", (report.get("params") or {}).get("templateId") == template_report_id and (report.get("params") or {}).get("sourceRev") is not None, report.get("params"))
        report_id = report.get("id")
        response = pm.rpc("report.submit", id=report_id)
        check("report.submit меняет статус и уведомляет согласующих", response[0] == 200 and result(response).get("status") == "На согласовании", response[1])
        response = head.rpc("report.approve", id=report_id)
        check("существующий report.approve завершает согласование", response[0] == 200 and result(response).get("status") == "Утверждён", response[1])
        response = pm.rpc("report.schedule.save", title="Ежедневные риски", status="Активно", payload={"reportType": "risks", "frequency": "daily", "nextRun": 1, "params": {"projectId": project_id}, "recipients": ["u2"]})
        schedule_id = result(response).get("id")
        check("расписание отчёта сохранено", response[0] == 200, response[1].get("error"))
        response = pm.rpc("report.schedule.run", id=schedule_id)
        check("ручной запуск расписания создаёт обычный отчёт M13", response[0] == 200 and result(response).get("code", "").startswith("ОТ-"), response[1])
        response = pm.rpc("report.toDoc", id=report_id)
        registration = result(response)
        registered_doc = registration.get("doc") or {}
        check("отчёт зарегистрирован в M09 с сохранённым файлом v1", response[0] == 200 and registered_doc.get("versions", [{}])[0].get("stored") is True and registration.get("uploadRequired") is False, response[1])
        if registered_doc:
            status, content = pm.req("GET", "/api/files/%s/1" % registered_doc["id"])
            check("HTML-файл отчёта читается из хранилища M09", status == 200 and report["html"].encode("utf-8") == content, (status, len(content)))
        response = pm.rpc("report.toDoc", id=report_id)
        check("повторная регистрация не создаёт дубликат", response[0] == 409 and error_code(response) == "ALREADY_REGISTERED", response[1])

        print("== Backup: доменные записи включены ==")
        status, backup = admin.req("GET", "/api/backup")
        domain_rows = (backup.get("tables") or {}).get("domain_records") or []
        check("backup содержит созданные записи расширений", status == 200 and any(x.get("id") == deviation_id for x in domain_rows), (status, len(domain_rows)))
        response = admin.req("POST", "/api/restore", backup)
        check("restore с domain_records выполнен", response[0] == 200 and response[1].get("ok"), response[1])
        _, restored = admin.req("GET", "/api/state")
        restored_ext = restored["state"]["ext"]
        check("restore восстановил отклонения, маршруты и определения отчётов",
              deviation_id in {x["id"] for x in restored_ext["deviationRecords"]} and
              route_id in {x["id"] for x in restored_ext["docRoutes"]} and
              definition_id in {x["id"] for x in restored_ext["reportDefinitions"]})
        if registered_doc:
            status, content = admin.req("GET", "/api/files/%s/1" % registered_doc["id"])
            check("restore сохранил HTML-файл зарегистрированного отчёта", status == 200 and content == report["html"].encode("utf-8"), status)
    finally:
        admin.rpc("admin.reset")

    print("\nИТОГ: %d ok, %d FAIL" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
