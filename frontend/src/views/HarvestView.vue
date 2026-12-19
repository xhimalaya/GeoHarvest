<template>
  <div class="relative flex h-full w-full overflow-hidden gh-workspace-bg gh-text-primary">
    <!-- Hidden Global GeoJSON / KML File Uploader (accessible even when Discovery drawer is closed) -->
    <input
      ref="aoiFileInputRef"
      type="file"
      accept=".geojson,.json,.kml,.wkt"
      class="hidden"
      @change="handleFileUpload"
    />

    <!-- FULL-BLEED MAP WORKSPACE WITH NON-OVERLAPPING DOCKED PANELS & COMPACT LEFT ICON SIDEBAR -->
    <div class="flex-1 flex flex-col h-full w-full overflow-hidden relative">
      <MapView
        class="h-full w-full"
        :is-left-panel-open="isLeftPanelOpen"
        :is-right-panel-open="isRightPanelOpen"
        :full-bleed-overlay="true"
        :show-icon-sidebar="true"
      >
        <!-- DOCKED LEFT DRAWER: Discovery & Satellite Catalogue Panel -->
        <template #left-drawer>
          <div
            v-if="isLeftPanelOpen"
            class="flex-1 min-h-0 rounded-[14px] gh-surface-primary border gh-border gh-shadow-dialog flex flex-col overflow-hidden pointer-events-auto"
          >
      <!-- Panel Header -->
      <div class="h-11 px-4 border-b gh-divider flex items-center justify-between shrink-0">
        <div class="flex items-center space-x-2 min-w-0">
          <Search class="w-4 h-4 shrink-0 gh-accent" />
          <h2 class="text-[14px] font-semibold gh-text-primary truncate">
            Find scenes
          </h2>
        </div>

        <div class="flex items-center space-x-1">
          <!-- Mode toggle: Satellite | Topo -->
          <div class="flex items-center p-0.5 rounded-[6px] border gh-border gh-surface-secondary text-[12px]">
            <button
              type="button"
              @click="harvestStore.setDiscoveryMode('satellite')"
              :class="[
                'px-2 py-0.5 rounded-[5px] font-medium transition-colors cursor-pointer',
                harvestStore.discoveryMode === 'satellite'
                  ? 'gh-surface-elevated gh-accent font-semibold'
                  : 'gh-text-secondary hover:gh-text-primary'
              ]"
            >
              Satellite
            </button>
            <button
              type="button"
              @click="harvestStore.setDiscoveryMode('toposheet')"
              :class="[
                'px-2 py-0.5 rounded-[5px] font-medium transition-colors cursor-pointer',
                harvestStore.discoveryMode === 'toposheet'
                  ? 'gh-surface-elevated gh-accent font-semibold'
                  : 'gh-text-secondary hover:gh-text-primary'
              ]"
            >
              Topo
            </button>
          </div>

          <button
            type="button"
            @click="isLeftPanelOpen = false"
            class="p-1.5 rounded-[6px] gh-btn-ghost cursor-pointer shrink-0"
            title="Collapse Discovery panel"
          >
            <ChevronLeft class="w-4 h-4" />
          </button>
        </div>
      </div>

      <!-- Scrollable Discovery Sections (Typography & Subtle Dividers — No Nested Cards) -->
      <div class="flex-1 overflow-y-auto px-4 py-4 flex flex-col gap-6 text-[13px]">
        <!-- SATELLITE DISCOVERY -->
        <template v-if="harvestStore.discoveryMode === 'satellite'">
          <!-- STEP 1: WHERE -->
          <section class="flex flex-col gap-3" aria-labelledby="find-step-area">
            <div class="flex items-center gap-2.5">
              <span :class="['gh-step-dot', harvestStore.hasAoi ? 'gh-step-dot-done' : '']" aria-hidden="true">1</span>
              <h3 id="find-step-area" class="text-[14px] font-semibold gh-text-primary">Choose an area</h3>
            </div>

            <div
              v-if="harvestStore.hasAoi"
              class="flex items-center justify-between gap-3 px-3 py-2.5 rounded-[8px] gh-surface-secondary border gh-border"
            >
              <div class="min-w-0 flex flex-col">
                <span class="text-[13px] font-medium gh-text-primary truncate">
                  {{ harvestStore.aoiName || 'Drawn area' }}
                </span>
                <span v-if="harvestStore.aoiAnalysis" class="text-[12px] gh-text-muted">
                  {{ Math.round(harvestStore.aoiAnalysis.area_km2).toLocaleString() }} km&sup2;
                </span>
              </div>
              <button
                type="button"
                @click="harvestStore.clearAoi()"
                class="text-[12.5px] font-medium gh-text-secondary hover:gh-error cursor-pointer shrink-0"
              >
                Clear
              </button>
            </div>

            <template v-else>
              <div class="grid grid-cols-3 gap-2">
                <button
                  type="button"
                  @click="harvestStore.triggerMapCommand('Box')"
                  class="gh-area-tile"
                >
                  <Square class="w-5 h-5" />
                  <span>Draw box</span>
                </button>
                <button
                  type="button"
                  @click="harvestStore.triggerMapCommand('Polygon')"
                  class="gh-area-tile"
                >
                  <Pentagon class="w-5 h-5" />
                  <span>Draw shape</span>
                </button>
                <label class="gh-area-tile">
                  <FolderUp class="w-5 h-5" />
                  <span>Upload file</span>
                  <input type="file" accept=".geojson,.json,.kml,.wkt" class="sr-only" @change="handleFileUpload" />
                </label>
              </div>

              <button
                type="button"
                @click="harvestStore.loadLadakhSample()"
                class="self-start flex items-center gap-1.5 text-[12.5px] gh-accent hover:underline cursor-pointer"
              >
                <Mountain class="w-3.5 h-3.5" />
                <span>Or try the Ladakh example area</span>
              </button>

              <SearchableSelect
                v-if="harvestStore.savedAois.length > 0"
                v-model="selectedPastAoiId"
                :options="pastAoiOptions"
                placeholder="Use a saved area..."
                search-placeholder="Search saved areas..."
                size="sm"
                @change="onPastAoiSelected"
              />
            </template>
          </section>

          <!-- STEP 2: WHAT -->
          <section class="flex flex-col gap-3" aria-labelledby="find-step-imagery">
            <div class="flex items-center gap-2.5">
              <span :class="['gh-step-dot', harvestStore.currentSatellite ? 'gh-step-dot-done' : '']" aria-hidden="true">2</span>
              <h3 id="find-step-imagery" class="text-[14px] font-semibold gh-text-primary">Pick imagery</h3>
            </div>

            <div class="flex flex-col gap-1.5">
              <label class="text-[12.5px] gh-text-secondary">Satellite</label>
              <SearchableSelect
                v-if="harvestStore.filteredSatellites.length > 0"
                :model-value="harvestStore.selectedSatelliteId"
                :options="satelliteOptions"
                @change="harvestStore.selectSatellite"
                placeholder="Choose a satellite..."
                search-placeholder="Search satellites..."
                size="sm"
              />
              <p v-else class="text-[12.5px] gh-text-muted leading-relaxed">
                No satellites available yet. Pick a sensor type under More options.
              </p>
              <p v-if="harvestStore.currentSatellite" class="text-[12px] gh-text-muted">
                {{ harvestStore.currentSatellite.sensor_type }} &middot;
                {{
                  harvestStore.currentSatellite.resolution_meters > 0
                    ? `${harvestStore.currentSatellite.resolution_meters} m resolution`
                    : 'Vector data'
                }}
              </p>
            </div>

            <div v-if="harvestStore.supportsDatetimeFilter" class="flex flex-col gap-1.5">
              <span class="text-[12.5px] gh-text-secondary">Dates</span>
              <div class="flex items-center gap-1.5">
                <input
                  v-model="harvestStore.startDate"
                  type="date"
                  aria-label="Start date"
                  class="min-w-0 flex-1 gh-input px-2 py-1.5 text-[12.5px]"
                />
                <span class="text-[12px] gh-text-muted" aria-hidden="true">to</span>
                <input
                  v-model="harvestStore.endDate"
                  type="date"
                  aria-label="End date"
                  class="min-w-0 flex-1 gh-input px-2 py-1.5 text-[12.5px]"
                />
              </div>
              <div class="flex items-center gap-1.5">
                <button type="button" @click="setDatePreset(30)" class="gh-chip">Last 30 days</button>
                <button type="button" @click="setDatePreset(90)" class="gh-chip">Last 90 days</button>
              </div>
            </div>
          </section>

          <!-- MORE OPTIONS (collapsed by default) -->
          <details class="group border-t gh-divider pt-3">
            <summary class="flex items-center justify-between cursor-pointer list-none [&::-webkit-details-marker]:hidden text-[13px] font-medium gh-text-secondary hover:gh-text-primary">
              <span>More options</span>
              <ChevronRight class="w-4 h-4 transition-transform group-open:rotate-90" />
            </summary>

            <div class="flex flex-col gap-4 pt-4">
              <!-- Data source -->
              <div class="flex flex-col gap-1.5">
                <div class="flex items-center justify-between">
                  <label class="gh-label">Data source</label>
                  <div class="flex items-center gap-2 text-[12px]">
                    <button type="button" @click="harvestStore.isWmsModalOpen = true" class="gh-accent hover:underline cursor-pointer">WMS</button>
                    <button type="button" @click="openCredentialsForCurrent" class="gh-accent hover:underline cursor-pointer">Connectors</button>
                  </div>
                </div>
                <SearchableSelect
                  :model-value="harvestStore.providerId"
                  :options="providerOptions"
                  @change="harvestStore.setProvider"
                  placeholder="Select data source..."
                  search-placeholder="Search sources..."
                  size="sm"
                />
                <p v-if="currentSourceStatus" class="text-[12px] gh-text-muted">{{ currentSourceStatus }}</p>
              </div>

              <!-- Satellite filters -->
              <div class="flex flex-col gap-1.5">
                <label class="gh-label">Sensor type</label>
                <SearchableSelect
                  :model-value="harvestStore.selectedDomain"
                  :options="domainOptions"
                  @change="harvestStore.setDomain"
                  placeholder="Any sensor type"
                  search-placeholder="Search sensor types..."
                  size="sm"
                />
              </div>
              <div class="flex flex-col gap-1.5">
                <label class="gh-label">Space agency</label>
                <SearchableSelect
                  v-model="harvestStore.selectedAgency"
                  :options="agencyOptions"
                  placeholder="Any agency"
                  search-placeholder="ESA, USGS, ISRO, JAXA..."
                  size="sm"
                />
                <input
                  v-model="harvestStore.catalogQuery"
                  type="text"
                  placeholder="Filter satellites by name or band..."
                  aria-label="Filter satellites"
                  class="w-full gh-input px-2.5 py-1.5 text-[12.5px]"
                />
              </div>

              <!-- Cloud cover -->
              <div v-if="harvestStore.supportsCloudFilter" class="flex flex-col gap-1.5">
                <div class="flex items-center justify-between">
                  <label for="find-cloud" class="gh-label">Max cloud cover</label>
                  <span class="text-[12.5px] font-mono gh-accent">{{ harvestStore.maxCloudCover }}%</span>
                </div>
                <input
                  id="find-cloud"
                  v-model.number="harvestStore.maxCloudCover"
                  type="range"
                  min="0"
                  max="100"
                  step="5"
                  class="w-full cursor-pointer h-1.5 rounded"
                />
              </div>

              <!-- Bands -->
              <div v-if="harvestStore.availableBands.length > 0" class="flex flex-col gap-1.5">
                <div class="flex items-center justify-between gap-2">
                  <span class="gh-label">
                    Bands
                    <span class="font-mono normal-case tracking-normal gh-text-muted">
                      {{ harvestStore.selectedBands.length }}/{{ harvestStore.availableBands.length }}
                    </span>
                  </span>
                  <div class="flex items-center gap-2 text-[12px]">
                    <button
                      v-if="harvestStore.availableBands.some(band => band.id === 'visual')"
                      type="button"
                      @click="harvestStore.selectVisualOnly()"
                      class="gh-text-secondary hover:gh-text-primary cursor-pointer"
                    >RGB only</button>
                    <button type="button" @click="harvestStore.selectAllBands()" class="gh-accent hover:underline cursor-pointer">All</button>
                    <button type="button" @click="harvestStore.selectDefaultBands()" class="gh-text-secondary hover:gh-text-primary cursor-pointer">Reset</button>
                  </div>
                </div>
                <div class="grid grid-cols-2 gap-1 max-h-32 overflow-y-auto">
                  <label
                    v-for="band in harvestStore.availableBands"
                    :key="band.id"
                    class="flex min-w-0 items-center gap-1.5 px-1.5 py-1 rounded-[6px] gh-surface-secondary cursor-pointer text-[12px]"
                    :title="band.desc"
                  >
                    <input
                      type="checkbox"
                      :checked="harvestStore.selectedBands.includes(band.id)"
                      @change="harvestStore.toggleBand(band.id)"
                      class="rounded cursor-pointer w-3 h-3 shrink-0"
                    />
                    <span class="truncate gh-text-primary">{{ band.label }}</span>
                  </label>
                </div>
              </div>

              <!-- Output -->
              <div class="flex flex-col gap-1.5">
                <span class="gh-label">Save downloads to</span>
                <div class="flex items-center gap-1.5">
                  <input
                    :value="harvestStore.customDestinationDir || harvestStore.destinationInfo?.active_directory || 'data/downloads'"
                    @click="openDirectoryPicker"
                    readonly
                    type="text"
                    aria-label="Download folder"
                    class="min-w-0 flex-1 gh-input px-2 py-1.5 text-[12px] font-mono cursor-pointer truncate"
                    :title="directoryPreviewPath"
                  />
                  <button type="button" @click="openDirectoryPicker" class="px-2.5 py-1.5 rounded-[6px] gh-btn-secondary text-[12px] cursor-pointer shrink-0">Browse</button>
                </div>
                <p class="text-[12px] gh-text-muted">Files are saved in WGS 84 (EPSG:4326).</p>
              </div>

              <label class="flex items-center justify-between gap-2">
                <span class="gh-label">Max scenes</span>
                <input
                  v-model.number="harvestStore.sceneLimit"
                  type="number"
                  min="1"
                  step="1"
                  placeholder="No limit"
                  class="w-28 gh-input px-2 py-1.5 text-[12.5px]"
                />
              </label>

              <!-- Area tools -->
              <div v-if="harvestStore.hasAoi || harvestStore.savedAois.length > 0" class="flex flex-col gap-1.5">
                <span class="gh-label">Area tools</span>
                <button
                  v-if="harvestStore.hasAoi"
                  type="button"
                  @click="harvestStore.downloadAoiGeoJson()"
                  class="self-start flex items-center gap-1.5 text-[12.5px] gh-accent hover:underline cursor-pointer"
                >
                  <Download class="w-3.5 h-3.5" />
                  <span>Export area as GeoJSON</span>
                </button>
                <ul v-if="harvestStore.savedAois.length > 0" class="max-h-28 overflow-y-auto divide-y gh-divide border-t border-b gh-divider">
                  <li
                    v-for="item in harvestStore.savedAois"
                    :key="item.id"
                    class="py-1.5 flex items-center justify-between gap-2 text-[12.5px]"
                  >
                    <button
                      type="button"
                      class="truncate flex-1 text-left gh-text-primary hover:gh-accent cursor-pointer"
                      @click="onSelectSavedItem(item)"
                    >
                      {{ item.name }}
                    </button>
                    <a :href="item.download_url" :download="item.file_name || 'aoi.geojson'" class="p-1 gh-text-secondary hover:gh-accent" :aria-label="`Download ${item.name}`">
                      <Download class="w-3.5 h-3.5" />
                    </a>
                    <button type="button" @click="onDeleteSavedAoi(item.id)" class="p-1 gh-text-muted hover:gh-error cursor-pointer" :aria-label="`Delete ${item.name}`">
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </li>
                </ul>
              </div>
            </div>
          </details>

          <!-- STEP 3: FIND -->
          <section class="flex flex-col gap-2">
            <button
              type="button"
              @click="onSearchCatalog"
              :disabled="harvestStore.isSearching || !harvestStore.hasAoi"
              class="w-full py-2.5 px-4 gh-btn-primary text-[14px] flex items-center justify-center gap-2 cursor-pointer"
            >
              <Search class="w-4 h-4" />
              <span>{{ harvestStore.isSearching ? 'Searching...' : 'Find scenes' }}</span>
            </button>

            <p v-if="!harvestStore.hasAoi" class="text-[12px] gh-text-muted text-center">
              Choose an area first.
            </p>

            <div
              v-if="harvestStore.errorMessage"
              role="alert"
              class="p-2.5 rounded-[8px] border gh-error-border gh-error-soft-bg gh-error text-[12.5px]"
            >
              {{ harvestStore.errorMessage }}
            </div>
          </section>
        </template>

        <!-- TOPO SHEETS DISCOVERY -->
        <template v-else-if="harvestStore.discoveryMode === 'toposheet'">
          <section class="space-y-3">
            <div class="flex items-center justify-between">
              <h3 class="text-[13.5px] font-semibold gh-text-primary">Survey of India Open Series</h3>
              <span class="text-[12px] font-mono gh-text-muted">1:50k &amp; 1:250k</span>
            </div>
            <p class="text-[12.5px] gh-text-secondary leading-relaxed">
              Query official Survey of India (SOI) topographic grid footprints, Open Series Maps (OSM), and georeferenced sheets intersecting your study area.
            </p>
            <div class="grid grid-cols-2 gap-2">
              <a
                href="https://onlinemaps.surveyofindia.gov.in/FreeMapSpecification.aspx"
                target="_blank"
                rel="noreferrer"
                class="py-1.5 px-2.5 rounded-[6px] gh-btn-secondary text-center text-[12px]"
              >
                SOI Free OSM &nearr;
              </a>
              <a
                href="https://onlinemaps.surveyofindia.gov.in/Digital_Product_Show.aspx/Home.aspx"
                target="_blank"
                rel="noreferrer"
                class="py-1.5 px-2.5 rounded-[6px] gh-btn-secondary text-center text-[12px]"
              >
                SOI Portal &nearr;
              </a>
            </div>
          </section>

          <section class="pt-4 border-t gh-divider space-y-2.5">
            <div class="flex items-center justify-between">
              <label class="gh-label">Study Area (AOI)</label>
              <span v-if="harvestStore.hasAoi" class="text-[12px] font-mono gh-accent truncate max-w-[140px]">
                {{ harvestStore.aoiName }}
              </span>
            </div>

            <div class="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                @click="harvestStore.loadLadakhSample()"
                class="py-1.5 px-2 rounded-[6px] gh-btn-secondary text-[12.5px] cursor-pointer"
              >
                Ladakh Preset
              </button>
              <label class="py-1.5 px-2 rounded-[6px] gh-btn-secondary text-[12.5px] text-center cursor-pointer">
                <input type="file" accept=".geojson,.json" class="hidden" @change="handleFileUpload" />
                <span>Upload GeoJSON</span>
              </label>
            </div>

            <SearchableSelect
              v-if="harvestStore.savedAois && harvestStore.savedAois.length > 0"
              :model-value="selectedPastAoiId"
              :options="pastAoiOptions"
              @change="onPastAoiSelected"
              placeholder="Select saved boundary..."
              search-placeholder="Search saved AOIs..."
              size="sm"
            />
          </section>

          <section class="pt-4 border-t gh-divider space-y-2.5">
            <div class="flex items-center justify-between">
              <label class="gh-label">SOI Grid Index</label>
              <span class="text-[12px] font-mono gh-text-secondary">
                {{
                  harvestStore.toposheetStatus?.index_loaded
                    ? `${harvestStore.toposheetStatus.index_feature_count} sheets`
                    : 'Standard Grid'
                }}
              </span>
            </div>

            <button
              type="button"
              @click="harvestStore.generateStandardTopoGrid()"
              :disabled="harvestStore.isGeneratingGrid"
              class="w-full py-2 rounded-[8px] gh-btn-secondary text-[12.5px] cursor-pointer"
            >
              {{ harvestStore.isGeneratingGrid ? 'Generating SOI Grid...' : 'Load Official SOI Grid' }}
            </button>

            <label class="block rounded-[7px] border border-dashed gh-border p-2 text-center cursor-pointer hover:gh-accent-border">
              <input type="file" accept=".geojson,.json" class="hidden" @change="onTopoIndexFile" />
              <span class="text-[12px] gh-text-secondary">
                {{ indexFile ? indexFile.name : '+ Upload custom sheet index GeoJSON' }}
              </span>
            </label>
          </section>

          <section class="pt-4 border-t gh-divider space-y-2.5">
            <label class="gh-label block">Sheet Filters</label>
            <input
              v-model="harvestStore.toposheetQuery"
              type="text"
              placeholder="Sheet number (e.g. 52B, 52B/16)..."
              class="w-full gh-input px-2.5 py-1.5 text-[13px] font-mono"
            />
            <select
              v-model="harvestStore.toposheetScaleFilter"
              class="w-full gh-input px-2.5 py-1.5 text-[13px] cursor-pointer"
            >
              <option value="">All Scales (1:50k &amp; 1:250k)</option>
              <option value="1:50,000">1:50,000 (Open Series Map)</option>
              <option value="1:250,000">1:250,000 (Degree Sheet)</option>
            </select>

            <button
              type="button"
              @click="onSearchTopoSheets"
              :disabled="harvestStore.isSearchingToposheets || !harvestStore.hasAoi"
              class="w-full py-2.5 rounded-[8px] gh-btn-primary text-[13.5px] cursor-pointer"
            >
              {{ harvestStore.isSearchingToposheets ? 'Searching Sheets...' : 'Find Intersecting Sheets' }}
            </button>

            <div
              v-if="harvestStore.toposheetMessage"
              class="p-2.5 rounded-[8px] border gh-success-border gh-success-soft-bg gh-success text-[12.5px]"
            >
              {{ harvestStore.toposheetMessage }}
            </div>
            <div
              v-if="harvestStore.toposheetError"
              class="p-2.5 rounded-[8px] border gh-error-border gh-error-soft-bg gh-error text-[12.5px]"
            >
              {{ harvestStore.toposheetError }}
            </div>
          </section>
        </template>
      </div>
          </div>
        </template>

        <!-- DOCKED RIGHT DRAWER: Scenes & Download Controls Panel -->
        <template #right-drawer>
          <div
            v-if="isRightPanelOpen"
            class="flex-1 min-h-[205px] rounded-[14px] gh-surface-primary border gh-border gh-shadow-dialog flex flex-col overflow-hidden pointer-events-auto"
          >
      <!-- Panel Header -->
      <div class="h-11 px-3.5 border-b gh-divider flex items-center justify-between shrink-0">
        <div class="flex items-center space-x-2 min-w-0">
          <h2 class="text-[14px] font-semibold gh-text-primary truncate">
            {{ harvestStore.discoveryMode === 'toposheet' ? 'Topo Sheets' : 'Scenes' }}
          </h2>
          <span class="text-[12px] font-mono px-1.5 py-0.5 rounded-[5px] gh-surface-secondary gh-accent font-semibold">
            {{
              harvestStore.discoveryMode === 'toposheet'
                ? `${harvestStore.filteredToposheets.length}/${harvestStore.toposheetResults.length}`
                : harvestStore.searchResults.length
            }}
          </span>
        </div>

        <button
          type="button"
          @click="isRightPanelOpen = false"
          class="p-1.5 rounded-[6px] gh-btn-ghost cursor-pointer shrink-0"
          title="Collapse Scenes Panel"
        >
          <ChevronRight class="w-4 h-4" />
        </button>
      </div>

      <!-- SATELLITE SCENES LIST & DOWNLOAD CONTROLS -->
      <template v-if="harvestStore.discoveryMode === 'satellite'">
        <!-- Selection & Sort Toolbar -->
        <div
          v-if="harvestStore.searchResults.length > 0"
          class="px-3.5 py-2 border-b gh-divider gh-surface-secondary flex items-center justify-between text-[12px] shrink-0"
        >
          <div class="flex items-center space-x-2">
            <button
              type="button"
              @click="harvestStore.selectAoiCoverage()"
              class="gh-accent hover:underline font-medium cursor-pointer"
              title="Select scenes that add coverage of your area in each available month"
            >
              {{ harvestStore.searchMonths.length ? 'Fill by month' : 'Fill AOI' }}
            </button>
            <span class="gh-text-muted">&middot;</span>
            <button
              type="button"
              @click="harvestStore.selectAllScenes"
              class="gh-text-secondary hover:gh-text-primary cursor-pointer"
            >
              All listed
            </button>
            <span class="gh-text-muted">&middot;</span>
            <button
              type="button"
              @click="harvestStore.deselectAllScenes"
              class="gh-text-secondary hover:gh-text-primary cursor-pointer"
            >
              None
            </button>
          </div>

          <div class="flex items-center space-x-1.5">
            <button
              type="button"
              @click="sortBy = 'date'"
              :class="[
                'cursor-pointer',
                sortBy === 'date' ? 'gh-accent font-semibold' : 'gh-text-muted hover:gh-text-primary'
              ]"
            >
              Date
            </button>
            <span class="gh-text-muted">/</span>
            <button
              type="button"
              @click="sortBy = 'cloud'"
              :class="[
                'cursor-pointer',
                sortBy === 'cloud' ? 'gh-accent font-semibold' : 'gh-text-muted hover:gh-text-primary'
              ]"
            >
              Cloud
            </button>
          </div>
        </div>

        <details v-if="harvestStore.searchMonths.length" class="px-3.5 py-2 border-b gh-divider text-[12px] shrink-0">
          <summary class="cursor-pointer gh-text-primary">
            {{ selectedMonthCount }} of {{ harvestStore.searchMonths.length }} months selected
          </summary>
          <div class="mt-1 max-h-32 overflow-y-auto">
            <div v-for="month in harvestStore.searchMonths" :key="month.month" class="flex justify-between gap-2 py-0.5 gh-text-secondary">
              <span class="font-mono">{{ month.month }}</span>
              <span v-if="!month.candidate_count">{{ month.truncated ? 'No matches in scanned pages' : 'No matches' }}</span>
              <span v-else>
                {{ selectedByMonth.get(month.month) || 0 }} selected<span v-if="month.coverage_percent != null"> · {{ month.coverage_percent }}% available</span>
              </span>
            </div>
          </div>
        </details>
        <p v-if="limitedSearch" class="px-3.5 py-1.5 text-[12px] gh-text-secondary border-b gh-divider">
          Some months reached the search limit. Narrow the area or dates to see more scenes.
        </p>
        <p v-else-if="harvestStore.sceneLimit && harvestStore.searchResults.length >= harvestStore.sceneLimit"
          class="px-3.5 py-1.5 text-[12px] gh-text-secondary border-b gh-divider">
          Search reached {{ harvestStore.sceneLimit }} scenes. Raise or clear Maximum scenes to search for more.
        </p>

        <!-- Clean Vertical Scenes List (Subtle Row Separators — No Over-Decorated Cards) -->
        <div class="flex-1 overflow-y-auto divide-y gh-divide">
          <div
            v-if="harvestStore.searchResults.length === 0"
            class="py-14 px-5 text-center space-y-2"
          >
            <Layers class="w-7 h-7 mx-auto gh-text-muted opacity-60" />
            <p class="font-semibold gh-text-primary text-[13.5px]">
              {{ harvestStore.isSearching ? 'Searching catalogue…' : harvestStore.hasSearched ? 'No matching scenes' : 'No scenes discovered yet' }}
            </p>
            <p v-if="harvestStore.hasSearched" class="text-[12.5px] gh-text-secondary leading-relaxed">
              Try a different date range, area, or cloud filter.
            </p>
            <p v-else-if="!harvestStore.isSearching" class="text-[12.5px] gh-text-secondary leading-relaxed">
              Define an Area of Interest and click Search Catalogue to list available satellite scenes.
            </p>
          </div>

          <div
            v-for="scene in sortedSearchResults"
            :key="scene.id"
            @click="harvestStore.toggleSceneSelection(scene.id)"
            :class="[
              'px-3.5 py-2.5 transition-colors cursor-pointer border-l-2',
              harvestStore.selectedSceneIds.has(scene.id)
                ? 'gh-selected-bg gh-focus-border'
                : 'border-transparent hover:gh-surface-secondary'
            ]"
          >
            <!-- Row 1: Selection Checkbox + Scene Identifier + Cloud Coverage -->
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center space-x-2 min-w-0">
                <input
                  type="checkbox"
                  :checked="harvestStore.selectedSceneIds.has(scene.id)"
                  class="rounded cursor-pointer w-3.5 h-3.5 shrink-0"
                  @click.stop="harvestStore.toggleSceneSelection(scene.id)"
                />
                <span
                  class="font-mono text-[12.5px] font-semibold gh-text-primary truncate"
                  :title="scene.id"
                >
                  {{ scene.id }}
                </span>
              </div>

              <span
                v-if="scene.cloud_cover !== null && scene.cloud_cover !== undefined"
                class="text-[12px] font-mono shrink-0"
                :class="
                  scene.cloud_cover < 15
                    ? 'gh-success'
                    : scene.cloud_cover < 35
                      ? 'gh-warning'
                      : 'gh-error'
                "
              >
                {{ scene.cloud_cover.toFixed(1).replace(/\.0$/, '') }}% cloud
              </span>
            </div>

            <!-- Row 2: Satellite, Acquisition Date, Processing Level, Resolution, Band Availability -->
            <div class="mt-1 pl-5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] font-mono gh-text-secondary">
              <span>{{ formatDate(scene.datetime) }}</span>
              <span class="gh-text-muted">&middot;</span>
              <span>{{ getSceneSatelliteLabel(scene) }}</span>
              <span class="gh-text-muted">&middot;</span>
              <span>{{ getProcessingLevel(scene) }}</span>
              <span class="gh-text-muted">&middot;</span>
              <span>{{ getSceneResolution(scene) }}</span>
              <span class="gh-text-muted">&middot;</span>
              <span>{{ Object.keys(scene.assets || {}).length }} bands</span>
            </div>
          </div>
        </div>

        <!-- Download actions -->
        <div class="p-3.5 border-t gh-border gh-surface-secondary space-y-2.5 shrink-0 text-[12.5px]">
          <!-- Task Name -->
          <div class="space-y-2 pt-2 border-t gh-divider">
            <div class="flex items-center justify-between text-[12px]">
              <span class="gh-text-secondary">
                Selected: <strong class="font-mono gh-text-primary">{{ harvestStore.selectedSceneIds.size }}</strong> scenes
              </span>
              <span v-if="harvestStore.storageEstimate" class="gh-text-secondary">
                Download ~{{ harvestStore.storageEstimate.formatted_raw }}
              </span>
            </div>
            <p v-if="harvestStore.storageEstimate" class="text-[12px]" :class="harvestStore.storageEstimate.has_sufficient_space ? 'gh-text-secondary' : 'gh-error'">
              Estimated disk needed {{ harvestStore.storageEstimate.formatted_required }} · {{ harvestStore.storageEstimate.formatted_available }} free
            </p>
            <p v-else-if="harvestStore.isEstimating" class="text-[12px] gh-text-secondary">Estimating download size…</p>
            <p v-else-if="harvestStore.estimateError" class="text-[12px] gh-error">
              {{ harvestStore.estimateError }}
              <button type="button" class="underline" @click="harvestStore.calculateStorage()">Retry</button>
            </p>
            <p v-else-if="harvestStore.selectedScenes.length && !harvestStore.selectedBands.length" class="text-[12px] gh-text-secondary">
              Select at least one band in Discovery.
            </p>

            <div>
              <input
                v-model="harvestStore.harvestTaskName"
                type="text"
                placeholder="Task name (e.g. Ladakh_Cryo_S2)"
                class="w-full gh-input px-2.5 py-1.5 text-[12.5px] font-mono"
              />
            </div>

          </div>

          <!-- Harvest Action Button (Primary Teal Accent) -->
          <button
            type="button"
            @click="onStartHarvest"
            :disabled="
              harvestStore.selectedScenes.length === 0 ||
              !harvestStore.selectedBands.length || harvestStore.isCreatingJob || harvestStore.isEstimating ||
              (harvestStore.storageEstimate && !harvestStore.storageEstimate.has_sufficient_space)
            "
            class="w-full py-2.5 px-4 gh-btn-primary text-[13.5px] flex items-center justify-center space-x-2 cursor-pointer"
          >
            <Download class="w-4 h-4" />
            <span>Harvest {{ harvestStore.selectedScenes.length }} Scene{{ harvestStore.selectedScenes.length === 1 ? '' : 's' }}</span>
          </button>
        </div>
      </template>

      <!-- TOPO SHEETS RIGHT PANEL -->
      <template v-else-if="harvestStore.discoveryMode === 'toposheet'">
        <div class="px-3.5 py-2 border-b gh-divider gh-surface-secondary flex items-center justify-between text-[12px] shrink-0">
          <div class="flex items-center space-x-2">
            <button
              type="button"
              @click="harvestStore.toggleSelectAllToposheets()"
              class="gh-accent hover:underline font-medium cursor-pointer"
            >
              {{
                harvestStore.selectedToposheetIds.size === harvestStore.filteredToposheets.length &&
                harvestStore.filteredToposheets.length > 0
                  ? 'Deselect All'
                  : 'Select All'
              }}
            </button>
            <span class="gh-text-muted">&middot;</span>
            <button
              type="button"
              @click="harvestStore.selectedToposheetIds.clear(); harvestStore.selectedSceneIds.clear()"
              class="gh-text-secondary hover:gh-text-primary cursor-pointer"
            >
              Clear
            </button>
          </div>
          <span class="font-mono gh-text-secondary">
            {{ harvestStore.selectedToposheetIds.size }} selected
          </span>
        </div>

        <!-- Topo Sheet List -->
        <div class="flex-1 overflow-y-auto divide-y gh-divide">
          <div
            v-if="harvestStore.toposheetResults.length === 0"
            class="py-14 px-5 text-center space-y-2"
          >
            <Grid class="w-7 h-7 mx-auto gh-text-muted opacity-60" />
            <p class="font-semibold gh-text-primary text-[13.5px]">No topo sheets searched yet</p>
            <p class="text-[12.5px] gh-text-secondary">
              Click Find Intersecting Sheets in the Discovery panel.
            </p>
          </div>

          <div
            v-for="sheet in harvestStore.filteredToposheets"
            :key="sheet.id"
            @click="harvestStore.toggleToposheetSelection(sheet.id)"
            :class="[
              'px-3.5 py-2.5 transition-colors cursor-pointer border-l-2 space-y-1.5',
              harvestStore.selectedToposheetIds.has(sheet.id)
                ? 'gh-selected-bg gh-focus-border'
                : 'border-transparent hover:gh-surface-secondary'
            ]"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center space-x-2 min-w-0">
                <input
                  type="checkbox"
                  :checked="harvestStore.selectedToposheetIds.has(sheet.id)"
                  class="rounded cursor-pointer w-3.5 h-3.5 shrink-0"
                  @click.stop="harvestStore.toggleToposheetSelection(sheet.id)"
                />
                <span class="font-mono text-[13px] font-semibold gh-text-primary truncate">
                  {{ sheet.sheet_number }}
                </span>
              </div>
              <span class="text-[12px] font-mono gh-text-secondary">
                {{ sheet.properties?.scale || '1:50k' }}
              </span>
            </div>

            <div class="pl-5 flex items-center justify-between text-[12px] font-mono gh-text-secondary">
              <span>
                Deg {{ sheet.properties?.degree_sheet || '-' }} &middot; Mil {{ sheet.properties?.million_sheet || '-' }}
              </span>
              <div class="flex items-center space-x-1.5" @click.stop>
                <button
                  v-if="sheet.direct_download_pdf_url"
                  type="button"
                  @click="onHarvestSingle(sheet, ['pdf'])"
                  class="px-2 py-0.5 rounded-[5px] gh-btn-secondary text-[11.5px] cursor-pointer"
                >
                  PDF
                </button>
                <button
                  v-if="sheet.direct_download_georef_url"
                  type="button"
                  @click="onHarvestSingle(sheet, ['tif'])"
                  class="px-2 py-0.5 rounded-[5px] gh-btn-secondary text-[11.5px] cursor-pointer"
                >
                  GeoTIFF
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Batch Topo Harvest -->
        <div
          v-if="harvestStore.toposheetResults.length > 0"
          class="p-3.5 border-t gh-border gh-surface-secondary space-y-2.5 shrink-0"
        >
          <div class="flex items-center space-x-1.5">
            <input
              v-model="toposheetDestDir"
              type="text"
              class="flex-1 gh-input px-2.5 py-1.5 text-[12px] font-mono truncate"
              placeholder="Destination folder..."
            />
            <button
              type="button"
              @click="openDirectoryPicker"
              class="px-2.5 py-1.5 rounded-[7px] gh-btn-secondary text-[12px] cursor-pointer"
            >
              Browse
            </button>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <button
              type="button"
              @click="onHarvestBatch(['pdf'])"
              :disabled="harvestStore.isHarvestingToposheetBatch || !harvestStore.downloadableTopoPdfCount"
              class="py-2 rounded-[8px] gh-btn-secondary text-[12.5px] cursor-pointer"
            >
              Harvest PDFs ({{ harvestStore.downloadableTopoPdfCount }})
            </button>
            <button
              type="button"
              @click="onHarvestBatch(['tif'])"
              :disabled="harvestStore.isHarvestingToposheetBatch || !harvestStore.downloadableTopoTifCount"
              class="py-2 rounded-[8px] gh-btn-primary text-[12.5px] cursor-pointer"
            >
              Harvest TIFs ({{ harvestStore.downloadableTopoTifCount }})
            </button>
          </div>
        </div>
      </template>
          </div>
        </template>
      </MapView>
    </div>

    <!-- Modals -->
    <CatalogModal />
    <CredentialsModal
      v-model="isCredentialsOpen"
      :initial-platform-id="harvestStore.providerId"
      @credentials-updated="harvestStore.fetchProvidersAndCredentials()"
    />
    <DirectoryPickerModal
      v-model="isDirectoryPickerOpen"
      :initial-path="harvestStore.customDestinationDir || harvestStore.destinationInfo?.active_directory || ''"
      :task-name="harvestStore.harvestTaskName"
      @select="onDestinationSelected"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import {
  Search,
  ChevronLeft,
  ChevronRight,
  Square,
  Pentagon,
  Mountain,
  Download,
  Trash2,
  FolderUp,
  Layers,
  Grid,
} from 'lucide-vue-next'
import MapView from '../components/MapView.vue'
import CatalogModal from '../components/CatalogModal.vue'
import CredentialsModal from '../components/CredentialsModal.vue'
import DirectoryPickerModal from '../components/DirectoryPickerModal.vue'
import SearchableSelect, { type SelectOption } from '../components/SearchableSelect.vue'
import { useHarvestStore } from '../stores/harvestStore'
import { api } from '../services/api'
import type { SearchResultItem } from '../types'

