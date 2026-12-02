#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Целевые проверки M14/M15: корреляция, целостность, архив, сессии, оргструктура, модули.

Запуск: python3 tests/acceptance_m14_m15_test.py [--base http://127.0.0.1:8000]
Требует demo-профиль и доступ к PostgreSQL для негативных проверок целостности/отказа журнала.
"""
import argparse, json, os, sys, time, urllib.request, urllib.error
import psycopg2

BASE='http://127.0.0.1:8000'
DSN=os.environ.get('SUPIP_DSN','dbname=supip user=supip password=supip host=127.0.0.1')
PASS,FAIL=0,0

def check(name,cond,extra=''):
    global PASS,FAIL
    if cond: PASS+=1; print('  ok  %s'%name)
    else: FAIL+=1; print('FAIL  %s  %s'%(name,extra))

class Client:
    def __init__(self): self.cookie=None
    def req(self,method,path,body=None):
        data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None
        r=urllib.request.Request(BASE+path,data=data,method=method)
        if data is not None: r.add_header('Content-Type','application/json')
        if self.cookie: r.add_header('Cookie',self.cookie)
        try:
            resp=urllib.request.urlopen(r,timeout=60); status,headers,payload=resp.status,resp.headers,resp.read()
        except urllib.error.HTTPError as e:
            status,headers,payload=e.code,e.headers,e.read()
        sc=headers.get('Set-Cookie')
        if sc and 'supip_sid=' in sc:
            v=sc.split('supip_sid=')[1].split(';')[0]; self.cookie='supip_sid='+v if v else None
        if 'application/json' in (headers.get('Content-Type') or ''): return status,json.loads(payload.decode())
        return status,payload
    def login(self,login,pw='demo'): return self.req('POST','/api/login',{'login':login,'password':pw})
    def rpc(self,action,payload=None,**kw): return self.req('POST','/api/rpc',{'action':action,'payload':payload if payload is not None else kw})
    def state(self):
        s,j=self.req('GET','/api/state'); return j.get('state',{}) if s==200 else {}
    def events(self): return self.state().get('events',[])

def db():
    c=psycopg2.connect(DSN); c.autocommit=True; return c

def main():
    global BASE,DSN
    ap=argparse.ArgumentParser(); ap.add_argument('--base',default=BASE); ap.add_argument('--dsn',default=DSN); ap.add_argument('--live',action='store_true')
    a=ap.parse_args(); BASE=a.base.rstrip('/'); DSN=a.dsn
    adm=Client(); s,j=adm.login('admin')
    if s!=200: print('Сервер недоступен: %s %s'%(s,j)); return 2
    adm.rpc('admin.reset')
    print('== M15: регистрация входа и корреляция ==')
    c2=Client(); s,j=c2.login('admin')
    ev=[e for e in adm.events() if e['cat']=='SECURITY' and 'Вход в систему' in e['action']]
    check('AC-M15-01 успешный вход зафиксирован с correlationId', bool(ev) and bool(ev[0].get('correlationId')), ev[:1])
    bad=Client(); s,j=bad.login('admin','wrong-password')
    ev=[e for e in adm.events() if e['cat']=='SECURITY' and 'Неуспешный вход' in e['action']]
    check('AC-M15-02 неуспешный вход зафиксирован с correlationId', s==401 and bool(ev) and ev[0].get('correlationId'), (s,ev[:1]))
    cid='acceptance-'+str(int(time.time()*1000))
    s,j=adm.rpc('client.log',{'cat':'INTEGRATION','module':'calcs','action':'Корреляционный тест','obj':'Расчёт','objId':'c1','details':{'marker':cid},'auditContext':{'correlationId':cid,'requestId':'req-'+cid}})
    check('TP-M15-01 клиентское событие принимает correlationId', s==200, j)
    s,j=adm.rpc('audit.chain',{'correlationId':cid})
    check('TP-M15-02 цепочка корреляции найдена', s==200 and j['result']['correlationId']==cid and len(j['result']['items'])>=1, j)
    s,j=adm.rpc('meeting.create',{'title':'Корреляционное совещание','type':'Оперативное','date':'2026-12-10','time':'10:00','chair':'u2','secretary':'u3','attendees':['u2','u3'],'auditContext':{'correlationId':cid}})
    mid=j.get('result',{}).get('id') if s==200 else None
    s,j=adm.rpc('audit.chain',{'correlationId':cid})
    check('LOG-09 несколько событий одной операции связаны correlationId', s==200 and len(j['result']['items'])>=2, j)
    print('== M15: поиск, целостность, архив ==')
    s,j=adm.rpc('audit.search',{'q':cid,'includeArchives':False,'limit':50})
    check('TP-M15-03 поиск по деталям находит событие', s==200 and any(e['details'].get('marker')==cid for e in j['result']['items']), j)
    s,j=adm.rpc('audit.search',{'cat':'SECURITY','level':'warning','limit':20})
    check('TP-M15-04 фильтры категории и уровня работают', s==200 and all(e['cat']=='SECURITY' and e['level']=='warning' for e in j['result']['items']), j)
    s,j=adm.rpc('audit.integrity',{})
    check('LOG-09 первичная проверка hash-chain успешна', s==200 and j['result']['ok'] and j['result']['checked']>0, j.get('result') or j.get('error'))
    s,j=adm.rpc('audit.integrity',{})
    check('TP-M15-05 контрольная точка создана отдельно', s==200 and j['result']['checkpoint']['present'] and j['result']['checkpoint']['ok'], j.get('result'))
    # Негативная проверка: изменение первичной записи без пересчёта хеша выявляется.
    con=db(); cur=con.cursor()
    cur.execute("SELECT seq,action FROM events WHERE details::text LIKE %s ORDER BY seq DESC LIMIT 1",('%'+cid+'%',))
    row=cur.fetchone(); seq,old_action=row
    cur.execute("UPDATE events SET action=%s WHERE seq=%s",('НАРУШЕНИЕ ЦЕЛОСТНОСТИ',seq))
    s,j=adm.rpc('audit.integrity',{})
    check('LOG-09 изменение записи выявляется hash-chain', s==200 and not j['result']['ok'] and any(e['seq']==seq for e in j['result']['errors']), j.get('result') or j.get('error'))
    cur.execute("UPDATE events SET action=%s WHERE seq=%s",(old_action,seq))
    s,j=adm.rpc('audit.integrity',{})
    check('TP-M15-06 после восстановления записи цепочка снова корректна', s==200 and j['result']['ok'], j.get('result') or j.get('error'))
    before=len(adm.events())
    s,j=adm.rpc('audit.archive',{'beforeTs':int(time.time()*1000)+1000,'reason':'Приёмочная архивная копия'})
    aid=j.get('result',{}).get('id') if s==200 else None
    check('LOG-12 архивная копия создана', s==200 and aid and j['result']['count']>0, j)
    check('LOG-12 первичные записи не удалены при архивировании', j['result'].get('primaryRetained') is True and len(adm.events())>=before, (before,len(adm.events())))
    s,j=adm.rpc('audit.search',{'q':cid,'includeArchives':True,'limit':100})
    check('TP-M15-07 архивные копии участвуют в поиске', s==200 and any(e.get('archiveId')==aid for e in j['result']['archives']), j)
    s,j=adm.rpc('audit.archives',{})
    check('TP-M15-08 каталог архивов содержит контрольную сумму', s==200 and any(x['id']==aid and len(x['sha256'])==64 for x in j['result']['items']), j)
    print('== M15: отказ журнала и резервная копия ==')
    cur.execute("CREATE OR REPLACE FUNCTION supip_audit_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'audit failure injection'; END $$")
    cur.execute("DROP TRIGGER IF EXISTS supip_audit_fail_tr ON events")
    cur.execute("CREATE TRIGGER supip_audit_fail_tr BEFORE INSERT ON events FOR EACH ROW EXECUTE FUNCTION supip_audit_fail()")
    s,j=adm.rpc('client.log',{'cat':'TECH','module':'admin','action':'Должно быть отклонено','details':{}})
    check('LOG-12 отказ журнала регистрируется и операция отклоняется', s==503 and j.get('error',{}).get('code')=='AUDIT_UNAVAILABLE', (s,j))
    cur.execute("DROP TRIGGER IF EXISTS supip_audit_fail_tr ON events")
    cur.execute("DROP FUNCTION IF EXISTS supip_audit_fail()")
    s,j=adm.req('GET','/api/backup?format=json')
    backup=j if s==200 else {}
    check('TP-M14-22 резервная копия включает audit_archives', s==200 and 'audit_archives' in backup.get('tables',{}), s)
    check('TP-M14-23 manifest содержит контрольную точку журнала', any(f.get('name')=='.audit-checkpoint.json' for f in backup.get('files',[])), [f.get('name') for f in backup.get('files',[])][:10])
    s,j=adm.req('POST','/api/restore',backup)
    check('AC-M14-24 восстановление комплекта с журналом выполнено', s==200, j)
    s,j=adm.rpc('audit.integrity',{})
    check('TP-M15-09 целостность журнала после восстановления', s==200 and j['result']['ok'], j.get('result') or j.get('error'))
    con.close()
    print('== M14: сессии, оргструктура, настройки, модули, службы ==')
    obs=Client(); obs.login('zaytseva')
    s,j=adm.rpc('admin.sessions',{})
    items=j['result']['items'] if s==200 else []
    target=next((x for x in items if x['login']=='zaytseva'),None)
    check('AC-M14-09 администратор видит сессии', s==200 and bool(target), j)
    if target:
        s,j=adm.rpc('admin.session.revoke',{'id':target['id']})
        check('AC-M14-09 администратор завершает сессию', s==200, j)
        s,j=obs.req('GET','/api/state')
        check('TP-M14-09 завершённая сессия больше не действует', s==401, s)
    s,j=adm.rpc('admin.org.save',{'departments':['Инженерное подразделение','Приёмочная группа'],'groups':['Корреляция','Архив']})
    check('AC-M14-14 подразделения и группы созданы', s==200 and 'Приёмочная группа' in j['result']['departments'] and 'Архив' in j['result']['groups'], j)
    s,j=adm.rpc('admin.sys',{'wip':8,'sessionMin':30,'loadWarn':85,'loadOver':100,'auditRetentionDays':180})
    check('AC-M14-17 настройки сохранены', s==200, j)
    s,j=adm.rpc('admin.settings.history',{})
    check('AC-M14-18 история изменений настроек доступна', s==200 and any(x['after'].get('auditRetentionDays')==180 for x in j['result']['items']), j)
    s,j=adm.rpc('admin.user.role',{'id':'u8','role':'pm'})
    check('TP-M14-15 назначение роли выполнено', s==200, j)
    s,j=adm.rpc('admin.assignment.history',{'userId':'u8'})
    check('AC-M14-15 история назначений сохраняет предыдущую роль', s==200 and any(x['before'].get('role')=='observer' for x in j['result']['items']), j)
    s,j=adm.rpc('admin.modules',{})
    check('AC-M14-19 каталог модулей доступен', s==200 and len(j['result']['items'])==18, j)
    tasks_before=len(adm.state().get('tasks',[]))
    s,j=adm.rpc('admin.module.set',{'module':'tasks','enabled':False})
    check('AC-M14-19 модуль отключён', s==200 and j['result']['enabled'] is False, j)
    s,j=adm.rpc('task.comment',{'id':'t1','text':'не должно пройти'})
    check('TP-M14-19 операции отключённого модуля запрещены', s==403, (s,j))
    s,j=adm.rpc('admin.module.set',{'module':'tasks','enabled':True})
    check('AC-M14-20 модуль включён обратно', s==200 and j['result']['enabled'] is True, j)
    check('AC-M14-20 данные отключённого модуля сохранены', len(adm.state().get('tasks',[]))==tasks_before, (tasks_before,len(adm.state().get('tasks',[]))))
    s,j=adm.rpc('admin.services',{})
    check('AC-M14-21 состояние служб отображается', s==200 and any(x['name']=='PostgreSQL' and x['status']=='running' for x in j['result']['items']), j)
    con=db(); cur=con.cursor()
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='users' AND column_name ILIKE '%pass%'")
    cols={r[0] for r in cur.fetchall()}
    cur.execute("SELECT pass_hash,pass_salt FROM users WHERE login='admin'")
    ph,ps=cur.fetchone(); con.close()
    check('AC-M14-07 в БД отсутствуют открытые пароли', cols=={'pass_hash','pass_salt'} and ph!='demo' and len(ph)>=32, cols)
    adm.rpc('admin.reset')
    print('\nИТОГО: %d ok, %d FAIL'%(PASS,FAIL))
    return 1 if FAIL else 0

if __name__=='__main__': sys.exit(main())
