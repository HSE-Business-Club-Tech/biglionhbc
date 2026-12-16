/* Карта аэропорта использует тот же window.CLUB_DATA, что и остальной дашборд. */
(function () {
  'use strict';
  const D = window.CLUB_DATA;
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const dept = Object.fromEntries(D.departments.map(item => [item.id, item]));
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const shortDate = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short' });
  const fullDate = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
  const colors = {
    lead: '#dce8f7', event: '#7dd3fc', sp: '#a5b4fc', mkt: '#f0abfc', brand: '#fda4af',
    prod: '#fcd34d', it: '#67e8f9', admin: '#a8bdd2', hr: '#86efac', zk: '#c4b5fd'
  };
  const fallbackColors = ['#7dd3fc', '#a5b4fc', '#f0abfc', '#fda4af', '#fcd34d', '#67e8f9', '#a8bdd2', '#86efac', '#c4b5fd', '#dce8f7'];
  const statusNames = { backlog: 'Бэклог', todo: 'К работе', doing: 'В работе', review: 'На проверке' };
  const active = task => !['done', 'cancelled'].includes(task.status);
  const activeTasks = () => D.tasks.filter(active);
  const datedTasks = () => activeTasks().filter(task => task.due).sort((a, b) => a.due.localeCompare(b.due) || a.id.localeCompare(b.id));
  const daysLeft = iso => Math.round((new Date(iso.slice(0, 10) + 'T00:00:00') - today) / 86400000);
  const dateLabel = iso => shortDate.format(new Date(iso.slice(0, 10) + 'T00:00:00'));
  const departmentName = task => task.board === 'heads' ? `Руководство · ${streamName(task.stream)}` : (dept[task.dept]?.name || task.dept || 'Без направления');
  const streamName = code => D.streams.find(item => item.id === code)?.name || code || 'Общие задачи';
  const photoOf = item => item.lead_photo || item.leadPhoto || item.photo || '';
  const memberCount = item => {
    const value = item.member_count ?? item.members_count ?? (Array.isArray(item.members) ? item.members.length : item.members);
    return value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value)) && Number(value) >= 0 ? Number(value) : null;
  };
  const initials = name => String(name || '—').trim().split(/\s+/).slice(0, 2).map(part => part.charAt(0)).join('').toUpperCase() || '—';

  function planeSvg() {
    return '<svg class="plane-svg" viewBox="0 0 140 90" aria-hidden="true"><path fill="currentColor" d="M66 7c0-4 8-4 8 0l3 31 43 24v8l-42-12 1 18 12 8v5l-17-4h-8l-17 4v-5l12-8 1-18-42 12v-8l43-24z"/><path fill="rgba(10,35,66,.35)" d="M69 9h2l2 31-3 35-3-35z"/><path fill="rgba(255,255,255,.55)" d="M35 57l28-16 1 5-25 16zm70 0L77 41l-1 5 25 16z"/></svg>';
  }
  function vehicleSvg() {
    return '<svg viewBox="0 0 34 20" aria-hidden="true"><path fill="currentColor" d="M2 7h19v8H2z"/><path fill="currentColor" d="M20 3h8l4 6v6h-12z"/><path fill="#102b4c" d="M23 5h4l3 4h-7z"/><rect x="5" y="4" width="11" height="4" rx="1" fill="#f5f8fc"/><circle cx="8" cy="16" r="3" fill="#102b4c"/><circle cx="26" cy="16" r="3" fill="#102b4c"/></svg>';
  }
  function towerPreview() {
    const tasks = datedTasks();
    return `<div class="tower-preview" aria-hidden="true"><div class="tower-preview-title"><strong>Ближайшие дедлайны</strong><span class="tag num">${tasks.length}</span></div>${tasks.length ? `<ol>${tasks.slice(0, 3).map(task => `<li><time>${esc(dateLabel(task.due))}</time><span>${esc(task.title)}</span></li>`).join('')}</ol>${tasks.length > 3 ? `<p class="more">Открыть весь реестр · ещё ${tasks.length - 3}</p>` : '<p class="more">Открыть весь реестр</p>'}` : '<p class="more">Активных задач со сроком нет</p>'}</div>`;
  }

  const trafficMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  let trafficAnimations = [];
  const vehiclePose = (x, y, rotation) => `translate(${x}px,${y}px) translate(-50%,-50%) rotate(${rotation}deg)`;
  function syncTrafficMotion() {
    trafficAnimations.forEach(({ animation, stillTime }) => {
      if (trafficMotion.matches) {
        animation.pause();
        animation.currentTime = stillTime;
      } else {
        animation.play();
      }
    });
  }

  function renderAirportTraffic(tasks) {
    const scene = document.querySelector('.airport-scene');
    const roads = $('airportServiceRoads');
    const vehicles = $('airportVehicles');
    trafficAnimations = [];
    if (!scene || !roads || !vehicles) return;
    const sceneRect = scene.getBoundingClientRect();
    const gateRects = [...document.querySelectorAll('.airport-gate')].map(gate => {
      const rect = gate.getBoundingClientRect();
      return { left: rect.left - sceneRect.left, right: rect.right - sceneRect.left };
    });
    if (gateRects.length !== D.departments.length) return;
    const gaps = Array.from({ length: 4 }, (_, index) => (gateRects[index].right + gateRects[index + 1].left) / 2);
    const towerRect = $('controlTower').getBoundingClientRect();
    const tower = {
      left: towerRect.left - sceneRect.left,
      right: towerRect.right - sceneRect.left,
      center: towerRect.left + towerRect.width / 2 - sceneRect.left
    };
    const laneY = 480;
    const roadParts = ['<span class="service-road mid"></span>'];
    gaps.forEach(x => {
      roadParts.push(`<span class="service-road vertical" style="left:${x}px"></span>`);
    });
    roadParts.push(`<span class="service-road lower" style="left:44px;width:${Math.max(0, tower.left - 50)}px"></span>`);
    roadParts.push(`<span class="service-road lower" style="left:${tower.right + 6}px;width:${Math.max(0, scene.clientWidth - tower.right - 50)}px"></span>`);
    roads.innerHTML = roadParts.join('');

    const configs = [];
    D.departments.forEach((item, index) => {
      const own = tasks.filter(task => task.dept === item.id);
      const count = Math.ceil(own.length / 3);
      const column = index % 5;
      const row = Math.floor(index / 5);
      const laneX = gaps[Math.min(column, gaps.length - 1)] + (row === 0 ? -10 : 10);
      const targetY = row === 0 ? 73 : 297;
      const leftSide = laneX < tower.center;
      const startX = leftSide ? tower.left - 22 : tower.right + 22;
      const horizontal = Math.abs(startX - laneX);
      const vertical = laneY - targetY;
      const color = colors[item.id] || fallbackColors[index % fallbackColors.length];
      for (let vehicleIndex = 0; vehicleIndex < count; vehicleIndex += 1) {
        configs.push({ item, index, own: own.length, vehicleIndex, count, laneX, targetY, startX, horizontal, vertical, leftSide, color });
      }
    });
    vehicles.innerHTML = configs.map((config, index) => `<div class="service-vehicle" data-traffic="${index}" data-dept="${esc(config.item.id)}" data-task-count="${config.own}" data-vehicle-index="${config.vehicleIndex}" style="--dept-color:${config.color}" aria-hidden="true">${vehicleSvg()}</div>`).join('');
    configs.forEach((config, index) => {
      const turn = config.horizontal / (config.horizontal + config.vertical) * 0.5;
      const outwardRotation = config.leftSide ? 180 : 0;
      const returnRotation = config.leftSide ? 0 : 180;
      const frames = [
        { offset: 0, transform: vehiclePose(config.startX, laneY, outwardRotation) },
        { offset: Math.max(0, turn - 0.000001), transform: vehiclePose(config.laneX, laneY, outwardRotation) },
        { offset: turn, transform: vehiclePose(config.laneX, laneY, -90) },
        { offset: 0.5, transform: vehiclePose(config.laneX, config.targetY, -90) },
        { offset: 0.500001, transform: vehiclePose(config.laneX, config.targetY, 90) },
        { offset: 1 - turn, transform: vehiclePose(config.laneX, laneY, 90) },
        { offset: 1 - turn + 0.000001, transform: vehiclePose(config.laneX, laneY, returnRotation) },
        { offset: 1, transform: vehiclePose(config.startX, laneY, returnRotation) }
      ];
      const duration = Math.max(12000, Math.round((config.horizontal + config.vertical) * 2 / 42 * 1000));
      const animation = vehicles.children[index].animate(frames, {
        duration,
        iterations: Infinity,
        iterationStart: (config.vehicleIndex / config.count + (config.index % 4) * 0.13) % 1
      });
      const stillTime = duration * (0.08 + 0.36 * (config.vehicleIndex + 1) / (config.count + 1));
      trafficAnimations.push({ animation, stillTime });
    });
    $('airportTrafficNote').textContent = `1 машинка ≈ 3 активные задачи · всего ${configs.length}`;
    syncTrafficMotion();
  }

  function renderTower() {
    if (!$('airportGates')) return;
    const tasks = activeTasks();
    const deadlines = datedTasks();
    const overdue = deadlines.filter(task => daysLeft(task.due) < 0);
    const projects = tasks.filter(task => task.kind === 'project');
    const counts = D.departments.map(item => memberCount(item)).filter(value => value !== null);
    const maxMembers = counts.length ? Math.max(...counts) : null;
    $('towerSummary').innerHTML = [
      ['Активные задачи', tasks.length, `${D.departments.length} направлений на карте`, ''],
      ['Стратегические проекты', projects.length, 'в работе и в бэклоге', ''],
      ['Задачи со сроком', deadlines.length, 'открыть общий реестр', ''],
      ['Просрочено', overdue.length, overdue.length ? 'требуют внимания вышки' : 'просроченных сроков нет', overdue.length ? 'alert' : '']
    ].map(([label, value, note, cls]) => `<div class="card tower-stat ${cls}"><div class="label">${label}</div><div class="value num">${value}</div><div class="note">${note}</div></div>`).join('');

    $('airportGates').innerHTML = D.departments.map((item, index) => {
      const own = tasks.filter(task => task.dept === item.id);
      const ownProjects = own.filter(task => task.kind === 'project');
      const members = memberCount(item);
      const scale = counts.length === D.departments.length && members !== null && maxMembers ? (0.88 + 0.28 * members / maxMembers).toFixed(3) : '1';
      const color = colors[item.id] || fallbackColors[index % fallbackColors.length];
      const photo = photoOf(item);
      const safeId = esc(item.id);
      return `<div class="airport-gate" data-gate="${safeId}" style="--dept-color:${color};--plane-scale:${scale}">
        <span class="gate-stand" aria-hidden="true"></span>
        <a class="terminal" href="#dept/${safeId}" aria-label="Открыть направление ${esc(item.name)}">${esc(item.name)}</a>
        <a class="airport-plane" href="#dept/${safeId}" data-plane="${safeId}" aria-label="${esc(item.name)}: ${own.length} активных задач, ${ownProjects.length} проектов. Открыть направление">${planeSvg()}<span class="plane-name">${esc(item.name)}</span></a>
        <div class="airport-tooltip" aria-hidden="true"><div class="lead-line"><span class="lead-avatar">${photo ? `<img src="${esc(photo)}" alt="">` : esc(initials(item.lead))}</span><span><small>Лид направления</small><strong>${esc(item.lead || 'Не указан')}</strong></span></div><div class="tooltip-direction">${esc(item.name)}</div><div class="tooltip-stats"><span><b class="num">${own.length}</b><br>активных задач</span><span><b class="num">${ownProjects.length}</b><br>проектов</span>${members !== null ? `<span><b class="num">${members}</b><br>участников</span>` : ''}</div></div>
      </div>`;
    }).join('');
    $('towerPreview').innerHTML = towerPreview();
    $('airportFleetNote').textContent = counts.length === D.departments.length
      ? 'Размер самолёта отражает численность команды.'
      : 'Сейчас самолёты одинаковые: численность команд ещё не заполнена.';
    renderAirportTraffic(tasks);
  }

  function deadlineCard(task) {
    const left = daysLeft(task.due);
    const overdue = left < 0;
    const relative = overdue ? `просрочено на ${Math.abs(left)} дн.` : left === 0 ? 'сегодня' : left === 1 ? 'завтра' : `через ${left} дн.`;
    const target = task.board === 'heads' ? 'heads' : `dept/${task.dept}`;
    return `<a class="card deadline-card ${overdue ? 'overdue' : ''}" href="#${esc(target)}" data-deadline-dept="${esc(task.dept || '')}">
      <time class="deadline-date num" datetime="${esc(task.due)}">${esc(dateLabel(task.due))}<small>${esc(relative)}</small></time>
      <div><div class="deadline-title">${esc(task.title)}</div><div class="deadline-tags"><span class="tag dept">${esc(departmentName(task))}</span><span class="tag">${esc(statusNames[task.status] || task.status)}</span>${task.kind === 'project' ? '<span class="tag k-project">Проект</span>' : ''}</div></div>
      <div class="deadline-owner">${task.owner ? `Ответственный: ${esc(task.owner)}` : 'Ответственный не назначен'}</div><span class="deadline-arrow" aria-hidden="true">›</span>
    </a>`;
  }
  function renderDeadlines() {
    if (!$('deadlineList')) return;
    const tasks = datedTasks();
    const selected = $('deadlineDept').value || 'all';
    const filtered = selected === 'all' ? tasks : tasks.filter(task => task.dept === selected);
    const overdue = tasks.filter(task => daysLeft(task.due) < 0).length;
    const next14 = tasks.filter(task => daysLeft(task.due) >= 0 && daysLeft(task.due) <= 14).length;
    $('deadlineSummary').innerHTML = [
      ['Все активные сроки', tasks.length, `${activeTasks().filter(task => !task.due).length} задач без даты`],
      ['Просрочено', overdue, 'сначала сверить их статус'],
      ['Ближайшие 14 дней', next14, 'включая сегодняшние']
    ].map(([label, value, note]) => `<div class="card tower-stat"><div class="label">${label}</div><div class="value num">${value}</div><div class="note">${note}</div></div>`).join('');
    $('deadlineCount').textContent = `${filtered.length} из ${tasks.length} · сортировка по дате`;
    $('deadlineList').innerHTML = filtered.length ? filtered.map(deadlineCard).join('') : '<div class="card empty">В выбранном направлении нет активных задач со сроком.</div>';
  }
  function setupDeadlines() {
    if (!$('deadlineDept')) return;
    $('deadlineDept').innerHTML = '<option value="all">Все направления</option>' + D.departments.map(item => `<option value="${esc(item.id)}">${esc(item.name)}</option>`).join('');
    $('deadlineDept').addEventListener('change', renderDeadlines);
  }
  function route() {
    const hash = location.hash.replace('#', '') || 'overview';
    if (hash === 'tower') renderTower();
    if (hash === 'deadlines') renderDeadlines();
    if (hash === 'tower' || hash === 'deadlines') {
      document.querySelectorAll('#tabs a').forEach(link => {
        const on = link.dataset.v === 'tower';
        link.classList.toggle('on', on);
        link.setAttribute('aria-current', on ? 'page' : 'false');
      });
    }
  }
  setupDeadlines();
  trafficMotion.addEventListener('change', syncTrafficMotion);
  const airportScene = document.querySelector('.airport-scene');
  if (airportScene && 'ResizeObserver' in window) {
    let resizeFrame = 0;
    new ResizeObserver(() => {
      cancelAnimationFrame(resizeFrame);
      resizeFrame = requestAnimationFrame(() => {
        if (location.hash === '#tower') renderTower();
      });
    }).observe(airportScene);
  }
  window.addEventListener('hashchange', route);
  window.addEventListener('focus', route);
  route();
})();
