<template>
  <section class="intel-panel gh-surface-primary gh-text-primary" aria-label="GNN Intelligence OGC WMS workspace">
    <header class="panel-head">
      <div class="flex items-center gap-2 min-w-0">
        <Network class="w-4 h-4 gh-turquoise shrink-0" aria-hidden="true" />
        <h2 class="truncate">
          {{ session ? session.target_parameter_name : 'GNN Intelligence WMS' }}
        </h2>
        <span
          v-if="session"
          class="px-1.5 py-0.5 rounded-[5px] text-[10.5px] font-mono gh-selected-bg gh-turquoise shrink-0 hidden sm:inline"
        >
          {{ session.decision_engine }}
        </span>
      </div>

      <div class="flex items-center gap-1.5 shrink-0">
        <button
          v-if="session"
          type="button"
          class="tool gh-btn-secondary"
          @click="toggleWmsLinks"
          :aria-expanded="showWmsDrawer ? 'true' : 'false'"
        >
          <Link2 aria-hidden="true" />
          <span>{{ copiedUrl ? 'Copied' : 'WMS URL' }}</span>
        </button>
        <a
          v-if="session"
          :href="exportTiffHref"
          class="tool gh-btn-secondary font-mono"
        >
          GeoTIFF
        </a>
        <button
          type="button"
          class="tool gh-btn-ghost"
          aria-label="Close GNN Intelligence WMS panel"
          @click="$emit('close')"
        >
          <X aria-hidden="true" />
        </button>
      </div>
    </header>

    <!-- OGC WMS Endpoint & Studio Deep-Link Banner -->
    <div
      v-if="showWmsDrawer && session"
      class="px-3 py-2 border-b gh-divider gh-surface-secondary space-y-1.5 text-[11.5px]"
    >
      <div class="flex items-center gap-2">
        <label :for="`wms-getmap-${uid}`" class="gh-text-secondary shrink-0 font-medium">GetMap:</label>
        <input
          :id="`wms-getmap-${uid}`"
          class="gh-input flex-1 min-w-0 px-2 py-1 text-[11px] font-mono select-text"
          readonly
          :value="fullSampleGetMapUrl"
          @focus="($event.target as HTMLInputElement).select()"
        />
        <button
          type="button"
          class="px-2 py-1 rounded-[5px] gh-btn-secondary text-[11px] font-medium cursor-pointer shrink-0"
          @click="copyWmsGetMap"
        >
          {{ copiedUrl ? 'Copied!' : 'Copy' }}
        </button>
        <router-link
          :to="wmsStudioLink"
          class="px-2 py-1 rounded-[5px] gh-btn-primary text-[11px] font-medium shrink-0"
        >
          WMS Studio
        </router-link>
      </div>
      <p class="text-[10.5px] font-mono gh-text-muted truncate">
        OGC Service: {{ fullServiceUrl }} · Layer: {{ activeLayerName }} · TIME={{ session.target_date }}
      </p>
    </div>

    <!-- Interactive OpenLayers OGC TileWMS Map -->
    <div class="map-frame">
      <div
        ref="mapTarget"
        class="absolute inset-0"
        aria-label="Interactive GNN parameter-effect OGC WMS map. Click any location to inspect physical node values."
        tabindex="0"
      ></div>

      <!-- Basemap Switcher -->
      <div class="basemap-switch gh-surface-elevated" role="group" aria-label="Basemap style">
        <button
          type="button"
          :aria-pressed="basemap === 'satellite'"
          :class="['bm-btn', basemap === 'satellite' ? 'bm-btn-active' : '']"
          @click="setBasemap('satellite')"
        >
          Satellite
        </button>
        <button
          type="button"
          :aria-pressed="basemap === 'osm'"
          :class="['bm-btn', basemap === 'osm' ? 'bm-btn-active' : '']"
          @click="setBasemap('osm')"
        >
          Streets
        </button>
      </div>

      <!-- Drawing Hint -->
      <div v-if="drawingMode" class="draw-tip gh-surface-elevated" role="status">
        <span>
          {{ drawingMode === 'Polygon' ? 'Click polygon vertices · double-click to finish.' : 'Click opposite corners to draw rectangle.' }}
        </span>
        <button type="button" class="underline font-medium ml-2 cursor-pointer" @click="stopDrawing">Cancel</button>
      </div>

      <!-- Fit AOI Button -->
      <button
        v-if="session?.bbox"
        type="button"
        class="fit gh-surface-elevated cursor-pointer"
        aria-label="Fit map to study area"
        @click="fitToSessionBounds"
      >
        <Scan aria-hidden="true" />
      </button>

      <!-- Click-to-Inspect GetFeatureInfo Overlay Card -->
      <div
        v-if="inspectedPoint"
        class="inspect-card gh-surface-elevated"
        role="status"
      >
        <div class="flex items-center justify-between gap-2">
          <strong class="text-[11.5px] truncate">
            {{ inspectedPoint.target_parameter_name }}:
            <span class="gh-turquoise font-mono">{{ inspectedPoint.predicted_value }} {{ inspectedPoint.target_unit }}</span>
          </strong>
          <button
            type="button"
            class="p-0.5 rounded gh-btn-ghost cursor-pointer"
            aria-label="Dismiss point inspection"
            @click="inspectedPoint = null"
          >
            <X class="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </div>
        <div class="text-[10px] font-mono gh-text-muted">
          {{ inspectedPoint.lat }}°N, {{ inspectedPoint.lon }}°E · {{ inspectedPoint.target_date }}
        </div>
        <div class="mt-1.5 max-h-28 overflow-y-auto space-y-0.5 pr-1">
          <div
            v-for="p in inspectedPoint.parameters.filter((item) => !item.is_target)"
            :key="p.parameter_id"
            class="flex items-center justify-between gap-2 text-[10.5px] font-mono"
          >
            <span class="truncate gh-text-secondary">
              {{ p.name }}
              <span v-if="p.wms_fused" class="gh-turquoise">[WMS]</span>
            </span>
            <span class="shrink-0 gh-text-primary">{{ p.value }} {{ p.unit }} ({{ p.attribution_pct }}%)</span>
          </div>
        </div>
      </div>

      <!-- Floating Scientific Legend -->
      <div v-if="activeLegend" class="legend-box gh-surface-elevated">
        <div class="flex justify-between items-center gap-2">
          <strong class="truncate text-[11.5px]">{{ activeLegend.title }}</strong>
          <button
            type="button"
            class="gh-btn-ghost p-1 rounded cursor-pointer shrink-0"
            aria-label="Edit active WMS layer legend"
            @click="openLegendEditor"
          >
            <Pencil class="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </div>
        <div
          class="ramp gh-legend-bar"
          :style="{ background: 'linear-gradient(90deg,' + activeLegend.colors.join(',') + ')' }"
        ></div>
        <div class="flex justify-between font-mono text-[10.5px] gh-text-secondary">
          <span>{{ activeLegend.low }}</span>
          <span>{{ ((activeLegend.low + activeLegend.high) / 2).toFixed(1) }}</span>
          <span>{{ activeLegend.high }}</span>
        </div>
      </div>
    </div>

    <!-- Bottom Controls, Layer Selector & Neural RAG Causal Node Inspector -->
    <div class="controls">
      <p v-if="errorMsg" role="alert" class="gh-error text-[12px]">
        {{ errorMsg }}
      </p>

      <template v-if="session">
        <!-- Status & Diagnostics Summary Row -->
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2 min-w-0">
            <span
              class="w-2 h-2 rounded-full shrink-0"
              :style="{ backgroundColor: busy ? 'var(--warning)' : 'var(--success)' }"
              aria-hidden="true"
            ></span>
            <strong role="status" class="text-[12.5px] truncate">
              {{ busy ? 'Updating GNN & OGC WMS tiles…' : `${session.region_label} · ${session.target_date}` }}
            </strong>
          </div>
          <div class="flex items-center gap-2 text-[11px] font-mono gh-text-muted shrink-0">
            <span>GNN: {{ session.gnn_engine }}</span>
            <span v-if="session.diagnostics?.mean !== undefined">
              · Mean {{ session.diagnostics.mean }} {{ session.target_unit }} (Max {{ session.diagnostics.max }})
            </span>
          </div>
        </div>

        <!-- Active WMS Layer & Opacity Row -->
        <div class="grid grid-cols-1 sm:grid-cols-12 gap-2 items-end">
          <div class="sm:col-span-8">
            <label :for="`wms-layer-select-${uid}`" class="ctrl-label">
              Active OGC WMS Layer (Composite GNN or Individual Node Effect)
            </label>
            <select
              :id="`wms-layer-select-${uid}`"
              v-model="selectedParamLayer"
              class="ctrl-input w-full font-mono"
            >
              <option value="default">
                [GNN Composite] {{ session.target_parameter_name }} ({{ session.wms.primary_layer }})
              </option>
              <option
                v-for="node in driverNodes"
                :key="node.parameter_id"
                :value="node.parameter_id"
              >
                [Node {{ node.attribution_pct }}%] {{ node.name }} ({{ node.wms_effect_layer }})
              </option>
            </select>
          </div>
          <div class="sm:col-span-4">
            <label :for="`wms-opacity-${uid}`" class="ctrl-label flex justify-between">
              <span>WMS Opacity</span>
              <span class="font-mono">{{ layerOpacity }}%</span>
            </label>
            <input
              :id="`wms-opacity-${uid}`"
              v-model.number="layerOpacity"
              type="range"
              min="15"
              max="100"
              class="brand-range w-full"
            />
          </div>
        </div>

        <!-- Date, AOI & Ollama Re-Evaluation Controls -->
        <div class="flex flex-wrap items-end gap-2 pt-1 border-t gh-divider">
          <div>
            <label :for="`intel-date-${uid}`" class="ctrl-label">Target Date (WMS TIME)</label>
            <input
              :id="`intel-date-${uid}`"
              v-model="dateInput"
              type="date"
              :disabled="busy"
              class="ctrl-input font-mono"
              @change="applyDateAndAoi(false)"
            />
          </div>

          <div class="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              class="tool gh-btn-secondary"
              :disabled="busy"
              :aria-pressed="drawingMode === 'Polygon'"
              @click="startDrawing('Polygon')"
            >
              <Pentagon aria-hidden="true" />
              <span>Polygon</span>
            </button>
            <button
              type="button"
              class="tool gh-btn-secondary"
              :disabled="busy"
              :aria-pressed="drawingMode === 'Rectangle'"
              @click="startDrawing('Rectangle')"
            >
              <Square aria-hidden="true" />
              <span>Box</span>
            </button>
            <button
              type="button"
              class="tool gh-btn-secondary"
              :disabled="busy"
              @click="loadLadakhAoi"
            >
              <span>Ladakh AOI</span>
            </button>
          </div>

          <label :for="`intel-clip-${uid}`" class="inline-flex items-center gap-1.5 text-[11.5px] gh-text-secondary pb-1 cursor-pointer">
            <input
              :id="`intel-clip-${uid}`"
              v-model="clipToAoi"
              type="checkbox"
              :disabled="busy"
              class="brand-checkbox"
              @change="applyDateAndAoi(false)"
            />
            <span>Clip to AOI</span>
          </label>

          <button
            type="button"
            class="tool gh-btn-primary ml-auto"
            :disabled="busy"
            @click="applyDateAndAoi(true)"
          >
            <RefreshCw :class="['w-3.5 h-3.5', busy ? 'animate-spin' : '']" aria-hidden="true" />
            <span>Re-decide (Ollama + GNN)</span>
          </button>
        </div>

        <!-- Inline Legend Editor -->
        <form
          v-if="editingLegend"
          class="p-2.5 rounded-[8px] gh-surface-secondary border gh-border space-y-2"
          @submit.prevent="saveLegend"
        >
          <div class="flex items-center justify-between">
            <strong class="text-[12px]">Edit WMS Legend ({{ selectedParamLayer === 'default' ? 'Composite GNN' : selectedParamLayer }})</strong>
            <button
              type="button"
              class="p-0.5 rounded gh-btn-ghost cursor-pointer"
              aria-label="Close legend editor"
              @click="editingLegend = false"
            >
              <X class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <div class="sm:col-span-1">
              <label :for="`leg-title-${uid}`" class="ctrl-label">Title</label>
              <input :id="`leg-title-${uid}`" v-model.trim="legendForm.title" required maxlength="85" class="ctrl-input w-full" />
            </div>
            <div>
              <label :for="`leg-low-${uid}`" class="ctrl-label">Min value</label>
              <input :id="`leg-low-${uid}`" v-model.number="legendForm.low" type="number" step="0.5" required class="ctrl-input w-full font-mono" />
            </div>
            <div>
              <label :for="`leg-high-${uid}`" class="ctrl-label">Max value</label>
              <input :id="`leg-high-${uid}`" v-model.number="legendForm.high" type="number" step="0.5" required class="ctrl-input w-full font-mono" />
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-1.5">
            <button
              v-for="pal in PRESET_PALETTES"
              :key="pal.name"
              type="button"
              class="px-2 py-1 rounded-[5px] gh-surface-primary border gh-border text-[11px] flex items-center gap-1.5 cursor-pointer"
              @click="legendForm.colors = [...pal.colors]"
            >
              <span
                class="w-6 h-2.5 rounded-[2px]"
                :style="{ background: 'linear-gradient(90deg,' + pal.colors.join(',') + ')' }"
                aria-hidden="true"
              ></span>
              <span>{{ pal.name }}</span>
            </button>
            <button
              type="submit"
              class="tool gh-btn-primary ml-auto"
              :disabled="busy || legendForm.low >= legendForm.high"
            >
              Save Legend
            </button>
          </div>
        </form>

        <!-- Accessible Native <details> Accordion for Neural RAG Nodes & GNN Weights -->
        <div class="intel-accordion space-y-1.5 pt-1 border-t gh-divider" aria-label="Neural RAG causal graph and GNN details">
          <details open>
            <summary>
              <span class="font-semibold text-[12px]">
                Neural RAG Parameter Nodes &amp; GNN Effect Weights ({{ driverNodes.length }} active drivers)
              </span>
            </summary>
            <div class="pt-2 space-y-2">
              <p class="text-[11px] gh-text-secondary leading-relaxed">
                {{ session.reasoning }}
              </p>

              <div class="space-y-1.5">
                <div
                  v-for="node in driverNodes"
                  :key="node.parameter_id"
                  class="p-2 rounded-[7px] gh-surface-secondary border gh-border space-y-1"
                >
                  <div class="flex flex-wrap items-center justify-between gap-1.5">
                    <div class="flex items-center gap-1.5 min-w-0">
                      <span class="font-semibold text-[11.5px] truncate">{{ node.name }}</span>
                      <span class="text-[10px] font-mono gh-text-muted">{{ node.parameter_id }}</span>
                      <span
                        v-if="node.has_wms_source"
                        class="px-1.5 py-0.2 rounded text-[9.5px] font-mono gh-selected-bg gh-turquoise"
                      >
                        WMS + NWP
                      </span>
                    </div>
                    <div class="flex items-center gap-2 shrink-0">
                      <span class="text-[11px] font-mono gh-turquoise font-semibold">
                        {{ node.attribution_pct.toFixed(1) }}% effect
                      </span>
                      <button
                        type="button"
                        class="px-1.5 py-0.5 rounded text-[10px] gh-btn-secondary cursor-pointer"
                        :aria-label="`Preview WMS layer for ${node.name}`"
                        @click="selectedParamLayer = selectedParamLayer === node.parameter_id ? 'default' : node.parameter_id"
                      >
                        {{ selectedParamLayer === node.parameter_id ? 'Show GNN' : 'View WMS' }}
                      </button>
                    </div>
                  </div>

                  <p class="text-[10.5px] gh-text-muted leading-snug">
                    {{ node.effect_role }}
                    <span v-if="node.wms_layer" class="font-mono"> · Tile: {{ node.wms_layer }}</span>
                  </p>

                  <div class="flex items-center gap-2">
                    <label
                      :for="`weight-${uid}-${node.parameter_id}`"
                      class="text-[10.5px] font-mono gh-text-secondary shrink-0 w-24"
                    >
                      Weight: {{ (editableWeights[node.parameter_id] ?? node.weight).toFixed(2) }}
                    </label>
                    <input
                      :id="`weight-${uid}-${node.parameter_id}`"
                      v-model.number="editableWeights[node.parameter_id]"
                      type="range"
                      min="0"
                      max="2"
                      step="0.05"
                      class="brand-range flex-1"
                      :aria-label="`Adjust GNN weight for ${node.name}`"
                      @input="weightsDirty = true"
                    />
                  </div>
                </div>
              </div>

              <div v-if="weightsDirty" class="flex justify-end pt-1">
                <button
                  type="button"
                  class="tool gh-btn-primary"
                  :disabled="busy"
                  @click="applyNodeWeights"
                >
                  Apply Node Weights to WMS
                </button>
              </div>
            </div>
          </details>

          <details>
            <summary>
              <span class="font-semibold text-[12px]">
                Causal Graph Edges ({{ session.causal_edges.length }}) &amp; Governing Physics Equations ({{ session.governing_equations.length }})
              </span>
            </summary>
            <div class="pt-2 space-y-1.5 text-[11px]">
              <div
                v-for="eq in session.governing_equations"
                :key="eq.equation_id"
                class="p-2 rounded-[6px] gh-surface-secondary border gh-border"
              >
                <div class="font-semibold gh-text-primary">{{ eq.equation_id }} · {{ eq.name }}</div>
                <div class="font-mono text-[10.5px] gh-turquoise mt-0.5">{{ eq.symbolic_expression }}</div>
                <div class="gh-text-muted text-[10.5px] mt-0.5">{{ eq.physical_interpretation }}</div>
              </div>
            </div>
          </details>
        </div>
      </template>

      <p v-else-if="!errorMsg" role="status" class="text-[12px] gh-text-muted">
        Initializing Neural RAG &amp; PyTorch GNN WMS workspace…
      </p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { Link2, Network, Pencil, Pentagon, RefreshCw, Scan, Square, X } from 'lucide-vue-next'
