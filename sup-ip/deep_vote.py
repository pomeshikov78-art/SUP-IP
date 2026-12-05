# -*- coding: utf-8 -*-
"""Углубление M16 «Совещания»: кворум и голосование по решениям (v1.32.0).

Зачем это нужно. Протокол совещания фиксирует решения, но не показывает, **как** они
приняты: кто голосовал, был ли кворум, прошло ли решение большинством. Без этого
коллегиальное решение невозможно подтвердить при проверке, а «присутствовал» и
«голосовал» — разные факты.

Правила, которые проверяет сервер (никаких решений на клиенте):

  * **Правомочность.** Открыть и закрыть голосование может председатель, секретарь или
    обладатель права M16 «Регистрация решений»; голосовать — только участник этого
    совещания (председатель, секретарь, приглашённые, назначенные роли M16).
  * **Кворум.** Засчитывается по числу участников, отдавших голос хотя бы по одному
    пункту; порог задаётся при открытии (25/50/66/75 %). Кворум не достигнут — решения
    не считаются принятыми, даже если «За» больше, чем «Против».
  * **Большинство.** «Простое» — больше «За», чем «Против»; «Две трети» — «За» не меньше
    2/3 от числа проголосовавших «За»/«Против» (воздержавшиеся в знаменатель не входят,
    их доля показывается отдельно).
  * **Один голос на пункт.** Повторный голос до закрытия меняет выбор участника,
    после закрытия — отклоняется (`VOTE_CLOSED`).
  * **Анонимность.** При `anonymous` в выдаче нет имён и пользователей, но сервер
    сохраняет авторство голоса для аудита M15 — проверяемость важнее «удобства».
  * **Прозрачность.** Открытие, каждый голос (в аудите), закрытие и подсчёт пишутся в
    журнал M15 и журнал сервера; участники получают уведомления.

Голосования привязаны к совещанию и не дублируют решения протокола: пункт голосования
ссылается на решение (`decisionId`) либо задаёт свой текст.
"""
import json

import psycopg2.extras

import deepcore as C
from deepcore import E, now, today

TABLE = "meeting_votes"
MAX_ITEMS = 20
TITLE_MAX = 200
ITEM_MAX = 300
COMMENT_MAX = 500
CHOICES = ["За", "Против", "Воздержался"]
MAJORITIES = {"Простое": "Простое большинство", "Две трети": "Квалифицированное большинство (2/3)"}
QUORUM_STEPS = [25, 50, 66, 75]
STATUSES = ("Открыто", "Закрыто", "Отменено")
READS = ["vote.catalog", "vote.list", "vote.result"]


# ------------------------------------------------------------------ участники и права
def voters(db, cur, u, m):
    """Участники голосования: председатель, секретарь, приглашённые и роли M16."""
    ids = [m.get("chair"), m.get("secretary")]
    ids += list(m.get("attendees") or [])
    ids += list((m.get("meetRoles") or {}).keys())
    out = [x for x in dict.fromkeys(ids) if x]
    names = {}
    if out:
        cur.execute("SELECT id,name,role,position FROM users WHERE id = ANY(%s)", (out,))
        for r in cur.fetchall():
            names[r["id"]] = dict(r)
    return [{"id": x, "name": (names.get(x) or {}).get("name") or x,
             "role": (names.get(x) or {}).get("role") or "",
             "position": (names.get(x) or {}).get("position") or ""} for x in out]


def may_open(db, cur, u, m):
    """Открыть/закрыть голосование: председатель, секретарь или право «Регистрация решений»."""
    if u["id"] in (m.get("chair"), m.get("secretary")):
        return True
    return bool(C.G["mcan"](db, cur, u, "decisions", m))


def meeting_of(db, cur, u, meeting_id):
    m = next((o for o in db.all_ent(cur, "meeting") if o["id"] == meeting_id), None)
    if not m:
        E("Совещание не найдено: %s" % meeting_id, "NOT_FOUND", 404)
    if not C.G["meeting_visible"](db, cur, u, m):
        E("Совещание недоступно вашей роли", "FORBIDDEN", 403)
    return m


def _row(cur, vote_id):
    cur.execute("SELECT * FROM %s WHERE id=%%s" % TABLE, (vote_id,))
    return cur.fetchone()


def _obj(r):
    d = dict(r)
    data = d.pop("data", None) or {}
    out = dict(data)
    out.update(id=d["id"], meetingId=d["meeting_id"], status=d["status"], title=d["title"],
               openedBy=d["opened_by"], openedAt=d["opened_at"], closedAt=d["closed_at"],
               revision=d["revision"], updatedAt=d["updated_at"])
    out.setdefault("items", [])
    out.setdefault("ballots", [])
    out.setdefault("result", None)
    return out


