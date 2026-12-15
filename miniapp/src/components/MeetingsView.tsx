import { useCallback, useEffect, useMemo, useState } from 'react'
import { Plus, RefreshCw, Search, X } from 'lucide-react'
import { loadMeetings } from '../lib/api'
import type {
  DeliveryChat,
  FollowupSaveResponse,
  Meeting,
  MeetingCreateResponse,
  MeetingPerson,
  MiniUser,
} from '../types'
import { MeetingCard } from './MeetingCard'
import { MeetingCreateForm } from './MeetingCreateForm'

type MeetingFilter = 'upcoming' | 'attention' | 'all'

interface MeetingsViewProps {
  refreshKey: number
  onUser: (user: MiniUser) => void
  onRefreshing: (refreshing: boolean) => void
  onUpdated: (date: Date) => void
}

export function MeetingsView({ refreshKey, onUser, onRefreshing, onUpdated }: MeetingsViewProps) {
  const [meetings, setMeetings] = useState<Meeting[]>([])
  const [people, setPeople] = useState<MeetingPerson[]>([])
  const [deliveryChats, setDeliveryChats] = useState<DeliveryChat[]>([])
  const [defaultChatIds, setDefaultChatIds] = useState<number[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [filter, setFilter] = useState<MeetingFilter>('upcoming')
  const [query, setQuery] = useState('')
  const [expandedId, setExpandedId] = useState<string | null>(null)
  const [limit, setLimit] = useState(12)

  const fetchMeetings = useCallback(async (silent = false) => {
    if (silent) setRefreshing(true)
    else setLoading(true)
    onRefreshing(silent)
    setError('')
    try {
      const payload = await loadMeetings()
      setMeetings(payload.meetings)
      setPeople(payload.people)
      setDeliveryChats(payload.delivery_chats)
      setDefaultChatIds(payload.default_delivery_chat_ids)
      onUser(payload.user)
      onUpdated(new Date())
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Не удалось загрузить встречи.')
    } finally {
      setLoading(false)
      setRefreshing(false)
      onRefreshing(false)
    }
  }, [onRefreshing, onUpdated, onUser])

  useEffect(() => {
    void fetchMeetings(refreshKey > 0)
  }, [fetchMeetings, refreshKey])

  useEffect(() => {
    setLimit(12)
  }, [filter, query])

  const upcomingCount = meetings.filter((meeting) => meeting.status === 'planned').length
  const attentionCount = meetings.filter((meeting) => ['yellow', 'red'].includes(meeting.closure_state)).length
  const closedCount = meetings.filter((meeting) => meeting.closure_state === 'green').length

  const filteredMeetings = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase('ru-RU')
    return meetings.filter((meeting) => {
      if (filter === 'upcoming' && meeting.status !== 'planned') return false
      if (filter === 'attention' && !['yellow', 'red'].includes(meeting.closure_state)) return false
      if (needle && !`${meeting.uid} ${meeting.title} ${meeting.participants.join(' ')}`.toLocaleLowerCase('ru-RU').includes(needle)) return false
      return true
    }).sort((left, right) => {
      if (filter === 'attention' && left.closure_state !== right.closure_state) {
        return left.closure_state === 'red' ? -1 : 1
      }
      const leftDate = left.start || ''
      const rightDate = right.start || ''
      return filter === 'upcoming' ? leftDate.localeCompare(rightDate) : rightDate.localeCompare(leftDate)
    })
  }, [filter, meetings, query])

  const visibleMeetings = filteredMeetings.slice(0, limit)

  const onSaved = (result: FollowupSaveResponse) => {
    setMeetings((current) => current.map((meeting) => meeting.uid === result.meeting.uid ? result.meeting : meeting))
    setNotice(`${result.meeting.uid} · фоллоу-ап ${result.followup.id} сохранён, версия ${result.followup.version}`)
    setError('')
    onUpdated(new Date())
  }

  const onCreated = (result: MeetingCreateResponse) => {
    const meeting = result.meeting
    setMeetings((current) => [meeting, ...current.filter((item) => item.uid !== meeting.uid)])
    const sent = meeting.invitations.filter((item) => item.state === 'sent').length
    const missing = meeting.invitations.filter((item) => item.state === 'missing_email').length
    const failed = meeting.invitations.filter((item) => !['sent', 'missing_email'].includes(item.state)).length
    const invitationResult = [
      sent ? `${sent} отправлено` : '',
      missing ? `${missing} без email` : '',
      failed ? `${failed} с ошибкой` : '',
    ].filter(Boolean).join(', ')
    const calendarResult = meeting.calendar_url ? 'календарь создан' : 'календарь требует проверки'
    setNotice(`${meeting.uid} создана · ${calendarResult}${meeting.participants.length ? ` · приглашения: ${invitationResult}` : ' · без приглашений'}`)
    setError('')
    setQuery('')
    setFilter(meeting.status === 'planned' ? 'upcoming' : 'all')
    setExpandedId(meeting.uid)
    setCreating(false)
    requestAnimationFrame(() => window.scrollTo({ top: 0, behavior: 'auto' }))
    onUpdated(new Date())
  }

  const resetFilters = () => {
    setFilter('all')
    setQuery('')
  }

  const openCreate = () => {
    setNotice('')
    setError('')
    setCreating(true)
  }

  return (
    <>
      <section className="summary" aria-label="Сводка встреч">
        <div><strong>{upcomingCount}</strong><span>ближайших</span></div>
        <div className={attentionCount ? 'summary-alert' : ''}><strong>{attentionCount}</strong><span>ждут итогов</span></div>
        <div><strong>{closedCount}</strong><span>замкнуто</span></div>
      </section>

      <section className="meeting-actions">
        <button type="button" className="secondary-button new-meeting-button" disabled={loading} onClick={openCreate}>
          <Plus size={19} />
          Новая встреча
        </button>
      </section>

      {creating ? (
        <MeetingCreateForm
          people={people}
          chats={deliveryChats}
          defaultChatIds={defaultChatIds}
          onCancel={() => setCreating(false)}
          onCreated={onCreated}
        />
      ) : (
        <>
          <section className="filters" aria-label="Поиск и фильтры встреч">
            <label className="search-field">
              <Search size={18} aria-hidden="true" />
              <span className="visually-hidden">Поиск встреч</span>
              <input
                type="search"
                value={query}
                placeholder="Название, номер или участник"
                onChange={(event) => setQuery(event.target.value)}
              />
              {query && (
                <button type="button" aria-label="Очистить поиск встреч" onClick={() => setQuery('')}>
                  <X size={17} />
                </button>
              )}
            </label>
            <div className="filter-chips" aria-label="Фильтр встреч">
              {([['upcoming', 'Ближайшие'], ['attention', 'Без итогов'], ['all', 'Все']] as const).map(([value, label]) => (
                <button
                  type="button"
                  key={value}
                  className={filter === value ? 'is-active' : ''}
                  aria-pressed={filter === value}
                  onClick={() => setFilter(value)}
                >
                  {label}
                </button>
              ))}
            </div>
          </section>

          {notice && <div className="notice" role="status">{notice}</div>}
          {error && meetings.length > 0 && <div className="error-banner" role="alert">{error}</div>}

          {loading ? (
            <div className="loading-state" role="status">
              <RefreshCw className="spin" size={24} />
              <p>Загружаем встречи и итоги…</p>
            </div>
          ) : error && meetings.length === 0 ? (
            <div className="empty-state" role="alert">
              <h2>Не удалось открыть встречи</h2>
              <p>{error}</p>
              <button type="button" className="primary-button" onClick={() => void fetchMeetings()}>Повторить</button>
            </div>
          ) : filteredMeetings.length === 0 ? (
            <div className="empty-state">
              <h2>{meetings.length ? 'В этом списке пусто' : 'Встреч пока нет'}</h2>
              <p>{meetings.length ? 'Измените запрос или посмотрите все встречи.' : 'Создайте встречу здесь или командой /meeting в Telegram — она появится вместе с приглашениями и итогами.'}</p>
              {meetings.length > 0 && <button type="button" className="primary-button" onClick={resetFilters}>Показать все встречи</button>}
            </div>
          ) : (
            <>
              <div className="meetings-list" aria-busy={refreshing}>
                {visibleMeetings.map((meeting) => (
                  <MeetingCard
                    key={`${meeting.uid}:${meeting.followup?.version || 0}`}
                    meeting={meeting}
                    expanded={expandedId === meeting.uid}
                    onToggle={() => setExpandedId((current) => current === meeting.uid ? null : meeting.uid)}
                    onSaved={onSaved}
                    onConflict={() => void fetchMeetings(true)}
                  />
                ))}
              </div>
              {filteredMeetings.length > visibleMeetings.length && (
                <div className="load-more">
                  <button type="button" className="secondary-button" onClick={() => setLimit((current) => current + 12)}>
                    Показать ещё {Math.min(12, filteredMeetings.length - visibleMeetings.length)}
                  </button>
                  <span>Показано {visibleMeetings.length} из {filteredMeetings.length}</span>
                </div>
              )}
            </>
          )}
        </>
      )}
    </>
  )
}
