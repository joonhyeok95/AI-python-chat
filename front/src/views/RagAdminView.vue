<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ApiError, checkSql, createVetted, deleteVetted, listVetted, updateVetted } from '@/api'
import type { SqlCheck, Trust, VettedItem, VettedPage } from '@/types'
import ResultTable from '@/components/ResultTable.vue'

/** RAG(검증 SQL) 관리 - 검색·등급 필터, 선택해서 질문·바꿔 말한 질문·SQL·등급 수정, 직접 등록, 삭제. */
const TRUST_LABEL: Record<Trust, string> = { verified: '검증됨', user_liked: '좋아요', demoted: '제외' }
const PAGE_SIZE = 20

const q = ref('')
const trust = ref<Trust | ''>('')
const page = ref(0)
const data = ref<VettedPage | null>(null)
const loading = ref(false)
const listError = ref('')

const selected = ref<VettedItem | null>(null)
const creating = ref(false)
const form = reactive({ question: '', paraphrases: '', sql: '', trust: 'verified' as Trust })
const check = ref<SqlCheck | null>(null)
const busy = ref(false)
const message = ref<{ kind: 'ok' | 'error'; text: string } | null>(null)
const confirmDelete = ref(false)

const totalPages = computed(() => (data.value ? Math.max(1, Math.ceil(data.value.total / PAGE_SIZE)) : 1))
const editing = computed(() => creating.value || selected.value !== null)

async function load(): Promise<void> {
  loading.value = true
  listError.value = ''
  try {
    data.value = await listVetted({ q: q.value.trim() || undefined, trust: trust.value || undefined, page: page.value, size: PAGE_SIZE })
  } catch (e) {
    listError.value = e instanceof ApiError ? e.message : '목록을 불러오지 못했습니다.'
  } finally {
    loading.value = false
  }
}

function search(): void {
  page.value = 0
  void load()
}

function open(item: VettedItem): void {
  creating.value = false
  selected.value = item
  Object.assign(form, { question: item.question, paraphrases: item.paraphrases.join('\n'), sql: item.sql, trust: item.trust })
  check.value = null
  message.value = null
  confirmDelete.value = false
}

function startCreate(): void {
  selected.value = null
  creating.value = true
  Object.assign(form, { question: '', paraphrases: '', sql: '', trust: 'verified' })
  check.value = null
  message.value = null
}

function close(): void {
  selected.value = null
  creating.value = false
}

async function runCheck(): Promise<void> {
  busy.value = true
  try {
    check.value = await checkSql(form.sql)
  } catch (e) {
    message.value = { kind: 'error', text: e instanceof ApiError ? e.message : 'SQL 검사 실패' }
  } finally {
    busy.value = false
  }
}

async function save(): Promise<void> {
  busy.value = true
  message.value = null
  const body = { question: form.question.trim(), sql: form.sql.trim(), trust: form.trust,
    paraphrases: form.paraphrases.split('\n').map((p) => p.trim()).filter(Boolean) }
  try {
    if (creating.value) {
      const saved = await createVetted(body)
      message.value = { kind: 'ok', text: '등록했습니다.' }
      creating.value = false
      selected.value = saved
    } else if (selected.value) {
      const saved = await updateVetted(selected.value.vetted_id, body)
      message.value = { kind: 'ok', text: saved.previous_id ? 'SQL 구조가 바뀌어 새 ID 로 저장했습니다.' : '저장했습니다.' }
      selected.value = saved
    }
    await load()
  } catch (e) {
    message.value = { kind: 'error', text: e instanceof ApiError ? e.message : '저장하지 못했습니다.' }
  } finally {
    busy.value = false
  }
}

async function remove(): Promise<void> {
  if (!selected.value) return
  busy.value = true
  try {
    await deleteVetted(selected.value.vetted_id)
    close()
    await load()
  } catch (e) {
    message.value = { kind: 'error', text: e instanceof ApiError ? e.message : '삭제하지 못했습니다.' }
  } finally {
    busy.value = false
    confirmDelete.value = false
  }
}

function go(next: number): void {
  page.value = next
  void load()
}

onMounted(load)
</script>

