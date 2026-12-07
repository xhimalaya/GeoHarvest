<template>
  <div class="relative w-full h-full select-none overflow-hidden gh-workspace-bg">
    <!-- LAYER 0: Full-Bleed Map Canvas Container -->
    <div ref="mapContainer" class="w-full h-full cursor-crosshair"></div>

    <!-- Hover Scene Tooltip Overlay (tracks cursor directly on canvas) -->
    <div
      v-if="hoveredScene"
      :style="{ left: `${hoverPos.x + 16}px`, top: `${hoverPos.y + 16}px` }"
      class="absolute z-30 pointer-events-none gh-earth-drawer rounded-[8px] p-2 text-[12px] text-white max-w-xs space-y-0.5"
    >
      <div class="font-mono font-semibold text-[#2DD4BF] truncate">{{ hoveredScene.id }}</div>
      <div class="flex items-center space-x-2 text-white/75 font-mono">
        <span v-if="hoveredScene.cloud !== undefined && hoveredScene.cloud !== null">{{ hoveredScene.cloud }}% cloud</span>
        <span v-else-if="harvestStore.discoveryMode === 'toposheet'">Topo Sheet</span>
        <span>&middot; Click to select</span>
      </div>
    </div>

    <!-- Hover Tooltip for Local GeoServer Downloaded Coverage Areas -->
    <div
      v-else-if="hoveredGeoServerArea"
      :style="{ left: `${hoverPos.x + 16}px`, top: `${hoverPos.y + 16}px` }"
      class="absolute z-30 pointer-events-none gh-earth-drawer border-[#38BDF8]/60 rounded-[8px] p-2 text-[11.5px] text-white max-w-[260px] space-y-1"
    >
      <div class="flex items-center justify-between gap-2">
        <span class="flex items-center space-x-1.5 font-semibold text-[#7DD3FC]">
          <span class="w-2 h-2 rounded-full bg-[#38BDF8] shrink-0"></span>
          <span>Local GeoServer</span>
        </span>
        <span class="font-mono text-[10.5px] px-1.5 py-0.2 rounded bg-[#38BDF8]/20 text-[#7DD3FC] shrink-0">
          {{ hoveredGeoServerArea.layerCount }} {{ hoveredGeoServerArea.layerCount === 1 ? 'layer' : 'layers' }}
        </span>
      </div>
      <div class="space-y-0.5 text-white/90 font-mono text-[11px]">
        <div
          v-for="name in hoveredGeoServerArea.layers.slice(0, 3)"
          :key="name"
          class="truncate"
        >
          {{ name }}
        </div>
        <div v-if="hoveredGeoServerArea.layers.length > 3" class="text-[#7DD3FC]/80 text-[10.5px]">
          +{{ hoveredGeoServerArea.layers.length - 3 }} more stored layers
        </div>
      </div>
      <div class="text-[10.5px] font-mono text-white/60">
        {{ hoveredGeoServerArea.bbox[1].toFixed(2) }}&deg;&ndash;{{ hoveredGeoServerArea.bbox[3].toFixed(2) }}&deg;N,
        {{ hoveredGeoServerArea.bbox[0].toFixed(2) }}&deg;&ndash;{{ hoveredGeoServerArea.bbox[2].toFixed(2) }}&deg;E
      </div>
    </div>

    <!-- LAYER 1: Structured 4-Column Non-Overlapping Workspace Shell -->
    <div
      :class="[
        'absolute left-0 right-0 z-20 flex overflow-hidden pointer-events-none',
        props.fullBleedOverlay ? 'top-[52px] bottom-[30px]' : 'inset-0'
      ]"
    >
      <!-- COLUMN 1: Small Left Icon Sidebar (all map & harvest tool icons in one compact rail) -->
      <aside
        v-if="props.showIconSidebar"
        role="toolbar"
        aria-orientation="vertical"
        class="w-[52px] shrink-0 h-full gh-earth-sidebar flex flex-col items-center py-2.5 gap-1.5 pointer-events-auto z-30 overflow-y-auto no-scrollbar"
        aria-label="Map layers and harvest tools"
      >
        <!-- Group 1: Map Layers (Google Maps-style Layer Picker) -->
        <button
          type="button"
          @click="harvestStore.toggleLayersDrawer()"
          :aria-pressed="harvestStore.isLayersDrawerOpen"
          :aria-expanded="harvestStore.isLayersDrawerOpen"
          aria-controls="gh-map-layers-panel"
          aria-label="Map Layers"
          :class="['gh-sidebar-icon-btn', harvestStore.isLayersDrawerOpen ? 'gh-sidebar-icon-btn-active' : '']"
          title="Map Layers — Add or remove layers on map"
        >
          <svg aria-hidden="true" class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75">
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 3L3 8l9 5 9-5-9-5z" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M3 12.5l9 5 9-5" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M3 17l9 5 9-5" />
          </svg>
          <span
            v-if="totalActiveOverlayCount > 0"
            class="absolute -top-1 -right-1 min-w-[16px] h-[16px] px-1 rounded-full bg-[#2DD4BF] text-[#051B1A] font-mono text-[10px] font-bold flex items-center justify-center shadow"
          >
            {{ totalActiveOverlayCount }}
          </span>
        </button>

        <div role="separator" aria-orientation="horizontal" class="w-6 h-px bg-white/15 my-0.5 shrink-0"></div>

        <!-- Group 1B: Satellite Discovery & Discovered Scenes Queue (distinct circular pill style) -->
        <button
          type="button"
          @click="harvestStore.toggleDiscoveryDrawer()"
          :aria-pressed="harvestStore.isDiscoveryDrawerOpen"
          aria-label="Discovery and Satellite Catalogue"
          :class="['gh-sidebar-discover-btn', harvestStore.isDiscoveryDrawerOpen ? 'gh-sidebar-discover-btn-active' : '']"
          title="Discovery & Satellite Catalogue"
        >
          <svg aria-hidden="true" class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <circle cx="11" cy="11" r="6.5" />
            <path stroke-linecap="round" d="M16 16l4.2 4.2" />
            <path stroke-linecap="round" d="M8.4 10.6a2.7 2.7 0 015.2 0" />
            <circle cx="11" cy="11.5" r="1.1" fill="currentColor" stroke="none" />
          </svg>
          <span
            v-if="harvestStore.hasAoi"
            class="absolute top-0 right-0 w-2.5 h-2.5 rounded-full bg-[#2DD4BF] ring-2 ring-[#0A1114]"
          ></span>
        </button>

        <button
          type="button"
          @click="harvestStore.toggleScenesDrawer()"
          :aria-pressed="harvestStore.isScenesDrawerOpen"
          aria-label="Discovered Scenes and Harvest Queue"
          :class="['gh-sidebar-discover-btn', harvestStore.isScenesDrawerOpen ? 'gh-sidebar-discover-btn-active' : '']"
          title="Discovered Scenes & Harvest Queue"
        >
          <svg aria-hidden="true" class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75">
            <rect x="3.5" y="3.5" width="7" height="7" rx="1.5" />
            <rect x="13.5" y="3.5" width="7" height="7" rx="1.5" />
            <rect x="3.5" y="13.5" width="7" height="7" rx="1.5" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M17 13.5v6.5m0 0l-2.4-2.4M17 20l2.4-2.4" />
          </svg>
          <span
            v-if="harvestStore.searchResults.length > 0"
            class="absolute -top-1 -right-1 min-w-[16px] h-[16px] px-1 rounded-full bg-[#F4C553] text-[#1A1204] font-mono text-[10px] font-bold flex items-center justify-center shadow"
          >
            {{ harvestStore.searchResults.length }}
          </span>
        </button>

        <div role="separator" aria-orientation="horizontal" class="w-6 h-px bg-white/15 my-0.5 shrink-0"></div>

        <!-- Group 2: Spatial & AOI Drawing Tools -->
        <button
          type="button"
          @click="startDraw('Box')"
          :class="['gh-sidebar-icon-btn', activeDrawType === 'Box' ? 'gh-sidebar-icon-btn-active' : '']"
          title="Draw Bounding Box AOI"
        >
          <svg class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <rect x="4" y="4" width="16" height="16" rx="2" stroke-dasharray="3.5 2.5" />
          </svg>
        </button>

        <button
          type="button"
          @click="startDraw('Polygon')"
          :class="['gh-sidebar-icon-btn', activeDrawType === 'Polygon' ? 'gh-sidebar-icon-btn-active' : '']"
          title="Draw Polygon AOI"
        >
          <svg class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 3l8 5.5-3 10.5H7L4 8.5 12 3z" />
          </svg>
        </button>

        <button
          type="button"
          @click="startMeasure()"
          :class="[
            'gh-sidebar-icon-btn',
            activeDrawType === 'Measure' || Boolean(activeMeasurement) ? 'gh-sidebar-icon-btn-active' : ''
          ]"
          title="Measure Geodesic Distance"
        >
          <svg class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <line x1="7.5" y1="16.5" x2="16.5" y2="7.5" />
            <circle cx="6" cy="18" r="2.5" fill="currentColor" fill-opacity="0.2" />
            <circle cx="18" cy="6" r="2.5" fill="currentColor" fill-opacity="0.2" />
          </svg>
        </button>

        <button
          type="button"
          @click="harvestStore.triggerMapCommand('UploadAOI')"
          class="gh-sidebar-icon-btn"
          title="Upload GeoJSON / KML Boundary"
        >
          <svg class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2M12 4v11m0-11l-4 4m4-4l4 4" />
          </svg>
        </button>

        <button
          type="button"
          @click="harvestStore.loadLadakhSample()"
          class="gh-sidebar-icon-btn"
          title="Load Ladakh Study AOI Preset"
        >
          <svg class="w-[18px] h-[18px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path stroke-linecap="round" stroke-linejoin="round" d="M3 19l6-11 4 7 3-5 5 9H3z" />
          </svg>
        </button>

        <!-- Group 3: Contextual Active AOI Actions -->
        <template v-if="harvestStore.hasAoi">
          <div class="w-6 h-px bg-white/15 my-0.5 shrink-0"></div>

          <button
            type="button"
            @click="zoomToAoi()"
            class="gh-sidebar-icon-btn"
            title="Fit Map to Active AOI"
          >
            <svg class="w-[17px] h-[17px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
              <path stroke-linecap="round" stroke-linejoin="round" d="M4 8V4h4M20 8V4h-4M4 16v4h4M20 16v4h-4" />
            </svg>
          </button>

          <button
            type="button"
            @click="harvestStore.downloadAoiGeoJson()"
            class="gh-sidebar-icon-btn"
            title="Export Active AOI GeoJSON"
          >
            <svg class="w-[17px] h-[17px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
              <path stroke-linecap="round" stroke-linejoin="round" d="M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2M12 4v11m0 0l-4-4m4 4l4-4" />
            </svg>
          </button>

          <button
            type="button"
            @click="clearAoi()"
            class="gh-sidebar-icon-btn gh-sidebar-icon-btn-danger"
            title="Clear Active AOI"
          >
            <svg class="w-[17px] h-[17px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
              <path stroke-linecap="round" stroke-linejoin="round" d="M4 7h16M10 11v6M14 11v6M6 7l1 13a2 2 0 002 2h6a2 2 0 002-2l1-13M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3" />
            </svg>
          </button>
        </template>

        <div class="flex-1"></div>
        <div class="w-6 h-px bg-white/15 my-0.5 shrink-0"></div>

        <!-- Group 4: Bottom Quick Map Layer Toggles -->
        <button
          type="button"
          @click="toggleImagery()"
          :class="['gh-sidebar-icon-btn', isImageryActive ? 'gh-sidebar-icon-btn-active' : '']"
          :title="isImageryActive ? 'Satellite Imagery Active (Click to switch)' : 'Enable Satellite Imagery'"
        >
          <svg class="w-[17px] h-[17px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <rect x="3" y="5" width="18" height="14" rx="2" />
            <circle cx="8.5" cy="10" r="1.5" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M21 15l-5-5L5 19" />
          </svg>
        </button>

        <button
          type="button"
          @click="harvestStore.showTemperatureRadar = !harvestStore.showTemperatureRadar"
          :class="['gh-sidebar-icon-btn', harvestStore.showTemperatureRadar ? 'gh-sidebar-icon-btn-active' : '']"
          title="Toggle Temperature Radar Layer"
        >
          <svg class="w-[17px] h-[17px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path stroke-linecap="round" stroke-linejoin="round" d="M14 14.76V3.5a2.5 2.5 0 00-5 0v11.26a4.5 4.5 0 105 0z" />
          </svg>
        </button>

        <button
          type="button"
          @click="toggleWeatherInspectionMode()"
          :class="[
            'gh-sidebar-icon-btn',
            harvestStore.showWeatherHud && harvestStore.selectedWeatherPoint ? 'gh-sidebar-icon-btn-active' : ''
          ]"
          title="Point Telemetry & Weather (Click anywhere on map to inspect)"
        >
          <svg class="w-[17px] h-[17px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 3v2m0 14v2m9-9h-2M5 12H3m15.36-6.36l-1.41 1.41M7.05 16.95l-1.41 1.41m12.72 0l-1.41-1.41M7.05 7.05L5.64 5.64" />
            <circle cx="12" cy="12" r="4" />
          </svg>
        </button>

        <button
          type="button"
          @click="harvestStore.showGeoServerCoverage = !harvestStore.showGeoServerCoverage"
          :class="[
            'gh-sidebar-icon-btn',
            harvestStore.showGeoServerCoverage && geoServerCoverageGroups.length > 0
              ? '!border-[#38BDF8]/80 !bg-[#38BDF8]/20 !text-[#7DD3FC]'
              : ''
          ]"
          title="Toggle Local GeoServer Downloaded Coverage Overlay (Sky Blue)"
        >
          <svg class="w-[17px] h-[17px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <rect x="3" y="4" width="18" height="16" rx="2" fill="currentColor" fill-opacity="0.16" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M8 12l2.5 2.5L16 9" />
          </svg>
          <span
            v-if="geoServerCoverageGroups.length > 0"
            class="absolute -top-1 -right-1 min-w-[16px] h-[16px] px-1 rounded-full bg-[#38BDF8] text-[#051B2A] font-mono text-[10px] font-bold flex items-center justify-center shadow"
          >
            {{ geoServerCoverageGroups.length }}
          </span>
        </button>

        <button
          type="button"
          @click="harvestStore.isWmsModalOpen = true"
          :class="['gh-sidebar-icon-btn', harvestStore.activeWmsLayers.length > 0 ? 'gh-sidebar-icon-btn-active' : '']"
          title="Manage OGC WMS Layers"
        >
          <svg class="w-[17px] h-[17px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <rect x="3" y="4" width="18" height="6" rx="1.5" />
            <rect x="3" y="14" width="18" height="6" rx="1.5" />
            <circle cx="7" cy="7" r="1" fill="currentColor" />
            <circle cx="7" cy="17" r="1" fill="currentColor" />
          </svg>
          <span
            v-if="harvestStore.activeWmsLayers.length > 0"
            class="absolute -top-1 -right-1 min-w-[16px] h-[16px] px-1 rounded-full bg-[#2DD4BF] text-[#051B1A] font-mono text-[10px] font-bold flex items-center justify-center shadow"
          >
            {{ harvestStore.activeWmsLayers.length }}
          </span>
        </button>
      </aside>

      <!-- COLUMN 2: Left Panel Dock (Discovery + View/Layers stack vertically without overlap) -->
      <div
        v-if="hasLeftDockContent"
        class="w-[296px] lg:w-[322px] xl:w-[344px] max-w-[calc(100vw-68px)] shrink-0 h-full p-2.5 pr-0 flex flex-col gap-2.5 pointer-events-none overflow-hidden"
      >
        <!-- Discovery Drawer Slot (provided by HarvestView) -->
        <slot name="left-drawer" />

        <!-- Docked Google Maps-Style Map Layers Panel (zero overlap with Discovery or Scenes) -->
        <section
          v-if="harvestStore.isLayersDrawerOpen"
          id="gh-map-layers-panel"
          class="flex-1 min-h-0 flex flex-col rounded-[14px] gh-surface-elevated border gh-border gh-shadow-dialog text-[13px] gh-text-primary overflow-hidden pointer-events-auto"
        >
          <!-- Panel Header -->
          <div class="h-11 px-3.5 border-b gh-divider flex items-center justify-between shrink-0">
            <div class="flex items-center space-x-2 min-w-0">
              <svg aria-hidden="true" class="w-4 h-4 gh-accent shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 3L3 8l9 5 9-5-9-5z" />
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12.5l9 5 9-5" />
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 17l9 5 9-5" />
              </svg>
              <h3 class="font-semibold text-[14px] gh-text-primary truncate">Map Layers</h3>
            </div>
            <div class="flex items-center space-x-1.5 shrink-0">
              <span
                v-if="totalActiveOverlayCount > 0"
                class="px-2 py-0.5 rounded-[6px] text-[11px] font-mono font-semibold gh-selected-bg gh-accent"
              >
                {{ totalActiveOverlayCount }} on
              </span>
              <button
                v-if="totalActiveOverlayCount > 0"
                type="button"
                @click="hideAllMapOverlays()"
                class="px-1.5 py-0.5 rounded-[5px] gh-btn-ghost text-[11px] gh-text-secondary hover:gh-text-primary cursor-pointer"
                title="Turn off all active overlay layers"
              >
                Clear
              </button>
              <button
                type="button"
                @click="harvestStore.toggleLayersDrawer(false)"
                class="p-1 rounded-[6px] gh-btn-ghost cursor-pointer"
                aria-label="Close Map Layers panel"
                title="Close Map Layers"
              >
                <svg aria-hidden="true" class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
          </div>

          <!-- Scrollable Google Maps-Style Content -->
          <div class="flex-1 overflow-y-auto p-3 space-y-3">
            <!-- Section 1: Map Type (Google Maps 3x2 visual cards) -->
            <div class="gh-surface-primary border gh-border rounded-[10px] p-2.5 space-y-2">
              <div class="flex items-center justify-between">
                <span class="gh-label">Map Type</span>
                <span class="text-[11px] font-mono gh-text-secondary truncate max-w-[140px]">
                  {{ activeBasemapMeta.shortLabel }}
                </span>
              </div>

              <div class="grid grid-cols-3 gap-1.5" role="group" aria-label="Map type">
                <button
                  v-for="bm in basemapCards"
                  :key="bm.id"
                  type="button"
                  @click="selectBasemap(bm.id)"
                  :aria-pressed="activeBasemap === bm.id"
                  :title="`${bm.label} — ${bm.description}`"
                  class="gh-gmaps-layer-tile p-1.5 flex flex-col items-center gap-1"
                >
                  <div
                    class="w-full h-10 rounded-[6px] relative overflow-hidden border border-black/15 flex items-center justify-center"
                    :style="{ background: bm.previewBg }"
                  >
                    <svg
                      v-if="bm.id === 'osm'"
                      aria-hidden="true"
                      class="w-full h-full opacity-75"
                      viewBox="0 0 64 40"
                      fill="none"
                    >
                      <path d="M0 14h64M0 28h64M18 0v40M44 0v40" stroke="#ffffff" stroke-width="2.5" />
                      <path d="M8 38L56 4" stroke="#f59e0b" stroke-width="2.2" />
                    </svg>
                    <svg
                      v-else-if="bm.id === 'topo'"
                      aria-hidden="true"
                      class="w-full h-full opacity-75"
                      viewBox="0 0 64 40"
                      fill="none"
                    >
                      <path d="M4 34c10-16 20-16 28-8s18 6 28-14" stroke="#92400e" stroke-width="1.6" />
                      <path d="M4 26c10-12 20-12 28-5s18 4 28-10" stroke="#15803d" stroke-width="1.3" />
                      <path d="M4 18c10-8 20-8 28-2s18 2 28-8" stroke="#65a30d" stroke-width="1.1" />
                    </svg>
                    <svg
                      v-else-if="bm.id === 'satellite'"
                      aria-hidden="true"
                      class="w-full h-full opacity-55"
                      viewBox="0 0 64 40"
                      fill="none"
                    >
                      <path d="M0 30L18 14L34 24L48 10L64 26V40H0Z" fill="#0f3d2e" />
                      <path d="M30 22L48 10L64 22" stroke="#e2e8f0" stroke-width="1.4" stroke-opacity="0.7" />
                    </svg>
                    <svg
                      v-else-if="bm.id === 'gibs'"
                      aria-hidden="true"
                      class="w-full h-full opacity-70"
                      viewBox="0 0 64 40"
                      fill="none"
                    >
                      <circle cx="32" cy="20" r="14" fill="#15803d" fill-opacity="0.55" />
                      <path d="M18 16c6-3 14 2 22-2s10 4 12 6" stroke="#f8fafc" stroke-width="2" stroke-linecap="round" stroke-opacity="0.75" />
                    </svg>
                    <svg
                      v-else
                      aria-hidden="true"
                      class="w-full h-full opacity-45"
                      viewBox="0 0 64 40"
                      fill="none"
                    >
                      <path d="M0 20h64M32 0v40M10 38L54 4" :stroke="bm.id === 'dark' ? '#94a3b8' : '#64748b'" stroke-width="1.4" />
                    </svg>
                    <span
                      v-if="activeBasemap === bm.id"
                      class="absolute top-1 right-1 w-4 h-4 rounded-full bg-[#14b8a6] text-white flex items-center justify-center shadow"
                    >
                      <svg aria-hidden="true" class="w-2.5 h-2.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7" />
                      </svg>
                    </span>
                  </div>
                  <span
                    :class="[
                      'text-[11px] leading-tight font-medium truncate w-full',
                      activeBasemap === bm.id ? 'gh-accent font-semibold' : 'gh-text-primary'
                    ]"
                  >
                    {{ bm.tileLabel }}
                  </span>
                </button>
              </div>
            </div>

            <!-- Section 2: Map Details (Google Maps 1-click Add / Remove Layer Grid) -->
            <div class="gh-surface-primary border gh-border rounded-[10px] p-2.5 space-y-2">
              <div class="flex items-center justify-between">
                <span class="gh-label">Map Details</span>
                <span class="text-[11px] gh-text-muted">Click to add / remove</span>
              </div>

              <div class="grid grid-cols-3 gap-1.5" role="group" aria-label="Map overlay details">
                <!-- 1. Local GeoServer Downloaded Coverage -->
                <button
                  type="button"
                  @click="harvestStore.showGeoServerCoverage = !harvestStore.showGeoServerCoverage"
                  :aria-pressed="harvestStore.showGeoServerCoverage"
                  class="gh-gmaps-layer-tile gh-gmaps-layer-tile-sky px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle Local GeoServer downloaded coverage areas (Sky Blue)"
                >
                  <span
                    v-if="geoServerCoverageGroups.length > 0"
                    class="absolute top-1 right-1 px-1 rounded text-[9.5px] font-mono font-bold bg-[#38BDF8]/20 text-[#38BDF8]"
                  >
                    {{ geoServerCoverageGroups.length }}
                  </span>
                  <svg aria-hidden="true" class="w-4 h-4 text-[#38BDF8]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <rect x="3" y="4" width="18" height="16" rx="2" fill="currentColor" fill-opacity="0.14" />
                    <path stroke-linecap="round" stroke-linejoin="round" d="M8 12l2.5 2.5L16 9" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Downloaded</span>
                </button>

                <!-- 2. Labels & Boundaries -->
                <button
                  type="button"
                  @click="harvestStore.showBoundariesLabels = !harvestStore.showBoundariesLabels"
                  :aria-pressed="harvestStore.showBoundariesLabels"
                  class="gh-gmaps-layer-tile px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle place labels and administrative boundaries"
                >
                  <svg aria-hidden="true" class="w-4 h-4 gh-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M4 7h10M4 12h16M4 17h8" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Labels</span>
                </button>

                <!-- 3. Terrain Hillshade -->
                <button
                  type="button"
                  @click="harvestStore.showHillshade = !harvestStore.showHillshade"
                  :aria-pressed="harvestStore.showHillshade"
                  class="gh-gmaps-layer-tile px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle terrain hillshade relief"
                >
                  <svg aria-hidden="true" class="w-4 h-4 gh-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M3 19l6-11 4 7 3-5 5 9H3z" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Terrain</span>
                </button>

                <!-- 4. Coordinate Grid -->
                <button
                  type="button"
                  @click="harvestStore.showGraticule = !harvestStore.showGraticule"
                  :aria-pressed="harvestStore.showGraticule"
                  class="gh-gmaps-layer-tile px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle latitude/longitude graticule grid"
                >
                  <svg aria-hidden="true" class="w-4 h-4 gh-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                    <rect x="3" y="3" width="18" height="18" rx="2" />
                    <path d="M9 3v18M15 3v18M3 9h18M3 15h18" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Grid</span>
                </button>

                <!-- 5. Temperature Radar -->
                <button
                  type="button"
                  @click="harvestStore.showTemperatureRadar = !harvestStore.showTemperatureRadar"
                  :aria-pressed="harvestStore.showTemperatureRadar"
                  class="gh-gmaps-layer-tile px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle surface temperature radar overlay"
                >
                  <svg aria-hidden="true" class="w-4 h-4 gh-warning" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M14 14.76V3.5a2.5 2.5 0 00-5 0v11.26a4.5 4.5 0 105 0z" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Thermal</span>
                </button>

                <!-- 6. Cloud Cover Mask -->
                <button
                  type="button"
                  @click="harvestStore.showCloudCoverMap = !harvestStore.showCloudCoverMap"
                  :aria-pressed="harvestStore.showCloudCoverMap"
                  class="gh-gmaps-layer-tile px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle NASA GIBS daily cloud cover mask"
                >
                  <svg aria-hidden="true" class="w-4 h-4 gh-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M6.5 18h11a4 4 0 00.9-7.9A5.5 5.5 0 007.8 8.3 3.8 3.8 0 006.5 18z" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Clouds</span>
                </button>

                <!-- 7. Scene Imagery -->
                <button
                  type="button"
                  @click="harvestStore.showSatelliteImagery = !harvestStore.showSatelliteImagery"
                  :aria-pressed="harvestStore.showSatelliteImagery"
                  class="gh-gmaps-layer-tile px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle discovered satellite true-color thumbnails on map"
                >
                  <svg aria-hidden="true" class="w-4 h-4 gh-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <rect x="3" y="5" width="18" height="14" rx="2" />
                    <circle cx="8.5" cy="10" r="1.5" />
                    <path stroke-linecap="round" stroke-linejoin="round" d="M21 15l-5-5L5 19" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Scenes</span>
                </button>

                <!-- 8. Footprint Outlines -->
                <button
                  type="button"
                  @click="harvestStore.showFootprintOutlines = !harvestStore.showFootprintOutlines"
                  :aria-pressed="harvestStore.showFootprintOutlines"
                  class="gh-gmaps-layer-tile px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle discovered scene footprint outlines"
                >
                  <svg aria-hidden="true" class="w-4 h-4 gh-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <rect x="4" y="4" width="16" height="16" rx="2" stroke-dasharray="3.5 2.5" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Outlines</span>
                </button>

                <!-- 9. Point Weather HUD -->
                <button
                  type="button"
                  @click="harvestStore.showWeatherHud = !harvestStore.showWeatherHud"
                  :aria-pressed="harvestStore.showWeatherHud"
                  class="gh-gmaps-layer-tile px-1.5 py-2 flex flex-col items-center gap-1"
                  title="Toggle click-to-inspect weather telemetry HUD"
                >
                  <svg aria-hidden="true" class="w-4 h-4 gh-warning" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <circle cx="12" cy="12" r="4" />
                    <path stroke-linecap="round" d="M12 3v2m0 14v2m9-9h-2M5 12H3m15.36-6.36l-1.41 1.41M7.05 16.95l-1.41 1.41m12.72 0l-1.41-1.41M7.05 7.05L5.64 5.64" />
                  </svg>
                  <span class="text-[11px] font-medium leading-tight gh-text-primary">Weather</span>
                </button>
              </div>
            </div>

            <!-- Section 3: Added Map Layers & Quick Add / Remove Catalog (WMS & GeoServer) -->
            <div class="gh-surface-primary border gh-border rounded-[10px] p-2.5 space-y-2">
              <div class="flex items-center justify-between pb-1.5 border-b gh-divider">
                <div class="flex items-center space-x-1.5 min-w-0">
                  <span class="gh-label truncate">Added Layers</span>
                  <span
                    v-if="harvestStore.activeWmsLayers.length > 0"
                    class="px-1.5 py-0.2 rounded-[4px] text-[10.5px] font-mono gh-selected-bg gh-accent font-semibold"
                  >
                    {{ harvestStore.activeWmsLayers.length }}
                  </span>
                </div>
                <button
                  type="button"
                  @click="harvestStore.isWmsModalOpen = true"
                  class="px-2 py-0.5 rounded-[6px] gh-btn-primary text-[11px] font-medium cursor-pointer shrink-0"
                >
                  + Custom WMS
                </button>
              </div>

              <!-- Workflow Raster Layer (if present) -->
              <label
                v-if="rasterLayer"
                class="flex items-center justify-between gap-2 gh-surface-secondary border gh-border rounded-[7px] px-2.5 py-2 cursor-pointer"
              >
                <span class="text-[12px] font-medium truncate">{{ rasterLayer.name }}</span>
                <input v-model="rasterVisible" type="checkbox" aria-label="Show workflow raster" class="rounded cursor-pointer w-3.5 h-3.5" />
              </label>

              <!-- Active Added WMS Layers -->
              <div v-if="harvestStore.activeWmsLayers.length > 0" class="space-y-1.5">
                <div
                  v-for="wms in harvestStore.activeWmsLayers"
                  :key="wms.id"
                  class="p-2 rounded-[7px] gh-surface-secondary border gh-border space-y-1.5"
                >
                  <div class="flex items-center justify-between gap-1.5">
                    <label class="flex items-center space-x-2 min-w-0 flex-1 cursor-pointer">
                      <input
                        type="checkbox"
                        :checked="wms.visible"
                        @change="harvestStore.toggleWmsLayer(wms.id)"
                        class="rounded cursor-pointer w-3.5 h-3.5 shrink-0"
                      />
                      <span class="text-[12px] font-medium gh-text-primary truncate" :title="wms.title">
                        {{ wms.title }}
                      </span>
                    </label>
                    <div class="flex items-center space-x-1 shrink-0">
                      <button
                        type="button"
                        @click="expandedWmsLegendId = expandedWmsLegendId === wms.id ? null : wms.id"
                        :aria-expanded="expandedWmsLegendId === wms.id"
                        :class="[
                          'px-1.5 py-0.5 rounded-[5px] text-[10.5px] font-medium cursor-pointer flex items-center gap-1',
                          expandedWmsLegendId === wms.id ? 'gh-btn-primary' : 'gh-btn-secondary'
                        ]"
                        :title="`Edit legend and colors for ${wms.title}`"
                      >
                        <span
                          class="w-2 h-2 rounded-full gh-legend-swatch border border-black/20"
                          :style="{ background: wms.legend?.stops?.[0]?.color || '#2DD4BF' }"
                        ></span>
                        <span>Legend</span>
                      </button>
                      <button
                        v-if="wms.bbox && wms.bbox.length === 4"
                        type="button"
                        @click="fitMapToBBox(wms.bbox)"
                        class="px-1.5 py-0.5 rounded-[5px] gh-btn-secondary text-[10.5px] font-mono cursor-pointer"
                        title="Zoom to layer extent"
                      >
                        Zoom
                      </button>
                      <button
                        type="button"
                        @click="harvestStore.removeWmsLayer(wms.id)"
                        class="px-1.5 py-0.5 rounded-[5px] gh-btn-ghost gh-error text-[11px] font-semibold cursor-pointer"
                        :aria-label="`Remove ${wms.title}`"
                        title="Remove layer from map"
                      >
                        &times;
                      </button>
                    </div>
                  </div>

                  <div v-if="wms.visible" class="flex items-center space-x-2">
                    <span class="text-[10.5px] gh-text-secondary">Opacity</span>
                    <input
                      v-model.number="wms.opacity"
                      type="range"
                      min="0.1"
                      max="1.0"
                      step="0.05"
                      class="flex-1 cursor-pointer h-1 rounded"
                      :aria-label="`Opacity for ${wms.title}`"
                    />
                    <span class="text-[10.5px] font-mono gh-text-primary w-8 text-right">
                      {{ Math.round(wms.opacity * 100) }}%
                    </span>
                  </div>

                  <!-- Inline Manual Legend & Color Editor for this WMS Layer -->
                  <div
                    v-if="expandedWmsLegendId === wms.id && wms.legend"
                    class="mt-1.5 pt-2 border-t gh-divider space-y-2 text-[11px]"
                  >
                    <div class="flex items-center justify-between gap-2">
                      <label class="flex items-center gap-1.5 cursor-pointer">
                        <input
                          v-model="wms.legend.enabled"
                          type="checkbox"
                          class="rounded cursor-pointer w-3.5 h-3.5"
                        />
                        <span class="font-medium gh-text-primary">Show on map legend</span>
                      </label>
                      <button
                        type="button"
                        @click="harvestStore.resetWmsLegend(wms.id)"
                        class="text-[10.5px] gh-text-muted hover:gh-text-primary underline cursor-pointer"
                      >
                        Reset
                      </button>
                    </div>

                    <!-- Apply legend colors directly to map tiles -->
                    <label class="flex items-center justify-between gap-2 px-2 py-1.5 rounded-[6px] gh-surface-primary border gh-border cursor-pointer">
                      <div class="min-w-0">
                        <div class="font-medium gh-text-primary leading-tight">Apply legend colors to map</div>
                        <div class="text-[10px] gh-text-muted">Recolors WMS tiles live using your palette</div>
                      </div>
                      <input
                        v-model="wms.legend.applyColorToMap"
                        type="checkbox"
                        class="rounded cursor-pointer w-3.5 h-3.5 shrink-0"
                      />
                    </label>

                    <!-- Legend Title & Unit -->
                    <div class="grid grid-cols-3 gap-1.5">
                      <div class="col-span-2">
                        <label :for="`wms-leg-title-${wms.id}`" class="block text-[10px] gh-text-muted mb-0.5">Legend Title</label>
                        <input
                          :id="`wms-leg-title-${wms.id}`"
                          v-model="wms.legend.title"
                          type="text"
                          class="w-full gh-input px-2 py-1 text-[11px]"
                          placeholder="Legend title"
                        />
                      </div>
                      <div>
                        <label :for="`wms-leg-unit-${wms.id}`" class="block text-[10px] gh-text-muted mb-0.5">Unit</label>
                        <input
                          :id="`wms-leg-unit-${wms.id}`"
                          v-model="wms.legend.unit"
                          type="text"
                          class="w-full gh-input px-2 py-1 text-[11px] font-mono"
                          placeholder="m, °C"
                        />
                      </div>
                    </div>

                    <!-- Legend Mode (Gradient vs Discrete Classes) -->
                    <div class="grid grid-cols-2 gap-1 p-0.5 gh-surface-primary rounded-[6px] border gh-border text-[10.5px]">
                      <button
                        type="button"
                        @click="wms.legend.mode = 'gradient'"
                        :aria-pressed="wms.legend.mode === 'gradient'"
                        :class="[
                          'py-1 rounded-[4px] font-medium cursor-pointer text-center',
                          wms.legend.mode === 'gradient' ? 'gh-surface-elevated gh-accent font-semibold' : 'gh-text-secondary'
                        ]"
                      >
                        Gradient Ramp
                      </button>
                      <button
                        type="button"
                        @click="wms.legend.mode = 'discrete'"
                        :aria-pressed="wms.legend.mode === 'discrete'"
                        :class="[
                          'py-1 rounded-[4px] font-medium cursor-pointer text-center',
                          wms.legend.mode === 'discrete' ? 'gh-surface-elevated gh-accent font-semibold' : 'gh-text-secondary'
                        ]"
                      >
                        Discrete Classes
                      </button>
                    </div>

                    <!-- Quick Color Palette Presets -->
                    <div class="space-y-1">
                      <span class="block text-[10px] gh-text-muted">Quick Color Palettes</span>
                      <div class="grid grid-cols-2 gap-1">
                        <button
                          v-for="pal in legendColorPalettes"
                          :key="pal.name"
                          type="button"
                          @click="harvestStore.applyPaletteToWmsLegend(wms.id, pal.colors)"
                          class="px-1.5 py-1 rounded-[6px] gh-surface-primary border gh-border hover:border-[#2DD4BF]/60 flex items-center gap-1.5 text-left cursor-pointer"
                          :title="`Apply ${pal.name} palette`"
                        >
                          <span
                            class="w-8 h-2.5 rounded-[3px] gh-legend-bar shrink-0 border border-black/15"
                            :style="{ background: `linear-gradient(to right, ${pal.colors.join(', ')})` }"
                          ></span>
                          <span class="text-[10.5px] gh-text-primary truncate">{{ pal.name }}</span>
                        </button>
                      </div>
                    </div>

                    <!-- Live Gradient Preview -->
                    <div v-if="wms.legend.mode === 'gradient' && wms.legend.stops.length >= 2" class="space-y-0.5">
                      <div
                        class="h-2.5 w-full rounded-[4px] gh-legend-bar border border-black/15"
                        :style="{ background: buildGradientCss(wms.legend.stops) }"
                      ></div>
                    </div>

                    <!-- Manual Legend Stops / Classes -->
                    <div class="space-y-1">
                      <div class="flex items-center justify-between">
                        <span class="text-[10px] gh-text-muted">
                          {{ wms.legend.mode === 'gradient' ? 'Color Stops' : 'Legend Classes' }} ({{ wms.legend.stops.length }})
                        </span>
                        <button
                          type="button"
                          @click="harvestStore.addWmsLegendStop(wms.id)"
                          :disabled="wms.legend.stops.length >= 12"
                          class="text-[10.5px] font-medium gh-accent hover:underline cursor-pointer disabled:opacity-40"
                        >
                          + Add {{ wms.legend.mode === 'gradient' ? 'Stop' : 'Class' }}
                        </button>
                      </div>
                      <div class="space-y-1 max-h-36 overflow-y-auto pr-0.5">
                        <div
                          v-for="(stop, sIdx) in wms.legend.stops"
                          :key="stop.id"
                          class="flex items-center gap-1.5"
                        >
                          <input
                            v-model="stop.color"
                            type="color"
                            class="gh-color-swatch-input"
                            :aria-label="`Color for stop ${sIdx + 1}`"
                          />
                          <input
                            v-model="stop.label"
                            type="text"
                            class="flex-1 min-w-0 gh-input px-2 py-0.5 text-[11px]"
                            :placeholder="`Label ${sIdx + 1}`"
                            :aria-label="`Label for stop ${sIdx + 1}`"
                          />
                          <button
                            type="button"
                            @click="harvestStore.removeWmsLegendStop(wms.id, stop.id)"
                            :disabled="wms.legend.stops.length <= (wms.legend.mode === 'gradient' ? 2 : 1)"
                            class="px-1.5 py-0.5 rounded-[4px] gh-btn-ghost gh-error text-[11px] cursor-pointer disabled:opacity-30"
                            :aria-label="`Remove stop ${sIdx + 1}`"
                            title="Remove stop"
                          >
                            &times;
                          </button>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
              <p v-else-if="!rasterLayer" class="text-[11.5px] gh-text-muted">
                No custom WMS layers added yet. Pick one below or add a URL.
              </p>

              <!-- Quick-Add / Remove Preset & Local GeoServer Layers -->
              <div class="pt-1.5 border-t gh-divider space-y-2">
                <button
                  type="button"
                  @click="showQuickAddCatalog = !showQuickAddCatalog"
                  :aria-expanded="showQuickAddCatalog"
                  class="w-full flex items-center justify-between text-[11.5px] font-semibold gh-text-secondary hover:gh-text-primary cursor-pointer"
                >
                  <span>Quick Add / Remove Catalog ({{ quickLayerItems.length }})</span>
                  <svg
                    aria-hidden="true"
                    :class="['w-3.5 h-3.5 transition-transform', showQuickAddCatalog ? 'rotate-180' : '']"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                  </svg>
                </button>

                <div v-if="showQuickAddCatalog" class="space-y-1.5">
                  <div class="grid grid-cols-3 gap-1 p-0.5 gh-surface-secondary rounded-[6px] border gh-border text-[10.5px]">
                    <button
                      type="button"
                      @click="quickLayerFilter = 'curated'"
                      :aria-pressed="quickLayerFilter === 'curated'"
                      :class="[
                        'py-0.5 rounded-[4px] font-medium cursor-pointer text-center',
                        quickLayerFilter === 'curated' ? 'gh-surface-elevated gh-accent font-semibold' : 'gh-text-secondary hover:gh-text-primary'
                      ]"
                    >
                      Curated ({{ curatedQuickLayerCount }})
                    </button>
                    <button
                      type="button"
                      @click="quickLayerFilter = 'geoserver'"
                      :aria-pressed="quickLayerFilter === 'geoserver'"
                      :class="[
                        'py-0.5 rounded-[4px] font-medium cursor-pointer text-center',
                        quickLayerFilter === 'geoserver' ? 'gh-surface-elevated text-[#38BDF8] font-semibold' : 'gh-text-secondary hover:gh-text-primary'
                      ]"
                    >
                      GeoServer ({{ geoServerQuickLayerCount }})
                    </button>
                    <button
                      type="button"
                      @click="quickLayerFilter = 'all'"
                      :aria-pressed="quickLayerFilter === 'all'"
                      :class="[
                        'py-0.5 rounded-[4px] font-medium cursor-pointer text-center',
                        quickLayerFilter === 'all' ? 'gh-surface-elevated gh-accent font-semibold' : 'gh-text-secondary hover:gh-text-primary'
                      ]"
                    >
                      All ({{ quickLayerItems.length }})
                    </button>
                  </div>

                  <input
                    v-model="quickLayerSearch"
                    type="text"
                    placeholder="Filter WMS & GeoServer layers..."
                    aria-label="Filter WMS and GeoServer layers"
                    class="w-full gh-input px-2.5 py-1 text-[11.5px]"
                  />

                  <div v-if="isLoadingQuickPresets" class="text-[11.5px] gh-text-muted py-2 text-center">
                    Loading available layers...
                  </div>
                  <div v-else class="max-h-44 overflow-y-auto space-y-1 pr-0.5">
                    <div
                      v-for="item in filteredQuickLayerItems"
                      :key="item.id"
                      class="px-2 py-1.5 rounded-[7px] gh-surface-secondary border gh-border flex items-center justify-between gap-2"
                    >
                      <div class="min-w-0 flex-1">
                        <div class="text-[11.5px] font-medium gh-text-primary truncate" :title="item.title">
                          {{ item.title }}
                        </div>
                        <div class="text-[10px] font-mono gh-text-muted truncate">
                          {{ item.provider }}
                        </div>
                      </div>
                      <button
                        type="button"
                        @click="toggleQuickWmsLayer(item)"
                        :aria-pressed="isQuickLayerAdded(item)"
                        :class="[
                          'px-2 py-0.5 rounded-[5px] text-[11px] font-medium shrink-0 cursor-pointer',
                          isQuickLayerAdded(item)
                            ? 'gh-btn-secondary gh-error border-rose-500/40'
                            : 'gh-btn-primary'
                        ]"
                      >
                        {{ isQuickLayerAdded(item) ? 'Remove' : '+ Add' }}
                      </button>
                    </div>
                    <p v-if="filteredQuickLayerItems.length === 0" class="text-[11.5px] gh-text-muted py-2 text-center">
                      No matching layers.
                    </p>
                  </div>
                </div>
              </div>
            </div>

            <!-- Section 3.5: Layer Legends & Colors Customization -->
            <div id="gh-layer-legends-editor" class="gh-surface-primary border gh-border rounded-[10px] p-2.5 space-y-2">
              <div class="flex items-center justify-between gap-2">
                <button
                  type="button"
                  @click="showLayerLegendsEditor = !showLayerLegendsEditor"
                  :aria-expanded="showLayerLegendsEditor"
                  class="flex items-center gap-1.5 text-left cursor-pointer min-w-0 flex-1"
                >
                  <span class="gh-label truncate">Layer Legends &amp; Colors</span>
                  <svg
                    aria-hidden="true"
                    :class="['w-3.5 h-3.5 gh-text-secondary shrink-0 transition-transform', showLayerLegendsEditor ? 'rotate-180' : '']"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                  </svg>
                </button>
                <div class="flex items-center gap-2 shrink-0">
                  <label class="flex items-center gap-1 text-[10.5px] gh-text-secondary cursor-pointer">
                    <input
                      v-model="harvestStore.showMapLegend"
                      type="checkbox"
                      class="rounded cursor-pointer w-3.5 h-3.5"
                    />
                    <span>Show</span>
                  </label>
                  <button
                    type="button"
                    @click="harvestStore.resetLayerLegends()"
                    class="text-[10.5px] gh-text-muted hover:gh-text-primary underline cursor-pointer"
                    title="Reset all layer legends and colors to defaults"
                  >
                    Reset
                  </button>
                </div>
              </div>

              <div v-if="showLayerLegendsEditor" class="space-y-2 pt-1.5 border-t gh-divider">
                <!-- Editable Vector / Map Overlay Legend Colors & Labels (live-updates map) -->
                <div class="space-y-1.5">
                  <div
                    v-for="entry in vectorLegendEditorRows"
                    :key="entry.key"
                    class="flex items-center gap-1.5"
                  >
                    <input
                      v-model="harvestStore.layerLegends[entry.key].showInLegend"
                      type="checkbox"
                      class="rounded cursor-pointer w-3.5 h-3.5 shrink-0"
                      :aria-label="`Show ${entry.fallback} in map legend`"
                      title="Show in map legend"
                    />
                    <input
                      v-model="harvestStore.layerLegends[entry.key].color"
                      type="color"
                      class="gh-color-swatch-input"
                      :aria-label="`Color for ${entry.fallback}`"
                      :title="`Change color for ${entry.fallback}`"
                    />
                    <input
                      v-model="harvestStore.layerLegends[entry.key].label"
                      type="text"
                      class="flex-1 min-w-0 gh-input px-2 py-0.5 text-[11px]"
                      :placeholder="entry.fallback"
                      :aria-label="`Legend label for ${entry.fallback}`"
                    />
                  </div>
                </div>

                <!-- Editable Thermal Radar Legend Stops -->
                <div class="pt-1.5 border-t gh-divider space-y-1.5">
                  <div class="flex items-center justify-between gap-2">
                    <label class="flex items-center gap-1.5 text-[11px] font-medium gh-text-primary cursor-pointer">
                      <input
                        v-model="harvestStore.layerLegends.thermal.showInLegend"
                        type="checkbox"
                        class="rounded cursor-pointer w-3.5 h-3.5"
                      />
                      <span>Thermal Legend</span>
                    </label>
                    <button
                      type="button"
                      @click="harvestStore.addRampLegendStop('thermal')"
                      :disabled="harvestStore.layerLegends.thermal.stops.length >= 10"
                      class="text-[10.5px] gh-accent hover:underline cursor-pointer disabled:opacity-40"
                    >
                      + Stop
                    </button>
                  </div>
                  <div
                    class="h-2 w-full rounded-[3px] gh-legend-bar border border-black/15"
                    :style="{ background: buildGradientCss(harvestStore.layerLegends.thermal.stops) }"
                  ></div>
                  <div class="grid grid-cols-2 gap-1">
                    <div
                      v-for="(stop, idx) in harvestStore.layerLegends.thermal.stops"
                      :key="stop.id"
                      class="flex items-center gap-1"
                    >
                      <input
                        v-model="stop.color"
                        type="color"
                        class="gh-color-swatch-input"
                        :aria-label="`Thermal stop ${idx + 1} color`"
                      />
                      <input
                        v-model="stop.label"
                        type="text"
                        class="flex-1 min-w-0 gh-input px-1.5 py-0.5 text-[10.5px] font-mono"
                        :aria-label="`Thermal stop ${idx + 1} label`"
                      />
                      <button
                        v-if="harvestStore.layerLegends.thermal.stops.length > 2"
                        type="button"
                        @click="harvestStore.removeRampLegendStop('thermal', stop.id)"
                        class="px-1 gh-btn-ghost gh-error text-[10.5px] cursor-pointer"
                        :aria-label="`Remove thermal stop ${idx + 1}`"
                      >
                        &times;
                      </button>
                    </div>
                  </div>
                </div>

                <!-- Editable Cloud Cover Legend Stops -->
                <div class="pt-1.5 border-t gh-divider space-y-1.5">
                  <div class="flex items-center justify-between gap-2">
                    <label class="flex items-center gap-1.5 text-[11px] font-medium gh-text-primary cursor-pointer">
                      <input
                        v-model="harvestStore.layerLegends.clouds.showInLegend"
                        type="checkbox"
                        class="rounded cursor-pointer w-3.5 h-3.5"
                      />
                      <span>Cloud Cover Legend</span>
                    </label>
                    <button
                      type="button"
                      @click="harvestStore.addRampLegendStop('clouds')"
                      :disabled="harvestStore.layerLegends.clouds.stops.length >= 10"
                      class="text-[10.5px] gh-accent hover:underline cursor-pointer disabled:opacity-40"
                    >
                      + Stop
                    </button>
                  </div>
                  <div
                    class="h-2 w-full rounded-[3px] gh-legend-bar border border-black/15"
                    :style="{ background: buildGradientCss(harvestStore.layerLegends.clouds.stops) }"
                  ></div>
                  <div class="grid grid-cols-2 gap-1">
                    <div
                      v-for="(stop, idx) in harvestStore.layerLegends.clouds.stops"
                      :key="stop.id"
                      class="flex items-center gap-1"
                    >
                      <input
                        v-model="stop.color"
                        type="color"
                        class="gh-color-swatch-input"
                        :aria-label="`Cloud stop ${idx + 1} color`"
                      />
                      <input
                        v-model="stop.label"
                        type="text"
                        class="flex-1 min-w-0 gh-input px-1.5 py-0.5 text-[10.5px] font-mono"
                        :aria-label="`Cloud stop ${idx + 1} label`"
                      />
                      <button
                        v-if="harvestStore.layerLegends.clouds.stops.length > 2"
                        type="button"
                        @click="harvestStore.removeRampLegendStop('clouds', stop.id)"
                        class="px-1 gh-btn-ghost gh-error text-[10.5px] cursor-pointer"
                        :aria-label="`Remove cloud stop ${idx + 1}`"
                      >
                        &times;
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <!-- Section 4: Contextual Fine-Tuning for Active Detail Overlays -->
            <!-- 4A. Local GeoServer Areas (when Downloaded overlay is ON) -->
            <div v-if="harvestStore.showGeoServerCoverage" class="gh-surface-primary border gh-border rounded-[10px] p-2.5 space-y-2">
              <div class="flex items-center justify-between pb-1 border-b gh-divider">
                <div class="flex items-center space-x-1.5 min-w-0">
                  <input
                    v-model="harvestStore.layerLegends.geoserver.color"
                    type="color"
                    class="gh-color-swatch-input"
                    aria-label="Local GeoServer downloaded overlay color"
                    title="Change Downloaded Areas color"
                  />
                  <span class="gh-label truncate">Local GeoServer Areas</span>
                </div>
                <div class="flex items-center space-x-1 shrink-0">
                  <span class="text-[11px] font-mono text-[#38BDF8] font-semibold">
                    {{ geoServerCoverageGroups.length }} {{ geoServerCoverageGroups.length === 1 ? 'area' : 'areas' }}
                  </span>
                  <button
                    type="button"
                    @click="harvestStore.fetchGeoServerLayers()"
                    :disabled="harvestStore.isLoadingGeoServerLayers"
                    class="p-1 rounded-[5px] gh-btn-ghost cursor-pointer"
                    aria-label="Refresh local GeoServer areas"
                    title="Refresh local GeoServer downloaded coverage"
                  >
                    <svg
                      aria-hidden="true"
                      :class="['w-3.5 h-3.5', harvestStore.isLoadingGeoServerLayers ? 'animate-spin' : '']"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                    </svg>
                  </button>
                </div>
              </div>

              <div class="flex items-center space-x-2">
                <span class="text-[11px] gh-text-secondary">Opacity</span>
                <input
                  v-model.number="harvestStore.geoServerCoverageOpacity"
                  type="range"
                  min="0.2"
                  max="1.0"
                  step="0.05"
                  aria-label="Local GeoServer overlay opacity"
                  class="flex-1 cursor-pointer h-1.5 rounded"
                />
                <span class="text-[11px] font-mono gh-text-primary font-semibold w-8 text-right">
                  {{ Math.round(harvestStore.geoServerCoverageOpacity * 100) }}%
                </span>
              </div>

              <div
                v-if="geoServerCoverageGroups.length > 0"
                class="space-y-1 max-h-28 overflow-y-auto pt-1 border-t gh-divider"
              >
                <button
                  v-for="area in geoServerCoverageGroups"
                  :key="area.id"
                  type="button"
                  @click="fitMapToBBox(area.bbox)"
                  class="w-full px-2 py-1 rounded-[6px] gh-surface-secondary hover:border-[#38BDF8]/60 border border-transparent flex items-center justify-between gap-2 text-left transition-colors cursor-pointer"
                  title="Zoom to downloaded GeoServer area"
                >
                  <span class="text-[11px] font-mono gh-text-primary truncate">{{ area.label }}</span>
                  <span class="text-[10px] font-mono px-1.5 py-0.2 rounded bg-[#38BDF8]/15 text-[#38BDF8] font-semibold shrink-0">
                    {{ area.layerCount }}L
                  </span>
                </button>
              </div>
              <p v-else class="text-[11px] gh-text-muted">
                No GeoServer layers with geographic bounds found yet.
              </p>
            </div>

            <!-- 4B. Scene Imagery Options (when Scenes overlay is ON) -->
            <div v-if="harvestStore.showSatelliteImagery" class="gh-surface-primary border gh-border rounded-[10px] p-2.5 space-y-2">
              <div class="flex items-center justify-between">
                <span class="gh-label">Scene Imagery Options</span>
                <span class="text-[11px] font-mono gh-accent">{{ renderedImageryCount }} active</span>
              </div>
              <div class="grid grid-cols-2 gap-1 p-0.5 gh-surface-secondary rounded-[6px] border gh-border text-[11.5px]">
                <button
                  type="button"
                  @click="harvestStore.satelliteImageryMode = 'selected'"
                  :class="[
                    'py-1 rounded-[5px] font-medium transition-colors text-center cursor-pointer',
                    harvestStore.satelliteImageryMode === 'selected'
                      ? 'gh-surface-elevated gh-accent font-semibold'
                      : 'gh-text-secondary hover:gh-text-primary'
                  ]"
                >
                  Selected ({{ harvestStore.selectedSceneIds.size }})
                </button>
                <button
                  type="button"
                  @click="harvestStore.satelliteImageryMode = 'all'"
                  :class="[
                    'py-1 rounded-[5px] font-medium transition-colors text-center cursor-pointer',
                    harvestStore.satelliteImageryMode === 'all'
                      ? 'gh-surface-elevated gh-accent font-semibold'
                      : 'gh-text-secondary hover:gh-text-primary'
                  ]"
                >
                  All ({{ harvestStore.searchResults.length }})
                </button>
              </div>
              <div class="flex items-center space-x-2">
                <span class="text-[11px] gh-text-secondary">Opacity</span>
                <input
                  v-model.number="harvestStore.satelliteImageryOpacity"
                  type="range"
                  min="0.1"
                  max="1.0"
                  step="0.05"
                  aria-label="Scene imagery opacity"
                  class="flex-1 cursor-pointer h-1.5 rounded"
                />
                <span class="text-[11px] font-mono gh-text-primary font-semibold w-8 text-right">
                  {{ Math.round(harvestStore.satelliteImageryOpacity * 100) }}%
                </span>
              </div>
            </div>

            <!-- 4C. Thermal & Cloud Options (when Thermal or Clouds is ON) -->
            <div v-if="harvestStore.showTemperatureRadar || harvestStore.showCloudCoverMap" class="gh-surface-primary border gh-border rounded-[10px] p-2.5 space-y-2">
              <span class="gh-label block">Atmosphere Opacity</span>
              <template v-if="harvestStore.showTemperatureRadar">
                <div class="grid grid-cols-2 gap-1 p-0.5 gh-surface-secondary rounded-[6px] border gh-border text-[11.5px]">
                  <button
                    type="button"
                    @click="harvestStore.temperatureRadarMode = 'surface'"
                    :class="[
                      'py-1 px-2 rounded-[5px] font-medium transition-colors text-center cursor-pointer',
                      harvestStore.temperatureRadarMode === 'surface'
                        ? 'gh-surface-elevated gh-accent font-semibold'
                        : 'gh-text-secondary hover:gh-text-primary'
                    ]"
                  >
                    Surface (1km)
                  </button>
                  <button
                    type="button"
                    @click="harvestStore.temperatureRadarMode = 'air'"
                    :class="[
                      'py-1 px-2 rounded-[5px] font-medium transition-colors text-center cursor-pointer',
                      harvestStore.temperatureRadarMode === 'air'
                        ? 'gh-surface-elevated gh-accent font-semibold'
                        : 'gh-text-secondary hover:gh-text-primary'
                    ]"
                  >
                    Surface Air
                  </button>
                </div>
                <div class="flex items-center space-x-2">
                  <span class="text-[11px] gh-text-secondary">Thermal</span>
                  <input
                    v-model.number="harvestStore.temperatureRadarOpacity"
                    type="range"
                    min="0.1"
                    max="1.0"
                    step="0.05"
                    aria-label="Thermal opacity"
                    class="flex-1 cursor-pointer h-1.5 rounded"
                  />
                  <span class="text-[11px] font-mono gh-text-primary font-semibold w-8 text-right">
                    {{ Math.round(harvestStore.temperatureRadarOpacity * 100) }}%
                  </span>
                </div>
              </template>
              <div v-if="harvestStore.showCloudCoverMap" class="flex items-center space-x-2">
                <span class="text-[11px] gh-text-secondary">Clouds</span>
                <input
                  v-model.number="harvestStore.cloudCoverOpacity"
                  type="range"
                  min="0.1"
                  max="1.0"
                  step="0.05"
                  aria-label="Cloud cover opacity"
                  class="flex-1 cursor-pointer h-1.5 rounded"
                />
                <span class="text-[11px] font-mono gh-text-primary font-semibold w-8 text-right">
                  {{ Math.round(harvestStore.cloudCoverOpacity * 100) }}%
                </span>
              </div>
            </div>
          </div>
        </section>
      </div>

      <!-- COLUMN 3: Center Unobstructed Map Workspace -->
      <div class="flex-1 min-w-0 h-full p-2.5 flex flex-col justify-between gap-2 pointer-events-none relative overflow-hidden">
        <!-- Top Row: Search Places (left) + Drawing Hint / Saved Toast (right) -->
        <div class="flex flex-wrap items-start justify-between gap-2 min-w-0">
          <!-- Floating Search Places Bar -->
          <div class="w-[228px] sm:w-[260px] max-w-full pointer-events-auto place-search-container relative z-30">
            <form
              @submit.prevent="onSearchPlaceSubmit"
              class="gh-earth-search rounded-[10px] h-[38px] px-3 flex items-center space-x-2"
            >
              <svg
                class="w-4 h-4 text-white/80 shrink-0"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <circle cx="11" cy="11" r="7" stroke-width="2" />
                <path stroke-linecap="round" stroke-width="2" d="M20 20l-3.5-3.5" />
              </svg>
              <input
                v-model="placeSearchQuery"
                type="text"
                placeholder="Search places"
                @focus="isPlaceDropdownOpen = true"
                class="w-full !bg-transparent !border-0 !shadow-none !outline-none text-[13.5px] text-white placeholder-white/70 p-0 focus:!ring-0"
              />
              <button
                v-if="placeSearchQuery"
                type="button"
                @click="placeSearchQuery = ''; geocodedPlaces = []"
                class="text-white/50 hover:text-white text-sm leading-none cursor-pointer"
                title="Clear search"
              >
                &times;
              </button>
            </form>

            <!-- Place Suggestions & Ambient Subject Presets Dropdown -->
            <div
              v-if="isPlaceDropdownOpen"
              class="absolute top-full left-0 right-0 mt-1.5 rounded-[11px] gh-earth-drawer p-1.5 text-[12.5px] text-white/90 max-h-64 overflow-y-auto divide-y divide-white/10 z-40"
            >
              <div class="px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-[#2DD4BF]/90 flex items-center justify-between">
                <span>Quick Places &amp; Regions</span>
                <span v-if="isGeocoding" class="font-mono text-[10.5px] text-white/60">Searching...</span>
              </div>

              <div class="py-1 space-y-0.5">
                <button
                  v-for="place in filteredPlacePresets"
                  :key="place.name"
                  type="button"
                  @click="flyToPlace(place)"
                  class="w-full px-2.5 py-1.5 rounded-[7px] hover:bg-white/10 flex items-center justify-between text-left transition-colors cursor-pointer"
                >
                  <div class="flex items-center space-x-2 min-w-0">
                    <span
                      class="w-2 h-2 rounded-full shrink-0"
                      :style="{ backgroundColor: place.swatch }"
                    ></span>
                    <span class="font-medium text-white truncate">{{ place.name }}</span>
                  </div>
                  <span class="text-[11px] font-mono text-white/55 shrink-0 ml-2">{{ place.tag }}</span>
                </button>
              </div>

              <div v-if="geocodedPlaces.length > 0" class="py-1 space-y-0.5">
                <div class="px-2.5 py-1 text-[10.5px] font-mono text-white/50">Global Gazetteer Results</div>
                <button
                  v-for="item in geocodedPlaces"
                  :key="item.name + item.lat"
                  type="button"
                  @click="flyToPlace(item)"
                  class="w-full px-2.5 py-1.5 rounded-[7px] hover:bg-white/10 flex items-center justify-between text-left transition-colors cursor-pointer"
                >
                  <span class="truncate text-white/90">{{ item.name }}</span>
                  <span class="text-[11px] font-mono text-[#2DD4BF] shrink-0 ml-2">
                    {{ item.lat.toFixed(2) }}°, {{ item.lon.toFixed(2) }}°
                  </span>
                </button>
              </div>
            </div>
          </div>

          <!-- Transient Alerts (Drawing Hint & Boundary Saved Toast — cleanly flex-aligned, never overlapping) -->
          <div class="flex flex-col items-end gap-2 max-w-full min-w-0">
            <div
              v-if="activeDrawType"
              class="gh-earth-drawer rounded-[10px] px-3.5 py-1.5 text-[12px] text-white flex items-center space-x-2 pointer-events-auto max-w-full"
            >
              <span class="w-2 h-2 rounded-full bg-[#2DD4BF] animate-pulse shrink-0"></span>
              <span class="font-medium truncate">
                {{
                  activeDrawType === 'Measure'
                    ? 'Click points to measure. Double-click or Enter to finish.'
                    : activeDrawType === 'Polygon'
                      ? 'Click points to draw polygon AOI. Double-click to finish.'
                      : 'Click and drag rectangle to draw bounding box AOI.'
                }}
              </span>
              <button
                @click.stop="cancelDraw"
                class="text-[11.5px] font-mono text-[#2DD4BF] hover:underline ml-1 shrink-0 cursor-pointer"
              >
                Esc
              </button>
            </div>

            <div
              v-if="harvestStore.lastSavedAoiToast"
              class="max-w-xs gh-earth-drawer border-[#2DD4BF]/50 rounded-[10px] p-2.5 flex items-center space-x-2.5 text-[12px] text-white pointer-events-auto"
            >
              <div class="w-6 h-6 rounded-[6px] bg-[#2DD4BF]/20 flex items-center justify-center text-[#2DD4BF] shrink-0">
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" />
                </svg>
              </div>
              <div class="flex-1 min-w-0">
                <div class="font-semibold text-white leading-tight">Boundary Saved</div>
                <div class="text-white/75 text-[11.5px] truncate">
                  {{ harvestStore.lastSavedAoiToast.message }}
                </div>
              </div>
              <div class="flex items-center space-x-1 shrink-0">
                <button
                  @click="harvestStore.toggleDiscoveryDrawer(true); harvestStore.lastSavedAoiToast = null"
                  class="px-2 py-0.5 rounded-[5px] bg-[#2DD4BF] text-[#051B1A] font-semibold text-[11.5px] cursor-pointer"
                  title="Open Discovery to Search Scenes"
                >
                  Search
                </button>
                <button
                  @click="harvestStore.lastSavedAoiToast = null"
                  class="p-1 text-white/60 hover:text-white cursor-pointer"
                  title="Dismiss"
                >
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                  </svg>
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Bottom Row: Floating Map Legend (left) + Navigation Cluster (right) -->
        <div class="flex items-end justify-between gap-2.5 mt-auto">
          <!-- Bottom-Left: Collapsible On-Map Legend -->
          <div v-if="hasActiveMapLegends" class="pointer-events-auto max-w-[268px] min-w-0">
            <section
              v-if="harvestStore.showMapLegend"
              id="gh-map-legend-card"
              aria-label="Map Legend"
              class="gh-earth-drawer rounded-[11px] p-2.5 text-[11.5px] text-white space-y-2 max-h-[260px] overflow-y-auto"
            >
              <div class="flex items-center justify-between gap-2 pb-1 border-b border-white/15">
                <span class="font-semibold text-[12px] tracking-wide text-white flex items-center gap-1.5">
                  <svg aria-hidden="true" class="w-3.5 h-3.5 text-[#2DD4BF]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <circle cx="6" cy="7" r="2" />
                    <path stroke-linecap="round" d="M11 7h9M11 12h9M11 17h9" />
                    <circle cx="6" cy="12" r="2" />
                    <circle cx="6" cy="17" r="2" />
                  </svg>
                  <span>Legend</span>
                </span>
                <div class="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    @click="openLegendEditor()"
                    class="px-1.5 py-0.5 rounded-[5px] bg-white/10 hover:bg-white/20 text-[10.5px] text-[#2DD4BF] font-medium cursor-pointer"
                    title="Edit layer legends and colors"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    @click="harvestStore.showMapLegend = false"
                    class="p-0.5 rounded text-white/65 hover:text-white cursor-pointer"
                    aria-label="Hide map legend"
                    title="Hide legend"
                  >
                    <svg aria-hidden="true" class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                    </svg>
                  </button>
                </div>
              </div>

              <!-- Active Vector / Overlay Legends -->
              <div v-if="activeVectorLegendItems.length > 0" class="space-y-1">
                <div
                  v-for="item in activeVectorLegendItems"
                  :key="item.key"
                  class="flex items-center gap-2"
                >
                  <span
                    class="w-3 h-3 rounded-[3px] shrink-0 gh-legend-swatch border"
                    :style="{
                      backgroundColor: hexToRgba(item.color, 0.35),
                      borderColor: item.color,
                    }"
                  ></span>
                  <span class="text-white/90 truncate">{{ item.label }}</span>
                </div>
              </div>

              <!-- Active WMS Layer Legends -->
              <div
                v-for="wms in activeWmsLegendItems"
                :key="wms.id"
                class="pt-1.5 border-t border-white/12 space-y-1"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="font-medium text-white truncate" :title="wms.legend.title">
                    {{ wms.legend.title || wms.title }}
                  </span>
                  <span v-if="wms.legend.unit" class="text-[10px] font-mono text-white/65 shrink-0">
                    {{ wms.legend.unit }}
                  </span>
                </div>

                <!-- Gradient Bar -->
                <template v-if="wms.legend.mode === 'gradient' && wms.legend.stops.length >= 2">
                  <div
                    class="h-2.5 w-full rounded-[4px] gh-legend-bar border border-white/20"
                    :style="{ background: buildGradientCss(wms.legend.stops) }"
                  ></div>
                  <div class="flex items-center justify-between gap-1 text-[10px] font-mono text-white/75">
                    <span class="truncate">{{ wms.legend.stops[0]?.label }}</span>
                    <span
                      v-if="wms.legend.stops.length > 2"
                      class="truncate text-center"
                    >
                      {{ wms.legend.stops[Math.floor(wms.legend.stops.length / 2)]?.label }}
                    </span>
                    <span class="truncate text-right">{{ wms.legend.stops[wms.legend.stops.length - 1]?.label }}</span>
                  </div>
                </template>

                <!-- Discrete Classes -->
                <div v-else class="grid grid-cols-2 gap-x-2 gap-y-1">
                  <div
                    v-for="stop in wms.legend.stops"
                    :key="stop.id"
                    class="flex items-center gap-1.5 min-w-0"
                  >
                    <span
                      class="w-2.5 h-2.5 rounded-[2px] shrink-0 gh-legend-swatch border border-white/25"
                      :style="{ backgroundColor: stop.color }"
                    ></span>
                    <span class="text-[10.5px] text-white/85 truncate">{{ stop.label }}</span>
                  </div>
                </div>
              </div>

              <!-- Active Thermal Radar Legend -->
              <div
                v-if="harvestStore.showTemperatureRadar && harvestStore.layerLegends.thermal.showInLegend"
                class="pt-1.5 border-t border-white/12 space-y-1"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="font-medium text-white truncate">{{ harvestStore.layerLegends.thermal.label }}</span>
                  <span v-if="harvestStore.layerLegends.thermal.unit" class="text-[10px] font-mono text-white/65">
                    {{ harvestStore.layerLegends.thermal.unit }}
                  </span>
                </div>
                <div
                  class="h-2.5 w-full rounded-[4px] gh-legend-bar border border-white/20"
                  :style="{ background: buildGradientCss(harvestStore.layerLegends.thermal.stops) }"
                ></div>
                <div class="flex items-center justify-between gap-1 text-[10px] font-mono text-white/75">
                  <span v-for="s in harvestStore.layerLegends.thermal.stops" :key="s.id" class="truncate">{{ s.label }}</span>
                </div>
              </div>

              <!-- Active Cloud Cover Legend -->
              <div
                v-if="harvestStore.showCloudCoverMap && harvestStore.layerLegends.clouds.showInLegend"
                class="pt-1.5 border-t border-white/12 space-y-1"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="font-medium text-white truncate">{{ harvestStore.layerLegends.clouds.label }}</span>
                  <span v-if="harvestStore.layerLegends.clouds.unit" class="text-[10px] font-mono text-white/65">
                    {{ harvestStore.layerLegends.clouds.unit }}
                  </span>
                </div>
                <div
                  class="h-2.5 w-full rounded-[4px] gh-legend-bar border border-white/20"
                  :style="{ background: buildGradientCss(harvestStore.layerLegends.clouds.stops) }"
                ></div>
                <div class="flex items-center justify-between gap-1 text-[10px] font-mono text-white/75">
                  <span v-for="s in harvestStore.layerLegends.clouds.stops" :key="s.id" class="truncate">{{ s.label }}</span>
                </div>
              </div>
            </section>

            <!-- Collapsed Legend Re-open Pill -->
            <button
              v-else
              type="button"
              @click="harvestStore.showMapLegend = true"
              class="h-[34px] px-3 rounded-[9px] gh-earth-nav-surface hover:border-[#2DD4BF]/70 flex items-center space-x-1.5 text-[12.5px] font-medium cursor-pointer"
              title="Show Map Legend"
            >
              <svg aria-hidden="true" class="w-3.5 h-3.5 text-[#2DD4BF]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <circle cx="6" cy="7" r="2" />
                <path stroke-linecap="round" d="M11 7h9M11 12h9M11 17h9" />
                <circle cx="6" cy="12" r="2" />
                <circle cx="6" cy="17" r="2" />
              </svg>
              <span>Legend</span>
            </button>
          </div>
          <div v-else></div>

          <!-- Bottom-Right: Layers Button + Compass + Zoom -->
          <div class="flex items-end gap-2.5">
          <!-- "Layers" Button (Google Maps-style Map Layers Toggle) -->
          <button
            type="button"
            @click="harvestStore.toggleLayersDrawer()"
            :aria-pressed="harvestStore.isLayersDrawerOpen"
            :aria-expanded="harvestStore.isLayersDrawerOpen"
            aria-controls="gh-map-layers-panel"
            :class="[
              'h-[36px] px-3.5 rounded-[9px] gh-earth-nav-surface flex items-center space-x-2 text-[13.5px] font-medium cursor-pointer pointer-events-auto',
              harvestStore.isLayersDrawerOpen ? 'border-[#2DD4BF] text-[#2DD4BF]' : 'hover:border-white/30 hover:text-white'
            ]"
            title="Map Layers — Add or remove layers on map"
          >
            <svg aria-hidden="true" class="w-4 h-4 shrink-0 text-[#2DD4BF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M12 3L3 8l9 5 9-5-9-5z" />
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M3 12.5l9 5 9-5" />
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M3 17l9 5 9-5" />
            </svg>
            <span>Layers</span>
            <span
              v-if="totalActiveOverlayCount > 0"
              class="px-1.5 py-0.2 rounded-[4px] text-[11px] font-mono font-semibold bg-[#2DD4BF]/20 text-[#2DD4BF]"
            >
              {{ totalActiveOverlayCount }}
            </span>
          </button>

          <!-- Circular 3D Compass ('N') + Vertical Zoom (+/-) -->
          <div class="flex flex-col items-center space-y-2 pointer-events-auto">
            <button
              type="button"
              @click="resetNorthAndTilt"
              class="w-11 h-11 rounded-full gh-earth-nav-surface hover:border-[#2DD4BF]/70 flex flex-col items-center justify-center relative cursor-pointer group"
              title="Reset North Orientation"
            >
              <span class="text-[9.5px] font-bold tracking-wider text-white/90 leading-none mb-0.5">
                N
              </span>
              <svg
                class="w-5 h-5 transition-transform duration-200"
                :style="{ transform: `rotate(${mapRotation}rad)` }"
                viewBox="0 0 24 24"
                fill="none"
              >
                <polygon points="12,2 16,13 12,11 8,13" fill="#2DD4BF" />
                <polygon points="12,22 15,13 12,14.5 9,13" fill="rgba(255,255,255,0.22)" />
              </svg>
            </button>

            <div class="w-9 rounded-[10px] gh-earth-nav-surface overflow-hidden flex flex-col divide-y divide-white/15">
              <button
                type="button"
                @click="zoomIn"
                class="h-9 w-full flex items-center justify-center text-white/90 hover:text-[#2DD4BF] hover:bg-white/10 transition-colors cursor-pointer"
                title="Zoom In"
              >
                <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24">
                  <path stroke-linecap="round" d="M12 5v14M5 12h14" />
                </svg>
              </button>
              <button
                type="button"
                @click="zoomOut"
                class="h-9 w-full flex items-center justify-center text-white/90 hover:text-[#2DD4BF] hover:bg-white/10 transition-colors cursor-pointer"
                title="Zoom Out"
              >
                <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24">
                  <path stroke-linecap="round" d="M5 12h14" />
                </svg>
              </button>
            </div>
          </div>
          </div>
        </div>
      </div>

      <!-- COLUMN 4: Right Panel Dock (Measure HUD + Weather Telemetry HUD + Scenes Drawer stack cleanly) -->
      <div
        v-if="hasRightDockContent"
        class="w-[296px] lg:w-[320px] xl:w-[336px] max-w-[calc(100vw-68px)] shrink-0 h-full p-2.5 pl-0 flex flex-col gap-2 pointer-events-none overflow-y-auto no-scrollbar"
      >
        <!-- 1. Geodesic Distance Measurement HUD (collapsible, never overlaps Weather or Scenes) -->
        <section
          v-if="activeMeasurement || activeDrawType === 'Measure'"
          class="shrink-0 gh-earth-drawer rounded-[12px] p-2.5 space-y-1.5 text-[12px] text-white pointer-events-auto"
        >
          <div class="flex items-center justify-between pb-1 border-b border-white/12">
            <div class="flex items-center space-x-2 min-w-0">
              <span class="w-2 h-2 rounded-full bg-[#2DD4BF] shrink-0"></span>
              <h4 class="font-semibold text-white text-[12.5px] truncate">Geodesic Distance</h4>
            </div>
            <div class="flex items-center space-x-1 shrink-0">
              <span class="px-1.5 py-0.5 rounded-[5px] text-[10.5px] font-mono bg-[#2DD4BF]/20 text-[#2DD4BF] font-medium">
                {{ activeDrawType === 'Measure' ? 'Drawing' : 'Measured' }}
              </span>
              <button
                @click="isMeasureHudCollapsed = !isMeasureHudCollapsed"
                class="p-0.5 rounded-[5px] text-white/70 hover:text-white cursor-pointer"
                :title="isMeasureHudCollapsed ? 'Expand Details' : 'Minimize'"
              >
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path v-if="isMeasureHudCollapsed" stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                  <path v-else stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 15l7-7 7 7" />
                </svg>
              </button>
              <button
                @click="clearMeasure"
                class="p-0.5 rounded-[5px] text-white/70 hover:text-rose-400 cursor-pointer"
                title="Clear measurement"
              >
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
          </div>

          <div v-if="isMeasureHudCollapsed" class="flex items-center justify-between">
            <span class="text-[14px] font-semibold font-mono text-[#2DD4BF]">
              {{ activeMeasurement ? activeMeasurement.formatted.km : formatDistance(liveMeasureLength).km }}
            </span>
            <span class="text-[11.5px] font-mono text-white/70">
              {{ activeMeasurement ? activeMeasurement.formatted.mi : formatDistance(liveMeasureLength).mi }}
            </span>
          </div>

          <template v-else>
            <div class="bg-black/30 border border-white/10 rounded-[7px] px-2 py-1.5 flex items-baseline justify-between gap-2">
              <div class="flex items-baseline space-x-1.5 min-w-0">
                <span class="text-[16px] font-semibold font-mono text-[#2DD4BF]">
                  {{ activeMeasurement ? activeMeasurement.formatted.km : formatDistance(liveMeasureLength).km }}
                </span>
                <span class="text-[11px] font-mono text-white/70 truncate">
                  ({{ activeMeasurement ? activeMeasurement.formatted.mi : formatDistance(liveMeasureLength).mi }})
                </span>
              </div>
              <span class="text-[10px] font-mono text-white/50 shrink-0">WGS-84</span>
            </div>

            <div class="grid grid-cols-3 gap-1.5 text-center font-mono text-[11px]">
              <div class="bg-black/30 border border-white/10 rounded-[6px] py-1 px-1">
                <div class="text-[10px] text-white/50 leading-tight">Nautical</div>
                <div class="font-semibold text-white truncate">
                  {{ activeMeasurement ? activeMeasurement.formatted.nm : formatDistance(liveMeasureLength).nm }}
                </div>
              </div>
              <div class="bg-black/30 border border-white/10 rounded-[6px] py-1 px-1">
                <div class="text-[10px] text-white/50 leading-tight">Meters</div>
                <div class="font-semibold text-white truncate">
                  {{ activeMeasurement ? Math.round(activeMeasurement.totalDistanceMeters).toLocaleString() + ' m' : Math.round(liveMeasureLength).toLocaleString() + ' m' }}
                </div>
              </div>
              <div class="bg-black/30 border border-white/10 rounded-[6px] py-1 px-1">
                <div class="text-[10px] text-white/50 leading-tight">Feet</div>
                <div class="font-semibold text-white truncate">
                  {{ activeMeasurement ? activeMeasurement.formatted.ft : formatDistance(liveMeasureLength).ft }}
                </div>
              </div>
            </div>

            <div v-if="activeMeasurement" class="bg-black/30 border border-white/10 rounded-[7px] px-2 py-1.5 space-y-0.5 text-[11px]">
              <div v-if="activeMeasurement.bearing" class="flex items-center justify-between">
                <span class="text-white/70">Initial Bearing</span>
                <span class="font-mono font-semibold text-white">
                  {{ activeMeasurement.bearing.degrees }}&deg; {{ activeMeasurement.bearing.compass }}
                </span>
              </div>
              <div v-if="activeMeasurement.segmentCount > 1" class="flex items-center justify-between">
                <span class="text-white/70">Direct Line</span>
                <span class="font-mono text-white">
                  {{ activeMeasurement.straightLineFormatted.km }}
                </span>
              </div>
              <div class="flex items-center justify-between text-white/70">
                <span>Waypoints</span>
                <span class="font-mono text-white">
                  {{ activeMeasurement.pointCount }} pts ({{ activeMeasurement.segmentCount }} leg{{ activeMeasurement.segmentCount > 1 ? 's' : '' }})
                </span>
              </div>
            </div>

            <div class="flex items-center space-x-1.5">
              <template v-if="activeDrawType === 'Measure'">
                <button
                  @click="finishMeasure"
                  class="flex-1 py-1 rounded-[7px] bg-[#2DD4BF] text-[#051B1A] font-semibold text-[11.5px] cursor-pointer"
                >
                  Finish Line
                </button>
                <button
                  @click="removeLastMeasurePoint"
                  class="px-2.5 py-1 rounded-[7px] bg-white/10 hover:bg-white/15 text-[11.5px] cursor-pointer"
                >
                  Undo
                </button>
              </template>
              <template v-else>
                <button
                  @click="startMeasure"
                  class="flex-1 py-1 rounded-[7px] bg-[#2DD4BF] text-[#051B1A] font-semibold text-[11.5px] cursor-pointer"
                >
                  Measure New
                </button>
                <button
                  @click="copyMeasurement"
                  class="px-2.5 py-1 rounded-[7px] bg-white/10 hover:bg-white/15 text-[11.5px] cursor-pointer"
                >
                  {{ measureCopied ? 'Copied' : 'Copy' }}
                </button>
                <button
                  @click="clearMeasure"
                  class="px-2.5 py-1 rounded-[7px] bg-rose-500/20 text-rose-300 text-[11.5px] cursor-pointer"
                >
                  Clear
                </button>
              </template>
            </div>
          </template>
        </section>

        <!-- 2. Point Telemetry & Atmospheric Weather HUD (collapsible, never overlaps Measure or Scenes) -->
        <section
          v-if="harvestStore.showWeatherHud && harvestStore.selectedWeatherPoint"
          class="shrink-0 gh-earth-drawer rounded-[12px] p-2.5 text-[12px] text-white space-y-1.5 pointer-events-auto"
        >
          <div class="flex items-center justify-between pb-1 border-b border-white/12">
            <div class="flex items-center space-x-2 font-semibold text-white text-[12.5px] min-w-0">
              <span class="w-2 h-2 rounded-full bg-[#2DD4BF] shrink-0"></span>
              <span class="truncate">Point Telemetry &amp; Weather</span>
            </div>
            <div class="flex items-center space-x-1 shrink-0">
              <button
                @click="isWeatherHudCollapsed = !isWeatherHudCollapsed"
                class="text-white/70 hover:text-white p-0.5 cursor-pointer"
                :title="isWeatherHudCollapsed ? 'Expand Weather Details' : 'Minimize'"
              >
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path v-if="isWeatherHudCollapsed" stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                  <path v-else stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 15l7-7 7 7" />
                </svg>
              </button>
              <button
                @click="refreshLiveWeather"
                :disabled="harvestStore.isLoadingWeather"
                class="text-white/70 hover:text-white p-0.5 cursor-pointer"
                title="Refresh Point Telemetry"
              >
                <svg
                  :class="['w-3.5 h-3.5', harvestStore.isLoadingWeather ? 'animate-spin' : '']"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                </svg>
              </button>
              <button
                @click="harvestStore.clearLiveWeather()"
                class="text-white/70 hover:text-white p-0.5 cursor-pointer"
                title="Close Telemetry HUD"
              >
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
          </div>

          <!-- Collapsed Summary Row -->
          <div v-if="isWeatherHudCollapsed" class="flex items-center justify-between text-[11px] font-mono">
            <span class="text-[#2DD4BF] truncate">{{ clickedWeatherCoordText }}</span>
            <span v-if="harvestStore.liveWeather" class="text-white font-semibold shrink-0 ml-2">
              {{ harvestStore.liveWeather.temperature_c }}&deg;C &middot; {{ Math.round(harvestStore.liveWeather.elevation_m ?? 0) }}m
            </span>
          </div>

          <template v-else>
            <!-- Lat / Long Coordinates Row -->
            <div class="px-2 py-1 bg-black/30 rounded-[6px] border border-white/10 flex items-center justify-between text-[11px] font-mono">
              <span class="text-white/55">Lat / Long</span>
              <span class="text-[#2DD4BF] font-semibold">{{ clickedWeatherCoordText }}</span>
            </div>

            <div
              v-if="harvestStore.isLoadingWeather && !harvestStore.liveWeather"
              class="p-2 rounded-[7px] border border-white/10 bg-black/25 text-[11.5px] text-white/70 text-center"
            >
              Loading temperature, precipitation &amp; altitude...
            </div>

            <div
              v-else-if="harvestStore.weatherError && !harvestStore.liveWeather"
              class="p-2 rounded-[7px] border border-rose-500/30 bg-rose-500/10 text-[11.5px] text-rose-300"
            >
              {{ harvestStore.weatherError }}
            </div>

            <template v-else-if="harvestStore.liveWeather">
              <div class="grid grid-cols-3 gap-1 text-[11px]">
                <div class="px-1.5 py-1 bg-black/25 rounded-[6px] border border-white/10">
                  <div class="text-white/50 text-[10px] leading-tight">Temp</div>
                  <div class="font-semibold font-mono text-white">{{ harvestStore.liveWeather.temperature_c }}&deg;C</div>
                </div>
                <div class="px-1.5 py-1 bg-black/25 rounded-[6px] border border-white/10">
                  <div class="text-white/50 text-[10px] leading-tight">Precip</div>
                  <div class="font-semibold font-mono text-white">{{ (harvestStore.liveWeather.precipitation_mm ?? 0).toFixed(1) }} mm</div>
                </div>
                <div class="px-1.5 py-1 bg-black/25 rounded-[6px] border border-white/10">
                  <div class="text-white/50 text-[10px] leading-tight">Altitude</div>
                  <div class="font-semibold font-mono text-[#2DD4BF]">{{ Math.round(harvestStore.liveWeather.elevation_m ?? 0).toLocaleString() }} m</div>
                </div>
                <div class="px-1.5 py-1 bg-black/25 rounded-[6px] border border-white/10">
                  <div class="text-white/50 text-[10px] leading-tight">Cloud</div>
                  <div class="font-semibold font-mono text-white">{{ harvestStore.liveWeather.cloud_cover_percent }}%</div>
                </div>
                <div class="px-1.5 py-1 bg-black/25 rounded-[6px] border border-white/10">
                  <div class="text-white/50 text-[10px] leading-tight">Humidity</div>
                  <div class="font-semibold font-mono text-white">{{ harvestStore.liveWeather.relative_humidity_percent }}%</div>
                </div>
                <div class="px-1.5 py-1 bg-black/25 rounded-[6px] border border-white/10">
                  <div class="text-white/50 text-[10px] leading-tight">Wind</div>
                  <div class="font-semibold font-mono text-white">{{ harvestStore.liveWeather.wind_speed_kmh }} km/h</div>
                </div>
              </div>

              <div class="px-2 py-1 rounded-[6px] border border-white/10 bg-black/25 text-[11px] space-y-0.5">
                <div class="flex items-center justify-between gap-2">
                  <span class="font-semibold font-mono text-[#2DD4BF] whitespace-nowrap shrink-0">
                    Optical: {{ harvestStore.liveWeather.optical_viability }}
                  </span>
                  <span class="text-[10px] font-mono text-white/65 truncate">
                    {{ harvestStore.liveWeather.weather_description }}
                  </span>
                </div>
                <div class="text-white/70 truncate" :title="harvestStore.liveWeather.recommendation">
                  {{ harvestStore.liveWeather.recommendation }}
                </div>
              </div>
            </template>
          </template>
        </section>

        <!-- 3. Scenes & Harvest Download Drawer Slot (provided by HarvestView) -->
        <slot name="right-drawer" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import OlMap from 'ol/Map'
