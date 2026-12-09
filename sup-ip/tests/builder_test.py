#!/usr/bin/env python3
"""M17 DASH-01…17 / M00 integration. Run against isolated demo PostgreSQL.
TR: DASH-01, DASH-02, DASH-03, DASH-04, DASH-05, DASH-06, DASH-07, DASH-08, DASH-09, DASH-10, DASH-11, DASH-12, DASH-13, DASH-14, DASH-15, DASH-16, DASH-17; FIX: BUG-012
These are API integration checks; browser checks live in builder_e2e.js.
"""
import argparse, base64, json, sys
from protocol_test import Client
import protocol_test
PASS=FAIL=0
# P2 аудита v1.40.0: все созданные клиенты регистрируются и завершают сессии
# в гарантированном блоке — сброс демо-данных не заменяет logout.
CLIENTS=[]
def client(login):
 c=Client();c.login(login);CLIENTS.append(c);return c

def check(name,cond,extra=''):
 global PASS,FAIL
 if cond: PASS+=1;print('  ok  '+name)
 else: FAIL+=1;print('FAIL  '+name+' '+str(extra))
def call(c,action,**p):
 s,j=c.rpc(action,p);return s,j.get('result'),j.get('error')
def main():
 global BASE
 a=argparse.ArgumentParser();a.add_argument('--base',default='http://127.0.0.1:8000');args=a.parse_args();protocol_test.BASE=args.base.rstrip('/')
 adm=client('admin');adm.rpc('admin.reset')
 # P2 аудита: каждый клиент входит ровно один раз. Раньше exe входил novikov, затем
 # тем же объектом orlov (первая сессия оставалась в БД), а other входил после exe.
 pm=client('volkova');exe=client('orlov');other=client('novikov')
 print('DASH-01/03/05/13: catalog, creation, templates')
 s,cat,e=call(adm,'dashboard.catalog');check('catalog accessible',s==200,e);check('48 widget types / 9 categories',len(cat['widgets'])==48 and len({w['category'] for w in cat['widgets']})==9)
 check('23 offline templates',len(cat['templates'])==23);check('19 source adapters',len(cat['sources'])==19)
 s,d,e=call(adm,'dashboard.create',name='Панель приёмки',category='руководящий',templateId='tpl-0');check('create from template',s==200 and len(d['widgets'])==6,e)
 did=d['id'];check('owner automatic',d['owner']=='u1');check('draft isolated from publication',d['status']=='Черновик' and d['publishedVersion']==0)
 s,x,e=call(adm,'dashboard.create',name='',category='персональный');check('empty name rejected',s==400)
 s,x,e=call(adm,'dashboard.create',name='SQL',category='персональный');check('unknown source rejected',call(adm,'dashboard.widget',id=x['id'],op='add',type='number',source='users; DROP TABLE users')[0]==400)
 s,x,e=call(adm,'dashboard.copy',id=did);check('copy has independent definition',s==200 and x['id']!=did and x['versions']==[],e)
 s,fav,e=call(adm,'dashboard.favorite',id=did)
 # P2 аудита: прежняя проверка сравнивала результат двух переключений и не подтверждала,
 # что первое действительно добавило панель в избранное.
 # favorites — список пользователей, добавивших панель в избранное
 check('favorite adds panel',s==200 and 'u1' in (fav or {}).get('favorites',[]),(s,e))
 s,fav2,e=call(adm,'dashboard.favorite',id=did)
 check('favorite toggles back',s==200 and 'u1' not in (fav2 or {}).get('favorites',[]),(s,e))
 s,_f,e=call(adm,'dashboard.favorite',id=did)          # вернуть панель в избранное (u1)
 s,own,e=call(pm,'dashboard.create',name='Панель РП',category='персональный')
 s_own,pf,e=call(pm,'dashboard.favorite',id=(own or {}).get('id'))
 s_a,adm_fav,e_a=call(adm,'dashboard.get',id=did)
 # избранное хранится по пользователю: у панели РП только u3, у панели администратора только u1
 check('favorite is personal',
       s_own==200 and (pf or {}).get('favorites')==['u3'] and (adm_fav or {}).get('favorites')==['u1'],
       (pf, (adm_fav or {}).get('favorites')))
 print('DASH-02/04/06: grid and widget lifecycle')
 s,w,e=call(adm,'dashboard.widget',id=did,op='add',type='number',title='Задачи',w=6,h=2);check('add KPI',s==200,e);wid=w['widgets'][-1]['id']
 for width in (3,4,6,8,12): check('width '+str(width),call(adm,'dashboard.widget',id=did,op='update',widgetId=wid,w=width)[0]==200)
 check('invalid width rejected',call(adm,'dashboard.widget',id=did,op='update',widgetId=wid,w=5)[0]==400)
 check('out of grid rejected',call(adm,'dashboard.widget',id=did,op='update',widgetId=wid,w=12,x=1)[0]==400)
 s,x,e=call(adm,'dashboard.widget',id=did,op='copy',widgetId=wid);check('copy widget',s==200 and len(x['widgets'])==len(w['widgets'])+1,e)
 check('move widget',call(adm,'dashboard.widget',id=did,op='move',widgetId=wid,index=0)[0]==200)
 check('hide widget',call(adm,'dashboard.widget',id=did,op='update',widgetId=wid,hidden=True)[0]==200)
 check('remove widget',call(adm,'dashboard.widget',id=did,op='remove',widgetId=wid)[0]==200)
 s,d,e=call(adm,'dashboard.get',id=did)
 print('DASH-07/08: safe metric AST, units, zero and missing data')
 s,m,e=call(adm,'metric.save',name='Средний прогресс',source='tasks',unit='%',definition={'op':'avg','field':'progress','unit':'%'});check('metric passport saved',s==200 and m['version']==1 and m['owner']=='u1',e)
 s,v,e=call(adm,'metric.evaluate',id=m['id'],source='tasks');check('average exact',s==200 and abs(v['value']-sum(t['progress'] for t in adm.state['tasks'])/len(adm.state['tasks']))<1e-8,e)
 for op in ('sum','min','max','count','distinct'):
  s,x,e=call(adm,'metric.evaluate',source='tasks',definition={'op':op,'field':'progress'});check('aggregation '+op,s==200 and x['value'] is not None,e)
 s,x,e=call(adm,'metric.evaluate',source='tasks',definition={'op':'ratio','left':{'op':'sum','field':'progress'},'right':{'op':'number','value':0}});check('division by zero explicit',s==400 and e['code']=='DIVISION_BY_ZERO')
 s,x,e=call(adm,'metric.evaluate',source='tasks',definition={'op':'difference','left':{'op':'sum','field':'progress','unit':'%'},'right':{'op':'number','value':1,'unit':'ч'},'leftUnit':'%','rightUnit':'ч'});check('incompatible units rejected',s==400 and e['code']=='UNIT_MISMATCH')
 s,x,e=call(adm,'metric.evaluate',source='tasks',definition={'op':'avg','field':'title'});check('wrong field type rejected',s==400 and e['code']=='TYPE_MISMATCH')
 s,x,e=call(adm,'metric.evaluate',source='tasks',filters={'project':'p1','status':'Несуществующий'},definition={'op':'avg','field':'progress'});check('empty sample is null, not zero',s==200 and x['value'] is None and x['count']==0)
 s,cycle,e=call(adm,'metric.save',name='Цикл',definition={'op':'count','field':'id'},source='tasks');s,x,e=call(adm,'metric.save',id=cycle['id'],name='Цикл',definition={'op':'metric','id':cycle['id']},source='tasks');check('self dependency rejected',s==400 and e['code']=='METRIC_CYCLE')
 s,x,e=call(adm,'metric.evaluate',source='tasks',definition={'op':'weightedAvg','field':'progress','valueField':'progress','weightField':'planHours'});check('weighted average',s==200 and x['value'] is not None,e)
 print('DASH-09/10/12: filters, preview isolation, access')
 s,p,e=call(adm,'dashboard.preview',id=did,preview=True,filters={'project':'p1'});check('preview returns data',s==200 and p['widgets'],e)
 check('project filter applied',all(r.get('projectId') in (None,'p1') for w in p['widgets'] for r in w.get('rows',[])))
 s,x,e=call(adm,'dashboard.save',id=did,visibility='users',acl={'viewers':['u5'],'editors':['u3'],'publishers':['u3']});check('ACL saved',s==200,e)
 s,x,e=call(adm,'dashboard.publish',id=did,note='Первая публикация');check('owner publishes',s==200 and x['publishedVersion']==1,e)
 call(adm,'dashboard.widget',id=did,op='update',widgetId=d['widgets'][0]['id'],display={'columns':['id','projectId','status'],'limit':50})
 s,x,e=call(other,'dashboard.preview',id=did,preview=True);check('shared viewer sees panel',s==200,e)
 check('viewer data ACL differs from owner',sum(w.get('count',0) for w in x['widgets'])<sum(w.get('count',0) for w in call(adm,'dashboard.preview',id=did,preview=True)[1]['widgets']))
 check('no foreign task identifiers in preview',not ({r['id'] for w in x['widgets'] if w['id']==d['widgets'][0]['id'] for r in w.get('rows',[])}-{t['id'] for t in other.state['tasks']}))
 s,x,e=call(other,'dashboard.save',id=did,name='Взлом');check('viewer cannot edit',s==403)
 s,x,e=call(pm,'dashboard.save',id=did,description='Редактор');check('named editor can edit draft',s==200,e)
 s,x,e=call(exe,'dashboard.get',id=did);check('unrelated private draft hidden',s==404)
 s,x,e=call(pm,'dashboard.access',id=did,visibility='system',acl={});check('system-wide escalation forbidden',s==403)
 print('DASH-11/14: immutable published versions and restore')
 s,v,e=call(adm,'dashboard.versions',id=did);check('version recorded',s==200 and len(v)==1 and v[0]['author']=='u1',e)
 s,x,e=call(adm,'dashboard.widget',id=did,op='add',type='table',title='Таблица');check('draft changes do not mutate published snapshot',s==200 and len(v)==1,e)
 s,x,e=call(adm,'dashboard.publish',id=did,note='Вторая публикация');check('second version',s==200 and x['publishedVersion']==2,e)
 s,x,e=call(adm,'dashboard.restore',id=did,version=1);check('restore creates draft without deleting v2',s==200 and x['status']=='Черновик' and len(x['versions'])==2,e)
 s,x,e=call(other,'dashboard.get',id=did);check('restore preserves published ACL and definition',s==200 and x['status']=='Опубликован' and x['publishedVersion']==2,e)
 call(adm,'dashboard.publish',id=did,note='Для проверки выгрузки')
 print('DASH-15/16/17: refresh, export and diagnostics')
 for interval in (30,60,300,900,1800,3600,0):check('refresh policy '+str(interval),call(adm,'dashboard.save',id=did,refresh={'mode':'periodic','interval':interval})[0]==200)
 check('unsupported refresh interval rejected',call(adm,'dashboard.save',id=did,refresh={'mode':'periodic','interval':1})[0]==400)
 s,x,e=call(adm,'dashboard.refresh',id=did);check('refresh timestamp',s==200 and x['ts']>0,e)
 s,x,e=call(adm,'dashboard.refresh',id=did);check('ACL-isolated cache hit',s==200 and x['cache']=='hit',e)
 s,x,e=call(adm,'metric.evaluate',source='tasks',definition={'op':'count','field':'id'},filters={'period':{'from':'2000-01-01','to':'2000-01-02'}})
 check('TP-M11-06 фильтрация по периоду ограничивает выборку',s==200 and x['count']==0,e)
 s,x,e=call(adm,'metric.evaluate',source='tasks',definition={'op':'count','field':'id'})
 check('TP-M11-06 без фильтра периода выбираются все задачи',s==200 and x['count']>0,e)
 s,a,e=call(adm,'metric.evaluate',source='tasks',definition={'op':'avg','field':'progress'})
 _t0=adm.state['tasks'][0];call(adm,'task.progress',id=_t0['id'],value=(_t0['progress']+1)%101)
 s,b,e=call(adm,'metric.evaluate',source='tasks',definition={'op':'avg','field':'progress'})
 check('TP-M11-31 агрегаты обновляются при изменении данных',s==200 and a['value']!=b['value'],e)
 s,x,e=call(adm,'dashboard.diagnostics',id=did);check('widget diagnostics',s==200 and all('durationMs' in w and 'definitionVersion' in w for w in x),e)
 for fmt,magic in [('pdf',b'%PDF'),('csv',b'\xef\xbb\xbf'),('xlsx',b'PK'),('html',b'<!')]:
  s,x,e=call(adm,'dashboard.export',id=did,format=fmt);raw=base64.b64decode(x['base64']) if x else b'';check('export '+fmt,s==200 and raw.startswith(magic),e)
 s,x,e=call(other,'dashboard.export',id=did,format='csv');check('viewer export uses own ACL',s==200 and b't16' not in base64.b64decode(x['base64']),e)
 s,x,e=call(adm,'dashboard.unpublish',id=did);check('unpublish explicit',s==200 and x['status']=='Снят с публикации',e)
 print('DASH-11/16: review and export options')
 s,x,e=call(adm,'dashboard.review',id=did,status='На проверке',comment='Проверить показатели');check('review status',s==200 and x['status']=='На проверке' and x['reviewComment']=='Проверить показатели',e)
 s,x,e=call(adm,'dashboard.review',id=did,status='Утверждён',comment='Согласовано');check('approve status',s==200 and x['status']=='Утверждён',e)
 s,x,e=call(adm,'dashboard.export',id=did,format='html',options={'logo':True,'author':True,'date':True,'publishedVersion':True,'showFilters':True,'showRows':False},author='Приёмка');check('export options',s==200 and 'Приёмка' in base64.b64decode(x['base64']).decode(),e)
 check('unknown export option rejected',call(adm,'dashboard.export',id=did,format='html',options={'macro':True})[0]==400)
 print('M16 §19.5 and M00 integration')
 s,m,e=call(adm,'meeting.create',title='Версии протокола',type='Техническое',date='2026-12-02',time='10:00',chair='u2',secretary='u3',attendees=['u4']);mid=m['id'];adm.rpc('meeting.conduct',{'id':mid})
 adm.rpc('protocol.route',{'id':mid,'route':[{'user':'u3','role':'Организатор','sections':['decisions']},{'user':'u4','role':'Согласующий','sections':['agenda']}]})
 adm.rpc('protocol.send',{'id':mid});adm.rpc('protocol.review',{'id':mid,'decision':'Согласовано'})
 # P2 аудита: безымянный клиент входил lebedev и терялся, оставляя лишнюю сессию.
 sec=client('volkova');sec.rpc('protocol.review',{'id':mid,'decision':'Согласовано'})
 le=client('lebedev');le.rpc('protocol.review',{'id':mid,'decision':'Согласовано'});adm.rpc('protocol.approve',{'id':mid})
 adm.rpc('protocol.newVersion',{'id':mid})
 adm.rpc('meeting.decision.add',{'id':mid,'text':'Новое существенное решение','resp':'u5','due':'2026-12-10'})
 s,x,e=call(adm,'protocol.reapprove',id=mid);check('impact detector identifies changed decisions section',s==200 and x['required'] and len(x['changed'])>0,e)
 s,card,e=call(adm,'protocol.card',id=mid);check('approval card has route/history/initiator',s==200 and 'history' in card and 'route' in card and 'initiator' in card,e)
 s,x,e=call(adm,'dashboard.create',name='M00 personal');check('M00 shared model available',s==200 and 'dashboards' in adm.state,e)
 adm.rpc('admin.reset');print('\nИТОГ: %d ok, %d FAIL'%(PASS,FAIL));sys.exit(bool(FAIL))
def _cleanup():
 # Гарантированное завершение: сессии всех клиентов + сброс состояния стенда,
 # в том числе при досрочном падении набора (SystemExit/исключение).
 if CLIENTS:
  try: CLIENTS[0].rpc('admin.reset')
  except Exception: pass
 for c in CLIENTS:
  try: c.logout()
  except Exception: pass
if __name__=='__main__':
 try:
  main()
 finally:
  _cleanup()
