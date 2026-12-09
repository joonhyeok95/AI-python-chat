<script setup lang="ts">
import { nextTick, onMounted, reactive, ref } from 'vue'
import { ApiError, ask, deleteThread, fetchMe, fetchMessages, fetchPending, fetchThreads, getUser, resume, sendFeedback, setUser, usesHeaderAuth } from './api'
import type { ApprovalChoice, ChatTurn, SuggestChoice, ThreadItem } from './types'
import TurnView from './components/TurnView.vue'
import FeedbackView from './views/FeedbackView.vue'
import RagAdminView from './views/RagAdminView.vue'

const title = import.meta.env.VITE_APP_TITLE ?? 'GSRE'
const user = ref(getUser())
const threads = ref<ThreadItem[]>([])
const threadId = ref(newThreadId())
const turns = reactive<ChatTurn[]>([])
const input = ref('')
const listEl = ref<HTMLElement | null>(null)
type View = 'chat' | 'rag' | 'feedback'
const VIEWS: { key: View; label: string; admin: boolean }[] = [
  { key: 'chat', label: '채팅', admin: false },
  { key: 'rag', label: 'RAG 관리', admin: true },
  { key: 'feedback', label: '평가 분석', admin: true },
]
const isAdmin = ref(false)
const view = ref<View>('chat')

/** 주소 #rag / #feedback 으로 화면 유지 (관리자만) */
function syncView(): void {
  const hash = location.hash.replace('#', '') as View
  view.value = VIEWS.some((v) => v.key === hash) && (hash === 'chat' || isAdmin.value) ? hash : 'chat'
}

function go(next: View): void {
  location.hash = next === 'chat' ? '' : next
  view.value = next
}

async function loadMe(): Promise<void> {
  try {
    isAdmin.value = (await fetchMe()).admin
  } catch {
    isAdmin.value = false
  }
  syncView()
}

const EXAMPLES = ['최근 1시간 CPU 사용률 높은 서버', '재시작이 많은 파드', '오늘 로드밸런서 5xx 오류율', '상태']

function newThreadId(): string {
  return 't-' + crypto.randomUUID().slice(0, 12)
}

const busy = () => turns.some((t) => t.busy || t.pending)

async function scrollDown(): Promise<void> {
  await nextTick()
  listEl.value?.scrollTo({ top: listEl.value.scrollHeight, behavior: 'smooth' })
}

/** SSE 이벤트를 턴에 반영 */
function handler(turn: ChatTurn) {
  return (event: string, data: any) => {
    switch (event) {
      case 'step': turn.step = data.label; break
      case 'rewritten': turn.rewritten = data.question; turn.assumedDefaults = data.assumed_defaults; break
      case 'interrupt': turn.pending = data; turn.busy = false; break
      case 'result': turn.result = data; break
      case 'answer':
        Object.assign(turn, { answer: data.answer, sql: data.sql, runId: data.run_id, path: data.path,
          approval: data.approval, pending: undefined, busy: false })
        void loadThreads()
        break
      case 'error': turn.error = data.message; turn.busy = false; break
    }
    void scrollDown()
  }
}

async function run(turn: ChatTurn, action: () => Promise<void>): Promise<void> {
  turn.busy = true
  turn.error = undefined
  try {
    await action()
  } catch (e) {
    turn.error = e instanceof ApiError ? e.message : '연결이 끊겼습니다. 다시 시도해 주세요.'
  } finally {
    turn.busy = false
  }
}

async function submit(text?: string): Promise<void> {
  const question = (text ?? input.value).trim()
  if (!question || busy()) return
  input.value = ''
  const turn = reactive<ChatTurn>({ id: crypto.randomUUID(), question, assumedDefaults: [], busy: true })
  turns.push(turn)
  void scrollDown()
  await run(turn, () => ask(threadId.value, question, handler(turn)))
  if (turn.error && turn.error.includes('확인을 기다리는')) {
    if (await restorePending(threadId.value)) {
      turns.splice(turns.indexOf(turn), 1) // 보낸 질문은 입력창으로 되돌리고 대기 카드를 먼저 처리하게
      input.value = question
    } else {
      turn.error = '대기 중인 단계를 찾지 못했습니다. 새 대화로 시작해 주세요.'
    }
  }
}

async function onSuggest(turn: ChatTurn, choice: SuggestChoice): Promise<void> {
  turn.pending = undefined
  await run(turn, () => resume(threadId.value, { suggest: choice }, handler(turn)))
}

async function onApprove(turn: ChatTurn, choice: ApprovalChoice): Promise<void> {
  turn.pending = undefined
  await run(turn, () => resume(threadId.value, { approval: choice }, handler(turn)))
}