import View from 'ol/View'
import TileLayer from 'ol/layer/Tile'
import VectorLayer from 'ol/layer/Vector'
import ImageLayer from 'ol/layer/Image'
import ImageStatic from 'ol/source/ImageStatic'
import Group from 'ol/layer/Group'
import Graticule from 'ol/layer/Graticule'
import OSM from 'ol/source/OSM'
import XYZ from 'ol/source/XYZ'
import TileWMS from 'ol/source/TileWMS'
import VectorSource from 'ol/source/Vector'
import GeoJSON from 'ol/format/GeoJSON'
import Draw, { createBox } from 'ol/interaction/Draw'
import { Style, Stroke, Fill, Text, Circle as CircleStyle } from 'ol/style'
import Feature from 'ol/Feature'
import LineString from 'ol/geom/LineString'
import Point from 'ol/geom/Point'
import { fromExtent as polygonFromExtent } from 'ol/geom/Polygon'
import { getLength, getDistance } from 'ol/sphere'
import { fromLonLat, toLonLat, transformExtent } from 'ol/proj'
import {
  useHarvestStore,
  LEGEND_COLOR_PALETTES,
  type LayerLegendStop,
} from '../stores/harvestStore'
import { api } from '../services/api'
import type { NasaGibsInfo, SearchResultItem } from '../types'

