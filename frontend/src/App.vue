<template>
  <div class="relative flex flex-col h-screen w-screen gh-app-bg gh-text-primary overflow-hidden select-none">
    <!-- Global Application Header (48px) — solid ink instrument chrome -->
    <header
      class="absolute top-0 left-0 right-0 h-12 gh-ambient-header pl-3 pr-2 flex items-center justify-between gap-4 z-30 shrink-0 gh-chrome-text"
    >
      <div class="flex items-center h-full min-w-0 gap-5">
        <router-link to="/" class="flex items-center gap-2 shrink-0 group" aria-label="GeoHarvest home">
          <svg class="w-5 h-5 gh-chrome-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 3.5 21 19.5H3z" />
            <circle cx="12" cy="14" r="1.6" fill="currentColor" stroke="none" />
          </svg>
          <span class="font-semibold text-[15px] tracking-tight">GeoHarvest</span>
          <span class="hidden lg:inline font-mono text-[11px] gh-chrome-muted">Third Pole</span>
        </router-link>

        <nav class="flex items-center gap-1 h-full overflow-x-auto no-scrollbar" aria-label="Main navigation">
          <router-link
            to="/"
            :class="['gh-ambient-nav-item', $route.name === 'harvest' ? 'gh-ambient-nav-item-active' : '']"
          >
            <span>Map &amp; Harvest</span>
          </router-link>

          <router-link
            to="/processing"
            :class="['gh-ambient-nav-item', $route.name === 'processing' ? 'gh-ambient-nav-item-active' : '']"
          >
            <span>Geoprocessing</span>
          </router-link>

          <router-link
            to="/earthengine"
            :class="['gh-ambient-nav-item', $route.name === 'earthengine' ? 'gh-ambient-nav-item-active' : '']"
          >
            <span>Earth Engine</span>
          </router-link>

          <router-link
            to="/jobs"
            :class="[
              'gh-ambient-nav-item',
              $route.name === 'jobs' || $route.name === 'files' ? 'gh-ambient-nav-item-active' : ''
            ]"
          >
            <span>Downloads</span>
            <span
              v-if="activeJobsCount > 0"
              class="px-1.5 py-0.2 rounded-full text-[11px] font-mono font-semibold bg-[#8CCBE6]/20 text-[#8CCBE6] border border-[#8CCBE6]/40"
            >
              {{ activeJobsCount }}
            </span>
          </router-link>

          <router-link
            to="/catalog"
            :class="[
              'gh-ambient-nav-item',
              $route.name === 'catalog' || $route.name === 'toposheets' || $route.name === 'settings'
                ? 'gh-ambient-nav-item-active'
                : ''
            ]"
          >
            <span>Catalogue</span>
          </router-link>

          <router-link
            to="/ask"
            :class="['gh-ambient-nav-item', ['ask', 'atlas-rasters'].includes(String($route.name)) ? 'gh-ambient-nav-item-active' : '']"
          >
            <span>ATLAS</span>
          </router-link>

          <router-link
            to="/observatory"
            :class="['gh-ambient-nav-item', $route.name === 'observatory' ? 'gh-ambient-nav-item-active' : '']"
          >
            <span>AI Observatory</span>
          </router-link>
        </nav>
      </div>

      <div class="hidden md:flex items-center gap-1 shrink-0">
        <div
          v-if="sysTelemetry?.disk_free_bytes"
          class="hidden xl:flex items-center gap-1.5 px-2.5 mr-1 font-mono text-[11px] gh-chrome-muted"
          title="Available local storage"
        >
          <HardDrive class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          <span>{{ formatBytes(sysTelemetry.disk_free_bytes) }} free</span>
        </div>

        <button
          type="button"
          @click="harvestStore.isWmsModalOpen = true"
          class="gh-chrome-btn"
          title="Connect OGC WMS map server"
        >
          <Layers class="w-4 h-4" aria-hidden="true" />
          <span>WMS</span>
          <span
            v-if="harvestStore.activeWmsLayers.length > 0"
            class="min-w-[18px] h-[18px] px-1 rounded-full font-mono text-[11px] font-semibold flex items-center justify-center gh-chrome-badge"
          >
            {{ harvestStore.activeWmsLayers.length }}
          </span>
        </button>

        <button
          type="button"
          @click="isCredentialsModalOpen = true"
          class="gh-chrome-btn"
          title="Configure AI models and Earth observation connectors"
        >
          <Plug class="w-4 h-4" aria-hidden="true" />
          <span>Connectors</span>
        </button>

        <div class="w-px h-5 mx-1 gh-chrome-rule" aria-hidden="true"></div>

        <button
          type="button"
          @click="harvestStore.setTheme(harvestStore.uiTheme === 'night' ? 'day' : 'night')"
          class="gh-chrome-btn gh-chrome-btn-icon"
          :aria-label="harvestStore.uiTheme === 'night' ? 'Switch panels to day theme' : 'Switch panels to night theme'"
        >
          <Moon v-if="harvestStore.uiTheme === 'night'" class="w-4 h-4" aria-hidden="true" />
          <Sun v-else class="w-4 h-4" aria-hidden="true" />
        </button>
      </div>
    </header>

    <!-- Main Workstation Body: Full-screen under blurred header/footer on Map & Harvest; padded on other routes -->
    <div
      :class="[
        'flex-1 flex overflow-hidden relative gh-workspace-bg',
        $route.name === 'harvest' ? 'h-full w-full' : 'pt-12 pb-7'
      ]"
    >
      <!-- Slim 60px Vertical Tool Rail (Expandable to Labelled Panel; Page-Specific Tools Only) -->
      <aside
        v-if="showToolRail"
        :class="[
          'gh-surface-primary border-r gh-border flex flex-col shrink-0 z-20 transition-all duration-150 overflow-hidden',
          isSideToolbarCollapsed ? 'w-[60px]' : 'w-[228px]'
        ]"
      >
        <!-- Rail Header & Expand/Collapse Toggle -->
        <div class="h-10 px-2.5 border-b gh-divider flex items-center justify-between shrink-0">
          <span
            v-if="!isSideToolbarCollapsed"
            class="text-[12.5px] font-semibold gh-text-secondary truncate px-1"
          >
            {{ currentSidePanelTitle }}
          </span>
          <button
            @click="isSideToolbarCollapsed = !isSideToolbarCollapsed"
            :class="[
              'p-1.5 rounded-[6px] gh-btn-ghost cursor-pointer flex items-center justify-center',
              isSideToolbarCollapsed ? 'mx-auto' : ''
            ]"
            :title="isSideToolbarCollapsed ? 'Expand Tool Rail' : 'Collapse Tool Rail'"
          >
            <PanelLeftOpen v-if="isSideToolbarCollapsed" class="w-4 h-4" />
            <PanelLeftClose v-else class="w-4 h-4" />
          </button>
        </div>

        <!-- Contextual Page-Specific Tools (No Global Navigation Duplication) -->
        <div class="flex-1 overflow-y-auto p-2 space-y-3">
          <!-- CONTEXT 1: MAP & HARVEST TOOLS -->
          <template v-if="$route.name === 'harvest'">
            <!-- Discovery Mode -->
            <div class="pb-2.5 border-b gh-divider space-y-1">
              <div v-if="!isSideToolbarCollapsed" class="px-2 pb-1 gh-label">
                Discovery Mode
              </div>
              <button
                @click="harvestStore.setDiscoveryMode('satellite')"
                :class="railBtnClass(harvestStore.discoveryMode === 'satellite')"
                title="Satellite Missions & STAC Search"
              >
                <Orbit class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Satellite Imagery</span>
              </button>
              <button
                @click="harvestStore.setDiscoveryMode('toposheet')"
                :class="railBtnClass(harvestStore.discoveryMode === 'toposheet')"
                title="Survey of India Topographic Sheets"
              >
                <Grid class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Topo Sheets</span>
              </button>
            </div>

            <!-- AOI & Spatial Drawing Tools -->
            <div class="pb-2.5 border-b gh-divider space-y-1">
              <div v-if="!isSideToolbarCollapsed" class="px-2 pb-1 gh-label">
                Spatial &amp; AOI Tools
              </div>
              <button
                @click="harvestStore.triggerMapCommand('Box')"
                :class="railBtnClass(false)"
                title="Draw Bounding Box on Map"
              >
                <Square class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Draw Box</span>
              </button>
              <button
                @click="harvestStore.triggerMapCommand('Polygon')"
                :class="railBtnClass(false)"
                title="Draw Polygon on Map"
              >
                <Pentagon class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Draw Polygon</span>
              </button>
              <button
                @click="harvestStore.triggerMapCommand('Measure')"
                :class="railBtnClass(false)"
                title="Measure Geodesic Distance"
              >
                <Ruler class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Measure Distance</span>
              </button>
              <button
                @click="harvestStore.triggerMapCommand('LadakhSample')"
                :class="railBtnClass(false)"
                title="Load Ladakh Study Area Preset"
              >
                <Mountain class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Ladakh AOI Preset</span>
              </button>
              <button
                @click="harvestStore.triggerMapCommand('UploadAOI')"
                :class="railBtnClass(false)"
                title="Upload GeoJSON / KML Boundary"
              >
                <FolderUp class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Upload GeoJSON</span>
              </button>
              <button
                v-if="harvestStore.hasAoi"
                @click="harvestStore.triggerMapCommand('FitAOI')"
                :class="railBtnClass(false)"
                title="Fit Map to Active AOI"
              >
                <Maximize2 class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Fit AOI</span>
              </button>
              <button
                v-if="harvestStore.hasAoi"
                @click="harvestStore.triggerMapCommand('ClearAOI')"
                :class="railBtnClass(false, true)"
                title="Clear Active AOI"
              >
                <Trash2 class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Clear AOI</span>
              </button>
            </div>

            <!-- Layer & Map Overlays -->
            <div class="space-y-1">
              <div v-if="!isSideToolbarCollapsed" class="px-2 pb-1 gh-label">
                Map Overlays
              </div>
              <button
                @click="harvestStore.showSatelliteImagery = !harvestStore.showSatelliteImagery"
                :class="railBtnClass(harvestStore.showSatelliteImagery)"
                title="Toggle True-Color Scene Previews"
              >
                <Layers class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Scene Previews</span>
              </button>
              <button
                @click="harvestStore.isWmsModalOpen = true"
                :class="railBtnClass(harvestStore.activeWmsLayers.length > 0)"
                title="Manage OGC WMS Layers"
              >
                <Globe class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">WMS Layers</span>
              </button>
            </div>
          </template>

          <!-- CONTEXT 2: GEOPROCESSING TOOLS -->
          <template v-else-if="$route.name === 'processing'">
            <div class="pb-2.5 border-b gh-divider space-y-1">
              <div v-if="!isSideToolbarCollapsed" class="px-2 pb-1 gh-label">
                Raster
              </div>
              <button
                v-for="tool in extractionProcessingTools"
                :key="tool.id"
                @click="harvestStore.activeProcessingTool = tool.id"
                :class="railBtnClass(harvestStore.activeProcessingTool === tool.id)"
                :title="tool.label"
              >
                <component :is="tool.iconComponent" class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">{{ tool.label }}</span>
              </button>
            </div>

            <div class="space-y-1">
              <div v-if="!isSideToolbarCollapsed" class="px-2 pb-1 gh-label">
                Spectral, Terrain &amp; Vector
              </div>
              <button
                v-for="tool in analysisProcessingTools"
                :key="tool.id"
                @click="harvestStore.activeProcessingTool = tool.id"
                :class="railBtnClass(harvestStore.activeProcessingTool === tool.id)"
                :title="tool.label"
              >
                <component :is="tool.iconComponent" class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">{{ tool.label }}</span>
              </button>
            </div>
          </template>

          <!-- CONTEXT 3: DOWNLOADS & FILES -->
          <template v-else-if="$route.name === 'jobs' || $route.name === 'files'">
            <div class="space-y-1">
              <div v-if="!isSideToolbarCollapsed" class="px-2 pb-1 gh-label">
                Downloads &amp; Storage
              </div>
              <router-link
                to="/jobs"
                :class="railBtnClass($route.name === 'jobs')"
                title="Download Queue & Job History"
              >
                <Download class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Download Queue</span>
              </router-link>
              <router-link
                to="/files"
                :class="railBtnClass($route.name === 'files')"
                title="Local File Browser & Storage"
              >
                <FolderOpen class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">File Browser</span>
              </router-link>
            </div>
          </template>

          <!-- CONTEXT 4: CATALOGUE (SATELLITES, TOPO SHEETS, SYSTEM) -->
          <template
            v-else-if="
              $route.name === 'catalog' ||
              $route.name === 'toposheets' ||
              $route.name === 'settings'
            "
          >
            <div class="space-y-1">
              <div v-if="!isSideToolbarCollapsed" class="px-2 pb-1 gh-label">
                Data Catalogue
              </div>
              <router-link
                to="/catalog"
                :class="railBtnClass($route.name === 'catalog')"
                title="Satellite Missions & Local STAC Catalogue"
              >
                <Orbit class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">
                  Satellites &amp; STAC
                </span>
              </router-link>
              <router-link
                to="/toposheets"
                :class="railBtnClass($route.name === 'toposheets')"
                title="Survey of India Topographic Sheets"
              >
                <Grid class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">Survey of India Topo</span>
              </router-link>
              <router-link
                to="/settings"
                :class="railBtnClass($route.name === 'settings')"
                title="System Diagnostics & Storage"
              >
                <Settings class="w-4 h-4 shrink-0" />
                <span v-if="!isSideToolbarCollapsed" class="truncate">System Diagnostics</span>
              </router-link>
            </div>
          </template>
        </div>
      </aside>

      <!-- Main View Content -->
      <main class="flex-1 overflow-hidden relative">
        <router-view v-slot="{ Component }">
          <keep-alive include="AskView">
            <component :is="Component" />
          </keep-alive>
        </router-view>
      </main>
    </div>

    <!-- Global Bottom Ambient Footer Bar — Transparent Frosted Blur + Center-of-Map Ambient Color -->
    <footer
      class="absolute bottom-0 left-0 right-0 h-7 gh-ambient-footer pl-3 pr-2 flex items-center justify-between gap-4 z-30 shrink-0 font-mono text-[11px] gh-chrome-muted"
    >
      <div class="flex items-center gap-3 min-w-0">
        <span class="gh-chrome-text truncate">{{ harvestStore.activeBasemapLabel }}</span>
        <span
          v-if="harvestStore.hasAoi && harvestStore.aoiAnalysis"
          class="hidden md:inline-flex items-center gap-1.5 gh-chrome-marker"
        >
          <svg class="w-2.5 h-2.5" viewBox="0 0 10 10" aria-hidden="true"><path d="M5 1 9.5 9h-9z" fill="currentColor" /></svg>
          <span>{{ harvestStore.aoiName }} &middot; {{ Math.round(harvestStore.aoiAnalysis.area_km2).toLocaleString() }} km&sup2;</span>
        </span>
      </div>

      <div class="flex items-center gap-3 shrink-0">
        <div
          v-if="harvestStore.mapCursorCoords.lat !== null && harvestStore.mapCursorCoords.lon !== null"
          class="hidden sm:flex items-center gap-3 tabular-nums"
        >
          <span>{{ formatLatLon(harvestStore.mapCursorCoords.lat, harvestStore.mapCursorCoords.lon) }}</span>
          <span>z {{ harvestStore.mapCursorCoords.zoom.toFixed(1) }}</span>
        </div>
        <span v-else class="hidden sm:inline">WGS 84 &middot; EPSG:4326</span>

        <button
          type="button"
          @click="harvestStore.is3dHorizonEnabled = !harvestStore.is3dHorizonEnabled"
          :aria-pressed="harvestStore.is3dHorizonEnabled"
          :class="[
            'px-1.5 h-5 rounded-[4px] border transition-colors cursor-pointer',
            harvestStore.is3dHorizonEnabled ? 'gh-chrome-toggle-on' : 'gh-chrome-toggle-off'
          ]"
          title="Toggle 3D planetary horizon"
        >
          3D
        </button>
      </div>
    </footer>

    <!-- Modals -->
    <CredentialsModal v-model="isCredentialsModalOpen" />
    <WmsModal v-model="harvestStore.isWmsModalOpen" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import {
  Globe,
  Map as MapIcon,
  SlidersHorizontal,
  Terminal,
  Download,
  Compass,
  MessageSquare,
  Layers,
  Plug,
  Sun,
  Moon,
  HardDrive,
  PanelLeftClose,
  PanelLeftOpen,
  Orbit,
  Square,
  Pentagon,
  Ruler,
  Mountain,
  FolderUp,
  Maximize2,
  Trash2,
  Grid,
  Scissors,
  RefreshCw,
  Sprout,
  BarChart3,
  FolderOpen,
  Settings,
} from 'lucide-vue-next'
import { useJobStore } from './stores/jobStore'
import { useHarvestStore } from './stores/harvestStore'
import { api } from './services/api'
import CredentialsModal from './components/CredentialsModal.vue'
import WmsModal from './components/WmsModal.vue'
import type { SystemStatus } from './types'