<template>
  <div class="admin">
    <header class="head">
      <div>
        <h1>RAG 관리 <span class="muted count">검증 SQL {{ data?.total ?? '…' }}건</span></h1>
        <p class="muted lede">채팅이 먼저 찾아 쓰는 질문-SQL 입니다. 좋아요를 받은 SQL 이 자동으로 쌓이고, 여기서 고치거나 등급을 바꿀 수 있습니다.</p>
      </div>
      <button type="button" class="btn btn-primary" @click="startCreate">+ 직접 등록</button>
    </header>

    <form class="filters" @submit.prevent="search">
      <input v-model="q" class="input" placeholder="질문 또는 테이블 이름으로 검색" aria-label="검색어">
      <select v-model="trust" class="input select" aria-label="등급" @change="search">
        <option value="">전체 등급</option>
        <option v-for="(label, key) in TRUST_LABEL" :key="key" :value="key">
          {{ label }} ({{ data?.trust_counts[key] ?? 0 }})</option>
      </select>
      <button type="submit" class="btn">검색</button>
    </form>

    <div class="body">
      <section class="list card" :aria-busy="loading">
        <p v-if="listError" class="error" role="alert">{{ listError }}</p>
        <table v-else>
          <thead><tr><th>질문</th><th>테이블</th><th>등급</th><th class="num">점수</th></tr></thead>
          <tbody>
            <tr v-for="item in data?.items ?? []" :key="item.vetted_id" :class="{ on: selected?.vetted_id === item.vetted_id }">
              <td>
                <button type="button" class="link" @click="open(item)">{{ item.question }}</button>
                <span v-if="item.paraphrases.length" class="muted small"> 외 {{ item.paraphrases.length }}개 표현</span>
                <span v-if="item.stale" class="chip warn">스키마 변경 - 재검증 필요</span>
              </td>
              <td class="muted small">{{ item.tables.join(', ') }}</td>
              <td><span class="chip" :class="item.trust">{{ TRUST_LABEL[item.trust] }}</span></td>
              <td class="num">{{ item.like_count }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="data && !data.items.length" class="muted empty">검증 SQL 이 없습니다.</p>
        <div v-if="data && totalPages > 1" class="pager">
          <button type="button" class="btn" :disabled="page === 0" @click="go(page - 1)">이전</button>
          <span class="muted">{{ page + 1 }} / {{ totalPages }}</span>
          <button type="button" class="btn" :disabled="page + 1 >= totalPages" @click="go(page + 1)">다음</button>
        </div>
      </section>

      <section v-if="editing" class="editor card" aria-label="검증 SQL 편집">
        <div class="editor-head">
          <h2>{{ creating ? '검증 SQL 등록' : '검증 SQL 수정' }}</h2>
          <button type="button" class="btn btn-quiet" aria-label="닫기" @click="close">✕</button>
        </div>
        <label class="field">대표 질문
          <input v-model="form.question" class="input" maxlength="500" required>
        </label>
        <label class="field">바꿔 말한 질문 (한 줄에 하나 - 검색이 이 표현들로도 찾음)
          <textarea v-model="form.paraphrases" class="input" rows="3" />
        </label>
        <label class="field">SQL
          <textarea v-model="form.sql" class="input mono" rows="9" spellcheck="false" />
        </label>
        <div class="row">
          <label class="field inline">등급
            <select v-model="form.trust" class="input select">
              <option v-for="(label, key) in TRUST_LABEL" :key="key" :value="key">{{ label }}</option>
            </select>
          </label>
          <span class="muted small">검증됨 = 검색 우선, 제외 = 검색에서 빠짐</span>
        </div>
        <div v-if="check" class="check" :class="check.ok ? 'ok' : 'bad'" role="status">
          <p v-if="check.ok">검사 통과 · 테이블 {{ check.tables.join(', ') }} · 미리보기 {{ check.preview?.rows.length ?? 0 }}행</p>
          <p v-for="e in check.errors" :key="e">{{ e }}</p>
        </div>
        <ResultTable v-if="check?.preview" :result="{ columns: check.preview.columns, rows: check.preview.rows,
          row_count: check.preview.rows.length, truncated: false, duration_ms: check.preview.duration_ms }" />
        <p v-if="message" :class="message.kind === 'ok' ? 'okmsg' : 'error'" role="alert">{{ message.text }}</p>
        <div class="actions">
          <button type="button" class="btn" :disabled="busy || !form.sql.trim()" @click="runCheck">검사·미리보기</button>
          <button type="button" class="btn btn-primary" :disabled="busy || !form.question.trim() || !form.sql.trim()" @click="save">저장</button>
          <template v-if="selected">
            <button v-if="!confirmDelete" type="button" class="btn danger" :disabled="busy" @click="confirmDelete = true">삭제</button>
            <template v-else>
              <span class="small">정말 삭제할까요?</span>
              <button type="button" class="btn danger" :disabled="busy" @click="remove">삭제</button>
              <button type="button" class="btn" @click="confirmDelete = false">취소</button>
            </template>
          </template>
        </div>
        <p v-if="selected" class="muted small mono">ID {{ selected.vetted_id }}</p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.admin { display: flex; flex-direction: column; gap: 14px; padding: 24px clamp(16px, 4vw, 40px); overflow: auto; height: 100%; }
.head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
h1 { margin: 0; font-size: 20px; }
.count { font-size: 14px; font-weight: 400; }
.lede { margin: 4px 0 0; font-size: 13px; }
.filters { display: flex; gap: 8px; flex-wrap: wrap; }
.filters .input { flex: 1 1 240px; }
.select { flex: 0 0 auto !important; width: auto; }
.body { display: flex; gap: 14px; align-items: flex-start; flex-wrap: wrap; }
.list { flex: 999 1 480px; min-width: 0; padding: 0; overflow: auto; }
.editor { flex: 1 1 420px; display: flex; flex-direction: column; gap: 10px; }
.editor-head { display: flex; justify-content: space-between; align-items: center; }
h2 { margin: 0; font-size: 16px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 8px 12px; border-bottom: 1px solid var(--rule); text-align: left; vertical-align: top; }
th { background: var(--surface-2); font-weight: 600; position: sticky; top: 0; }
tr.on td { background: var(--accent-soft); }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.link { border: 0; background: none; padding: 0; color: var(--accent); cursor: pointer; text-align: left; font: inherit; }
.small { font-size: 12px; }
.chip.verified { background: var(--accent-soft); color: var(--accent); }
.chip.demoted { background: var(--danger-soft); color: var(--danger); }
.chip.warn { background: var(--warn-soft); color: var(--warn); margin-left: 6px; }
.empty { padding: 16px; }
.pager { display: flex; justify-content: center; align-items: center; gap: 10px; padding: 10px; }
.field { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--ink-2); }
.field.inline { flex-direction: row; align-items: center; gap: 8px; }
.row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.mono { font-family: var(--mono); font-size: 12px; }
.check { padding: 8px 12px; border-radius: var(--radius); font-size: 13px; }
.check p { margin: 2px 0; }
.check.ok { background: var(--accent-soft); color: var(--accent); }
.check.bad, .error { background: var(--danger-soft); color: var(--danger); padding: 8px 12px; border-radius: var(--radius); margin: 0; }
.okmsg { margin: 0; color: var(--ok); }
.actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.danger { color: var(--danger); border-color: var(--danger); }
</style>
