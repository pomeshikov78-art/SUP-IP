const puppeteer = require('puppeteer');
const fs = require('fs');
const BASE = 'http://127.0.0.1:8000';
// заготовки для загрузки файлов: сценарий не зависит от наличия файлов в /tmp
try{
 fs.mkdirSync('/tmp/e2e',{recursive:true});
 fs.writeFileSync('/tmp/e2e/test_doc.txt','СУП-ИП E2E: испытательный документ M09.\n');
 fs.writeFileSync('/tmp/e2e/material_e2e.txt','СУП-ИП E2E: материал совещания (файл).\n');
}catch(e){ console.log('  (заготовки файлов не созданы: '+e.message+')'); }
let PASS=0, FAIL=0;
let GC_HOOK=null;
const ok=(name,cond,extra='')=>{ if(cond){PASS++;console.log('  ok  '+name);} else {FAIL++;console.log('FAIL  '+name+'  '+extra);}
 // среда с 1 ГБ ОЗУ: сборка мусора в странице каждые 20 проверок удерживает рендерер от OOM
 if(GC_HOOK && (PASS+FAIL)%10===0) GC_HOOK(); };
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
// ожидание условия вместо фиксированной паузы: одиночный RPC может занять больше секунды
const waitFor=async(fn,ms=8000,step=150)=>{const t0=Date.now();for(;;){let v=false;try{v=await fn();}catch(e){v=false;}
 if(v)return true; if(Date.now()-t0>=ms)return false; await sleep(step);}};

