import argparse, json, urllib.request, urllib.error, copy, sys
ap=argparse.ArgumentParser(); ap.add_argument("--base",default="http://127.0.0.1:8000"); args=ap.parse_args()
BASE=args.base.rstrip("/")
def req(method,path,body=None,cookie=None,headers=None):
    data=json.dumps(body).encode() if body is not None else None
    r=urllib.request.Request(BASE+path,data=data,method=method)
    if data is not None: r.add_header("Content-Type","application/json")
    if cookie: r.add_header("Cookie",cookie)
    for k,v in (headers or {}).items(): r.add_header(k,v)
    try:
        resp=urllib.request.urlopen(r,timeout=60); st,p,h=resp.status,resp.read(),resp.headers
    except urllib.error.HTTPError as e: st,p,h=e.code,e.read(),e.headers
    sc=h.get("Set-Cookie"); ck=cookie
    if sc and "supip_sid=" in sc: ck="supip_sid="+sc.split("supip_sid=")[1].split(";")[0]
    return st,json.loads(p.decode()) if p else {},ck,h
def login(l):
    st,j,ck,h=req("POST","/api/login",{"login":l,"password":"demo"})
    assert st==200,(st,j); return ck,j["state"]
def apply(DB,d):
    DB=copy.deepcopy(DB)
    for key,arr in d.get("changed",{}).items():
        lst=DB.setdefault(key,[])
        for o in arr:
            i=next((i for i,x in enumerate(lst) if x["id"]==o["id"]),-1)
            if i>=0: lst[i]=o
            else: lst.append(o)
    for key,ids in d.get("removed",{}).items():
        s=set(ids); DB[key]=[x for x in DB.get(key,[]) if x["id"] not in s]
    DB.update(d.get("collections",{})); DB["rev"]=d["rev"]; return DB
ok=0; fail=0
def check(name,cond):
    global ok,fail
    if cond: ok+=1; print("ok  ",name)
    else: fail+=1; print("FAIL",name)
ckA,DB=login("admin"); rev=DB["rev"]
# Задача для проверки — первая доступная администратору: жёсткая привязка к «t1»
# делала набор зависимым от демо-набора и от правок предыдущих наборов в конвейере.
TID=(DB.get("tasks") or [{"id":None}])[0]["id"] if DB.get("tasks") else None
assert TID, "в состоянии администратора нет ни одной задачи"
# safe write -> delta
st,j,ckA,h=req("POST","/api/rpc",{"action":"task.comment","payload":{"id":TID,"text":"delta-check","_delta":True,"_rev":rev}},ckA)
check("safe write 200",st==200 and j.get("ok"))
check("safe write delta", "delta" in j and "state" not in j)
d=j.get("delta",{})
check("delta changed task", any(o["id"]==TID for o in d.get("changed",{}).get("tasks",[])))
check("delta collections", all(k in d.get("collections",{}) for k in ("users","events","settings","meetperms","notifications","reminders","access","server","me","v")))
check("rev header", h.get("X-SUP-IP-Rev")==str(d.get("rev")))
merged=apply(DB,d)
st,full,ckA,h=req("GET","/api/state",cookie=ckA)
check("merged == full state", merged==full["state"])
# GET delta path
st,j,ckA,h=req("GET","/api/state?rev="+str(rev),cookie=ckA,headers={"X-SUP-IP-Sync":"delta"})
check("GET delta", st==200 and "delta" in j)
check("GET delta == full", apply(DB,j["delta"])==full["state"])
# unsafe write -> full fallback
t1=next(o for o in full["state"]["tasks"] if o["id"]==TID)
orig_title=t1.get("title")
pl=dict(t1); pl["title"]="Delta fallback probe"; pl["_delta"]=True; pl["_rev"]=full["state"]["rev"]
st,j,ckA,h=req("POST","/api/rpc",{"action":"task.update","payload":pl},ckA)
check("unsafe write full fallback", st==200 and j.get("ok") and "state" in j and "delta" not in j)
# stale rev -> full fallback
st,j,ckA,h=req("GET","/api/state?rev=1",cookie=ckA,headers={"X-SUP-IP-Sync":"delta"})
check("stale rev full fallback", st==200 and "state" in j and "delta" not in j)
# exec visibility: u5 sees delta only for visible task
ckE,DBE=login("novikov")
st,j,ckA,h=req("POST","/api/rpc",{"action":"task.comment","payload":{"id":TID,"text":"delta-exec","_delta":True,"_rev":DB["rev"]}},ckA)
# admin DB rev stale after fallback; use header rev from full fallback
revA=int(h.get("X-SUP-IP-Rev"))
st,j,ckA,h=req("POST","/api/rpc",{"action":"task.comment","payload":{"id":TID,"text":"delta-exec2","_delta":True,"_rev":revA}},ckA)
dA=j.get("delta",{})
st,jE,ckE,hE=req("GET","/api/state?rev="+str(DBE["rev"]),cookie=ckE,headers={"X-SUP-IP-Sync":"delta"})
check("exec GET ok",st==200)
if "delta" in jE:
    mergedE=apply(DBE,jE["delta"])
    st,fullE,ckE,h=req("GET","/api/state",cookie=ckE)
    check("exec merged == full", mergedE==fullE["state"])
