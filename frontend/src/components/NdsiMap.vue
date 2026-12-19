<template>
  <section class="ndsi-panel gh-surface-primary gh-text-primary" :aria-label="`${indexCode} thematic map workspace`">
    <header class="panel-head">
      <div class="flex items-center gap-2 min-w-0">
        <Layers3 class="w-4 h-4 gh-turquoise shrink-0" aria-hidden="true" />
        <h2 class="truncate" :title="`${indexName} · ${indexFormula}`">{{ indexCode }} Thematic Map</h2>
        <span
          v-if="shared"
          class="px-1.5 py-0.5 rounded-[5px] text-[10.5px] font-mono gh-selected-bg gh-turquoise shrink-0"
        >
          Live Shared
        </span>
      </div>
      <div class="flex items-center gap-1.5 shrink-0">
        <button
          v-if="!shared && state?.geometry && !isElevation"
          type="button"
          class="tool gh-btn-secondary"
          @click="openInEarthEngine"
          :title="`Open this AOI and ${indexCode} starter script in Earth Engine Python Studio`"
        >
          <Code2 aria-hidden="true" />
          <span class="hidden sm:inline">EE Python</span>
        </button>
        <button
          v-if="state"
          type="button"
          class="tool gh-btn-secondary"
          @click="share"
          title="Share live thematic map link (works during and after calculation)"
        >
          <Link2 aria-hidden="true" />
          <span>{{ copied ? 'Copied' : 'Share link' }}</span>
        </button>
        <button
          v-if="!shared"
          type="button"
          class="tool gh-btn-ghost"
          title="Close map panel"
          :aria-label="`Close ${indexCode} map panel`"
          @click="$emit('close')"
        >
          <X aria-hidden="true" />
        </button>
      </div>
    </header>

    <!-- Shareable Live Link Banner -->
    <div
      v-if="shareLinkUrl"
      class="px-3 py-2 border-b gh-divider gh-surface-secondary flex items-center gap-2 text-[11.5px]"
    >
      <span class="gh-text-secondary shrink-0 font-medium">Live link:</span>
      <input
        class="gh-input flex-1 min-w-0 px-2 py-1 text-[11px] font-mono select-text"
        readonly
        aria-label="Shareable thematic map link"
        :value="shareLinkUrl"
        @focus="($event.target as HTMLInputElement).select()"
      />
      <a
        :href="shareLinkUrl"
        target="_blank"
        rel="noopener"
        class="px-2 py-1 rounded-[5px] gh-btn-secondary text-[11px] font-medium shrink-0"
      >
        Open
      </a>
      <button
        type="button"
        class="p-1 rounded gh-btn-ghost cursor-pointer"
        aria-label="Dismiss share link bar"
        @click="shareLinkUrl = ''"
      >
        <X class="w-3.5 h-3.5" aria-hidden="true" />
      </button>
    </div>

    <!-- Interactive OpenLayers Map -->
    <div class="map-frame">
      <div
        ref="mapTarget"
        :class="['absolute inset-0', selectedDay && !drawing ? 'cursor-crosshair' : '']"
        :aria-label="`Interactive area of interest and ${indexCode} map`"
        tabindex="0"
      ></div>

      <!-- Basemap Quick Switcher -->
      <div
        class="basemap-switch gh-surface-elevated"
        role="group"
        aria-label="Basemap style"
      >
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
      <div v-if="drawing" class="draw-tip gh-surface-elevated">
        <span>{{ drawing === 'Polygon' ? 'Click polygon vertices · double-click to finish.' : 'Click opposite corners to draw rectangle.' }}</span>
        <button type="button" class="underline font-medium ml-2 cursor-pointer" @click="stopDrawing">Cancel</button>
      </div>

      <!-- Pixel Inspection Hint when Raster is Active -->
      <div v-else-if="selectedDay && !pixelSample && !pixelLoading" class="inspect-hint gh-surface-elevated">
        <Crosshair class="w-3 h-3 gh-turquoise shrink-0" aria-hidden="true" />
        <span>Click map to inspect {{ indexCode }} value</span>
      </div>

      <!-- Fit AOI -->
      <button
        v-if="state?.geometry"
        type="button"
        class="fit gh-surface-elevated cursor-pointer"
        title="Fit map to AOI"
        aria-label="Fit map to AOI"
        @click="fit"
      >
        <Scan aria-hidden="true" />
      </button>

      <!-- Floating Pixel Value Inspector Card -->
      <div
        v-if="pixelSample || pixelLoading"
        class="pixel-box gh-surface-elevated"
        role="status"
        aria-live="polite"
      >
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <div class="flex items-center gap-1.5 text-[11.5px] font-semibold">
              <Crosshair class="w-3.5 h-3.5 gh-turquoise shrink-0" aria-hidden="true" />
              <span v-if="pixelLoading" class="gh-text-secondary">Sampling pixel…</span>
              <span v-else-if="pixelSample?.valid" class="font-mono gh-turquoise">
                {{ pixelSample.code }} = {{ pixelSample.value?.toFixed(3) }}{{ isElevation ? ' m' : '' }}
              </span>
              <span v-else class="gh-text-secondary">{{ pixelSample?.code || indexCode }}: No data</span>
            </div>
            <div v-if="pixelSample && !pixelLoading" class="text-[11px] gh-text-primary mt-0.5 leading-snug">
              {{ pixelSample.interpretation }}
            </div>
            <div v-if="pixelSample" class="text-[10px] font-mono gh-text-muted mt-0.5">
              {{ pixelSample.lat.toFixed(4) }}°, {{ pixelSample.lon.toFixed(4) }}°
            </div>
          </div>
          <button
            type="button"
            class="p-0.5 rounded gh-btn-ghost cursor-pointer shrink-0"
            aria-label="Clear pixel inspection"
            @click="clearPixelSample"
          >
            <X class="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>

      <!-- Floating Thematic Legend Box -->
      <div v-if="legend" class="legend-box gh-surface-elevated">
        <div class="flex justify-between items-center gap-2">
          <div class="min-w-0 flex items-center gap-1.5">
            <strong class="truncate">{{ legend.title }}</strong>
            <span
              v-if="selectedDay && hasCustomDateLegend(selectedDay)"
              class="px-1 py-0.2 rounded text-[9.5px] font-mono gh-selected-bg gh-turquoise shrink-0"
            >
              {{ selectedDay }}
            </span>
          </div>
          <button
            v-if="!shared"
            type="button"
            class="gh-btn-ghost p-1 rounded cursor-pointer shrink-0"
            aria-label="Edit legend colors and range"
            title="Edit legend colors and range"
            @click="openLegend"
          >
            <Pencil class="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </div>
        <div
          class="ramp gh-legend-bar"
          :style="{ background: 'linear-gradient(90deg,' + legend.colors.join(',') + ')' }"
        ></div>
        <div class="flex justify-between font-mono text-[10.5px] gh-text-secondary">
          <span>{{ legend.low }}</span>
          <span>{{ ((legend.low + legend.high) / 2).toFixed(2) }}</span>
          <span>{{ legend.high }}</span>
        </div>
      </div>
    </div>

    <!-- Bottom Controls & Per-Date Timeline / Legend Editor -->
    <div class="controls">
      <p v-if="error" role="alert" class="gh-error text-[12px]">
        {{ error }}
        <button v-if="!state" type="button" class="underline ml-1 cursor-pointer" @click="refresh">Retry</button>
      </p>

      <template v-if="state">
        <!-- Status Header -->
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2 min-w-0">
            <span
              class="w-2 h-2 rounded-full shrink-0"
              :style="{
                backgroundColor:
                  running ? 'var(--accent-turquoise)' :
                  state.status === 'COMPLETED' ? 'var(--success)' :
                  state.status === 'FAILED' ? 'var(--error)' :
                  'var(--warning)'
              }"
            ></span>
            <strong role="status" class="text-[12.5px] truncate">{{ statusText }}</strong>
          </div>
          <div class="flex items-center gap-2 shrink-0">
            <span class="gh-text-muted text-[11px] font-mono">
              {{ isElevation ? 'Copernicus DEM GLO-30' : 'Sentinel-2 L2A' }}<span v-if="state.resolution_m"> · ~{{ state.resolution_m }} m</span>
            </span>
            <button
              v-if="!shared && state.status === 'COMPLETED'"
              type="button"
              class="px-2 py-0.5 rounded-[5px] gh-btn-secondary text-[11px] cursor-pointer"
              @click="unlockSelection"
            >
              Change Index / AOI
            </button>
          </div>
        </div>

        <button v-if="running && !shared" type="button" class="tool gh-btn-secondary" @click="cancelRun">Cancel calculation</button>
        <p v-if="state.error" class="gh-error text-[12px]" role="alert">{{ state.error }}</p>

        <a v-if="!shared && state.job_id" :href="'/atlas/rasters?job=' + encodeURIComponent(state.job_id)" class="text-xs underline">Open job in Atlas</a>

        <!-- Transparent STAC Scene Auto-Budgeting Notice -->
        <p
          v-if="state.discovery_summary"
          class="px-2.5 py-1.5 rounded-[6px] gh-surface-secondary border gh-border text-[11px] gh-text-secondary flex items-center gap-1.5"
        >
          <Sparkles class="w-3.5 h-3.5 gh-turquoise shrink-0" aria-hidden="true" />
          <span>{{ state.discovery_summary }}</span>
        </p>

        <!-- Live Calculation Progress Bar -->
        <div v-if="running" class="space-y-1">
          <progress
            v-if="state.total_dates"
            :value="state.processed_dates"
            :max="state.total_dates"
            class="w-full h-1.5"
          ></progress>
          <p class="text-[11px] gh-text-muted font-mono">
            <template v-if="state.total_dates">
              Processed {{ state.processed_dates }} / {{ state.total_dates }} period(s) — Share link is live now.
            </template>
            <template v-else>
              {{ isElevation ? 'Calculating surface-height statistics…' : 'Preparing Sentinel-2 scenes…' }}
            </template>
          </p>
        </div>

        <!-- Index, AOI & Date Range Selection Form (Editable State) -->
        <fieldset v-if="editable" :disabled="busy" class="space-y-2.5">
          <!-- Spectral Index, Compositing Mode & Max Cloud Filter -->
          <div v-if="!isElevation" class="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <label>
              <span>Spectral Index</span>
              <select v-model="indexType" class="gh-input" @change="onIndexChanged">
                <option v-for="idxSpec in availableIndices" :key="idxSpec.id" :value="idxSpec.id">
                  {{ idxSpec.code }} — {{ idxSpec.short_name }}
                </option>
              </select>
            </label>
            <label>
              <span>Compositing</span>
              <select v-model="compositeMode" class="gh-input" @change="saveSelection()">
                <option value="daily">Daily Mosaics</option>
                <option value="monthly">Monthly Clear</option>
                <option value="composite">Single Clear Composite</option>
              </select>
            </label>
            <label>
              <span>Max Cloud %</span>
              <select v-model.number="maxCloudCover" class="gh-input" @change="saveSelection()">
                <option :value="20">≤ 20% (Very Clear)</option>
                <option :value="40">≤ 40% (Clear)</option>
                <option :value="60">≤ 60% (Moderate)</option>
                <option :value="80">≤ 80% (Default)</option>
                <option :value="100">≤ 100% (All Scenes)</option>
              </select>
            </label>
          </div>

          <p class="text-[11px] font-mono gh-text-muted">
            Formula: <span class="gh-text-secondary">{{ indexFormula }}</span><span v-if="!isElevation"> · SCL cloud-masked</span>
          </p>

          <div class="flex flex-wrap items-center gap-1.5">
            <span class="field-label font-medium gh-text-primary">1. Area of Interest:</span>
            <button
              type="button"
              class="tool gh-btn-secondary"
              :aria-pressed="drawing === 'Polygon'"
              @click="startDrawing('Polygon')"
            >
              <Pentagon aria-hidden="true" />Polygon
            </button>
            <button
              type="button"
              class="tool gh-btn-secondary"
              :aria-pressed="drawing === 'Rectangle'"
              @click="startDrawing('Rectangle')"
            >
              <Square aria-hidden="true" />Rectangle
            </button>
            <button
              type="button"
              class="tool gh-btn-secondary"
              @click="uploadInput?.click()"
            >
              <Upload aria-hidden="true" />GeoJSON / SHP
            </button>
            <button
              type="button"
              class="tool gh-btn-secondary"
              @click="loadLadakhSample"
              title="Load Ladakh sample AOI polygon"
            >
              Ladakh Sample
            </button>
            <button v-if="state.geometry" type="button" class="tool gh-btn-secondary" @click="editVertices">Edit vertices</button>
            <button v-if="harvest.currentAoiGeometry" type="button" class="tool gh-btn-secondary" @click="saveSelection(harvest.currentAoiGeometry)">Use selected AOI</button>
            <input
              ref="uploadInput"
              type="file"
              accept=".geojson,.json,.kml,.wkt,.zip,.shp,.shx,.prj,.dbf,.cpg"
              multiple
              class="hidden"
              @change="upload"
            />
          </div>

          <div v-if="savedAois.length > 0" class="flex items-center gap-2">
            <label for="ndsi-saved-aoi" class="text-[11px] gh-text-secondary shrink-0">Saved AOI:</label>
            <select
              id="ndsi-saved-aoi"
              v-model="selectedSavedAoiId"
              class="gh-input flex-1 min-w-0"
              @change="applySavedAoi"
            >
              <option value="">Choose a saved AOI polygon…</option>
              <option v-for="aoi in savedAois" :key="aoi.id" :value="aoi.id">
                {{ aoi.name }} ({{ Math.round(aoi.area_km2 || 0).toLocaleString() }} km²)
              </option>
            </select>
          </div>

          <button v-if="canRun" class="tool gh-btn-secondary" type="button" @click="checkCoverage">Check coverage</button>
          <div class="flex flex-wrap items-end gap-2">
            <label v-if="!isElevation">
              <span>2. Start date</span>
              <input type="date" v-model="start" :max="end || undefined" @change="saveSelection()" />
            </label>
            <label v-if="!isElevation">
              <span>End date</span>
              <input type="date" v-model="end" :min="start || undefined" @change="saveSelection()" />
            </label>
            <div v-if="!isElevation" class="flex items-center gap-1 pb-0.5">
              <button type="button" class="quick-date" @click="applyDatePreset(14)">14d</button>
              <button type="button" class="quick-date" @click="applyDatePreset(30)">30d</button>
              <button type="button" class="quick-date" @click="applyDatePreset(90)">90d</button>
              <button type="button" class="quick-date" @click="applyDatePreset(180)">180d</button>
            </div>
            <button
              type="button"
              class="tool gh-btn-primary ml-auto"
              :disabled="!canRun"
              @click="calculate"
            >
              <Play aria-hidden="true" />Calculate {{ indexCode }}
            </button>
          </div>
        </fieldset>

        <!-- Date Range Summary when Locked/Running/Shared -->
        <p v-else-if="state.start_date || state.end_date" class="text-[11.5px] gh-text-secondary font-mono">
          {{ indexCode }} · {{ state.start_date || '…' }} → {{ state.end_date || '…' }} · {{ compositeLabel }} · cloud ≤ {{ Math.round(state.max_cloud_cover ?? 80) }}%
        </p>

        <!-- Acquisition Date Time Selector & Per-Date Stats -->
        <div v-if="state.dates.length" class="space-y-1.5 pt-1 border-t gh-divider">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-1.5">
              <span class="text-[11px] font-medium gh-text-secondary">Period:</span>
              <button
                type="button"
                class="px-1.5 py-0.5 rounded gh-btn-secondary text-[11px] cursor-pointer disabled:opacity-40"
                :disabled="selectedDayIndex <= 0"
                aria-label="Previous date"
                @click="stepDay(-1)"
              >
                &lsaquo;
              </button>
              <select
                v-model="selectedDay"
                aria-label="Acquisition period"
                class="gh-input font-mono"
              >
                <option v-for="day in state.dates" :key="day" :value="day">
                  {{ labelForDay(day) }}{{ hasCustomDateLegend(day) ? ' ★' : '' }}
                </option>
              </select>
              <button
                type="button"
                class="px-1.5 py-0.5 rounded gh-btn-secondary text-[11px] cursor-pointer disabled:opacity-40"
                :disabled="selectedDayIndex >= state.dates.length - 1"
                aria-label="Next date"
                @click="stepDay(1)"
              >
                &rsaquo;
              </button>
            </div>

            <div class="flex items-center gap-1.5">
              <button
                v-if="!shared"
                type="button"
                class="px-2 py-0.5 rounded-[5px] gh-btn-secondary text-[11px] font-medium cursor-pointer flex items-center gap-1"
                @click="openLegend"
              >
                <Pencil class="w-3 h-3" aria-hidden="true" />
                <span>Edit Legend</span>
              </button>
              <a
                v-if="selectedDay"
                :href="`/api/thematic-maps/shared/${encodeURIComponent(state.share_id)}/export/${selectedDay}.tif`"
                class="px-2 py-0.5 rounded-[5px] gh-btn-secondary text-[11px] font-mono"
                :title="`Download ${indexCode} Cloud-Optimized GeoTIFF for this period`"
              >
                GeoTIFF
              </a>
            </div>
          </div>

          <!-- Clickable Timeline Chips when multiple dates exist -->
          <div v-if="state.dates.length > 1" class="flex flex-wrap gap-1">
            <button
              v-for="day in state.dates"
              :key="day"
              type="button"
              :aria-pressed="selectedDay === day"
              :class="[
                'px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono border cursor-pointer flex items-center gap-1',
                selectedDay === day
                  ? 'gh-selected-bg gh-border gh-turquoise font-semibold'
                  : 'gh-surface-secondary gh-border gh-text-secondary hover:gh-text-primary'
              ]"
              @click="selectedDay = day"
            >
              <span>{{ labelForDay(day) }}</span>
              <span
                v-if="hasCustomDateLegend(day)"
                class="w-1.5 h-1.5 rounded-full"
                style="background-color: var(--accent-turquoise)"
                title="Custom legend for this period"
              ></span>
            </button>
          </div>

          <!-- Selected Date Stats -->
          <p v-if="selectedDayMeta" class="text-[11px] font-mono gh-text-muted">
            {{ indexCode }} range: {{ selectedDayMeta.min?.toFixed(3) ?? '—' }} to {{ selectedDayMeta.max?.toFixed(3) ?? '—' }}
            <span v-if="selectedDayMeta.mean != null"> · mean {{ selectedDayMeta.mean.toFixed(3) }}</span>
            <span v-if="selectedDayMeta.aoi_cells"> · {{ selectedDayMeta.valid_cells }} / {{ selectedDayMeta.aoi_cells }} valid cells</span>
            <span v-if="selectedDayMeta.scene_count"> · {{ selectedDayMeta.scene_count }} Sentinel-2 scene(s)</span>
          </p>
        </div>

        <WorkbenchResults :tables="state.tables || []" :sources="selectedDayMeta?.scenes?.length ? selectedDayMeta.scenes : state.coverage?.scenes || []" />
        <!-- Per-Time & Default Thematic Legend Editor -->
        <form v-if="editingLegend && !shared" class="legend-form gh-surface-secondary border gh-border" @submit.prevent="saveLegend">
          <div class="flex justify-between items-center gap-2">
            <strong class="text-[12px]">Edit {{ indexCode }} Legend</strong>
            <div class="flex items-center gap-2">
              <button
                v-if="scope !== 'default' && hasCustomDateLegend(scope)"
                type="button"
                class="text-[11px] gh-error underline cursor-pointer"
                @click="resetScopedLegend"
              >
                Reset date to default
              </button>
              <button
                type="button"
                class="p-0.5 rounded gh-btn-ghost cursor-pointer"
                aria-label="Close legend editor"
                @click="editingLegend = false"
              >
                <X class="w-4 h-4" aria-hidden="true" />
              </button>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <label v-if="state.dates.length">
              <span>Apply legend to</span>
              <select v-model="scope" class="gh-input" @change="loadLegendForm">
                <option value="default">Map default (all dates)</option>
                <option v-for="day in state.dates" :key="day" :value="day">
                  {{ labelForDay(day) }} only{{ hasCustomDateLegend(day) ? ' (customized)' : '' }}
                </option>
              </select>
            </label>
            <label :class="state.dates.length ? '' : 'sm:col-span-2'">
              <span>Legend title</span>
              <input v-model.trim="form.title" required maxlength="80" class="gh-input" />
            </label>
          </div>

          <!-- Quick Index Color Palettes -->
          <div class="space-y-1">
            <span class="text-[10.5px] gh-text-secondary">Quick {{ indexCode }} palettes</span>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="pal in activePalettes"
                :key="pal.name"
                type="button"
                class="px-2 py-1 rounded-[5px] gh-surface-primary border gh-border hover:border-[#8CCBE6]/60 flex items-center gap-1.5 text-[11px] cursor-pointer"
                @click="form.colors = [...pal.colors]"
              >
                <span
                  class="w-7 h-2.5 rounded-[3px] gh-legend-bar border border-black/15"
                  :style="{ background: 'linear-gradient(90deg,' + pal.colors.join(',') + ')' }"
                ></span>
                <span>{{ pal.name }}</span>
              </button>
            </div>
          </div>

          <!-- Stretch Min/Max & Color Stops (2-8 colors) -->
          <div class="flex flex-wrap items-end gap-2">
            <label>
              <span>Min {{ indexCode }}</span>
              <input type="number" step="any" :min="isElevation ? undefined : -1" :max="isElevation ? undefined : 1" required v-model.number="form.low" />
            </label>
            <label>
              <span>Max {{ indexCode }}</span>
              <input type="number" step="any" :min="isElevation ? undefined : -1" :max="isElevation ? undefined : 1" required v-model.number="form.high" />
            </label>
            <div
              v-for="(_, i) in form.colors"
              :key="i"
              class="flex flex-col items-center gap-0.5"
            >
              <span class="text-[10px] gh-text-secondary">
                {{ i === 0 ? 'Low' : i === form.colors.length - 1 ? 'High' : `Stop ${i + 1}` }}
              </span>
              <div class="flex items-center gap-0.5">
                <input
                  type="color"
                  v-model="form.colors[i]"
                  class="gh-color-swatch-input"
                  :aria-label="`Legend color stop ${i + 1}`"
                />
                <button
                  v-if="form.colors.length > 2"
                  type="button"
                  class="text-[11px] px-1 gh-btn-ghost gh-error cursor-pointer"
                  :aria-label="`Remove color stop ${i + 1}`"
                  @click="form.colors.splice(i, 1)"
                >
                  &times;
                </button>
              </div>
            </div>
            <button
              v-if="form.colors.length < 8"
              type="button"
              class="tool gh-btn-secondary"
              @click="form.colors.push('#38bdf8')"
            >
              + Color
            </button>
            <button
              type="submit"
              class="tool gh-btn-primary ml-auto"
              :disabled="busy || form.low >= form.high"
            >
              Save legend
            </button>
          </div>
        </form>
      </template>

      <p v-else-if="!error" role="status" class="text-[12px] gh-text-muted">Loading thematic map…</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Code2, Crosshair, Layers3, Link2, Pencil, Pentagon, Play, Scan, Sparkles, Square, Upload, X } from 'lucide-vue-next'