import Map from 'ol/Map'
import View from 'ol/View'
import GeoJSON from 'ol/format/GeoJSON'
import Draw, { createBox } from 'ol/interaction/Draw'
import TileLayer from 'ol/layer/Tile'
import VectorLayer from 'ol/layer/Vector'
import { fromLonLat, toLonLat, transformExtent } from 'ol/proj'
import OSM from 'ol/source/OSM'
import TileWMS from 'ol/source/TileWMS'
import VectorSource from 'ol/source/Vector'
import XYZ from 'ol/source/XYZ'
import { Fill, Stroke, Style } from 'ol/style'
import 'ol/ol.css'

interface LegendSpec {
  title: string
  low: number
  high: number
  colors: string[]
}

interface SelectedNode {
  parameter_id: string
  name: string
  symbol: string
  family: string
  unit: string
  is_target: boolean
  weight: number
  attribution_pct: number
  effect_role: string
  has_wms_source: boolean
  wms_layer: string | null
  climate_variable: string | null
  wms_effect_layer: string
}

interface IntelligenceSessionState {
  session_id: string
  share_id: string
  prompt: string
  target_parameter_id: string
  target_parameter_name: string
  target_unit: string
  target_date: string
  region_label: string
  bbox: number[]
  geometry: object | null
  clip_to_aoi: boolean
  decision_engine: string
  ollama_model: string | null
  vector_backend: string
  gnn_engine: string
  reasoning: string
  selected_nodes: SelectedNode[]
  causal_edges: Array<Record<string, any>>
  governing_equations: Array<Record<string, any>>
  node_weights: Record<string, number>
  attributions: Record<string, number>
  diagnostics: Record<string, any>
  legends: Record<string, LegendSpec>
  wms: {
    service_url: string
    session_wms_url: string
    primary_layer: string
    capabilities_url: string
    sample_getmap_url: string
    export_geotiff_url: string
  }
}