const route = useRoute()
const jobStore = useJobStore()
const harvestStore = useHarvestStore()
const isCredentialsModalOpen = ref(false)
const activeJobsCount = computed(() =>
  jobStore.jobs.filter((j) => ['RUNNING', 'QUEUED', 'DOWNLOADING'].includes(j.status)).length
)
// Slim 60px vertical rail by default
const isSideToolbarCollapsed = ref(true)
const sysTelemetry = ref<SystemStatus | null>(null)
let pollTimer: any = null

// Only show the contextual tool rail on pages that use the secondary rail;
// Map & Harvest uses full-bleed Google Earth floating tools; Ask and Earth Engine have dedicated full-width layouts.
const showToolRail = computed(() => {
  return (
    route.name !== 'harvest' &&
    route.name !== 'ask' &&
    route.name !== 'earthengine' &&
    route.name !== 'observatory'
  )
})

function formatLatLon(lat: number, lon: number): string {
  const ns = lat >= 0 ? 'N' : 'S'
  const ew = lon >= 0 ? 'E' : 'W'
  return `${Math.abs(lat).toFixed(3)}° ${ns}, ${Math.abs(lon).toFixed(3)}° ${ew}`
}

const currentSidePanelTitle = computed(() => {
  switch (route.name) {
    case 'harvest':
      return 'Spatial Tools'
    case 'processing':
      return 'Processing Tools'
    case 'jobs':
    case 'files':
      return 'Downloads & Files'
    case 'catalog':
    case 'toposheets':
    case 'settings':
      return 'Catalogue'
    default:
      return 'Tools'
  }
})