import Feature from 'ol/Feature'
import Point from 'ol/geom/Point'
import Map from 'ol/Map'
import View from 'ol/View'
import GeoJSON from 'ol/format/GeoJSON'
import WorkbenchResults from './WorkbenchResults.vue'
import { useHarvestStore } from '../stores/harvestStore'
import Modify from 'ol/interaction/Modify'
import Draw, { createBox } from 'ol/interaction/Draw'
import TileLayer from 'ol/layer/Tile'
import VectorLayer from 'ol/layer/Vector'
import OSM from 'ol/source/OSM'
import XYZ from 'ol/source/XYZ'
import VectorSource from 'ol/source/Vector'
import { Circle as CircleStyle, Fill, Stroke, Style } from 'ol/style'
import { fromLonLat, toLonLat } from 'ol/proj'
import 'ol/ol.css'

interface Legend {
  title: string
  colors: string[]
  low: number
  high: number
}

interface PalettePreset {
  name: string
  colors: string[]
}

interface SpectralIndexSpec {
  id: string
  code: string
  name: string
  short_name: string
  formula: string
  bands: string[]
  description: string
  default_legend: Legend
  palettes: PalettePreset[]
}

interface OutputMeta {
  date: string
  label?: string
  min: number | null
  max: number | null
  mean?: number | null
  scenes?: string[]
  valid_cells?: number
  aoi_cells?: number
  scene_count: number
}

