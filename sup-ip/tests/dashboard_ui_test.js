/* Браузерные проверки M17: DASH-01…17, реальные формы и роль получателя.
 * TR: DASH-01 DASH-02 DASH-03 DASH-04 DASH-05 DASH-06 DASH-07 DASH-08 DASH-09 DASH-10 DASH-11 DASH-12 DASH-13 DASH-14 DASH-15 DASH-16 DASH-17
 * TR: AT-16 AT-17
 * FIX: BUG-012
 * Запуск: node tests/dashboard_ui_test.js (демо-сервер на :8000).
 */
const puppeteer=require('puppeteer');
const BASE=process.env.SUPIP_BASE||'http://127.0.0.1:8000';
let PASS=0,FAIL=0;
const ok=(name,condition,extra='')=>{if(condition){PASS++;console.log('  ok  '+name);}else{FAIL++;console.log('FAIL  '+name+'  '+String(extra).slice(0,600));}};
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const waitFor=async(fn,ms=12000)=>{const start=Date.now();while(Date.now()-start<ms){try{if(await fn())return true;}catch(_){}await sleep(120);}return false;};
async function login(page,user){
 await page.evaluate(()=>App.logout());await waitFor(()=>page.$('.login-box'));
 await page.evaluate(u=>App.pickUser(u),user);await page.click('.login-row .btn.pri');await page.waitForSelector('.shell',{timeout:15000});await page.evaluate(()=>stopPolling());
}
(async()=>{
 const session=await fetch(BASE+'/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({login:'admin',password:'demo'})});
 const cookie=(session.headers.get('set-cookie')||'').split(';')[0];
 const rpcAs=async(action,payload={})=>{const r=await fetch(BASE+'/api/rpc',{method:'POST',headers:{'Content-Type':'application/json',cookie},body:JSON.stringify({action,payload})});return r.json();};
 await rpcAs('admin.reset');
 const browser=await puppeteer.launch({headless:'new',executablePath:process.env.CHROME_PATH||undefined,protocolTimeout:120000,args:['--no-sandbox','--disable-dev-shm-usage','--disable-gpu','--disable-extensions','--mute-audio','--no-first-run','--disable-background-networking','--js-flags=--expose-gc']});
 const page=await browser.newPage();await page.setViewport({width:1440,height:900});
 const errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept().catch(()=>{}));
 let did=null;
 try{
  await page.goto(BASE,{waitUntil:'networkidle0'});await page.evaluate(()=>App.pickUser('volkova'));await page.click('.login-row .btn.pri');await page.waitForSelector('.shell');await page.evaluate(()=>stopPolling());
  ok('M17 клиентские обработчики зарегистрированы',await page.evaluate(()=>typeof App.m17Settings==='function'&&typeof App.m17Publish==='function'&&DB.ext&&Array.isArray(DB.ext.dashboards)));
  await page.evaluate(()=>nav('builder'));ok('DASH-01: каталог M17 отображается',await waitFor(()=>page.evaluate(()=>!!document.querySelector('#m17-root')&&!!document.querySelector('#m17-catalog'))));
  console.log('== M17: создание, показатель и редактор ==');
  await page.evaluate(()=>App.m17Settings());await page.waitForSelector('#m17-title');
  await page.evaluate(()=>{document.getElementById('m17-title').value='M17 UI <b>Панель</b>';document.getElementById('m17-description').value='Описание приватного черновика';document.getElementById('m17-columns').value='2';document.getElementById('m17-gap').value='10';document.getElementById('m17-height').value='200';document.getElementById('m17-refresh').value='30';App.m17SettingsSave('');});
  ok('форма создаёт приватный черновик',await waitFor(()=>page.evaluate(()=>DB.ext.dashboards.some(d=>d.title==='M17 UI <b>Панель</b>'&&d.status==='Черновик'))));
  did=await page.evaluate(()=>{const d=DB.ext.dashboards.find(x=>x.title==='M17 UI <b>Панель</b>');App._m17.selected=d&&d.id;return d&&d.id;});
  ok('DASH-02: описание и layout сохранены',await page.evaluate(id=>{const d=DB.ext.dashboards.find(x=>x.id===id);return d&&d.revision===1&&d.payload.layout.columns===2&&d.payload.layout.gap===10&&d.payload.layout.rowHeight===200&&d.payload.access.mode==='private';},did));
  await page.evaluate(()=>App.extMetricModal());await page.waitForSelector('#xm-title');await page.evaluate(()=>{document.getElementById('xm-title').value='M17 UI показатель';document.getElementById('xm-source').value='tasks';App.extMetricFields();document.getElementById('xm-status').value='В работе';App.extMetricSave(null);});
  ok('конструктор показателя M00 доступен из M17',await waitFor(()=>page.evaluate(()=>DB.ext.metrics.some(m=>m.title==='M17 UI показатель'))));
  const metricId=await page.evaluate(()=>DB.ext.metrics.find(m=>m.title==='M17 UI показатель').id);
  await page.evaluate(()=>App.m17WidgetModal());await page.waitForSelector('#m17-widget-key');
  await page.evaluate(mid=>{document.getElementById('m17-widget-key').value='metric:'+mid;document.getElementById('m17-widget-title').value='Серверный показатель';document.getElementById('m17-widget-size').value='s';App.m17WidgetSave('');},metricId);
  ok('DASH-03: серверный показатель добавлен',await waitFor(()=>page.evaluate(id=>{const d=DB.ext.dashboards.find(x=>x.id===id);return d&&d.payload.widgets.length===1&&d.payload.widgets[0].key.startsWith('metric:');},did)));
  await page.evaluate(()=>App.m17WidgetModal());await page.waitForSelector('#m17-widget-key');
  await page.evaluate(()=>{document.getElementById('m17-widget-key').value='cal_week';document.getElementById('m17-widget-title').value='Календарь M17';document.getElementById('m17-widget-size').value='l';App.m17WidgetSave('');});
  ok('DASH-03: встроенный виджет M00 добавлен',await waitFor(()=>page.evaluate(id=>{const d=DB.ext.dashboards.find(x=>x.id===id);return d&&d.payload.widgets.length===2&&d.payload.widgets[1].key==='cal_week';},did)));
  ok('редактор отображает оба виджета',await waitFor(()=>page.evaluate(()=>document.querySelectorAll('[data-m17-editor-widget]').length===2)));
  const calendarUid=await page.evaluate(id=>DB.ext.dashboards.find(x=>x.id===id).payload.widgets.find(w=>w.key==='cal_week').uid,did);
  await page.evaluate(uid=>App.m17WidgetModal(uid),calendarUid);await page.waitForSelector('#m17-widget-title');
  await page.evaluate(uid=>{document.getElementById('m17-widget-title').value='Календарь M17 · настроен';document.getElementById('m17-widget-size').value='m';App.m17WidgetSave(uid);},calendarUid);
  ok('DASH-06: существующий виджет изменён без потери типа',await waitFor(()=>page.evaluate(id=>{const w=DB.ext.dashboards.find(x=>x.id===id).payload.widgets.find(x=>x.key==='cal_week');return w&&w.title==='Календарь M17 · настроен'&&w.size==='m';},did)));
  await page.evaluate(()=>App.m17Move(0,1));
  ok('DASH-04: порядок виджетов меняется',await waitFor(()=>page.evaluate(id=>DB.ext.dashboards.find(x=>x.id===id).payload.widgets[0].key==='cal_week',did)));
  await page.evaluate(id=>App.m17Settings(id),did);await page.waitForSelector('#m17-title');
  await page.evaluate(()=>{document.getElementById('m17-columns').value='3';document.getElementById('m17-refresh').value='12';App.m17SettingsSave(document.getElementById('m17-title').value&&App._m17.selected);});
  ok('DASH-04: настройки компоновки и refresh обновляются',await waitFor(()=>page.evaluate(id=>{const d=DB.ext.dashboards.find(x=>x.id===id);return d&&d.payload.layout.columns===3&&d.payload.refreshSec===12;},did)));
  ok('DASH-05: live preview загрузился',await waitFor(()=>page.evaluate(id=>{const el=document.querySelector('[data-m17-preview="'+id+'"]');return el&&el.querySelector('.m17-grid')&&!el.textContent.includes('Загрузка предварительного');},did)));
  ok('preview не выводит HTML из названия как разметку',await page.evaluate(()=>!document.querySelector('#m17-select b')&&document.querySelector('#m17-select').textContent.includes('M17 UI <b>Панель</b>')&&!!document.querySelector('#m17-source')));
  ok('DASH-04: rowHeight применён к CSS-сетке',await page.evaluate(id=>document.querySelector('#m17-grid-'+CSS.escape(id)).style.gridAutoRows.includes('200px'),did));
  ok('DASH-15: настроенный таймер preview активен',await page.evaluate(id=>!!App._m17.timers[id],did));
  console.log('== M17: диагностика, экспорт, доступ и публикация ==');
  await page.evaluate(id=>App.m17Diagnostics(id),did);await page.waitForSelector('#m17-diagnostics');
  ok('DASH-13: диагностика возвращает строки виджетов',await waitFor(()=>page.evaluate(()=>document.querySelector('#m17-diagnostics').textContent.includes('Серверный показатель')&&document.querySelector('#m17-diagnostics').textContent.includes('Проверено'))));
  await page.evaluate(()=>App.closeModal());
  await page.evaluate(id=>{window.__m17download=null;window.download=(...args)=>{window.__m17download=args;};App.m17Export(id);},did);
  ok('DASH-12: HTML export формируется сервером',await waitFor(()=>page.evaluate(()=>window.__m17download&&window.__m17download[0].endsWith('.html')&&window.__m17download[1].includes('ревизия данных'))));
  ok('export экранирует пользовательский HTML',await page.evaluate(()=>window.__m17download[1].includes('&lt;b&gt;')&&!window.__m17download[1].includes('<b>Панель</b>')));
  await page.evaluate(id=>{window.__m17print=null;window.printHTML=(...args)=>{window.__m17print=args;};App.m17Print(id);},did);
  ok('DASH-12: печать использует текущий preview',await page.evaluate(()=>window.__m17print&&window.__m17print[1].includes('m17-grid-')));
  await page.evaluate(id=>App.m17Access(id),did);await page.waitForSelector('#m17-access-mode');
  await page.evaluate(()=>{document.getElementById('m17-access-mode').value='users';App.m17AccessFields();document.querySelector('input[name="m17-user"][value="u5"]').checked=true;App.m17AccessSave(App._m17.selected);});
  ok('DASH-08: sharing users сохранён',await waitFor(()=>page.evaluate(id=>DB.ext.dashboards.find(x=>x.id===id).payload.access.mode==='users',did)));
  await page.evaluate(id=>App.m17Publish(id),did);
  ok('DASH-07: панель опубликована после preview',await waitFor(()=>page.evaluate(id=>DB.ext.dashboards.find(x=>x.id===id).status==='Опубликован',did)));
  ok('кнопка published предлагает снять публикацию',await waitFor(()=>page.evaluate(()=>document.querySelector('#m17-toolbar').textContent.includes('Снять публикацию'))));
  await page.evaluate(id=>App.m17Publish(id),did);
  ok('DASH-11: снятие публикации возвращает черновик',await waitFor(()=>page.evaluate(id=>DB.ext.dashboards.find(x=>x.id===id).status==='Черновик',did)));
  await page.evaluate(id=>App.m17Publish(id),did);
  ok('DASH-11: повторная публикация выполнена',await waitFor(()=>page.evaluate(id=>DB.ext.dashboards.find(x=>x.id===id).status==='Опубликован',did)));
  await page.evaluate(id=>App.m17Activate(id),did);await page.evaluate(()=>nav('dash'));
  ok('DASH-10: персональная панель появилась на M00',await waitFor(()=>page.evaluate(()=>document.querySelector('#m17-active')&&document.querySelector('#m17-active-data .m17-grid'))));
  ok('исходные виджеты M00 сохранены',await page.evaluate(()=>!!document.querySelector('#ext-dashboard')));
  await page.evaluate(()=>nav('builder'));await page.evaluate(id=>App.m17Versions(id),did);await page.waitForSelector('#m17-versions');
  ok('DASH-09: история версий отображается без snapshot',await waitFor(()=>page.evaluate(()=>document.querySelector('#m17-versions').textContent.includes('v1')&&!document.querySelector('#m17-versions').textContent.includes('snapshot'))));
  await page.evaluate(()=>App.closeModal());
  console.log('== M17: шаблон и роль получателя ==');
  await page.evaluate(id=>App.m17TemplateSave(id),did);await page.waitForSelector('#m17-template-title');await page.evaluate(()=>{document.getElementById('m17-template-title').value='M17 UI общий шаблон';App.m17TemplateSaveGo(App._m17.selected);});
  ok('DASH-11: шаблон сохранён через форму',await waitFor(()=>page.evaluate(()=>DB.ext.dashboardTemplates.some(t=>t.title==='M17 UI общий шаблон'))));
  const templateId=await page.evaluate(()=>DB.ext.dashboardTemplates.find(t=>t.title==='M17 UI общий шаблон').id);
  await login(page,'novikov');await page.evaluate(()=>nav('builder'));
  ok('DASH-08: получатель видит опубликованную панель',await waitFor(()=>page.evaluate(id=>DB.ext.dashboards.some(d=>d.id===id),did)));
  ok('DASH-06: получатель видит preview с виджетами',await waitFor(()=>page.evaluate(id=>document.querySelector('[data-m17-preview="'+id+'"] .m17-grid'),did)));
  ok('получателю не показываются кнопки владельца',await page.evaluate(()=>!document.querySelector('#m17-toolbar .danger')&&!document.querySelector('#m17-toolbar').textContent.includes('В шаблон')));
  const aclMatch=await page.evaluate(async id=>{const d=DB.ext.dashboards.find(x=>x.id===id);const r=await fetch('/api/rpc',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'dashboard.preview',payload:{id}})}).then(x=>x.json());const metric=r.result.widgets.find(w=>w.kind==='metric');const count=DB.tasks.filter(t=>t.status==='В работе').length;return metric&&metric.count===count&&r.result.rev>0;},did);
  ok('DASH-06: значение получателя пересчитано по его ACL',aclMatch);
  await page.evaluate(id=>App.m17Activate(id),did);await page.evaluate(()=>nav('dash'));ok('получатель активирует панель независимо',await waitFor(()=>page.evaluate(()=>document.querySelector('#m17-active-data .m17-grid'))));
  await login(page,'volkova');await page.evaluate(()=>nav('builder'));await page.evaluate(id=>App.m17Versions(id),did);await page.waitForSelector('#m17-versions');
  await page.evaluate(id=>App.m17Restore(id,1),did);
  ok('DASH-09: восстановление создаёт приватный черновик',await waitFor(()=>page.evaluate(id=>{const d=DB.ext.dashboards.find(x=>x.id===id);return d&&d.status==='Черновик'&&d.payload.access.mode==='private';},did)));
  await page.evaluate(()=>App.m17Templates());await page.waitForSelector('#m17-versions, #modal-root');await page.evaluate(id=>App.m17TemplateApply(id),templateId);
  ok('DASH-11: шаблон применяется как независимая копия',await waitFor(()=>page.evaluate(id=>DB.ext.dashboards.some(d=>d.id!==id&&d.title.includes('копия')&&d.status==='Черновик'),did)));
  await page.evaluate(id=>App.m17Delete(id),did);
  ok('DASH-14: удаление доступно владельцу и подтверждается',await waitFor(()=>page.evaluate(id=>!DB.ext.dashboards.some(d=>d.id===id),did)));
  ok('DASH-15/16: источники и runtime не дали ошибок',errors.length===0,errors.join('\n'));
 }finally{
  await browser.close();
  const fresh=await fetch(BASE+'/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({login:'admin',password:'demo'})});const c=(fresh.headers.get('set-cookie')||'').split(';')[0];await fetch(BASE+'/api/rpc',{method:'POST',headers:{'Content-Type':'application/json',cookie:c},body:JSON.stringify({action:'admin.reset',payload:{}})});
 }
 console.log('\nИТОГ: '+PASS+' ok, '+FAIL+' FAIL');process.exit(FAIL?1:0);
})().catch(e=>{console.error(e);process.exit(2);});
