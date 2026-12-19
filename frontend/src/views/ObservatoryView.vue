<template>
  <div class="flex flex-col h-full w-full gh-workspace-bg gh-text-primary overflow-hidden">
    <!-- Top Observatory Header & Sub-View Tab Bar -->
    <div class="px-5 pt-4 pb-0 border-b gh-border gh-surface-primary shrink-0">
      <div class="flex flex-wrap items-center justify-between gap-3 pb-3">
        <div class="min-w-0">
          <div class="flex items-center gap-2.5">
            <BrainCircuit class="w-5 h-5 gh-accent shrink-0" />
            <h1 class="text-[18px] font-semibold tracking-tight gh-text-primary">
              AI Observatory
            </h1>
            <span v-if="activeAoi" class="text-xs gh-text-secondary truncate">{{ activeAoi.is_default ? 'Ladakh' : activeAoi.name }}</span>
          </div>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <router-link
            v-if="activeTab === 'sources' || activeDownloadCount" to="/jobs"
            class="px-3 py-1.5 rounded-[7px] gh-btn-secondary text-[12.5px] font-medium flex items-center gap-1.5"
            title="Inspect active and completed downloads in GeoHarvest Downloads"
          >
            <Download class="w-3.5 h-3.5 gh-accent" />
            <span>Downloads Queue</span>
            <span
              v-if="activeDownloadCount > 0"
              class="px-1.5 py-0.2 rounded-full text-[10.5px] font-mono font-semibold bg-[#2DD4BF]/20 gh-accent"
            >
              {{ activeDownloadCount }}
            </span>
          </router-link>
          <button
            type="button"
            @click="refreshAll"
            :disabled="isRefreshing"
            class="px-3 py-1.5 rounded-[7px] gh-btn-secondary text-[12.5px] font-medium flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw :class="['w-3.5 h-3.5', isRefreshing ? 'animate-spin' : '']" />
            <span>Refresh</span>
          </button>
        </div>
      </div>


      <!-- Accessible Single-Row Tablist with Underline Indicator (Modern Web Guidance) -->
      <div
        role="tablist"
        aria-label="AI Observatory sections"
        class="obs-tablist flex items-center gap-5 overflow-x-auto"
      >
        <button
          v-for="tab in tabs"
          :key="tab.id"
          :id="`obs-tab-${tab.id}`"
          type="button"
          role="tab"
          :aria-selected="activeTab === tab.id ? 'true' : 'false'"
          @click="activeTab = tab.id"
          class="obs-tab py-2.5 px-1 text-[13.5px] font-medium flex items-center gap-1.5 whitespace-nowrap cursor-pointer shrink-0"
        >
          <component :is="tab.icon" class="w-4 h-4 shrink-0" />
          <span>{{ tab.label }}</span>
        </button>
      </div>
    </div>

    <!-- Status / Error Toast Banner -->
    <div
      v-if="bannerMessage"
      :class="[
        'px-5 py-2 border-b text-[12.5px] flex items-center justify-between gap-3 shrink-0',
        bannerType === 'error'
          ? 'gh-error-soft-bg gh-error-border gh-error'
          : 'gh-selected-bg gh-border gh-text-primary'
      ]"
    >
      <div class="flex items-center gap-2 min-w-0">
        <span class="truncate">{{ bannerMessage }}</span>
      </div>
      <button
        type="button"
        @click="bannerMessage = null"
        class="text-[11.5px] font-mono opacity-80 hover:opacity-100 cursor-pointer"
      >
        Dismiss
      </button>
    </div>

    <!-- Main Scrollable Tab Panel Area -->
    <div ref="panel" class="flex-1 overflow-y-auto p-5 space-y-5">
      <div v-if="activeTab === 'neurons'" class="overview">
        <div class="ready border gh-border gh-surface-primary">
          <div>
            <h2>{{ busy ? 'Training in progress' : inputsFailed ? 'Training status unavailable' : !inputsLoaded ? 'Checking training data' : inputs.configured ? 'Ready to train' : inputs.demo ? 'Demo available' : 'Training data needed' }}</h2>
            <p class="gh-text-secondary">{{ busy ? 'Scores update after each round.' : inputsFailed ? 'Refresh to try again.' : !inputsLoaded ? 'Waiting for the server.' : inputs.configured ? 'Choose what to forecast and how far ahead.' : inputs.demo ? 'Try training with sample data. Your live model stays unchanged.' : 'Connect a training dataset to get started.' }}</p>
          </div>
          <button class="gh-btn-primary" @click="activeTab='retrain'">{{ busy ? 'View progress' : inputs.configured ? 'Set up training' : inputs.demo ? 'Open demo setup' : 'View setup' }}</button>
        </div>
        <NeuronGraph :refresh="graphRefresh" />
      </div>
      <!-- ================================================================ -->
      <!-- SUB-VIEW 1: DATA SOURCES & VERSIONS                              -->
      <!-- ================================================================ -->
      <section
        v-show="activeTab === 'sources'"
        role="tabpanel"
        aria-labelledby="obs-tab-sources"
        class="space-y-4"
      >
      <!-- Active Observatory Area of Interest (AOI) Selector Bar -->
      <div
        class="mb-2.5 px-3 py-2 rounded-[8px] border gh-border gh-surface-secondary flex flex-wrap items-center justify-between gap-2.5 text-[12px]"
      >
        <div class="flex flex-wrap items-center gap-2.5 min-w-0">
          <label
            for="obs-aoi-select"
            class="inline-flex items-center gap-1.5 font-semibold gh-text-primary shrink-0"
          >
            <MapPin class="w-3.5 h-3.5 gh-accent shrink-0" />
            <span>Download area</span>
          </label>
          <select
            id="obs-aoi-select"
            name="active_aoi_id"
            :value="selectedAoiId"
            :disabled="isUpdatingAoi || availableAois.length === 0"
            @change="onSelectAoi(($event.target as HTMLSelectElement).value)"
            class="px-2.5 py-1 rounded-[6px] border gh-border gh-surface-primary gh-text-primary text-[12px] font-medium max-w-[300px]"
          >
            <option
              v-for="opt in availableAois"
              :key="opt.aoi_id"
              :value="opt.aoi_id"
            >
              {{ opt.name }}{{ opt.area_km2 > 0 ? ` (${opt.area_km2.toLocaleString()} km²)` : '' }}
            </option>
          </select>

          <div
            v-if="activeAoi && detailedSources"
            class="flex flex-wrap items-center gap-1.5 font-mono text-[11px] gh-text-secondary"
          >
            <span class="px-1.5 py-0.5 rounded-[4px] border gh-border gh-surface-primary gh-text-primary">
              {{ activeAoi.geometry_type }} &middot; {{ activeAoi.area_km2.toLocaleString() }} km&sup2;
            </span>
            <span
              v-if="activeAoi.bbox.length === 4"
              class="px-1.5 py-0.5 rounded-[4px] border gh-border gh-surface-primary"
              title="Bounding Box [minLon, minLat, maxLon, maxLat] (EPSG:4326)"
            >
              bbox {{ formatBbox(activeAoi.bbox) }}
            </span>
          </div>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <button
            v-if="activeAoi && !activeAoi.is_default"
            type="button"
            :disabled="isUpdatingAoi"
            @click="resetDefaultAoi"
            class="px-2.5 py-1 rounded-[6px] gh-btn-secondary text-[11.5px] font-medium cursor-pointer"
          >
            Reset to Ladakh Default
          </button>

          <div class="obs-upload-control inline-flex items-center">
            <input
              id="obs-aoi-upload"
              ref="aoiFileInputRef"
              type="file"
              name="aoi_file"
              accept=".geojson,.json,.kml,.wkt,.zip"
              class="visually-hidden"
              :disabled="isUpdatingAoi"
              @change="handleAoiUpload"
            />
            <label
              for="obs-aoi-upload"
              class="obs-upload-label px-2.5 py-1 rounded-[6px] gh-btn-secondary text-[11.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
              title="Upload GeoJSON, KML, WKT, or zipped Shapefile as Observatory AOI"
            >
              <Upload class="w-3.5 h-3.5 gh-accent" />
              <span>{{ isUpdatingAoi ? 'Updating AOI...' : 'Upload boundary' }}</span>
            </label>
          </div>
        </div>
      </div>
        <div class="flex flex-wrap items-center justify-between gap-3">
          <h2 class="text-[15px] font-semibold">Data sources ({{ sources.length }})</h2>
          <button
            type="button"
            @click="openCreateSourceModal"
            class="px-3.5 py-1.5 rounded-[8px] gh-btn-primary text-[12.5px] font-semibold flex items-center gap-1.5 cursor-pointer"
          >
            <Plus class="w-4 h-4" />
            <span>Add Data Source</span>
          </button>
        </div>

        <!-- Category Filter & Search Landmark -->
        <div role="search"
          aria-label="Filter Observatory data catalog"
          class="flex flex-wrap items-center justify-between gap-2.5 p-2.5 rounded-[9px] border gh-border gh-surface-primary"
        >
          <select v-model="selectedCategory" aria-label="Source category" class="px-2 py-1 rounded border gh-border text-xs">
            <option v-for="cat in sourceCategories" :value="cat.id" :key="cat.id">{{ cat.label }} ({{ categoryCounts[cat.id] ?? 0 }})</option>
          </select>
          <label class="text-xs"><input type="checkbox" v-model="detailedSources" /> Show technical details</label>

          <div class="flex items-center gap-2">
            <label for="obs-source-search" class="visually-hidden">Filter data sources</label>
            <div class="relative">
              <Search class="w-3.5 h-3.5 gh-text-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                id="obs-source-search"
                v-model="sourceSearch"
                type="search"
                name="source_search"
                placeholder="Search sources…"
                autocorrect="off"
                autocapitalize="none"
                spellcheck="false"
                class="pl-8 pr-2.5 py-1 rounded-[6px] border gh-border text-[12px] w-[220px]"
              />
            </div>
          </div>
        </div>

        <form class="batch border gh-border gh-surface-primary" @submit.prevent="downloadSelected">
          <label class="flex items-center gap-2">
            <input type="checkbox" :checked="allVisible" :indeterminate="visibleCount > 0 && !allVisible"
              :disabled="queuing || !selectable.length" @change="toggleVisible" />
            {{ sourceSearch || selectedCategory !== 'all' ? 'Select visible' : 'Select all' }}
          </label>
          <button v-if="selection.size" type="button" class="gh-accent" :disabled="queuing" @click="selection.clear()">Clear</button>
          <span v-if="selection.size > visibleCount">{{ selection.size - visibleCount }} hidden by filters</span>
          <label class="from">From <input type="date" required v-model="dateFrom" :disabled="queuing" /></label>
          <label>To <input type="date" required v-model="dateTo" :min="dateFrom" :disabled="queuing" /></label>
          <button type="submit" class="gh-btn-primary rounded-lg px-4 py-2 flex items-center gap-2"
            :disabled="!selection.size || queuing || !dateFrom || !dateTo || dateFrom > dateTo || isUpdatingAoi || !activeAoi">
            <Download class="w-4 h-4" /> {{ queuing ? 'Queuing…' : 'Download selected (' + selection.size + ')' }}
          </button>
          <p v-if="dateFrom && dateTo && dateFrom > dateTo" role="alert" class="w-full gh-error">Choose an end date on or after the start date.</p>
          <p v-else-if="selection.size" class="w-full gh-text-secondary">
            Both dates are included where available. Static datasets and fixed files download in full.
          </p>
        </form>
        <div v-if="batchMessage || batchErrors.length" role="status" class="text-sm space-y-1">
          {{ batchMessage }} <router-link class="gh-accent underline" to="/jobs">View downloads</router-link>
          <p v-for="message in batchErrors" :key="message" class="gh-error">{{ message }}</p>
        </div>
        <div
          tabindex="0"
          role="region"
          aria-label="Observatory data sources table"
          class="obs-table-wrapper border gh-border rounded-[10px] gh-surface-primary"
        >
          <table class="w-full text-left border-collapse text-[12.5px]">
            <thead>
              <tr class="gh-surface-secondary border-b gh-border text-[11px] uppercase tracking-wider gh-text-secondary">
                <th scope="col" class="w-10"><span class="visually-hidden">Select</span></th>
                <th scope="col" class="px-4 py-2.5 font-semibold">Source</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Provider &amp; Category</th>
                <th v-if="detailedSources" scope="col" class="px-3 py-2.5 font-semibold">Variables</th>
                <th v-if="detailedSources" scope="col" class="px-3 py-2.5 font-semibold">Upstream Archive</th>
                <th v-if="detailedSources" scope="col" class="px-3 py-2.5 font-semibold">Local Cube Range</th>
                <th v-if="detailedSources" scope="col" class="px-3 py-2.5 font-semibold">Missing</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Status</th>
                <th scope="col" class="px-4 py-2.5 font-semibold text-right">Actions</th>
              </tr>
            </thead>
            <tbody class="divide-y gh-divide">
              <tr
                v-for="src in filteredSources"
                :key="src.source_id"
                :class="[!src.enabled ? 'opacity-65' : '', 'hover:gh-surface-secondary/50 transition-colors']"
              >
                <td class="pl-4 py-3 align-top">
                  <input type="checkbox" v-model="selection" :value="src.source_id"
                    :aria-label="'Select ' + src.name" :disabled="queuing || !canDownload(src)" />
                </td>
                <td class="px-4 py-3 align-top">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span
                      v-if="detailedSources && src.extra_params?.catalog_id"
                      class="px-1.5 py-0.2 rounded-[4px] font-mono text-[10px] font-semibold gh-selected-bg gh-accent border gh-border"
                    >
                      {{ src.extra_params.catalog_id }}
                    </span>
                    <span class="font-semibold gh-text-primary">{{ src.name }}</span>
                    <span v-if="src.enabled && !src.download_kind" class="text-xs gh-text-secondary">
                      Needs a download URL or monthly CSV
                    </span>
                    <span
                      v-if="!src.enabled"
                      class="px-1.5 py-0.2 rounded-[4px] font-mono text-[10px] gh-surface-secondary gh-text-muted border gh-border"
                    >
                      Disabled
                    </span>
                  </div>
                  <div v-if="detailedSources" class="font-mono text-[11px] gh-text-secondary mt-0.5 break-all">
                    {{ src.asset_id }}
                  </div>
                  <div
                    v-if="detailedSources && src.extra_params?.purpose"
                    class="text-[11px] gh-text-secondary mt-0.5 max-w-[340px]"
                  >
                    {{ src.extra_params.purpose }}
                  </div>
                  <div v-if="detailedSources" class="text-[11px] gh-text-muted mt-0.5 flex flex-wrap items-center gap-1.5">
                    <span>{{ src.spatial_resolution }} &middot; {{ src.temporal_cadence }}</span>
                    <span
                      v-if="src.requires_spatial_aggregation"
                      class="px-1.5 py-0.2 rounded-[4px] border gh-warning-border gh-warning-soft-bg gh-warning font-mono text-[10px]"
                    >
                      Spatial Agg Required
                    </span>
                    <a
                      v-if="src.extra_params?.portal_url"
                      :href="String(src.extra_params.portal_url)"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="inline-flex items-center gap-0.5 gh-accent hover:underline font-medium"
                    >
                      <span>Portal</span>
                      <ExternalLink class="w-2.5 h-2.5" />
                    </a>
                  </div>
                </td>
                <td class="px-3 py-3 align-top whitespace-nowrap">
                  <div class="flex flex-col gap-1">
                    <span
                      :class="[
                        'inline-flex w-fit items-center gap-1 px-2 py-0.5 rounded-[5px] text-[11px] font-mono font-semibold border',
                        src.provider === 'google_earth_engine'
                          ? 'gh-selected-bg gh-focus-border gh-accent'
                          : 'gh-surface-secondary gh-border gh-text-primary'
                      ]"
                    >
                      <Globe v-if="src.provider === 'google_earth_engine'" class="w-3 h-3" />
                      <span>{{ providerLabel(src.provider) }}</span>
                    </span>
                    <span
                      :class="categoryBadgeClass(sourceCategoryOf(src))"
                      class="inline-flex w-fit px-1.5 py-0.2 rounded-[4px] text-[10px] font-medium border"
                    >
                      {{ categoryLabel(sourceCategoryOf(src)) }}
                    </span>
                  </div>
                </td>
                <td v-if="detailedSources" class="px-3 py-3 align-top">
                  <div class="flex flex-wrap gap-1 max-w-[210px]">
                    <span
                      v-for="v in src.variables"
                      :key="v"
                      class="px-1.5 py-0.5 rounded-[4px] text-[10.5px] font-mono gh-surface-secondary border gh-border gh-text-primary"
                    >
                      {{ v }}
                    </span>
                  </div>
                </td>
                <td v-if="detailedSources" class="px-3 py-3 align-top font-mono text-[11.5px] whitespace-nowrap gh-text-secondary">
                  {{ src.archive_start_date }} &rarr; {{ src.archive_end_date || 'present' }}
                </td>
                <td v-if="detailedSources" class="px-3 py-3 align-top font-mono text-[11.5px] whitespace-nowrap">
                  <span v-if="src.local_start_date && src.local_end_date" class="gh-text-primary">
                    {{ src.local_start_date }} &rarr; {{ src.local_end_date }}
                  </span>
                  <span v-else class="gh-text-muted">Not synced</span>
                </td>
                <td v-if="detailedSources" class="px-3 py-3 align-top font-mono text-[11.5px] whitespace-nowrap">
                  <span v-if="src.missing_fraction !== null && src.missing_fraction !== undefined">
                    {{ (src.missing_fraction * 100).toFixed(1) }}%
                  </span>
                  <span v-else class="gh-text-muted">--</span>
                </td>
                <td class="px-3 py-3 align-top">
                  <div class="flex flex-col gap-1">
                    <span :class="freshnessBadgeClass(src.freshness_status)" class="inline-flex w-fit px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono font-semibold uppercase">
                      {{ src.freshness_status }}
                    </span>
                    <div
                      v-for="job in src.active_download_jobs.slice(0, 2)"
                      :key="job.job_id"
                      class="text-[10.5px] font-mono gh-turquoise"
                    >
                      <router-link :to="{ name: 'jobs', query: { active: job.job_id } }" class="underline">
                        {{ job.dataset_version }} ({{ job.status }})
                      </router-link>
                      <span v-if="job.aoi_name" class="block text-[9.5px] gh-text-muted">
                        AOI: {{ job.aoi_name }}
                      </span>
                    </div>
                    <div
                      v-for="ver in detailedSources ? src.downloaded_versions.slice(0, 2) : []"
                      :key="ver.job_id"
                      class="text-[10.5px] font-mono gh-success"
                    >
                      <router-link :to="{ name: 'jobs', query: { active: ver.job_id } }" class="underline">
                        {{ ver.dataset_version }} (downloaded)
                      </router-link>
                      <span v-if="ver.aoi_name" class="block text-[9.5px] gh-text-muted">
                        AOI: {{ ver.aoi_name }}
                      </span>
                    </div>
                  </div>
                </td>
                <td class="px-4 py-3 align-top text-right whitespace-nowrap">
                  <div class="inline-flex items-center gap-1.5">
                    <button
                      type="button"
                      @click="toggleSourceEnabled(src)"
                      :class="[
                        'p-1.5 rounded-[6px] border cursor-pointer',
                        src.enabled
                          ? 'gh-selected-bg gh-border gh-accent'
                          : 'gh-surface-secondary gh-border gh-text-muted'
                      ]"
                      :title="src.enabled ? 'Disable source' : 'Enable source'"
                      :aria-label="src.enabled ? `Disable ${src.name}` : `Enable ${src.name}`"
                    >
                      <Power class="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      @click="openEditSourceModal(src)"
                      class="p-1.5 rounded-[6px] gh-btn-secondary cursor-pointer"
                      title="Modify data source"
                    >
                      <Pencil class="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      @click="openDeleteConfirm(src)"
                      class="p-1.5 rounded-[6px] border gh-border gh-surface-secondary hover:gh-error-soft-bg hover:gh-error cursor-pointer"
                      title="Remove or archive data source"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </td>
              </tr>
              <tr v-if="filteredSources.length === 0">
                <td :colspan="detailedSources ? 9 : 5" class="px-4 py-6 text-center text-[12.5px] gh-text-secondary">
                  No data sources match the current category or search filter.
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ================================================================ -->
      <!-- SUB-VIEW 2: RETRAINING SCHEDULE & RUN HISTORY                    -->
      <!-- ================================================================ -->
      <section
        v-show="activeTab === 'retrain'"
        role="tabpanel"
        aria-labelledby="obs-tab-retrain"
        class="space-y-5"
      >
        <div class="grid grid-cols-1 xl:grid-cols-3 gap-4">
          <div class="xl:col-span-3 border gh-border rounded-[10px] gh-surface-primary p-4 text-[12.5px] space-y-2">
          <p v-if="busy" role="status">Training in progress. <button class="gh-accent underline" @click="activeTab='neurons'">View live scores</button></p>
          <p v-else-if="inputsLoaded && !inputs.configured">{{ inputs.demo ? 'Only the synthetic demo is available. It cannot replace a live model.' : 'Connect training data before starting a run.' }}</p>
          <details>
            <summary>Training data and evaluation</summary>
          <p>Train E06 stacking weights on monthly forecasts from 2001–2015. Compare against the current champion or equal weights on 2016–2020 observations. The 2021–2025 blind test stays separate.</p>
          <p v-if="!inputs.configured" class="gh-text-secondary">No training cube found. Set GEOHARVEST_AI_CUBE_PATH or place the prepared cube at data/cubes/ladakh.zarr.</p>
          </details>
        </div>
          <!-- Create / Edit Schedule Card -->
          <div class="border gh-border rounded-[10px] gh-surface-primary p-4 space-y-3">
            <div class="flex items-center justify-between">
              <h2 class="text-[14.5px] font-semibold gh-text-primary flex items-center gap-2">
                <CalendarClock class="w-4 h-4 gh-accent" />
                <span>{{ editingSchedule ? "Edit Schedule" : "Retraining" }}</span>
              </h2>
            </div>

            <div class="space-y-3 text-[12.5px]">
              <fieldset class="space-y-2">
                <legend class="font-semibold">Forecast targets</legend>
                <label class="mr-3"><input type="checkbox" v-model="scheduleForm.target_variables" value="snow_cover_anomaly" /> Snow cover</label>
                <label><input type="checkbox" v-model="scheduleForm.target_variables" value="lst_anomaly" /> Land temperature</label>
              </fieldset>
              <fieldset class="space-y-2">
                <legend class="font-semibold">Lead in months</legend>
                <label v-for="lead in [1, 2, 3]" :key="lead" class="mr-4"><input type="checkbox" v-model="scheduleForm.lead_months" :value="lead" /> {{ lead }}</label>
              </fieldset>
              <p v-if="!validScope" role="alert">Choose a target and a lead.</p>
              <label class="flex items-center gap-2 cursor-pointer">
                <input v-model="scheduleForm.auto_promote_on_improvement" type="checkbox" />
                <span>Replace the current model if the new one passes validation</span>
              </label>
              <details class="space-y-3">
                <summary>Data sync and error limits</summary>
              <label class="flex items-center gap-2 cursor-pointer">
                <input v-model="scheduleForm.sync_sources_before_retrain" type="checkbox" />
                <span>Sync enabled monthly CSV feeds before training</span>
              </label>
              <div>
                <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">
                  Max Allowed RMSE Regression (%)
                </label>
                <input
                  v-model.number="scheduleForm.max_rmse_regression_pct"
                  type="number"
                  step="0.5"
                  min="0"
                  max="50"
                  class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono text-[12.5px]"
                />
              </div>
              </details>
              <div class="flex flex-wrap gap-2">
                <button v-if="inputs.demo" :class="inputs.configured ? 'gh-btn-secondary' : 'gh-btn-primary'" class="px-3 py-1.5 rounded" :disabled="busy || !validScope" @click="triggerManualRetrain(true)">Run demo</button>
                <button v-if="inputs.configured" class="gh-btn-primary px-3 py-1.5 rounded" :disabled="busy || !validScope" @click="triggerManualRetrain(false)">Start training</button>
              </div>
              <details ref="scheduleEditor">
                <summary>{{ editingSchedule ? 'Edit schedule' : 'Set up a recurring run' }}</summary>
                <form @submit.prevent="submitSchedule" class="space-y-3 mt-3">
              <div>
                <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Schedule Name</label>
                <input
                  v-model="scheduleForm.name"
                  required
                  type="text"
                  placeholder="Monthly Ladakh Seasonal Refresh"
                  class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border text-[12.5px]"
                />
              </div>

              <div class="grid grid-cols-2 gap-2.5">
                <div>
                  <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Interval Type</label>
                  <select
                    v-model="scheduleForm.interval_type"
                    class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border text-[12.5px]"
                  >
                    <option value="monthly_day">Monthly on Day</option>
                    <option value="interval_days">Every N Days</option>
                    <option value="cron">Cron (5-field UTC)</option>
                  </select>
                </div>
                <div>
                  <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">
                    {{
                      scheduleForm.interval_type === 'monthly_day'
                        ? 'Day of Month (1-28)'
                        : scheduleForm.interval_type === 'interval_days'
                        ? 'Days'
                        : 'Cron Expression'
                    }}
                  </label>
                  <input
                    v-model="scheduleForm.interval_value"
                    required
                    type="text"
                    class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono text-[12.5px]"
                  />
                </div>
              </div>

              <button
                type="submit" :disabled="!validScope"
                class="w-full py-2 rounded-[7px] gh-btn-primary text-[12.5px] font-semibold cursor-pointer"
              >
                {{ editingSchedule ? "Update Schedule" : "Save Schedule" }}
              </button>
              <button v-if="editingSchedule" type="button" @click="editingSchedule = null">Cancel edit</button>
            </form>
              </details>
            </div>
          </div>

          <!-- Active Schedules List -->
          <div class="xl:col-span-2 border gh-border rounded-[10px] gh-surface-primary p-4 space-y-3">
            <h2 class="text-[14.5px] font-semibold gh-text-primary">
              Schedules ({{ schedules.length }})
            </h2>

            <div v-if="schedules.length === 0" class="py-8 text-center gh-text-muted text-[13px]">
              No scheduled runs. Choose “Set up a recurring run” to automate training.
            </div>

            <div v-else class="divide-y gh-divide">
              <div
                v-for="sched in schedules"
                :key="sched.schedule_id"
                class="py-3 flex flex-wrap items-center justify-between gap-3"
              >
                <div class="min-w-0">
                  <div class="flex items-center gap-2">
                    <span class="font-semibold gh-text-primary">{{ sched.name }}</span>
                    <span
                      :class="[
                        'px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono uppercase',
                        sched.enabled
                          ? 'gh-selected-bg gh-accent border gh-border'
                          : 'gh-surface-secondary gh-text-muted border gh-border'
                      ]"
                    >
                      {{ sched.enabled ? 'Enabled' : 'Paused' }}
                    </span>
                  </div>
                  <div class="text-[11.5px] font-mono gh-text-secondary mt-0.5">
                    {{ sched.interval_type }}={{ sched.interval_value }} &middot;
                    {{ sched.target_variables.join(', ') }} · {{ sched.lead_months.join(', ') }} mo ·
                    Next: {{ formatDateTime(sched.next_run_at) }} &middot;
                    Sync via GeoHarvest: {{ sched.sync_sources_before_retrain ? 'Yes' : 'No' }}
                  </div>
                </div>
                <div class="flex items-center gap-1.5">
                  <button type="button" class="gh-btn-secondary rounded-[6px] px-2.5 py-1 text-[11.5px]" @click="editSchedule(sched)">Edit</button>
                  <button
                    type="button"
                    @click="toggleSchedule(sched)"
                    class="px-2.5 py-1 rounded-[6px] gh-btn-secondary text-[11.5px] cursor-pointer"
                  >
                    {{ sched.enabled ? 'Pause' : 'Enable' }}
                  </button>
                  <button
                    type="button"
                    @click="triggerScheduleRun(sched.schedule_id)" :disabled="busy || !inputs.configured"
                    class="px-2.5 py-1 rounded-[6px] gh-btn-primary text-[11.5px] font-semibold cursor-pointer"
                  >
                    Run Now
                  </button>
                  <button
                    type="button"
                    @click="removeSchedule(sched.schedule_id)"
                    class="p-1.5 rounded-[6px] border gh-border gh-surface-secondary hover:gh-error cursor-pointer"
                    title="Delete schedule"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Retrain Run History Table -->
        <div
          tabindex="0"
          role="region"
          aria-label="Retraining run history table"
          class="obs-table-wrapper border gh-border rounded-[10px] gh-surface-primary"
        >
          <div class="px-4 py-3 border-b gh-border flex items-center justify-between">
            <h3 class="text-[14px] font-semibold gh-text-primary">
              Run history ({{ retrainRuns.length }})
            </h3>
          </div>
          <table class="w-full text-left border-collapse text-[12px]">
            <thead>
              <tr class="gh-surface-secondary border-b gh-border text-[11px] uppercase tracking-wider gh-text-secondary">
                <th scope="col" class="px-4 py-2 font-semibold">Run ID</th>
                <th scope="col" class="px-3 py-2 font-semibold">Trigger</th>
                <th scope="col" class="px-3 py-2 font-semibold">Data Cutoff</th>
                <th scope="col" class="px-3 py-2 font-semibold">Dataset Versions</th>
                <th scope="col" class="px-3 py-2 font-semibold">Champion vs. Candidate</th>
                <th scope="col" class="px-3 py-2 font-semibold">Status</th>
                <th scope="col" class="px-4 py-2 font-semibold">Decision</th>
              </tr>
            </thead>
            <tbody class="divide-y gh-divide">
              <tr v-if="retrainRuns.length === 0">
                <td colspan="7" class="px-4 py-6 text-center gh-text-muted">
                  No retraining runs logged yet.
                </td>
              </tr>
              <tr v-for="run in retrainRuns" :key="run.run_id">
                <td class="px-4 py-2.5 font-mono font-semibold"><a v-if="run.dataset_versions_used.cube_sha256 && run.candidate_metrics.rmse != null" class="gh-accent underline" :href="`/api/v1/observatory/retrain/runs/${run.run_id}/model`" target="_blank" rel="noopener" title="View fitted weights and scores">{{ run.run_id }}</a><span v-else>{{ run.run_id }}</span></td>
                <td class="px-3 py-2.5 font-mono uppercase text-[11px]">{{ run.trigger }}</td>
                <td class="px-3 py-2.5 font-mono">{{ run.data_cutoff_date }}</td>
                <td class="px-3 py-2.5 font-mono text-[11px] gh-text-secondary">
                  {{ Object.keys(run.dataset_versions_used).length > 0
                    ? Object.entries(run.dataset_versions_used).map(([k, v]) => `${k}@${v.slice(0, 16)}`).join(', ')
                    : 'Local cube' }}
                </td>
                <td v-if="run.finished_at && !run.dataset_versions_used.cube_sha256 && run.candidate_metrics.rmse != null" class="px-3 py-2.5 gh-text-muted">Legacy scores · unverified</td>
                <td v-else class="px-3 py-2.5 font-mono text-[11.5px]">
                  RMSE {{ run.champion_metrics.rmse?.toFixed(4) ?? '--' }} &rarr; {{ run.candidate_metrics.rmse?.toFixed(4) ?? '--' }}
                  <span v-if="run.candidate_metrics.crps !== undefined" class="gh-text-muted">
                    (CRPS {{ run.champion_metrics.crps?.toFixed(4) ?? '--' }} &rarr; {{ run.candidate_metrics.crps.toFixed(4) }})
                  </span>
                </td>
                <td class="px-3 py-2.5">
                  <span :class="runBadgeClass(run.status)" class="px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono font-semibold uppercase">
                    {{ run.status }}
                  </span>
                </td>
                <td class="px-4 py-2.5 text-[11.5px] gh-text-secondary max-w-[280px]">
                  {{ run.error_message || run.promotion_decision || '--' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ================================================================ -->
      <!-- SUB-VIEW 3: PREDICTION ACCURACY                                  -->
      <!-- ================================================================ -->
      <section
        v-show="activeTab === 'accuracy'"
        role="tabpanel"
        aria-labelledby="obs-tab-accuracy"
        class="space-y-4"
      >
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap items-center gap-2">
            <select
              v-model="accuracyFilters.subregion"
              @change="fetchAccuracy"
              class="px-2.5 py-1.5 rounded-[6px] border gh-border text-[12.5px]"
            >
              <option value="">All Sub-Regions</option>
              <option value="Leh">Leh</option>
              <option value="Nubra">Nubra</option>
              <option value="Zanskar">Zanskar</option>
              <option value="Changthang">Changthang</option>
            </select>
            <select
              v-model="accuracyFilters.target_variable"
              @change="fetchAccuracy"
              class="px-2.5 py-1.5 rounded-[6px] border gh-border text-[12.5px]"
            >
              <option value="">All Targets</option>
              <option value="snow_cover_anomaly">Snow cover</option>
              <option value="lst_anomaly">Land temperature</option>
            </select>
            <select
              v-model="accuracyFilters.lead_months"
              @change="fetchAccuracy"
              class="px-2.5 py-1.5 rounded-[6px] border gh-border text-[12.5px]"
            >
              <option value="">All Lead Months</option>
              <option value="1">Lead 1m</option>
              <option value="2">Lead 2m</option>
              <option value="3">Lead 3m</option>
            </select>
          </div>
          <button
            type="button"
            @click="verifyAgainstCube"
            :disabled="isVerifying || !accuracy?.pending_count"
            class="px-3.5 py-1.5 rounded-[8px] gh-btn-primary text-[12.5px] font-semibold flex items-center gap-1.5 cursor-pointer"
          >
            <CheckCircle2 class="w-4 h-4" />
            <span>{{ isVerifying ? 'Verifying...' : 'Check forecasts' }}</span>
          </button>
        </div>

        <div v-if="accuracy && !accuracy.total_predictions" class="border gh-border gh-surface-primary rounded-lg text-center p-8 text-sm">
          No forecasts to check yet. Scores appear after observations are available.
        </div>
        <template v-else-if="accuracy">
        <div class="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div class="border gh-border rounded-[10px] gh-surface-primary p-4">
            <div class="text-[11px] uppercase tracking-wider gh-text-secondary">Verified RMSE</div>
            <div class="text-[22px] font-mono font-semibold gh-text-primary mt-1">
              {{ accuracy?.rmse !== null && accuracy?.rmse !== undefined ? accuracy.rmse.toFixed(3) : '--' }}
            </div>
          </div>
          <div class="border gh-border rounded-[10px] gh-surface-primary p-4">
            <div class="text-[11px] uppercase tracking-wider gh-text-secondary">Verified MAE</div>
            <div class="text-[22px] font-mono font-semibold gh-text-primary mt-1">
              {{ accuracy?.mae !== null && accuracy?.mae !== undefined ? accuracy.mae.toFixed(3) : '--' }}
            </div>
          </div>
          <div class="border gh-border rounded-[10px] gh-surface-primary p-4">
            <div class="text-[11px] uppercase tracking-wider gh-text-secondary">Conformal Coverage</div>
            <div class="text-[22px] font-mono font-semibold gh-accent mt-1">
              {{
                accuracy?.empirical_coverage !== null && accuracy?.empirical_coverage !== undefined
                  ? `${(accuracy.empirical_coverage * 100).toFixed(1)}%`
                  : '--'
              }}
            </div>
          </div>
          <div class="border gh-border rounded-[10px] gh-surface-primary p-4">
            <div class="text-[11px] uppercase tracking-wider gh-text-secondary">Verified / Pending</div>
            <div class="text-[22px] font-mono font-semibold gh-text-primary mt-1">
              {{ accuracy?.verified_count ?? 0 }} / {{ accuracy?.pending_count ?? 0 }}
            </div>
          </div>
        </div>

        <!-- Per-Expert Weights & MAE Breakdown -->
        <div
          v-if="accuracy && Object.keys(accuracy.per_expert_mean_weight).length > 0"
          class="border gh-border rounded-[10px] gh-surface-primary p-4 space-y-2.5"
        >
          <h3 class="text-[13.5px] font-semibold gh-text-primary">Expert Weight &amp; Error Breakdown</h3>
          <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2.5">
            <div
              v-for="(weight, expertName) in accuracy.per_expert_mean_weight"
              :key="expertName"
              class="px-3 py-2 rounded-[7px] border gh-border gh-surface-secondary flex items-center justify-between text-[12px] font-mono"
            >
              <span class="font-semibold gh-text-primary">{{ expertName }}</span>
              <span class="gh-text-secondary">
                w={{ (weight * 100).toFixed(0) }}%
                <span v-if="accuracy.per_expert_mae[expertName] !== undefined">
                  &middot; MAE={{ accuracy.per_expert_mae[expertName].toFixed(3) }}
                </span>
              </span>
            </div>
          </div>
        </div>

        <!-- Forecast vs. Realized Ledger -->
        <div
          tabindex="0"
          role="region"
          aria-label="Forecast versus realized verification ledger"
          class="obs-table-wrapper border gh-border rounded-[10px] gh-surface-primary"
        >
          <table class="w-full text-left border-collapse text-[12px]">
            <thead>
              <tr class="gh-surface-secondary border-b gh-border text-[11px] uppercase tracking-wider gh-text-secondary">
                <th scope="col" class="px-4 py-2 font-semibold">Unit / Target</th>
                <th scope="col" class="px-3 py-2 font-semibold">Issued &rarr; Target</th>
                <th scope="col" class="px-3 py-2 font-semibold">Pred (Interval)</th>
                <th scope="col" class="px-3 py-2 font-semibold">Realized</th>
                <th scope="col" class="px-3 py-2 font-semibold">Abs Error</th>
                <th scope="col" class="px-3 py-2 font-semibold">Covered</th>
                <th scope="col" class="px-4 py-2 font-semibold">Status</th>
              </tr>
            </thead>
            <tbody class="divide-y gh-divide">
              <tr v-if="!accuracy || accuracy.records.length === 0">
                <td colspan="7" class="px-4 py-6 text-center gh-text-muted">
                  No forecast predictions logged yet.
                </td>
              </tr>
              <tr v-for="rec in accuracy?.records || []" :key="rec.prediction_id">
                <td class="px-4 py-2.5">
                  <div class="font-mono font-semibold">{{ rec.unit_id }}</div>
                  <div class="text-[11px] font-mono gh-text-secondary">{{ rec.target_variable }}</div>
                </td>
                <td class="px-3 py-2.5 font-mono whitespace-nowrap">
                  {{ rec.issuance_date }} &rarr; {{ rec.target_date }} (L{{ rec.lead_months }})
                </td>
                <td class="px-3 py-2.5 font-mono whitespace-nowrap">
                  {{ rec.combined_pred.toFixed(2) }} [{{ rec.lower_bound.toFixed(2) }}, {{ rec.upper_bound.toFixed(2) }}]
                </td>
                <td class="px-3 py-2.5 font-mono">
                  {{ rec.realized_value !== null && rec.realized_value !== undefined ? rec.realized_value.toFixed(2) : '--' }}
                </td>
                <td class="px-3 py-2.5 font-mono">
                  {{ rec.abs_error !== null && rec.abs_error !== undefined ? rec.abs_error.toFixed(3) : '--' }}
                </td>
                <td class="px-3 py-2.5 font-mono">
                  <span v-if="rec.covered_by_interval === true" class="gh-success font-semibold">YES</span>
                  <span v-else-if="rec.covered_by_interval === false" class="gh-error font-semibold">NO</span>
                  <span v-else class="gh-text-muted">--</span>
                </td>
                <td class="px-4 py-2.5">
                  <span
                    :class="[
                      'px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono font-semibold uppercase',
                      rec.verification_status === 'verified'
                        ? 'gh-selected-bg gh-success border gh-border'
                        : 'gh-surface-secondary gh-text-secondary border gh-border'
                    ]"
                  >
                    {{ rec.verification_status }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        </template>
      </section>

      <!-- ================================================================ -->
      <!-- SUB-VIEW 4: QUESTIONS ASKED AUDIT LOG                            -->
      <!-- ================================================================ -->
      <section
        v-show="activeTab === 'queries'"
        role="tabpanel"
        aria-labelledby="obs-tab-queries"
        class="space-y-4"
      >
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="relative flex-1 max-w-md">
            <Search class="w-4 h-4 gh-text-muted absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              v-model="querySearch"
              @input="fetchQueries"
              type="search"
              placeholder="Search questions, sub-regions, or summary answers..."
              class="w-full pl-9 pr-3 py-1.5 rounded-[7px] border gh-border text-[13px]"
            />
          </div>
          <span class="text-[12px] font-mono gh-text-secondary">
            {{ queries.length }} audited queries
          </span>
        </div>

        <div v-if="queries.length === 0" class="border gh-border rounded-[10px] gh-surface-primary p-8 text-center gh-text-muted text-[13px]">
          No AI forecast questions have been logged yet.
        </div>

        <div v-else class="space-y-3">
          <article
            v-for="q in queries"
            :key="q.query_id"
            class="border gh-border rounded-[10px] gh-surface-primary p-4 space-y-2.5"
          >
            <div class="flex flex-wrap items-start justify-between gap-2">
              <div class="min-w-0">
                <h3 class="text-[14px] font-semibold gh-text-primary">{{ q.question_text }}</h3>
                <div class="text-[11px] font-mono gh-text-muted mt-0.5">
                  {{ formatDateTime(q.asked_at) }} &middot; {{ q.model_version }} &middot; {{ Math.round(q.latency_ms) }} ms
                </div>
              </div>
              <span
                v-if="q.verification_summary?.status"
                :class="[
                  'px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono font-semibold uppercase',
                  q.verification_summary.status === 'verified'
                    ? 'gh-selected-bg gh-success border gh-border'
                    : 'gh-surface-secondary gh-text-secondary border gh-border'
                ]"
              >
                {{ q.verification_summary.status }}
                <template v-if="q.verification_summary.mae !== undefined && q.verification_summary.mae !== null">
                  &middot; MAE {{ Number(q.verification_summary.mae).toFixed(3) }}
                </template>
              </span>
            </div>

            <p class="text-[13px] gh-text-secondary leading-relaxed">{{ q.summary_answer }}</p>

            <div class="flex flex-wrap items-center gap-1.5 text-[11px] font-mono">
              <span
                v-for="(val, key) in q.parsed_intent"
                :key="String(key)"
                class="px-2 py-0.5 rounded-[5px] gh-surface-secondary border gh-border gh-text-primary"
              >
                {{ key }}={{ val }}
              </span>
              <span
                v-for="src in q.data_sources_used"
                :key="`${q.query_id}-${src.source_id}`"
                class="px-2 py-0.5 rounded-[5px] gh-selected-bg border gh-border gh-accent"
              >
                {{ src.source_id }}<template v-if="src.version">@{{ src.version }}</template>
              </span>
              <span
                v-for="(weight, exp) in q.expert_weights"
                :key="`${q.query_id}-${exp}`"
                class="px-2 py-0.5 rounded-[5px] gh-surface-elevated border gh-border gh-text-secondary"
              >
                {{ exp }}: {{ (Number(weight) * 100).toFixed(0) }}%
              </span>
            </div>
          </article>
        </div>
      </section>

      <!-- ================================================================ -->
      <!-- SUB-VIEW 5: FIELD OBSERVATIONS (PHYSICAL INSTRUMENTS & QC)       -->
      <!-- ================================================================ -->
      <section
        v-show="activeTab === 'field'"
        role="tabpanel"
        aria-labelledby="obs-tab-field"
        class="space-y-5"
      >
        <!-- Upload / Paste Ingestion Panel -->
        <div class="border gh-border rounded-[10px] gh-surface-primary p-4 space-y-4">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 id="field-ingest-heading" class="text-[15px] font-semibold gh-text-primary flex items-center gap-2">
                <Thermometer class="w-4 h-4 gh-accent" />
                <span>Physical &amp; Field Observation Ingestion</span>
              </h2>
              <p class="text-[12px] gh-text-secondary mt-0.5">
                Deterministic unit/UTC normalization, ambiguity diagnostics, duplicate checks, and strict 4-purpose anti-leakage partitioning.
              </p>
            </div>
            <button
              type="button"
              @click="loadSampleFieldObservation"
              class="px-3 py-1.5 rounded-[7px] gh-btn-secondary text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Sparkles class="w-3.5 h-3.5 gh-accent" />
              <span>Load Sample Observation</span>
            </button>
          </div>

          <form
            aria-labelledby="field-ingest-heading"
            @submit.prevent="previewFieldData"
            class="space-y-4 text-[12.5px]"
          >
            <!-- Top Row: Input Mode Toggle + Dataset Name + Instrument + Subregion -->
            <div class="grid grid-cols-1 lg:grid-cols-12 gap-3 items-start">
              <fieldset class="lg:col-span-4 space-y-1.5">
                <legend class="text-[11.5px] font-medium gh-text-secondary">Input Mode</legend>
                <div class="flex flex-wrap items-center gap-3 pt-1">
                  <label for="field-mode-paste" class="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      id="field-mode-paste"
                      v-model="fieldForm.inputMode"
                      type="radio"
                      name="field_input_mode"
                      value="paste"
                    />
                    <span>Paste Labelled Text</span>
                  </label>
                  <label for="field-mode-upload" class="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      id="field-mode-upload"
                      v-model="fieldForm.inputMode"
                      type="radio"
                      name="field_input_mode"
                      value="upload"
                    />
                    <span>Upload CSV / TXT</span>
                  </label>
                </div>
              </fieldset>

              <div class="lg:col-span-4">
                <label for="field-dataset-name" class="block text-[11.5px] font-medium gh-text-secondary mb-1">
                  Dataset Name <span aria-hidden="true">*</span>
                </label>
                <input
                  id="field-dataset-name"
                  v-model="fieldForm.name"
                  name="field_dataset_name"
                  type="text"
                  required
                  placeholder="Leh AWS Winter 2025 Holdout"
                  class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border text-[12.5px]"
                />
              </div>

              <div class="lg:col-span-2">
                <label for="field-instrument-select" class="block text-[11.5px] font-medium gh-text-secondary mb-1">
                  Instrument Type
                </label>
                <select
                  id="field-instrument-select"
                  v-model="fieldForm.instrumentType"
                  name="field_instrument_type"
                  class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border text-[12.5px]"
                >
                  <option v-for="inst in fieldInstrumentOptions" :key="inst.id" :value="inst.id">
                    {{ inst.label }}
                  </option>
                </select>
              </div>

              <div class="lg:col-span-2">
                <label for="field-subregion-select" class="block text-[11.5px] font-medium gh-text-secondary mb-1">
                  Sub-Region Hint
                </label>
                <select
                  id="field-subregion-select"
                  v-model="fieldForm.subregionHint"
                  name="field_subregion_hint"
                  class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border text-[12.5px]"
                >
                  <option value="">Auto-detect</option>
                  <option value="Leh">Leh</option>
                  <option value="Nubra">Nubra</option>
                  <option value="Zanskar">Zanskar</option>
                  <option value="Changthang">Changthang</option>
                </select>
              </div>
            </div>

            <!-- Purpose Lock Radio Group + Timezone + Explicit Confirmation -->
            <div class="grid grid-cols-1 lg:grid-cols-12 gap-3 items-start">
              <fieldset class="lg:col-span-7 p-3 rounded-[8px] border gh-border gh-surface-secondary space-y-2">
                <legend class="text-[11.5px] font-semibold gh-text-primary px-1">
                  Anti-Leakage Dataset Purpose Lock
                </legend>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <label
                    v-for="opt in fieldPurposeOptions"
                    :key="opt.id"
                    :for="`field-purpose-${opt.id}`"
                    :class="[
                      'flex items-start gap-2 p-2 rounded-[6px] border cursor-pointer',
                      fieldForm.purpose === opt.id
                        ? 'gh-selected-bg gh-focus-border'
                        : 'gh-surface-primary gh-border'
                    ]"
                  >
                    <input
                      :id="`field-purpose-${opt.id}`"
                      v-model="fieldForm.purpose"
                      type="radio"
                      name="field_dataset_purpose"
                      :value="opt.id"
                      class="mt-0.5"
                    />
                    <span class="min-w-0">
                      <span class="block font-semibold text-[12px] gh-text-primary">{{ opt.label }}</span>
                      <span class="block text-[11px] gh-text-secondary">{{ opt.hint }}</span>
                    </span>
                  </label>
                </div>
              </fieldset>

              <div class="lg:col-span-5 p-3 rounded-[8px] border gh-border gh-surface-secondary space-y-2.5">
                <div>
                  <label for="field-timezone-select" class="block text-[11.5px] font-medium gh-text-secondary mb-1">
                    Source Timezone (normalized to ISO-8601 UTC)
                  </label>
                  <select
                    id="field-timezone-select"
                    v-model="fieldForm.defaultTimezone"
                    name="field_default_timezone"
                    class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border gh-surface-primary text-[12.5px]"
                  >
                    <option value="Asia/Kolkata">Asia/Kolkata (IST, UTC+05:30)</option>
                    <option value="UTC">UTC (Coordinated Universal Time)</option>
                    <option value="Asia/Kathmandu">Asia/Kathmandu (NPT, UTC+05:45)</option>
                    <option value="Asia/Karachi">Asia/Karachi (PKT, UTC+05:00)</option>
                    <option value="Asia/Shanghai">Asia/Shanghai (CST, UTC+08:00)</option>
                  </select>
                </div>

                <div class="flex items-start gap-2">
                  <input
                    id="field-tz-confirm"
                    v-model="fieldForm.timezoneConfirmed"
                    type="checkbox"
                    name="field_timezone_confirmed"
                    aria-describedby="field-tz-help"
                    class="mt-0.5"
                  />
                  <label for="field-tz-confirm" class="text-[12px] cursor-pointer">
                    <span class="font-semibold gh-text-primary">Confirm Timezone</span>
                    <span id="field-tz-help" class="block text-[11px] gh-text-secondary">
                      Required before ingesting timestamps that do not carry an explicit UTC offset.
                    </span>
                  </label>
                </div>

                <div v-if="fieldPreview && fieldPreview.invalid_count > 0" class="flex items-start gap-2 pt-1 border-t gh-border">
                  <input
                    id="field-quarantine-invalid"
                    v-model="fieldForm.quarantineInvalid"
                    type="checkbox"
                    name="field_quarantine_invalid"
                    class="mt-0.5"
                  />
                  <label for="field-quarantine-invalid" class="text-[11.5px] gh-warning cursor-pointer">
                    Quarantine {{ fieldPreview.invalid_count }} invalid measurement(s) on commit (excluded from valid queries)
                  </label>
                </div>
              </div>
            </div>

            <!-- Paste Labelled Text Area OR Upload CSV/TXT Control -->
            <div v-if="fieldForm.inputMode === 'paste'" class="space-y-1.5">
              <label for="field-paste-textarea" class="block text-[11.5px] font-medium gh-text-secondary">
                Observation Text (CSV, TSV/TXT, or labelled single/multi-line notes)
              </label>
              <textarea
                id="field-paste-textarea"
                v-model="fieldForm.content"
                name="field_content"
                rows="4"
                placeholder="2025-01-15 09:00, station=Leh, air temperature=-6 C, wind speed=18 km/h, RH=70%"
                aria-describedby="field-paste-hint"
                class="w-full px-3 py-2 rounded-[7px] border gh-border font-mono text-[12px] resize-y"
              ></textarea>
              <p id="field-paste-hint" class="text-[11px] gh-text-secondary">
                Supports CSV headers, TSV/semicolon/whitespace TXT logs, or labelled notes like
                <code class="font-mono">2025-01-15 09:00, station=Leh, air temperature=-6 C, wind speed=18 km/h, RH=70%</code>.
              </p>
            </div>

            <div v-else class="p-3.5 rounded-[8px] border border-dashed gh-border gh-surface-secondary flex flex-wrap items-center justify-between gap-3">
              <div class="min-w-0">
                <div class="text-[12.5px] font-medium gh-text-primary flex items-center gap-1.5">
                  <FileText class="w-4 h-4 gh-accent shrink-0" />
                  <span class="truncate">{{ fieldSelectedFile ? fieldSelectedFile.name : 'Choose a CSV or TXT observation file' }}</span>
                </div>
                <p class="text-[11px] gh-text-secondary mt-0.5">
                  {{ fieldSelectedFile ? `${(fieldSelectedFile.size / 1024).toFixed(1)} KB ready for dry-run validation` : 'Accepts .csv, .txt, and .tsv station files up to 16 MB.' }}
                </p>
              </div>
              <div class="obs-upload-control inline-flex items-center gap-2">
                <input
                  id="field-file-upload"
                  ref="fieldFileInputRef"
                  type="file"
                  name="field_file"
                  accept=".csv,.txt,.tsv,text/csv,text/plain"
                  class="visually-hidden"
                  @change="onFieldFileSelected"
                />
                <label
                  for="field-file-upload"
                  class="obs-upload-label px-3 py-1.5 rounded-[7px] gh-btn-secondary text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <Upload class="w-3.5 h-3.5 gh-accent" />
                  <span>{{ fieldSelectedFile ? 'Change File' : 'Select CSV / TXT' }}</span>
                </label>
              </div>
            </div>

            <!-- Action Buttons -->
            <div class="flex flex-wrap items-center justify-between gap-3 pt-1">
              <div class="text-[11.5px] gh-text-secondary" role="status" aria-live="polite">
                <span v-if="fieldPreview">
                  Preview ready ({{ fieldPreview.detected_format.toUpperCase() }}) &middot;
                  {{ fieldPreview.total_rows }} obs &middot; {{ fieldPreview.valid_count }} valid
                </span>
                <span v-else>
                  Run <strong>Preview &amp; Validate</strong> first to inspect unit/UTC conversions and diagnostics before saving.
                </span>
              </div>
              <div class="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  :disabled="isParsingField || !hasFieldInput"
                  class="px-3.5 py-1.5 rounded-[7px] gh-btn-secondary text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <ShieldCheck class="w-4 h-4 gh-accent" />
                  <span>{{ isParsingField ? 'Validating…' : 'Preview & Validate' }}</span>
                </button>
                <button
                  type="button"
                  @click="ingestFieldData"
                  :disabled="!canCommitFieldIngest || isIngestingField"
                  class="px-4 py-1.5 rounded-[7px] gh-btn-primary text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <Database class="w-4 h-4" />
                  <span>{{ isIngestingField ? 'Ingesting…' : 'Ingest to GeoHarvest' }}</span>
                </button>
              </div>
            </div>
          </form>
        </div>

        <!-- Dry-Run Preview & Diagnostics Panel -->
        <div
          v-if="fieldPreview"
          class="border gh-border rounded-[10px] gh-surface-primary p-4 space-y-4"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="text-[14px] font-semibold gh-text-primary">
              Dry-Run Standardization &amp; QC Preview
            </h3>
            <span class="font-mono text-[11.5px] gh-text-secondary">
              Format: {{ fieldPreview.detected_format }} &middot;
              Instrument: {{ fieldPreview.instrument_type }} &middot;
              UTC Range: {{ fieldPreview.date_start_utc || '--' }} &rarr; {{ fieldPreview.date_end_utc || '--' }}
            </span>
          </div>

          <!-- Unconfirmed Timezone Alert -->
          <div
            v-if="fieldPreview.timezone_assumed_requires_confirmation"
            role="alert"
            class="p-3 rounded-[8px] border gh-warning-border gh-warning-soft-bg gh-warning text-[12px] flex flex-wrap items-center justify-between gap-2"
          >
            <div class="flex items-center gap-2">
              <AlertTriangle class="w-4 h-4 shrink-0" />
              <span>
                <strong>Timezone confirmation required:</strong> Offset-naive timestamps were interpreted as
                <code class="font-mono">{{ fieldPreview.default_timezone }}</code> and converted to UTC.
                Tick <strong>Confirm Timezone</strong> and re-validate before ingesting.
              </span>
            </div>
            <button
              type="button"
              @click="confirmTimezoneAndRevalidate"
              class="px-2.5 py-1 rounded-[6px] gh-surface-primary border gh-warning-border text-[11.5px] font-semibold cursor-pointer"
            >
              Confirm {{ fieldForm.defaultTimezone }} &amp; Re-Validate
            </button>
          </div>

          <!-- Blocking Errors -->
          <div
            v-if="fieldPreview.blocking_errors.length > 0"
            role="alert"
            class="p-3 rounded-[8px] border gh-error-border gh-error-soft-bg gh-error text-[12px] space-y-1"
          >
            <div class="font-semibold">Blocking Errors</div>
            <ul class="list-disc pl-5 space-y-0.5">
              <li v-for="(err, idx) in fieldPreview.blocking_errors" :key="idx">{{ err }}</li>
            </ul>
          </div>

          <!-- KPI Summary Cards -->
          <div class="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-[12px]">
            <div class="p-2.5 rounded-[7px] border gh-border gh-surface-secondary">
              <div class="text-[10.5px] uppercase tracking-wider gh-text-secondary">Total Parsed</div>
              <div class="text-[18px] font-mono font-semibold mt-0.5">{{ fieldPreview.total_rows }}</div>
            </div>
            <div class="p-2.5 rounded-[7px] border gh-border gh-surface-secondary">
              <div class="text-[10.5px] uppercase tracking-wider gh-text-secondary">Valid</div>
              <div class="text-[18px] font-mono font-semibold gh-success mt-0.5">{{ fieldPreview.valid_count }}</div>
            </div>
            <div class="p-2.5 rounded-[7px] border gh-border gh-surface-secondary">
              <div class="text-[10.5px] uppercase tracking-wider gh-text-secondary">Warnings</div>
              <div class="text-[18px] font-mono font-semibold gh-warning mt-0.5">{{ fieldPreview.warning_count }}</div>
            </div>
            <div class="p-2.5 rounded-[7px] border gh-border gh-surface-secondary">
              <div class="text-[10.5px] uppercase tracking-wider gh-text-secondary">Invalid</div>
              <div class="text-[18px] font-mono font-semibold gh-error mt-0.5">{{ fieldPreview.invalid_count }}</div>
            </div>
            <div class="p-2.5 rounded-[7px] border gh-border gh-surface-secondary">
              <div class="text-[10.5px] uppercase tracking-wider gh-text-secondary">Duplicates</div>
              <div class="text-[18px] font-mono font-semibold gh-text-primary mt-0.5">{{ fieldPreview.duplicate_count }}</div>
            </div>
          </div>

          <!-- Parameter Mappings + Unit & UTC Conversions -->
          <div class="grid grid-cols-1 lg:grid-cols-2 gap-3 text-[12px]">
            <div class="p-3 rounded-[8px] border gh-border gh-surface-secondary space-y-2">
              <div class="font-semibold gh-text-primary">Detected Parameter &amp; Unit Mappings</div>
              <div class="flex flex-wrap gap-1.5">
                <span
                  v-for="(target, rawCol) in fieldPreview.column_mappings"
                  :key="rawCol"
                  class="px-2 py-0.5 rounded-[5px] gh-surface-primary border gh-border font-mono text-[11px]"
                >
                  {{ rawCol }} &rarr; <strong class="gh-accent">{{ target }}</strong>
                  <template v-if="fieldPreview.detected_units[rawCol]">
                    ({{ fieldPreview.detected_units[rawCol] }})
                  </template>
                </span>
              </div>
            </div>

            <div class="p-3 rounded-[8px] border gh-border gh-surface-secondary space-y-2">
              <div class="font-semibold gh-text-primary">Unit &amp; UTC Conversions Applied</div>
              <div v-if="fieldPreview.unit_conversions.length === 0 && fieldPreview.warnings.length === 0" class="text-[11.5px] gh-text-secondary">
                All measurements already in canonical SI/CF units and UTC.
              </div>
              <ul class="space-y-1 font-mono text-[11px]">
                <li v-for="(conv, idx) in fieldPreview.unit_conversions" :key="`conv-${idx}`" class="gh-accent">
                  {{ conv }}
                </li>
                <li
                  v-for="(w, idx) in fieldPreview.warnings.filter(w => w !== 'timezone_assumed_requires_confirmation')"
                  :key="`warn-${idx}`"
                  class="gh-text-secondary"
                >
                  {{ w }}
                </li>
              </ul>
            </div>
          </div>

          <!-- Interactive Ambiguous Columns & Missing Units Overrides -->
          <div
            v-if="fieldPreview.ambiguous_columns.length > 0 || fieldPreview.missing_units.length > 0"
            class="p-3 rounded-[8px] border gh-warning-border gh-warning-soft-bg space-y-3 text-[12px]"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="font-semibold gh-warning flex items-center gap-1.5">
                <AlertTriangle class="w-4 h-4" />
                <span>Resolve Ambiguous Columns or Missing Units</span>
              </div>
              <button
                type="button"
                @click="previewFieldData"
                class="px-2.5 py-1 rounded-[6px] gh-surface-primary border gh-border text-[11.5px] font-semibold cursor-pointer"
              >
                Re-Validate with Overrides
              </button>
            </div>

            <div v-if="fieldPreview.ambiguous_columns.length > 0" class="space-y-1.5">
              <div
                v-for="amb in fieldPreview.ambiguous_columns"
                :key="amb.raw_column"
                class="flex flex-wrap items-center gap-2"
              >
                <label :for="`amb-col-${amb.raw_column}`" class="font-mono text-[11.5px] min-w-[140px]">
                  {{ amb.raw_column }}
                  <span class="gh-text-secondary">({{ amb.reason === 'ambiguous_match' ? 'ambiguous' : 'unrecognized' }})</span>
                </label>
                <select
                  :id="`amb-col-${amb.raw_column}`"
                  v-model="fieldColumnOverrides[amb.raw_column]"
                  class="px-2 py-1 rounded-[5px] border gh-border gh-surface-primary text-[11.5px] font-mono"
                >
                  <option value="">-- Leave unmapped --</option>
                  <option value="__ignore__">Ignore column</option>
                  <option
                    v-for="cand in (amb.candidate_parameters.length ? amb.candidate_parameters : allCanonicalFieldParams)"
                    :key="cand"
                    :value="cand"
                  >
                    {{ cand }}
                  </option>
                </select>
              </div>
            </div>

            <div v-if="fieldPreview.missing_units.length > 0" class="space-y-1.5">
              <div
                v-for="mu in fieldPreview.missing_units"
                :key="`${mu.raw_column}-${mu.parameter}`"
                class="flex flex-wrap items-center gap-2"
              >
                <label :for="`mu-unit-${mu.raw_column}`" class="text-[11.5px] min-w-[260px]">
                  <span class="font-mono font-semibold">{{ mu.raw_column }}</span>
                  &rarr; {{ mu.parameter }} (assumed <code class="font-mono">{{ mu.assumed_unit }}</code>)
                </label>
                <input
                  :id="`mu-unit-${mu.raw_column}`"
                  v-model="fieldUnitOverrides[mu.raw_column]"
                  type="text"
                  :placeholder="`Override unit (e.g. ${mu.assumed_unit})`"
                  class="px-2 py-1 rounded-[5px] border gh-border gh-surface-primary font-mono text-[11.5px] w-[200px]"
                />
              </div>
            </div>
          </div>

          <!-- Invalid Measurements & Duplicate Diagnostics -->
          <div v-if="fieldPreview.invalid_measurements.length > 0" class="p-3 rounded-[8px] border gh-error-border gh-error-soft-bg space-y-1.5 text-[11.5px]">
            <div class="font-semibold gh-error">
              Invalid Physical Measurements ({{ fieldPreview.invalid_measurements.length }})
            </div>
            <ul class="space-y-0.5 font-mono">
              <li v-for="(inv, idx) in fieldPreview.invalid_measurements.slice(0, 10)" :key="idx">
                Row {{ inv.row_index }} [{{ inv.station_id }} @ {{ inv.observed_at_utc }}] {{ inv.parameter }}={{ inv.raw_value }} &mdash; {{ inv.reason }}
              </li>
            </ul>
          </div>

          <div v-if="fieldPreview.duplicate_observations.length > 0" class="p-3 rounded-[8px] border gh-warning-border gh-warning-soft-bg space-y-1.5 text-[11.5px]">
            <div class="font-semibold gh-warning">
              Duplicate Observations Detected ({{ fieldPreview.duplicate_observations.length }} — skipped on ingest)
            </div>
            <ul class="space-y-0.5 font-mono">
              <li v-for="(dup, idx) in fieldPreview.duplicate_observations.slice(0, 10)" :key="idx">
                Row {{ dup.row_index }}: ({{ dup.station_id }}, {{ dup.observed_at_utc }}, {{ dup.parameter }}) [{{ dup.source }}]
              </li>
            </ul>
          </div>

          <!-- Per-Parameter Summary Statistics -->
          <div v-if="Object.keys(fieldPreview.summary_stats).length > 0" class="space-y-1.5">
            <h4 class="text-[12.5px] font-semibold gh-text-primary">Per-Parameter Summary Statistics</h4>
            <div tabindex="0" role="region" aria-label="Preview summary statistics" class="obs-table-wrapper border gh-border rounded-[8px]">
              <table class="w-full text-left border-collapse text-[11.5px] font-mono">
                <thead>
                  <tr class="gh-surface-secondary border-b gh-border text-[10.5px] uppercase gh-text-secondary">
                    <th scope="col" class="px-3 py-2">Parameter</th>
                    <th scope="col" class="px-3 py-2">Unit</th>
                    <th scope="col" class="px-3 py-2">Valid / Total</th>
                    <th scope="col" class="px-3 py-2">Min</th>
                    <th scope="col" class="px-3 py-2">Mean</th>
                    <th scope="col" class="px-3 py-2">Max</th>
                    <th scope="col" class="px-3 py-2">Std</th>
                  </tr>
                </thead>
                <tbody class="divide-y gh-divide">
                  <tr v-for="(st, pname) in fieldPreview.summary_stats" :key="pname">
                    <td class="px-3 py-1.5 font-semibold gh-accent">{{ pname }}</td>
                    <td class="px-3 py-1.5">{{ st.unit }}</td>
                    <td class="px-3 py-1.5">{{ st.valid_count }} / {{ st.count }}</td>
                    <td class="px-3 py-1.5">{{ st.min !== null && st.min !== undefined ? st.min.toFixed(2) : '--' }}</td>
                    <td class="px-3 py-1.5">{{ st.mean !== null && st.mean !== undefined ? st.mean.toFixed(2) : '--' }}</td>
                    <td class="px-3 py-1.5">{{ st.max !== null && st.max !== undefined ? st.max.toFixed(2) : '--' }}</td>
                    <td class="px-3 py-1.5">{{ st.std !== null && st.std !== undefined ? st.std.toFixed(2) : '--' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- Standardized Preview Rows -->
          <div v-if="fieldPreview.observations.length > 0" class="space-y-1.5">
            <h4 class="text-[12.5px] font-semibold gh-text-primary">
              Standardized Observations Preview (showing {{ Math.min(50, fieldPreview.observations.length) }} of {{ fieldPreview.observations.length }})
            </h4>
            <div tabindex="0" role="region" aria-label="Standardized field observations preview table" class="obs-table-wrapper max-h-[280px] border gh-border rounded-[8px]">
              <table class="w-full text-left border-collapse text-[11.5px] font-mono">
                <thead>
                  <tr class="gh-surface-secondary border-b gh-border text-[10.5px] uppercase gh-text-secondary">
                    <th scope="col" class="px-3 py-2">Station</th>
                    <th scope="col" class="px-3 py-2">Raw Time &rarr; UTC</th>
                    <th scope="col" class="px-3 py-2">Parameter</th>
                    <th scope="col" class="px-3 py-2">Raw &rarr; Standard</th>
                    <th scope="col" class="px-3 py-2">QC</th>
                  </tr>
                </thead>
                <tbody class="divide-y gh-divide">
                  <tr v-for="(obs, idx) in fieldPreview.observations.slice(0, 50)" :key="idx">
                    <td class="px-3 py-1.5">
                      <span class="font-semibold">{{ obs.station_id }}</span>
                      <span v-if="obs.subregion" class="ml-1 text-[10px] gh-text-muted">({{ obs.subregion }})</span>
                    </td>
                    <td class="px-3 py-1.5 whitespace-nowrap">
                      <span class="gh-text-secondary">{{ obs.observed_at_raw }}</span>
                      &rarr; <span class="gh-text-primary font-semibold">{{ obs.observed_at_utc }}</span>
                    </td>
                    <td class="px-3 py-1.5 gh-accent">{{ obs.parameter }}</td>
                    <td class="px-3 py-1.5 whitespace-nowrap">
                      <span class="gh-text-secondary">{{ obs.raw_value }}</span>
                      &rarr;
                      <span class="font-semibold">
                        {{ obs.categorical_value || (obs.standard_value !== null && obs.standard_value !== undefined ? obs.standard_value : '--') }}
                        {{ obs.standard_unit }}
                      </span>
                    </td>
                    <td class="px-3 py-1.5">
                      <span :class="fieldQcBadgeClass(obs.qc_status)" class="px-1.5 py-0.5 rounded-[4px] text-[10px] uppercase font-semibold border">
                        {{ obs.qc_status }}
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <!-- Persisted Field Datasets Table -->
        <div
          tabindex="0"
          role="region"
          aria-label="Persisted physical field observation datasets"
          class="obs-table-wrapper border gh-border rounded-[10px] gh-surface-primary"
        >
          <div class="px-4 py-3 border-b gh-border flex flex-wrap items-center justify-between gap-2">
            <h3 class="text-[14px] font-semibold gh-text-primary">
              Persisted Field Datasets ({{ fieldDatasets.length }})
            </h3>
            <span class="text-[11.5px] gh-text-secondary">
              Committed datasets auto-register into Data Sources &amp; Versions with spatial-support aggregation enforced.
            </span>
          </div>
          <table class="w-full text-left border-collapse text-[12px]">
            <thead>
              <tr class="gh-surface-secondary border-b gh-border text-[11px] uppercase tracking-wider gh-text-secondary">
                <th scope="col" class="px-4 py-2.5 font-semibold">Dataset</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Instrument</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Purpose Lock</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Stations &amp; Parameters</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">UTC Date Range</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Valid / Flagged</th>
                <th scope="col" class="px-4 py-2.5 font-semibold text-right">Actions</th>
              </tr>
            </thead>
            <tbody class="divide-y gh-divide">
              <tr v-if="fieldDatasets.length === 0">
                <td colspan="7" class="px-4 py-6 text-center gh-text-muted">
                  No physical field observation datasets ingested yet. Use the panel above to validate and ingest CSV, TXT, or labelled notes.
                </td>
              </tr>
              <tr v-for="ds in fieldDatasets" :key="ds.dataset_id" class="hover:gh-surface-secondary/40 transition-colors">
                <td class="px-4 py-3 align-top">
                  <div class="font-semibold gh-text-primary">{{ ds.name }}</div>
                  <div class="font-mono text-[10.5px] gh-text-muted mt-0.5">{{ ds.dataset_id }}</div>
                </td>
                <td class="px-3 py-3 align-top whitespace-nowrap">
                  <span class="px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono font-semibold border gh-border gh-surface-secondary">
                    {{ instrumentLabel(ds.instrument_type) }}
                  </span>
                </td>
                <td class="px-3 py-3 align-top whitespace-nowrap">
                  <span :class="purposeBadgeClass(ds.purpose)" class="inline-flex items-center gap-1 px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono font-semibold uppercase border">
                    <Lock v-if="ds.purpose_locked || ds.purpose === 'validation'" class="w-3 h-3" />
                    <span>{{ purposePillLabel(ds.purpose) }}</span>
                  </span>
                </td>
                <td class="px-3 py-3 align-top">
                  <div class="text-[11.5px] gh-text-primary">
                    {{ ds.stations.length > 0 ? ds.stations.join(', ') : '--' }}
                  </div>
                  <div class="flex flex-wrap gap-1 mt-1">
                    <span
                      v-for="p in ds.parameters"
                      :key="p"
                      class="px-1.5 py-0.2 rounded-[4px] font-mono text-[10px] gh-surface-secondary border gh-border"
                    >
                      {{ p }}
                    </span>
                  </div>
                </td>
                <td class="px-3 py-3 align-top font-mono text-[11px] whitespace-nowrap gh-text-secondary">
                  <div>{{ ds.date_start_utc || '--' }}</div>
                  <div>&rarr; {{ ds.date_end_utc || '--' }}</div>
                </td>
                <td class="px-3 py-3 align-top font-mono text-[11.5px] whitespace-nowrap">
                  <span class="gh-success font-semibold">{{ ds.valid_row_count }}</span>
                  <span class="gh-text-muted"> / </span>
                  <span :class="ds.flagged_row_count > 0 ? 'gh-warning font-semibold' : 'gh-text-secondary'">{{ ds.flagged_row_count }}</span>
                  <span v-if="ds.duplicate_count > 0" class="block text-[10px] gh-text-muted">
                    {{ ds.duplicate_count }} dup skipped
                  </span>
                </td>
                <td class="px-4 py-3 align-top text-right whitespace-nowrap">
                  <div class="inline-flex items-center gap-1.5">
                    <button
                      type="button"
                      @click="openFieldSummaryModal(ds)"
                      class="px-2.5 py-1 rounded-[6px] gh-btn-secondary text-[11.5px] inline-flex items-center gap-1 cursor-pointer"
                      title="Inspect summary statistics, update purpose, or compare against cube"
                    >
                      <BarChart3 class="w-3.5 h-3.5 gh-accent" />
                      <span>Summary</span>
                    </button>
                    <button
                      type="button"
                      @click="openDeleteFieldConfirm(ds)"
                      class="p-1.5 rounded-[6px] border gh-border gh-surface-secondary hover:gh-error-soft-bg hover:gh-error cursor-pointer"
                      title="Delete or archive field dataset"
                      :aria-label="`Delete ${ds.name}`"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <!-- ================================================================ -->
    <!-- NATIVE MODAL 1: ADD / MODIFY DATA SOURCE (WITH GEE PRESETS)      -->
    <!-- ================================================================ -->
    <dialog
      ref="sourceDialogRef"
      aria-labelledby="source-dialog-title"
      class="obs-dialog rounded-[12px] border gh-border gh-surface-primary gh-text-primary p-0 w-[min(680px,95vw)] max-h-[90vh]"
      @close="resetDialogReturnValue(sourceDialogRef)"
    >
      <div class="flex flex-col max-h-[90vh]">
        <div class="px-5 py-3.5 border-b gh-border flex items-center justify-between shrink-0">
          <h1 id="source-dialog-title" class="text-[16px] font-semibold">
            {{ editingSourceId ? `Modify Data Source (${editingSourceId})` : 'Add Observatory Data Source' }}
          </h1>
          <button
            type="button"
            @click="closeSourceModal"
            class="px-2 py-1 rounded-[6px] gh-btn-ghost text-[12px] cursor-pointer"
          >
            Close
          </button>
        </div>

        <form @submit.prevent="submitSourceForm" class="p-5 overflow-y-auto space-y-3.5 text-[12.5px]">
          <!-- Google Earth Engine Quick-Fill Presets -->
          <div class="p-3 rounded-[8px] gh-surface-secondary border gh-border space-y-2">
            <div class="text-[11px] font-semibold uppercase tracking-wider gh-accent">
              Google Earth Engine Quick-Fill Presets
            </div>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="preset in geePresets"
                :key="preset.label"
                type="button"
                @click="applyGeePreset(preset)"
                class="px-2.5 py-1 rounded-[6px] gh-surface-primary border gh-border hover:gh-focus-border text-[11.5px] font-mono cursor-pointer"
              >
                {{ preset.label }}
              </button>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Source ID</label>
              <input
                v-model="sourceForm.source_id"
                :disabled="Boolean(editingSourceId)"
                required
                autofocus
                pattern="^[a-zA-Z0-9_-]+$"
                placeholder="gee_custom_snow_v1"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
              />
            </div>
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Provider</label>
              <select
                v-model="sourceForm.provider"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border"
              >
                <option value="google_earth_engine">Google Earth Engine</option>
                <option value="copernicus_cds">Copernicus CDS</option>
                <option value="nasa_earthdata">NASA Earthdata</option>
                <option value="stac_api">STAC API</option>
                <option value="noaa_cpc">NOAA CPC</option>
                <option value="local_aws">Local AWS</option>
                <option value="local_zarr">Local Zarr</option>
                <option value="field_observation">Field Observation</option>
                <option value="custom">Custom</option>
              </select>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Display Name</label>
              <input
                v-model="sourceForm.name"
                required
                type="text"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border"
              />
            </div>
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">
                Asset / Collection ID
              </label>
              <input
                v-model="sourceForm.asset_id"
                required
                type="text"
                placeholder="MODIS/061/MOD10A1"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
              />
            </div>
          </div>

          <div>
            <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">
              Mapped Variables (comma-separated)
            </label>
            <input
              v-model="sourceForm.variablesCsv"
              required
              type="text"
              placeholder="snow_cover_pct, ndsi, cloud_fraction"
              class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
            />
          </div>

          <!-- Band Mapping Key/Value Editor -->
          <div class="space-y-1.5">
            <div class="flex items-center justify-between">
              <label class="text-[11.5px] font-medium gh-text-secondary">Band Mapping (Variable &rarr; Asset Band)</label>
              <button
                type="button"
                @click="sourceForm.bandRows.push({ key: '', value: '' })"
                class="text-[11.5px] gh-accent font-semibold cursor-pointer"
              >
                + Add Band Mapping
              </button>
            </div>
            <div
              v-for="(row, idx) in sourceForm.bandRows"
              :key="idx"
              class="flex items-center gap-2"
            >
              <input
                v-model="row.key"
                type="text"
                placeholder="snow_cover_pct"
                class="flex-1 px-2 py-1 rounded-[6px] border gh-border font-mono text-[12px]"
              />
              <span class="gh-text-muted">&rarr;</span>
              <input
                v-model="row.value"
                type="text"
                placeholder="NDSI_Snow_Cover"
                class="flex-1 px-2 py-1 rounded-[6px] border gh-border font-mono text-[12px]"
              />
              <button
                type="button"
                @click="sourceForm.bandRows.splice(idx, 1)"
                class="px-2 py-1 rounded-[6px] gh-btn-ghost text-[11px] cursor-pointer"
              >
                &times;
              </button>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Spatial Resolution</label>
              <input
                v-model="sourceForm.spatial_resolution"
                required
                type="text"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border"
              />
            </div>
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Temporal Cadence</label>
              <input
                v-model="sourceForm.temporal_cadence"
                required
                type="text"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border"
              />
            </div>
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Latency (days)</label>
              <input
                v-model.number="sourceForm.latency_days"
                type="number"
                min="0"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
              />
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Archive Start Date</label>
              <input
                v-model="sourceForm.archive_start_date"
                required
                type="date"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
              />
            </div>
            <div>
              <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">
                Archive End Date (blank = ongoing)
              </label>
              <input
                v-model="sourceForm.archive_end_date"
                type="date"
                class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
              />
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-5 pt-1">
            <label class="flex items-center gap-2 cursor-pointer">
              <input v-model="sourceForm.enabled" type="checkbox" />
              <span>Enabled</span>
            </label>
            <label class="flex items-center gap-2 cursor-pointer">
              <input v-model="sourceForm.monthlyFeed" type="checkbox" />
              <span>Use prepared monthly CSV for sync (data/feeds/{{ sourceForm.source_id || 'source_id' }}.csv)</span>
            </label>
            <label class="flex items-center gap-2 cursor-pointer">
              <input v-model="sourceForm.requires_spatial_aggregation" type="checkbox" />
              <span>Requires Spatial Support Aggregation (point AWS)</span>
            </label>
          </div>

          <div class="pt-3 border-t gh-border flex justify-end gap-2">
            <button
              type="button"
              @click="closeSourceModal"
              class="px-3.5 py-1.5 rounded-[7px] gh-btn-secondary text-[12.5px] cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              class="px-4 py-1.5 rounded-[7px] gh-btn-primary text-[12.5px] font-semibold cursor-pointer"
            >
              {{ editingSourceId ? 'Save Changes' : 'Create Source' }}
            </button>
          </div>
        </form>
      </div>
    </dialog>

    <!-- ================================================================ -->
    <!-- NATIVE MODAL 2: DELETE / ARCHIVE CONFIRMATION                    -->
    <!-- ================================================================ -->
    <dialog
      ref="deleteDialogRef"
      aria-labelledby="delete-dialog-title"
      class="obs-dialog rounded-[12px] border gh-border gh-surface-primary gh-text-primary p-5 w-[min(420px,92vw)] space-y-4"
      @close="resetDialogReturnValue(deleteDialogRef)"
    >
      <h1 id="delete-dialog-title" class="text-[15.5px] font-semibold">
        Remove Data Source?
      </h1>
      <p class="text-[13px] gh-text-secondary">
        Remove <span class="font-mono font-semibold gh-text-primary">{{ deleteTargetSource?.source_id }}</span>?
        If referenced by historical retrain runs or query audit logs, it will be safely archived instead of deleted.
      </p>
      <div class="flex justify-end gap-2">
        <button
          type="button"
          autofocus
          @click="deleteDialogRef?.close()"
          class="px-3.5 py-1.5 rounded-[7px] gh-btn-secondary text-[12.5px] cursor-pointer"
        >
          Cancel
        </button>
        <button
          type="button"
          @click="confirmDeleteSource"
          class="px-3.5 py-1.5 rounded-[7px] border gh-error-border gh-error-soft-bg gh-error text-[12.5px] font-semibold cursor-pointer"
        >
          Confirm Remove
        </button>
      </div>
    </dialog>

    <!-- ================================================================ -->
    <!-- NATIVE MODAL 3: FIELD DATASET SUMMARY, PURPOSE AUDIT & COMPARE   -->
    <!-- ================================================================ -->
    <dialog
      ref="fieldSummaryDialogRef"
      aria-labelledby="field-summary-dialog-title"
      class="obs-dialog rounded-[12px] border gh-border gh-surface-primary gh-text-primary p-0 w-[min(740px,95vw)] max-h-[90vh]"
      @close="resetDialogReturnValue(fieldSummaryDialogRef)"
    >
      <div v-if="activeFieldDataset" class="flex flex-col max-h-[90vh]">
        <div class="px-5 py-3.5 border-b gh-border flex items-center justify-between shrink-0">
          <h1 id="field-summary-dialog-title" class="text-[16px] font-semibold truncate">
            {{ activeFieldDataset.name }}
          </h1>
          <button
            type="button"
            autofocus
            @click="fieldSummaryDialogRef?.close()"
            class="px-2 py-1 rounded-[6px] gh-btn-ghost text-[12px] cursor-pointer"
          >
            Close
          </button>
        </div>

        <div class="p-5 overflow-y-auto space-y-4 text-[12.5px]">
          <div class="flex flex-wrap items-center gap-2 font-mono text-[11px]">
            <span class="px-2 py-0.5 rounded-[5px] border gh-border gh-surface-secondary">
              {{ activeFieldDataset.dataset_id }}
            </span>
            <span :class="purposeBadgeClass(activeFieldDataset.purpose)" class="px-2 py-0.5 rounded-[5px] border font-semibold uppercase">
              {{ purposePillLabel(activeFieldDataset.purpose) }}
            </span>
            <span class="px-2 py-0.5 rounded-[5px] border gh-border gh-surface-secondary">
              {{ instrumentLabel(activeFieldDataset.instrument_type) }} &middot; {{ activeFieldDataset.support_type }}
            </span>
            <span class="gh-text-secondary">
              {{ activeFieldDataset.date_start_utc }} &rarr; {{ activeFieldDataset.date_end_utc }}
            </span>
          </div>

          <!-- Per-Parameter Summary Stats Table -->
          <div v-if="activeFieldDataset.summary?.parameters" class="space-y-1.5">
            <h2 class="text-[13px] font-semibold">Parameter Summary Statistics</h2>
            <div tabindex="0" role="region" aria-label="Dataset parameter statistics" class="obs-table-wrapper border gh-border rounded-[8px]">
              <table class="w-full text-left border-collapse text-[11.5px] font-mono">
                <thead>
                  <tr class="gh-surface-secondary border-b gh-border text-[10.5px] uppercase gh-text-secondary">
                    <th scope="col" class="px-3 py-2">Parameter</th>
                    <th scope="col" class="px-3 py-2">Unit</th>
                    <th scope="col" class="px-3 py-2">Valid / Total</th>
                    <th scope="col" class="px-3 py-2">Min</th>
                    <th scope="col" class="px-3 py-2">Mean</th>
                    <th scope="col" class="px-3 py-2">Max</th>
                    <th scope="col" class="px-3 py-2">Std</th>
                  </tr>
                </thead>
                <tbody class="divide-y gh-divide">
                  <tr v-for="(st, pname) in activeFieldDataset.summary.parameters" :key="String(pname)">
                    <td class="px-3 py-1.5 font-semibold gh-accent">{{ pname }}</td>
                    <td class="px-3 py-1.5">{{ st.unit }}</td>
                    <td class="px-3 py-1.5">{{ st.valid_count }} / {{ st.count }}</td>
                    <td class="px-3 py-1.5">{{ st.min !== null && st.min !== undefined ? Number(st.min).toFixed(2) : '--' }}</td>
                    <td class="px-3 py-1.5">{{ st.mean !== null && st.mean !== undefined ? Number(st.mean).toFixed(2) : '--' }}</td>
                    <td class="px-3 py-1.5">{{ st.max !== null && st.max !== undefined ? Number(st.max).toFixed(2) : '--' }}</td>
                    <td class="px-3 py-1.5">{{ st.std !== null && st.std !== undefined ? Number(st.std).toFixed(2) : '--' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- Purpose Update Form (Audit-Logged) -->
          <form @submit.prevent="submitFieldPurposeChange" class="p-3 rounded-[8px] border gh-border gh-surface-secondary space-y-2.5">
            <div class="font-semibold text-[12.5px]">Update Anti-Leakage Purpose (Audit-Logged)</div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label for="purpose-change-select" class="block text-[11px] gh-text-secondary mb-1">New Purpose</label>
                <select
                  id="purpose-change-select"
                  v-model="purposeChangeForm.purpose"
                  class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border gh-surface-primary text-[12px]"
                >
                  <option value="validation">Validation — Independent Holdout</option>
                  <option value="calibration">Calibration</option>
                  <option value="training">Training</option>
                  <option value="analysis_only">Analysis Only</option>
                </select>
              </div>
              <div>
                <label for="purpose-change-reason" class="block text-[11px] gh-text-secondary mb-1">Audit Reason</label>
                <input
                  id="purpose-change-reason"
                  v-model="purposeChangeForm.reason"
                  type="text"
                  placeholder="Document reason for partition change"
                  class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border gh-surface-primary text-[12px]"
                />
              </div>
            </div>
            <div class="flex justify-end">
              <button
                type="submit"
                :disabled="isUpdatingPurpose || purposeChangeForm.purpose === activeFieldDataset.purpose"
                class="px-3 py-1.5 rounded-[6px] gh-btn-secondary text-[12px] font-semibold cursor-pointer"
              >
                {{ isUpdatingPurpose ? 'Updating…' : 'Update Purpose' }}
              </button>
            </div>
          </form>

          <!-- Compare Against Active Cube -->
          <div class="p-3 rounded-[8px] border gh-border gh-surface-secondary space-y-2.5">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="font-semibold text-[12.5px]">Compare Monthly Station Means vs. Active Zarr Cube</div>
              <button
                type="button"
                @click="runFieldCubeComparison"
                :disabled="isComparingField"
                class="px-3 py-1 rounded-[6px] gh-btn-primary text-[11.5px] font-semibold cursor-pointer"
              >
                {{ isComparingField ? 'Comparing…' : 'Compare vs. Active Cube' }}
              </button>
            </div>
            <p v-if="fieldCompareError" role="alert" class="text-[11.5px] gh-error">{{ fieldCompareError }}</p>
            <div v-if="fieldCompareResult" class="space-y-2 text-[11.5px]">
              <p class="gh-text-secondary">{{ fieldCompareResult.support_note }}</p>
              <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono">
                <div class="p-2 rounded-[6px] gh-surface-primary border gh-border">
                  <div class="text-[10px] gh-text-muted">Matched Unit</div>
                  <div class="font-semibold">{{ fieldCompareResult.matched_unit_id }}</div>
                </div>
                <div class="p-2 rounded-[6px] gh-surface-primary border gh-border">
                  <div class="text-[10px] gh-text-muted">Bias ({{ fieldCompareResult.unit }})</div>
                  <div class="font-semibold">{{ fieldCompareResult.bias !== null && fieldCompareResult.bias !== undefined ? fieldCompareResult.bias.toFixed(3) : '--' }}</div>
                </div>
                <div class="p-2 rounded-[6px] gh-surface-primary border gh-border">
                  <div class="text-[10px] gh-text-muted">RMSE / MAE</div>
                  <div class="font-semibold">
                    {{ fieldCompareResult.rmse !== null && fieldCompareResult.rmse !== undefined ? fieldCompareResult.rmse.toFixed(3) : '--' }} /
                    {{ fieldCompareResult.mae !== null && fieldCompareResult.mae !== undefined ? fieldCompareResult.mae.toFixed(3) : '--' }}
                  </div>
                </div>
                <div class="p-2 rounded-[6px] gh-surface-primary border gh-border">
                  <div class="text-[10px] gh-text-muted">Correlation (n={{ fieldCompareResult.n_paired_months }})</div>
                  <div class="font-semibold">{{ fieldCompareResult.correlation !== null && fieldCompareResult.correlation !== undefined ? fieldCompareResult.correlation.toFixed(3) : '--' }}</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </dialog>

    <!-- ================================================================ -->
    <!-- NATIVE MODAL 4: DELETE / ARCHIVE FIELD DATASET CONFIRMATION      -->
    <!-- ================================================================ -->
    <dialog
      ref="deleteFieldDialogRef"
      aria-labelledby="delete-field-dialog-title"
      class="obs-dialog rounded-[12px] border gh-border gh-surface-primary gh-text-primary p-5 w-[min(420px,92vw)] space-y-4"
      @close="resetDialogReturnValue(deleteFieldDialogRef)"
    >
      <h1 id="delete-field-dialog-title" class="text-[15.5px] font-semibold">
        Remove Field Dataset?
      </h1>
      <p class="text-[13px] gh-text-secondary">
        Remove <span class="font-mono font-semibold gh-text-primary">{{ deleteTargetFieldDataset?.name }}</span>?
        Locked validation datasets or audit-referenced records will be safely archived rather than hard-deleted.
      </p>
      <div class="flex justify-end gap-2">
        <button
          type="button"
          autofocus
          @click="deleteFieldDialogRef?.close()"
          class="px-3.5 py-1.5 rounded-[7px] gh-btn-secondary text-[12.5px] cursor-pointer"
        >
          Cancel
        </button>
        <button
          type="button"
          @click="confirmDeleteFieldDataset"
          class="px-3.5 py-1.5 rounded-[7px] border gh-error-border gh-error-soft-bg gh-error text-[12.5px] font-semibold cursor-pointer"
        >
          Confirm Remove
        </button>
      </div>
    </dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import {
  BrainCircuit,
  Database,
  CalendarClock,
  Target,
  MessageSquareText,
  Download,
  RefreshCw,
  Plus,
  Pencil,
  Trash2,
  Globe,
  CheckCircle2,
  Search,
  MapPin,
  Upload,
  ExternalLink,
  Power,
  Thermometer,
  Lock,
  AlertTriangle,
  FileText,
  BarChart3,
  Sparkles,
  ShieldCheck,
} from 'lucide-vue-next'
import NeuronGraph from '../components/NeuronGraph.vue'
import { api } from '../services/api'
import { useJobStore } from '../stores/jobStore'
import type {
  ObservatoryAOIOption,
  ObservatoryAOIState,
  ObservatoryDataSource,
  ObservatoryProvider,
  ObservatoryRetrainSchedule,
  ObservatoryRetrainRun,
  ObservatoryAccuracySummary,
  ObservatoryQueryAudit,
  FieldCubeComparisonResult,
  FieldDatasetPurpose,
  FieldDatasetRecord,
  FieldInstrumentType,
  FieldParseReport,
} from '../types'

type ObservatoryTab = 'neurons' | 'sources' | 'field' | 'retrain' | 'accuracy' | 'queries'

const jobStore = useJobStore()
const activeTab = ref<ObservatoryTab>('neurons')
const panel = ref<HTMLElement | null>(null)
watch(activeTab, () => panel.value?.scrollTo(0, 0))
const detailedSources = ref(false)
const inputsLoaded = ref(false)
const inputsFailed = ref(false)
const scheduleEditor = ref<HTMLDetailsElement | null>(null)
const isRefreshing = ref(false)
const graphRefresh = ref(0)
const isRetraining = ref(false)
const isVerifying = ref(false)

const bannerMessage = ref<string | null>(null)
const bannerType = ref<'info' | 'error'>('info')

const sources = ref<ObservatoryDataSource[]>([])
const schedules = ref<ObservatoryRetrainSchedule[]>([])
const retrainRuns = ref<ObservatoryRetrainRun[]>([])
const accuracy = ref<ObservatoryAccuracySummary | null>(null)
const queries = ref<ObservatoryQueryAudit[]>([])
const querySearch = ref('')

// AOI selection state
const aoiState = ref<ObservatoryAOIState | null>(null)
const isUpdatingAoi = ref(false)
const aoiFileInputRef = ref<HTMLInputElement | null>(null)
const availableAois = computed<ObservatoryAOIOption[]>(() => aoiState.value?.available_aois ?? [])
const activeAoi = computed<ObservatoryAOIOption | null>(() => aoiState.value?.active_aoi ?? null)
const selectedAoiId = computed(() => aoiState.value?.active_aoi_id ?? 'default_ladakh')

// Catalog category filter & search
type SourceCategoryKey =
  | 'all'
  | 'primary_training'
  | 'satellite_validation'
  | 'physics_agents'
  | 'ground_observations'
  | 'scientific_knowledge'
  | 'postponed'

const selectedCategory = ref<SourceCategoryKey>('all')
const sourceSearch = ref('')
const sourceCategories: Array<{ id: SourceCategoryKey; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'primary_training', label: 'Primary Training (P01–P09)' },
  { id: 'satellite_validation', label: 'Satellite & Validation' },
  { id: 'physics_agents', label: 'Physics Agents' },
  { id: 'ground_observations', label: 'Ground Observations' },
  { id: 'scientific_knowledge', label: 'Scientific Knowledge' },
  { id: 'postponed', label: 'Postponed' },
]

function sourceCategoryOf(src: ObservatoryDataSource): string {
  const raw = src.extra_params?.category
  if (typeof raw === 'string' && raw.trim()) return raw.trim()
  if (
    src.requires_spatial_aggregation ||
    src.provider === 'local_aws' ||
    src.provider === 'field_observation'
  ) {
    return 'ground_observations'
  }
  return 'primary_training'
}

const categoryCounts = computed<Record<string, number>>(() => {
  const counts: Record<string, number> = {
    all: sources.value.length,
    primary_training: 0,
    satellite_validation: 0,
    physics_agents: 0,
    ground_observations: 0,
    scientific_knowledge: 0,
    postponed: 0,
  }
  for (const src of sources.value) {
    const cat = sourceCategoryOf(src)
    counts[cat] = (counts[cat] ?? 0) + 1
  }
  return counts
})

const filteredSources = computed(() => {
  const q = sourceSearch.value.trim().toLowerCase()
  return sources.value.filter((src) => {
    if (selectedCategory.value !== 'all' && sourceCategoryOf(src) !== selectedCategory.value) {
      return false
    }
    if (!q) return true
    const haystack = [
      src.source_id,
      src.name,
      src.asset_id,
      src.provider,
      String(src.extra_params?.catalog_id ?? ''),
      String(src.extra_params?.purpose ?? ''),
      ...src.variables,
    ]
      .join(' ')
      .toLowerCase()
    return haystack.includes(q)
  })
})

const today = new Date()
const dateFrom = ref(today.getFullYear() + '-01-01')
const dateTo = ref(new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10))
const selection = ref(new Set<string>())
const queuing = ref(false)
const batchMessage = ref('')
const batchErrors = ref<string[]>([])
const canDownload = (s: ObservatoryDataSource) => s.enabled && !s.archived && !!s.download_kind
const selectable = computed(() => filteredSources.value.filter(canDownload))
const visibleCount = computed(() => selectable.value.filter(s => selection.value.has(s.source_id)).length)
const allVisible = computed(() => visibleCount.value > 0 && visibleCount.value === selectable.value.length)

function toggleVisible() {
  const remove = allVisible.value
  for (const { source_id } of selectable.value) {
    if (remove) selection.value.delete(source_id)
    else selection.value.add(source_id)
  }
}

async function downloadSelected() {
  if (queuing.value || !selection.value.size || isUpdatingAoi.value || !activeAoi.value ||
    !dateFrom.value || !dateTo.value || dateFrom.value > dateTo.value) return
  queuing.value = true
  batchMessage.value = ''
  batchErrors.value = []
  const ids = [...selection.value]
  try {
    const { queued, errors } = await api.downloadObservatorySources({
      source_ids: ids,
      date_start: dateFrom.value,
      date_end: dateTo.value,
      aoi_id: selectedAoiId.value,
    })
    for (const job of queued) selection.value.delete(job.source_id)
    batchMessage.value = `Queued ${queued.length} of ${ids.length} downloads.`
    batchErrors.value = Object.entries(errors).map(([id, reason]) => {
      const source = sources.value.find(s => s.source_id === id)
      return (source?.name || id) + ' — ' + reason
    })
    await Promise.allSettled([fetchSources(), jobStore.fetchJobs()])
  } catch (err) {
    batchErrors.value = [err instanceof Error ? err.message : 'Check Downloads before retrying.']
  } finally {
    queuing.value = false
  }
}

const accuracyFilters = ref({
  subregion: '',
  target_variable: '',
  lead_months: '',
})

const inputs = ref({ configured: false, demo: false })
const editingSchedule = ref<string | null>(null)
const busy = computed(() => isRetraining.value || retrainRuns.value.some(run => !run.finished_at))
const validScope = computed(() => scheduleForm.value.target_variables.length && scheduleForm.value.lead_months.length)
const scheduleForm = ref({
  target_variables: ['snow_cover_anomaly'],
  lead_months: [1],
  name: 'Monthly Ladakh Seasonal Refresh',
  interval_type: 'monthly_day' as 'interval_days' | 'monthly_day' | 'cron',
  interval_value: '6',
  sync_sources_before_retrain: false,
  auto_promote_on_improvement: true,
  max_rmse_regression_pct: 0.0,
})

const sourceDialogRef = ref<HTMLDialogElement | null>(null)
const deleteDialogRef = ref<HTMLDialogElement | null>(null)

const editingSourceId = ref<string | null>(null)
const deleteTargetSource = ref<ObservatoryDataSource | null>(null)

const sourceForm = ref({
  source_id: '',
  name: '',
  provider: 'google_earth_engine' as ObservatoryProvider,
  asset_id: '',
  variablesCsv: '',
  bandRows: [{ key: '', value: '' }] as Array<{ key: string; value: string }>,
  spatial_resolution: '500 m',
  temporal_cadence: 'monthly',
  archive_start_date: '2000-02-24',
  archive_end_date: '',
  latency_days: 3,
  enabled: true,
  monthlyFeed: false,
  requires_spatial_aggregation: false,
})

interface GeePreset {
  label: string
  source_id: string
  name: string
  asset_id: string
  variables: string[]
  band_mapping: Record<string, string>
  spatial_resolution: string
  temporal_cadence: string
  archive_start_date: string
  latency_days: number
}

const geePresets: GeePreset[] = [
  {
    label: 'ERA5-Land Monthly',
    source_id: 'gee_era5_land_custom',
    name: 'ERA5-Land Monthly Aggregated (GEE)',
    asset_id: 'ECMWF/ERA5_LAND/MONTHLY_AGGR',
    variables: ['air_temp_c', 'precip_mm', 'solar_rad_wm2', 'wind_ms', 'rh_pct', 'soil_moisture'],
    band_mapping: { air_temp_c: 'temperature_2m', precip_mm: 'total_precipitation_sum' },
    spatial_resolution: '0.1 deg (~9 km)',
    temporal_cadence: 'monthly',
    archive_start_date: '1950-02-01',
    latency_days: 60,
  },
  {
    label: 'MODIS Snow V6.1',
    source_id: 'gee_modis_snow_custom',
    name: 'MODIS Terra Snow Cover Daily V6.1 (GEE)',
    asset_id: 'MODIS/061/MOD10A1',
    variables: ['snow_cover_pct', 'ndsi', 'cloud_fraction'],
    band_mapping: { snow_cover_pct: 'NDSI_Snow_Cover', ndsi: 'NDSI' },
    spatial_resolution: '500 m',
    temporal_cadence: 'daily',
    archive_start_date: '2000-02-24',
    latency_days: 3,
  },
  {
    label: 'MODIS LST V6.1',
    source_id: 'gee_modis_lst_custom',
    name: 'MODIS Terra LST V6.1 (GEE)',
    asset_id: 'MODIS/061/MOD11A1',
    variables: ['lst_c'],
    band_mapping: { lst_c: 'LST_Day_1km' },
    spatial_resolution: '1 km',
    temporal_cadence: 'daily',
    archive_start_date: '2000-02-24',
    latency_days: 3,
  },
  {
    label: 'Sentinel-1 GRD',
    source_id: 'gee_sentinel1_custom',
    name: 'Sentinel-1 SAR GRD (GEE)',
    asset_id: 'COPERNICUS/S1_GRD',
    variables: ['sar_wet_snow'],
    band_mapping: { sar_wet_snow: 'VV,VH' },
    spatial_resolution: '10 m',
    temporal_cadence: '6-12 days',
    archive_start_date: '2014-10-03',
    latency_days: 2,
  },
  {
    label: 'Sentinel-2 SR',
    source_id: 'gee_sentinel2_custom',
    name: 'Sentinel-2 SR Harmonized (GEE)',
    asset_id: 'COPERNICUS/S2_SR_HARMONIZED',
    variables: ['ndsi', 'cloud_fraction'],
    band_mapping: { ndsi: 'B3,B11', cloud_fraction: 'SCL' },
    spatial_resolution: '10-20 m',
    temporal_cadence: '5 days',
    archive_start_date: '2017-03-28',
    latency_days: 2,
  },
  {
    label: 'Copernicus DEM GLO-30',
    source_id: 'gee_dem_glo30_custom',
    name: 'Copernicus DEM GLO-30 2024_1 (GEE)',
    asset_id: 'COPERNICUS/DEM/GLO30_2024_1',
    variables: ['elevation_m', 'slope_deg', 'aspect_deg'],
    band_mapping: { elevation_m: 'DEM' },
    spatial_resolution: '30 m',
    temporal_cadence: 'static',
    archive_start_date: '2024-01-01',
    latency_days: 0,
  },
]

const activeDownloadCount = computed(() =>
  sources.value.reduce((acc, s) => acc + (s.active_download_jobs?.length || 0), 0)
)

const tabs = [
  { id: 'neurons', label: 'Overview', icon: BrainCircuit },
  { id: 'sources', label: 'Data', icon: Database },
  { id: 'field', label: 'Field Observations', icon: Thermometer },
  { id: 'retrain', label: 'Training', icon: CalendarClock },
  { id: 'accuracy', label: 'Accuracy', icon: Target },
  { id: 'queries', label: 'Questions', icon: MessageSquareText },
] as const

// Field Observations state & helpers (Phase 2.7)
const fieldDatasets = ref<FieldDatasetRecord[]>([])
const fieldPreview = ref<FieldParseReport | null>(null)
const fieldSelectedFile = ref<File | null>(null)
const fieldFileInputRef = ref<HTMLInputElement | null>(null)
const isParsingField = ref(false)
const isIngestingField = ref(false)
const fieldColumnOverrides = ref<Record<string, string>>({})
const fieldUnitOverrides = ref<Record<string, string>>({})

const fieldSummaryDialogRef = ref<HTMLDialogElement | null>(null)
const deleteFieldDialogRef = ref<HTMLDialogElement | null>(null)
const activeFieldDataset = ref<FieldDatasetRecord | null>(null)
const deleteTargetFieldDataset = ref<FieldDatasetRecord | null>(null)
const isUpdatingPurpose = ref(false)
const isComparingField = ref(false)
const fieldCompareResult = ref<FieldCubeComparisonResult | null>(null)
const fieldCompareError = ref<string | null>(null)

const purposeChangeForm = ref<{ purpose: FieldDatasetPurpose; reason: string }>({
  purpose: 'validation',
  reason: '',
})

const fieldForm = ref<{
  inputMode: 'paste' | 'upload'
  name: string
  instrumentType: FieldInstrumentType
  purpose: FieldDatasetPurpose
  defaultTimezone: string
  timezoneConfirmed: boolean
  subregionHint: string
  content: string
  quarantineInvalid: boolean
}>({
  inputMode: 'paste',
  name: '',
  instrumentType: 'aws',
  purpose: 'validation',
  defaultTimezone: 'Asia/Kolkata',
  timezoneConfirmed: false,
  subregionHint: '',
  content: '',
  quarantineInvalid: false,
})

const fieldInstrumentOptions: Array<{ id: FieldInstrumentType; label: string }> = [
  { id: 'aws', label: 'AWS (Temp, RH, Pressure, Wind, Precip)' },
  { id: 'snow_survey', label: 'Snow Survey (Depth, Presence, Cover %)' },
  { id: 'water_sensor', label: 'Water Sensor (Discharge, Level, Temp)' },
  { id: 'air_quality', label: 'Air Quality (PM2.5)' },
  { id: 'ceilometer', label: 'Ceilometer (Cloud Base Height)' },
  { id: 'radiation_sensor', label: 'Radiation Sensor (Shortwave W/m²)' },
  { id: 'ground_thermal', label: 'Ground Thermal (LST, Soil Temp)' },
  { id: 'gps', label: 'GPS (Latitude, Longitude, Elevation)' },
]

const fieldPurposeOptions: Array<{ id: FieldDatasetPurpose; label: string; hint: string }> = [
  {
    id: 'validation',
    label: 'Validation — Independent Holdout',
    hint: 'Recommended default; isolated from training & calibration.',
  },
  {
    id: 'calibration',
    label: 'Calibration',
    hint: 'Post-processing / bias-correction strictly <= cutoff.',
  },
  {
    id: 'training',
    label: 'Training',
    hint: 'Model fitting strictly <= issuance cutoff.',
  },
  {
    id: 'analysis_only',
    label: 'Analysis Only',
    hint: 'Exploratory diagnostics; excluded from model pipelines.',
  },
]

const allCanonicalFieldParams: string[] = [
  'air_temp_c',
  'rh_pct',
  'pressure_hpa',
  'wind_ms',
  'precip_mm',
  'snow_depth_cm',
  'snow_presence',
  'snow_cover_pct',
  'stream_discharge_m3s',
  'water_level_m',
  'water_temp_c',
  'pm25_ugm3',
  'cloud_base_height_m',
  'solar_rad_wm2',
  'lst_c',
  'soil_temp_c',
  'latitude',
  'longitude',
  'elevation_m',
]

const hasFieldInput = computed(() =>
  fieldForm.value.inputMode === 'upload'
    ? Boolean(fieldSelectedFile.value)
    : fieldForm.value.content.trim().length > 0
)

const canCommitFieldIngest = computed(() => {
  if (!fieldPreview.value || !fieldForm.value.name.trim()) return false
  if (fieldPreview.value.blocking_errors.length > 0) return false
  if (fieldPreview.value.timezone_assumed_requires_confirmation && !fieldForm.value.timezoneConfirmed) {
    return false
  }
  if (fieldPreview.value.invalid_count > 0 && !fieldForm.value.quarantineInvalid) return false
  return fieldPreview.value.total_rows > 0
})

function instrumentLabel(inst: string): string {
  const map: Record<string, string> = {
    aws: 'AWS',
    snow_survey: 'Snow Survey',
    water_sensor: 'Water Sensor',
    air_quality: 'Air Quality',
    ceilometer: 'Ceilometer',
    radiation_sensor: 'Radiation',
    ground_thermal: 'Ground Thermal',
    gps: 'GPS',
  }
  return map[inst] || inst
}

function purposePillLabel(purpose: FieldDatasetPurpose): string {
  const map: Record<FieldDatasetPurpose, string> = {
    validation: 'VALIDATION HOLDOUT',
    calibration: 'CALIBRATION',
    training: 'TRAINING',
    analysis_only: 'ANALYSIS ONLY',
  }
  return map[purpose] || purpose
}

function purposeBadgeClass(purpose: FieldDatasetPurpose): string {
  switch (purpose) {
    case 'validation':
      return 'gh-selected-bg gh-accent gh-focus-border'
    case 'calibration':
      return 'gh-warning-soft-bg gh-warning gh-warning-border'
    case 'training':
      return 'gh-selected-bg gh-success gh-border'
    default:
      return 'gh-surface-secondary gh-text-secondary gh-border'
  }
}

function fieldQcBadgeClass(status: 'valid' | 'warning' | 'invalid'): string {
  if (status === 'valid') return 'gh-selected-bg gh-success gh-border'
  if (status === 'warning') return 'gh-warning-soft-bg gh-warning gh-warning-border'
  return 'gh-error-soft-bg gh-error gh-error-border'
}

function loadSampleFieldObservation() {
  fieldForm.value.inputMode = 'paste'
  fieldForm.value.instrumentType = 'aws'
  fieldForm.value.defaultTimezone = 'Asia/Kolkata'
  fieldForm.value.timezoneConfirmed = false
  if (!fieldForm.value.name.trim()) {
    fieldForm.value.name = 'Leh AWS Sample 2025-01-15'
  }
  fieldForm.value.content =
    '2025-01-15 09:00, station=Leh, air temperature=-6 C, wind speed=18 km/h, RH=70%'
  fieldColumnOverrides.value = {}
  fieldUnitOverrides.value = {}
  fieldPreview.value = null
}

function onFieldFileSelected(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  fieldSelectedFile.value = file
  fieldPreview.value = null
  fieldColumnOverrides.value = {}
  fieldUnitOverrides.value = {}
  if (file && !fieldForm.value.name.trim()) {
    fieldForm.value.name = file.name.replace(/\.(csv|txt|tsv)$/i, '')
  }
}

function cleanedOverrides(map: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries(map)) {
    if (v && v.trim()) out[k] = v.trim()
  }
  return out
}

async function fetchFieldDatasets() {
  fieldDatasets.value = await api.listObservatoryFieldDatasets()
}

async function previewFieldData() {
  if (!hasFieldInput.value) {
    notify('Provide a CSV/TXT file or paste observation text to validate.', 'error')
    return
  }
  isParsingField.value = true
  try {
    const report = await api.parseObservatoryFieldData({
      file: fieldForm.value.inputMode === 'upload' ? fieldSelectedFile.value : null,
      content: fieldForm.value.inputMode === 'paste' ? fieldForm.value.content : undefined,
      input_format: fieldForm.value.inputMode === 'paste' ? 'auto' : 'auto',
      instrument_type: fieldForm.value.instrumentType,
      default_timezone: fieldForm.value.defaultTimezone,
      timezone_confirmed: fieldForm.value.timezoneConfirmed,
      subregion_hint: fieldForm.value.subregionHint || null,
      column_overrides: cleanedOverrides(fieldColumnOverrides.value),
      unit_overrides: cleanedOverrides(fieldUnitOverrides.value),
    })
    fieldPreview.value = report
    if (report.timezone_assumed_requires_confirmation) {
      notify(
        `Parsed ${report.total_rows} observation(s). Confirm timezone (${report.default_timezone}) before committing.`
      )
    } else {
      notify(
        `Validated ${report.total_rows} observation(s) (${report.valid_count} valid, ${report.invalid_count} invalid, ${report.duplicate_count} duplicate).`
      )
    }
  } catch (err: any) {
    notify(err.message || 'Field observation preview failed', 'error')
  } finally {
    isParsingField.value = false
  }
}

async function confirmTimezoneAndRevalidate() {
  fieldForm.value.timezoneConfirmed = true
  await previewFieldData()
}

async function ingestFieldData() {
  if (!fieldForm.value.name.trim()) {
    notify('Enter a dataset name before ingesting.', 'error')
    return
  }
  isIngestingField.value = true
  try {
    const created = await api.ingestObservatoryFieldData({
      name: fieldForm.value.name.trim(),
      purpose: fieldForm.value.purpose,
      file: fieldForm.value.inputMode === 'upload' ? fieldSelectedFile.value : null,
      content: fieldForm.value.inputMode === 'paste' ? fieldForm.value.content : undefined,
      input_format: 'auto',
      instrument_type: fieldForm.value.instrumentType,
      default_timezone: fieldForm.value.defaultTimezone,
      timezone_confirmed: fieldForm.value.timezoneConfirmed,
      subregion_hint: fieldForm.value.subregionHint || null,
      column_overrides: cleanedOverrides(fieldColumnOverrides.value),
      unit_overrides: cleanedOverrides(fieldUnitOverrides.value),
      quarantine_invalid: fieldForm.value.quarantineInvalid,
      skip_duplicates: true,
    })
    notify(
      `Ingested "${created.name}" (${created.valid_row_count} valid obs, purpose=${created.purpose}) and registered it in Data Sources.`
    )
    fieldPreview.value = null
    fieldForm.value.name = ''
    fieldForm.value.content = ''
    fieldForm.value.quarantineInvalid = false
    fieldSelectedFile.value = null
    fieldColumnOverrides.value = {}
    fieldUnitOverrides.value = {}
    if (fieldFileInputRef.value) fieldFileInputRef.value.value = ''
    await Promise.all([fetchFieldDatasets(), fetchSources()])
  } catch (err: any) {
    notify(err.message || 'Failed to ingest field dataset', 'error')
  } finally {
    isIngestingField.value = false
  }
}

function openFieldSummaryModal(ds: FieldDatasetRecord) {
  activeFieldDataset.value = ds
  purposeChangeForm.value = { purpose: ds.purpose, reason: '' }
  fieldCompareResult.value = null
  fieldCompareError.value = null
  fieldSummaryDialogRef.value?.showModal()
}

async function submitFieldPurposeChange() {
  if (!activeFieldDataset.value) return
  isUpdatingPurpose.value = true
  try {
    const res = await api.updateObservatoryFieldDatasetPurpose(
      activeFieldDataset.value.dataset_id,
      {
        purpose: purposeChangeForm.value.purpose,
        reason: purposeChangeForm.value.reason.trim(),
      }
    )
    activeFieldDataset.value = res.dataset
    purposeChangeForm.value.reason = ''
    notify(`Updated "${res.dataset.name}" purpose to ${res.dataset.purpose} (audit ${res.audit.audit_id}).`)
    await Promise.all([fetchFieldDatasets(), fetchSources()])
  } catch (err: any) {
    notify(err.message || 'Failed to update dataset purpose', 'error')
  } finally {
    isUpdatingPurpose.value = false
  }
}

async function runFieldCubeComparison() {
  if (!activeFieldDataset.value) return
  isComparingField.value = true
  fieldCompareError.value = null
  try {
    fieldCompareResult.value = await api.compareObservatoryFieldDataset(
      activeFieldDataset.value.dataset_id
    )
  } catch (err: any) {
    fieldCompareError.value = err.message || 'Cube comparison failed'
    fieldCompareResult.value = null
  } finally {
    isComparingField.value = false
  }
}

function openDeleteFieldConfirm(ds: FieldDatasetRecord) {
  deleteTargetFieldDataset.value = ds
  deleteFieldDialogRef.value?.showModal()
}

async function confirmDeleteFieldDataset() {
  if (!deleteTargetFieldDataset.value) return
  try {
    const res = await api.deleteObservatoryFieldDataset(deleteTargetFieldDataset.value.dataset_id)
    notify(`Field dataset "${deleteTargetFieldDataset.value.name}" ${res.action}.`)
    deleteFieldDialogRef.value?.close()
    deleteTargetFieldDataset.value = null
    await Promise.all([fetchFieldDatasets(), fetchSources()])
  } catch (err: any) {
    notify(err.message || 'Failed to remove field dataset', 'error')
  }
}

function notify(msg: string, type: 'info' | 'error' = 'info') {
  bannerMessage.value = msg
  bannerType.value = type
}

function resetDialogReturnValue(dialogEl: HTMLDialogElement | null) {
  if (dialogEl) dialogEl.returnValue = ''
}

function providerLabel(provider: string): string {
  const map: Record<string, string> = {
    google_earth_engine: 'Google Earth Engine',
    copernicus_cds: 'Copernicus CDS',
    nasa_earthdata: 'NASA Earthdata',
    stac_api: 'STAC API',
    noaa_cpc: 'NOAA CPC',
    local_aws: 'Local AWS',
    local_zarr: 'Local Zarr',
    field_observation: 'Field Observation',
    custom: 'Custom',
  }
  return map[provider] || provider
}

function categoryLabel(category: string): string {
  const map: Record<string, string> = {
    primary_training: '1. Primary Training',
    satellite_validation: '2. Satellite & Validation',
    physics_agents: '3. Physics Agents',
    ground_observations: '4. Ground Observations',
    scientific_knowledge: '5. Scientific Knowledge',
    postponed: 'Postponed',
  }
  return map[category] || category
}

function categoryBadgeClass(category: string): string {
  switch (category) {
    case 'primary_training':
      return 'gh-selected-bg gh-accent gh-border'
    case 'satellite_validation':
      return 'gh-surface-secondary gh-turquoise gh-border'
    case 'physics_agents':
      return 'gh-surface-secondary gh-text-primary gh-border'
    case 'ground_observations':
      return 'gh-warning-soft-bg gh-warning gh-warning-border'
    case 'scientific_knowledge':
      return 'gh-surface-secondary gh-text-secondary gh-border'
    case 'postponed':
      return 'gh-surface-secondary gh-text-muted gh-border'
    default:
      return 'gh-surface-secondary gh-text-secondary gh-border'
  }
}

function formatBbox(bbox: number[]): string {
  if (!bbox || bbox.length !== 4) return '--'
  return `[${bbox.map((v) => Number(v).toFixed(2)).join(', ')}]`
}

function freshnessBadgeClass(status: string): string {
  switch (status) {
    case 'fresh':
      return 'gh-selected-bg gh-success border gh-border'
    case 'downloading':
      return 'gh-selected-bg gh-turquoise border gh-focus-border'
    case 'stale':
      return 'gh-warning-soft-bg gh-warning border gh-warning-border'
    default:
      return 'gh-surface-secondary gh-text-muted border gh-border'
  }
}

function runBadgeClass(status: string): string {
  switch (status) {
    case 'promoted':
      return 'gh-selected-bg gh-success border gh-border'
    case 'rejected':
    case 'failed':
      return 'gh-error-soft-bg gh-error border gh-error-border'
    case 'downloading_data':
    case 'training':
    case 'evaluating':
      return 'gh-selected-bg gh-turquoise border gh-focus-border'
    default:
      return 'gh-surface-secondary gh-text-secondary border gh-border'
  }
}

function formatDateTime(iso?: string | null): string {
  if (!iso) return '--'
  const dt = new Date(iso)
  return isNaN(dt.getTime()) ? iso : dt.toLocaleString()
}

async function fetchAois() {
  aoiState.value = await api.getObservatoryAOIs()
}

async function onSelectAoi(aoiId: string) {
  if (!aoiId || aoiId === selectedAoiId.value) return
  isUpdatingAoi.value = true
  try {
    aoiState.value = await api.selectObservatoryAOI(aoiId)
    notify(`Active Observatory AOI set to "${aoiState.value.active_aoi.name}".`)
  } catch (err: any) {
    notify(err.message || 'Failed to switch Observatory AOI', 'error')
  } finally {
    isUpdatingAoi.value = false
  }
}

async function resetDefaultAoi() {
  await onSelectAoi('default_ladakh')
}

async function handleAoiUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  isUpdatingAoi.value = true
  try {
    aoiState.value = await api.uploadObservatoryAOI(file)
    notify(`Uploaded and selected AOI "${aoiState.value.active_aoi.name}" (${aoiState.value.active_aoi.area_km2.toLocaleString()} km²).`)
  } catch (err: any) {
    notify(err.message || 'Failed to upload AOI file', 'error')
  } finally {
    isUpdatingAoi.value = false
    if (aoiFileInputRef.value) aoiFileInputRef.value.value = ''
  }
}

