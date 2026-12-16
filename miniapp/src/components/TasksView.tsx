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
import { Plus, RefreshCw, Search, X } from 'lucide-react'
import { StatusColumn } from './StatusColumn'
import { TaskCard } from './TaskCard'
import { TaskEditForm } from './TaskEditForm'
import { ApiError, createTask, loadTasks, updateTaskDetails, updateTaskStatus } from '../lib/api'
import { isOverdue, STATUSES } from '../types'
import type { MiniUser, Task, TaskDepartment, TaskDetailsInput, TaskStatus } from '../types'

type Filter = 'all' | 'mine' | 'overdue'

interface TasksViewProps {
  user: MiniUser | null
  refreshKey: number
  onUser: (user: MiniUser) => void
  onRefreshing: (refreshing: boolean) => void
  onUpdated: (date: Date) => void
}

export function TasksView({ user, refreshKey, onUser, onRefreshing, onUpdated }: TasksViewProps) {
  const [tasks, setTasks] = useState<Task[]>([])
  const [availableDepartments, setAvailableDepartments] = useState<TaskDepartment[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [dept, setDept] = useState('all')
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set())
  const [activeId, setActiveId] = useState<string | null>(null)
  const [editingTask, setEditingTask] = useState<Task | null>(null)
  const [creating, setCreating] = useState(false)

  const fetchTasks = useCallback(async (silent = false) => {
    if (silent) setRefreshing(true)
    else setLoading(true)
    onRefreshing(silent)
    setError('')
    try {
      const payload = await loadTasks()
      setTasks(payload.tasks.filter((task) => task.status !== 'cancelled'))
      setAvailableDepartments(payload.departments)
      onUser(payload.user)
      onUpdated(new Date())
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Не удалось загрузить задачи.')
    } finally {
      setLoading(false)
      setRefreshing(false)
      onRefreshing(false)
    }
  }, [onRefreshing, onUpdated, onUser])

  useEffect(() => {
    void fetchTasks(refreshKey > 0)
  }, [fetchTasks, refreshKey])

  useEffect(() => {
    if (!editingTask && !creating) return
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    document.getElementById('task-editor')?.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' })
  }, [creating, editingTask])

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
      const current = caught instanceof ApiError ? caught.current as Task | undefined : undefined
      if (current) {
        setTasks((items) => items.map((item) => item.id === task.id ? current : item))
        setNotice('Карточка уже изменилась в другом интерфейсе. Показана актуальная версия.')
      } else {
        setTasks((currentTasks) => currentTasks.map((item) => item.id === task.id ? previous : item))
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

  const saveDetails = useCallback(async (task: Task, input: TaskDetailsInput) => {
    setError('')
    setNotice('')
    setPendingIds((current) => new Set(current).add(task.id))
    try {
      const result = await updateTaskDetails(task, input)
      setTasks((current) => current.map((item) => item.id === task.id ? result.task : item))
      setEditingTask(null)
      setNotice(`${task.id} · изменения сохранены в общей базе`)
      onUpdated(new Date())
      requestAnimationFrame(() => document.querySelector<HTMLButtonElement>(`[data-task-edit="${task.id}"]`)?.focus())
    } catch (caught) {
      const current = caught instanceof ApiError ? caught.current as Task | undefined : undefined
      if (current) setTasks((items) => items.map((item) => item.id === task.id ? current : item))
      throw caught
    } finally {
      setPendingIds((current) => {
        const next = new Set(current)
        next.delete(task.id)
        return next
      })
    }
  }, [onUpdated])

  const createDetails = useCallback(async (input: TaskDetailsInput) => {
    setError('')
    setNotice('')
    const result = await createTask(input)
    setTasks((current) => [result.task, ...current])
    setQuery('')
    setFilter('all')
    setDept('all')
    setCreating(false)
    setNotice(`${result.task.id} · задача создана в общей базе`)
    onUpdated(new Date())
    requestAnimationFrame(() => document.querySelector<HTMLButtonElement>(`[data-task-edit="${result.task.id}"]`)?.focus())
  }, [onUpdated])

  const openCreator = () => {
    setError('')
    setNotice('')
    setCreating(true)
  }

  const openEditor = (task: Task) => {
    if (pendingIds.has(task.id) || task.kind === 'recurring') return
    setError('')
    setNotice('')
    setEditingTask({ ...task })
  }

  const closeEditor = () => {
    if (creating) {
      setCreating(false)
      requestAnimationFrame(() => document.querySelector<HTMLButtonElement>('[data-task-create]')?.focus())
      return
    }
    if (!editingTask) return
    const taskId = editingTask.id
    setEditingTask(null)
    requestAnimationFrame(() => document.querySelector<HTMLButtonElement>(`[data-task-edit="${taskId}"]`)?.focus())
  }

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
    <>
      {editingTask && (
        <TaskEditForm
          key={editingTask.id}
          task={editingTask}
          departments={availableDepartments}
          onCancel={closeEditor}
          onSave={(input) => saveDetails(editingTask, input)}
        />
      )}
      {creating && (
        <TaskEditForm
          key="new-task"
          task={null}
          departments={availableDepartments}
          onCancel={closeEditor}
          onSave={createDetails}
        />
      )}
      {!creating && !editingTask && (
        <button
          type="button"
          className="primary-button new-meeting-button new-task-button"
          data-task-create
          aria-controls="task-editor"
          disabled={loading || availableDepartments.length === 0}
          onClick={openCreator}
        >
          <Plus size={19} aria-hidden="true" />
          Новая задача
        </button>
      )}

      <section className="summary" aria-label="Сводка задач">
        <div><strong>{openCount}</strong><span>открытых</span></div>
        <div><strong>{doingCount}</strong><span>в работе</span></div>
        <div className={overdueCount ? 'summary-alert' : ''}><strong>{overdueCount}</strong><span>просрочено</span></div>
      </section>

      <section className="filters" aria-label="Поиск и фильтры задач">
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
                onEdit={openEditor}
              />
            ))}
          </div>
          <DragOverlay dropAnimation={null}>
            {activeTask ? <TaskCard task={activeTask} overlay /> : null}
          </DragOverlay>
        </DndContext>
      )}
    </>
  )
}