const router = useRouter()
const harvestStore = useHarvestStore()
const isCredentialsOpen = ref(false)
const isDirectoryPickerOpen = ref(false)
const selectedPastAoiId = ref<string>('')
const aoiFileInputRef = ref<HTMLInputElement | null>(null)

watch(
  () => harvestStore.mapCommand,
  (cmd) => {
    if (cmd?.type === 'UploadAOI') {
      aoiFileInputRef.value?.click()
    }
  }
)

function openDirectoryPicker() {
  isDirectoryPickerOpen.value = true
}

function onDestinationSelected(path: string) {
  harvestStore.customDestinationDir = path
  toposheetDestDir.value = path
  harvestStore.calculateStorage()
}

function openCredentialsForCurrent() {
  isCredentialsOpen.value = true
}

const isLeftPanelOpen = computed({
  get: () => harvestStore.isDiscoveryDrawerOpen,
  set: (val: boolean) => harvestStore.toggleDiscoveryDrawer(val),
})
const isRightPanelOpen = computed({
  get: () => harvestStore.isScenesDrawerOpen,
  set: (val: boolean) => harvestStore.toggleScenesDrawer(val),
})
const sortBy = ref<'date' | 'cloud'>('date')

watch(() => [
  harvestStore.startDate, harvestStore.endDate, harvestStore.maxCloudCover, harvestStore.sceneLimit,
  harvestStore.collection, harvestStore.providerId, harvestStore.currentAoiGeometry,
], () => harvestStore.clearSatelliteSearch())