interface PixelSample {
  valid: boolean
  value: number | null
  index_type: string
  code: string
  interpretation: string
  lon: number
  lat: number
  date?: string
  label?: string
}

interface MapState {
  revision: number
  view?: { period?: string }
  assessment_id?: string
  attempt?: number
  job_id?: string
  coverage?: { scenes?: string[] }
  tables?: Array<Array<{ count: number; min: number | null; max: number | null; mean: number | null; unit: string }>>
  id?: string
  share_id: string
  index_type?: string
  index_spec?: SpectralIndexSpec
  available_indices?: SpectralIndexSpec[]
  geometry: object | null
  start_date: string | null
  end_date: string | null
  max_cloud_cover?: number
  composite_mode?: 'daily' | 'monthly' | 'composite'
  legends: Record<string, Legend>
  dates: string[]
  outputs_meta?: OutputMeta[]
  discovery_summary?: string | null
  status: string
  error: string | null
  processing_date: string | null
  processed_dates: number
  total_dates: number
  resolution_m: number | null
}

const FALLBACK_INDICES: SpectralIndexSpec[] = [
  {
    id: 'ndsi',
    code: 'NDSI',
    name: 'Normalized Difference Snow Index',
    short_name: 'Snow Cover',
    formula: '(Green − SWIR16) / (Green + SWIR16)',
    bands: ['green', 'swir16'],
    description: 'Snow & glacier ice mapping',
    default_legend: { title: 'Normalized difference snow index', low: -1, high: 1, colors: ['#5e4632', '#359592', '#edfaff'] },
    palettes: [
      { name: 'Snow & Ice', colors: ['#5e4632', '#359592', '#edfaff'] },
      { name: 'Glacier Blue', colors: ['#1f2937', '#0284c7', '#38bdf8', '#f8fafc'] },
      { name: 'Viridis', colors: ['#440154', '#3b528b', '#21918c', '#5ec962', '#fde725'] },
    ],
  },
]

