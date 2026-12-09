<script setup lang="ts">
import type { QueryResult } from '@/types'

defineProps<{ result: QueryResult }>()

function cell(value: unknown): string {
  if (value === null || value === undefined) return '—'
  return String(value)
}
</script>

<template>
  <div class="wrap">
    <div class="meta muted">{{ result.row_count }}행 · {{ result.duration_ms }}ms<span v-if="result.truncated"> · 상한까지만 표시</span></div>
    <div v-if="result.rows.length" class="scroll">
      <table>
        <thead>
          <tr><th v-for="c in result.columns" :key="c">{{ c }}</th></tr>
        </thead>
        <tbody>
          <tr v-for="(row, i) in result.rows.slice(0, 200)" :key="i">
            <td v-for="(v, j) in row" :key="j" :class="{ num: typeof v === 'number' }">{{ cell(v) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="muted">조회된 행이 없습니다.</p>
  </div>
</template>

<style scoped>
.meta { font-size: 12px; margin-bottom: 6px; }
.scroll { overflow: auto; max-height: 360px; border: 1px solid var(--rule); border-radius: var(--radius); }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { padding: 6px 10px; border-bottom: 1px solid var(--rule); text-align: left; white-space: nowrap; }
th { position: sticky; top: 0; background: var(--surface-2); font-weight: 600; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
</style>