else:
    check("exec full fallback == full", jE.get("state")==req("GET","/api/state",cookie=ckE)[1]["state"])
# Проекция углублённых полей (PERF-01): пустые не передаются, непустые передаются
# одинаково в снимке и в дельте — иначе слияние дельты не воспроизводит снимок.
st, full0, ckA, h = req("GET", "/api/state", cookie=ckA)
t1s = next(o for o in full0["state"]["tasks"] if o["id"] == TID)
check("пустые поля углубления не передаются в снимке", "attrs" not in t1s or t1s["attrs"])
st, j, ckA, h = req("POST", "/api/rpc", {"action": "task.attrs", "payload": {
    "id": TID, "section": 1, "data": {"shortDesc": "Проверка проекции"},
    "_delta": True, "_rev": full0["state"]["rev"]}}, ckA)
check("task.attrs сохраняет поле карточки", st == 200 and j.get("ok"))
revP = int(h.get("X-SUP-IP-Rev"))
st, j2, ckA, h = req("POST", "/api/rpc", {"action": "task.comment", "payload": {
    "id": TID, "text": "проекция", "_delta": True, "_rev": revP}}, ckA)
dt = (j2.get("delta") or {}).get("changed", {}).get("tasks", [])
check("непустое поле углубления приходит дельтой", any(o["id"] == TID and o.get("attrs") for o in dt))
st, full1, ckA, h = req("GET", "/api/state", cookie=ckA)
t1f = next(o for o in full1["state"]["tasks"] if o["id"] == TID)
check("непустое поле углубления есть в снимке", bool(t1f.get("attrs")))
check("дельта с полем углубления совпадает со снимком",
      apply(dict(full0["state"], rev=full0["state"]["rev"]), j2["delta"])["tasks"] == full1["state"]["tasks"])
req("POST", "/api/rpc", {"action": "task.attrs", "payload": {"id": TID, "section": 1, "data": {"shortDesc": ""}}}, ckA)

# восстановление исходного заголовка, чтобы тест не влиял на соседние наборы
st,fullNow,ckA,h=req("GET","/api/state",cookie=ckA)
t1now=next(o for o in fullNow["state"]["tasks"] if o["id"]==TID)
pl=dict(t1now); pl["title"]=orig_title; pl["_delta"]=True; pl["_rev"]=fullNow["state"]["rev"]
req("POST","/api/rpc",{"action":"task.update","payload":pl},ckA)
print("\n%d ok / %d fail"%(ok,fail)); sys.exit(1 if fail else 0)
