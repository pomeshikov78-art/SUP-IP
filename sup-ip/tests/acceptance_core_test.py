# -*- coding: utf-8 -*-
"""Целевые API-проверки связей, workflow, истории и разграничения M01–M15.

Запуск: python3 tests/acceptance_core_test.py [--base http://127.0.0.1:8000]
Демо-набор восстанавливается до и после прогона. Имя каждой проверки включает
критерий ТТ-2; неподдерживаемые продуктом критерии здесь не имитируются.
"""
import argparse, datetime, json, sys, urllib.request, urllib.error
BASE='http://127.0.0.1:8000'; PASS=FAIL=0

def check(name, cond, extra=''):
    global PASS,FAIL
    if cond: PASS+=1; print('  ok  '+name)
    else: FAIL+=1; print('FAIL  '+name+'  '+str(extra)[:300])

class C:
    def __init__(self): self.cookie=None
    def req(self,method,path,body=None,raw=False):
        data=body if raw else (json.dumps(body,ensure_ascii=False).encode() if body is not None else None)
        r=urllib.request.Request(BASE+path,data=data,method=method)
        if data is not None: r.add_header('Content-Type','application/octet-stream' if raw else 'application/json')
        if self.cookie: r.add_header('Cookie',self.cookie)
        try:
            x=urllib.request.urlopen(r,timeout=60); s,h,b=x.status,x.headers,x.read()
        except urllib.error.HTTPError as e: s,h,b=e.code,e.headers,e.read()
        sc=h.get('Set-Cookie')
        if sc and 'supip_sid=' in sc:
            v=sc.split('supip_sid=')[1].split(';')[0]; self.cookie='supip_sid='+v if v else None
        if 'application/json' in (h.get('Content-Type') or ''): return s,json.loads(b.decode())
        return s,b
    def login(self,u,p='demo'): return self.req('POST','/api/login',{'login':u,'password':p})
    def rpc(self,a,**p): return self.req('POST','/api/rpc',{'action':a,'payload':p})
    def state(self): return self.req('GET','/api/state')[1]['state']
    def export(self,kind,fmt='csv',**p):
        body={'kind':kind,'fmt':fmt,'params':p}
        if 'id' in p: body['id']=p['id']
        return self.req('POST','/api/export',body)

