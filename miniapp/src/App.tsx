import { useCallback, useEffect, useState } from 'react'
import { CalendarDays, CheckSquare, RefreshCw } from 'lucide-react'
import { MeetingsView } from './components/MeetingsView'
import { TasksView } from './components/TasksView'
import { initializeTelegram } from './lib/telegram'
import type { MiniUser } from './types'
import './App.css'

type Section = 'tasks' | 'meetings'

export default function App() {
  const [section, setSection] = useState<Section>('tasks')
  const [user, setUser] = useState<MiniUser | null>(null)
  const [refreshKeys, setRefreshKeys] = useState<Record<Section, number>>({ tasks: 0, meetings: 0 })
  const [refreshing, setRefreshing] = useState<Record<Section, boolean>>({ tasks: false, meetings: false })
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)

  useEffect(() => initializeTelegram(), [])

  const setTasksRefreshing = useCallback((value: boolean) => {
    setRefreshing((current) => ({ ...current, tasks: value }))
  }, [])
  const setMeetingsRefreshing = useCallback((value: boolean) => {
    setRefreshing((current) => ({ ...current, meetings: value }))
  }, [])

  const refresh = () => {
    setRefreshKeys((current) => ({ ...current, [section]: current[section] + 1 }))
  }

  return (
    <div className="app-shell">
      <header className="app-header">
        <div>
          <p className="product-label">Бизнес-клуб ВШЭ</p>
          <h1>Большой Лев</h1>
          <p className="user-label">{user ? `${user.name}${user.username ? ` · @${user.username}` : ''}` : 'Рабочее пространство'}</p>
        </div>
        <button
          type="button"
          className="icon-button"
          aria-label={section === 'tasks' ? 'Обновить задачи' : 'Обновить встречи'}
          disabled={refreshing[section]}
          onClick={refresh}
        >
          <RefreshCw size={20} className={refreshing[section] ? 'spin' : ''} />
        </button>
      </header>

      <main className="app-main">
        <section hidden={section !== 'tasks'} aria-label="Задачи">
          <TasksView
            user={user}
            refreshKey={refreshKeys.tasks}
            onUser={setUser}
            onRefreshing={setTasksRefreshing}
            onUpdated={setLastUpdated}
          />
        </section>
        <section hidden={section !== 'meetings'} aria-label="Встречи и фоллоу-апы">
          <MeetingsView
            refreshKey={refreshKeys.meetings}
            onUser={setUser}
            onRefreshing={setMeetingsRefreshing}
            onUpdated={setLastUpdated}
          />
        </section>
      </main>

      <footer>
        <span>Общая база с Telegram и дашбордом</span>
        {lastUpdated && <span>Обновлено {lastUpdated.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}</span>}
      </footer>

      <nav className="app-nav" aria-label="Разделы Mini App">
        <button
          type="button"
          className={section === 'tasks' ? 'is-active' : ''}
          aria-current={section === 'tasks' ? 'page' : undefined}
          onClick={() => setSection('tasks')}
        >
          <CheckSquare size={20} />
          <span>Задачи</span>
        </button>
        <button
          type="button"
          className={section === 'meetings' ? 'is-active' : ''}
          aria-current={section === 'meetings' ? 'page' : undefined}
          onClick={() => setSection('meetings')}
        >
          <CalendarDays size={20} />
          <span>Встречи</span>
        </button>
      </nav>
    </div>
  )
}
