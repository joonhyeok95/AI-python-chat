<script setup lang="ts">
import { ref, watch } from 'vue'
import type { ApprovalChoice, ApprovalPayload } from '@/types'

const props = defineProps<{ payload: ApprovalPayload; busy: boolean }>()
const emit = defineEmits<{ decide: [choice: ApprovalChoice] }>()

const mode = ref<'view' | 'edit' | 'reject'>('view')
const showSql = ref(false)
const sql = ref(props.payload.sql)
const comment = ref('')
watch(() => props.payload, (p) => { sql.value = p.sql; mode.value = p.errors.length ? 'edit' : 'view' }, { immediate: true })

const CONFIDENCE = { high: '높음', medium: '보통', low: '낮음' } as const
</script>

<template>
  <div class="card approval">
    <p class="title">이렇게 조회할게요</p>
    <p class="explain">{{ payload.explanation }}</p>
    <ul v-if="payload.assumptions.length" class="assume">
      <li v-for="a in payload.assumptions" :key="a">{{ a }}</li>
    </ul>
    <p class="muted facts">
      확신도 {{ CONFIDENCE[payload.confidence] }}<span v-if="payload.est_rows !== null"> · 예상 스캔 약 {{ payload.est_rows.toLocaleString() }}행</span>
    </p>
    <p v-if="payload.warn_large" class="warn">스캔 행이 많습니다. 기간을 줄이면 빨라집니다.</p>
    <div v-if="payload.errors.length" class="errors" role="alert">
      <p v-for="e in payload.errors" :key="e">{{ e }}</p>
    </div>

    <button type="button" class="btn btn-quiet toggle" @click="showSql = !showSql" :aria-expanded="showSql">
      {{ showSql ? 'SQL 접기' : 'SQL 보기' }}</button>
    <pre v-if="showSql && mode !== 'edit'" class="sql">{{ payload.sql }}</pre>
    <textarea v-if="mode === 'edit'" v-model="sql" class="input sql-edit" rows="8" aria-label="SQL 수정" />
    <input v-if="mode === 'reject'" v-model="comment" class="input" placeholder="어떻게 바꿀까요? 예) 취소 건 제외, 기간 하루로"
      aria-label="다시 만들 때 반영할 의견" @keydown.enter="emit('decide', { action: 'reject', comment })">

    <div class="actions">
      <template v-if="mode === 'view'">
        <button type="button" class="btn btn-primary" :disabled="busy || payload.errors.length > 0"
          @click="emit('decide', { action: 'approve' })">실행</button>
        <button type="button" class="btn" :disabled="busy" @click="mode = 'edit'; showSql = true">SQL 수정</button>
        <button type="button" class="btn" :disabled="busy" @click="mode = 'reject'">다시 만들기</button>
      </template>
      <template v-else-if="mode === 'edit'">
        <button type="button" class="btn btn-primary" :disabled="busy || !sql.trim()"
          @click="emit('decide', { action: 'edit', sql })">수정한 SQL 실행</button>
        <button type="button" class="btn" :disabled="busy" @click="mode = 'reject'">다시 만들기</button>
      </template>
      <template v-else>
        <button type="button" class="btn btn-primary" :disabled="busy"
          @click="emit('decide', { action: 'reject', comment })">이 의견으로 다시 만들기</button>
        <button type="button" class="btn" :disabled="busy" @click="mode = 'view'">취소</button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.title { margin: 0 0 6px; font-weight: 600; }
.explain { margin: 0 0 6px; white-space: pre-line; }
.assume { margin: 0 0 6px; padding-left: 18px; color: var(--ink-2); font-size: 13px; }
.facts { margin: 0 0 6px; font-size: 12px; }
.warn { margin: 0 0 6px; padding: 6px 10px; border-radius: var(--radius); background: var(--warn-soft); color: var(--warn); font-size: 13px; }
.errors { margin: 6px 0; padding: 6px 10px; border-radius: var(--radius); background: var(--danger-soft); color: var(--danger); font-size: 13px; }
.errors p { margin: 2px 0; }
.toggle { padding: 0; min-height: 28px; color: var(--accent); }
.sql, .sql-edit { margin: 6px 0; font-family: var(--mono); font-size: 12px; }
.sql { padding: 10px; border-radius: var(--radius); background: var(--surface-2); overflow: auto; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
</style>
