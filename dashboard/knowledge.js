(function () {
  'use strict';
  const D = window.CLUB_DATA || {};
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  let items = Array.isArray(D.knowledge) ? D.knowledge.slice() : [];
  let directions = [];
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

  function directionName(code) {
    return directions.find(item => item.code === code)?.name || code || 'Все направления';
  }

  function renderDirections() {
    const filterValue = $('knowledgeDeptFilter').value;
    const formValue = $('knowledgeDept').value;
    $('knowledgeDeptFilter').innerHTML = '<option value="">Все направления</option>' + directions.map(item => `<option value="${esc(item.code)}">${esc(item.name)}</option>`).join('');
    $('knowledgeDept').innerHTML = '<option value="">Общий материал Клуба</option>' + directions.map(item => `<option value="${esc(item.code)}">${esc(item.name)}</option>`).join('');
    $('knowledgeDeptFilter').value = directions.some(item => item.code === filterValue) ? filterValue : '';
    $('knowledgeDept').value = directions.some(item => item.code === formValue) ? formValue : '';
  }

  function renderCategories() {
    const selected = $('knowledgeCategoryFilter').value;
    const categories = [...new Set(items.map(item => item.category).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'ru'));
    $('knowledgeCategoryFilter').innerHTML = '<option value="">Все категории</option>' + categories.map(item => `<option value="${esc(item)}">${esc(item)}</option>`).join('');
    $('knowledgeCategoryFilter').value = categories.includes(selected) ? selected : '';
  }

  function filteredItems() {
    const needle = $('knowledgeSearch').value.trim().toLocaleLowerCase('ru');
    const category = $('knowledgeCategoryFilter').value;
    const dept = $('knowledgeDeptFilter').value;
    const state = $('knowledgeStateFilter').value;
    return items.filter(item => {
      if (category && item.category !== category) return false;
      if (dept && item.dept !== dept) return false;
      if (state && (item.state || 'active') !== state) return false;
      if (!needle) return true;
      return [item.question, item.content, item.category, item.source, directionName(item.dept), ...(item.links || [])]
        .join(' ').toLocaleLowerCase('ru').includes(needle);
    });
  }

  function card(item) {
    const archived = item.state === 'archive';
    const links = (item.links || []).length;
    return `<button type="button" class="knowledge-card${archived ? ' archived' : ''}" data-knowledge-id="${esc(item.id)}" aria-label="Открыть материал: ${esc(item.question)}">
      <span class="knowledge-card-top"><span class="knowledge-tag">${esc(item.category || 'Без категории')}</span>${archived ? '<span class="knowledge-tag neutral">Архив</span>' : ''}</span>
      <h3>${esc(item.question)}</h3><p class="knowledge-card-content">${esc(item.content)}</p>
      <span class="knowledge-card-foot"><span>${esc(directionName(item.dept))}</span>${item.source ? `<span>· ${esc(item.source)}</span>` : ''}${links ? `<span>· ссылок: ${links}</span>` : ''}</span>
    </button>`;
  }

  function render() {
    renderCategories();
    const visible = filteredItems();
    $('knowledgeSummary').textContent = `${visible.length} из ${items.length} материалов`;
    $('knowledgeList').innerHTML = visible.length ? visible.map(card).join('') : '<div class="knowledge-empty"><h3>Материалы не найдены</h3><p>Измените запрос или фильтры, либо добавьте первый материал в базу знаний.</p></div>';
  }

  function applyPayload(payload) {
    if (Array.isArray(payload.items)) items = payload.items;
    if (Array.isArray(payload.directions)) directions = payload.directions;
    D.knowledge = items;
    renderDirections();
    render();
  }

  async function loadKnowledge(options = {}) {
    if (loading) return;
    loading = true;
    $('knowledgeRefresh').disabled = true;
    if (!options.silent) feedback('knowledgeFeedback', 'Обновляем базу знаний…', 'busy');
    try {
      const payload = await request('/api/knowledge');
      applyPayload(payload);
      loaded = true;
      $('knowledgeAdd').disabled = false;
      if (!options.silent) feedback('knowledgeFeedback', `База знаний обновлена · ${items.length} материалов`, 'success');
    } catch (error) {
      feedback('knowledgeFeedback', `Не удалось обновить базу знаний: ${error.message} Показаны данные последней выгрузки.`, 'error');
    } finally {
      loading = false;
      $('knowledgeRefresh').disabled = false;
    }
  }

  function safeUrl(value) {
    try {
      const url = new URL(value);
      return ['http:', 'https:'].includes(url.protocol) ? url.href : '';
    } catch (_) { return ''; }
  }

  function renderLinkPreview(item) {
    const links = (item?.links || []).map(safeUrl).filter(Boolean);
    $('knowledgeLinkPreview').innerHTML = links.length ? `<strong>Ссылки в текущей версии</strong><ul class="knowledge-detail-links">${links.map(link => `<li><a href="${esc(link)}" target="_blank" rel="noopener">${esc(link)}</a></li>`).join('')}</ul>` : '';
  }

  function openEditor(item = null) {
    if (!item && !loaded) {
      feedback('knowledgeFeedback', 'Дождитесь загрузки живой базы или нажмите «Обновить».', 'error');
      return;
    }
    selectedId = item?.id || null;
    $('knowledgeDialogTitle').textContent = item ? 'Карточка материала' : 'Новый материал';
    $('knowledgeDialogMeta').textContent = item ? `${item.id} · общая база Клуба` : 'Материал станет доступен дашборду и Telegram-боту';
    $('knowledgeVersion').value = item?.version || '';
    $('knowledgeCategory').value = item?.category || '';
    $('knowledgeQuestion').value = item?.question || '';
    $('knowledgeContent').value = item?.content || '';
    renderDirections();
    $('knowledgeDept').value = item?.dept || '';
    $('knowledgeSource').value = item?.source || '';
    $('knowledgeLinks').value = (item?.links || []).join('\n');
    $('knowledgeState').value = item?.state === 'archive' ? 'archive' : 'active';
    $('knowledgeStateField').hidden = !item;
    $('knowledgeSave').textContent = item ? 'Сохранить изменения' : 'Добавить материал';
    renderLinkPreview(item);
    feedback('knowledgeFormFeedback', '');
    if (!$('knowledgeDialog').open) $('knowledgeDialog').showModal();
    $('knowledgeDialog').querySelector('.calendar-dialog-body').scrollTop = 0;
    requestAnimationFrame(() => $('knowledgeCategory').focus());
  }

  function closeEditor() {
    if (saving) return;
    if ($('knowledgeDialog').open) $('knowledgeDialog').close();
    selectedId = null;
  }

  function values() {
    return {
      category: $('knowledgeCategory').value,
      question: $('knowledgeQuestion').value,
      content: $('knowledgeContent').value,
      dept: $('knowledgeDept').value,
      source: $('knowledgeSource').value,
      links: $('knowledgeLinks').value.split('\n').map(item => item.trim()).filter(Boolean),
    };
  }

  async function save(event) {
    event.preventDefault();
    if (saving) return;
    const existing = items.find(item => item.id === selectedId);
    const payload = values();
    if (!payload.question.trim() || !payload.content.trim()) {
      feedback('knowledgeFormFeedback', 'Заполните название и содержание материала.', 'error');
      return;
    }
    saving = true;
    $('knowledgeSave').disabled = true;
    feedback('knowledgeFormFeedback', 'Сохраняем материал…', 'busy');
    try {
      if (existing) {
        payload.version = Number($('knowledgeVersion').value);
        payload.state = $('knowledgeState').value;
      }
      const result = await request(existing ? `/api/knowledge/${encodeURIComponent(existing.id)}` : '/api/knowledge', {
        method: existing ? 'PUT' : 'POST', body: JSON.stringify(payload),
      });
      const index = items.findIndex(item => item.id === result.item.id);
      if (index === -1) items.unshift(result.item);
      else items[index] = result.item;
      D.knowledge = items;
      saving = false;
      $('knowledgeSave').disabled = false;
      closeEditor();
      render();
      feedback('knowledgeFeedback', result.item.state === 'archive' ? 'Материал сохранён и переведён в архив.' : 'Материал сохранён в общей базе знаний.', 'success');
    } catch (error) {
      const message = error.status === 409 ? 'Материал уже изменился в другом окне. Закройте карточку, обновите базу и откройте её снова.' : error.message;
      feedback('knowledgeFormFeedback', message, 'error');
      saving = false;
      $('knowledgeSave').disabled = false;
    }
  }

  $('knowledgeAdd').addEventListener('click', () => openEditor());
  $('knowledgeRefresh').addEventListener('click', () => loadKnowledge());
  ['knowledgeSearch', 'knowledgeCategoryFilter', 'knowledgeDeptFilter', 'knowledgeStateFilter'].forEach(id => {
    $(id).addEventListener(id === 'knowledgeSearch' ? 'input' : 'change', render);
  });
  $('knowledgeList').addEventListener('click', event => {
    const button = event.target.closest('[data-knowledge-id]');
    if (!button) return;
    const item = items.find(entry => entry.id === button.dataset.knowledgeId);
    if (item) openEditor(item);
  });
  $('knowledgeForm').addEventListener('submit', save);
  $('knowledgeClose').addEventListener('click', closeEditor);
  $('knowledgeCancel').addEventListener('click', closeEditor);
  $('knowledgeDialog').addEventListener('cancel', event => {
    if (saving) event.preventDefault();
    else selectedId = null;
  });
  window.addEventListener('hashchange', () => {
    if (location.hash === '#knowledge') loadKnowledge({ silent: loaded });
  });

  directions = (D.directions || D.departments || []).map(item => ({
    code: item.code || item.id, name: item.name,
  })).filter(item => item.code && item.name);
  renderDirections();
  render();
  loadKnowledge({ silent: location.hash !== '#knowledge' });
})();