interface PointInspection {
  lon: number
  lat: number
  target_date: string
  target_parameter_name: string
  target_unit: string
  predicted_value: number
  parameters: Array<{
    parameter_id: string
    name: string
    unit: string
    is_target: boolean
    value: number | null
    attribution_pct: number
    wms_fused: boolean
  }>
}

const PRESET_PALETTES = [
  { name: 'Cryosphere Snow', colors: ['#1e293b', '#0f766e', '#0284c7', '#38bdf8', '#bae6fd', '#ffffff'] },
  { name: 'Thermal LST', colors: ['#172554', '#2563eb', '#8CCBE6', '#facc15', '#ea580c', '#991b1b'] },
  { name: 'Flood Hazard', colors: ['#0f172a', '#1e3a8a', '#0891b2', '#eab308', '#f97316', '#b91c1c'] },
  { name: 'Viridis', colors: ['#440154', '#3b528b', '#21918c', '#5ec962', '#fde725'] },
]

const props = defineProps<{ sessionId: string }>()
defineEmits<{ close: [] }>()

const uid = Math.random().toString(36).slice(2, 8)
const session = ref<IntelligenceSessionState | null>(null)
const busy = ref(false)
const errorMsg = ref('')
const showWmsDrawer = ref(false)
const copiedUrl = ref(false)
const basemap = ref<'satellite' | 'osm'>('satellite')
const selectedParamLayer = ref('default')
const layerOpacity = ref(86)
const dateInput = ref('')
const clipToAoi = ref(false)
const drawingMode = ref('')
const editingLegend = ref(false)
const legendForm = ref<LegendSpec>({ title: '', low: 0, high: 25, colors: ['#1e293b', '#0284c7', '#ffffff'] })
const editableWeights = reactive<Record<string, number>>({})
const weightsDirty = ref(false)
const inspectedPoint = ref<PointInspection | null>(null)
const tileRevision = ref(1)
const mapTarget = ref<HTMLElement>()

