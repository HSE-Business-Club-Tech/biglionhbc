(function () {
  'use strict';
  const D = window.CLUB_DATA || {};
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const DEFAULT_KINDS = [
    ['open', 'Открытый ивент'], ['closed', 'Закрытый ивент'], ['partner_event', 'Партнёрский ивент'],
    ['masterclass', 'Мастер-класс'], ['leads', 'Планёрка лидов'], ['team', 'Общекомандная планёрка'],
    ['admin', 'Встреча с администрацией'], ['interview', 'Собеседование'],
    ['partner_call', 'Партнёрский звонок'], ['trip', 'Поездка'], ['one_on_one', '1-1'],
  ];
  const FOLLOWUP_STATES = { draft: 'Черновик', ready: 'Готов к доставке', partial: 'Доставлен частично', delivered: 'Доставлен', error: 'Ошибка доставки', missing: 'Не заполнен' };
  const monthFormat = new Intl.DateTimeFormat('ru-RU', { month: 'long', year: 'numeric' });
  const dayFormat = new Intl.DateTimeFormat('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' });
  const archiveDateFormat = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  const timeFormat = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' });
  let kindLabels = Object.fromEntries(DEFAULT_KINDS);
  let meetings = Array.isArray(D.meetings) ? D.meetings.slice() : [];
  let people = [];
  let deliveryChats = [];
  let defaultDeliveryChatIds = [];
  let selectedId = null;
  let followupVersion = 0;
  let loaded = false;
  let loading = false;
  let saving = false;
  const today = new Date();
  let calendarMonth = new Date(today.getFullYear(), today.getMonth(), 1);

  function feedback(id, message, kind = '') {
    const element = $(id);
    element.className = 'form-feedback' + (kind ? ' ' + kind : '');
    element.textContent = message || '';
  }

  async function request(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || `Ошибка запроса: ${response.status}`);
      error.status = response.status;
      error.current = payload.current;
      throw error;
    }
    return payload;
  }

  const meetingById = id => meetings.find(item => item.uid === id);
  const activeMeetings = () => meetings.filter(item => item.start && item.status !== 'cancelled');
  const isoDay = value => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}/.test(value) ? value.slice(0, 10) : '';
  const localDay = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  const parseDate = value => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  };
  const inputDate = value => {
    const date = parseDate(value);
    if (!date) return '';
    return `${localDay(date)}T${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
  };
  const safeUrl = value => {
    try {
      const url = new URL(value, window.location.origin);
      return ['https:', 'http:'].includes(url.protocol) ? url.href : '';
    } catch (_) { return ''; }
  };

  function followupOf(meeting) {
    if (!meeting) return null;
    if (Object.prototype.hasOwnProperty.call(meeting, 'followup')) return meeting.followup;
    return (D.followups || []).filter(item => item.meeting_id === meeting.uid)
      .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))[0] || null;
  }

  function stepName(task) {
    const event = (D.events || []).find(item => item.id === task.event_id);
    let title = task.title || '';
    if (event && title.startsWith(event.title + ': ')) title = title.slice(event.title.length + 2);
    return title.charAt(0).toUpperCase() + title.slice(1);
  }

  function meetingButton(meeting, agenda = false) {
    const kind = kindLabels[meeting.kind] ? meeting.kind : 'team';
    const date = parseDate(meeting.start);
    if (agenda) {
      return `<button type="button" class="calendar-agenda-item kind-${esc(kind)}" data-meeting-id="${esc(meeting.uid)}"><span><strong>${esc(meeting.title)}</strong><small>${esc(kindLabels[kind])}${meeting.participants?.length ? ' · ' + esc(meeting.participants.join(', ')) : ''}</small></span><time>${date ? esc(timeFormat.format(date)) : ''}</time></button>`;
    }
    if (!meeting.uid) return `<span class="cal-meeting"><small>${date ? esc(timeFormat.format(date)) : ''}</small>${esc(meeting.title)}</span>`;
    return `<button type="button" class="cal-meeting kind-${esc(kind)}" data-meeting-id="${esc(meeting.uid)}" title="${esc(kindLabels[kind])}"><small>${date ? esc(timeFormat.format(date)) : ''} · ${esc(kindLabels[kind])}</small>${esc(meeting.title)}</button>`;
  }

  function renderAgenda(monthKey) {
    const items = [];
    (D.events || []).filter(event => event.date?.startsWith(monthKey)).forEach(event => items.push({ date: event.date, sort: event.date, html: `<div class="calendar-agenda-item strategic"><span><strong>${esc(event.title)}</strong><small>Стратегическое мероприятие · только просмотр</small></span></div>` }));
    activeMeetings().filter(meeting => isoDay(meeting.start).startsWith(monthKey)).forEach(meeting => items.push({ date: isoDay(meeting.start), sort: meeting.start, html: meetingButton(meeting, true) }));
    items.sort((a, b) => a.sort.localeCompare(b.sort));
    const groups = new Map();
    items.forEach(item => { if (!groups.has(item.date)) groups.set(item.date, []); groups.get(item.date).push(item.html); });
    if (!groups.size) {
      $('calendarAgenda').innerHTML = '<div class="empty">В этом месяце событий нет. Добавьте первую встречу.</div>';
      return;
    }
    $('calendarAgenda').innerHTML = [...groups.entries()].map(([date, entries]) => {
      const parsed = parseDate(date + 'T12:00:00');
      return `<section class="calendar-agenda-day"><time class="calendar-agenda-date" datetime="${esc(date)}">${parsed ? esc(dayFormat.format(parsed)) : esc(date)}</time>${entries.join('')}</section>`;
    }).join('');
  }

  function renderCalendar() {
    const year = calendarMonth.getFullYear(), month = calendarMonth.getMonth();
    const monthKey = `${year}-${String(month + 1).padStart(2, '0')}`;
    $('calTitle').textContent = monthFormat.format(calendarMonth).replace(' г.', '');
    const vague = (D.events || []).filter(event => !event.date && event.month === monthKey);
    $('calNote').textContent = vague.length ? 'Без точной даты: ' + vague.map(event => event.title).join(', ') : '';
    const first = (new Date(year, month, 1).getDay() + 6) % 7;
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    const cells = Math.ceil((first + daysInMonth) / 7) * 7;
    const todayKey = localDay(new Date());
    let html = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map(day => `<div class="dh">${day}</div>`).join('');
    for (let index = 0; index < cells; index += 1) {
      const date = new Date(year, month, index - first + 1);
      const day = localDay(date);
      const events = (D.events || []).filter(event => event.date === day);
      const dayMeetings = activeMeetings().filter(meeting => isoDay(meeting.start) === day).sort((a, b) => a.start.localeCompare(b.start));
      const preparation = (D.tasks || []).filter(task => task.event_id && task.due === day && (D.events || []).some(event => event.id === task.event_id && event.date));
      html += `<div class="dc ${date.getMonth() !== month ? 'out' : ''} ${day === todayKey ? 'today' : ''}"><span class="n num">${date.getDate()}</span>${events.map(event => `<span class="e" title="Стратегическое мероприятие · только просмотр">${esc(event.title)}</span>`).join('')}${dayMeetings.map(meeting => meetingButton(meeting)).join('')}${preparation.slice(0, 2).map(task => `<span class="p" title="${esc(task.title)}">${esc(stepName(task))}</span>`).join('')}${preparation.length > 2 ? `<span class="p">ещё ${preparation.length - 2}</span>` : ''}</div>`;
    }
    $('cal').innerHTML = html;
    renderAgenda(monthKey);
    window.OverviewSummary?.render(D);
  }

  function archiveCard(meeting) {
    const followup = followupOf(meeting);
    const date = parseDate(meeting.start);
    const kind = kindLabels[meeting.kind] ? meeting.kind : 'team';
    const participants = (meeting.participants || []).join(', ') || 'Участники не указаны';
    const state = followup ? (FOLLOWUP_STATES[followup.state] || followup.state) : 'Фоллоу-ап не заполнен';
    return `<button type="button" class="calendar-archive-row kind-${esc(kind)}" data-meeting-id="${esc(meeting.uid)}"><span class="calendar-archive-top"><span class="calendar-archive-title">${esc(meeting.title)}</span><time class="calendar-archive-date" datetime="${esc(meeting.start)}">${date ? esc(archiveDateFormat.format(date)) : esc(meeting.start)}</time></span><span class="calendar-archive-meta">${esc(participants)}</span>${followup?.summary ? `<span class="calendar-archive-summary">${esc(followup.summary)}</span>` : ''}<span class="calendar-archive-followup ${followup && followup.state !== 'draft' ? 'ready' : ''}">${esc(state)}</span></button>`;
  }

  function renderArchive(kind, target, countTarget) {
    const now = new Date();
    const items = activeMeetings().filter(meeting => {
      const end = parseDate(meeting.end || meeting.start);
      return meeting.kind === kind && end && end < now;
    }).sort((a, b) => String(b.start).localeCompare(String(a.start)));
    $(countTarget).textContent = String(items.length);
    $(target).innerHTML = items.length ? items.map(archiveCard).join('') : '<div class="empty">Прошедших встреч пока нет. Они появятся здесь автоматически после даты проведения.</div>';
    return items.length;
  }

  function renderArchives() {
    const leads = renderArchive('leads', 'leadsArchive', 'leadsArchiveCount');
    const admin = renderArchive('admin', 'adminArchive', 'adminArchiveCount');
    $('calendarArchiveHint').textContent = `${leads + admin} в двух архивах`;
  }

  function render() {
    D.meetings = meetings;
    renderCalendar();
    renderArchives();
  }

  function renderKindOptions(selected = 'team') {
    $('meetingKind').innerHTML = Object.entries(kindLabels).map(([value, label]) => `<option value="${esc(value)}">${esc(label)}</option>`).join('');
    $('meetingKind').value = kindLabels[selected] ? selected : 'team';
  }

  function applyPayload(payload) {
    if (Array.isArray(payload.kinds) && payload.kinds.length) kindLabels = Object.fromEntries(payload.kinds.map(item => [item.id, item.label]));
    meetings = Array.isArray(payload.meetings) ? payload.meetings : meetings;
    people = Array.isArray(payload.people) ? payload.people : people;
    deliveryChats = Array.isArray(payload.delivery_chats) ? payload.delivery_chats : deliveryChats;
    defaultDeliveryChatIds = Array.isArray(payload.default_delivery_chat_ids) ? payload.default_delivery_chat_ids : [];
    $('calendarPeople').innerHTML = people.map(person => `<option value="@${esc(person.username)}">${esc(person.name || person.username)}${person.email ? ' · ' + esc(person.email) : ' · email не указан'}</option>`).join('');
    renderKindOptions($('meetingKind').value || 'team');
    render();
    window.dispatchEvent(new CustomEvent('club:calendar-payload', { detail: payload }));
  }

  async function loadCalendar(options = {}) {
    if (loading) return;
    loading = true;
    $('calendarRefresh').disabled = true;
    if (!options.silent) feedback('calendarFeedback', 'Обновляем календарь…', 'busy');
    try {
      const payload = await request('/api/calendar');
      applyPayload(payload);
      loaded = true;
      $('calendarAdd').disabled = false;
      if (!options.silent) feedback('calendarFeedback', `Календарь обновлён · ${meetings.length} ${meetings.length === 1 ? 'встреча' : 'встреч'}`, 'success');
    } catch (error) {
      feedback('calendarFeedback', `Не удалось обновить календарь: ${error.message} Показаны данные последней выгрузки.`, 'error');
    } finally {
      loading = false;
      $('calendarRefresh').disabled = false;
    }
  }

  function upsertMeeting(meeting) {
    const index = meetings.findIndex(item => item.uid === meeting.uid);
    if (index === -1) meetings.push(meeting);
    else meetings[index] = meeting;
    if (meeting.followup) {
      D.followups = Array.isArray(D.followups) ? D.followups : [];
      const followupIndex = D.followups.findIndex(item => item.id === meeting.followup.id);
      if (followupIndex === -1) D.followups.push(meeting.followup);
      else D.followups[followupIndex] = meeting.followup;
    }
  }

  function deliveryHtml(meeting) {
    if (!meeting) {
      const names = defaultDeliveryChatIds.map(id => deliveryChats.find(chat => chat.chat_id === id)?.title || String(id));
      return names.length ? `<strong>Доставка фоллоу-апа:</strong> ${esc(names.join(', '))}` : 'Чаты доставки фоллоу-апа можно настроить через бота.';
    }
    const recipients = meeting.recipient_chats || [];
    const issues = (meeting.invitations || []).filter(item => item.state !== 'sent');
    const calendarUrl = safeUrl(meeting.calendar_url);
    let html = recipients.length ? `<strong>Доставка фоллоу-апа:</strong> ${esc(recipients.map(chat => chat.title).join(', '))}` : '';
    if (calendarUrl) html += `${html ? '<br>' : ''}<a href="${esc(calendarUrl)}" target="_blank" rel="noopener">Открыть событие в Яндекс Календаре</a>`;
    if (meeting.calendar_error) html += `<span class="delivery-error">Яндекс CalDAV: ${esc(meeting.calendar_error)}</span>`;
    issues.forEach(item => { html += `<span class="delivery-error">${esc(item.handle || 'Приглашение')}: ${esc(item.error || item.state)}</span>`; });
    if (!html) html = 'Приглашения и чаты доставки не настроены.';
    return html;
  }

  function renderFollowupPreview(meeting) {
    const container = $('meetingFollowupPreview');
    if (!meeting) { container.hidden = true; container.innerHTML = ''; return; }
    const followup = followupOf(meeting);
    container.hidden = false;
    if (!followup) {
      container.innerHTML = '<h4>Фоллоу-ап</h4><div class="followup-state">Итоги ещё не заполнены. Нажмите «Фоллоу-ап», чтобы добавить их.</div>';
      return;
    }
    container.innerHTML = `<h4>Фоллоу-ап · ${esc(FOLLOWUP_STATES[followup.state] || followup.state)}</h4><p>${esc(followup.summary)}</p>${followup.decisions?.length ? `<strong>Решения</strong><ul>${followup.decisions.map(item => `<li>${esc(item)}</li>`).join('')}</ul>` : ''}${followup.tasks?.length ? `<strong>Поручения</strong><ul>${followup.tasks.map(item => `<li>${esc(item)}</li>`).join('')}</ul>` : ''}${followup.deliveries?.length ? `<div class="followup-state">Доставка: ${esc(followup.deliveries.map(item => `${item.chat_id}: ${item.state}`).join(' · '))}</div>` : ''}`;
  }

  function openEditor(meeting = null) {
    if (!meeting && !loaded) {
      feedback('calendarFeedback', 'Дождитесь загрузки живого календаря или нажмите «Обновить».', 'error');
      return;
    }
    selectedId = meeting?.uid || null;
    const start = meeting ? inputDate(meeting.start) : '';
    const end = meeting ? inputDate(meeting.end) : '';
    if (!meeting) {
      const initial = new Date(); initial.setMinutes(0, 0, 0); initial.setHours(initial.getHours() + 1);
      const finish = new Date(initial); finish.setHours(finish.getHours() + 1);
      $('meetingStart').value = inputDate(initial);
      $('meetingEnd').value = inputDate(finish);
    } else {
      $('meetingStart').value = start;
      $('meetingEnd').value = end;
    }
    $('meetingDialogTitle').textContent = meeting ? 'Карточка встречи' : 'Новая встреча';
    $('meetingDialogMeta').textContent = meeting ? `${meeting.uid} · изменения попадут в общий календарь` : 'После сохранения встреча появится в календаре и нужном архиве';
    $('meetingVersion').value = meeting?.version || '';
    $('meetingTitle').value = meeting?.title || '';
    renderKindOptions(meeting?.kind || 'team');
    $('meetingParticipants').value = (meeting?.participants || []).join(', ');
    $('meetingComments').value = meeting?.comments || '';
    $('meetingSave').textContent = meeting ? 'Сохранить изменения' : 'Создать встречу';
    $('meetingFollowup').hidden = !meeting;
    $('meetingDelete').hidden = !meeting;
    $('meetingDelivery').innerHTML = deliveryHtml(meeting);
    renderFollowupPreview(meeting);
    feedback('meetingFeedback', '');
    if (!$('meetingDialog').open) $('meetingDialog').showModal();
    $('meetingDialog').querySelector('.calendar-dialog-body').scrollTop = 0;
    requestAnimationFrame(() => $('meetingTitle').focus());
  }

  function closeEditor() {
    if ($('meetingDialog').open) $('meetingDialog').close();
    selectedId = null;
    saving = false;
    $('meetingSave').disabled = false;
  }

  function openDeleteConfirm() {
    if (saving) return;
    const meeting = meetingById(selectedId);
    if (!meeting) return;
    $('meetingDeleteMeetingTitle').textContent = `${meeting.uid} · ${meeting.title}`;
    feedback('meetingDeleteFeedback', '');
    if ($('meetingDialog').open) $('meetingDialog').close();
    if (!$('meetingDeleteDialog').open) $('meetingDeleteDialog').showModal();
    requestAnimationFrame(() => $('meetingDeleteCancel').focus());
  }

  function closeDeleteConfirm(reopen = true) {
    if ($('meetingDeleteDialog').open) $('meetingDeleteDialog').close();
    saving = false;
    $('meetingDeleteConfirm').disabled = false;
    if (reopen) openEditor(meetingById(selectedId));
  }

  async function deleteMeeting(event) {
    event.preventDefault();
    if (saving) return;
    const meeting = meetingById(selectedId);
    if (!meeting) return;
    saving = true;
    $('meetingDeleteConfirm').disabled = true;
    feedback('meetingDeleteFeedback', 'Удаляем встречу и синхронизируем календарь…', 'busy');
    try {
      await request(`/api/calendar/${encodeURIComponent(meeting.uid)}`, {
        method: 'DELETE', body: JSON.stringify({ version: meeting.version }),
      });
      meetings = meetings.filter(item => item.uid !== meeting.uid);
      closeDeleteConfirm(false);
      closeEditor();
      render();
      feedback('calendarFeedback', 'Встреча удалена. Календарь и архивы обновлены.', 'success');
    } catch (error) {
      const message = error.status === 409 ? 'Встреча уже изменилась в другом окне. Закройте карточку, обновите календарь и повторите удаление.' : error.message;
      feedback('meetingDeleteFeedback', message, 'error');
      saving = false;
      $('meetingDeleteConfirm').disabled = false;
    }
  }

  function openFollowup() {
    const meeting = meetingById(selectedId);
    if (!meeting) return;
    const followup = followupOf(meeting);
    followupVersion = followup?.version || 0;
    $('followupMeetingTitle').textContent = `${meeting.uid} · ${meeting.title}`;
    $('followupSummary').value = followup?.summary || '';
    $('followupDecisions').value = (followup?.decisions || []).join('\n');
    $('followupTasks').value = (followup?.tasks || []).join('\n');
    $('followupState').value = followup?.state === 'draft' ? 'draft' : 'ready';
    feedback('followupFeedback', '');
    if ($('meetingDialog').open) $('meetingDialog').close();
    $('followupDialog').showModal();
    $('followupDialog').querySelector('.calendar-dialog-body').scrollTop = 0;
    requestAnimationFrame(() => $('followupSummary').focus());
  }

  function closeFollowup(reopen = true) {
    if ($('followupDialog').open) $('followupDialog').close();
    saving = false;
    $('followupSave').disabled = false;
    if (reopen) openEditor(meetingById(selectedId));
  }

  function meetingPayload() {
    const tokens = $('meetingParticipants').value.split(/[\s,;]+/).filter(Boolean);
    if (tokens.some(token => !/^@[A-Za-z0-9_]{1,32}$/.test(token))) throw new Error('Участники должны быть указаны как @username, через запятую или пробел.');
    const existing = meetingById(selectedId);
    return {
      title: $('meetingTitle').value,
      kind: $('meetingKind').value,
      start: $('meetingStart').value,
      end: $('meetingEnd').value,
      participants: tokens,
      comments: $('meetingComments').value,
      delivery_chat_ids: existing?.delivery_chat_ids || defaultDeliveryChatIds,
    };
  }

  async function saveMeeting(event) {
    event.preventDefault();
    if (saving) return;
    saving = true;
    $('meetingSave').disabled = true;
    feedback('meetingFeedback', 'Сохраняем встречу…', 'busy');
    try {
      const existing = meetingById(selectedId);
      const payload = meetingPayload();
      if (!payload.title.trim() || !payload.start || !payload.end) throw new Error('Заполните название, начало и окончание встречи.');
      if (parseDate(payload.end) <= parseDate(payload.start)) throw new Error('Окончание встречи должно быть позже начала.');
      if (existing) payload.version = Number($('meetingVersion').value);
      const result = await request(existing ? `/api/calendar/${encodeURIComponent(existing.uid)}` : '/api/calendar', {
        method: existing ? 'PUT' : 'POST', body: JSON.stringify(payload),
      });
      upsertMeeting(result.meeting);
      render();
      const start = parseDate(result.meeting.start);
      if (start) calendarMonth = new Date(start.getFullYear(), start.getMonth(), 1);
      renderCalendar();
      const issues = result.meeting.calendar_error || (result.meeting.invitations || []).some(item => item.state !== 'sent');
      feedback('calendarFeedback', issues ? 'Встреча сохранена, но есть проблемы с CalDAV или приглашениями. Подробности — в карточке встречи.' : 'Встреча сохранена. Календарь и архивы обновлены.', issues ? 'error' : 'success');
      closeEditor();
    } catch (error) {
      const message = error.status === 409 ? 'Встреча уже изменилась в другом окне. Закройте карточку, нажмите «Обновить» и откройте её снова.' : error.message;
      feedback('meetingFeedback', message, 'error');
      saving = false;
      $('meetingSave').disabled = false;
    }
  }

  const lines = value => value.split('\n').map(item => item.trim()).filter(Boolean);

  async function saveFollowup(event) {
    event.preventDefault();
    if (saving) return;
    const meeting = meetingById(selectedId);
    if (!meeting) return;
    saving = true;
    $('followupSave').disabled = true;
    feedback('followupFeedback', 'Сохраняем фоллоу-ап…', 'busy');
    try {
      const result = await request(`/api/calendar/${encodeURIComponent(meeting.uid)}/followup`, {
        method: 'PUT', body: JSON.stringify({
          version: followupVersion, summary: $('followupSummary').value,
          decisions: lines($('followupDecisions').value), tasks: lines($('followupTasks').value),
          state: $('followupState').value,
        }),
      });
      upsertMeeting(result.meeting);
      render();
      feedback('calendarFeedback', 'Фоллоу-ап сохранён. Карточка и архивы обновлены.', 'success');
      closeFollowup(false);
      openEditor(result.meeting);
    } catch (error) {
      const message = error.status === 409 ? 'Фоллоу-ап уже изменился в другом окне. Обновите календарь и откройте встречу снова.' : error.message;
      feedback('followupFeedback', message, 'error');
      saving = false;
      $('followupSave').disabled = false;
    }
  }

  $('calendarAdd').addEventListener('click', () => openEditor());
  $('calendarRefresh').addEventListener('click', () => loadCalendar());
  $('calPrev').addEventListener('click', () => { calendarMonth = new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() - 1, 1); renderCalendar(); });
  $('calNext').addEventListener('click', () => { calendarMonth = new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() + 1, 1); renderCalendar(); });
  $('calToday').addEventListener('click', () => { const now = new Date(); calendarMonth = new Date(now.getFullYear(), now.getMonth(), 1); renderCalendar(); });
  $('v-events').addEventListener('click', event => {
    const button = event.target.closest('[data-meeting-id]');
    if (!button) return;
    const meeting = meetingById(button.dataset.meetingId);
    if (meeting) openEditor(meeting);
  });
  $('meetingForm').addEventListener('submit', saveMeeting);
  $('meetingClose').addEventListener('click', closeEditor);
  $('meetingCancel').addEventListener('click', closeEditor);
  $('meetingFollowup').addEventListener('click', openFollowup);
  $('meetingDelete').addEventListener('click', openDeleteConfirm);
  $('meetingDeleteForm').addEventListener('submit', deleteMeeting);
  $('meetingDeleteClose').addEventListener('click', closeDeleteConfirm);
  $('meetingDeleteCancel').addEventListener('click', closeDeleteConfirm);
  $('meetingDeleteDialog').addEventListener('cancel', event => { event.preventDefault(); closeDeleteConfirm(); });
  $('followupForm').addEventListener('submit', saveFollowup);
  $('followupClose').addEventListener('click', () => closeFollowup());
  $('followupCancel').addEventListener('click', () => closeFollowup());
  window.addEventListener('hashchange', () => { if (location.hash === '#events') loadCalendar({ silent: loaded }); });
  window.addEventListener('club:open-calendar-meeting', async event => {
    const id = event.detail?.id;
    if (!id) return;
    if (!loaded) await loadCalendar({ silent: true });
    const meeting = meetingById(id);
    if (!meeting) {
      feedback('calendarFeedback', 'Не удалось найти мероприятие в календаре. Обновите страницу и повторите.', 'error');
      return;
    }
    const start = parseDate(meeting.start);
    if (start) calendarMonth = new Date(start.getFullYear(), start.getMonth(), 1);
    renderCalendar();
    openEditor(meeting);
  });

  renderKindOptions();
  render();
  loadCalendar({ silent: location.hash !== '#events' });
})();