async function onFeedback(turn: ChatTurn, liked: boolean): Promise<void> {
  const next = liked ? 'like' : 'dislike'
  if (!turn.runId || turn.feedbackBusy || turn.feedback === next) return // 같은 평가 반복·연속 클릭 무시
  turn.feedbackBusy = true
  try {
    const res = await sendFeedback(turn.runId, liked)
    turn.feedback = next
    turn.inRag = res.in_rag
  } catch (e) {
    turn.error = e instanceof ApiError ? e.message : '평가를 저장하지 못했습니다.'
  } finally {
    turn.feedbackBusy = false
  }
}

async function loadThreads(): Promise<void> {
  try {
    threads.value = await fetchThreads()
  } catch {
    threads.value = []
  }
}

async function openThread(id: string): Promise<void> {
  if (busy()) return
  threadId.value = id
  turns.splice(0)
  const messages = await fetchMessages(id)
  for (const m of messages.filter((x) => x.role === 'user')) {
    const a = messages.find((x) => x.role === 'assistant' && x.turn_no === m.turn_no)
    turns.push(reactive<ChatTurn>({ id: `${id}-${m.turn_no}`, question: m.content, assumedDefaults: [], busy: false,
      answer: a?.content, sql: a?.executed_sql, runId: a?.run_id, feedback: a?.my_feedback ?? undefined }))
  }
  await restorePending(id)
  void scrollDown()
}

/** 승인·선택을 기다리는 카드가 남아 있으면 다시 보여 준다 (저장된 이력에는 아직 없는 턴) */
async function restorePending(id: string): Promise<boolean> {
  const pending = await fetchPending(id).catch(() => null)
  if (!pending || threadId.value !== id) return false
  turns.push(reactive<ChatTurn>({ id: `${id}-pending`, question: pending.question ?? pending.payload.question,
    rewritten: pending.payload.question, assumedDefaults: [], busy: false, pending: pending.payload }))
  void scrollDown()
  return true
}

const confirmDeleteId = ref<string | null>(null)
const listError = ref('')

/** 채팅 삭제 (soft delete - 목록에서만 사라지고 DB 에는 남음) */
async function removeThread(id: string): Promise<void> {
  listError.value = ''
  try {
    await deleteThread(id)
    if (id === threadId.value) {
      threadId.value = newThreadId()
      turns.splice(0)
    }
    await loadThreads()
  } catch (e) {
    listError.value = e instanceof ApiError ? e.message : '삭제하지 못했습니다.'
  } finally {
    confirmDeleteId.value = null
  }
}

function newChat(): void {
  if (busy()) return
  threadId.value = newThreadId()
  turns.splice(0)
}

function changeUser(): void {
  setUser(user.value.trim())
  newChat()
  void loadThreads()
  void loadMe()
}

onMounted(() => {
  window.addEventListener('hashchange', syncView)
  void loadThreads()
  void loadMe()
})
</script>

<template>
  <div class="layout">
    <aside class="side">
      <div class="brand">{{ title }}</div>
      <nav v-if="isAdmin" class="views" aria-label="화면">
        <button v-for="v in VIEWS" :key="v.key" type="button" class="view-btn" :class="{ on: view === v.key }"
          :aria-current="view === v.key ? 'page' : undefined" @click="go(v.key)">{{ v.label }}</button>
      </nav>
      <button type="button" class="btn new" :disabled="busy()" @click="newChat">+ 새 대화</button>
      <nav class="threads" aria-label="대화 목록">
        <div v-for="t in threads" :key="t.thread_id" class="thread-row" :class="{ on: t.thread_id === threadId }">
          <template v-if="confirmDeleteId === t.thread_id">
            <span class="confirm">삭제할까요?</span>
            <button type="button" class="mini danger" @click="removeThread(t.thread_id)">삭제</button>
            <button type="button" class="mini" @click="confirmDeleteId = null">취소</button>
          </template>
          <template v-else>
            <button type="button" class="thread" @click="openThread(t.thread_id)">{{ t.title || t.thread_id }}</button>
            <button type="button" class="del" :aria-label="`'${t.title || t.thread_id}' 대화 삭제`" title="대화 삭제"
              :disabled="busy() && t.thread_id === threadId" @click="confirmDeleteId = t.thread_id">
              <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path d="M5 7h14M10 11v6M14 11v6M7 7l1 12h8l1-12M9 7V4h6v3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>
            </button>
          </template>
        </div>
        <p v-if="listError" class="list-error" role="alert">{{ listError }}</p>
        <p v-if="!threads.length" class="muted empty">대화가 없습니다</p>
      </nav>
      <label v-if="usesHeaderAuth" class="user">
        <span class="muted">사용자 (로컬 전용)</span>
        <input v-model="user" class="input" @change="changeUser">
      </label>
    </aside>

    <main v-if="view === 'rag'" class="main"><RagAdminView /></main>
    <main v-else-if="view === 'feedback'" class="main"><FeedbackView /></main>
    <main v-else class="main">
      <section ref="listEl" class="list" aria-live="polite">
        <div v-if="!turns.length" class="welcome">
          <h1>운영 지표를 물어보세요</h1>
          <p class="muted">서버 OS 헬스, 쿠버네티스, 로드밸런서, 스토리지, 알림 데이터를 SQL 로 조회합니다.
            새로 만든 SQL 은 실행 전에 확인을 받고, 좋아요를 누른 SQL 은 다음부터 바로 재사용합니다.</p>
          <div class="examples">
            <button v-for="e in EXAMPLES" :key="e" type="button" class="btn" @click="submit(e)">{{ e }}</button>
          </div>
        </div>
        <TurnView v-for="t in turns" :key="t.id" :turn="t" @suggest="onSuggest(t, $event)"
          @approve="onApprove(t, $event)" @feedback="onFeedback(t, $event)" />
      </section>

      <form class="composer" @submit.prevent="submit()">
        <textarea v-model="input" class="input" rows="2" placeholder="예) prod-a 클러스터 메모리 사용률 높은 서버 (Enter 전송, Shift+Enter 줄바꿈)"
          aria-label="질문" :disabled="busy()" @keydown.enter.exact.prevent="submit()" />
        <button type="submit" class="btn btn-primary" :disabled="busy() || !input.trim()">보내기</button>
      </form>
    </main>
  </div>