const extractionProcessingTools = [
  { id: 'clip' as const, iconComponent: Scissors, label: 'Clip Raster' },
  { id: 'mosaic' as const, iconComponent: Grid, label: 'Mosaic Rasters' },
  { id: 'stack' as const, iconComponent: Layers, label: 'Band Stack' },
  { id: 'reproject' as const, iconComponent: RefreshCw, label: 'Reproject / Resample' },
]

const analysisProcessingTools = [
  { id: 'index' as const, iconComponent: Sprout, label: 'Spectral Indices' },
  { id: 'terrain' as const, iconComponent: Mountain, label: 'Terrain (DEM)' },
  { id: 'stats' as const, iconComponent: BarChart3, label: 'Vector & Zonal' },
]

function railBtnClass(isActive: boolean, isDanger = false) {
  const layout = isSideToolbarCollapsed.value
    ? 'justify-center px-2 py-2'
    : 'space-x-2.5 px-2.5 py-2'
  if (isDanger) {
    return `w-full rounded-[6px] text-[13px] font-medium transition-colors cursor-pointer flex items-center gh-error hover:gh-error-soft-bg ${layout}`
  }
  if (isActive) {
    return `w-full rounded-[6px] text-[13px] font-semibold transition-colors cursor-pointer flex items-center gh-active border-l-2 gh-focus-border ${layout}`
  }
  return `w-full rounded-[6px] text-[13px] font-medium transition-colors cursor-pointer flex items-center gh-text-secondary hover:gh-surface-secondary hover:gh-text-primary ${layout}`
}