async function toggleSourceEnabled(src: ObservatoryDataSource) {
  try {
    await api.updateObservatorySource(src.source_id, { enabled: !src.enabled })
    notify(`${src.enabled ? 'Disabled' : 'Enabled'} data source "${src.name}".`)
    await fetchSources()
  } catch (err: any) {
    notify(err.message || 'Failed to toggle data source', 'error')
  }
}

async function fetchSources() {
  sources.value = await api.listObservatorySources(true)
  const eligible = new Set(sources.value.filter(canDownload).map(s => s.source_id))
  for (const id of selection.value) if (!eligible.has(id)) selection.value.delete(id)
}

async function fetchSchedulesAndRuns() {
  const [schedList, runList, availability] = await Promise.all([
    api.listObservatorySchedules(),
    api.listObservatoryRetrainRuns(),
    api.observatoryInputs(),
  ]).catch(error => {
    inputsFailed.value = true
    throw error
  })
  inputsFailed.value = false
  inputsLoaded.value = true
  inputs.value = availability
  schedules.value = schedList
  retrainRuns.value = runList
}

async function fetchAccuracy() {
  accuracy.value = await api.getObservatoryAccuracy({
    subregion: accuracyFilters.value.subregion || undefined,
    target_variable: accuracyFilters.value.target_variable || undefined,
    lead_months: accuracyFilters.value.lead_months ? Number(accuracyFilters.value.lead_months) : undefined,
  })
}

