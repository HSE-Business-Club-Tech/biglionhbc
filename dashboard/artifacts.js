(function () {
  'use strict';
  const D = window.CLUB_DATA || {};
  const page = document.getElementById('deptPage');
  if (!page) return;

  function artifact(id) {
    return (D.artifacts || []).find(item => String(item.id) === String(id));
  }

  function feedback(row, message, kind = '') {
    const element = row.querySelector('[data-artifact-feedback]');
    element.textContent = message;
    element.className = 'artifact-feedback' + (kind ? ' ' + kind : '');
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
      const response = await fetch(`/api/artifacts/${encodeURIComponent(item.id)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ description: textarea.value, version: item.version }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const error = new Error(payload.error || `Ошибка запроса: ${response.status}`);
        error.status = response.status;
        throw error;
      }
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

  async function loadArtifacts() {
    try {
      const response = await fetch('/api/artifacts');
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !Array.isArray(payload.items)) return;
      if (Array.isArray(D.artifacts)) D.artifacts.splice(0, D.artifacts.length, ...payload.items);
      else D.artifacts = payload.items;
      if (location.hash.startsWith('#dept/')) window.dispatchEvent(new Event('hashchange'));
    } catch (_) {
      // Статическая выгрузка остаётся доступной при временно недоступном API.
    }
  }

  loadArtifacts();
})();