const harvestStore = useHarvestStore()
const mapContainer = ref<HTMLElement | null>(null)

interface Props {
  isLeftPanelOpen?: boolean
  isRightPanelOpen?: boolean
  fullBleedOverlay?: boolean
  showIconSidebar?: boolean
  rasterLayer?: { id: string; name: string; url: string; bounds: number[] } | null
  inspectRaster?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  isLeftPanelOpen: false,
  isRightPanelOpen: false,
  fullBleedOverlay: false,
  showIconSidebar: false,
})
const emit = defineEmits<{ rasterPoint: [lon: number, lat: number] }>()
const rasterVisible = ref(true)
const isWeatherHudCollapsed = ref(false)

// 100% Free Basemaps - Zero API Key, Zero Watermarks
type BasemapId = 'light' | 'dark' | 'satellite' | 'osm' | 'topo' | 'gibs'

interface BasemapOption {
  id: BasemapId
  label: string
  shortLabel: string
  icon?: string
  description: string
  maxZoom: number
  badge: string
  baseSource: any
}

const activeBasemap = ref<BasemapId>('satellite')
const mapRotation = ref<number>(0)

// Place Search Presets (fly to location without leaving a permanent pin on map)
interface PlacePreset {
  name: string
  lon: number
  lat: number
  zoom: number
  tag: string
  swatch: string
}