const driverNodes = computed(() =>
  [...(session.value?.selected_nodes || [])]
    .filter((n) => !n.is_target)
    .sort((a, b) => (b.attribution_pct || 0) - (a.attribution_pct || 0))
)

const activeLayerName = computed(() => {
  if (!session.value) return 'gnn:snowfall_forecast'
  if (selectedParamLayer.value === 'default') return session.value.wms.primary_layer
  return `gnn:${session.value.session_id}:${selectedParamLayer.value}`
})

const activeLegend = computed<LegendSpec | null>(() => {
  if (!session.value) return null
  return session.value.legends[selectedParamLayer.value] || session.value.legends.default || null
})

const fullServiceUrl = computed(() => `${window.location.origin}/api/wms/intelligence/ows`)
const fullSampleGetMapUrl = computed(() => {
  if (!session.value) return ''
  const bbox = session.value.bbox.map((v) => v.toFixed(5)).join(',')
  const q = new URLSearchParams({
    SERVICE: 'WMS',
    VERSION: '1.1.1',
    REQUEST: 'GetMap',
    LAYERS: activeLayerName.value,
    SRS: 'EPSG:4326',
    BBOX: bbox,
    WIDTH: '512',
    HEIGHT: '512',
    FORMAT: 'image/png',
    TRANSPARENT: 'TRUE',
    TIME: session.value.target_date,
  })
  return `${fullServiceUrl.value}?${q.toString()}`
})