const props = defineProps<{ mapId: string; shared?: boolean }>()
const emit = defineEmits<{ close: []; indexChanged: [indexType: string]; progress: [state: { id?: string; layer?: string; revision: number; status: string; detail: string }] }>()
const router = useRouter()
const harvest = useHarvestStore()
const isElevation = computed(() => state.value?.index_type === 'elevation_summary')

const endpoint = computed(
  () => '/api/thematic-maps/' + (props.shared ? 'shared/' : 'edit/') + encodeURIComponent(props.mapId)
)
const state = ref<MapState | null>(null)
const indexType = ref('ndsi')
const compositeMode = ref<'daily' | 'monthly' | 'composite'>('daily')
const maxCloudCover = ref(80)
const start = ref('')
const end = ref('')
const selectedDay = ref('')
const busy = ref(false)
const error = ref('')
const copied = ref(false)
const shareLinkUrl = ref('')
const mapTarget = ref<HTMLElement>()
const uploadInput = ref<HTMLInputElement>()
const drawing = ref('')
const editingLegend = ref(false)
const scope = ref('default')
const basemap = ref<'satellite' | 'osm'>('satellite')
const savedAois = ref<Array<{ id: string; name: string; area_km2: number; download_url: string }>>([])
const selectedSavedAoiId = ref('')
const form = ref<Legend>({ title: '', low: -1, high: 1, colors: ['#5e4632', '#359592', '#edfaff'] })

