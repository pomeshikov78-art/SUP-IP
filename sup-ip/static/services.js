/* СУП-ИП · клиентский слой сквозных сервисов (v1.31.0).
 *
 * Две функции поверх единого сервера, без собственных копий данных:
 *
 *   Services.search*  — сквозной поиск по M00–M17 из шапки клиента (Ctrl+K):
 *                       сервер отдаёт уже отфильтрованную по правам выдачу,
 *                       клиент рисует группы, сохраняет поиски и выгружает результат;
 *   Services.rules*   — конструктор правил автоматизации: список правил, форма
 *                       (объект → триггеры → условия → действия), пробный прогон,
 *                       журнал срабатываний.
 *
 * Ничего не вычисляется на клиенте: каждое действие — RPC, права и ограничения
 * проверяет сервер (deep_search/deep_rules), журнал пишется в M15.
 */
(function () {
  'use strict';
  var S = {
    version: '1.31.0',
    q: '',
    busy: false,
    data: null,
    err: null,
    timer: null,
    saved: [],
    history: [],
    rules: [],
    rule: null,
    log: [],
    form: null
  };
  if (typeof window !== 'undefined') window.Services = S;

  var KINDS = {
    project: ['M01', 'Проекты'], task: ['M02', 'Задачи'], directive: ['M16', 'Поручения'],
    doc: ['M09', 'Документы'], risk: ['M08', 'Риски'], meeting: ['M16', 'Совещания'],
    report: ['M13', 'Отчёты'], calc: ['M10', 'Расчёты'], time: ['M06', 'Трудозатраты'],
    calEvent: ['M12', 'Календарь'], dashboard: ['M17', 'Панели'], user: ['M14', 'Сотрудники']
  };
  /* P1 аудита v1.38.0: раньше здесь хранились строки JavaScript-кода, которые
     исполнялись через eval с подстановкой идентификатора объекта. Теперь сопоставление
     ведёт прямо к функции интерфейса: исполняемых строк нет, инъекция через
     идентификатор невозможна. */
  var OPENERS = {
    project: 'openProject', task: 'openTask', directive: 'openTask', doc: 'openDoc',
    risk: 'openRisk', calc: 'openCalc', meeting: 'openMeeting'
  };
  var NAVS = { report: 'reports', calEvent: 'calendar', dashboard: 'dash', user: 'admin' };

  /* Функции интерфейса объявлены в index.html как глобальные (function openProject…) —
     берём их из window, а если их там нет (модельный набор), ищем в объекте App. */
  function uiFn(name) {
    if (!name) return null;
    if (typeof window !== 'undefined' && typeof window[name] === 'function') return window[name];
    var a = appObj();
    if (a && typeof a[name] === 'function') return a[name].bind(a);
    return null;
  }

  /* App объявлен как const в index.html: он доступен по области видимости,
     но не как свойство window. Обращаемся через безопасную проверку typeof. */
  function appObj() {
    try { return typeof App !== 'undefined' ? App : null; } catch (e) { return null; }
  }
  function esc(v) {
    if (typeof window !== 'undefined' && typeof window.esc === 'function') return window.esc(v);
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function rpc(action, payload) {
    if (typeof window === 'undefined' || typeof window.rpc !== 'function') return Promise.resolve(null);
    return window.rpc(action, payload || {});
  }
  function toast(tone, title, sub) {
    if (typeof window !== 'undefined' && typeof window.toast === 'function') window.toast(tone, title, sub);
  }
  function modal(html) {
    if (typeof window !== 'undefined' && typeof window.openModal === 'function') window.openModal(html, { wide: true });
  }
  function closeModal(force) {
    var a = appObj();
    if (a && typeof a.closeModal === 'function') a.closeModal(force === undefined ? true : force);
  }
  function goTo(item) {
    if (typeof window === 'undefined') return;
    if (!item || !item.kind || !item.id) return;
    try {
      var f = uiFn(OPENERS[item.kind]);
      if (f) f(item.id);
      else {
        var nav = uiFn('nav');
        if (nav) nav(NAVS[item.kind] || 'dash');
      }
      var pop = typeof document !== 'undefined' ? document.getElementById('search-pop') : null;
      if (pop) pop.innerHTML = '';
    } catch (e) { /* переход не должен ломать поиск */ }
  }

  /* ------------------------------------------------------------- поиск: рендер */
  S.groupHtml = function (group) {
    var meta = KINDS[group.kind] || ['', group.title];
    var items = (group.items || []).map(function (it, i) {
      return '<div class="si" data-kind="' + esc(it.kind) + '" data-id="' + esc(it.id) + '">' +
        '<span class="svc-code">' + esc(meta[0]) + '</span><span>' + esc(it.title || it.code) + '</span>' +
        '<small>' + esc([it.code, it.status, it.snippet].filter(Boolean).join(' · ').slice(0, 120)) + '</small></div>';
    }).join('');
    return '<div class="sg" data-kind="' + esc(group.kind) + '">' + esc(group.title || meta[1]) +
      ' <span class="cnt">' + (group.count || 0) + '</span></div>' + items;
  };

  S.paletteHtml = function (data, err) {
    if (err) return '<div class="search-pop"><div class="svc-empty svc-err">Поиск недоступен: ' + esc(err) +
      '</div></div>';
    data = data || {};
    if (S.busy) return '<div class="search-pop"><div class="svc-empty">Поиск…</div></div>';
    if (!data.groups || !data.groups.length)
      return '<div class="search-pop"><div class="svc-empty">Ничего не найдено. Уточните запрос или проверьте права доступа.</div></div>';
    var body = data.groups.map(S.groupHtml).join('');
    return '<div class="search-pop">' + body +
      '<div class="svc-foot">Найдено: ' + (data.total || 0) + ' · ' + (data.tookMs || 0) + ' мс · ' +
      (data.truncated ? 'показаны первые ' + (data.shown || 0) : 'все результаты') +
      '<span class="spacer"></span><a onclick="Services.results()">Все результаты</a></div></div>';
  };

  /* search.quick отдаёт плоский список подсказок — группируем по видам для панели. */
  S.groupsFromItems = function (items) {
    var order = [], byKind = {};
    (items || []).forEach(function (it) {
      var k = it.kind || 'task';
      if (!byKind[k]) { byKind[k] = { kind: k, title: (KINDS[k] || ['', k])[1], count: 0, items: [] }; order.push(k); }
      byKind[k].items.push(it);
      byKind[k].count += 1;
    });
    return order.map(function (k) { return byKind[k]; });
  };

  /* P2 аудита v1.40.0: гонка асинхронных ответов. Ответ устаревшего запроса
     перезаписывал свежий, а история писала глобальный S.q (мог измениться).
     Каждый запрос получает монотонный id; применяется только последний. */
  S.searchRequestId = 0;
  S.runQuick = function (q) {
    var query = String(q || '');
    var requestId = ++S.searchRequestId;
    S.q = query;
    var pop = typeof document !== 'undefined' ? document.getElementById('search-pop') : null;
    if (!pop) return Promise.resolve(null);
    if (query.trim().length < 2) {
      /* очистка строки тоже инвалидирует запросы в полёте */
      S.busy = false;
      pop.innerHTML = '';
      return Promise.resolve(null);
    }
    S.busy = true;
    pop.innerHTML = '<div class="search-pop"><div class="svc-empty">Поиск…</div></div>';
    return rpc('search.quick', { q: query }).then(function (r) {
      if (requestId !== S.searchRequestId) return null;   /* устаревший ответ — не трогаем интерфейс */
      S.busy = false;
      var a = appObj();
      if (!r) { pop.innerHTML = S.paletteHtml(null, (a && a.lastRpcError && a.lastRpcError.message) || 'сервер не ответил'); return null; }
      var view = { groups: S.groupsFromItems(r.items), total: r.total || 0, shown: (r.items || []).length,
        tookMs: r.tookMs || 0, truncated: (r.total || 0) > (r.items || []).length, query: r.query };
      S.data = view;
      pop.innerHTML = S.paletteHtml(view);
      S.bindItems();
      /* история сохраняет именно тот запрос, чей результат показан */
      if (r.items && r.items.length) rpc('search.history.add', { query: query }).then(function () { });
      return r;
    });
  };

  /* Поиск из шапки клиента: замена локального поиска серверным (ACL на сервере). */
  S.bindHeader = function () {
    S.bindItems();
    var a = appObj();
    if (!a) return false;
    a.search = function (q) {
      S.q = String(q || '');
      if (S.timer) clearTimeout(S.timer);
      if (S.q.trim().length < 2) {
        var pop = document.getElementById('search-pop');
        if (pop) pop.innerHTML = '';
        return;
      }
      S.timer = setTimeout(function () { S.runQuick(S.q); }, 250);
    };
    return true;
  };

  S.pick = function (kind, id) {
    goTo({ kind: kind, id: id });
    S.close();
  };

  /* P1 аудита: значения kind/id больше не вставляются в onclick — клики по результатам
     обрабатываются одним делегированным слушателем по data-атрибутам. */
  S.bindItems = function () {
    if (S.itemsBound || typeof document === 'undefined') return S.itemsBound;
    document.addEventListener('click', function (e) {
      var el = e.target && e.target.closest ? e.target.closest('.si[data-kind][data-id]') : null;
      if (el) {
        e.preventDefault();
        return S.pick(el.getAttribute('data-kind'), el.getAttribute('data-id'));
      }
      var hist = e.target && e.target.closest ? e.target.closest('.si[data-query]') : null;
      if (hist) {
        e.preventDefault();
        return S.results(hist.getAttribute('data-query'));
      }
    });
    S.itemsBound = true;
    return true;
  };

  S.close = function () {
    var pop = typeof document !== 'undefined' ? document.getElementById('search-pop') : null;
    if (pop) pop.innerHTML = '';
    closeModal(true);
  };

  /* ------------------------------------------------------------- поиск: панель */
  S.results = function (q) {
    var query = q === undefined ? S.q : String(q || '');
    S.q = query;
    return rpc('search.query', { q: query }).then(function (r) {
      if (!r) {
        var a = appObj();
        var e = (a && a.lastRpcError && a.lastRpcError.message) || 'сервер не ответил';
        modal('<div class="mh"><b>Поиск</b></div><div class="mb"><div class="svc-empty svc-err">' + esc(e) + '</div></div>');
        return null;
      }
      S.data = r;
      modal(
        '<div class="mh"><b>Результаты поиска</b><span class="spacer"></span><small class="mut">' +
        esc(r.total) + ' · ' + esc(r.tookMs) + ' мс</small></div>' +
        '<div class="mb"><div class="flex mb8"><b>' + esc(query) + '</b><span class="spacer"></span>' +
        '<button class="btn sm" onclick="Services.savePrompt()">Сохранить поиск</button>' +
        '<button class="btn sm" onclick="Services.exportResult(\'xlsx\')">Выгрузить XLSX</button>' +
        '<button class="btn sm" onclick="Services.historyPanel()">История</button></div>' +
        '<div class="search-pop svc-inline">' + (r.groups && r.groups.length ? r.groups.map(S.groupHtml).join('') :
          '<div class="svc-empty">Ничего не найдено</div>') + '</div></div>');
      S.bindItems();
      return r;
    });
  };

  S.savePrompt = function () {
    modal('<div class="mh"><b>Сохранить поиск</b></div><div class="mb form">' +
      '<div class="fld"><label>Наименование</label><input id="svc-save-name" maxlength="120" value="' + esc(S.q) + '"></div>' +
      '<label class="checkline"><input type="checkbox" id="svc-save-shared"> Общий для подразделения (требуется право утверждения)</label></div>' +
      '<div class="mf"><button class="btn" onclick="Services.close()">Отмена</button>' +
      '<button class="btn pri" onclick="Services.saveSearch()">Сохранить</button></div>');
  };

  S.saveSearch = function () {
    var el = document.getElementById('svc-save-name');
    var shared = document.getElementById('svc-save-shared');
    return rpc('search.saved.save', { name: el ? el.value : S.q, query: S.q, shared: !!(shared && shared.checked) })
      .then(function (r) {
        if (r) toast('ok', 'Поиск сохранён', r.item && r.item.name);
        return r;
      });
  };

  S.exportResult = function (fmt) {
    return rpc('search.export', { q: S.q, format: fmt || 'xlsx' }).then(function (r) {
      if (!r) return null;
      toast('ok', 'Выгрузка сформирована', (r.name || '') + ' · строк: ' + r.rows);
      return r;
    });
  };

  S.historyHtml = function (items) {
    if (!items || !items.length) return '<div class="svc-empty">История пуста</div>';
    return items.map(function (h) {
      return '<div class="si" data-query="' + esc(h.q) + '">' +
        '<span class="svc-code">↺</span><span>' + esc(h.q) + '</span></div>';
    }).join('');
  };

  S.historyPanel = function () {
    return rpc('search.history').then(function (r) {
      modal('<div class="mh"><b>История поиска</b></div><div class="mb">' +
        '<div class="search-pop svc-inline">' + S.historyHtml((r || {}).items) + '</div></div>' +
        '<div class="mf"><button class="btn" onclick="Services.clearHistory()">Очистить историю</button>' +
        '<button class="btn pri" onclick="Services.close()">Закрыть</button></div>');
      return r;
    });
  };

  S.clearHistory = function () {
    return rpc('search.history.clear').then(function (r) {
      toast('ok', 'История очищена');
      S.close();
      return r;
    });
  };

  S.savedList = function () {
    return rpc('search.saved').then(function (r) {
      S.saved = (r && r.items) || [];
      return S.saved;
    });
  };

  /* ------------------------------------------------------------- правила */
  S.rulesHtml = function (items, limits) {
    items = items || [];
    var rows = items.map(function (r) {
      return '<tr class="nohover"><td class="nowrap"><b>' + esc(r.code || '') + '</b></td>' +
        '<td><b>' + esc(r.name) + '</b><div class="small mut">' + esc(r.description || '') + '</div></td>' +
        '<td class="small">' + esc(r.title || r.kind) + '</td>' +
        '<td class="small">' + esc((r.triggers || []).join(', ')) + '</td>' +
        '<td class="small">' + esc((r.actions || []).map(function (a) { return a.type; }).join(', ')) + '</td>' +
        '<td>' + (r.status === 'Включено' ? '<span class="chip ok">Включено</span>' : '<span class="chip">Отключено</span>') + '</td>' +
        '<td class="num">' + esc((r.stats || {}).runs || 0) + '</td>' +
        '<td class="nowrap"><button class="btn sm" onclick="Services.ruleOpen(\'' + esc(r.id) + '\')">Открыть</button>' +
        '<button class="btn sm" onclick="Services.ruleToggle(\'' + esc(r.id) + '\',' + (r.status === 'Включено' ? 'false' : 'true') + ')">' +
        (r.status === 'Включено' ? 'Отключить' : 'Включить') + '</button></td></tr>';
    }).join('');
    return '<div class="mh"><b>Правила автоматизации</b><span class="spacer"></span>' +
      '<small class="mut">M00–M15 · ' + items.length + ' / ' + esc((limits || {}).maxRules || 50) + '</small></div>' +
      '<div class="mb">' + (items.length ? '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Код</th><th>Правило</th>' +
        '<th>Объект</th><th>Триггеры</th><th>Действия</th><th>Состояние</th><th>Запуски</th><th></th></tr></thead><tbody>' +
        rows + '</tbody></table></div>' : '<div class="svc-empty">Правил пока нет. Создайте первое: объект → триггеры → условия → действия.</div>') +
      '</div><div class="mf"><button class="btn" onclick="Services.close()">Закрыть</button>' +
      '<button class="btn pri" onclick="Services.ruleNew()">Новое правило</button></div>';
  };

  S.openRules = function () {
    return rpc('rule.list').then(function (r) {
      if (!r) {
        var a = appObj();
        var e = (a && a.lastRpcError && a.lastRpcError.message) || 'сервер не ответил';
        modal('<div class="mh"><b>Правила автоматизации</b></div><div class="mb"><div class="svc-empty svc-err">' + esc(e) + '</div></div>');
        return null;
      }
      S.rules = r.items || [];
      modal(S.rulesHtml(S.rules, r.limits));
      return r;
    });
  };

  S.ruleNew = function () {
    S.form = { kind: 'task', triggers: ['changed'], conditions: [], actions: [], name: '', limits: { cooldownMin: 0, maxPerDay: 50 }, status: 'Отключено' };
    S.ruleDraw();
  };

  S.ruleOpen = function (id) {
    return rpc('rule.get', { id: id }).then(function (r) {
      if (!r) return null;
      S.rule = r;
      S.form = { id: r.id, name: r.name, kind: r.kind, triggers: (r.triggers || []).slice(),
        conditions: (r.conditions || []).map(function (c) { return { field: c.field, op: c.op, value: c.value }; }),
        actions: (r.actions || []).map(function (a) { return Object.assign({}, a); }),
        limits: r.limits || { cooldownMin: 0, maxPerDay: 50 }, status: r.status, revision: r.revision,
        description: r.description || '' };
      S.log = r.log || [];
      S.ruleDraw();
      return r;
    });
  };

  S.condsHtml = function () {
    var f = S.form || { conditions: [] };
    return f.conditions.map(function (c, i) {
      return '<div class="flex mb8 svc-cond">' +
        '<input class="inp" style="width:34%" value="' + esc(c.field) + '" onchange="Services.condSet(' + i + ',\'field\',this.value)" placeholder="status">' +
        '<select class="inp" style="width:26%" onchange="Services.condSet(' + i + ',\'op\',this.value)">' +
        ['eq', 'ne', 'in', 'contains', 'gt', 'lt', 'empty', 'notEmpty'].map(function (o) {
          return '<option value="' + o + '"' + (c.op === o ? ' selected' : '') + '>' + o + '</option>';
        }).join('') + '</select>' +
        '<input class="inp" style="width:30%" value="' + esc(Array.isArray(c.value) ? c.value.join(',') : (c.value == null ? '' : c.value)) +
        '" onchange="Services.condSet(' + i + ',\'value\',this.value)">' +
        '<button class="btn sm" onclick="Services.condRemove(' + i + ')">×</button></div>';
    }).join('') + '<button class="btn sm" onclick="Services.condAdd()">Добавить условие</button>';
  };

  S.actsHtml = function () {
    var f = S.form || { actions: [] };
    var params = {
      notify: ['target'], assign: ['user'], priority: ['value'], status: ['value', 'reason'],
      comment: ['text'], createTask: ['title', 'days']
    };
    return f.actions.map(function (a, i) {
      var keys = params[a.type] || [];
      return '<div class="flex mb8 svc-act"><b class="small" style="width:110px">' + esc(a.type) + '</b>' +
        keys.map(function (k) {
          return '<input class="inp" style="width:22%" value="' + esc(a[k] == null ? '' : a[k]) + '" placeholder="' + k +
            '" onchange="Services.actSet(' + i + ',\'' + k + '\',this.value)">';
        }).join('') + '<button class="btn sm" onclick="Services.actRemove(' + i + ')">×</button></div>';
    }).join('') + '<div class="flex">' + Object.keys(params).map(function (t) {
      return '<button class="btn sm" onclick="Services.actAdd(\'' + t + '\')">+ ' + t + '</button>';
    }).join('') + '</div>';
  };

  S.ruleDraw = function () {
    var f = S.form;
    var kinds = Object.keys(KINDS);
    var triggers = ['created', 'changed', 'status', 'assigned', 'dueSoon', 'overdue'];
    modal('<div class="mh"><b>' + (f.id ? 'Правило ' + esc(S.rule ? S.rule.code : '') : 'Новое правило') + '</b></div>' +
      '<div class="mb form">' +
      '<div class="fld"><label>Наименование<span class="req">*</span></label>' +
      '<input id="svc-rule-name" class="inp" maxlength="120" value="' + esc(f.name || '') + '" onchange="Services.formSet(\'name\',this.value)"></div>' +
      '<div class="row"><div class="fld"><label>Объект</label><select class="inp" onchange="Services.formSet(\'kind\',this.value)">' +
      kinds.map(function (k) { return '<option value="' + k + '"' + (f.kind === k ? ' selected' : '') + '>' + esc(KINDS[k][1]) + '</option>'; }).join('') +
      '</select></div></div>' +
      '<div class="fld"><label>Триггеры</label><div class="flexw">' + triggers.map(function (t) {
        return '<label class="checkline"><input type="checkbox" ' + (f.triggers.indexOf(t) >= 0 ? 'checked' : '') +
          ' onchange="Services.trigToggle(\'' + t + '\',this.checked)">' + t + '</label>';
      }).join('') + '</div></div>' +
      '<div class="fld"><label>Условия</label>' + S.condsHtml() + '</div>' +
      '<div class="fld"><label>Действия</label>' + S.actsHtml() + '</div>' +
      '<div class="row"><div class="fld"><label>Интервал, мин</label><input class="inp" type="number" min="0" max="1440" value="' +
      esc(f.limits.cooldownMin) + '" onchange="Services.formSet(\'cooldownMin\',this.value)"></div>' +
      '<div class="fld"><label>Срабатываний в сутки</label><input class="inp" type="number" min="1" max="500" value="' +
      esc(f.limits.maxPerDay) + '" onchange="Services.formSet(\'maxPerDay\',this.value)"></div></div>' +
      (S.log && S.log.length ? '<div class="fld"><label>Журнал срабатываний</label><div class="search-pop svc-inline">' +
        S.log.slice(0, 10).map(function (x) {
          return '<div class="si"><span class="svc-code">' + esc(x.result) + '</span><span>' + esc(x.trigger) + '</span>' +
            '<small>' + esc(x.objectId || '') + '</small></div>';
        }).join('') + '</div></div>' : '') +
      '</div><div class="mf">' +
      (f.id ? '<button class="btn" onclick="Services.ruleTest()">Пробный прогон</button>' +
        '<button class="btn" onclick="Services.ruleToggle(\'' + esc(f.id) + '\',' + (f.status === 'Включено' ? 'false' : 'true') + ')">' +
        (f.status === 'Включено' ? 'Отключить' : 'Включить') + '</button>' +
        '<button class="btn danger" onclick="Services.ruleDelete()">Удалить</button>' : '') +
      '<button class="btn" onclick="Services.openRules()">К списку</button>' +
      '<button class="btn pri" onclick="Services.ruleSave()">Сохранить</button></div>');
  };

  S.formSet = function (key, value) {
    if (!S.form) return;
    if (key === 'cooldownMin' || key === 'maxPerDay') S.form.limits[key] = value;
    else S.form[key] = value;
  };
  S.trigToggle = function (t, on) {
    if (!S.form) return;
    var i = S.form.triggers.indexOf(t);
    if (on && i < 0) S.form.triggers.push(t);
    if (!on && i >= 0) S.form.triggers.splice(i, 1);
  };
  S.condAdd = function () { if (S.form) { S.form.conditions.push({ field: 'status', op: 'eq', value: '' }); S.ruleDraw(); } };
  S.condRemove = function (i) { if (S.form) { S.form.conditions.splice(i, 1); S.ruleDraw(); } };
  S.condSet = function (i, key, value) {
    if (!S.form || !S.form.conditions[i]) return;
    S.form.conditions[i][key] = key === 'value' && S.form.conditions[i].op === 'in' ? String(value).split(',') : value;
  };
  S.actAdd = function (t) { if (S.form) { S.form.actions.push({ type: t }); S.ruleDraw(); } };
  S.actRemove = function (i) { if (S.form) { S.form.actions.splice(i, 1); S.ruleDraw(); } };
  S.actSet = function (i, key, value) { if (S.form && S.form.actions[i]) S.form.actions[i][key] = value; };

  S.ruleSave = function () {
    if (!S.form) return Promise.resolve(null);
    var payload = {
      name: S.form.name, kind: S.form.kind, triggers: S.form.triggers,
      conditions: S.form.conditions, actions: S.form.actions,
      limits: { cooldownMin: parseInt(S.form.limits.cooldownMin || 0, 10), maxPerDay: parseInt(S.form.limits.maxPerDay || 50, 10) },
      enabled: S.form.status === 'Включено'
    };
    if (S.form.id) { payload.id = S.form.id; payload.expectedRevision = S.form.revision; }
    return rpc('rule.save', payload).then(function (r) {
      if (r) { toast('ok', 'Правило сохранено', (r.item || {}).code); S.openRules(); }
      return r;
    });
  };

  S.ruleToggle = function (id, on) {
    return rpc('rule.toggle', { id: id, enabled: !!on }).then(function (r) {
      if (r) { toast('ok', 'Состояние правила изменено', (r.item || {}).name); S.openRules(); }
      return r;
    });
  };

  S.ruleTest = function () {
    if (!S.form || !S.form.id) return Promise.resolve(null);
    return rpc('rule.test', { id: S.form.id }).then(function (r) {
      if (!r) return null;
      toast(r.matched ? 'ok' : 'warn', r.matched ? 'Условия выполняются' : 'Условия не выполняются',
        'объект: ' + (r.objectTitle || '—') + ' · действия не применялись');
      return r;
    });
  };

  S.ruleDelete = function () {
    if (!S.form || !S.form.id) return Promise.resolve(null);
    return rpc('rule.delete', { id: S.form.id }).then(function (r) {
      if (r) { toast('ok', 'Правило удалено'); S.openRules(); }
      return r;
    });
  };

  /* ------------------------------------------------------------- инициализация */
  S.bind = function () {
    S.bindHeader();
    if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') return;
    window.addEventListener('keydown', function (e) {
      if (!e) return;
      var key = String(e.key || '').toLowerCase();
      if ((e.ctrlKey || e.metaKey) && key === 'k') {
        if (e.preventDefault) e.preventDefault();
        var box = document.getElementById('gsearch');
        if (box && box.focus) box.focus();
      }
      if (key === 'escape') S.close();
    });
  };

  if (typeof document !== 'undefined' && document.readyState !== 'loading') S.bind();
  else if (typeof document !== 'undefined' && document.addEventListener)
    document.addEventListener('DOMContentLoaded', S.bind);
  else S.bindHeader();
})();
