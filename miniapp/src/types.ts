export const STATUSES = [
  { id: 'backlog', label: 'Бэклог' },
  { id: 'todo', label: 'К работе' },
  { id: 'doing', label: 'В работе' },
  { id: 'review', label: 'На проверке' },
  { id: 'done', label: 'Готово' },
] as const

export type TaskStatus = (typeof STATUSES)[number]['id']

export interface Task {
  id: string
  title: string
  status: TaskStatus | 'cancelled'
  version: number
  dept: string | null
  owner: string | null
  owner_user_id: number | null
  due: string | null
  kind: string
  board: string
  stream: string | null
  note: string | null
  updated_at: string | null
}

export interface TaskDepartment {
  code: string
  name: string
}

export interface TaskDetailsInput {
  title: string
  dept: string
  owner: string | null
  due: string | null
  kind: 'ops' | 'project'
  status: TaskStatus
  note: string | null
}

export interface MiniUser {
  user_id: number
  username: string | null
  name: string
}

export interface TasksResponse {
  tasks: Task[]
  departments: TaskDepartment[]
  user: MiniUser
}

export function isOverdue(task: Task, today = new Date()) {
  if (!task.due || task.status === 'done') return false
  const day = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`
  return task.due < day
}

export function formatDue(due: string | null) {
  if (!due) return 'Без срока'
  const [year, month, day] = due.split('-').map(Number)
  if (!year || !month || !day) return due
  return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short' }).format(new Date(year, month - 1, day))
}

export type MeetingStatus = 'planned' | 'done' | 'cancelled'
export type ClosureState = 'neutral' | 'yellow' | 'green' | 'red'
export type FollowupState = 'draft' | 'ready' | 'partial' | 'delivered' | 'error'

export interface Invitation {
  handle: string
  user_id?: number
  name?: string | null
  email?: string
  state: string
  error?: string | null
}

export interface Delivery {
  chat_id: number
  state: 'pending' | 'delivered' | 'error'
  delivered_at?: string | null
  message_id?: number | null
  error?: string | null
}

export interface Followup {
  id: string
  meeting_id: string
  summary: string
  decisions: string[]
  tasks: string[]
  links: string[]
  recipients: number[]
  deliveries: Delivery[]
  state: FollowupState
  pending_review: number
  version: number
  updated_at: string | null
}

export interface RecipientChat {
  chat_id: number
  title: string
}

export interface Meeting {
  uid: string
  title: string
  start: string | null
  end: string | null
  status: MeetingStatus
  closure_state: ClosureState
  participants: string[]
  invitations: Invitation[]
  recipient_chats: RecipientChat[]
  calendar_url: string | null
  calendar_error: string | null
  dept: string | null
  project_id: string | null
  version: number
  followup: Followup | null
}

export interface MeetingPerson {
  user_id: number
  username: string
  name: string
  email: string | null
}

export interface DeliveryChat extends RecipientChat {
  kind: string | null
}

export interface MeetingsResponse {
  meetings: Meeting[]
  people: MeetingPerson[]
  delivery_chats: DeliveryChat[]
  default_delivery_chat_ids: number[]
  user: MiniUser
}

export interface MeetingCreateInput {
  title: string
  start: string
  end: string
  participants: string[]
  delivery_chat_ids: number[]
}

export interface MeetingCreateResponse {
  meeting: Meeting
}

export interface FollowupInput {
  version: number
  summary: string
  decisions: string[]
  tasks: string[]
  state: 'draft' | 'ready'
}

export interface FollowupSaveResponse {
  meeting: Meeting
  followup: Followup
}