const wmsStudioLink = computed(() => ({
  path: '/wms-demo',
  query: {
    url: fullServiceUrl.value,
    layer: activeLayerName.value,
    version: '1.3.0',
  },
}))

const exportTiffHref = computed(() => {
  if (!session.value) return '#'
  const base = session.value.wms.export_geotiff_url
  if (selectedParamLayer.value === 'default') return base
  return `${base}?param_id=${encodeURIComponent(selectedParamLayer.value)}`
})

const satelliteSource = new XYZ({
  url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
  attributions: '© Esri, Maxar, Earthstar Geographics',
  maxZoom: 19,
  crossOrigin: 'anonymous',
})
const osmSource = new OSM({ crossOrigin: 'anonymous' })
const baseLayer = new TileLayer({ source: satelliteSource })
const wmsOverlay = new TileLayer<TileWMS>({ opacity: 0.86 })
const vectorSource = new VectorSource()
const geojsonFormat = new GeoJSON({ featureProjection: 'EPSG:3857' })

let map: Map | undefined
let drawInteraction: Draw | undefined
let copyTimer: ReturnType<typeof setTimeout> | undefined
const abortCtrl = new AbortController()

function setBasemap(mode: 'satellite' | 'osm') {
  basemap.value = mode
  baseLayer.setSource(mode === 'satellite' ? satelliteSource : osmSource)
}