</template>

<style scoped>
.layout { display: flex; height: 100%; }
.side { flex: 0 0 248px; display: flex; flex-direction: column; gap: 10px; padding: 16px 12px; border-right: 1px solid var(--rule); background: var(--surface); }
.views { display: flex; gap: 4px; padding: 4px; border-radius: var(--radius); background: var(--surface-2); }
.view-btn { flex: 1; min-height: 32px; border: 0; border-radius: 6px; background: transparent; color: var(--ink-2); cursor: pointer; font-size: 13px; }
.view-btn.on { background: var(--surface); color: var(--ink); font-weight: 600; box-shadow: 0 0 0 1px var(--rule); }
.brand { font-weight: 700; font-size: 15px; padding: 0 4px; }
.new { width: 100%; }
.threads { flex: 1; overflow: auto; display: flex; flex-direction: column; gap: 2px; }
.thread-row { display: flex; align-items: center; gap: 4px; border-radius: var(--radius); min-height: 36px; padding-right: 4px; }
.thread-row:hover { background: var(--surface-2); }
.thread-row.on { background: var(--accent-soft); }
.thread { flex: 1; min-width: 0; text-align: left; padding: 8px 10px; border: 0; background: transparent; cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink-2); }
.thread-row.on .thread { color: var(--accent); font-weight: 600; }
.del { flex: none; display: grid; place-items: center; width: 28px; height: 28px; border: 0; border-radius: 6px; background: transparent; color: var(--ink-3); cursor: pointer; opacity: 0; }
.thread-row:hover .del, .thread-row.on .del, .del:focus-visible { opacity: 1; }
.del:hover { color: var(--danger); background: var(--danger-soft); }
.confirm { flex: 1; padding-left: 10px; font-size: 13px; color: var(--ink-2); }
.mini { height: 28px; padding: 0 8px; border: 1px solid var(--rule); border-radius: 6px; background: var(--surface); font-size: 12px; cursor: pointer; }
.mini.danger { color: var(--danger); border-color: var(--danger); }
.list-error { margin: 4px 0; padding: 6px 10px; border-radius: var(--radius); background: var(--danger-soft); color: var(--danger); font-size: 12px; }
@media (hover: none) { .del { opacity: 1; } }
.empty { font-size: 13px; padding: 0 10px; }
.user { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.list { flex: 1; overflow: auto; padding: 24px clamp(16px, 5vw, 64px); display: flex; flex-direction: column; gap: 28px; }
.welcome { max-width: 640px; margin: 8vh auto 0; text-align: center; }
.welcome h1 { font-size: 22px; margin: 0 0 8px; }
.examples { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 16px; }
.composer { display: flex; gap: 8px; align-items: flex-end; padding: 12px clamp(16px, 5vw, 64px) 16px; border-top: 1px solid var(--rule); background: var(--surface); }
.composer .input { resize: none; }
.composer .btn { white-space: nowrap; }
@media (max-width: 720px) {
  .layout { flex-direction: column; }
  .side { flex: none; flex-direction: row; flex-wrap: wrap; align-items: center; border-right: 0; border-bottom: 1px solid var(--rule); }
  .threads, .user { display: none; }
  .new { width: auto; }
}
</style>
