# Реестр API СУП-ИП 1.58.0

Источник: декораторы `@reg` в серверном контуре — `sup-ip/server.py`,
`sup-ip/dashboards.py`, `sup-ip/deep_*.py` (слой углубления M00–M15).
Транспорт: `POST /api/rpc` с телом `{"action": ..., "payload": ...}`.
Чтения: `GET /api/state`, `GET /api/state/delta`, `GET /api/health`.
Колонка «Право» — первая проверка `guard`/`can` в обработчике (модуль/действие);
«—» означает проверку внутри вызываемых функций модуля.

Всего операций: **560**.

| Файл | Операций |
|---|---:|
| `server.py` | 209 |
| `dashboards.py` | 25 |
| `deepcore.py` | 0 |
| `deep_plan.py` | 44 |
| `deep_res.py` | 34 |
| `deep_ctrl.py` | 44 |
| `deep_labor.py` | 20 |
| `deep_docs.py` | 25 |
| `deep_reports.py` | 28 |
| `deep_cal.py` | 8 |
| `deep_files.py` | 23 |
| `deep_calc.py` | 15 |
| `deep_analytics.py` | 25 |
| `deep_sync.py` | 11 |
| `deep_sys.py` | 15 |
| `deep_search.py` | 11 |
| `deep_rules.py` | 10 |
| `deep_vote.py` | 7 |
| `deep_cost.py` | 6 |

## Операции