function refreshWmsTileSource() {
  if (!session.value) {
    wmsOverlay.setSource(null)
    return
  }
  tileRevision.value++
  wmsOverlay.setSource(
    new TileWMS({
      url: '/api/wms/intelligence/ows',
      projection: 'EPSG:3857',
      hidpi: false,
      wrapX: false,
      transition: 0,
      params: {
        VERSION: '1.1.1',
        LAYERS: activeLayerName.value,
        FORMAT: 'image/png',
        TRANSPARENT: true,
        TIME: session.value.target_date,
        _REV: tileRevision.value,
      },
    })
  )
}

function syncVectorOutline(next: IntelligenceSessionState, shouldFit = false) {
  vectorSource.clear()
  if (next.geometry) {
    try {
      vectorSource.addFeatures(geojsonFormat.readFeatures(next.geometry))
    } catch {
      // Ignore malformed geometry preview
    }
  }
  if (shouldFit) fitToSessionBounds()
}

function fitToSessionBounds() {
  if (!map || !session.value?.bbox) return
  const [w, s, e, n] = session.value.bbox
  const ext = transformExtent([w, Math.max(-85, s), e, Math.min(85, n)], 'EPSG:4326', 'EPSG:3857')
  map.getView().fit(ext, { padding: [42, 42, 60, 42], maxZoom: 13, duration: 220 })
}

function applySessionPayload(next: IntelligenceSessionState, shouldFit = false) {
  session.value = next
  dateInput.value = next.target_date
  clipToAoi.value = Boolean(next.clip_to_aoi)
  for (const node of next.selected_nodes) {
    editableWeights[node.parameter_id] = Number(node.weight ?? 1.0)
  }
  weightsDirty.value = false
  syncVectorOutline(next, shouldFit)
  refreshWmsTileSource()
}