onMounted(async () => {
  harvestStore.initTheme()
  harvestStore.initSatellites()
  jobStore.initWebSocket()
  await fetchTelemetry()
  pollTimer = setInterval(fetchTelemetry, 15000)
})

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
})

async function fetchTelemetry() {
  try {
    sysTelemetry.value = await api.getSystemStatus()
  } catch (e) {
    // Graceful fallback
  }
}

function formatBytes(bytes?: number) {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let b = bytes
  let i = 0
  while (b >= 1024 && i < units.length - 1) {
    b /= 1024
    i++
  }
  return `${b.toFixed(1)} ${units[i]}`
}
</script>

<style scoped>
.gh-chrome-text { color: var(--chrome-text); }
.gh-chrome-muted { color: var(--chrome-muted); }
.gh-chrome-accent { color: var(--chrome-accent); }
.gh-chrome-marker { color: var(--marker); }
.gh-chrome-rule { background-color: var(--chrome-line); }
.gh-chrome-badge {
  background-color: var(--chrome-accent);
  color: var(--chrome-bg);
}

.gh-ambient-nav-item {
  position: relative;
  height: 100%;
  padding: 0 10px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  font-weight: 500;
  color: var(--chrome-muted);
  white-space: nowrap;
  transition: color 140ms ease;
}

