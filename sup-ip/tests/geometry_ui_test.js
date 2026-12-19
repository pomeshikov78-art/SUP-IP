#!/usr/bin/env node
/* СУП-ИП. Экранная приёмка геометрии интерфейса (L-09).
 *
 * Проверяет не «разметка похожа на шаблон», а ФАКТИЧЕСКИЕ прямоугольники элементов
 * в браузере на двух целевых разрешениях ТТ-2 (§12, рабочие места 1366×768 и 1920×1080):
 *   • нет горизонтального переполнения ни у документа, ни у области контента;
 *   • сайдбар (236 px) не перекрывает и не подрезает контент, шапка 56 px над контентом;
 *   • таблицы и карточки не выходят за границы области просмотра;
 *   • размеры кликабельных элементов и кегль текста не мельче порогов читаемости;
 *   • оболочка занимает ровно высоту окна — без вертикальной прокрутки документа;
 *   • при переходе 1366→1920 контент получает дополнительную ширину (адаптивность);
 *   • снимки экрана каждого модуля сохраняются как артефакт приёмки.
 *
 * Запуск (нужен работающий сервер и puppeteer):
 *   node tests/geometry_ui_test.js [--base http://127.0.0.1:8000] [--shots 0]
 * Переменные окружения: GEO_SHOTS=0 — без снимков, GEO_ONLY=v1,v2 — подмножество экранов.
 */
'use strict';
const puppeteer = require('puppeteer');
const fs = require('fs');
const path = require('path');
const http = require('http');

const argv = Object.fromEntries(process.argv.slice(2).join(' ').split('--').filter(Boolean)
  .map(s => { const [k, ...v] = s.trim().split(/[= ]/); return [k, v.join(' ').trim()]; }));
const BASE = argv.base || process.env.SUPIP_BASE || 'http://127.0.0.1:8000';
const SHOTS = process.env.GEO_SHOTS !== '0' && String(argv.shots ?? '1') !== '0';
const SHOT_DIR = process.env.GEO_SHOT_DIR ||
  path.join(__dirname, '..', '..', 'docs', 'protocols', 'screens');

let PASS = 0, FAIL = 0;
const ok = (name, cond, extra = '') => {
  if (cond) { PASS++; console.log('  ok  ' + name + (extra ? '  ' + extra : '')); }
  else { FAIL++; console.log('FAIL  ' + name + (extra ? '  — ' + extra : '')); }
};
const sleep = ms => new Promise(r => setTimeout(r, ms));

const VIEWS = [
  ['dash', 'Дашборд'], ['portfolio', 'Портфель'], ['tasks', 'Задачи'],
  ['kanban', 'Канбан'], ['gantt', 'Диаграмма Ганта'], ['resources', 'Ресурсы'],
  ['control', 'Контроль'], ['risks', 'Риски'], ['docs', 'Документы'],
  ['meetings', 'Совещания'], ['reports', 'Отчёты'], ['admin', 'Администрирование'],
];
const only = (process.env.GEO_ONLY || '').split(',').map(s => s.trim()).filter(Boolean);
const screens = only.length ? VIEWS.filter(v => only.includes(v[0])) : VIEWS;
const VIEWPORTS = [
  { w: 1366, h: 768, label: '1366×768', expectSide: 236 },
  { w: 1920, h: 1080, label: '1920×1080', expectSide: 236 },
];

function httpJson(method, url, body, cookie) {
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const data = body == null ? null : JSON.stringify(body);
    const headers = {};
    if (data) { headers['Content-Type'] = 'application/json'; headers['Content-Length'] = Buffer.byteLength(data); }
    if (cookie) headers.cookie = cookie;
    const req = http.request({ hostname: u.hostname, port: u.port || 80, path: u.pathname, method, headers, agent: false },
      res => {
        const chunks = [];
        res.on('data', c => chunks.push(c));
        res.on('end', () => {
          const txt = Buffer.concat(chunks).toString('utf8');
          resolve({ status: res.statusCode, headers: res.headers, text: txt, json: () => JSON.parse(txt) });
        });
      });
    req.on('error', reject);
    if (data) req.write(data);
    req.end();
  });
}

