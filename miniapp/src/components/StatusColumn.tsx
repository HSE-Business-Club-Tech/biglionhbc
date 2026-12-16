import { useDroppable } from '@dnd-kit/core'
import { TaskCard } from './TaskCard'
import type { Task, TaskStatus } from '../types'

interface StatusColumnProps {
  status: TaskStatus
  label: string
  tasks: Task[]
  pendingIds: Set<string>
  onStatusChange: (task: Task, status: TaskStatus) => void
  onEdit: (task: Task) => void
}

export function StatusColumn({ status, label, tasks, pendingIds, onStatusChange, onEdit }: StatusColumnProps) {
  const { isOver, setNodeRef } = useDroppable({ id: `status:${status}` })
  return (
    <section
      ref={setNodeRef}
      className={`status-column${isOver ? ' is-over' : ''}`}
      data-status={status}
      aria-labelledby={`heading-${status}`}
    >
      <header className="status-heading">
        <h2 id={`heading-${status}`}>{label}</h2>
        <span>{tasks.length}</span>
      </header>
      <div className="status-tasks">
        {tasks.map((task) => (
          <TaskCard
            key={task.id}
            task={task}
            pending={pendingIds.has(task.id)}
            onStatusChange={onStatusChange}
            onEdit={onEdit}
          />
        ))}
        {tasks.length === 0 && <p className="empty-column">Перетащите задачу сюда</p>}
      </div>
    </section>
  )
}
