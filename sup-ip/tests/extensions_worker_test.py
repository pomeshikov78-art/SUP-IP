# -*- coding: utf-8 -*-
"""Проверка автономного notification_worker для M07/M13.

Требуется запущенный демо-сервер. Ожидание одного цикла — до 45 секунд.
"""
import argparse
import datetime
import sys
import time

import extensions_test as base


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=base.BASE)
    parser.add_argument("--timeout", type=int, default=45)
    args = parser.parse_args()
    base.BASE = args.base.rstrip("/")
    base.PASS = 0
    base.FAIL = 0
    admin = base.Client()
    admin.login("admin")
    admin.rpc("admin.reset")
    try:
        now = int(time.time() * 1000)
        response = admin.rpc("report.schedule.save", title="Автономный сводный отчёт", status="Активно", payload={
            "reportType": "summary", "frequency": "daily", "nextRun": now - 1000,
            "params": {}, "recipients": ["u2"]})
        schedule_id = base.result(response).get("id")
        base.check("расписание с наступившим сроком создано", response[0] == 200 and schedule_id, response[1].get("error"))
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        response = admin.rpc("ext.save", kind="control_deviation", title="Просроченное отклонение worker", status="В работе",
                             ownerId="u1", payload={"severity": "Критическая", "due": yesterday})
        deviation_id = base.result(response).get("id")
        base.check("просроченное отклонение создано", response[0] == 200 and deviation_id, response[1].get("error"))

        deadline = time.time() + args.timeout
        generated = None
        schedule = None
        admin_notified = False
        while time.time() < deadline:
            _, snapshot = admin.req("GET", "/api/state")
            state = snapshot["state"]
            generated = next((r for r in state["reports"] if (r.get("params") or {}).get("scheduleId") == schedule_id), None)
            schedule = next((s for s in state["ext"]["reportSchedules"] if s["id"] == schedule_id), None)
            admin_notified = any(n["type"] == "control.overdue" and n.get("obj_id") == deviation_id for n in state["notifications"])
            if generated and admin_notified and schedule and (schedule["payload"].get("nextRun") or 0) > now:
                break
            time.sleep(1)
        base.check("worker без RPC сформировал обычный отчёт M13", bool(generated), generated)
        base.check("lineage фонового отчёта содержит scheduleId и sourceRev",
                   bool(generated) and generated["params"].get("sourceRev") is not None, generated and generated.get("params"))
        base.check("worker обновил lastReportId и nextRun", bool(schedule) and
                   schedule["payload"].get("lastReportId") == (generated or {}).get("id") and
                   schedule["payload"].get("nextRun", 0) > now, schedule and schedule.get("payload"))
        base.check("worker уведомил владельца о просрочке отклонения", admin_notified)

        head = base.Client()
        head.login("morozov")
        _, head_snapshot = head.req("GET", "/api/state")
        head_notifications = head_snapshot["state"]["notifications"]
        base.check("получатель расписания получил report.ready",
                   any(n["type"] == "report.ready" and n.get("obj_id") == (generated or {}).get("id") for n in head_notifications))
        base.check("руководитель получил эскалацию критического отклонения",
                   any(n["type"] == "control.escalation" and n.get("obj_id") == deviation_id for n in head_notifications))
    finally:
        admin.rpc("admin.reset")
    print("\nИТОГ: %d ok, %d FAIL" % (base.PASS, base.FAIL))
    return 1 if base.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
