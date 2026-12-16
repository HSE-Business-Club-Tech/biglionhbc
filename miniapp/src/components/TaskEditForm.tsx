import { useState } from 'react'
import { X } from 'lucide-react'
import { ApiError } from '../lib/api'
import { STATUSES } from '../types'
import type { Task, TaskDepartment, TaskDetailsInput, TaskStatus } from '../types'

interface TaskEditFormProps {
  task: Task | null
  departments: TaskDepartment[]
  onCancel: () => void
  onSave: (input: TaskDetailsInput) => Promise<void>
}

export function TaskEditForm({ task, departments, onCancel, onSave }: TaskEditFormProps) {
  const [title, setTitle] = useState(task?.title || '')
  const [dept, setDept] = useState(task?.dept || (departments.length === 1 ? departments[0].code : ''))
  const [owner, setOwner] = useState(task?.owner || '')
  const [due, setDue] = useState(task?.due || '')
  const [kind, setKind] = useState<'ops' | 'project'>(task?.kind === 'project' ? 'project' : 'ops')
  const [status, setStatus] = useState<TaskStatus>(!task || task.status === 'cancelled' ? 'todo' : task.status)
  const [note, setNote] = useState(task?.note || '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (saving) return
    setError('')
    if (!title.trim()) {
      setError('Введите название задачи.')
      return
    }
    if (!dept) {
      setError('Выберите активное направление.')
      return
    }
    setSaving(true)
    try {
      await onSave({
        title: title.trim(),
        dept,
        owner: owner.trim() || null,
        due: due || null,
        kind,
        status,
        note: note.trim() || null,
      })
    } catch (caught) {
      if (task && caught instanceof ApiError && caught.status === 409) {
        setError('Задача уже изменилась в другом интерфейсе. Ваш текст сохранён в форме; закройте её и откройте задачу ещё раз, чтобы начать с актуальной версии.')
      } else {
        setError(caught instanceof Error ? caught.message : task ? 'Не удалось сохранить изменения.' : 'Не удалось создать задачу.')
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="task-editor" id="task-editor" aria-labelledby="task-editor-title">
      <div className="task-editor-heading">
        <div>
          <h2 id="task-editor-title">{task ? 'Изменить задачу' : 'Новая задача'}</h2>
          <p>{task ? `${task.id} · изменения появятся в боте и на дашборде` : 'Сразу появится в общем канбане, у бота и на дашборде'}</p>
        </div>
        <button
          type="button"
          className="icon-button"
          aria-label={task ? 'Закрыть редактирование задачи' : 'Закрыть создание задачи'}
          disabled={saving}
          onClick={onCancel}
        >
          <X size={20} />
        </button>
      </div>

      <form className="task-editor-form" onSubmit={(event) => void submit(event)} aria-busy={saving}>
        <fieldset className="create-form-fields" disabled={saving}>
          <label className="form-field">
            <span>Название</span>
            <input
              type="text"
              value={title}
              required
              maxLength={500}
              autoFocus
              placeholder={task ? undefined : 'Что нужно сделать?'}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>

          <label className="form-field">
            <span>Направление</span>
            <select value={dept} required onChange={(event) => setDept(event.target.value)}>
              <option value="" disabled>Выберите направление</option>
              {departments.map((department) => (
                <option key={department.code} value={department.code}>
                  {department.name} · #{department.code}
                </option>
              ))}
            </select>
          </label>

          <div className="task-editor-grid">
            <label className="form-field">
              <span>Ответственный</span>
              <input
                type="text"
                value={owner}
                maxLength={200}
                placeholder="Имя или @username"
                onChange={(event) => setOwner(event.target.value)}
              />
            </label>
            <label className="form-field">
              <span>Срок</span>
              <input type="date" value={due} onChange={(event) => setDue(event.target.value)} />
            </label>
            <label className="form-field">
              <span>Тип</span>
              <select value={kind} onChange={(event) => setKind(event.target.value as 'ops' | 'project')}>
                <option value="ops">Операционная</option>
                <option value="project">Стратегический проект</option>
              </select>
            </label>
            <label className="form-field">
              <span>Статус</span>
              <select value={status} onChange={(event) => setStatus(event.target.value as TaskStatus)}>
                {STATUSES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
            </label>
          </div>

          <label className="form-field">
            <span>Примечание</span>
            <textarea
              className="compact-textarea"
              value={note}
              maxLength={2000}
              placeholder="Контекст, ссылка или критерий результата"
              onChange={(event) => setNote(event.target.value)}
            />
          </label>

          {error && <div className="error-banner" role="alert">{error}</div>}
          <div className="task-editor-actions">
            <button type="button" className="secondary-button" disabled={saving} onClick={onCancel}>Отмена</button>
            <button type="submit" className="primary-button" disabled={saving}>
              {saving ? 'Сохраняем…' : task ? 'Сохранить изменения' : 'Создать задачу'}
            </button>
          </div>
        </fieldset>
      </form>
    </section>
  )
}
