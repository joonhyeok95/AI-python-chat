<script setup lang="ts">
import { nextTick, onMounted, reactive, ref } from 'vue'
import { ApiError, ask, fetchMessages, fetchThreads, getUser, resume, sendFeedback, setUser, usesHeaderAuth } from './api'
import type { ApprovalChoice, ChatTurn, SuggestChoice, ThreadItem } from './types'
import TurnView from './components/TurnView.vue'

const title = import.meta.env.VITE_APP_TITLE ?? 'GSRE'
const user = ref(getUser())
const threads = ref<ThreadItem[]>([])
const threadId = ref(newThreadId())
const turns = reactive<ChatTurn[]>([])
const input = ref('')
const listEl = ref<HTMLElement | null>(null)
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
  if (!turn.runId) return
  try {
    await sendFeedback(turn.runId, liked)
    turn.feedback = liked ? 'like' : 'dislike'
  } catch (e) {
    turn.error = e instanceof ApiError ? e.message : '평가를 저장하지 못했습니다.'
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
      answer: a?.content, sql: a?.executed_sql, runId: a?.run_id }))
  }
  void scrollDown()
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
}

onMounted(loadThreads)
</script>

<template>
  <div class="layout">
    <aside class="side">
      <div class="brand">{{ title }}</div>
      <button type="button" class="btn new" :disabled="busy()" @click="newChat">+ 새 대화</button>
      <nav class="threads" aria-label="대화 목록">
        <button v-for="t in threads" :key="t.thread_id" type="button" class="thread"
          :class="{ on: t.thread_id === threadId }" @click="openThread(t.thread_id)">
          {{ t.title || t.thread_id }}</button>
        <p v-if="!threads.length" class="muted empty">대화가 없습니다</p>
      </nav>
      <label v-if="usesHeaderAuth" class="user">
        <span class="muted">사용자 (로컬 전용)</span>
        <input v-model="user" class="input" @change="changeUser">
      </label>
    </aside>

    <main class="main">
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
.brand { font-weight: 700; font-size: 15px; padding: 0 4px; }
.new { width: 100%; }
.threads { flex: 1; overflow: auto; display: flex; flex-direction: column; gap: 2px; }
.thread { text-align: left; padding: 8px 10px; border: 0; border-radius: var(--radius); background: transparent; cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink-2); }
.thread:hover { background: var(--surface-2); }
.thread.on { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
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
