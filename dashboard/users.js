(function () {
  'use strict';

  const D = window.CLUB_DATA || {};
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[char]));
  let users = [];
  let directions = D.directions || D.departments || [];
  let selectedId = null;
  let loaded = false;
  let loading = false;

  function feedback(id, message, kind = '') {
    const element = $(id);
    element.className = 'form-feedback' + (kind ? ' ' + kind : '');
    element.innerHTML = message || '';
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

  function selectedUser() {
    return users.find(user => String(user.user_id) === String(selectedId));
  }

  function renderDirections(user) {
    const currentDept = user?.dept || '';
    const deptOptions = directions.map(item => `<option value="${esc(item.code || item.id)}">${esc(item.name)}</option>`).join('');
    $('userDept').innerHTML = '<option value="">Не выбрано</option>' + deptOptions;
    if (currentDept && !directions.some(item => (item.code || item.id) === currentDept)) {
      $('userDept').insertAdjacentHTML('beforeend', `<option value="${esc(currentDept)}">${esc(currentDept)}</option>`);
    }
    $('userDept').value = currentDept;

    const assigned = new Set(user?.departments || []);
    $('userDepartments').innerHTML = directions.length ? directions.map(item => {
      const code = item.code || item.id;
      return `<label class="direction-check"><input type="checkbox" value="${esc(code)}" ${assigned.has(code) ? 'checked' : ''}><span>${esc(item.name)}</span></label>`;
    }).join('') : '<span class="hint">Направления пока не созданы</span>';
  }

  function fillForm(user) {
    if (!user) return;
    selectedId = user.user_id;
    $('userVersion').value = user.version;
    $('userIdentity').textContent = `${user.username ? '@' + user.username : 'Без username'} · Telegram ID: ${user.user_id}`;
    $('userName').value = user.name || '';
    $('userEmail').value = user.email || '';
    $('userContacts').value = user.contacts || '';
    $('userNotes').value = user.notes || '';
    renderDirections(user);
    const role = user.role || '';
    if (role && !Array.from($('userRole').options).some(option => option.value === role)) {
      $('userRole').insertAdjacentHTML('beforeend', `<option value="${esc(role)}">${esc(role)}</option>`);
    }
    $('userRole').value = role;
    feedback('userFormFeedback', '');
  }

  function openUser(user) {
    fillForm(user);
    $('userForm').hidden = false;
    $('usersLayout').classList.add('editing');
    renderList();
    if (window.innerWidth <= 900) {
      $('userForm').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
    } else {
      $('userName').focus();
    }
  }

  function closeEditor() {
    selectedId = null;
    $('userForm').hidden = true;
    $('usersLayout').classList.remove('editing');
    feedback('userFormFeedback', '');
    renderList();
  }

  function renderList() {
    const needle = $('userSearch').value.trim().toLocaleLowerCase('ru');
    const filtered = users.filter(user => !needle || [user.name, user.username, user.email, user.dept, user.role]
      .map(value => String(value || '').toLocaleLowerCase('ru')).join(' ').includes(needle));
    const mod10 = users.length % 10, mod100 = users.length % 100;
    const word = mod10 === 1 && mod100 !== 11 ? 'участник' : (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14) ? 'участника' : 'участников');
    $('usersCount').textContent = needle ? `${filtered.length} из ${users.length}` : `${users.length} ${word}`;
    if (!filtered.length) {
      $('usersList').innerHTML = `<div class="empty">${loaded ? 'Никого не нашли. Измените поисковый запрос.' : 'Участники появятся после первого сообщения в рабочем чате.'}</div>`;
      return;
    }
    $('usersList').innerHTML = filtered.map(user => {
      const name = user.name || (user.username ? '@' + user.username : `ID ${user.user_id}`);
      const telegram = user.user_id < 0 ? 'Telegram не привязан' : (user.username ? '@' + user.username : `ID ${user.user_id}`);
      const meta = [telegram, user.email || 'Email не указан'].join(' · ');
      return `<button type="button" class="user-row ${String(user.user_id) === String(selectedId) ? 'active' : ''}" data-id="${user.user_id}" aria-pressed="${String(user.user_id) === String(selectedId)}">
        <span><span class="nm">${esc(name)}</span><span class="meta2">${esc(meta)}</span></span>
        <span class="tag ${user.email ? 'ok' : 'unc'}">${user.email ? 'email указан' : 'нет email'}</span>
      </button>`;
    }).join('');
  }

  async function loadUsers(preserveSelection = false) {
    if (loading) return;
    loading = true;
    $('usersRefresh').disabled = true;
    feedback('usersFeedback', 'Обновляем список…', 'busy');
    try {
      const payload = await request('/api/users');
      users = payload.users || [];
      directions = payload.directions || directions;
      loaded = true;
      feedback('usersFeedback', '');
      const current = preserveSelection ? selectedUser() : null;
      if (current) fillForm(current);
      if (preserveSelection && selectedId && !current) closeEditor();
      renderList();
    } catch (error) {
      feedback('usersFeedback', esc(error.message), 'error');
      if (!loaded) $('usersList').innerHTML = '<div class="empty">Не удалось загрузить участников. Проверьте API и нажмите «Обновить список».</div>';
    } finally {
      loading = false;
      $('usersRefresh').disabled = false;
    }
  }

  function formData() {
    return {
      version: Number($('userVersion').value),
      name: $('userName').value.trim(),
      email: $('userEmail').value.trim(),
      dept: $('userDept').value,
      role: $('userRole').value,
      departments: Array.from($('userDepartments').querySelectorAll('input:checked')).map(input => input.value),
      contacts: $('userContacts').value.trim(),
      notes: $('userNotes').value.trim(),
    };
  }

  function invitationMessage(items) {
    if (!items?.length) return '';
    return '<br>' + items.map(item => item.ok
      ? `${esc(item.meeting_id)} — приглашение отправлено.`
      : `${esc(item.meeting_id)} — не отправлено: ${esc(item.error || 'ошибка доставки')}`).join('<br>');
  }

  $('usersList').addEventListener('click', event => {
    const row = event.target.closest('.user-row');
    if (!row) return;
    const user = users.find(item => String(item.user_id) === row.dataset.id);
    if (user) openUser(user);
  });
  $('userSearch').addEventListener('input', renderList);
  $('usersRefresh').addEventListener('click', () => loadUsers(true));
  $('userClose').addEventListener('click', closeEditor);
  $('userReset').addEventListener('click', () => {
    fillForm(selectedUser());
    feedback('userFormFeedback', 'Несохранённые изменения отменены.', 'busy');
  });
  $('userForm').addEventListener('submit', async event => {
    event.preventDefault();
    if (!selectedId) return;
    $('userSave').disabled = true;
    feedback('userFormFeedback', 'Сохраняем карточку…', 'busy');
    try {
      const result = await request(`/api/users/${selectedId}`, { method: 'PUT', body: JSON.stringify(formData()) });
      const index = users.findIndex(user => String(user.user_id) === String(selectedId));
      if (index !== -1) users[index] = result.user;
      fillForm(result.user);
      renderList();
      const failed = (result.invitations || []).some(item => !item.ok);
      feedback('userFormFeedback', 'Карточка сохранена.' + invitationMessage(result.invitations), failed ? 'error' : 'success');
    } catch (error) {
      const prefix = error.status === 409 ? 'Карточку уже изменил другой пользователь. Обновите список и повторите правку. ' : '';
      feedback('userFormFeedback', esc(prefix + error.message), 'error');
    } finally {
      $('userSave').disabled = false;
    }
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && location.hash === '#users' && !$('userForm').hidden) closeEditor();
  });

  function showIfActive() {
    if (location.hash === '#users' && !loaded && !loading) loadUsers();
  }
  window.addEventListener('hashchange', showIfActive);
  showIfActive();
})();