async function fetchQueries() {
  queries.value = await api.listObservatoryQueries(querySearch.value)
}

async function refreshAll() {
  graphRefresh.value++
  isRefreshing.value = true
  try {
    await Promise.all([
      fetchAois(),
      fetchSources(),
      fetchFieldDatasets(),
      fetchSchedulesAndRuns(),
      fetchAccuracy(),
      fetchQueries(),
    ])
  } catch (err: any) {
    notify(err.message || 'Failed to load Observatory data', 'error')
  } finally {
    isRefreshing.value = false
  }
}

function applyGeePreset(preset: GeePreset) {
  if (!editingSourceId.value) {
    sourceForm.value.source_id = preset.source_id
  }
  sourceForm.value.monthlyFeed = false
  sourceForm.value.provider = 'google_earth_engine'
  sourceForm.value.name = preset.name
  sourceForm.value.asset_id = preset.asset_id
  sourceForm.value.variablesCsv = preset.variables.join(', ')
  sourceForm.value.bandRows = Object.entries(preset.band_mapping).map(([key, value]) => ({ key, value }))
  sourceForm.value.spatial_resolution = preset.spatial_resolution
  sourceForm.value.temporal_cadence = preset.temporal_cadence
  sourceForm.value.archive_start_date = preset.archive_start_date
  sourceForm.value.latency_days = preset.latency_days
}