const pixelSample = ref<PixelSample | null>(null)
const pixelLoading = ref(false)
const pinnedCoord = ref<[number, number] | null>(null)

const availableIndices = computed<SpectralIndexSpec[]>(() =>
  state.value?.available_indices?.length ? state.value.available_indices : FALLBACK_INDICES
)
const activeIndexSpec = computed<SpectralIndexSpec>(() => {
  const fromState = state.value?.index_spec
  if (fromState && fromState.id === indexType.value) return fromState
  return availableIndices.value.find((s) => s.id === indexType.value) || fromState || FALLBACK_INDICES[0]
})
const indexCode = computed(() => activeIndexSpec.value.code)
const indexName = computed(() => activeIndexSpec.value.name)
const indexFormula = computed(() => activeIndexSpec.value.formula)
const activePalettes = computed<PalettePreset[]>(() => activeIndexSpec.value.palettes || FALLBACK_INDICES[0].palettes)
const compositeLabel = computed(() => {
  const m = state.value?.composite_mode || compositeMode.value
  return m === 'monthly' ? 'Monthly Clear' : m === 'composite' ? 'Clear Composite' : 'Daily'
})

const editable = computed(() => !props.shared && ['DRAFT', 'FAILED', 'CANCELLED'].includes(state.value?.status || ''))
const running = computed(() => ['RUNNING', 'QUEUED'].includes(state.value?.status || ''))
const canRun = computed(() => Boolean(state.value?.geometry && (isElevation.value || (start.value && end.value && start.value <= end.value)) && !busy.value))
const legend = computed(() => state.value?.legends[selectedDay.value] || state.value?.legends.default)
const selectedDayIndex = computed(() => (state.value?.dates || []).indexOf(selectedDay.value))
const selectedDayMeta = computed(() => (state.value?.outputs_meta || []).find((m) => m.date === selectedDay.value) || null)