const selectedByMonth = computed(() => {
  const counts = new Map<string, number>()
  for (const scene of harvestStore.selectedScenes) {
    const month = scene.datetime?.slice(0, 7)
    if (month) counts.set(month, (counts.get(month) || 0) + 1)
  }
  return counts
})
const selectedMonthCount = computed(() => harvestStore.searchMonths.filter(m => selectedByMonth.value.has(m.month)).length)
const limitedSearch = computed(() => harvestStore.searchMonths.some(m => m.truncated))

const directoryPreviewPath = computed(() => {
  const base =
    harvestStore.customDestinationDir.trim() ||
    harvestStore.destinationInfo?.active_directory ||
    'data/downloads'
  const task = harvestStore.harvestTaskName || 'task_name'
  return `${base}/${task}/YYYY/MM/scene.tif`
})

watch(
  () => harvestStore.aoi,
  (newAoi) => {
    if (!newAoi) {
      selectedPastAoiId.value = ''
    }
  }
)

onMounted(async () => {
  await Promise.all([
    harvestStore.initSatellites(),
    harvestStore.fetchDestinationInfo(),
    harvestStore.loadSavedAois(),
  ])
})

const pastAoiOptions = computed<SelectOption[]>(() => {
  if (!harvestStore.savedAois || harvestStore.savedAois.length === 0) {
    return [
      {
        value: '',
        label: 'No past polygons saved',
        disabled: true,
      },
    ]
  }
  return harvestStore.savedAois.map((item) => {
    const area = item.area_km2 ? `${Math.round(item.area_km2).toLocaleString()} km²` : ''
    let dateStr = ''
    if (item.created_at) {
      try {
        dateStr = new Date(item.created_at).toLocaleDateString()
      } catch {}
    }
    return {
      value: item.id,
      label: item.name || `Polygon ${item.id}`,
      sublabel: dateStr ? `${dateStr}${area ? ' • ' + area : ''}` : area,
      badge: area,
    }
  })
})

