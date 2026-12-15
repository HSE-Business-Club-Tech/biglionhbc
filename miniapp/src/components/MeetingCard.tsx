import { useState } from 'react'
import { CalendarDays, ChevronDown, ExternalLink, Users } from 'lucide-react'
import { ApiError, saveFollowup } from '../lib/api'
import type { FollowupSaveResponse, Meeting } from '../types'

const CLOSURE_LABELS = {
  neutral: 'Запланирована',
  yellow: 'Ждёт итогов',
  green: 'Замкнута',
  red: 'Итоги просрочены',
} as const

const FOLLOWUP_LABELS = {
  draft: 'Черновик',
  ready: 'Готов к доставке',
  partial: 'Доставлен частично',
  delivered: 'Доставлен',
  error: 'Ошибка доставки',
} as const

const INVITATION_LABELS: Record<string, string> = {
  sent: 'Приглашение отправлено',
  missing_email: 'Нет email',
  error: 'Ошибка отправки',
}

function formatMeetingDate(meeting: Meeting) {
  if (!meeting.start) return 'Дата и время не указаны'
  const start = new Date(meeting.start)
  if (Number.isNaN(start.getTime())) return meeting.start
  const date = new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit',
  }).format(start)
  if (!meeting.end) return date
  const end = new Date(meeting.end)
  if (Number.isNaN(end.getTime())) return date
  return `${date} — ${new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' }).format(end)}`
}

interface MeetingCardProps {
  meeting: Meeting
  expanded: boolean
  onToggle: () => void
  onSaved: (result: FollowupSaveResponse) => void
  onConflict: () => void
}