function openCreateSourceModal() {
  editingSourceId.value = null
  sourceForm.value = {
    source_id: '',
    name: '',
    provider: 'google_earth_engine',
    asset_id: '',
    variablesCsv: 'snow_cover_pct',
    bandRows: [{ key: 'snow_cover_pct', value: '' }],
    spatial_resolution: '500 m',
    temporal_cadence: 'monthly',
    archive_start_date: '2000-02-24',
    archive_end_date: '',
    latency_days: 3,
    enabled: true,
    monthlyFeed: false,
    requires_spatial_aggregation: false,
  }
  sourceDialogRef.value?.showModal()
}

function openEditSourceModal(src: ObservatoryDataSource) {
  editingSourceId.value = src.source_id
  const rows = Object.entries(src.band_mapping || {}).map(([key, value]) => ({ key, value }))
  sourceForm.value = {
    source_id: src.source_id,
    name: src.name,
    provider: src.provider,
    asset_id: src.asset_id,
    variablesCsv: src.variables.join(', '),
    bandRows: rows.length > 0 ? rows : [{ key: '', value: '' }],
    spatial_resolution: src.spatial_resolution,
    temporal_cadence: src.temporal_cadence,
    archive_start_date: src.archive_start_date,
    archive_end_date: src.archive_end_date || '',
    latency_days: src.latency_days,
    enabled: src.enabled,
    monthlyFeed: !!src.extra_params?.monthly_feed,
    requires_spatial_aggregation: src.requires_spatial_aggregation,
  }
  sourceDialogRef.value?.showModal()
}