function onPastAoiSelected(aoiId: string) {
  if (!aoiId) return
  const item = harvestStore.savedAois.find((a) => a.id === aoiId)
  if (item) {
    harvestStore.restoreSavedAoi(item)
    selectedPastAoiId.value = aoiId
  }
}

function onSelectSavedItem(item: any) {
  harvestStore.restoreSavedAoi(item)
  selectedPastAoiId.value = item.id
}

async function onDeleteSavedAoi(id: string) {
  await harvestStore.deleteSavedAoi(id)
  if (selectedPastAoiId.value === id) {
    selectedPastAoiId.value = ''
  }
}

const domainOptions = computed<SelectOption[]>(() => {
  return harvestStore.domains.map((dom) => ({
    value: dom.id,
    label: dom.name,
    badge: dom.id === 'ALL' ? `${harvestStore.satellites.length} missions` : undefined,
  }))
})

const agencyOptions: SelectOption[] = [
  { value: 'ALL', label: 'All Space Agencies' },
  { value: 'ESA', label: 'ESA / Copernicus' },
  { value: 'USGS', label: 'USGS / NASA' },
  { value: 'ISRO', label: 'ISRO (India)' },
  { value: 'ECMWF', label: 'ECMWF Climate' },
  { value: 'JAXA', label: 'JAXA (Japan)' },
  { value: 'Commercial', label: 'Commercial & High-Res' },
]

