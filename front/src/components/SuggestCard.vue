<script setup lang="ts">
import type { SuggestChoice, SuggestPayload } from '@/types'

defineProps<{ payload: SuggestPayload; busy: boolean }>()
const emit = defineEmits<{ choose: [choice: SuggestChoice] }>()
</script>

<template>
  <div class="card suggest">
    <p class="title">이런 질문을 찾으시나요?</p>
    <p v-if="payload.reason" class="muted reason">{{ payload.reason }}</p>
    <div class="options">
      <template v-for="(o, i) in payload.options" :key="i">
        <button v-if="o.kind !== 'proceed'" type="button" class="btn option" :disabled="busy"
          @click="emit('choose', { kind: o.kind, vetted_id: o.vetted_id, question: o.question })">
          <span class="chip" v-if="o.kind === 'vetted'">검증됨</span>{{ o.question }}
        </button>
      </template>
      <button type="button" class="btn btn-quiet" :disabled="busy" @click="emit('choose', { kind: 'proceed' })">
        제 질문 그대로 진행</button>
    </div>
  </div>
</template>

<style scoped>
.title { margin: 0 0 4px; font-weight: 600; }
.reason { margin: 0 0 10px; font-size: 13px; }
.options { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; }
.option { justify-content: flex-start; text-align: left; height: auto; padding: 8px 12px; }
</style>
