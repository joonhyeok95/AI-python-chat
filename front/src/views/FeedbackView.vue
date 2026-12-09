<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError, fetchFeedback, fetchFeedbackSummary, promoteRun } from '@/api'
import type { Breakdown, FeedbackItem, FeedbackPage, FeedbackSummary } from '@/types'

/** 평가 분석 - 기간별 요약(좋아요율·평가 참여율), 일별 추이, 경로·승인 방식·테이블별 좋아요율, 평가 목록.
 *  별로예요 받은 답변은 SQL 을 고쳐 바로 검증 SQL(RAG)로 등록할 수 있다. */
const PATH: Record<string, string> = { reuse: '검증 SQL 재사용', adapt: '검증 SQL 참고', generate: '새로 생성', chat: '대화' }
const APPROVAL: Record<string, string> = { auto: '자동 (재사용)', approved: '승인', edited: '직접 수정 후 실행', none: '-' }
const PAGE_SIZE = 15

const days = ref(30)
const summary = ref<FeedbackSummary | null>(null)
const list = ref<FeedbackPage | null>(null)
const filter = ref<'all' | 'like' | 'dislike'>('dislike')
const page = ref(0)
const error = ref('')
const fixing = ref<FeedbackItem | null>(null)
const fixSql = ref('')
const fixQuestion = ref('')
const fixMsg = ref('')
const fixBusy = ref(false)

const maxDaily = computed(() => Math.max(1, ...(summary.value?.daily ?? []).map((d) => d.likes + d.dislikes)))
const totalPages = computed(() => (list.value ? Math.max(1, Math.ceil(list.value.total / PAGE_SIZE)) : 1))

async function loadSummary(): Promise<void> {
  try {
    summary.value = await fetchFeedbackSummary(days.value)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '요약을 불러오지 못했습니다.'
  }
}

async function loadList(): Promise<void> {
  try {
    list.value = await fetchFeedback({ liked: filter.value === 'all' ? undefined : filter.value === 'like', page: page.value, size: PAGE_SIZE })
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '목록을 불러오지 못했습니다.'
  }
}

function setFilter(f: 'all' | 'like' | 'dislike'): void {
  filter.value = f
  page.value = 0
  void loadList()
}

function rate(b: { likes: number; dislikes: number }): string {
  const n = b.likes + b.dislikes
  return n ? `${Math.round((100 * b.likes) / n)}%` : '-'
}

function label(kind: 'path' | 'approval' | 'table', b: Breakdown): string {
  if (kind === 'path') return PATH[b.name] ?? b.name
  if (kind === 'approval') return APPROVAL[b.name] ?? b.name
  return b.name
}

function startFix(item: FeedbackItem): void {
  fixing.value = item
  fixSql.value = item.executed_sql ?? item.generated_sql ?? ''
  fixQuestion.value = item.question
  fixMsg.value = ''
}

async function promote(): Promise<void> {
  if (!fixing.value) return
  fixBusy.value = true
  fixMsg.value = ''
  try {
    await promoteRun(fixing.value.run_id, { question: fixQuestion.value.trim(), sql: fixSql.value.trim() })
    fixing.value = null
    await Promise.all([loadList(), loadSummary()])
  } catch (e) {
    fixMsg.value = e instanceof ApiError ? e.message : '등록하지 못했습니다.'
  } finally {
    fixBusy.value = false
  }
}

function changeDays(): void {
  void loadSummary()
}

onMounted(() => Promise.all([loadSummary(), loadList()]))
</script>