const placePresets: PlacePreset[] = [
  { name: 'Leh, Ladakh', lon: 77.5771, lat: 34.1526, zoom: 7, tag: 'Highland Olive', swatch: '#847236' },
  { name: 'Pangong Tso, Ladakh', lon: 78.6674, lat: 33.7595, zoom: 9.5, tag: 'Alpine Lake', swatch: '#207288' },
  { name: 'Siachen Glacier', lon: 77.1095, lat: 35.4212, zoom: 9, tag: 'Cryosphere', swatch: '#38768c' },
  { name: 'Zanskar Valley', lon: 76.9760, lat: 33.5680, zoom: 8.5, tag: 'Sandstone', swatch: '#8f6c38' },
  { name: 'Indo-Gangetic Plains', lon: 80.9462, lat: 26.8467, zoom: 6.5, tag: 'Land Olive', swatch: '#526e32' },
  { name: 'Indian Ocean', lon: 73.5000, lat: 11.5000, zoom: 5.5, tag: 'Ocean Blue-Teal', swatch: '#145a70' },
  { name: 'Bay of Bengal', lon: 88.0000, lat: 15.5000, zoom: 5.5, tag: 'Ocean Blue-Teal', swatch: '#125468' },
  { name: 'Arabian Sea', lon: 66.5000, lat: 17.5000, zoom: 5.5, tag: 'Ocean Blue-Teal', swatch: '#155e75' },
]

