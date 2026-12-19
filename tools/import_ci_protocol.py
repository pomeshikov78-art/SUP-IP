#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Импорт протокола Windows-приёмки из прогона GitHub Actions в репозиторий.

CI прогоняет установку, восстановление, отказ при неполных параметрах и удаление
на Windows-раннере, но результат оставался только в артефакте прогона: в
репозитории и в реестре требований свидетельства этого прогона не было, поэтому
критерий AT-18 («установка, запуск, служебные операции и деинсталляция проверены»)
числился открытым.

Инструмент забирает артефакт `windows-acceptance-protocol`, проверяет его
пригодность как свидетельства и складывает в docs/protocols/ci вместе с
метаданными прогона (номер, коммит, событие, ссылка) и хешем файла.

Проверки при импорте (без них свидетельство не принимается):
  • протокол соответствует схеме sup-ip/installer-acceptance/1;
  • вердикт OK и ноль провалов;
  • записаны редакция и сборка ОС, SHA-256 установщика;
  • перечень проверок непустой и содержит ключевые шаги сценария;
  • прогон завершён успешно и относится к push/PR/ручному запуску.

Запуск:
  python3 tools/import_ci_protocol.py --run 50451699678
  python3 tools/import_ci_protocol.py --run 50451699678 --dry-run
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "docs", "protocols", "ci")
INDEX = os.path.join(OUT_DIR, "index.json")
ARTIFACT = "windows-acceptance-protocol"
PROTO_NAME = "windows-acceptance.json"

# Ключевые шаги сценария: без них протокол не доказывает критерий AT-18.
# Сравнение — по подстроке, чтобы формулировки можно было уточнять.
REQUIRED_STEPS = (
    ("установк", "тихая установка"),
    ("служба SUP-IP зарегистрирована", "регистрация службы"),
    ("/api/health", "сервер отвечает по HTTPS"),
    ("восстановление", "восстановление /REPAIR"),
    ("код 4", "отказ при неполных параметрах"),
    ("данные сохранены", "данные сохраняются при удалении"),
)

SCHEMA_PROTO = "sup-ip/installer-acceptance/1"
SCHEMA_RECORD = "sup-ip/ci-protocol/1"