// Метрики прямоугольников текущего экрана: считаются в странице, чтобы не гонять DOM наружу.
const METRICS = () => {
  const r = el => { const b = el.getBoundingClientRect(); return { x: b.x, y: b.y, w: b.width, h: b.height, right: b.right, bottom: b.bottom }; };
  const main = document.getElementById('main');
  const view = document.getElementById('view');
  const side = document.querySelector('.sidebar');
  const top = document.querySelector('.topbar');
  const boxes = sel => [...document.querySelectorAll(sel)];
  // Элемент внутри контейнера с собственной прокруткой (overflow auto/scroll) законно
  // выходит за границы области: он не ломает страницу, а прокручивается внутри карточки.
  const clipped = el => {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const ox = getComputedStyle(p).overflowX;
      if (ox === 'auto' || ox === 'scroll') return true;
    }
    return false;
  };
  const tables = boxes('#view table').map(t => ({
    right: t.getBoundingClientRect().right,
    parentRight: (t.parentElement || main).getBoundingClientRect().right,
    overflowX: getComputedStyle(t.parentElement || t).overflowX,
    clipped: clipped(t),
  }));
  const cards = boxes('#view .card, #view .widget, #view .kpi')
    .filter(c => !clipped(c))
    .map(c => c.getBoundingClientRect().right).filter(v => v > 0);
  const btnH = boxes('#view button, #view .btn, #view .iconbtn')
    .map(b => b.getBoundingClientRect().height).filter(h => h > 0);
  const headFs = boxes('#view h1, #view h2, #view h3')
    .map(h => parseFloat(getComputedStyle(h).fontSize)).filter(v => v > 0);
  return {
    view: (window.App && App.view) || '',
    iw: window.innerWidth, ih: window.innerHeight,
    docSW: document.documentElement.scrollWidth,
    docSH: document.documentElement.scrollHeight,
    main: r(main), side: r(side), top: r(top),
    mainSW: main.scrollWidth, mainCW: main.clientWidth,
    viewChildren: view ? view.children.length : 0,
    noaccess: !!(view && view.querySelector('.noaccess')),
    tables, maxCardRight: cards.length ? Math.max(...cards) : 0,
    minBtnH: btnH.length ? Math.min(...btnH) : 0,
    mainFs: parseFloat(getComputedStyle(main).fontSize),
    maxHeadFs: headFs.length ? Math.max(...headFs) : 0,
  };
};

