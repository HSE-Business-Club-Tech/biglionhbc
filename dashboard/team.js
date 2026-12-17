(function () {
  'use strict';
  const D = window.CLUB_DATA || {};
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const colors = ['#244f82', '#3283b8', '#6658b3', '#a64d8b', '#bf665c', '#b48624', '#278d96', '#607b99', '#42825c', '#7658a6'];
  const statusNames = { tasks: 'бомбит задачи', hold: 'на холде' };
  const birthdayFormat = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long' });
  let users = [];
  let directions = D.directions || D.departments || [];
  let selectedId = null;
  let loaded = false;
  let loading = false;
  let saving = false;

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

  function feedback(id, message, kind = '') {
    const element = $(id);
    element.className = 'form-feedback' + (kind ? ' ' + kind : '');
    element.textContent = message || '';
  }

  const codeOf = item => item.code || item.id;
  const directionName = code => directions.find(item => codeOf(item) === code)?.name || code || 'Без направления';
  const activeUsers = () => users.filter(user => !user.archived_at);
  const archivedUsers = () => users.filter(user => user.archived_at);
  const userDepartments = user => [...new Set([user.dept, ...(user.departments || [])].filter(Boolean))];
  const displayName = user => user.name || (user.username ? '@' + user.username : `ID ${user.user_id}`);
  const plural = (count, forms) => {
    const mod10 = count % 10, mod100 = count % 100;
    return forms[mod10 === 1 && mod100 !== 11 ? 0 : (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14) ? 1 : 2)];
  };

  function renderDirections(user) {
    const current = user?.dept || directions[0] && codeOf(directions[0]) || '';
    $('teamDept').innerHTML = '<option value="">Выберите направление</option>' + directions.map(item =>
      `<option value="${esc(codeOf(item))}">${esc(item.name)}</option>`).join('');
    $('teamDept').value = current;
    const assigned = new Set(user?.departments || []);
    $('teamDepartmentsChecks').innerHTML = directions.map(item => {
      const code = codeOf(item);
      return `<label class="direction-check"><input type="checkbox" value="${esc(code)}" ${assigned.has(code) ? 'checked' : ''}><span>${esc(item.name)}</span></label>`;
    }).join('');
  }

  function openEditor(user = null, dept = '') {
    selectedId = user ? user.user_id : null;
    $('teamDialogTitle').textContent = user ? 'Карточка участника' : 'Новый участник';
    $('teamVersion').value = user?.version || '';
    $('teamName').value = user?.name || '';
    $('teamUsername').value = user?.username || '';
    $('teamPosition').value = user?.position || '';
    const role = user?.role || 'member';
    if (!Array.from($('teamRole').options).some(option => option.value === role)) {
      $('teamRole').insertAdjacentHTML('beforeend', `<option value="${esc(role)}">${esc(role)}</option>`);
    }
    $('teamRole').value = role;
    $('teamEmail').value = user?.email || '';
    $('teamPhone').value = user?.phone || '';
    $('teamContacts').value = user?.contacts || '';
    $('teamEducation').value = user?.education_program || '';
    $('teamBirthDate').value = user?.birth_date || '';
    $('teamStatus').value = user?.status || 'tasks';
    $('teamNotes').value = user?.notes || '';
    renderDirections(user || { dept, departments: [] });
    $('teamArchive').hidden = !user;
    $('teamDelete').hidden = !user;
    $('teamSave').textContent = user ? 'Сохранить изменения' : 'Добавить участника';
    feedback('teamFormFeedback', '');
    $('teamDialog').showModal();
    requestAnimationFrame(() => $('teamName').focus());
  }

  function closeEditor() {
    if ($('teamDialog').open) $('teamDialog').close();
    selectedId = null;
    saving = false;
    $('teamSave').disabled = false;
    $('teamArchive').disabled = false;
    $('teamDelete').disabled = false;
  }

  function searchMatch(user) {
    const needle = $('teamSearch').value.trim().toLocaleLowerCase('ru');
    if (!needle) return true;
    return [user.name, user.username, user.position, user.email, user.phone, user.education_program,
      ...userDepartments(user).map(directionName)].join(' ').toLocaleLowerCase('ru').includes(needle);
  }

  function memberCard(user) {
    const meta = [user.position || 'Позиция не указана', user.username ? '@' + user.username : 'Telegram не привязан'].join(' · ');
    return `<button type="button" class="team-member" data-id="${esc(user.user_id)}" aria-label="Открыть карточку: ${esc(displayName(user))}"><span><span class="team-member-name">${esc(displayName(user))}</span><span class="team-member-meta">${esc(meta)}</span></span><span class="team-status ${esc(user.status || 'tasks')}">${esc(statusNames[user.status] || statusNames.tasks)}</span></button>`;
  }

  function renderTeams() {
    const active = activeUsers();
    const matching = active.filter(searchMatch);
    const needle = $('teamSearch').value.trim().toLocaleLowerCase('ru');
    const onHold = active.filter(user => user.status === 'hold').length;
    $('teamSummary').textContent = `${active.length} ${plural(active.length, ['участник', 'участника', 'участников'])} · ${onHold} на холде`;
    $('teamDepartments').innerHTML = directions.map((item, index) => {
      const code = codeOf(item);
      const allMembers = active.filter(user => userDepartments(user).includes(code));
      const visible = matching.filter(user => userDepartments(user).includes(code));
      const deptMatches = needle && item.name.toLocaleLowerCase('ru').includes(needle);
      const members = deptMatches ? allMembers : visible;
      return `<article class="card team-dept" style="--dept-color:${colors[index % colors.length]}"><div class="team-dept-head"><div><h3>${esc(item.name)}</h3><div class="team-dept-count">${allMembers.length} ${plural(allMembers.length, ['человек', 'человека', 'человек'])} в команде</div></div><button type="button" class="btn secondary team-dept-add" data-add-dept="${esc(code)}" aria-label="Добавить участника в ${esc(item.name)}">+ Добавить</button></div><div class="team-members">${members.length ? members.map(memberCard).join('') : '<div class="team-empty">Пока никого нет. Добавьте первого участника направления.</div>'}</div></article>`;
    }).join('');
    if (!directions.length) $('teamDepartments').innerHTML = '<div class="card empty">Сначала создайте направления в общем справочнике.</div>';
  }

  function renderArchive() {
    const archived = archivedUsers();
    $('teamArchiveCount').textContent = archived.length ? `${archived.length} ${plural(archived.length, ['запись', 'записи', 'записей'])}` : 'Пусто';
    $('teamArchiveList').innerHTML = archived.length ? `<div class="team-archive-list">${archived.map(user => {
      const departments = userDepartments(user).map(directionName).join(', ') || 'Направление не указано';
      return `<div class="team-archive-row"><div><strong>${esc(displayName(user))}</strong><small>${esc(departments)}${user.archived_at ? ' · в архиве с ' + esc(new Date(user.archived_at).toLocaleDateString('ru-RU')) : ''}</small></div><button class="btn secondary" type="button" data-restore="${esc(user.user_id)}">Вернуть в команду</button></div>`;
    }).join('')}</div>` : '<div class="empty">Здесь появятся ушедшие участники. Их можно будет вернуть в команду без потери данных.</div>';
  }

  function birthdayPeople(date) {
    return activeUsers().filter(user => {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(user.birth_date || '')) return false;
      return Number(user.birth_date.slice(5, 7)) === date.getMonth() + 1 && Number(user.birth_date.slice(8, 10)) === date.getDate();
    });
  }

  function birthdayList(people, date = null) {
    if (!people.length) return '<div class="empty">Нет дней рождения в этом периоде.</div>';
    return `<ul class="birthday-list">${people.map(user => `<li class="birthday-person"><div><strong>${esc(displayName(user))}</strong><small>${esc(userDepartments(user).map(directionName).join(', '))}</small></div>${date ? `<time class="birthday-date">${esc(birthdayFormat.format(date))}</time>` : '<span class="birthday-date">Сегодня</span>'}</li>`).join('')}</ul>`;
  }

  function renderBirthdays() {
    const today = new Date(); today.setHours(0, 0, 0, 0);
    $('teamBirthdayToday').innerHTML = birthdayList(birthdayPeople(today));
    const upcoming = [];
    for (let offset = 1; offset <= 3; offset += 1) {
      const date = new Date(today); date.setDate(today.getDate() + offset);
      birthdayPeople(date).forEach(user => upcoming.push({ user, date }));
    }
    upcoming.sort((a, b) => a.date - b.date || displayName(a.user).localeCompare(displayName(b.user), 'ru'));
    $('teamBirthdaySoon').innerHTML = upcoming.length ? `<ul class="birthday-list">${upcoming.map(({ user, date }) => `<li class="birthday-person"><div><strong>${esc(displayName(user))}</strong><small>${esc(userDepartments(user).map(directionName).join(', '))}</small></div><time class="birthday-date" datetime="${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}">${esc(birthdayFormat.format(date))}</time></li>`).join('')}</ul>` : '<div class="empty">В ближайшие 3 дня дней рождения нет.</div>';
  }

  function render() {
    renderTeams();
    renderArchive();
    renderBirthdays();
  }

  async function loadUsers() {
    if (loading) return;
    loading = true;
    $('teamRefresh').disabled = true;
    feedback('teamFeedback', 'Обновляем команду…', 'busy');
    try {
      const payload = await request('/api/users');
      users = payload.users || [];
      directions = payload.directions || directions;
      loaded = true;
      feedback('teamFeedback', '');
      render();
    } catch (error) {
      feedback('teamFeedback', error.message, 'error');
      if (!loaded) $('teamDepartments').innerHTML = '<div class="card empty">Не удалось загрузить команду. Проверьте API и нажмите «Обновить».</div>';
    } finally {
      loading = false;
      $('teamRefresh').disabled = false;
    }
  }

  function formData() {
    return {
      name: $('teamName').value.trim(), username: $('teamUsername').value.trim(), dept: $('teamDept').value,
      position: $('teamPosition').value.trim(), role: $('teamRole').value,
      email: $('teamEmail').value.trim(), phone: $('teamPhone').value.trim(), contacts: $('teamContacts').value.trim(),
      education_program: $('teamEducation').value.trim(), birth_date: $('teamBirthDate').value,
      status: $('teamStatus').value, notes: $('teamNotes').value.trim(),
      departments: [...$('teamDepartmentsChecks').querySelectorAll('input:checked')].map(input => input.value),
    };
  }

  function replaceUser(user) {
    const index = users.findIndex(item => String(item.user_id) === String(user.user_id));
    if (index === -1) users.push(user); else users[index] = user;
    users.sort((a, b) => displayName(a).localeCompare(displayName(b), 'ru'));
  }

  $('teamAdd').addEventListener('click', () => openEditor());
  $('teamClose').addEventListener('click', closeEditor);
  $('teamCancel').addEventListener('click', closeEditor);
  $('teamDialog').addEventListener('close', () => { selectedId = null; });
  $('teamDialog').addEventListener('click', event => { if (event.target === $('teamDialog')) closeEditor(); });
  $('teamSearch').addEventListener('input', renderTeams);
  $('teamRefresh').addEventListener('click', loadUsers);
  $('teamDepartments').addEventListener('click', event => {
    const add = event.target.closest('[data-add-dept]');
    if (add) return openEditor(null, add.dataset.addDept);
    const member = event.target.closest('.team-member');
    if (!member) return;
    const user = users.find(item => String(item.user_id) === member.dataset.id);
    if (user) openEditor(user);
  });
  $('teamArchiveList').addEventListener('click', async event => {
    const button = event.target.closest('[data-restore]');
    if (!button) return;
    const user = users.find(item => String(item.user_id) === button.dataset.restore);
    if (!user) return;
    button.disabled = true;
    feedback('teamFeedback', 'Возвращаем участника в команду…', 'busy');
    try {
      const result = await request(`/api/users/${user.user_id}`, { method: 'PUT', body: JSON.stringify({ version: user.version, archived: false }) });
      replaceUser(result.user);
      render();
      feedback('teamFeedback', `${displayName(result.user)} снова в команде.`, 'success');
    } catch (error) {
      feedback('teamFeedback', error.message, 'error');
      button.disabled = false;
    }
  });
  $('teamArchive').addEventListener('click', async () => {
    const user = users.find(item => String(item.user_id) === String(selectedId));
    if (!user || saving || !window.confirm(`Перевести ${displayName(user)} в архив? Участник исчезнет из активной команды, но его карточка сохранится.`)) return;
    saving = true;
    $('teamSave').disabled = true;
    $('teamArchive').disabled = true;
    $('teamDelete').disabled = true;
    feedback('teamFormFeedback', 'Переводим в архив…', 'busy');
    try {
      const result = await request(`/api/users/${user.user_id}`, { method: 'PUT', body: JSON.stringify({ version: user.version, archived: true }) });
      replaceUser(result.user);
      closeEditor();
      render();
      feedback('teamFeedback', `${displayName(result.user)} переведён в архив.`, 'success');
    } catch (error) {
      feedback('teamFormFeedback', error.message, 'error');
      saving = false;
      $('teamSave').disabled = false;
      $('teamArchive').disabled = false;
      $('teamDelete').disabled = false;
    }
  });
  $('teamDelete').addEventListener('click', async () => {
    const user = users.find(item => String(item.user_id) === String(selectedId));
    if (!user || saving || !window.confirm(`Удалить карточку ${displayName(user)} совсем? Это действие нельзя отменить. Если участник уходит из команды, лучше перевести его в архив.`)) return;
    saving = true;
    $('teamSave').disabled = true;
    $('teamArchive').disabled = true;
    $('teamDelete').disabled = true;
    feedback('teamFormFeedback', 'Удаляем карточку…', 'busy');
    try {
      const name = displayName(user);
      await request(`/api/users/${user.user_id}`, {
        method: 'DELETE', body: JSON.stringify({ version: user.version }),
      });
      users = users.filter(item => String(item.user_id) !== String(user.user_id));
      closeEditor();
      render();
      feedback('teamFeedback', `${name}: карточка удалена.`, 'success');
    } catch (error) {
      const prefix = error.status === 409 ? 'Карточка уже изменена. Закройте форму, обновите список и повторите удаление. ' : '';
      feedback('teamFormFeedback', prefix + error.message, 'error');
      saving = false;
      $('teamSave').disabled = false;
      $('teamArchive').disabled = false;
      $('teamDelete').disabled = false;
    }
  });
  $('teamForm').addEventListener('submit', async event => {
    event.preventDefault();
    if (saving) return;
    saving = true;
    $('teamSave').disabled = true;
    $('teamArchive').disabled = true;
    $('teamDelete').disabled = true;
    feedback('teamFormFeedback', selectedId === null ? 'Добавляем участника…' : 'Сохраняем карточку…', 'busy');
    try {
      const creating = selectedId === null;
      const payload = formData();
      if (!creating) payload.version = Number($('teamVersion').value);
      const result = await request(creating ? '/api/users' : `/api/users/${selectedId}`, {
        method: creating ? 'POST' : 'PUT', body: JSON.stringify(payload),
      });
      replaceUser(result.user);
      closeEditor();
      render();
      const invitationErrors = (result.invitations || []).filter(item => !item.ok);
      feedback('teamFeedback', `${displayName(result.user)}: карточка сохранена.${invitationErrors.length ? ' Некоторые приглашения не отправлены.' : ''}`, invitationErrors.length ? 'error' : 'success');
    } catch (error) {
      const prefix = error.status === 409 ? 'Карточка уже изменена. Закройте форму, обновите список и повторите правку. ' : '';
      feedback('teamFormFeedback', prefix + error.message, 'error');
      saving = false;
      $('teamSave').disabled = false;
      $('teamArchive').disabled = false;
      $('teamDelete').disabled = false;
    }
  });

  function showIfActive() {
    if (location.hash === '#team' && !loaded && !loading) loadUsers();
  }
  window.addEventListener('hashchange', showIfActive);
  showIfActive();
})();
