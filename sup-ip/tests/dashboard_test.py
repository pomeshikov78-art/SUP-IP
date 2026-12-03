# -*- coding: utf-8 -*-
"""HTTP-проверки M17: панели, sharing, версии, шаблоны, export и restore.
TR: DASH-01 DASH-02 DASH-03 DASH-04 DASH-05 DASH-06 DASH-07 DASH-08 DASH-09 DASH-10 DASH-11 DASH-12 DASH-13 DASH-14 DASH-15 DASH-16 DASH-17
FIX: BUG-012
Запуск при демо-сервере: python3 tests/dashboard_test.py [--base ...].
"""
import argparse
import sys

import extensions_test as base


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=base.BASE)
    args = parser.parse_args()
    base.BASE = args.base.rstrip("/")
    base.PASS = base.FAIL = 0
    check = base.check
    admin, pm, exe, other, observer, head = (base.Client() for _ in range(6))
    for client, login in ((admin, "admin"), (pm, "volkova"), (exe, "novikov"),
                          (other, "kozlova"), (observer, "zaytseva"), (head, "morozov")):
        client.login(login)
    admin.rpc("admin.reset")

    def state(client):
        status, response = client.req("GET", "/api/state")
        return response.get("state") or {} if status == 200 else {}

    def visible(client, key, rid):
        return rid in {x["id"] for x in (state(client).get("ext") or {}).get(key, [])}

    try:
        print("== M17: черновик, каталог и валидация ==")
        initial = state(admin)
        check("state.ext содержит каталоги M17", {"dashboards", "dashboardTemplates"} <= set((initial.get("ext") or {}).keys()))
        users = {u.get("login"): u["id"] for u in initial.get("users", []) if u.get("login")}
        exe_id, other_id = users.get("novikov", "u5"), users.get("kozlova", "u6")
        response = observer.rpc("dashboard.create", title="Запрещённая панель")
        check("observer без builder.edit не создаёт панель", response[0] == 403, response[1])
        response = pm.rpc("dashboard.create", title="M17 <script>alert(1)</script>", description="Приватный черновик", widgets=[])
        dashboard = base.result(response)
        did = dashboard.get("id")
        check("приватный черновик создан", response[0] == 200 and did and dashboard.get("status") == "Черновик", response[1])
        check("владелец видит черновик", visible(pm, "dashboards", did))
        check("другой исполнитель не видит черновик", not visible(exe, "dashboards", did))
        check("руководитель подразделения видит черновик по своей роли", visible(head, "dashboards", did))
        response = pm.rpc("dashboard.publish", id=did)
        check("пустая панель не публикуется", response[0] == 409 and base.error_code(response) == "DASHBOARD_INVALID", response[1])

        response = pm.rpc("ext.save", kind="dashboard_metric", title="M17: задачи в работе", status="Активен",
                          payload={"definition": {"source": "tasks", "aggregation": "count", "filters": [{"field": "status", "op": "eq", "value": "В работе"}], "period": {}}})
        metric_id = base.result(response).get("id")
        check("показатель для панели создан", response[0] == 200 and metric_id, response[1])
        widgets = [{"uid": "tasks", "key": "metric:" + metric_id, "title": "В работе", "size": "s"},
                   {"uid": "calendar", "key": "cal_week", "title": "Календарь", "size": "m"}]
        response = pm.rpc("dashboard.update", id=did, expectedRevision=1, widgets=[{"key": "unknown.widget"}])
        check("неизвестный виджет отклонён", response[0] == 400, response[1])
        response = pm.rpc("dashboard.update", id=did, expectedRevision=1, layout={"columns": 8})
        check("некорректная компоновка отклонена", response[0] == 400, response[1])
        response = pm.rpc("dashboard.update", id=did, expectedRevision=1, widgets=widgets,
                          layout={"columns": 2, "gap": 10, "rowHeight": 160}, refreshSec=30)
        dashboard = base.result(response)
        check("редактор сохраняет виджеты и layout", response[0] == 200 and len((dashboard.get("payload") or {}).get("widgets", [])) == 2 and dashboard.get("revision") == 2, response[1])
        response = pm.rpc("dashboard.preview", id=did)
        preview = base.result(response)
        pm_count = len([t for t in state(pm).get("tasks", []) if t.get("status") == "В работе"])
        check("preview вычисляет показатель по ACL владельца", response[0] == 200 and preview.get("errors") == 0 and preview["widgets"][0].get("count") == pm_count, preview)
        response = pm.rpc("dashboard.diagnostics", id=did)
        check("диагностика исправной панели", response[0] == 200 and base.result(response).get("healthy") is True and base.result(response)["widgets"][0].get("durationMs") is not None, response[1])

        print("== M17: публикация, sharing и изоляция ==")
        response = exe.rpc("dashboard.update", id=did, title="Чужая правка")
        check("чужое редактирование запрещено", response[0] == 403, response[1])
        response = pm.rpc("ext.save", kind="dashboard_definition", id=did, title="Обход")
        check("общий ext.save не изменяет панель M17", response[0] == 400, response[1])
        response = pm.rpc("ext.delete", id=did)
        check("общий ext.delete не удаляет панель M17", response[0] == 400, response[1])
        response = pm.rpc("dashboard.update", id=did, expectedRevision=1, description="stale")
        check("optimistic locking возвращает CONFLICT", response[0] == 409 and base.error_code(response) == "CONFLICT", response[1])
        response = pm.rpc("dashboard.publish", id=did, expectedRevision=2)
        dashboard = base.result(response)
        check("панель опубликована приватно", response[0] == 200 and dashboard.get("status") == "Опубликован" and dashboard.get("revision") == 3, response[1])
        check("публикация private не открывает доступ", not visible(exe, "dashboards", did))
        response = pm.rpc("dashboard.access", id=did, expectedRevision=3, access={"mode": "users", "userIds": [exe_id]})
        dashboard = base.result(response)
        check("доступ users сохранён", response[0] == 200 and dashboard.get("revision") == 4, response[1])
        check("выбранный пользователь видит панель", visible(exe, "dashboards", did))
        response = exe.rpc("dashboard.versions", id=did)
        check("получатель не читает приватную историю версий", response[0] == 403, response[1])
        check("невыбранный пользователь не видит панель", not visible(other, "dashboards", did))
        response = exe.rpc("dashboard.preview", id=did)
        exe_preview = base.result(response)
        exe_count = len([t for t in state(exe).get("tasks", []) if t.get("status") == "В работе"])
        check("получатель получает собственный ACL-расчёт", response[0] == 200 and exe_preview["widgets"][0].get("count") == exe_count, (exe_count, exe_preview))
        check("preview не содержит чужих строк задач", "tasks" not in exe_preview and "definition" not in exe_preview["widgets"][0], exe_preview)
        response = exe.rpc("dashboard.export", id=did)
        exported = base.result(response)
        check("export HTML доступен получателю", response[0] == 200 and exported.get("fileName", "").endswith(".html") and exported.get("count") == 2, response[1])
        audit_events = state(admin).get("events", [])
        check("прямой export пишет серверный аудит", any(e.get("action") == "Экспорт дашборда M17" and e.get("objId") == did for e in audit_events), audit_events[:3])
        check("export экранирует HTML и содержит ревизию", "<script>alert(1)</script>" not in exported.get("content", "") and "&lt;script&gt;" in exported.get("content", "") and "ревизия данных" in exported.get("content", ""), exported.get("content", "")[:300])
        response = other.rpc("dashboard.export", id=did)
        check("export без sharing запрещён", response[0] == 403, response[1])
        check("получателю доставлено dashboard.shared", any(n.get("type") == "dashboard.shared" and n.get("obj_id") == did for n in state(exe).get("notifications", [])))

        print("== M17: версии, восстановление и шаблоны ==")
        response = pm.rpc("dashboard.versions", id=did)
        versions = base.result(response).get("versions") or []
        check("истории редактирования/публикации/доступа сохранены", response[0] == 200 and len(versions) >= 3 and all("snapshot" not in v for v in versions), versions)
        response = pm.rpc("dashboard.restore", id=did, version=999)
        check("несуществующая версия не восстанавливается", response[0] == 404, response[1])
        response = pm.rpc("dashboard.restore", id=did, expectedRevision=4, version=versions[-1]["v"])
        restored_draft = base.result(response)
        check("версия восстановлена приватным черновиком", response[0] == 200 and restored_draft.get("status") == "Черновик" and restored_draft["payload"]["access"]["mode"] == "private", response[1])
        check("после restore черновик снова закрыт", not visible(exe, "dashboards", did))
        response = pm.rpc("dashboard.update", id=did, expectedRevision=restored_draft.get("revision"), widgets=widgets)
        restored_draft = base.result(response)
        response = pm.rpc("dashboard.publish", id=did, expectedRevision=restored_draft.get("revision"), access={"mode": "users", "userIds": [exe_id]})
        dashboard = base.result(response)
        check("восстановленная панель повторно опубликована", response[0] == 200 and dashboard.get("status") == "Опубликован", response[1])
        response = pm.rpc("dashboard.template.save", id=did, title="Общий шаблон M17")
        template = base.result(response); template_id = template.get("id")
        check("шаблон сохранён", response[0] == 200 and template_id, response[1])
        check("шаблон виден пользователю с builder.view", visible(exe, "dashboardTemplates", template_id))
        check("шаблон не расширяет права observer", not visible(observer, "dashboardTemplates", template_id))
        response = observer.rpc("dashboard.template.apply", templateId=template_id)
        check("применение шаблона требует builder.edit", response[0] == 403, response[1])
        response = exe.rpc("dashboard.template.apply", templateId=template_id, title="Личная панель исполнителя")
        own = base.result(response); own_id = own.get("id")
        check("шаблон создаёт независимый приватный черновик", response[0] == 200 and own_id and own.get("status") == "Черновик" and own["payload"]["access"]["mode"] == "private", response[1])
        check("владелец шаблона не видит чужой черновик", not visible(pm, "dashboards", own_id))
        response = exe.rpc("dashboard.template.delete", id=template_id)
        check("чужой шаблон удалить нельзя", response[0] == 403, response[1])

        print("== M17: roles/all, активация M00 и backup ==")
        response = pm.rpc("dashboard.access", id=did, expectedRevision=dashboard.get("revision"), access={"mode": "roles", "roles": ["exec"]})
        dashboard = base.result(response)
        check("доступ roles сохранён", response[0] == 200 and dashboard.get("revision") > 4, response[1])
        check("роль exec открывает панель обоим исполнителям", visible(exe, "dashboards", did) and visible(other, "dashboards", did))
        check("observer без builder.view остаётся без панели", not visible(observer, "dashboards", did))
        response = pm.rpc("dashboard.access", id=did, expectedRevision=dashboard.get("revision"), access={"mode": "unknown"})
        check("неизвестный режим доступа отклонён", response[0] == 400, response[1])
        response = pm.rpc("dashboard.access", id=did, access={"mode": "roles", "roles": ["ghost"]})
        check("неизвестная роль доступа отклонена", response[0] == 400, response[1])
        response = pm.rpc("dashboard.access", id=did, expectedRevision=dashboard.get("revision"), access={"mode": "all"})
        dashboard = base.result(response)
        check("режим all сохранён", response[0] == 200 and dashboard["payload"]["access"]["mode"] == "all", response[1])
        check("all не выдаёт модульное право observer и не уведомляет его", not visible(observer, "dashboards", did) and not any(n.get("type") == "dashboard.shared" and n.get("obj_id") == did for n in state(observer).get("notifications", [])))
        response = exe.rpc("dashboard.activate", id=did)
        check("персональная активация M00 сохранена", response[0] == 200 and base.result(response)["payload"].get("activeDashboardId") == did, response[1])
        pm_layouts = (state(pm).get("ext") or {}).get("dashboardLayouts", [])
        check("активация не меняет чужую layout", not pm_layouts or pm_layouts[0]["payload"].get("activeDashboardId") != did)

        status, backup = admin.req("GET", "/api/backup")
        rows = (backup.get("tables") or {}).get("domain_records") or []
        check("backup содержит панель, шаблон и активацию", status == 200 and did in {r.get("id") for r in rows} and template_id in {r.get("id") for r in rows} and any(r.get("kind") == "dashboard_layout" and (r.get("payload") or {}).get("activeDashboardId") == did for r in rows), len(rows))
        response = admin.req("POST", "/api/restore", backup)
        check("restore комплекта M17 выполнен", response[0] == 200 and response[1].get("ok"), response[1])
        # Штатный restore сохраняет только сессию администратора, инициировавшего операцию.
        for client, login in ((pm, "volkova"), (exe, "novikov"), (other, "kozlova"), (observer, "zaytseva"), (head, "morozov")):
            client.login(login)
        check("после restore панель и sharing сохранены", visible(exe, "dashboards", did) and visible(other, "dashboards", did))
        check("после restore шаблон и личная панель сохранены", visible(exe, "dashboardTemplates", template_id) and visible(exe, "dashboards", own_id))

        response = pm.rpc("dashboard.delete", id=own_id)
        check("владелец исходной панели не удаляет чужую", response[0] == 403, response[1])
        response = exe.rpc("dashboard.delete", id=own_id)
        check("владелец удаляет свою панель", response[0] == 200 and not visible(exe, "dashboards", own_id), response[1])
        response = exe.rpc("dashboard.delete", id=did)
        check("получатель не удаляет опубликованную панель", response[0] == 403, response[1])
        response = pm.rpc("dashboard.delete", id=did)
        check("владелец удаляет исходную панель", response[0] == 200, response[1])
        layouts = (state(exe).get("ext") or {}).get("dashboardLayouts", [])
        check("удаление очищает активную ссылку M00", bool(layouts) and layouts[0]["payload"].get("activeDashboardId") is None, layouts)
        response = pm.rpc("dashboard.template.delete", id=template_id)
        check("владелец удаляет шаблон", response[0] == 200 and not visible(pm, "dashboardTemplates", template_id), response[1])
    finally:
        admin.rpc("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (base.PASS, base.FAIL))
    return 1 if base.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