const placeSearchQuery = ref('')
const isPlaceDropdownOpen = ref(false)
const isGeocoding = ref(false)
const geocodedPlaces = ref<PlacePreset[]>([])
let geocodeTimer: any = null

const filteredPlacePresets = computed(() => {
  const q = placeSearchQuery.value.trim().toLowerCase()
  if (!q) return placePresets
  return placePresets.filter(
    (p) => p.name.toLowerCase().includes(q) || p.tag.toLowerCase().includes(q)
  )
})

watch(placeSearchQuery, (q) => {
  if (geocodeTimer) clearTimeout(geocodeTimer)
  const trimmed = q.trim()
  if (trimmed.length < 3) {
    geocodedPlaces.value = []
    return
  }
  geocodeTimer = setTimeout(async () => {
    // Support direct "lat, lon" coordinate search
    const coordMatch = trimmed.match(/^(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)$/)
    if (coordMatch) {
      const a = parseFloat(coordMatch[1])
      const b = parseFloat(coordMatch[2])
      const lat = Math.abs(a) <= 90 ? a : b
      const lon = Math.abs(a) <= 90 ? b : a
      geocodedPlaces.value = [
        {
          name: `${lat.toFixed(4)}°, ${lon.toFixed(4)}°`,
          lat,
          lon,
          zoom: 10,
          tag: 'Coordinates',
          swatch: '#2dd4bf',
        },
      ]
      return
    }
    isGeocoding.value = true
    try {
      const resp = await fetch(
        `https://nominatim.openstreetmap.org/search?format=json&limit=4&q=${encodeURIComponent(trimmed)}`,
        { headers: { Accept: 'application/json' } }
      )
      if (resp.ok) {
        const data = await resp.json()
        if (Array.isArray(data)) {
          geocodedPlaces.value = data.map((d: any) => ({
            name: String(d.display_name || trimmed).split(',').slice(0, 2).join(', '),
            lat: parseFloat(d.lat),
            lon: parseFloat(d.lon),
            zoom: 9,
            tag: d.type || 'Place',
            swatch: '#2dd4bf',
          }))
        }
      }
    } catch {
      // Offline or rate-limited fallback
    } finally {
      isGeocoding.value = false
    }
  }, 320)
})

function flyToPlace(place: { name: string; lon: number; lat: number; zoom?: number }) {
  isPlaceDropdownOpen.value = false
  placeSearchQuery.value = place.name
  if (olMap) {
    olMap.getView().animate({
      center: fromLonLat([place.lon, place.lat]),
      zoom: place.zoom ?? 8,
      duration: 850,
    })
  }
}

function onSearchPlaceSubmit() {
  if (filteredPlacePresets.value.length > 0) {
    flyToPlace(filteredPlacePresets.value[0])
  } else if (geocodedPlaces.value.length > 0) {
    flyToPlace(geocodedPlaces.value[0])
  }
}

function toggleWeatherInspectionMode() {
  if (harvestStore.showWeatherHud && harvestStore.selectedWeatherPoint) {
    harvestStore.clearLiveWeather()
    return
  }
  harvestStore.showWeatherHud = true
  isWeatherHudCollapsed.value = false
  if (olMap) {
    const center = olMap.getView().getCenter()
    if (center) {
      const [lon, lat] = toLonLat(center)
      harvestStore.fetchLiveWeather(lat, lon)
    }
  }
}

function zoomIn() {
  if (!olMap) return
  const view = olMap.getView()
  const z = view.getZoom() ?? 7
  view.animate({ zoom: Math.min(19, z + 1), duration: 220 })
}

function zoomOut() {
  if (!olMap) return
  const view = olMap.getView()
  const z = view.getZoom() ?? 7
  view.animate({ zoom: Math.max(2, z - 1), duration: 220 })
}

function resetNorthAndTilt() {
  if (!olMap) return
  const view = olMap.getView()
  view.animate({ rotation: 0, duration: 280 })
}

// ============================================================================
// YOUTUBE-STYLE CENTER-OF-MAP AMBIENT COLOR ENGINE
// Samples the center subject of the map canvas and blends with geographic biome
// detection so both the Header and Footer smoothly shift between warm olive
// (over land/mountains) and deep blue-teal (over ocean/lakes).
// ============================================================================
let lastAmbientSampleTs = 0
let smoothAmbientR = 108
let smoothAmbientG = 94
let smoothAmbientB = 44

function isOceanOrWaterCoordinate(lon: number, lat: number): boolean {
  // Indian Ocean, Arabian Sea, Bay of Bengal, Pacific, Atlantic major water basins
  if (lat < 8 && lon > 50 && lon < 98) return true // Equatorial Indian Ocean
  if (lat < 23 && lat >= 8 && lon > 55 && lon < 71.5) return true // Arabian Sea
  if (lat < 20.5 && lat >= 8 && lon > 82.5 && lon < 93.5) return true // Bay of Bengal
  if (lat > 33.6 && lat < 33.95 && lon > 78.4 && lon < 79.1) return true // Pangong Tso
  if (lon < -20 && lon > -65 && lat > 0 && lat < 45) return true // North Atlantic
  if (lon < -115 || lon > 145) return true // Pacific basin
  if (lat < -35) return true // Southern Ocean
  return false
}

function computeGeographicAmbientTarget(lon: number, lat: number): { r: number; g: number; b: number; label: string } {
  if (activeBasemap.value === 'dark') {
    return { r: 24, g: 82, b: 96, label: 'Dark Canvas · Deep Teal' }
  }
  if (activeBasemap.value === 'light') {
    return { r: 64, g: 108, b: 102, label: 'Light Canvas · Slate Teal' }
  }
  if (isOceanOrWaterCoordinate(lon, lat)) {
    return { r: 16, g: 104, b: 134, label: 'Ocean · Deep Blue-Teal' }
  }
  // High Himalaya / Ladakh / Tibetan Plateau (30°N..38°N, 73°E..95°E)
  if (lat >= 30 && lat <= 38.5 && lon >= 72.5 && lon <= 96) {
    if (lat >= 35.0 && lon <= 77.8) {
      return { r: 46, g: 112, b: 132, label: 'Cryosphere · Glacial Teal' }
    }
    return { r: 134, g: 112, b: 46, label: 'Land · Highland Olive' }
  }
  // Arid / Desert belts (Rajasthan, Middle East, Sahara)
  if (lat >= 18 && lat <= 32 && lon >= 20 && lon < 72.5) {
    return { r: 146, g: 110, b: 48, label: 'Land · Sandstone Amber' }
  }
  // Vegetated Plains & Subcontinent Landmass
  return { r: 96, g: 122, b: 48, label: 'Land · Warm Olive' }
}

function sampleCenterAmbientColor(force = false) {
  const now = performance.now()
  if (!force && now - lastAmbientSampleTs < 110) return
  lastAmbientSampleTs = now

  if (!olMap || !mapContainer.value) return
  const view = olMap.getView()
  const center3857 = view.getCenter()
  if (!center3857) return
  const [centerLon, centerLat] = toLonLat(center3857)

  const geoTarget = computeGeographicAmbientTarget(centerLon, centerLat)
  let targetR = geoTarget.r
  let targetG = geoTarget.g
  let targetB = geoTarget.b
  let label = geoTarget.label

  // Attempt live pixel sampling from the center 22% region of the OpenLayers basemap canvas
  try {
    const canvas = (
      mapContainer.value.querySelector('.ol-layer canvas') ||
      mapContainer.value.querySelector('canvas')
    ) as HTMLCanvasElement | null
    if (canvas && canvas.width > 32 && canvas.height > 32) {
      const ctx = canvas.getContext('2d', { willReadFrequently: true })
      if (ctx) {
        const cx = Math.floor(canvas.width / 2)
        const cy = Math.floor(canvas.height / 2)
        const rx = Math.max(12, Math.floor(canvas.width * 0.11))
        const ry = Math.max(12, Math.floor(canvas.height * 0.11))
        const imgData = ctx.getImageData(cx - rx, cy - ry, rx * 2, ry * 2).data

        let sumR = 0
        let sumG = 0
        let sumB = 0
        let weightSum = 0
        const step = 16 // sample every 4th pixel

        for (let i = 0; i < imgData.length; i += step) {
          const r = imgData[i]
          const g = imgData[i + 1]
          const b = imgData[i + 2]
          const a = imgData[i + 3]
          if (a < 140) continue
          const lum = 0.299 * r + 0.587 * g + 0.114 * b
          if (lum < 10 || lum > 245) continue // ignore pure black void or pure white cloud glare

          // Weight pixels with richer chroma higher (YouTube ambient algorithm)
          const maxC = Math.max(r, g, b)
          const minC = Math.min(r, g, b)
          const chroma = maxC - minC
          const w = 1 + (chroma / 255) * 2.5

          sumR += r * w
          sumG += g * w
          sumB += b * w
          weightSum += w
        }

        if (weightSum > 8) {
          let avgR = sumR / weightSum
          let avgG = sumG / weightSum
          let avgB = sumB / weightSum

          // Normalize luminance & boost saturation for vivid ambient glass header/footer glow
          const mean = (avgR + avgG + avgB) / 3
          const satBoost = 1.65
          avgR = mean + (avgR - mean) * satBoost
          avgG = mean + (avgG - mean) * satBoost
          avgB = mean + (avgB - mean) * satBoost

          // Scale luminance into vivid translucent glass range (target brightness ~102)
          const currLum = Math.max(1, 0.299 * avgR + 0.587 * avgG + 0.114 * avgB)
          const scale = Math.min(1.65, Math.max(0.55, 102 / currLum))
          avgR = Math.max(14, Math.min(185, avgR * scale))
          avgG = Math.max(28, Math.min(175, avgG * scale))
          avgB = Math.max(20, Math.min(185, avgB * scale))

          // Classify sampled center hue (Ocean blue-teal vs Land warm olive)
          const isWaterDominant = avgB > avgR * 1.12 && avgB > 68
          if (isWaterDominant) {
            label = 'Ocean · Deep Blue-Teal'
          } else if (avgR > avgB * 1.18 && avgG >= avgB) {
            label = 'Land · Warm Olive'
          }

          // Blend 65% live canvas center pixels + 35% geographic biome stability
          targetR = avgR * 0.65 + geoTarget.r * 0.35
          targetG = avgG * 0.65 + geoTarget.g * 0.35
          targetB = avgB * 0.65 + geoTarget.b * 0.35
        }
      }
    }
  } catch {
    // Canvas fallback to geographic biome color if CORS-tainted by custom WMS
  }

  // Smooth exponential moving average so panning cross-fades organically
  const alpha = force ? 0.65 : 0.28
  smoothAmbientR = smoothAmbientR + (targetR - smoothAmbientR) * alpha
  smoothAmbientG = smoothAmbientG + (targetG - smoothAmbientG) * alpha
  smoothAmbientB = smoothAmbientB + (targetB - smoothAmbientB) * alpha

  harvestStore.setAmbientColor(smoothAmbientR, smoothAmbientG, smoothAmbientB, label)
}