const satelliteOptions = computed<SelectOption[]>(() => {
  return harvestStore.filteredSatellites.map((sat) => {
    const res = sat.resolution_meters > 0 ? `${sat.resolution_meters}m` : 'Vec'
    return {
      value: sat.id,
      label: sat.name,
      sublabel: sat.description,
      category: sat.agency,
      badge: `${sat.sensor_type} • ${res}`,
    }
  })
})

const providerOptions = computed<SelectOption[]>(() => {
  return harvestStore.availableProviders.map((prov) => {
    const isCred = prov.id !== 'aws-earthsearch' && prov.id !== 'opentopography-glacier'
    return {
      value: prov.id,
      label: prov.name,
      sublabel: prov.sublabel,
      category: prov.category,
      badge: isCred ? 'Authenticated' : 'Public',
    }
  })
})

const currentSourceStatus = computed(() => {
  const pId = harvestStore.providerId
  if (pId === 'copernicus-dataspace') {
    return 'Copernicus Data Space • STAC & S3 Ready'
  } else if (pId === 'nasa-earthdata') {
    return 'NASA Earthdata • CMR & EDL Ready'
  } else if (pId === 'isro-bhuvan-vedas') {
    return 'ISRO VEDAS / Bhuvan • Active'
  } else if (pId === 'aws-earthsearch') {
    return 'AWS Earth Search • Public STAC'
  } else if (pId === 'opentopography-glacier') {
    return 'OpenTopography • Global DEM Repository'
  }
  const curr = harvestStore.availableProviders.find((p) => p.id === pId)
  return curr ? `${curr.name} • Active` : 'Active Source'
})

