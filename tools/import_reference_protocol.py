#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Импорт протокола приёмки на эталонном ПК Windows 10/11 x64 (ограничение L-01, критерий AT-18).

Скрипт `sup-ip/installer/reference_acceptance.ps1` прогоняет на рабочей станции инженера
установку, службу, /api/health, восстановление, обновление поверх предыдущей сборки и
удаление с сохранением данных, а затем пишет `windows-reference-<дата>.json` для
приложения к ПМИ. До этого выпуска протокол оставался файлом «на руках»: в репозитории
и в реестре требований свидетельства эталонного ПК не было, и критерий AT-18
числился открытым.

Инструмент принимает протокол только как свидетельство пригодного качества и
складывает его в `docs/protocols/reference` вместе с индексом. Трассируемость
(`tools/trace_build.py`) засчитывает AT-18 только по записи этого индекса для
текущей сборки — метка в наборе испытаний доказательной базы этого не делает.

Проверки при импорте (без них свидетельство не принимается):
  • схема протокола `sup-ip/reference-acceptance/1`;
  • вердикт OK и ноль провалов, не меньше 25 проверок;
  • эталонный ПК: Windows 10/11, сборка ≥ 19041, разрядность 64-bit, не серверная ОС;
  • записаны имя компьютера, время начала/окончания (не дольше 6 часов) и SHA-256 установщиков;
  • протокол относится к текущей сборке (версия в сценариях совпадает с VERSION);
  • перечень проверок содержит ключевые шаги сценария.

Запуск:
  python3 tools/import_reference_protocol.py --file ~/protocols/windows-reference-2027-01-15.json
  python3 tools/import_reference_protocol.py --file ... --dry-run
  python3 tools/import_reference_protocol.py --list