.gh-ambient-nav-item:hover {
  color: var(--chrome-text);
}

/* Signature: survey trig-point marker under the active section */
.gh-ambient-nav-item-active {
  color: var(--chrome-text);
}
.gh-ambient-nav-item-active::after {
  content: '';
  position: absolute;
  left: 50%;
  bottom: 0;
  width: 10px;
  height: 6px;
  transform: translateX(-50%);
  background-color: var(--marker);
  clip-path: polygon(50% 0, 100% 100%, 0 100%);
}

.gh-chrome-btn {
  height: 30px;
  padding: 0 10px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border-radius: 6px;
  font-size: 13px;
  font-weight: 500;
  color: var(--chrome-muted);
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}
.gh-chrome-btn:hover {
  background-color: rgba(255, 255, 255, 0.07);
  color: var(--chrome-text);
}
.gh-chrome-btn-icon {
  width: 30px;
  padding: 0;
  justify-content: center;
}

.gh-chrome-toggle-on {
  color: var(--chrome-bg);
  background-color: var(--chrome-accent);
  border-color: var(--chrome-accent);
}
.gh-chrome-toggle-off {
  color: var(--chrome-muted);
  border-color: var(--chrome-line);
}
.gh-chrome-toggle-off:hover {
  color: var(--chrome-text);
}
</style>