const sortedSearchResults = computed(() => {
  const items = [...harvestStore.searchResults]
  if (sortBy.value === 'date') {
    return items.sort((a, b) => {
      const dateA = a.datetime ? new Date(a.datetime).getTime() : 0
      const dateB = b.datetime ? new Date(b.datetime).getTime() : 0
      return dateB - dateA
    })
  } else if (sortBy.value === 'cloud') {
    return items.sort((a, b) => {
      const cloudA = a.cloud_cover ?? 100
      const cloudB = b.cloud_cover ?? 100
      return cloudA - cloudB
    })
  }
  return items
})

function getSceneSatelliteLabel(scene: SearchResultItem): string {
  if (scene.collection) return scene.collection
  return harvestStore.currentSatellite?.id || 'Satellite'
}

function getProcessingLevel(scene: SearchResultItem): string {
  const id = (scene.id || '').toUpperCase()
  if (id.includes('L2A') || (scene.collection || '').toLowerCase().includes('l2a')) return 'L2A'
  if (id.includes('L1C')) return 'L1C'
  if (id.includes('L1TP')) return 'L1TP'
  if (id.includes('L2SP')) return 'L2SP'
  if (id.includes('GRD')) return 'GRD'
  return 'L2'
}

function getSceneResolution(scene: SearchResultItem): string {
  const res = scene.resolution_meters || harvestStore.currentSatellite?.resolution_meters
  return res && res > 0 ? `${res}m` : 'Native'
}