const basemaps: BasemapOption[] = [
  {
    id: 'light',
    label: 'Light Canvas (Free ESRI)',
    shortLabel: 'Light Canvas',
    description: 'Esri Cartographic World Light Gray Base',
    maxZoom: 16,
    badge: 'Day Base',
    baseSource: new XYZ({
      url: 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}',
      attributions: '© Esri, HERE, Garmin, © OpenStreetMap',
      maxZoom: 16,
      crossOrigin: 'anonymous',
    }),
  },
  {
    id: 'dark',
    label: 'Dark Canvas (Free ESRI)',
    shortLabel: 'Dark Canvas',
    description: 'Esri Cartographic World Dark Gray Base',
    maxZoom: 16,
    badge: 'Night Base',
    baseSource: new XYZ({
      url: 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}',
      attributions: '© Esri, HERE, Garmin, © OpenStreetMap',
      maxZoom: 16,
      crossOrigin: 'anonymous',
    }),
  },
  {
    id: 'satellite',
    label: 'Satellite (Free ESRI)',
    shortLabel: 'Satellite imagery',
    description: 'High-Resolution Esri World Imagery (Maxar/Earthstar)',
    maxZoom: 19,
    badge: 'High-Res',
    baseSource: new XYZ({
      url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      attributions: '© Esri, Maxar, Earthstar Geographics',
      maxZoom: 19,
      crossOrigin: 'anonymous',
    }),
  },
  {
    id: 'osm',
    label: 'OpenStreetMap (100% Free)',
    shortLabel: 'OpenStreetMap',
    description: 'Global Crowdsourced Street and Humanitarian Map',
    maxZoom: 19,
    badge: 'Open Data',
    baseSource: new OSM({
      crossOrigin: 'anonymous',
    }),
  },
  {
    id: 'topo',
    label: 'OpenTopo (Free Terrain)',
    shortLabel: 'OpenTopo Terrain',
    description: 'Topographic Contours, Elevation & Shaded Relief',
    maxZoom: 17,
    badge: 'Terrain',
    baseSource: new XYZ({
      url: 'https://tile.opentopomap.org/{z}/{x}/{y}.png',
      attributions: '© OpenTopoMap, © OpenStreetMap',
      maxZoom: 17,
      crossOrigin: 'anonymous',
    }),
  },
  {
    id: 'gibs',
    label: 'NASA Daily TrueColor (VIIRS)',
    shortLabel: 'NASA TrueColor',
    description: 'NASA EOSDIS VIIRS SNPP Daily TrueColor Composite',
    maxZoom: 9,
    badge: 'NASA GIBS',
    baseSource: new XYZ({
      url: 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_SNPP_CorrectedReflectance_TrueColor/default/default/GoogleMapsCompatible_Level9/{z}/{y}/{x}.jpg',
      attributions: '© NASA GIBS / EOSDIS',
      maxZoom: 9,
      crossOrigin: 'anonymous',
    }),
  },
]

interface BasemapCardOption extends BasemapOption {
  tileLabel: string
  previewBg: string
}

const basemapCardMeta: Record<BasemapId, { tileLabel: string; previewBg: string }> = {
  satellite: { tileLabel: 'Satellite', previewBg: 'linear-gradient(135deg, #1b4332 0%, #2d6a4f 45%, #40916c 100%)' },
  osm: { tileLabel: 'Street', previewBg: 'linear-gradient(135deg, #e7e5d8 0%, #d9e6c3 60%, #bfdbfe 100%)' },
  topo: { tileLabel: 'Terrain', previewBg: 'linear-gradient(135deg, #f3e8d2 0%, #d9c39e 55%, #b7d3a8 100%)' },
  light: { tileLabel: 'Light', previewBg: 'linear-gradient(135deg, #f8fafc 0%, #e2e8f0 100%)' },
  dark: { tileLabel: 'Dark', previewBg: 'linear-gradient(135deg, #0f172a 0%, #1e293b 100%)' },
  gibs: { tileLabel: 'NASA Daily', previewBg: 'linear-gradient(135deg, #0c4a6e 0%, #0369a1 55%, #0ea5e9 100%)' },
}

const basemapOrder: BasemapId[] = ['satellite', 'osm', 'topo', 'light', 'dark', 'gibs']

const basemapCards = computed<BasemapCardOption[]>(() =>
  basemapOrder
    .map((id) => {
      const bm = basemaps.find((b) => b.id === id)
      if (!bm) return null
      return { ...bm, ...basemapCardMeta[id] }
    })
    .filter((item): item is BasemapCardOption => item !== null)
)

interface QuickLayerCatalogItem {
  id: string
  url: string
  name: string
  title: string
  provider: string
  version: string
  styles: string
  format: string
  isLocalGeoServer: boolean
  bbox?: number[]
}

const quickLayerPresets = ref<any[]>([])
const isLoadingQuickPresets = ref(false)
const showQuickAddCatalog = ref(true)
const quickLayerFilter = ref<'curated' | 'geoserver' | 'all'>('curated')
const quickLayerSearch = ref('')

async function loadQuickLayerPresets() {
  if (isLoadingQuickPresets.value || quickLayerPresets.value.length > 0) return
  isLoadingQuickPresets.value = true
  try {
    quickLayerPresets.value = await api.getWmsPresets()
  } catch (err) {
    console.warn('Could not load quick WMS layer catalog:', err)
  } finally {
    isLoadingQuickPresets.value = false
  }
}

const quickLayerItems = computed<QuickLayerCatalogItem[]>(() => {
  const curated: QuickLayerCatalogItem[] = []
  const localGs: QuickLayerCatalogItem[] = []
  for (const service of quickLayerPresets.value) {
    const isLocalGeoServer = service.id === 'geoharvest-local-geoserver'
    const layers = service.default_layers || service.layers || []
    for (const layer of layers) {
      const cleanUrl = String(service.url || '').trim().split('?')[0]
      const cleanName = String(layer.name || '').trim()
      if (!cleanUrl || !cleanName) continue
      const entry: QuickLayerCatalogItem = {
        id: `${cleanUrl}__${cleanName}`,
        url: service.url,
        name: cleanName,
        title: layer.title || cleanName,
        provider: service.provider || service.name || 'OGC WMS',
        version: service.version || '1.1.1',
        styles: layer.styles || '',
        format: layer.format || 'image/png',
        isLocalGeoServer,
        bbox: Array.isArray(layer.bbox) && layer.bbox.length === 4 ? layer.bbox : undefined,
      }
      if (isLocalGeoServer) {
        localGs.push(entry)
      } else {
        curated.push(entry)
      }
    }
  }
  return [...curated, ...localGs]
})

const curatedQuickLayerCount = computed(
  () => quickLayerItems.value.filter((i) => !i.isLocalGeoServer).length
)
const geoServerQuickLayerCount = computed(
  () => quickLayerItems.value.filter((i) => i.isLocalGeoServer).length
)

const filteredQuickLayerItems = computed<QuickLayerCatalogItem[]>(() => {
  const q = quickLayerSearch.value.trim().toLowerCase()
  const base = quickLayerItems.value.filter((item) => {
    if (quickLayerFilter.value === 'curated') return !item.isLocalGeoServer
    if (quickLayerFilter.value === 'geoserver') return item.isLocalGeoServer
    return true
  })
  if (!q) return base.slice(0, 30)
  return base
    .filter(
      (item) =>
        item.title.toLowerCase().includes(q) ||
        item.name.toLowerCase().includes(q) ||
        item.provider.toLowerCase().includes(q)
    )
    .slice(0, 30)
})

function isQuickLayerAdded(item: QuickLayerCatalogItem): boolean {
  return harvestStore.activeWmsLayers.some((l) => l.id === item.id)
}

function toggleQuickWmsLayer(item: QuickLayerCatalogItem) {
  if (isQuickLayerAdded(item)) {
    harvestStore.removeWmsLayer(item.id)
    return
  }
  harvestStore.addWmsLayer({
    url: item.url,
    name: item.name,
    title: item.title,
    version: item.version,
    styles: item.styles,
    format: item.format,
    crs: 'EPSG:4326',
    bbox: item.bbox,
    opacity: 0.85,
    zoomToBbox: Boolean(item.bbox),
  })
}

function hideAllMapOverlays() {
  harvestStore.showGeoServerCoverage = false
  harvestStore.showHillshade = false
  harvestStore.showGraticule = false
  harvestStore.showTemperatureRadar = false
  harvestStore.showCloudCoverMap = false
  harvestStore.showSatelliteImagery = false
  harvestStore.activeWmsLayers.forEach((layer) => {
    layer.visible = false
  })
  if (props.rasterLayer) {
    rasterVisible.value = false
  }
}

watch(
  () => harvestStore.isLayersDrawerOpen,
  (isOpen) => {
    if (isOpen) {
      loadQuickLayerPresets()
    }
  },
  { immediate: true }
)

const legendColorPalettes = LEGEND_COLOR_PALETTES
const expandedWmsLegendId = ref<string | null>(null)
const showLayerLegendsEditor = ref<boolean>(false)

const vectorLegendEditorRows: Array<{
  key: 'geoserver' | 'aoi' | 'footprints' | 'selectedScenes' | 'graticule'
  fallback: string
}> = [
  { key: 'geoserver', fallback: 'Downloaded Areas (GeoServer)' },
  { key: 'aoi', fallback: 'Target AOI Boundary' },
  { key: 'footprints', fallback: 'Scene Footprints' },
  { key: 'selectedScenes', fallback: 'Selected Scenes' },
  { key: 'graticule', fallback: 'Coordinate Grid' },
]