function closeSourceModal() {
  sourceDialogRef.value?.close()
}

async function submitSourceForm() {
  const variables = sourceForm.value.variablesCsv
    .split(',')
    .map((v) => v.trim())
    .filter(Boolean)
  const band_mapping: Record<string, string> = {}
  for (const row of sourceForm.value.bandRows) {
    if (row.key.trim() && row.value.trim()) {
      band_mapping[row.key.trim()] = row.value.trim()
    }
  }
  try {
    if (editingSourceId.value) {
      await api.updateObservatorySource(editingSourceId.value, {
        name: sourceForm.value.name,
        provider: sourceForm.value.provider,
        asset_id: sourceForm.value.asset_id,
        variables,
        band_mapping,
        spatial_resolution: sourceForm.value.spatial_resolution,
        temporal_cadence: sourceForm.value.temporal_cadence,
        archive_start_date: sourceForm.value.archive_start_date,
        archive_end_date: sourceForm.value.archive_end_date || null,
        clear_archive_end_date: !sourceForm.value.archive_end_date,
        latency_days: sourceForm.value.latency_days,
        enabled: sourceForm.value.enabled,
        extra_params: { ...sources.value.find(s => s.source_id === editingSourceId.value)?.extra_params, monthly_feed: sourceForm.value.monthlyFeed },
        requires_spatial_aggregation: sourceForm.value.requires_spatial_aggregation,
      })
      notify(`Updated data source "${editingSourceId.value}".`)
    } else {
      await api.createObservatorySource({
        source_id: sourceForm.value.source_id.trim(),
        name: sourceForm.value.name.trim(),
        provider: sourceForm.value.provider,
        asset_id: sourceForm.value.asset_id.trim(),
        variables,
        band_mapping,
        spatial_resolution: sourceForm.value.spatial_resolution.trim(),
        temporal_cadence: sourceForm.value.temporal_cadence.trim(),
        archive_start_date: sourceForm.value.archive_start_date,
        archive_end_date: sourceForm.value.archive_end_date || null,
        latency_days: sourceForm.value.latency_days,
        enabled: sourceForm.value.enabled,
        extra_params: { ...sources.value.find(s => s.source_id === editingSourceId.value)?.extra_params, monthly_feed: sourceForm.value.monthlyFeed },
        requires_spatial_aggregation: sourceForm.value.requires_spatial_aggregation,
      })
      notify(`Registered data source "${sourceForm.value.source_id}".`)
    }
    closeSourceModal()
    await fetchSources()
  } catch (err: any) {
    notify(err.message || 'Failed to save data source', 'error')
  }
}