async function apiCall<T>(url: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(url, { ...init, signal: abortCtrl.signal })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${res.status})`)
  }
  return res.json()
}

async function loadSession(initialFit = true) {
  busy.value = true
  errorMsg.value = ''
  try {
    const data = await apiCall<IntelligenceSessionState>(
      `/api/wms/intelligence/sessions/${encodeURIComponent(props.sessionId)}`
    )
    applySessionPayload(data, initialFit)
  } catch (err: any) {
    if (!abortCtrl.signal.aborted) errorMsg.value = err?.message || 'Failed to load GNN WMS session.'
  } finally {
    busy.value = false
  }
}

async function updateConfig(payload: Record<string, any>, fitAfter = false) {
  if (busy.value || !session.value) return
  busy.value = true
  errorMsg.value = ''
  try {
    const data = await apiCall<IntelligenceSessionState>(
      `/api/wms/intelligence/sessions/${encodeURIComponent(session.value.session_id)}/config`,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    )
    applySessionPayload(data, fitAfter)
  } catch (err: any) {
    if (!abortCtrl.signal.aborted) errorMsg.value = err?.message || 'Could not update GNN configuration.'
  } finally {
    busy.value = false
  }
}

function applyDateAndAoi(rerunOllama = false) {
  updateConfig({
    target_date: dateInput.value || undefined,
    clip_to_aoi: clipToAoi.value,
    rerun_ollama: rerunOllama,
  })
}

function applyNodeWeights() {
  updateConfig({ node_weights: { ...editableWeights } })
}

function stopDrawing() {
  if (drawInteraction && map) {
    map.removeInteraction(drawInteraction)
  }
  drawInteraction = undefined
  drawingMode.value = ''
}

function startDrawing(mode: 'Polygon' | 'Rectangle') {
  if (drawingMode.value === mode) {
    stopDrawing()
    return
  }
  stopDrawing()
  drawingMode.value = mode
  drawInteraction = new Draw(
    mode === 'Polygon' ? { type: 'Polygon' } : { type: 'Circle', geometryFunction: createBox() }
  )
  drawInteraction.on('drawend', (evt) => {
    const geom = geojsonFormat.writeGeometryObject(evt.feature.getGeometry()!)
    stopDrawing()
    clipToAoi.value = true
    updateConfig({ geometry: geom, clip_to_aoi: true }, true)
  })
  map?.addInteraction(drawInteraction)
}

async function loadLadakhAoi() {
  stopDrawing()
  try {
    const sample = await apiCall<{ geojson: object; analysis?: { normalized_geometry?: object } }>(
      '/api/aoi/samples/ladakh'
    )
    const geom = sample.analysis?.normalized_geometry || sample.geojson
    clipToAoi.value = true
    await updateConfig({ geometry: geom, clip_to_aoi: true }, true)
  } catch (err: any) {
    errorMsg.value = err?.message || 'Failed to load Ladakh sample AOI.'
  }
}

function openLegendEditor() {
  if (!activeLegend.value) return
  legendForm.value = {
    title: activeLegend.value.title,
    low: activeLegend.value.low,
    high: activeLegend.value.high,
    colors: [...activeLegend.value.colors],
  }
  editingLegend.value = true
}

async function saveLegend() {
  if (!session.value || busy.value) return
  busy.value = true
  errorMsg.value = ''
  try {
    const scope = encodeURIComponent(selectedParamLayer.value)
    const data = await apiCall<IntelligenceSessionState>(
      `/api/wms/intelligence/sessions/${encodeURIComponent(session.value.session_id)}/legend?scope=${scope}`,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(legendForm.value),
      }
    )
    editingLegend.value = false
    applySessionPayload(data, false)
  } catch (err: any) {
    errorMsg.value = err?.message || 'Could not update legend.'
  } finally {
    busy.value = false
  }
}

function toggleWmsLinks() {
  showWmsDrawer.value = !showWmsDrawer.value
  if (showWmsDrawer.value) {
    copyWmsGetMap()
  }
}

async function copyWmsGetMap() {
  if (!fullSampleGetMapUrl.value) return
  try {
    await navigator.clipboard.writeText(fullSampleGetMapUrl.value)
    copiedUrl.value = true
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copiedUrl.value = false
    }, 2000)
  } catch {
    // Banner input remains visible for manual copy
  }
}

async function inspectMapClick(lon: number, lat: number) {
  if (!session.value || drawingMode.value) return
  try {
    const pt = await apiCall<PointInspection>(
      `/api/wms/intelligence/sessions/${encodeURIComponent(session.value.session_id)}/inspect?lon=${lon.toFixed(5)}&lat=${lat.toFixed(5)}`
    )
    inspectedPoint.value = pt
  } catch {
    // Ignore transient click errors
  }
}

watch(selectedParamLayer, () => {
  editingLegend.value = false
  refreshWmsTileSource()
})

watch(layerOpacity, (val) => {
  wmsOverlay.setOpacity(Math.max(0.1, Math.min(1, val / 100)))
})

watch(
  () => props.sessionId,
  () => {
    selectedParamLayer.value = 'default'
    inspectedPoint.value = null
    editingLegend.value = false
    loadSession(true)
  }
)

onMounted(() => {
  map = new Map({
    target: mapTarget.value,
    layers: [
      baseLayer,
      wmsOverlay,
      new VectorLayer({
        source: vectorSource,
        style: new Style({
          stroke: new Stroke({ color: '#8CCBE6', width: 2.2 }),
          fill: new Fill({ color: 'rgba(140, 203, 230, 0.05)' }),
        }),
      }),
    ],
    view: new View({ center: fromLonLat([77.55, 34.18]), zoom: 7.5 }),
  })

  map.on('singleclick', (evt) => {
    const [lon, lat] = toLonLat(evt.coordinate)
    if (Number.isFinite(lon) && Number.isFinite(lat)) {
      inspectMapClick(lon, lat)
    }
  })

  loadSession(true)
})

onUnmounted(() => {
  abortCtrl.abort()
  clearTimeout(copyTimer)
  map?.dispose()
})
</script>

<style scoped>
.intel-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100%;
  --brand-accent: var(--accent-turquoise, #1E6A8D);
  color-scheme: light dark;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 48px;
  padding: 0 12px;
  border-bottom: 1px solid var(--border);
  gap: 8px;
}
.panel-head h2 {
  font-size: 14px;
  font-weight: 600;
}
.tool {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  border-radius: 6px;
  padding: 5px 9px;
  min-height: 26px;
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
}
.tool svg,
.fit svg {
  width: 14px;
  height: 14px;
}
.tool:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.tool[aria-pressed='true'] {
  outline: 2px solid var(--brand-accent);
}
.map-frame {
  flex: 1;
  min-height: 220px;
  position: relative;
  background: var(--surface-secondary);
}
.basemap-switch {
  position: absolute;
  top: 10px;
  left: 10px;
  z-index: 2;
  display: inline-flex;
  padding: 2px;
  border-radius: 7px;
  border: 1px solid var(--border);
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.18);
}
.bm-btn {
  padding: 3px 8px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
  color: var(--text-secondary);
}
.bm-btn-active {
  background: rgba(140, 203, 230, 0.2);
  color: var(--brand-accent);
  font-weight: 600;
}
.fit,
.draw-tip,
.legend-box,
.inspect-card {
  position: absolute;
  z-index: 2;
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.24);
}
.fit {
  top: 10px;
  right: 10px;
  padding: 7px;
}
.draw-tip {
  left: 50%;
  top: 10px;
  transform: translateX(-50%);
  padding: 6px 10px;
  font-size: 11.5px;
  white-space: nowrap;
  max-width: 90%;
}
.inspect-card {
  right: 12px;
  bottom: 14px;
  width: min(265px, 84%);
  padding: 8px 10px;
}
.legend-box {
  left: 12px;
  bottom: 14px;
  width: min(245px, 78%);
  padding: 8px 10px;
  font-size: 11.5px;
}
.ramp {
  height: 8px;
  border-radius: 4px;
  margin: 5px 0 3px;
  border: 1px solid rgba(0, 0, 0, 0.16);
}
.controls {
  display: grid;
  gap: 9px;
  max-height: 50%;
  overflow-y: auto;
  padding: 11px 13px;
  border-top: 1px solid var(--border);
  font-size: 12px;
}
.ctrl-label {
  display: block;
  font-size: 10.5px;
  color: var(--text-secondary);
  margin-bottom: 2px;
}
.ctrl-input {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 4px 7px;
  font-size: 12px;
  color: var(--text-primary);
  background: var(--surface-elevated);
}

/* Brand-consistent form inputs with @supports not fallback */
.brand-range,
.brand-checkbox {
  accent-color: var(--brand-accent);
}
@supports not (accent-color: #1E6A8D) {
  .brand-range {
    -webkit-appearance: none;
    appearance: none;
    background: transparent;
  }
  .brand-range::-webkit-slider-runnable-track {
    height: 6px;
    border-radius: 3px;
    background: var(--border);
  }
  .brand-range::-webkit-slider-thumb {
    -webkit-appearance: none;
    appearance: none;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: var(--brand-accent);
    margin-top: -4px;
    cursor: pointer;
  }
  .brand-range::-moz-range-track {
    height: 6px;
    border-radius: 3px;
    background: var(--border);
  }
  .brand-range::-moz-range-thumb {
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: var(--brand-accent);
    cursor: pointer;
  }
}

/* Native accessible <details> disclosure styling */
.intel-accordion details {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 7px 10px;
  background: var(--surface-primary);
}
.intel-accordion summary {
  list-style: none;
  display: flex;
  align-items: center;
  gap: 0.55ch;
  cursor: pointer;
  user-select: none;
}
.intel-accordion summary::-webkit-details-marker {
  display: none;
}
.intel-accordion summary::before {
  content: '▸';
  display: inline-block;
  font-size: 12px;
  color: var(--brand-accent);
  flex-shrink: 0;
}
.intel-accordion details[open] > summary::before {
  rotate: 90deg;
}
.intel-accordion details::details-content {
  interpolate-size: allow-keywords;
  overflow: clip;
  contain: layout;
}
.intel-accordion details:not([open])::details-content {
  block-size: 0;
}
@media (prefers-reduced-motion: no-preference) {
  .intel-accordion summary::before {
    transition: rotate 0.18s ease;
  }
  .intel-accordion details::details-content {
    transition: block-size 0.22s ease-in-out, content-visibility 0.22s ease-in-out, display 0.22s ease-in-out;
    transition-behavior: allow-discrete;
  }
}
</style>
