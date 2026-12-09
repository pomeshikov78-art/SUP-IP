/* СУП-ИП · регрессия аудита v1.40.0 (выпуск 1.41.0): гонка асинхронных ответов
 * клиентского поиска. Offline-набор: реальный static/services.js в Node VM,
 * управляемый RPC (без сервера). Проверяется:
 *   - устаревший ответ не перезаписывает свежий;
 *   - история сохраняет локальный query, а не изменившийся глобальный S.q;
 *   - busy сбрасывается только актуальным ответом;
 *   - очистка строки инвалидирует запросы в полёте.
 *
 * Запуск: node tests/search_race_test.js
 */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

let PASS = 0, FAIL = 0;
function check(name, cond, extra) {
  if (cond) { PASS++; console.log('  ok  ' + name); }
  else { FAIL++; console.log('FAIL  ' + name + '  ' + String(extra == null ? '' : extra).slice(0, 300)); }
}

const pop = { innerHTML: '' };
const calls = [];
const pending = [];
const sandbox = {
  console, Promise, String, Object, Array, JSON, Math, Date, Number, Boolean, Error,
  parseInt, parseFloat, encodeURIComponent, decodeURIComponent,
  setTimeout: f => f(), clearTimeout() { },
  document: {
    readyState: 'complete',
    getElementById: id => (id === 'search-pop' ? pop : null),
    addEventListener() { },
  },
};
sandbox.window = sandbox;
sandbox.rpc = (action, payload) => {
  calls.push({ action, payload });
  if (action === 'search.quick') return new Promise(res => pending.push({ q: payload.q, res }));
  return Promise.resolve({ ok: true });
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'static', 'services.js'), 'utf8'),
  sandbox, { filename: 'services.js' });
const S = sandbox.Services;

(async () => {
  check('слой сервисов загружен', typeof S === 'object' && typeof S.runQuick === 'function');

  /* Гонка: запрос А отправлен, затем Б; ответ Б приходит первым, А — позже. */
  const pA = S.runQuick('запрос А');
  const pB = S.runQuick('запрос Б');
  check('оба запроса отправлены на сервер',
    calls.filter(c => c.action === 'search.quick').length === 2);
  check('запросы несут свои строки (А и Б)',
    pending[0].q === 'запрос А' && pending[1].q === 'запрос Б');

  pending[1].res({ items: [{ kind: 'task', id: 'tB', title: 'Результат Б' }], total: 1, tookMs: 1, query: 'запрос Б' });
  await pB;
  check('свежий ответ Б показан', pop.innerHTML.indexOf('Результат Б') >= 0, pop.innerHTML.slice(0, 120));

  pending[0].res({ items: [{ kind: 'task', id: 'tA', title: 'Результат А' }], total: 1, tookMs: 1, query: 'запрос А' });
  await pA;
  check('устаревший ответ А не перезаписал результат Б',
    pop.innerHTML.indexOf('Результат Б') >= 0 && pop.innerHTML.indexOf('Результат А') < 0,
    pop.innerHTML.slice(0, 120));

  const hist = calls.filter(c => c.action === 'search.history.add');
  check('история записала именно запрос Б (локальный query)',
    hist.length === 1 && hist[0].payload.query === 'запрос Б', JSON.stringify(hist));
  check('busy сброшен актуальным ответом', S.busy === false);

  /* Очистка строки инвалидирует запросы в полёте. */
  const pC = S.runQuick('запрос В');
  S.runQuick('');                       /* пользователь очистил строку поиска */
  check('очистка строки скрыла подсказки', pop.innerHTML === '');
  pending[2].res({ items: [{ kind: 'task', id: 'tC', title: 'Результат В' }], total: 1, tookMs: 1, query: 'запрос В' });
  await pC;
  check('ответ на отменённый запрос не вернул подсказки', pop.innerHTML === '', pop.innerHTML.slice(0, 120));
  check('история не пополнилась отменённым запросом',
    calls.filter(c => c.action === 'search.history.add').length === 1);

  console.log('\nИТОГ: ' + PASS + ' ok, ' + FAIL + ' FAIL');
  process.exit(FAIL ? 1 : 0);
})().catch(e => { console.error('FAIL  исключение набора: ' + (e && e.stack || e)); process.exit(1); });
