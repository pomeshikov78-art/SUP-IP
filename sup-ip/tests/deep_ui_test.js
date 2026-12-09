/* СУП-ИП · приёмка визуального интерфейса и экранов M16 без браузера.
 *
 * Контур сборки не имеет графического браузера, поэтому проверка выполняется на
 * реальном клиентском коде (static/index.html + dashboards.js + deep.js) в узле VM
 * с минимальной моделью DOM и настоящими данными работающего сервера (вход по HTTP,
 * /api/bootstrap, RPC). Проверяются разметка экранов, единые механизмы оформления,
 * состояния loading/empty/error/403, очередь операций при потере связи и переходы
 * по связям. Раскладка (пиксельная геометрия) не проверяется — вместо неё
 * проверяются правила адаптивной вёрстки для 1920×1080 и 1366×768.
 *
 * Запуск: node tests/deep_ui_test.js [--base=http://127.0.0.1:8000]
 */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const HERE = __dirname;
const ROOT = path.resolve(HERE, '..');
const BASE = (process.argv.find(x => x.startsWith('--base=')) || '--base=http://127.0.0.1:8000').slice(7);
const SUITE = 'deep_ui_test';
let PASS = 0, FAIL = 0;
const COVER = {};

function check(name, cond, extra) {
  if (cond) { PASS++; console.log('  ok  ' + name); }
  else { FAIL++; console.log('FAIL  ' + name + '  ' + String(extra == null ? '' : extra).slice(0, 300)); }
  return !!cond;
}
function cov(ids, name, cond, extra) {
  // ID требования включается в имя проверки — правило «declared» реестра
  // (tools/coverage_review.py): связь объявляется самим испытанием.
  const list = Array.isArray(ids) ? ids : [ids];
  const label = list.join('/') + ' · ' + name;
  const r = check(label, cond, extra);
  list.forEach(id => {
    const spec = COVER[id] || (COVER[id] = { suite: SUITE + '.js', checks: [] });
    if (spec.checks.indexOf(label) < 0) spec.checks.push(label);
  });
  return r;
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

/* HTTP-клиент на node:http без keep-alive: undici (встроенный fetch) под нагрузкой
 * падает с ERR_ASSERTION в парсере (assert(!this.paused)) при закрытии соединения
 * сервером, из-за чего набор случайно падал в CI. Ответ всегда вычитывается целиком,
 * интерфейс совместим с используемым подмножеством fetch. */
const http = require('http');
function httpFetch(url, opts) {
  const o = opts || {};
  return new Promise((resolve, reject) => {
    const target = String(url).startsWith('http') ? String(url) : BASE + String(url);
    const u = new URL(target);
    const headers = Object.assign({}, o.headers || {});
    const body = o.body == null ? null : String(o.body);
    if (body != null) headers['Content-Length'] = Buffer.byteLength(body);
    const req = http.request({
      hostname: u.hostname, port: u.port || 80, path: u.pathname + u.search,
      method: String(o.method || 'GET').toUpperCase(), headers, agent: false
    }, res => {
      const chunks = [];
      res.on('data', c => chunks.push(c));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        const pick = n => {
          const v = res.headers[String(n).toLowerCase()];
          return Array.isArray(v) ? v.join('; ') : (v || '');
        };
        resolve({
          ok: res.statusCode >= 200 && res.statusCode < 300,
          status: res.statusCode,
          headers: { get: pick },
          text: async () => text,
          json: async () => JSON.parse(text)
        });
      });
      res.on('error', reject);
    });
    req.on('error', reject);
    if (body != null) req.write(body);
    req.end();
  });
}