function hexToRgba(hex: string, alpha: number): string {
  const cleaned = (hex || '').trim().replace(/^#/, '')
  let r = 56
  let g = 189
  let b = 248
  if (cleaned.length === 3) {
    r = parseInt(cleaned[0] + cleaned[0], 16)
    g = parseInt(cleaned[1] + cleaned[1], 16)
    b = parseInt(cleaned[2] + cleaned[2], 16)
  } else if (cleaned.length === 6) {
    r = parseInt(cleaned.slice(0, 2), 16)
    g = parseInt(cleaned.slice(2, 4), 16)
    b = parseInt(cleaned.slice(4, 6), 16)
  }
  if (!Number.isFinite(r) || !Number.isFinite(g) || !Number.isFinite(b)) {
    return `rgba(56, 189, 248, ${alpha})`
  }
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

function buildGradientCss(stops: LayerLegendStop[]): string {
  if (!stops || stops.length === 0) return 'linear-gradient(to right, #1e3a8a, #2dd4bf)'
  if (stops.length === 1) return stops[0].color
  return `linear-gradient(to right, ${stops.map((s) => s.color).join(', ')})`
}

const activeVectorLegendItems = computed(() => {
  const items: Array<{ key: string; label: string; color: string }> = []
  const leg = harvestStore.layerLegends
  if (harvestStore.showGeoServerCoverage && geoServerCoverageGroups.value.length > 0 && leg.geoserver.showInLegend) {
    items.push({ key: 'geoserver', label: leg.geoserver.label || 'Downloaded Areas', color: leg.geoserver.color })
  }
  if (harvestStore.hasAoi && leg.aoi.showInLegend) {
    items.push({ key: 'aoi', label: leg.aoi.label || 'Target AOI', color: leg.aoi.color })
  }
  if (harvestStore.showFootprintOutlines && harvestStore.searchResults.length > 0 && leg.footprints.showInLegend) {
    items.push({ key: 'footprints', label: leg.footprints.label || 'Scene Footprints', color: leg.footprints.color })
  }
  if (harvestStore.showFootprintOutlines && harvestStore.selectedSceneIds.size > 0 && leg.selectedScenes.showInLegend) {
    items.push({ key: 'selectedScenes', label: leg.selectedScenes.label || 'Selected Scenes', color: leg.selectedScenes.color })
  }
  if (harvestStore.showGraticule && leg.graticule.showInLegend) {
    items.push({ key: 'graticule', label: leg.graticule.label || 'Coordinate Grid', color: leg.graticule.color })
  }
  return items
})

const activeWmsLegendItems = computed(() =>
  harvestStore.activeWmsLayers.filter((l) => l.visible && l.legend?.enabled && l.legend.stops.length > 0)
)

const hasActiveMapLegends = computed(
  () =>
    activeVectorLegendItems.value.length > 0 ||
    activeWmsLegendItems.value.length > 0 ||
    (harvestStore.showTemperatureRadar && harvestStore.layerLegends.thermal.showInLegend) ||
    (harvestStore.showCloudCoverMap && harvestStore.layerLegends.clouds.showInLegend)
)

function openLegendEditor() {
  harvestStore.toggleLayersDrawer(true)
  showLayerLegendsEditor.value = true
  setTimeout(() => {
    document.getElementById('gh-layer-legends-editor')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, 60)
}

const activeBasemapMeta = computed(() => {
  return basemaps.find((b) => b.id === activeBasemap.value) || basemaps[0]
})

// OpenLayers Map and Layers
let olMap: OlMap | null = null
let baseTileLayer: TileLayer | null = null
let hillshadeTileLayer: TileLayer | null = null
let sceneImageGroup: Group | null = null
let refTileLayer: TileLayer | null = null
let cloudFractionLayer: TileLayer | null = null
let graticuleLayer: Graticule | null = null
let aoiSource: VectorSource = new VectorSource()
let aoiLayer: VectorLayer | null = null
let geoserverCoverageSource: VectorSource = new VectorSource()
let geoserverCoverageLayer: VectorLayer | null = null
let scenesSource: VectorSource = new VectorSource()
let scenesLayer: VectorLayer | null = null
let temperatureRadarLayer: TileLayer | null = null
let nasaGibsInfo: NasaGibsInfo | null = null
let measureSource: VectorSource = new VectorSource()
let measureLayer: VectorLayer | null = null
let weatherPointSource: VectorSource = new VectorSource()
let weatherPointLayer: VectorLayer | null = null
let wmsLayerGroup: Group | null = null
let workflowTileLayer: TileLayer<XYZ> | null = null
let currentDrawInteraction: Draw | null = null

// Active scene image layers indexed by scene ID
const activeSceneImageLayers = new Map<string, ImageLayer<ImageStatic>>()
const activeWmsTileLayers = new Map<string, TileLayer<TileWMS>>()

export interface MeasurementInfo {
  totalDistanceMeters: number
  formatted: {
    rawMeters: number
    km: string
    mi: string
    nm: string
    ft: string
    summary: string
  }
  straightLineMeters: number
  straightLineFormatted: {
    rawMeters: number
    km: string
    mi: string
    nm: string
    ft: string
    summary: string
  }
  segmentCount: number
  pointCount: number
  startCoord: [number, number]
  endCoord: [number, number]
  bearing: { degrees: number; compass: string } | null
  isCompleted: boolean
}

const activeDrawType = ref<'Polygon' | 'Box' | 'Measure' | null>(null)
const activeMeasurement = ref<MeasurementInfo | null>(null)
const liveMeasureLength = ref<number>(0)
const measureCopied = ref<boolean>(false)
const isMeasureHudCollapsed = ref<boolean>(false)
const mouseLon = ref<number | null>(null)
const mouseLat = ref<number | null>(null)
const currentZoom = ref<number>(7)

// Dock visibility flags — ensure empty columns collapse so the center map stays unobstructed
const hasLeftDockContent = computed(
  () => props.isLeftPanelOpen || harvestStore.isLayersDrawerOpen
)
const hasRightDockContent = computed(
  () =>
    props.isRightPanelOpen ||
    Boolean(activeMeasurement.value) ||
    activeDrawType.value === 'Measure' ||
    (harvestStore.showWeatherHud && Boolean(harvestStore.selectedWeatherPoint))
)

// Tooltip on hovering scene footprints & local GeoServer downloaded coverage areas
const hoveredScene = ref<{ id: string; cloud?: number } | null>(null)
const hoveredGeoServerArea = ref<{ id: string; label: string; layers: string[]; layerCount: number; bbox: number[] } | null>(null)
const hoverPos = ref<{ x: number; y: number }>({ x: 0, y: 0 })

interface GeoServerCoverageGroup {
  id: string
  label: string
  layers: string[]
  layerCount: number
  bbox: [number, number, number, number]
  areaDeg2: number
}

// Group local GeoServer layers sharing identical bounds into clean sky-blue area overlays
const geoServerCoverageGroups = computed<GeoServerCoverageGroup[]>(() => {
  const byKey = new Map<string, { bbox: [number, number, number, number]; layers: string[]; layerCount: number }>()
  for (const item of harvestStore.geoServerLayers || []) {
    const b = item?.bbox
    if (
      !Array.isArray(b) ||
      b.length !== 4 ||
      !b.every((n) => typeof n === 'number' && Number.isFinite(n)) ||
      b[0] >= b[2] ||
      b[1] >= b[3]
    ) {
      continue
    }
    // Clamp latitude to Web Mercator safe range so polygons never distort near poles
    const clamped: [number, number, number, number] = [
      Math.max(-180, Math.min(180, b[0])),
      Math.max(-85, Math.min(85, b[1])),
      Math.max(-180, Math.min(180, b[2])),
      Math.max(-85, Math.min(85, b[3])),
    ]
    if (clamped[0] >= clamped[2] || clamped[1] >= clamped[3]) continue
    const key = clamped.map((v) => v.toFixed(3)).join(',')
    const displayName = (item.title || item.name || item.qualified_name || 'GeoServer Layer')
      .replace(/^[0-9a-f]{12}_wgs84_/, '')
    const existing = byKey.get(key)
    if (existing) {
      existing.layerCount += 1
      if (!existing.layers.includes(displayName)) {
        existing.layers.push(displayName)
      }
    } else {
      byKey.set(key, { bbox: clamped, layers: [displayName], layerCount: 1 })
    }
  }

  const groups: GeoServerCoverageGroup[] = []
  byKey.forEach((val, key) => {
    const areaDeg2 = (val.bbox[2] - val.bbox[0]) * (val.bbox[3] - val.bbox[1])
    const label =
      val.layerCount === 1
        ? val.layers[0]
        : `${val.layers[0]} (+${val.layerCount - 1})`
    groups.push({
      id: `gs_area_${key}`,
      label,
      layers: val.layers,
      layerCount: val.layerCount,
      bbox: val.bbox,
      areaDeg2,
    })
  })
  // Render broader extents first so localized areas sit crisply on top
  groups.sort((a, b) => b.areaDeg2 - a.areaDeg2)
  return groups
})

function getGeoServerCoverageStyle(feature: any): Style {
  if (!harvestStore.showGeoServerCoverage) {
    return new Style()
  }
  const id = feature.getId() as string
  const isHovered = hoveredGeoServerArea.value?.id === id
  const opacityScale = Math.max(0.2, Math.min(1.0, harvestStore.geoServerCoverageOpacity))
  const fillAlpha = (isHovered ? 0.28 : 0.13) * opacityScale
  const strokeAlpha = Math.min(1, (isHovered ? 1.0 : 0.92) * Math.max(0.55, opacityScale))
  const baseHex = harvestStore.layerLegends.geoserver.color || '#38BDF8'
  return new Style({
    stroke: new Stroke({
      color: hexToRgba(baseHex, strokeAlpha),
      width: isHovered ? 2.5 : 2,
    }),
    fill: new Fill({
      color: hexToRgba(baseHex, Number(fillAlpha.toFixed(3))),
    }),
  })
}

function syncGeoServerCoverageFeatures() {
  geoserverCoverageSource.clear()
  for (const group of geoServerCoverageGroups.value) {
    try {
      const extent3857 = transformExtent(group.bbox, 'EPSG:4326', 'EPSG:3857')
      const poly = polygonFromExtent(extent3857)
      const feature = new Feature({
        geometry: poly,
        label: group.label,
        layers: group.layers,
        layerCount: group.layerCount,
        bbox: group.bbox,
        areaDeg2: group.areaDeg2,
      })
      feature.setId(group.id)
      geoserverCoverageSource.addFeature(feature)
    } catch {
      // Skip malformed extent
    }
  }
  if (geoserverCoverageLayer) {
    geoserverCoverageLayer.setVisible(harvestStore.showGeoServerCoverage)
  }
}

function getAoiStyle(): Style {
  const c = harvestStore.layerLegends.aoi.color || '#2DD4BF'
  return new Style({
    stroke: new Stroke({ color: c, width: 2.5 }),
    fill: new Fill({ color: hexToRgba(c, 0.16) }),
  })
}

function getSceneNormalStyle(): Style {
  const c = harvestStore.layerLegends.footprints.color || '#D6A12B'
  return new Style({
    stroke: new Stroke({ color: hexToRgba(c, 0.85), width: 1.5, lineDash: [4, 4] }),
    fill: new Fill({ color: hexToRgba(c, 0.06) }),
  })
}

function getSceneSelectedStyle(): Style {
  const c = harvestStore.layerLegends.selectedScenes.color || '#2DD4BF'
  return new Style({
    stroke: new Stroke({ color: c, width: 2.5 }),
    fill: new Fill({ color: hexToRgba(c, 0.22) }),
  })
}

function createGraticuleLayer(): Graticule {
  const c = harvestStore.layerLegends.graticule.color || '#FFFFFF'
  return new Graticule({
    strokeStyle: new Stroke({
      color: hexToRgba(c, 0.4),
      width: 1.1,
      lineDash: [2, 4],
    }),
    lonLabelStyle: new Text({
      font: '11px "JetBrains Mono", ui-monospace, monospace',
      textBaseline: 'bottom',
      fill: new Fill({ color: c }),
      stroke: new Stroke({ color: 'rgba(10, 17, 20, 0.85)', width: 3 }),
    }),
    latLabelStyle: new Text({
      font: '11px "JetBrains Mono", ui-monospace, monospace',
      textAlign: 'end',
      fill: new Fill({ color: c }),
      stroke: new Stroke({ color: 'rgba(10, 17, 20, 0.85)', width: 3 }),
    }),
    showLabels: true,
    wrapX: false,
    zIndex: 6,
    visible: harvestStore.showGraticule,
  })
}

function rebuildGraticuleLayer() {
  if (!olMap) return
  if (graticuleLayer) {
    olMap.removeLayer(graticuleLayer)
  }
  graticuleLayer = createGraticuleLayer()
  olMap.addLayer(graticuleLayer)
}

// Scenes that should have georeferenced raster imagery rendered
const targetScenesToRender = computed<SearchResultItem[]>(() => {
  if (!harvestStore.showSatelliteImagery || harvestStore.discoveryMode === 'toposheet') return []
  if (harvestStore.satelliteImageryMode === 'selected') {
    return harvestStore.searchResults.filter(
      (s) =>
        harvestStore.selectedSceneIds.has(s.id) &&
        !!s.thumbnail_url &&
        s.bbox &&
        s.bbox.length === 4 &&
        s.bbox[0] !== s.bbox[2] &&
        s.bbox[1] !== s.bbox[3]
    )
  }
  return harvestStore.searchResults.filter(
    (s) =>
      !!s.thumbnail_url &&
      s.bbox &&
      s.bbox.length === 4 &&
      s.bbox[0] !== s.bbox[2] &&
      s.bbox[1] !== s.bbox[3]
  )
})

const renderedImageryCount = computed(() => targetScenesToRender.value.length)
const activeWmsCount = computed(() => harvestStore.activeWmsLayers.filter((l) => l.visible).length)
const totalActiveOverlayCount = computed(
  () => (harvestStore.showSatelliteImagery ? renderedImageryCount.value : 0)
    + activeWmsCount.value
    + (harvestStore.showGeoServerCoverage && geoServerCoverageGroups.value.length > 0 ? 1 : 0)
    + Number(harvestStore.showHillshade)
    + Number(harvestStore.showGraticule)
    + Number(harvestStore.showTemperatureRadar)
    + Number(harvestStore.showCloudCoverMap)
    + Number(!!props.rasterLayer && rasterVisible.value)
)

onMounted(() => {
  if (!mapContainer.value) return

  // 1. Base Tile Layer (z: 1)
  const defaultBm = basemaps.find((b) => b.id === activeBasemap.value) || basemaps[0]
  baseTileLayer = new TileLayer({
    source: defaultBm.baseSource,
    zIndex: 1,
  })

  // 2. Global Hillshade Layer (z: 2)
  hillshadeTileLayer = new TileLayer({
    source: new XYZ({
      url: 'https://server.arcgisonline.com/ArcGIS/rest/services/Elevation/World_Hillshade/MapServer/tile/{z}/{y}/{x}',
      maxZoom: 18,
      crossOrigin: 'anonymous',
    }),
    opacity: 0.55,
    zIndex: 2,
    visible: harvestStore.showHillshade,
  })

  // 3. Satellite Scene Image Group (z: 3)
  sceneImageGroup = new Group({
    zIndex: 3,
    visible: harvestStore.showSatelliteImagery,
  })

  // 4. Reference Boundaries & Labels (z: 4)
  refTileLayer = new TileLayer({
    source: new XYZ({
      url: 'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
      maxZoom: 19,
      crossOrigin: 'anonymous',
    }),
    zIndex: 4,
    visible: harvestStore.showBoundariesLabels,
  })

  // 5. NASA GIBS Cloud Fraction Day (z: 5)
  cloudFractionLayer = new TileLayer({
    source: new XYZ({
      url: 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/MODIS_Terra_Cloud_Fraction_Day/default/default/GoogleMapsCompatible_Level6/{z}/{y}/{x}.png',
      attributions: '© NASA GIBS MODIS Cloud Fraction',
      maxZoom: 6,
      crossOrigin: 'anonymous',
    }),
    opacity: harvestStore.cloudCoverOpacity,
    zIndex: 5,
    visible: harvestStore.showCloudCoverMap,
  })

  // 6. Lat/Lon Coordinate Graticule (z: 6)
  graticuleLayer = createGraticuleLayer()

  // 6.5. Local GeoServer Downloaded Areas Overlay (customizable legend color, z: 6.5)
  // Custom className keeps its canvas separate so ambient theme sampling only reads basemap pixels
  geoserverCoverageLayer = new VectorLayer({
    className: 'ol-layer-geoserver-coverage',
    source: geoserverCoverageSource,
    style: (feature) => getGeoServerCoverageStyle(feature),
    zIndex: 6.5,
    visible: harvestStore.showGeoServerCoverage,
  })

  // 7. Vector Scene Footprints Outlines (z: 7)
  scenesLayer = new VectorLayer({
    source: scenesSource,
    style: (feature) => {
      if (!harvestStore.showFootprintOutlines) {
        return new Style()
      }
      const id = feature.getId() as string
      if (id && harvestStore.selectedSceneIds.has(id)) {
        return getSceneSelectedStyle()
      }
      return getSceneNormalStyle()
    },
    zIndex: 7,
  })

  // 8. Global Temperature Radar (z: 8)
  temperatureRadarLayer = new TileLayer({
    source: getTemperatureRadarSource(harvestStore.temperatureRadarMode),
    opacity: harvestStore.temperatureRadarOpacity,
    zIndex: 8,
    visible: harvestStore.showTemperatureRadar,
  })

  // 8.5. OGC WMS Overlay Group (z: 9)
  wmsLayerGroup = new Group({
    zIndex: 9,
    visible: true,
  })

  // 9. Target AOI Polygon (z: 10)
  aoiLayer = new VectorLayer({
    source: aoiSource,
    style: () => getAoiStyle(),
    zIndex: 10,
  })

  // 9.5. Clicked Atmospheric Weather Point Marker (z: 14)
  weatherPointLayer = new VectorLayer({
    source: weatherPointSource,
    style: new Style({
      image: new CircleStyle({
        radius: 6,
        fill: new Fill({ color: '#E5AF35' }),
        stroke: new Stroke({ color: '#ffffff', width: 2 }),
      }),
    }),
    zIndex: 14,
  })

  // 10. Aerial Distance Measurement Layer (z: 15)
  measureLayer = new VectorLayer({
    source: measureSource,
    style: (feature) => getMeasureStyles(feature),
    zIndex: 15,
  })

  workflowTileLayer = new TileLayer({ visible: false, zIndex: 9.5 })
  olMap = new OlMap({
    target: mapContainer.value,
    layers: [
      baseTileLayer,
      hillshadeTileLayer,
      sceneImageGroup,
      refTileLayer,
      cloudFractionLayer,
      graticuleLayer,
      geoserverCoverageLayer,
      scenesLayer,
      temperatureRadarLayer,
      wmsLayerGroup,
      workflowTileLayer,
      aoiLayer,
      weatherPointLayer,
      measureLayer,
    ],
    view: new View({
      center: fromLonLat([77.5771, 34.1526]), // Leh, Ladakh
      zoom: 6.2,
      maxZoom: 19,
      minZoom: 2,
    }),
  })

  // Postrender & Moveend handlers: track compass rotation and sample center ambient color
  olMap.on('postrender', () => {
    if (olMap) {
      mapRotation.value = olMap.getView().getRotation() || 0
    }
    sampleCenterAmbientColor(false)
  })

  olMap.on('moveend', () => {
    if (olMap) {
      const currentView = olMap.getView()
      currentZoom.value = currentView.getZoom() || 7
      harvestStore.mapCursorCoords.zoom = currentZoom.value
    }
    sampleCenterAmbientColor(true)
  })

  // Pointer move handler: update coordinates and scene hover
  olMap.on('pointermove', (evt) => {
    if (evt.dragging) return
    const coords = toLonLat(evt.coordinate)
    mouseLon.value = coords[0]
    mouseLat.value = coords[1]
    harvestStore.mapCursorCoords.lon = coords[0]
    harvestStore.mapCursorCoords.lat = coords[1]

    if (olMap) {
      const currentView = olMap.getView()
      currentZoom.value = currentView.getZoom() || 7
      harvestStore.mapCursorCoords.zoom = currentZoom.value
    }

    // Inspect feature at cursor (search scenes take precedence; otherwise inspect smallest sky-blue GeoServer area)
    let foundScene: { id: string; cloud?: number } | null = null
    let foundGsArea: { id: string; label: string; layers: string[]; layerCount: number; bbox: number[]; areaDeg2: number } | null = null
    olMap?.forEachFeatureAtPixel(evt.pixel, (feature, layer) => {
      if (layer === scenesLayer) {
        const id = feature.getId() as string
        const cloud = feature.get('cloud')
        if (id) {
          foundScene = { id, cloud }
          return true
        }
      } else if (layer === geoserverCoverageLayer && harvestStore.showGeoServerCoverage) {
        const id = feature.getId() as string
        const layers = feature.get('layers') as string[] | undefined
        const layerCount = Number(feature.get('layerCount') ?? layers?.length ?? 0)
        const bbox = feature.get('bbox') as number[] | undefined
        const label = feature.get('label') as string | undefined
        const areaDeg2 = Number(feature.get('areaDeg2') ?? Number.POSITIVE_INFINITY)
        if (id && layers && bbox && (!foundGsArea || areaDeg2 < foundGsArea.areaDeg2)) {
          foundGsArea = { id, label: label || layers[0] || id, layers, layerCount, bbox, areaDeg2 }
        }
      }
    })

    const prevGsId = hoveredGeoServerArea.value?.id || null
    if (foundScene) {
      hoveredScene.value = foundScene
      hoveredGeoServerArea.value = null
      hoverPos.value = { x: evt.pixel[0], y: evt.pixel[1] }
      if (mapContainer.value) mapContainer.value.style.cursor = 'pointer'
    } else if (foundGsArea) {
      const matched = foundGsArea as { id: string; label: string; layers: string[]; layerCount: number; bbox: number[] }
      hoveredScene.value = null
      hoveredGeoServerArea.value = {
        id: matched.id,
        label: matched.label,
        layers: matched.layers,
        layerCount: matched.layerCount,
        bbox: matched.bbox,
      }
      hoverPos.value = { x: evt.pixel[0], y: evt.pixel[1] }
      if (mapContainer.value) {
        mapContainer.value.style.cursor = activeDrawType.value ? 'crosshair' : 'default'
      }
    } else {
      hoveredScene.value = null
      hoveredGeoServerArea.value = null
      if (mapContainer.value) {
        mapContainer.value.style.cursor = activeDrawType.value ? 'crosshair' : 'default'
      }
    }
    if ((hoveredGeoServerArea.value?.id || null) !== prevGsId) {
      geoserverCoverageLayer?.changed()
    }
  })

  // Click handler: toggle scene selection and always load clicked point telemetry (temp, precip, altitude, lat/lon)
  olMap.on('singleclick', (evt) => {
    if (activeDrawType.value) return // Drawing takes precedence
    if (props.inspectRaster && props.rasterLayer && rasterVisible.value) {
      const [lon, lat] = toLonLat(evt.coordinate)
      emit('rasterPoint', lon, lat)
      return
    }
    olMap?.forEachFeatureAtPixel(evt.pixel, (feature, layer) => {
      if (layer === scenesLayer) {
        const id = feature.getId() as string
        if (id) {
          harvestStore.toggleSceneSelection(id)
          return true
        }
      }
    })

    const [lon, lat] = toLonLat(evt.coordinate)
    harvestStore.showWeatherHud = true
    harvestStore.fetchLiveWeather(lat, lon)
  })

  // Global listeners
  window.addEventListener('keydown', handleKeyDown)
  document.addEventListener('click', handleDocumentClick)

  // Initialize scene raster layers & local GeoServer sky-blue coverage overlay
  updateSceneImageLayers()
  updateWmsLayers()
  updateWorkflowLayer()
  syncGeoServerCoverageFeatures()
  harvestStore.fetchGeoServerLayers()
  if (props.rasterLayer) fitMapToBBox(props.rasterLayer.bounds)

  if (
    harvestStore.mapCommand?.type === 'ZoomToBBox' &&
    Array.isArray(harvestStore.mapCommand.payload) &&
    Date.now() - (harvestStore.mapCommand.timestamp || 0) < 10000
  ) {
    fitMapToBBox(harvestStore.mapCommand.payload)
  }

  harvestStore.activeBasemapLabel = defaultBm.shortLabel
  sampleCenterAmbientColor(true)
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeyDown)
  document.removeEventListener('click', handleDocumentClick)
  if (olMap) {
    olMap.setTarget(undefined)
    olMap = null
  }
})

function handleKeyDown(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    if (isPlaceDropdownOpen.value) {
      isPlaceDropdownOpen.value = false
    }
    if (activeDrawType.value === 'Measure') {
      cancelMeasure()
    } else if (activeDrawType.value) {
      cancelDraw()
    }
  } else if (e.key === 'Backspace' && activeDrawType.value === 'Measure') {
    removeLastMeasurePoint()
  } else if (e.key === 'Enter' && activeDrawType.value === 'Measure') {
    finishMeasure()
  }
}

function handleDocumentClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  if (isPlaceDropdownOpen.value && !target.closest('.place-search-container')) {
    isPlaceDropdownOpen.value = false
  }
}

function selectBasemap(id: BasemapId) {
  activeBasemap.value = id
  const target = basemaps.find((b) => b.id === id)
  if (target && baseTileLayer) {
    baseTileLayer.setSource(target.baseSource)
    harvestStore.activeBasemapLabel = target.shortLabel
    setTimeout(() => sampleCenterAmbientColor(true), 250)
  }
}

const previousBasemap = ref<BasemapId>(harvestStore.uiTheme === 'day' ? 'light' : 'dark')

watch(
  () => harvestStore.uiTheme,
  (theme) => {
    if (activeBasemap.value === 'light' || activeBasemap.value === 'dark') {
      selectBasemap(theme === 'day' ? 'light' : 'dark')
    }
  }
)

const isImageryActive = computed(() => {
  return activeBasemap.value === 'satellite' || (harvestStore.showSatelliteImagery && renderedImageryCount.value > 0)
})

function toggleImagery() {
  if (isImageryActive.value) {
    const fallback: BasemapId = harvestStore.uiTheme === 'day' ? 'light' : 'dark'
    selectBasemap(previousBasemap.value === 'satellite' ? fallback : previousBasemap.value)
    harvestStore.showSatelliteImagery = false
  } else {
    if (activeBasemap.value !== 'satellite') {
      previousBasemap.value = activeBasemap.value
    }
    selectBasemap('satellite')
    harvestStore.showSatelliteImagery = true
  }
}

function updateSceneImageLayers() {
  if (!sceneImageGroup) return

  const scenes = targetScenesToRender.value
  const currentIds = new Set(scenes.map((s) => s.id))
  const layersCollection = sceneImageGroup.getLayers()

  // 1. Remove layers no longer in target
  for (const [id, layer] of activeSceneImageLayers.entries()) {
    if (!currentIds.has(id)) {
      layersCollection.remove(layer)
      activeSceneImageLayers.delete(id)
    }
  }

  // 2. Add or update layers for target scenes
  for (const scene of scenes) {
    if (!scene.bbox || scene.bbox.length < 4 || !scene.thumbnail_url) continue

    let layer = activeSceneImageLayers.get(scene.id)
    if (!layer) {
      try {
        const [minLon, minLat, maxLon, maxLat] = scene.bbox
        const extent3857 = transformExtent([minLon, minLat, maxLon, maxLat], 'EPSG:4326', 'EPSG:3857')

        layer = new ImageLayer({
          source: new ImageStatic({
            url: scene.thumbnail_url,
            imageExtent: extent3857,
            projection: 'EPSG:3857',
            crossOrigin: 'anonymous',
          }),
          opacity: harvestStore.satelliteImageryOpacity,
        })

        activeSceneImageLayers.set(scene.id, layer)
        layersCollection.push(layer)
      } catch (err) {
        console.warn(`Failed to create ImageStatic layer for scene ${scene.id}:`, err)
      }
    } else {
      layer.setOpacity(harvestStore.satelliteImageryOpacity)
    }
  }
}

function formatDistance(meters: number) {
  const km = meters >= 1000 ? `${(meters / 1000).toFixed(2)} km` : `${Math.round(meters)} m`
  const miles = `${(meters / 1609.344).toFixed(2)} mi`
  const nauticalMiles = `${(meters / 1852).toFixed(2)} NM`
  const feet = `${Math.round(meters * 3.28084).toLocaleString()} ft`
  return {
    rawMeters: meters,
    km,
    mi: miles,
    nm: nauticalMiles,
    ft: feet,
    summary: meters >= 1000 ? `${(meters / 1000).toFixed(2)} km` : `${Math.round(meters)} m`,
  }
}

function calculateBearing(lon1: number, lat1: number, lon2: number, lat2: number): { degrees: number; compass: string } {
  const toRad = (deg: number) => (deg * Math.PI) / 180
  const toDeg = (rad: number) => (rad * 180) / Math.PI
  const phi1 = toRad(lat1)
  const phi2 = toRad(lat2)
  const deltaLambda = toRad(lon2 - lon1)

  const y = Math.sin(deltaLambda) * Math.cos(phi2)
  const x = Math.cos(phi1) * Math.sin(phi2) - Math.sin(phi1) * Math.cos(deltaLambda)
  let theta = toDeg(Math.atan2(y, x))
  theta = (theta + 360) % 360

  const directions = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW']
  const index = Math.round(theta / 22.5) % 16
  return { degrees: Math.round(theta * 10) / 10, compass: directions[index] }
}

function updateMeasurementInfo(geom: LineString, isCompleted: boolean) {
  const coords3857 = geom.getCoordinates()
  if (coords3857.length < 2) return

  const totalLength = getLength(geom, { projection: 'EPSG:3857' })
  const coordsLonLat = coords3857.map((c) => toLonLat(c) as [number, number])
  const start = coordsLonLat[0]
  const end = coordsLonLat[coordsLonLat.length - 1]

  const straightLineMeters = getDistance(start, end)
  const bearing = calculateBearing(start[0], start[1], end[0], end[1])

  activeMeasurement.value = {
    totalDistanceMeters: totalLength,
    formatted: formatDistance(totalLength),
    straightLineMeters,
    straightLineFormatted: formatDistance(straightLineMeters),
    segmentCount: coords3857.length - 1,
    pointCount: coords3857.length,
    startCoord: start,
    endCoord: end,
    bearing,
    isCompleted,
  }
}

function getMeasureStyles(feature: any) {
  const geom = feature.getGeometry()
  if (!(geom instanceof LineString)) return []

  const totalLength = getLength(geom, { projection: 'EPSG:3857' })
  const formatted = formatDistance(totalLength)
  const coords = geom.getCoordinates()

  const styles: Style[] = [
    new Style({
      stroke: new Stroke({
        color: 'rgba(0, 0, 0, 0.75)',
        width: 6,
      }),
    }),
    new Style({
      stroke: new Stroke({
        color: '#E5AF35',
        width: 3.5,
        lineDash: [8, 6],
      }),
      text: new Text({
        text: `${formatted.km} (${formatted.mi})`,
        font: 'bold 12px "JetBrains Mono", ui-monospace, monospace',
        placement: 'line',
        fill: new Fill({ color: '#FFF8E8' }),
        stroke: new Stroke({ color: '#641832', width: 4 }),
        offsetY: -12,
      }),
    }),
  ]

  coords.forEach((coord: any, index: number) => {
    const isStart = index === 0
    const isEnd = index === coords.length - 1
    styles.push(
      new Style({
        geometry: new Point(coord),
        image: new CircleStyle({
          radius: isStart || isEnd ? 6.5 : 4.5,
          fill: new Fill({
            color: isStart ? '#10b981' : isEnd ? '#ef4444' : '#E5AF35',
          }),
          stroke: new Stroke({
            color: '#ffffff',
            width: 2,
          }),
        }),
      })
    )
  })

  return styles
}