function openDeleteConfirm(src: ObservatoryDataSource) {
  deleteTargetSource.value = src
  deleteDialogRef.value?.showModal()
}

async function confirmDeleteSource() {
  if (!deleteTargetSource.value) return
  try {
    const res = await api.deleteObservatorySource(deleteTargetSource.value.source_id)
    notify(`Source "${res.source_id}" ${res.action}.`)
    deleteDialogRef.value?.close()
    deleteTargetSource.value = null
    await fetchSources()
  } catch (err: any) {
    notify(err.message || 'Failed to remove data source', 'error')
  }
}

function editSchedule(s: ObservatoryRetrainSchedule) {
  if (scheduleEditor.value) scheduleEditor.value.open = true
  editingSchedule.value = s.schedule_id
  const { name, interval_type, interval_value, sync_sources_before_retrain, auto_promote_on_improvement, max_rmse_regression_pct } = s
  scheduleForm.value = { name, interval_type, interval_value, sync_sources_before_retrain, auto_promote_on_improvement, max_rmse_regression_pct, target_variables: [...s.target_variables], lead_months: [...s.lead_months] }
}

async function submitSchedule() {
  try {
    if (!validScope.value) return
    if (editingSchedule.value) await api.updateObservatorySchedule(editingSchedule.value, { ...scheduleForm.value })
    else await api.createObservatorySchedule({ ...scheduleForm.value })
    editingSchedule.value = null
    if (scheduleEditor.value) scheduleEditor.value.open = false
    notify(`Saved retraining schedule "${scheduleForm.value.name}".`)
    await fetchSchedulesAndRuns()
  } catch (err: any) {
    notify(err.message || 'Failed to create retraining schedule', 'error')
  }
}

