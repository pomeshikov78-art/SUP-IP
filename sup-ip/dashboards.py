"""M11 analytical boundary and M17 definitions. No SQL/formula evaluation from users.
All source records pass the existing server ACL projection before aggregation.
"""
import copy, datetime, hashlib, json, math, statistics

G = {}
CACHE = {}
SOURCES = {
 'projects': ('M01', 'project', 'portfolio'), 'tasks': ('M02', 'task', 'tasks'),
 'kanban': ('M03', 'task', 'kanban'), 'schedule': ('M04', 'task', 'gantt'),
 'resources': ('M05', 'resource', 'resources'), 'time': ('M06', 'time', 'time'),
 'control': ('M07', 'task', 'control'), 'risks': ('M08', 'risk', 'risks'),
 'docs': ('M09', 'doc', 'docs'), 'calcs': ('M10', 'calc', 'calcs'),
 'analytics': ('M11', 'task', 'analytics'), 'calendar': ('M12', 'calEvent', 'calendar'),
 'reports': ('M13', 'report', 'reports'), 'services': ('M14', 'service', 'admin'),
 'events': ('M15', 'event', 'journal'), 'meetings': ('M16', 'meeting', 'meetings'),
 'directives': ('M16', 'task', 'meetings'),
 'automation': ('M14', 'rule', 'tasks'), 'search': ('M00', 'savedSearch', 'tasks'),
}
WIDGET_TYPES = [
 ('number','KPI'),('trend','KPI'),('percent','KPI'),('variance','KPI'),('status','KPI'),('counter','KPI'),
 ('bar','Графики'),('line','Графики'),('pie','Графики'),('stacked','Графики'),('combined','Графики'),('distribution','Графики'),
 ('table','Таблицы'),('grouped','Таблицы'),('totals','Таблицы'),('overdue','Таблицы'),('deviations','Таблицы'),('ranking','Таблицы'),
 ('calendar','Время'),('timeline','Время'),('miniGantt','Время'),('execution','Время'),
 ('riskMatrix','Контроль и риски'),('criticalRisks','Контроль и риски'),('milestones','Контроль и риски'),('lateTasks','Контроль и риски'),('directives','Контроль и риски'),('scheduleVariance','Контроль и риски'),
 ('resourceLoad','Ресурсы'),('groupLoad','Ресурсы'),('timeDistribution','Ресурсы'),('freeCapacity','Ресурсы'),('overloads','Ресурсы'),
 ('recentDocs','Документы и расчёты'),('pendingDocs','Документы и расчёты'),('calcResults','Документы и расчёты'),('calcErrors','Документы и расчёты'),('docCurrency','Документы и расчёты'),
 ('nextMeetings','Совещания'),('pendingProtocols','Совещания'),('activeDirectives','Совещания'),('lateDirectives','Совещания'),
 ('services','Системные'),('errors','Системные'),('activeUsers','Системные'),('security','Системные'),
 ('ruleRuns','Системные'),('searchResults','Таблицы'),
]
DEFAULT_SOURCE = {'KPI':'tasks','Графики':'projects','Таблицы':'tasks','Время':'calendar','Контроль и риски':'risks','Ресурсы':'resources','Документы и расчёты':'docs','Совещания':'meetings','Системные':'services',
 'activeDirectives':'directives','lateDirectives':'directives','ruleRuns':'automation','searchResults':'search','lateTasks':'tasks','overdue':'tasks','timeline':'schedule','miniGantt':'schedule','execution':'tasks','pendingProtocols':'meetings','pendingDocs':'docs','calcResults':'calcs','calcErrors':'calcs','docCurrency':'docs','timeDistribution':'time','groupLoad':'resources','freeCapacity':'resources','overloads':'resources','scheduleVariance':'tasks','milestones':'tasks','criticalRisks':'risks'}
FILTERS = ['period','project','stage','department','manager','assignee','status','priority','category','resourceType','direction',
           'query','kinds','trigger','result','savedSearch']
