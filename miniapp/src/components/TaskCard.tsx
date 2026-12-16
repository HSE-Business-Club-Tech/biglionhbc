import { useDraggable } from '@dnd-kit/core'
import { CSS } from '@dnd-kit/utilities'
import { CalendarDays, GripVertical, LoaderCircle, Pencil, UserRound } from 'lucide-react'
import { formatDue, isOverdue, STATUSES } from '../types'
import type { Task, TaskStatus } from '../types'

interface TaskCardProps {
  task: Task
  pending?: boolean
  overlay?: boolean
  onStatusChange?: (task: Task, status: TaskStatus) => void
  onEdit?: (task: Task) => void
}

export function TaskCard({ task, pending = false, overlay = false, onStatusChange, onEdit }: TaskCardProps) {
  const { attributes, listeners, setNodeRef, transform, isDragging } = useDraggable({
    id: overlay ? `overlay-${task.id}` : task.id,
    disabled: pending || overlay,
  })
  const overdue = isOverdue(task)
  const style = transform ? { transform: CSS.Translate.toString(transform) } : undefined
  const recurring = task.kind === 'recurring'

  return (
    <article
      ref={setNodeRef}
      style={style}
      data-task-id={task.id}
      className={`task-card${isDragging ? ' is-dragging' : ''}${overlay ? ' is-overlay' : ''}${pending ? ' is-pending' : ''}`}
      aria-label={`${task.id}. ${task.title}`}
    >
      <div className="task-card-top">
        <span className="task-id">{task.id}</span>
        <span className="task-kind">{task.kind === 'project' ? 'Проект' : recurring ? 'Регулярная' : 'Задача'}</span>
        {!overlay && (
          <button
            type="button"
            className="drag-handle"
            aria-label={`Перетащить задачу ${task.id}`}
            disabled={pending}
            {...listeners}
            {...attributes}
          >
            {pending ? <LoaderCircle className="spin" size={18} /> : <GripVertical size={18} />}
          </button>
        )}
      </div>
      <h3>{task.title}</h3>
      <div className="task-meta">
        <span className={overdue ? 'overdue' : ''}>
          <CalendarDays size={14} aria-hidden="true" />
          {formatDue(task.due)}{overdue ? ' · просрочено' : ''}
        </span>
        <span>
          <UserRound size={14} aria-hidden="true" />
          {task.owner || 'Без ответственного'}
        </span>
        {task.dept && <span className="dept-tag">#{task.dept}</span>}
      </div>
      {!overlay && (
        <div className="task-card-actions">
          <label className="status-select">
            <span className="visually-hidden">Статус задачи {task.id}</span>
            <select
              value={task.status}
              disabled={pending}
              onChange={(event) => onStatusChange?.(task, event.target.value as TaskStatus)}
            >
              {STATUSES.map((status) => <option key={status.id} value={status.id}>{status.label}</option>)}
            </select>
          </label>
          <button
            type="button"
            className="task-edit-button"
            data-task-edit={task.id}
            aria-label={`Изменить задачу ${task.id}`}
            title={recurring ? 'Регулярные циклы редактируются через бота' : 'Изменить задачу'}
            disabled={pending || recurring}
            onClick={() => onEdit?.(task)}
          >
            <Pencil size={16} aria-hidden="true" />
            <span>Изменить</span>
          </button>
        </div>
      )}
    </article>
  )
}