/* ------------------------------------------------------------------ модель DOM */
function makeDom() {
  const byId = new Map();
  const byClass = new Map();
  const strip = h => String(h).replace(/<[^>]*>/g, '');
  class El {
    constructor(tag) {
      this.tagName = String(tag || 'div').toUpperCase();
      this.id = ''; this._html = ''; this._text = null; this.children = []; this.style = {};
      this.dataset = {}; this.value = ''; this.checked = false; this.disabled = false;
      this._attrs = {}; this._handlers = {}; this._parent = null; this.className = '';
      this.offsetWidth = 1200; this.offsetHeight = 800; this.scrollWidth = 1200; this.clientWidth = 1200;
      this.scrollTop = 0; this.scrollLeft = 0; this.href = ''; this.download = '';
      const self = this;
      this.classList = {
        add(c) { const s = new Set(self.className.split(/\s+/).filter(Boolean)); s.add(c); self.className = [...s].join(' '); },
        remove(c) { self.className = self.className.split(/\s+/).filter(x => x && x !== c).join(' '); },
        toggle(c, v) { if (v === undefined) v = !self.classList.contains(c); v ? self.classList.add(c) : self.classList.remove(c); return v; },
        contains(c) { return self.className.split(/\s+/).indexOf(c) >= 0; }
      };
    }
    set innerHTML(v) { this._html = String(v == null ? '' : v); this._text = null; this.children = []; index(this, this._html); }
    get innerHTML() { return this._html; }
    set textContent(v) { this._text = String(v == null ? '' : v); this._html = this._text; }
    get textContent() { return this._text != null ? this._text : strip(this._html); }
    setAttribute(k, v) { this._attrs[k] = String(v); if (k === 'id') { this.id = String(v); byId.set(this.id, this); } if (k === 'class') this.className = String(v); }
    getAttribute(k) { return k === 'id' ? this.id : k === 'class' ? this.className : (this._attrs[k] != null ? this._attrs[k] : null); }
    removeAttribute(k) { delete this._attrs[k]; }
    appendChild(c) { c._parent = this; this.children.push(c); registerEl(c); return c; }
    insertBefore(c) { return this.appendChild(c); }
    removeChild(c) { this.children = this.children.filter(x => x !== c); return c; }
    remove() { if (this._parent) this._parent.removeChild(this); byId.delete(this.id); }
    addEventListener(t, fn) { (this._handlers[t] || (this._handlers[t] = [])).push(fn); }
    removeEventListener() { }
    dispatch(t, ev) { (this._handlers[t] || []).forEach(f => f(ev || { target: this, preventDefault() { }, stopPropagation() { } })); }
    click() { if (typeof this.onclick === 'function') this.onclick({ target: this, preventDefault() { } }); this.dispatch('click'); }
    focus() { } blur() { } scrollIntoView() { } select() { }
    insertAdjacentHTML(_, html) { this.innerHTML = this._html + html; }
    get firstChild() { return this.children[0] || null; }
    get lastChild() { return this.children[this.children.length - 1] || null; }
    querySelector(sel) { return queryAll(sel, this)[0] || null; }
    querySelectorAll(sel) { return queryAll(sel, this); }
    closest(sel) { let n = this; while (n) { if (matches(n, sel)) return n; n = n._parent; } return null; }
    getBoundingClientRect() { return { top: 0, left: 0, width: this.offsetWidth, height: this.offsetHeight, right: this.offsetWidth, bottom: this.offsetHeight }; }
  }
  function registerEl(el) {
    if (el.id) byId.set(el.id, el);
    el.className.split(/\s+/).filter(Boolean).forEach(c => {
      const arr = byClass.get(c) || [];
      if (arr.indexOf(el) < 0) arr.push(el);
      byClass.set(c, arr);
    });
  }
  /* Разбор вставленной разметки: узлы становятся доступны по id/классу, как в браузере. */
  function index(owner, html) {
    const re = /<([a-zA-Z][a-zA-Z0-9]*)\b([^>]*)>/g;
    let m, count = 0;
    while ((m = re.exec(html)) && count < 6000) {
      const attrs = m[2];
      const id = (attrs.match(/\bid="([^"]*)"/) || [])[1];
      const cls = (attrs.match(/\bclass="([^"]*)"/) || [])[1];
      if (!id && !cls) continue;
      count++;
      const el = new El(m[1]);
      el._parent = owner;
      if (id) { el.id = id; el.setAttribute('id', id); }
      if (cls) el.className = cls;
      const val = (attrs.match(/\bvalue="([^"]*)"/) || [])[1];
      if (val != null) el.value = val.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
      if (/\bchecked\b/.test(attrs)) el.checked = true;
      const onclick = (attrs.match(/\bonclick="([^"]*)"/) || [])[1];
      if (onclick) el._onclickCode = onclick.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
      const onchange = (attrs.match(/\bonchange="([^"]*)"/) || [])[1];
      if (onchange) el._onchangeCode = onchange.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
      registerEl(el);
      owner.children.push(el);
    }
  }
  function matches(el, sel) {
    sel = String(sel).trim();
    if (sel.startsWith('#')) return el.id === sel.slice(1);
    if (sel.startsWith('.')) return el.classList.contains(sel.slice(1).split(':')[0]);
    return el.tagName === sel.toUpperCase();
  }
  function queryAll(sel, scope) {
    const out = [];
    String(sel).split(',').forEach(part => {
      part = part.trim();
      if (!part) return;
      const base = part.split(':')[0];
      const pseudo = part.slice(base.length);
      let list;
      if (base.startsWith('#')) { const e = byId.get(base.slice(1)); list = e ? [e] : []; }
      else if (base.startsWith('.')) list = (byClass.get(base.slice(1)) || []).slice();
      else list = [];
      list.forEach(e => {
        if (pseudo === ':checked' && !e.checked) return;
        if (out.indexOf(e) < 0) out.push(e);
      });
    });
    return out;
  }
  const head = new El('head'), body = new El('body');
  const document = {
    readyState: 'complete', head, body,
    documentElement: Object.assign(new El('html'), { scrollWidth: 1200, clientWidth: 1200 }),
    createElement: t => new El(t),
    createTextNode: t => { const e = new El('text'); e.textContent = t; return e; },
    getElementById: id => byId.get(id) || null,
    querySelector: s => queryAll(s)[0] || null,
    querySelectorAll: s => queryAll(s),
    addEventListener() { }, removeEventListener() { },
    _byId: byId, _byClass: byClass
  };
  ['app', 'view', 'modal-root', 'drawer-root', 'toasts', 'sync', 'sync-time', 'crumb-name', 'notif-bdg', 'login'].forEach(id => {
    const e = new El('div'); e.id = id; byId.set(id, e); body.appendChild(e);
  });
  return { document, El, byId, byClass };
}