async function toggleSchedule(sched: ObservatoryRetrainSchedule) {
  try {
    await api.updateObservatorySchedule(sched.schedule_id, { enabled: !sched.enabled })
    await fetchSchedulesAndRuns()
  } catch (err: any) {
    notify(err.message || 'Failed to toggle schedule', 'error')
  }
}

async function removeSchedule(scheduleId: string) {
  try {
    await api.deleteObservatorySchedule(scheduleId)
    await fetchSchedulesAndRuns()
  } catch (err: any) {
    notify(err.message || 'Failed to delete schedule', 'error')
  }
}

async function triggerManualRetrain(demo: boolean) {
  isRetraining.value = true
  try {
    const form = scheduleForm.value
    const runs = await api.triggerObservatoryRetrain({
      demo, sync_sources: !demo && form.sync_sources_before_retrain,
      targets: form.target_variables, leads: form.lead_months,
      auto_promote: !demo && form.auto_promote_on_improvement,
      max_rmse_regression_pct: form.max_rmse_regression_pct,
    })
    await fetchSchedulesAndRuns()
    if (runs.length > 0) {
      notify(runs[0].error_message || runs[0].promotion_decision || runs[0].status, runs[0].error_message ? 'error' : 'info')
    }
  } catch (err: any) {
    notify(err.message || 'Manual retrain failed', 'error')
  } finally {
    isRetraining.value = false
  }
}