def _save(cur, o):
    cur.execute(
        """INSERT INTO meeting_votes(id,meeting_id,title,status,opened_by,opened_at,closed_at,data,revision,updated_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (id) DO UPDATE SET title=EXCLUDED.title, status=EXCLUDED.status,
             closed_at=EXCLUDED.closed_at, data=EXCLUDED.data, revision=meeting_votes.revision+1,
             updated_at=EXCLUDED.updated_at
           RETURNING revision""",
        (o["id"], o["meetingId"], o["title"], o["status"], o["openedBy"], o["openedAt"],
         o.get("closedAt"), psycopg2.extras.Json({k: v for k, v in o.items() if k not in
                                                  ("id", "meetingId", "title", "status", "openedBy",
                                                   "openedAt", "closedAt", "revision", "updatedAt")}),
         int(o.get("revision") or 1), now()))
    r = cur.fetchone()
    return (r["revision"] if isinstance(r, dict) else r[0]) if r else o.get("revision")


def _ballots(o):
    return [b for b in (o.get("ballots") or []) if isinstance(b, dict)]


def _voted(o, item_id):
    return [b for b in _ballots(o) if b.get("itemId") == item_id]


def tally(db, cur, u, o, m):
    """Подсчёт по пунктам: голоса, кворум, доля и решение. Чистая функция над данными голосования."""
    people = voters(db, cur, u, m)
    total_people = len(people)
    quorum_pct = int((o.get("quorumPct") or 50))
    majority = o.get("majority") or "Простое"
    voted_people = sorted({b.get("userId") for b in _ballots(o) if b.get("userId")})
    quorum_reached = total_people > 0 and (len(voted_people) * 100.0 / total_people) >= quorum_pct
    items = []
    for it in (o.get("items") or []):
        bs = _voted(o, it["id"])
        per = {c: [b for b in bs if b.get("choice") == c] for c in CHOICES}
        yes, no, abs_ = len(per["За"]), len(per["Против"]), len(per["Воздержался"])
        base = yes + no
        share = (yes * 100.0 / base) if base else 0.0
        if not quorum_reached:
            accepted = False
            reason = "кворум не достигнут: проголосовали %d из %d (порог %d %%)" % (
                len(voted_people), total_people, quorum_pct)
        elif majority == "Две трети":
            accepted = base > 0 and (yes * 3) >= (base * 2)
            reason = "«За» %d из %d (нужно не менее 2/3)" % (yes, base)
        else:
            accepted = yes > no
            reason = "«За» %d, «Против» %d" % (yes, no)
        items.append({
            "id": it["id"], "text": it.get("text", ""), "decisionId": it.get("decisionId"),
            "yes": yes, "no": no, "abstain": abs_, "voted": len({b.get("userId") for b in bs}),
            "share": round(share, 1), "accepted": bool(accepted), "reason": reason,
            "ballots": ([] if o.get("anonymous") else [
                {"userId": b.get("userId"), "choice": b.get("choice"), "ts": b.get("ts"),
                 "comment": b.get("comment", "")} for b in bs]),
        })
    accepted_count = len([i for i in items if i["accepted"]])
    return {
        "voteId": o["id"], "meetingId": o["meetingId"], "title": o.get("title", ""),
        "status": o["status"], "quorumPct": quorum_pct, "majority": majority,
        "majorityLabel": MAJORITIES.get(majority, majority), "anonymous": bool(o.get("anonymous")),
        "voters": total_people, "voted": len(voted_people),
        "quorum": {"required": quorum_pct, "reached": quorum_reached,
                   "voted": len(voted_people), "total": total_people}, "items": items,
        "accepted": accepted_count, "rejected": len(items) - accepted_count,
        "openedAt": o.get("openedAt"), "closedAt": o.get("closedAt"),
        "people": people,
    }


def _visible(db, cur, u, o, m=None):
    m = m or meeting_of(db, cur, u, o["meetingId"])
    people = {x["id"] for x in voters(db, cur, u, m)}
    return u["id"] in people or u["role"] in ("admin", "head") or may_open(db, cur, u, m)