INTERVALS = [0,30,60,300,900,1800,3600]
CATEGORIES = ['персональный','проектный','подразделения','руководящий','аналитический','технический','пользовательский']
SCOPES = ['personal','project','department','management']
VISIBILITY = ['private','users','group','project','department','system']
DASH_EVENTS = ['dashboard.created','dashboard.updated','dashboard.published','dashboard.unpublished','dashboard.archived','dashboard.version.created','dashboard.widget.added','dashboard.widget.updated','dashboard.widget.removed','dashboard.widget.error','dashboard.data.refreshed','dashboard.data.refresh.failed','dashboard.access.changed']
TEMPLATES = [
 ('Дашборд руководителя подразделения','руководящий',['counter','bar','deviations','riskMatrix','resourceLoad','directives']),
 ('Дашборд портфеля проектов','руководящий',['counter','miniGantt','percent']),
 ('Дашборд исполнения планов','руководящий',['percent','execution','overdue']),
 ('Дашборд критических отклонений','руководящий',['deviations','criticalRisks','overdue']),
 ('Дашборд ресурсов','руководящий',['resourceLoad','freeCapacity','overloads']),
 ('Паспорт проекта','проектный',['counter','milestones','recentDocs']),
 ('Состояние НИОКР','проектный',['counter','calcResults','criticalRisks']),
 ('Выполнение этапов','проектный',['execution','milestones']),
 ('Сроки и зависимости','проектный',['miniGantt','scheduleVariance']),
 ('Риски проекта','проектный',['riskMatrix','criticalRisks']),
 ('Трудозатраты','проектный',['timeDistribution','totals']),
 ('Документация','проектный',['recentDocs','docCurrency']),
 ('Инженерные расчёты','проектный',['calcResults','calcErrors']),
 ('Мои задачи','персональный',['table']),
 ('Мои поручения','персональный',['activeDirectives']),
 ('Просрочки','персональный',['overdue']),
 ('Ближайшие контрольные точки','персональный',['milestones']),
 ('Предстоящие совещания','персональный',['nextMeetings']),
 ('Состояние системы','технический',['services','errors']),
 ('Ошибки','технический',['errors']),
 ('События безопасности','технический',['security']),
 ('Резервное копирование','технический',['services']),
 ('Фоновые задания','технический',['services']),
]

def err(text, code='BAD_DEFINITION', status=400):
 raise G['RpcError'](text, 'Конструктор дашбордов', status, code)
def now(): return G['now_ms']()
def uid(prefix): return G['uid'](prefix)
def clone(x): return copy.deepcopy(x)
def audit(db,cur,u,text,d,event,level='info'):
 db.audit(cur,'BUSINESS',level,u['id'],'builder',text,'Дашборд',d['id'],{'event':event,'dashboard':d['name']})
 db.audit(cur,'INTEGRATION',level,u['id'],'builder',text,'Дашборд',d['id'],{'event':event.lower(),'eventId':uid('ev')})

def catalog(db,cur,u):
 role=G['role_perms_of'](db,cur,u)
 out=[]
 for typ,cat in WIDGET_TYPES:
  src=DEFAULT_SOURCE.get(typ,DEFAULT_SOURCE[cat])
  mod,kind,mkey=SOURCES[src]
  if 'view' not in role.get(mkey,[]): continue
  out.append({'type':typ,'category':cat,'name':typ,'source':src,'module':mod,'minWidth':3,
   'filters':FILTERS,'unit':'объекты','description':'Источник '+mod+'; данные фильтруются сервером по правам пользователя.',
   'restrictions':'Запрещены произвольный SQL и обход проекции ACL.','updatedAt':None})
 return {'widgets':out,'sources':[{'id':k,'module':v[0],'fields':['id','name','status','date','projectId','assignee','hours','progress'],'filters':FILTERS} for k,v in SOURCES.items() if 'view' in role.get(v[2],[])],
  'templates':[{'id':'tpl-%d'%i,'name':n,'category':cat,'types':types} for i,(n,cat,types) in enumerate(TEMPLATES)],
  'intervals':INTERVALS,'events':DASH_EVENTS}

def widget(typ='number',title=None):
 if typ not in dict(WIDGET_TYPES): err('Неизвестный тип виджета')
 cat=dict(WIDGET_TYPES)[typ]
 return {'id':uid('w'),'type':typ,'title':title or typ,'description':'','source':DEFAULT_SOURCE.get(typ,DEFAULT_SOURCE[cat]),
  'metric':{'op':'count','field':'id','unit':'объекты'},'filters':{},'x':0,'y':0,'w':6,'h':2,
  'hidden':False,'showTitle':True,'showLegend':True,'showUpdated':True,'direction':'none','thresholds':[],
  'display':{'precision':2,'unit':'объекты','limit':50,'columns':['id','title' if DEFAULT_SOURCE.get(typ,DEFAULT_SOURCE[cat]) in ('tasks','directives') else 'name','status'],'sort':'id','groupBy':'status','totals':False},
  'refresh':{'mode':'open','interval':60},'favorite':False}

