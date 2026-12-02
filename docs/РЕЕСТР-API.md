# Реестр API СУП-ИП 1.29.0

Источник: декораторы `@reg` в `sup-ip/server.py`.
Транспорт: `POST /api/rpc` с телом `{"action": ..., "payload": ...}`.
Чтения: `GET /api/state`, `GET /api/state/delta`, `GET /api/health`.

| Операция | Обработчик | Краткое назначение |
|---|---|---|
| `project.create` | `h_proj_create` | — |
| `project.update` | `h_proj_update` | — |
| `project.status` | `h_proj_status` | — |
| `project.baseline` | `h_proj_baseline` | — |
| `project.delete` | `h_proj_delete` | Архивирование проекта (BUG-011): зависимые объекты, файлы и история сохраняются.""" |
| `project.unarchive` | `h_proj_unarchive` | — |
| `task.create` | `h_task_create` | — |
| `task.update` | `h_task_update` | — |
| `task.status` | `h_task_status` | — |
| `task.progress` | `h_task_progress` | — |
| `task.comment` | `h_task_comment` | — |
| `task.delete` | `h_task_delete` | — |
| `kanban.move` | `h_kanban_move` | — |
| `gantt.impact` | `h_gantt_impact` | — |
| `gantt.critical` | `h_gantt_critical` | — |
| `gantt.shift` | `h_gantt_shift` | — |
| `time.create` | `h_time_create` | — |
| `time.update` | `h_time_update` | — |
| `time.status` | `h_time_status` | — |
| `time.sendWeek` | `h_time_send_week` | — |
| `time.delete` | `h_time_delete` | — |
| `risk.create` | `h_risk_create` | — |
| `risk.update` | `h_risk_update` | — |
| `risk.measure.add` | `h_risk_measure_add` | — |
| `risk.measure.toggle` | `h_risk_measure_toggle` | — |
| `risk.event.add` | `h_risk_event_add` | — |
| `risk.realize` | `h_risk_realize` | — |
| `risk.residual` | `h_risk_residual` | — |
| `risk.delete` | `h_risk_delete` | — |
| `doc.create` | `h_doc_create` | — |
| `doc.version` | `h_doc_version` | — |
| `doc.status` | `h_doc_status` | — |
| `doc.delete` | `h_doc_delete` | — |
| `calc.run` | `h_calc_run` | — |
| `calc.verify` | `h_calc_verify` | — |
| `calc.rerun` | `h_calc_rerun` | — |
| `calc.delete` | `h_calc_delete` | — |
| `meeting.create` | `h_meeting_create` | — |
| `meeting.update` | `h_meeting_update` | — |
| `meeting.conduct` | `h_meeting_conduct` | — |
| `meeting.approve` | `h_meeting_approve` | Утверждение протокола (совместимость с M16 §2.8): единый контур §2.9 с версией и историей.""" |
| `meeting.rights.get` | `h_meeting_rights_get` | Экран «Права участия» (ТТ-2 §2.14): матрица роли×права применительно к конкретному совещанию.""" |
| `meeting.rights.set` | `h_meeting_rights_set` | Назначение роли участия на совещании независимо от должностной роли (§2.14). role=\"\" — снять назначение.""" |
| `meeting.rights.override` | `h_meeting_rights_override` | Точечное наложение права M16 конкретному участнику совещания (независимо от роли, §2.14).""" |
| `meeting.rights.clear` | `h_meeting_rights_clear` | Сброс персональных настроек участника: возврат к роли по должности и матрице 12×8.""" |
| `meeting.agenda.add` | `h_meeting_agenda` | Вопрос повестки со всеми полями §2.6 (наименование, содержание, докладчик, ответственный |
| `meeting.agenda.update` | `h_meeting_agenda_update` | Изменение вопроса повестки (§2.6): содержание, ответственные, связи, продолжительность.""" |
| `meeting.agenda.move` | `h_meeting_agenda_move` | Изменение порядка вопросов (§2.6): позиция или направление; порядок сохраняется в истории.""" |
| `meeting.agenda.remove` | `h_meeting_agenda_remove` | Удаление вопроса из повестки: вопрос с решениями снимается с рассмотрения, а не удаляется.""" |
| `meeting.agenda.status` | `h_meeting_agenda_status` | Статус рассмотрения вопроса (§2.6, MTG-06 9.3): шесть статусов с правилами переходов.""" |
| `meeting.agenda.materials.add` | `h_meeting_agenda_mat_add` | Материалы вопроса (§2.6, MTG-07): документ M09 с фиксацией версии либо ссылка ЛВС.""" |
| `meeting.agenda.materials.remove` | `h_meeting_agenda_mat_del` | — |
| `meeting.agenda.carryOver` | `h_meeting_agenda_carry` | Перенос нерассмотренных вопросов на следующее совещание (§2.6).""" |
| `meeting.agenda.list` | `h_meeting_agenda_list` | Повестка с итогами: плановое время, состав статусов, нерассмотренные вопросы.""" |
| `meeting.participants.list` | `h_meeting_parts_list` | Состав участников с приглашениями, подтверждением и фактическим участием (MTG-05 8.1).""" |
| `meeting.participants.add` | `h_meeting_parts_add` | Добавление участников из единого справочника сотрудников (§2.7, MTG-05 8.4).""" |
| `meeting.participants.update` | `h_meeting_parts_update` | Изменение роли на совещании, обязательности и комментария (MTG-05 8.1, 8.4).""" |
| `meeting.participants.remove` | `h_meeting_parts_remove` | Исключение из состава: председателя и секретаря исключить нельзя, отмеченное участие сохраняется.""" |
| `meeting.participants.invite` | `h_meeting_parts_invite` | Направление приглашений (MTG-05 8.2, 8.4): статус «Направлено» и уведомление сотруднику.""" |
| `meeting.participants.respond` | `h_meeting_parts_respond` | Подтверждение участия: отвечает сам участник, секретарь может отметить за него (MTG-05 8.2).""" |
| `meeting.participants.attendance` | `h_meeting_parts_attendance` | Отметка фактического участия (MTG-05 8.3): только по факту, не по открытию карточки.""" |
| `meeting.participants.bulk` | `h_meeting_parts_bulk` | Массовое изменение статуса приглашения или участия — с обязательным подтверждением (MTG-05 8.4).""" |
| `meeting.participants.actual` | `h_meeting_parts_actual` | Регистрация фактического состава участников после проведения совещания (§2.7).""" |
| `admin.user.profile` | `h_user_profile` | Единый справочник сотрудников (§2.7, M05 §3.5): ФИО, должность, подразделение.""" |
| `meeting.decision.add` | `h_meeting_decision` | Регистрация решения совещания (MTG-11 §14.1): самостоятельный номер, тип, статус, срок.""" |
| `meeting.decision.toTask` | `h_meeting_decision_task` | Преобразование решения в поручение. Повторное создание — только с явным подтверждением (ТЗ §2.10).""" |
| `meeting.decision.update` | `h_meeting_decision_update` | Правка решения не создаёт поручение повторно (ТЗ §2.10): связи сохраняются.""" |
| `meeting.delete` | `h_meeting_delete` | — |
| `meeting.materials.add` | `h_meeting_material_add` | Предварительные материалы совещания (§2.5): документ M09 либо ссылка (ЛВС/внешний ресурс).""" |
| `meeting.materials.remove` | `h_meeting_material_remove` | — |
| `meeting.projects.set` | `h_meeting_projects_set` | Регистрация связанных проектов совещания (§2.5).""" |
| `meeting.reschedule` | `h_meeting_reschedule` | Перенос совещания с основанием, историей и пересчётом напоминаний (§2.5, M12 §8.2).""" |
| `meeting.cancel` | `h_meeting_cancel` | Отмена совещания с основанием: статус, снятие напоминаний, оповещение (§2.5).""" |
| `meeting.restore` | `h_meeting_restore` | Возобновление отменённого совещания (§2.5: изменение параметров и возврат в расписание).""" |
| `meeting.series.update` | `h_meeting_series_update` | Изменение расписания регулярного совещания (головная карточка серии).""" |
| `meeting.series.generate` | `h_meeting_series_generate` | Создание очередных совещаний серии отдельными карточками (§2.5).""" |
| `meeting.series.skip` | `h_meeting_series_skip` | Пропуск даты серии: существующая карточка отменяется, будущая дата не создаётся (§2.5).""" |
| `meeting.series.list` | `h_meeting_series_list` | Состав серии: каждое проведённое мероприятие — самостоятельная карточка и протокол.""" |
| `directive.list` | `h_directive_list` | Реестр поручений MTG-13 (§16.2–16.3): представления-фильтры и отбор по совещанию, проекту, |
| `directive.update` | `h_directive_update` | Карточка поручения: соисполнители, критерии, комментарий, результат, дата фактического исполнения.""" |
| `directive.extend` | `h_directive_extend` | Продление срока: фиксируется в истории с инициатором и основанием (ТЗ §19.6).""" |
| `directive.accept` | `h_directive_accept` | Приёмка результата руководителем (§2.11 / §17.4): принятие результата и закрытие поручения. |
| `directive.attach` | `h_directive_attach` | Документы, подтверждающие выполнение поручения (связь с M09, без копирования данных).""" |
| `directive.detach` | `h_directive_detach` | — |
| `directive.card` | `h_directive_card` | Карточка поручения MTG-14 (§17.1–17.2): шесть вкладок и полный состав реквизитов.""" |
| `directive.take` | `h_directive_take` | §17.3: исполнителя принимает поручение — состояние «Принято исполнителем» (§16.4).""" |
| `directive.plan` | `h_directive_plan` | §17.3: план выполнения поручения — перечень шагов со сроками и отметкой выполнения.""" |
| `directive.worklog` | `h_directive_worklog` | §17.3: сообщение о ходе работ с необязательным процентом выполнения.""" |
| `directive.comment` | `h_directive_comment` | §17.3: комментарий к поручению (обсуждение исполнения).""" |
| `directive.result` | `h_directive_result` | §17.3: приложение результата исполнения (без направления на проверку).""" |
| `directive.submit` | `h_directive_submit` | §17.4: направление на проверку. Обязательны результат, дата исполнения, комментарий |
| `directive.reschedule.request` | `h_directive_resched_req` | §17.3: запрос переноса срока. Срок не меняется до разрешения руководителя.""" |
| `directive.reschedule.decide` | `h_directive_resched_decide` | §17.3: разрешение переноса срока руководителем. Первоначальный срок сохраняется в истории.""" |
| `directive.obstacle` | `h_directive_obstacle` | §17.3: сообщение о препятствии исполнению (и снятие препятствия).""" |
| `directive.review` | `h_directive_review` | §17.4: проверка результата проверяющим — Принято / На доработку / Отклонено.""" |
| `directive.close` | `h_directive_close` | §17.4: закрытие поручения проверяющим после принятия результата.""" |
| `directive.pause` | `h_directive_pause` | §16.4: приостановка поручения с основанием (состояние «Приостановлено»).""" |
| `directive.resume` | `h_directive_resume` | §16.4: возобновление приостановленного поручения.""" |
| `directive.cancel` | `h_directive_cancel` | §16.4: отмена поручения постановщиком, председателем или руководителем.""" |
| `directive.control` | `h_directive_control` | Контроль исполнения поручений MTG-15 (§18.1–18.5): представления, контрольная таблица, |
| `directive.controlConfig` | `h_directive_control_config` | Настройка контроля: пороги, состав проверок и состав получателей уведомлений (ТЗ §2.11.1).""" |
| `directive.controlNotify` | `h_directive_control_notify` | Внеочередной проход контроля сроков с рассылкой (руководитель, председатель).""" |
| `directive.escalation.get` | `h_directive_escalation_get` | Цепочка эскалации поручения (§18.5): уровни, получатели, текущий уровень и история.""" |
| `directive.escalate` | `h_directive_escalate` | Ручная эскалация руководителем (§18.5): подъём на следующий включённый уровень.""" |
| `directive.report` | `h_directive_report` | Отчёт по поручениям (ТЗ §2.11.2). save=true — снимок в реестре отчётов M13.""" |
| `directive.reportKinds` | `h_directive_report_kinds` | — |
| `report.save` | `h_report_save` | — |
| `report.approve` | `h_report_approve` | — |
| `calendar.create` | `h_cal_create` | — |
| `calendar.delete` | `h_cal_delete` | — |
| `resource.update` | `h_resource_update` | — |
| `admin.role.list` | `h_role_list` | — |
| `admin.role.create` | `h_role_create` | — |
| `admin.role.update` | `h_role_update` | — |
| `admin.role.delete` | `h_role_delete` | — |
| `admin.user.create` | `h_user_create` | — |
| `admin.user.role` | `h_user_role` | — |
| `admin.user.block` | `h_user_block` | — |
| `admin.user.password` | `h_user_password` | — |
| `auth.password` | `h_auth_password` | — |
| `admin.perm` | `h_admin_perm` | — |
| `admin.meetperm` | `h_admin_meetperm` | Матрица прав M16 (§2.14): 12 прав × 8 ролей, настраивается независимо от должностной роли.""" |
| `admin.meetperm.get` | `h_admin_meetperm_get` | — |
| `admin.dict.add` | `h_dict_add` | — |
| `admin.dict.remove` | `h_dict_remove` | — |
| `admin.sys` | `h_admin_sys` | — |
| `admin.settings.history` | `h_admin_settings_history` | — |
| `admin.sessions` | `h_admin_sessions` | — |
| `admin.session.revoke` | `h_admin_session_revoke` | — |
| `admin.org` | `h_admin_org` | — |
| `admin.org.save` | `h_admin_org_save` | — |
| `admin.modules` | `h_admin_modules` | — |
| `admin.module.set` | `h_admin_module_set` | — |
| `admin.services` | `h_admin_services` | — |
| `admin.assignment.history` | `h_admin_assignment_history` | Файловые журналы для M14: список, последние стро |
| `admin.logs` | `h_admin_logs` | Файловые журналы для M14: список, последние строки, каталог и уровень (ТЗ §15).""" |
| `audit.catalog` | `h_audit_catalog` | Каталог событий M15: категории, уровни, модули и типовые события с фактическими счётчиками.""" |
| `audit.search` | `h_audit_search` | — |
| `audit.chain` | `h_audit_chain` | — |
| `audit.integrity` | `h_audit_integrity` | — |
| `audit.archive` | `h_audit_archive` | — |
| `audit.archives` | `h_audit_archives` | — |
| `admin.diag` | `h_admin_diag` | — |
| `admin.reset` | `h_admin_reset` | — |
| `builder.set` | `h_builder_set` | — |
| `builder.preset` | `h_builder_preset` | — |
| `client.log` | `h_client_log` | — |
| `meeting.protocol` | `h_meeting_protocol` | Формирование протокола: DOCX + PDF регистрируются в M09 как версии документа (ТЗ §2.8, §2.12).""" |
| `protocol.route.config` | `h_protocol_route_config` | — |
| `protocol.card` | `h_protocol_card` | — |
| `protocol.submitApproval` | `h_protocol_submit_approval` | — |
| `protocol.prepare` | `h_protocol_lifecycle` | — |
| `protocol.cancel` | `h_protocol_lifecycle` | — |
| `protocol.reapprove` | `h_protocol_reapprove` | — |
| `protocol.route` | `h_protocol_route` | Настройка маршрута согласования (ТЗ §2.9): состав и порядок согласующих.""" |
| `protocol.send` | `h_protocol_send` | Направление протокола на согласование: фиксируется дата, маршрут и первый согласующий.""" |
| `protocol.review` | `h_protocol_review` | Результат согласования: «Согласовано» либо «Замечания» (возврат на доработку).""" |
| `protocol.approve` | `h_protocol_approve` | — |
| `protocol.newVersion` | `h_protocol_new_version` | Новая редакция утверждённого протокола: история предыдущих редакций сохраняется.""" |
| `protocol.publish` | `h_protocol_publish` | — |
| `protocol.archive` | `h_protocol_archive` | — |
| `template.list` | `h_template_list` | — |
| `template.get` | `h_template_get` | Следующий свободный код шаблона (базовые шаблоны занимают ШАБ-001…ШАБ-006).""" |
| `template.create` | `h_template_create` | Создание шаблона администратором (§2.8.1).""" |
| `template.copy` | `h_template_copy` | Копирование шаблона (MTG-10): новая запись версии 1.""" |
| `template.update` | `h_template_update` | Изменение шаблона: версия +1, предыдущая сохраняется в истории. |
| `template.default` | `h_template_default` | Признак «шаблон по умолчанию» — единственный в библиотеке.""" |
| `template.archive` | `h_template_archive` | — |
| `template.restore` | `h_template_restore` | — |
| `template.rollback` | `h_template_rollback` | Восстановление предыдущей версии шаблона (MTG-10).""" |
| `template.preview` | `h_template_preview` | Предпросмотр шаблона: на данных совещания либо на демонстрационном наборе.""" |
| `meeting.requisites` | `h_meeting_requisites` | Реквизиты протокола: организация/подразделение, место, формат, организатор, номер, дата, шаблон.""" |
| `meeting.protocol.draft.get` | `h_protocol_draft_get` | Черновик протокола: автозаполнение по шаблону + сохранённые правки (§2.8.3).""" |
| `meeting.protocol.draft.save` | `h_protocol_draft_save` | Сохранение черновика: ручная правка заголовков и текста разделов, автозаполнение вкл/выкл.""" |
| `meeting.protocol.section.add` | `h_protocol_section_add` | Добавление раздела протокола вручную (§2.8.3).""" |
| `meeting.protocol.section.remove` | `h_protocol_section_remove` | Удаление раздела протокола: обязательные разделы §2.8.2 удалить нельзя.""" |
| `meeting.protocol.attach` | `h_protocol_attach` | Приложение к протоколу (§2.8.2 п.8): документ M09 с фиксацией версии либо ссылка.""" |
| `meeting.protocol.detach` | `h_protocol_detach` | — |
| `meeting.protocol.preview` | `h_protocol_preview` | Предпросмотр протокола без регистрации файла (§2.8.3, MTG-09).""" |
| `meeting.agenda.discussion` | `h_agenda_discussion` | Рассмотрение вопроса (§2.8.2 п.4): обсуждение, замечания и предложения, выявленные проблемы.""" |
| `meeting.materials.list` | `h_meeting_material_list` | Таблица материалов MTG-07 §10.1 с фильтрами по типу, статусу, источнику и вопросу.""" |
| `meeting.materials.update` | `h_meeting_material_update` | Изменение реквизитов материала §10.1: название, тип, автор, статус, примечание, вопрос.""" |
| `meeting.materials.link` | `h_meeting_material_link` | Связывание материала с вопросом повестки (§10.3). Пустой itemId — снятие связи.""" |
| `meeting.materials.check` | `h_meeting_material_check` | Проверка актуальности версий (§10.3): обновление исходного документа не меняет комплект незаметно.""" |
| `meeting.materials.refresh` | `h_meeting_material_refresh` | Явное обновление зафиксированной версии документа M09 (§10.3) — комплект меняется осознанно.""" |
| `meeting.run.state` | `h_meeting_run_state` | Рабочая форма проведения MTG-08: вопросы, рассмотрение, материалы, решения и поручения.""" |
| `meeting.run.start` | `h_meeting_run_start` | «Начать» (§11.4): фиксируется время начала, первый вопрос переводится в рассмотрение.""" |
| `meeting.run.goto` | `h_meeting_run_goto` | «Следующий вопрос» / «Предыдущий вопрос» (§11.4) либо выбор вопроса в списке слева.""" |
| `meeting.run.draft` | `h_meeting_run_draft` | Автосохранение черновика рассмотрения по вопросу (§11.3): текст не теряется при обрыве связи.""" |
| `meeting.run.commit` | `h_meeting_run_commit` | Фиксация рассмотрения: черновик переносится в поля вопроса с записью в историю.""" |
| `meeting.run.item.done` | `h_meeting_run_item_done` | «Отметить рассмотренным» (§11.4): статус, время завершения, фактический результат.""" |
| `meeting.run.finish` | `h_meeting_run_finish` | «Завершить» (§11.4): нерассмотренные вопросы требуют подтверждения, статус «Проведено».""" |
| `meeting.decisions.list` | `h_meeting_decisions_list` | Реестр решений MTG-11: все решения совещаний с фильтрами и сводкой.""" |
| `meeting.decisions.get` | `h_meeting_decisions_get` | Карточка решения MTG-12: основные сведения, поручения, связи, документы, история.""" |
| `meeting.decisions.update` | `h_meeting_decisions_update` | Правка карточки решения. Существенные условия принятого решения переводят его в «Изменено».""" |
| `meeting.decisions.status` | `h_meeting_decisions_status` | Статус решения (MTG-11 §14.4). «Исполнено» — только при выполненных обязательных действиях.""" |
| `meeting.decisions.check` | `h_meeting_decisions_check` | Проверка готовности решения к статусу «Исполнено» (обязательные действия и результат).""" |
| `meeting.decisions.comment` | `h_meeting_decisions_comment` | Комментарий к решению (MTG-12).""" |
| `meeting.decisions.link` | `h_meeting_decisions_link` | Связанные объекты решения (MTG-12): проекты, задачи, риски.""" |
| `meeting.decisions.unlink` | `h_meeting_decisions_unlink` | — |
| `meeting.decisions.attach` | `h_meeting_decisions_attach` | Документы решения (MTG-12): документ M09 с фиксацией версии либо ссылка ЛВС.""" |
| `meeting.decisions.detach` | `h_meeting_decisions_detach` | — |
| `notif.list` | `h_notif_list` | — |
| `notif.read` | `h_notif_read` | — |
| `notif.prefs` | `h_notif_prefs` | — |
| `reminder.set` | `h_reminder_set` | — |
| `reminder.list` | `h_reminder_list` | — |
| `reminder.remove` | `h_reminder_remove` | — |
| `notif.tick` | `h_notif_tick` | Немедленный цикл планировщика (M14 «Диагностика», приёмочные испытания).""" |