def _card(db, cur, u, o, m=None):
    m = m or meeting_of(db, cur, u, o["meetingId"])
    res = tally(db, cur, u, o, m) if o["status"] != "Открыто" else None
    out = {"id": o["id"], "meetingId": o["meetingId"], "title": o["title"], "status": o["status"],
           "openedBy": o["openedBy"], "openedAt": o["openedAt"], "closedAt": o["closedAt"],
           "quorumPct": int(o.get("quorumPct") or 50), "majority": o.get("majority") or "Простое",
           "majorityLabel": MAJORITIES.get(o.get("majority") or "Простое"),
           "anonymous": bool(o.get("anonymous")), "items": o.get("items") or [],
           "revision": o.get("revision"), "updatedAt": o.get("updatedAt"),
           "myBallots": [{"itemId": b["itemId"], "choice": b.get("choice")}
                         for b in _ballots(o) if b.get("userId") == u["id"]],
           "counts": {i["id"]: {"voted": len({b.get("userId") for b in _voted(o, i["id"])})}
                      for i in (o.get("items") or [])}}
    if res:
        out["result"] = res
    return out


def init(g):
    global G
    G = g
    reg = g["reg"]
    g["NOTIF_TYPES"].update({
        "vote.opened": ("Открыто голосование по решениям совещания", "meetings"),
        "vote.closed": ("Голосование закрыто: решения приняты", "meetings"),
        "vote.reminder": ("Напоминание: голосование по совещанию", "meetings"),
    })

    @reg("vote.catalog")
    def h_catalog(db, cur, u, p):
        """Каталог режимов голосования: выборы, кворум, большинство, пределы."""
        return {"choices": CHOICES, "majorities": [{"id": k, "label": v} for k, v in MAJORITIES.items()],
                "quorumSteps": QUORUM_STEPS, "statuses": list(STATUSES),
                "limits": {"items": MAX_ITEMS, "text": ITEM_MAX, "comment": COMMENT_MAX},
                "rules": ["Открытие и закрытие — председатель, секретарь или право «Регистрация решений»",
                          "Голос — только участнику совещания, один голос на пункт (до закрытия можно изменить)",
                          "Кворум — доля участников, отдавших голос, от числа участников совещания",
                          "Квалифицированное большинство — не менее 2/3 «За» от проголосовавших «За»/«Против»"]}, None

    @reg("vote.list")
    def h_list(db, cur, u, p):
        """Голосования совещания: видны участникам; анонимность скрывает имена голосовавших."""
        mid = C.s(p, "meetingId", required=True, label="Совещание")
        m = meeting_of(db, cur, u, mid)
        cur.execute("SELECT * FROM %s WHERE meeting_id=%%s ORDER BY opened_at DESC, id" % TABLE, (mid,))
        items = []
        for r in cur.fetchall():
            o = _obj(r)
            if _visible(db, cur, u, o, m):
                items.append(_card(db, cur, u, o, m))
        return {"meetingId": mid, "items": items, "voters": voters(db, cur, u, m),
                "mayOpen": may_open(db, cur, u, m)}, None

    @reg("vote.open")
    def h_open(db, cur, u, p):
        """Открыть голосование по пунктам совещания (решения протокола или свои формулировки)."""
        mid = C.s(p, "meetingId", required=True, label="Совещание")
        m = meeting_of(db, cur, u, mid)
        if not may_open(db, cur, u, m):
            E("Открывать голосование вправе председатель, секретарь или обладатель права "
              "«Регистрация решений»", "FORBIDDEN", 403)
        if m.get("status") in ("Отменено",):
            E("Совещание отменено — голосование не открывается", "MEETING_CANCELLED")
        title = C.s(p, "title", "Голосование по решениям", maxlen=TITLE_MAX)
        raw = p.get("items") or []
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.split("\n") if x.strip()]
        if not isinstance(raw, list) or not raw:
            E("Голосование: нужен хотя бы один пункт", "NO_ITEMS")
        if len(raw) > MAX_ITEMS:
            E("Голосование: не более %d пунктов" % MAX_ITEMS, "TOO_MANY_ITEMS")
        items, seen = [], set()
        for n, it in enumerate(raw, start=1):
            if isinstance(it, dict):
                text = str(it.get("text") or "").strip()
                dec = it.get("decisionId") or None
                iid = str(it.get("id") or "i%d" % n)
            else:
                text, dec, iid = str(it).strip(), None, "i%d" % n
            if not text:
                E("Пункт %d: пустая формулировка" % n, "BAD_ITEM")
            if len(text) > ITEM_MAX:
                E("Пункт %d: длиннее %d символов" % (n, ITEM_MAX), "BAD_ITEM")
            if iid in seen:
                E("Пункт %d: повторяющийся идентификатор %s" % (n, iid), "BAD_ITEM")
            seen.add(iid)
            items.append({"id": iid, "text": text, "decisionId": dec})
        q = C.i(p, "quorumPct", 50, lo=1, hi=100, label="Порог кворума")
        if q not in QUORUM_STEPS:
            E("Порог кворума: одно из значений %s %%" % ", ".join(str(x) for x in QUORUM_STEPS),
              "BAD_QUORUM")
        majority = C.s(p, "majority", "Простое", maxlen=20)
        if majority not in MAJORITIES:
            E("Большинство: «Простое» или «Две трети»", "BAD_MAJORITY")
        cur.execute("SELECT id FROM %s WHERE meeting_id=%%s AND status='Открыто'" % TABLE, (mid,))
        if cur.fetchone():
            E("По совещанию уже идёт открытое голосование — закройте его сначала", "VOTE_ALREADY_OPEN")
        vid = C.uid("vt")
        o = {"id": vid, "meetingId": mid, "title": title, "status": "Открыто",
             "openedBy": u["id"], "openedAt": now(), "closedAt": None,
             "quorumPct": q, "majority": majority, "anonymous": bool(p.get("anonymous")),
             "items": items, "ballots": [], "result": None, "revision": 1}
        _save(cur, o)
        C.notify_many(db, cur, [x["id"] for x in voters(db, cur, u, m)],
                      "vote.opened", "Голосование: %s" % title,
                      "Совещание «%s» · пунктов: %d · кворум %d %%" % (m.get("title", ""), len(items), q),
                      "meeting", mid, "vote-%s" % vid)
        C.audit(db, cur, u, "meetings", "Открыто голосование", "Голосование", vid,
                {"meeting": mid, "items": len(items), "quorum": q, "majority": majority})
        return _card(db, cur, u, _obj(_row(cur, vid)), m), None

    @reg("vote.cast")
    def h_cast(db, cur, u, p):
        """Голос участника по пункту: до закрытия меняет выбор, после — отклоняется."""
        vid = C.s(p, "voteId", required=True, label="Голосование")
        r = _row(cur, vid)
        if not r:
            E("Голосование не найдено", "NOT_FOUND", 404)
        o = _obj(r)
        m = meeting_of(db, cur, u, o["meetingId"])
        people = {x["id"] for x in voters(db, cur, u, m)}
        if u["id"] not in people:
            E("Голосовать вправе только участник этого совещания", "NOT_A_PARTICIPANT", 403)
        if o["status"] != "Открыто":
            E("Голосование закрыто — голос не принимается", "VOTE_CLOSED")
        item_id = C.s(p, "itemId", required=True, label="Пункт")
        if item_id not in {i["id"] for i in (o.get("items") or [])}:
            E("Пункт голосования не найден: %s" % item_id, "BAD_ITEM", 404)
        choice = C.s(p, "choice", required=True, label="Голос")
        if choice not in CHOICES:
            E("Голос: %s" % ", ".join(CHOICES), "BAD_CHOICE")
        comment = C.s(p, "comment", "", maxlen=COMMENT_MAX)
        ballots = [b for b in _ballots(o) if not (b.get("userId") == u["id"] and b.get("itemId") == item_id)]
        changed = len(ballots) != len(_ballots(o))
        ballots.append({"userId": u["id"], "itemId": item_id, "choice": choice,
                        "comment": comment, "ts": now()})
        o["ballots"] = ballots
        _save(cur, o)
        C.audit(db, cur, u, "meetings", "Голос: %s" % choice, "Голосование", vid,
                {"meeting": o["meetingId"], "item": item_id, "comment": comment, "changed": changed})
        return _card(db, cur, u, _obj(_row(cur, vid)), m), None

    @reg("vote.close")
    def h_close(db, cur, u, p):
        """Закрыть голосование и подсчитать решения: кворум, доли, принятые пункты."""
        vid = C.s(p, "voteId", required=True, label="Голосование")
        r = _row(cur, vid)
        if not r:
            E("Голосование не найдено", "NOT_FOUND", 404)
        o = _obj(r)
        m = meeting_of(db, cur, u, o["meetingId"])
        if not may_open(db, cur, u, m):
            E("Закрывать голосование вправе председатель, секретарь или обладатель права "
              "«Регистрация решений»", "FORBIDDEN", 403)
        if o["status"] == "Закрыто":
            E("Голосование уже закрыто", "VOTE_CLOSED")
        if o["status"] == "Отменено":
            E("Отменённое голосование не закрывается", "VOTE_CANCELLED")
        res = tally(db, cur, u, o, m)
        o["status"] = "Закрыто"
        o["closedAt"] = now()
        o["result"] = {k: res[k] for k in ("quorumPct", "majority", "voters", "voted", "quorum",
                                           "accepted", "rejected", "items")}
        _save(cur, o)
        C.notify_many(db, cur, [x["id"] for x in voters(db, cur, u, m)],
                      "vote.closed", "Голосование закрыто: %s" % o.get("title", ""),
                      "Принято пунктов: %d из %d · кворум %s" % (
                          res["accepted"], res["accepted"] + res["rejected"],
                          "достигнут" if res["quorum"]["reached"] else "не достигнут"),
                      "meeting", o["meetingId"], "vote-closed-%s" % vid)
        C.audit(db, cur, u, "meetings", "Голосование закрыто", "Голосование", vid,
                {"meeting": o["meetingId"], "accepted": res["accepted"], "rejected": res["rejected"],
                 "quorum": res["quorum"], "voted": res["voted"]})
        return tally(db, cur, u, _obj(_row(cur, vid)), m), None

    @reg("vote.cancel")
    def h_cancel(db, cur, u, p):
        """Отменить открытое голосование (ошибочно открытое): голоса не учитываются."""
        vid = C.s(p, "voteId", required=True, label="Голосование")
        r = _row(cur, vid)
        if not r:
            E("Голосование не найдено", "NOT_FOUND", 404)
        o = _obj(r)
        m = meeting_of(db, cur, u, o["meetingId"])
        if not may_open(db, cur, u, m):
            E("Отменять голосование вправе председатель, секретарь или обладатель права "
              "«Регистрация решений»", "FORBIDDEN", 403)
        if o["status"] != "Открыто":
            E("Отменить можно только открытое голосование", "VOTE_CLOSED")
        reason = C.s(p, "reason", "", maxlen=COMMENT_MAX)
        o["status"] = "Отменено"
        o["closedAt"] = now()
        o["cancelReason"] = reason
        _save(cur, o)
        C.audit(db, cur, u, "meetings", "Голосование отменено", "Голосование", vid,
                {"meeting": o["meetingId"], "reason": reason})
        return _card(db, cur, u, _obj(_row(cur, vid)), m), None

    @reg("vote.result")
    def h_result(db, cur, u, p):
        """Итоги голосования: кворум, доли и принятые решения (доступно участникам)."""
        vid = C.s(p, "voteId", required=True, label="Голосование")
        r = _row(cur, vid)
        if not r:
            E("Голосование не найдено", "NOT_FOUND", 404)
        o = _obj(r)
        m = meeting_of(db, cur, u, o["meetingId"])
        if not _visible(db, cur, u, o, m):
            E("Голосование недоступно вашей роли", "FORBIDDEN", 403)
        res = tally(db, cur, u, o, m)
        if o.get("anonymous"):
            # Имена скрыты, но состав участников и счётчики остаются проверяемыми.
            res["people"] = [{"id": "anonymous", "name": "Анонимный участник", "role": "", "position": ""}] \
                if res["voted"] else []
            for it in res["items"]:
                it["ballots"] = []
        res["title"] = o.get("title", "")
        res["openedAt"] = o.get("openedAt")
        res["closedAt"] = o.get("closedAt")
        res["status"] = o["status"]
        return res, None

    # ------------------------------------------------------------ снимок состояния
    @C.collections
    def vote_collection(db, cur, user):
        """Открытые голосования видимых совещаний — для счётчиков и панели M16."""
        rows = []
        try:
            cur.execute("SELECT * FROM %s WHERE status='Открыто' ORDER BY opened_at DESC LIMIT 50" % TABLE)
            for r in cur.fetchall():
                o = _obj(r)
                try:
                    m = meeting_of(db, cur, user, o["meetingId"])
                except Exception:
                    continue
                if not _visible(db, cur, user, o, m):
                    continue
                rows.append({"id": o["id"], "meetingId": o["meetingId"], "title": o["title"],
                             "openedAt": o["openedAt"], "openedBy": o["openedBy"],
                             "quorumPct": int(o.get("quorumPct") or 50),
                             "items": len(o.get("items") or []),
                             "voted": len({b.get("userId") for b in _ballots(o)}),
                             "myVote": any(b.get("userId") == user["id"] for b in _ballots(o))})
        except Exception as e:
            C.G["LOG"].warning("Голосования: снимок не построен: %s", e)
        return {"votes": rows}
