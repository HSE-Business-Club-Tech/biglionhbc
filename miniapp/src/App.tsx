import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  closestCorners,
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  TouchSensor,
  useSensor,
  useSensors,
} from '@dnd-kit/core'
import type { DragEndEvent, DragStartEvent } from '@dnd-kit/core'
import { RefreshCw, Search, X } from 'lucide-react'
import { StatusColumn } from './components/StatusColumn'
import { TaskCard } from './components/TaskCard'
import { ApiError, loadTasks, updateTaskStatus } from './lib/api'
import { initializeTelegram } from './lib/telegram'
import { isOverdue, STATUSES } from './types'
import type { MiniUser, Task, TaskStatus } from './types'
import './App.css'

type Filter = 'all' | 'mine' | 'overdue'

export default function App() {
  const [tasks, setTasks] = useState<Task[]>([])
  const [user, setUser] = useState<MiniUser | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [dept, setDept] = useState('all')
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set())
  const [activeId, setActiveId] = useState<string | null>(null)

  const fetchTasks = useCallback(async (silent = false) => {
    if (silent) setRefreshing(true)
    else setLoading(true)
    setError('')
    try {
      const payload = await loadTasks()
      setTasks(payload.tasks.filter((task) => task.status !== 'cancelled'))
      setUser(payload.user)
      setLastUpdated(new Date())
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Не удалось загрузить задачи.')
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    const cleanup = initializeTelegram()
    void fetchTasks()
    return cleanup
  }, [fetchTasks])

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 180, tolerance: 8 } }),
    useSensor(KeyboardSensor),
  )

  const departments = useMemo(
    () => Array.from(new Set(tasks.map((task) => task.dept).filter((value): value is string => Boolean(value)))).sort(),
    [tasks],
  )

  const visibleTasks = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase('ru-RU')
    return tasks.filter((task) => {
      if (filter === 'mine' && user) {
        const mine = task.owner_user_id === user.user_id ||
          (user.username && task.owner?.replace(/^@/, '').toLocaleLowerCase('ru-RU') === user.username.toLocaleLowerCase('ru-RU'))
        if (!mine) return false
      }
      if (filter === 'overdue' && !isOverdue(task)) return false
      if (dept !== 'all' && task.dept !== dept) return false
      if (needle && !`${task.id} ${task.title} ${task.owner || ''}`.toLocaleLowerCase('ru-RU').includes(needle)) return false
      return true
    })
  }, [dept, filter, query, tasks, user])

  const openCount = tasks.filter((task) => task.status !== 'done').length
  const doingCount = tasks.filter((task) => task.status === 'doing').length
  const overdueCount = tasks.filter((task) => isOverdue(task)).length
  const activeTask = activeId ? tasks.find((task) => task.id === activeId) : undefined

  const changeStatus = useCallback(async (task: Task, status: TaskStatus) => {
    if (task.status === status || pendingIds.has(task.id)) return
    const previous = task
    setError('')
    setNotice('')
    setPendingIds((current) => new Set(current).add(task.id))
    setTasks((current) => current.map((item) => item.id === task.id ? { ...item, status } : item))
    try {
      const result = await updateTaskStatus(task, status)
      setTasks((current) => current.map((item) => item.id === task.id ? result.task : item))
      setNotice(`${task.id} · новый статус: ${STATUSES.find((item) => item.id === status)?.label}`)
    } catch (caught) {
      if (caught instanceof ApiError && caught.current) {
        setTasks((current) => current.map((item) => item.id === task.id ? caught.current! : item))
        setNotice('Карточка уже изменилась в другом интерфейсе. Показана актуальная версия.')
      } else {
        setTasks((current) => current.map((item) => item.id === task.id ? previous : item))
        setError(caught instanceof Error ? `${caught.message} Изменение отменено.` : 'Ошибка сохранения. Изменение отменено.')
      }
    } finally {
      setPendingIds((current) => {
        const next = new Set(current)
        next.delete(task.id)
        return next
      })
    }
  }, [pendingIds])

  const onDragStart = (event: DragStartEvent) => {
    setNotice('')
    setActiveId(String(event.active.id))
  }

  const onDragEnd = (event: DragEndEvent) => {
    setActiveId(null)
    const overId = String(event.over?.id || '')
    if (!overId.startsWith('status:')) return
    const status = overId.slice(7) as TaskStatus
    const task = tasks.find((item) => item.id === String(event.active.id))
    if (task && STATUSES.some((item) => item.id === status)) void changeStatus(task, status)
  }

  const resetFilters = () => {
    setQuery('')
    setFilter('all')
    setDept('all')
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
          aria-label="Обновить задачи"
          disabled={loading || refreshing}
          onClick={() => void fetchTasks(true)}
        >
          <RefreshCw size={20} className={refreshing ? 'spin' : ''} />
        </button>
      </header>

      <main>
        <section className="summary" aria-label="Сводка задач">
          <div><strong>{openCount}</strong><span>открытых</span></div>
          <div><strong>{doingCount}</strong><span>в работе</span></div>
          <div className={overdueCount ? 'summary-alert' : ''}><strong>{overdueCount}</strong><span>просрочено</span></div>
        </section>

        <section className="filters" aria-label="Поиск и фильтры">
          <label className="search-field">
            <Search size={18} aria-hidden="true" />
            <span className="visually-hidden">Поиск задач</span>
            <input
              type="search"
              value={query}
              placeholder="Название, номер или ответственный"
              onChange={(event) => setQuery(event.target.value)}
            />
            {query && (
              <button type="button" aria-label="Очистить поиск" onClick={() => setQuery('')}>
                <X size={17} />
              </button>
            )}
          </label>
          <div className="filter-row">
            <div className="filter-chips" aria-label="Быстрый фильтр">
              {([['all', 'Все'], ['mine', 'Мои'], ['overdue', 'Просроченные']] as const).map(([value, label]) => (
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
            <label className="department-select">
              <span className="visually-hidden">Направление</span>
              <select value={dept} onChange={(event) => setDept(event.target.value)}>
                <option value="all">Все направления</option>
                {departments.map((item) => <option key={item} value={item}>#{item}</option>)}
              </select>
            </label>
          </div>
        </section>

        {notice && <div className="notice" role="status">{notice}</div>}
        {error && tasks.length > 0 && <div className="error-banner" role="alert">{error}</div>}

        {loading ? (
          <div className="loading-state" role="status">
            <RefreshCw className="spin" size={24} />
            <p>Загружаем актуальные задачи…</p>
          </div>
        ) : error && tasks.length === 0 ? (
          <div className="empty-state" role="alert">
            <h2>Не удалось открыть задачи</h2>
            <p>{error}</p>
            <button type="button" className="primary-button" onClick={() => void fetchTasks()}>Повторить</button>
          </div>
        ) : visibleTasks.length === 0 ? (
          <div className="empty-state">
            <h2>Задачи не найдены</h2>
            <p>Измените запрос или сбросьте фильтры.</p>
            <button type="button" className="primary-button" onClick={resetFilters}>Сбросить фильтры</button>
          </div>
        ) : (
          <DndContext
            sensors={sensors}
            collisionDetection={closestCorners}
            onDragStart={onDragStart}
            onDragEnd={onDragEnd}
            onDragCancel={() => setActiveId(null)}
          >
            <div className="kanban" aria-busy={refreshing}>
              {STATUSES.map((status) => (
                <StatusColumn
                  key={status.id}
                  status={status.id}
                  label={status.label}
                  tasks={visibleTasks.filter((task) => task.status === status.id)}
                  pendingIds={pendingIds}
                  onStatusChange={(task, nextStatus) => void changeStatus(task, nextStatus)}
                />
              ))}
            </div>
            <DragOverlay dropAnimation={null}>
              {activeTask ? <TaskCard task={activeTask} overlay /> : null}
            </DragOverlay>
          </DndContext>
        )}
      </main>

      <footer>
        <span>Общая база с Telegram и дашбордом</span>
        {lastUpdated && <span>Обновлено {lastUpdated.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}</span>}
      </footer>
    </div>
  )
}