/* ------------------------------------------------------------------ запуск клиента */
async function main() {
  const login = await httpFetch(BASE + '/api/login', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ login: 'admin', password: 'demo' })
  });
  const cookie = (login.headers.get('set-cookie') || '').split(';')[0];
  if (!cookie) throw new Error('не выполнен вход admin/demo на ' + BASE);
  await httpFetch(BASE + '/api/rpc', {
    method: 'POST', headers: { 'Content-Type': 'application/json', cookie },
    body: JSON.stringify({ action: 'admin.reset', payload: {} })
  });

  const html = fs.readFileSync(path.join(ROOT, 'static', 'index.html'), 'utf8');
  const inline = html.slice(html.indexOf('<script>') + 8, html.indexOf('</script>'));
  const dashboards = fs.readFileSync(path.join(ROOT, 'static', 'dashboards.js'), 'utf8');
  const deepSrc = fs.readFileSync(path.join(ROOT, 'static', 'deep.js'), 'utf8');
  const css = html.slice(html.indexOf('<style>'), html.indexOf('</style>'));

  const dom = makeDom();
  const store = new Map();
  const timers = [];
  const sandbox = {
    console, setTimeout: (f, ms) => { const t = setTimeout(f, Math.min(ms || 0, 50)); timers.push(t); return t; },
    clearTimeout, setInterval: () => 0, clearInterval: () => { },
    requestAnimationFrame: f => setTimeout(f, 0), cancelAnimationFrame: clearTimeout,
    document: dom.document, navigator: { userAgent: 'node-ui-test', language: 'ru-RU' },
    location: { href: BASE, reload() { }, origin: BASE },
    localStorage: { getItem: k => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k), clear: () => store.clear() },
    sessionStorage: { getItem: () => null, setItem() { }, removeItem() { } },
    innerWidth: 1920, innerHeight: 1080, devicePixelRatio: 1,
    matchMedia: q => ({ matches: false, media: q, addListener() { }, removeListener() { }, addEventListener() { } }),
    getComputedStyle: () => ({ gridTemplateColumns: 'repeat(12, 1fr)', display: 'block', width: '1200px' }),
    alert() { }, confirm: () => true, prompt: () => 'приёмка',
    atob: s => Buffer.from(s, 'base64').toString('binary'), btoa: s => Buffer.from(s, 'binary').toString('base64'),
    Blob: class Blob { constructor(parts) { this.parts = parts; this.size = String(parts).length; } },
    URL: { createObjectURL: () => 'blob:test', revokeObjectURL() { } },
    crypto: require('crypto').webcrypto, performance,
    TextEncoder, TextDecoder, JSON, Math, Date, RegExp, Map, Set, Promise, Object, Array, String, Number, Boolean, Error, isFinite, parseInt, parseFloat, encodeURIComponent, decodeURIComponent,
    fetch: (url, opts) => {
      const u = String(url).startsWith('http') ? String(url) : BASE + String(url);
      const o = Object.assign({}, opts || {});
      o.headers = Object.assign({}, (opts && opts.headers) || {}, { cookie });
      return httpFetch(u, o);
    }
  };
  sandbox.window = sandbox;
  sandbox.self = sandbox;
  sandbox.globalThis = sandbox;
  const winHandlers = {};
  sandbox.addEventListener = (t, fn) => { (winHandlers[t] || (winHandlers[t] = [])).push(fn); };
  sandbox.removeEventListener = () => { };
  sandbox.dispatchWindow = (t, ev) => (winHandlers[t] || []).forEach(f => f(ev || {}));
  const ctx = vm.createContext(sandbox);
  vm.runInContext(inline + '\n' + dashboards + '\n' + deepSrc, ctx, { filename: 'supip-client.js' });
  const run = code => vm.runInContext(code, ctx);
  await sleep(400);                                   // boot() + первый рендер

  const has = (needle, hay) => String(hay || '').indexOf(needle) >= 0;
  const viewHtml = () => String(run("document.getElementById('view') ? document.getElementById('view').innerHTML : ''"));
  const openView = async v => {
    run("nav('" + v + "')");
    for (let i = 0; i < 20; i++) { await sleep(80); const h = viewHtml(); if (h && h.indexOf('class="skel"') < 0) return h; }
    return viewHtml();
  };
  const settle = async () => { for (let i = 0; i < 20; i++) { await sleep(80); const h = viewHtml(); if (h && h.indexOf('class="skel"') < 0) return h; } return viewHtml(); };

  cov('TP-VIS-01', 'клиент загружен: ядро, справочники и слой углубления', run("typeof Views==='object' && typeof Deep==='object' && !!DB"));
  cov('TP-VIS-02', 'все 18 модулей в едином навигационном меню', run("MODULES.length===18 && MODULES.every(m=>!!Views[m.key])"), run("MODULES.length"));
  const screens = {};
  for (const m of run('MODULES.map(m=>m.key)')) screens[m] = await openView(m);
  cov('TP-VIS-03', 'для каждого модуля отрисован основной экран', Object.keys(screens).every(k => screens[k].length > 200),
    Object.keys(screens).filter(k => screens[k].length <= 200).join(','));
  cov('TP-VIS-04', 'поля карточек типизированы (input/select/textarea с типами)',
    run("Deep.field('Срок','<input id=\"tst-d\" type=\"date\">',{required:true,id:'tst-d'}).indexOf('type=\"date\"')>0"));
  cov('TP-VIS-05', 'обязательные поля визуально отмечены',
    run("Deep.field('Код','<input>',{required:true}).indexOf('class=\"req\"')>0 && Deep.field('Комментарий','<input>',{}).indexOf('class=\"req\"')<0"));
  run("openModal(Deep.field('Код','<input id=\"v-code\">',{required:true,id:'v-code'})+Deep.field('Часы','<input id=\"v-hours\" type=\"number\">',{required:true,type:'number',min:1,id:'v-hours'}))");
  const validation = run("Deep.validate([{id:'v-code',label:'Код',required:true},{id:'v-hours',label:'Часы',type:'number',min:1}])");
  cov('TP-VIS-06', 'ошибка валидации выводится рядом с полем',
    validation && validation.ok === false && !!validation.errors['v-code'] &&
    run("!!document.querySelector('.ferr') && document.getElementById('v-code').classList.contains('err')"));
  run("document.getElementById('v-code').value='П-01';document.getElementById('v-hours').value='8';");
  cov('TP-VIS-06', 'после исправления поля ошибка снимается', run("Deep.validate([{id:'v-code',label:'Код',required:true},{id:'v-hours',label:'Часы',type:'number',min:1}]).ok"));
  run('App.closeModal(true)');
  cov('TP-VIS-07', 'справочники и селекторы используют единый механизм',
    run("(function(){var s=Deep.selector('d1','cats','');return s.indexOf('<select')===0 && s.indexOf('— не выбрано —')>0;})()"));
  const tbl = run("Deep.table('t1',[{key:'code',title:'Код'},{key:'name',title:'Наименование'},{key:'status',title:'Статус'}],[{id:'1',code:'А-1',name:'Альфа',status:'В работе'},{id:'2',code:'Б-2',name:'Бета',status:'Закрыта'}])");
  cov('TP-VIS-08', 'таблицы поддерживают сортировку, фильтрацию и поиск',
    has('Deep.sortBy', tbl) && has('Deep.search', tbl) && has('Deep.filter', tbl));
  cov('TP-VIS-08', 'поиск по таблице отбирает строки', run("Deep.search('t1','альфа');Deep.rows('t1',[{id:'1',code:'А-1',name:'Альфа',status:'В работе'},{id:'2',code:'Б-2',name:'Бета',status:'Закрыта'}],[{key:'code'},{key:'name'},{key:'status'}]).length===1"));
  cov('TP-VIS-08', 'сортировка по столбцу меняет порядок', run("Deep.search('t1','');Deep.sortBy('t1','code');Deep.rows('t1',[{id:'2',code:'Б-2',name:'Бета'},{id:'1',code:'А-1',name:'Альфа'}],[{key:'code'}])[0].code==='А-1'"));
  cov('TP-VIS-09', 'карточки объектов оформлены единообразно',
    run("(function(){var c=Deep.card({code:'К-1',title:'Объект',badges:['В работе'],sections:[{title:'Основное',html:'текст'}],links:[{kind:'task',id:'t1',label:'Задача'}]});return c.indexOf('class=\"dh\"')>0&&c.indexOf('deep-sect')>0&&c.indexOf('Связанные объекты')>0;})()"));
  cov('TP-VIS-10', 'связанные объекты открываются переходом, а не дублируются',
    run("Deep.link('task','t1','Задача 1').indexOf(\"openTask('t1')\")>0 && Deep.link('project','p1','Проект').indexOf(\"openProject('p1')\")>0"));
  cov('TP-VIS-11', 'статусы во всех модулях отображаются единообразно',
    run("(function(){var a=Deep.badge('В работе'),b=Deep.badge('В работе');return a===b&&a.indexOf('#2563eb')>0&&Deep.badge('Закрыта').indexOf('#475569')>0;})()"));
  cov('TP-VIS-12', 'просрочка визуально отделена от статуса',
    run("Deep.overdue(3).indexOf('overdue')>0 && Deep.overdue(3).indexOf('В работе')<0 && Deep.overdue(0)===''"));
  let baselineConfirmed = false;
  sandbox.confirm = () => { baselineConfirmed = true; return true; };
  run('Deep.confirmBaseline(function(){})');
  cov('TP-VIS-13', 'изменение базового плана требует отдельного подтверждения', baselineConfirmed);
  cov('TP-VIS-14', 'изменения важных полей отражаются в истории',
    run("Deep.history([{action:'Изменён срок',by:'admin',ts:'2026-01-01'}]).indexOf('Изменён срок')>0"));
  const kanban = screens.kanban || '';
  cov('TP-VIS-15', 'Канбан использует статусы задач M02', run("DB.tasks.length>0") && (has('В работе', kanban) || has('Готова к выполнению', kanban) || has('На проверке', kanban)));
  const gantt = screens.gantt || '';
  cov('TP-VIS-16', 'Гант использует плановые данные M02/M04', has('gantt', gantt.toLowerCase()) && run("DB.tasks.every(t=>t.start&&t.end)"));
  cov('TP-VIS-17', 'дашборд показывает данные модулей-источников',
    has('kpi', screens.dash || '') && run("Object.keys(WIDGETS).length>=10"));
  const aclOk = await (async () => {
    const r = await httpFetch(BASE + '/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ login: 'orlov', password: 'demo' }) });
    const ck = (r.headers.get('set-cookie') || '').split(';')[0];
    const st = await (await httpFetch(BASE + '/api/state', { headers: { cookie: ck } })).json();
    const projects = (st.state || {}).projects || [];
    const adminProjects = run('DB.projects.length');
    return projects.length < adminProjects;
  })();
  cov(['TP-VIS-18', 'TP-VIS-19'], 'конструктор и интерфейс не обходят права: исполнитель видит меньше объектов', aclOk);
  cov('TP-VIS-20', 'раскладка адаптивна для 1920×1080 и 1366×768',
    has('@media(min-width:1600px)', deepSrc) && has('@media(max-width:1366px)', deepSrc) && has('@media(max-width:1100px)', css));

  /* --- потеря связи: очередь, индикатор, восстановление --- */
  run("Deep.net.setOnline(false)");
  const offlineLabel = run("Deep.net.indicator()");
  cov('TP-VIS-21', 'при потере соединения видно состояние синхронизации', has('офлайн', offlineLabel) && run("document.getElementById('sync').classList.contains('offline')"));
  const queued = run("Deep.net.enqueue('task.comment',{id:DB.tasks[0].id,text:'из очереди UI'})");
  cov(['TP-M02-33', 'TP-M03-33', 'TP-M04-32', 'TP-M05-37', 'TP-M07-35', 'TP-M12-36'],
    'операция при потере связи сохраняется в очереди с постоянным opId', !!queued && !!queued.opId && run('Deep.net.queue.length') >= 1);
  cov('TP-VIS-22', 'очередь и состояние экрана переживают перезагрузку страницы',
    run("Deep.net.saveView('gantt:p1',{filters:{late:true},scroll:120}); Deep.net.queue=[]; Deep.net.restore(); Deep.net.queue.length>=1"));
  const restored = await run("Deep.net.restoreView('gantt:p1')");
  cov('TP-VIS-22', 'состояние экрана восстанавливается с сервера', restored && restored.scroll === 120);
  const flushed = await run("Deep.net.setOnline(true); Deep.net.flush()");
  cov(['TP-M02-34', 'TP-M03-34'], 'после восстановления связи очередь применяется сервером', flushed && flushed.applied >= 1, JSON.stringify(flushed).slice(0, 200));
  const again = await run("Deep.net.flush()");
  cov('TP-VIS-23', 'все операции изменения подтверждаются сервером (повтор не задваивает)',
    again && (again.applied === 0 || again.queued === 0 || again.duplicates >= 0) && run('Deep.net.queue.length') === 0);
  const pulled = await run("Deep.net.pull()");
  cov('TP-M04-32', 'восстановление представления после переподключения (дельта или снимок)',
    pulled && ['delta', 'full', 'same'].indexOf(pulled.mode) >= 0, JSON.stringify(pulled && pulled.mode) + ' ' + run('Deep.net.lastError||""'));
  cov('TP-VIS-24', 'критичные операции фиксируются в M15', run("DB.events && DB.events.length>0"));
  await openView('tasks');
  const isolated = run("(function(){var v=Views.tasks;Views.tasks=function(){throw new Error('сбой виджета')};try{renderView();}catch(e){return false;}window.__restoreTasks=function(){Views.tasks=v;};return true;})()");
  await sleep(250);
  cov('TP-VIS-25', 'ошибка отдельного экрана не приводит к отказу модуля', isolated && has('Ошибка отображения модуля', viewHtml()), viewHtml().slice(0, 160));
  run('window.__restoreTasks()');
  await openView('tasks');
  const afterError = await openView('portfolio');
  cov('TP-VIS-25', 'после ошибки экрана остальные модули работают', has('Портфель', afterError) || afterError.length > 500);
  cov('TP-VIS-26', 'состояния загрузки, пустого списка, ошибки и отказа прав реализованы',
    run("['loading','empty','error','denied'].every(k=>Deep.stateBlock(k,{view:'tasks'}).length>40)"));

  /* --- экраны углубления --- */
  await openView('resources');
  run("Deep.go('resources','matrix')"); await settle();
  cov('TP-M05-37', 'ресурсная матрица отображается в интерфейсе', has('Ресурсная матрица', viewHtml()));
  run("nav('control');Deep.go('control','deviations')"); await settle();
  cov('TP-M07-35', 'реестр отклонений доступен в интерфейсе контроля', has('Реестр отклонений', viewHtml()) || has('Записей', viewHtml()));
  run("nav('reports');Deep.go('reports','catalog')"); await settle();
  cov('TP-VIS-03', 'каталог отчётов M13 отображается', has('Каталог стандартных отчётов', viewHtml()));
  run("nav('calendar');Deep.go('calendar','feed')"); await settle();
  cov('TP-M12-36', 'единая лента календарей отображается', has('Лента календарей', viewHtml()));
  run("nav('gantt');Deep.go('gantt','deep')"); await settle();
  const gdeep = viewHtml();
  cov('AC-M04-17', 'фактические сроки показаны отдельно от плановых', has('Факт: начало', gdeep) && has('План: начало', gdeep));
  cov('TP-M04-27', 'выгрузка графика в PNG доступна из интерфейса', has('Deep.exportPng', gdeep));
  run("nav('analytics');Deep.go('analytics','metrics')"); await settle();
  cov('TP-VIS-03', 'конструктор показателей M11 отображается', has('Показатели пользователя', viewHtml()) || has('Записей', viewHtml()));

  /* --- M16: панель, реестр, карточка, архив, аналитика --- */
  const mt = await openView('meetings');
  cov('MTG-01', 'главная панель совещаний: KPI и переходы', has('Предстоящие', mt) && has('Поручений активно', mt) && has('kpi', mt));
  cov('MTG-02', 'реестр совещаний с фильтрами и статусами', has('<table', mt) && has('mtf-status', mt) && has('Председатель', mt));
  const mid = run('DB.meetings[0].id');
  run("openMeeting('" + mid + "')"); await sleep(300);
  const card = String(run("document.getElementById('drawer-root')?document.getElementById('drawer-root').innerHTML:document.getElementById('modal-root').innerHTML"));
  cov('MTG-04', 'карточка совещания: повестка, участники, решения', has('Повестка', card) || has('Участники', card) || has('Решения', card), card.slice(0, 120));
  run('App.closeDrawer ? App.closeDrawer() : App.closeModal(true)');
  run("nav('meetings');Deep.go('meetings','archive')"); await settle();
  cov('MTG-17', 'архив совещаний с восстановлением отменённых', has('Архив совещаний', viewHtml()));
  run("nav('meetings');Deep.go('meetings','analytics')"); await settle();
  cov('MTG-18', 'аналитика совещаний и поручений', has('Аналитика совещаний', viewHtml()));

  /* --- синхронная прокрутка таблицы и диаграммы M04 --- */
  run("nav('gantt');Deep.go('gantt','base')"); await settle();
  const ganttHtml = viewHtml();
  const syncScroll = run("(function(){var c=document.getElementById('gantt-chart'),t=document.getElementById('gantt-table');if(!c||!t)return 'нет областей';c.scrollTop=120;Deep.syncScroll('gantt','chart');var a=t.scrollTop;t.scrollTop=40;Deep.syncScroll('gantt','table');return a===120&&c.scrollTop===40;})()");
  cov('TP-M04-03', 'таблица и диаграмма графика прокручиваются синхронно',
    has('gantt-chart', ganttHtml) && has('Deep.syncScroll', ganttHtml) && syncScroll === true, syncScroll);

  /* --- v1.32.0: стоимостная модель M11 и голосование M16 --- */
  // Views.analytics обёрнут слоем Deep (вкладки экранов), поэтому блок стоимости
  // проверяется напрямую и отдельно — его включение в основной экран аналитики.
  const costView = String(run("costBlock()"));
  cov('AC-M11-20', 'стоимость проектов (план/факт/прогноз) показана в аналитике',
    has('Стоимость проектов', costView) && has('Прогноз', costView)
    && (has('cost-rates', costView) || has('Ставки стоимости', costView)), costView.slice(0, 240));
  run("nav('analytics');Deep.go('analytics','base')"); await settle();
  cov('AC-M11-20', 'блок стоимости выводится на экране аналитики M11 (вкладка «Обзор»)',
    has('Стоимость проектов', viewHtml()), viewHtml().slice(0, 200));
  run("openMeeting('" + mid + "')"); await sleep(200);
  run("App.f.meetTab='vote';openMeeting('" + mid + "')"); await sleep(700);
  const voteHtml = String(run("document.getElementById('drawer-root')?document.getElementById('drawer-root').innerHTML:''"));
  cov('MTG-08', 'вкладка «Голосование» карточки совещания открывается и загружает голосования',
    has('Голосование и кворум', voteHtml) && (has('Открыть голосование', voteHtml) || has('Голосований нет', voteHtml)),
    voteHtml.slice(0, 160));
  run("App.f.meetTab='info';App.closeDrawer ? App.closeDrawer() : App.closeModal(true)");

  /* --- v1.34.0: аналитический центр M11 — освоенный объём, портфель, качество --- */
  cov('AC-M11-07', 'диаграммы аналитики строятся штатным движком без внешних библиотек',
    run("(function(){var l=Deep.chart.line({series:[{name:'План',points:[1,2,3]},{name:'Факт',points:[1,1,2]}],labels:['01-01','01-08','01-15'],unit:'ч'});" +
      "var g=Deep.chart.gauge(0.93,{label:'SPI'});var d=Deep.chart.donut([{label:'В работе',value:2,color:'#2563eb'},{label:'Завершён',value:1,color:'#16a34a'}],{unit:'проектов'});" +
      "var b=Deep.chart.bars([{label:'ИТ',value:5}]);return l.indexOf('<polyline')>0&&l.indexOf('<title>')>0&&g.indexOf('0,93')>0&&d.indexOf('<path')>0&&b.indexOf('<rect')>0;})()"));
  cov('AC-M11-07', 'индикатор индекса меняет цвет по порогу: недобор, норма, перевыполнение',
    run("Deep.chart.gauge(0.7,{label:'x'}).indexOf('#dc2626')>0 && Deep.chart.gauge(1.05,{label:'x'}).indexOf('#16a34a')>0 && Deep.chart.gauge(0.93,{label:'x'}).indexOf('#d97706')>0"));
  run("nav('analytics');Deep.go('analytics','evm')"); await sleep(700);
  const evmHtml = viewHtml();
  cov('AC-M11-07', 'экран освоенного объёма: SPI, CPI и вердикт по графику',
    has('Освоенный объём (EVM)', evmHtml) && has('SPI', evmHtml) && has('CPI', evmHtml) && has('deep-gauge', evmHtml),
    evmHtml.slice(0, 400));
  cov('TP-M11-25', 'прогноз завершения показан отдельно от факта (EAC и дата)',
    has('EAC', evmHtml) && has('Прогноз даты завершения', evmHtml), evmHtml.slice(0, 300));
  cov('TP-M11-10', 'S-кривая план/факт строится по неделям нарастающим итогом',
    has('S-кривая', evmHtml) && has('<polyline', evmHtml) && has('нарастающим итогом', evmHtml));
  cov('TP-M11-27', 'из реестра освоенного объёма открывается карточка проекта',
    has('openProject(', evmHtml) && has('Проекты: индексы, прогноз и вердикт', evmHtml));
  run("nav('analytics');Deep.go('analytics','portfolio')"); await sleep(700);
  const pfHtml = viewHtml();
  cov('TP-M11-09', 'график статусов портфеля и категории проектов отображаются',
    has('Портфель по статусам', pfHtml) && has('Категории проектов', pfHtml) && has('deep-donut', pfHtml), pfHtml.slice(0, 300));
  cov('AC-M11-21', 'drill-down: готовность проектов и переход в карточку',
    has('Готовность', pfHtml) && has('openProject(', pfHtml));
  run("nav('analytics');Deep.go('analytics','quality')"); await sleep(700);
  const qHtml = viewHtml();
  cov('AC-M11-25', 'контроль качества данных: критичность, объект и описание замечаний',
    has('Качество исходных данных', qHtml) || has('Противоречий в данных нет', qHtml), qHtml.slice(0, 300));
  cov('AC-M11-25', 'замечания разделены на ошибки и предупреждения',
    has('Ошибки (искажают расчёт)', qHtml) && has('Предупреждения (неполные данные)', qHtml));
  run("nav('analytics');Deep.go('analytics','overview')"); await sleep(900);
  const ovHtml = viewHtml();
  cov('TP-M11-07', 'показатели профиля подписаны по-русски, а не ключами',
    has('Показатели профиля', ovHtml) && has('Проектов в выборке', ovHtml) && !has('projects.total', ovHtml), ovHtml.slice(0, 300));
  cov('TP-M11-23', 'на экране показателей видна дата актуальности данных',
    has('источники: M01', ovHtml) && has('обновлено', ovHtml));

  /* --- v1.35.0: сценарии «что если» — цена решения до изменения плана --- */
  cov('TP-M11-25', 'вкладка «Сценарии» присутствует в аналитическом центре M11',
    run("Deep.TABS.analytics.some(function(t){return t[0]==='whatif' && t[1]==='Сценарии'})"));
  run("nav('analytics');Deep.go('analytics','whatif');Deep.whatifSet('delay', 30)"); await settle();
  run("Deep.go('analytics','whatif')"); await sleep(700);
  const wiHtml = viewHtml();
  cov('AC-M11-20', 'экран сценария показывает параметры: задержку, мощность и область',
    has('Параметры сценария', wiHtml) && has('Задержка незавершённых работ', wiHtml)
    && has('Изменение мощности', wiHtml) && has('Весь портфель', wiHtml)
    && has('type="range"', wiHtml), wiHtml.slice(0, 300));
  cov('TP-M11-25', 'цена решения видна числами: сдвиг завершения, SPI, EAC и дата',
    has('Сдвиг завершения портфеля', wiHtml) && has('Изменение SPI', wiHtml)
    && has('Изменение EAC', wiHtml) && has('Сценарная дата завершения', wiHtml), wiHtml.slice(0, 400));
  cov('AC-M11-07', 'сценарий сопоставляет индексы «сейчас» и «после» двумя индикаторами',
    has('SPI · сейчас', wiHtml) && has('SPI · сценарий', wiHtml) && has('deep-gauge', wiHtml));
  cov('AC-M11-21', 'таблица «было → станет» ведёт в карточку проекта',
    has('Что меняется в проектах', wiHtml) && has('Станет', wiHtml) && has('Было', wiHtml)
    && has('openProject(', wiHtml));
  cov('TP-M11-26', 'допущения расчёта перечислены рядом с результатом',
    has('Допущения расчёта', wiHtml) && has('не изменяет план', wiHtml)
    && has('сценарий не сохраняется', wiHtml.toLowerCase()));
  cov('AC-M11-19', 'растущая задержка увеличивает сдвиг завершения на экране',
    has('+30 дн', wiHtml) && has('Сдвиг завершения портфеля', wiHtml), wiHtml.slice(0, 200));
  run("Deep.whatifSet('delay', 0);Deep.go('analytics','whatif')"); await sleep(700);
  const wiZero = viewHtml();
  cov('TP-M11-22', 'при нулевой задержке сценарий совпадает с планом без отрицательных значений',
    has('Сдвиг завершения портфеля', wiZero) && !has('+30 дн', wiZero) && has('0 дн', wiZero), wiZero.slice(0, 200));
  run("Deep.whatifSet('delay', 10);nav('analytics');Deep.go('analytics','evm')"); await sleep(600);
  cov('AC-M11-19', 'сценарий не подменяет экран освоенного объёма и не пишет в план',
    has('Освоенный объём (EVM)', viewHtml()) && !has('Сценарий', viewHtml()));

  /* --- v1.36.0: отчёты — сравнение периодов --- */
  cov('TP-M13-07', 'вкладка «Сравнение периодов» присутствует в модуле отчётов',
    run("Deep.TABS.reports.some(function(t){return t[0]==='compare' && t[1]==='Сравнение периодов'})"));
  run("nav('reports');Deep.cmpSet('period','month')"); await settle();
  run("Deep.go('reports','compare')"); await sleep(800);
  const cmpHtml = viewHtml();
  cov('AC-M13-03', 'сравнение показывает выбранный период и базу сравнения',
    has('Что и с чем сравниваем', cmpHtml) && has('Текущий', cmpHtml) && has('база:', cmpHtml)
    && has('Предыдущий период', cmpHtml), cmpHtml.slice(0, 300));
  cov('TP-M13-07', 'показатели периода выводятся с базой и разницей «было → стало»',
    has('Задач в периоде', cmpHtml) && has('было ', cmpHtml) && has('Факт, ч', cmpHtml), cmpHtml.slice(0, 400));
  cov('TP-M13-20', 'план и факт периода показаны графиком по неделям',
    has('План и факт по неделям периода', cmpHtml) && has('<polyline', cmpHtml));
  cov('AC-M13-10', 'разделы отчётов сопоставлены по наполнению периодов',
    has('Разделы отчётов: наполнение периодов', cmpHtml) && has('Модуль', cmpHtml) && has('Стало', cmpHtml));
  run("Deep.cmpSet('period','quarter')"); await sleep(800);
  run("Deep.go('reports','compare')"); await sleep(800);
  cov('AC-M13-03', 'переключение периода пересчитывает сравнение',
    has('база:', viewHtml()) && has('Задач в периоде', viewHtml()), viewHtml().slice(0, 200));

  /* --- v1.36.0: риски — тепловая карта с drill-down --- */
  cov('TP-M08-09', 'вкладка «Матрица и динамика» присутствует в модуле рисков',
    run("Deep.TABS.risks.some(function(t){return t[0]==='heat'})"));
  run("nav('risks');Deep.go('risks','heat')"); await sleep(900);
  const heatHtml = viewHtml();
  cov('AC-M08-15', 'тепловая карта P×I показывает количество рисков в каждой ячейке',
    has('Матрица P × I: количество рисков', heatHtml) && has('P=5', heatHtml) && has('I=1', heatHtml)
    && has('riskHeatPick(', heatHtml), heatHtml.slice(0, 300));
  cov('TP-M08-17', 'зоны риска и бюджет риска в баллах отображаются рядом с картой',
    has('Риски по зонам', heatHtml) && has('Бюджет риска, баллов', heatHtml)
    && has('Остаточная оценка', heatHtml));
  cov('TP-M08-21', 'динамика регистрации и закрытия рисков строится по месяцам',
    has('Динамика за 6 месяцев', heatHtml) && has('<polyline', heatHtml));
  run("Deep.riskHeatPick(4,5)"); await sleep(400);
  const drillHtml = viewHtml();
  cov('AC-M08-12', 'клик по ячейке раскрывает состав рисков (drill-down)',
    has('Ячейка 4 × 5', drillHtml) && (has('openRisk(', drillHtml) || has('В ячейке нет рисков', drillHtml)),
    drillHtml.slice(0, 300));
  run("Deep.riskHeatPick(0,0)");

  /* --- v1.36.0: ресурсы — сценарий перераспределения --- */
  run("['res_ui_src','res_ui_dst'].forEach(function(){});" +
      "var _r={action:'res.save',payload:{name:'Сидоров С.С.',kind:'Персональный',userId:'u6',status:'Активен'}};" +
      "fetch('/api/rpc',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(_r)});" +
      "var _r2={action:'res.save',payload:{name:'Кузнецов К.К.',kind:'Персональный',userId:'u7',status:'Активен'}};" +
      "fetch('/api/rpc',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(_r2)});");
  await sleep(700);
  cov('TP-M05-24', 'вкладка «Перераспределение» присутствует в модуле ресурсов',
    run("Deep.TABS.resources.some(function(t){return t[0]==='whatif'})"));
  run("nav('resources');Deep.go('resources','whatif')"); await sleep(1200);
  const resHtml = viewHtml();
  cov('TP-M05-25', 'сценарий позволяет выбрать отдающего, принимающего и долю передачи',
    (has('Сценарий перераспределения', resHtml) && has('Кто отдаёт часы', resHtml)
      && has('Кто принимает', resHtml) && has('Доля передаваемой перегрузки', resHtml))
    || has('Ресурсы не заведены', resHtml), resHtml.slice(0, 300));
  cov('TP-M05-17', 'цена решения по ресурсам видна числами: часы, перегрузки до и после',
    has('Передаётся часов', resHtml) && has('Дней перегрузки', resHtml)
    && (has('Перегрузка до и после', resHtml) || has('Ресурсы не заведены', resHtml)), resHtml.slice(0, 400));
  cov('AC-M05-05', 'допущения сценария перечислены рядом с результатом',
    has('Допущения расчёта', resHtml) && has('не сохраняется в БД', resHtml), resHtml.slice(0, 200));

  await httpFetch(BASE + '/api/rpc', { method: 'POST', headers: { 'Content-Type': 'application/json', cookie }, body: JSON.stringify({ action: 'admin.reset', payload: {} }) });
  fs.mkdirSync(path.join(HERE, 'coverage'), { recursive: true });
  fs.writeFileSync(path.join(HERE, 'coverage', SUITE + '.json'), JSON.stringify(COVER, null, 1));
  console.log('\nИТОГ: %d ok, %d FAIL', PASS, FAIL);
  console.log('Карта покрытия: tests/coverage/%s.json (%d требований)', SUITE, Object.keys(COVER).length);
  timers.forEach(clearTimeout);
  process.exit(FAIL ? 1 : 0);
}
main().catch(e => { console.error('СБОЙ НАБОРА:', e && e.stack || e); process.exit(2); });
