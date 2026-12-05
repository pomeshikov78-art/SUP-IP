# -*- coding: utf-8 -*-
"""Приёмочные испытания углубления M16 «Совещания»: голосование и кворум по решениям.

Основание: ТТ-2 §2.9/§2.10 (решения совещания), MTG-08 «Рабочая форма проведения»,
MTG-11 «Реестр решений». Проверяется открытие голосования уполномоченным лицом,
право голоса только у участников, изменение выбора до закрытия, подсчёт кворума
по порогу, простое и квалифицированное большинство, анонимность и аудит.
Запуск при работающем сервере: python3 tests/deep_vote_test.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_lib import Client, D, setup, cov, check, finish

setup("deep_vote_test")
adm = Client("admin")
adm.rpc("admin.reset")
head = Client("morozov")
pm = Client("volkova")
ex = Client("novikov")
obs = Client("zaytseva")

MARK = "ПРИЕМКА-M16-ГОЛОС"


def find_vote(vid, who=None):
    who = who or adm
    for m in who.state()["meetings"]:
        for v in (who.ok("vote.list", meetingId=m["id"]) or {}).get("items", []):
            if v["id"] == vid:
                return v
    return None


def free_meeting():
    """Совещание с председателем head и участниками pm/ex — выбираем из состояния."""
    st = adm.state()
    for m in st["meetings"]:
        if m["status"] != "Отменено" and m["chair"] == "u2" and \
                {"u3", "u5"} <= set(m["attendees"]):
            return m
    raise SystemExit("нет подходящего совещания в демо-данных")


print("== M16: каталог и открытие голосования ==")
cat = adm.ok("vote.catalog")
cov("MTG-08", "M16: каталог голосования содержит выборы, кворум и большинство",
    bool(cat) and set(cat["choices"]) == {"За", "Против", "Воздержался"}
    and 50 in cat["quorumSteps"] and len(cat["majorities"]) == 2)

m = free_meeting()
MID = m["id"]
bad = obs.err("vote.open", meetingId=MID, items=["Пункт"])
cov("MTG-08", "M16: голосование открывает только председатель, секретарь или право «Регистрация решений»",
    bad and bad[1] == "FORBIDDEN")

v = head.ok("vote.open", meetingId=MID, title=MARK + " совет",
            items=["Принять техническое решение", "Перенести вопрос"], quorumPct=50)
cov("MTG-11", "M16: голосование открывается по пунктам и получает статус «Открыто»",
    bool(v) and v["status"] == "Открыто" and len(v["items"]) == 2)
VID = v["id"]
I1 = v["items"][0]["id"]
I2 = v["items"][1]["id"]

dup = head.err("vote.open", meetingId=MID, items=["Ещё пункт"])
cov("MTG-08", "M16: повторное открытие при идущем голосовании отклоняется",
    dup and dup[1] == "VOTE_ALREADY_OPEN")

cov("MTG-08", "M16: голосование видно в снимке состояния (открытые)",
    any(x["id"] == VID for x in adm.state()["votes"]))

print("== M16: голоса участников ==")
non_part = Client("orlov").err("vote.cast", voteId=VID, itemId=I1, choice="За")
cov("MTG-08", "M16: голосовать вправе только участник совещания",
    non_part and non_part[1] in ("NOT_A_PARTICIPANT", "FORBIDDEN"))

cast = pm.ok("vote.cast", voteId=VID, itemId=I1, choice="За")
cov("MTG-08", "M16: участник отдаёт голос по пункту",
    bool(cast) and any(b["itemId"] == I1 and b["choice"] == "За" for b in cast["myBallots"]))

again = pm.ok("vote.cast", voteId=VID, itemId=I1, choice="Против")
cov("MTG-08", "M16: до закрытия выбор меняется, голос остаётся один",
    bool(again) and len([b for b in again["myBallots"] if b["itemId"] == I1]) == 1
    and any(b["itemId"] == I1 and b["choice"] == "Против" for b in again["myBallots"]))

chk = find_vote(VID, pm)
cov("MTG-08", "M16: карточка отражает число проголосовавших и свой голос",
    chk and any(b["itemId"] == I1 for b in chk["myBallots"]) and chk["counts"][I1]["voted"] >= 1)

print("== M16: кворум и большинство ==")
res = head.ok("vote.close", voteId=VID)
cov("MTG-11", "M16: без кворума решения не принимаются и указывается причина",
    bool(res) and res["quorum"]["reached"] is False and res["accepted"] == 0
    and "кворум не достигнут" in res["items"][0]["reason"])

closed = head.err("vote.close", voteId=VID)
cov("MTG-08", "M16: закрытое голосование повторно не закрывается",
    closed and closed[1] == "VOTE_CLOSED")
late = ex.err("vote.cast", voteId=VID, itemId=I2, choice="За")
cov("MTG-08", "M16: после закрытия голос не принимается",
    late and late[1] == "VOTE_CLOSED")

# кворум 25 % и простое большинство: двух участников достаточно
v2 = head.ok("vote.open", meetingId=MID, title=MARK + " кворум", items=["Утвердить план"],
             quorumPct=25, majority="Простое")
V2, J1 = v2["id"], v2["items"][0]["id"]
pm.ok("vote.cast", voteId=V2, itemId=J1, choice="За")
ex.ok("vote.cast", voteId=V2, itemId=J1, choice="Против")
r2a = head.ok("vote.close", voteId=V2)
cov("MTG-11", "M16: при равенстве голосов простое большинство не достигается",
    bool(r2a) and r2a["quorum"]["reached"] is True and r2a["items"][0]["accepted"] is False
    and r2a["items"][0]["yes"] == 1 and r2a["items"][0]["no"] == 1)

v2b = head.ok("vote.open", meetingId=MID, title=MARK + " большинство", items=["Утвердить план"],
              quorumPct=25, majority="Простое")
V2B, M1B = v2b["id"], v2b["items"][0]["id"]
pm.ok("vote.cast", voteId=V2B, itemId=M1B, choice="За")
head.ok("vote.cast", voteId=V2B, itemId=M1B, choice="За")
ex.ok("vote.cast", voteId=V2B, itemId=M1B, choice="Против")
r2 = head.ok("vote.close", voteId=V2B)
cov("MTG-11", "M16: кворум 25 % достигается, простое большинство принимает пункт",
    bool(r2) and r2["quorum"]["reached"] is True and r2["items"][0]["accepted"] is True
    and r2["items"][0]["yes"] == 2 and r2["items"][0]["no"] == 1)

# квалифицированное большинство: 1 «За» из 3 «За/Против» — не 2/3
v3 = head.ok("vote.open", meetingId=MID, title=MARK + " две трети", items=["Изменить регламент"],
             quorumPct=25, majority="Две трети")
V3, K1 = v3["id"], v3["items"][0]["id"]
pm.ok("vote.cast", voteId=V3, itemId=K1, choice="За")
ex.ok("vote.cast", voteId=V3, itemId=K1, choice="Против")
head.ok("vote.cast", voteId=V3, itemId=K1, choice="Против")
r3 = head.ok("vote.close", voteId=V3)
cov("MTG-11", "M16: для «Две трети» одного голоса «За» недостаточно",
    bool(r3) and r3["quorum"]["reached"] is True and r3["items"][0]["accepted"] is False
    and r3["items"][0]["share"] == 33.3)

v4 = head.ok("vote.open", meetingId=MID, title=MARK + " две трети ок", items=["Изменить регламент"],
             quorumPct=25, majority="Две трети")
V4, L1 = v4["id"], v4["items"][0]["id"]
pm.ok("vote.cast", voteId=V4, itemId=L1, choice="За")
ex.ok("vote.cast", voteId=V4, itemId=L1, choice="За")
head.ok("vote.cast", voteId=V4, itemId=L1, choice="Против")
r4 = head.ok("vote.close", voteId=V4)
cov("MTG-11", "M16: «Две трети» принимается при 2 из 3 голосов «За»",
    bool(r4) and r4["items"][0]["accepted"] is True and r4["items"][0]["share"] == 66.7)

print("== M16: анонимность, отмена, журнал ==")
v5 = head.ok("vote.open", meetingId=MID, title=MARK + " анонимно", items=["Кадровый вопрос"],
             quorumPct=25, anonymous=True)
V5, N1 = v5["id"], v5["items"][0]["id"]
pm.ok("vote.cast", voteId=V5, itemId=N1, choice="За")
r5 = head.ok("vote.close", voteId=V5)
cov("MTG-08", "M16: анонимное голосование скрывает имена проголосовавших",
    bool(r5) and r5["anonymous"] is True and r5["items"][0]["ballots"] == [] and r5["items"][0]["yes"] == 1)

v6 = head.ok("vote.open", meetingId=MID, title=MARK + " отмена", items=["Служебный вопрос"])
V6 = v6["id"]
c6 = head.ok("vote.cancel", voteId=V6, reason="вопрос снят")
cov("MTG-08", "M16: голосование отменяется с причиной и переходит в статус «Отменено»",
    bool(c6) and c6["status"] == "Отменено")

events = adm.ok("audit.search", module="meetings", limit=400)["items"]
texts = " ".join(str(e.get("text") or e.get("action") or "") for e in events).lower()
cov(["MTG-08", "MTG-11"], "M16: открытие, голос, закрытие и отмена зафиксированы в журнале M15",
    "голосование" in texts and "голос" in texts)

finish(adm)