const statusText = computed(() => {
  const s = state.value
  if (!s) return ''
  const code = indexCode.value
  if (s.status === 'DRAFT') return s.geometry ? (isElevation.value ? 'AOI ready for elevation summary' : 'AOI ready · pick dates & calculate') : 'Draw or upload an AOI to start'
  if (s.status === 'QUEUED') return `${code} calculation queued…`
  if (s.status === 'RUNNING') return s.processing_date ? `Calculating ${code} for ${s.processing_date}` : 'Processing numeric inputs…'
  if (s.status === 'COMPLETED') return s.dates.length + (s.dates.length === 1 ? ' period ready' : ' periods ready')
  return s.status === 'FAILED' ? 'Calculation failed' : 'Calculation cancelled'
})

function labelForDay(day: string): string {
  const meta = (state.value?.outputs_meta || []).find((m) => m.date === day)
  return meta?.label || day
}

function hasCustomDateLegend(day: string): boolean {
  return Boolean(day && state.value?.legends && Object.prototype.hasOwnProperty.call(state.value.legends, day))
}

const satelliteSource = new XYZ({
  url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
  attributions: '© Esri, Maxar, Earthstar Geographics',
  maxZoom: 19,
  crossOrigin: 'anonymous',
})
const osmSource = new OSM({ crossOrigin: 'anonymous' })
const baseLayer = new TileLayer({ source: satelliteSource })
const vectors = new VectorSource()
const inspectorSource = new VectorSource()
const raster = new TileLayer<XYZ>({ opacity: 0.9 })
const geojson = new GeoJSON({ featureProjection: 'EPSG:3857' })
let map: Map | undefined
let interaction: Draw | undefined
let timer: ReturnType<typeof setTimeout> | undefined
let copyTimer: ReturnType<typeof setTimeout> | undefined
let generation = 0
const controller = new AbortController()

function setBasemap(mode: 'satellite' | 'osm') {
  basemap.value = mode
  baseLayer.setSource(mode === 'satellite' ? satelliteSource : osmSource)
}

async function api<T>(url: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(url, { ...options, signal: controller.signal })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : body.detail?.[0]?.msg || 'Request failed (' + res.status + ').')
  }
  return res.json()
}

function applyState(next: MapState) {
  if (JSON.stringify(next.geometry) !== JSON.stringify(state.value?.geometry)) {
    vectors.clear()
    if (next.geometry) {
      vectors.addFeatures(geojson.readFeatures(next.geometry))
      fit()
    }
  }
  state.value = next
  if (next.index_type) {
    indexType.value = next.index_type
  }
  if (next.composite_mode) {
    compositeMode.value = next.composite_mode
  }
  if (typeof next.max_cloud_cover === 'number') {
    maxCloudCover.value = next.max_cloud_cover
  }
  start.value = next.start_date || ''
  end.value = next.end_date || ''
  if (!next.dates.includes(selectedDay.value)) {
    const requested = new URLSearchParams(location.search).get('date') || next.view?.period
    selectedDay.value = requested && next.dates.includes(requested) ? requested : next.dates[next.dates.length - 1] || ''
  }
  reportProgress()
}

function reportProgress() {
  const next = state.value
  if (!next) return
  emit('progress', { id: next.id, layer: selectedDay.value || undefined, revision: next.revision, status: next.status,
    detail: [next.discovery_summary, next.processing_date, next.total_dates ? next.processed_dates + '/' + next.total_dates + ' outputs' : '', next.error].filter(Boolean).join(' · ') })

}

function schedule() {
  clearTimeout(timer)
  if (!controller.signal.aborted && (props.shared || running.value || !state.value)) {
    timer = setTimeout(refresh, running.value ? 2000 : 4000)
  }
}

async function refresh() {
  const snapshot = generation
  try {
    const value = await api<MapState>(endpoint.value)
    if (snapshot === generation && !busy.value) {
      applyState(value)
      error.value = ''
    }
  } catch (e) {
    if (!controller.signal.aborted) error.value = String((e as Error).message)
  } finally {
    schedule()
  }
}

async function loadSavedAoisList() {
  if (props.shared) return
  try {
    const list = await api<any[]>('/api/aoi/saved')
    savedAois.value = Array.isArray(list) ? list : []
  } catch {
    // Optional helper list
  }
}

async function change(action: () => Promise<MapState>) {
  if (busy.value) return false
  generation++
  busy.value = true
  error.value = ''
  try {
    applyState(await action())
    return true
  } catch (e) {
    if (!controller.signal.aborted) error.value = (e as Error).message
    return false
  } finally {
    busy.value = false
    schedule()
  }
}