def validate_widgets(ws, metrics=None):
 if not isinstance(ws,list) or len(ws)>100: err('От 0 до 100 виджетов')
 ids=set()
 for w in ws:
  if not isinstance(w,dict) or w.get('type') not in dict(WIDGET_TYPES): err('Неизвестный тип виджета')
  if not isinstance(w.get('id'),str) or not w['id'] or w['id'] in ids: err('Идентификаторы виджетов должны быть уникальны')
  ids.add(w['id'])
  if w.get('source') not in SOURCES: err('Источник не разрешён')
  if w.get('w') not in (3,4,6,8,12) or not isinstance(w.get('h'),int) or not 1<=w['h']<=12: err('Размер: 3/4/6/8/12 колонок, высота 1–12')
  if not isinstance(w.get('x'),int) or not isinstance(w.get('y'),int) or not 0<=w['x']<=12-w['w'] or not 0<=w['y']<=1000: err('Позиция вне сетки')
  if len(str(w.get('title','')))>200: err('Заголовок слишком длинный')
  if w.get('direction') not in ('higher','lower','range','none'): err('Неизвестное направление оценки')
  if not isinstance(w.get('filters',{}),dict) or any(k not in FILTERS for k in w.get('filters',{})): err('Неизвестный фильтр')
  if w.get('refresh',{}).get('interval',60) not in INTERVALS: err('Интервал запрещён серверной политикой')
  validate_metric(w.get('metric',{}),set(metrics or []))
 return ws

def validate_metric(m, available, depth=0):
 if depth>12: err('Слишком сложная формула')
 if not isinstance(m,dict): err('Показатель должен быть объектом')
 op=m.get('op')
 if op not in ('sum','avg','min','max','count','distinct','percent','difference','ratio','periodChange','weightedAvg','number','metric'): err('Агрегация не разрешена')
 if op=='number':
  if not isinstance(m.get('value'),(int,float)) or not math.isfinite(m['value']): err('Некорректная константа')
 elif op=='metric':
  if m.get('id') not in available: err('Показатель не найден или недоступен')
 elif op in ('difference','ratio','periodChange','percent'):
  validate_metric(m.get('left'),available,depth+1); validate_metric(m.get('right'),available,depth+1)
  a=m.get('leftUnit','объекты'); b=m.get('rightUnit','объекты')
  if op in ('difference','periodChange','percent') and a!=b: err('Несовместимые единицы: '+str(a)+' / '+str(b),'UNIT_MISMATCH')
 elif op=='weightedAvg':
  if not isinstance(m.get('valueField'),str) or not isinstance(m.get('weightField'),str): err('Поля значения и веса обязательны')
 else:
  if not isinstance(m.get('field'),str) or len(m['field'])>80: err('Поле показателя обязательно')
 if len(json.dumps(m,ensure_ascii=False))>12000: err('Определение показателя слишком большое')
 return m

def definition(p, existing=None, metrics=None):
 d=clone(existing) if existing else {'id':uid('db'),'name':'Новая панель','description':'','category':'персональный','scope':'personal','projectId':None,'department':'','visibility':'private','status':'Черновик','acl':{},'favorites':[],'widgets':[],'filters':{},'refresh':{'mode':'open','interval':60},'versions':[],'history':[],'publishedVersion':0,'definitionVersion':1}
 for k in ('name','description','category','scope','department','visibility'):
  if k in p: d[k]=p[k]
 if not isinstance(d['name'],str) or not d['name'].strip() or len(d['name'])>200: err('Название обязательно (до 200 символов)')
 if d['category'] not in CATEGORIES or d['scope'] not in SCOPES or d['visibility'] not in VISIBILITY: err('Неизвестная категория, область или видимость')
 # Проект панели сохраняется до проверки видимости: иначе проектная панель не создавалась
 # вовсе (projectId отбрасывался при visibility=project), а критерий «данные не раскрываются
 # сверх прав» для проектной области оставался непроверенным.
 if 'projectId' in p: d['projectId']=(p['projectId'] or None)
 if d['visibility']=='project' and not d.get('projectId'): err('Для проектной видимости нужен проект')
 if 'widgets' in p: d['widgets']=validate_widgets(p['widgets'],metrics)
 if 'filters' in p:
  if not isinstance(p['filters'],dict) or any(k not in FILTERS for k in p['filters']): err('Неизвестный глобальный фильтр')
  d['filters']=p['filters']
 if 'refresh' in p:
  r=p['refresh']
  if not isinstance(r,dict) or r.get('mode') not in ('manual','open','periodic','event') or r.get('interval',60) not in INTERVALS: err('Некорректные настройки обновления')
  d['refresh']=r
 if 'acl' in p:
  if not isinstance(p['acl'],dict) or any(k not in ('editors','viewers','publishers','users','groups','departments') for k in p['acl']): err('Неизвестная роль доступа')
  if any(not isinstance(v,list) or any(not isinstance(x,str) for x in v) for v in p['acl'].values()): err('Некорректный список доступа')
  d['acl']=p['acl']
 return d

def editable(db,cur,u,d):
 return u['role']=='admin' or d['owner']==u['id'] or u['id'] in d.get('acl',{}).get('editors',[])

def published_definition(d):
 """Неизменяемая опубликованная редакция. Черновик и его ACL не заменяют публикацию."""
 v=next((v for v in reversed(d.get('versions',[])) if v['version']==d.get('publishedVersion')),None)
 if not v: return None
 out=clone(d)
 for k in ('name','description','widgets','filters','refresh','acl','visibility','definitionVersion'): out[k]=clone(v[k])
 out.update(status='Опубликован',hasDraft=bool(d.get('hasDraft') or d.get('status')=='Черновик'),publishedAt=v['ts'])
 return out