"""
import argparse
import datetime
import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "docs", "protocols", "reference")
INDEX = os.path.join(OUT_DIR, "index.json")
SERVER = os.path.join(ROOT, "sup-ip", "server.py")

SCHEMA_PROTO = "sup-ip/reference-acceptance/1"
SCHEMA_RECORD = "sup-ip/reference-protocol/1"
SCHEMA_INDEX = "sup-ip/reference-protocols/1"
MIN_CHECKS = 25
MIN_BUILD = 19041
MAX_HOURS = 6

# Ключевые шаги сценария: без них протокол не доказывает AT-18.
REQUIRED_STEPS = (
    ("установк", "установка"),
    ("служба", "регистрация службы"),
    ("health", "ответ сервера /api/health"),
    ("восстановлен", "восстановление /REPAIR"),
    ("код 4", "отказ при неполных параметрах"),
    ("данные сохранены", "сохранение данных при удалении"),
)


def build_version():
    """Версия сборки из sup-ip/server.py — та, которую должен подтвердить протокол."""
    try:
        txt = open(SERVER, encoding="utf-8").read()
    except Exception:
        return ""
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', txt, re.M)
    return m.group(1) if m else ""


def stamp(value):
    """Разбор ISO-времени протокола; None — значение непригодно."""
    if not isinstance(value, str) or not value.strip():
        return None
    txt = value.strip().replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(txt)
    except Exception:
        return None


def versions_of(proto):
    """Версии сборок, записанные в протоколе, сценариях и именах установщиков.

    Основной источник — поле version/appVersion, которое пишет сама приёмка:
    имя файла установщика может быть переименовано заказчиком.
    """
    out = set()
    if proto.get("version"):
        out.add(str(proto["version"]).strip())
    for sc in proto.get("scenarios") or []:
        if not isinstance(sc, dict):
            continue
        for key in ("appVersion", "version"):
            if sc.get(key):
                out.add(str(sc[key]).strip())
        inst = sc.get("installer") or {}
        if inst.get("version"):
            out.add(str(inst["version"]).strip())
        prev = sc.get("previous") or {}
        if prev.get("version"):
            out.add(str(prev["version"]).strip())
    for item in (proto.get("installers") or {}).values():
        if isinstance(item, dict):
            m = re.search(r"-(\d+\.\d+\.\d+)\.exe$", item.get("path") or "")
            if m:
                out.add(m.group(1))
    return out


def check_protocol(proto, version):
    """Список причин отказа; пустой список — свидетельство принимается."""
    if not isinstance(proto, dict):
        return ["протокол не разобран как объект JSON"]
    bad = []
    if proto.get("schema") != SCHEMA_PROTO:
        bad.append("схема протокола %r вместо %r" % (proto.get("schema"), SCHEMA_PROTO))
    if proto.get("verdict") != "OK":
        bad.append("вердикт %r вместо OK" % proto.get("verdict"))
    counts = proto.get("counts") or {}
    if counts.get("fail"):
        bad.append("в протоколе %s провалов" % counts.get("fail"))
    try:
        passed = int(counts.get("ok") or 0)
    except Exception:
        passed = 0
    if passed < MIN_CHECKS:
        bad.append("проверок в протоколе %d — меньше %d" % (passed, MIN_CHECKS))

    os_info = proto.get("os") or {}
    caption = (os_info.get("caption") or "").strip()
    if not caption:
        bad.append("не записана редакция ОС")
    elif not re.search(r"Windows\s+(10|11)\b", caption):
        bad.append("эталонный стенд должен быть Windows 10/11, в протоколе %r" % caption)
    if (os_info.get("arch") or "").strip().lower() not in ("64-bit", "x64", "64bit"):
        bad.append("разрядность %r вместо 64-bit" % os_info.get("arch"))
    try:
        build = int(str(os_info.get("build") or "").strip())
    except Exception:
        build = 0
    if build < MIN_BUILD:
        bad.append("сборка ОС %s — нужна не ниже %d" % (os_info.get("build"), MIN_BUILD))
    if os_info.get("workstation") is False:
        bad.append("протокол снят не на рабочей станции (workstation=false)")

    host = proto.get("host") or {}
    if not (host.get("computer") or "").strip():
        bad.append("не записано имя компьютера эталонного ПК")

    started, finished = stamp(proto.get("startedUtc")), stamp(proto.get("finishedUtc"))
    if not started or not finished:
        bad.append("не записаны время начала и окончания приёмки")
    elif finished < started:
        bad.append("окончание приёмки раньше начала")
    elif (finished - started) > datetime.timedelta(hours=MAX_HOURS):
        bad.append("приёмка длилась больше %d часов" % MAX_HOURS)

    installers = proto.get("installers") or {}
    compact = (installers.get("compact") or {}).get("sha256") or ""
    if not re.match(r"^[0-9a-f]{64}$", compact.lower()):
        bad.append("не записан SHA-256 установщика")
    for key in ("full", "previous"):
        item = installers.get(key) or {}
        sha = (item.get("sha256") or "").strip()
        if sha and not re.match(r"^[0-9a-f]{64}$", sha.lower()):
            bad.append("SHA-256 установщика %s записан неверно" % key)

    checks = [c for c in (proto.get("checks") or []) if isinstance(c, dict)]
    if len(checks) < MIN_CHECKS:
        bad.append("перечень проверок короче %d" % MIN_CHECKS)
    names = " | ".join((c.get("name") or "").lower() for c in checks)
    for needle, label in REQUIRED_STEPS:
        if needle not in names:
            bad.append("в протоколе нет шага «%s»" % label)
    if any(c.get("ok") is False for c in checks):
        bad.append("в протоколе есть непройденные проверки")

    scenarios = [s for s in (proto.get("scenarios") or []) if isinstance(s, dict)]
    if not any((s.get("scenario") or "").strip().lower() in ("install", "compact") for s in scenarios):
        bad.append("нет сценария установки в перечне сценариев")

    got = versions_of(proto)
    if version and version not in got:
        bad.append("протокол относится к сборке %s, текущая сборка %s" %
                   (", ".join(sorted(got)) or "не указана", version))
    return bad


def load_index(path=None):
    p = path or INDEX
    if not os.path.isfile(p):
        return {"schema": SCHEMA_INDEX, "records": []}
    try:
        data = json.load(open(p, encoding="utf-8"))
    except Exception:
        return {"schema": SCHEMA_INDEX, "records": []}
    if not isinstance(data.get("records"), list):
        data["records"] = []
    return data


def records(index=None):
    """Записи индекса, пригодные как свидетельство (вердикт OK, без провалов)."""
    data = index if index is not None else load_index()
    out = []
    for r in data.get("records") or []:
        if not isinstance(r, dict):
            continue
        if r.get("verdict") != "OK":
            continue
        if (r.get("counts") or {}).get("fail"):
            continue
        out.append(r)
    return out


def confirms(version, index=None):
    """Протокол текущей сборки подтверждает AT-18?"""
    return any((r.get("version") or "") == version for r in records(index))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="протокол windows-reference-<дата>.json с эталонного ПК")
    ap.add_argument("--out", default=OUT_DIR, help="каталог хранения принятых протоколов")
    ap.add_argument("--dry-run", action="store_true", help="проверить и показать, но не записывать")
    ap.add_argument("--list", action="store_true", help="показать принятые протоколы")
    a = ap.parse_args()

    out_dir = a.out if os.path.isabs(a.out) else os.path.join(ROOT, a.out)
    idx_path = os.path.join(out_dir, "index.json")
    version = build_version()

    if a.list:
        data = load_index(idx_path)
        recs = records(data)
        print("Принятых протоколов эталонного ПК: %d · текущая сборка %s" %
              (len(recs), version or "?"))
        for r in recs:
            print("  %s · %s · сборка %s · проверок %s · ПК %s · %s" %
                  (r.get("importedUtc") or "", r.get("os") or "", r.get("version") or "?",
                   (r.get("counts") or {}).get("ok"), r.get("host") or "?", r.get("file") or ""))
        print("AT-18: " + ("подтверждён протоколом текущей сборки" if confirms(version, data)
                           else "нет принятого протокола текущей сборки"))
        return 0

    if not a.file:
        ap.error("нужен --file с протоколом эталонного ПК либо --list")
    if not os.path.isfile(a.file):
        raise SystemExit("файл протокола не найден: %s" % a.file)
    raw = open(a.file, "rb").read()
    try:
        proto = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        print("Свидетельство не принимается:")
        print("  - протокол не разобран как JSON: %s" % exc)
        return 2
    bad = check_protocol(proto, version)
    if bad:
        n = len(bad)
        word = "причина" if n % 10 == 1 and n % 100 != 11 else ("причины" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "причин")
        print("Свидетельство не принимается (%d %s):" % (n, word))
        for b in bad:
            print("  - " + b)
        return 2

    os_info = proto.get("os") or {}
    counts = proto.get("counts") or {}
    day = (proto.get("finishedUtc") or "")[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
        day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    rec = {
        "schema": SCHEMA_RECORD,
        "file": "windows-reference-%s.json" % day,
        "file_sha256": hashlib.sha256(raw).hexdigest(),
        "version": version,
        "os": os_info.get("caption") or "",
        "build": str(os_info.get("build") or ""),
        "arch": os_info.get("arch") or "",
        "workstation": bool(os_info.get("workstation", True)),
        "host": (proto.get("host") or {}).get("computer") or "",
        "installers": {k: (v or {}).get("sha256") for k, v in (proto.get("installers") or {}).items()
                       if isinstance(v, dict) and (v or {}).get("sha256")},
        "counts": {"ok": int(counts.get("ok") or 0), "fail": 0},
        "verdict": "OK",
        "startedUtc": proto.get("startedUtc") or "",
        "finishedUtc": proto.get("finishedUtc") or "",
        "importedUtc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "imported_by": "tools/import_reference_protocol.py",
    }
    # Имя файла в хранилище всегда с датой приёмки: протоколы одноимённых прогонов
    # не перезаписывают друг друга.
    suffix = 2
    while os.path.isfile(os.path.join(out_dir, rec["file"])):
        duplicate = False
        acc = os.path.join(out_dir, rec["file"][:-5] + ".accepted.json")
        if os.path.isfile(acc):
            try:
                duplicate = json.load(open(acc, encoding="utf-8")).get("file_sha256") == rec["file_sha256"]
            except Exception:
                duplicate = False
        if duplicate:
            break
        rec["file"] = "windows-reference-%s-%d.json" % (day, suffix)
        suffix += 1

    print("Протокол принят: сборка %s · %s проверок · %s · сборка ОС %s · ПК %s" %
          (rec["version"], rec["counts"]["ok"], rec["os"], rec["build"], rec["host"]))
    if a.dry_run:
        print("--dry-run: файл не записан (%s)" % rec["file"])
        return 0

    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, rec["file"])
    with open(dst, "wb") as f:
        f.write(raw)
    # Принятие фиксируется и рядом с протоколом: сам протокол остаётся неизменным
    # артефактом эталонного ПК, а решение о приёмке — отдельной записью.
    with open(dst[:-5] + ".accepted.json", "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    idx = load_index(idx_path)
    idx["schema"] = SCHEMA_INDEX
    idx["records"] = [r for r in idx.get("records") or [] if r.get("file_sha256") != rec["file_sha256"]]
    idx["records"].append(rec)
    idx["records"].sort(key=lambda r: r.get("finishedUtc") or "", reverse=True)
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=1)
    print("Записано: %s (всего принятых: %d)" %
          (os.path.relpath(dst, ROOT), len(records(idx))))
    print("AT-18: " + ("подтверждён — обновите реестр: python3 tools/trace_build.py --version %s" % version
                       if confirms(version, idx) else "не подтверждён"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