async function onSearchCatalog() {
  await harvestStore.search()
  if (harvestStore.searchResults.length > 0) {
    isRightPanelOpen.value = true
  }
}

function setDatePreset(daysBack: number) {
  const end = new Date()
  const start = new Date()
  start.setDate(end.getDate() - daysBack)
  harvestStore.startDate = start.toISOString().split('T')[0]
  harvestStore.endDate = end.toISOString().split('T')[0]
}

function setSummer2024() {
  harvestStore.startDate = '2024-06-01'
  harvestStore.endDate = '2024-09-30'
}

async function handleFileUpload(event: Event) {
  const target = event.target as HTMLInputElement
  if (!target.files || target.files.length === 0) return
  const file = target.files[0]
  try {
    const analysis = await api.uploadAOI(file)
    harvestStore.setAoi(analysis.normalized_geometry, analysis)
  } catch (e: any) {
    harvestStore.errorMessage = e.message || 'Failed to upload GeoJSON'
  }
}

async function onStartHarvest() {
  const job = await harvestStore.startHarvest(
    harvestStore.harvestTaskName,
    harvestStore.customDestinationDir
  )
  if (job) {
    router.push({ name: 'jobs', query: { active: job.id } })
  }
}

function formatDate(isoStr?: string) {
  if (!isoStr) return ''
  try {
    return new Date(isoStr).toLocaleDateString()
  } catch {
    return isoStr
  }
}

