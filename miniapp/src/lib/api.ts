import type {
  FollowupInput,
  FollowupSaveResponse,
  MeetingCreateInput,
  MeetingCreateResponse,
  MeetingsResponse,
  Task,
  TaskDetailsInput,
  TasksResponse,
  TaskStatus,
} from '../types'
import { getInitData } from './telegram'

export class ApiError extends Error {
  status: number
  current?: unknown

  constructor(message: string, status: number, current?: unknown) {
    super(message)
    this.status = status
    this.current = current
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const initData = getInitData()
  if (!initData) {
    throw new ApiError('Откройте Mini App из чата с @biglionhbc_agent, чтобы подтвердить личность.', 401)
  }
  let response: Response
  try {
    response = await fetch(`/api/mini${path}`, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        'X-Telegram-Init-Data': initData,
        ...options.headers,
      },
    })
  } catch {
    throw new ApiError('Нет связи с сервером. Проверьте соединение и повторите.', 0)
  }
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(payload.error || 'Сервер не выполнил запрос.', response.status, payload.current)
  }
  return payload as T
}

export function loadTasks() {
  return request<TasksResponse>('/tasks')
}

export function createTask(input: TaskDetailsInput) {
  return request<{ task: Task }>('/tasks', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function updateTaskStatus(task: Task, status: TaskStatus) {
  return request<{ task: Task }>(`/tasks/${encodeURIComponent(task.id)}`, {
    method: 'PUT',
    body: JSON.stringify({ version: task.version, status }),
  })
}

export function updateTaskDetails(task: Task, input: TaskDetailsInput) {
  return request<{ task: Task }>(`/tasks/${encodeURIComponent(task.id)}`, {
    method: 'PUT',
    body: JSON.stringify({ ...input, version: task.version }),
  })
}

export function loadMeetings() {
  return request<MeetingsResponse>('/meetings')
}

export function createMeeting(input: MeetingCreateInput) {
  return request<MeetingCreateResponse>('/meetings', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function saveFollowup(meetingId: string, input: FollowupInput) {
  return request<FollowupSaveResponse>(`/meetings/${encodeURIComponent(meetingId)}/followup`, {
    method: 'PUT',
    body: JSON.stringify(input),
  })
}
