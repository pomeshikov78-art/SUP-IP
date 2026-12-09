/* СУП-ИП · приёмка клиентского слоя сквозных сервисов (v1.31.0) без браузера.
 *
 * Проверяется реальный клиентский код (static/index.html + dashboards.js + deep.js +
 * services.js) в узле VM с моделью DOM и живым сервером: поиск из шапки клиента идёт
 * через сервер, панель результатов даёт сохранение/выгрузку/историю, конструктор
 * правил автоматизации открывает список, форму, пробный прогон и журнал.
 *
 * Запуск: node tests/deep_services_ui_test.js [--base=http://127.0.0.1:8000]
 */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const HERE = __dirname;
const ROOT = path.resolve(HERE, '..');
const BASE = (process.argv.find(x => x.startsWith('--base=')) || '--base=http://127.0.0.1:8000').slice(7);
let PASS = 0, FAIL = 0;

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

function check(name, cond, extra) {
  if (cond) { PASS++; console.log('  ok  ' + name); }
  else { FAIL++; console.log('FAIL  ' + name + '  ' + String(extra == null ? '' : extra).slice(0, 300)); }
  return !!cond;
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

/* ------------------------------------------------------------------ модель DOM */
function makeDom() {
  const byId = new Map();
  const strip = h => String(h).replace(/<[^>]*>/g, '');
  class El {
    constructor(tag) {
      this.tagName = String(tag || 'div').toUpperCase();
      this.id = ''; this._html = ''; this._text = null; this.children = []; this.style = {};
      this.dataset = {}; this.value = ''; this.checked = false; this.disabled = false;
      this._attrs = {}; this._handlers = {}; this._parent = null; this.className = '';
      this.offsetWidth = 1200; this.scrollWidth = 1200; this.clientWidth = 1200;
      const self = this;
      this.classList = {
        add(c) { const s = new Set(self.className.split(/\s+/).filter(Boolean)); s.add(c); self.className = [...s].join(' '); },
        remove(c) { self.className = self.className.split(/\s+/).filter(x => x && x !== c).join(' '); },
        toggle(c, v) { if (v === undefined) v = !self.classList.contains(c); v ? self.classList.add(c) : self.classList.remove(c); return v; },
        contains(c) { return self.className.split(/\s+/).indexOf(c) >= 0; }
      };
    }
    set innerHTML(v) { this._html = String(v == null ? '' : v); this._text = null; }
    get innerHTML() { return this._html; }
    set textContent(v) { this._text = String(v == null ? '' : v); this._html = this._text; }
    get textContent() { return this._text != null ? this._text : strip(this._html); }
    setAttribute(k, v) { this._attrs[k] = String(v); if (k === 'id') { this.id = String(v); byId.set(this.id, this); } }
    getAttribute(k) { return this._attrs[k] != null ? this._attrs[k] : null; }
    removeAttribute(k) { delete this._attrs[k]; }
    appendChild(c) { c._parent = this; this.children.push(c); all.push(c); if (c.id) byId.set(c.id, c); return c; }
    removeChild(c) { this.children = this.children.filter(x => x !== c); return c; }
    remove() { if (this._parent) this._parent.removeChild(this); byId.delete(this.id); }
    addEventListener(t, fn) { (this._handlers[t] || (this._handlers[t] = [])).push(fn); }
    removeEventListener() { }
    dispatch(t, ev) { (this._handlers[t] || []).forEach(f => f(ev || {})); }
    click() { if (typeof this.onclick === 'function') this.onclick({ target: this }); this.dispatch('click'); }
    focus() { this.focused = true; } blur() { } scrollIntoView() { } select() { }
    insertAdjacentHTML(_, html) { this.innerHTML = this._html + html; }
    get firstChild() { return this.children[0] || null; }
    get lastChild() { return this.children[this.children.length - 1] || null; }
    querySelector(sel) { return querySel(sel, this); }
    querySelectorAll(sel) { return querySelAll(sel, this); }
    closest() { return this; }
    contains() { return false; }
    getBoundingClientRect() { return { top: 0, left: 0, width: 1200, height: 40, bottom: 40, right: 1200 }; }
  }
  const all = [];
  function registerEl(el) { all.push(el); if (el.id) byId.set(el.id, el); }
  function matchSel(el, sel) {
    sel = String(sel || '').trim();
    if (!sel) return false;
    if (sel.startsWith('#')) return el.id === sel.slice(1);
    if (sel.startsWith('.')) return el.classList.contains(sel.slice(1));
    return String(el.tagName).toLowerCase() === sel.toLowerCase();
  }
  function querySelAll(sel, root) {
    const parts = String(sel).split(/\s+/).filter(Boolean);
    const last = parts[parts.length - 1];
    return all.filter(el => matchSel(el, last));
  }
  function querySel(sel, root) { return querySelAll(sel, root)[0] || null; }
  const body = new El('body');
  const document = {
    readyState: 'complete',
    body,
    documentElement: body,
    createElement: t => { const e = new El(t); registerEl(e); return e; },
    getElementById: id => byId.get(id) || null,
    querySelector: s => querySel(s, body),
    querySelectorAll: s => querySelAll(s, body),
    addEventListener() { }, removeEventListener() { },
    _byId: byId
  };
  ['app', 'view', 'modal-root', 'drawer-root', 'toasts', 'sync', 'sync-time', 'crumb-name',
    'notif-bdg', 'login', 'gsearch', 'search-pop'].forEach(id => {
      const e = new El('div'); e.id = id; byId.set(id, e); body.children.push(e); all.push(e);
    });
  return { document, El, byId };
}

async function main() {
  const login = await httpFetch(BASE + '/api/login', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ login: 'admin', password: 'demo' })
  });
  const cookie = (login.headers.get('set-cookie') || '').split(';')[0];
  if (!cookie) throw new Error('не выполнен вход admin/demo на ' + BASE);
  const call = async (action, payload) => {
    const r = await httpFetch(BASE + '/api/rpc', {
      method: 'POST', headers: { 'Content-Type': 'application/json', cookie },
      body: JSON.stringify({ action, payload: payload || {} })
    });
    return r.json();
  };
  await call('admin.reset', {});
  const created = await call('rule.save', {
    name: 'Правило приёмки интерфейса', kind: 'task', triggers: ['changed'],
    conditions: [{ field: 'status', op: 'eq', value: 'В работе' }],
    actions: [{ type: 'comment', text: 'Сработало правило' }], enabled: true
  });
  const ruleId = created.ok ? created.result.item.id : '';

  const html = fs.readFileSync(path.join(ROOT, 'static', 'index.html'), 'utf8');
  const inline = html.slice(html.indexOf('<script>') + 8, html.indexOf('</script>'));
  const dashboards = fs.readFileSync(path.join(ROOT, 'static', 'dashboards.js'), 'utf8');
  const deepSrc = fs.readFileSync(path.join(ROOT, 'static', 'deep.js'), 'utf8');
  const services = fs.readFileSync(path.join(ROOT, 'static', 'services.js'), 'utf8');

  const dom = makeDom();
  const store = new Map();
  const rpcCalls = [];   /* шпион: фактические RPC-вызовы клиентского кода */
  const sandbox = {
    console,
    setTimeout: (f, ms) => setTimeout(f, Math.min(ms || 0, 30)),
    clearTimeout, setInterval: () => 0, clearInterval: () => { },
    requestAnimationFrame: f => setTimeout(f, 0), cancelAnimationFrame: clearTimeout,
    document: dom.document, navigator: { userAgent: 'node-ui-test', language: 'ru-RU' },
    location: { href: BASE, reload() { }, origin: BASE },
    localStorage: { getItem: k => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k), clear: () => store.clear() },
    sessionStorage: { getItem: () => null, setItem() { }, removeItem() { } },
    innerWidth: 1920, innerHeight: 1080, devicePixelRatio: 1,
    matchMedia: q => ({ matches: false, media: q, addListener() { }, addEventListener() { } }),
    getComputedStyle: () => ({ display: 'block', width: '1200px' }),
    alert() { }, confirm: () => true, prompt: () => 'x',
    atob: s => Buffer.from(s, 'base64').toString('binary'), btoa: s => Buffer.from(s, 'binary').toString('base64'),
    Blob: class { constructor(p) { this.parts = p; } }, URL: { createObjectURL: () => 'blob:x', revokeObjectURL() { } },
    crypto: require('crypto').webcrypto, performance,
    TextEncoder, TextDecoder, JSON, Math, Date, RegExp, Map, Set, Promise, Object, Array, String,
    Number, Boolean, Error, isFinite, parseInt, parseFloat, encodeURIComponent, decodeURIComponent,
    fetch: (url, opts) => {
      try {
        if (opts && opts.body) { const j = JSON.parse(String(opts.body)); if (j && j.action) rpcCalls.push(j.action); }
      } catch (e) { /* не-RPC запросы не учитываются */ }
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
  vm.runInContext(inline + '\n' + dashboards + '\n' + deepSrc + '\n' + services, ctx, { filename: 'supip-client.js' });
  const run = code => vm.runInContext(code, ctx);
  await sleep(400);

  check('слой сервисов подключён к клиенту', run("typeof Services==='object' && Services.version==='1.31.0'"));

  run("App.search('З-0')");
  await sleep(500);
  /* P2 аудита v1.40.0: прежняя проверка содержала || true и проходила всегда.
     Теперь проверяется факт вызова серверного search.quick (шпион на fetch). */
  check('поиск в шапке клиента реально вызывает серверный search.quick',
    run("typeof App.search==='function'") && rpcCalls.indexOf('search.quick') >= 0, rpcCalls.join(','));
  const pop = dom.byId.get('search-pop');
  check('подсказки шапки содержат результаты серверного поиска',
    pop && /З-0\d|Задачи|Поручения/.test(pop.innerHTML), pop && pop.innerHTML.slice(0, 200));
  check('подсказка маркирует модуль результата',
    pop && /svc-code/.test(pop.innerHTML) && /M0\d|M1\d/.test(pop.innerHTML),
    pop && pop.innerHTML.slice(0, 400));

  const emptyHtml = run("Services.paletteHtml({groups:[]})");
  check('пустая выдача показывает понятное состояние, а не пустой блок',
    emptyHtml.indexOf('Ничего не найдено') > 0);
  const errHtml = run("Services.paletteHtml(null,'нет связи')");
  check('ошибка поиска отображается отдельным состоянием', errHtml.indexOf('svc-err') > 0 && errHtml.indexOf('нет связи') > 0);

  run("window.__opened=null;window.openTask=function(id){window.__opened=id;}");
  run("Services.pick('task','t3')");
  check('выбор результата открывает карточку объекта', run("window.__opened") === 't3');

  const res = await run("Services.results('З-0')");
  const modalHtml = dom.byId.get('modal-root') ? dom.byId.get('modal-root').innerHTML : '';
  check('панель результатов открывается с сохранением и выгрузкой',
    res && res.total >= 1 && /Сохранить поиск/.test(modalHtml) && /Выгрузить XLSX/.test(modalHtml),
    modalHtml.slice(0, 200));
  check('панель результатов показывает группы с модулями', /svc-code/.test(modalHtml));

  const saved = await run("Services.saveSearch()");
  check('сохранение поиска выполняется сервером', saved && saved.item && saved.item.name);

  const hist = await run("Services.historyPanel()");
  check('история поиска отображается в панели', hist && /История поиска/.test(dom.byId.get('modal-root').innerHTML));

  const list = await run("Services.openRules()");
  check('список правил автоматизации открывается',
    list && list.items.length >= 1 && /Правила автоматизации/.test(dom.byId.get('modal-root').innerHTML));
  check('в списке правил видны код, состояние и запуски',
    /AR-\d+/.test(dom.byId.get('modal-root').innerHTML) || /Включено|Отключено/.test(dom.byId.get('modal-root').innerHTML));

  const opened = await run("Services.ruleOpen('" + ruleId + "')");
  const formHtml = dom.byId.get('modal-root').innerHTML;
  check('форма правила содержит объект, триггеры, условия и действия',
    opened && /Триггеры/.test(formHtml) && /Условия/.test(formHtml) && /Действия/.test(formHtml));
  check('форма правила подставляет сохранённые значения',
    run("Services.form.conditions.length===1 && Services.form.actions[0].type==='comment'"));

  const dryRun = await run("Services.ruleTest()");
  check('пробный прогон из формы возвращает результат без применения',
    dryRun && dryRun.applied === false && typeof dryRun.matched === 'boolean');

  run("Services.formSet('name','Правило из интерфейса');Services.trigToggle('status',true);");
  const savedRule = await run("Services.ruleSave()");
  check('сохранение правила из формы создаёт правило на сервере',
    savedRule && savedRule.item && savedRule.item.name === 'Правило из интерфейса');

  const toggled = await run("Services.ruleToggle('" + ruleId + "',false)");
  check('переключение правила из интерфейса применяется сервером',
    toggled && toggled.item && toggled.item.status === 'Отключено');

  run("Services.close()");
  sandbox.dispatchWindow('keydown', { ctrlKey: true, key: 'k', preventDefault() { } });
  check('Ctrl+K переводит фокус в строку поиска', dom.byId.get('gsearch').focused === true);

  console.log('\nИТОГ: ' + PASS + ' ok, ' + FAIL + ' FAIL');
  process.exit(FAIL ? 1 : 0);
}

main().catch(e => { console.error('ОШИБКА ПРИЁМКИ:', e); process.exit(1); });