def visible(db,cur,u,d):
 if editable(db,cur,u,d): return True
 # Просмотр общего архива разрешён, но данные опубликованной редакции не меняются.
 if d['status'] in ('Снят с публикации','Аннулирован') or not d.get('publishedVersion'): return False
 d=published_definition(d)
 if not d: return False
 a=d.get('acl',{}); ac=G['access_policy'](db,cur,u)
 if u['id'] in a.get('viewers',[])+a.get('editors',[])+a.get('publishers',[]): return True
 if d['visibility']=='system': return True
 if d['visibility']=='project': return G['project_visible'](db,cur,u,d.get('projectId'),ac)
 if d['visibility']=='department': return bool(u.get('department')) and u['department']==d.get('department')
 if d['visibility']=='group': return u['role'] in a.get('groups',[])
 if d['visibility']=='users': return u['id'] in a.get('users',[])
 return False

def get(db,cur,u,id_,edit=False):
 d=db.get_ent(cur,'dashboard',id_)
 if not d or not visible(db,cur,u,d): err('Панель не найдена или недоступна','NOT_FOUND',404)
 if edit:
  if not editable(db,cur,u,d): err('Нет права редактирования панели','FORBIDDEN',403)
  return d
 return d if editable(db,cur,u,d) else published_definition(d)

def save(db,cur,d): db.save_ent(cur,'dashboard',d)
def rows(db,cur,u,source,filters=None):
 if source not in SOURCES: err('Источник не разрешён')
 mod,kind,perm=SOURCES[source]
 G['guard'](db,cur,u,perm,'view')
 f=filters or {}
 if f.get('project') and not G['project_visible'](db,cur,u,f['project']): return []
 if source=='resources':
  data=[{'id':x['id'],'name':x['name'],'department':x.get('department'),'capacity':x.get('capacity',8),'status':'Активен'} for x in db.state(cur,u['id'],u)['users']]
 elif source=='services':
  data=[{'id':'postgres','name':'PostgreSQL','status':'Работает'},{'id':'server','name':'Сервер СУП-ИП','status':'Работает'},{'id':'notifications','name':'Планировщик','status':'Работает'}]
 elif source=='events':
  data=db.state(cur,u['id'],u)['events']
 elif source=='automation':
  data=G['rules_rows'](db,cur,u,f) if G.get('rules_rows') else []
 elif source=='search':
  data=G['search_rows'](db,cur,u,f) if G.get('search_rows') else []
 elif source=='analytics': data=[{'id':'completion','name':'Выполнение задач','value':100,'status':'Расчёт'}]
 else:
  data=db.all_ent(cur,kind) if kind!='task' or source not in ('directives',) else db.directives(cur)
  data=[x for x in data if G['object_visible'](db,cur,u,kind,x)]
  if source=='directives': data=[x for x in data if x.get('type')=='directive']
  if source=='kanban': data=[x for x in data if x.get('type')!='directive']
 out=[]
 today=G['dISO'](G['today']())
 for x in data:
  x=clone(x)
  if source in ('lateTasks','control'): x['late']=bool(x.get('end') and x['end']<today and x.get('status') not in ('Завершена','Отменена'))
  date=x.get('date') or x.get('end') or x.get('start') or ''
  per=f.get('period') or {}
  if isinstance(per,dict) and (per.get('from') or per.get('to')):
   if not date or (per.get('from') and date<per['from']) or (per.get('to') and date>per['to']): continue
  for key,field in [('project','projectId'),('assignee','assignee'),('status','status'),('priority','priority'),('department','department'),('manager','pm'),('category','cat'),('stage','parent')]:
   if f.get(key) and str(x.get(field,''))!=str(f[key]): break
  else: out.append(x)
 return out

