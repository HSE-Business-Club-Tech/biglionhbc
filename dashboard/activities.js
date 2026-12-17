(function () {
  'use strict';
  const D = window.CLUB_DATA || {};
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const DEFAULT_KINDS = [
    ['open', 'Открытые ивенты'], ['closed', 'Закрытые ивенты'],
    ['trip', 'Поездки'], ['masterclass', 'Мастер-классы'],
  ];
  const dateFormat = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  const fileDateFormat = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', year: 'numeric' });
  let kinds = DEFAULT_KINDS.map(([id, label]) => ({ id, label }));
  let meetings = (Array.isArray(D.meetings) ? D.meetings : []).filter(item => DEFAULT_KINDS.some(([kind]) => kind === item.kind) && item.status !== 'cancelled').map(item => ({ ...item, files: item.files || [] }));
  let selectedId = null;
  let loaded = false;
  let loading = false;
  let uploading = false;
  let maxFileBytes = 20 * 1024 * 1024;

  function feedback(id, message, kind = '') {
    const element = $(id);
    element.className = 'form-feedback' + (kind ? ' ' + kind : '');
    element.textContent = message || '';
  }

  async function request(path, options = {}) {
    const response = await fetch(path, options);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || `Ошибка запроса: ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  const kindLabel = kind => kinds.find(item => item.id === kind)?.label || kind;
  const parseDate = value => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  };
  const formatDate = value => {
    const date = parseDate(value);
    return date ? dateFormat.format(date) : 'Дата не указана';
  };

  function sorted(items) {
    const now = Date.now();
    return items.slice().sort((a, b) => {
      const aPast = (parseDate(a.end || a.start)?.getTime() || 0) < now;
      const bPast = (parseDate(b.end || b.start)?.getTime() || 0) < now;
      if (aPast !== bPast) return aPast ? 1 : -1;
      const difference = String(a.start || '').localeCompare(String(b.start || ''));
      return aPast ? -difference : difference;
    });
  }

  function card(meeting) {
    const participants = meeting.participant_count ?? (meeting.participants || []).length;
    const files = (meeting.files || []).length;
    return `<button type="button" class="activity-card" data-activity-id="${esc(meeting.uid)}" aria-label="Открыть мероприятие: ${esc(meeting.title)}">
      <span class="activity-card-kind">${esc(kindLabel(meeting.kind))}</span><h4>${esc(meeting.title)}</h4>
      <time class="activity-card-date" datetime="${esc(meeting.start || '')}">${esc(formatDate(meeting.start))}</time>
      <span class="activity-card-meta"><span>Указано участников: ${participants}</span><span>Файлов: ${files}</span></span>
      ${meeting.comments ? `<p class="activity-card-comment">${esc(meeting.comments)}</p>` : ''}
    </button>`;
  }

  function render() {
    $('activitySummary').textContent = `${meetings.length} мероприятий · синхронизировано с календарём`;
    $('activityBoard').innerHTML = kinds.map(kind => {
      const items = sorted(meetings.filter(meeting => meeting.kind === kind.id));
      return `<section class="activity-column kind-${esc(kind.id)}" aria-labelledby="activity-column-${esc(kind.id)}">
        <div class="activity-column-head"><h3 id="activity-column-${esc(kind.id)}">${esc(kind.label)}</h3><span class="activity-column-count">${items.length}</span></div>
        <div class="activity-column-body">${items.length ? items.map(card).join('') : '<div class="activity-empty">Пока пусто. Добавьте событие этого типа в календарь — оно появится здесь автоматически.</div>'}</div>
      </section>`;
    }).join('');
  }

  function applyPayload(payload) {
    if (Array.isArray(payload.kinds) && payload.kinds.length) {
      const labels = Object.fromEntries(payload.kinds.map(item => [item.id, item.label]));
      kinds = DEFAULT_KINDS.map(([id, label]) => ({ id, label: labels[id] || label }));
    }
    if (Array.isArray(payload.meetings)) meetings = payload.meetings;
    if (Number.isInteger(payload.max_file_bytes)) maxFileBytes = payload.max_file_bytes;
    render();
  }

  async function loadActivities(options = {}) {
    if (loading) return false;
    loading = true;
    $('activityRefresh').disabled = true;
    if (!options.silent) feedback('activityFeedback', 'Синхронизируем мероприятия с календарём…', 'busy');
    try {
      const payload = await request('/api/activities');
      applyPayload(payload);
      loaded = true;
      if (!options.silent) feedback('activityFeedback', `Мероприятия обновлены · ${meetings.length} в четырёх разделах`, 'success');
      return true;
    } catch (error) {
      feedback('activityFeedback', `Не удалось обновить мероприятия: ${error.message} Показаны данные последней выгрузки.`, 'error');
      return false;
    } finally {
      loading = false;
      $('activityRefresh').disabled = false;
    }
  }

  function fileUrl(value) {
    try {
      const url = new URL(value, window.location.origin);
      return ['http:', 'https:'].includes(url.protocol) ? url.href : '';
    } catch (_) { return ''; }
  }

  function detail(meeting) {
    const participants = meeting.participants || [];
    const files = meeting.files || [];
    return `<div class="activity-detail">
      <div class="activity-detail-grid">
        <div class="activity-fact"><span>Дата и время</span><strong>${esc(formatDate(meeting.start))}${meeting.end ? ' — ' + esc(formatDate(meeting.end)) : ''}</strong></div>
        <div class="activity-fact"><span>Указано участников</span><strong>${participants.length}</strong></div>
      </div>
      <section class="activity-detail-section"><h4>Участники</h4><p>${esc(participants.join(', ') || 'Участники не указаны в календаре.')}</p></section>
      <section class="activity-detail-section"><h4>Комментарий по организации</h4><p>${esc(meeting.comments || 'Комментарий пока не добавлен. Его можно внести через календарь.')}</p></section>
      <section class="activity-detail-section"><h4>Файлы с записями встречи</h4>
        ${files.length ? `<ul class="activity-files">${files.map(file => {
          const url = fileUrl(file.url);
          const date = parseDate(file.added_at);
          return `<li>${url ? `<a class="activity-file-link" href="${esc(url)}" download><span>${esc(file.title)}</span><small>${date ? esc(fileDateFormat.format(date)) : 'Скачать'}</small></a>` : `<span class="activity-file-link">${esc(file.title)}</span>`}</li>`;
        }).join('')}</ul>` : '<p>Файлов пока нет. Прикрепите конспект, протокол или презентацию ниже.</p>'}
        <div class="activity-upload"><label class="field"><span>Новый файл</span><input id="activityFile" type="file" accept=".pdf,.doc,.docx,.txt,.md,.rtf,.odt,.ppt,.pptx,.xls,.xlsx,.csv,.png,.jpg,.jpeg,.webp"><small>До 20 МБ · документы, таблицы, презентации, текст и изображения</small></label><button class="btn primary" type="button" id="activityUpload" disabled>Прикрепить файл</button></div>
      </section>
    </div>`;
  }

  function bindFileControls() {
    $('activityFile').addEventListener('change', () => {
      $('activityUpload').disabled = uploading || !$('activityFile').files.length;
    });
    $('activityUpload').addEventListener('click', uploadFile);
  }

  function openActivity(meeting) {
    if (!meeting) return;
    selectedId = meeting.uid;
    $('activityDialogTitle').textContent = meeting.title;
    $('activityDialogMeta').textContent = `${meeting.uid} · ${kindLabel(meeting.kind)} · данные календаря`;
    $('activityDialogBody').innerHTML = detail(meeting);
    feedback('activityDialogFeedback', '');
    bindFileControls();
    if (!$('activityDialog').open) $('activityDialog').showModal();
    $('activityDialogBody').scrollTop = 0;
    requestAnimationFrame(() => $('activityClose').focus());
  }

  function closeActivity() {
    if (uploading) return;
    if ($('activityDialog').open) $('activityDialog').close();
    selectedId = null;
  }

  async function uploadFile() {
    if (uploading) return;
    const meeting = meetings.find(item => item.uid === selectedId);
    const input = $('activityFile');
    const file = input?.files?.[0];
    if (!meeting || !file) return;
    if (!file.size) {
      feedback('activityDialogFeedback', 'Выберите непустой файл.', 'error');
      return;
    }
    if (file.size > maxFileBytes) {
      feedback('activityDialogFeedback', 'Файл превышает ограничение 20 МБ.', 'error');
      return;
    }
    uploading = true;
    $('activityUpload').disabled = true;
    input.disabled = true;
    feedback('activityDialogFeedback', `Загружаем «${file.name}»…`, 'busy');
    try {
      await request(`/api/activities/${encodeURIComponent(meeting.uid)}/files?filename=${encodeURIComponent(file.name)}`, {
        method: 'POST', headers: { 'Content-Type': file.type || 'application/octet-stream' }, body: file,
      });
      await loadActivities({ silent: true });
      uploading = false;
      const updated = meetings.find(item => item.uid === meeting.uid);
      openActivity(updated || meeting);
      feedback('activityDialogFeedback', `Файл «${file.name}» прикреплён к мероприятию.`, 'success');
      feedback('activityFeedback', 'Файл сохранён. Карточка мероприятия обновлена.', 'success');
    } catch (error) {
      feedback('activityDialogFeedback', `Не удалось прикрепить файл: ${error.message}`, 'error');
      uploading = false;
      input.disabled = false;
      $('activityUpload').disabled = false;
    }
  }

  $('activityRefresh').addEventListener('click', () => loadActivities());
  $('activityBoard').addEventListener('click', event => {
    const button = event.target.closest('[data-activity-id]');
    if (!button) return;
    openActivity(meetings.find(item => item.uid === button.dataset.activityId));
  });
  $('activityClose').addEventListener('click', closeActivity);
  $('activityDone').addEventListener('click', closeActivity);
  $('activityEdit').addEventListener('click', () => {
    if (!selectedId || uploading) return;
    const id = selectedId;
    if ($('activityDialog').open) $('activityDialog').close();
    selectedId = null;
    location.hash = 'events';
    window.dispatchEvent(new CustomEvent('club:open-calendar-meeting', { detail: { id } }));
  });
  $('activityDialog').addEventListener('cancel', event => {
    if (uploading) event.preventDefault();
    else selectedId = null;
  });
  window.addEventListener('hashchange', () => {
    if (location.hash === '#activities') loadActivities({ silent: loaded });
  });

  render();
  loadActivities({ silent: location.hash !== '#activities' });
})();