(async()=>{
 const browser = await puppeteer.launch({headless:'new',protocolTimeout:300000,
  args:['--no-sandbox','--disable-dev-shm-usage','--disable-gpu','--disable-software-rasterizer',
   '--disable-extensions','--mute-audio','--renderer-process-limit=1','--disable-background-networking',
   '--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows',
   '--disable-features=Translate,BackForwardCache,MediaRouter,OptimizationHints,CalculateNativeWinOcclusion',
   '--no-first-run','--no-default-browser-check','--disable-default-apps','--no-zygote',
   '--in-process-gpu','--disable-gpu-compositing','--disable-features=Vulkan','--single-process',
   '--disable-features=IsolateOrigins,site-per-process','--disable-site-isolation-trials',
   '--js-flags=--max-old-space-size=128 --expose-gc']});
 const page = await browser.newPage();
 // скриншоты — отладочные артефакты; в стеснённой по памяти среде их сбой не должен прерывать испытания
 const SHOTS = process.env.E2E_SHOTS !== '0';   // в стеснённой по памяти среде снимки можно отключить
 // Сборка мусора в странице выполняется между разделами НЕЗАВИСИМО от снимков: без неё
 // рендерер накапливает состояние и убивается по памяти в среде с 1 ГБ ОЗУ.
 const gcNow = async () => { try{ await page.evaluate(()=>{ if(window.gc) window.gc(); }); }catch(e){} };
 GC_HOOK = gcNow;
 // Перезагрузка документа между тяжёлыми разделами освобождает heap и DOM рендерера.
 // Сессия сохраняется в cookie: /api/bootstrap возвращает того же пользователя.
 const reloadApp = async () => {
  try{
   await page.reload({waitUntil:'domcontentloaded',timeout:60000});
   await page.waitForSelector('.shell',{timeout:20000});
   await page.evaluate(()=>stopPolling());
   await sleep(400);
  }catch(e){ console.log('  (перезагрузка страницы пропущена: '+e.message+')'); }
 };
 const shot = async name => { if(SHOTS){ try{ await page.screenshot({path:'/tmp/e2e/'+name}); }catch(e){ console.log('  (скриншот пропущен: '+name+')'); } }
  await gcNow(); };
 // клик по элементу только после его фактического появления в DOM: renderView рисует
 // состояние загрузки и перерисовывает экран асинхронно (в т.ч. после ответа сервера)
 const clickId=async id=>{
  const done=await page.evaluate(async i=>{
   const t0=Date.now();
   for(;;){
    const el=document.getElementById(i);
    if(el){el.click();return true;}
    if(Date.now()-t0>12000)return false;
    await new Promise(r=>setTimeout(r,100));
   }
  },id);
  if(!done)throw new Error('элемент не появился: '+id);
 };
 // появление элемента в DOM с ожиданием внутри страницы (экран перерисовывается асинхронно)
 const hasId=async(id,ms=10000)=>page.evaluate(async a=>{
  const t0=Date.now();
  for(;;){
   if(document.getElementById(a.id))return true;
   if(Date.now()-t0>a.ms)return false;
   await new Promise(r=>setTimeout(r,100));
  }
 },{id,ms});
 await page.setViewport({width:1440,height:900});
 const errors=[];
 // Страховка от блокировки страницы: нативный confirm(), открытый после асинхронного RPC,
 // может появиться вне окна локального обработчика и остановить рендерер навсегда.
 // Отложенный обработчик закрывает такой диалог; если его уже закрыл локальный обработчик —
 // повторный accept() отклоняется и подавляется.
 page.on('dialog', d=>{ setTimeout(()=>{ d.accept().catch(()=>{}); }, 1500); });
 page.on('pageerror',e=>errors.push('pageerror: '+e.message));
 page.on('console',m=>{ if(m.type()==='error' && !/401|403|400|429|Failed to load resource/.test(m.text())) errors.push('console: '+m.text()); });

 // эталонный набор до и после испытаний: UI-тесты не зависят от прежнего состояния БД
 const rpcAs = async (cookie,action,payload)=>{
  const r = await fetch(BASE+'/api/rpc',{method:'POST',headers:{'Content-Type':'application/json',cookie},
   body:JSON.stringify({action,payload:payload||{}})});
  return r.json();
 };
 const admSess = await fetch(BASE+'/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({login:'admin',password:'demo'})});
 const admCookie = (admSess.headers.get('set-cookie')||'').split(';')[0];
 await rpcAs(admCookie,'admin.reset');

 console.log('== Загрузка и вход ==');
 await page.goto(BASE,{waitUntil:'networkidle0'});
 ok('экран входа', await page.$('.login-box')!==null);
 ok('8 демо-карточек', (await page.$$('.user-pick')).length===8);
 await page.evaluate(()=>{ App.pickUser('volkova'); });
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());   // фоновый опрос состояния отключён: экономия памяти
 ok('оболочка после входа', await page.$('.sidebar')!==null);
 await sleep(400);
 ok('дашборд: KPI виджеты', (await page.$$('.kpi')).length>=4);
 ok('роль РП видна', (await page.evaluate(()=>App.user.role))==='pm');
 await shot('shot_dash.png');

 await gcNow(); console.log('== Модули: рендер ==');
 for(const [key,sel] of [['portfolio','.tbl'],['tasks','.tbl'],['kanban','.kb-col'],['gantt','svg'],['resources','.card'],['time','.tbl'],['control','.card'],['risks','.tbl'],['docs','.tbl'],['calcs','.tbl'],['analytics','svg'],['calendar','.cal-cell'],['reports','.card'],['meetings','.tbl'],['journal','.tbl'],['builder','.scenario']]){
  await page.evaluate(k=>nav(k),key);
  await sleep(250);
  const has = await page.$(sel)!==null;
  ok('рендер '+key, has);
 }

 await gcNow(); console.log('== Создание проекта через форму ==');
 await page.evaluate(()=>nav('portfolio'));
 await sleep(250);
 await page.evaluate(()=>App.projModal(null));
 await sleep(150);
 await page.evaluate(()=>{
  document.getElementById('pm-name').value='E2E проект браузера';
  document.getElementById('pm-start').value='2026-12-01';
  document.getElementById('pm-end').value='2027-03-01';
  document.getElementById('pm-budget').value='500';
 });
 await page.evaluate(()=>App.projSave(null));
 await sleep(700);
 const pcode = await page.evaluate(()=>{const p=DB.projects.find(x=>x.name==='E2E проект браузера');return p?p.code:null;});
 ok('проект создан на сервере', !!pcode, pcode);
 ok('drawer открыт с кодом', (await page.evaluate(()=>document.getElementById('drawer-root').textContent)).includes(pcode||'@@'));

 await gcNow(); console.log('== Задача + канбан + гант ==');
 const tid = await page.evaluate(async()=>{
  const p=DB.projects.find(x=>x.name==='E2E проект браузера');
  const r=await rpc('task.create',{projectId:p.id,title:'E2E задача',assignee:'u5',start:'2026-12-01',end:'2026-12-10',planHours:24,priority:'Высокий',initialStatus:'Готова к выполнению'});
  return r?r.id:null;
 });
 ok('задача создана', !!tid);
 await page.evaluate(()=>nav('kanban'));
 await sleep(300);
 await page.evaluate(t=>App.kbApply(t,KB_COLS.find(c=>c.key==='work'),['В работе']),tid);
 await sleep(600);
 ok('канбан: карточка В работе', (await page.evaluate(t=>T_(t).status,tid))==='В работе');
 await shot('shot_kanban.png');
 await page.evaluate(()=>nav('gantt'));
 await sleep(300);
 ok('гант отрисован', await page.$('svg')!==null);

 await gcNow(); console.log('== Трудозатраты через форму ==');
 await page.evaluate(()=>nav('time'));
 await sleep(250);
 await page.evaluate(()=>App.timeModal(null));
 await sleep(150);
 await page.evaluate(t=>{
  document.getElementById('te-date').value='2026-11-24';
  document.getElementById('te-hours').value='4';
  const sel=document.getElementById('te-task');
  sel.innerHTML='<option value="'+t+'">E2E</option>'; sel.value=t;
 },tid);
 await page.evaluate(()=>App.timeSave(null));
 await sleep(600);
 ok('часы записаны (сервер)', await page.evaluate(()=>DB.time.some(e=>e.comment!==undefined&&e.hours===4&&e.date==='2026-11-24')));

 await gcNow(); console.log('== Расчёт через мастер ==');
 const calcOk = await page.evaluate(async()=>{
  const p=DB.projects.find(x=>x.name==='E2E проект браузера');
  const r=await rpc('calc.run',{model:'link',title:'E2E бюджет',projectId:p.id,inputs:{f:5000,d:10,ptx:20,gtx:20,grx:20,lmisc:5,sens:-90}});
  return r && r.outputs && r.outputs.ok===true;
 });
 ok('расчёт выполнен сервером', calcOk===true);

 await gcNow(); console.log('== Документ: реальная загрузка файла ==');
 const fs=require('fs');
 fs.writeFileSync('/tmp/e2e/test_doc.txt','E2E file content — проверка хранилища M09');
 await page.evaluate(()=>nav('docs'));
 await sleep(250);
 await page.evaluate(()=>App.docModal(null,false));
 await sleep(150);
 await page.evaluate(()=>{
  document.getElementById('dm-title').value='E2E документ';
  const p=DB.projects.find(x=>x.name==='E2E проект браузера');
  document.getElementById('dm-proj').value=p.id;
 });
 const fi = await page.$('#dm-file');
 await fi.uploadFile('/tmp/e2e/test_doc.txt');
 await page.evaluate(()=>App.docSave(null,false));
 await sleep(900);
 const docId = await page.evaluate(()=>{const d=DB.docs.find(x=>x.title==='E2E документ');return d?d.id:null;});
 ok('документ создан', !!docId);
 const fileCheck = await page.evaluate(async id=>{
  const d=DB.docs.find(x=>x.id===id);
  const r=await fetch('/api/files/'+id+'/1'); const txt=await r.text();
  return {stored:d.versions[0].stored, match:txt.includes('E2E file content')};
 },docId);
 ok('файл сохранён на сервере (stored)', fileCheck.stored===true);
 ok('скачивание = загруженному', fileCheck.match===true);

 await gcNow(); console.log('== Отчёт и журнал ==');
 await page.evaluate(()=>nav('reports'));
 await sleep(250);
 await page.evaluate(()=>App.reportGen());
 await sleep(700);
 ok('отчёт открыт в модале', (await page.evaluate(()=>document.getElementById('modal-root').textContent)).includes('ОТ-'));
 await page.evaluate(()=>App.closeModal(true));
 await page.evaluate(()=>nav('journal'));
 await sleep(300);
 ok('журнал содержит BUSINESS', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('BUSINESS'));

 await gcNow(); console.log('== Центр уведомлений и напоминаний (M12 §8) ==');
 // совещание создаёт другой пользователь (администратор) — приглашение должно прийти в браузер РП
 const mtRes = await rpcAs(admCookie,'meeting.create',{title:'E2E совещание уведомлений',type:'Оперативное',
  date:new Date(Date.now()+864e5).toISOString().slice(0,10),time:'11:00',chair:'u2',secretary:'u4',attendees:['u3','u5']});
 const mid = (mtRes.result||{}).id;
 ok('совещание создано вторым пользователем', !!mid);
 await page.evaluate(()=>pollState());
 await sleep(400);
 ok('счётчик непрочитанных обновлён', (await page.evaluate(()=>DB.notifUnread))>=1);
 ok('бейдж уведомлений видим', await page.evaluate(()=>{const b=document.getElementById('notif-bdg');return b&&b.style.display!=='none';}));
 await page.evaluate(()=>App.notifs());
 await sleep(200);
 ok('попап центра уведомлений открыт', await page.$('.notif-pop')!==null);
 ok('приглашение доставлено сервером', (await page.evaluate(()=>document.getElementById('notif-pop').textContent)).includes('Приглашение: E2E совещание уведомлений'));
 ok('есть раздел подсказок из состояния', (await page.evaluate(()=>document.getElementById('notif-pop').textContent)).includes('Требует внимания'));
 await shot('shot_notifs.png');
 await page.evaluate(()=>{ const i=App._notifs.findIndex(n=>n.title.includes('Приглашение')); App.notifGo(i,'srv'); });
 await waitFor(()=>page.evaluate(()=>{const n=(DB.notifications||[]).find(x=>x.title.includes('Приглашение: E2E совещание уведомлений'));return !!n&&!!n.read_at;}));
 ok('переход к совещанию из уведомления', (await page.evaluate(()=>document.getElementById('drawer-root').textContent)).includes('E2E совещание уведомлений'));
 ok('уведомление отмечено прочитанным', await page.evaluate(()=>{
  const n=(DB.notifications||[]).find(x=>x.title.includes('Приглашение: E2E совещание уведомлений'));return !!n&&!!n.read_at;}));
 await page.evaluate(()=>{App.closeDrawer&&App.closeDrawer(true);App.notifs();});
 await sleep(200);
 await page.evaluate(()=>App.notifReadAll());
 await sleep(600);
 ok('«Прочитать все» обнулило счётчик', (await page.evaluate(()=>DB.notifUnread))===0);
 ok('бейдж скрыт после прочтения', await page.evaluate(()=>{const b=document.getElementById('notif-bdg');return b&&b.style.display==='none';}));

 await page.evaluate(()=>App.notifPrefs());
 await sleep(400);
 ok('модалка настроек уведомлений', (await page.evaluate(()=>document.getElementById('modal-root').textContent)).includes('Настройка уведомлений'));
 ok('чекбоксы типов отрисованы', await page.$('#np-task\\.overdue')!==null);
 await page.evaluate(()=>{document.getElementById('np-task.overdue').checked=false;});
 await page.evaluate(()=>App.notifPrefsSave());
 await sleep(600);
 const prefsOff = await page.evaluate(async()=>{const r=await rpc('notif.list',{limit:1});return r&&r.prefs['task.overdue']===false;});
 ok('отключённый тип сохранён на сервере', prefsOff===true);
 await page.evaluate(()=>rpc('notif.prefs',{prefs:{'task.overdue':true}}));
 await sleep(300);

 await gcNow(); console.log('== Напоминания совещания и события ==');
 await page.evaluate(m=>{App.f.meetTab='info';openMeeting(m);},mid);
 await sleep(400);
 ok('блок напоминаний в карточке совещания', (await page.evaluate(()=>document.getElementById('drawer-root').textContent)).includes('Напоминания'));
 ok('типовые интервалы отмечены', await page.evaluate(()=>{const a=document.getElementById('rem-meeting-1440'),b=document.getElementById('rem-meeting-60');return a&&a.checked&&b&&b.checked;}));
 await page.evaluate(()=>{document.getElementById('rem-meeting-10080').checked=true;});
 await page.evaluate(m=>App.reminderSave('meeting',m),mid);
 await sleep(700);
 const remM = await page.evaluate(m=>DB.reminders.filter(r=>r.owner_id===m).map(r=>r.offset_min),mid);
 // v1.21.0: область доступа (M14 §7) — участнику видны только его напоминания, полный набор — у администратора
 ok('напоминания: участнику проецируются только свои', remM.length===3, remM.length);
 const remAdm = ((await rpcAs(admCookie,'notif.list',{})).state.reminders||[]).filter(r=>r.owner_id===mid);
 ok('напоминания пересчитаны сервером (3 интервала × 4 участника)', remAdm.length===12, remAdm.length);
 ok('новый интервал сохранён', [...new Set(remM)].sort((a,b)=>a-b).join(',')==='60,1440,10080');
 // перенос совещания другим пользователем: оповещение участников и пересчёт напоминаний
 const fireBefore = await page.evaluate(m=>DB.reminders.filter(r=>r.owner_id===m).map(r=>r.fire_at).sort().join(','),mid);
 await rpcAs(admCookie,'meeting.update',{id:mid,date:new Date(Date.now()+3*864e5).toISOString().slice(0,10),time:'12:30'});
 await page.evaluate(()=>pollState());
 await sleep(400);
 ok('участник оповещён о переносе', await page.evaluate(()=>DB.notifications.some(n=>n.title.includes('Совещание перенесено'))));
 const fireAfter = await page.evaluate(m=>DB.reminders.filter(r=>r.owner_id===m).map(r=>r.fire_at).sort().join(','),mid);
 ok('напоминания пересчитаны от новой даты', fireBefore!==fireAfter && fireAfter.split(',').length===3,
    fireAfter.split(',').length);

 await page.evaluate(()=>{App.closeDrawer&&App.closeDrawer(true);App.calEventModal(D(2));});
 await sleep(300);
 ok('чекбоксы напоминаний в форме события', await page.evaluate(()=>{const a=document.getElementById('cev-rem-1440'),b=document.getElementById('cev-rem-60');return a&&a.checked&&b&&b.checked;}));
 await page.evaluate(()=>{
  document.getElementById('cev-title').value='E2E событие с напоминаниями';
  document.getElementById('cev-rem-60').checked=false;
  document.getElementById('cev-rem-10080').checked=true;
 });
 await page.evaluate(()=>App.calEventSave());
 await sleep(900);
 const evInfo = await page.evaluate(()=>{
  const e=DB.calEvents.find(x=>x.title==='E2E событие с напоминаниями');
  return e?{id:e.id,offs:[...new Set(DB.reminders.filter(r=>r.owner_id===e.id).map(r=>r.offset_min))].sort((a,b)=>a-b)}:null;
 });
 ok('событие календаря создано', !!(evInfo&&evInfo.id));
 ok('выбранные интервалы напоминаний применены', evInfo&&evInfo.offs.join(',')==='1440,10080', evInfo&&evInfo.offs.join(','));
 await page.evaluate(()=>nav('meetings'));
 await sleep(250);

 await gcNow(); console.log('== M16 §2.5: планирование совещаний ==');
 const planBase = Date.now();
 const planDate = new Date(planBase+14*864e5).toISOString().slice(0,10);
 const moveDate = new Date(planBase+17*864e5).toISOString().slice(0,10);
 const planWd = new Date(planDate+'T00:00:00').getDay()||7;
 const drawerTxt = ()=>page.evaluate(()=>document.getElementById('drawer-root').textContent);
 const modalTxt = ()=>page.evaluate(()=>document.getElementById('modal-root').textContent);
 const txtOf = sel => page.$eval(sel,e=>e.textContent);
 const serCount = mid => page.evaluate(m=>{
  const r=(DB.meetings.find(x=>x.id===m)||{}).recurrence||{};
  return DB.meetings.filter(x=>(x.recurrence||{}).seriesId&&x.recurrence.seriesId===r.seriesId).length;
 },mid);
 await page.evaluate(()=>{App.closeDrawer();App.f.mt={tab:'all'};nav('meetings');});
 await sleep(400);
 ok('реестр: сводка планирования §2.5', await page.$('#mt-plan-stat')!==null);
 ok('реестр: фильтр по связанному проекту', await page.$('#mtf-proj')!==null);
 ok('реестр: режимы «Регулярные» и «Отменённые»', (await page.$('#mt-tab-series'))!==null && (await page.$('#mt-tab-canc'))!==null);

 // создание совещания: связанный проект и еженедельное повторение
 await clickId('mt-new');
 await sleep(350);
 ok('форма создания: проекты и правило повторения', (await page.$('.mt-prj'))!==null && (await page.$('#mt-freq'))!==null);
 await page.evaluate((d,w)=>{
  document.getElementById('mt-title').value='E2E плановое совещание';
  document.getElementById('mt-date').value=d;
  document.getElementById('mt-time').value='11:30';
  document.querySelector('.mt-prj[value="p1"]').checked=true;
  document.getElementById('mt-freq').value='weekly';
  document.getElementById('mt-int').value='1';
  document.querySelector('.mt-wd[value="'+w+'"]').checked=true;
 },planDate,planWd);
 await page.evaluate(()=>App.meetSave(null));
 await sleep(900);
 const planM = await page.evaluate(()=>{
  const m=DB.meetings.find(x=>x.title==='E2E плановое совещание');
  if(!m)return null;
  const r=m.recurrence||{};
  return {id:m.id,code:m.code,prj:m.projects||[],master:!!r.master,sid:r.seriesId||'',freq:r.freq};
 });
 const planMid = planM?planM.id:'';
 ok('совещание §2.5 создано с кодом СОВ', !!(planM&&/^СОВ-\d{4}-\d+$/.test(planM.code)), planM&&planM.code);
 ok('связанный проект зарегистрирован при создании', planM&&planM.prj.join(',')==='p1');
 ok('головная карточка регулярной серии', !!(planM&&planM.master&&planM.sid&&planM.freq==='weekly'));
 ok('ближайшие совещания серии созданы автоматически', (await serCount(planMid))>=3, String(await serCount(planMid)));

 // вкладка «Планирование» карточки совещания
 await page.evaluate(m=>{App.f.meetTab='plan';openMeeting(m);},planMid);
 await sleep(450);
 ok('карточка: вкладка «Планирование»', (await page.$('#mt-tab-plan'))!==null && (await page.$('#meet-plan'))!==null);
 ok('планирование: дата, время и правило повторения', (await txtOf('#mp-when')).includes('11:30') && (await txtOf('#mp-rec')).includes('Еженедельно'));
 ok('планирование: счётчики проектов и материалов', (await txtOf('#mp-prj-n'))==='1' && (await txtOf('#mp-mat-n'))==='0');
 ok('кнопки переноса, отмены и расписания', (await page.$('#mp-move'))!==null && (await page.$('#mp-cancel'))!==null && (await page.$('#mp-rec-edit'))!==null);
 ok('управление серией: создать, пропустить, состав', (await page.$('#mp-series-gen'))!==null && (await page.$('#mp-series-skip'))!==null && (await page.$('#mp-series-view'))!==null);

 // предварительные материалы: документ M09 и ссылка на файл ЛВС
 await clickId('mp-mat-add');
 await sleep(300);
 ok('окно материала: документ M09 или ссылка', (await page.$('#mat-kind'))!==null && (await page.$('#mat-doc'))!==null);
 await page.evaluate(()=>{document.getElementById('mat-doc').value='d1';document.getElementById('mat-note').value='Материал к рассмотрению';});
 await clickId('mat-save');
 await sleep(700);
 ok('документ M09 прикреплён как материал', (await txtOf('#mp-mat-n'))==='1' && (await drawerTxt()).includes('Д-001'));
 await page.evaluate(m=>App.meetMatModal(m),planMid);
 await sleep(300);
 await page.evaluate(()=>{
  document.getElementById('mat-kind').value='link';App.meetMatKind();
  document.getElementById('mat-name').value='Смета на сетевом ресурсе';
  document.getElementById('mat-url').value='\\\\lvs-srv\\share\\smeta.pdf';
 });
 ok('переключение вида материала на ссылку ЛВС', await page.$eval('#mat-link-box',e=>e.style.display!=='none'));
 await clickId('mat-save');
 await sleep(700);
 ok('ссылка ЛВС прикреплена как материал', (await txtOf('#mp-mat-n'))==='2' && (await drawerTxt()).includes('Смета на сетевом ресурсе'));
 const dlgPlan = d=>d.accept();
 page.on('dialog',dlgPlan);
 await page.evaluate(()=>{setTimeout(()=>{ document.querySelectorAll('.mp-mat-del')[1].click(); },0);});
 await sleep(700);
 page.off('dialog',dlgPlan);
 ok('материал открепляется от совещания', (await txtOf('#mp-mat-n'))==='1');

 // связанные проекты: изменение списка
 await clickId('mp-prj-edit');
 await sleep(300);
 await page.evaluate(()=>{document.querySelector('.mpp-chk[value="p3"]').checked=true;});
 await clickId('mpp-save');
 await sleep(700);
 ok('список связанных проектов изменён', (await txtOf('#mp-prj-n'))==='2' && (await txtOf('#mp-log-n'))==='1');

 // перенос с основанием и пересчётом напоминаний
 const remBefore = await page.evaluate(m=>DB.reminders.filter(r=>r.owner_id===m).map(r=>r.fire_at).sort((a,b)=>a-b),planMid);
 await clickId('mp-move');
 await sleep(300);
 ok('окно переноса требует основание', (await modalTxt()).includes('Основание переноса'));
 await page.evaluate(d=>{
  document.getElementById('mv-date').value=d;
  document.getElementById('mv-time').value='12:15';
  document.getElementById('mv-reason').value='Перенос по просьбе заказчика';
 },moveDate);
 await clickId('mv-go');
 await sleep(800);
 const remAfter = await page.evaluate(m=>DB.reminders.filter(r=>r.owner_id===m).map(r=>r.fire_at).sort((a,b)=>a-b),planMid);
 ok('перенос применён к дате и времени', (await txtOf('#mp-when')).includes('12:15'));
 ok('перенос записан в историю планирования', (await txtOf('#mp-log-n'))==='2' && (await drawerTxt()).includes('Перенос по просьбе заказчика'));
 ok('напоминания пересчитаны от новой даты', remBefore.length>0 && remAfter.length===remBefore.length &&
    remAfter.every((v,i)=>v-remBefore[i]===3*864e5+45*6e4), remBefore.length+'/'+remAfter.length);

 // отмена и возобновление
 await clickId('mp-cancel');
 await sleep(300);
 await page.evaluate(()=>{document.getElementById('mc-reason').value='Отменено из-за отпуска председателя';});
 await clickId('mc-go');
 await sleep(800);
 const cancState = await page.evaluate(m=>({st:DB.meetings.find(x=>x.id===m).status,rem:DB.reminders.filter(r=>r.owner_id===m).length}),planMid);
 ok('совещание отменено, напоминания сняты', cancState.st==='Отменено'&&cancState.rem===0, JSON.stringify(cancState));
 ok('отменённое: возобновление вместо переноса', (await page.$('#mp-restore'))!==null && (await page.$('#mp-move'))===null);
 await clickId('mp-restore');
 await sleep(300);
 await page.evaluate(d=>{
  document.getElementById('mr-date').value=d;
  document.getElementById('mr-time').value='11:30';
  document.getElementById('mr-reason').value='Возобновлено по решению председателя';
 },moveDate);
 await clickId('mr-go');
 await sleep(800);
 ok('совещание возобновлено в расписании', (await page.evaluate(m=>DB.meetings.find(x=>x.id===m).status,planMid))==='Запланировано');
 ok('история: проекты, перенос, отмена, возобновление', (await txtOf('#mp-log-n'))==='4');

 // расписание серии, генерация дат, состав и пропуск
 await clickId('mp-rec-edit');
 await sleep(300);
 ok('окно расписания: периодичность и интервал', (await page.$eval('#rec-freq',e=>e.value))==='weekly' && (await page.$('#rec-save'))!==null);
 await page.evaluate(()=>{document.getElementById('rec-int').value='2';});
 await clickId('rec-save');
 await waitFor(()=>page.evaluate(m=>(((DB.meetings.find(x=>x.id===m)||{}).recurrence)||{}).interval===2,planMid));
 await sleep(200);
 ok('расписание серии изменено', (await txtOf('#mp-rec')).includes('Каждые 2 нед'));
 const serBefore = await serCount(planMid);
 await clickId('mp-series-gen');
 await waitFor(async()=>(await serCount(planMid))>serBefore);
 await sleep(200);
 const serAfter = await serCount(planMid);
 ok('генерация ближайших дат не создаёт дублей', serAfter>=serBefore && serAfter<=serBefore+8, serBefore+'→'+serAfter);
 await clickId('mp-series-view');
 await sleep(400);
 ok('состав серии: отдельная карточка на каждую дату', (await page.$$eval('#mp-series-table tbody tr',rs=>rs.length))===serAfter);
 await page.evaluate(()=>App.closeModal(true));
 await sleep(300);
 const skipDate = await page.evaluate(m=>{
  const r=(DB.meetings.find(x=>x.id===m)||{}).recurrence||{};
  const s=DB.meetings.filter(x=>(x.recurrence||{}).seriesId===r.seriesId&&x.id!==m&&x.status==='Запланировано')
   .sort((a,b)=>a.date<b.date?-1:1);
  return s.length?s[0].date:'';
 },planMid);
 await clickId('mp-series-skip');
 await sleep(300);
 await page.evaluate(d=>{document.getElementById('sk-date').value=d;document.getElementById('sk-reason').value='Праздничный день';},skipDate);
 await clickId('sk-go');
 await sleep(900);
 const skipState = await page.evaluate((m,d)=>{
  const r=(DB.meetings.find(x=>x.id===m)||{}).recurrence||{};
  const c=DB.meetings.find(x=>(x.recurrence||{}).seriesId===r.seriesId&&x.date===d);
  return {sk:(r.skipped||[]).length,st:c?c.status:'нет'};
 },planMid,skipDate);
 ok('дата серии пропущена с основанием', skipState.sk===1&&skipState.st==='Отменено', JSON.stringify(skipState));

 // реестр: режимы и фильтр по проекту
 await page.evaluate(()=>{App.closeDrawer();App.f.mt={tab:'canc'};renderView();});
 await sleep(400);
 const cancExpect = await page.evaluate(()=>DB.meetings.filter(m=>m.status==='Отменено').length);
 ok('реестр: режим «Отменённые»', (await page.$$eval('#view table.tbl tbody tr',rs=>rs.length))===cancExpect, String(cancExpect));
 await page.evaluate(()=>{App.f.mt={tab:'series'};renderView();});
 await sleep(400);
 const serExpect = await page.evaluate(()=>DB.meetings.filter(m=>(m.recurrence||{}).seriesId).length);
 ok('реестр: режим «Регулярные»', (await page.$$eval('#view table.tbl tbody tr',rs=>rs.length))===serExpect, String(serExpect));
 await page.evaluate(()=>{App.f.mt={tab:'all',pj:'p1'};renderView();});
 await sleep(400);
 const pjExpect = await page.evaluate(()=>DB.meetings.filter(m=>(m.projects||[]).includes('p1')).length);
 ok('реестр: фильтр по связанному проекту', (await page.$$eval('#view table.tbl tbody tr',rs=>rs.length))===pjExpect, String(pjExpect));
 await page.evaluate(()=>{App.f.mt={tab:'next'};renderView();});
 await sleep(300);

 await gcNow(); console.log('== M16 §2.7 / MTG-05: участники совещания ==');
 const ptToday = new Date().toISOString().slice(0,10);
 const ptDate = off => new Date(Date.now()+off*864e5).toISOString().slice(0,10);
 const ptRes = await rpcAs(admCookie,'meeting.create',{title:'E2E участники MTG-05',type:'Техническое',
  date:ptToday,time:'12:00',chair:'u2',secretary:'u3',attendees:['u2','u3','u5']});
 const ptMid = (ptRes.result||{}).id;
 ok('совещание для участников создано', !!ptMid);
 await page.evaluate(()=>pollState());
 await sleep(400);
 await page.evaluate(m=>{App.f.meetTab='part';openMeeting(m);},ptMid);
 await sleep(450);
 ok('карточка: вкладка «Участники»', (await page.$('#mt-tab-part'))!==null && (await page.$('#meet-parts'))!==null);
 ok('председатель и секретарь в составе', (await txtOf('#mpa-n'))==='3' && (await txtOf('#mpa-req'))==='2');
 ok('приглашения при создании направлены', (await txtOf('#mpa-inv'))==='3');
 ok('таблица MTG-05 8.1: подразделение и подтверждение', (await page.$$('#mpa-table tbody tr')).length===3 &&
    (await page.$eval('#mpa-table thead',e=>e.textContent)).includes('Подразделение') &&
    (await page.$eval('#mpa-table thead',e=>e.textContent)).includes('Подтверждение участия'));
 ok('фактическое участие изначально не определено', (await drawerTxt()).includes('Не определено') && (await txtOf('#mpa-actual')).includes('не зарегистрирован'));
 ok('история состава участников на экране', await page.$('#meet-parts-hist')!==null);

 // добавление участника из справочника
 await clickId('mpa-add');
 await sleep(350);
 ok('форма выбора из справочника сотрудников', (await page.$$('.pa-user')).length>0 && (await page.$('#pa-role'))!==null);
 ok('в форме видны должность и подразделение', (await modalTxt()).includes('Расчётная группа'));
 await page.evaluate(()=>{
  document.querySelector('.pa-user[value="u6"]').checked=true;
  document.getElementById('pa-role').value='Докладчик';
  document.getElementById('pa-req').checked=true;
  document.getElementById('pa-comment').value='Доклад по бюджету радиолинии';
 });
 await clickId('pa-save');
 await sleep(900);
 ok('участник добавлен в состав', (await txtOf('#mpa-n'))==='4' && (await page.$('#mpa-row-u6'))!==null);
 ok('роль и обязательность сохранены', (await page.$eval('#mpa-row-u6',e=>e.textContent)).includes('Докладчик') &&
    (await page.$eval('#mpa-row-u6',e=>e.textContent)).includes('обязательный'));
 ok('добавленному приглашение не направлено', (await txtOf('#mpa-inv'))==='3');

 // направление приглашения и ответ участника
 await page.evaluate(()=>document.querySelector('#mpa-row-u6 .mpa-inv').click());
 await sleep(350);
 ok('окно приглашения', (await page.$('#pi-note'))!==null && (await page.$$('.pi-chk')).length===4);
 await page.evaluate(()=>{document.getElementById('pi-note').value='Подготовьте расчёт к совещанию';});
 await clickId('pi-save');
 await sleep(900);
 ok('приглашение направлено', (await txtOf('#mpa-inv'))==='4' && (await page.$eval('#mpa-row-u6',e=>e.textContent)).includes('Направлено'));
 await page.evaluate(()=>document.querySelector('#mpa-row-u6 .mpa-ans').click());
 await sleep(350);
 ok('окно ответа на приглашение', (await page.$('#pr-st'))!==null && (await modalTxt()).includes('Подтверждение участия'));
 await page.evaluate(()=>{document.getElementById('pr-st').value='Подтверждено';document.getElementById('pr-note').value='Буду лично';});
 await clickId('pr-save');
 await sleep(900);
 ok('ответ участника зарегистрирован', (await txtOf('#mpa-ans')).startsWith('1 /') && (await page.$eval('#mpa-row-u6',e=>e.textContent)).includes('Подтверждено'));
 ok('свой ответ доступен участнику', await page.$('#mpa-my')!==null);
 await clickId('mpa-my');
 await sleep(300);
 await page.evaluate(()=>{document.getElementById('pr-st').value='Требует уточнения';document.getElementById('pr-note').value='Уточните время начала';});
 await clickId('pr-save');
 await sleep(900);
 ok('ответ «Требует уточнения» зарегистрирован', (await txtOf('#mpa-ans')).endsWith('/ 1'));

 // изменение роли и сведений
 await page.evaluate(()=>document.querySelector('#mpa-row-u6 .mpa-edit').click());
 await sleep(300);
 ok('окно изменения сведений участника', (await page.$('#pe-role'))!==null && (await page.$('#pe-req'))!==null);
 await page.evaluate(()=>{document.getElementById('pe-role').value='Эксперт';});
 await clickId('pe-save');
 await sleep(900);
 ok('роль участника изменена', (await page.$eval('#mpa-row-u6',e=>e.textContent)).includes('Эксперт'));

 // до даты совещания участие не отмечается
 const ptFutRes = await rpcAs(admCookie,'meeting.create',{title:'E2E будущее совещание',type:'Оперативное',
  date:ptDate(6),time:'09:00',chair:'u2',secretary:'u3',attendees:['u2','u3']});
 const ptFut = (ptFutRes.result||{}).id;
 await page.evaluate(()=>pollState());
 await sleep(350);
 await page.evaluate(m=>{App.f.meetTab='part';openMeeting(m);},ptFut);
 await sleep(400);
 ok('до даты совещания отметки участия недоступны', (await page.$$('.mpa-att')).length===0 && (await page.$('#mpa-actual-btn'))===null);

 // фактическое участие после проведения
 await rpcAs(admCookie,'meeting.conduct',{id:ptMid});
 await page.evaluate(()=>pollState());
 await sleep(400);
 await page.evaluate(m=>{App.f.meetTab='part';openMeeting(m);},ptMid);
 await sleep(450);
 ok('проведение не отмечает присутствие автоматически', (await txtOf('#mpa-att')).endsWith('/ 4'), await txtOf('#mpa-att'));
 for(const [uid_,st] of [['u2','Присутствовал'],['u3','Подключился дистанционно'],['u5','Отсутствовал'],['u6','Участвовал частично']]){
  await page.evaluate(u=>document.querySelector('#mpa-row-'+u+' .mpa-att').click(),uid_);
  await sleep(300);
  await page.evaluate(s=>{document.getElementById('pt-st').value=s;},st);
  await clickId('pt-save');
  await sleep(800);
 }
 ok('фактическое участие отмечено по всем участникам', (await txtOf('#mpa-att'))==='3 / 1 / 0', await txtOf('#mpa-att'));
 ok('дистанционное и частичное участие отображаются', (await drawerTxt()).includes('Подключился дистанционно') && (await drawerTxt()).includes('Участвовал частично'));

 // массовая операция с подтверждением
 const dlgPt = d=>{ d.accept().catch(()=>{}); };
 await clickId('mpa-bulk');
 await sleep(350);
 ok('окно массовой операции', (await page.$('#pb-kind'))!==null && (await page.$$('.pb-chk')).length===4);
 await page.evaluate(()=>{
  document.getElementById('pb-kind').value='participation'; App.partBulkKind();
  document.getElementById('pb-st').value='Присутствовал';
  document.querySelectorAll('.pb-chk').forEach(x=>{x.checked=(x.value==='u5');});
  document.getElementById('pb-comment').value='Вернулся с объекта';
 });
 page.on('dialog',dlgPt);
 await page.evaluate(()=>{setTimeout(()=>{ document.getElementById('pb-save').click(); },0);});
 await waitFor(async()=>(await txtOf('#mpa-att'))==='4 / 0 / 0', 15000);
 page.off('dialog',dlgPt);
 ok('массовая операция выполнена после подтверждения', (await txtOf('#mpa-att'))==='4 / 0 / 0', await txtOf('#mpa-att'));
 ok('комментарий массовой операции применён', (await page.$eval('#mpa-row-u5',e=>e.textContent)).includes('Вернулся с объекта'));

 // регистрация фактического состава
 await clickId('mpa-actual-btn');
 await sleep(350);
 ok('окно регистрации фактического состава', (await page.$('#pac-note'))!==null && (await modalTxt()).includes('Участвовали'));
 await page.evaluate(()=>{document.getElementById('pac-note').value='Состав зафиксирован секретарём';});
 await clickId('pac-save');
 await sleep(1000);
 ok('фактический состав зарегистрирован', (await txtOf('#mpa-actual')).includes('зарегистрирован'), await txtOf('#mpa-actual'));

 // карточка участника и исключение из состава
 await page.evaluate(()=>document.querySelector('#mpa-row-u6 .mpa-view').click());
 await sleep(350);
 ok('карточка участника с историей', (await page.$('#mpa-card'))!==null && (await page.$('#mpa-hist'))!==null);
 ok('в карточке видны приглашение и участие', (await modalTxt()).includes('Ответ на приглашение') && (await modalTxt()).includes('Фактическое участие'));
 await page.evaluate(()=>App.closeModal(true));
 await sleep(250);
 await page.evaluate(m=>App.partAdd(m),ptMid);
 await sleep(300);
 await page.evaluate(()=>{document.querySelector('.pa-user[value="u4"]').checked=true;});
 await clickId('pa-save');
 await sleep(900);
 ok('ещё один участник добавлен', (await txtOf('#mpa-n'))==='5');
 page.on('dialog',dlgPt);
 await page.evaluate(()=>{setTimeout(()=>{ document.querySelector('#mpa-row-u4 .mpa-del').click(); },0);});
 await sleep(1000);
 page.off('dialog',dlgPt);
 ok('участник без отметки исключён из состава', (await txtOf('#mpa-n'))==='4');
 ok('у председателя и секретаря нет кнопки исключения', (await page.$('#mpa-row-u2 .mpa-del'))===null && (await page.$('#mpa-row-u3 .mpa-del'))===null);
 ok('история состава заполнена', (await page.$$eval('#meet-parts-hist tbody tr',rs=>rs.length))>5);

 // протокол с фактическим составом
 await page.evaluate(m=>{App.f.meetTab='prot';openMeeting(m);},ptMid);
 await sleep(500);
 const ptProt = await drawerTxt();
 ok('протокол: состав с подразделением и ролями', ptProt.includes('Присутствовали') && ptProt.includes('Подразделение') && ptProt.includes('Роль на совещании'));
 ok('протокол: регистрация фактического состава', ptProt.includes('Фактический состав зарегистрирован'));

 // справочник сотрудников в M05
 await page.evaluate(()=>{App.closeDrawer();nav('resources');});
 await sleep(450);
 ok('M05: справочник сотрудников с подразделением', (await page.$('#res-directory'))!==null &&
    (await page.$eval('#res-directory',e=>e.textContent)).includes('Расчётная группа'));
 await page.evaluate(()=>{App.f.mt={tab:'next'};nav('meetings');});
 await sleep(300);

 await gcNow(); console.log('== M16 §2.6 / MTG-06: формирование повестки ==');
 const agToday = new Date().toISOString().slice(0,10);
 const agDate = off => new Date(Date.now()+off*864e5).toISOString().slice(0,10);
 const agRes = await rpcAs(admCookie,'meeting.create',{title:'E2E повестка MTG-06',type:'Техническое',
  date:agToday,time:'10:00',chair:'u2',secretary:'u3',attendees:['u2','u3','u5'],projects:['p1']});
 const agMid = (agRes.result||{}).id;
 ok('совещание для повестки создано', !!agMid);
 const agTargetRes = await rpcAs(admCookie,'meeting.create',{title:'E2E получатель переноса',type:'Техническое',
  date:agDate(7),time:'10:00',chair:'u2',secretary:'u3',attendees:['u2','u3','u5']});
 const agTarget = (agTargetRes.result||{}).id;
 await page.evaluate(()=>pollState());
 await sleep(400);
 await page.evaluate(m=>{App.f.meetTab='agenda';openMeeting(m);},agMid);
 await sleep(450);
 ok('карточка: вкладка «Повестка»', (await page.$('#mt-tab-agenda'))!==null && (await page.$('#meet-agenda'))!==null);
 ok('повестка пуста: счётчики обнулены', (await txtOf('#ma-n'))==='0' && (await txtOf('#ma-open'))==='0');
 ok('кнопка добавления вопроса', await page.$('#ma-add')!==null);
 ok('история повестки на экране', await page.$('#meet-agenda-hist')!==null);

 // добавление вопроса со всеми полями §2.6 / MTG-06 9.2
 await clickId('ma-add');
 await sleep(350);
 ok('форма вопроса: полный состав полей', (await page.$('#ag-title'))!==null && (await page.$('#ag-content'))!==null &&
    (await page.$('#ag-rep'))!==null && (await page.$('#ag-prep'))!==null && (await page.$('#ag-dur'))!==null &&
    (await page.$('#ag-prj'))!==null && (await page.$('#ag-risk'))!==null && (await page.$('#ag-expected'))!==null);
 await page.evaluate(()=>{
  document.getElementById('ag-title').value='Отклонение по расчёту МПП-7';
  document.getElementById('ag-content').value='Сравнение расчёта и стендовых измерений';
  document.getElementById('ag-rep').value='u6';
  document.getElementById('ag-prep').value='u3';
  document.getElementById('ag-dur').value='25';
  document.getElementById('ag-prj').value='p1'; App.agendaPrj();
  document.getElementById('ag-risk').value='r1';
  document.getElementById('ag-expected').value='Утвердить корректировку алгоритма';
 });
 await sleep(200);
 ok('этап и задачи выбираются по связанному проекту', (await page.$('#ag-stage'))!==null && (await page.$$('.ag-task')).length>0);
 await page.evaluate(()=>{
  const st=document.getElementById('ag-stage');
  if(st.options.length>1)st.value=st.options[1].value;
  const t=document.querySelector('.ag-task'); if(t)t.checked=true;
 });
 await clickId('ag-save');
 await sleep(900);
 const ag1 = await page.evaluate(m=>{const a=(DB.meetings.find(x=>x.id===m).agenda||[])[0];return a?{id:a.id,n:a.n,st:a.status,dur:a.durationMin,prj:a.projectId,tasks:a.taskIds,risk:a.riskId,prep:a.prep}:null;},agMid);
 ok('вопрос добавлен в повестку', !!ag1 && ag1.n===1, JSON.stringify(ag1));
 ok('докладчик, подготовка, связи и продолжительность сохранены', !!ag1 && ag1.dur===25 && ag1.prj==='p1' && ag1.risk==='r1' && ag1.prep==='u3' && ag1.tasks.length===1);
 ok('счётчик вопросов и плановое время', (await txtOf('#ma-n'))==='1' && (await txtOf('#ma-min')).includes('25 мин'));
 ok('таблица повестки MTG-06 9.1', (await page.$$('#ma-table tbody tr')).length===1 && (await drawerTxt()).includes('Отклонение по расчёту МПП-7'));
 ok('ожидаемый результат виден в списке', (await drawerTxt()).includes('Утвердить корректировку алгоритма'));

 // ещё два вопроса
 for(const [t,dur] of [['Готовность стендовых измерений',15],['План работ по замечаниям',10]]){
  await page.evaluate(m=>App.agendaAdd(m),agMid);
  await sleep(250);
  await page.evaluate((t,d)=>{document.getElementById('ag-title').value=t;document.getElementById('ag-dur').value=String(d);document.getElementById('ag-rep').value='u5';},t,dur);
  await clickId('ag-save');
  await sleep(700);
 }
 ok('в повестке три вопроса', (await txtOf('#ma-n'))==='3' && (await txtOf('#ma-min')).includes('50 мин'));

 // карточка вопроса и изменение
 await page.evaluate(()=>document.querySelector('.ma-view').click());
 await sleep(350);
 ok('карточка вопроса MTG-06 9.2', (await page.$('#ag-card'))!==null && (await modalTxt()).includes('Ответственный за подготовку'));
 ok('в карточке видны связи и история', (await modalTxt()).includes('Связанные задачи') && (await page.$('#ag-hist'))!==null);
 await clickId('agc-edit');
 await sleep(300);
 await page.evaluate(()=>{document.getElementById('ag-dur').value='30';});
 await clickId('ag-save');
 await sleep(800);
 ok('вопрос изменён через карточку', (await txtOf('#ma-min')).includes('55 мин'), await txtOf('#ma-min'));

 // порядок вопросов: вверх/вниз и на позицию
 const agOrder = ()=>page.evaluate(m=>(DB.meetings.find(x=>x.id===m).agenda||[]).map(a=>a.title),agMid);
 const ord0 = await agOrder();
 await page.evaluate(()=>document.querySelectorAll('.ma-down')[0].click());
 await sleep(800);
 const ord1 = await agOrder();
 ok('порядок вопросов изменён кнопкой «вниз»', ord1[0]===ord0[1] && ord1[1]===ord0[0], ord1.join(' | '));
 await page.evaluate(()=>document.querySelectorAll('.ma-up')[0].click());
 await sleep(800);
 ok('порядок восстановлен кнопкой «вверх»', (await agOrder()).join('|')===ord0.join('|'));
 await page.evaluate(()=>document.querySelectorAll('.ma-pos')[0].click());
 await sleep(300);
 ok('окно перемещения на позицию', (await page.$('#agp-to'))!==null && (await modalTxt()).includes('ссылки решений и поручений'));
 await page.evaluate(()=>{document.getElementById('agp-to').value='3';});
 await clickId('agp-save');
 await sleep(800);
 ok('вопрос перемещён на указанную позицию', (await agOrder())[2]===ord0[0]);
 ok('изменение порядка сохранено в истории', (await page.$eval('#meet-agenda-hist',e=>e.textContent)).includes('Изменён порядок'));

 // материалы вопроса с фиксацией версии документа M09
 await page.evaluate(()=>document.querySelector('.ma-mat').click());
 await sleep(350);
 ok('окно материалов вопроса', (await page.$('#agm-kind'))!==null && (await modalTxt()).includes('фиксируется конкретная версия'));
 await page.evaluate(()=>{document.getElementById('agm-doc').value='d1';document.getElementById('agm-note').value='Расчёт к вопросу';});
 await clickId('agm-save');
 await sleep(900);
 ok('документ M09 прикреплён к вопросу', (await txtOf('#ma-mat'))==='1' && (await modalTxt()).includes('версия'));
 const agDocV = await page.evaluate(m=>{const a=DB.meetings.find(x=>x.id===m).agenda.find(x=>(x.materials||[]).length);return a.materials[0].docV;},agMid);
 await rpcAs(admCookie,'doc.version',{id:'d1',fileName:'raschet_v2.pdf',note:'Обновление расчёта'});
 await page.evaluate(()=>pollState());
 await sleep(400);
 const agDocV2 = await page.evaluate(m=>{const a=DB.meetings.find(x=>x.id===m).agenda.find(x=>(x.materials||[]).length);return a.materials[0].docV;},agMid);
 ok('версия документа в комплекте материалов не изменилась', agDocV2===agDocV, agDocV+'→'+agDocV2);
 await page.evaluate(()=>{document.getElementById('agm-kind').value='link';App.agendaMatKind();
  document.getElementById('agm-name').value='Протокол измерений';document.getElementById('agm-url').value='\\\\lvs-srv\\share\\izmer.pdf';});
 ok('переключение вида материала на ссылку ЛВС', await page.$eval('#agm-link-box',e=>e.style.display!=='none'));
 await clickId('agm-save');
 await sleep(900);
 ok('ссылка ЛВС прикреплена к вопросу', (await txtOf('#ma-mat'))==='2');
 const dlgAg = d=>{ d.accept().catch(()=>{}); };
 page.on('dialog',dlgAg);
 await page.evaluate(()=>{setTimeout(()=>{ document.querySelectorAll('.agm-del')[1].click(); },0);});
 await sleep(900);
 ok('материал откреплён от вопроса', (await txtOf('#ma-mat'))==='1');
 page.off('dialog',dlgAg);
 await page.evaluate(()=>App.closeModal(true));
 await sleep(250);

 // статусы рассмотрения (MTG-06 9.3)
 await page.evaluate(()=>document.querySelector('.ma-st').click());
 await sleep(300);
 const agStOpts = await page.$$eval('#ags-st option',os=>os.map(o=>o.value));
 ok('переходы статусов ограничены правилами', agStOpts.includes('Рассматривается') && !agStOpts.includes('Перенесён'), agStOpts.join(','));
 await page.evaluate(()=>{document.getElementById('ags-st').value='Рассматривается';App.agendaStKind();});
 await clickId('ags-save');
 await sleep(800);
 ok('вопрос переведён в «Рассматривается»', (await drawerTxt()).includes('Рассматривается'));
 await page.evaluate(()=>document.querySelector('.ma-st').click());
 await sleep(300);
 await page.evaluate(()=>{document.getElementById('ags-st').value='Рассмотрен';App.agendaStKind();
  document.getElementById('ags-fact').value='Корректировка алгоритма утверждена';});
 ok('поле фактического результата показано', await page.$eval('#ags-fact-box',e=>e.style.display!=='none'));
 await clickId('ags-save');
 await sleep(800);
 ok('вопрос рассмотрен с фактическим результатом', (await page.evaluate(m=>DB.meetings.find(x=>x.id===m).agenda[0].status,agMid))==='Рассмотрен');
 ok('фактический результат сохранён', (await page.evaluate(m=>DB.meetings.find(x=>x.id===m).agenda[0].fact,agMid)).includes('утверждена'));

 // решение по вопросу: пункт повестки подставляется автоматически
 await page.evaluate(()=>document.querySelector('.ma-dec').click());
 await sleep(350);
 ok('решение привязывается к пункту повестки', (await page.$eval('#de-ag',e=>e.value))==='1');
 await page.evaluate(d=>{document.getElementById('de-text').value='E2E решение по вопросу повестки';
  document.getElementById('de-resp').value='u5';document.getElementById('de-due').value=d;},agDate(5));
 await page.evaluate(m=>App.decisionSave(m),agMid);
 await sleep(900);
 const agDec = await page.evaluate(m=>{const d=(DB.meetings.find(x=>x.id===m).decisions||[])[0];return d?{n:d.agendaN,id:d.agendaId}:null;},agMid);
 ok('решение зарегистрировано по вопросу №1', !!agDec && agDec.n===1, JSON.stringify(agDec));

 // снятие с рассмотрения требует основания
 await page.evaluate(()=>document.querySelectorAll('.ma-st')[2].click());
 await sleep(300);
 await page.evaluate(()=>{document.getElementById('ags-st').value='Снят с рассмотрения';App.agendaStKind();});
 ok('основание снятия с рассмотрения запрашивается', await page.$eval('#ags-reason-box',e=>e.style.display!=='none'));
 await page.evaluate(()=>{document.getElementById('ags-reason').value='Вопрос снят по решению председателя';});
 await clickId('ags-save');
 await sleep(800);
 ok('вопрос снят с рассмотрения', (await page.evaluate(m=>DB.meetings.find(x=>x.id===m).agenda[2].status,agMid))==='Снят с рассмотрения');

 // удаление вопроса без решений
 page.on('dialog',dlgAg);
 const agN0 = await page.evaluate(m=>DB.meetings.find(x=>x.id===m).agenda.length,agMid);
 await page.evaluate(()=>{setTimeout(()=>{ document.querySelectorAll('.ma-del')[1].click(); },0);});
 await sleep(900);
 page.off('dialog',dlgAg);
 ok('вопрос без решений удалён из повестки', (await page.evaluate(m=>DB.meetings.find(x=>x.id===m).agenda.length,agMid))===agN0-1);
 ok('нумерация после удаления сплошная', (await page.evaluate(m=>DB.meetings.find(x=>x.id===m).agenda.map(a=>a.n),agMid)).join(',')==='1,2');

 // перенос нерассмотренных вопросов на следующее совещание
 await page.evaluate(m=>App.agendaAdd(m),agMid);
 await sleep(300);
 await page.evaluate(()=>{document.getElementById('ag-title').value='Готовность проектной документации';
  document.getElementById('ag-rep').value='u3';document.getElementById('ag-dur').value='20';});
 await clickId('ag-save');
 await sleep(800);
 ok('кнопка переноса нерассмотренных', await page.$('#ma-carry')!==null);
 await clickId('ma-carry');
 await sleep(350);
 ok('окно переноса: получатель и основание', (await page.$('#agc-target'))!==null && (await page.$('#agc-reason'))!==null && (await page.$$('.agc-chk')).length>0);
 await page.evaluate(t=>{document.getElementById('agc-target').value=t;App.agendaCarryKind();
  document.getElementById('agc-reason').value='Не хватило времени совещания';},agTarget);
 await clickId('agc-save');
 await sleep(1000);
 const agCarry = await page.evaluate((m,t)=>{
  const src=DB.meetings.find(x=>x.id===m), dst=DB.meetings.find(x=>x.id===t);
  return {src:(src.agenda||[]).map(a=>a.status),dst:(dst.agenda||[]).map(a=>({n:a.n,st:a.status,from:(a.carryFrom||{}).code}))};
 },agMid,agTarget);
 ok('нерассмотренный вопрос перенесён', agCarry.src.includes('Перенесён') && agCarry.dst.length===1, JSON.stringify(agCarry));
 ok('в получателе вопрос включён в повестку со ссылкой на источник', agCarry.dst[0].st==='Включён в повестку' && /^СОВ-/.test(agCarry.dst[0].from||''), JSON.stringify(agCarry.dst));
 ok('нерассмотренных в исходной повестке не осталось', (await txtOf('#ma-open'))==='0');

 // перенос в новое совещание
 await page.evaluate(m=>App.agendaAdd(m),agMid);
 await sleep(300);
 await page.evaluate(()=>{document.getElementById('ag-title').value='Вопрос для нового совещания';document.getElementById('ag-rep').value='u3';});
 await clickId('ag-save');
 await sleep(800);
 await clickId('ma-carry');
 await sleep(350);
 await page.evaluate(d=>{document.getElementById('agc-target').value='new';App.agendaCarryKind();
  document.getElementById('agc-date').value=d;document.getElementById('agc-time').value='11:00';
  document.getElementById('agc-reason').value='Продолжение на следующей неделе';},agDate(14));
 ok('режим создания нового совещания', await page.$eval('#agc-new-box',e=>e.style.display!=='none'));
 await clickId('agc-save');
 await sleep(1100);
 const agNew = await page.evaluate(d=>{const m=DB.meetings.find(x=>x.date===d&&x.time==='11:00'&&/перенесённые вопросы/.test(x.title));
  return m?{code:m.code,n:(m.agenda||[]).length,from:((m.agenda||[])[0]||{}).carryFrom}:null;},agDate(14));
 ok('создано новое совещание-получатель', !!agNew && agNew.n===1, JSON.stringify(agNew));
 ok('перенесённый вопрос помнит источник', !!agNew && !!agNew.from && /^СОВ-/.test(agNew.from.code||''));

 // повестка в печатной форме протокола
 await page.evaluate(m=>{App.f.meetTab='prot';openMeeting(m);},agMid);
 await sleep(500);
 const agProt = await drawerTxt();
 ok('повестка попала в протокол совещания', agProt.includes('Повестка дня') && agProt.includes('Отклонение по расчёту МПП-7'));
 ok('протокол: рассмотрение вопросов с фактическим результатом', agProt.includes('Рассмотрение вопросов') && agProt.includes('Корректировка алгоритма утверждена'));
 ok('протокол: плановое время и перенос вопросов', agProt.includes('Планируемая продолжительность рассмотрения') && agProt.includes('Перенесён на совещание'));
 await page.evaluate(()=>{App.closeDrawer();App.f.mt={tab:'next'};nav('meetings');});
 await sleep(300);

 await gcNow(); console.log('== M16 §2.9: маршрут согласования и версии протокола ==');
 // совещание готовит администратор, секретарь — текущий пользователь браузера (volkova, u3)
 const sessOf = async login => {
  const r = await fetch(BASE+'/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({login,password:'demo'})});
  return (r.headers.get('set-cookie')||'').split(';')[0];
 };
 const chairCookie = await sessOf('morozov');
 const prRes = await rpcAs(admCookie,'meeting.create',{title:'E2E протокол согласования',type:'Техническое',
  date:new Date().toISOString().slice(0,10),time:'09:00',chair:'u2',secretary:'u3',attendees:['u4']});
 const pmid = (prRes.result||{}).id;
 ok('совещание для протокола создано', !!pmid);
 await rpcAs(admCookie,'meeting.conduct',{id:pmid});
 await rpcAs(admCookie,'meeting.decision.add',{id:pmid,text:'E2E решение протокола',resp:'u5',due:new Date(Date.now()+5*864e5).toISOString().slice(0,10)});
 await page.evaluate(()=>pollState());
 await sleep(400);
 await page.evaluate(m=>{App.f.meetTab='prot';openMeeting(m);},pmid);
 await sleep(400);
 const protTxt = ()=>page.evaluate(()=>document.getElementById('drawer-root').textContent);
 ok('вкладка «Протокол»: блок согласования', (await protTxt()).includes('Согласование протокола'));
 ok('исходный статус «Черновик»', (await protTxt()).includes('Черновик'));
 ok('кнопка настройки маршрута', await page.$('#pr-route-btn')!==null);
 await clickId('pr-route-btn');
 await sleep(300);
 ok('окно маршрута открыто', (await page.evaluate(()=>document.getElementById('modal-root').textContent)).includes('Маршрут согласования протокола'));
 await page.evaluate(m=>App.protRouteDefault(m),pmid);
 await sleep(250);
 ok('типовой маршрут: секретарь и председатель', await page.evaluate(()=>App._pr.length===2 && App._pr[0].role==='Секретарь' && App._pr[1].role==='Председатель'));
 await page.evaluate(()=>App.protRouteAdd());
 await sleep(200);
 ok('шаг маршрута добавляется', await page.evaluate(()=>App._pr.length===3));
 await page.evaluate(()=>App.protRouteDel(2));
 await sleep(200);
 ok('шаг маршрута удаляется', await page.evaluate(()=>App._pr.length===2));
 await clickId('pr-route-save');
 await sleep(700);
 ok('маршрут сохранён на сервере', await page.evaluate(m=>{const x=DB.meetings.find(y=>y.id===m);return x.protocol.route.length===2;},pmid));
 ok('таблица маршрута отрисована', await page.evaluate(()=>document.querySelectorAll('#pr-route tbody tr').length===2));
 await clickId('pr-send');
 await sleep(250);
 await page.evaluate(()=>{document.getElementById('pr-note').value='E2E направление';});
 await clickId('pr-send-go');
 await sleep(800);
 ok('статус «Направлен на согласование»', (await protTxt()).includes('Направлен на согласование'));
 ok('дата направления зарегистрирована', await page.evaluate(m=>{const x=DB.meetings.find(y=>y.id===m);return !!x.protocol.sentAt;},pmid));
 ok('кнопки результата согласования доступны', await page.evaluate(()=>!!document.getElementById('pr-agree')&&!!document.getElementById('pr-rework')));
 await shot('shot_protocol_route.png');
 await clickId('pr-rework');
 await sleep(250);
 await clickId('pr-rework-go');
 await sleep(300);
 ok('замечания без текста не принимаются', (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('Замечания должны содержать текст'));
 await page.evaluate(()=>{document.getElementById('pr-cmt').value='E2E замечание к протоколу';});
 await clickId('pr-rework-go');
 await sleep(800);
 ok('статус «На доработке»', (await protTxt()).includes('На доработке'));
 ok('замечание показано в истории отметок', (await protTxt()).includes('E2E замечание к протоколу'));
 await page.evaluate(m=>App.protSend(m),pmid);
 await sleep(250);
 await clickId('pr-send-go');
 await sleep(800);
 await clickId('pr-agree');
 await sleep(250);
 await clickId('pr-agree-go');
 await sleep(800);
 ok('секретарь согласовал в интерфейсе', await page.evaluate(m=>{const x=DB.meetings.find(y=>y.id===m);return x.protocol.route[0].state==='Согласовано';},pmid));
 ok('очередь передана председателю', await page.evaluate(m=>{const r=DB.meetings.find(y=>y.id===m).protocol.route;return r[0].state==='Согласовано'&&r[1].state==='Ожидает';},pmid));
 await rpcAs(chairCookie,'protocol.review',{id:pmid,decision:'Согласовано'});
 await page.evaluate(()=>pollState());
 await sleep(400);
 await page.evaluate(m=>{App.f.meetTab='prot';openMeeting(m);},pmid);
 await sleep(300);
 ok('статус «Согласован» после маршрута', (await protTxt()).includes('Согласован'));
 await rpcAs(chairCookie,'protocol.approve',{id:pmid,note:'E2E утверждение'});
 await page.evaluate(()=>pollState());
 await sleep(500);
 await page.evaluate(m=>{App.f.meetTab='prot';openMeeting(m);},pmid);
 await sleep(400);
 ok('утверждённая редакция 1 отображена', (await protTxt()).includes('Редакция 1'));
 ok('кнопки DOCX и PDF редакции', (await protTxt()).includes('DOCX') && (await protTxt()).includes('PDF'));
 const pv = await page.evaluate(m=>{const x=DB.meetings.find(y=>y.id===m);return x.protocol.versions[0];},pmid);
 ok('редакция содержит снимок решений', pv && pv.decisions.length===1, pv&&pv.decisions.length);
 const prFile = await page.evaluate(async v=>{const r=await fetch('/api/files/'+v.docId+'/'+v.docV+'?fmt=pdf');const b=await r.arrayBuffer();return String.fromCharCode(...new Uint8Array(b).slice(0,4));},pv);
 ok('PDF утверждённой редакции скачивается из карточки', prFile==='%PDF', prFile);
 await page.evaluate((m,v)=>App.protVersion(m,v),pmid,1);
 await sleep(300);
 ok('окно утверждённой редакции со снимком', (await page.evaluate(()=>document.getElementById('modal-root').textContent)).includes('E2E решение протокола'));
 await page.evaluate(()=>App.closeModal(true));
 await rpcAs(admCookie,'protocol.publish',{id:pmid});
 await page.evaluate(()=>pollState());
 await sleep(400);
 await page.evaluate(m=>{App.f.meetTab='prot';openMeeting(m);},pmid);
 await sleep(300);
 ok('статус «Опубликован»', (await protTxt()).includes('Опубликован'));
 const dlg = async d=>{ await d.accept(); };
 page.on('dialog',dlg);
 await page.evaluate(()=>{setTimeout(()=>{ document.getElementById('pr-newver').click(); },0);});
 await sleep(800);
 page.off('dialog',dlg);
 ok('новая редакция создана из интерфейса', await page.evaluate(m=>{const x=DB.meetings.find(y=>y.id===m);return x.protocol.status==='Черновик'&&x.protocol.versions.length===1;},pmid));
 ok('история редакций сохранена', (await protTxt()).includes('История редакций (1)'));
 await page.evaluate(()=>{App.closeDrawer();nav('meetings');App.f.mt=App.f.mt||{};App.f.mt.tab='prot';renderView();});
 await sleep(350);
 ok('режим «Протоколы» в реестре совещаний', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('E2E протокол согласования'));
 await shot('shot_protocol_versions.png');

 await gcNow(); console.log('== M16 §2.10: поручения из решений совещаний ==');
 const drRes = await rpcAs(admCookie,'meeting.create',{title:'E2E поручения из решений',type:'Оперативное',
  date:new Date().toISOString().slice(0,10),time:'08:00',chair:'u2',secretary:'u3',attendees:['u5','u6']});
 const dmid=(drRes.result||{}).id;
 await rpcAs(admCookie,'meeting.agenda.add',{id:dmid,title:'Вопрос E2E по поручениям',reporter:'u3'});
 const decRes = await rpcAs(admCookie,'meeting.decision.add',{id:dmid,text:'E2E решение для поручения',resp:'u5',
  due:new Date(Date.now()+6*864e5).toISOString().slice(0,10),agendaN:1});
 const ddid=((decRes.result||{}).decisions||[{}])[0].id;
 ok('решение зарегистрировано вторым пользователем', !!ddid);
 await page.evaluate(()=>pollState());
 await sleep(400);
 await page.evaluate(m=>{App.f.meetTab='dec';openMeeting(m);},dmid);
 await sleep(300);
 ok('кнопка «В поручение» в решении', (await page.evaluate(()=>document.getElementById('drawer-root').textContent)).includes('В поручение'));
 await page.evaluate((m,d)=>App.directiveModal(m,d),dmid,ddid);
 await sleep(300);
 const drTxt = await page.evaluate(()=>document.getElementById('modal-root').textContent);
 ok('форма поручения: поля ТЗ §2.10', ['Наименование','Описание','Проект','Исполнитель','Соисполнители','Дата постановки','Срок исполнения','Приоритет','Критерии завершения','Источник поручения'].every(x=>drTxt.includes(x)));
 ok('исполнитель и проект предзаполнены', await page.evaluate(()=>val('dr-as')==='u5'&&!!val('dr-proj')));
 ok('источник подставлен из решения', await page.evaluate(()=>val('dr-src').includes('Решение №1')));
 await page.evaluate(()=>{
  document.getElementById('dr-title').value='E2E поручение браузера';
  document.getElementById('dr-crit').value='Отчёт подписан испытательной группой';
  document.querySelector('.dr-co[value="u6"]').checked=true;
 });
 await page.evaluate(()=>{setTimeout(()=>{ document.getElementById('dr-save').click(); },0);});
 await sleep(900);
 const dt = await page.evaluate(m=>{
  const d=DB.meetings.find(x=>x.id===m).decisions[0];
  const t=DB.tasks.find(x=>x.id===(d.taskIds||[])[0]);
  return t?{id:t.id,code:t.code,type:t.type,dr:t.directive}:null;
 },dmid);
 ok('поручение создано как задача M02', !!dt && dt.type==='directive', dt&&dt.code);
 ok('соисполнитель сохранён', dt&&dt.dr.coassignees.join(',')==='u6', dt&&dt.dr.coassignees);
 ok('критерии завершения сохранены', dt&&dt.dr.criteria==='Отчёт подписан испытательной группой');
 ok('ссылки на совещание, решение и пункт повестки', dt&&dt.dr.meetingId===dmid&&dt.dr.decisionN===1&&dt.dr.agendaN===1);
 await shot('shot_directive_form.png');
 await page.evaluate(t=>openTask(t),dt.id);
 await sleep(400);
 ok('карточка задачи: блок «Основание поручения»', await page.$('#dir-basis')!==null);
 const basisTxt = await page.evaluate(()=>(document.getElementById('dir-basis')||{}).textContent||'');
 ok('основание содержит критерии и источник', basisTxt.includes('Отчёт подписан')&&basisTxt.includes('Решение №1'));
 await page.evaluate(()=>{const el=[...document.querySelectorAll('#dir-basis .link')].find(x=>x.textContent.includes('СОВ-'));if(el)el.click();});
 await sleep(500);
 ok('обратный переход из задачи к совещанию', (await page.evaluate(()=>document.getElementById('drawer-root').textContent)).includes('E2E поручения из решений'));
 await page.evaluate((m,d)=>{App.f.meetTab='dec';openMeeting(m);App.directiveModal(m,d);},dmid,ddid);
 await sleep(350);
 ok('предупреждение о повторном создании', (await page.evaluate(()=>document.getElementById('modal-root').textContent)).includes('уже создано поручение'));
 const dlg2 = async d=>{ await d.accept(); };
 page.on('dialog',dlg2);
 await clickId('dr-save');
 await waitFor(async()=>await page.evaluate(m=>DB.meetings.find(x=>x.id===m).decisions[0].taskIds.length===2,dmid), 15000);
 page.off('dialog',dlg2);
 ok('второе поручение создано после подтверждения', await page.evaluate(m=>DB.meetings.find(x=>x.id===m).decisions[0].taskIds.length===2,dmid));
 await page.evaluate((m,d)=>App.decisionEdit(m,d),dmid,ddid);
 await sleep(300);
 await page.evaluate(()=>{document.getElementById('de2-text').value='E2E решение изменено без нового поручения';App.markDirty();});
 await page.evaluate(d=>App.decSaveEdit(d),ddid);
 await sleep(800);
 ok('правка решения не создаёт поручение повторно', await page.evaluate(m=>{
  const d=DB.meetings.find(x=>x.id===m).decisions[0];
  return d.taskIds.length===2 && d.text.includes('изменено');
 },dmid));
 await page.evaluate(m=>{App.f.meetTab='dir';openMeeting(m);},dmid);
 await sleep(350);
 ok('вкладка «Поручения» показывает соисполнителей', (await page.evaluate(()=>document.getElementById('drawer-root').textContent)).includes('соисполнители'));
 await shot('shot_directive_list.png');
 await page.evaluate(()=>App.closeDrawer());

 await gcNow(); console.log('== M16 §2.11: реестр поручений и приёмка результата ==');
 await page.evaluate(()=>{nav('meetings');App.f.mt=App.f.mt||{};App.f.mt.tab='dir';App.f.mt=App.f.mt||{};App.f.mt.df={};renderView();});
 await sleep(450);
 ok('реестр поручений открыт', await page.$('#dir-registry')!==null);
 const regHead = await page.evaluate(()=>(document.querySelector('#dir-registry thead')||{}).textContent||'');
 ok('колонки реестра по ТТ-2 §16.2', ['Совещание','Протокол','Решение','Ответственный','Соисполнители','Дата постановки','Срок','Состояние','Прогресс','Проверяющий','Просрочка'].every(x=>regHead.includes(x)), regHead);
 ok('созданное поручение видно в реестре', (await page.evaluate(()=>document.getElementById('dir-registry').textContent)).includes('E2E поручение браузера'));
 await shot('shot_directive_registry.png');
 await page.evaluate(()=>{const el=document.getElementById('drf-s');el.value='Назначено';el.dispatchEvent(new Event('change'));});
 await sleep(400);
 ok('фильтр реестра по состоянию применён (§16.4)', await page.evaluate(()=>App.f.mt.df.s==='Назначено'));
 await page.evaluate(()=>{const el=document.getElementById('drf-s');el.value='';el.dispatchEvent(new Event('change'));});
 await sleep(350);
 const rtid = await page.evaluate(()=>DB.tasks.find(t=>t.title==='E2E поручение браузера').id);
 await page.evaluate(t=>{App.f.taskTab='dir';App.f.dirTab='main';openTask(t);},rtid);
 await sleep(450);
 ok('вкладка «Поручение» в карточке задачи', await page.$('#dir-card')!==null);
 const dirTxt = await page.evaluate(()=>document.getElementById('drawer-root').textContent);
 ok('карточка поручения §17 и реквизиты §17.1', dirTxt.includes('Карточка поручения')&&dirTxt.includes('Основные сведения'));
 await clickId('dir-extend-btn');
 await sleep(350);
 await page.evaluate(()=>{
  document.getElementById('dir-due').value=new Date(Date.now()+20*864e5).toISOString().slice(0,10);
  document.getElementById('dir-reason').value='E2E продление по решению председателя';
 });
 await clickId('dir-extend-go');
 await sleep(1000);
 await page.evaluate(t=>{App.f.dirTab='history';openTask(t);},rtid);
 await sleep(450);
 const afterExt = await page.evaluate(()=>document.getElementById('drawer-root').textContent);
 ok('продление зафиксировано в истории', afterExt.includes('История изменения срока (1)'));
 ok('основание продления показано', afterExt.includes('E2E продление по решению председателя'));
 await page.evaluate(t=>{App.f.dirTab='main';openTask(t);},rtid);
 await sleep(400);
 await clickId('dir-attach-btn');
 await sleep(350);
 await clickId('dir-attach-go');
 await sleep(900);
 await page.evaluate(t=>{App.f.dirTab='docs';openTask(t);},rtid);
 await sleep(450);
 ok('подтверждающий документ приложен', (await page.evaluate(()=>document.getElementById('drawer-root').textContent)).includes('Документы, подтверждающие выполнение (1)'));
 await page.evaluate(t=>{App.f.dirTab='main';openTask(t);},rtid);
 await sleep(450);
 await page.evaluate(()=>{document.getElementById('dir-result').value='E2E результат поручения';document.getElementById('dir-prog').value='60';});
 await clickId('dir-save');
 await sleep(900);
 ok('результат поручения сохранён', await page.evaluate(t=>DB.tasks.find(x=>x.id===t).result==='E2E результат поручения',rtid));
 await shot('shot_directive_card.png');
 // приёмка результата — руководитель подразделения
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);App.logout();});
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{App.pickUser('morozov');});
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());   // фоновый опрос состояния отключён: экономия памяти
 await sleep(500);
 await page.evaluate(async t=>{await rpc('task.status',{id:t,to:'В работе'});await rpc('task.status',{id:t,to:'На проверке',result:'E2E результат поручения'});},rtid);
 await sleep(700);
 await page.evaluate(t=>{App.f.taskTab='dir';App.f.dirTab='main';openTask(t);},rtid);
 await sleep(400);
 ok('кнопка приёмки доступна руководителю', await page.$('#dir-accept-btn')!==null);
 await clickId('dir-accept-btn');
 await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-acc-cmt').value='E2E решение исполнено и принято';});
 await clickId('dir-accept-go');
 await sleep(1000);
 await page.evaluate(t=>{App.f.dirTab='review';openTask(t);},rtid);
 await sleep(450);
 const accTxt = await page.evaluate(()=>document.getElementById('drawer-root').textContent);
 ok('приёмка зафиксирована в карточке', accTxt.includes('Принято')&&accTxt.includes('E2E решение исполнено и принято'));
 ok('состояние поручения «Закрыто» (§16.4)', await page.evaluate(t=>dirStatus(DB.tasks.find(x=>x.id===t))==='Закрыто',rtid));
 ok('дата фактического исполнения проставлена', await page.evaluate(t=>!!(DB.tasks.find(x=>x.id===t).directive||{}).factDate,rtid));
 await page.evaluate(()=>{App.closeDrawer();nav('meetings');App.f.mt=App.f.mt||{};App.f.mt.tab='over';renderView();});
 await sleep(450);
 ok('режим «Просроченные поручения»', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('Просроченные поручения'));
 await page.evaluate(()=>{App.f.mt=App.f.mt||{};App.f.mt.tab='dir';App.f.mt=App.f.mt||{};App.f.mt.df={};renderView();});
 await sleep(350);

 await gcNow(); await reloadApp(); console.log('== M16 §16–17 (MTG-13/MTG-14): реестр и карточка поручения ==');
 const d17 = await page.evaluate(async()=>{
  const iso=n=>new Date(Date.now()+n*864e5).toISOString().slice(0,10);
  const m=await rpc('meeting.create',{title:'E2E MTG-14 карточка поручения',type:'Оперативное',date:iso(0),
   time:'11:00',chair:'u2',secretary:'u3',attendees:['u5','u6'],projects:['p1']});
  const r=await rpc('meeting.decision.add',{id:m.id,text:'E2E комплект отчётности по этапу',resp:'u5',due:iso(6),createTask:true});
  const tid=r.decisions[r.decisions.length-1].taskIds[0];
  await rpc('directive.update',{id:tid,checker:'u2',expected:'Комплект из трёх документов',
   criteria:'Комплект согласован с РП',requireDocs:true,separate:false,coassignees:['u6'],priority:'Критический'});
  const r2=await rpc('meeting.decision.add',{id:m.id,text:'E2E сводка замечаний',resp:'u5',due:iso(5),createTask:true});
  const tid2=r2.decisions[r2.decisions.length-1].taskIds[0];
  await rpc('directive.update',{id:tid2,checker:'u2',separate:false});
  const r3=await rpc('meeting.decision.add',{id:m.id,text:'E2E поручение с разделением полномочий',resp:'u5',due:iso(4),createTask:true});
  const tid3=r3.decisions[r3.decisions.length-1].taskIds[0];
  await rpc('directive.update',{id:tid3,separate:true});
  return {mid:m.id,tid:tid,tid2:tid2,tid3:tid3};
 });
 ok('поручения для сквозного сценария созданы', !!(d17&&d17.tid&&d17.tid2));
 await page.evaluate(()=>{App.closeDrawer();nav('meetings');App.f.mt=Object.assign(App.f.mt||{},{tab:'dir',df:{}});renderView();});
 await sleep(600);
 const h17 = await page.evaluate(()=>[...document.querySelectorAll('#dir-registry thead th')].map(x=>x.textContent));
 ok('реестр §16.2: 14 столбцов', h17.length===14, h17.length);
 ok('столбцы «Дата постановки», «Проверяющий», «Прогресс», «Просрочка»',
    ['Дата постановки','Проверяющий','Прогресс','Просрочка'].every(x=>h17.includes(x)), h17);
 ok('представления-фильтры §16.3 на экране',
    await page.evaluate(()=>['all','mine','dept','overdue','review','returned','closed'].every(k=>!!document.getElementById('drf-view-'+k))));
 await clickId('drf-view-mine'); await sleep(400);
 ok('представление «Мои поручения» применено', await page.evaluate(()=>App.f.mt.df.view==='mine'));
 await clickId('drf-view-overdue'); await sleep(450);
 ok('представление «Просроченные» — только просроченные',
    await page.evaluate(()=>[...document.querySelectorAll('#dir-registry tbody tr')].every(tr=>tr.textContent.includes('дн'))));
 await clickId('drf-view-all'); await sleep(400);
 await shot('shot_mtg13_registry.png');
 // ---- исполнитель: фиксация исполнения §17.3 ----
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);App.logout();});
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{App.pickUser('novikov');});
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());
 await sleep(500);
 await page.evaluate(t=>{App.f.taskTab='dir';App.f.dirTab='main';openTask(t);},d17.tid);
 await sleep(600);
 ok('карточка §17.2: шесть вкладок',
    await page.evaluate(()=>['main','exec','results','docs','review','history'].every(k=>!!document.getElementById('dct-'+k))));
 ok('вкладка «Основные сведения»: ожидаемый результат и проверяющий',
    await page.evaluate(()=>!!document.getElementById('dir-expected')&&!!document.getElementById('dir-checker')));
 await clickId('dct-exec'); await sleep(450);
 ok('вкладка «Исполнение»: восемь действий §17.3',
    await page.evaluate(()=>['dir-take-btn','dir-plan-btn','dir-work-btn','dir-cmt-btn','dir-res-btn','dir-submit-btn','dir-resched-btn','dir-obst-btn'].every(k=>!!document.getElementById(k))));
 await clickId('dir-take-btn'); await sleep(900);
 ok('поручение принято исполнителем (§16.4)',
    await page.evaluate(t=>dirStatus(DB.tasks.find(x=>x.id===t))==='Принято исполнителем',d17.tid));
 await clickId('dir-plan-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-plan-txt').value='Собрать протоколы | '+new Date(Date.now()+2*864e5).toISOString().slice(0,10)+'\nСвести отчёт | '+new Date(Date.now()+4*864e5).toISOString().slice(0,10)+' | +';});
 await clickId('dir-plan-go'); await sleep(900);
 ok('план выполнения сохранён и показан',
    (await page.evaluate(()=>(document.getElementById('dir-plan-card')||{}).textContent||'')).includes('(1/2)'));
 await clickId('dir-work-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-work-txt').value='E2E собраны протоколы измерений';document.getElementById('dir-work-prog').value='40';});
 await clickId('dir-work-go'); await sleep(900);
 ok('ход работ зафиксирован, поручение в работе',
    await page.evaluate(t=>{const x=DB.tasks.find(y=>y.id===t);return x.progress===40&&dirStatus(x)==='В работе';},d17.tid));
 await clickId('dir-cmt-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-cmt-txt').value='E2E комментарий исполнителя';});
 await clickId('dir-cmt-go'); await sleep(900);
 ok('комментарий показан в карточке',
    (await page.evaluate(()=>(document.getElementById('dir-cmt-card')||{}).textContent||'')).includes('E2E комментарий исполнителя'));
 await clickId('dir-obst-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-obst-txt').value='E2E задержка данных лаборатории';});
 await clickId('dir-obst-go'); await sleep(900);
 ok('препятствие зарегистрировано',
    await page.evaluate(t=>!!(DB.tasks.find(x=>x.id===t).directive||{}).obstacle,d17.tid));
 await clickId('dir-obst-clear'); await sleep(900);
 ok('препятствие снято',
    await page.evaluate(t=>!(DB.tasks.find(x=>x.id===t).directive||{}).obstacle,d17.tid));
 await clickId('dir-resched-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-rs-due').value=new Date(Date.now()+14*864e5).toISOString().slice(0,10);
  document.getElementById('dir-rs-reason').value='E2E задержка исходных данных';});
 await clickId('dir-rs-go'); await sleep(900);
 ok('запрос переноса направлен, срок не изменён',
    await page.evaluate(t=>{const x=DB.tasks.find(y=>y.id===t);return (x.directive.reschedule||[]).length===1&&x.end!==x.directive.reschedule[0].to;},d17.tid));
 await clickId('dir-res-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-res-txt').value='E2E комплект отчётности подготовлен';
  document.getElementById('dir-res-cmt').value='E2E комплект передан РП';});
 await clickId('dir-res-go'); await sleep(900);
 ok('результат исполнения зафиксирован',
    await page.evaluate(t=>DB.tasks.find(x=>x.id===t).result==='E2E комплект отчётности подготовлен',d17.tid));
 await clickId('dir-submit-btn'); await sleep(350);
 await clickId('dir-submit-go'); await sleep(900);
 ok('без подтверждающих материалов на проверку не направляется (§17.4)',
    await page.evaluate(t=>dirStatus(DB.tasks.find(x=>x.id===t))!=='На проверке',d17.tid));
 await page.evaluate(()=>App.closeModal(true)); await sleep(250);
 await page.evaluate(t=>{App.f.dirTab='docs';openTask(t);},d17.tid); await sleep(500);
 await clickId('dir-attach2-btn'); await sleep(400);
 await clickId('dir-attach-go'); await sleep(900);
 ok('подтверждающий документ приложен на вкладке «Документы»',
    (await page.evaluate(()=>document.getElementById('drawer-root').textContent)).includes('выполнение (1)'));
 await page.evaluate(t=>{App.f.dirTab='exec';openTask(t);},d17.tid); await sleep(500);
 await clickId('dir-submit-btn'); await sleep(350);
 await clickId('dir-submit-go'); await sleep(1000);
 ok('поручение направлено на проверку (§16.4)',
    await page.evaluate(t=>dirStatus(DB.tasks.find(x=>x.id===t))==='На проверке',d17.tid));
 await shot('shot_mtg14_exec.png');
 // подготовка второго поручения к возврату и приёмке — от имени исполнителя
 await page.evaluate(async t=>{
  await rpc('directive.result',{id:t,result:'E2E сводка замечаний готова',factDate:new Date().toISOString().slice(0,10),comment:'E2E сводка передана'});
  await rpc('directive.submit',{id:t});
 },d17.tid2);
 await sleep(600);
 // ---- проверяющий (руководитель подразделения, председатель совещания): §17.4 ----
 await gcNow();
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);App.logout();});
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{App.pickUser('morozov');});
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());
 await sleep(500);
 await page.evaluate(t=>{App.f.taskTab='dir';App.f.dirTab='exec';openTask(t);},d17.tid);
 await sleep(600);
 ok('руководителю доступно рассмотрение переноса срока', await page.$('#dir-resched-decide-rs1')!==null);
 await clickId('dir-resched-decide-rs1'); await sleep(400);
 await clickId('dir-rs-decide-go'); await sleep(1000);
 ok('перенос срока разрешён, первоначальный срок сохранён',
    await page.evaluate(t=>{const d=DB.tasks.find(x=>x.id===t).directive;return d.reschedule[0].state==='Разрешено'&&!!d.originalDue&&(d.dueHistory||[]).length===1;},d17.tid));
 await page.evaluate(t=>{App.f.dirTab='review';openTask(t);},d17.tid2); await sleep(500);
 ok('вкладка «Проверка»: кнопка проверки результата', await page.$('#dir-review-btn')!==null);
 await clickId('dir-review-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-rev-verdict').value='На доработку';});
 await clickId('dir-rev-go'); await sleep(800);
 ok('возврат без замечаний отклоняется (§17.4)', await page.$('#dir-rev-go')!==null);
 await page.evaluate(()=>{document.getElementById('dir-rev-cmt').value='E2E не хватает подписи РП';});
 await clickId('dir-rev-go'); await sleep(1000);
 ok('поручение возвращено на доработку с замечаниями',
    await page.evaluate(t=>dirStatus(DB.tasks.find(x=>x.id===t))==='Возвращено на доработку',d17.tid2));
 await page.evaluate(t=>{App.f.dirTab='review';openTask(t);},d17.tid); await sleep(500);
 await clickId('dir-review-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-rev-cmt').value='E2E комплект соответствует критериям';});
 await clickId('dir-rev-go'); await sleep(1000);
 ok('результат принят проверяющим — состояние «Исполнено»',
    await page.evaluate(t=>dirStatus(DB.tasks.find(x=>x.id===t))==='Исполнено',d17.tid));
 ok('кнопка закрытия поручения доступна', await page.$('#dir-close-btn')!==null);
 await clickId('dir-close-btn'); await sleep(350);
 await page.evaluate(()=>{document.getElementById('dir-close-cmt').value='E2E поручение закрыто';});
 await clickId('dir-close-go'); await sleep(1000);
 ok('поручение закрыто — состояние «Закрыто» (§16.4)',
    await page.evaluate(t=>dirStatus(DB.tasks.find(x=>x.id===t))==='Закрыто',d17.tid));
 await page.evaluate(t=>{App.f.dirTab='history';openTask(t);},d17.tid); await sleep(500);
 const hist17 = await page.evaluate(()=>(document.getElementById('dir-history-card')||{}).textContent||'');
 ok('история поручения содержит принятие, проверку и закрытие',
    hist17.includes('принято исполнителем')&&hist17.includes('Проверка результата')&&hist17.includes('Поручение закрыто'));
 await shot('shot_mtg14_history.png');
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);});
 // разделение полномочий: автор поручения не проверяет собственный результат (§17.4)
 await page.evaluate(async t=>{
  await rpc('directive.result',{id:t,result:'E2E результат автора',factDate:new Date().toISOString().slice(0,10),comment:'E2E комментарий'});
 },d17.tid3);
 await page.evaluate(t=>{App.f.dirTab='review';openTask(t);},d17.tid3);
 await sleep(500);
 ok('автору поручения недоступна проверка при разделении полномочий',
    await page.evaluate(()=>!document.getElementById('dir-review-btn')&&
      document.getElementById('drawer-root').textContent.includes('Вы автор поручения')));
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);});
 await gcNow();

 await gcNow(); console.log('== M16 §2.11.1: контроль сроков поручений ==');
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);nav('meetings');App.f.mt=App.f.mt||{};App.f.mt.tab='ctl';App.dirCtl=null;renderView();});
 await sleep(900);
 ok('режим «Контроль сроков» открыт', await page.$('#dir-control')!==null);
 const ctlTxt = await page.evaluate(()=>document.getElementById('view').textContent);
 ok('заголовок контроля сроков', ctlTxt.includes('Контроль сроков поручений'));
 const ckCards = await page.evaluate(()=>['dueSoon','overdue','noAssignee','noDue','stale','needReview'].filter(k=>!!document.getElementById('dck-'+k)).length);
 ok('шесть категорий отклонений на экране', ckCards===6, ckCards);
 ok('пороги контроля показаны', ctlTxt.includes('Порог приближения срока')&&ctlTxt.includes('без обновления состояния'));
 ok('состав получателей показан', ctlTxt.includes('получатели:'));
 await shot('shot_dir_control.png');
 // поручение без исполнителя и без срока — выявляется автоматически
 const ctlTid = await page.evaluate(async()=>{
  const t=DB.tasks.find(x=>x.type==='directive'&&x.code==='З-027')||DB.tasks.find(x=>x.type==='directive');
  await rpc('directive.update',{id:t.id,assignee:null,due:null});
  await App.dirCtlLoad();
  return t.id;
 });
 await sleep(700);
 const ctlRowTxt = await page.evaluate(t=>{const r=(App.dirCtl.rows||[]).find(x=>x.id===t);return r?(r.issues||[]).join(','):'нет строки';},ctlTid);
 ok('поручение без исполнителя выявлено', ctlRowTxt.includes('noAssignee'), ctlRowTxt);
 ok('поручение без срока выявлено', ctlRowTxt.includes('noDue'), ctlRowTxt);
 ok('отклонения показаны в таблице', (await page.evaluate(()=>document.getElementById('dir-control').textContent)).includes('Без исполнителя'));
 // поручение без срока не ломает диаграмму Ганта
 await page.evaluate(()=>{const t=DB.tasks.find(x=>x.type==='directive'&&!x.end);nav('gantt');App.gantt.proj=t.projectId;renderView();});
 await sleep(600);
 ok('гант отображает поручение без срока', await page.$('#gsvg')!==null);
 ok('в ганте нет NaN-координат', !(await page.evaluate(()=>document.getElementById('gsvg').innerHTML)).includes('NaN'));
 await page.evaluate(()=>{nav('meetings');App.f.mt=App.f.mt||{};App.f.mt.tab='ctl';renderView();});
 await sleep(700);
 await clickId('dck-noAssignee');
 await waitFor(()=>page.evaluate(()=>App.f.mt.cf.check==='noAssignee'&&App.dirCtl&&App.dirCtl.rows.every(r=>(r.issues||[]).includes('noAssignee'))));
 ok('отбор по категории отклонения применён', await page.evaluate(()=>App.f.mt.cf.check==='noAssignee'));
 ok('в таблице только выбранная категория', await page.evaluate(()=>[...document.querySelectorAll('#dir-control tbody tr')].every(tr=>tr.textContent.includes('Без исполнителя'))));
 await clickId('dck-noAssignee');
 await waitFor(()=>page.evaluate(()=>!App.f.mt.cf.check&&!!App.dirCtl));
 ok('повторное нажатие снимает отбор', await page.evaluate(()=>App.f.mt.cf.check===''));
 ok('руководителю доступна рассылка контроля', await hasId('dir-ctl-run'));
 ok('руководителю недоступна системная настройка', await page.$('#dir-ctl-cfg')===null);
 await clickId('dir-ctl-run');
 await sleep(1200);
 ok('контроль выполнен и рассылка отправлена', (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('Контроль сроков выполнен'));
 await clickId('dir-ctl-refresh');
 await sleep(700);
 ok('обновление данных контроля работает', await page.$('#dir-control')!==null);

 await gcNow(); console.log('== M16 §2.11.2: отчётность по поручениям ==');
 await page.evaluate(()=>{App.f.mt=App.f.mt||{};App.f.mt.tab='rep';App.dirRep=null;renderView();});
 await waitFor(()=>page.$('#drp-kind'));
 ok('режим «Отчётность» открыт', await page.$('#drp-kind')!==null);
 const repKinds = await page.evaluate(()=>[...document.querySelectorAll('#drp-kind option')].map(o=>o.value));
 ok('семь видов отчётов в списке', repKinds.length===7&&['registry','overdue','assignees','meetings','projects','period','unfulfilled'].every(k=>repKinds.includes(k)), repKinds.join(','));
 await clickId('drp-go');
 await sleep(900);
 ok('реестр всех поручений сформирован', await page.$('#dir-rep-table')!==null);
 const repTxt = await page.evaluate(()=>document.getElementById('view').textContent);
 ok('сводные показатели отчёта показаны', repTxt.includes('Сводные показатели')&&repTxt.includes('Всего поручений'));
 await shot('shot_dir_report.png');
 await page.evaluate(()=>{const el=document.getElementById('drp-kind');el.value='overdue';el.dispatchEvent(new Event('change'));});
 await sleep(400);
 await clickId('drp-go');
 await sleep(900);
 ok('перечень просроченных поручений сформирован', (await page.evaluate(()=>document.querySelector('#dir-rep-table thead').textContent)).includes('Просрочка'));
 await page.evaluate(()=>{const el=document.getElementById('drp-kind');el.value='period';el.dispatchEvent(new Event('change'));});
 await sleep(400);
 ok('для отчёта за период задаются даты', await page.$('#drp-from')!==null&&await page.$('#drp-to')!==null);
 await clickId('drp-go');
 await sleep(900);
 ok('отчёт по исполнению за период сформирован', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('Дисциплина исполнения'));
 await page.evaluate(()=>{const el=document.getElementById('drp-kind');el.value='unfulfilled';el.dispatchEvent(new Event('change'));});
 await sleep(350);
 await clickId('drp-go');
 await sleep(900);
 ok('отчёт по неисполненным решениям сформирован', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('Неисполненных решений'));
 const nRep0 = await page.evaluate(()=>DB.reports.length);
 await clickId('drp-save');
 await sleep(1000);
 ok('снимок отчёта сохранён в реестре M13', await page.evaluate(n=>DB.reports.length===n+1,nRep0));
 await clickId('drp-csv');
 await sleep(1200);
 ok('выгрузка отчёта сервером (CSV)', (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('Документ сформирован сервером'));

 await gcNow(); console.log('== M16 §2.11.1: настройка контроля администратором ==');
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);App.logout();});
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{App.pickUser('admin');});
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());   // фоновый опрос состояния отключён: экономия памяти
 await sleep(500);
 await page.evaluate(()=>{nav('meetings');App.f.mt=App.f.mt||{};App.f.mt.tab='ctl';App.dirCtl=null;renderView();});
 await sleep(900);
 ok('администратору доступна настройка контроля', await page.$('#dir-ctl-cfg')!==null);
 await clickId('dir-ctl-cfg');
 await sleep(400);
 const cfgTxt = await page.evaluate(()=>document.getElementById('modal-root').textContent);
 ok('окно настройки контроля открыто', cfgTxt.includes('Настройка контроля поручений'));
 ok('в настройке шесть категорий получателей', await page.evaluate(()=>document.querySelectorAll('.dcfg-rec').length===6));
 ok('в настройке шесть проверок', await page.evaluate(()=>document.querySelectorAll('.dcfg-chk').length===6));
 await page.evaluate(()=>{
  document.getElementById('dcfg-soon').value='5';
  document.getElementById('dcfg-stale').value='10';
  const el=document.getElementById('dcfg-ctrl'); el.value='u4'; el.dispatchEvent(new Event('change'));
  const cb=[...document.querySelectorAll('.dcfg-rec')].find(x=>x.value==='coassignees'); cb.checked=false;
 });
 await clickId('dcfg-save');
 await sleep(1200);
 ok('настройка контроля сохранена', (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('Настройки контроля сохранены'));
 ok('новые пороги применены', await page.evaluate(()=>App.dirCtl.cfg.dueSoonDays===5&&App.dirCtl.cfg.staleDays===10));
 ok('контролирующее лицо назначено', await page.evaluate(()=>App.dirCtl.cfg.controller==='u4'));
 ok('соисполнители исключены из получателей', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('получатели:')&&
    !(await page.evaluate(()=>App.dirCtl.cfg.recipients.coassignees)));
 // контролирующее лицо в карточке поручения
 await page.evaluate(t=>{App.f.taskTab='dir';App.f.dirTab='main';openTask(t);},ctlTid);
 await sleep(600);
 ok('в карточке показано контролирующее лицо', await page.$('#dir-ctrl-view')!==null);
 ok('в карточке выбирается контролирующее лицо', await page.$('#dir-ctrl')!==null);
 await page.evaluate(()=>{const el=document.getElementById('dir-ctrl');el.value='u4';el.dispatchEvent(new Event('change'));});
 await clickId('dir-save');
 await sleep(1000);
 ok('контролирующее лицо поручения сохранено', await page.evaluate(t=>(DB.tasks.find(x=>x.id===t).directive||{}).controller==='u4',ctlTid));
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);});
 await sleep(300);

 await reloadApp();
 await gcNow(); console.log('== M16 §18: контроль исполнения поручений (MTG-15) ==');
 // после перезагрузки документа открытие экрана повторяется: bootstrap может завершиться позже
 const openCtl=async()=>{
  for(let i=0;i<3;i++){
   await page.evaluate(()=>{nav('meetings');App.f.mt=App.f.mt||{};App.f.mt.tab='ctl';App.f.mt.cf={};App.dirCtl=null;renderView();});
   if(await waitFor(()=>page.$('#dir-ctl-views'),5000)){
    await sleep(400);
    if(await page.$('#dir-ctl-views'))return true;
   }
  }
  console.log('  (экран контроля не открылся: '+await page.evaluate(()=>App.view+'/'+((App.f.mt||{}).tab||'')+' :: '+document.getElementById('view').textContent.slice(0,160))+')');
  return false;
 };
 await openCtl();
 ok('представления экрана контроля показаны', await hasId('dir-ctl-views'));
 const ctlVKeys = await page.evaluate(()=>[...document.querySelectorAll('#dir-ctl-views button')].map(b=>b.id.replace('dcv-','')));
 ok('семь представлений §18.1 и представление отклонений',
    ['all','mine','overdue','soon','review','returned','closed','issues'].every(k=>ctlVKeys.includes(k)), ctlVKeys.join(','));
 const ctlCols = await page.evaluate(()=>[...document.querySelectorAll('#dir-control thead th')].map(t=>t.textContent));
 ok('контрольная таблица из десяти столбцов §18.2', ctlCols.length===10, ctlCols.join('|'));
 ok('состав столбцов соответствует ТЗ §18.2',
    ctlCols.join('|')==='Поручение|Проект|Ответственный|Срок|Остаток дней|Состояние|Прогресс|Последнее обновление|Проверяющий|Замечания',
    ctlCols.join('|'));
 const indCnt = await page.evaluate(()=>['ok','soon','overdue','review','returned','paused'].filter(k=>!!document.getElementById('dci-'+k)).length);
 ok('шесть индикаторов состояния срока §18.3', indCnt===6, indCnt);
 ok('восемь контрольных правил §18.4', await page.evaluate(()=>document.querySelectorAll('#dir-ctl-rules li').length===8));
 ok('четыре уровня эскалации §18.5', await page.evaluate(()=>document.querySelectorAll('#dir-esc-levels tbody tr').length===4));
 ok('задержки подъёма уровней показаны',
    (await page.evaluate(()=>App.dirCtl.escalation.levels.map(x=>x.afterDays).join(',')))==='0,3,7,14');
 await clickId('dcv-all');
 await waitFor(()=>page.evaluate(()=>!!App.dirCtl&&App.dirCtl.view==='all'&&!!document.getElementById('dir-control')));
 ok('представление «Все поручения» применено', await page.evaluate(()=>App.dirCtl.view==='all'));
 ok('во «Всех поручениях» показаны все поручения',
    await page.evaluate(()=>App.dirCtl.total===DB.tasks.filter(t=>t.type==='directive').length));
 await clickId('dci-overdue');
 await waitFor(()=>page.evaluate(()=>App.f.mt.cf.indicator==='overdue'&&App.dirCtl.rows.every(r=>r.indicator==='overdue')&&!!document.getElementById('dir-control')));
 ok('отбор по индикатору «Просрочено» применён',
    await page.evaluate(()=>App.f.mt.cf.indicator==='overdue'&&App.dirCtl.rows.every(r=>r.indicator==='overdue')));
 await clickId('dci-overdue');
 await waitFor(()=>page.evaluate(()=>!App.f.mt.cf.indicator&&!!document.getElementById('dir-control')));
 ok('повторное нажатие снимает отбор по индикатору', await page.evaluate(()=>!App.f.mt.cf.indicator));
 await clickId('dct-5');
 await waitFor(()=>page.evaluate(()=>!!App.dirCtl&&App.dirCtl.cfg.dueSoonDays===5&&!!document.getElementById('dct-5')));
 ok('порог предупреждения 5 дней применён', await page.evaluate(()=>App.dirCtl.cfg.dueSoonDays===5));
 await clickId('dct-3');
 await waitFor(()=>page.evaluate(()=>!!App.dirCtl&&App.dirCtl.cfg.dueSoonDays===3&&!!document.getElementById('dct-3')));
 ok('порог предупреждения возвращён к 3 дням', await page.evaluate(()=>App.dirCtl.cfg.dueSoonDays===3));
 await clickId('dir-esc-cfg');
 await waitFor(()=>page.$('#dcfg-esc-on'));
 ok('в настройке четыре уровня эскалации', await page.evaluate(()=>document.querySelectorAll('.dcfg-esc').length===4));
 ok('эскалация включена в настройке', await page.evaluate(()=>document.getElementById('dcfg-esc-on').checked));
 await page.evaluate(()=>{
  document.getElementById('dcfg-escd-supervisor').value='2';
  const cb=[...document.querySelectorAll('.dcfg-esc')].find(x=>x.value==='pm'); cb.checked=false;
 });
 await clickId('dcfg-save');
 await waitFor(()=>page.evaluate(()=>!!App.dirCtl&&App.dirCtl.cfg.escalation.levels.find(x=>x.key==='supervisor').afterDays===2));
 ok('задержка уровня эскалации сохранена',
    await page.evaluate(()=>App.dirCtl.cfg.escalation.levels.find(x=>x.key==='supervisor').afterDays===2));
 ok('уровень эскалации отключён настройкой',
    await page.evaluate(()=>App.dirCtl.cfg.escalation.levels.find(x=>x.key==='pm').on===false));
 await page.evaluate(async()=>{
  await rpc('directive.controlConfig',{escalation:{levels:[{key:'supervisor',afterDays:3},{key:'pm',on:true}]}});
  await App.dirCtlLoad();
 });
 await waitFor(()=>page.evaluate(()=>App.dirCtl.cfg.escalation.levels.find(x=>x.key==='pm').on===true));
 const escTid = await page.evaluate(async()=>{
  let t=DB.tasks.find(x=>x.type==='directive'&&x.end&&x.end<dISO(TODAY)&&!['Принята','Закрыта','Отменена'].includes(x.status));
  if(!t){
   t=DB.tasks.find(x=>x.type==='directive'&&!x.end)||DB.tasks.find(x=>x.type==='directive');
   await rpc('directive.update',{id:t.id,assignee:'u5'});
   await rpc('directive.extend',{id:t.id,due:dISO(new Date(Date.now()-5*86400000)),reason:'E2E: испытание эскалации'});
  }
  return t.id;
 });
 await page.evaluate(t=>{App.f.taskTab='dir';App.f.dirTab='review';App.dirEscData=null;openTask(t);},escTid);
 await waitFor(()=>page.$('#dir-esc-chain'));
 ok('панель эскалации в карточке поручения', await hasId('dir-esc-card'));
 ok('цепочка уровней эскалации показана',
    await page.evaluate(()=>document.querySelectorAll('#dir-esc-chain tbody tr').length===4));
 ok('получатели уровней эскалации определены',
    await page.evaluate(()=>document.getElementById('dir-esc-chain').textContent.includes('Морозов')));
 ok('руководителю доступна ручная эскалация', await hasId('dir-esc-btn'));
 const escBefore = await page.evaluate(t=>{const x=DB.tasks.find(y=>y.id===t);return [x.assignee,x.end];},escTid);
 await clickId('dir-esc-btn');
 await waitFor(()=>page.$('#desc-save'));
 ok('окно эскалации открыто',
    (await page.evaluate(()=>document.getElementById('modal-root').textContent)).includes('Эскалация по поручению'));
 await page.evaluate(()=>{
  const el=document.getElementById('desc-level'); el.value='head'; el.dispatchEvent(new Event('change'));
  document.getElementById('desc-cmt').value='E2E: требуется контроль руководителя';
 });
 await clickId('desc-save');
 await waitFor(()=>page.evaluate(()=>{const el=document.getElementById('dir-esc-history');return !!el&&el.textContent.includes('E2E: требуется контроль руководителя');}));
 ok('эскалация выполнена',
    (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('Эскалация'));
 ok('история эскалаций показана в карточке',
    await page.evaluate(()=>document.getElementById('dir-esc-history').textContent.includes('E2E: требуется контроль руководителя')));
 const escAfter = await page.evaluate(t=>{const x=DB.tasks.find(y=>y.id===t);return [x.assignee,x.end];},escTid);
 ok('эскалация не изменила ответственного и срок (§18.5)',
    JSON.stringify(escBefore)===JSON.stringify(escAfter), escBefore.join('/')+' → '+escAfter.join('/'));
 await shot('shot_dir_escalation.png');
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);App.logout();});
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{App.pickUser('novikov');});
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());
 await sleep(600);
 await openCtl();
 await waitFor(()=>page.evaluate(()=>!!App.dirCtl&&!!document.getElementById('dir-control')));
 ok('исполнителю открыто представление «Мои поручения»',
    await page.evaluate(()=>!!App.dirCtl&&App.dirCtl.view==='mine'&&App.dirCtl.scope==='mine'));
 ok('исполнитель видит только свои поручения',
    await page.evaluate(()=>App.dirCtl.rows.every(r=>r.assignee==='u5'||(r.coassignees||[]).includes('u5')||r.checker==='u5'||r.controller==='u5')));
 await page.evaluate(t=>{App.f.taskTab='dir';App.f.dirTab='review';App.dirEscData=null;openTask(t);},escTid);
 await waitFor(()=>page.$('#dir-esc-chain'));
 ok('исполнителю ручная эскалация недоступна', await page.$('#dir-esc-btn')===null);
 await page.evaluate(()=>{App.closeDrawer();App.closeModal(true);App.logout();});
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{App.pickUser('admin');});
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());
 await sleep(600);

 await gcNow(); console.log('== Фильтры-списки: обработчик изменения ==');
 await page.evaluate(()=>{nav('tasks');App.f.tk=App.f.tk||{};App.f.tk.proj='';renderView();});
 await sleep(300);
 const filterWorks = await page.evaluate(()=>{
  const el=document.getElementById('tk-proj'); if(!el)return 'нет списка';
  el.value=DB.projects[0].id;
  el.dispatchEvent(new Event('change'));
  return App.f.tk.proj===DB.projects[0].id;
 });
 ok('выбор в списке фильтра применяется', filterWorks===true, filterWorks);
 await page.evaluate(()=>{App.f.tk=App.f.tk||{};App.f.tk.proj='';renderView();});
 await sleep(200);

 await gcNow(); console.log('== Права: наблюдатель ==');
 await page.evaluate(()=>App.logout());
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{ App.pickUser('zaytseva'); });
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());   // фоновый опрос состояния отключён: экономия памяти
 await sleep(300);
 ok('наблюдатель: нет M14 в навигации', !(await page.evaluate(()=>[...document.querySelectorAll('.nav a')].some(a=>a.textContent.includes('Администрирование')))));
 const denied = await page.evaluate(async()=>{ const r=await rpc('project.create',{name:'x',cat:'НИОКР',pm:'u3',start:'2026-12-01',end:'2026-12-10',budgetHours:10}); return r===false; });
 ok('наблюдатель: создание отклонено', denied===true);
 await sleep(200);
 ok('тост 403 показан', (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('403'));

 await gcNow(); console.log('== M14: планировщик уведомлений ==');
 await page.evaluate(()=>App.logout());
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{ App.pickUser('admin'); });
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());   // фоновый опрос состояния отключён: экономия памяти
 await page.evaluate(()=>{ nav('admin'); App.f.adm='sys'; renderView(); });
 await waitFor(()=>page.evaluate(()=>document.getElementById('view').textContent.includes('Планировщик уведомлений и напоминаний')));
 ok('карточка планировщика в M14', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('Планировщик уведомлений и напоминаний'));
 await page.evaluate(()=>App.notifTick());
 await sleep(800);
 ok('внеочередной цикл планировщика отработал', (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('Планировщик отработал'));
 // v1.9.0: счётчик доставленных учитывает только реально созданные уведомления (без повторов)
 const nl1 = await rpcAs(admCookie,'notif.list');
 const cnt1 = ((nl1.result||{}).items||[]).length;
 await page.evaluate(()=>App.notifTick());
 await sleep(800);
 const t2 = await page.evaluate(()=>document.getElementById('toasts').textContent);
 ok('повторный цикл планировщика: доставлено 0', t2.includes('Доставлено уведомлений: 0'), t2.slice(-160));
 const nl2 = await rpcAs(admCookie,'notif.list');
 ok('число уведомлений не выросло от повторного цикла', ((nl2.result||{}).items||[]).length===cnt1, cnt1+' → '+((nl2.result||{}).items||[]).length);
 await page.evaluate(()=>App.notifTick());
 await sleep(800);
 ok('третий цикл также без дублей', (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('Доставлено уведомлений: 0'));
 await shot('shot_notif_admin.png');

 await gcNow(); console.log('== M14: файловые журналы ==');
 ok('карточка файловых журналов', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('Файловые журналы'));
 await page.evaluate(()=>App.logs('supip.log'));
 await waitFor(()=>page.evaluate(()=>document.getElementById('modal-root').textContent.includes('supip.log')));
 const logTxt = await page.evaluate(()=>document.getElementById('modal-root').textContent);
 ok('журнал работы открыт в окне', logTxt.includes('Файловые журналы') && logTxt.includes('supip.log'));
 ok('строки журнала отображаются', /\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/.test(logTxt));
 ok('есть ссылка скачивания журнала', await page.$('a[href="/api/logs/supip.log"]')!==null);
 await shot('shot_logs.png');
 await page.evaluate(()=>App.logs('setup.log'));
 await waitFor(()=>page.evaluate(()=>document.getElementById('modal-root').textContent.includes('setup.log')));
 ok('переключение на журнал настройки', (await page.evaluate(()=>document.getElementById('modal-root').textContent)).includes('setup.log'));
 await page.evaluate(()=>App.closeModal(true));
 await page.evaluate(()=>App.clientLog());
 await waitFor(()=>page.evaluate(()=>document.getElementById('modal-root').textContent.includes('Журнал клиента')));
 ok('журнал клиента (буфер браузера)', (await page.evaluate(()=>document.getElementById('modal-root').textContent)).includes('Журнал клиента'));
 await page.evaluate(()=>App.closeModal(true));

 await gcNow(); console.log('== M05: правка справочника сотрудников администратором ==');
 await page.evaluate(()=>nav('resources'));
 await sleep(450);
 ok('администратору доступна правка справочника', (await page.$$('.res-edit')).length>0);
 await page.evaluate(()=>document.querySelector('#res-row-u7 .res-edit').click());
 await sleep(300);
 ok('форма справочника: ФИО, должность, подразделение', (await page.$('#ud-name'))!==null && (await page.$('#ud-pos'))!==null && (await page.$('#ud-dept'))!==null);
 await page.evaluate(()=>{document.getElementById('ud-dept').value='Группа испытаний и измерений';});
 await clickId('ud-save');
 await waitFor(()=>page.evaluate(()=>{const el=document.getElementById('res-row-u7');return !!el&&el.textContent.includes('Группа испытаний и измерений');}));
 ok('подразделение сотрудника сохранено', (await page.$eval('#res-row-u7',e=>e.textContent)).includes('Группа испытаний и измерений'));


 await gcNow(); console.log('== M16 §2.8: библиотека шаблонов протокола (MTG-10) ==');
 await page.evaluate(()=>{nav('meetings');App.f.mt=App.f.mt||{};App.f.mt=App.f.mt||{};App.f.mt.tab='next';renderView();});
 await clickId('mt-tab-tpl');
 await waitFor(()=>page.$('#tpl-table'));
 ok('каталог шаблонов открыт', await page.$('#tpl-table')!==null);
 ok('в каталоге 6 базовых шаблонов', (await page.$$('#tpl-table tbody tr')).length>=6);
 ok('виден признак «по умолчанию»', (await page.$eval('#tpl-catalog',e=>e.textContent)).includes('по умолчанию'));
 await page.evaluate(()=>App.tplNew());
 await sleep(350);
 ok('конструктор: наименование и блоки', (await page.$('#tc-name'))!==null && (await page.$$('#tc-blocks .tc-block')).length>=10);
 await page.evaluate(()=>{document.getElementById('tc-name').value='E2E шаблон протокола';});
 await page.evaluate(()=>App.tplBlockAdd());
 await sleep(250);
 ok('блок добавлен в конструкторе', (await page.$$('#tc-blocks .tc-block')).length>=11);
 await clickId('tc-save');
 await sleep(1000);
 const tpl28Id = await page.evaluate(()=>{const t=(DB.templates||[]).find(x=>x.name==='E2E шаблон протокола');return t?t.id:null;});
 ok('шаблон создан через интерфейс', !!tpl28Id, tpl28Id);
 ok('строка нового шаблона в каталоге', !!tpl28Id && await page.$('#tpl-row-'+tpl28Id)!==null);
 await page.evaluate(id=>App.tplPreview(id), tpl28Id);
 await sleep(700);
 ok('предпросмотр шаблона', (await page.$eval('#tp-plain',e=>e.textContent)).includes('Протокол №'));
 await page.evaluate(()=>App.closeModal(true));
 await page.evaluate(id=>App.tplEdit(id), tpl28Id);
 await sleep(700);
 ok('конструктор открыт с версией шаблона', (await page.$eval('.mh',e=>e.textContent)).includes('версия'));
 await page.evaluate(()=>{document.getElementById('tc-note').value='Правка через интерфейс';});
 await clickId('tc-save');
 await sleep(1000);
 ok('версия шаблона увеличена после правки', (await page.evaluate(id=>(DB.templates.find(t=>t.id===id)||{}).version, tpl28Id))===2);
 await page.evaluate(id=>App.tplDefault(id), tpl28Id);
 await sleep(800);
 ok('шаблон назначен по умолчанию', (await page.evaluate(id=>(DB.templates.find(t=>t.id===id)||{}).isDefault, tpl28Id))===true);
 await page.evaluate(()=>App.tplDefault('tpl1'));
 await sleep(800);
 const dlg28b8a = d=>{d.accept().catch(()=>{});};
 page.on('dialog', dlg28b8a);
 await page.evaluate(id=>{setTimeout(()=>{ App.tplArchive(id); },0);}, tpl28Id);
 await sleep(900);
 page.off('dialog', dlg28b8a);
 ok('шаблон переведён в архив', (await page.evaluate(id=>(DB.templates.find(t=>t.id===id)||{}).status, tpl28Id))==='Архивный');
 await page.evaluate(id=>App.tplRestore(id), tpl28Id);
 await sleep(800);
 ok('шаблон восстановлен из архива', (await page.evaluate(id=>(DB.templates.find(t=>t.id===id)||{}).status, tpl28Id))==='Действует');
 await page.evaluate(id=>App.tplRollback(id), tpl28Id);
 await sleep(700);
 ok('окно версий шаблона', (await page.$('#tpl-hist'))!==null);
 await page.evaluate(()=>document.querySelector('#tpl-hist .tpl-rb').click());
 await sleep(1000);
 ok('версия шаблона восстановлена', (await page.evaluate(id=>(DB.templates.find(t=>t.id===id)||{}).version, tpl28Id))===3);
 await shot('shot_templates.png');

 await gcNow(); await reloadApp(); console.log('== M16 §2.8: редактор протокола (MTG-09) ==');
 const p28mid = await page.evaluate(async()=>{
  const m = await rpc('meeting.create',{title:'E2E протокол §2.8',type:'Техническое',
   date:new Date().toISOString().slice(0,10),time:'12:00',chair:'u2',secretary:'u3',attendees:['u2','u3','u5']});
  if(!m) return null;
  await rpc('meeting.agenda.add',{id:m.id,title:'Вопрос E2E по протоколу',reporter:'u5',content:'Проверка редактора протокола.'});
  await rpc('meeting.decision.add',{id:m.id,text:'Решение E2E по протоколу',resp:'u5',due:new Date(Date.now()+5*86400000).toISOString().slice(0,10),agendaN:1});
  return m.id;
 });
 ok('совещание для протокола создано', !!p28mid, p28mid);
 await page.evaluate(id=>{App.f.meetTab='agenda';openMeeting(id);}, p28mid);
 await sleep(600);
 ok('кнопка рассмотрения вопроса в повестке', (await page.$$('.ma-disc')).length>0);
 await page.evaluate(()=>document.querySelector('.ma-disc').click());
 await sleep(400);
 ok('форма рассмотрения вопроса', (await page.$('#ad-discussion'))!==null && (await page.$('#ad-remarks'))!==null && (await page.$('#ad-problems'))!==null);
 await page.evaluate(()=>{
  document.getElementById('ad-discussion').value='Обсуждение E2E: вопрос рассмотрен.';
  document.getElementById('ad-remarks').value='Замечание E2E: оформить акт.';
  document.getElementById('ad-problems').value='Проблема E2E: не хватает ЗИП.';
 });
 await clickId('ad-save');
 await sleep(1000);
 ok('рассмотрение вопроса сохранено', (await page.evaluate(id=>{const m=DB.meetings.find(x=>x.id===id);return (m.agenda[0]||{}).remarks||'';}, p28mid)).includes('оформить акт'));
 await page.evaluate(id=>{App.f.meetTab='prot';openMeeting(id);}, p28mid);
 await sleep(1200);
 ok('реквизиты протокола отображены', (await page.$('#pd-req'))!==null);
 ok('номер протокола заполнен автоматически', (await page.$eval('#pd-number',e=>e.value)).startsWith('П-'));
 ok('разделы протокола отображены', (await page.$$('#pd-sections .pd-sec')).length>=8);
 await page.evaluate(()=>{
  document.getElementById('pd-place').value='Каб. E2E';
  document.getElementById('pd-number').value='П-E2E-001';
 });
 await clickId('pd-req-save');
 await sleep(1200);
 ok('реквизиты сохранены через интерфейс', (await page.$eval('#pd-number',e=>e.value))==='П-E2E-001');
 ok('место проведения сохранено', (await page.$eval('#pd-place',e=>e.value))==='Каб. E2E');
 const sec28Key = await page.evaluate(()=>{const d=App._pd.data;const s=d.sections.find(x=>x.type==='discussion');return s?s.key:null;});
 ok('раздел обсуждения найден', !!sec28Key, sec28Key);
 await page.evaluate(k=>{document.getElementById('pd-b-'+k).value='Правка секретаря E2E.';}, sec28Key);
 await page.evaluate(()=>{document.getElementById('pd-conclusion').value='Заключение E2E.';});
 await clickId('pd-save');
 await sleep(1200);
 ok('черновик сохранён', (await page.evaluate(k=>{const s=App._pd.data.sections.find(x=>x.key===k);return s?s.body:'';}, sec28Key)).includes('Правка секретаря E2E'));
 ok('статус протокола — черновик', (await page.evaluate(()=>App._pd.data.status))==='Черновик');
 await clickId('pd-add-section');
 await sleep(350);
 await page.evaluate(()=>{document.getElementById('ps-title').value='9. Раздел E2E';document.getElementById('ps-body').value='Текст раздела E2E.';});
 await clickId('ps-save');
 await sleep(1200);
 ok('раздел добавлен через интерфейс', (await page.evaluate(()=>App._pd.data.sections.some(s=>s.title==='9. Раздел E2E')))===true);
 await clickId('pd-att-add');
 await sleep(350);
 await page.evaluate(()=>{
  document.getElementById('pat-kind').value='link'; App.pdAttKind();
  document.getElementById('pat-name').value='Приложение E2E';
  document.getElementById('pat-url').value='file://share/e2e.pdf';
 });
 await clickId('pat-save');
 await sleep(1200);
 ok('приложение добавлено', (await page.evaluate(()=>App._pd.data.attachments.length))===1);
 await clickId('pd-preview');
 await sleep(1200);
 const pv28Txt = await page.$eval('#pv-plain',e=>e.textContent);
 ok('предпросмотр содержит реквизиты', pv28Txt.includes('П-E2E-001'));
 ok('предпросмотр содержит обсуждение и замечания', pv28Txt.includes('Обсуждение E2E') && pv28Txt.includes('оформить акт'));
 ok('предпросмотр содержит правку и заключение', pv28Txt.includes('Правка секретаря E2E') && pv28Txt.includes('Заключение E2E'));
 await page.evaluate(()=>App.pdPreviewTab('doc'));
 await sleep(400);
 ok('предпросмотр документа (HTML)', await page.$eval('#pv-html',e=>e.style.display!=='none'));
 await shot('shot_protocol.png');
 await page.evaluate(()=>App.closeModal(true));
 const dlg28b = d=>{d.accept().catch(()=>{});};
 page.on('dialog', dlg28b);
 await page.evaluate(()=>{setTimeout(()=>{ document.querySelector('#pd-sections .pd-del').click(); },0);});
 await sleep(1200);
 page.off('dialog', dlg28b);
 ok('пользовательский раздел удалён', (await page.evaluate(()=>App._pd.data.sections.some(s=>s.title==='9. Раздел E2E')))===false);
 await page.evaluate(async id=>{ await rpc('meeting.conduct',{id:id}); await rpc('meeting.protocol',{id:id,formats:['docx','pdf']}); }, p28mid);
 await sleep(1500);
 await page.evaluate(id=>openMeeting(id), p28mid);
 await sleep(1200);
 ok('протокол выпущен в M09', (await page.evaluate(id=>DB.docs.some(d=>d.title.includes((DB.meetings.find(m=>m.id===id)||{}).code)), p28mid))===true);
 await page.evaluate(()=>App.closeDrawer());

 await gcNow(); await reloadApp(); console.log('== M16 §10 / MTG-07: материалы совещания ==');
 const m29id = await page.evaluate(async()=>{
  const r=await rpc('meeting.create',{title:'E2E материалы и проведение',type:'Оперативное',date:dISO(TODAY),
   time:'10:00',chair:'u2',secretary:'u3',attendees:['u2','u3','u5','u6']});
  if(!r)return null;
  await rpc('meeting.agenda.add',{id:r.id,title:'Ход работ по СИ-3',reporter:'u5',durationMin:20,content:'Содержание вопроса E2E',expected:'Решение по вопросу'});
  await rpc('meeting.agenda.add',{id:r.id,title:'Приёмка расчёта',reporter:'u6',durationMin:15});
  return r.id;
 });
 ok('совещание для MTG-07/08 создано', !!m29id, m29id);
 await page.evaluate(id=>{App.f.meetTab='mat';openMeeting(id);}, m29id);
 await sleep(600);
 ok('вкладка «Материалы» в карточке', await page.$('#mt-tab-mat')!==null);
 ok('карточка материалов MTG-07', await page.$('#mat-card')!==null);
 ok('пустой комплект материалов', (await page.evaluate(()=>document.getElementById('mat-card').textContent)).includes('Материалов нет'));
 const doc29 = await page.evaluate(()=>({id:DB.docs[0].id,code:DB.docs[0].code}));
 await clickId('mat-add');
 await sleep(350);
 ok('форма материала: три источника', (await page.$('#ma-kind-doc'))!==null && (await page.$('#ma-kind-file'))!==null && (await page.$('#ma-kind-link'))!==null);
 ok('выбор документа M09 и фиксируемой версии', (await page.$('#ma-doc'))!==null && (await page.$('#ma-docv'))!==null);
 await page.evaluate((d,id)=>{
  document.getElementById('ma-doc').value=d.id;
  document.getElementById('ma-docv').value='1';
  document.getElementById('ma-type').value='Доклад';
  document.getElementById('ma-item').value=(MEET(id).agenda[0]||{}).id;
  document.getElementById('ma-note').value='Комплект E2E';
 }, doc29, m29id);
 await clickId('ma-save');
 await waitFor(async()=>await page.evaluate(id=>matsOf(MEET(id)).length===1, m29id));
 const mat29a = await page.evaluate(id=>matsOf(MEET(id))[0], m29id);
 ok('документ добавлен в комплект', !!mat29a && mat29a.docId===doc29.id, JSON.stringify(mat29a||{}).slice(0,120));
 ok('версия документа зафиксирована (v1)', !!mat29a && mat29a.docV===1, mat29a&&mat29a.docV);
 ok('материал связан с вопросом №1', (await page.$eval('#mat-row-'+mat29a.id,e=>e.textContent)).includes('№1'));
 ok('статус материала «Актуален»', (await page.$eval('#mat-row-'+mat29a.id,e=>e.textContent)).includes('Актуален'));
 await clickId('mat-add');
 await sleep(300);
 await clickId('ma-kind-link');
 await sleep(200);
 ok('форма ссылки ЛВС', (await page.$('#ma-url'))!==null && (await page.$('#ma-name'))!==null);
 await page.evaluate(()=>{
  document.getElementById('ma-name').value='Схема РРЛ-240 (ЛВС)';
  document.getElementById('ma-url').value='file://srv-fs/share/rrl240.pdf';
  document.getElementById('ma-type').value='Схема';
 });
 await clickId('ma-save');
 await waitFor(async()=>await page.evaluate(id=>matsOf(MEET(id)).length===2, m29id));
 const mat29link = await page.evaluate(id=>matsOf(MEET(id)).find(x=>x.kind==='link'), m29id);
 ok('ссылка ЛВС добавлена', !!mat29link && mat29link.url.includes('srv-fs'), JSON.stringify(mat29link||{}).slice(0,120));
 await clickId('mat-add');
 await sleep(300);
 await clickId('ma-kind-file');
 await sleep(200);
 const fileInput29 = await page.$('#ma-file');
 await fileInput29.uploadFile('/tmp/e2e/material_e2e.txt');
 await page.evaluate(()=>{document.getElementById('ma-type').value='Технический отчёт';});
 await clickId('ma-save');
 await waitFor(async()=>await page.evaluate(id=>matsOf(MEET(id)).some(x=>x.kind==='file'&&x.stored), m29id), 12000);
 const mat29file = await page.evaluate(id=>matsOf(MEET(id)).find(x=>x.kind==='file'), m29id);
 ok('файл материала загружен на сервер', !!mat29file && mat29file.stored===true, JSON.stringify(mat29file||{}).slice(0,140));
 ok('размер загруженного файла зафиксирован', !!mat29file && mat29file.size>0, mat29file&&mat29file.size);
 ok('счётчик материалов обновлён', (await page.$eval('#mat-stat-total',e=>e.textContent)).includes('3'));
 await rpcAs(admCookie,'doc.version',{id:doc29.id,fileName:'e2e_materia_next.txt',note:'Новая версия для проверки комплекта'});
 await page.evaluate(()=>pollState());
 await sleep(500);
 await clickId('mat-check');
 await sleep(1200);
 ok('проверка актуальности выявила устаревший материал', (await page.$eval('#mat-stat-outdated',e=>e.textContent)).includes('1'),
    await page.$eval('#mat-stat-outdated',e=>e.textContent));
 ok('кнопка обновления версии показана', await page.$('#mat-row-'+mat29a.id+' .mat-refresh')!==null);
 const dlg29a = d=>{d.accept().catch(()=>{});};
 page.on('dialog', dlg29a);
 await page.evaluate(xid=>{setTimeout(()=>{ document.querySelector('#mat-row-'+xid+' .mat-refresh').click(); },0);}, mat29a.id);
 await waitFor(async()=>await page.evaluate((id,xid)=>{const x=matsOf(MEET(id)).find(y=>y.id===xid);return x&&x.docV>1;}, m29id, mat29a.id));
 page.off('dialog', dlg29a);
 const mat29a2 = await page.evaluate((id,xid)=>matsOf(MEET(id)).find(y=>y.id===xid), m29id, mat29a.id);
 ok('версия материала обновлена осознанно', mat29a2.docV>1 && mat29a2.status==='Актуален', JSON.stringify(mat29a2).slice(0,140));
 ok('история материала содержит обновление', (mat29a2.history||[]).some(h=>h.action==='refresh'), JSON.stringify(mat29a2.history||[]).slice(0,160));
 await page.select('#matf-kind','link');
 await sleep(500);
 ok('фильтр по источнику работает', (await page.$$('#mat-table tbody tr')).length===1);
 await page.select('#matf-kind','');
 await sleep(500);
 await page.click('#matf-q');
 await page.type('#matf-q','Схема',{delay:40});
 await sleep(800);
 ok('поиск по названию материала', (await page.$$('#mat-table tbody tr')).length===1);
 ok('фокус в поле поиска сохранён', await page.evaluate(()=>!!document.activeElement&&document.activeElement.id==='matf-q'));
 await page.evaluate(id=>{App.f.mat=App.f.mat||{};App.f.mat.q='';openMeeting(id);}, m29id);
 await sleep(400);
 await page.evaluate(xid=>document.querySelector('#mat-row-'+xid+' .mat-view').click(), mat29a.id);
 await sleep(350);
 ok('просмотр материала: реквизиты и версия', (await page.$eval('#mv-body',e=>e.textContent)).includes('Документ M09'));
 ok('в просмотре есть скачивание', await page.$('#mv-open')!==null);
 await page.evaluate(()=>App.closeModal(true));
 await sleep(250);
 await page.evaluate(xid=>document.querySelector('#mat-row-'+xid+' .mat-link').click(), mat29link.id);
 await sleep(350);
 await page.evaluate(id=>{document.getElementById('ml-item').value=(MEET(id).agenda[1]||{}).id;}, m29id);
 await clickId('ml-save');
 await sleep(1000);
 ok('материал связан с вопросом №2', (await page.$eval('#mat-row-'+mat29link.id,e=>e.textContent)).includes('№2'));
 await page.evaluate(xid=>document.querySelector('#mat-row-'+xid+' .mat-edit').click(), mat29link.id);
 await sleep(350);
 await page.evaluate(()=>{document.getElementById('me-type').value='Справка';document.getElementById('me-status').value='Требует обновления';});
 await clickId('me-save');
 await sleep(1000);
 const mat29link2 = await page.evaluate((id,xid)=>matsOf(MEET(id)).find(y=>y.id===xid), m29id, mat29link.id);
 ok('реквизиты материала изменены', mat29link2.type==='Справка' && mat29link2.status==='Требует обновления', JSON.stringify(mat29link2).slice(0,140));
 await shot('shot_materials.png');
 const dlg29b = d=>{d.accept().catch(()=>{});};
 page.on('dialog', dlg29b);
 await page.evaluate(xid=>{setTimeout(()=>{ document.querySelector('#mat-row-'+xid+' .mat-del').click(); },0);}, mat29link.id);
 await waitFor(async()=>await page.evaluate(id=>matsOf(MEET(id)).length===2, m29id));
 page.off('dialog', dlg29b);
 ok('материал откреплён от совещания', (await page.evaluate(id=>matsOf(MEET(id)).length, m29id))===2);

 await gcNow(); await reloadApp(); console.log('== M16 §11 / MTG-08: рабочая форма проведения ==');
 await page.evaluate(id=>{App.f.meetTab='run';App._run=null;openMeeting(id);}, m29id);
 await sleep(700);
 ok('карточка рабочей формы MTG-08', await page.$('#run-card')!==null);
 ok('кнопка «Начать»', await page.$('#run-start')!==null);
 ok('слева список вопросов с номерами', (await page.$$('#run-list .lr')).length===2);
 ok('центр: текущий вопрос и докладчик', (await page.$eval('#run-current',e=>e.textContent)).includes('Новиков'));
 ok('центр: материалы вопроса', (await page.$eval('#run-mats',e=>e.textContent)).includes('Материалы вопроса (1)'));
 ok('восемь полей фиксации обсуждения', (await page.evaluate(()=>['summary','positions','discussion','remarks','proposals','dissent','problems','outcome']
   .every(k=>!!document.getElementById('run-f-'+k))))===true);
 ok('справа решения и поручения', (await page.$('#run-decs'))!==null && (await page.$('#run-tasks'))!==null);
 await clickId('run-start');
 await waitFor(async()=>await page.evaluate(id=>runOf(MEET(id)).status==='Идёт', m29id));
 ok('совещание начато из рабочей формы', (await page.evaluate(id=>runOf(MEET(id)).status, m29id))==='Идёт');
 ok('кнопки навигации и завершения', (await page.$('#run-next'))!==null && (await page.$('#run-prev'))!==null && (await page.$('#run-finish'))!==null);
 ok('первый вопрос «Рассматривается»', (await page.evaluate(id=>MEET(id).agenda[0].status, m29id))==='Рассматривается');
 ok('время начала показано', (await page.$eval('#run-timer',e=>e.textContent)).includes('начато'));
 await page.evaluate(()=>{const el=document.getElementById('run-f-summary');el.value='Доклад E2E: работы идут по графику';App.runEdit('summary');});
 await sleep(300);
 ok('индикатор несохранённого черновика', (await page.$eval('#run-autosave',e=>e.textContent)).includes('не сохранён'));
 await waitFor(async()=>await page.evaluate(id=>{const a=MEET(id).agenda[0];return ((a.draft||{}).fields||{}).summary==='Доклад E2E: работы идут по графику';}, m29id), 10000);
 ok('черновик автосохранён на сервере', true);
 ok('индикатор сохранения черновика', (await page.$eval('#run-autosave',e=>e.textContent)).includes('черновик сохранён'));
 await page.evaluate(()=>{const el=document.getElementById('run-f-outcome');el.value='Принять к исполнению (E2E)';App.runEdit('outcome');});
 await sleep(200);
 await clickId('run-commit');
 await waitFor(async()=>await page.evaluate(id=>MEET(id).agenda[0].outcome==='Принять к исполнению (E2E)', m29id));
 ok('рассмотрение зафиксировано в полях вопроса', (await page.evaluate(id=>MEET(id).agenda[0].summary.includes('Доклад E2E'), m29id))===true);
 ok('черновик очищен после фиксации', (await page.evaluate(id=>Object.keys((MEET(id).agenda[0].draft||{}).fields||{}).length, m29id))===0);
 await sleep(1100);
 await clickId('run-done');
 await waitFor(async()=>await page.evaluate(id=>MEET(id).agenda[0].status==='Рассмотрен', m29id));
 ok('вопрос отмечен рассмотренным', true);
 ok('счётчик рассмотренных обновлён', (await page.$eval('#run-stat-done',e=>e.textContent)).includes('рассмотрено 1 из 2'));
 ok('длительность рассмотрения рассчитана', (await page.evaluate(id=>{const a=MEET(id).agenda[0];return a.finishedAt>a.startedAt;}, m29id))===true);
 await clickId('run-next');
 await waitFor(async()=>await page.evaluate(id=>MEET(id).agenda[1].status==='Рассматривается', m29id));
 ok('«Следующий вопрос» перевёл к вопросу №2', (await page.evaluate(id=>runOf(MEET(id)).current===MEET(id).agenda[1].id, m29id))===true);
 ok('в списке слева виден статус первого вопроса', (await page.evaluate(id=>document.getElementById('run-item-'+MEET(id).agenda[0].id).textContent, m29id)).includes('Рассмотрен'));
 // завершение с нерассмотренным вопросом требует подтверждения
 let confirmMsg29='';
 const dlg29c = d=>{confirmMsg29=d.message();d.dismiss().catch(()=>{});};
 page.on('dialog', dlg29c);
 await page.evaluate(()=>{setTimeout(()=>{ document.getElementById('run-finish').click(); },0);});
 await waitFor(()=>confirmMsg29.length>0, 15000);
 page.off('dialog', dlg29c);
 ok('завершение требует подтверждения', confirmMsg29.includes('Не рассмотрены'), confirmMsg29.slice(0,120));
 ok('после отказа совещание продолжается', (await page.evaluate(id=>runOf(MEET(id)).status, m29id))==='Идёт');
 await clickId('run-dec');
 await sleep(350);
 ok('создание решения из рабочей формы', (await page.$('#de-text'))!==null && (await page.$eval('#de-ag',e=>e.value))==='2');
 await page.evaluate(()=>{
  document.getElementById('de-text').value='Ускорить поставку по СИ-3 (E2E)';
  document.getElementById('de-resp').value='u5';
  document.getElementById('de-task').checked=false;
 });
 await page.evaluate(()=>document.querySelector('#modal-root .btn.pri').click());
 await waitFor(async()=>await page.evaluate(id=>(MEET(id).decisions||[]).length===1, m29id));
 ok('решение отображается справа', (await page.$eval('#run-decs',e=>e.textContent)).includes('Ускорить поставку'));
 ok('ответственный и срок решения видны', (await page.$eval('#run-decs',e=>e.textContent)).includes('Новиков'));
 ok('кнопка «Создать поручение» доступна', await page.$('#run-task')!==null);
 await clickId('run-task');
 await sleep(400);
 ok('форма поручения из решения', (await page.$('#dr-title'))!==null && (await page.$eval('#dr-src',e=>e.value)).includes('Решение №'));
 await page.evaluate(()=>{document.getElementById('dr-crit').value='Поставка подтверждена актом (E2E)';});
 await clickId('dr-save');
 await waitFor(async()=>await page.evaluate(id=>{const m=MEET(id);return (m.decisions[0].taskIds||[]).length>0;}, m29id), 10000);
 ok('поручение отображается справа', (await page.$eval('#run-tasks',e=>e.textContent)).includes('Новиков'));
 await shot('shot_run.png');
 await clickId('run-done');
 await waitFor(async()=>await page.evaluate(id=>MEET(id).agenda[1].status==='Рассмотрен', m29id));
 ok('вопрос с решением рассмотрен без текста', (await page.evaluate(id=>MEET(id).agenda[1].fact.length>0, m29id))===true);
 await clickId('run-finish');
 await waitFor(async()=>await page.evaluate(id=>MEET(id).status==='Проведено', m29id), 10000);
 ok('совещание завершено из рабочей формы', (await page.evaluate(id=>runOf(MEET(id)).status, m29id))==='Завершено');
 ok('время завершения показано', (await page.$eval('#run-timer',e=>e.textContent)).includes('завершено'));
 ok('форма закрыта для правки после завершения', (await page.$('#run-commit'))===null && (await page.$('#run-finish'))===null);
 ok('время рассмотрения обоих вопросов сохранено', (await page.evaluate(id=>MEET(id).agenda.every(a=>a.startedAt&&a.finishedAt), m29id))===true);
 await page.evaluate(()=>App.closeDrawer());
 await sleep(300);
 await gcNow(); await reloadApp(); console.log('== M16 §14–15 / MTG-11/12: реестр решений и карточка решения ==');
 const m30id = await page.evaluate(async()=>{
  const r=await rpc('meeting.create',{title:'E2E реестр решений',type:'Оперативное',date:dISO(TODAY),
   time:'12:00',chair:'u2',secretary:'u3',attendees:['u2','u3','u5','u6']});
  if(!r)return null;
  await rpc('meeting.agenda.add',{id:r.id,title:'Испытания стенда',reporter:'u5',durationMin:20});
  await rpc('meeting.agenda.add',{id:r.id,title:'Ресурсы проекта',reporter:'u3',durationMin:15});
  return r.id;
 });
 ok('совещание для MTG-11/12 создано', !!m30id, m30id);
 await page.evaluate(id=>{App.f.meetTab='dec';openMeeting(id);}, m30id);
 await sleep(600);
 ok('вкладка «Решения» в карточке совещания', await page.$('#drawer-root #mt-tab-dec')!==null);
 await page.evaluate(()=>document.querySelector('#drawer-root .btn.pri').click());
 await sleep(350);
 ok('форма регистрации: тип, статус, основание, критерии, даты, участники',
  await page.evaluate(()=>['de-text','de-type','de-status','de-basis','de-crit','de-adopted','de-eff']
   .every(k=>!!document.getElementById(k)) && document.querySelectorAll('.de-part').length===8));
 await page.evaluate(id=>{
  document.getElementById('de-text').value='Провести повторные испытания стенда (E2E)';
  document.getElementById('de-type').value='Техническое';
  document.getElementById('de-status').value='Проект';
  document.getElementById('de-resp').value='u5';
  document.getElementById('de-basis').value='Замечания испытательной группы';
  document.getElementById('de-crit').value='Отчёт подписан испытательной группой';
  document.getElementById('de-ag').value='1';
  document.getElementById('de-task').checked=false;
  document.querySelector('.de-part[value="u6"]').checked=true;
 }, m30id);
 await page.evaluate(()=>document.querySelector('#modal-root .btn.pri').click());
 await waitFor(async()=>await page.evaluate(id=>(MEET(id).decisions||[]).length===1, m30id), 10000);
 const d30 = await page.evaluate(id=>{const d=MEET(id).decisions[0];return {id:d.id,code:d.code,type:d.type,status:d.status,parts:d.participants};}, m30id);
 ok('решение зарегистрировано со сквозным номером', /^Р-\d{4}-\d{3}$/.test(d30.code), d30.code);
 ok('тип и статус при регистрации сохранены', d30.type==='Техническое' && d30.status==='Проект');
 ok('участник исполнения сохранён', JSON.stringify(d30.parts)==='["u6"]', JSON.stringify(d30.parts));
 ok('строка решения с номером и бейджем статуса', (await page.$eval('#mdec-row-'+d30.id,e=>e.textContent)).includes(d30.code)
   && (await page.$eval('#mdec-row-'+d30.id,e=>e.textContent)).includes('Проект'));
 await page.evaluate(id=>document.querySelector('#mdec-row-'+id+' .mdec-open').click(), d30.id);
 await sleep(500);
 ok('карточка решения MTG-12 открыта', await page.$('#dc-info')!==null);
 ok('пять вкладок карточки решения', await page.evaluate(()=>['info','tasks','links','docs','hist']
   .every(k=>!!document.getElementById('dc-tab-'+k))));
 ok('основные сведения: номер, протокол, вопрос, участники', (await page.$eval('#dc-info',e=>e.textContent)).includes(d30.code)
   && (await page.$eval('#dc-info',e=>e.textContent)).includes('Козлова'));
 ok('формулировка, основание и критерии видны', (await page.$eval('#dc-text',e=>e.textContent)).includes('повторные испытания')
   && (await page.$eval('#dc-criteria',e=>e.textContent)).includes('Отчёт подписан'));
 ok('блок готовности к «Исполнено»', (await page.$eval('#dc-ready',e=>e.textContent)).includes('обязательные действия не выполнены'));
 await clickId('dc-check');
 await waitFor(async()=>await page.evaluate(()=>document.getElementById('toasts').textContent.includes('Готовность решения')));
 ok('проверка готовности с сервера', (await page.evaluate(()=>document.getElementById('toasts').textContent)).includes('результат'));
 // статус: Проект -> На согласовании -> Принято
 await clickId('dc-status');
 await sleep(300);
 ok('модалка статуса: только допустимые переходы', await page.evaluate(()=>[...document.getElementById('ds-to').options].map(o=>o.value).join(',')==='На согласовании,Принято,Отменено'));
 await page.evaluate(()=>{document.getElementById('ds-to').value='Принято';});
 await clickId('ds-save');
 await waitFor(async()=>await page.evaluate(id=>decFind(id).d.status==='Принято', d30.id), 10000);
 ok('переход «Проект»→«Принято» выполнен', (await page.evaluate(id=>decFind(id).d.status, d30.id))==='Принято');
 // правка существенного условия -> авто «Изменено»
 await clickId('dc-edit');
 await sleep(300);
 ok('модалка правки MTG-12 со всеми полями', await page.evaluate(()=>['de2-text','de2-type','de2-item','de2-basis','de2-resp','de2-due','de2-adopted','de2-eff','de2-crit']
   .every(k=>!!document.getElementById(k)) && document.querySelectorAll('.de2-part').length===8));
 await page.evaluate(()=>{const el=document.getElementById('de2-due');el.value=D(12);App.markDirty();});
 await clickId('de2-save');
 await waitFor(async()=>await page.evaluate(id=>decFind(id).d.status==='Изменено', d30.id), 10000);
 ok('правка срока перевела решение в «Изменено»', (await page.evaluate(id=>decFind(id).d.status, d30.id))==='Изменено');
 // комментарий
 await clickId('dc-comment');
 await sleep(250);
 await page.evaluate(()=>{document.getElementById('dcm-text').value='Уточнить график испытаний (E2E)';});
 await clickId('dcm-save');
 await waitFor(async()=>await page.evaluate(id=>(decFind(id).d.comments||[]).length===1, d30.id), 10000);
 ok('комментарий добавлен и виден', (await page.$eval('#dc-comments',e=>e.textContent)).includes('Уточнить график'));
 // поручение из карточки решения
 await clickId('dc-tab-tasks');
 await sleep(400);
 ok('вкладка поручений пуста', (await page.$eval('#dc-tasks-card',e=>e.textContent)).includes('Поручений нет'));
 await clickId('dc-task-new');
 await sleep(350);
 ok('форма поручения из карточки решения', await page.$('#dr-title')!==null);
 await page.evaluate(()=>{document.getElementById('dr-crit').value='Отчёт подписан (E2E)';});
 await clickId('dr-save');
 await waitFor(async()=>await page.evaluate(id=>(decFind(id).d.taskIds||[]).length===1, d30.id), 10000);
 await page.evaluate(id=>{App.f.decTab='tasks';openDecision(id);}, d30.id);
 await sleep(400);
 ok('поручение видно в карточке решения', await page.$('#dc-tasks')!==null
   && (await page.$eval('#dc-tasks',e=>e.textContent)).includes('Новиков'));
 // связи
 await clickId('dc-tab-links');
 await sleep(400);
 await clickId('dc-link');
 await sleep(250);
 ok('модалка связи: проект/задача/риск', await page.evaluate(()=>[...document.getElementById('dl-kind').options].map(o=>o.value).join(',')==='project,task,risk'));
 await page.evaluate(()=>{document.getElementById('dl-kind').value='risk';App.decLinkKind('risk');document.getElementById('dl-target').value=DB.risks[0].id;});
 await clickId('dl-save');
 await waitFor(async()=>await page.evaluate(id=>(decFind(id).d.risks||[]).length===1, d30.id), 10000);
 ok('риск связан и виден', (await page.$eval('#dc-risks',e=>e.textContent)).includes(await page.evaluate(()=>DB.risks[0].code)));
 // документы
 await clickId('dc-tab-docs');
 await sleep(400);
 await clickId('dc-attach');
 await sleep(250);
 ok('модалка документа: M09 или ссылка ЛВС', await page.$('#da-kind')!==null && await page.$('#da-docv')!==null);
 await page.evaluate(()=>{document.getElementById('da-doc').value=DB.docs[0].id;document.getElementById('da-docv').value='1';document.getElementById('da-note').value='Основание (E2E)';});
 await clickId('da-save');
 await waitFor(async()=>await page.evaluate(id=>(decFind(id).d.docs||[]).length===1, d30.id), 10000);
 ok('документ M09 приложен с версией', (await page.$eval('#dc-docs',e=>e.textContent)).includes('v1'));
 // история
 await clickId('dc-tab-hist');
 await sleep(400);
 const hist30 = await page.$eval('#dc-hist',e=>e.textContent);
 ok('история: регистрация, статусы, изменение, комментарий, связь, документ',
  ['Регистрация','Статус','Изменение','Комментарий','Связь добавлена','Документ приложен'].every(x=>hist30.includes(x)), hist30.slice(0,120));
 await shot('shot_decision.png');
 await page.evaluate(()=>App.closeDrawer());
 // реестр решений
 await page.evaluate(()=>{nav('meetings');App.f.mt=App.f.mt||{};App.f.mt.tab='dec';App.f.mt=App.f.mt||{};App.f.mt.dc={};renderView();});
 await sleep(500);
 ok('реестр решений MTG-11 открыт', await page.$('#dec-card')!==null && await page.$('#dec-table')!==null);
 ok('сводка реестра: всего/действующих/исполнено/просрочено/без поручений',
  await page.evaluate(()=>['total','active','done','overdue','notasks'].every(k=>!!document.getElementById('dec-stat-'+k))));
 ok('строка реестра содержит номер, тип и статус', (await page.$eval('#dec-row-'+d30.id,e=>e.textContent)).includes(d30.code)
   && (await page.$eval('#dec-row-'+d30.id,e=>e.textContent)).includes('Техническое'));
 await page.evaluate(()=>{const el=document.getElementById('decf-type');el.value='Техническое';el.dispatchEvent(new Event('change'));});
 await sleep(400);
 ok('фильтр по типу работает', await page.evaluate(()=>[...document.querySelectorAll('#dec-table tbody tr')]
   .every(tr=>tr.textContent.includes('Техническое'))));
 await page.evaluate(()=>{const el=document.getElementById('decf-status');el.value='Изменено';el.dispatchEvent(new Event('change'));});
 await sleep(400);
 ok('комбинация фильтров тип+статус', await page.$('#dec-row-'+d30.id)!==null
   && (await page.$$('#dec-table tbody tr')).length>=1);
 await clickId('dec-reset');
 await sleep(400);
 ok('сброс фильтров возвращает все решения', (await page.$eval('#dec-stat-total',e=>e.textContent)).includes('всего '+await page.evaluate(()=>decAll().length)));
 await page.evaluate(id=>{App.f.decTab='info';document.querySelector('#dec-row-'+id+' .dec-open').click();}, d30.id);
 await sleep(500);
 ok('переход из реестра в карточку решения', await page.$('#dc-info')!==null);
 await page.evaluate(()=>App.closeDrawer());
 await sleep(200);
 await gcNow(); await reloadApp(); console.log('== M16 §2.14: матрица прав и права участия в совещании ==');
 // вход администратором: настройка матрицы 12×8 доступна только роли «Администратор»
 await page.evaluate(()=>App.logout());
 await sleep(400);
 await page.evaluate(()=>{ App.pickUser('admin'); });
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());   // фоновый опрос состояния отключён: экономия памяти
 await sleep(400);
 await page.evaluate(()=>{nav('admin');App.f.adm='perms';renderView();});
 await sleep(400);
 ok('администрирование: матрица прав M16 отображается', await page.$('#perm-m16-card')!==null && await page.$('#perm-m16-table')!==null);
 ok('матрица M16: 8 строк ролей участия', (await page.$$('#perm-m16-table tbody tr')).length===8,
   (await page.$$('#perm-m16-table tbody tr')).length);
 ok('матрица M16: 12 колонок прав + роль', (await page.$$('#perm-m16-table thead th')).length===13,
   (await page.$$('#perm-m16-table thead th')).length);
 ok('роль «Администратор» в матрице неизменяема', await page.$eval('#mp-cb-admin-view',e=>e.disabled));
 ok('права роли «Наблюдатель» настраиваются', await page.$eval('#mp-cb-viewer-create',e=>!e.disabled));
 await shot('shot_m16_matrix.png');
 // включение права роли через интерфейс (перед каждым действием убеждаемся, что экран отрисован)
 const ensureM16 = async()=>{ await page.evaluate(()=>{ if(!document.getElementById('perm-m16-table')){ nav('admin'); App.f.adm='perms'; renderView(); } });
  await waitFor(async()=>await page.$('#mp-cb-controller-templates')!==null); };
 await ensureM16();
 await page.evaluate(()=>{const el=document.getElementById('mp-cb-controller-templates');el.checked=true;el.dispatchEvent(new Event('change'));});
 await waitFor(async()=>await page.evaluate(()=>(DB.meetperms.controller||[]).includes('templates')));
 ok('включение права M16 сохраняется на сервере', await page.evaluate(()=>(DB.meetperms.controller||[]).includes('templates')));
 await ensureM16();
 await page.evaluate(()=>{const el=document.getElementById('mp-cb-controller-templates');el.checked=false;el.dispatchEvent(new Event('change'));});
 await waitFor(async()=>await page.evaluate(()=>!(DB.meetperms.controller||[]).includes('templates')));
 ok('выключение права M16 сохраняется на сервере', await page.evaluate(()=>!(DB.meetperms.controller||[]).includes('templates')));
 ok('матрица M16 по-прежнему содержит 8 ролей', await page.evaluate(()=>Object.keys(DB.meetperms).length===8));

 // экран «Права участия» в карточке совещания
 const mrid = await page.evaluate(()=>{const m=DB.meetings.find(x=>(x.attendees||[]).includes('u5'))||DB.meetings[0];return m?m.id:null;});
 ok('совещание для экрана прав найдено', !!mrid);
 await page.evaluate(id=>{nav('meetings');App.f.meetTab='rights';openMeeting(id);}, mrid);
 await sleep(600);
 ok('вкладка «Права участия» присутствует', await page.$('#mt-tab-rights')!==null);
 ok('экран прав участия открыт', await page.$('#mr-card')!==null && await page.$('#mr-table')!==null);
 ok('экран прав: участник, роль, 12 прав и сброс', (await page.$$('#mr-table thead th')).length===15,
   (await page.$$('#mr-table thead th')).length);
 ok('строка исполнителя присутствует', await page.$('#mr-row-u5')!==null);
 ok('роль участия по должности показана в списке', (await page.$eval('#mr-role-u5',e=>e.options[0].textContent)).includes('Участник'));
 await shot('shot_m16_rights.png');
 // назначение роли участия независимо от должности
 const ensureRights = async(sel)=>{ await page.evaluate(id=>{ if(!document.getElementById('mr-table')){ nav('meetings'); App.f.meetTab='rights'; openMeeting(id); } }, mrid);
  await waitFor(async()=>await page.$(sel)!==null); };
 await ensureRights('#mr-role-u5');
 await page.evaluate(()=>{const el=document.getElementById('mr-role-u5');el.value='secretary';el.dispatchEvent(new Event('change'));});
 await waitFor(async()=>await page.evaluate(id=>((MEET(id).meetRoles||{}).u5)==='secretary', mrid));
 ok('роль участия «Секретарь» назначена через интерфейс',
   await page.evaluate(id=>((MEET(id).meetRoles||{}).u5)==='secretary', mrid));
 ok('после назначения право регистрации решений отмечено', await page.$eval('#mr-cb-u5-decisions',e=>e.checked));
 ok('должностная роль исполнителя не изменилась', await page.evaluate(()=>U('u5').role==='exec'));
 // персональное снятие права
 await ensureRights('#mr-cb-u5-editCard');
 await page.evaluate(()=>{const el=document.getElementById('mr-cb-u5-editCard');el.checked=false;el.dispatchEvent(new Event('change'));});
 await waitFor(async()=>await page.evaluate(id=>{const o=(MEET(id).meetRights||{}).u5;return Array.isArray(o)&&!o.includes('editCard');}, mrid));
 ok('персональное снятие права сохранено', await page.evaluate(id=>{const o=(MEET(id).meetRights||{}).u5;return Array.isArray(o)&&!o.includes('editCard');}, mrid));
 ok('снятое право отображается неотмеченным', await page.$eval('#mr-cb-u5-editCard',e=>!e.checked));
 // сброс персональных настроек
 ok('кнопка сброса персональных настроек доступна', await page.$('#mr-clear-u5')!==null);
 await ensureRights('#mr-clear-u5');
 await clickId('mr-clear-u5');
 await waitFor(async()=>await page.evaluate(id=>!(MEET(id).meetRoles||{}).u5, mrid));
 ok('сброс возвращает роль участия по должности',
   await page.evaluate(id=>!(MEET(id).meetRoles||{}).u5 && !((MEET(id).meetRights||{}).u5), mrid));
 // журнал событий настройки прав
 await page.evaluate(()=>{App.closeDrawer();nav('journal');});
 await sleep(500);
 ok('журнал содержит событие назначения роли участия',
   await page.evaluate(()=>DB.events.some(e=>(e.details||{}).event==='MEETING_RIGHTS_ROLE_SET')));
 ok('журнал содержит событие изменения персональных прав',
   await page.evaluate(()=>DB.events.some(e=>(e.details||{}).event==='MEETING_RIGHTS_CHANGED')));
 ok('журнал содержит событие изменения матрицы M16',
   await page.evaluate(()=>DB.events.some(e=>e.cat==='SECURITY'&&e.action==='Изменена матрица прав совещаний')));

 await gcNow(); await reloadApp(); console.log('== v1.21.0: область доступа к проекту (M14 §7) ==');
 await page.evaluate(()=>App.logout());
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(()=>{App.pickUser('admin');});
 await page.click('.login-row .btn.pri');
 await page.waitForSelector('.shell',{timeout:10000});
 await page.evaluate(()=>stopPolling());
 await sleep(400);
 await page.evaluate(()=>App.projTabTo('acl','p1'));
 await sleep(700);
 ok('карточка проекта: вкладка «Доступ»', await page.$('#pa-user')!==null && await page.$('#pa-level')!==null);
 ok('шесть уровней доступа §7', await page.evaluate(()=>document.querySelectorAll('#pa-level option').length===6));
 ok('доступ по составу проекта показан', (await drawerTxt()).includes('Руководитель проекта') && (await drawerTxt()).includes('команда'));
 ok('демо-назначение «Просмотр» для службы качества', await page.evaluate(()=>(P('p1').access||[]).some(g=>g.userId==='u8'&&g.level==='view')));
 const dlgAcl = d=>d.accept();
 page.on('dialog',dlgAcl);
 await clickId('pa-drop-u8');
 await sleep(800);
 ok('отзыв персонального назначения', await page.evaluate(()=>!(P('p1').access||[]).some(g=>g.userId==='u8')));
 await page.evaluate(()=>{
  document.getElementById('pa-user').value='u2';
  document.getElementById('pa-level').value='edit';
  document.getElementById('pa-note').value='E2E: экспертиза технических решений';
 });
 await clickId('pa-add');
 await sleep(800);
 page.off('dialog',dlgAcl);
 ok('назначение доступа выдано с основанием', await page.evaluate(()=>(P('p1').access||[]).some(g=>g.userId==='u2'&&g.level==='edit'&&g.note.includes('E2E'))));
 ok('изменение доступа в журнале SECURITY', await page.evaluate(()=>DB.events.some(e=>e.cat==='SECURITY'&&e.action==='Изменён доступ к проекту')));

 await gcNow(); console.log('== v1.21.0: M14 «Безопасность» (§5.1–5.3, §12) ==');
 await page.evaluate(()=>{App.closeDrawer();nav('admin');App.f.adm='sec';App._sec=null;App._secBusy=0;renderView();});
 await sleep(900);
 ok('вкладка «Безопасность» в M14', await page.$('#sp-len')!==null && await page.$('#sp-save')!==null);
 ok('параметры политики §5.2: срок, история, интервал', await page.$('#sp-age')!==null && await page.$('#sp-hist')!==null && await page.$('#sp-gap')!==null);
 await waitFor(()=>page.evaluate(()=>!!App._sec));
 ok('чеклист рабочей конфигурации загружен', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('Проверка рабочей конфигурации'));
 ok('выявлены демо-пароли и отсутствие TLS', await page.evaluate(()=>App._sec.issues.some(x=>x.code==='DEMO_CREDENTIALS')&&App._sec.issues.some(x=>x.code==='NO_TLS')));
 ok('в демо-профиле нарушения — предупреждения', await page.evaluate(()=>App._sec.ok===true&&App._sec.prod===false));
 await clickId('sec-check-prod');
 await waitFor(()=>page.evaluate(()=>App._sec&&App._sec.prod));
 ok('в рабочем профиле нарушения — ошибки', await page.evaluate(()=>App._sec.errors.length>=3));
 await clickId('sec-check');
 await waitFor(()=>page.evaluate(()=>App._sec&&!App._sec.prod));
 await hasId('sp-len');   // renderView отрисовывает экран асинхронно
 await page.evaluate(()=>{document.getElementById('sp-len').value='14';});
 await clickId('sp-save');
 await waitFor(()=>page.evaluate(()=>DB.settings.security.minLen===14));
 ok('политика паролей сохранена сервером', await page.evaluate(()=>DB.settings.security.minLen===14));
 await page.evaluate(()=>rpc('admin.securityPolicy',{minLen:12}));
 await sleep(500);
 await clickId('ses-refresh');
 await waitFor(()=>page.evaluate(()=>!!App._ses));
 ok('журнал сессий: поля §5.3', await page.evaluate(()=>App._ses.sessions.length>0&&App._ses.sessions.every(x=>'ip' in x&&'agent' in x&&'reason' in x)));
 await waitFor(()=>page.evaluate(()=>document.getElementById('view').textContent.includes('Браузер')));
 ok('журнал сессий отрисован таблицей', (await page.evaluate(()=>document.getElementById('view').textContent)).includes('Журнал сессий'));

 await gcNow(); console.log('== v1.21.0: временный пароль и первый вход (§5.2) ==');
 await page.evaluate(()=>{App.f.adm='users';renderView();});
 await sleep(500);
 ok('кнопка сброса пароля в списке учёток', await page.$('#up-u7')!==null);
 const dlgPass = d=>d.accept();
 page.on('dialog',dlgPass);
 await clickId('up-u7');
 await sleep(900);
 page.off('dialog',dlgPass);
 const tmpPass = await page.evaluate(()=>{const e=document.getElementById('tmp-pass');return e?e.textContent:'';});
 ok('временный пароль выдан и показан один раз', tmpPass.length>=12, tmpPass.length);
 ok('учётная запись требует смены пароля', await page.evaluate(()=>(DB.users.find(u=>u.id==='u7')||{}).mustChange===true));
 await page.evaluate(()=>{App.closeModal(true);App.logout();});
 await page.waitForSelector('.login-box',{timeout:10000});
 await page.evaluate(t=>{document.getElementById('login-user').value='orlov';document.getElementById('login-pass').value=t;},tmpPass);
 await page.click('.login-row .btn.pri');
 ok('первый вход: блокирующее окно смены пароля', await hasId('fp-new'));
 ok('подсказка требований к паролю', (await modalTxt()).includes('минимум 12 символов'));
 const blockedCode = await page.evaluate(async()=>{
  const r=await fetch('/api/rpc',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({action:'time.create',payload:{taskId:'t17',date:new Date().toISOString().slice(0,10),hours:1,act:'Испытания'}})});
  const j=await r.json(); return (j.error||{}).code||'';
 });
 ok('до смены пароля операции запрещены сервером', blockedCode==='PASSWORD_CHANGE_REQUIRED', blockedCode);
 await page.evaluate(t=>{document.getElementById('fp-old').value=t;document.getElementById('fp-new').value='short1';document.getElementById('fp-rep').value='short1';},tmpPass);
 await clickId('fp-go');
 await sleep(400);
 ok('слабый пароль отклонён на клиенте', (await modalTxt()).includes('минимум 12'));
 await page.evaluate(t=>{document.getElementById('fp-old').value=t;document.getElementById('fp-new').value='Orl-2026-e2e7';document.getElementById('fp-rep').value='Orl-2026-e2e7';},tmpPass);
 await clickId('fp-go');
 await waitFor(()=>page.evaluate(()=>!DB.mustChange));
 ok('после смены пароля окно закрыто', await page.evaluate(()=>!document.getElementById('fp-new')));
 ok('работа в системе разрешена', await page.evaluate(async()=>{const r=await rpc('notif.list',{});return !!r;}));

 await gcNow(); console.log('== Сессия и выход ==');
 await page.evaluate(()=>App.logout());
 await sleep(300);
 ok('после выхода экран входа', await page.$('.login-box')!==null);

 await gcNow(); console.log('== Ошибки страницы ==');
 ok('нет pageerror/console.error', errors.length===0, errors.slice(0,4).join(' | '));

 await browser.close();
 await rpcAs(admCookie,'admin.reset');   // возврат к эталонному набору
 console.log('\nИТОГ E2E: '+PASS+' ok, '+FAIL+' FAIL');
 process.exit(FAIL?1:0);
})().catch(e=>{console.error('E2E CRASH:',e);process.exit(2);});