def metric_value(m,data,metrics=None,period=None):
 metrics=metrics or {}; op=m.get('op')
 if op=='number': return float(m['value'])
 if op=='metric':
  d=metrics.get(m['id'])
  if not d: err('Показатель недоступен','NO_DATA')
  return metric_value(d['definition'],data,metrics,period)
 if op in ('difference','ratio','periodChange','percent'):
  a=metric_value(m['left'],data,metrics,period); b=metric_value(m['right'],data,metrics,period)
  if a is None or b is None: return None
  if op in ('ratio','percent','periodChange') and b==0: err('Деление на ноль','DIVISION_BY_ZERO')
  return a-b if op=='difference' else (a/b*100 if op=='percent' else a/b if op=='ratio' else (a-b)/b*100)
 field=m.get('field','id')
 vals=[x.get(field) for x in data if x.get(field) is not None]
 if op=='count': return len(data)
 if op=='distinct': return len(set(map(str,vals)))
 if not vals: return None
 if op=='weightedAvg':
  pairs=[(x.get(m.get('valueField','value')),x.get(m.get('weightField','weight'))) for x in data]
  pairs=[(a,b) for a,b in pairs if isinstance(a,(int,float)) and isinstance(b,(int,float))]
  den=sum(b for a,b in pairs)
  if not pairs or den==0: err('Нулевая сумма весов','DIVISION_BY_ZERO')
  return sum(a*b for a,b in pairs)/den
 nums=[x for x in vals if isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)]
 if len(nums)!=len(vals): err('Несовместимый тип данных','TYPE_MISMATCH')
 if not nums: return None
 v={'sum':sum,'avg':statistics.mean,'min':min,'max':max}[op](nums)
 if not math.isfinite(v): err('Переполнение показателя','OVERFLOW')
 return v

def metric_rows(db,cur,u):
 return [x for x in db.all_ent(cur,'metric') if x['owner']==u['id'] or x.get('public') or u['role']=='admin']
def preview(db,cur,u,d,filters=None,use_cache=False):
 if filters is not None and (not isinstance(filters,dict) or any(k not in FILTERS for k in filters)):
  err('Неизвестный фильтр панели')
 key=(u['id'],d['id'],d['revision'],json.dumps(G['access_policy'](db,cur,u),sort_keys=True,default=list),json.dumps(filters or {},sort_keys=True))
 if use_cache and key in CACHE and now()-CACHE[key]['ts']<max(30,d.get('refresh',{}).get('interval',60))*1000:
  out=clone(CACHE[key]); out['cache']='hit'; return out
 if d.get('projectId') and not G['project_visible'](db,cur,u,d['projectId']): err('Проект панели недоступен','FORBIDDEN',403)
 fs=dict(d.get('filters',{})); fs.update(filters or {}); widgets=[]; ts=now(); metrics={x['id']:x for x in metric_rows(db,cur,u)}
 for w in d['widgets']:
  if w.get('hidden'): continue
  t=now(); wf=dict(fs); wf.update(w.get('filters',{})); item={'id':w['id'],'title':w['title'],'type':w['type'],'definitionVersion':d['definitionVersion'],'status':'Данные получены','cache':'miss','ts':ts}
  try:
   data=rows(db,cur,u,w['source'],wf); item['rows']=[{k:x.get(k) for k in w.get('display',{}).get('columns',['id','name','status'])} for x in data[:w.get('display',{}).get('limit',50)]]
   item['count']=len(data); item['value']=metric_value(w.get('metric',{}),data,metrics)
   item['groups']={}
   for x in data:
    group=str(x.get(w.get('display',{}).get('groupBy','status'),'Без группы')); item['groups'][group]=item['groups'].get(group,0)+1
   if not data: item['status']='Нет данных'
  except G['RpcError'] as e:
   item.update(status='Нет доступа' if e.status==403 else 'Ошибка обработки',error=str(e),code=e.code,value=None,rows=[])
   item['event']='dashboard.widget.error'
  item['durationMs']=now()-t; widgets.append(item)
 out={'id':d['id'],'name':d['name'],'filters':fs,'widgets':widgets,'ts':ts,'version':d['definitionVersion'],'publishedVersion':d.get('publishedVersion',0),'cache':'miss'}
 CACHE[key]=clone(out)
 if len(CACHE)>100: CACHE.pop(next(iter(CACHE)))
 return out