async function triggerScheduleRun(scheduleId: string) {
  isRetraining.value = true
  try {
    const runs = await api.triggerObservatoryRetrain({ schedule_id: scheduleId })
    await Promise.all([fetchSchedulesAndRuns(), fetchSources(), jobStore.fetchJobs()])
    if (runs.length > 0) {
      notify(runs[0].error_message || runs[0].promotion_decision || runs[0].status, runs[0].error_message ? 'error' : 'info')
    }
  } catch (err: any) {
    notify(err.message || 'Scheduled retrain failed', 'error')
  } finally {
    isRetraining.value = false
  }
}

async function verifyAgainstCube() {
  isVerifying.value = true
  try {
    const res = await api.verifyObservatoryAccuracy()
    await Promise.all([fetchAccuracy(), fetchQueries()])
    notify(`Verified ${res.verified} of ${res.checked} pending predictions against ${res.cube_path}.`)
  } catch (err: any) {
    notify(err.message || 'Verification against cube failed', 'error')
  } finally {
    isVerifying.value = false
  }
}

let timer: number | undefined
onMounted(() => {
  void refreshAll()
  timer = window.setInterval(() => {
    if (activeTab.value === 'retrain' || (activeTab.value === 'neurons' && busy.value)) void fetchSchedulesAndRuns().catch(() => notify('History refresh failed', 'error'))
  }, 5000)
})
onUnmounted(() => window.clearInterval(timer))
</script>

<style scoped>
.batch {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 16px;
  position: sticky;
  top: 0;
  z-index: 3;
  padding: 12px 16px;
  border-radius: 10px;
  font-size: 13px;
}
.batch .from { margin-left: auto }
.batch input[type=date] { border: 1px solid var(--border); border-radius: 6px; margin-left: 6px; padding: 5px 8px }
.batch button:disabled { opacity: .55; cursor: not-allowed }
@media (max-width: 740px) {
  .batch { position: static }
  .batch .from { margin-left: 0 }
}

.overview { max-width: 1050px; margin-inline: auto; display:grid; gap:16px; grid-template-columns:minmax(0,1fr) }
.ready {display:flex; justify-content:space-between; gap:14px; align-items:center; flex-wrap:wrap; border-radius:12px; padding:20px}
.ready h2 {font-size:18px;font-weight:600}
.ready p {font-size:13px;margin-top:4px}
.ready button {padding:9px 16px; border-radius:8px; font-size:13px; font-weight:600}
summary {cursor:pointer; font-weight:600; color:var(--accent-text)}

.obs-tab {
  position: relative;
  color: var(--text-secondary);
}

.obs-tab[aria-selected='true'] {
  color: var(--accent-text);
}

.obs-tab[aria-selected='true']::after {
  content: '';
  position: absolute;
  inset: auto 0 0;
  border-block-end: 2.5px solid var(--accent-turquoise);
}

.obs-table-wrapper {
  overflow: auto;
  max-inline-size: 100%;
}

.obs-table-wrapper thead {
  position: sticky;
  inset-block-start: 0;
  z-index: 1;
}

.obs-dialog:modal {
  overscroll-behavior: contain;
  box-shadow: var(--shadow-dialog);
}

.obs-dialog::backdrop {
  background: var(--overlay);
  overflow: hidden;
  overscroll-behavior: contain;
}

.visually-hidden {
  position: absolute;
  clip-path: inset(50%);
  overflow: hidden;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  border: 0;
  white-space: nowrap;
}

.obs-upload-control input:focus-visible + .obs-upload-label {
  outline: 2px solid var(--accent-turquoise);
  outline-offset: 2px;
}
</style>