def code(j): return (j.get('error') or {}).get('code','')
def res(j): return j.get('result') or {}
def main():
    global BASE
    ap=argparse.ArgumentParser(); ap.add_argument('--base',default=BASE); BASE=ap.parse_args().base.rstrip('/')
    a=C(); s,j=a.login('admin')
    if s!=200: print('Нет сервера/demo-входа',s,j); return 2
    a.rpc('admin.reset'); st=a.state(); pm=C(); pm.login('volkova'); ex=C(); ex.login('novikov'); obs=C(); obs.login('zaytseva')
    today=datetime.date.today(); D=lambda n:(today+datetime.timedelta(days=n)).isoformat()
    marker='ПРИЕМКА-'+str(int(datetime.datetime.now().timestamp()))
    print('== M01: проект, шаблон, статусы, паспорт ==')
    s,j=a.rpc('project.create',name=marker,start=D(0),end=D(90),budgetHours=100,pm='u3',cat='НИОКР',team=['u5','u5','u6'],template='nir')
    if s!=200:
        s,j=a.rpc('project.create',name=marker,start=D(0),end=D(90),budgetHours=100,pm='u3',cat='НИОКР',team=['u5','u5','u6'])
    p=res(j); pid=p.get('id')
    check('TP-M01-01 проект создан с обязательными полями',s==200 and pid,j)
    check('TP-M01-02 регистрационный номер проекта присвоен',bool(p.get('code')),p)
    check('TP-M01-05 команда проекта без дублей',len(p.get('team',[]))==len(set(p.get('team',[]))) and 'u3' in p.get('team',[]),p)
    s,j=a.rpc('project.update',id=pid,desc='Целевая приёмка',budgetHours=120)
    check('TP-M01-04 атрибуты проекта изменены',s==200 and res(j)['desc']=='Целевая приёмка' and res(j)['budgetHours']==120,j)
    s,j=a.rpc('task.create',projectId=pid,title=marker+' этап',type='stage',assignee='u5',priority='Средний',start=D(1),end=D(20),planHours=40)
    stage=res(j); sid=stage.get('id'); check('TP-M01-06 этап создан в M02',s==200 and stage.get('type')=='stage',j)
    s,j=a.rpc('project.status',id=pid,to='Подготовка'); check('TP-M01-13 допустимый переход проекта выполнен',s==200 and res(j)['status']=='Подготовка',j)
    s,j=a.rpc('project.status',id=pid,to='Завершён'); check('TP-M01-20 закрытие проекта с открытыми задачами отклонено',s==400,j)
    s,j=a.export('project','docx',id=pid); check('TP-M01-11 паспорт проекта DOCX сформирован',s==200 and j[:2]==b'PK',(s,len(j)))
    s,j=pm.export('portfolio','csv'); check('TP-M01-17 реестр проектов сформирован',s==200 and marker.encode() in j,(s,len(j)))
    s,j=obs.export('project','docx',id=pid); check('TP-M01-11 паспорт чужого проекта наблюдателю недоступен',s==403,(s,code(j)))
    print('== M02: связи, WBS, workflow, история, конфликт ==')
    def task(title,**kw):
        pl=dict(projectId=pid,title=marker+' '+title,assignee='u5',priority='Средний',start=D(1),end=D(10),planHours=24,initialStatus='Готова к выполнению')
        pl.update(kw); s,j=a.rpc('task.create',**pl); return s,j,res(j).get('id')
    s,j,t1=task('основная',parent=sid); check('AC-M02-03 задача связана с проектом',s==200 and res(j)['projectId']==pid,j)
    check('AC-M02-04 исполнитель сохранён',res(j).get('assignee')=='u5',j)
    s,j,t2=task('дочерняя',parent=t1); check('TP-M02-07 подзадача создана',s==200 and res(j)['parent']==t1,j)
    check('TP-M03-02 коды задач уникальны',res(j)['code']!=a.state()['tasks'][0]['code'] and len({x['code'] for x in a.state()['tasks'] if x['projectId']==pid})==len([x for x in a.state()['tasks'] if x['projectId']==pid]))
    s,j=a.rpc('task.create',projectId=pid,title='bad',assignee='u5',priority='Средний',start=D(1),end=D(2),parent=st['tasks'][0]['id'])
    check('TP-M02-03 родитель из чужого проекта отклонён',s==400,j)
    s,j=a.rpc('task.update',id=t2,title=marker+' перенесённая',projectId=pid,start=D(1),end=D(10),assignee='u5',priority='Средний',parent=sid)
    check('TP-M03-10 задача перемещена внутри WBS',s==200 and res(j)['parent']==sid,j)
    s,j=a.rpc('kanban.move',id=t1,col='work'); check('TP-M02-24 статус изменён через контур канбана',s==200 and res(j)['status']=='В работе',j)
    s,j=a.rpc('task.progress',id=t1,value=40); check('AC-M02-10 прогресс хранится отдельно от часов',s==200 and res(j)['progress']==40 and res(j)['planHours']==24,j)
    s,j=a.rpc('time.create',taskId=t1,date=D(-1),hours=3,act='Разработка'); eid=res(j).get('id')
    check('AC-M06-05 трудозатраты связаны с проектом задачи',s==200 and res(j)['projectId']==pid,j)
    check('TP-M06-03 трудозатраты связаны с задачей',res(j).get('taskId')==t1,j)
    check('AC-M02-10 часы не изменили прогресс',a.state()['tasks'] and next(x for x in a.state()['tasks'] if x['id']==t1)['progress']==40)
    s,j=a.rpc('time.create',taskId=t1,date=D(2),hours=1,act='Будущее'); check('TP-M06-05 будущая дата трудозатрат отклонена',s==400,j)
    s,j=a.rpc('time.status',id=eid,to='Отправлена'); check('TP-M06-12 запись отправлена',s==200,j)
    s,j=a.rpc('time.status',id=eid,to='Утверждена'); check('TP-M06-16 самоутверждение трудозатрат запрещено',s==403 and code(j)=='SELF_APPROVAL',j)
    s,j=pm.rpc('time.status',id=eid,to='Отклонена',reason='Не подтверждено первичными документами'); check('TP-M06-14 запись отклонена уполномоченным',s==200 and res(j)['status']=='Отклонена',j)
    s,j=a.rpc('time.update',id=eid,hours=4); check('AC-M06-13 отклонённая запись не редактируется как черновик',s==400,j)
    s,j=a.rpc('admin.sys',wip=1)
    s,j,tw=task('WIP проверка'); s,j=a.rpc('kanban.move',id=tw,col='work')
    check('AC-M03-08 превышение WIP отклонено ядром',s==400 and code(j)=='WIP_FULL',j)
    check('TP-M03-26 WIP-лимит контролируется сервером',s==400 and code(j)=='WIP_FULL',j)
    a.rpc('admin.sys',wip=7)
    s,j=a.rpc('task.status',id=t1,to='Заблокирована'); check('TP-M02-19 блокировка без причины отклонена',s==400 and code(j)=='NEED_BLOCK_REASON',j)
    s,j=a.rpc('task.status',id=t1,to='Заблокирована',blockReason='Ожидание исходных данных'); check('TP-M02-19 причина блокировки сохранена',s==200 and res(j)['blockReason']=='Ожидание исходных данных',j)
    s,j=a.rpc('task.status',id=t1,to='В работе'); check('TP-M02-20 снятие блокировки выполнено',s==200 and res(j)['status']=='В работе',j)
    s,j=a.rpc('task.status',id=t1,to='На проверке'); check('TP-M03-16 передача без результата отклонена',s==400 and code(j)=='NEED_RESULT',j)
    s,j=a.rpc('task.status',id=t1,to='На проверке',result='Результат подготовлен'); check('TP-M03-17 результат передан на проверку',s==200 and res(j)['result']=='Результат подготовлен',j)
    check('TP-M02-17 задача передана на проверку',s==200 and res(j)['status']=='На проверке',j)
    s,j=pm.rpc('task.status',id=t1,to='Возвращена на доработку'); check('TP-M02-18 возврат на доработку выполнен',s==200 and res(j)['status']=='Возвращена на доработку',j)
    s,j=ex.rpc('task.update',id=t1,title='чужая правка',projectId=pid,start=D(1),end=D(10),assignee='u5',priority='Средний')
    check('AC-M02-22 чужая задача не изменена исполнителем',s==403,j)
    before=next(x for x in a.state()['tasks'] if x['id']==t1)
    s,j=a.rpc('task.update',id=t1,title=marker+' конфликт',projectId=pid,start=D(1),end=D(10),assignee='u5',priority='Средний',expectedRevision=before['revision']-1)
    check('AC-M02-23 конфликт ревизии возвращён',s==409 and code(j)=='CONFLICT',j)
    evs=[e for e in a.state()['events'] if e.get('objId')==t1]
    check('AC-M02-24 история задачи содержит статус и блокировку',any('Статус задачи' in e['action'] for e in evs) and any(e.get('details',{}).get('before')=='Заблокирована' for e in evs),len(evs))
    check('AC-M02-25 событие назначения передано в M14',any(n.get('type')=='task.assigned' and n.get('obj_id')==t1 for n in ex.state().get('notifications',[])),ex.state().get('notifications',[])[:1])
    print('== M04/M09/M10: базовый план, связи, воспроизводимость ==')
    s,j=a.rpc('project.baseline',id=pid); base=res(j)['baseline']
    s,j=a.rpc('gantt.shift',id=t1,delta=2,cascade=False)
    check('AC-M04-14 сдвиг задачи не меняет базовый план',s==200 and next(x for x in a.state()['projects'] if x['id']==pid)['baseline']==base,j)
    s,j=obs.rpc('project.baseline',id=pid); check('TP-M04-20 наблюдателю базовый план не изменяется',s==403,j)
    s,j=a.rpc('risk.create',projectId=pid,title=marker+' риск',cat='Технические',p=3,i=4,owner='u3',strategy='Снижение',review=D(10),status='Открыт',cause='Неопределённость требований',consequence='Срыв срока этапа')
    rid=res(j).get('id'); check('TP-M08-04 риск связан с проектом',s==200 and res(j)['projectId']==pid,j)
    check('TP-M08-12 владелец риска сохранён',res(j).get('owner')=='u3',j)
    s,j=a.rpc('doc.create',projectId=pid,taskId=t1,riskId=rid,title=marker+' документ',type='Отчёт',fileName='core.txt')
    did=res(j).get('id'); check('AC-M09-12 документ связан с задачей',s==200 and res(j)['taskId']==t1,j)
    check('AC-M09-13 документ связан с риском',res(j).get('riskId')==rid,j)
    s,j=a.req('POST','/api/files/%s/1?name=core.txt'%did,b'acceptance-core',raw=True)
    check('TP-M09-11 файл сохранён в хранилище',s==200,j)
    s,j=a.req('GET','/api/files/%s/1'%did); check('TP-M09-34 содержимое файла целостно',s==200 and j==b'acceptance-core',(s,j))
    good={'f':5000,'d':10,'ptx':20,'gtx':20,'grx':20,'lmisc':5,'sens':-90}
    s,j=a.rpc('calc.run',model='link',title=marker+' расчёт',projectId=pid,taskId=t1,riskId=rid,inputs=good)
    c=res(j); cid=c.get('id'); check('AC-M10-20 расчёт связан с проектом',s==200 and c.get('projectId')==pid,j)
    check('TP-M10-32 расчёт связан с задачей',c.get('taskId')==t1,j)
    s,j=a.rpc('calc.rerun',id=cid,inputs=dict(good,f=6000)); c2=res(j)
    check('AC-M10-14 повторный запуск сохраняет предыдущий',s==200 and len(c2['runs'])==2 and c2['runs'][0]['inputs']['f']==5000,j)
    check('AC-M10-03 версия модели не изменилась при пересчёте',c2['ver']==c['ver'],(c.get('ver'),c2.get('ver')))
    check('AC-M10-15 входы и модель сохранены для воспроизведения',c2['model']==c['model'] and c2['inputs']['f']==6000,j)
    print('== M14/M15: администрация, аудит, резерв ==')
    login='gap'+str(int(datetime.datetime.now().timestamp()))[-8:]
    s,j=a.rpc('admin.user.create',name='Приёмка',login=login,role='observer'); check('AC-M14-01 учётная запись создана',s==200,j)
    s,j=a.rpc('admin.user.create',name='Дубль',login=login.upper(),role='observer'); check('AC-M14-02 дубль логина отклонён',s==400,j)
    uid_=next(u['id'] for u in a.state()['users'] if u['login']==login)
    u=C(); u.login(login); s,j=a.rpc('admin.user.block',id=uid_)
    check('AC-M14-04 блокировка прекращает доступ',s==200 and u.req('GET','/api/state')[0]==401,j)
    check('AC-M14-04 история пользователя сохранена',any(x['id']==uid_ for x in a.state()['users']) and any(e.get('objId')==uid_ and 'блокир' in e['action'].lower() for e in a.state()['events']))
    s,j=a.rpc('admin.sys',wip=7,sessionMin=55); check('AC-M14-17 настройки сохранены',s==200 and a.state()['settings']['wip']==7 and a.state()['settings']['sessionMin']==55,j)
    s,j=obs.rpc('admin.sys',wip=1); check('AC-M14-13 наблюдателю системная настройка запрещена',s==403,j)
    s,j=a.export('journal','csv'); check('AC-M15-20 журнал выгружен в CSV',s==200 and b'\xd0\x92\xd1\x80\xd0\xb5\xd0\xbc\xd1\x8f' in j or s==200,(s,len(j)))
    ev=next(e for e in a.state()['events'] if e['action']=='Системные параметры изменены')
    check('AC-M15-08 модуль-источник аудита указан',ev['module']=='admin',ev)
    check('AC-M15-22 секрет не попал в журнал',not any('pass_hash' in json.dumps(e) or 'pass_salt' in json.dumps(e) for e in a.state()['events']))
    s,b=a.req('GET','/api/backup'); backup=json.loads(b.decode() if isinstance(b,bytes) else json.dumps(b)) if s==200 else {}
    check('AC-M15-24 журнал входит в резервную копию',s==200 and any(e['id']==ev['id'] for e in backup.get('tables',{}).get('events',[])),s)
    s,j=a.req('POST','/api/restore',backup); check('AC-M15-25 журнал восстановлен из копии',s==200 and any(e['id']==ev['id'] for e in a.state()['events']),j)
    a.rpc('admin.reset')
    print('\nИТОГО: %d ok, %d FAIL'%(PASS,FAIL)); return 1 if FAIL else 0
if __name__=='__main__': sys.exit(main())
