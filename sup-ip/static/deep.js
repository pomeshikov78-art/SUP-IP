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

  /* ---------------------------------------------------------------- экраны модулей */
  Deep.views = {};

  /* M05 — ресурсная матрица, конфликты, сценарии, прогноз. */
  Deep.views.resources = function (tab) {
    if (tab === 'matrix') return Deep.screen('res.matrix', 'res.matrix', {}, function (d) {
      var cols = [{ key: 'name', title: 'Ресурс' }, { key: 'planTotal', title: 'План, ч', num: true },
      { key: 'capacityTotal', title: 'Норма, ч', num: true }, { key: 'freeTotal', title: 'Свободно, ч', num: true },
      { key: 'overloads', title: 'Дней перегрузки', num: true },
      { key: 'pct', title: 'Макс. загрузка', render: function (r) { var v = r.pct || 0; return '<b style="color:' + (v > d.thresholds.over ? '#dc2626' : v > d.thresholds.warn ? '#d97706' : '#16a34a') + '">' + v + '%</b>'; } }];
      var rows = (d.rows || []).map(function (r) {
        var pct = Math.max.apply(null, [0].concat((r.cells || []).map(function (c) { return c.pct || 0; })));
        return { id: r.resourceId, name: r.name || r.resourceId, planTotal: r.planTotal, capacityTotal: r.capacityTotal, freeTotal: r.freeTotal, overloads: r.overloads, pct: pct, status: pct > d.thresholds.over ? 'Высокий' : pct > d.thresholds.warn ? 'Средний' : 'Низкий' };
      });
      return '<div class="card"><div class="ch">Ресурсная матрица · ' + (d.days || []).length + ' дней</div><div class="cb">' +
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
      return '<div class="card"><div class="ch">Панель руководителя</div><div class="cb"><div class="grid g4">' +
        Object.keys(k).slice(0, 8).map(function (key) {
          return '<div class="kpi tone-info"><span class="kv">' + Deep.esc(k[key]) + '</span><span class="kl">' + Deep.esc(key) + '</span></div>';
        }).join('') + '</div></div></div>';
    });
  };

  /* M13 — каталог отчётов, мастер, периодические отчёты, качество данных. */
  Deep.views.reports = function (tab) {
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

  /* M11 — показатели и конструктор формул. */
  Deep.views.analytics = function (tab) {
    if (tab === 'metrics') return Deep.screen('an.metrics', 'an.metric.list', {}, function (d) {
      var items = d.items || [];
      return '<div class="card"><div class="ch">Показатели пользователя</div><div class="cb">' +
        Deep.table('anm', [{ key: 'code', title: 'Код' }, { key: 'name', title: 'Показатель' },
        { key: 'formula', title: 'Формула' }, { key: 'unit', title: 'Ед.' }], items) + '</div></div>';
    });
    if (tab === 'quality') return Deep.screen('an.quality', 'an.quality', {}, function (d) {
      if (!d.issues || !d.issues.length) return Deep.stateBlock('empty', { title: 'Противоречий в данных нет', icon: 'check' });
      return '<div class="card"><div class="ch">Качество исходных данных</div><div class="cb">' +
        Deep.table('anq', [{ key: 'kind', title: 'Вид' }, { key: 'object', title: 'Объект' }, { key: 'message', title: 'Описание' }],
          d.issues.map(function (x, i) { return Object.assign({ id: String(i) }, x); })) + '</div></div>';
    });
    return Deep.screen('an.overview', 'an.overview', {}, function (d) {
      var m = d.metrics || {};
      return '<div class="card"><div class="ch">Аналитика · профиль ' + Deep.esc(d.profile || '') + '</div><div class="cb"><div class="grid g4">' +
        Object.keys(m).slice(0, 12).map(function (k) {
          var v = m[k]; var val = (v && typeof v === 'object') ? (v.value == null ? '—' : v.value) : v;
          return '<div class="kpi tone-info"><span class="kv">' + Deep.esc(val) + '</span><span class="kl">' + Deep.esc(k) + '</span></div>';
        }).join('') + '</div><div class="small mut mt8">Актуальность: ' + Deep.esc(d.actualAt || d.ts || '') + '</div></div></div>';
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
    resources: [['base', 'Загрузка'], ['matrix', 'Ресурсная матрица'], ['conflicts', 'Конфликты'], ['scenarios', 'Сценарии'], ['forecast', 'Прогноз']],
    control: [['base', 'Контрольные точки'], ['deviations', 'Отклонения'], ['actions', 'Корректирующие мероприятия'], ['panel', 'Панель руководителя']],
    reports: [['base', 'Формирование'], ['registry', 'Реестр отчётов'], ['catalog', 'Каталог'], ['schedule', 'Периодические'], ['quality', 'Качество данных']],
    analytics: [['base', 'Обзор'], ['overview', 'Показатели'], ['metrics', 'Конструктор'], ['quality', 'Качество данных']],
    calendar: [['base', 'Календарь'], ['feed', 'Единая лента']],
    gantt: [['base', 'Диаграмма'], ['deep', 'Критический путь и факт']],
    meetings: [['base', 'Совещания'], ['archive', 'Архив'], ['analytics', 'Аналитика']],
    tasks: [['base', 'Реестр'], ['attrs', 'Полный состав карточки']]
  };
  Deep.renderTab = function (mod, tab) {
    if (mod === 'calendar') return Deep.views.calendar();
    if (mod === 'gantt') return Deep.views.gantt();
    if (mod === 'tasks') return Deep.views.tasks();
    if (mod === 'analytics' && tab === 'overview') return Deep.views.analytics('overview');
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
