/* СУП-ИП · M17: настраиваемые и публикуемые дашборды. */
(function(){
'use strict';
const X=App._m17=App._m17||{selected:null,cache:{},loading:{},timers:{}};
const list=key=>((DB&&DB.ext)||{})[key]||[];
const dashboards=()=>list('dashboards');
const templates=()=>list('dashboardTemplates');
const escp=v=>esc(v==null?'':v);
const find=id=>dashboards().find(x=>x.id===id);
const owner=d=>!!d&&(d.ownerId===App.user.id||['admin','head'].includes(App.user.role));
const editable=d=>owner(d)&&can('builder','edit');
const empty=text=>'<div class="small mut" style="padding:12px">'+escp(text)+'</div>';
const card=(id,title,desc,actions,body)=>'<section class="card mb14" id="'+id+'"><div class="ch">'+ic('layers')+escp(title)+'<span class="r">'+(actions||'')+'</span></div><div class="cb">'+(desc?'<div class="small mut mb8">'+escp(desc)+'</div>':'')+(body||'')+'</div></section>';
const checked=name=>[...document.querySelectorAll('input[name="'+name+'"]:checked')].map(x=>x.value);
Object.assign(NOTIF_ICON,{'dashboard.shared':'layout'});
async function read(action,payload){
 const response=await fetch('/api/rpc',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,payload:payload||{}})});
 const j=await response.json();if(j.state){DB=j.state;App.user=DB.users.find(u=>u.id===DB.me)||App.user;}
 if(!j.ok){const e=j.error||{};App.lastRpcError=e;const error=new Error(e.message||'Операция отклонена');error.code=e.code;throw error;}
 return j.result;
}
function signature(d){return d?d.id+':'+d.revision+':'+DB.rev:'';}
function widgetTitle(w){const base=WIDGETS[w.key];return w.title||(base&&base.t)||(w.kind==='metric'?'Пользовательский показатель':w.key);}
function renderWidget(w){
 const style='min-width:0;grid-column:'+(w.size==='l'?'1/-1':'auto');
 let body;
 if(w.status==='error')body='<div class="help-note" style="background:var(--err-bg);border-color:#fecaca;color:#991b1b">'+ic('alert')+'<div><b>Виджет недоступен</b><br>'+escp(w.error)+'<br><span class="small">'+escp(w.code)+'</span></div></div>';
 else if(w.kind==='metric')body='<div class="kpi tone-acc" data-m17-metric="'+escp(w.uid)+'"><span class="ki">'+ic('chart')+'</span><span class="kv">'+escp(w.value==null?'—':fmtN(w.value))+'</span><span class="kl">'+escp(widgetTitle(w))+'</span><span class="ks">'+escp(w.count)+' записей · '+escp(w.source||'')+' · '+escp(w.aggregation||'')+'</span></div>';
 else{try{body=WIDGETS[w.key]?WIDGETS[w.key].render():empty('Встроенный виджет не найден');}catch(e){body='<div class="help-note">'+ic('alert')+'<div>Ошибка рендера: '+escp(e.message)+'</div></div>';}}
 return '<div data-m17-widget="'+escp(w.uid)+'" style="'+style+'"><div class="flex mb8"><b>'+escp(widgetTitle(w))+'</b><span class="spacer"></span><span class="chip">'+escp(w.kind==='metric'?'показатель':'M00')+'</span></div>'+body+'</div>';
}
function previewHTML(d){
 const l=d.layout||{columns:3,gap:12,rowHeight:180};
 const head='<div class="flexw mb14"><span class="chip">'+escp(d.status)+'</span><span class="chip">редакция '+escp(d.revision)+'</span><span class="chip">данные rev. '+escp(d.rev)+'</span><span class="chip">обновление: '+escp(d.refreshSec||'выкл.')+(d.refreshSec?' с':'')+'</span><span class="spacer"></span><span class="small mut">'+fmtDT(d.generatedAt)+'</span></div>';
 const grid=d.widgets.length?'<div class="m17-grid" id="m17-grid-'+escp(d.id)+'" style="display:grid;grid-template-columns:repeat('+l.columns+',minmax(0,1fr));gap:'+l.gap+'px;grid-auto-rows:minmax('+l.rowHeight+'px,auto);align-items:start">'+d.widgets.map(renderWidget).join('')+'</div>':empty('В панели нет виджетов. Владелец может добавить их через редактор.');
 return head+(d.description?'<p class="small mut">'+escp(d.description)+'</p>':'')+grid+(d.errors?'<div class="help-note mt14" style="background:var(--err-bg);color:#991b1b">'+ic('alert')+'<div>Ошибок виджетов: '+d.errors+'. Откройте диагностику.</div></div>':'');
}
function schedule(d){
 clearTimeout(X.timers[d.id]);if(!d.refreshSec)return;
 X.timers[d.id]=setTimeout(()=>{if(document.querySelector('[data-m17-preview="'+d.id+'"]'))load(d.id,true);},d.refreshSec*1000);
}
async function load(id,force){
 const d=find(id);if(!d)return;const sig=signature(d)+(force?':force':'');
 if(X.loading[id]===sig)return;X.loading[id]=sig;
 try{const data=await read('dashboard.preview',{id});X.cache[id]={signature:signature(d),data};delete X.loading[id];
  document.querySelectorAll('[data-m17-preview="'+id+'"]').forEach(el=>{el.innerHTML=previewHTML(data);});schedule(data);
 }catch(e){delete X.loading[id];document.querySelectorAll('[data-m17-preview="'+id+'"]').forEach(el=>{el.innerHTML='<div class="help-note" style="background:var(--err-bg);color:#991b1b">'+ic('alert')+'<div>'+escp(e.message)+'<br><button class="btn sm mt8" onclick="App.m17Refresh(\''+id+'\')">Повторить</button></div></div>';});}
}
function lazy(id,elementId){
 const d=find(id);if(!d)return empty('Панель недоступна или была снята с публикации.');
 const sig=signature(d),cached=X.cache[id];
 if(cached&&cached.signature===sig){schedule(cached.data);return '<div id="'+elementId+'" data-m17-preview="'+escp(id)+'">'+previewHTML(cached.data)+'</div>';}
 if(!X.loading[id])setTimeout(()=>load(id,false),0);
 return '<div id="'+elementId+'" data-m17-preview="'+escp(id)+'">'+empty('Загрузка предварительного просмотра и серверных показателей…')+'</div>';
}
function editorHTML(d){
 const widgets=((d||{}).payload||{}).widgets||[];
 return '<div class="m17-editor" id="m17-editor"><div class="flexw mb8"><b>Редактор компоновки</b><span class="chip">'+escp((((d||{}).payload||{}).layout||{}).columns||3)+' кол.</span><span class="spacer"></span>'+(editable(d)?'<button class="btn sm" onclick="App.m17WidgetModal()">'+ic('plus')+' Виджет</button>':'<span class="small mut">только просмотр</span>')+'</div>'+
 (widgets.length?widgets.map((w,i)=>'<div class="scenario" style="cursor:default" data-m17-editor-widget="'+escp(w.uid)+'"><span class="sn">'+escp(i+1)+'</span><div style="flex:1"><b>'+escp(widgetTitle(w))+'</b><p>'+escp(w.key)+' · '+escp(w.size)+(w.definition?' · '+escp(w.definition.source)+' / '+escp(w.definition.aggregation||'count')+' · фильтров: '+((w.definition.filters||[]).length):'')+'</p></div>'+(editable(d)?'<button class="btn sm" '+(i===0?'disabled':'')+' onclick="App.m17Move('+i+',-1)">'+ic('up')+'</button><button class="btn sm" '+(i===widgets.length-1?'disabled':'')+' onclick="App.m17Move('+i+',1)">'+ic('down')+'</button><button class="btn sm" onclick="App.m17WidgetModal(\''+w.uid+'\')">'+ic('edit')+'</button><button class="btn sm danger" onclick="App.m17Remove('+i+')">'+ic('trash')+'</button>':'')+'</div>').join(''):empty('Добавьте встроенный виджет или серверный показатель.'))+'</div>';
}
function catalog(){
 const rows=dashboards();if(!rows.some(x=>x.id===X.selected))X.selected=(rows[0]||{}).id||null;
 const d=find(X.selected),canEdit=can('builder','edit');
 const actions=(canEdit?'<button class="btn sm" onclick="App.m17Templates()">'+ic('layers')+' Шаблоны</button> <button class="btn sm pri" onclick="App.m17Settings()">'+ic('plus')+' Дашборд</button>':'');
 const select='<div class="filters" id="m17-catalog">'+sel('m17-select',rows.map(x=>[x.id,x.title+' · '+x.status]),X.selected,'onchange="App.m17Select(this.value)"')+'<span class="chip">панелей: '+rows.length+'</span></div>';
 if(!d)return card('m17-root','Дашборды M17','Каталог, конструктор, публикация, версии и диагностика.',actions,select+empty('Создайте первую приватную панель или примените общий шаблон.'));
 const own=owner(d),edit=editable(d);
 const toolbar='<div class="flexw mb14" id="m17-toolbar"><button class="btn sm" onclick="App.m17Refresh(\''+d.id+'\')">'+ic('refresh')+' Обновить</button><button class="btn sm" onclick="App.m17Export(\''+d.id+'\')">'+ic('download')+' HTML</button><button class="btn sm" onclick="App.m17Print(\''+d.id+'\')">'+ic('report')+' Печать</button><button class="btn sm" onclick="App.m17Diagnostics(\''+d.id+'\')">'+ic('alert')+' Диагностика</button><button class="btn sm" onclick="App.m17Activate(\''+d.id+'\')">'+ic('check')+' На M00</button>'+(own?'<button class="btn sm" onclick="App.m17Versions(\''+d.id+'\')">'+ic('history')+' Версии</button><button class="btn sm" onclick="App.m17TemplateSave(\''+d.id+'\')">'+ic('save')+' В шаблон</button>':'')+(edit?'<button class="btn sm" onclick="App.m17Settings(\''+d.id+'\')">'+ic('settings')+' Настройки</button><button class="btn sm" onclick="App.m17Access(\''+d.id+'\')">'+ic('users')+' Доступ</button><button class="btn sm pri" onclick="App.m17Publish(\''+d.id+'\')">'+ic('send')+' '+(d.status==='Опубликован'?'Снять публикацию':'Опубликовать')+'</button><button class="btn sm danger" onclick="App.m17Delete(\''+d.id+'\')">'+ic('trash')+'</button>':'')+'</div>';
 const source='<div class="help-note mb14" id="m17-source">'+ic('db')+'<div><b>Источники и фильтры виджетов</b><br>Показатели используют allowlist-источники M00; значение вычисляется отдельно по правам каждого пользователя. <button class="btn sm" onclick="App.extMetricModal()">Конструктор показателя</button> <button class="btn sm" onclick="App.extFilterModal()">Сохранённый фильтр</button></div></div>';
 return card('m17-root','Дашборды M17','DASH-01…17: каталог → редактор → preview → публикация → персональная активация.',actions,select+toolbar+source+editorHTML(d)+'<div class="mt14" id="m17-preview">'+lazy(d.id,'m17-preview-data')+'</div>');
}
function activePanel(){
 const layout=list('dashboardLayouts')[0],id=layout&&layout.payload.activeDashboardId;if(!id)return '';
 const d=find(id);
 const body=d?lazy(id,'m17-active-data'):empty('Активная панель была удалена или снята с публикации.');
 return card('m17-active','Активная дашборд-панель M17','Персональный выбор M00; исходные виджеты ниже сохранены.','<button class="btn sm" onclick="nav(\'builder\')">Настроить</button> <button class="btn sm" onclick="App.m17Activate(\'\')">Скрыть</button>',body);
}
App.m17Select=function(id){X.selected=id;renderView();};
App.m17Refresh=function(id){delete X.cache[id];load(id,true);};
App.m17Activate=function(id){rpc('dashboard.activate',{id:id||null});};
App.m17Settings=function(id){
 const d=find(id),p=(d&&d.payload)||{};if(id&&!editable(d))return;
 const l=p.layout||{columns:3,gap:12,rowHeight:180};
 openModal(mh(id?'Настройки и компоновка M17':'Новый дашборд M17','layout')+'<div class="mb form">'+field('Название',inp('m17-title',d?d.title:'Новая панель'),true)+field('Описание',ta('m17-description',p.description||'',3))+'<div class="row3">'+field('Колонки',sel('m17-columns',[[1,'1'],[2,'2'],[3,'3'],[4,'4']],l.columns))+field('Отступ, px',inp('m17-gap',l.gap,'number','min="0" max="40"'))+field('Высота строки, px',inp('m17-height',l.rowHeight,'number','min="100" max="600"'))+'</div>'+field('Автообновление',sel('m17-refresh',[[0,'Выключено'],[5,'5 секунд'],[12,'12 секунд'],[30,'30 секунд'],[60,'1 минута'],[300,'5 минут']],p.refreshSec==null?12:p.refreshSec))+'<div class="help-note">'+ic('shield')+'<div>Новая панель — приватный черновик. Доступ предоставляется отдельно после preview и публикации.</div></div></div><div class="mf"><button class="btn" onclick="App.closeModal()">Отмена</button><button class="btn pri" onclick="App.m17SettingsSave(\''+(id||'')+'\')">Сохранить</button></div>',{wide:true});
};
App.m17SettingsSave=function(id){
 if(!requireFields(['m17-title']))return;
 const data={title:val('m17-title'),description:val('m17-description'),layout:{columns:+val('m17-columns'),gap:+val('m17-gap'),rowHeight:+val('m17-height')},refreshSec:+val('m17-refresh')};
 if(id){const d=find(id);data.id=id;data.expectedRevision=d.revision;rpc('dashboard.update',data).then(r=>{if(r){App.closeModal(true);delete X.cache[id];renderView();}});}
 else rpc('dashboard.create',data).then(r=>{if(r){X.selected=r.id;App.closeModal(true);renderView();}});
};
App.m17WidgetModal=function(uid){
 const d=find(X.selected);if(!editable(d))return;
 const widgets=d.payload.widgets||[],old=widgets.find(x=>x.uid===uid),metricOptions=list('metrics').filter(m=>m.status!=='Архив').map(m=>['metric:'+m.id,'Показатель · '+m.title]);
 const keys=[...metricOptions,...Object.keys(WIDGETS).filter(k=>!k.startsWith('metric:')).map(k=>[k,WIDGETS[k].t])];
 openModal(mh(old?'Настройка виджета M17':'Каталог виджетов M17','chart')+'<div class="mb form">'+field('Тип / источник',sel('m17-widget-key',keys,old?old.key:(keys[0]||[])[0]),true)+field('Название (необязательно)',inp('m17-widget-title',old?old.title:''))+field('Размер',sel('m17-widget-size',[['s','Компактный'],['m','Обычный'],['l','На всю ширину']],old?old.size:'m'))+'<div class="help-note" id="m17-widget-source">'+ic('info')+'<div>Для показателя сохраняется проверенное определение источника, агрегации и фильтров. Его можно изменить кнопкой «Конструктор показателя» на основном экране; после изменения обновите виджет.</div></div></div><div class="mf"><button class="btn" onclick="App.closeModal()">Отмена</button><button class="btn pri" onclick="App.m17WidgetSave(\''+(uid||'')+'\')">Сохранить виджет</button></div>');
};
App.m17WidgetSave=function(uid){
 const d=find(X.selected);if(!d)return;const widgets=(d.payload.widgets||[]).map(x=>Object.assign({},x));
 const key=val('m17-widget-key'),existing=widgets.find(x=>x.uid===uid);
 const item={uid:uid||undefined,key,title:val('m17-widget-title'),size:val('m17-widget-size')};
 if(existing&&existing.key===key&&existing.definition)item.definition=existing.definition;
 if(uid){const i=widgets.findIndex(x=>x.uid===uid);if(i<0)return;widgets[i]=Object.assign({},existing,item);}else widgets.push(item);
 rpc('dashboard.update',{id:d.id,expectedRevision:d.revision,widgets}).then(r=>{if(r){App.closeModal(true);delete X.cache[d.id];renderView();}});
};
App.m17SaveWidgets=function(widgets){const d=find(X.selected);if(!d)return;rpc('dashboard.update',{id:d.id,expectedRevision:d.revision,widgets}).then(r=>{if(r){delete X.cache[d.id];renderView();}});};
App.m17Move=function(i,direction){const d=find(X.selected);if(!d)return;const widgets=(d.payload.widgets||[]).slice(),j=i+direction;if(j<0||j>=widgets.length)return;[widgets[i],widgets[j]]=[widgets[j],widgets[i]];App.m17SaveWidgets(widgets);};
App.m17Remove=function(i){const d=find(X.selected);if(!d)return;const widgets=(d.payload.widgets||[]).slice();widgets.splice(i,1);App.m17SaveWidgets(widgets);};
App.m17Publish=function(id){const d=find(id);if(!editable(d))return;if(d.status==='Опубликован'){if(confirm('Снять панель с публикации?'))rpc('dashboard.unpublish',{id,expectedRevision:d.revision}).then(r=>{if(r){delete X.cache[id];renderView();}});return;}rpc('dashboard.publish',{id,expectedRevision:d.revision}).then(r=>{if(r){delete X.cache[id];renderView();}});};
App.m17Delete=function(id){if(confirm('Удалить дашборд? Активные ссылки M00 будут очищены; шаблоны сохранятся.'))rpc('dashboard.delete',{id}).then(r=>{if(r){X.selected=null;delete X.cache[id];}});};
App.m17Access=function(id){
 const d=find(id);if(!editable(d))return;const a=d.payload.access||{mode:'private',userIds:[],roles:[]};
 openModal(mh('Публикация и управление доступом M17','users')+'<div class="mb form">'+field('Режим',sel('m17-access-mode',[['private','Только владелец'],['users','Выбранные пользователи'],['roles','Выбранные роли'],['all','Все с правом builder.view']],a.mode,'onchange="App.m17AccessFields()"'))+'<div id="m17-access-users">'+field('Пользователи','<div class="flexw">'+DB.users.map(u=>'<label class="checkline"><input type="checkbox" name="m17-user" value="'+escp(u.id)+'" '+((a.userIds||[]).includes(u.id)?'checked':'')+'> '+escp(u.name)+'</label>').join('')+'</div>')+'</div><div id="m17-access-roles">'+field('Роли','<div class="flexw">'+Object.entries(DB.roles||{}).map(([k,r])=>'<label class="checkline"><input type="checkbox" name="m17-role" value="'+escp(k)+'" '+((a.roles||[]).includes(k)?'checked':'')+'> '+escp(r.name||k)+'</label>').join('')+'</div>')+'</div><div class="help-note">'+ic('shield')+'<div>Доступ к панели не выдаёт право builder.view и не открывает чужие проекты. Показатели пересчитываются отдельно для получателя.</div></div></div><div class="mf"><button class="btn" onclick="App.closeModal()">Отмена</button><button class="btn pri" onclick="App.m17AccessSave(\''+id+'\')">Сохранить доступ</button></div>');App.m17AccessFields();
};
App.m17AccessFields=function(){const mode=val('m17-access-mode'),users=$('#m17-access-users'),roles=$('#m17-access-roles');if(users)users.style.display=mode==='users'?'block':'none';if(roles)roles.style.display=mode==='roles'?'block':'none';};
App.m17AccessSave=function(id){const d=find(id),mode=val('m17-access-mode');rpc('dashboard.access',{id,expectedRevision:d.revision,access:{mode,userIds:checked('m17-user'),roles:checked('m17-role')}}).then(r=>{if(r){App.closeModal(true);delete X.cache[id];renderView();}});};
App.m17TemplateSave=function(id){openModal(mh('Сохранить как общий шаблон M17','save')+'<div class="mb form">'+field('Название шаблона',inp('m17-template-title','Шаблон: '+find(id).title),true)+'</div><div class="mf"><button class="btn" onclick="App.closeModal()">Отмена</button><button class="btn pri" onclick="App.m17TemplateSaveGo(\''+id+'\')">Опубликовать шаблон</button></div>');};
App.m17TemplateSaveGo=function(id){if(!requireFields(['m17-template-title']))return;rpc('dashboard.template.save',{id,title:val('m17-template-title')}).then(r=>{if(r)App.closeModal(true);});};
App.m17Templates=function(){
 const rows=templates();openModal(mh('Каталог шаблонов M17','layers')+'<div class="mb">'+(rows.length?rows.map(t=>'<div class="scenario" style="cursor:default"><span class="sn">'+ic('layout')+'</span><div style="flex:1"><b>'+escp(t.title)+'</b><p>виджетов: '+(((t.payload.dashboard||{}).widgets||[]).length)+'</p></div><button class="btn sm pri" onclick="App.m17TemplateApply(\''+t.id+'\')">Применить</button>'+(owner(t)?' <button class="btn sm danger" onclick="App.m17TemplateDelete(\''+t.id+'\')">'+ic('trash')+'</button>':'')+'</div>').join(''):empty('Общих шаблонов пока нет. Сохраните свою панель как шаблон.'))+'</div><div class="mf"><button class="btn" onclick="App.closeModal()">Закрыть</button></div>');
};
App.m17TemplateApply=function(id){const t=templates().find(x=>x.id===id),title=((t.payload.dashboard||{}).title||t.title)+' · копия';App.closeModal(true);rpc('dashboard.template.apply',{templateId:id,title}).then(r=>{if(r){X.selected=r.id;renderView();}});};
App.m17TemplateDelete=function(id){if(confirm('Удалить общий шаблон?'))rpc('dashboard.template.delete',{id}).then(r=>{if(r){App.closeModal(true);App.m17Templates();}});};
App.m17Versions=function(id){
 openModal(mh('Версии дашборда M17','history')+'<div class="mb" id="m17-versions">'+empty('Загрузка истории…')+'</div><div class="mf"><button class="btn" onclick="App.closeModal()">Закрыть</button></div>',{wide:true});
 read('dashboard.versions',{id}).then(r=>{const el=$('#m17-versions');if(!el)return;el.innerHTML=r.versions.length?r.versions.map(v=>'<div class="scenario" style="cursor:default"><span class="sn">v'+v.v+'</span><div style="flex:1"><b>'+escp(v.note||'Редакция')+'</b><p>'+fmtDT(v.ts)+' · '+escp((U(v.by)||{}).name||v.by)+'</p></div><button class="btn sm" onclick="App.m17Restore(\''+id+'\','+v.v+')">Восстановить</button></div>').join(''):empty('История появится после первого изменения.');}).catch(e=>{const el=$('#m17-versions');if(el)el.innerHTML=empty(e.message);});
};
App.m17Restore=function(id,version){const d=find(id);if(confirm('Восстановить v'+version+' как приватный черновик? Текущая редакция будет сохранена в истории.'))rpc('dashboard.restore',{id,version,expectedRevision:d.revision}).then(r=>{if(r){App.closeModal(true);delete X.cache[id];renderView();}});};
App.m17Diagnostics=function(id){
 openModal(mh('Диагностика виджетов M17','alert')+'<div class="mb" id="m17-diagnostics">'+empty('Проверка источников и прав…')+'</div><div class="mf"><button class="btn" onclick="App.closeModal()">Закрыть</button></div>',{wide:true});
 read('dashboard.diagnostics',{id}).then(r=>{const el=$('#m17-diagnostics');if(!el)return;el.innerHTML='<div class="grid g3 mb14">'+kpiHTML(r.widgets.length,'Виджетов','проверено сервером','layers','acc','')+kpiHTML(r.errors,'Ошибок',r.healthy?'панель готова':'требуется внимание','alert',r.errors?'err':'ok','')+kpiHTML(fmtDT(r.generatedAt),'Проверено','данные rev. '+r.rev,'refresh','info','')+'</div>'+(r.widgets.length?'<table class="tbl"><thead><tr><th>Виджет</th><th>Источник</th><th>Статус</th><th>Время, мс</th></tr></thead><tbody>'+r.widgets.map(w=>'<tr><td>'+escp(widgetTitle(w))+'</td><td>'+escp(w.source||w.key)+'</td><td>'+stBadge(w.status==='ok'?'Проверено':'Ошибка')+(w.error?'<div class="sub">'+escp(w.error)+'</div>':'')+'</td><td>'+escp(w.durationMs)+'</td></tr>').join('')+'</tbody></table>':empty('Добавьте виджеты перед публикацией.'));}).catch(e=>{const el=$('#m17-diagnostics');if(el)el.innerHTML=empty(e.message);});
};
App.m17Export=function(id){read('dashboard.export',{id}).then(r=>{download(r.fileName,r.content,r.contentType);}).catch(e=>toast('err','Экспорт отклонён',e.message));};
App.m17Print=function(id){const grid=$('#m17-grid-'+CSS.escape(id)),d=find(id);if(!grid){toast('info','Дождитесь предпросмотра','Печать доступна после загрузки панели');return;}printHTML(d?d.title:'Дашборд M17',grid.outerHTML);log('AUDIT','info','builder','Дашборд M17 отправлен на печать','Дашборд',id);};
const builderView=Views.builder;Views.builder=function(){return builderView.apply(this,arguments)+catalog();};
const dashView=Views.dash;Views.dash=function(){return dashView.apply(this,arguments)+activePanel();};
})();
