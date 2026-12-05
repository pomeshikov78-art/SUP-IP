#!/usr/bin/env python3
"""Сквозной API-сценарий M16→M02→M06→M07→M09→M13/M15/M17.
Запуск: python3 tests/e2e_flow_test.py --base http://127.0.0.1:8000
Изолированный demo-контур; в конце восстанавливает эталонный набор.
TR: MTG-15, MTG-16; FIX: BUG-013
Это серверный сквозной сценарий, не замена браузерной приёмки всех экранов.
"""
import argparse, datetime, sys
from protocol_test import Client
import protocol_test
ok=fail=0

def check(name,cond,extra=''):
 global ok,fail
 if cond: ok+=1;print('  ok  '+name)
 else: fail+=1;print('FAIL  '+name+' '+str(extra))
def call(c,action,**p):
 s,j=c.rpc(action,p)
 if s==200:
  sc,sj=c.req('GET','/api/state')
  if sc==200 and sj.get('state'):c.state=sj['state']
 return s,j.get('result'),j.get('error')
def meet(c,mid):
 sc,sj=c.req('GET','/api/state');c.state=sj['state'];return next(m for m in c.state['meetings'] if m['id']==mid)
def task(c,tid):
 sc,sj=c.req('GET','/api/state');c.state=sj['state'];return next(t for t in c.state['tasks'] if t['id']==tid)
