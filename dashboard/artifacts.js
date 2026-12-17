(function () {
  'use strict';
  const D = window.CLUB_DATA || {};
  const page = document.getElementById('deptPage');
  if (!page) return;

  let maxFileBytes = 20 * 1024 * 1024;
  let editingId = null;
  let currentDept = null;
  let saving = false;
  let returnFocus = null;

  const dialog = document.createElement('dialog');
  dialog.className = 'calendar-dialog content-dialog artifact-dialog';
  dialog.id = 'artifactDialog';
  dialog.setAttribute('aria-labelledby', 'artifactDialogTitle');
  dialog.innerHTML = `
    <form id="artifactForm" autocomplete="off">
      <div class="calendar-dialog-head">
        <div><h3 id="artifactDialogTitle">Новый артефакт</h3><p id="artifactDialogMeta"></p></div>
        <button class="btn secondary icon" type="button" id="artifactClose" aria-label="Закрыть карточку">×</button>
      </div>
      <div class="calendar-dialog-body">
        <div class="form-feedback" id="artifactFormFeedback" role="alert" aria-live="assertive"></div>
        <div class="form-grid">
          <label class="field full"><span>Название *</span><input id="artifactTitle" maxlength="200" required placeholder="Например, таблица со спикерами"></label>
          <label class="field full"><span>Ссылка</span><input id="artifactUrl" type="url" maxlength="2048" placeholder="https://docs.google.com/..."></label>
          <label class="field full"><span>Или файл · до 20 МБ</span><input id="artifactFile" type="file" accept=".pdf,.doc,.docx,.txt,.md,.rtf,.odt,.ppt,.pptx,.xls,.xlsx,.csv,.png,.jpg,.jpeg,.webp"></label>
          <p class="artifact-current-file" id="artifactCurrentFile" hidden></p>
          <label class="field full"><span>Описание</span><textarea id="artifactDescription" maxlength="5000" placeholder="Что находится в материале и когда им пользоваться"></textarea></label>
        </div>
      </div>
      <div class="form-actions">
        <button class="btn primary" type="submit" id="artifactSave">Добавить артефакт</button>
        <button class="btn secondary" type="button" id="artifactCancel">Отмена</button>
        <button class="btn secondary danger" type="button" id="artifactDelete" hidden>Удалить артефакт</button>
      </div>
    </form>`;
  document.body.appendChild(dialog);

  const form = dialog.querySelector('#artifactForm');
  const titleInput = dialog.querySelector('#artifactTitle');
  const urlInput = dialog.querySelector('#artifactUrl');
  const fileInput = dialog.querySelector('#artifactFile');
  const descriptionInput = dialog.querySelector('#artifactDescription');
  const saveButton = dialog.querySelector('#artifactSave');
  const deleteButton = dialog.querySelector('#artifactDelete');
  const currentFile = dialog.querySelector('#artifactCurrentFile');

  function artifact(id) {
    return (D.artifacts || []).find(item => String(item.id) === String(id));
  }

  function isFile(item) {
    return Boolean(item && String(item.url || '').startsWith('/api/attachments/'));
  }

  function feedback(row, message, kind = '') {
    const element = row.querySelector('[data-artifact-feedback]');
    if (!element) return;
    element.textContent = message;
    element.className = 'artifact-feedback' + (kind ? ' ' + kind : '');
  }

  function formFeedback(message, kind = '') {
    const element = dialog.querySelector('#artifactFormFeedback');
    element.textContent = message;
    element.className = 'form-feedback' + (kind ? ' ' + kind : '');
  }

  function renderCurrentDepartment() {
    if (location.hash.startsWith('#dept/')) window.dispatchEvent(new Event('hashchange'));
  }

  function applyItem(item) {
    if (!Array.isArray(D.artifacts)) D.artifacts = [];
    const index = D.artifacts.findIndex(current => String(current.id) === String(item.id));
    if (index === -1) D.artifacts.unshift(item);
    else D.artifacts.splice(index, 1, item);
  }

  async function request(path, options) {
    const response = await fetch(path, options);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || `Ошибка запроса: ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function setBusy(busy) {
    saving = busy;
    form.setAttribute('aria-busy', String(busy));
    form.querySelectorAll('button,input,textarea').forEach(control => { control.disabled = busy; });
  }

  function openDialog(item, dept) {
    editingId = item ? item.id : null;
    currentDept = dept;
    returnFocus = document.activeElement;
    form.reset();
    formFeedback('');
    dialog.querySelector('#artifactDialogTitle').textContent = item ? 'Изменить артефакт' : 'Новый артефакт';
    dialog.querySelector('#artifactDialogMeta').textContent = 'Укажите внешнюю ссылку или прикрепите файл.';
    saveButton.textContent = item ? 'Сохранить изменения' : 'Добавить артефакт';
    deleteButton.hidden = !item;
    titleInput.value = item ? String(item.title || '') : '';
    urlInput.value = item && !isFile(item) ? String(item.url || '') : '';
    descriptionInput.value = item ? String(item.description || '') : '';
    currentFile.hidden = !isFile(item);
    currentFile.textContent = isFile(item)
      ? `Текущий файл: ${item.file_name || item.title}. Оставьте оба поля источника пустыми, чтобы сохранить его, или выберите новый файл.`
      : '';
    dialog.showModal();
    titleInput.focus();
  }

  function closeDialog() {
    if (saving) return;
    dialog.close();
    if (returnFocus && returnFocus.isConnected) returnFocus.focus();
  }

  async function removeArtifact(item, sourceButton) {
    if (!item || saving) return;
    if (!window.confirm(`Удалить артефакт «${item.title || 'Без названия'}»?${isFile(item) ? ' Файл также будет удалён.' : ''}`)) return;
    if (sourceButton) sourceButton.disabled = true;
    if (dialog.open) {
      setBusy(true);
      formFeedback('Удаляем…', 'busy');
    }
    try {
      await request(`/api/artifacts/${encodeURIComponent(item.id)}`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ version: item.version }),
      });
      if (Array.isArray(D.artifacts)) {
        const index = D.artifacts.findIndex(current => String(current.id) === String(item.id));
        if (index !== -1) D.artifacts.splice(index, 1);
      }
      if (dialog.open) {
        setBusy(false);
        closeDialog();
      }
      renderCurrentDepartment();
      loadArtifacts();
    } catch (error) {
      const message = error.status === 409
        ? 'Артефакт изменился в другом окне. Данные обновлены — повторите удаление.'
        : `Не удалось удалить: ${error.message}`;
      if (dialog.open) formFeedback(message, 'error');
      else {
        const row = sourceButton && sourceButton.closest('tr');
        if (row) feedback(row, message, 'error');
        if (sourceButton) sourceButton.disabled = false;
      }
      if (error.status === 409) loadArtifacts();
    } finally {
      if (dialog.open) setBusy(false);
    }
  }

  page.addEventListener('input', event => {
    const textarea = event.target.closest('[data-artifact-description]');
    if (!textarea) return;
    const row = textarea.closest('tr');
    const item = artifact(textarea.dataset.artifactDescription);
    const button = row.querySelector('[data-artifact-save]');
    button.disabled = !item || textarea.value.trim() === String(item.description || '').trim();
    feedback(row, '');
  });

  page.addEventListener('click', async event => {
    const addButton = event.target.closest('[data-artifact-add]');
    if (addButton) {
      openDialog(null, addButton.dataset.artifactAdd);
      return;
    }
    const editButton = event.target.closest('[data-artifact-edit]');
    if (editButton) {
      const item = artifact(editButton.dataset.artifactEdit);
      if (item) openDialog(item, item.dept);
      return;
    }
    const removeButton = event.target.closest('[data-artifact-delete]');
    if (removeButton) {
      await removeArtifact(artifact(removeButton.dataset.artifactDelete), removeButton);
      return;
    }
    const button = event.target.closest('[data-artifact-save]');
    if (!button) return;
    const row = button.closest('tr');
    const textarea = row.querySelector('[data-artifact-description]');
    const item = artifact(button.dataset.artifactSave);
    if (!item || !item.version) {
      feedback(row, 'Обновите страницу перед сохранением описания.', 'error');
      return;
    }
    button.disabled = true;
    textarea.disabled = true;
    feedback(row, 'Сохраняем…', 'busy');
    try {
      const payload = await request(`/api/artifacts/${encodeURIComponent(item.id)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ description: textarea.value, version: item.version }),
      });
      Object.assign(item, payload.item);
      textarea.value = item.description || '';
      feedback(row, 'Описание сохранено.', 'success');
    } catch (error) {
      feedback(row, error.status === 409
        ? 'Описание изменилось в другом окне. Обновите страницу и повторите.'
        : `Не удалось сохранить: ${error.message}`, 'error');
      button.disabled = false;
    } finally {
      textarea.disabled = false;
    }
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving) return;
    const item = editingId ? artifact(editingId) : null;
    const title = titleInput.value.trim();
    const url = urlInput.value.trim();
    const description = descriptionInput.value;
    const file = fileInput.files[0];
    if (!title) {
      formFeedback('Укажите название артефакта.', 'error');
      titleInput.focus();
      return;
    }
    if (!url && !file && !isFile(item)) {
      formFeedback('Добавьте ссылку или выберите файл.', 'error');
      urlInput.focus();
      return;
    }
    if (file && file.size > maxFileBytes) {
      formFeedback('Файл превышает ограничение 20 МБ.', 'error');
      return;
    }

    setBusy(true);
    formFeedback(file ? 'Загружаем файл и сохраняем…' : 'Сохраняем…', 'busy');
    try {
      let payload;
      if (file) {
        const params = new URLSearchParams({
          title, description, filename: file.name,
        });
        let path;
        let method;
        if (item) {
          params.set('version', String(item.version));
          path = `/api/artifacts/${encodeURIComponent(item.id)}/files?${params}`;
          method = 'PUT';
        } else {
          params.set('dept', currentDept);
          path = `/api/artifacts/files?${params}`;
          method = 'POST';
        }
        payload = await request(path, {
          method, headers: { 'Content-Type': 'application/octet-stream' }, body: file,
        });
      } else {
        payload = await request(item ? `/api/artifacts/${encodeURIComponent(item.id)}` : '/api/artifacts', {
          method: item ? 'PUT' : 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(item
            ? { title, url, description, version: item.version }
            : { dept: currentDept, title, url, description }),
        });
      }
      applyItem(payload.item);
      setBusy(false);
      closeDialog();
      renderCurrentDepartment();
      loadArtifacts();
    } catch (error) {
      formFeedback(error.status === 409
        ? 'Артефакт изменился в другом окне. Закройте карточку, обновите данные и повторите.'
        : `Не удалось сохранить: ${error.message}`, 'error');
      if (error.status === 409) loadArtifacts();
    } finally {
      if (dialog.open) setBusy(false);
    }
  });

  deleteButton.addEventListener('click', () => removeArtifact(artifact(editingId), deleteButton));
  dialog.querySelector('#artifactClose').addEventListener('click', closeDialog);
  dialog.querySelector('#artifactCancel').addEventListener('click', closeDialog);
  dialog.addEventListener('cancel', event => {
    if (saving) event.preventDefault();
    else {
      event.preventDefault();
      closeDialog();
    }
  });

  async function loadArtifacts() {
    try {
      const response = await fetch('/api/artifacts');
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !Array.isArray(payload.items)) return;
      maxFileBytes = Number(payload.max_file_bytes) || maxFileBytes;
      if (Array.isArray(D.artifacts)) D.artifacts.splice(0, D.artifacts.length, ...payload.items);
      else D.artifacts = payload.items;
      renderCurrentDepartment();
    } catch (_) {
      // Статическая выгрузка остаётся доступной при временно недоступном API.
    }
  }

  loadArtifacts();
})();
