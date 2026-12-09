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
  feedbackBusy?: boolean
  inRag?: boolean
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
  my_feedback: 'like' | 'dislike' | null
}

export interface FeedbackResult {
  saved: boolean
  changed: boolean
  previous: boolean | null
  promoted: boolean
  in_rag: boolean
}

// ---------------------------------------------------------------- 관리자
export type Trust = 'verified' | 'user_liked' | 'demoted'

export interface VettedItem {
  vetted_id: string
  question: string
  paraphrases: string[]
  sql: string
  tables: string[]
  trust: Trust
  like_count: number
  schema_hash: string
  updated_at?: string
  stale?: boolean
}

export interface VettedPage {
  total: number
  page: number
  size: number
  items: VettedItem[]
  trust_counts: Partial<Record<Trust, number>>
}

export interface VettedInput {
  question: string
  paraphrases: string[]
  sql: string
  trust: Trust
}

export interface SqlCheck {
  ok: boolean
  errors: string[]
  sql: string | null
  tables: string[]
  vetted_id: string | null
  preview?: { columns: string[]; rows: unknown[][]; duration_ms: number }
}

export interface Breakdown {
  name: string
  likes: number
  dislikes: number
  like_rate: number | null
}

export interface FeedbackSummary {
  days: number
  total: number
  likes: number
  dislikes: number
  users: number
  runs: number
  rated_runs: number
  like_rate: number | null
  rating_rate: number | null
  daily: { day: string; likes: number; dislikes: number }[]
  by_path: Breakdown[]
  by_approval: Breakdown[]
  by_table: Breakdown[]
  vetted_counts: Partial<Record<Trust, number>>
}

export interface FeedbackItem {
  feedback_id: number
  run_id: number
  user_id: string
  liked: boolean
  comment: string | null
  created_at: string
  question: string
  executed_sql: string | null
  generated_sql: string | null
  path: string
  approval: string
  row_count: number | null
  in_rag: boolean
}

export interface FeedbackPage {
  total: number
  page: number
  size: number
  items: FeedbackItem[]
}