function jsonPut(body: object) {
  return { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

function selection(geometry: object | null) {
  return api<MapState>(
    '/api/workbench/requests/' + encodeURIComponent(props.mapId),
    { ...jsonPut({
      geometry,
      expected_revision: state.value?.revision,
      start_date: start.value || null,
      end_date: end.value || null,
      index_type: indexType.value,
      composite_mode: compositeMode.value,
      max_cloud_cover: maxCloudCover.value,
    }), method: 'PATCH' }
  )
}

function saveSelection(geometry = state.value?.geometry || null) {
  return change(() => selection(geometry))
}

async function onIndexChanged() {
  const ok = await saveSelection()
  if (ok) {
    emit('indexChanged', indexType.value)
  }
}

function applyDatePreset(days: number) {
  const today = new Date()
  const past = new Date(today.getTime() - days * 86400_000)
  const fmt = (d: Date) => d.toISOString().slice(0, 10)
  start.value = fmt(past)
  end.value = fmt(today)
  saveSelection()
}

async function calculate() {
  if (!canRun.value) return
  stopDrawing()
  clearPixelSample()
  await change(() => workbenchRequest('runs', { assessment_id: state.value?.assessment_id }))
}

async function unlockSelection() {
  editingLegend.value = false
  clearPixelSample()
  await change(() => api<MapState>(endpoint.value + '/reset', { method: 'POST' }))
}

function workbenchRequest(action: string, extra: object = {}) {
  return api<MapState>('/api/workbench/requests/' + encodeURIComponent(props.mapId) + '/' + action,
    { ...jsonPut({ expected_revision: state.value?.revision, ...extra }), method: 'POST' })
}

function checkCoverage() {
  return change(() => workbenchRequest('coverage'))
}

function cancelRun() {
  return change(() => api<MapState>('/api/workbench/runs/' + encodeURIComponent(state.value!.job_id!) + '/actions',
    { ...jsonPut({ request_id: props.mapId, action: 'cancel', expected_attempt: state.value?.attempt }), method: 'POST' }))
}

let modify: Modify | undefined
function editVertices() {
  stopDrawing()
  modify = new Modify({ source: vectors })
  modify.on('modifyend', async event => {
    const geometry = event.features.item(0)?.getGeometry()
    if (geometry && !await saveSelection(geojson.writeGeometryObject(geometry))) {
      vectors.clear()
      if (state.value?.geometry) vectors.addFeatures(geojson.readFeatures(state.value.geometry))
    }
    stopDrawing()
  })
  map?.addInteraction(modify)
}

function fit() {
  if (!vectors.isEmpty()) map?.getView().fit(vectors.getExtent(), { padding: [46, 46, 64, 46], maxZoom: 15 })
}

function stopDrawing() {
  if (modify) map?.removeInteraction(modify)
  modify = undefined
  if (interaction) map?.removeInteraction(interaction)
  interaction = undefined
  drawing.value = ''
}

function startDrawing(mode: string) {
  if (drawing.value === mode) {
    stopDrawing()
    return
  }
  stopDrawing()
  clearPixelSample()
  drawing.value = mode
  interaction = new Draw(mode === 'Polygon' ? { type: 'Polygon' } : { type: 'Circle', geometryFunction: createBox() })
  interaction.on('drawend', (evt) => {
    const geometry = geojson.writeGeometryObject(evt.feature.getGeometry()!)
    stopDrawing()
    saveSelection(geometry)
  })
  map?.addInteraction(interaction)
}

async function upload(evt: Event) {
  const input = evt.target as HTMLInputElement
  const files = Array.from(input.files || [])
  if (!files.length) return
  input.value = ''
  stopDrawing()
  await change(async () => {
    const primary = files.find((f) => /\.shp$/i.test(f.name)) || files[0]
    const data = new FormData()
    data.append('file', primary)
    for (const f of files) if (f !== primary) data.append('sidecars', f)
    const result = await api<{ normalized_geometry: object }>('/api/aoi/upload?strict_polygon=true', { method: 'POST', body: data })
    return selection(result.normalized_geometry)
  })
}

async function loadLadakhSample() {
  stopDrawing()
  await change(async () => {
    const sample = await api<{ geojson: object; analysis?: { normalized_geometry?: object } }>('/api/aoi/samples/ladakh')
    return selection(sample.analysis?.normalized_geometry || sample.geojson)
  })
}

async function applySavedAoi() {
  const id = selectedSavedAoiId.value
  if (!id) return
  stopDrawing()
  await change(async () => {
    const doc = await api<any>(`/api/aoi/download/${encodeURIComponent(id)}`)
    const geom = doc?.features?.[0]?.geometry || doc?.geometry || doc
    return selection(geom)
  })
}

function stepDay(delta: number) {
  const list = state.value?.dates || []
  const nextIdx = selectedDayIndex.value + delta
  if (nextIdx >= 0 && nextIdx < list.length) {
    selectedDay.value = list[nextIdx]
  }
}

function loadLegendForm() {
  const source = state.value!.legends[scope.value] || state.value!.legends.default
  form.value = { ...source, colors: [...source.colors] }
}

function openLegend() {
  scope.value = selectedDay.value || 'default'
  loadLegendForm()
  editingLegend.value = true
}

async function saveLegend() {
  const patch = { expected_revision: state.value?.revision, legend: form.value, period: scope.value === 'default' ? null : scope.value }
  if (await change(() => api<MapState>('/api/workbench/publications/' + encodeURIComponent(props.mapId) + '/view',
    { ...jsonPut(patch), method: 'PATCH' }))) {
    editingLegend.value = false
  }
}

async function resetScopedLegend() {
  if (scope.value === 'default') return
  const ok = await change(() =>
    api<MapState>(endpoint.value + '/legend?day=' + encodeURIComponent(scope.value), { method: 'DELETE' })
  )
  if (ok) loadLegendForm()
}

async function sampleCoordinate(lon: number, lat: number) {
  if (!state.value || !selectedDay.value) return
  pinnedCoord.value = [lon, lat]
  inspectorSource.clear()
  inspectorSource.addFeature(new Feature({ geometry: new Point(fromLonLat([lon, lat])) }))
  pixelLoading.value = true
  try {
    const params = new URLSearchParams({
      day: selectedDay.value,
      lon: lon.toFixed(6),
      lat: lat.toFixed(6),
    })
    pixelSample.value = await api<PixelSample>(
      `/api/thematic-maps/shared/${encodeURIComponent(state.value.share_id)}/point?${params.toString()}`
    )
  } catch {
    pixelSample.value = null
  } finally {
    pixelLoading.value = false
  }
}

function clearPixelSample() {
  pinnedCoord.value = null
  pixelSample.value = null
  pixelLoading.value = false
  inspectorSource.clear()
}

function openInEarthEngine() {
  if (!state.value?.geometry) return
  const payload = {
    aoi: state.value.geometry,
    name: `${indexCode.value} ATLAS AOI`,
    indexType: indexType.value,
    indexCode: indexCode.value,
    startDate: start.value || state.value.start_date || '2026-01-01',
    endDate: end.value || state.value.end_date || '2026-06-30',
  }
  try {
    sessionStorage.setItem('geoharvest_atlas_ee_handoff', JSON.stringify(payload))
  } catch {
    // Ignore storage quota error
  }
  router.push('/earthengine')
}

async function share() {
  if (!state.value) return
  const url = new URL('/maps/' + state.value.share_id, location.origin)
  if (selectedDay.value) url.searchParams.set('date', selectedDay.value)
  shareLinkUrl.value = url.href
  try {
    await navigator.clipboard.writeText(url.href)
    copied.value = true
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => { copied.value = false }, 2200)
  } catch {
    // Share link banner is already displayed for manual copy
  }
}

const tileUrl = computed(() => {
  if (!state.value || !selectedDay.value || !legend.value) return ''
  const style = legend.value
  return (
    '/api/thematic-maps/shared/' +
    state.value.share_id +
    '/tiles/' +
    selectedDay.value +
    '/{z}/{x}/{y}.png?style=' +
    encodeURIComponent([style.low, style.high, ...style.colors].join(','))
  )
})

watch(tileUrl, (url) => raster.setSource(url ? new XYZ({ url, wrapX: false, transition: 0 }) : null))
watch(selectedDay, () => {
  reportProgress()
  if (shareLinkUrl.value && state.value) {
    const url = new URL('/maps/' + state.value.share_id, location.origin)
    if (selectedDay.value) url.searchParams.set('date', selectedDay.value)
    shareLinkUrl.value = url.href
  }
  if (editingLegend.value && selectedDay.value) {
    scope.value = selectedDay.value
    loadLegendForm()
  }
  if (pinnedCoord.value && selectedDay.value) {
    sampleCoordinate(pinnedCoord.value[0], pinnedCoord.value[1])
  }
})
defineExpose({ refresh })

watch(() => props.mapId, () => {
  state.value = null
  selectedDay.value = ''
  editingLegend.value = false
  shareLinkUrl.value = ''
  clearPixelSample()
  vectors.clear()
  raster.setSource(null)
  refresh()
})

onMounted(() => {
  map = new Map({
    target: mapTarget.value,
    layers: [
      baseLayer,
      raster,
      new VectorLayer({
        source: vectors,
        style: new Style({
          stroke: new Stroke({ color: '#8CCBE6', width: 2.5 }),
          fill: new Fill({ color: 'rgba(140, 203, 230, 0.08)' }),
        }),
      }),
      new VectorLayer({
        source: inspectorSource,
        style: new Style({
          image: new CircleStyle({
            radius: 6,
            fill: new Fill({ color: '#8CCBE6' }),
            stroke: new Stroke({ color: '#0F172A', width: 2 }),
          }),
        }),
      }),
    ],
    view: new View({ center: fromLonLat([77.5771, 34.1526]), zoom: 6.5 }),
  })
  map.on('singleclick', (evt) => {
    if (drawing.value || !selectedDay.value || !state.value) return
    const [lon, lat] = toLonLat(evt.coordinate)
    sampleCoordinate(lon, lat)
  })
  refresh()
  loadSavedAoisList()
})

onUnmounted(() => {
  controller.abort()
  clearTimeout(timer)
  clearTimeout(copyTimer)
  map?.dispose()
})
</script>

<style scoped>
.ndsi-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100%;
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
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
}
.tool svg,
.fit svg {
  width: 14px;
  height: 14px;
}
.tool:disabled,
fieldset:disabled .tool {
  opacity: 0.5;
  cursor: not-allowed;
}
.tool[aria-pressed='true'] {
  outline: 2px solid var(--accent-turquoise, #8CCBE6);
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
  color: var(--accent-turquoise, #1E6A8D);
  font-weight: 600;
}
.fit,
.draw-tip,
.inspect-hint,
.pixel-box,
.legend-box {
  position: absolute;
  z-index: 2;
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.22);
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
.inspect-hint {
  right: 12px;
  bottom: 14px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 9px;
  font-size: 11px;
  color: var(--text-secondary);
  pointer-events: none;
}
.pixel-box {
  right: 12px;
  bottom: 14px;
  width: min(230px, 78%);
  padding: 8px 10px;
}
.legend-box {
  left: 12px;
  bottom: 14px;
  width: min(250px, 82%);
  padding: 8px 10px;
  font-size: 11.5px;
  overflow-wrap: anywhere;
}
.ramp {
  height: 8px;
  border-radius: 4px;
  margin: 5px 0 3px;
  border: 1px solid rgba(0, 0, 0, 0.16);
}
.controls {
  display: grid;
  gap: 10px;
  max-height: 48%;
  overflow-y: auto;
  padding: 12px 14px;
  border-top: 1px solid var(--border);
  font-size: 12.5px;
}
.controls label {
  display: grid;
  gap: 2px;
  font-size: 11px;
  color: var(--text-secondary);
}
.controls input:not([type='color']):not([type='checkbox']),
.controls select {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 4px 7px;
  font-size: 12px;
  color: var(--text-primary);
  background: var(--surface-elevated);
}
.controls input[type='number'] {
  width: 72px;
}
.quick-date {
  padding: 4px 7px;
  border-radius: 5px;
  border: 1px solid var(--border);
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, monospace;
  color: var(--text-secondary);
  background: var(--surface-secondary);
  cursor: pointer;
}
.quick-date:hover {
  color: var(--text-primary);
}
.field-label {
  font-size: 12px;
  margin-right: 2px;
}
.legend-form {
  display: grid;
  gap: 8px;
  padding: 10px;
  border-radius: 8px;
}
</style>
