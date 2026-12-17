(function () {
  'use strict';
  const D = window.CLUB_DATA || {};
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const dateFormat = new Intl.DateTimeFormat('ru-RU', { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric' });
  const meetingDateFormat = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  const timeFormat = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' });
  let bookings = Array.isArray(D.bookings) ? D.bookings.slice() : [];
  let meetings = Array.isArray(D.meetings) ? D.meetings.slice() : [];
  let selectedId = null;
  let loaded = false;
  let loading = false;
  let saving = false;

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

  const parseDate = value => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  };
  const localDay = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  const inputDate = value => {
    const date = parseDate(value);
    if (!date) return '';
    return `${localDay(date)}T${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
  };
  const bookingById = id => bookings.find(item => item.id === id);
  const meetingById = id => meetings.find(item => item.uid === id);
  const meetingTitle = booking => meetingById(booking.meeting_id)?.title || booking.meeting_title || '';

  function timeRange(booking) {
    const start = parseDate(booking.start);
    const end = parseDate(booking.end);
    if (!start || !end) return 'Время не указано';
    return `${timeFormat.format(start)}–${timeFormat.format(end)}`;
  }

  function bookingRow(booking) {
    const start = parseDate(booking.start);
    const linkedTitle = meetingTitle(booking);
    return `<button type="button" class="booking-row" data-booking-id="${esc(booking.id)}" aria-label="Изменить бронь: ${esc(booking.venue)}, ${esc(booking.room)}">
      <time class="booking-time" datetime="${esc(booking.start)}"><strong>${esc(timeRange(booking))}</strong><small>${start ? esc(dateFormat.format(start)) : esc(booking.start)}</small></time>
      <span class="booking-main"><span class="booking-place">${esc(booking.venue)} · ${esc(booking.room)}</span><span class="booking-title">${esc(booking.title)}</span>${booking.comments ? `<span class="booking-comment">${esc(booking.comments)}</span>` : ''}</span>
      ${linkedTitle ? `<span class="booking-meeting">${esc(linkedTitle)}</span>` : '<span class="booking-meeting independent">Без встречи</span>'}
    </button>`;
  }

  function render() {
    const now = new Date();
    const active = bookings.filter(item => item.status !== 'cancelled');
    const upcoming = active.filter(item => (parseDate(item.end || item.start)?.getTime() || 0) >= now.getTime())
      .sort((a, b) => String(a.start).localeCompare(String(b.start)));
    const past = active.filter(item => (parseDate(item.end || item.start)?.getTime() || 0) < now.getTime())
      .sort((a, b) => String(b.start).localeCompare(String(a.start)));
    $('bookingSummary').textContent = `${upcoming.length} предстоящих · ${past.length} в истории`;
    $('bookingList').innerHTML = upcoming.length ? upcoming.map(bookingRow).join('') : '<div class="booking-empty"><strong>Предстоящих броней нет</strong><span>Добавьте аудиторию или пространство КЦ — запись появится здесь и сохранится в общей базе.</span></div>';
    $('bookingHistory').hidden = !past.length;
    $('bookingHistoryCount').textContent = String(past.length);
    $('bookingPastList').innerHTML = past.map(bookingRow).join('');
  }

  function renderMeetingOptions(selected = '') {
    const available = meetings.filter(item => item.status !== 'cancelled')
      .sort((a, b) => String(a.start || '').localeCompare(String(b.start || '')));
    const options = available.map(meeting => {
      const start = parseDate(meeting.start);
      return `<option value="${esc(meeting.uid)}">${esc(meeting.title)}${start ? ' · ' + esc(meetingDateFormat.format(start)) : ''}</option>`;
    });
    if (selected && !available.some(item => item.uid === selected)) {
      const current = meetingById(selected);
      options.push(`<option value="${esc(selected)}">${esc(current?.title || selected)} · текущая связь</option>`);
    }
    $('bookingMeeting').innerHTML = '<option value="">Без привязки к встрече</option>' + options.join('');
    $('bookingMeeting').value = selected;
  }

  function applyPayload(payload) {
    if (!payload || typeof payload !== 'object') return;
    if (Array.isArray(payload.meetings)) meetings = payload.meetings;
    if (Array.isArray(payload.bookings)) {
      bookings = payload.bookings;
      loaded = true;
      $('bookingAdd').disabled = false;
    }
    renderMeetingOptions($('bookingMeeting').value);
    render();
  }

  async function loadBookings(options = {}) {
    if (loading) return;
    loading = true;
    if (!options.silent) feedback('bookingFeedback', 'Загружаем брони…', 'busy');
    try {
      const payload = await request('/api/bookings');
      applyPayload(payload);
      if (!options.silent) feedback('bookingFeedback', `Список обновлён · ${bookings.length} записей`, 'success');
    } catch (error) {
      feedback('bookingFeedback', `Не удалось загрузить брони: ${error.message}`, 'error');
    } finally {
      loading = false;
    }
  }

  function openEditor(booking = null) {
    if (!booking && !loaded) {
      feedback('bookingFeedback', 'Дождитесь загрузки списка или обновите календарь.', 'error');
      return;
    }
    selectedId = booking?.id || null;
    if (!booking) {
      const initial = new Date(); initial.setMinutes(0, 0, 0); initial.setHours(initial.getHours() + 1);
      const finish = new Date(initial); finish.setHours(finish.getHours() + 1);
      $('bookingStart').value = inputDate(initial);
      $('bookingEnd').value = inputDate(finish);
    } else {
      $('bookingStart').value = inputDate(booking.start);
      $('bookingEnd').value = inputDate(booking.end);
    }
    $('bookingDialogTitle').textContent = booking ? 'Карточка брони' : 'Новая бронь';
    $('bookingDialogMeta').textContent = booking ? `${booking.id} · запись в общем календаре Клуба` : 'По умолчанию пространство — КЦ';
    $('bookingVersion').value = booking?.version || '';
    $('bookingTitle').value = booking?.title || '';
    $('bookingVenue').value = booking?.venue || 'КЦ';
    $('bookingRoom').value = booking?.room || '';
    renderMeetingOptions(booking?.meeting_id || '');
    $('bookingComments').value = booking?.comments || '';
    $('bookingSave').textContent = booking ? 'Сохранить изменения' : 'Добавить бронь';
    $('bookingDelete').hidden = !booking;
    feedback('bookingFormFeedback', '');
    if (!$('bookingDialog').open) $('bookingDialog').showModal();
    $('bookingDialog').querySelector('.calendar-dialog-body').scrollTop = 0;
    requestAnimationFrame(() => $('bookingRoom').focus());
  }

  function closeEditor() {
    if (saving) return;
    if ($('bookingDialog').open) $('bookingDialog').close();
    selectedId = null;
  }

  function openDeleteConfirm() {
    if (saving) return;
    const booking = bookingById(selectedId);
    if (!booking) return;
    $('bookingDeleteTitleText').textContent = `${booking.venue} · ${booking.room} · ${timeRange(booking)}`;
    feedback('bookingDeleteFeedback', '');
    if ($('bookingDialog').open) $('bookingDialog').close();
    if (!$('bookingDeleteDialog').open) $('bookingDeleteDialog').showModal();
    requestAnimationFrame(() => $('bookingDeleteCancel').focus());
  }

  function closeDeleteConfirm(reopen = true) {
    if (saving) return;
    if ($('bookingDeleteDialog').open) $('bookingDeleteDialog').close();
    if (reopen) openEditor(bookingById(selectedId));
  }

  function values() {
    return {
      title: $('bookingTitle').value,
      venue: $('bookingVenue').value,
      room: $('bookingRoom').value,
      start: $('bookingStart').value,
      end: $('bookingEnd').value,
      meeting_id: $('bookingMeeting').value,
      comments: $('bookingComments').value,
    };
  }

  async function saveBooking(event) {
    event.preventDefault();
    if (saving) return;
    const existing = bookingById(selectedId);
    const payload = values();
    try {
      if (!payload.title.trim() || !payload.venue.trim() || !payload.room.trim() || !payload.start || !payload.end) {
        throw new Error('Заполните назначение, пространство, аудиторию, начало и окончание.');
      }
      if (parseDate(payload.end) <= parseDate(payload.start)) throw new Error('Окончание брони должно быть позже начала.');
      saving = true;
      $('bookingSave').disabled = true;
      feedback('bookingFormFeedback', 'Сохраняем бронь…', 'busy');
      if (existing) payload.version = Number($('bookingVersion').value);
      const result = await request(existing ? `/api/bookings/${encodeURIComponent(existing.id)}` : '/api/bookings', {
        method: existing ? 'PUT' : 'POST', body: JSON.stringify(payload),
      });
      const index = bookings.findIndex(item => item.id === result.booking.id);
      if (index === -1) bookings.push(result.booking);
      else bookings[index] = { ...result.booking, meeting_title: meetingTitle(result.booking) };
      saving = false;
      $('bookingSave').disabled = false;
      closeEditor();
      render();
      feedback('bookingFeedback', 'Бронь сохранена в общем календаре.', 'success');
    } catch (error) {
      const message = error.status === 409 ? 'Бронь уже изменилась в другом окне. Закройте карточку, обновите календарь и откройте её снова.' : error.message;
      feedback('bookingFormFeedback', message, 'error');
      saving = false;
      $('bookingSave').disabled = false;
    }
  }

  async function deleteBooking(event) {
    event.preventDefault();
    if (saving) return;
    const booking = bookingById(selectedId);
    if (!booking) return;
    saving = true;
    $('bookingDeleteConfirm').disabled = true;
    feedback('bookingDeleteFeedback', 'Удаляем бронь…', 'busy');
    try {
      await request(`/api/bookings/${encodeURIComponent(booking.id)}`, {
        method: 'DELETE', body: JSON.stringify({ version: booking.version }),
      });
      bookings = bookings.filter(item => item.id !== booking.id);
      saving = false;
      $('bookingDeleteConfirm').disabled = false;
      if ($('bookingDeleteDialog').open) $('bookingDeleteDialog').close();
      closeEditor();
      render();
      feedback('bookingFeedback', 'Бронь удалена из списка. История изменений сохранена.', 'success');
    } catch (error) {
      const message = error.status === 409 ? 'Бронь уже изменилась в другом окне. Обновите календарь и повторите удаление.' : error.message;
      feedback('bookingDeleteFeedback', message, 'error');
      saving = false;
      $('bookingDeleteConfirm').disabled = false;
    }
  }

  $('bookingAdd').addEventListener('click', () => openEditor());
  $('bookingList').addEventListener('click', event => {
    const button = event.target.closest('[data-booking-id]');
    if (button) openEditor(bookingById(button.dataset.bookingId));
  });
  $('bookingPastList').addEventListener('click', event => {
    const button = event.target.closest('[data-booking-id]');
    if (button) openEditor(bookingById(button.dataset.bookingId));
  });
  $('bookingMeeting').addEventListener('change', () => {
    const meeting = meetingById($('bookingMeeting').value);
    if (meeting && !$('bookingTitle').value.trim()) $('bookingTitle').value = meeting.title;
  });
  $('bookingForm').addEventListener('submit', saveBooking);
  $('bookingClose').addEventListener('click', closeEditor);
  $('bookingCancel').addEventListener('click', closeEditor);
  $('bookingDelete').addEventListener('click', openDeleteConfirm);
  $('bookingDialog').addEventListener('cancel', event => { event.preventDefault(); closeEditor(); });
  $('bookingDeleteForm').addEventListener('submit', deleteBooking);
  $('bookingDeleteClose').addEventListener('click', () => closeDeleteConfirm());
  $('bookingDeleteCancel').addEventListener('click', () => closeDeleteConfirm());
  $('bookingDeleteDialog').addEventListener('cancel', event => { event.preventDefault(); closeDeleteConfirm(); });
  window.addEventListener('club:calendar-payload', event => applyPayload(event.detail));

  renderMeetingOptions();
  render();
  loadBookings({ silent: location.hash !== '#events' });
})();
