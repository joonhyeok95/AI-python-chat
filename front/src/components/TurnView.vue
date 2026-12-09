<script setup lang="ts">
import { ref } from 'vue'
import type { ApprovalChoice, ChatTurn, SuggestChoice } from '@/types'
import ApprovalCard from './ApprovalCard.vue'
import ResultTable from './ResultTable.vue'
import SuggestCard from './SuggestCard.vue'

defineProps<{ turn: ChatTurn }>()
const emit = defineEmits<{
  suggest: [choice: SuggestChoice]
  approve: [choice: ApprovalChoice]
  feedback: [liked: boolean]
}>()
const showSql = ref(false)
const PATH = { reuse: '검증 SQL 재사용', adapt: '검증 SQL 참고', generate: '새로 생성', chat: '대화' } as Record<string, string>
</script>

<template>
  <article class="turn">
    <div class="question"><p>{{ turn.question }}</p></div>

    <div class="assistant">
      <p v-if="turn.rewritten && turn.rewritten !== turn.question" class="rewritten muted">
        이렇게 이해했어요 · {{ turn.rewritten }}
        <span v-for="d in turn.assumedDefaults" :key="d" class="chip">{{ d }}</span>
      </p>

      <SuggestCard v-if="turn.pending?.type === 'suggest'" :payload="turn.pending" :busy="turn.busy"
        @choose="emit('suggest', $event)" />
      <ApprovalCard v-else-if="turn.pending?.type === 'approval'" :payload="turn.pending" :busy="turn.busy"
        @decide="emit('approve', $event)" />

      <p v-if="turn.busy && turn.step" class="step muted" aria-live="polite"><span class="dot" />{{ turn.step }}</p>
      <p v-if="turn.error" class="error" role="alert">{{ turn.error }}</p>

      <ResultTable v-if="turn.result" :result="turn.result" />
      <p v-if="turn.answer" class="answer">{{ turn.answer }}</p>

      <div v-if="turn.answer && !turn.busy" class="foot">
        <span v-if="turn.path" class="chip">{{ PATH[turn.path] ?? turn.path }}</span>
        <button v-if="turn.sql" type="button" class="btn btn-quiet small" @click="showSql = !showSql">
          {{ showSql ? 'SQL 접기' : 'SQL' }}</button>
        <!-- 평가는 답변당 1건 : 같은 버튼은 다시 누를 수 없고, 다른 쪽을 누르면 평가가 바뀐다 (저장 중에는 둘 다 잠금) -->
        <template v-if="turn.runId && turn.sql">
          <button type="button" class="btn btn-quiet small" :class="{ on: turn.feedback === 'like' }"
            :aria-pressed="turn.feedback === 'like'" :disabled="turn.feedbackBusy || turn.feedback === 'like'"
            @click="emit('feedback', true)">좋아요</button>
          <button type="button" class="btn btn-quiet small" :class="{ on: turn.feedback === 'dislike' }"
            :aria-pressed="turn.feedback === 'dislike'" :disabled="turn.feedbackBusy || turn.feedback === 'dislike'"
            @click="emit('feedback', false)">별로예요</button>
          <span v-if="turn.feedback === 'like' && turn.inRag !== false" class="muted small-text">검증 SQL 로 저장했어요</span>
          <span v-else-if="turn.feedback" class="muted small-text">평가했어요 (다른 쪽을 누르면 바뀝니다)</span>
        </template>
      </div>
      <pre v-if="showSql && turn.sql" class="sql">{{ turn.sql }}</pre>
    </div>
  </article>
</template>

<style scoped>
.turn { display: flex; flex-direction: column; gap: 10px; }
.question { align-self: flex-end; max-width: 80%; }
.question p { margin: 0; padding: 10px 14px; border-radius: 14px 14px 4px 14px; background: var(--accent); color: var(--accent-ink); white-space: pre-line; }
.assistant { display: flex; flex-direction: column; gap: 10px; max-width: 100%; }
.rewritten { margin: 0; font-size: 13px; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.step { margin: 0; font-size: 13px; display: flex; align-items: center; gap: 8px; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); animation: pulse 1s infinite alternate; }
@keyframes pulse { from { opacity: .3 } to { opacity: 1 } }
.error { margin: 0; padding: 8px 12px; border-radius: var(--radius); background: var(--danger-soft); color: var(--danger); }
.answer { margin: 0; white-space: pre-line; }
.foot { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.small { min-height: 28px; padding: 0 8px; font-size: 13px; color: var(--ink-2); }
.small.on { color: var(--accent); font-weight: 600; background: var(--accent-soft); opacity: 1; }
.small-text { font-size: 12px; }
.sql { margin: 0; padding: 10px; border-radius: var(--radius); background: var(--surface-2); font-size: 12px; overflow: auto; }
</style>