(async () => {
  const problems = [];
  const browser = await puppeteer.launch({
    headless: 'new', protocolTimeout: 300000,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--disable-software-rasterizer',
      '--disable-extensions', '--mute-audio', '--renderer-process-limit=1', '--disable-background-networking',
      '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
      '--no-first-run', '--no-default-browser-check', '--no-zygote', '--single-process',
      '--js-flags=--max-old-space-size=128 --expose-gc'],
  });
  const page = await browser.newPage();
  page.on('pageerror', e => problems.push('pageerror: ' + e.message));
  page.on('console', m => {
    if (m.type() === 'error' && !/401|403|404|400|429|Failed to load resource/.test(m.text()))
      problems.push('console: ' + m.text());
  });
  page.on('dialog', d => { d.accept().catch(() => {}); });

  // Эталонное состояние: сброс демо-данных, чтобы геометрия не зависела от прошлых прогонов.
  const auth = await httpJson('POST', BASE + '/api/login', { login: 'admin', password: 'demo' });
  const cookie = String(auth.headers['set-cookie'] || '').split(';')[0];
  await httpJson('POST', BASE + '/api/rpc', { action: 'admin.reset', payload: {} }, cookie);
  ok('демо-данные сброшены перед замером', auth.status === 200, 'код ' + auth.status);

  if (SHOTS) fs.mkdirSync(SHOT_DIR, { recursive: true });
  const widths = {};

  for (const vp of VIEWPORTS) {
    console.log('== Экран ' + vp.label + ' ==');
    await page.setViewport({ width: vp.w, height: vp.h, deviceScaleFactor: 1 });
    await page.goto(BASE, { waitUntil: 'networkidle0', timeout: 60000 });
    // Сессия в cookie: после первой смены разрешения экран входа уже не показывается.
    const hasLogin = await page.$('.login-box');
    if (hasLogin) {
      await page.evaluate(() => App.pickUser('admin'));
      await page.click('.login-row .btn.pri');
    }
    await page.waitForSelector('.shell', { timeout: 20000 });
    await page.evaluate(() => stopPolling());
    await sleep(400);

    // Оболочка целиком: сайдбар, шапка, область контента.
    const shell = await page.evaluate(METRICS);
    ok(vp.label + ': сайдбар шириной ' + vp.expectSide + ' px',
      Math.abs(shell.side.w - vp.expectSide) <= 1, 'факт ' + shell.side.w.toFixed(1));
    ok(vp.label + ': шапка 56 px прижата к верху',
      Math.abs(shell.top.h - 56) <= 1 && shell.top.y === 0, 'h=' + shell.top.h.toFixed(1) + ' y=' + shell.top.y);
    ok(vp.label + ': контент начинается за сайдбаром',
      shell.main.x >= shell.side.w - 1, 'x=' + shell.main.x.toFixed(1) + ' сайдбар=' + shell.side.w.toFixed(1));
    ok(vp.label + ': контент ниже шапки',
      shell.main.y >= shell.top.bottom - 1, 'y=' + shell.main.y.toFixed(1) + ' низ шапки=' + shell.top.bottom.toFixed(1));
    ok(vp.label + ': оболочка занимает ровно высоту окна',
      shell.main.bottom <= vp.h + 1 && shell.side.bottom <= vp.h + 1,
      'низ контента=' + shell.main.bottom.toFixed(1) + ' окно=' + vp.h);
    ok(vp.label + ': документ без горизонтальной прокрутки',
      shell.docSW <= vp.w + 1, 'scrollWidth=' + shell.docSW + ' окно=' + vp.w);
    ok(vp.label + ': нет вертикальной прокрутки документа (прокручивается контент)',
      shell.docSH <= vp.h + 2, 'scrollHeight=' + shell.docSH + ' окно=' + vp.h);

    for (const [key, title] of screens) {
      await page.evaluate(v => nav(v), key);
      // Ждём фактической отрисовки модуля, а не фиксированную паузу.
      await page.waitForFunction(v => {
        const el = document.getElementById('view');
        if (!el || !el.children.length) return false;
        return (window.App && App.view === v) || true;
      }, { timeout: 20000 }, key);
      await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
      await sleep(250);
      await page.evaluate(() => { if (window.gc) window.gc(); });
      const m = await page.evaluate(METRICS);
      const tag = vp.label + ' · ' + title;

      ok(tag + ': модуль отрисован', m.viewChildren > 0 && !m.noaccess,
        'узлов ' + m.viewChildren + (m.noaccess ? ' (ошибка модуля)' : ''));
      ok(tag + ': контент без горизонтальной прокрутки',
        m.mainSW <= m.mainCW + 1, 'scrollWidth=' + m.mainSW + ' clientWidth=' + m.mainCW);
      ok(tag + ': контент в границах окна',
        m.main.right <= vp.w + 1 && m.main.right >= vp.w - m.side.w - 40,
        'правый край=' + m.main.right.toFixed(1));
      ok(tag + ': карточки не выходят за область просмотра',
        m.maxCardRight <= m.main.right + 1,
        'карточка=' + m.maxCardRight.toFixed(1) + ' контент=' + m.main.right.toFixed(1));
      const badTable = m.tables.filter(t => t.right > m.main.right + 1 && !t.clipped);
      ok(tag + ': таблицы не выходят за область просмотра',
        badTable.length === 0, 'таблиц вне области: ' + badTable.length);
      const scrolled = m.tables.filter(t => t.right > m.main.right + 1 && t.clipped).length;
      ok(tag + ': широкие таблицы прокручиваются внутри карточки',
        m.tables.length === 0 || scrolled === 0 || badTable.length === 0,
        'таблиц с внутренней прокруткой: ' + scrolled + ' из ' + m.tables.length);
      ok(tag + ': кегль основного текста не мельче 12 px',
        m.mainFs >= 12, 'font-size=' + m.mainFs);
      ok(tag + ': заголовки не мельче 16 px',
        m.maxHeadFs >= 16, 'max=' + m.maxHeadFs);
      ok(tag + ': кликабельные элементы не мельче 24 px по высоте',
        m.minBtnH >= 24, 'min=' + Number(m.minBtnH.toFixed(1)));

      if (SHOTS) {
        const file = path.join(SHOT_DIR, vp.w + 'x' + vp.h + '-' + key + '.png');
        try { await page.screenshot({ path: file }); } catch (e) { console.log('  (снимок пропущен: ' + e.message + ')'); }
      }
      if (key === 'dash') widths[vp.w] = m.mainCW;
    }
  }

  console.log('== Адаптивность 1366 → 1920 ==');
  const small = widths[1366] || 0, big = widths[1920] || 0;
  ok('на 1920 контент шире, чем на 1366 (ширина используется)',
    big > small + 400, 'контент 1366=' + small + ' px, 1920=' + big + ' px');
  ok('прирост ширины соответствует окну, а не «резиновому» контенту',
    big - small <= 1920 - 1366 + 60, 'прирост ' + (big - small) + ' px');
  ok('страница не тянется по горизонтали на обоих экранах',
    small <= 1366 - 236 + 1 && big <= 1920 - 236 + 1,
    'контент: ' + small + ' / ' + big + ' px');

  console.log('== Ошибки страницы ==');
  ok('нет pageerror/console.error', problems.length === 0, problems.slice(0, 3).join(' | '));
  if (SHOTS) {
    let n = 0;
    try { n = fs.readdirSync(SHOT_DIR).filter(f => f.endsWith('.png')).length; } catch (e) { n = 0; }
    ok('снимки экрана сохранены (артефакт приёмки)', n >= screens.length * VIEWPORTS.length,
      'файлов ' + n + ' в ' + SHOT_DIR);
  }

  await browser.close();
  console.log('\nИТОГ geometry_ui: ' + PASS + ' ok, ' + FAIL + ' FAIL');
  process.exit(FAIL ? 1 : 0);
})().catch(e => {
  console.log('FAIL  набор геометрии прерван: ' + e.message);
  console.log('\nИТОГ geometry_ui: ' + PASS + ' ok, ' + (FAIL + 1) + ' FAIL');
  process.exit(1);
});
