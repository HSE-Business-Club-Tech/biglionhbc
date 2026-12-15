import { useMemo, useState } from 'react'
import { CalendarPlus, Search, X } from 'lucide-react'
import { createMeeting } from '../lib/api'
import type {
  DeliveryChat,
  MeetingCreateResponse,
  MeetingPerson,
} from '../types'

function toInputValue(date: Date) {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function defaultDates() {
  const start = new Date()
  start.setMinutes(0, 0, 0)
  start.setHours(start.getHours() + 1)
  const end = new Date(start.getTime() + 60 * 60 * 1000)
  return { start: toInputValue(start), end: toInputValue(end) }
}

interface MeetingCreateFormProps {
  people: MeetingPerson[]
  chats: DeliveryChat[]
  defaultChatIds: number[]
  onCancel: () => void
  onCreated: (result: MeetingCreateResponse) => void
}

export function MeetingCreateForm({
  people,
  chats,
  defaultChatIds,
  onCancel,
  onCreated,
}: MeetingCreateFormProps) {
  const dates = useMemo(defaultDates, [])
  const [title, setTitle] = useState('')
  const [start, setStart] = useState(dates.start)
  const [end, setEnd] = useState(dates.end)
  const [participants, setParticipants] = useState<string[]>([])
  const [chatIds, setChatIds] = useState<number[]>(defaultChatIds)
  const [query, setQuery] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const filteredPeople = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase('ru-RU')
    if (!needle) return people
    return people.filter((person) =>
      `${person.name} @${person.username} ${person.email || ''}`.toLocaleLowerCase('ru-RU').includes(needle),
    )
  }, [people, query])

  const updateStart = (value: string) => {
    const previousDuration = new Date(end).getTime() - new Date(start).getTime()
    setStart(value)
    const nextStart = new Date(value).getTime()
    if (Number.isFinite(nextStart)) {
      const duration = previousDuration > 0 ? previousDuration : 60 * 60 * 1000
      setEnd(toInputValue(new Date(nextStart + duration)))
    }
  }

  const toggleParticipant = (username: string) => {
    const handle = `@${username.toLowerCase()}`
    setParticipants((current) => current.includes(handle)
      ? current.filter((item) => item !== handle)
      : [...current, handle])
  }

  const toggleChat = (chatId: number) => {
    if (defaultChatIds.includes(chatId)) return
    setChatIds((current) => current.includes(chatId)
      ? current.filter((item) => item !== chatId)
      : [...current, chatId])
  }

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    setError('')
    if (!title.trim()) {
      setError('Введите название встречи.')
      return
    }
    if (!start || !end || new Date(end).getTime() <= new Date(start).getTime()) {
      setError('Окончание встречи должно быть позже начала.')
      return
    }
    setSaving(true)
    try {
      const result = await createMeeting({
        title: title.trim(),
        start,
        end,
        participants,
        delivery_chat_ids: chatIds,
      })
      onCreated(result)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Не удалось создать встречу.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="meeting-create" aria-labelledby="meeting-create-title">
      <div className="meeting-create-heading">
        <div>
          <h2 id="meeting-create-title">Новая встреча</h2>
          <p>Яндекс Календарь и персональные приглашения</p>
        </div>
        <button
          type="button"
          className="icon-button"
          aria-label="Закрыть создание встречи"
          disabled={saving}
          onClick={onCancel}
        >
          <X size={20} />
        </button>
      </div>

      <form className="meeting-create-form" onSubmit={(event) => void submit(event)} aria-busy={saving}>
        <fieldset className="create-form-fields" disabled={saving}>
          <label className="form-field">
            <span>Название</span>
            <input
              type="text"
              value={title}
              required
              maxLength={200}
              placeholder="Например, планёрка команды"
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>

          <div className="meeting-date-grid">
            <label className="form-field">
              <span>Начало</span>
              <input
                type="datetime-local"
                value={start}
                required
                step={60}
                onChange={(event) => updateStart(event.target.value)}
              />
            </label>
            <label className="form-field">
              <span>Окончание</span>
              <input
                type="datetime-local"
                value={end}
                required
                step={60}
                onChange={(event) => setEnd(event.target.value)}
              />
            </label>
          </div>
          <p className="form-hint">Время московское. Продолжительность сохраняется при изменении начала.</p>

          <fieldset className="choice-group">
            <legend>Участники · {participants.length}</legend>
            <p className="form-hint">Письмо получат только выбранные участники с email. Для остальных создастся пункт разбора.</p>
            <label className="search-field">
              <Search size={18} aria-hidden="true" />
              <span className="visually-hidden">Поиск участника</span>
              <input
                type="search"
                value={query}
                placeholder="Имя, @username или email"
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            <div className="choice-list">
              {filteredPeople.map((person) => {
                const handle = `@${person.username.toLowerCase()}`
                return (
                  <label className="person-choice" key={person.user_id}>
                    <input
                      type="checkbox"
                      checked={participants.includes(handle)}
                      onChange={() => toggleParticipant(person.username)}
                    />
                    <span>
                      <strong>{person.name}</strong>
                      <small>@{person.username}</small>
                    </span>
                    <small className={person.email ? 'ok-text' : 'warning-text'}>
                      {person.email || 'Нет email'}
                    </small>
                  </label>
                )
              })}
              {!filteredPeople.length && <p className="choice-empty">Никого не найдено. Можно создать встречу без участников.</p>}
            </div>
          </fieldset>

          <fieldset className="choice-group">
            <legend>Куда доставить итоги</legend>
            <p className="form-hint">Чат руководителей обязателен и уже включён. После встречи итоги можно будет отправить в выбранные чаты.</p>
            <div className="choice-list chat-choice-list">
              {chats.map((chat) => {
                const required = defaultChatIds.includes(chat.chat_id)
                return (
                  <label className="chat-choice" key={chat.chat_id}>
                    <input
                      type="checkbox"
                      checked={required || chatIds.includes(chat.chat_id)}
                      disabled={required}
                      onChange={() => toggleChat(chat.chat_id)}
                    />
                    <span>{chat.title}</span>
                    {required && <small>Обязательный</small>}
                  </label>
                )
              })}
              {!chats.length && <p className="choice-empty">Привязанных чатов пока нет.</p>}
            </div>
          </fieldset>

          <div className="create-summary">
            <CalendarPlus size={20} aria-hidden="true" />
            <p>Событие будет записано в клубный календарь. Приглашения отправляются сразу после создания встречи.</p>
          </div>
          {error && <div className="error-banner" role="alert">{error}</div>}
          <button type="submit" className="primary-button create-submit" disabled={saving}>
            {saving ? 'Создаём встречу…' : 'Создать встречу'}
          </button>
        </fieldset>
      </form>
    </section>
  )
}