def run(cmd, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise SystemExit("команда не выполнена: %s\n%s" % (" ".join(cmd), p.stderr.strip()))
    return p.stdout


def gh_json(path):
    return json.loads(run(["gh", "api", path]))


def version_of(path):
    m = re.search(r"-(\d+\.\d+\.\d+)\.exe$", path or "")
    return m.group(1) if m else ""


def check_protocol(proto, meta):
    """Возвращает список причин отказа; пустой список — свидетельство принимается."""
    bad = []
    if not isinstance(proto, dict):
        return ["протокол не разобран как объект JSON"]
    if proto.get("schema") != SCHEMA_PROTO:
        bad.append("схема протокола %r вместо %r" % (proto.get("schema"), SCHEMA_PROTO))
    if proto.get("verdict") != "OK":
        bad.append("вердикт %r вместо OK" % proto.get("verdict"))
    counts = proto.get("counts") or {}
    if not counts.get("ok"):
        bad.append("нет пройденных проверок")
    if counts.get("fail"):
        bad.append("в протоколе %s провалов" % counts.get("fail"))
    os_info = proto.get("os") or {}
    if not (os_info.get("caption") or "").strip():
        bad.append("не записана редакция ОС")
    if "Windows" not in (os_info.get("caption") or ""):
        bad.append("протокол не с Windows-стенда: %r" % os_info.get("caption"))
    if not re.match(r"^[0-9a-f]{64}$", (proto.get("installer") or {}).get("sha256") or ""):
        bad.append("не записан SHA-256 установщика")
    checks = proto.get("checks") or []
    names = " | ".join((c.get("name") or "").lower() for c in checks if isinstance(c, dict))
    if len(checks) < 15:
        bad.append("проверок в протоколе %d — меньше 15" % len(checks))
    for needle, label in REQUIRED_STEPS:
        if needle.lower() not in names:
            bad.append("в протоколе нет шага «%s»" % label)
    if any(c.get("ok") is False for c in checks if isinstance(c, dict)):
        bad.append("в протоколе есть непройденные проверки")
    if meta.get("conclusion") != "success":
        bad.append("прогон завершён со статусом %r" % meta.get("conclusion"))
    if meta.get("event") not in ("push", "pull_request", "workflow_dispatch"):
        bad.append("неизвестное событие прогона: %r" % meta.get("event"))
    if not re.match(r"^[0-9a-f]{40}$", meta.get("head_sha") or ""):
        bad.append("не записан коммит прогона")
    return bad


def load_index():
    if not os.path.isfile(INDEX):
        return {"schema": "sup-ip/ci-protocols/1", "records": []}
    with open(INDEX, encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="номер прогона GitHub Actions")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "pomeshikov78-art/SUP-IP"))
    ap.add_argument("--artifact", default=ARTIFACT)
    ap.add_argument("--out", default=OUT_DIR)
    ap.add_argument("--dry-run", action="store_true", help="проверить и показать, но не записывать")
    a = ap.parse_args()

    meta = gh_json("repos/%s/actions/runs/%s" % (a.repo, a.run))
    run_meta = {
        "repo": a.repo,
        "run": int(a.run),
        "workflow": meta.get("name") or "",
        "event": meta.get("event") or "",
        "head_sha": meta.get("head_sha") or "",
        "conclusion": meta.get("conclusion") or "",
        "created_at": meta.get("created_at") or "",
        "html_url": meta.get("html_url") or "",
        "artifact": a.artifact,
    }
    print("Прогон %s · %s · %s · %s" % (a.run, run_meta["workflow"], run_meta["event"], run_meta["head_sha"][:7]))

    tmp = tempfile.mkdtemp(prefix="supip-ci-")
    try:
        run(["gh", "run", "download", str(a.run), "-R", a.repo, "-n", a.artifact, "-D", tmp])
        path = None
        for root, _dirs, files in os.walk(tmp):
            for f in files:
                if f == PROTO_NAME:
                    path = os.path.join(root, f)
        if not path:
            raise SystemExit("в артефакте %r нет %s" % (a.artifact, PROTO_NAME))
        raw = open(path, "rb").read()
        proto = json.loads(raw.decode("utf-8"))
        bad = check_protocol(proto, run_meta)
        if bad:
            print("Свидетельство не принимается:")
            for b in bad:
                print("  - " + b)
            return 2
        rec = {
            "schema": SCHEMA_RECORD,
            "source": run_meta,
            "os": proto.get("os") or {},
            "installer": {
                "path": (proto.get("installer") or {}).get("path") or "",
                "sha256": (proto.get("installer") or {}).get("sha256") or "",
                "sizeMb": (proto.get("installer") or {}).get("sizeMb"),
                "version": version_of((proto.get("installer") or {}).get("path") or ""),
            },
            "scenario": proto.get("scenario") or "",
            "counts": proto.get("counts") or {},
            "verdict": proto.get("verdict") or "",
            "startedUtc": proto.get("startedUtc") or "",
            "finishedUtc": proto.get("finishedUtc") or "",
            "checks": proto.get("checks") or [],
            "file_sha256": hashlib.sha256(raw).hexdigest(),
            "imported_by": "tools/import_ci_protocol.py",
        }
        name = "windows-acceptance-%s-run%s.json" % (run_meta["head_sha"][:7], a.run)
        print("Протокол принят: %s проверок · версия %s · ОС %s" %
              (rec["counts"].get("ok"), rec["installer"]["version"] or "?", rec["os"].get("caption")))
        if a.dry_run:
            print("--dry-run: файл не записан (%s)" % name)
            return 0

        out_dir = a.out if os.path.isabs(a.out) else os.path.join(ROOT, a.out)
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=1)
        idx_path = os.path.join(out_dir, "index.json")
        idx = {"schema": "sup-ip/ci-protocols/1", "records": []}
        if os.path.isfile(idx_path):
            with open(idx_path, encoding="utf-8") as f:
                idx = json.load(f)
        idx["records"] = [r for r in idx.get("records", []) if r.get("run") != run_meta["run"]]
        idx["records"].append({
            "run": run_meta["run"], "event": run_meta["event"], "head_sha": run_meta["head_sha"],
            "created_at": run_meta["created_at"], "verdict": rec["verdict"],
            "counts": rec["counts"], "os": rec["os"].get("caption") or "",
            "version": rec["installer"]["version"], "file": name,
            "file_sha256": rec["file_sha256"], "html_url": run_meta["html_url"],
        })
        idx["records"].sort(key=lambda r: r.get("created_at") or "", reverse=True)
        with open(idx_path, "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False, indent=1)
        print("Записано: %s (всего записей: %d)" % (os.path.relpath(os.path.join(out_dir, name), ROOT),
                                                   len(idx["records"])))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