def init(g):
 global G; G=g; reg=g['reg']
 g['dash_visible']=visible
 # Состав виджетов и их источники нужны M00 (персонализация панели): панель не может
 # предлагать виджет из модуля, к которому у роли нет доступа на просмотр.
 g['dash_sources']=SOURCES; g['dash_default_source']=DEFAULT_SOURCE
 g['dash_widget_types']=[t for t,_ in WIDGET_TYPES]
 # DEFAULT_SOURCE задан по категориям виджетов; для сверки с правами роли нужен ещё
 # и тип → категория, иначе источник большинства типов не определяется.
 g['dash_widget_cats']=dict(WIDGET_TYPES)
 # Любая предметная запись может изменить исходные данные/ACL. Аудит самого refresh
 # не сбрасывает кэш: иначе периодическое обновление никогда не попадало бы в него.
 dispatch=g['dispatch']; invalidate=g['DB'].invalidate_state_cache
 def dispatch_cached(db,user,action,payload):
  if action not in g['READ_ACTIONS'] and action!='dashboard.refresh': CACHE.clear()
  return dispatch(db,user,action,payload)
 def invalidate_cached(self):
  CACHE.clear(); return invalidate(self)
 g['dispatch']=dispatch_cached; g['DB'].invalidate_state_cache=invalidate_cached
 @reg('dashboard.catalog')
 def h(db,cur,u,p): G['guard'](db,cur,u,'builder','view'); return catalog(db,cur,u),None
 @reg('dashboard.create')
 @reg('dashboard.save')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','edit')
  d=get(db,cur,u,p['id'],True) if p.get('id') else definition(p); old=clone(d)
  if p.get('id'): d=definition(p,d,{x['id'] for x in metric_rows(db,cur,u)})
  if p.get('templateId'):
   i=int(p['templateId'].replace('tpl-',''))
   if not 0<=i<len(TEMPLATES): err('Шаблон не найден')
   d['widgets']=[widget(t) for t in TEMPLATES[i][2]]; d['definitionVersion']+=1
  if d['visibility']=='system' and u['role']!='admin': err('Общесистемная публикация доступна администратору','FORBIDDEN',403)
  if d['visibility']=='project' and not G['project_visible'](db,cur,u,d['projectId']): err('Проект недоступен','FORBIDDEN',403)
  if not p.get('id'): d.update(owner=u['id'],createdAt=now(),createdBy=u['id'],updatedAt=now())
  d['updatedAt']=now(); d['updatedBy']=u['id']; d['status']='Черновик'; d['hasDraft']=True
  d['history'].append({'ts':now(),'by':u['id'],'action':'draft.saved','before':len(old.get('widgets',[])),'after':len(d['widgets'])})
  save(db,cur,d); audit(db,cur,u,'Сохранён черновик панели',d,'dashboard.created' if not p.get('id') else 'dashboard.updated')
  return d,G['msg']('Черновик сохранён','Опубликованная версия не изменена')
 @reg('dashboard.get')
 @reg('dashboard.preview')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','view'); d=get(db,cur,u,p['id'],p.get('draft',False))
  return preview(db,cur,u,d,p.get('filters')) if p.get('preview') or 'filters' in p else d,None
 @reg('dashboard.copy')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','edit'); d=get(db,cur,u,p['id']); n=clone(d)
  n.update(id=uid('db'),name=d['name']+' — копия',owner=u['id'],status='Черновик',versions=[],history=[],publishedVersion=0,createdAt=now(),acl={},favorites=[])
  save(db,cur,n); audit(db,cur,u,'Панель скопирована',n,'dashboard.created'); return n,None
 @reg('dashboard.widget')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','edit'); d=get(db,cur,u,p['id'],True); ws=d['widgets']; op=p.get('op','add')
  if op=='add': w=widget(p.get('type','number'),p.get('title')); w.update({k:v for k,v in p.items() if k in w and k!='id'}); validate_widgets(ws+[w],{x['id'] for x in metric_rows(db,cur,u)}); ws.append(w)
  else:
   i=next((i for i,w in enumerate(ws) if w['id']==p.get('widgetId')),None)
   if i is None: err('Виджет не найден','NOT_FOUND',404)
   if op=='remove': ws.pop(i)
   elif op=='copy': w=clone(ws[i]); w['id']=uid('w'); ws.append(w)
   elif op=='update': ws[i].update({k:v for k,v in p.items() if k in ws[i] and k!='id'}); validate_widgets(ws,{x['id'] for x in metric_rows(db,cur,u)})
   elif op=='move':
    w=ws.pop(i); ws.insert(max(0,min(len(ws),int(p.get('index',0)))),w)
   else: err('Неизвестная операция виджета')
  d['updatedAt']=now(); d['definitionVersion']+=1; d['hasDraft']=True; save(db,cur,d); audit(db,cur,u,'Изменён виджет',d,'dashboard.widget.'+{'add':'added','update':'updated','remove':'removed'}.get(op,'updated')); return d,None
 @reg('dashboard.publish')
 @reg('dashboard.unpublish')
 @reg('dashboard.archive')
 @reg('dashboard.cancel')
 def h(db,cur,u,p):
  action=p['_action']; d=get(db,cur,u,p['id'],True)
  publish=action=='dashboard.publish'
  if publish:
   G['guard'](db,cur,u,'builder','approve')
   if u['role'] not in ('admin','head') and u['id'] not in d.get('acl',{}).get('publishers',[]): err('Нет права публикации','FORBIDDEN',403)
   if not d['widgets']: err('Нельзя опубликовать пустую панель')
   for w in d['widgets']:
    mod,kind,perm=SOURCES[w['source']]
    G['guard'](db,cur,u,perm,'view')
   validate_widgets(d['widgets'],{x['id'] for x in metric_rows(db,cur,u)})
   for w in d['widgets']:
    if not w.get('hidden'): preview(db,cur,u,d)
   n=d.get('publishedVersion',0)+1
   snap={k:clone(d[k]) for k in ('name','description','widgets','filters','refresh','acl','visibility','definitionVersion')}
   snap.update(version=n,author=u['id'],ts=now(),note=p.get('note',''),reason=p.get('reason',''),status='Опубликован')
   d['versions'].append(snap); d['publishedVersion']=n; d['status']='Опубликован'; d['hasDraft']=False; d['publishedAt']=now(); ev='dashboard.published'
  else:
   d['status']={'dashboard.unpublish':'Снят с публикации','dashboard.archive':'Архивный','dashboard.cancel':'Аннулирован'}[action]; ev={'dashboard.unpublish':'dashboard.unpublished','dashboard.archive':'dashboard.archived','dashboard.cancel':'dashboard.archived'}[action]
  d['history'].append({'ts':now(),'by':u['id'],'action':d['status'],'version':d.get('publishedVersion')}); save(db,cur,d); audit(db,cur,u,'Изменён статус публикации',d,ev); return d,None
 @reg('dashboard.review')
 def h(db,cur,u,p):
  d=get(db,cur,u,p['id'],True)
  if p.get('status') not in ('Черновик','На проверке','Утверждён','Отклонён','Опубликован','Аннулирован'): err('Неизвестный статус согласования')
  if p['status'] in ('Утверждён','Отклонён') and not editable(db,cur,u,d): err('Решение по панели принимает редактор или владелец','FORBIDDEN',403)
  if p['status']=='Опубликован': return call('dashboard.publish',db,cur,u,dict(p,note=p.get('comment','')))
  d['status']=p['status']; d['hasDraft']=p['status']!='Опубликован'; d['reviewComment']=str(p.get('comment',''))[:2000]; d['reviewedBy']=u['id']; d['reviewedAt']=now(); save(db,cur,d)
  audit(db,cur,u,'Изменён статус согласования панели',d,'dashboard.reviewed'); return d,None
 @reg('dashboard.access')
 def h(db,cur,u,p):
  d=get(db,cur,u,p['id'],True); vis=p.get('visibility',d['visibility'])
  if vis=='system' and u['role']!='admin': err('Общесистемная видимость доступна администратору','FORBIDDEN',403)
  if not editable(db,cur,u,d) or u['id'] not in d.get('acl',{}).get('publishers',[]) and u['id']!=d['owner'] and u['role']!='admin': err('Изменение доступа требует права публикации','FORBIDDEN',403)
  d=definition({'acl':p.get('acl',d['acl']),'visibility':vis},d); d['hasDraft']=True; save(db,cur,d); audit(db,cur,u,'Изменён доступ к черновику панели',d,'dashboard.access.changed'); return d,None
 @reg('dashboard.favorite')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','view'); d=get(db,cur,u,p['id']); f=set(d.get('favorites',[])); f.symmetric_difference_update([u['id']]); d['favorites']=list(f); save(db,cur,d); return d,None
 @reg('dashboard.delete')
 def h(db,cur,u,p):
  d=get(db,cur,u,p['id'],True)
  if d['status']=='Опубликован' and d['visibility']!='private' and (u['id']!=d['owner'] and u['role']!='admin' or not p.get('confirm')): err('Нужно подтверждение владельца; сначала снимите общую панель с публикации','NEED_CONFIRM',409)
  db.del_ent(cur,'dashboard',d['id']); audit(db,cur,u,'Панель удалена',d,'dashboard.archived'); return True,None
 @reg('dashboard.versions')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','view'); d=get(db,cur,u,p['id']); return d['versions'],None
 @reg('dashboard.restore')
 def h(db,cur,u,p):
  d=get(db,cur,u,p['id'],True); v=next((x for x in d['versions'] if x['version']==p.get('version')),None)
  if not v: err('Версия не найдена','NOT_FOUND',404)
  for k in ('name','description','widgets','filters','refresh','acl','visibility'): d[k]=clone(v[k])
  d['status']='Черновик'; d['hasDraft']=bool(d.get('publishedVersion')); d['definitionVersion']+=1; d['updatedAt']=now(); save(db,cur,d); audit(db,cur,u,'Версия восстановлена как новый черновик',d,'dashboard.version.created'); return d,None
 @reg('dashboard.refresh')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','view'); d=get(db,cur,u,p['id']); r=preview(db,cur,u,d,p.get('filters'),True); audit(db,cur,u,'Данные панели обновлены',d,'dashboard.data.refreshed'); return r,None
 @reg('dashboard.diagnostics')
 def h(db,cur,u,p):
  d=get(db,cur,u,p['id'],True); r=preview(db,cur,u,d); return r['widgets'],None
 @reg('dashboard.export')
 def h(db,cur,u,p):
  d=get(db,cur,u,p['id']); G['guard'](db,cur,u,'builder','export');
  selected=p.get('widgetIds'); export_d=clone(d)
  if selected is not None:
   if not isinstance(selected,list) or any(not isinstance(x,str) for x in selected): err('Выбранные виджеты: список ID')
   export_d['widgets']=[w for w in d['widgets'] if w['id'] in selected]
  r=preview(db,cur,u,export_d,p.get('filters'))
  fmt=p.get('format','html'); opts=p.get('options',{})
  if not isinstance(opts,dict) or any(k not in ('logo','author','date','publishedVersion','showFilters','showRows') for k in opts): err('Неизвестный параметр экспорта')
  if fmt not in ('html','pdf','csv','xlsx'): err('Формат: html/pdf/csv/xlsx; PNG формируется браузером')
  table=[{'type':'title','title':d['name'],'text':d['description']}]
  for w in r['widgets']:
   table.append({'type':'text','title':w['title'],'text':('Нет данных' if w['value'] is None else str(w['value']))+' · '+w['status']})
  # Generic tabular export keeps the exact ACL-filtered widget rows.
  headers=['Виджет','Показатель','Состояние']+(['Данные'] if opts.get('showRows',True) else []); body=[[w['title'],w['value'],w['status']]+([json.dumps(w.get('rows',[]),ensure_ascii=False)] if opts.get('showRows',True) else []) for w in r['widgets']]
  if fmt in ('csv','xlsx'): data=G['docgen'].render(G['docgen'].Document(d['name']).table(headers,body),fmt)
  else: data=G['docgen'].render(G['docgen'].Document(d['name'],subtitle=('СУП-ИП · ' if opts.get('logo') else '')+(p.get('author','')+' · ' if opts.get('author') else '')+(str(now())+' · ' if opts.get('date') else '')+('версия '+str(d.get('publishedVersion',0))+' · ' if opts.get('publishedVersion') else '')+(('Фильтры: '+json.dumps(r['filters'],ensure_ascii=False)) if opts.get('showFilters',True) else '')).table(headers,body),fmt)
  db.audit(cur,'INTEGRATION','info',u['id'],'builder','Экспорт панели','Дашборд',d['id'],{'format':fmt,'filters':r['filters'],'widgetIds':selected,'publishedVersion':d.get('publishedVersion')}); return {'name':d['name']+'.'+fmt,'base64':G['base64'].b64encode(data).decode()},None
 @reg('metric.catalog')
 def h(db,cur,u,p): G['guard'](db,cur,u,'builder','view'); return catalog(db,cur,u),None
 @reg('metric.list')
 def h(db,cur,u,p): G['guard'](db,cur,u,'builder','view'); return metric_rows(db,cur,u),None
 @reg('metric.save')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','edit'); available={x['id'] for x in metric_rows(db,cur,u)}
  validate_metric(p['definition'],available)
  def visit(m,stack):
   if m.get('op')=='metric':
    if m['id'] in stack: err('Циклическая зависимость показателей','METRIC_CYCLE')
    target=next(x for x in metric_rows(db,cur,u) if x['id']==m['id']); visit(target['definition'],stack|{m['id']})
   for k in ('left','right','valueMetric','weightMetric'):
    if isinstance(m.get(k),dict): visit(m[k],stack)
  visit(p['definition'],{p.get('id')} if p.get('id') else set())
  d=db.get_ent(cur,'metric',p.get('id')) if p.get('id') else None
  if d and d['owner']!=u['id'] and u['role']!='admin': err('Чужой показатель нельзя изменить','FORBIDDEN',403)
  if not d: d={'id':uid('met'),'owner':u['id'],'createdAt':now(),'version':0,'history':[]}
  d.update(name=p['name'],description=p.get('description',''),definition=p['definition'],source=p.get('source','tasks'),unit=p.get('unit','объекты'),version=d['version']+1,updatedAt=now(),public=bool(p.get('public')) and u['role']=='admin')
  if d['source'] not in SOURCES: err('Источник не разрешён')
  db.save_ent(cur,'metric',d); return d,None
 @reg('metric.evaluate')
 def h(db,cur,u,p):
  G['guard'](db,cur,u,'builder','view'); ms={x['id']:x for x in metric_rows(db,cur,u)}; m=p.get('definition') or (ms.get(p.get('id')) or {}).get('definition')
  if not m: err('Показатель не найден','NOT_FOUND',404)
  validate_metric(m,set(ms)); data=rows(db,cur,u,p.get('source','tasks'),p.get('filters')); return {'value':metric_value(m,data,ms),'count':len(data),'missing':sum(x.get(p.get('field','id')) is None for x in data)},None
 @reg('metric.delete')
 def h(db,cur,u,p):
  d=db.get_ent(cur,'metric',p['id'])
  if not d or d['owner']!=u['id'] and u['role']!='admin': err('Показатель недоступен','FORBIDDEN',403)
  for dashboard in db.all_ent(cur,'dashboard'):
   if p['id'] in json.dumps(dashboard['widgets']): err('Показатель используется панелью','DEPENDENCY',409)
  db.del_ent(cur,'metric',d['id']); return True,None