<template>
  <div class="admin">
    <header class="head">
      <div>
        <h1>평가 분석</h1>
        <p class="muted lede">답변(SQL)에 대한 좋아요·별로예요를 봅니다. 별로예요가 몰리는 경로·테이블을 찾아 카탈로그나 검증 SQL 을 보강하세요.</p>
      </div>
      <label class="period">기간
        <select v-model.number="days" class="input select" @change="changeDays">
          <option :value="7">최근 7일</option>
          <option :value="30">최근 30일</option>
          <option :value="90">최근 90일</option>
        </select>
      </label>
    </header>
    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <template v-if="summary">
      <section class="tiles">
        <div class="tile card"><span class="muted">평가</span><b>{{ summary.total }}</b>
          <small class="muted">좋아요 {{ summary.likes }} · 별로예요 {{ summary.dislikes }}</small></div>
        <div class="tile card"><span class="muted">좋아요율</span><b>{{ summary.like_rate ?? '-' }}<span v-if="summary.like_rate !== null">%</span></b>
          <small class="muted">평가한 사용자 {{ summary.users }}명</small></div>
        <div class="tile card"><span class="muted">평가 참여율</span><b>{{ summary.rating_rate ?? '-' }}<span v-if="summary.rating_rate !== null">%</span></b>
          <small class="muted">실행 {{ summary.runs }}건 중 {{ summary.rated_runs }}건 평가</small></div>
        <div class="tile card"><span class="muted">검증 SQL</span><b>{{ (summary.vetted_counts.verified ?? 0) + (summary.vetted_counts.user_liked ?? 0) }}</b>
          <small class="muted">검증됨 {{ summary.vetted_counts.verified ?? 0 }} · 좋아요 {{ summary.vetted_counts.user_liked ?? 0 }} · 제외 {{ summary.vetted_counts.demoted ?? 0 }}</small></div>
      </section>

      <section class="grid">
        <div class="card">
          <h2>일별 평가</h2>
          <p v-if="!summary.daily.length" class="muted">기간 안에 평가가 없습니다.</p>
          <ul class="daily" aria-label="일별 좋아요와 별로예요 수">
            <li v-for="d in summary.daily" :key="d.day">
              <span class="day muted">{{ d.day.slice(5) }}</span>
              <span class="bar" role="img" :aria-label="`${d.day} 좋아요 ${d.likes}, 별로예요 ${d.dislikes}`">
                <span class="seg like" :style="{ width: `${(100 * d.likes) / maxDaily}%` }" />
                <span class="seg dislike" :style="{ width: `${(100 * d.dislikes) / maxDaily}%` }" />
              </span>
              <span class="nums">{{ d.likes }} / {{ d.dislikes }}</span>
            </li>
          </ul>
          <p class="legend muted"><span class="dot like" />좋아요 <span class="dot dislike" />별로예요</p>
        </div>
        <div v-for="(group, kind) in { path: summary.by_path, approval: summary.by_approval, table: summary.by_table }" :key="kind" class="card">
          <h2>{{ kind === 'path' ? 'SQL 경로별' : kind === 'approval' ? '실행 방식별' : '테이블별' }}</h2>
          <table>
            <thead><tr><th>구분</th><th class="num">좋아요</th><th class="num">별로예요</th><th class="num">좋아요율</th></tr></thead>
            <tbody>
              <tr v-for="b in group" :key="b.name">
                <td>{{ label(kind, b) }}</td><td class="num">{{ b.likes }}</td><td class="num">{{ b.dislikes }}</td>
                <td class="num" :class="{ low: b.like_rate !== null && b.like_rate < 50 }">{{ rate(b) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <section class="card">
      <div class="list-head">
        <h2>평가 목록</h2>
        <div class="seg-buttons" role="group" aria-label="평가 필터">
          <button v-for="f in (['dislike', 'like', 'all'] as const)" :key="f" type="button" class="btn small"
            :class="{ active: filter === f }" :aria-pressed="filter === f" @click="setFilter(f)">
            {{ f === 'dislike' ? '별로예요' : f === 'like' ? '좋아요' : '전체' }}</button>
        </div>
      </div>
      <div class="items">
        <article v-for="item in list?.items ?? []" :key="item.feedback_id" class="item">
          <div class="item-head">
            <span class="chip" :class="item.liked ? 'like' : 'dislike'">{{ item.liked ? '좋아요' : '별로예요' }}</span>
            <b>{{ item.question }}</b>
            <span class="muted small">{{ item.user_id }} · {{ item.created_at.slice(0, 16).replace('T', ' ') }} ·
              {{ PATH[item.path] ?? item.path }} · {{ item.row_count ?? '-' }}행</span>
            <span v-if="item.in_rag" class="chip verified">RAG 에 있음</span>
          </div>
          <p v-if="item.comment" class="comment">“{{ item.comment }}”</p>
          <details>
            <summary class="muted small">SQL</summary>
            <pre class="sql">{{ item.executed_sql ?? item.generated_sql }}</pre>
          </details>
          <button v-if="fixing?.feedback_id !== item.feedback_id" type="button" class="btn small" @click="startFix(item)">
            {{ item.liked ? '검증됨으로 등록' : 'SQL 고쳐서 RAG 등록' }}</button>
          <div v-else class="fix">
            <label class="field">질문<input v-model="fixQuestion" class="input"></label>
            <label class="field">SQL<textarea v-model="fixSql" class="input mono" rows="7" spellcheck="false" /></label>
            <p v-if="fixMsg" class="error" role="alert">{{ fixMsg }}</p>
            <div class="actions">
              <button type="button" class="btn btn-primary small" :disabled="fixBusy || !fixSql.trim()" @click="promote">검증 SQL 로 등록</button>
              <button type="button" class="btn small" @click="fixing = null">취소</button>
            </div>
          </div>
        </article>
        <p v-if="list && !list.items.length" class="muted">평가가 없습니다.</p>
      </div>
      <div v-if="list && totalPages > 1" class="pager">
        <button type="button" class="btn small" :disabled="page === 0" @click="page--; loadList()">이전</button>
        <span class="muted">{{ page + 1 }} / {{ totalPages }}</span>
        <button type="button" class="btn small" :disabled="page + 1 >= totalPages" @click="page++; loadList()">다음</button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.admin { display: flex; flex-direction: column; gap: 14px; padding: 24px clamp(16px, 4vw, 40px); overflow: auto; height: 100%; }
.head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
h1 { margin: 0; font-size: 20px; }
h2 { margin: 0 0 10px; font-size: 15px; }
.lede { margin: 4px 0 0; font-size: 13px; }
.period { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.select { width: auto; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
.tile { display: flex; flex-direction: column; gap: 2px; }
.tile b { font-size: 26px; font-variant-numeric: tabular-nums; }
.tile small { font-size: 12px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 6px 8px; border-bottom: 1px solid var(--rule); text-align: left; }
th { color: var(--ink-3); font-weight: 600; white-space: nowrap; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.low { color: var(--danger); font-weight: 600; }
.daily { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.daily li { display: grid; grid-template-columns: 44px 1fr 56px; align-items: center; gap: 8px; font-size: 12px; }
.bar { display: flex; height: 12px; background: var(--surface-2); border-radius: 3px; overflow: hidden; }
.seg.like { background: var(--accent); }
.seg.dislike { background: var(--danger); }
.nums { text-align: right; font-variant-numeric: tabular-nums; color: var(--ink-2); }
.legend { margin: 10px 0 0; font-size: 12px; display: flex; align-items: center; gap: 6px; }
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 2px; }
.dot.like { background: var(--accent); }
.dot.dislike { background: var(--danger); margin-left: 8px; }
.list-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.seg-buttons { display: flex; gap: 4px; }
.small { min-height: 30px; padding: 0 10px; font-size: 13px; }
.active { background: var(--accent-soft); border-color: var(--accent); color: var(--accent); font-weight: 600; }
.items { display: flex; flex-direction: column; }
.item { padding: 12px 0; border-bottom: 1px solid var(--rule); display: flex; flex-direction: column; gap: 6px; align-items: flex-start; }
.item-head { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.chip.like, .chip.verified { background: var(--accent-soft); color: var(--accent); }
.chip.dislike { background: var(--danger-soft); color: var(--danger); }
.comment { margin: 0; color: var(--ink-2); }
.sql { margin: 6px 0 0; padding: 8px; background: var(--surface-2); border-radius: var(--radius); font-size: 12px; overflow: auto; }
.fix { width: 100%; display: flex; flex-direction: column; gap: 8px; }
.field { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--ink-2); }
.mono { font-family: var(--mono); font-size: 12px; }
.actions { display: flex; gap: 8px; }
.error { margin: 0; padding: 8px 12px; border-radius: var(--radius); background: var(--danger-soft); color: var(--danger); }
.pager { display: flex; justify-content: center; align-items: center; gap: 10px; padding-top: 10px; }
</style>
