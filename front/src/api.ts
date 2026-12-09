// ai-chat API. 채팅은 POST + SSE 라 EventSource 대신 fetch 스트림을 읽는다.
import type {
  ApprovalChoice, ApprovalPayload, FeedbackPage, FeedbackResult, FeedbackSummary, SqlCheck, StoredMessage, SuggestChoice, SuggestPayload, ThreadItem,
  VettedInput, VettedItem, VettedPage,
} from './types'

const BASE = import.meta.env.VITE_API_BASE ?? ''
const AUTH_MODE = import.meta.env.VITE_AUTH_MODE ?? 'header'

let currentUser = import.meta.env.VITE_DEV_USER || ''
export function setUser(user: string): void {
  currentUser = user
}
export function getUser(): string {
  return currentUser
}
export const usesHeaderAuth = AUTH_MODE === 'header'

function headers(): HeadersInit {
  const h: Record<string, string> = { 'Content-Type': 'application/json' }
  if (usesHeaderAuth && currentUser) h['X-User-Id'] = currentUser
  return h
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new ApiError(res.status, body.detail ?? `요청 실패 (${res.status})`)
  }
  return res.json() as Promise<T>
}

export type SseHandler = (event: string, data: any) => void

async function stream(path: string, body: unknown, onEvent: SseHandler): Promise<void> {
  const res = await fetch(BASE + path, { method: 'POST', headers: headers(), body: JSON.stringify(body) })
  if (!res.ok || !res.body) {
    const detail = await res.json().catch(() => ({}))
    throw new ApiError(res.status, detail.detail ?? `요청 실패 (${res.status})`)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    // SSE 이벤트는 빈 줄로 구분 (sse-starlette 는 \r\n 사용)
    const parts = buffer.split(/\r?\n\r?\n/)
    buffer = parts.pop() ?? ''
    for (const part of parts) {
      let event = 'message'
      const data: string[] = []
      for (const line of part.split(/\r?\n/)) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
      }
      if (data.length) onEvent(event, JSON.parse(data.join('\n')))
    }
  }
}

export function ask(threadId: string, question: string, onEvent: SseHandler): Promise<void> {
  return stream(`/api/chat/${encodeURIComponent(threadId)}`, { question }, onEvent)
}

export function resume(threadId: string, body: { suggest?: SuggestChoice; approval?: ApprovalChoice },
  onEvent: SseHandler): Promise<void> {
  return stream(`/api/chat/${encodeURIComponent(threadId)}/resume`, body, onEvent)
}

export async function sendFeedback(runId: number, liked: boolean): Promise<FeedbackResult> {
  const res = await fetch(`${BASE}/api/runs/${runId}/feedback`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ liked }),
  })
  return json(res)
}

export async function fetchMe(): Promise<{ user: string; admin: boolean }> {
  return json(await fetch(`${BASE}/api/me`, { headers: headers() }))
}

// ---------------------------------------------------------------- 관리자
async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(BASE + path, { method, headers: headers(), body: body === undefined ? undefined : JSON.stringify(body) })
  if (!res.ok) {
    const b = await res.json().catch(() => ({}))
    const detail = b.detail
    const message = typeof detail === 'string' ? detail
      : detail?.errors ? `${detail.message}: ${detail.errors.join(', ')}` : detail?.message ?? `요청 실패 (${res.status})`
    throw new ApiError(res.status, message)
  }
  return res.json() as Promise<T>
}

export function listVetted(params: { q?: string; trust?: string; page: number; size: number }): Promise<VettedPage> {
  const qs = new URLSearchParams({ page: String(params.page), size: String(params.size) })
  if (params.q) qs.set('q', params.q)
  if (params.trust) qs.set('trust', params.trust)
  return send('GET', `/api/admin/vetted?${qs}`)
}
export const createVetted = (body: VettedInput) => send<VettedItem>('POST', '/api/admin/vetted', body)
export const updateVetted = (id: string, body: VettedInput) =>
  send<VettedItem & { previous_id: string | null }>('PUT', `/api/admin/vetted/${id}`, body)
export const deleteVetted = (id: string) => send<{ deleted: string }>('DELETE', `/api/admin/vetted/${id}`)
export const checkSql = (sql: string) => send<SqlCheck>('POST', '/api/admin/sql/check', { sql, preview: true })
export const fetchFeedbackSummary = (days: number) => send<FeedbackSummary>('GET', `/api/admin/feedback/summary?days=${days}`)
export function fetchFeedback(params: { liked?: boolean; page: number; size: number }): Promise<FeedbackPage> {
  const qs = new URLSearchParams({ page: String(params.page), size: String(params.size) })
  if (params.liked !== undefined) qs.set('liked', String(params.liked))
  return send('GET', `/api/admin/feedback?${qs}`)
}
export const promoteRun = (runId: number, body: { question?: string; sql?: string }) =>
  send<VettedItem>('POST', `/api/admin/runs/${runId}/promote`, body)

export async function fetchPending(threadId: string)
  : Promise<{ node: string; payload: SuggestPayload | ApprovalPayload; question: string } | null> {
  return json(await fetch(`${BASE}/api/chat/${encodeURIComponent(threadId)}/pending`, { headers: headers() }))
}

export async function deleteThread(threadId: string): Promise<void> {
  await json(await fetch(`${BASE}/api/threads/${encodeURIComponent(threadId)}`, { method: 'DELETE', headers: headers() }))
}

export async function fetchThreads(): Promise<ThreadItem[]> {
  return json(await fetch(`${BASE}/api/threads`, { headers: headers() }))
}

export async function fetchMessages(threadId: string): Promise<StoredMessage[]> {
  return json(await fetch(`${BASE}/api/threads/${encodeURIComponent(threadId)}/messages`, { headers: headers() }))
}
