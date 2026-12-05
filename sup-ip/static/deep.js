/* СУП-ИП · клиентский слой углубления модулей (v1.30.0).
 *
 * Единые механизмы визуального интерфейса (ТТ-2 §25) и экраны углублённых функций
 * M02–M13. Слой не владеет данными: любое изменение уходит на сервер штатным RPC,
 * сервер проверяет права, применяет операцию, пишет журнал M15 и возвращает новое
 * состояние. Здесь — только представление, состояния экрана и очередь операций
 * на время потери связи (серверный модуль deep_sync).
 *
 * Состав:
 *   Deep.ui    — статусы, просрочка, поля и ошибки валидации, таблицы, карточки,
 *                переходы по связям, справочники, состояния loading/empty/error/403;
 *   Deep.net   — индикатор синхронизации, исходящая очередь с идемпотентными opId,
 *                догоняющее чтение после переподключения, сохранение состояния экрана;
 *   Deep.views — углублённые экраны модулей (ресурсная матрица, конфликты, сценарии,
 *                реестр отклонений, корректирующие мероприятия, мастер отчётов,
 *                показатели M11, лента календаря, архив и аналитика совещаний).
 */
(function () {
  'use strict';
  var Deep = { version: '1.30.0', data: {}, err: {}, busy: {}, f: {} };
  if (typeof window !== 'undefined') window.Deep = Deep;

  /* ---------------------------------------------------------------- палитра статусов */
  /* TP-VIS-11: один статус — один цвет во всех модулях; просрочка (TP-VIS-12) — отдельно. */
  Deep.STATUS = {
    'Черновик': ['#64748b', '#f1f5f9'], 'Подготовка': ['#64748b', '#f1f5f9'],
    'Инициатива': ['#64748b', '#f1f5f9'], 'Планирование': ['#0891b2', '#cffafe'],
    'Утверждён': ['#16a34a', '#dcfce7'], 'Утверждена': ['#16a34a', '#dcfce7'],
    'Опубликован': ['#16a34a', '#dcfce7'], 'Выполняется': ['#2563eb', '#dbeafe'],
    'В работе': ['#2563eb', '#dbeafe'], 'Запланировано': ['#2563eb', '#dbeafe'],
    'Готова к выполнению': ['#0891b2', '#cffafe'], 'На проверке': ['#d97706', '#fef3c7'],
    'На согласовании': ['#d97706', '#fef3c7'], 'Отправлена': ['#d97706', '#fef3c7'],
    'Требует внимания': ['#d97706', '#fef3c7'], 'Приостановлена': ['#9333ea', '#f3e8ff'],
    'Приостановлен': ['#9333ea', '#f3e8ff'], 'Заблокирована': ['#dc2626', '#fee2e2'],
    'Возвращена на доработку': ['#dc2626', '#fee2e2'], 'Возвращён': ['#dc2626', '#fee2e2'],
    'Принята': ['#16a34a', '#dcfce7'], 'Закрыта': ['#475569', '#e2e8f0'],
    'Завершён': ['#475569', '#e2e8f0'], 'Закрыт': ['#475569', '#e2e8f0'],
    'Проведено': ['#475569', '#e2e8f0'], 'Архивный': ['#475569', '#e2e8f0'],
    'Отменён': ['#94a3b8', '#f8fafc'], 'Отменена': ['#94a3b8', '#f8fafc'],
    'Отменено': ['#94a3b8', '#f8fafc'], 'Аннулирован': ['#94a3b8', '#f8fafc'],
    'Отклонён': ['#dc2626', '#fee2e2'], 'Сформирован': ['#0891b2', '#cffafe'],
    'Открыто': ['#dc2626', '#fee2e2'], 'В работе (отклонение)': ['#2563eb', '#dbeafe'],
    'Низкий': ['#16a34a', '#dcfce7'], 'Средний': ['#d97706', '#fef3c7'],
    'Высокий': ['#ea580c', '#ffedd5'], 'Критический': ['#dc2626', '#fee2e2']
  };
  Deep.color = function (status) { return Deep.STATUS[status] || ['#64748b', '#f1f5f9']; };
  Deep.badge = function (status) {
    var c = Deep.color(status);
    return typeof badge === 'function' ? badge(status, c[0], c[1])
      : '<span class="badge" style="color:' + c[0] + ';background:' + c[1] + '">' + Deep.esc(status) + '</span>';
  };
  Deep.esc = function (s) {
    if (typeof esc === 'function') return esc(s);
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (m) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m];
    });
  };
  /* Просрочка не подменяет статус: отдельная метка рядом (TP-VIS-12). */
  Deep.overdue = function (days) {
    if (!days || days <= 0) return '';
    return '<span class="overdue deep-overdue">просрочка ' + days + ' дн</span>';
  };
  Deep.daysLate = function (date, done) {
    if (!date || done) return 0;
    var t = new Date(); t.setHours(0, 0, 0, 0);
    var d = new Date(String(date).slice(0, 10) + 'T00:00:00');
    return Math.max(0, Math.round((t - d) / 86400000));
  };

  /* ---------------------------------------------------------------- поля и валидация */
  /* TP-VIS-05/06: обязательное поле помечено, ошибка выводится рядом с полем. */
  Deep.field = function (label, inner, opts) {
    opts = opts || {};
    var err = opts.id ? '<div class="ferr" data-error-for="' + Deep.esc(opts.id) + '"' + (opts.error ? '' : ' style="display:none"') + '>' + Deep.esc(opts.error || '') + '</div>' : '';
    return '<div class="field deep-field' + (opts.error ? ' has-error' : '') + '">' +
      '<label>' + Deep.esc(label) + (opts.required ? ' <span class="req" title="Обязательное поле">*</span>' : '') + '</label>' +
      inner + err + (opts.hint ? '<div class="fh">' + Deep.esc(opts.hint) + '</div>' : '') + '</div>';
  };
  /* specs: [{id, label, required, type, min, max, pattern, message}] */
  Deep.validate = function (specs) {
    var errors = {};
    (specs || []).forEach(function (s) {
      var el = typeof document !== 'undefined' ? document.getElementById(s.id) : null;
      var v = el ? String(el.value == null ? '' : el.value).trim() : (s.value == null ? '' : String(s.value));
      if (s.required && !v) errors[s.id] = s.message || 'Заполните поле «' + s.label + '»';
      else if (v && s.type === 'number' && !isFinite(Number(v.replace(',', '.')))) errors[s.id] = 'Введите число';
      else if (v && s.type === 'number' && s.min != null && Number(v) < s.min) errors[s.id] = 'Значение не меньше ' + s.min;
      else if (v && s.type === 'number' && s.max != null && Number(v) > s.max) errors[s.id] = 'Значение не больше ' + s.max;
      else if (v && s.type === 'date' && !/^\d{4}-\d{2}-\d{2}$/.test(v)) errors[s.id] = 'Дата в формате ГГГГ-ММ-ДД';
      else if (v && s.pattern && !new RegExp(s.pattern).test(v)) errors[s.id] = s.message || 'Неверный формат';
      if (el && el.classList) { if (errors[s.id]) el.classList.add('err'); else el.classList.remove('err'); }
    });
    Deep.showErrors(errors);
    return { ok: !Object.keys(errors).length, errors: errors };
  };
  Deep.showErrors = function (errors) {
    if (typeof document === 'undefined') return;
    var nodes = document.querySelectorAll('.ferr') || [];
    for (var i = 0; i < nodes.length; i++) {
      var id = nodes[i].getAttribute ? nodes[i].getAttribute('data-error-for') : '';
      if (id && errors[id]) { nodes[i].textContent = errors[id]; if (nodes[i].style) nodes[i].style.display = ''; }
      else if (id) { nodes[i].textContent = ''; if (nodes[i].style) nodes[i].style.display = 'none'; }
    }
    if (Object.keys(errors).length && typeof toast === 'function') {
      toast('warn', 'Проверьте поля формы', Object.keys(errors).map(function (k) { return errors[k]; }).join(' · '));
    }
  };
  /* TP-VIS-07: справочники и селекторы — один механизм (серверные словари settings.dicts). */
  Deep.dict = function (name) {
    var d = (typeof DB !== 'undefined' && DB && DB.settings && DB.settings.dicts) || {};
    return d[name] || [];
  };
  Deep.selector = function (id, dictName, value, opts) {
    opts = opts || {};
    var items = (opts.items || Deep.dict(dictName)).map(function (x) { return Array.isArray(x) ? x : [x, x]; });
    if (opts.empty !== false) items = [['', opts.placeholder || '— не выбрано —']].concat(items);
    return typeof sel === 'function' ? sel(id, items, value || '', opts.attrs || '')
      : '<select id="' + id + '">' + items.map(function (o) {
        return '<option value="' + Deep.esc(o[0]) + '"' + (String(o[0]) === String(value) ? ' selected' : '') + '>' + Deep.esc(o[1]) + '</option>';
      }).join('') + '</select>';
  };

  /* ---------------------------------------------------------------- состояния экрана */
  /* TP-VIS-26: загрузка / пусто / ошибка / нет прав — для каждого экрана. */
  Deep.stateBlock = function (kind, opts) {
    opts = opts || {};
    if (kind === 'loading') return '<div class="card deep-loading"><div class="cb"><div class="skel" style="height:18px"></div>' +
      '<div class="skel mt8" style="height:120px"></div><div class="small mut mt8">' + Deep.esc(opts.title || 'Загрузка данных…') + '</div></div></div>';
    if (kind === 'empty') return '<div class="card">' + (typeof emptyBlock === 'function' ? emptyBlock(opts.title || 'Записей нет', opts.hint || 'Измените фильтры или создайте запись', opts.icon)
      : '<div class="empty"><b>' + Deep.esc(opts.title || 'Записей нет') + '</b></div>') + '</div>';
    if (kind === 'denied') return '<div class="card noaccess"><h3>403 · Доступ к модулю запрещён</h3><p>' +
      Deep.esc(opts.hint || 'Роль не имеет права просмотра. Авторитетная проверка выполнена сервером, отказ записан в журнал M15.') + '</p></div>';
    return '<div class="card noaccess deep-error"><h3>Ошибка загрузки</h3><p>' + Deep.esc(opts.hint || 'Сервер не вернул данные') +
      '</p><button class="btn mt14" onclick="Deep.reload(\'' + Deep.esc(opts.view || '') + '\')">Повторить</button></div>';
  };

  /* ---------------------------------------------------------------- таблица */
  /* TP-VIS-08: сортировка, фильтрация и поиск в каждой таблице реестра. */
  Deep.tableState = function (name) {
    Deep.f[name] = Deep.f[name] || { sort: '', dir: 1, q: '', filter: '' };
    return Deep.f[name];
  };
  Deep.sortBy = function (name, key) {
    var st = Deep.tableState(name);
    if (st.sort === key) st.dir = -st.dir; else { st.sort = key; st.dir = 1; }
    if (typeof renderView === 'function') renderView();
    return st;
  };
  Deep.search = function (name, value) { Deep.tableState(name).q = String(value || ''); if (typeof renderView === 'function') renderView(); };
  Deep.filter = function (name, value) { Deep.tableState(name).filter = String(value || ''); if (typeof renderView === 'function') renderView(); };
  Deep.rows = function (name, rows, columns) {
    var st = Deep.tableState(name);
    var out = (rows || []).slice();
    if (st.filter) out = out.filter(function (r) { return String(r.status || r.kind || '') === st.filter; });
    if (st.q) {
      var q = st.q.toLowerCase();
      out = out.filter(function (r) {
        return columns.some(function (c) { return String(r[c.key] == null ? '' : r[c.key]).toLowerCase().indexOf(q) >= 0; });
      });
    }
    if (st.sort) {
      out.sort(function (a, b) {
        var x = a[st.sort], y = b[st.sort];
        if (typeof x === 'number' && typeof y === 'number') return (x - y) * st.dir;
        return (String(x == null ? '' : x) > String(y == null ? '' : y) ? 1 : -1) * st.dir;
      });
    }
    return out;
  };
  Deep.table = function (name, columns, rows, opts) {
    opts = opts || {};
    var st = Deep.tableState(name), shown = Deep.rows(name, rows, columns);
    var statuses = [];
    (rows || []).forEach(function (r) { if (r.status && statuses.indexOf(r.status) < 0) statuses.push(r.status); });
    var head = columns.map(function (c) {
      var arrow = st.sort === c.key ? (st.dir > 0 ? ' ▲' : ' ▼') : '';
      return '<th class="deep-sort' + (c.num ? ' num' : '') + '" onclick="Deep.sortBy(\'' + name + '\',\'' + c.key + '\')">' + Deep.esc(c.title) + arrow + '</th>';
    }).join('');
    var body = shown.length ? shown.map(function (r) {
      return '<tr' + (opts.onclick ? ' onclick="' + opts.onclick.replace('{id}', Deep.esc(r.id)) + '"' : '') + '>' +
        columns.map(function (c) {
          var v = c.render ? c.render(r) : Deep.esc(r[c.key] == null ? '' : r[c.key]);
          return '<td class="' + (c.num ? 'num' : '') + '">' + v + '</td>';
        }).join('') + '</tr>';
    }).join('') : '<tr class="nohover"><td colspan="' + columns.length + '">' +
      (typeof emptyBlock === 'function' ? emptyBlock(opts.emptyTitle || 'Записей не найдено', opts.emptyHint || 'Измените поиск или фильтр', 'search') : 'Записей нет') + '</td></tr>';
    return '<div class="deep-table"><div class="flexw mb8">' +
      '<input class="deep-search" id="dq-' + name + '" placeholder="Поиск…" value="' + Deep.esc(st.q) + '" oninput="Deep.search(\'' + name + '\',this.value)">' +
      '<select id="df-' + name + '" onchange="Deep.filter(\'' + name + '\',this.value)"><option value="">Все статусы</option>' +
      statuses.map(function (s) { return '<option value="' + Deep.esc(s) + '"' + (st.filter === s ? ' selected' : '') + '>' + Deep.esc(s) + '</option>'; }).join('') + '</select>' +
      '<span class="small mut">Показано ' + shown.length + ' из ' + (rows || []).length + '</span><span class="spacer"></span>' +
      (opts.actions || '') + '</div>' +
      '<div class="tbl-wrap"><table class="tbl"><thead><tr>' + head + '</tr></thead><tbody>' + body + '</tbody></table></div></div>';
  };

  /* ---------------------------------------------------------------- карточки и связи */
  /* TP-VIS-09: единый принцип оформления карточки; TP-VIS-10: связь — переход, не копия. */
  Deep.NAV = {
    task: 'openTask', project: 'openProject', risk: 'openRisk', doc: 'openDoc',
    calc: 'openCalc', meeting: 'openMeeting', user: 'nav', report: 'nav'
  };
  Deep.link = function (kind, id, label) {
    if (!id) return Deep.esc(label || '—');
    var fn = Deep.NAV[kind];
    var call = kind === 'user' ? "nav('resources')" : kind === 'report' ? "nav('reports')" : (fn ? fn + "('" + id + "')" : "nav('dash')");
    return '<a class="deep-link" onclick="' + call + '" title="Открыть связанный объект">' + Deep.esc(label || id) + '</a>';
  };
  Deep.links = function (items) {
    if (!items || !items.length) return '<span class="small mut">Связей нет</span>';
    return '<div class="flexw deep-links">' + items.map(function (x) { return Deep.link(x.kind, x.id, x.label || x.id); }).join('') + '</div>';
  };
  Deep.card = function (o) {
    var sect = (o.sections || []).map(function (s) {
      return '<div class="deep-sect"><div class="ch">' + Deep.esc(s.title) + '</div><div class="cb">' + (s.html || '') + '</div></div>';
    }).join('');
    return '<div class="deep-card">' +
      '<div class="dh"><div style="flex:1"><div class="code">' + Deep.esc(o.code || '') + '</div><h3>' + Deep.esc(o.title || '') + '</h3>' +
      '<div class="flexw mt8">' + (o.badges || []).map(Deep.badge).join('') + Deep.overdue(o.late || 0) + '</div></div></div>' +
      sect + (o.links ? '<div class="deep-sect"><div class="ch">Связанные объекты</div><div class="cb">' + Deep.links(o.links) + '</div></div>' : '') +
      '</div>';
  };
  /* TP-VIS-14: история важных изменений. */
  Deep.history = function (items) {
    if (!items || !items.length) return Deep.stateBlock('empty', { title: 'История пуста', hint: 'Изменения появятся после операций' });
    return '<div class="timeline">' + items.slice(0, 50).map(function (h) {
      return '<div class="ti"><span class="td"></span><div class="tc"><b>' + Deep.esc(h.action || h.a || '') + '</b>' +
        '<div class="small">' + Deep.esc(h.byName || h.by || '') + '</div><small>' + Deep.esc(h.ts || '') + '</small></div></div>';
    }).join('') + '</div>';
  };
  /* TP-VIS-13: изменение базового плана — отдельное подтверждение. */
  Deep.confirmBaseline = function (onYes, text) {
    var msg = text || 'Изменение базового плана перезапишет утверждённый снимок сроков. Отклонения будут пересчитаны от новой базы. Продолжить?';
    var ok = typeof confirm === 'function' ? confirm(msg) : true;
    if (ok && typeof onYes === 'function') onYes();
    return ok;
  };

  /* ---------------------------------------------------------------- сеть и очередь */
  Deep.net = {
    online: true, queue: [], conflicts: [], cursor: 0, lastSync: 0, checking: false,
    writeActions: null,
    opId: function () {
      var rnd = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : String(Date.now()) + '-' + Math.random().toString(16).slice(2);
      return 'op-' + rnd;
    },
    indicator: function () {
      var el = typeof document !== 'undefined' ? document.getElementById('sync') : null;
      var t = typeof document !== 'undefined' ? document.getElementById('sync-time') : null;
      var label = Deep.net.online ? ('сервер · ' + new Date(Deep.net.lastSync || Date.now()).toLocaleTimeString('ru-RU'))
        : ('офлайн · очередь ' + Deep.net.queue.length);
      if (t) t.textContent = label;
      if (el && el.classList) { if (Deep.net.online) el.classList.remove('offline'); else el.classList.add('offline'); }
      return label;
    },
    setOnline: function (v) {
      var was = Deep.net.online;
      Deep.net.online = !!v;
      Deep.net.indicator();
      if (!was && v) Deep.net.flush();
      return Deep.net.online;
    },
    persist: function () {
      try { if (typeof localStorage !== 'undefined') localStorage.setItem('supip.outbox', JSON.stringify(Deep.net.queue)); } catch (e) { }
    },
    restore: function () {
      try {
        if (typeof localStorage !== 'undefined') {
          var raw = localStorage.getItem('supip.outbox');
          if (raw) Deep.net.queue = JSON.parse(raw) || [];
        }
      } catch (e) { Deep.net.queue = []; }
      return Deep.net.queue;
    },
    /* Операция уходит в очередь с постоянным opId: повторная отправка не задваивает изменение. */
    enqueue: function (action, payload) {
      var op = { opId: Deep.net.opId(), action: action, payload: payload || {}, clientTs: Date.now() };
      Deep.net.queue.push(op);
      Deep.net.persist(); Deep.net.indicator();
      if (Deep.net.online) Deep.net.flush();
      return op;
    },
    flush: function () {
      if (!Deep.net.queue.length || typeof rpc !== 'function') return Promise.resolve({ applied: 0, queued: 0 });
      var ops = Deep.net.queue.slice(0, 50);
      return rpc('sync.push', { ops: ops }).then(function (r) {
        if (!r || !r.results) { Deep.net.setOnline(false); return { applied: 0, queued: Deep.net.queue.length }; }
        var done = {};
        r.results.forEach(function (x) { if (x.status === 'applied' || x.status === 'rejected') done[x.opId] = true; });
        Deep.net.queue = Deep.net.queue.filter(function (o) { return !done[o.opId]; });
        Deep.net.conflicts = r.results.filter(function (x) { return x.status === 'conflict'; });
        Deep.net.cursor = r.cursor || Deep.net.cursor;
        Deep.net.lastSync = Date.now();
        Deep.net.persist(); Deep.net.setOnline(true);
        return r;
      }).catch(function () { Deep.net.setOnline(false); return { applied: 0, queued: Deep.net.queue.length }; });
    },
    /* Догоняющее чтение: дельта с курсора, при недоступности дельты — полный снимок. */
    pull: function () {
      if (typeof rpc !== 'function') return Promise.resolve(null);
      return rpc('sync.pull', { cursor: Deep.net.cursor }).then(function (r) {
        if (!r) { Deep.net.setOnline(false); return null; }
        Deep.net.cursor = r.cursor;
        if (r.mode === 'full' && r.state && typeof DB !== 'undefined') { DB = r.state; }
        else if (r.mode === 'delta' && typeof applyDelta === 'function') { applyDelta({ changed: r.changed, removed: r.removed, collections: r.collections, rev: r.cursor }); }
        Deep.net.lastSync = Date.now(); Deep.net.setOnline(true);
        return r;
      }).catch(function (e) { Deep.net.lastError = String(e && e.message || e); Deep.net.setOnline(false); return null; });
    },
    heartbeat: function () {
      if (typeof rpc !== 'function' || Deep.net.checking) return Promise.resolve(Deep.net.online);
      Deep.net.checking = true;
      return rpc('net.status', {}).then(function (r) {
        Deep.net.checking = false;
        if (r && r.online) { Deep.net.cursor = Deep.net.cursor || r.rev; Deep.net.setOnline(true); }
        else Deep.net.setOnline(false);
        return Deep.net.online;
      }).catch(function () { Deep.net.checking = false; Deep.net.setOnline(false); return false; });
    },
    /* Состояние экрана (фильтры, колонки, прокрутка) переживает перезагрузку страницы. */
    saveView: function (view, state) {
      try { if (typeof localStorage !== 'undefined') localStorage.setItem('supip.view.' + view, JSON.stringify(state)); } catch (e) { }
      if (typeof rpc !== 'function') return Promise.resolve(state);
      return rpc('sync.view.save', { view: view, state: state }).then(function (r) { return r ? r.state : state; });
    },
    restoreView: function (view) {
      var local = null;
      try { if (typeof localStorage !== 'undefined') local = JSON.parse(localStorage.getItem('supip.view.' + view) || 'null'); } catch (e) { }
      if (typeof rpc !== 'function') return Promise.resolve(local || {});
      return rpc('sync.view.get', { view: view }).then(function (r) { return (r && r.restored ? r.state : local) || {}; });
    },
    resolve: function (opId, strategy, payload) {
      return rpc('sync.resolve', { opId: opId, strategy: strategy, payload: payload }).then(function (r) {
        if (r) Deep.net.conflicts = Deep.net.conflicts.filter(function (c) { return c.opId !== opId; });
        return r;
      });
    },
    panel: function () {
      return '<div class="deep-sync' + (Deep.net.online ? '' : ' offline') + '">' +
        '<b>' + (Deep.net.online ? 'Соединение с сервером активно' : 'Соединение потеряно — работа с последней проекцией') + '</b>' +
        '<span class="small mut">Операций в очереди: ' + Deep.net.queue.length + ' · конфликтов: ' + Deep.net.conflicts.length + ' · курсор ' + Deep.net.cursor + '</span>' +
        '<button class="btn sm" onclick="Deep.net.heartbeat()">Проверить связь</button>' +
        '<button class="btn sm" onclick="Deep.net.flush()">Отправить очередь</button>' +
        '<button class="btn sm" onclick="Deep.net.pull()">Обновить данные</button></div>';
    }
  };

  /* ---------------------------------------------------------------- загрузка экранов */
  Deep.reload = function (view) { delete Deep.data[view]; delete Deep.err[view]; if (typeof renderView === 'function') renderView(); };
  Deep.load = function (key, action, payload) {
    if (Deep.data[key] || Deep.busy[key] || typeof rpc !== 'function') return;
    Deep.busy[key] = true;
    rpc(action, payload || {}).then(function (r) {
      Deep.busy[key] = false;
      if (r === false || r == null) Deep.err[key] = (typeof App !== 'undefined' && App.lastRpcError && App.lastRpcError.message) || 'Сервер не вернул данные';
      else { Deep.data[key] = r; delete Deep.err[key]; }
      if (typeof renderView === 'function') renderView();
    }).catch(function (e) { Deep.busy[key] = false; Deep.err[key] = String(e && e.message || e); });
  };
  Deep.screen = function (key, action, payload, render) {
    if (Deep.err[key]) return Deep.stateBlock('error', { hint: Deep.err[key], view: key });
    if (!Deep.data[key]) { Deep.load(key, action, payload); return Deep.stateBlock('loading'); }
    try { return render(Deep.data[key]); } catch (e) { return Deep.stateBlock('error', { hint: e.message, view: key }); }
  };
  Deep.tabs = function (mod, tabs, active) {
    return '<div class="tabs deep-tabs">' + tabs.map(function (t) {
      return '<button class="' + (active === t[0] ? 'on' : '') + '" onclick="Deep.go(\'' + mod + '\',\'' + t[0] + '\')">' + Deep.esc(t[1]) + '</button>';
    }).join('') + '</div>';
  };
  Deep.go = function (mod, tab) {
    if (typeof App !== 'undefined') { App.f[mod] = App.f[mod] || {}; App.f[mod].deep = tab; }
    if (tab !== 'base') Deep.net.saveView(mod + ':tab', { mode: tab });
    if (typeof renderView === 'function') renderView();
  };
  Deep.active = function (mod) { return (typeof App !== 'undefined' && App.f[mod] && App.f[mod].deep) || 'base'; };

  /* ---------------------------------------------------------------- диаграммы
   * Единый набор визуализаций для экранов аналитики (M11) и панелей руководителя.
   * Диаграммы строятся строкой SVG без внешних библиотек: контур сборки не имеет
   * графического браузера, а экранные испытания проверяют разметку, поэтому каждая
   * диаграмма обязана быть читаемой и в отсутствие CSS (метки, подписи, значения).
   * TP-VIS-11: цвета статусов и «хорошо/плохо» берутся из одной палитры.
   */
  Deep.chart = (function () {
    var C = { good: '#16a34a', warn: '#d97706', err: '#dc2626', info: '#2563eb', mut: '#94a3b8', line: '#e2e8f0' };
    function fmt(v, d) {
      if (v == null || v === '' || isNaN(Number(v))) return '—';
      var n = Number(v);
      var s = d == null ? (Math.abs(n) >= 100 ? n.toFixed(0) : n.toFixed(1)) : n.toFixed(d);
      return s.replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
    }
    function nice(max) {
      if (!(max > 0)) return 1;
      var pow = Math.pow(10, Math.floor(Math.log(max) / Math.LN10));
      var f = max / pow;
      var m = f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10;
      return m * pow;
    }
    function axis(w, h, pad, max, unit) {
      var out = '';
      for (var i = 0; i <= 4; i++) {
        var y = h - pad.b - (h - pad.t - pad.b) * i / 4;
        var v = max * i / 4;
        out += '<line x1="' + pad.l + '" y1="' + y.toFixed(1) + '" x2="' + (w - pad.r) + '" y2="' + y.toFixed(1) +
          '" stroke="' + C.line + '" stroke-width="1"/>' +
          '<text x="' + (pad.l - 6) + '" y="' + (y + 3.5).toFixed(1) + '" text-anchor="end" font-size="10" fill="#64748b">' +
          fmt(v, v >= 10 ? 0 : 1) + '</text>';
      }
      if (unit) out += '<text x="' + pad.l + '" y="' + (pad.t - 2) + '" font-size="10" fill="#64748b">' + Deep.esc(unit) + '</text>';
      return out;
    }
    /* Линейный график: series [{name,color,points[],dashed}] */
    function line(o) {
      o = o || {};
      var w = o.w || 680, h = o.h || 230, pad = { l: 46, r: 14, t: 22, b: 30 };
      var series = (o.series || []).filter(function (s) { return s && s.points; });
      var labels = o.labels || [];
      var n = Math.max.apply(null, [labels.length].concat(series.map(function (s) { return s.points.length; })));
      if (!n) return '<div class="small mut">Нет данных для графика</div>';
      var max = 0;
      series.forEach(function (s) { s.points.forEach(function (v) { max = Math.max(max, Number(v) || 0); }); });
      max = nice(max);
      var X = function (i) { return pad.l + (w - pad.l - pad.r) * (n > 1 ? i / (n - 1) : 0.5); };
      var Y = function (v) { return h - pad.b - (h - pad.t - pad.b) * (Number(v) || 0) / max; };
      var svg = '<svg class="deep-chart" viewBox="0 0 ' + w + ' ' + h + '" role="img" width="100%" height="' + h + '">' +
        axis(w, h, pad, max, o.unit);
      var step = Math.max(1, Math.ceil(n / 8));
      for (var i = 0; i < n; i += step) {
        svg += '<text x="' + X(i).toFixed(1) + '" y="' + (h - pad.b + 14) + '" text-anchor="middle" font-size="10" fill="#64748b">' +
          Deep.esc(labels[i] || ('#' + (i + 1))) + '</text>';
      }
      series.forEach(function (sr) {
        var pts = sr.points.map(function (v, i) { return X(i).toFixed(1) + ',' + Y(v).toFixed(1); }).join(' ');
        svg += '<polyline fill="none" stroke="' + (sr.color || C.info) + '" stroke-width="' + (sr.width || 2.2) +
          '"' + (sr.dashed ? ' stroke-dasharray="5 4"' : '') + ' points="' + pts + '"/>';
        sr.points.forEach(function (v, i) {
          svg += '<circle cx="' + X(i).toFixed(1) + '" cy="' + Y(v).toFixed(1) + '" r="' + (sr.dots === false ? 0 : 2.6) +
            '" fill="#fff" stroke="' + (sr.color || C.info) + '" stroke-width="1.6"><title>' +
            Deep.esc((sr.name || '') + ': ' + fmt(v, 1) + ' ' + (o.unit || '')) + '</title></circle>';
        });
      });
      return svg + '</svg>';
    }
    /* Столбики по категориям: items [{label,value,color}] */
    function bars(items, o) {
      o = o || {};
      items = (items || []).filter(function (x) { return x; });
      if (!items.length) return '<div class="small mut">Нет данных</div>';
      var w = o.w || 680, rowH = o.rowH || 26, labelW = o.labelW || 190, h = items.length * rowH + 10;
      var max = nice(Math.max.apply(null, items.map(function (x) { return Number(x.value) || 0; })));
      var bw = w - labelW - 70;
      return '<svg class="deep-bars" viewBox="0 0 ' + w + ' ' + h + '" width="100%" height="' + h + '" role="img">' +
        items.map(function (x, i) {
          var y = i * rowH + 4, len = max ? Math.max(0, Math.min(1, (Number(x.value) || 0) / max)) * bw : 0;
          return '<text x="0" y="' + (y + 14) + '" font-size="11.5" fill="#334155">' + Deep.esc(String(x.label).slice(0, 34)) + '</text>' +
            '<rect x="' + labelW + '" y="' + (y + 4) + '" width="' + bw + '" height="' + (rowH - 12) + '" rx="4" fill="#f1f5f9"/>' +
            '<rect x="' + labelW + '" y="' + (y + 4) + '" width="' + len.toFixed(1) + '" height="' + (rowH - 12) + '" rx="4" fill="' +
            (x.color || C.info) + '"><title>' + Deep.esc(x.label + ': ' + fmt(x.value, 0) + ' ' + (o.unit || '')) + '</title></rect>' +
            '<text x="' + (labelW + bw + 6) + '" y="' + (y + 14) + '" font-size="11" fill="#475569">' + fmt(x.value, 0) +
            (o.unit ? ' ' + Deep.esc(o.unit) : '') + '</text>';
        }).join('') + '</svg>';
    }
    /* Кольцевая диаграмма: items [{label,value,color}] */
    function donut(items, o) {
      o = o || {};
      items = (items || []).filter(function (x) { return x && Number(x.value) > 0; });
      var total = items.reduce(function (a, x) { return a + Number(x.value); }, 0);
      var size = o.size || 168, r = size / 2 - 12, cx = size / 2, cy = size / 2, sw = o.ring || 20;
      if (!total) return '<div class="small mut">Нет данных</div>';
      var a0 = -Math.PI / 2, out = '';
      items.forEach(function (x) {
        var frac = Number(x.value) / total, a1 = a0 + frac * Math.PI * 2, big = frac > 0.5 ? 1 : 0;
        var x0 = cx + r * Math.cos(a0), y0 = cy + r * Math.sin(a0), x1 = cx + r * Math.cos(a1), y1 = cy + r * Math.sin(a1);
        if (frac > 0.9999) {
          out += '<circle cx="' + cx + '" cy="' + cy + '" r="' + r + '" fill="none" stroke="' + (x.color || C.info) + '" stroke-width="' + sw + '"/>';
        } else {
          out += '<path d="M' + x0.toFixed(1) + ' ' + y0.toFixed(1) + ' A' + r + ' ' + r + ' 0 ' + big + ' 1 ' +
            x1.toFixed(1) + ' ' + y1.toFixed(1) + '" fill="none" stroke="' + (x.color || C.info) + '" stroke-width="' + sw + '">' +
            '<title>' + Deep.esc(x.label + ': ' + fmt(x.value, 0)) + '</title></path>';
        }
        a0 = a1;
      });
      return '<svg class="deep-donut" viewBox="0 0 ' + size + ' ' + size + '" width="' + size + '" height="' + size + '" role="img">' +
        out + '<text x="' + cx + '" y="' + (cy - 2) + '" text-anchor="middle" font-size="20" font-weight="700" fill="#0f172a">' + fmt(total, 0) + '</text>' +
        '<text x="' + cx + '" y="' + (cy + 16) + '" text-anchor="middle" font-size="10" fill="#64748b">' + Deep.esc(o.unit || '') + '</text></svg>' +
        '<div class="legend" style="margin-top:8px">' + items.map(function (x) {
          return '<span class="li"><span class="sw" style="background:' + (x.color || C.info) + '"></span>' +
            Deep.esc(x.label) + ' · ' + fmt(x.value, 0) + '</span>';
        }).join('') + '</div>';
    }
    /* Индикатор индекса: 1.0 — норма; ниже — отставание, выше — опережение. */
    function gauge(value, o) {
      o = o || {};
      var w = o.w || 220, h = o.h || 132, cx = w / 2, cy = h - 18, r = Math.min(w, h * 2) / 2 - 18;
      var lo = o.min == null ? 0.5 : o.min, hi = o.max == null ? 1.5 : o.max;
      var v = Number(value), has = value != null && !isNaN(v);
      var frac = has ? Math.max(0, Math.min(1, (v - lo) / (hi - lo))) : 0;
      var color = !has ? C.mut : v < (o.warn || 0.9) ? C.err : v < (o.good || 1.0) ? C.warn : C.good;
      function pt(f, rr) {
        var a = Math.PI + Math.PI * f;
        return [(cx + rr * Math.cos(a)).toFixed(1), (cy + rr * Math.sin(a)).toFixed(1)];
      }
      function arc(f0, f1, stroke, width) {
        var p0 = pt(f0, r), p1 = pt(f1, r);
        var large = (f1 - f0) > 0.5 ? 1 : 0;
        return '<path d="M' + p0[0] + ' ' + p0[1] + ' A' + r + ' ' + r + ' 0 ' + large + ' 1 ' + p1[0] + ' ' + p1[1] +
          '" fill="none" stroke="' + stroke + '" stroke-width="' + (width || 14) + '" stroke-linecap="round"/>';
      }
      return '<svg class="deep-gauge" viewBox="0 0 ' + w + ' ' + h + '" width="' + w + '" height="' + h + '" role="img">' +
        arc(0, 1, '#f1f5f9', 14) + (has ? arc(0, frac, color, 14) : '') +
        '<text x="' + cx + '" y="' + (cy - 4) + '" text-anchor="middle" font-size="26" font-weight="700" fill="' + color + '">' +
        (has ? fmt(v, 2) : '—') + '</text>' +
        '<text x="' + cx + '" y="' + (cy + 16) + '" text-anchor="middle" font-size="11" fill="#64748b">' + Deep.esc(o.label || '') + '</text>' +
        '<text x="' + (cx - r) + '" y="' + (cy + 14) + '" text-anchor="middle" font-size="9" fill="#94a3b8">' + fmt(lo, 1) + '</text>' +
        '<text x="' + (cx + r) + '" y="' + (cy + 14) + '" text-anchor="middle" font-size="9" fill="#94a3b8">' + fmt(hi, 1) + '</text>' +
        '</svg>';
    }
    /* Тепловая карта: rows [{label, cells:[{value, label, id}]}], шкала 0…over */
    function heat(rows, o) {
      o = o || {};
      rows = rows || [];
      if (!rows.length) return '<div class="small mut">Нет данных для тепловой карты</div>';
      var cols = o.cols || [];
      var max = o.max || 110;
      function tone(v) {
        if (v == null) return '#f8fafc';
        if (v > 100) return '#dc2626';
        if (v > 85) return '#f59e0b';
        if (v > 60) return '#84cc16';
        return '#16a34a';
      }
      return '<div class="tbl-wrap"><table class="tbl deep-heat"><thead><tr><th>' + Deep.esc(o.rowTitle || 'Ресурс') + '</th>' +
        cols.map(function (c) { return '<th class="num">' + Deep.esc(c) + '</th>'; }).join('') + '</tr></thead><tbody>' +
        rows.map(function (r) {
          return '<tr><td class="small">' + Deep.esc(r.label) + '</td>' + (r.cells || []).map(function (c) {
            var v = c && c.value != null ? Number(c.value) : null;
            var bg = tone(v);
            return '<td class="num" style="background:' + bg + ';color:' + (v == null ? '#94a3b8' : '#fff') + '">' +
              (v == null ? '—' : fmt(v, 0) + '%') + '</td>';
          }).join('') + '</tr>';
        }).join('') + '</tbody></table></div>' +
        '<div class="small mut mt8">Шкала: до 60 % — резерв, 60–85 % — рабочий диапазон, 85–100 % — риск перегрузки, свыше 100 % — перегрузка</div>';
    }
    return { line: line, bars: bars, donut: donut, gauge: gauge, heat: heat, fmt: fmt, colors: C };
  })();

  /* ---------------------------------------------------------------- экраны модулей */
  Deep.views = {};

  /* M05 — ресурсная матрица, конфликты, сценарии, прогноз. */

  /* M08 — тепловая карта рисков: ячейки P×I, зоны, бюджет и динамика.
   *
   * Карта строится по серверному risk.heat: в ячейке — число рисков, по клику
   * раскрывается состав (drill-down в карточку риска). Ниже — динамика регистрации
   * и закрытия, бюджет риска в баллах и остаточная оценка после мероприятий.
   */
  Deep.riskHeatState = function () {
    Deep.f.rheat = Deep.f.rheat || { cell: '', projectId: '' };
    return Deep.f.rheat;
  };
  Deep.riskHeatPick = function (p2, i) {
    var f = Deep.riskHeatState();
    f.cell = (f.cell === p2 + 'x' + i) ? '' : p2 + 'x' + i;
    if (typeof renderView === 'function') renderView();
  };
  Deep.riskHeatProject = function (v) {
    Deep.riskHeatState().projectId = v;
    if (typeof renderView === 'function') renderView();
  };
  Deep.ZONE_COLOR = (function () {
    var m = { 'Низкий': ['#16a34a', '#dcfce7'], 'Средний': ['#d97706', '#fef3c7'],
      'Высокий': ['#ea580c', '#ffedd5'], 'Критический': ['#dc2626', '#fee2e2'] };
    return m;
  })();
  Deep.views.risks = function (tab) {
    if (tab !== 'heat') return typeof Views !== 'undefined' && Views.risks ? Views.risks() : '';
    var f = Deep.riskHeatState();
    var projects = (typeof DB !== 'undefined' && DB && DB.projects) || [];
    var key = 'risk.heat:' + (f.projectId || '');
    var pick = '<div class="card mb14"><div class="ch">Область карты' +
      '<span class="r small mut">ячейка P×I: вероятность × влияние; клик по ячейке раскрывает состав</span></div><div class="cb">' +
      Deep.field('Проект', '<select onchange="Deep.riskHeatProject(this.value)">' +
        '<option value="">Весь портфель</option>' + projects.map(function (p2) {
          return '<option value="' + Deep.esc(p2.id) + '"' + (f.projectId === p2.id ? ' selected' : '') + '>' +
            Deep.esc(p2.code + ' · ' + String(p2.name || '').slice(0, 24)) + '</option>';
        }).join('') + '</select>') + '</div></div>';
    return pick + Deep.screen(key, 'risk.heat', { projectId: f.projectId || undefined }, function (d) {
      var cells = d.cells || [], zones = d.zones || {}, t = d.totals || {}, tr = d.trend || [];
      var byKey = {};
      cells.forEach(function (c) { byKey[c.p + 'x' + c.i] = c; });
      var grid = '<table class="tbl" style="table-layout:fixed;max-width:560px"><thead><tr><th style="width:64px">P \\ I</th>' +
        [1, 2, 3, 4, 5].map(function (i) { return '<th class="num">I=' + i + '</th>'; }).join('') + '</tr></thead><tbody>';
      for (var pp = 5; pp >= 1; pp--) {
        grid += '<tr><td class="b">P=' + pp + '</td>';
        for (var ii = 1; ii <= 5; ii++) {
          var c = byKey[pp + 'x' + ii] || { count: 0, zone: 'Низкий', items: [], budget: 0 };
          var col = Deep.ZONE_COLOR[c.zone] || ['#64748b', '#f1f5f9'];
          var on = f.cell === pp + 'x' + ii;
          grid += '<td class="num" style="cursor:pointer;background:' + col[1] + ';color:' + col[0] +
            ';border:2px solid ' + (on ? col[0] : 'transparent') + ';padding:10px 6px" ' +
            'onclick="Deep.riskHeatPick(' + pp + ',' + ii + ')" title="P=' + pp + ' · I=' + ii +
            ' · балл ' + pp * ii + ' · ' + c.zone + ' · рисков: ' + c.count + '">' +
            '<b style="font-size:15px">' + (c.count || '·') + '</b>' +
            (c.budget ? '<div class="small" style="opacity:.8">балл ' + c.budget + '</div>' : '') + '</td>';
        }
        grid += '</tr>';
      }
      grid += '</tbody></table>';
      var picked = f.cell ? byKey[f.cell] : null;
      var detail = '';
      if (picked) {
        var items = picked.items || [];
        detail = '<div class="card mt14"><div class="ch">Ячейка ' + Deep.esc(f.cell.replace('x', ' × ')) +
          ' · ' + Deep.esc(picked.zone) + ' · балл ' + picked.score +
          '<span class="r"><button class="btn sm ghost" onclick="Deep.riskHeatPick(0,0)">сбросить</button></span></div>' +
          '<div class="cb"><div class="list-rows">' + (items.length ? items.map(function (r) {
            return '<div class="lr" onclick="openRisk(\'' + Deep.esc(r.id) + '\')" style="cursor:pointer">' +
              '<div class="lt"><b>' + Deep.esc(r.code) + ' · ' + Deep.esc(r.title) + '</b>' +
              '<small>' + Deep.esc(r.status) + ' · мероприятий ' + r.measuresDone + '/' + r.measures +
              (r.residualScore ? ' · остаточный балл ' + r.residualScore : ' · остаточный не оценён') + '</small></div>' +
              Deep.badge(r.zone) + (r.reviewLate ? '<span class="overdue">просрочен пересмотр</span>' : '') + '</div>';
          }).join('') : '<div class="small mut">В ячейке нет рисков</div>') + '</div></div></div>';
      }
      var trendSeries = [{ name: 'Открыто', color: '#dc2626', points: tr.map(function (x) { return x.opened; }) },
        { name: 'Закрыто', color: '#16a34a', points: tr.map(function (x) { return x.closed; }) }];
      return '<div class="grid g4 mb14">' +
        Deep.kpi(t.open, 'Открытых рисков', t.open ? 'warn' : 'ok', 'критических: ' + (zones['Критический'] || {}).count) +
        Deep.kpi(t.budget, 'Бюджет риска, баллов', 'err', 'сумма P×I по открытым') +
        Deep.kpi(t.residualBudget, 'Остаточная оценка', 'ok', 'после мероприятий · оценено ' + t.measured) +
        Deep.kpi(t.lateReview, 'Просрочен пересмотр', t.lateReview ? 'warn' : 'ok') +
        '</div>' +
        '<div class="grid g2 mb14">' +
        '<div class="card"><div class="ch">Матрица P × I: количество рисков</div><div class="cb">' + grid +
        '<div class="small mut mt8">Уровни: низкий · средний · высокий · критический. Балл ячейки — сумма P×I её рисков.</div>' +
        '</div></div>' +
        '<div><div class="card mb14"><div class="ch">Риски по зонам</div><div class="cb">' +
        Deep.chart.bars(['Критический', 'Высокий', 'Средний', 'Низкий'].map(function (z) {
          var zz = zones[z] || { count: 0 };
          return { label: z, value: zz.count || 0, color: (Deep.ZONE_COLOR[z] || ['#64748b'])[0] };
        }), { unit: 'шт', labelW: 130 }) + '</div></div>' +
        '<div class="card"><div class="ch">Динамика за 6 месяцев</div><div class="cb">' +
        Deep.chart.line({ series: trendSeries, labels: tr.map(function (x) { return x.month.slice(5); }),
          unit: 'шт', w: 420, h: 170 }) + '</div></div></div></div>' +
        detail +
        '<div class="card mt14"><div class="ch">Самые тяжёлые открытые риски</div><div class="cb">' +
        Deep.table('rheat', [{ key: 'code', title: 'Код' }, { key: 'title', title: 'Риск' },
          { key: 'score', title: 'Балл', num: true }, { key: 'residualScore', title: 'Остаточный', num: true,
            render: function (r) { return r.residualScore == null ? '—' : '<b>' + r.residualScore + '</b>'; } },
          { key: 'zone', title: 'Зона', render: function (r) { return Deep.badge(r.zone); } },
          { key: 'review', title: 'Пересмотр' }], (d.top || []), { onclick: "openRisk('{id}')" }) +
        '</div></div>';
    });
  };

  Deep.views.resources = function (tab) {
    if (tab === 'whatif') return Deep.views.resWhatIf();
    if (tab === 'matrix') return Deep.screen('res.matrix', 'res.matrix', {}, function (d) {
      var cols = [{ key: 'name', title: 'Ресурс' }, { key: 'planTotal', title: 'План, ч', num: true },
      { key: 'capacityTotal', title: 'Норма, ч', num: true }, { key: 'freeTotal', title: 'Свободно, ч', num: true },
      { key: 'overloads', title: 'Дней перегрузки', num: true },
      { key: 'pct', title: 'Макс. загрузка', render: function (r) { var v = r.pct || 0; return '<b style="color:' + (v > d.thresholds.over ? '#dc2626' : v > d.thresholds.warn ? '#d97706' : '#16a34a') + '">' + v + '%</b>'; } }];
      var rows = (d.rows || []).map(function (r) {
        var pct = Math.max.apply(null, [0].concat((r.cells || []).map(function (c) { return c.pct || 0; })));
        return { id: r.resourceId, name: r.name || r.resourceId, planTotal: r.planTotal, capacityTotal: r.capacityTotal, freeTotal: r.freeTotal, overloads: r.overloads, pct: pct, status: pct > d.thresholds.over ? 'Высокий' : pct > d.thresholds.warn ? 'Средний' : 'Низкий' };
      });
      /* Тепловая карта: перегрузка видна цветом, а не только числом в таблице. */
      var heatRows = (d.rows || []).map(function (r) {
        return { label: r.name || r.resourceId, id: r.resourceId, cells: (r.cells || []).map(function (c) { return { value: c.pct }; }) };
      });
      var heat = heatRows.length ? Deep.chart.heat(heatRows, { cols: (d.days || []).map(function (x) { return String(x).slice(5); }),
        rowTitle: 'Ресурс', max: d.thresholds.over || 100 }) : '';
      var overload = rows.filter(function (r) { return (r.pct || 0) > (d.thresholds.over || 100); }).length;
      return '<div class="grid g4 mb14">' +
        Deep.kpi((d.rows || []).length, 'Ресурсов в матрице', 'info') +
        Deep.kpi((d.days || []).length, 'Дней горизонта', 'info') +
        Deep.kpi(overload, 'С перегрузкой', overload ? 'err' : 'ok') +
        Deep.kpi((d.thresholds.warn || 85) + ' / ' + (d.thresholds.over || 100) + ' %', 'Пороги внимания и перегрузки', 'mut') + '</div>' +
        (heat ? '<div class="card mb14"><div class="ch">Тепловая карта загрузки, % от нормы</div><div class="cb">' + heat + '</div></div>' : '') +
        '<div class="card"><div class="ch">Ресурсная матрица · ' + (d.days || []).length + ' дней</div><div class="cb">' +
        Deep.table('resmatrix', cols, rows, { onclick: "Deep.openResource('{id}')" }) + '</div></div>';
    });
    if (tab === 'conflicts') return Deep.screen('res.conflicts', 'res.conflicts', {}, function (d) {
      var items = d.items || d.conflicts || [];
      if (!items.length) return Deep.stateBlock('empty', { title: 'Конфликтов ресурсов нет', hint: 'Перегрузки и пересечения назначений не выявлены', icon: 'check' });
      return '<div class="card"><div class="ch">Конфликты ресурсов</div><div class="cb">' +
        Deep.table('resconf', [{ key: 'code', title: 'Код' }, { key: 'kind', title: 'Вид' }, { key: 'resource', title: 'Ресурс' },
        { key: 'date', title: 'Дата' }, { key: 'detail', title: 'Описание' }],
          items.map(function (x, i) { return { id: x.id || String(i), code: x.code || ('К-' + (i + 1)), kind: x.kind || x.type || '', resource: x.resourceName || x.resourceId || '', date: x.date || '', detail: x.message || x.detail || '' }; })) + '</div></div>';
    });
    if (tab === 'scenarios') return Deep.screen('res.scenarios', 'scn.list', {}, function (d) {
      var items = d.items || d || [];
      return '<div class="card"><div class="ch">Сценарии загрузки</div><div class="cb">' +
        Deep.table('resscn', [{ key: 'code', title: 'Код' }, { key: 'name', title: 'Сценарий' },
        { key: 'status', title: 'Статус', render: function (r) { return Deep.badge(r.status); } },
        { key: 'updatedAt', title: 'Изменён', render: function (r) { return Deep.esc(String(r.updatedAt || '').slice(0, 10)); } }], items) + '</div></div>';
    });
    return Deep.screen('res.forecast', 'res.forecast', {}, function (d) {
      return '<div class="card"><div class="ch">Прогноз загрузки</div><div class="cb"><pre class="deep-json">' +
        Deep.esc(JSON.stringify(d.totals || d.summary || d, null, 1).slice(0, 4000)) + '</pre></div></div>';
    });
  };

  /* M05 — сценарий перераспределения загрузки на общей модели «что если».
   *
   * Отдающий ресурс передаёт часть часов сверх нормы принимающему; сервер (res.whatif)
   * считает, сколько дней перегрузки снимается и не возникает ли она у принимающего.
   * Ничего не записывается: применение — назначениями M05 с проверкой версий.
   */
  Deep.resWhatIfState = function () {
    Deep.f.rwhat = Deep.f.rwhat || { from: '', to: '', percent: 50 };
    return Deep.f.rwhat;
  };
  Deep.resWhatIfSet = function (key, value) {
    var f = Deep.resWhatIfState();
    f[key] = value;
    if (typeof renderView === 'function') renderView();
  };
  Deep.views.resWhatIf = function () {
    var f = Deep.resWhatIfState();
    var key = 'res.whatif:' + (f.from || '') + ':' + (f.to || '') + ':' + f.percent;
    var form = '<div class="card mb14"><div class="ch">Сценарий перераспределения' +
      '<span class="r small mut">сценарий не меняет назначения — это расчёт цены решения</span></div><div class="cb">' +
      Deep.screen('res.pick', 'res.matrix', {}, function (m) {
        var rows = m.rows || [];
        if (!rows.length) return Deep.stateBlock('empty', { title: 'Ресурсы не заведены', hint: 'Создайте ресурсы в M05, затем вернитесь к сценарию' });
        if (!f.from) f.from = rows[0].resourceId;
        if (!f.to) f.to = (rows[1] || rows[0]).resourceId;
        var opts = function (sel) {
          return rows.map(function (r) {
            return '<option value="' + Deep.esc(r.resourceId) + '"' + (sel === r.resourceId ? ' selected' : '') + '>' +
              Deep.esc(r.name + ' · перегрузка ' + r.overloads + ' дн') + '</option>';
          }).join('');
        };
        return '<div class="row3">' +
          Deep.field('Кто отдаёт часы', '<select onchange="Deep.resWhatIfSet(\'from\', this.value)">' + opts(f.from) + '</select>') +
          Deep.field('Кто принимает', '<select onchange="Deep.resWhatIfSet(\'to\', this.value)">' + opts(f.to) + '</select>') +
          Deep.field('Доля передаваемой перегрузки, %', '<input type="range" min="10" max="100" step="10" value="' + f.percent +
            '" oninput="Deep.resWhatIfSet(\'percent\', +this.value)" style="width:100%"><b>' + f.percent + ' %</b>') +
          '</div>';
      }) + '</div></div>';
    return form + Deep.screen(key, 'res.whatif', { fromResourceId: f.from || undefined, toResourceId: f.to || undefined, percent: f.percent },
      function (d) {
        var im = d.impact || {}, pairs = d.pairs || [];
        var bars = pairs.map(function (p2) {
          return { label: p2.name + ' · было', value: p2.overloadsBefore, color: '#dc2626' };
        }).concat(pairs.map(function (p2) {
          return { label: p2.name + ' · станет', value: p2.overloadsAfter, color: '#16a34a' };
        }));
        var ok = im.overloadsDelta < 0;
        return '<div class="grid g4 mb14">' +
          Deep.kpi(Deep.num(im.movedHours, 1) + ' ч', 'Передаётся часов', 'info',
            'снято перегрузки ' + Deep.num(im.freedOverloadHours, 1) + ' ч') +
          Deep.kpi(im.overloadsBefore + ' → ' + im.overloadsAfter, 'Дней перегрузки', ok ? 'ok' : (im.overloadsDelta ? 'err' : 'info'),
            im.overloadsDelta ? (im.overloadsDelta > 0 ? '+' : '') + im.overloadsDelta + ' дн' : 'без изменений') +
          Deep.kpi(im.newOverloads, 'Новых перегрузок', im.newOverloads ? 'warn' : 'ok', 'у принимающего') +
          Deep.kpi(im.solved, 'Снято перегрузок', im.solved ? 'ok' : 'mut') +
          '</div>' +
          '<div class="grid g2 mb14">' +
          '<div class="card"><div class="ch">Перегрузка до и после, дней</div><div class="cb">' +
          (bars.length ? Deep.chart.bars(bars, { unit: 'дн', labelW: 170 }) : Deep.stateBlock('empty', { title: 'Нет данных' })) +
          '</div></div>' +
          '<div class="card"><div class="ch">Перенос по дням, ч</div><div class="cb">' +
          ((d.days || []).length ? Deep.chart.bars((d.days || []).map(function (x) {
            return { label: x.date.slice(5), value: x.hours, color: '#2563eb' };
          }), { unit: 'ч', labelW: 40 }) : Deep.stateBlock('empty', { title: 'Передавать нечего: перегрузки нет' })) +
          '</div></div></div>' +
          '<div class="card"><div class="ch">Ресурсы сценария</div><div class="cb">' +
          Deep.table('rwhat', [{ key: 'name', title: 'Ресурс' }, { key: 'role', title: 'Роль' },
            { key: 'planBefore', title: 'План было, ч', num: true }, { key: 'planAfter', title: 'План станет, ч', num: true },
            { key: 'overloadsBefore', title: 'Перегрузка было', num: true },
            { key: 'overloadsAfter', title: 'Перегрузка станет', num: true, render: function (r) {
              var c = r.overloadsAfter > r.overloadsBefore ? '#dc2626' : r.overloadsAfter < r.overloadsBefore ? '#16a34a' : '#64748b';
              return '<b style="color:' + c + '">' + r.overloadsAfter + '</b>';
            } },
            { key: 'maxPctBefore', title: 'Пик было, %', num: true },
            { key: 'maxPctAfter', title: 'Пик станет, %', num: true }],
            pairs.map(function (p2, i) { return Object.assign({ id: String(i) }, p2); })) + '</div></div>' +
          '<div class="card mt14"><div class="ch">Допущения расчёта</div><div class="cb"><div class="small mut">' +
          (d.assumptions || []).map(function (x) { return '• ' + Deep.esc(x); }).join('<br>') + '</div></div></div>';
      });
  };

  Deep.openResource = function (id) { if (typeof nav === 'function') nav('resources'); };

  /* M07 — реестр отклонений, корректирующие мероприятия, панель руководителя. */
  Deep.views.control = function (tab) {
    if (tab === 'deviations') return Deep.screen('ctl.dev', 'dev.list', {}, function (d) {
      var items = d.items || [];
      return '<div class="card"><div class="ch">Реестр отклонений</div><div class="cb">' +
        Deep.table('dev', [{ key: 'code', title: 'Код' }, { key: 'name', title: 'Отклонение' },
        { key: 'kind', title: 'Вид' }, { key: 'severity', title: 'Критичность' },
        { key: 'status', title: 'Статус', render: function (r) { return Deep.badge(r.status); } },
        { key: 'late', title: 'Просрочка', render: function (r) { return Deep.overdue(Deep.daysLate(r.due, r.status === 'Закрыто')); } }],
          items.map(function (x) { return Object.assign({}, x, { severity: x.severity || x.level || '' }); })) + '</div></div>';
    });
    if (tab === 'actions') return Deep.screen('ctl.ca', 'ca.list', {}, function (d) {
      var items = d.items || [];
      return '<div class="card"><div class="ch">Корректирующие мероприятия</div><div class="cb">' +
        Deep.table('ca', [{ key: 'code', title: 'Код' }, { key: 'name', title: 'Мероприятие' },
        { key: 'owner', title: 'Ответственный' }, { key: 'due', title: 'Срок' },
        { key: 'status', title: 'Статус', render: function (r) { return Deep.badge(r.status); } }], items) + '</div></div>';
    });
    return Deep.screen('ctl.panel', 'ctl.panel', {}, function (d) {
      var k = d.kpi || d.totals || {};
      var sev = d.bySeverity || d.byLevel || {};
      var items = Object.keys(sev).map(function (x) { var c = Deep.color(x); return { label: x, value: sev[x], color: c[0] }; });
      return '<div class="card mb14"><div class="ch">Панель руководителя: контроль исполнения</div><div class="cb">' +
        '<div class="grid g4">' +
        Object.keys(k).slice(0, 8).map(function (key) {
          return Deep.kpi(k[key], key, 'info');
        }).join('') + '</div></div></div>' +
        (items.length ? '<div class="card"><div class="ch">Отклонения по критичности</div><div class="cb">' +
          Deep.chart.bars(items, { unit: 'шт', labelW: 160 }) + '</div></div>' : '');
    });
  };

  /* M13 — каталог отчётов, мастер, периодические отчёты, качество данных. */

  /* M12 — сравнение периодов: что изменилось и стало ли лучше.
   *
   * Сравнение строится сервером (rpt.compare) по видимым объектам: клиент не считает
   * показатели по своей копии состояния, а рисует готовые значения и разницу. База —
   * предыдущий период или тот же период год назад; проект выбирается из портфеля.
   */
  Deep.cmpState = function () {
    Deep.f.cmp = Deep.f.cmp || { period: 'month', mode: 'prev', projectId: '' };
    return Deep.f.cmp;
  };
  Deep.cmpSet = function (key, value) {
    var f = Deep.cmpState();
    f[key] = value;
    if (typeof renderView === 'function') renderView();
  };
  Deep.views.reportsCompare = function () {
    var f = Deep.cmpState();
    var projects = (typeof DB !== 'undefined' && DB && DB.projects) || [];
    var key = 'rpt.compare:' + f.period + ':' + f.mode + ':' + (f.projectId || '');
    var form = '<div class="card mb14"><div class="ch">Что и с чем сравниваем' +
      '<span class="r small mut">сравнение только читает данные — отчёт не формируется</span></div><div class="cb">' +
      '<div class="row3">' +
      Deep.field('Период', '<select onchange="Deep.cmpSet(\'period\', this.value)">' +
        ['month:Месяц', 'quarter:Квартал', 'year:Год', 'week:Неделя'].map(function (x) {
          var p2 = x.split(':');
          return '<option value="' + p2[0] + '"' + (f.period === p2[0] ? ' selected' : '') + '>' + p2[1] + '</option>';
        }).join('') + '</select>') +
      Deep.field('База сравнения', '<select onchange="Deep.cmpSet(\'mode\', this.value)">' +
        '<option value="prev"' + (f.mode === 'prev' ? ' selected' : '') + '>Предыдущий период</option>' +
        '<option value="year"' + (f.mode === 'year' ? ' selected' : '') + '>Тот же период год назад</option></select>') +
      Deep.field('Проект', '<select onchange="Deep.cmpSet(\'projectId\', this.value)">' +
        '<option value="">Весь портфель</option>' + projects.map(function (p2) {
          return '<option value="' + Deep.esc(p2.id) + '"' + (f.projectId === p2.id ? ' selected' : '') + '>' +
            Deep.esc(p2.code) + '</option>';
        }).join('') + '</select>') +
      '</div></div></div>';
    return form + Deep.screen(key, 'rpt.compare', { period: f.period, mode: f.mode, projectId: f.projectId || undefined },
      function (d) {
        var kpi = d.kpi || [], sr = d.series || {}, pr = d.periods || {}, sm = d.summary || {};
        var cur = pr.current || {}, base = pr.base || {};
        var items = [{ name: 'План, ч', color: '#94a3b8', points: sr.plan || [] },
          { name: 'Факт, ч', color: '#2563eb', points: sr.fact || [] },
          { name: 'Факт базы, ч', color: '#cbd5e1', points: sr.baseFact || [] }];
        var deltas = kpi.filter(function (k) { return k.delta; }).slice(0, 8).map(function (k) {
          return { label: k.name, value: Math.abs(k.delta),
            color: k.tone === 'ok' ? '#16a34a' : k.tone === 'err' ? '#dc2626' : '#d97706' };
        });
        return '<div class="card mb14"><div class="ch">' + Deep.esc(cur.label || 'Текущий') + ': ' +
          Deep.esc(cur.from || '') + ' — ' + Deep.esc(cur.to || '') +
          '<span class="r small mut">база: ' + Deep.esc(base.from || '') + ' — ' + Deep.esc(base.to || '') +
          ' · ' + Deep.esc(sm.verdict || '') + '</span></div><div class="cb">' +
          '<div class="grid g4">' + kpi.map(function (k) {
            var sign = k.delta > 0 ? '+' : '';
            var unit = k.unit === '%' ? '%' : ' ' + (k.unit || '');
            return Deep.kpi((k.current == null ? '—' : Deep.num(k.current, k.unit === 'шт' ? 0 : 1)) + unit,
              k.name, k.tone,
              'было ' + Deep.num(k.base, k.unit === 'шт' ? 0 : 1) + ' · ' + sign + Deep.num(k.delta, 1) +
              (k.deltaPct == null ? '' : ' (' + (k.deltaPct > 0 ? '+' : '') + Deep.num(k.deltaPct, 1) + ' %)'));
          }).join('') + '</div></div></div>' +
          '<div class="grid g2 mb14">' +
          '<div class="card"><div class="ch">План и факт по неделям периода, ч</div><div class="cb">' +
          Deep.chart.line({ series: items, labels: sr.labels || [], unit: 'ч', w: 560, h: 220 }) + '</div></div>' +
          '<div class="card"><div class="ch">Где изменения заметнее всего, абсолютная разница</div><div class="cb">' +
          (deltas.length ? Deep.chart.bars(deltas, { unit: '', labelW: 160 })
            : Deep.stateBlock('empty', { title: 'Показатели не изменились' })) + '</div></div></div>' +
          '<div class="card"><div class="ch">Разделы отчётов: наполнение периодов</div><div class="cb">' +
          Deep.table('cmpsec', [{ key: 'name', title: 'Раздел' }, { key: 'module', title: 'Модуль' },
            { key: 'base', title: 'Было', num: true }, { key: 'current', title: 'Стало', num: true },
            { key: 'delta', title: 'Разница', num: true, render: function (r) {
              var c = r.delta > 0 ? '#16a34a' : r.delta < 0 ? '#dc2626' : '#64748b';
              return '<b style="color:' + c + '">' + (r.delta > 0 ? '+' : '') + r.delta + '</b>';
            } }], (d.sections || []).map(function (x) { return Object.assign({ id: x.key }, x); })) +
          '</div></div>';
      });
  };

  Deep.views.reports = function (tab) {
    if (tab === 'compare') return Deep.views.reportsCompare();
    if (tab === 'catalog') return Deep.screen('rpt.catalog', 'rpt.catalog', {}, function (d) {
      var items = d.items || d.catalog || [];
      return '<div class="card"><div class="ch">Каталог стандартных отчётов</div><div class="cb">' +
        Deep.table('rptcat', [{ key: 'code', title: 'Код' }, { key: 'name', title: 'Отчёт' },
        { key: 'category', title: 'Категория' }, { key: 'sections', title: 'Разделы', render: function (r) { return Deep.esc((r.sections || []).join(', ')); } }], items) + '</div></div>';
    });
    if (tab === 'schedule') return Deep.screen('rpt.sched', 'rsched.list', {}, function (d) {
      var items = d.items || [];
      return '<div class="card"><div class="ch">Периодические отчёты</div><div class="cb">' +
        Deep.table('rptsch', [{ key: 'code', title: 'Код' }, { key: 'name', title: 'Расписание' },
        { key: 'period', title: 'Периодичность' }, { key: 'nextRun', title: 'Следующий запуск' },
        { key: 'status', title: 'Статус', render: function (r) { return Deep.badge(r.status); } }], items) + '</div></div>';
    });
    if (tab === 'quality') return Deep.screen('rpt.quality', 'rpt.quality', {}, function (d) {
      if (!d.issues || !d.issues.length) return Deep.stateBlock('empty', { title: 'Замечаний к данным нет', hint: 'Все разделы отчётов наполнены', icon: 'check' });
      return '<div class="card"><div class="ch">Контроль происхождения и полноты данных</div><div class="cb">' +
        Deep.table('rptq', [{ key: 'kind', title: 'Вид' }, { key: 'section', title: 'Раздел' }, { key: 'message', title: 'Замечание' }],
          d.issues.map(function (x, i) { return Object.assign({ id: String(i) }, x); })) + '</div></div>';
    });
    return Deep.screen('rpt.list', 'rpt.list', {}, function (d) {
      var items = d.items || [];
      return '<div class="card"><div class="ch">Реестр сформированных отчётов</div><div class="cb">' +
        Deep.table('rptreg', [{ key: 'code', title: 'Код' }, { key: 'title', title: 'Отчёт' },
        { key: 'period', title: 'Период', render: function (r) { return Deep.esc((r.period || {}).from + ' — ' + (r.period || {}).to); } },
        { key: 'status', title: 'Статус', render: function (r) { return Deep.badge(r.status); } }], items) + '</div></div>';
    });
  };

  /* M11 — аналитика: освоенный объём, портфель, качество данных, конструктор показателей.
   *
   * Экран отвечает на вопросы руководителя, а не перечисляет поля: «идём ли по графику»
   * (SPI), «укладываемся ли в трудозатраты» (CPI), «когда завершимся» (EAC и дата
   * прогноза), «где данные недостоверны» (качество). Все расчёты — серверные
   * (an.evm / an.portfolio / an.quality); клиент только рисует и не пересчитывает
   * показатели по своей копии состояния.
   */
  Deep.kpi = function (value, label, tone, hint) {
    var T = { ok: ['#16a34a', '#dcfce7'], warn: ['#d97706', '#fef3c7'], err: ['#dc2626', '#fee2e2'],
      info: ['#2563eb', '#dbeafe'], mut: ['#64748b', '#f1f5f9'] };
    var c = T[tone] || T.info;
    return '<div class="kpi tone-' + (tone || 'info') + '"><span class="kv" style="color:' + c[0] + '">' +
      Deep.esc(value == null || value === '' ? '—' : String(value)) + '</span><span class="kl">' + Deep.esc(label) + '</span>' +
      (hint ? '<span class="small mut">' + Deep.esc(hint) + '</span>' : '') + '</div>';
  };
  Deep.num = function (v, d) { return Deep.chart.fmt(v, d); };
  Deep.spiTone = function (v) { return v == null ? 'mut' : v < 0.9 ? 'err' : v < 1.0 ? 'warn' : v > 1.1 ? 'info' : 'ok'; };
  Deep.verdict = function (v) {
    var tone = (v && v.tone) || 'info';
    var T = { ok: ['#16a34a', '#dcfce7'], warn: ['#d97706', '#fef3c7'], err: ['#dc2626', '#fee2e2'], info: ['#2563eb', '#dbeafe'] };
    var c = T[tone] || T.info;
    return '<span class="badge" style="color:' + c[0] + ';background:' + c[1] + '">' + Deep.esc((v && v.text) || '—') + '</span>';
  };

  Deep.views.analytics = function (tab) {
    if (tab === 'evm') return Deep.views.evm();
    if (tab === 'whatif') return Deep.views.analyticsWhatIf();
    if (tab === 'portfolio') return Deep.views.analyticsPortfolio();
    if (tab === 'quality') return Deep.views.analyticsQuality();
    if (tab === 'metrics') return Deep.views.analyticsMetrics();
    return Deep.views.analyticsOverview();
  };

  /* Показатели: KPI профиля, индекс освоенного объёма и переходы к подробным экранам. */
  Deep.views.analyticsOverview = function () {
    return Deep.screen('an.overview', 'an.overview', {}, function (d) {
      var kpi = d.kpi || [];
      var metrics = d.metrics || {};
      var spi = metrics['evm.spi'], cpi = metrics['evm.cpi'];
      return '<div class="card mb14"><div class="ch">Показатели профиля «' +
        Deep.esc((d.profile && d.profile.name) || 'Аналитик') + '»' +
        '<span class="r small mut">источники: M01 · M02 · M04 · M06 · M08 · M13 · обновлено ' +
        Deep.esc(String(d.actualAt || d.ts || '').slice(0, 16)) + '</span></div><div class="cb">' +
        '<div class="grid g4">' + kpi.slice(0, 12).map(function (k) {
          return Deep.kpi(k.value == null ? '—' : (k.unit ? Deep.num(k.value, 0) + ' ' + k.unit : Deep.num(k.value, 1)),
            k.name, k.warning ? 'warn' : 'info', k.warning || '');
        }).join('') + '</div></div></div>' +
        Deep.screen('an.evm.strip', 'an.evm', {}, function (e) {
          var p = e.portfolio || {};
          var curve = e.curve || { weeks: [], plan: [], fact: [] };
          return '<div class="grid g23 mb14">' +
            '<div class="card"><div class="ch">Освоенный объём' +
            '<span class="r small mut">' + Deep.esc((p.verdict && p.verdict.text) || '') + '</span></div><div class="cb flex" style="gap:18px;flex-wrap:wrap">' +
            Deep.chart.gauge(p.spi, { label: 'SPI · соблюдение сроков', good: 1, warn: 0.9 }) +
            Deep.chart.gauge(p.cpi, { label: 'CPI · эффективность', good: 1, warn: 0.9 }) +
            '<div style="flex:1;min-width:220px"><div class="small mut">План к дате: <b>' + Deep.num(p.pv, 0) + ' ч</b><br>' +
            'Освоено: <b>' + Deep.num(p.ev, 0) + ' ч</b> · списано: <b>' + Deep.num(p.ac, 0) + ' ч</b><br>' +
            'Прогноз завершения: <b>' + Deep.esc(p.forecastDate || '—') + '</b></div>' +
            '<button class="btn sm mt8" onclick="Deep.go(\'analytics\',\'evm\')">Открыть освоенный объём</button></div></div></div>' +
            '<div class="card"><div class="ch">S-кривая: план и факт, ч</div><div class="cb">' +
            Deep.chart.line({ series: [{ name: 'План', color: '#94a3b8', points: curve.plan || [] },
              { name: 'Факт', color: '#2563eb', points: curve.fact || [] }],
              labels: (curve.weeks || []).map(function (w) { return String(w).slice(5); }),
              unit: 'ч', w: 560, h: 210 }) + '</div></div></div>' +
            Deep.screen('an.portfolio.chart', 'an.portfolio', {}, function (pf) {
              var by = pf.byStatus || {};
              var items = Object.keys(by).map(function (k) { return { label: k, value: by[k], color: Deep.color(k)[0] }; });
              items.sort(function (a, b) { return b.value - a.value; });
              return '<div class="grid g2">' +
                '<div class="card"><div class="ch">Портфель по статусам</div><div class="cb" style="text-align:center">' +
                Deep.chart.donut(items, { unit: 'проектов' }) +
                '<button class="btn sm mt8" onclick="Deep.go(\'analytics\',\'portfolio\')">Разобрать портфель</button></div></div>' +
                '<div class="card"><div class="ch">Блоки аналитики профиля</div><div class="cb"><div class="list-rows">' +
                (d.blocks || []).map(function (b) {
                  var tab = { evm: 'evm', portfolio: 'portfolio', quality: 'quality' }[b.key];
                  return '<div class="lr"' + (tab ? ' onclick="Deep.go(\'analytics\',\'' + tab + '\')" style="cursor:pointer"' : '') +
                    '><div class="lt"><b>' + Deep.esc(b.title) + '</b><small>' + Deep.esc(b.action) + '</small></div>' +
                    (tab ? '<span class="small" style="color:var(--acc)">открыть</span>' : '') + '</div>';
                }).join('') + '</div></div></div></div>';
            });
        });
    });
  };

  /* Освоенный объём: SPI/CPI, прогноз, S-кривая и реестр проектов с вердиктом. */
  Deep.views.evm = function () {
    return Deep.screen('an.evm', 'an.evm', {}, function (d) {
      var p = d.portfolio || {}, rows = d.projects || [], curve = d.curve || {};
      var R = d.ranges || {};
      var bad = rows.filter(function (r) { return r.verdict && (r.verdict.tone === 'err' || r.verdict.tone === 'warn'); });
      return '<div class="page-head"><div><h2>Освоенный объём (EVM)</h2><div class="desc">' +
        'Метод: PV — план к дате, EV — план × готовность, AC — списанные часы M06, SPI = EV/PV, CPI = EV/AC, ' +
        'EAC = AC + (BAC − EV). Отставание видно и в индексе, и на S-кривой.</div></div>' +
        '<div class="acts"><button class="btn" onclick="Deep.reload(\'an.evm\');Deep.reload(\'an.overview\')">' +
        '<span class="ic"></span> Пересчитать</button></div></div>' +
        '<div class="card mb14"><div class="ch">Портфель: индексы и прогноз' +
        '<span class="r small mut">проектов в выборке: ' + rows.length + ' · проблемных: ' + bad.length + '</span></div>' +
        '<div class="cb"><div class="flex" style="gap:18px;flex-wrap:wrap;align-items:flex-start">' +
        Deep.chart.gauge(p.spi, { label: 'SPI · соблюдение сроков', good: R.spi ? R.spi.good : 1, warn: R.spi ? R.spi.warn : 0.9 }) +
        Deep.chart.gauge(p.cpi, { label: 'CPI · эффективность', good: R.cpi ? R.cpi.good : 1, warn: R.cpi ? R.cpi.warn : 0.9 }) +
        '<div class="grid g4" style="flex:1;min-width:420px">' +
        Deep.kpi(Deep.num(p.bac, 0) + ' ч', 'BAC · плановая трудоёмкость', 'info') +
        Deep.kpi(Deep.num(p.ev, 0) + ' ч', 'EV · освоено', 'ok', 'готовность ' + Deep.num(p.progress, 1) + ' %') +
        Deep.kpi(Deep.num(p.ac, 0) + ' ч', 'AC · списано', 'info', 'утверждено ' + Deep.num(p.approved, 0) + ' ч') +
        Deep.kpi(Deep.num(p.eac, 0) + ' ч', 'EAC · прогноз при завершении', p.vac < 0 ? 'err' : 'ok',
          'отклонение ' + (p.vac >= 0 ? '+' : '') + Deep.num(p.vac, 0) + ' ч') +
        Deep.kpi(Deep.esc(p.forecastDate || '—'), 'Прогноз даты завершения', 'info',
          p.daysToComplete ? 'осталось дней: ' + p.daysToComplete : 'недостаточно факта') +
        Deep.kpi(Deep.num(p.velocity, 1) + ' ч/день', 'Среднесуточное списание', 'info') +
        '</div></div>' +
        '<div class="mt8">' + Deep.verdict(p.verdict) + '</div>' +
        ((p.warnings || []).length ? '<div class="small mt8" style="color:#b45309">' + (p.warnings || []).map(function (w) {
          return '⚠ ' + Deep.esc(w);
        }).join('<br>') + '</div>' : '') +
        '</div></div>' +
        '<div class="card mb14"><div class="ch">S-кривая: плановые и фактические часы нарастающим итогом' +
        '<span class="r small mut">недели: ' + (curve.weeks || []).length + '</span></div><div class="cb">' +
        Deep.chart.line({ series: [{ name: 'План', color: '#94a3b8', points: curve.plan || [], dashed: true },
          { name: 'Факт', color: '#2563eb', points: curve.fact || [] }],
          labels: (curve.weeks || []).map(function (w) { return String(w).slice(5); }),
          unit: 'ч', w: 900, h: 260 }) +
        '<div class="legend mt8"><span class="li"><span class="sw" style="background:#94a3b8"></span>План (из сроков M02/M04)</span>' +
        '<span class="li"><span class="sw" style="background:#2563eb"></span>Факт (трудозатраты M06)</span></div>' +
        '<div class="small mut mt8">Красный разрыв между линиями — отставание: факт ниже плана на ту же дату.</div></div></div>' +
        '<div class="card"><div class="ch">Проекты: индексы, прогноз и вердикт' +
        '<span class="r small mut">щелчок по строке открывает карточку проекта</span></div><div class="cb">' +
        (rows.length ? '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Проект</th><th>Статус</th>' +
          '<th class="num">BAC, ч</th><th class="num">PV</th><th class="num">EV</th><th class="num">AC</th>' +
          '<th class="num">SPI</th><th class="num">CPI</th><th class="num">Прогноз</th><th>Вывод</th></tr></thead><tbody>' +
          rows.map(function (r) {
            return '<tr onclick="openProject(\'' + Deep.esc(r.projectId) + '\')" style="cursor:pointer">' +
              '<td class="small"><b>' + Deep.esc(r.code) + '</b> ' + Deep.esc(String(r.name || '').slice(0, 30)) +
              (r.lateTasks ? ' <span class="overdue">просрочено: ' + r.lateTasks + '</span>' : '') + '</td>' +
              '<td>' + Deep.badge(r.status) + '</td>' +
              '<td class="num">' + Deep.num(r.bac, 0) + '</td><td class="num">' + Deep.num(r.pv, 0) + '</td>' +
              '<td class="num">' + Deep.num(r.ev, 0) + '</td><td class="num">' + Deep.num(r.ac, 0) + '</td>' +
              '<td class="num"><b style="color:' + Deep.chart.colors[Deep.spiTone(r.spi) === 'ok' ? 'good' : Deep.spiTone(r.spi) === 'warn' ? 'warn' : Deep.spiTone(r.spi) === 'err' ? 'err' : 'mut'] + '">' +
              (r.spi == null ? '—' : Deep.num(r.spi, 2)) + '</b></td>' +
              '<td class="num">' + (r.cpi == null ? '—' : Deep.num(r.cpi, 2)) + '</td>' +
              '<td class="num small">' + Deep.esc(r.forecastDate || '—') + '</td>' +
              '<td>' + Deep.verdict(r.verdict) + '</td></tr>';
          }).join('') + '</tbody></table></div>'
          : Deep.stateBlock('empty', { title: 'Проектов в выборке нет', hint: 'Измените период или фильтр портфеля' })) +
        '</div></div>';
    });
  };

  /* Сценарии «что если»: задержка и мощность без изменения плана.
   *
   * Сценарий — это расчёт (an.whatif), а не запись: руководитель видит цену решения
   * до того, как менять сроки в M02/M04 или ресурсы в M05. Все числа серверные.
   */
  Deep.whatIfState = function () {
    Deep.f.whatif = Deep.f.whatif || { delay: 10, capacity: 0, projectId: '' };
    return Deep.f.whatif;
  };
  Deep.whatifSet = function (key, value) {
    var f = Deep.whatIfState();
    f[key] = value;
    if (typeof renderView === 'function') renderView();
  };
  Deep.views.analyticsWhatIf = function () {
    var f = Deep.whatIfState();
    var projects = (typeof DB !== 'undefined' && DB && DB.projects) || [];
    var key = 'an.whatif:' + f.delay + ':' + f.capacity + ':' + (f.projectId || '');
    var form = '<div class="card mb14"><div class="ch">Параметры сценария' +
      '<span class="r small mut">сценарий не изменяет план — это расчёт цены решения</span></div><div class="cb">' +
      '<div class="row3">' +
      Deep.field('Задержка незавершённых работ, дней', '<input type="range" min="-30" max="90" step="5" value="' + f.delay +
        '" oninput="Deep.whatifSet(\'delay\', +this.value)" style="width:100%"><b>' + f.delay + ' дн</b>') +
      Deep.field('Изменение мощности, %', '<input type="range" min="-50" max="100" step="10" value="' + f.capacity +
        '" oninput="Deep.whatifSet(\'capacity\', +this.value)" style="width:100%"><b>' + (f.capacity > 0 ? '+' : '') + f.capacity + ' %</b>') +
      Deep.field('Область', '<select onchange="Deep.whatifSet(\'projectId\', this.value)">' +
        '<option value="">Весь портфель</option>' + projects.map(function (p) {
          return '<option value="' + Deep.esc(p.id) + '"' + (f.projectId === p.id ? ' selected' : '') + '>' +
            Deep.esc(p.code + ' · ' + String(p.name || '').slice(0, 30)) + '</option>';
        }).join('') + '</select>') +
      '</div></div></div>';
    return form + Deep.screen(key, 'an.whatif', { delayDays: +f.delay, capacityPct: +f.capacity, projectId: f.projectId || undefined },
      function (d) {
        var b = d.baseline || {}, s2 = d.projected || {}, im = d.impact || {}, rows = d.projects || [];
        var shift = im.finishShiftDays || 0;
        var tone = shift > 30 ? 'err' : shift > 7 ? 'warn' : shift < 0 ? 'ok' : 'info';
        var bars = rows.slice(0, 8).map(function (r) {
          return { label: r.code, value: Math.abs(r.finishShiftDays || 0), color: (r.finishShiftDays || 0) > 0 ? '#dc2626' : '#16a34a' };
        });
        return '<div class="grid g4 mb14">' +
          Deep.kpi((shift > 0 ? '+' : '') + shift + ' дн', 'Сдвиг завершения портфеля', tone) +
          Deep.kpi((im.spiDelta > 0 ? '+' : '') + Deep.num(im.spiDelta, 2), 'Изменение SPI', im.spiDelta < 0 ? 'err' : 'ok',
            'базовый ' + Deep.num(b.spi, 2) + ' → сценарный ' + Deep.num(s2.spi, 2)) +
          Deep.kpi((im.eacDelta > 0 ? '+' : '') + Deep.num(im.eacDelta, 0) + ' ч', 'Изменение EAC', im.eacDelta > 0 ? 'warn' : 'ok') +
          Deep.kpi(Deep.esc(s2.finishDate || '—'), 'Сценарная дата завершения', tone,
            'было ' + Deep.esc(b.finishDate || '—')) +
          '</div>' +
          '<div class="grid g2 mb14">' +
          '<div class="card"><div class="ch">Индексы: базовый и сценарный' +
          '<span class="r small mut">' + Deep.esc((s2.verdict && s2.verdict.text) || '') + '</span></div>' +
          '<div class="cb flex" style="gap:16px;flex-wrap:wrap">' +
          Deep.chart.gauge(b.spi, { label: 'SPI · сейчас', good: 1, warn: 0.9 }) +
          Deep.chart.gauge(s2.spi, { label: 'SPI · сценарий', good: 1, warn: 0.9 }) + '</div></div>' +
          '<div class="card"><div class="ch">Цена решения по проектам, дней сдвига</div><div class="cb">' +
          (bars.length ? Deep.chart.bars(bars, { unit: 'дн', labelW: 120 }) : Deep.stateBlock('empty', { title: 'Нет проектов в выборке' })) +
          '</div></div></div>' +
          '<div class="card"><div class="ch">Что меняется в проектах' +
          '<span class="r small mut">показаны первые 12 проектов по величине сдвига</span></div><div class="cb">' +
          (rows.length ? '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Проект</th><th class="num">SPI сейчас</th>' +
            '<th class="num">SPI сценарий</th><th>Было</th><th>Станет</th><th class="num">Сдвиг, дн</th><th class="num">EAC, ч</th></tr></thead><tbody>' +
            rows.map(function (r) {
              return '<tr onclick="openProject(\'' + Deep.esc(r.projectId) + '\')" style="cursor:pointer">' +
                '<td class="small"><b>' + Deep.esc(r.code) + '</b> ' + Deep.esc(String(r.name || '').slice(0, 28)) + '</td>' +
                '<td class="num">' + (r.baseSpi == null ? '—' : Deep.num(r.baseSpi, 2)) + '</td>' +
                '<td class="num"><b>' + (r.spi == null ? '—' : Deep.num(r.spi, 2)) + '</b></td>' +
                '<td class="small">' + Deep.esc(r.baseFinish || '—') + '</td>' +
                '<td class="small">' + Deep.esc(r.scenarioFinish || '—') + '</td>' +
                '<td class="num" style="color:' + ((r.finishShiftDays || 0) > 0 ? '#dc2626' : '#16a34a') + '">' +
                ((r.finishShiftDays > 0 ? '+' : '') + (r.finishShiftDays || 0)) + '</td>' +
                '<td class="num">' + Deep.num(r.eac, 0) + '</td></tr>';
            }).join('') + '</tbody></table></div>'
            : Deep.stateBlock('empty', { title: 'Проектов нет', hint: 'Выберите другую область сценария' })) +
          '</div></div>' +
          '<div class="card mt14"><div class="ch">Допущения расчёта</div><div class="cb"><div class="small mut">' +
          (d.assumptions || []).map(function (x) { return '• ' + Deep.esc(x); }).join('<br>') + '</div></div></div>';
      });
  };

  /* Портфель: статусы, категории и таблица проектов с готовностью. */
  Deep.views.analyticsPortfolio = function () {
    return Deep.screen('an.portfolio', 'an.portfolio', {}, function (d) {
      var by = d.byStatus || {}, rows = d.rows || [], cats = d.byCategory || {};
      var items = Object.keys(by).map(function (k) { return { label: k, value: by[k], color: Deep.color(k)[0] }; })
        .sort(function (a, b) { return b.value - a.value; });
      var catItems = Object.keys(cats).map(function (k) { return { label: k, value: cats[k], color: '#2563eb' }; });
      return '<div class="grid g23 mb14">' +
        '<div class="card"><div class="ch">Портфель по статусам</div><div class="cb" style="text-align:center">' +
        Deep.chart.donut(items, { unit: 'проектов' }) + '</div></div>' +
        '<div class="card"><div class="ch">Категории проектов</div><div class="cb">' +
        Deep.chart.bars(catItems, { unit: 'проектов', labelW: 160 }) + '</div></div></div>' +
        '<div class="card"><div class="ch">Проекты: готовность и трудоёмкость</div><div class="cb">' +
        (rows.length ? '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Проект</th><th>Статус</th><th>РП</th>' +
          '<th class="num">Задач</th><th>Готовность</th><th class="num">Бюджет, ч</th></tr></thead><tbody>' +
          rows.map(function (r) {
            var pct = Math.round(Number(r.progress) || 0);
            return '<tr onclick="openProject(\'' + Deep.esc(r.id) + '\')" style="cursor:pointer">' +
              '<td class="small"><b>' + Deep.esc(r.code) + '</b> ' + Deep.esc(String(r.name || '').slice(0, 34)) + '</td>' +
              '<td>' + Deep.badge(r.status) + '</td><td class="small">' + Deep.esc(r.pm || '—') + '</td>' +
              '<td class="num">' + Deep.num(r.tasks, 0) + '</td>' +
              '<td style="min-width:130px">' + (typeof progressBar === 'function'
                ? progressBar(pct, pct >= 100 ? 'ok' : '')
                : '<b>' + pct + ' %</b>') + '</td>' +
              '<td class="num">' + Deep.num(r.budgetHours, 0) + '</td></tr>';
          }).join('') + '</tbody></table></div>'
          : Deep.stateBlock('empty', { title: 'Проектов нет', hint: 'В выборке нет доступных проектов' })) +
        '</div></div>';
    });
  };

  /* Качество данных: где показатель построен на неполных исходных данных. */
  Deep.views.analyticsQuality = function () {
    return Deep.screen('an.quality', 'an.quality', {}, function (d) {
      var issues = d.issues || [];
      var errors = issues.filter(function (x) { return x.severity === 'error'; });
      var warns = issues.filter(function (x) { return x.severity !== 'error'; });
      var kindName = { missing: 'Пропуск', contradiction: 'Противоречие' };
      var objName = { task: 'Задача', project: 'Проект', time: 'Трудозатраты', risk: 'Риск', doc: 'Документ', calc: 'Расчёт' };
      if (!issues.length) return Deep.stateBlock('empty', { title: 'Противоречий в данных нет',
        hint: 'Все обязательные поля заполнены', icon: 'check' });
      return '<div class="grid g3 mb14">' +
        Deep.kpi(issues.length, 'Замечаний всего', 'info') +
        Deep.kpi(errors.length, 'Ошибки (искажают расчёт)', errors.length ? 'err' : 'ok') +
        Deep.kpi(warns.length, 'Предупреждения (неполные данные)', warns.length ? 'warn' : 'ok') + '</div>' +
        '<div class="card"><div class="ch">Качество исходных данных' +
        '<span class="r small mut">показатели M11 считаются по этим данным — устраните замечания</span></div><div class="cb">' +
        '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Критичность</th><th>Вид</th><th>Объект</th><th>Код</th><th>Описание</th></tr></thead><tbody>' +
        issues.map(function (x) {
          var sev = x.severity === 'error' ? ['#dc2626', '#fee2e2', 'Ошибка'] : ['#d97706', '#fef3c7', 'Предупреждение'];
          var obj = { task: 'task', project: 'project', risk: 'risk', doc: 'docs', calc: 'calcs' }[x.object];
          return '<tr><td><span class="badge" style="color:' + sev[0] + ';background:' + sev[1] + '">' + sev[2] + '</span></td>' +
            '<td class="small">' + Deep.esc(kindName[x.kind] || x.kind) + '</td>' +
            '<td class="small">' + Deep.esc(objName[x.object] || x.object) + '</td>' +
            '<td class="small"><b>' + Deep.esc(x.id || '') + '</b></td>' +
            '<td class="small">' + Deep.esc(x.message) + '</td></tr>';
        }).join('') + '</tbody></table></div></div></div>';
    });
  };

  /* Конструктор показателей пользователя. */
  Deep.views.analyticsMetrics = function () {
    return Deep.screen('an.metrics', 'an.metric.list', {}, function (d) {
      var items = d.items || [];
      return '<div class="card mb14"><div class="ch">Показатели пользователя' +
        '<span class="r small mut">формула разбирается сервером: + − × ÷ и переменные справочника</span></div><div class="cb">' +
        (items.length ? Deep.table('anm', [{ key: 'code', title: 'Код' }, { key: 'name', title: 'Показатель' },
          { key: 'formula', title: 'Формула' }, { key: 'unit', title: 'Ед.' }], items)
          : Deep.stateBlock('empty', { title: 'Своих показателей нет', hint: 'Показатель = арифметическая формула над справочником M11', icon: 'chart' })) +
        '</div></div>' +
        Deep.screen('an.metric.vars', 'an.metric.catalog', {}, function (c) {
          var vars = (c.variables || []);
          return '<div class="card"><div class="ch">Доступные переменные для формул' +
            '<span class="r small mut">пример: ' + Deep.esc(c.example || '') + '</span></div>' +
            '<div class="cb"><div class="grid g3">' + vars.map(function (v) {
              return '<div class="small">• <b>' + Deep.esc(v.key) + '</b> — ' + Deep.esc(v.name) + '</div>';
            }).join('') + '</div>' +
            '<div class="small mut mt8">' + Deep.esc(c.note || '') + '</div></div></div>';
        });
    });
  };

  /* M12 — единая лента календарей. */
  Deep.views.calendar = function () {
    return Deep.screen('cal.feed', 'cal.feed', { mode: 'month' }, function (d) {
      var items = d.items || [];
      return '<div class="card"><div class="ch">Лента календарей · источников: ' + ((d.sources || []).length) + '</div><div class="cb">' +
        Deep.table('calf', [{ key: 'date', title: 'Дата' }, { key: 'title', title: 'Событие' },
        { key: 'source', title: 'Источник' }, { key: 'kind', title: 'Вид' },
        { key: 'late', title: 'Просрочка', render: function (r) { return r.late ? Deep.overdue(Deep.daysLate(r.date, false)) : ''; } }], items) + '</div></div>';
    });
  };

  /* M04 — критический путь, KPI графика, выгрузка PNG. */
  Deep.views.gantt = function () {
    var pid = (typeof App !== 'undefined' && App.gantt && App.gantt.proj) || 'p1';
    return Deep.screen('gantt.deep:' + pid, 'gantt.plan', { projectId: pid }, function (d) {
      var rows = (d.rows || []).map(function (r) {
        return { id: r.id, code: r.code, title: r.title, start: r.start, end: r.end,
          actualStart: r.actualStart || '', actualEnd: r.actualEnd || '',
          factShiftDays: r.factShiftDays || 0, totalFloat: r.totalFloat,
          status: r.status, critical: r.critical, late: Deep.daysLate(r.end, ['Принята', 'Закрыта'].indexOf(r.status) >= 0) };
      });
      var k = d.kpi || {};
      return '<div class="card"><div class="ch">Критический путь и фактические сроки</div><div class="cb">' +
        '<div class="grid g4 mb14">' +
        '<div class="kpi tone-info"><span class="kv">' + (k.tasks || rows.length) + '</span><span class="kl">Работ в графике</span></div>' +
        '<div class="kpi tone-err"><span class="kv">' + (k.late || 0) + '</span><span class="kl">Просрочено</span></div>' +
        '<div class="kpi tone-warn"><span class="kv">' + (k.maxShift || 0) + '</span><span class="kl">Макс. сдвиг базы, дн</span></div>' +
        '<div class="kpi tone-ok"><span class="kv">' + (k.progress || 0) + '%</span><span class="kl">Освоение</span></div></div>' +
        Deep.table('ganttdeep', [{ key: 'code', title: 'Код' }, { key: 'title', title: 'Работа' },
        { key: 'start', title: 'План: начало' }, { key: 'end', title: 'План: окончание' },
        { key: 'actualStart', title: 'Факт: начало' }, { key: 'actualEnd', title: 'Факт: окончание' },
        { key: 'factShiftDays', title: 'Откл. факта, дн', num: true },
        { key: 'totalFloat', title: 'Резерв, дн', num: true },
        { key: 'status', title: 'Статус', render: function (r) { return Deep.badge(r.status) + Deep.overdue(r.late); } }], rows,
          { onclick: "openTask('{id}')", actions: '<button class="btn sm" onclick="Deep.exportPng(\'' + pid + '\')">Экспорт PNG</button>' }) +
        '</div></div>';
    });
  };
  /* TP-M04-03: таблица работ и диаграмма прокручиваются синхронно (две области,
     одна позиция). TP-M04-32: позиция восстанавливается после переподключения. */
  Deep._syncLock = {};
  Deep.syncScroll = function (group, source) {
    if (typeof document === 'undefined') return false;
    var t = document.getElementById(group + '-table'), c = document.getElementById(group + '-chart');
    if (!t || !c) return false;
    if (Deep._syncLock[group]) return false;
    Deep._syncLock[group] = true;
    if (source === 'chart') t.scrollTop = c.scrollTop; else c.scrollTop = t.scrollTop;
    Deep.f[group + '.scroll'] = { top: c.scrollTop, left: c.scrollLeft };
    Deep._syncLock[group] = false;
    if (!Deep._scrollTimer) {
      Deep._scrollTimer = setTimeout(function () {
        Deep._scrollTimer = null;
        Deep.net.saveView(group + ':scroll', { scroll: Deep.f[group + '.scroll'] || { top: 0, left: 0 } });
      }, 400);
    }
    return true;
  };
  Deep.restoreScroll = function (group, state) {
    if (typeof document === 'undefined') return false;
    var t = document.getElementById(group + '-table'), c = document.getElementById(group + '-chart');
    if (!t || !c) return false;
    var s = (state && state.scroll) || Deep.f[group + '.scroll'] || null;
    if (!s) {
      /* Запрос сохранённой прокрутки — однократный на экран: rpc() перерисовывает вид,
         и при отсутствии метки «уже спросили» получался цикл вид → rpc → вид (нагрузка
         на сервер и вечная заглушка загрузки вместо содержимого). */
      var asked = Deep._scrollAsked || (Deep._scrollAsked = {});
      if (!asked[group]) {
        asked[group] = 1;
        Deep.net.restoreView(group + ':scroll').then(function (v) {
          Deep.f[group + '.scroll'] = (v && v.scroll) || { top: 0, left: 0 };
          if (v && v.scroll) { c.scrollTop = v.scroll.top || 0; c.scrollLeft = v.scroll.left || 0; t.scrollTop = c.scrollTop; }
        });
      }
      return true;
    }
    c.scrollTop = s.top || 0; c.scrollLeft = s.left || 0; t.scrollTop = c.scrollTop;
    return true;
  };
  Deep.exportPng = function (pid) {
    return rpc('gantt.png', { projectId: pid }).then(function (r) {
      if (r && r.base64 && typeof download === 'function') download(r.name, atob(r.base64), 'image/png');
      return r;
    });
  };

  /* M16 — архив совещаний и аналитика (MTG-17, MTG-18). */
  Deep.views.meetings = function (tab) {
    if (tab === 'archive') {
      var rows = ((typeof DB !== 'undefined' && DB && DB.meetings) || []).filter(function (m) {
        return m.status === 'Отменено' || m.status === 'Проведено' || m.status === 'Протокол утверждён';
      }).map(function (m) {
        return { id: m.id, code: m.code, name: m.title, date: m.date, status: m.status, decisions: (m.decisions || []).length };
      });
      return '<div class="card"><div class="ch">Архив совещаний</div><div class="cb">' +
        Deep.table('mtarch', [{ key: 'code', title: 'Код' }, { key: 'name', title: 'Совещание' },
        { key: 'date', title: 'Дата' }, { key: 'decisions', title: 'Решений', num: true },
        { key: 'status', title: 'Статус', render: function (r) { return Deep.badge(r.status); } },
        { key: 'act', title: 'Действие', render: function (r) { return r.status === 'Отменено' ? '<button class="btn sm" onclick="Deep.restoreMeeting(\'' + r.id + '\')">Возобновить</button>' : ''; } }],
          rows, { onclick: "openMeeting('{id}')" }) + '</div></div>';
    }
    return Deep.screen('mt.analytics', 'directive.report', { kind: 'meetings' }, function (d) {
      var rep = d.report || {};
      var cols = rep.columns || [];
      var columns = cols.map(function (c, j) { return { key: 'c' + j, title: c, num: typeof (rep.rows || [[], []])[0] !== 'undefined' && typeof ((rep.rows || [])[0] || [])[j] === 'number' }; });
      var rows = (rep.rows || []).map(function (r, i) {
        var o = { id: String(i) };
        cols.forEach(function (c, j) { o['c' + j] = r[j]; });
        return o;
      });
      var summary = (rep.summary || []).map(function (s) {
        return '<div class="kpi tone-info"><span class="kv">' + Deep.esc(s[1]) + '</span><span class="kl">' + Deep.esc(s[0]) + '</span></div>';
      }).join('');
      return '<div class="card"><div class="ch">Аналитика совещаний и поручений · ' + Deep.esc(rep.name || '') + '</div><div class="cb">' +
        '<div class="grid g4 mb14">' + summary + '</div>' + Deep.table('mtan', columns, rows) + '</div></div>';
    });
  };
  Deep.restoreMeeting = function (id) { return rpc('meeting.restore', { id: id, reason: 'Возобновлено из архива' }); };

  /* M02 — полный состав разделов карточки задачи. */
  Deep.views.tasks = function () {
    var tid = (typeof App !== 'undefined' && App.f.tasks && App.f.tasks.card) || null;
    if (!tid) return Deep.stateBlock('empty', { title: 'Выберите задачу', hint: 'Откройте карточку задачи в реестре M02', icon: 'tasks' });
    return Deep.screen('task.attrs:' + tid, 'task.attrs', { id: tid }, function (d) {
      var sections = d.sections || d.attrs || {};
      return Deep.card({ code: d.code || tid, title: d.title || 'Карточка задачи', badges: [d.status || 'Черновик'],
        sections: Object.keys(sections).map(function (k) {
          return { title: k, html: '<pre class="deep-json">' + Deep.esc(JSON.stringify(sections[k], null, 1).slice(0, 1500)) + '</pre>' };
        }) });
    });
  };

  /* ---------------------------------------------------------------- подключение к SPA */
  Deep.TABS = {
    resources: [['base', 'Загрузка'], ['matrix', 'Ресурсная матрица'], ['whatif', 'Перераспределение'],
      ['conflicts', 'Конфликты'], ['scenarios', 'Сценарии'], ['forecast', 'Прогноз']],
    control: [['base', 'Контрольные точки'], ['deviations', 'Отклонения'], ['actions', 'Корректирующие мероприятия'], ['panel', 'Панель руководителя']],
    reports: [['base', 'Формирование'], ['registry', 'Реестр отчётов'], ['catalog', 'Каталог'],
      ['compare', 'Сравнение периодов'], ['schedule', 'Периодические'], ['quality', 'Качество данных']],
    analytics: [['base', 'Обзор'], ['overview', 'Показатели'], ['evm', 'Освоенный объём'],
      ['whatif', 'Сценарии'], ['portfolio', 'Портфель'], ['quality', 'Качество данных'], ['metrics', 'Конструктор']],
    calendar: [['base', 'Календарь'], ['feed', 'Единая лента']],
    gantt: [['base', 'Диаграмма'], ['deep', 'Критический путь и факт']],
    meetings: [['base', 'Совещания'], ['archive', 'Архив'], ['analytics', 'Аналитика']],
    tasks: [['base', 'Реестр'], ['attrs', 'Полный состав карточки']],
    risks: [['base', 'Реестр'], ['heat', 'Матрица и динамика']]
  };
  Deep.renderTab = function (mod, tab) {
    if (mod === 'calendar') return Deep.views.calendar();
    if (mod === 'gantt') return Deep.views.gantt();
    if (mod === 'tasks') return Deep.views.tasks();
    if (mod === 'analytics') return Deep.views.analytics(tab);
    var fn = Deep.views[mod];
    return fn ? fn(tab) : Deep.stateBlock('empty', { title: 'Экран не найден' });
  };
  Deep.attach = function () {
    if (typeof Views === 'undefined' || Deep._attached) return false;
    Object.keys(Deep.TABS).forEach(function (mod) {
      var base = Views[mod];
      if (!base) return;
      Views[mod] = function () {
        var tab = Deep.active(mod);
        var bar = Deep.tabs(mod, Deep.TABS[mod], tab);
        var body = tab === 'base' ? base() : Deep.renderTab(mod, tab);
        if (mod === 'gantt' && tab === 'base' && typeof setTimeout === 'function') setTimeout(function () { Deep.restoreScroll('gantt'); }, 0);
        return bar + (tab === 'base' ? '' : Deep.net.panel()) + body;
      };
    });
    Deep._attached = true;
    return true;
  };
  Deep.installStyles = function () {
    if (typeof document === 'undefined' || Deep._styled) return false;
    var css = '' +
      '.deep-tabs{margin-bottom:10px}.deep-table .deep-search{min-width:180px;padding:6px 9px;border:1.5px solid var(--line2);border-radius:8px}' +
      '.deep-sort{cursor:pointer;user-select:none}.deep-link{color:var(--acc);cursor:pointer;text-decoration:underline}' +
      '.deep-field .ferr{color:var(--err);font-size:11.5px;margin-top:3px}.deep-field.has-error input,.deep-field.has-error select{border-color:var(--err)}' +
      '.deep-overdue{margin-left:6px}.deep-card .deep-sect{border-top:1px solid var(--line);padding:0}.deep-json{white-space:pre-wrap;font-size:11.5px;margin:0}' +
      '.deep-sync{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:8px 12px;border:1px solid var(--line2);border-radius:10px;margin-bottom:10px;background:#f8fafc}' +
      '.deep-sync.offline{border-color:var(--err);background:#fef2f2}.sync.offline .dot{background:var(--err)}' +
      '.deep-loading .skel{background:linear-gradient(90deg,#eef2f7,#f8fafc,#eef2f7);border-radius:8px}' +
      /* TP-VIS-20: раскладка корректна и на 1920×1080, и на 1366×768 */
      '@media(min-width:1600px){.view{max-width:1720px;margin:0 auto}.deep-table .tbl{font-size:13px}}' +
      '@media(max-width:1366px){.deep-tabs{overflow-x:auto}.deep-table .deep-search{min-width:140px}.deep-sync{font-size:11.5px}.grid.g4{grid-template-columns:repeat(2,1fr)}}' +
      '@media(max-width:1100px){.grid.g4{grid-template-columns:1fr}.deep-table .tbl-wrap{overflow-x:auto}}';
    var el = document.createElement('style');
    el.id = 'deep-styles';
    el.textContent = css;
    (document.head || document.body).appendChild(el);
    Deep._styled = true;
    return true;
  };
  Deep.init = function () {
    Deep.installStyles();
    Deep.attach();
    Deep.net.restore();
    Deep.net.indicator();
    /* Потеря связи: операция не теряется, а уходит в очередь с постоянным opId. */
    if (typeof window !== 'undefined' && typeof window.rpc === 'function' && !Deep._wrapped) {
      var hostRpc = window.rpc;
      window.rpc = function (action, payload) {
        if (!Deep.net.online && action.indexOf('sync.') !== 0 && action !== 'net.status') {
          var op = Deep.net.enqueue(action, payload);
          if (typeof toast === 'function') toast('warn', 'Нет связи с сервером', 'Операция ' + action + ' поставлена в очередь (' + op.opId + ') и будет отправлена при восстановлении');
          return Promise.resolve(false);
        }
        return hostRpc(action, payload).then(function (r) {
          if (r !== false) { Deep.net.lastSync = Date.now(); Deep.net.online = true; }
          return r;
        }, function (e) {
          Deep.net.setOnline(false);
          if (action.indexOf('sync.') !== 0) Deep.net.enqueue(action, payload);
          throw e;
        });
      };
      Deep._wrapped = true;
    }
    if (typeof window !== 'undefined' && window.addEventListener) {
      window.addEventListener('offline', function () { Deep.net.setOnline(false); });
      window.addEventListener('online', function () { Deep.net.heartbeat(); });
    }
    return true;
  };
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', Deep.init);
    else Deep.init();
  }
})();
