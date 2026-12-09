export interface SuggestOption {
  kind: 'vetted' | 'question' | 'proceed'
  vetted_id?: string
  question?: string
}

export interface SuggestPayload {
  type: 'suggest'
  reason: string | null
  question: string
  options: SuggestOption[]
}

export interface ApprovalPayload {
  type: 'approval'
  question: string
  sql: string
  explanation: string
  assumptions: string[]
  confidence: 'high' | 'medium' | 'low'
  est_rows: number | null
  warn_large: boolean
  errors: string[]
}

export interface SuggestChoice {
  kind: 'vetted' | 'question' | 'proceed'
  vetted_id?: string
  question?: string
}

export interface ApprovalChoice {
  action: 'approve' | 'edit' | 'reject'
  sql?: string
  comment?: string
}

export interface QueryResult {
  columns: string[]
  rows: unknown[][]
  row_count: number
  truncated: boolean
  duration_ms: number
}

/** 화면의 한 턴 (질문 + 진행 + 결과) */
export interface ChatTurn {
  id: string
  question: string
  rewritten?: string
  assumedDefaults: string[]
  step?: string
  pending?: SuggestPayload | ApprovalPayload
  result?: QueryResult
  answer?: string
  sql?: string | null
  runId?: number | null
  path?: string | null
  approval?: string | null
  error?: string
  feedback?: 'like' | 'dislike'
  busy: boolean
}

export interface ThreadItem {
  thread_id: string
  title: string | null
  updated_at: string
}

export interface StoredMessage {
  turn_no: number
  role: 'user' | 'assistant'
  content: string
  run_id: number | null
  executed_sql: string | null
  row_count: number | null
}
