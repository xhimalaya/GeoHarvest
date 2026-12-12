<template>
  <section v-if="tables.length || sources.length" aria-label="Published result details">
    <table v-for="(rows, index) in tables" :key="index" class="w-full text-left text-xs">
      <caption class="text-left font-semibold">Basin surface-height statistics</caption>
      <thead><tr><th>Valid cells</th><th>Minimum</th><th>Mean</th><th>Maximum</th></tr></thead>
      <tbody><tr v-for="(row, n) in rows" :key="n"><td>{{ row.count }}</td>
        <td v-for="field in fields" :key="field">{{ row[field]?.toFixed(2) ?? '—' }} {{ row.unit }}</td>
      </tr></tbody>
    </table>
    <details v-if="sources.length" class="text-xs mt-2">
      <summary>Source observations ({{ sources.length }})</summary>
      <ul><li v-for="source in sources" :key="source" class="break-all">{{ source }}</li></ul>
    </details>
  </section>
</template>
<script setup lang="ts">
interface Row { count: number; min: number | null; mean: number | null; max: number | null; unit: string }
defineProps<{ tables: Row[][]; sources: string[] }>()
const fields = ['min', 'mean', 'max'] as const
</script>
