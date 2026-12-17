(function () {
  'use strict';

  const KIND = {
    open: 'Открытый ивент', closed: 'Закрытый ивент', partner: 'Партнёрский ивент',
    masterclass: 'Мастер-класс', leads: 'Планёрка лидов', team: 'Общекомандная планёрка',
    admin: 'Встреча с администрацией', interview: 'Собеседование', partner_call: 'Партнёрский звонок',
    trip: 'Поездка', one_on_one: '1-1', zk: 'Закрытый ивент', forum: 'Форум',
  };
  const ICONS = {
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18M8 14h.01M12 14h.01M16 14h.01M8 18h.01M12 18h.01"/>',
    channel: '<path d="M21 4 3 11l6 2 2 7 3-5 7-11Z"/><path d="m9 13 12-9"/>',
    messages: '<path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z"/><path d="M8 9h8M8 13h5"/>',
    review: '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
    residents: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0M18 3l2 2 3-3"/>',
    team: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  };
  const nf = new Intl.NumberFormat('ru-RU');
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const dayKey = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  const asDate = value => {
    if (!value) return null;
    const date = new Date(String(value).length === 10 ? `${value}T12:00:00` : value);
    return Number.isNaN(date.getTime()) ? null : date;
  };
  const number = value => {
    const parsed = Number(String(value ?? '').replace(/\s/g, '').replace(',', '.'));
    return Number.isFinite(parsed) ? parsed : null;
  };
  const signed = value => `${value > 0 ? '+' : value < 0 ? '−' : ''}${nf.format(Math.abs(value))}`;
  const formatDate = (date, withTime = false) => new Intl.DateTimeFormat('ru-RU', withTime
    ? { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }
    : { day: 'numeric', month: 'long' }).format(date);

  function icon(name) {
    return `<span class="overview-card-icon" aria-hidden="true"><svg viewBox="0 0 24 24">${ICONS[name]}</svg></span>`;
  }

  function card({ title, subtitle, iconName, href, className = '', body }) {
    return `<a class="card overview-card ${className}" href="${esc(href)}">
      <div class="overview-card-head"><div class="overview-card-title">${icon(iconName)}<div><h3>${esc(title)}</h3>${subtitle ? `<span class="overview-card-kicker">${esc(subtitle)}</span>` : ''}</div></div><span class="overview-card-link" aria-hidden="true">→</span></div>
      ${body}
    </a>`;
  }

  function calendarItems(data) {
    const meetings = (data.meetings || []).filter(item => item.status !== 'cancelled' && item.start).map(item => ({
      id: item.uid || item.id, title: item.title, start: item.start, kind: item.kind || 'team', strategic: false,
    }));
    const events = (data.events || []).filter(item => item.date && !['held', 'cancelled'].includes(item.status)).map(item => ({
      id: item.id, title: item.title, start: `${item.date}T12:00:00`, kind: item.kind, strategic: true,
    }));
    const seen = new Set();
    return meetings.concat(events).filter(item => asDate(item.start)).sort((a, b) => asDate(a.start) - asDate(b.start)).filter(item => {
      const key = `${dayKey(asDate(item.start))}|${String(item.title).trim().toLocaleLowerCase('ru-RU')}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }

  function eventList(items, emptyText, today = false) {
    if (!items.length) return `<p class="overview-empty">${esc(emptyText)}</p>`;
    return `<ul class="overview-event-list">${items.map(item => {
      const date = asDate(item.start);
      const label = today
        ? (item.strategic ? 'сегодня' : formatDate(date, true).split(', ').pop())
        : formatDate(date, !item.strategic);
      return `<li><span class="overview-event-date">${esc(label)}</span><div><strong class="overview-event-title">${esc(item.title)}</strong><span class="overview-event-kind">${esc(KIND[item.kind] || 'Встреча')}</span></div></li>`;
    }).join('')}</ul>`;
  }

  function metricSeries(data, needle) {
    return (data.metrics || []).filter(item => String(item.name || '').toLocaleLowerCase('ru-RU').includes(needle))
      .map(item => ({ ...item, date: asDate(/^\d{4}-\d{2}-\d{2}$/.test(item.period || '') ? item.period : null), numeric: number(item.value) }))
      .filter(item => item.date && item.numeric !== null).sort((a, b) => a.date - b.date);
  }

  function channelMetric(data, needle, label, fallbackKr = null) {
    const series = metricSeries(data, needle);
    const latest = series.at(-1);
    if (!latest) {
      const kr = fallbackKr && data.objectives?.flatMap(objective => objective.krs || []).find(item => item.id === fallbackKr);
      const value = kr && number(kr.current) !== null ? `${nf.format(number(kr.current))}${kr.unit ? ` ${kr.unit}` : ''}` : '—';
      const note = kr ? 'База по стратегии · динамики нет' : 'Нет датированных срезов';
      return { label, value, delta: '', note };
    }
    const threshold = new Date(latest.date); threshold.setDate(threshold.getDate() - 7);
    const previous = series.filter(item => item.date <= threshold).at(-1);
    const difference = previous ? latest.numeric - previous.numeric : null;
    return {
      label,
      value: `${nf.format(latest.numeric)}${latest.unit ? ` ${latest.unit}` : ''}`,
      delta: difference === null ? '' : `<span class="overview-delta ${difference > 0 ? 'up' : difference < 0 ? 'down' : ''}">${signed(difference)} за неделю</span>`,
      note: difference === null ? `Срез ${formatDate(latest.date)} · нет значения неделю назад` : `Срез ${formatDate(latest.date)}`,
    };
  }

  function residentMetric(data) {
    const metrics = (data.metrics || []).filter(item => {
      const name = String(item.name || '').toLocaleLowerCase('ru-RU');
      return name.includes('резидент') && name.includes('активн') && number(item.value) !== null;
    }).sort((a, b) => String(b.updated_at || b.period || '').localeCompare(String(a.updated_at || a.period || '')));
    if (metrics.length) {
      const item = metrics[0];
      return { value: `${nf.format(number(item.value))}${item.unit ? ` ${item.unit}` : ''}`, note: `Актуальное количество · ${item.period || 'период не указан'}` };
    }
    const kr = data.objectives?.flatMap(objective => objective.krs || []).find(item => item.id === 'KR3.3');
    return {
      value: '—',
      note: kr && kr.current != null
        ? `Количество не заполнено · доля по стратегии ${nf.format(kr.current)}${kr.unit || ''}`
        : 'Количество не заполнено · добавьте метрику через /metric',
    };
  }

  function zkMessages(summary) {
    const stats = summary?.zk_messages;
    if (!stats?.connected) return { value: '—', delta: '', note: 'Чат Закрытого Клуба ещё не привязан' };
    const difference = stats.delta;
    return {
      value: nf.format(stats.current_week || 0),
      delta: difference === null || difference === undefined ? '' : `<span class="overview-delta ${difference > 0 ? 'up' : difference < 0 ? 'down' : ''}">${signed(difference)} к прошлой неделе</span>`,
      note: `${nf.format(stats.previous_week || 0)} за предыдущие 7 дней`,
    };
  }

  function render(data) {
    const root = document.getElementById('overviewSummary');
    if (!root || !data) return;
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const todayKey = dayKey(today);
    const items = calendarItems(data);
    const todayItems = items.filter(item => dayKey(asDate(item.start)) === todayKey);
    const upcoming = items.filter(item => ['open', 'closed', 'zk', 'masterclass'].includes(item.kind) && asDate(item.start) >= today).slice(0, 3);
    const subscribers = channelMetric(data, 'подпис', 'Подписчики', 'KR2.4');
    const views = channelMetric(data, 'просмотр', 'Просмотры');
    const messages = zkMessages(data.summary);
    const residents = residentMetric(data);
    const reviewCount = (data.tasks || []).filter(task => task.board === 'heads' && task.status === 'review').length;
    const team = data.summary?.team;

    const channelBody = `<div class="overview-channel-values">${[subscribers, views].map(item => `<div><span class="overview-channel-label">${esc(item.label)}</span><div class="overview-value">${esc(item.value)}</div>${item.delta}<p class="overview-note">${esc(item.note)}</p></div>`).join('')}</div>`;
    const metricBody = (value, note, delta = '') => `<div class="overview-value">${esc(value)}</div>${delta}<p class="overview-note">${esc(note)}</p>`;
    const plural = (count, forms) => {
      const mod100 = count % 100;
      const mod10 = count % 10;
      if (mod100 >= 11 && mod100 <= 14) return forms[2];
      if (mod10 === 1) return forms[0];
      if (mod10 >= 2 && mod10 <= 4) return forms[1];
      return forms[2];
    };
    root.innerHTML = [
      card({ title: 'Сегодня в календаре', subtitle: `${nf.format(todayItems.length)} ${plural(todayItems.length, ['событие', 'события', 'событий'])}`, iconName: 'calendar', href: '#events', className: 'feature', body: eventList(todayItems, 'На сегодня встреч и ивентов нет', true) }),
      card({ title: 'Ближайшие ивенты', subtitle: 'Открытые, закрытые и мастер-классы', iconName: 'calendar', href: '#activities', className: 'feature', body: eventList(upcoming, 'Датированных ивентов пока нет') }),
      card({ title: 'Telegram-канал', subtitle: 'Динамика за 7 дней', iconName: 'channel', href: '#dept/mkt', className: 'channel', body: channelBody }),
      card({ title: 'Сообщения в ЗК', subtitle: 'Последние 7 дней', iconName: 'messages', href: '#dept/zk', className: 'metric', body: metricBody(messages.value, messages.note, messages.delta) }),
      card({ title: 'На проверке у руководства', subtitle: 'Доска руководства', iconName: 'review', href: '#heads', className: 'metric', body: metricBody(nf.format(reviewCount), `${plural(reviewCount, ['задача', 'задачи', 'задач'])} в статусе «На проверке»`) }),
      card({ title: 'Активные резиденты ЗК', subtitle: 'Текущий показатель', iconName: 'residents', href: '#dept/zk', className: 'metric half', body: metricBody(residents.value, residents.note) }),
      card({ title: 'Активная команда', subtitle: 'Без ушедших в архив', iconName: 'team', href: '#team', className: 'metric half', body: metricBody(team ? nf.format(team.active) : '—', team ? `${nf.format(team.tasks)} ${plural(team.tasks, ['бомбит', 'бомбят', 'бомбят'])} задачи · ${nf.format(Math.max(0, team.active - team.tasks))} на холде` : 'Состав команды обновляется') }),
    ].join('');
  }

  window.OverviewSummary = { render };
})();