export function MeetingCard({ meeting, expanded, onToggle, onSaved, onConflict }: MeetingCardProps) {
  const followup = meeting.followup
  const [summary, setSummary] = useState(followup?.summary || '')
  const [decisions, setDecisions] = useState((followup?.decisions || []).join('\n'))
  const [tasks, setTasks] = useState((followup?.tasks || []).join('\n'))
  const [state, setState] = useState<'draft' | 'ready'>(followup?.state === 'draft' ? 'draft' : 'ready')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const detailsId = `meeting-${meeting.uid}-details`

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    setSaving(true)
    setError('')
    try {
      const result = await saveFollowup(meeting.uid, {
        version: followup?.version || 0,
        summary: summary.trim(),
        decisions: decisions.split('\n').map((item) => item.trim()).filter(Boolean),
        tasks: tasks.split('\n').map((item) => item.trim()).filter(Boolean),
        state,
      })
      onSaved(result)
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setError('Итоги уже изменились в другом интерфейсе. Загружаем актуальную версию.')
        onConflict()
      } else {
        setError(caught instanceof Error ? caught.message : 'Не удалось сохранить итоги.')
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <article className={`meeting-card closure-${meeting.closure_state}`}>
      <button
        type="button"
        className="meeting-open"
        aria-expanded={expanded}
        aria-controls={detailsId}
        onClick={onToggle}
      >
        <span className="meeting-open-content">
          <span className="meeting-card-topline">
            <span className="task-id">{meeting.uid}</span>
            <span className={`closure-badge closure-${meeting.closure_state}`}>
              {meeting.status === 'cancelled' ? 'Отменена' : CLOSURE_LABELS[meeting.closure_state]}
            </span>
          </span>
          <strong>{meeting.title}</strong>
          <span className="meeting-date"><CalendarDays size={15} />{formatMeetingDate(meeting)}</span>
          <span className="meeting-date"><Users size={15} />{meeting.participants.length ? meeting.participants.join(', ') : 'Участники не указаны'}</span>
        </span>
        <ChevronDown className={expanded ? 'meeting-chevron is-expanded' : 'meeting-chevron'} size={20} />
      </button>

      {expanded && (
        <div className="meeting-details" id={detailsId}>
          <div className="meeting-meta-grid">
            <section className="detail-block">
              <h3>Участники и приглашения</h3>
              {meeting.invitations.length ? (
                <ul className="detail-list">
                  {meeting.invitations.map((item) => (
                    <li key={item.handle}>
                      <span>{item.name || item.handle}</span>
                      <small className={item.state === 'sent' ? 'ok-text' : 'warning-text'}>
                        {INVITATION_LABELS[item.state] || item.state}{item.error ? ` · ${item.error}` : ''}
                      </small>
                    </li>
                  ))}
                </ul>
              ) : <p>Участники не указаны.</p>}
              {meeting.calendar_url && (
                <a className="secondary-link" href={meeting.calendar_url} target="_blank" rel="noreferrer">
                  Открыть событие календаря <ExternalLink size={15} />
                </a>
              )}
              {meeting.calendar_error && <p className="warning-text">Календарь: {meeting.calendar_error}</p>}
            </section>

            <section className="detail-block">
              <h3>Обязательная доставка</h3>
              {meeting.recipient_chats.length ? (
                <ul className="detail-list">
                  {meeting.recipient_chats.map((chat) => {
                    const delivery = followup?.deliveries.find((item) => item.chat_id === chat.chat_id)
                    return (
                      <li key={chat.chat_id}>
                        <span>{chat.title}</span>
                        <small className={delivery?.state === 'error' ? 'warning-text' : ''}>
                          {delivery ? delivery.state === 'delivered' ? 'Доставлено' : delivery.state === 'error' ? `Ошибка · ${delivery.error || ''}` : 'Ожидает отправки' : 'Не отправлялось'}
                        </small>
                      </li>
                    )
                  })}
                </ul>
              ) : <p>Чаты доставки не назначены.</p>}
              {followup && <p className="form-hint">Состояние: {FOLLOWUP_LABELS[followup.state]} · версия {followup.version}</p>}
            </section>
          </div>

          {followup?.pending_review ? (
            <div className="notice">Пунктов на проверке после автоматического разбора: {followup.pending_review}. Зелёный статус появится после их разбора и доставки.</div>
          ) : null}

          {meeting.status === 'cancelled' ? (
            <p>Для отменённой встречи фоллоу-ап не требуется.</p>
          ) : (
            <form className="followup-form" onSubmit={(event) => void submit(event)} aria-busy={saving}>
              <div className="followup-form-heading">
                <div>
                  <h3>{followup ? 'Редактировать фоллоу-ап' : 'Добавить фоллоу-ап'}</h3>
                  <p>{followup ? `${followup.id} · ${FOLLOWUP_LABELS[followup.state]}` : 'Итогов пока нет'}</p>
                </div>
              </div>

              <label className="form-field">
                <span>Итоги встречи</span>
                <textarea
                  value={summary}
                  required
                  maxLength={20000}
                  placeholder="Что обсудили и к чему пришли"
                  onChange={(event) => setSummary(event.target.value)}
                />
              </label>
              <label className="form-field">
                <span>Решения · по одному на строку</span>
                <textarea
                  className="compact-textarea"
                  value={decisions}
                  placeholder="Решение без номера"
                  onChange={(event) => setDecisions(event.target.value)}
                />
              </label>
              <label className="form-field">
                <span>Поручения · по одному на строку</span>
                <textarea
                  className="compact-textarea"
                  value={tasks}
                  placeholder="Ответственный, действие и срок"
                  onChange={(event) => setTasks(event.target.value)}
                />
              </label>
              <label className="form-field">
                <span>Состояние после сохранения</span>
                <select value={state} disabled={saving} onChange={(event) => setState(event.target.value as 'draft' | 'ready')}>
                  <option value="draft">Черновик</option>
                  <option value="ready">Готов к доставке</option>
                </select>
              </label>
              <p className="form-hint">Сохранение не отправляет сообщения и не создаёт задачи автоматически. При изменении содержания доставку нужно выполнить заново.</p>
              {error && <div className="error-banner" role="alert">{error}</div>}
              <button type="submit" className="primary-button" disabled={saving}>
                {saving ? 'Сохраняем…' : followup ? 'Сохранить изменения' : 'Сохранить итоги'}
              </button>
            </form>
          )}

          {followup?.links.length ? (
            <section className="detail-block">
              <h3>Ссылки из итогов</h3>
              <div className="followup-links">
                {followup.links.map((link) => (
                  <a key={link} href={link} target="_blank" rel="noreferrer">{link}<ExternalLink size={14} /></a>
                ))}
              </div>
            </section>
          ) : null}
        </div>
      )}
    </article>
  )
}