function startMeasure() {
  if (!olMap) return

  if (activeDrawType.value && activeDrawType.value !== 'Measure') {
    cancelDraw()
  }

  if (activeDrawType.value === 'Measure') {
    cancelMeasure()
    return
  }

  if (currentDrawInteraction) {
    olMap.removeInteraction(currentDrawInteraction)
    currentDrawInteraction = null
  }

  activeDrawType.value = 'Measure'
  isMeasureHudCollapsed.value = false
  measureSource.clear()
  activeMeasurement.value = null
  liveMeasureLength.value = 0

  currentDrawInteraction = new Draw({
    source: measureSource,
    type: 'LineString',
    style: (feature: any) => {
      const geom = feature.getGeometry()
      if (geom instanceof LineString) {
        const totalLength = getLength(geom, { projection: 'EPSG:3857' })
        const formatted = formatDistance(totalLength)
        const coords = geom.getCoordinates()
        const styles: Style[] = [
          new Style({
            stroke: new Stroke({
              color: 'rgba(0, 0, 0, 0.65)',
              width: 5,
            }),
          }),
          new Style({
            stroke: new Stroke({
              color: '#E5AF35',
              width: 3,
              lineDash: [6, 6],
            }),
            text: new Text({
              text: formatted.summary,
              font: 'bold 12px "JetBrains Mono", ui-monospace, monospace',
              placement: 'line',
              fill: new Fill({ color: '#FFF8E8' }),
              stroke: new Stroke({ color: '#641832', width: 4 }),
              offsetY: -12,
            }),
          }),
        ]
        coords.forEach((c: any, i: number) => {
          styles.push(
            new Style({
              geometry: new Point(c),
              image: new CircleStyle({
                radius: i === 0 ? 6 : 4,
                fill: new Fill({ color: i === 0 ? '#10b981' : '#E5AF35' }),
                stroke: new Stroke({ color: '#ffffff', width: 2 }),
              }),
            })
          )
        })
        return styles
      }
      if (geom instanceof Point) {
        return new Style({
          image: new CircleStyle({
            radius: 6,
            fill: new Fill({ color: '#E5AF35' }),
            stroke: new Stroke({ color: '#ffffff', width: 2 }),
          }),
        })
      }
      return new Style()
    },
  })

  currentDrawInteraction.on('drawstart', (evt) => {
    const sketch = evt.feature
    sketch.getGeometry()?.on('change', (geomEvt) => {
      const geom = geomEvt.target as LineString
      if (geom) {
        const length = getLength(geom, { projection: 'EPSG:3857' })
        liveMeasureLength.value = length
        updateMeasurementInfo(geom, false)
      }
    })
  })

  currentDrawInteraction.on('drawend', (evt) => {
    const feature = evt.feature
    const geom = feature.getGeometry() as LineString
    if (geom) {
      const length = getLength(geom, { projection: 'EPSG:3857' })
      liveMeasureLength.value = length
      updateMeasurementInfo(geom, true)
    }

    if (olMap && currentDrawInteraction) {
      olMap.removeInteraction(currentDrawInteraction)
      currentDrawInteraction = null
    }
    activeDrawType.value = null
  })

  olMap.addInteraction(currentDrawInteraction)
}

function finishMeasure() {
  if (currentDrawInteraction && activeDrawType.value === 'Measure') {
    currentDrawInteraction.finishDrawing()
  }
}

function removeLastMeasurePoint() {
  if (currentDrawInteraction && activeDrawType.value === 'Measure') {
    currentDrawInteraction.removeLastPoint()
  }
}

function cancelMeasure() {
  if (olMap && currentDrawInteraction && activeDrawType.value === 'Measure') {
    olMap.removeInteraction(currentDrawInteraction)
    currentDrawInteraction = null
  }
  activeDrawType.value = null
}

function clearMeasure() {
  cancelMeasure()
  measureSource.clear()
  activeMeasurement.value = null
  liveMeasureLength.value = 0
}

async function copyMeasurement() {
  if (!activeMeasurement.value) return
  const m = activeMeasurement.value
  const text = `Aerial Distance: ${m.formatted.km} (${m.formatted.mi} / ${m.formatted.nm})\nStraight Line: ${m.straightLineFormatted.km}\nBearing: ${m.bearing?.degrees}° (${m.bearing?.compass})\nPoints: ${m.pointCount} | Segments: ${m.segmentCount}\nStart: [${m.startCoord[0].toFixed(5)}, ${m.startCoord[1].toFixed(5)}]\nEnd: [${m.endCoord[0].toFixed(5)}, ${m.endCoord[1].toFixed(5)}]`
  try {
    await navigator.clipboard.writeText(text)
    measureCopied.value = true
    setTimeout(() => {
      measureCopied.value = false
    }, 2000)
  } catch (e) {
    console.error('Failed to copy measurement', e)
  }
}

function startDraw(type: 'Polygon' | 'Box') {
  if (!olMap) return
  if (activeDrawType.value === 'Measure') {
    cancelMeasure()
  }
  if (currentDrawInteraction) {
    olMap.removeInteraction(currentDrawInteraction)
    currentDrawInteraction = null
  }

  if (activeDrawType.value === type) {
    activeDrawType.value = null
    return
  }

  activeDrawType.value = type
  aoiSource.clear()

  if (type === 'Box') {
    currentDrawInteraction = new Draw({
      source: aoiSource,
      type: 'Circle',
      geometryFunction: createBox(),
    })
  } else {
    currentDrawInteraction = new Draw({
      source: aoiSource,
      type: 'Polygon',
    })
  }

  currentDrawInteraction.on('drawend', async (event) => {
    activeDrawType.value = null
    if (olMap && currentDrawInteraction) {
      olMap.removeInteraction(currentDrawInteraction)
      currentDrawInteraction = null
    }

    const feature = event.feature
    const format = new GeoJSON()
    const geojson = format.writeFeatureObject(feature, {
      dataProjection: 'EPSG:4326',
      featureProjection: 'EPSG:3857',
    })

    const analysis = await api.validateAOI(geojson.geometry)
    harvestStore.setAoi(geojson, analysis)
  })

  olMap.addInteraction(currentDrawInteraction)
}

function cancelDraw() {
  if (activeDrawType.value === 'Measure') {
    cancelMeasure()
    return
  }
  if (olMap && currentDrawInteraction) {
    olMap.removeInteraction(currentDrawInteraction)
    currentDrawInteraction = null
  }
  activeDrawType.value = null
}

function clearAoi() {
  cancelDraw()
  aoiSource.clear()
  harvestStore.clearAoi()
}

function zoomToAoi() {
  if (!olMap || aoiSource.isEmpty()) return
  const extent = aoiSource.getExtent()
  olMap.getView().fit(extent, { padding: [60, 60, 60, 60], duration: 800 })
}


// Watch store AOI updates (sample loaded or GeoJSON uploaded)
watch(
  () => harvestStore.aoi,
  (newAoi) => {
    if (!olMap) return
    aoiSource.clear()
    if (!newAoi) return

    const format = new GeoJSON()
    try {
      const features = format.readFeatures(newAoi, {
        dataProjection: 'EPSG:4326',
        featureProjection: 'EPSG:3857',
      })
      aoiSource.addFeatures(features)
      zoomToAoi()
    } catch (e) {
      console.error('Failed to parse AOI for map display', e)
    }
  },
  { deep: true }
)

// Watch search results and update footprints
watch(
  () => harvestStore.searchResults,
  (scenes) => {
    if (!olMap) return
    scenesSource.clear()
    if (!scenes || scenes.length === 0) return

    const format = new GeoJSON()
    scenes.forEach((scene) => {
      try {
        if (scene.geometry) {
          const feature = format.readFeature(
            {
              type: 'Feature',
              id: scene.id,
              geometry: scene.geometry,
              properties: { id: scene.id, cloud: scene.cloud_cover },
            },
            {
              dataProjection: 'EPSG:4326',
              featureProjection: 'EPSG:3857',
            }
          )
          if (feature && !Array.isArray(feature)) {
            scenesSource.addFeature(feature)
          }
        }
      } catch (e) {
        // Skip malformed geometry
      }
    })
  },
  { deep: true }
)

// Re-render scene styles and imagery layers when selected scenes change
watch(
  () => harvestStore.selectedSceneIds,
  () => {
    scenesSource.changed()
    updateSceneImageLayers()
  },
  { deep: true }
)

// Synchronize satellite image layers whenever target scenes change
watch(
  targetScenesToRender,
  () => {
    updateSceneImageLayers()
  },
  { deep: true }
)

// Reactively update opacity across all image layers
watch(
  () => harvestStore.satelliteImageryOpacity,
  (newVal) => {
    activeSceneImageLayers.forEach((layer) => {
      layer.setOpacity(newVal)
    })
  }
)

// Toggle satellite imagery visibility
watch(
  () => harvestStore.showSatelliteImagery,
  (val) => {
    if (sceneImageGroup) {
      sceneImageGroup.setVisible(val)
    }
    updateSceneImageLayers()
  }
)

// Toggle footprint outlines
watch(
  () => harvestStore.showFootprintOutlines,
  () => {
    scenesSource.changed()
  }
)

// Sync local GeoServer downloaded coverage sky-blue overlay
watch(
  geoServerCoverageGroups,
  () => {
    syncGeoServerCoverageFeatures()
  },
  { deep: true }
)

watch(
  () => [harvestStore.showGeoServerCoverage, harvestStore.geoServerCoverageOpacity],
  () => {
    if (geoserverCoverageLayer) {
      geoserverCoverageLayer.setVisible(harvestStore.showGeoServerCoverage)
      geoserverCoverageLayer.changed()
    }
    if (!harvestStore.showGeoServerCoverage) {
      hoveredGeoServerArea.value = null
    }
  }
)

// Toggle reference boundaries and place names
watch(
  () => harvestStore.showBoundariesLabels,
  (val) => {
    if (refTileLayer) {
      refTileLayer.setVisible(val)
    }
  }
)

// Toggle lat/lon graticule coordinate grid
watch(
  () => harvestStore.showGraticule,
  (val) => {
    if (graticuleLayer) {
      graticuleLayer.setVisible(val)
    }
  }
)

// Toggle global terrain hillshade
watch(
  () => harvestStore.showHillshade,
  (val) => {
    if (hillshadeTileLayer) {
      hillshadeTileLayer.setVisible(val)
    }
  }
)

// Live Weather & Temperature Radar Helper Methods
function getTemperatureRadarSource(mode: 'surface' | 'air') {
  const url = mode === 'air'
    ? nasaGibsInfo?.temperature_air_url_template
    : nasaGibsInfo?.temperature_surface_url_template
  return new XYZ({
    url: url || (mode === 'air'
      ? 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/AIRS_L3_Surface_Air_Temperature_Daily_Day/default/default/GoogleMapsCompatible_Level6/{z}/{y}/{x}.png'
      : 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/MODIS_Terra_Land_Surface_Temp_Day/default/default/GoogleMapsCompatible_Level7/{z}/{y}/{x}.png'),
    attributions: mode === 'air'
      ? '© NASA GIBS AIRS Surface Air Temperature'
      : '© NASA GIBS MODIS Land Surface Temp',
    maxZoom: mode === 'air' ? 6 : 7,
    crossOrigin: 'anonymous',
  })
}

async function refreshTemperatureRadarSource() {
  try {
    nasaGibsInfo = await api.getNasaGibsInfo()
    temperatureRadarLayer?.setSource(getTemperatureRadarSource(harvestStore.temperatureRadarMode))
  } catch (error) {
    console.warn('Could not load the latest NASA GIBS temperature layer metadata:', error)
  }
}

const clickedWeatherCoordText = computed(() => {
  const pt = harvestStore.selectedWeatherPoint
  if (!pt) return ''
  return `${pt.lat.toFixed(4)}°, ${pt.lon.toFixed(4)}°`
})

function syncWeatherPointMarker() {
  weatherPointSource.clear()
  if (harvestStore.showWeatherHud && harvestStore.selectedWeatherPoint) {
    const { lat, lon } = harvestStore.selectedWeatherPoint
    weatherPointSource.addFeature(
      new Feature({
        geometry: new Point(fromLonLat([lon, lat])),
      })
    )
  }
}

watch(
  () => harvestStore.selectedWeatherPoint,
  () => {
    syncWeatherPointMarker()
  },
  { deep: true }
)

watch(
  () => harvestStore.showWeatherHud,
  (visible) => {
    if (!visible) {
      harvestStore.clearLiveWeather()
    }
    syncWeatherPointMarker()
  }
)

async function refreshLiveWeather() {
  const pt =
    harvestStore.selectedWeatherPoint ||
    (harvestStore.liveWeather
      ? { lat: harvestStore.liveWeather.latitude, lon: harvestStore.liveWeather.longitude }
      : null)
  if (!pt) return
  await harvestStore.fetchLiveWeather(pt.lat, pt.lon, true)
}

// Watch Temperature Radar toggle
watch(
  () => harvestStore.showTemperatureRadar,
  (val) => {
    if (temperatureRadarLayer) {
      temperatureRadarLayer.setVisible(val)
    }
  }
)

// Watch Temperature Radar opacity
watch(
  () => harvestStore.temperatureRadarOpacity,
  (val) => {
    if (temperatureRadarLayer) {
      temperatureRadarLayer.setOpacity(val)
    }
  }
)

// Watch Temperature Radar mode (surface 1km vs atmospheric air)
watch(
  () => harvestStore.temperatureRadarMode,
  (mode) => {
    if (temperatureRadarLayer) {
      temperatureRadarLayer.setSource(getTemperatureRadarSource(mode))
    }
  }
)

// Watch Cloud Cover Map toggle
watch(
  () => harvestStore.showCloudCoverMap,
  (val) => {
    if (cloudFractionLayer) {
      cloudFractionLayer.setVisible(val)
    }
  }
)

// Watch Cloud Cover Map opacity
watch(
  () => harvestStore.cloudCoverOpacity,
  (val) => {
    if (cloudFractionLayer) {
      cloudFractionLayer.setOpacity(val)
    }
  }
)

function fitMapToBBox(bbox?: number[]) {
  if (!olMap || !Array.isArray(bbox) || bbox.length !== 4) return
  try {
    const minLon = Math.max(-180, Math.min(180, Number(bbox[0])))
    const minLat = Math.max(-85, Math.min(85, Number(bbox[1])))
    const maxLon = Math.max(-180, Math.min(180, Number(bbox[2])))
    const maxLat = Math.max(-85, Math.min(85, Number(bbox[3])))
    if (
      !Number.isFinite(minLon) ||
      !Number.isFinite(minLat) ||
      !Number.isFinite(maxLon) ||
      !Number.isFinite(maxLat) ||
      minLon >= maxLon ||
      minLat >= maxLat
    ) {
      return
    }
    const ext3857 = transformExtent([minLon, minLat, maxLon, maxLat], 'EPSG:4326', 'EPSG:3857')
    if (ext3857.every((n) => Number.isFinite(n))) {
      olMap.getView().fit(ext3857, { padding: [50, 50, 50, 50], duration: 500, maxZoom: 14 })
    }
  } catch (e) {
    console.warn('Could not fit bbox:', e)
  }
}

function updateWorkflowLayer() {
  if (!workflowTileLayer) return
  workflowTileLayer.setSource(props.rasterLayer ? new XYZ({
    url: props.rasterLayer.url, tileSize: 256, maxZoom: 30, wrapX: false,
  }) : null)
  workflowTileLayer.setVisible(!!props.rasterLayer && rasterVisible.value)
}

watch(() => props.rasterLayer?.url, updateWorkflowLayer)
watch(() => props.rasterLayer?.id, () => {
  rasterVisible.value = true
  if (props.rasterLayer) fitMapToBBox(props.rasterLayer.bounds)
})
watch(rasterVisible, (visible) => workflowTileLayer?.setVisible(visible && !!props.rasterLayer))

// Synchronize OGC WMS TileWMS layers with harvestStore.activeWmsLayers
function updateWmsLayers() {
  if (!wmsLayerGroup) return
  const layersCollection = wmsLayerGroup.getLayers()
  const targetIds = new Set(harvestStore.activeWmsLayers.map((l) => l.id))

  for (const [id, layer] of activeWmsTileLayers.entries()) {
    if (!targetIds.has(id)) {
      layersCollection.remove(layer)
      activeWmsTileLayers.delete(id)
    }
  }

  for (const cfg of harvestStore.activeWmsLayers) {
    const extentBboxStr =
      Array.isArray(cfg.bbox) &&
      cfg.bbox.length === 4 &&
      (cfg.bbox[2] - cfg.bbox[0] < 300 || cfg.bbox[3] - cfg.bbox[1] < 140)
        ? cfg.bbox.join(',')
        : ''

    const useCustomColors = Boolean(cfg.legend?.applyColorToMap && cfg.legend.stops && cfg.legend.stops.length >= 2)
    const wmsParams: Record<string, any> = {
      TARGET_URL: cfg.url,
      LAYERS: cfg.name,
      STYLES: cfg.styles || '',
      FORMAT: cfg.format || 'image/png',
      TRANSPARENT: true,
      VERSION: '1.1.1',
      EXTENT_BBOX: extentBboxStr,
    }
    if (useCustomColors) {
      wmsParams.COLOR_RAMP = cfg.legend.stops.map((s) => s.color).join(',')
      wmsParams.COLOR_MODE = cfg.legend.mode
    }

    const wmsParamsKey = JSON.stringify(wmsParams)
    let layer = activeWmsTileLayers.get(cfg.id)
    if (!layer) {
      layer = new TileLayer({
        source: new TileWMS({
          url: '/api/wms/proxy',
          projection: 'EPSG:4326',
          params: wmsParams,
          crossOrigin: 'anonymous',
        }),
        opacity: cfg.opacity,
        visible: cfg.visible,
      })
      layer.set('wmsParamsKey', wmsParamsKey)
      activeWmsTileLayers.set(cfg.id, layer)
      layersCollection.push(layer)
    } else {
      if (layer.get('wmsParamsKey') !== wmsParamsKey) {
        layer.setSource(
          new TileWMS({
            url: '/api/wms/proxy',
            projection: 'EPSG:4326',
            params: wmsParams,
            crossOrigin: 'anonymous',
          })
        )
        layer.set('wmsParamsKey', wmsParamsKey)
      }
      layer.setOpacity(cfg.opacity)
      layer.setVisible(cfg.visible)
    }
  }
}

watch(
  () => harvestStore.activeWmsLayers,
  () => {
    updateWmsLayers()
  },
  { deep: true }
)

// Persist custom legend colors/labels and immediately re-style vector/graticule overlays
let lastGraticuleColor = harvestStore.layerLegends.graticule.color
watch(
  () => harvestStore.layerLegends,
  (legends) => {
    harvestStore.saveLayerLegends()
    geoserverCoverageLayer?.changed()
    scenesLayer?.changed()
    aoiLayer?.changed()
    if (legends.graticule.color !== lastGraticuleColor) {
      lastGraticuleColor = legends.graticule.color
      rebuildGraticuleLayer()
    }
  },
  { deep: true }
)

// Watch mapCommand bus from Contextual Top Navbar (GIS Ribbon) & WMS Manager
watch(
  () => harvestStore.mapCommand,
  (cmd) => {
    if (!cmd) return
    switch (cmd.type) {
      case 'Box':
        startDraw('Box')
        break
      case 'Polygon':
        startDraw('Polygon')
        break
      case 'Pan':
        cancelDraw()
        break
      case 'Measure':
        startMeasure()
        break
      case 'FitAOI':
        zoomToAoi()
        break
      case 'ZoomToBBox':
        fitMapToBBox(cmd.payload)
        break
      case 'ClearAOI':
        clearAoi()
        break
      case 'ToggleLayers':
        harvestStore.toggleLayersDrawer()
        break
      case 'ToggleImagery':
        toggleImagery()
        break
      case 'LadakhSample':
        harvestStore.loadLadakhSample()
        break
      case 'Basemap':
        if (cmd.payload) selectBasemap(cmd.payload)
        break
    }
  }
)
</script>
