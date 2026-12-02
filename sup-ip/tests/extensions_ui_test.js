/* Браузерные проверки клиентского расширения M00–M13.
 * Запуск: node tests/extensions_ui_test.js (демо-сервер на :8000).
 * CHROME_PATH можно указать при использовании системного Chromium.
 */
const puppeteer = require('puppeteer');
const BASE = process.env.SUPIP_BASE || 'http://127.0.0.1:8000';
let PASS = 0, FAIL = 0;
const ok = (name, condition, extra = '') => {
  if (condition) { PASS++; console.log('  ok  ' + name); }
  else { FAIL++; console.log('FAIL  ' + name + '  ' + String(extra).slice(0, 500)); }
};
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

(async () => {
  const adminSession = await fetch(BASE + '/api/login', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({login: 'admin', password: 'demo'})
  });
  const adminCookie = (adminSession.headers.get('set-cookie') || '').split(';')[0];
  const reset = () => fetch(BASE + '/api/rpc', {
    method: 'POST', headers: {'Content-Type': 'application/json', cookie: adminCookie},
    body: JSON.stringify({action: 'admin.reset', payload: {}})
  });
  await reset();
  const browser = await puppeteer.launch({
    headless: 'new', executablePath: process.env.CHROME_PATH || undefined, protocolTimeout: 120000,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--disable-extensions',
      '--mute-audio', '--no-first-run', '--disable-background-networking', '--js-flags=--expose-gc']
  });
  const page = await browser.newPage();
  await page.setViewport({width: 1440, height: 900});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('dialog', dialog => dialog.accept().catch(() => {}));
  const waitFor = async (fn, ms = 10000) => {
    const start = Date.now();
    while (Date.now() - start < ms) {
      try { if (await fn()) return true; } catch (_) {}
      await sleep(120);
    }
    return false;
  };
  try {
    await page.goto(BASE, {waitUntil: 'networkidle0'});
    await page.evaluate(() => App.pickUser('volkova'));
    await page.click('.login-row .btn.pri');
    await page.waitForSelector('.shell', {timeout: 15000});
    await page.evaluate(() => stopPolling());
    ok('вход РП и загрузка SPA', await page.evaluate(() => App.user.role === 'pm'));
    ok('клиентское расширение зарегистрировано', await page.evaluate(() =>
      typeof App.extMetricModal === 'function' && DB.ext && Array.isArray(DB.ext.metrics)));

    const panels = [
      ['dash', 'ext-dashboard'], ['builder', 'ext-builder'], ['portfolio', 'ext-portfolio'],
      ['tasks', 'ext-tasks'], ['kanban', 'ext-kanban'], ['gantt', 'ext-gantt'],
      ['resources', 'ext-resources'], ['time', 'ext-time'], ['control', 'ext-control'],
      ['risks', 'ext-risks'], ['docs', 'ext-docs'], ['calcs', 'ext-calcs'],
      ['calendar', 'ext-calendar'], ['reports', 'ext-reports']
    ];
    for (const [view, id] of panels) {
      await page.evaluate(key => nav(key), view);
      const rendered = await waitFor(() => page.evaluate(panelId => !!document.getElementById(panelId), id));
      ok('рендер панели ' + view, rendered);
    }
    await page.evaluate(() => nav('gantt'));
    ok('lazy gantt.summary вернул KPI', await waitFor(() => page.evaluate(() => {
      const el = document.getElementById('ext-lazy-gantt');
      return !!el && el.querySelector('.kpi') && el.textContent.includes('Критический путь');
    })), await page.evaluate(() => (document.getElementById('ext-lazy-gantt') || {}).textContent));
    await page.evaluate(() => nav('resources'));
    ok('lazy resource.plan вернул матрицу', await waitFor(() => page.evaluate(() => {
      const el = document.getElementById('ext-lazy-resources');
      return !!el && !el.textContent.includes('Загрузка серверного представления') && !el.textContent.includes('Операция отклонена');
    })));
    await page.evaluate(() => nav('calendar'));
    ok('lazy calendar.conflicts завершился', await waitFor(() => page.evaluate(() => {
      const el = document.getElementById('ext-lazy-calendarConflicts');
      return !!el && !el.textContent.includes('Загрузка серверного представления');
    })));

    console.log('== M00: предпросмотр и сохранение показателя ==');
    await page.evaluate(() => { nav('builder'); App.extMetricModal(); });
    await page.waitForSelector('#xm-title');
    await page.evaluate(() => { document.getElementById('xm-title').value = 'UI показатель M00'; });
    await page.evaluate(() => App.extMetricPreview(null));
    ok('предпросмотр считает текущую форму', await waitFor(() => page.evaluate(() =>
      document.getElementById('xm-msg').textContent.includes('Значение:'))));
    await page.evaluate(() => App.extMetricSave(null));
    ok('показатель сохранён и добавлен в библиотеку WIDGETS', await waitFor(() => page.evaluate(() => {
      const metric = DB.ext.metrics.find(item => item.title === 'UI показатель M00');
      return !!metric && !!WIDGETS['metric:' + metric.id];
    })));

    console.log('== M06: непроектная активность ==');
    await page.evaluate(() => { nav('time'); App.extTimeModal(); });
    await page.waitForSelector('#xnt-date');
    await page.evaluate(() => {
      document.getElementById('xnt-date').value = '2026-12-02';
      document.getElementById('xnt-hours').value = '1.5';
      document.getElementById('xnt-comment').value = 'Непроектная активность UI';
      App.extTimeSave();
    });
    ok('форма сохраняет запись без задачи и проекта', await waitFor(() => page.evaluate(() =>
      DB.time.some(item => !item.taskId && !item.projectId && item.comment === 'Непроектная активность UI'))));
    ok('существующий реестр обозначает непроектную активность', await page.evaluate(() =>
      document.querySelector('#view').textContent.includes('Непроектная активность')));

    console.log('== M12/M13: формы обмена и конструктора ==');
    await page.evaluate(() => { nav('calendar'); App.extCalendarImport(); });
    await page.waitForSelector('#xci-file');
    ok('форма принимает CSV и ICS', await page.evaluate(() => {
      const accept = document.getElementById('xci-file').accept;
      return accept.includes('.csv') && accept.includes('.ics') && typeof App.extCalendarFile === 'function';
    }));
    await page.evaluate(() => App.closeModal());
    await page.evaluate(() => { nav('reports'); App.extReportDefinition(); });
    ok('мастер отчёта M13 открывается', await waitFor(() => page.evaluate(() => !!document.getElementById('xrd-title'))));
    await page.evaluate(() => App.closeModal());

    ok('нет необработанных JavaScript pageerror', errors.length === 0, errors.join('\n'));
  } finally {
    await browser.close();
    await reset();
  }
  console.log('\nИТОГ: ' + PASS + ' ok, ' + FAIL + ' FAIL');
  process.exit(FAIL ? 1 : 0);
})().catch(error => { console.error(error); process.exit(2); });