| Операция | Обработчик | Право | Источник | Краткое назначение |
|---|---|---|---|---|
| `admin.assignment.history` | `h_admin_assignment_history` | `admin/view` | `server.py:6697` | — |
| `admin.diag` | `h_admin_diag` | `admin/view` | `server.py:6880` | — |
| `admin.dict.add` | `h_dict_add` | `admin/edit` | `server.py:6562` | — |
| `admin.dict.remove` | `h_dict_remove` | `admin/edit` | `server.py:6573` | — |
| `admin.logs` | `h_admin_logs` | `admin/view` | `server.py:6705` | Файловые журналы для M14: список, последние строки, каталог и уровень (ТЗ §15). |
| `admin.meetperm` | `h_admin_meetperm` | `admin/edit` | `server.py:6536` | Матрица прав M16 (§2.14): 12 прав × 8 ролей, настраивается независимо от должностной роли. |
| `admin.meetperm.get` | `h_admin_meetperm_get` | `admin/view` | `server.py:6556` | — |
| `admin.module.set` | `h_admin_module_set` | `admin/edit` | `server.py:6668` | — |
| `admin.modules` | `h_admin_modules` | `admin/view` | `server.py:6662` | — |
| `admin.org` | `h_admin_org` | `admin/view` | `server.py:6635` | — |
| `admin.org.save` | `h_admin_org_save` | `admin/edit` | `server.py:6645` | — |
| `admin.perm` | `h_admin_perm` | `admin/edit` | `server.py:6491` | — |
| `admin.reset` | `h_admin_reset` | `admin/delete` | `server.py:6895` | — |
| `admin.role.create` | `h_role_create` | `admin/create` | `server.py:6360` | — |
| `admin.role.delete` | `h_role_delete` | `admin/delete` | `server.py:6392` | — |
| `admin.role.list` | `h_role_list` | `admin/view` | `server.py:6349` | — |
| `admin.role.update` | `h_role_update` | `admin/edit` | `server.py:6377` | — |
| `admin.services` | `h_admin_services` | `admin/view` | `server.py:6683` | — |
| `admin.session.revoke` | `h_admin_session_revoke` | `admin/edit` | `server.py:6621` | — |
| `admin.sessions` | `h_admin_sessions` | `admin/view` | `server.py:6611` | — |
| `admin.settings.history` | `h_admin_settings_history` | `admin/view` | `server.py:6605` | — |
| `admin.sys` | `h_admin_sys` | `admin/edit` | `server.py:6585` | — |
| `admin.user.block` | `h_user_block` | `admin/edit` | `server.py:6444` | — |
| `admin.user.create` | `h_user_create` | `admin/create` | `server.py:6405` | — |
| `admin.user.password` | `h_user_password` | `admin/edit` | `server.py:6456` | Пароль сотрудника задаёт администратор (настройка учётной записи, забытый пароль). |
| `admin.user.profile` | `h_user_profile` | `admin/edit` | `server.py:3994` | Единый справочник сотрудников (§2.7, M05 §3.5): ФИО, должность, подразделение. |
| `admin.user.role` | `h_user_role` | `admin/edit` | `server.py:6427` | — |
| `an.calcs` | `h` | `analytics/view` | `deep_analytics.py:668` | — |
| `an.directives` | `h` | `analytics/view` | `deep_analytics.py:681` | — |
| `an.docs` | `h` | `analytics/view` | `deep_analytics.py:656` | — |
| `an.dynamic` | `h` | `analytics/view` | `deep_analytics.py:953` | Динамика показателей по неделям (TP-M11-10). |
| `an.evm` | `h` | `analytics/view` | `deep_analytics.py:758` | Освоенный объём портфеля: план к дате, освоено, списано, SPI/CPI, прогноз и S-кривая. |
| `an.export` | `h` | `analytics/view` | `deep_analytics.py:1075` | — |
| `an.forecast` | `h` | `analytics/view` | `deep_analytics.py:734` | Прогноз отдельно от факта с оценкой достоверности (AC-M11-20, TP-M11-25/26). |
| `an.labor` | `h` | `analytics/view` | `deep_analytics.py:585` | — |
| `an.load` | `h` | `analytics/view` | `deep_analytics.py:616` | — |
| `an.metric.catalog` | `h` | `analytics/view` | `deep_analytics.py:1013` | — |
| `an.metric.delete` | `h` | `—` | `deep_analytics.py:1065` | — |
| `an.metric.evaluate` | `h` | `analytics/view` | `deep_analytics.py:1027` | — |
| `an.metric.list` | `h` | `analytics/view` | `deep_analytics.py:1021` | — |
| `an.metric.save` | `h` | `analytics/view` | `deep_analytics.py:1040` | — |
| `an.nioKR` | `h` | `analytics/view` | `deep_analytics.py:693` | — |
| `an.overview` | `h` | `analytics/view` | `deep_analytics.py:973` | Главный экран аналитики: профиль, KPI, блоки, отметка актуальности. |
| `an.portfolio` | `h` | `analytics/view` | `deep_analytics.py:504` | — |
| `an.profiles` | `h` | `analytics/view` | `deep_analytics.py:497` | — |
| `an.project` | `h` | `analytics/view` | `deep_analytics.py:526` | — |
| `an.quality` | `h` | `analytics/view` | `deep_analytics.py:911` | Контроль качества данных: пропуски и противоречия (AC-M11-25). |
| `an.results` | `h` | `analytics/view` | `deep_analytics.py:713` | Разделение неподтверждённых и утверждённых результатов (AC-M11-13). |
| `an.risks` | `h` | `analytics/view` | `deep_analytics.py:636` | — |
| `an.schedule` | `h` | `analytics/view` | `deep_analytics.py:560` | — |
| `an.tasks` | `h` | `analytics/view` | `deep_analytics.py:543` | — |
| `an.whatif` | `h` | `analytics/view` | `deep_analytics.py:809` | Сценарий «что если»: задержка и изменение мощности — без записи в БД. |
| `asg.delete` | `h` | `—` | `deep_res.py:631` | — |
| `asg.list` | `h` | `resources/view` | `deep_res.py:550` | — |
| `asg.move` | `h` | `—` | `deep_res.py:603` | — |
| `asg.save` | `h` | `resources/edit` | `deep_res.py:560` | — |
| `audit.archive` | `h_audit_archive` | `admin/edit` | `server.py:6855` | — |
| `audit.archives` | `h_audit_archives` | `journal/view` | `server.py:6874` | — |
| `audit.catalog` | `h_audit_catalog` | `journal/view` | `server.py:6744` | Каталог событий M15: категории, уровни, модули и типовые события с фактическими счётчиками. |
| `audit.chain` | `h_audit_chain` | `journal/view` | `server.py:6815` | — |
| `audit.integrity` | `h_audit_integrity` | `journal/view` | `server.py:6831` | — |
| `audit.search` | `h_audit_search` | `journal/view` | `server.py:6785` | — |
| `auth.password` | `h_auth_password` | `—` | `server.py:6477` | — |
| `board.analytics` | `h` | `—` | `deep_plan.py:1219` | — |
| `board.delete` | `h` | `—` | `deep_plan.py:1161` | — |
| `board.list` | `h` | `kanban/view` | `deep_plan.py:1121` | — |
| `board.move` | `h` | `tasks/edit` | `deep_plan.py:1173` | Перемещение карточки с учётом колонок доски, их WIP-лимитов и workflow задачи. |
| `board.prefs` | `h` | `kanban/view` | `deep_plan.py:1224` | — |
| `board.save` | `h` | `kanban/edit` | `deep_plan.py:1126` | — |
| `board.view` | `h` | `—` | `deep_plan.py:1168` | — |
| `builder.preset` | `h_builder_preset` | `builder/edit` | `server.py:6943` | — |
| `builder.set` | `h_builder_set` | `builder/edit` | `server.py:6926` | — |
| `ca.done` | `h` | `control/view` | `deep_ctrl.py:646` | — |
| `ca.list` | `h` | `control/view` | `deep_ctrl.py:589` | — |
| `ca.save` | `h` | `control/create` | `deep_ctrl.py:601` | — |
| `ca.verify` | `h` | `—` | `deep_ctrl.py:664` | — |
| `cal.cancel` | `h` | `calendar/edit` | `deep_cal.py:400` | Отмена события: запись и история сохраняются (ТЗ M12 §8). |
| `cal.conflicts` | `h` | `calendar/view` | `deep_res.py:1108` | — |
| `cal.export` | `h` | `calendar/view` | `deep_res.py:1195` | — |
| `cal.feed` | `h` | `calendar/view` | `deep_cal.py:194` | Единая лента: пользовательские и системные события, режимы и фильтры. |
| `cal.ics` | `h` | `calendar/export` | `deep_cal.py:439` | — |
| `cal.import` | `h` | `calendar/create` | `deep_res.py:1157` | — |
| `cal.importIcs` | `h` | `calendar/create` | `deep_cal.py:450` | Импорт ICS: разбор VEVENT, протокол ошибок, пакет импорта для отката. |
| `cal.item` | `h` | `calendar/view` | `deep_cal.py:281` | Карточка события календаря с указанием первичного объекта для перехода. |
| `cal.list` | `h` | `calendar/view` | `deep_res.py:1030` | — |
| `cal.move` | `h` | `calendar/edit` | `deep_res.py:1115` | — |
| `cal.resource` | `h` | `calendar/view` | `deep_res.py:1143` | Ресурсный календарь: доступность, назначения и события в едином горизонте. |
| `cal.save` | `h` | `calendar/edit` | `deep_res.py:1041` | — |
| `cal.series` | `h` | `calendar/create` | `deep_cal.py:308` | Создание серии повторяющихся событий (правило, число повторов или дата окончания). |
| `cal.series.edit` | `h` | `calendar/edit` | `deep_cal.py:351` | Три режима изменения серии: один экземпляр, вся серия, начиная с экземпляра. |
| `cal.series.list` | `h` | `calendar/view` | `deep_cal.py:339` | — |
| `calc.accept` | `h` | `calcs/approve` | `deep_docs.py:577` | Приёмка расчёта: проверка выполнена, исходные данные прослеживаемы. |
| `calc.archive` | `h` | `calcs/edit` | `deep_calc.py:418` | — |
| `calc.batch` | `h` | `calcs/create` | `deep_calc.py:259` | Пакетный запуск независимых заданий (AC-M10-24). |
| `calc.cancel` | `h` | `calcs/create` | `deep_calc.py:244` | — |
| `calc.card` | `h` | `calcs/view` | `deep_docs.py:563` | — |
| `calc.checksum` | `h` | `calcs/view` | `deep_calc.py:304` | Контроль целостности входных и выходных пакетов (AC-M10-16). |
| `calc.delete` | `h_calc_delete` | `calcs/delete` | `server.py:2953` | — |
| `calc.excel` | `h` | `—` | `deep_docs.py:552` | Шаблон ввода для Excel: параметры модели, диапазоны, единицы и эталон. |
| `calc.export` | `h` | `calcs/view` | `deep_calc.py:345` | Протокол расчёта: параметры, результаты, версии, контрольные суммы. |
| `calc.link` | `h` | `calcs/edit` | `deep_calc.py:391` | Связь расчёта с риском, документом или задачей (AC-M10-21). |
| `calc.queue` | `h` | `calcs/view` | `deep_calc.py:121` | — |
| `calc.queue.set` | `h` | `admin/edit` | `deep_calc.py:143` | — |
| `calc.reproduce` | `h` | `calcs/view` | `deep_calc.py:326` | Проверка воспроизводимости: повторный прогон ядра на сохранённых данных. |
| `calc.rerun` | `h_calc_rerun` | `calcs/create` | `server.py:2941` | — |
| `calc.run` | `h_calc_run` | `calcs/create` | `server.py:2915` | — |
| `calc.stages` | `h` | `calcs/view` | `deep_calc.py:295` | — |
| `calc.submit` | `h` | `calcs/create` | `deep_calc.py:159` | Постановка расчётного задания в очередь (AC-M10-10). |
| `calc.tick` | `h` | `calcs/create` | `deep_calc.py:227` | Исполнение очереди с соблюдением лимита параллельных заданий. |
| `calc.toDoc` | `h` | `calcs/view` | `deep_calc.py:366` | Документирование расчёта через M09 (AC-M10-22). |
| `calc.verify` | `h_calc_verify` | `calcs/approve` | `server.py:2932` | — |
| `calendar.create` | `h_cal_create` | `calendar/create` | `server.py:6309` | — |
| `calendar.delete` | `h_cal_delete` | `calendar/edit` | `server.py:6320` | — |
| `client.log` | `h_client_log` | `—` | `server.py:6951` | Дата в русском формате для документов. |
| `cost.catalog` | `h_catalog` | `—` | `deep_cost.py:229` | Каталог стоимостной модели: ставки, единицы, источники данных, правила. |
| `cost.project` | `h_project` | `—` | `deep_cost.py:316` | Стоимость проекта: план, факт, прогноз, перерасход и сотрудники без ставки. |
| `cost.rate.delete` | `h_rate_delete` | `—` | `deep_cost.py:302` | Удалить ошибочную ставку (история фактов не пересчитывается задним числом). |
| `cost.rate.save` | `h_rate_save` | `—` | `deep_cost.py:264` | Добавить или изменить ставку (scope/ref/rate/fromDate); история сохраняется. |
| `cost.rates` | `h_rates` | `—` | `deep_cost.py:245` | Ставки: администратор видит все, остальные с правом аналитики — только без персональных сумм коллег. |
| `cost.summary` | `h_summary` | `—` | `deep_cost.py:326` | Стоимость портфеля доступных проектов: сводка, доли, проекты-лидеры по факту. |
| `cp.card` | `h` | `—` | `deep_ctrl.py:275` | — |
| `cp.criterion` | `h` | `control/edit` | `deep_ctrl.py:358` | Подтверждение критерия достижения контрольной точки (TP-M07-06/10). |
| `cp.delete` | `h` | `—` | `deep_ctrl.py:405` | — |
| `cp.list` | `h` | `control/view` | `deep_ctrl.py:237` | — |
| `cp.remark` | `h` | `control/edit` | `deep_ctrl.py:386` | — |
| `cp.save` | `h` | `control/create` | `deep_ctrl.py:249` | — |
| `cp.submit` | `h` | `control/view` | `deep_ctrl.py:284` | — |
| `cp.verify` | `h` | `control/edit` | `deep_ctrl.py:311` | — |
| `ctl.docs` | `h` | `control/view` | `deep_ctrl.py:717` | Контроль документов M09: актуальность, версии, просроченные согласования. |
| `ctl.integrity` | `h` | `control/view` | `deep_ctrl.py:1244` | Целостность связей M07: объект отклонения, мероприятие, документы КТ (TP-M07-36). |
| `ctl.panel` | `h` | `control/view` | `deep_ctrl.py:742` | — |
| `ctl.report` | `h` | `control/view` | `deep_ctrl.py:774` | — |
| `ctl.stages` | `h` | `control/view` | `deep_ctrl.py:692` | Контроль этапов НИОКР: план/факт, готовность, документы и отклонения по этапу. |
| `dash.personal` | `h` | `dash/view` | `deep_reports.py:1153` | Главный дашборд пользователя: роль → состав, персональные настройки поверх роли. |
| `dash.personal.set` | `h` | `—` | `deep_reports.py:1174` | — |
| `dashboard.access` | `h` | `—` | `dashboards.py:386` | — |
| `dashboard.archive` | `h` | `—` | `dashboards.py:356` | — |
| `dashboard.cancel` | `h` | `—` | `dashboards.py:357` | — |
| `dashboard.catalog` | `h` | `—` | `dashboards.py:311` | — |
| `dashboard.copy` | `h` | `—` | `dashboards.py:335` | — |
| `dashboard.create` | `h` | `—` | `dashboards.py:313` | — |
| `dashboard.delete` | `h` | `—` | `dashboards.py:395` | — |
| `dashboard.diagnostics` | `h` | `—` | `dashboards.py:412` | — |
| `dashboard.export` | `h` | `—` | `dashboards.py:415` | — |
| `dashboard.favorite` | `h` | `—` | `dashboards.py:392` | — |
| `dashboard.get` | `h` | `—` | `dashboards.py:330` | — |
| `dashboard.preview` | `h` | `—` | `dashboards.py:331` | — |
| `dashboard.publish` | `h` | `—` | `dashboards.py:354` | — |
| `dashboard.refresh` | `h` | `—` | `dashboards.py:409` | — |
| `dashboard.restore` | `h` | `—` | `dashboards.py:403` | — |
| `dashboard.review` | `h` | `—` | `dashboards.py:378` | — |
| `dashboard.save` | `h` | `—` | `dashboards.py:314` | — |
| `dashboard.unpublish` | `h` | `—` | `dashboards.py:355` | — |
| `dashboard.versions` | `h` | `—` | `dashboards.py:400` | — |
| `dashboard.widget` | `h` | `—` | `dashboards.py:340` | — |
| `dev.card` | `h` | `—` | `deep_ctrl.py:454` | — |
| `dev.close` | `h` | `—` | `deep_ctrl.py:510` | — |
| `dev.detect` | `h` | `control/create` | `deep_ctrl.py:416` | — |
| `dev.escalate` | `h` | `control/edit` | `deep_ctrl.py:544` | Эскалация: ответственный → РП → руководитель подразделения (пороги настраиваются). |
| `dev.list` | `h` | `control/view` | `deep_ctrl.py:440` | — |
| `dev.reopen` | `h` | `—` | `deep_ctrl.py:528` | — |
| `dev.save` | `h` | `control/create` | `deep_ctrl.py:462` | — |
| `directive.accept` | `h_directive_accept` | `meetings/approve` | `server.py:4932` | Приёмка результата руководителем (§2.11 / §17.4): принятие результата и закрытие поручения. |
| `directive.attach` | `h_directive_attach` | `docs/view` | `server.py:4962` | Документы, подтверждающие выполнение поручения (связь с M09, без копирования данных). |
| `directive.cancel` | `h_directive_cancel` | `meetings/view` | `server.py:5480` | §16.4: отмена поручения постановщиком, председателем или руководителем. |
| `directive.card` | `h_directive_card` | `meetings/view` | `server.py:5053` | Карточка поручения MTG-14 (§17.1–17.2): шесть вкладок и полный состав реквизитов. |
| `directive.close` | `h_directive_close` | `—` | `server.py:5448` | §17.4: закрытие поручения проверяющим после принятия результата. |
| `directive.comment` | `h_directive_comment` | `—` | `server.py:5214` | §17.3: комментарий к поручению (обсуждение исполнения). |
| `directive.control` | `h_directive_control` | `meetings/view` | `server.py:5655` | Контроль исполнения поручений MTG-15 (§18.1–18.5): представления, контрольная таблица, |
| `directive.controlConfig` | `h_directive_control_config` | `meetings/view` | `server.py:5703` | Настройка контроля: пороги, состав проверок и состав получателей уведомлений (ТЗ §2.11.1). |
| `directive.controlNotify` | `h_directive_control_notify` | `meetings/approve` | `server.py:5776` | Внеочередной проход контроля сроков с рассылкой (руководитель, председатель). |
| `directive.detach` | `h_directive_detach` | `meetings/view` | `server.py:4978` | Автор поручения — постановщик из решения совещания (§17.4: разделение полномочий). |
| `directive.escalate` | `h_directive_escalate` | `meetings/view` | `server.py:5978` | Ручная эскалация руководителем (§18.5): подъём на следующий включённый уровень. |
| `directive.escalation.get` | `h_directive_escalation_get` | `meetings/view` | `server.py:5963` | Цепочка эскалации поручения (§18.5): уровни, получатели, текущий уровень и история. |
| `directive.extend` | `h_directive_extend` | `—` | `server.py:4908` | Продление срока: фиксируется в истории с инициатором и основанием (ТЗ §19.6). |
| `directive.list` | `h_directive_list` | `meetings/view` | `server.py:4783` | Реестр поручений MTG-13 (§16.2–16.3): представления-фильтры и отбор по совещанию, проекту, |
| `directive.obstacle` | `h_directive_obstacle` | `—` | `server.py:5359` | §17.3: сообщение о препятствии исполнению (и снятие препятствия). |
| `directive.pause` | `h_directive_pause` | `—` | `server.py:5454` | §16.4: приостановка поручения с основанием (состояние «Приостановлено»). |
| `directive.plan` | `h_directive_plan` | `—` | `server.py:5169` | §17.3: план выполнения поручения — перечень шагов со сроками и отметкой выполнения. |
| `directive.report` | `h_directive_report` | `meetings/view` | `server.py:6260` | Отчёт по поручениям (ТЗ §2.11.2). save=true — снимок в реестре отчётов M13. |
| `directive.reportKinds` | `h_directive_report_kinds` | `meetings/view` | `server.py:6281` | — |
| `directive.reschedule.decide` | `h_directive_resched_decide` | `meetings/view` | `server.py:5318` | §17.3: разрешение переноса срока руководителем. Первоначальный срок сохраняется в истории. |
| `directive.reschedule.request` | `h_directive_resched_req` | `—` | `server.py:5293` | §17.3: запрос переноса срока. Срок не меняется до разрешения руководителя. |
| `directive.result` | `h_directive_result` | `docs/view` | `server.py:5229` | §17.3: приложение результата исполнения (без направления на проверку). |
| `directive.resume` | `h_directive_resume` | `—` | `server.py:5469` | §16.4: возобновление приостановленного поручения. |
| `directive.review` | `h_directive_review` | `—` | `server.py:5417` | §17.4: проверка результата проверяющим — Принято / На доработку / Отклонено. |
| `directive.submit` | `h_directive_submit` | `—` | `server.py:5254` | §17.4: направление на проверку. Обязательны результат, дата исполнения, комментарий |
| `directive.take` | `h_directive_take` | `—` | `server.py:5150` | §17.3: исполнителя принимает поручение — состояние «Принято исполнителем» (§16.4). |
| `directive.update` | `h_directive_update` | `—` | `server.py:4827` | Карточка поручения: соисполнители, критерии, комментарий, результат, дата фактического исполнения. |
| `directive.worklog` | `h_directive_worklog` | `—` | `server.py:5194` | §17.3: сообщение о ходе работ с необязательным процентом выполнения. |
| `doc.accept` | `h` | `docs/approve` | `deep_docs.py:261` | Приёмка документа: классификатор заполнен, версия загружена, маршрут пройден. |
| `doc.archive` | `h` | `docs/edit` | `deep_files.py:376` | — |
| `doc.attrs` | `h` | `docs/edit` | `deep_docs.py:80` | — |
| `doc.backup` | `h` | `docs/export` | `deep_files.py:577` | Резервная копия файлов документа (TP-M09-37). |
| `doc.batch` | `h` | `docs/create` | `deep_files.py:183` | Пакетная загрузка документов с протоколом ошибок (AC-M09-02, TP-M09-07). |
| `doc.card` | `h` | `docs/view` | `deep_docs.py:69` | — |
| `doc.classifier` | `h` | `docs/view` | `deep_docs.py:64` | — |
| `doc.compare` | `h` | `docs/view` | `deep_files.py:336` | Сравнение метаданных версий (TP-M09-15). |
| `doc.create` | `h_doc_create` | `docs/create` | `server.py:2830` | — |
| `doc.delete` | `h_doc_delete` | `docs/delete` | `server.py:2881` | Контрольная сумма пакета параметров/результатов расчёта (тот же алгоритм, что в M10-углублении). |
| `doc.export` | `h` | `docs/view` | `deep_files.py:562` | — |
| `doc.files.restore` | `h` | `docs/create` | `deep_files.py:602` | Восстановление файлов из резервной копии (TP-M09-38). |
| `doc.formats` | `h` | `docs/view` | `deep_files.py:153` | — |
| `doc.history` | `h` | `docs/view` | `deep_files.py:351` | История документа: версии, маршрут, журнал M15 (AC-M09-21). |
| `doc.kit.card` | `h` | `—` | `deep_files.py:475` | — |
| `doc.kit.check` | `h` | `—` | `deep_files.py:533` | — |
| `doc.kit.close` | `h` | `docs/approve` | `deep_files.py:538` | — |
| `doc.kit.delete` | `h` | `—` | `deep_files.py:554` | — |
| `doc.kit.list` | `h` | `docs/view` | `deep_files.py:467` | — |
| `doc.kit.save` | `h` | `docs/create` | `deep_files.py:501` | — |
| `doc.link` | `h` | `docs/edit` | `deep_files.py:416` | Связь документа с проектом, задачей, риском, контрольной точкой, расчётом. |
| `doc.links` | `h` | `docs/view` | `deep_files.py:409` | — |
| `doc.preview` | `h` | `docs/view` | `deep_files.py:230` | Предпросмотр поддерживаемых форматов (AC-M09-16, TP-M09-23/24/25). |
| `doc.restore` | `h` | `docs/edit` | `deep_files.py:392` | — |
| `doc.rights` | `h` | `docs/view` | `deep_docs.py:253` | — |
| `doc.route.approve` | `h` | `docs/approve` | `deep_docs.py:228` | — |
| `doc.route.decide` | `h` | `docs/approve` | `deep_docs.py:183` | — |
| `doc.route.send` | `h` | `docs/edit` | `deep_docs.py:146` | — |
| `doc.route.set` | `h` | `docs/edit` | `deep_docs.py:113` | — |
| `doc.route.state` | `h` | `docs/view` | `deep_docs.py:247` | — |
| `doc.search` | `h` | `docs/view` | `deep_files.py:254` | Поиск по метаданным и полнотекстовый поиск (TP-M09-21/22). |
| `doc.search.config` | `h` | `admin/edit` | `deep_files.py:322` | Включение компонента полнотекстового поиска (M14). |
| `doc.stale` | `h` | `docs/view` | `deep_files.py:363` | Реестр устаревших документов и версий (AC-M09-17). |
| `doc.status` | `h_doc_status` | `docs/approve` | `server.py:2864` | — |
| `doc.unlink` | `h` | `docs/edit` | `deep_files.py:449` | — |
| `doc.upload` | `h` | `docs/edit` | `deep_files.py:161` | Загрузка файла версии через RPC (эквивалент POST /api/files/{id}/{v}). |
| `doc.version` | `h_doc_version` | `docs/create` | `server.py:2851` | — |
| `ds.export` | `h` | `—` | `deep_docs.py:543` | — |
| `ds.get` | `h` | `—` | `deep_docs.py:447` | — |
| `ds.import` | `h` | `calcs/create` | `deep_docs.py:486` | — |
| `ds.list` | `h` | `calcs/view` | `deep_docs.py:439` | — |
| `ds.preview` | `h` | `calcs/view` | `deep_calc.py:444` | Предварительный просмотр импорта с сопоставлением столбцов (TP-M10-12/13/14). |
| `ds.save` | `h` | `calcs/create` | `deep_docs.py:451` | — |
| `ds.validate` | `h` | `—` | `deep_docs.py:513` | — |
| `gantt.baseline` | `h` | `gantt/edit` | `deep_plan.py:1365` | Новая версия базового плана с основанием; прежние версии сохраняются. |
| `gantt.baselines` | `h` | `gantt/view` | `deep_plan.py:1385` | — |
| `gantt.context` | `h` | `gantt/view` | `deep_plan.py:1274` | Контекстная панель задачи: сроки, связи, ресурсы, риски, документы, отклонения. |
| `gantt.critical` | `h_gantt_critical` | `gantt/view` | `server.py:2600` | — |
| `gantt.edit` | `h` | `gantt/edit` | `deep_plan.py:1300` | Редактирование графика: новые даты с проверкой зависимостей и подтверждением последствий. |
| `gantt.export` | `h` | `gantt/view` | `deep_plan.py:1430` | — |
| `gantt.forecast` | `h` | `gantt/view` | `deep_plan.py:1391` | — |
| `gantt.impact` | `h_gantt_impact` | `gantt/view` | `server.py:2590` | — |
| `gantt.kpi` | `h` | `gantt/view` | `deep_plan.py:1294` | — |
| `gantt.paths` | `h` | `gantt/view` | `deep_plan.py:1233` | — |
| `gantt.plan` | `h` | `gantt/view` | `deep_plan.py:1239` | — |
| `gantt.png` | `h_png` | `gantt/export` | `deep_plan.py:1406` | Растровый снимок графика (TP-M04-27): план, базовый план и факт раздельно. |
| `gantt.prefs` | `h` | `gantt/view` | `deep_plan.py:1448` | — |
| `gantt.shift` | `h_gantt_shift` | `gantt/edit` | `server.py:2606` | — |
| `kanban.move` | `h_kanban_move` | `tasks/edit` | `server.py:2544` | — |
| `meeting.agenda.add` | `h_meeting_agenda` | `meetings/edit` | `server.py:3333` | Вопрос повестки со всеми полями §2.6 (наименование, содержание, докладчик, ответственный |
| `meeting.agenda.carryOver` | `h_meeting_agenda_carry` | `meetings/edit` | `server.py:3515` | Перенос нерассмотренных вопросов на следующее совещание (§2.6). |
| `meeting.agenda.discussion` | `h_agenda_discussion` | `meetings/edit` | `server.py:8891` | Рассмотрение вопроса (§2.8.2 п.4): обсуждение, замечания и предложения, выявленные проблемы. |
| `meeting.agenda.list` | `h_meeting_agenda_list` | `meetings/view` | `server.py:3600` | Повестка с итогами: плановое время, состав статусов, нерассмотренные вопросы. |
| `meeting.agenda.materials.add` | `h_meeting_agenda_mat_add` | `meetings/edit` | `server.py:3456` | Материалы вопроса (§2.6, MTG-07): документ M09 с фиксацией версии либо ссылка ЛВС. |
| `meeting.agenda.materials.remove` | `h_meeting_agenda_mat_del` | `meetings/edit` | `server.py:3491` | Ближайшее запланированное совещание после исходного; приоритет — та же регулярная серия. |
| `meeting.agenda.move` | `h_meeting_agenda_move` | `meetings/edit` | `server.py:3369` | Изменение порядка вопросов (§2.6): позиция или направление; порядок сохраняется в истории. |
| `meeting.agenda.remove` | `h_meeting_agenda_remove` | `meetings/edit` | `server.py:3399` | Удаление вопроса из повестки: вопрос с решениями снимается с рассмотрения, а не удаляется. |
| `meeting.agenda.status` | `h_meeting_agenda_status` | `meetings/edit` | `server.py:3416` | Статус рассмотрения вопроса (§2.6, MTG-06 9.3): шесть статусов с правилами переходов. |
| `meeting.agenda.update` | `h_meeting_agenda_update` | `meetings/edit` | `server.py:3350` | Изменение вопроса повестки (§2.6): содержание, ответственные, связи, продолжительность. |
| `meeting.approve` | `h_meeting_approve` | `meetings/approve` | `server.py:3054` | Утверждение протокола (совместимость с M16 §2.8): единый контур §2.9 с версией и историей. |
| `meeting.cancel` | `h_meeting_cancel` | `meetings/edit` | `server.py:4512` | Отмена совещания с основанием: статус, снятие напоминаний, оповещение (§2.5). |
| `meeting.conduct` | `h_meeting_conduct` | `meetings/edit` | `server.py:3040` | — |
| `meeting.create` | `h_meeting_create` | `meetings/create` | `server.py:2961` | — |
| `meeting.decision.add` | `h_meeting_decision` | `meetings/edit` | `server.py:4112` | Регистрация решения совещания (MTG-11 §14.1): самостоятельный номер, тип, статус, срок. |
| `meeting.decision.toTask` | `h_meeting_decision_task` | `meetings/edit` | `server.py:4132` | Преобразование решения в поручение. Повторное создание — только с явным подтверждением (ТЗ §2.10). |
| `meeting.decision.update` | `h_meeting_decision_update` | `meetings/edit` | `server.py:4147` | Правка решения не создаёт поручение повторно (ТЗ §2.10): связи сохраняются. |
| `meeting.decisions.attach` | `h_meeting_decisions_attach` | `—` | `server.py:10025` | Документы решения (MTG-12): документ M09 с фиксацией версии либо ссылка ЛВС. |
| `meeting.decisions.check` | `h_meeting_decisions_check` | `meetings/view` | `server.py:9957` | Проверка готовности решения к статусу «Исполнено» (обязательные действия и результат). |
| `meeting.decisions.comment` | `h_meeting_decisions_comment` | `—` | `server.py:9968` | Комментарий к решению (MTG-12). |
| `meeting.decisions.detach` | `h_meeting_decisions_detach` | `—` | `server.py:10064` | Регистрация решения совещания со сквозным номером (MTG-11 §14.1). |
| `meeting.decisions.get` | `h_meeting_decisions_get` | `meetings/view` | `server.py:9905` | Карточка решения MTG-12: основные сведения, поручения, связи, документы, история. |
| `meeting.decisions.link` | `h_meeting_decisions_link` | `—` | `server.py:9985` | Связанные объекты решения (MTG-12): проекты, задачи, риски. |
| `meeting.decisions.list` | `h_meeting_decisions_list` | `meetings/view` | `server.py:9857` | Реестр решений MTG-11: все решения совещаний с фильтрами и сводкой. |
| `meeting.decisions.status` | `h_meeting_decisions_status` | `—` | `server.py:9936` | Статус решения (MTG-11 §14.4). «Исполнено» — только при выполненных обязательных действиях. |
| `meeting.decisions.unlink` | `h_meeting_decisions_unlink` | `—` | `server.py:10008` | — |
| `meeting.decisions.update` | `h_meeting_decisions_update` | `—` | `server.py:9913` | Правка карточки решения. Существенные условия принятого решения переводят его в «Изменено». |
| `meeting.delete` | `h_meeting_delete` | `meetings/delete` | `server.py:4170` | Правило повторения совещания (для записей прежних версий — значения по умолчанию). |
| `meeting.materials.add` | `h_meeting_material_add` | `meetings/edit` | `server.py:4389` | Предварительные материалы совещания (§2.5): документ M09 либо ссылка (ЛВС/внешний ресурс). |
| `meeting.materials.check` | `h_meeting_material_check` | `meetings/view` | `server.py:9095` | Проверка актуальности версий (§10.3): обновление исходного документа не меняет комплект незаметно. |
| `meeting.materials.link` | `h_meeting_material_link` | `meetings/edit` | `server.py:9073` | Связывание материала с вопросом повестки (§10.3). Пустой itemId — снятие связи. |
| `meeting.materials.list` | `h_meeting_material_list` | `meetings/view` | `server.py:9020` | Таблица материалов MTG-07 §10.1 с фильтрами по типу, статусу, источнику и вопросу. |
| `meeting.materials.refresh` | `h_meeting_material_refresh` | `meetings/edit` | `server.py:9126` | Явное обновление зафиксированной версии документа M09 (§10.3) — комплект меняется осознанно. |
| `meeting.materials.remove` | `h_meeting_material_remove` | `meetings/edit` | `server.py:4451` | — |
| `meeting.materials.update` | `h_meeting_material_update` | `meetings/edit` | `server.py:9045` | Изменение реквизитов материала §10.1: название, тип, автор, статус, примечание, вопрос. |
| `meeting.participants.actual` | `h_meeting_parts_actual` | `meetings/edit` | `server.py:3960` | Регистрация фактического состава участников после проведения совещания (§2.7). |
| `meeting.participants.add` | `h_meeting_parts_add` | `meetings/edit` | `server.py:3752` | Добавление участников из единого справочника сотрудников (§2.7, MTG-05 8.4). |
| `meeting.participants.attendance` | `h_meeting_parts_attendance` | `meetings/edit` | `server.py:3888` | Отметка фактического участия (MTG-05 8.3): только по факту, не по открытию карточки. |
| `meeting.participants.bulk` | `h_meeting_parts_bulk` | `meetings/edit` | `server.py:3910` | Массовое изменение статуса приглашения или участия — с обязательным подтверждением (MTG-05 8.4). |
| `meeting.participants.invite` | `h_meeting_parts_invite` | `meetings/edit` | `server.py:3831` | Направление приглашений (MTG-05 8.2, 8.4): статус «Направлено» и уведомление сотруднику. |
| `meeting.participants.list` | `h_meeting_parts_list` | `meetings/view` | `server.py:3735` | Состав участников с приглашениями, подтверждением и фактическим участием (MTG-05 8.1). |
| `meeting.participants.remove` | `h_meeting_parts_remove` | `meetings/edit` | `server.py:3810` | Исключение из состава: председателя и секретаря исключить нельзя, отмеченное участие сохраняется. |
| `meeting.participants.respond` | `h_meeting_parts_respond` | `meetings/view` | `server.py:3857` | Подтверждение участия: отвечает сам участник, секретарь может отметить за него (MTG-05 8.2). |
| `meeting.participants.update` | `h_meeting_parts_update` | `meetings/edit` | `server.py:3783` | Изменение роли на совещании, обязательности и комментария (MTG-05 8.1, 8.4). |
| `meeting.projects.set` | `h_meeting_projects_set` | `meetings/edit` | `server.py:4465` | Регистрация связанных проектов совещания (§2.5). |
| `meeting.protocol` | `h_meeting_protocol` | `meetings/export` | `server.py:7734` | Формирование протокола: DOCX + PDF регистрируются в M09 как версии документа (ТЗ §2.8, §2.12). |
| `meeting.protocol.attach` | `h_protocol_attach` | `meetings/edit` | `server.py:8825` | Приложение к протоколу (§2.8.2 п.8): документ M09 с фиксацией версии либо ссылка. |
| `meeting.protocol.detach` | `h_protocol_detach` | `meetings/edit` | `server.py:8858` | — |
| `meeting.protocol.draft.get` | `h_protocol_draft_get` | `meetings/view` | `server.py:8704` | Черновик протокола: автозаполнение по шаблону + сохранённые правки (§2.8.3). |
| `meeting.protocol.draft.save` | `h_protocol_draft_save` | `meetings/edit` | `server.py:8720` | Сохранение черновика: ручная правка заголовков и текста разделов, автозаполнение вкл/выкл. |
| `meeting.protocol.preview` | `h_protocol_preview` | `meetings/view` | `server.py:8874` | Предпросмотр протокола без регистрации файла (§2.8.3, MTG-09). |
| `meeting.protocol.section.add` | `h_protocol_section_add` | `meetings/edit` | `server.py:8776` | Добавление раздела протокола вручную (§2.8.3). |
| `meeting.protocol.section.remove` | `h_protocol_section_remove` | `meetings/edit` | `server.py:8802` | Удаление раздела протокола: обязательные разделы §2.8.2 удалить нельзя. |
| `meeting.requisites` | `h_meeting_requisites` | `meetings/edit` | `server.py:8665` | Реквизиты протокола: организация/подразделение, место, формат, организатор, номер, дата, шаблон. |
| `meeting.reschedule` | `h_meeting_reschedule` | `meetings/edit` | `server.py:4479` | Перенос совещания с основанием, историей и пересчётом напоминаний (§2.5, M12 §8.2). |
| `meeting.restore` | `h_meeting_restore` | `meetings/edit` | `server.py:4539` | Возобновление отменённого совещания (§2.5: изменение параметров и возврат в расписание). |
| `meeting.rights.clear` | `h_meeting_rights_clear` | `—` | `server.py:3163` | Сброс персональных настроек участника: возврат к роли по должности и матрице 12×8. |
| `meeting.rights.get` | `h_meeting_rights_get` | `meetings/view` | `server.py:3112` | Экран «Права участия» (ТТ-2 §2.14): матрица роли×права применительно к конкретному совещанию. |
| `meeting.rights.override` | `h_meeting_rights_override` | `—` | `server.py:3139` | Точечное наложение права M16 конкретному участнику совещания (независимо от роли, §2.14). |
| `meeting.rights.set` | `h_meeting_rights_set` | `—` | `server.py:3118` | Назначение роли участия на совещании независимо от должностной роли (§2.14). role=\"\" — снять назначение. |
| `meeting.run.commit` | `h_meeting_run_commit` | `—` | `server.py:9482` | Фиксация рассмотрения: черновик переносится в поля вопроса с записью в историю. |
| `meeting.run.draft` | `h_meeting_run_draft` | `—` | `server.py:9465` | Автосохранение черновика рассмотрения по вопросу (§11.3): текст не теряется при обрыве связи. |
| `meeting.run.finish` | `h_meeting_run_finish` | `—` | `server.py:9528` | «Завершить» (§11.4): нерассмотренные вопросы требуют подтверждения, статус «Проведено». |
| `meeting.run.goto` | `h_meeting_run_goto` | `—` | `server.py:9386` | «Следующий вопрос» / «Предыдущий вопрос» (§11.4) либо выбор вопроса в списке слева. |
| `meeting.run.item.done` | `h_meeting_run_item_done` | `—` | `server.py:9493` | «Отметить рассмотренным» (§11.4): статус, время завершения, фактический результат. |
| `meeting.run.start` | `h_meeting_run_start` | `—` | `server.py:9358` | «Начать» (§11.4): фиксируется время начала, первый вопрос переводится в рассмотрение. |
| `meeting.run.state` | `h_meeting_run_state` | `meetings/view` | `server.py:9351` | Рабочая форма проведения MTG-08: вопросы, рассмотрение, материалы, решения и поручения. |
| `meeting.series.generate` | `h_meeting_series_generate` | `meetings/edit` | `server.py:4603` | Создание очередных совещаний серии отдельными карточками (§2.5). |
| `meeting.series.list` | `h_meeting_series_list` | `meetings/view` | `server.py:4657` | Состав серии: каждое проведённое мероприятие — самостоятельная карточка и протокол. |
| `meeting.series.skip` | `h_meeting_series_skip` | `meetings/edit` | `server.py:4620` | Пропуск даты серии: существующая карточка отменяется, будущая дата не создаётся (§2.5). |
| `meeting.series.update` | `h_meeting_series_update` | `meetings/edit` | `server.py:4563` | Изменение расписания регулярного совещания (головная карточка серии). |
| `meeting.update` | `h_meeting_update` | `meetings/edit` | `server.py:2995` | — |
| `metric.catalog` | `h` | `—` | `dashboards.py:434` | — |
| `metric.delete` | `h` | `—` | `dashboards.py:460` | — |
| `metric.evaluate` | `h` | `—` | `dashboards.py:455` | — |
| `metric.list` | `h` | `—` | `dashboards.py:436` | — |
| `metric.save` | `h` | `—` | `dashboards.py:438` | — |
| `model.catalog` | `h` | `calcs/view` | `deep_docs.py:322` | — |
| `model.delete` | `h` | `—` | `deep_docs.py:429` | — |
| `model.get` | `h` | `—` | `deep_docs.py:329` | — |
| `model.run` | `h` | `—` | `deep_docs.py:407` | — |
| `model.save` | `h` | `calcs/create` | `deep_docs.py:333` | — |
| `model.verify` | `h` | `—` | `deep_docs.py:378` | Верификация модели по эталонному примеру (расчётный эталон, ТТ-2 §29). |
| `model.versions` | `h` | `—` | `deep_calc.py:435` | — |
| `net.status` | `h` | `—` | `deep_sync.py:87` | Пульс сервера: клиент определяет потерю связи и расхождение ревизий. |
| `notif.list` | `h_notif_list` | `—` | `server.py:10256` | — |
| `notif.prefs` | `h_notif_prefs` | `—` | `server.py:10275` | — |
| `notif.read` | `h_notif_read` | `—` | `server.py:10262` | — |
| `notif.tick` | `h_notif_tick` | `admin/edit` | `server.py:10321` | Немедленный цикл планировщика (M14 «Диагностика», приёмочные испытания). |
| `prefs.get` | `h` | `—` | `deep_plan.py:1457` | — |
| `prefs.set` | `h` | `—` | `deep_plan.py:1465` | — |
| `proj.attrs` | `h` | `portfolio/edit` | `deep_plan.py:711` | — |
| `proj.baselines` | `h` | `gantt/view` | `deep_plan.py:849` | — |
| `proj.bulk` | `h` | `—` | `deep_plan.py:788` | — |
| `proj.card` | `h` | `portfolio/view` | `deep_plan.py:692` | — |
| `proj.close` | `h` | `portfolio/edit` | `deep_plan.py:732` | Закрытие проекта: контроль целостности (задачи, документы, акт) и фиксация результата. |
| `proj.links` | `h` | `portfolio/edit` | `deep_plan.py:762` | — |
| `proj.report` | `h` | `portfolio/view` | `deep_plan.py:825` | — |
| `project.baseline` | `h_proj_baseline` | `gantt/edit` | `server.py:2278` | — |
| `project.create` | `h_proj_create` | `portfolio/create` | `server.py:2213` | — |
| `project.delete` | `h_proj_delete` | `portfolio/delete` | `server.py:2288` | Архивирование проекта (BUG-011): зависимые объекты, файлы и история сохраняются. |
| `project.status` | `h_proj_status` | `portfolio/edit` | `server.py:2263` | — |
| `project.unarchive` | `h_proj_unarchive` | `portfolio/delete` | `server.py:2300` | Приводит зависимости к {id, type∈FS/SS/FF/SF, lag∈[-365,365]}; без дублей. |
| `project.update` | `h_proj_update` | `portfolio/edit` | `server.py:2244` | — |
| `protocol.approve` | `h_protocol_approve` | `meetings/approve` | `server.py:8026` | — |
| `protocol.archive` | `h_protocol_archive` | `meetings/approve` | `server.py:8070` | — |
| `protocol.cancel` | `h_protocol_lifecycle` | `—` | `server.py:7857` | — |
| `protocol.card` | `h_protocol_card` | `meetings/view` | `server.py:7841` | — |
| `protocol.newVersion` | `h_protocol_new_version` | `meetings/edit` | `server.py:8036` | Новая редакция утверждённого протокола: история предыдущих редакций сохраняется. |
| `protocol.prepare` | `h_protocol_lifecycle` | `—` | `server.py:7856` | — |
| `protocol.publish` | `h_protocol_publish` | `meetings/approve` | `server.py:8054` | — |
| `protocol.reapprove` | `h_protocol_reapprove` | `—` | `server.py:7866` | — |
| `protocol.review` | `h_protocol_review` | `meetings/view` | `server.py:7933` | Результат согласования: «Согласовано» либо «Замечания» (возврат на доработку). |
| `protocol.route` | `h_protocol_route` | `meetings/edit` | `server.py:7880` | Настройка маршрута согласования (ТЗ §2.9): состав и порядок согласующих. |
| `protocol.route.config` | `h_protocol_route_config` | `admin/edit` | `server.py:7835` | — |
| `protocol.send` | `h_protocol_send` | `meetings/edit` | `server.py:7905` | Направление протокола на согласование: фиксируется дата, маршрут и первый согласующий. |
| `protocol.submitApproval` | `h_protocol_submit_approval` | `—` | `server.py:7849` | — |
| `ptpl.apply` | `h` | `portfolio/create` | `deep_plan.py:628` | Создание проекта по шаблону: этапы, сроки, трудоёмкость, связи FS (TP-M01-12). |
| `ptpl.delete` | `h` | `—` | `deep_plan.py:621` | — |
| `ptpl.fromProject` | `h` | `portfolio/view` | `deep_plan.py:668` | — |
| `ptpl.list` | `h` | `portfolio/view` | `deep_plan.py:597` | — |
| `ptpl.save` | `h` | `portfolio/create` | `deep_plan.py:603` | — |
| `rcal.capacity` | `h` | `resources/view` | `deep_res.py:527` | — |
| `rcal.delete` | `h` | `—` | `deep_res.py:539` | — |
| `rcal.list` | `h` | `resources/view` | `deep_res.py:476` | — |
| `rcal.save` | `h` | `resources/edit` | `deep_res.py:481` | — |
| `reminder.list` | `h_reminder_list` | `—` | `server.py:10301` | — |
| `reminder.remove` | `h_reminder_remove` | `—` | `server.py:10310` | — |
| `reminder.set` | `h_reminder_set` | `—` | `server.py:10286` | — |
| `report.approve` | `h_report_approve` | `reports/approve` | `server.py:6299` | — |
| `report.save` | `h_report_save` | `reports/create` | `server.py:6287` | — |
| `res.card` | `h` | `—` | `deep_res.py:400` | — |
| `res.competence` | `h` | `—` | `deep_res.py:421` | — |
| `res.competenceMatrix` | `h` | `resources/view` | `deep_res.py:741` | — |
| `res.conflicts` | `h` | `resources/view` | `deep_res.py:781` | — |
| `res.deactivate` | `h` | `—` | `deep_res.py:445` | — |
| `res.delete` | `h` | `—` | `deep_res.py:465` | — |
| `res.forecast` | `h` | `resources/view` | `deep_res.py:790` | — |
| `res.list` | `h` | `resources/view` | `deep_res.py:376` | — |
| `res.match` | `h` | `resources/view` | `deep_res.py:755` | Подбор исполнителя: компетенции, доступность, загрузка (AC-M05-12/13). |
| `res.matrix` | `h` | `resources/view` | `deep_res.py:641` | — |
| `res.report` | `h` | `resources/view` | `deep_res.py:800` | — |
| `res.risks` | `h` | `resources/view` | `deep_res.py:813` | Передача ресурсных конфликтов в реестр рисков M08 (AC-M05-24). |
| `res.save` | `h` | `resources/edit` | `deep_res.py:383` | — |
| `res.whatif` | `h` | `resources/view` | `deep_res.py:654` | Сценарий перераспределения загрузки на общей модели «что если». |
| `resource.update` | `h_resource_update` | `resources/edit` | `server.py:6329` | — |
| `risk.accept` | `h` | `risks/approve` | `deep_ctrl.py:955` | Приёмка закрытия риска: мероприятия выполнены, остаточный риск оценён. |
| `risk.archive` | `h` | `risks/approve` | `deep_ctrl.py:1118` | Архивирование риска: запись и история сохраняются (AC-M08-23). |
| `risk.attrs` | `h` | `risks/edit` | `deep_ctrl.py:815` | — |
| `risk.card` | `h` | `risks/view` | `deep_ctrl.py:801` | — |
| `risk.catalog` | `h` | `risks/view` | `deep_ctrl.py:1015` | — |
| `risk.compare` | `h` | `risks/view` | `deep_ctrl.py:1142` | Сравнение исходной, текущей и остаточной оценок (TP-M08-17/18). |
| `risk.create` | `h_risk_create` | `risks/create` | `server.py:2739` | — |
| `risk.delete` | `h_risk_delete` | `risks/delete` | `server.py:2822` | — |
| `risk.duplicates` | `h` | `risks/view` | `deep_ctrl.py:1161` | Поиск вероятных дублей по проекту, категории и нормализованному наименованию. |
| `risk.event.add` | `h_risk_event_add` | `risks/edit` | `server.py:2794` | — |
| `risk.heat` | `h` | `risks/view` | `deep_ctrl.py:860` | Тепловая карта рисков: ячейки P×I, зоны, бюджет риска и динамика. |
| `risk.history` | `h` | `risks/view` | `deep_ctrl.py:1134` | — |
| `risk.integrity` | `h` | `risks/view` | `deep_ctrl.py:1208` | Проверка целостности связей риска (TP-M08-29). |
| `risk.links` | `h` | `risks/edit` | `deep_ctrl.py:978` | — |
| `risk.list` | `h` | `risks/view` | `deep_ctrl.py:1050` | — |
| `risk.matrix` | `h` | `risks/view` | `deep_ctrl.py:837` | — |
| `risk.measure.add` | `h_risk_measure_add` | `risks/edit` | `server.py:2774` | — |
| `risk.measure.toggle` | `h_risk_measure_toggle` | `risks/edit` | `server.py:2783` | — |
| `risk.notify` | `h` | `risks/edit` | `deep_ctrl.py:1194` | Уведомления владельцам рисков с просроченным пересмотром (AC-M08-17). |
| `risk.overdue` | `h` | `risks/view` | `deep_ctrl.py:1177` | — |
| `risk.realize` | `h_risk_realize` | `risks/edit` | `server.py:2803` | — |
| `risk.reopen` | `h` | `risks/edit` | `deep_ctrl.py:1100` | — |
| `risk.report` | `h` | `risks/view` | `deep_ctrl.py:1228` | — |
| `risk.residual` | `h_risk_residual` | `risks/edit` | `server.py:2812` | — |
| `risk.rights` | `h` | `risks/view` | `deep_ctrl.py:947` | — |
| `risk.scales.set` | `h` | `admin/edit` | `deep_ctrl.py:1024` | Настройка шкал и порогов зон риска (AC-M08-06). |
| `risk.status` | `h` | `risks/edit` | `deep_ctrl.py:1071` | Смена статуса риска по допустимым переходам (AC-M08-09). |
| `risk.update` | `h_risk_update` | `risks/edit` | `server.py:2755` | — |
| `rpt.batch` | `h` | `reports/create` | `deep_reports.py:616` | Пакетное формирование: по проектам и/или периодам. |
| `rpt.card` | `h` | `reports/view` | `deep_reports.py:650` | — |
| `rpt.catalog` | `h` | `reports/view` | `deep_reports.py:537` | — |
| `rpt.compare` | `h` | `reports/view` | `deep_reports.py:670` | Сравнение периодов: что изменилось и стало ли лучше (только чтение). |
| `rpt.export` | `h` | `reports/export` | `deep_reports.py:857` | Выгрузка из сохранённого снимка (без пересчёта данных). |
| `rpt.generate` | `h` | `reports/create` | `deep_reports.py:586` | — |
| `rpt.history` | `h` | `reports/view` | `deep_reports.py:795` | — |
| `rpt.lineage` | `h` | `reports/view` | `deep_reports.py:658` | Контроль происхождения: источники, объём и контрольная сумма снимка. |
| `rpt.list` | `h` | `reports/view` | `deep_reports.py:639` | — |
| `rpt.preview` | `h` | `reports/view` | `deep_reports.py:575` | — |
| `rpt.quality` | `h` | `reports/view` | `deep_reports.py:769` | Контроль качества: пустые разделы, недоступные источники, пропуски данных (AC-M13-27). |
| `rpt.review` | `h` | `reports/approve` | `deep_reports.py:823` | — |
| `rpt.send` | `h` | `reports/edit` | `deep_reports.py:801` | — |
| `rpt.toDoc` | `h` | `reports/view` | `deep_reports.py:880` | Интеграция с M09: регистрация утверждённого отчёта как документа. |
| `rpt.wizard` | `h` | `reports/view` | `deep_reports.py:555` | Мастер: проверка состава, источников и прав до формирования. |
| `rsched.delete` | `h` | `—` | `deep_reports.py:1109` | Допустимый состав панели: профиль роли + виджеты из модулей с правом просмотра. |
| `rsched.list` | `h` | `reports/view` | `deep_reports.py:1034` | — |
| `rsched.run` | `h` | `—` | `deep_reports.py:1067` | — |
| `rsched.save` | `h` | `reports/create` | `deep_reports.py:1039` | — |
| `rsched.tick` | `h` | `reports/approve` | `deep_reports.py:1096` | Плановый запуск наступивших заданий (вызывается фоновым обработчиком). |
| `rtpl.delete` | `h` | `—` | `deep_reports.py:1020` | — |
| `rtpl.get` | `h` | `—` | `deep_reports.py:922` | — |
| `rtpl.list` | `h` | `reports/view` | `deep_reports.py:909` | — |
| `rtpl.restore` | `h` | `—` | `deep_reports.py:998` | — |
| `rtpl.save` | `h` | `reports/create` | `deep_reports.py:926` | — |
| `rtpl.versions` | `h` | `—` | `deep_reports.py:993` | — |
| `rule.catalog` | `h_catalog` | `—` | `deep_rules.py:680` | — |
| `rule.delete` | `h_delete` | `—` | `deep_rules.py:773` | — |
| `rule.get` | `h_get` | `—` | `deep_rules.py:701` | — |
| `rule.list` | `h_list` | `—` | `deep_rules.py:684` | Правила: свои и правила доступных проектов; чужие проектные не раскрываются. |
| `rule.log` | `h_log` | `—` | `deep_rules.py:820` | — |
| `rule.save` | `h_save` | `—` | `deep_rules.py:715` | — |
| `rule.stats` | `h_stats` | `—` | `deep_rules.py:837` | — |
| `rule.test` | `h_test` | `—` | `deep_rules.py:789` | Пробный прогон без последствий: условия проверяются, действия не выполняются. |
| `rule.tick` | `h_tick` | `admin/edit` | `deep_rules.py:849` | Ручной запуск календарных триггеров (диагностика; планировщик делает это сам). |
| `rule.toggle` | `h_toggle` | `—` | `deep_rules.py:756` | — |
| `scn.apply` | `h` | `resources/approve` | `deep_res.py:994` | — |
| `scn.approve` | `h` | `resources/approve` | `deep_res.py:975` | — |
| `scn.compare` | `h` | `—` | `deep_res.py:959` | — |
| `scn.list` | `h` | `resources/view` | `deep_res.py:869` | — |
| `scn.save` | `h` | `resources/edit` | `deep_res.py:874` | Применение изменений сценария к копии назначений (dry) либо к БД. |
| `search.catalog` | `h` | `—` | `deep_search.py:362` | Каталог групп поиска и правил: клиент строит фильтры и подсказки по правам. |
| `search.export` | `h` | `—` | `deep_search.py:490` | Выгрузка результата поиска через docgen с аудитом M15 (не более 2000 строк). |
| `search.history` | `h` | `—` | `deep_search.py:470` | — |
| `search.history.add` | `h_history_add` | `—` | `deep_search.py:390` | История запросов — отдельная операция записи: сам поиск остаётся чистым чтением. |
| `search.history.clear` | `h` | `—` | `deep_search.py:474` | — |
| `search.query` | `h` | `—` | `deep_search.py:380` | Поиск по всем доступным группам: результат ограничен и уже отфильтрован по правам. |
| `search.quick` | `h` | `—` | `deep_search.py:398` | Быстрые подсказки для командной строки: не более 8 записей, без истории и аудита. |
| `search.saved` | `h` | `—` | `deep_search.py:405` | — |
| `search.saved.delete` | `h` | `—` | `deep_search.py:457` | — |
| `search.saved.save` | `h` | `tasks/approve` | `deep_search.py:409` | Сохранённый поиск: личный либо общий. Общий виден всем, у кого есть права на группы. |
| `search.stats` | `h` | `—` | `deep_search.py:479` | Счётчики доступных записей по группам: показывает, где искать (без раскрытия чужих данных). |
| `sheet.approve` | `h` | `time/approve` | `deep_labor.py:675` | — |
| `sheet.card` | `h` | `—` | `deep_labor.py:761` | — |
| `sheet.close` | `h` | `time/approve` | `deep_labor.py:712` | Закрытие отчётного периода: изменения возможны только по процедуре корректировки. |
| `sheet.correct` | `h` | `time/approve` | `deep_labor.py:728` | Корректировка закрытого периода: основание, новая запись, повторное согласование. |
| `sheet.create` | `h` | `time/create` | `deep_labor.py:602` | Создание и заполнение табеля за период (неделя или месяц). |
| `sheet.fill` | `h` | `—` | `deep_labor.py:635` | — |
| `sheet.list` | `h` | `time/view` | `deep_labor.py:594` | — |
| `sheet.submit` | `h` | `—` | `deep_labor.py:649` | — |
| `sync.conflicts` | `h` | `—` | `deep_sync.py:218` | — |
| `sync.op` | `h` | `—` | `deep_sync.py:203` | — |
| `sync.pending` | `h` | `—` | `deep_sync.py:211` | Операции, требующие решения пользователя после переподключения. |
| `sync.pull` | `h` | `—` | `deep_sync.py:96` | Догоняющее чтение после переподключения: дельта с курсора либо полный снимок. |
| `sync.push` | `h` | `—` | `deep_sync.py:115` | — |
| `sync.resolve` | `h` | `—` | `deep_sync.py:244` | Разрешение конфликта: принять серверную версию, повторить свою или отбросить. |
| `sync.summary` | `h` | `—` | `deep_sync.py:286` | — |
| `sync.view.get` | `h` | `—` | `deep_sync.py:313` | — |
| `sync.view.save` | `h` | `—` | `deep_sync.py:298` | — |
| `sync.views` | `h` | `—` | `deep_sync.py:322` | — |
| `sys.bench` | `h` | `admin/edit` | `deep_sys.py:193` | Измерение времени отклика типовых операций на текущем объёме данных. |
| `sys.dr` | `h` | `admin/view` | `deep_sys.py:365` | — |
| `sys.dr.record` | `h` | `admin/edit` | `deep_sys.py:348` | — |
| `sys.info` | `h` | `admin/view` | `deep_sys.py:182` | — |
| `sys.install.check` | `h` | `admin/view` | `deep_sys.py:253` | — |
| `sys.migrations` | `h` | `admin/view` | `deep_sys.py:259` | — |
| `sys.module.activate` | `h` | `admin/edit` | `deep_sys.py:316` | Включение/отключение модуля с проверкой совместимости версии и зависимостей. |
| `sys.module.compat` | `h` | `admin/view` | `deep_sys.py:310` | — |
| `sys.offline` | `h` | `admin/view` | `deep_sys.py:248` | — |
| `sys.protocol.delete` | `h` | `—` | `deep_sys.py:442` | — |
| `sys.protocol.export` | `h` | `admin/export` | `deep_sys.py:451` | — |
| `sys.protocol.get` | `h` | `—` | `deep_sys.py:437` | — |
| `sys.protocol.list` | `h` | `admin/view` | `deep_sys.py:424` | — |
| `sys.protocol.save` | `h` | `admin/edit` | `deep_sys.py:379` | — |
| `sys.upgrade.plan` | `h` | `admin/view` | `deep_sys.py:274` | — |
| `task.accept` | `h` | `tasks/approve` | `deep_plan.py:960` | Приёмка результата: все обязательные критерии подтверждены, статус «Принята». |
| `task.actual` | `h` | `tasks/edit` | `deep_plan.py:1024` | — |
| `task.attach` | `h` | `tasks/edit` | `deep_plan.py:1004` | — |
| `task.attrs` | `h` | `tasks/edit` | `deep_plan.py:863` | — |
| `task.bulk` | `h` | `—` | `deep_plan.py:1065` | — |
| `task.card` | `h` | `tasks/view` | `deep_plan.py:857` | — |
| `task.coassignees` | `h` | `tasks/edit` | `deep_plan.py:878` | — |
| `task.comment` | `h_task_comment` | `tasks/edit` | `server.py:2513` | — |
| `task.create` | `h_task_create` | `tasks/create` | `server.py:2449` | — |
| `task.criteria` | `h` | `tasks/edit` | `deep_plan.py:901` | — |
| `task.criterion.check` | `h` | `tasks/approve` | `deep_plan.py:934` | — |
| `task.delete` | `h_task_delete` | `tasks/delete` | `server.py:2522` | — |
| `task.history` | `h` | `tasks/view` | `deep_plan.py:1113` | — |
| `task.progress` | `h_task_progress` | `tasks/edit` | `server.py:2503` | — |
| `task.progress.calc` | `h` | `tasks/edit` | `deep_plan.py:1042` | — |
| `task.reopen` | `h` | `tasks/approve` | `deep_plan.py:980` | — |
| `task.status` | `h_task_status` | `tasks/edit` | `server.py:2480` | — |
| `task.update` | `h_task_update` | `tasks/edit` | `server.py:2466` | — |
| `template.archive` | `h_template_archive` | `admin/edit` | `server.py:8571` | — |
| `template.copy` | `h_template_copy` | `admin/edit` | `server.py:8499` | Копирование шаблона (MTG-10): новая запись версии 1. |
| `template.create` | `h_template_create` | `admin/edit` | `server.py:8478` | Создание шаблона администратором (§2.8.1). |
| `template.default` | `h_template_default` | `admin/edit` | `server.py:8556` | Признак «шаблон по умолчанию» — единственный в библиотеке. |
| `template.get` | `h_template_get` | `meetings/view` | `server.py:8452` | Следующий свободный код шаблона (базовые шаблоны занимают ШАБ-001…ШАБ-006). |
| `template.list` | `h_template_list` | `meetings/view` | `server.py:8438` | — |
| `template.preview` | `h_template_preview` | `meetings/view` | `server.py:8623` | Предпросмотр шаблона: на данных совещания либо на демонстрационном наборе. |
| `template.restore` | `h_template_restore` | `admin/edit` | `server.py:8589` | — |
| `template.rollback` | `h_template_rollback` | `admin/edit` | `server.py:8600` | Восстановление предыдущей версии шаблона (MTG-10). |
| `template.update` | `h_template_update` | `admin/edit` | `server.py:8516` | Изменение шаблона: версия +1, предыдущая сохраняется в истории. |
| `time.activities` | `h` | `time/view` | `deep_labor.py:233` | — |
| `time.bulkApprove` | `h` | `time/approve` | `deep_labor.py:459` | — |
| `time.create` | `h_time_create` | `time/create` | `server.py:2650` | — |
| `time.delete` | `h_time_delete` | `time/edit` | `server.py:2730` | — |
| `time.export` | `h` | `time/view` | `deep_labor.py:553` | — |
| `time.history` | `h` | `time/view` | `deep_labor.py:487` | — |
| `time.import` | `h` | `time/create` | `deep_labor.py:497` | Импорт XLSX/CSV (табличный текст) с протоколом ошибочных строк. |
| `time.integrity` | `h` | `time/view` | `deep_labor.py:569` | Целостность связей трудозатрат с M01/M02/M05 (TP-M06-34). |
| `time.interval` | `h` | `time/edit` | `deep_labor.py:276` | Интервальный ввод проектной записи с проверкой пересечений. |
| `time.nonproject` | `h` | `time/create` | `deep_labor.py:240` | Ввод трудозатрат без проекта: непроектная активность (правка №5 ТЗ). |
| `time.overrun` | `h` | `time/view` | `deep_labor.py:427` | Контроль превышения: норма дня/недели, перерасход по задачам и проектам. |
| `time.planfact` | `h` | `time/view` | `deep_labor.py:402` | — |
| `time.sendWeek` | `h_time_send_week` | `time/edit` | `server.py:2711` | — |
| `time.status` | `h_time_status` | `time/approve` | `server.py:2691` | — |
| `time.timer` | `h` | `—` | `deep_labor.py:298` | Таймер: состояние хранится сервером и переживает перезапуск браузера. |
| `time.update` | `h_time_update` | `time/edit` | `server.py:2667` | — |
| `time.views` | `h` | `time/view` | `deep_labor.py:351` | Полные представления трудозатрат: день, неделя, месяц, табель, проекты, активности, план/факт. |
| `vote.cancel` | `h_cancel` | `—` | `deep_vote.py:352` | Отменить открытое голосование (ошибочно открытое): голоса не учитываются. |
| `vote.cast` | `h_cast` | `—` | `deep_vote.py:288` | Голос участника по пункту: до закрытия меняет выбор, после — отклоняется. |
| `vote.catalog` | `h_catalog` | `—` | `deep_vote.py:205` | Каталог режимов голосования: выборы, кворум, большинство, пределы. |
| `vote.close` | `h_close` | `—` | `deep_vote.py:319` | Закрыть голосование и подсчитать решения: кворум, доли, принятые пункты. |
| `vote.list` | `h_list` | `—` | `deep_vote.py:216` | Голосования совещания: видны участникам; анонимность скрывает имена голосовавших. |
| `vote.open` | `h_open` | `—` | `deep_vote.py:230` | Открыть голосование по пунктам совещания (решения протокола или свои формулировки). |
| `vote.result` | `h_result` | `—` | `deep_vote.py:375` | Итоги голосования: кворум, доли и принятые решения (доступно участникам). |
