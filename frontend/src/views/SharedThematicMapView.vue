<template>
  <div class="w-full h-full flex flex-col gh-workspace-bg gh-text-primary overflow-hidden">
    <div class="px-4 py-2 border-b gh-divider gh-surface-primary flex items-center justify-between gap-3 shrink-0 text-[12.5px]">
      <div class="flex items-center gap-2 min-w-0">
        <span class="font-semibold gh-text-primary truncate">GeoHarvest Shared Thematic Map</span>
        <span class="px-2 py-0.5 rounded-[5px] text-[11px] font-mono gh-surface-secondary border gh-border gh-text-secondary">
          Read-only live view
        </span>
      </div>
      <router-link to="/ask" class="px-2.5 py-1 rounded-[6px] gh-btn-secondary text-[12px] font-medium shrink-0">
        Open GeoHarvest AI
      </router-link>
    </div>
    <main class="flex-1 min-h-0">
      <NdsiMap :map-id="shareId" :shared="true" />
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import NdsiMap from '../components/NdsiMap.vue'

const route = useRoute()
const shareId = computed(() => String(route.params.shareId || ''))
</script>