def main():
 global ok,fail
 ap=argparse.ArgumentParser();ap.add_argument('--base',default='http://127.0.0.1:8000');a=ap.parse_args();protocol_test.BASE=a.base.rstrip('/')
 adm=Client();adm.login('admin');call(adm,'admin.reset')
 sec=Client();sec.login('volkova');exe=Client();exe.login('novikov');head=Client();head.login('morozov')
 day=datetime.date.today().isoformat();due=(datetime.date.today()+datetime.timedelta(days=7)).isoformat()
 print('== Совещание → материалы → рассмотрение → решение ==')
 s,m,e=call(adm,'meeting.create',title='Сквозная приёмка этапа 5',type='Техническое',date=day,time='10:00',chair='u2',secretary='u3',attendees=['u5'],projects=['p1']);mid=m['id'];check('создание совещания',s==200,e)
 s,x,e=call(sec,'meeting.agenda.add',id=mid,title='Изготовление и испытания опытного образца',reporter='u5',durationMin=30);check('повестка секретарём',s==200,e)
 s,x,e=call(sec,'meeting.participants.invite',id=mid,all=True);check('приглашения участникам',s==200,e)
 s,doc,e=call(sec,'doc.create',title='Материал к сквозному совещанию',type='Технический отчёт',projectId='p1',fileName='material.txt');check('материал зарегистрирован в M09',s==200,e)
 s,x,e=call(sec,'meeting.materials.add',id=mid,docId=doc['id'],type='Технический отчёт');check('материал связан с совещанием',s==200,e)
 s,x,e=call(sec,'meeting.run.start',id=mid);check('рабочая форма начата',s==200,e)
 s,x,e=call(sec,'meeting.run.commit',id=mid,n=1,fields={'discussion':'Рассмотрены результаты испытаний','result':'Изготовить опытную партию','decision':'Подготовить опытную партию'});check('обсуждение и результат зафиксированы',s==200,e)
 s,x,e=call(sec,'meeting.run.item.done',id=mid,n=1);check('вопрос рассмотрен',s==200,e)
 s,x,e=call(sec,'meeting.run.finish',id=mid);check('совещание завершено',s==200 and meet(sec,mid)['status']=='Проведено',e)
 s,x,e=call(sec,'meeting.decision.add',id=mid,text='Изготовить опытную партию',resp='u5',due=due,agendaN=1);dec=x['decisions'][-1];check('решение связано с вопросом',s==200 and dec['agendaN']==1,e)
 print('== Протокол: маршрут, утверждение, неизменяемая редакция ==')
 s,x,e=call(sec,'protocol.route',id=mid,route=[{'user':'u3','role':'Секретарь','sections':['t2-decisions']},{'user':'u2','role':'Председатель','sections':['t2-decisions']},{'user':'u5','role':'Согласующий','sections':['t2-decisions']}]);check('маршрут настроен',s==200,e)
 s,x,e=call(sec,'protocol.send',id=mid);check('протокол направлен',s==200,e)
 for c in (sec,head,exe):
  s,x,e=call(c,'protocol.review',id=mid,decision='Согласовано');check('согласование '+c.state['me'],s==200,e)
 s,x,e=call(head,'protocol.approve',id=mid,note='Первая редакция');check('уполномоченное лицо утвердило',s==200,e)
 pr=meet(adm,mid)['protocol'];check('версия и DOCX/PDF сохранены',pr['version']==1 and {f['fmt'] for f in pr['versions'][0]['files']}=={'docx','pdf'})
 check('контрольные суммы разделов сохранены',bool(pr.get('agreedSections')))
 s,x,e=call(adm,'protocol.newVersion',id=mid);check('новая редакция сохраняет первую',s==200 and len(meet(adm,mid)['protocol']['versions'])==1,e)
 s,x,e=call(adm,'meeting.decision.add',id=mid,text='Дополнить программу испытаний',resp='u5',due=due);check('решение добавлено в новую редакцию',s==200,e)
 s,x,e=call(adm,'protocol.reapprove',id=mid);check('изменение требует повторного согласования',s==200 and x['required'] and 't2-decisions' in x['changed'],e)
 s,x,e=call(adm,'protocol.send',id=mid)
 for c in (sec,head,exe):s,x,e=call(c,'protocol.review',id=mid,decision='Согласовано');check('повторное согласование '+c.state['me'],s==200,e)
 s,x,e=call(head,'protocol.approve',id=mid,note='Вторая редакция');check('вторая редакция утверждена',s==200 and len(meet(adm,mid)['protocol']['versions'])==2,e)
 print('== Решение → поручение M02 → трудозатраты M06 → контроль M07 ==')
 s,x,e=call(adm,'meeting.decision.toTask',id=mid,did=dec['id'],title='Опытная партия АКИ-12',desc='Изготовить и испытать',projectId='p1',assignee='u5',coassignees=['u6'],due=due,priority='Высокий',criteria='Протокол испытаний подписан',checker='u3',controller='u2',requireDocs=True);check('поручение создано из решения',s==200,e)
 tid=next(t['id'] for t in adm.state['tasks'] if t.get('meetingId')==mid and t['title']=='Опытная партия АКИ-12');t=task(adm,tid)
 check('единая задача M02 и двусторонняя связь',t['type']=='directive' and tid in meet(adm,mid)['decisions'][0]['taskIds'] and any(l['task_id']==tid for l in adm.state['meetingTasks']))
 check('ответственный, срок и критерии перенесены',t['assignee']=='u5' and t['end']==due and t['directive']['criteria']=='Протокол испытаний подписан')
 sc,sj=exe.req('GET','/api/state');exe.state=sj['state'];check('поручение видно исполнителю',any(t['id']==tid for t in exe.state['tasks']))
 s,x,e=call(exe,'directive.take',id=tid);check('принято исполнителем',s==200,e)
 s,x,e=call(exe,'directive.worklog',id=tid,text='Изготовление начато',progress=30);check('ход работ и прогресс',s==200 and task(exe,tid)['progress']==30,e)
 s,x,e=call(exe,'time.create',taskId=tid,date=day,hours=4,act='Изготовление',comment='Опытная партия');te=x;check('часы списаны на поручение',s==200 and te['taskId']==tid,e)
 s,x,e=call(exe,'time.status',id=te['id'],to='Отправлена');check('часы отправлены',s==200,e)
 s,x,e=call(sec,'time.status',id=te['id'],to='Утверждена');check('часы утверждены РП',s==200 and x['approvedBy']=='u3',e)
 s,ctl,e=call(head,'directive.control',view='all');row=next((r for r in ctl['rows'] if r['id']==tid),{});check('поручение в контрольной таблице M07/M16',s==200 and row.get('progress')==30,e)
 s,card,e=call(exe,'directive.card',id=tid);check('карточка содержит историю и права',s==200 and 'history' in card and 'rights' in card,e)
 print('== Результат M09 → возврат → повторная проверка → закрытие ==')
 s,doc,e=call(exe,'doc.create',title='Протокол испытаний опытной партии',type='Протокол',projectId='p1',taskId=tid,fileName='result.txt');check('результат зарегистрирован в M09',s==200,e)
 s,x,e=call(exe,'directive.attach',id=tid,docId=doc['id']);check('документ связан с поручением',s==200,e)
 s,x,e=call(exe,'directive.submit',id=tid,result='Партия изготовлена',factDate=day,comment='Передано на проверку');check('направлено на проверку',s==200,e)
 s,x,e=call(head,'directive.review',id=tid,verdict='На доработку',comment='Дополнить измерения');check('возврат с замечаниями',s==200,e)
 s,x,e=call(exe,'directive.worklog',id=tid,text='Измерения дополнены',progress=100);check('доработка выполнена',s==200,e)
 s,x,e=call(exe,'directive.submit',id=tid,result='Партия изготовлена, измерения дополнены',factDate=day,comment='Повторная проверка');check('повторно направлено',s==200,e)
 s,x,e=call(head,'directive.review',id=tid,verdict='Принято',comment='Результат подтверждён');check('результат принят',s==200,e)
 s,x,e=call(head,'directive.close',id=tid,comment='Поручение исполнено');check('поручение закрыто',s==200 and task(adm,tid)['status']=='Закрыта',e)
 print('== Отчётность M13, аудит M15, панель M17 ==')
 s,rep,e=call(head,'directive.report',kind='registry',meetingId=mid,save=True);check('отчёт содержит закрытое поручение и часы',s==200 and any(tid in str(r) or 'Опытная партия АКИ-12' in str(r) for r in rep['report']['rows']) and rep['saved'],e)
 check('отчёт сохранён в M13',any(r['id']==rep['saved']['id'] for r in head.state['reports']))
 events=[e for e in adm.state['events'] if e.get('objId') in (mid,tid)]
 check('аудит содержит создание, исполнение и закрытие',len(events)>=5)
 s,d,e=call(head,'dashboard.create',name='Контроль опытной партии',category='руководящий',templateId='tpl-0');check('панель создана из общего каталога M17',s==200,e)
 s,p,e=call(head,'dashboard.preview',id=d['id'],preview=True,filters={'project':'p1'});check('панель использует данные с серверным ACL',s==200 and p['widgets'],e)
 s,x,e=call(head,'dashboard.publish',id=d['id'],note='Приёмка этапа 5');check('панель опубликована',s==200 and x['publishedVersion']==1,e)
 s,b=adm.req('GET','/api/backup');check('резервная копия доступна',s==200)
 s,x=adm.req('POST','/api/restore',b);check('сквозное состояние восстановлено из комплекта',s==200,x)
 check('после restore связи и версии сохранены',any(t['id']==tid for t in adm.state['tasks']) and len(meet(adm,mid)['protocol']['versions'])==2 and any(d0['id']==d['id'] for d0 in adm.state['dashboards']))
 call(adm,'admin.reset');print('\nИТОГ: %d ok, %d FAIL'%(ok,fail));sys.exit(bool(fail))
if __name__=='__main__':main()