// Topo Sheets Integration
const toposheetDestDir = ref(harvestStore.customDestinationDir || '/home/himalaya/Desktop/divakar/test')
const indexFile = ref<File | null>(null)

watch(
  () => harvestStore.customDestinationDir,
  (val) => {
    if (val) toposheetDestDir.value = val
  }
)

watch(
  () => toposheetDestDir.value,
  (val) => {
    if (val) harvestStore.customDestinationDir = val
  }
)

watch(
  () => [
    harvestStore.toposheetFilterQuery,
    harvestStore.toposheetFilterScale,
    harvestStore.toposheetFilterMillion,
    harvestStore.toposheetFilterDegree,
    harvestStore.toposheetFilterFormat,
    harvestStore.toposheetSortBy,
  ],
  () => {
    if (harvestStore.discoveryMode === 'toposheet') {
      harvestStore.syncToposheetsToMap()
    }
  }
)

function onTopoIndexFile(event: Event) {
  const target = event.target as HTMLInputElement
  if (target.files && target.files.length > 0) {
    indexFile.value = target.files[0]
    harvestStore.uploadTopoSheetIndex(target.files[0])
  }
}

async function onSearchTopoSheets() {
  await harvestStore.searchToposheets()
  if (harvestStore.toposheetResults.length > 0) {
    isRightPanelOpen.value = true
  }
}

async function onHarvestBatch(formats: string[] = ['pdf']) {
  await harvestStore.harvestToposheetBatch(formats, toposheetDestDir.value)
}

async function onHarvestSingle(item: any, formats: string[] = ['pdf']) {
  await harvestStore.harvestSingleToposheet(item, formats, toposheetDestDir.value)
}
</script>
