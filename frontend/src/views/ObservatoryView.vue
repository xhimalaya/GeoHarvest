<template>
  <div class="flex flex-col h-full w-full gh-workspace-bg gh-text-primary overflow-hidden">
    <!-- Top Observatory Header & Sub-View Tab Bar -->
    <div class="px-5 pt-4 pb-0 border-b gh-border gh-surface-primary shrink-0">
      <div class="flex flex-wrap items-center justify-between gap-3 pb-3">
        <div class="min-w-0">
          <div class="flex items-center gap-2.5">
            <BrainCircuit class="w-5 h-5 gh-accent shrink-0" />
            <h1 class="text-[18px] font-semibold tracking-tight gh-text-primary">
              GeoHarvest AI Observatory
            </h1>
            <span class="px-2 py-0.5 rounded-[6px] text-[11px] font-mono border gh-border gh-surface-secondary gh-accent">
              Third Pole &middot; Ladakh
            </span>
          </div>
          <p class="text-[12.5px] gh-text-secondary mt-0.5">
            Manage Google Earth Engine &amp; multi-modal sources, native GeoHarvest dataset downloads, retraining schedules, accuracy ledgers, and query provenance.
          </p>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <router-link
            to="/jobs"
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
          <span
            v-if="tab.badge !== undefined"
            class="px-1.5 py-0.2 rounded-full text-[11px] font-mono gh-surface-secondary gh-text-secondary border gh-border"
          >
            {{ tab.badge }}
          </span>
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
        <router-link
          v-if="lastDispatchedJobId"
          :to="{ name: 'jobs', query: { active: lastDispatchedJobId } }"
          class="underline font-semibold gh-accent shrink-0"
        >
          View in Downloads &rarr;
        </router-link>
      </div>
      <button
        type="button"
        @click="bannerMessage = null; lastDispatchedJobId = null"
        class="text-[11.5px] font-mono opacity-80 hover:opacity-100 cursor-pointer"
      >
        Dismiss
      </button>
    </div>

    <!-- Main Scrollable Tab Panel Area -->
    <div class="flex-1 overflow-y-auto p-5 space-y-5">
      <!-- ================================================================ -->
      <!-- SUB-VIEW 1: DATA SOURCES & VERSIONS                              -->
      <!-- ================================================================ -->
      <section
        v-show="activeTab === 'sources'"
        role="tabpanel"
        aria-labelledby="obs-tab-sources"
        class="space-y-4"
      >
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 class="text-[15px] font-semibold gh-text-primary">
              Multi-Modal Data Sources &amp; Native Download Versions
            </h2>
            <p class="text-[12px] gh-text-secondary">
              All dataset syncs enqueue native jobs inside GeoHarvest&rsquo;s existing Downloads engine.
            </p>
          </div>
          <button
            type="button"
            @click="openCreateSourceModal"
            class="px-3.5 py-1.5 rounded-[8px] gh-btn-primary text-[12.5px] font-semibold flex items-center gap-1.5 cursor-pointer"
          >
            <Plus class="w-4 h-4" />
            <span>Add Data Source</span>
          </button>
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
                <th scope="col" class="px-4 py-2.5 font-semibold">Source &amp; Asset ID</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Provider</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Variables</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Upstream Archive</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Local Cube Range</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Missing</th>
                <th scope="col" class="px-3 py-2.5 font-semibold">Versions &amp; Status</th>
                <th scope="col" class="px-4 py-2.5 font-semibold text-right">Actions</th>
              </tr>
            </thead>
            <tbody class="divide-y gh-divide">
              <tr
                v-for="src in sources"
                :key="src.source_id"
                :class="[!src.enabled ? 'opacity-60' : '', 'hover:gh-surface-secondary/50 transition-colors']"
              >
                <td class="px-4 py-3 align-top">
                  <div class="font-semibold gh-text-primary">{{ src.name }}</div>
                  <div class="font-mono text-[11px] gh-text-secondary mt-0.5 break-all">
                    {{ src.asset_id }}
                  </div>
                  <div class="text-[11px] gh-text-muted mt-0.5">
                    {{ src.spatial_resolution }} &middot; {{ src.temporal_cadence }}
                    <span
                      v-if="src.requires_spatial_aggregation"
                      class="ml-1 px-1.5 py-0.2 rounded-[4px] border gh-warning-border gh-warning-soft-bg gh-warning font-mono text-[10px]"
                    >
                      Spatial Agg Required
                    </span>
                  </div>
                </td>
                <td class="px-3 py-3 align-top whitespace-nowrap">
                  <span
                    :class="[
                      'inline-flex items-center gap-1 px-2 py-0.5 rounded-[5px] text-[11px] font-mono font-semibold border',
                      src.provider === 'google_earth_engine'
                        ? 'gh-selected-bg gh-focus-border gh-accent'
                        : 'gh-surface-secondary gh-border gh-text-primary'
                    ]"
                  >
                    <Globe v-if="src.provider === 'google_earth_engine'" class="w-3 h-3" />
                    <span>{{ providerLabel(src.provider) }}</span>
                  </span>
                </td>
                <td class="px-3 py-3 align-top">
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
                <td class="px-3 py-3 align-top font-mono text-[11.5px] whitespace-nowrap gh-text-secondary">
                  {{ src.archive_start_date }} &rarr; {{ src.archive_end_date || 'present' }}
                </td>
                <td class="px-3 py-3 align-top font-mono text-[11.5px] whitespace-nowrap">
                  <span v-if="src.local_start_date && src.local_end_date" class="gh-text-primary">
                    {{ src.local_start_date }} &rarr; {{ src.local_end_date }}
                  </span>
                  <span v-else class="gh-text-muted">Not synced</span>
                </td>
                <td class="px-3 py-3 align-top font-mono text-[11.5px] whitespace-nowrap">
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
                    </div>
                    <div
                      v-for="ver in src.downloaded_versions.slice(0, 2)"
                      :key="ver.job_id"
                      class="text-[10.5px] font-mono gh-success"
                    >
                      <router-link :to="{ name: 'jobs', query: { active: ver.job_id } }" class="underline">
                        {{ ver.dataset_version }} (downloaded)
                      </router-link>
                    </div>
                  </div>
                </td>
                <td class="px-4 py-3 align-top text-right whitespace-nowrap">
                  <div class="inline-flex items-center gap-1.5">
                    <button
                      type="button"
                      @click="openDownloadModal(src)"
                      class="px-2.5 py-1 rounded-[6px] gh-btn-primary text-[11.5px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                      title="Sync / download version via GeoHarvest native downloader"
                    >
                      <Download class="w-3 h-3" />
                      <span>Download / Sync</span>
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
          <!-- Create / Edit Schedule Card -->
          <div class="border gh-border rounded-[10px] gh-surface-primary p-4 space-y-3">
            <div class="flex items-center justify-between">
              <h2 class="text-[14.5px] font-semibold gh-text-primary flex items-center gap-2">
                <CalendarClock class="w-4 h-4 gh-accent" />
                <span>Add Retraining Schedule</span>
              </h2>
              <button
                type="button"
                @click="triggerManualRetrain"
                :disabled="isRetraining"
                class="px-3 py-1 rounded-[7px] gh-btn-primary text-[12px] font-semibold flex items-center gap-1 cursor-pointer"
              >
                <Play class="w-3 h-3" />
                <span>{{ isRetraining ? 'Running...' : 'Retrain Now' }}</span>
              </button>
            </div>

            <form @submit.prevent="submitSchedule" class="space-y-3 text-[12.5px]">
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

              <label class="flex items-center gap-2 cursor-pointer">
                <input v-model="scheduleForm.sync_sources_before_retrain" type="checkbox" />
                <span>Sync updated data sources via GeoHarvest before retraining</span>
              </label>

              <label class="flex items-center gap-2 cursor-pointer">
                <input v-model="scheduleForm.auto_promote_on_improvement" type="checkbox" />
                <span>Auto-promote candidate when beating champion gate</span>
              </label>

              <button
                type="submit"
                class="w-full py-2 rounded-[7px] gh-btn-primary text-[12.5px] font-semibold cursor-pointer"
              >
                Save Schedule
              </button>
            </form>
          </div>

          <!-- Active Schedules List -->
          <div class="xl:col-span-2 border gh-border rounded-[10px] gh-surface-primary p-4 space-y-3">
            <h2 class="text-[14.5px] font-semibold gh-text-primary">
              Configured Schedules ({{ schedules.length }})
            </h2>

            <div v-if="schedules.length === 0" class="py-8 text-center gh-text-muted text-[13px]">
              No recurring schedules configured yet. Add one on the left or click &ldquo;Retrain Now&rdquo;.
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
                    Next: {{ formatDateTime(sched.next_run_at) }} &middot;
                    Sync via GeoHarvest: {{ sched.sync_sources_before_retrain ? 'Yes' : 'No' }}
                  </div>
                </div>
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    @click="toggleSchedule(sched)"
                    class="px-2.5 py-1 rounded-[6px] gh-btn-secondary text-[11.5px] cursor-pointer"
                  >
                    {{ sched.enabled ? 'Pause' : 'Enable' }}
                  </button>
                  <button
                    type="button"
                    @click="triggerScheduleRun(sched.schedule_id)"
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
              Retraining Run History &amp; Champion-Challenger Gate ({{ retrainRuns.length }})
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
                <td class="px-4 py-2.5 font-mono font-semibold">{{ run.run_id }}</td>
                <td class="px-3 py-2.5 font-mono uppercase text-[11px]">{{ run.trigger }}</td>
                <td class="px-3 py-2.5 font-mono">{{ run.data_cutoff_date }}</td>
                <td class="px-3 py-2.5 font-mono text-[11px] gh-text-secondary">
                  {{ Object.keys(run.dataset_versions_used).length > 0
                    ? Object.entries(run.dataset_versions_used).map(([k, v]) => `${k}@${v}`).join(', ')
                    : 'Local cube' }}
                </td>
                <td class="px-3 py-2.5 font-mono text-[11.5px]">
                  RMSE {{ run.champion_metrics.rmse ?? '--' }} &rarr; {{ run.candidate_metrics.rmse ?? '--' }}
                  <span v-if="run.candidate_metrics.crps !== undefined" class="gh-text-muted">
                    (CRPS {{ run.champion_metrics.crps ?? '--' }} &rarr; {{ run.candidate_metrics.crps }})
                  </span>
                </td>
                <td class="px-3 py-2.5">
                  <span :class="runBadgeClass(run.status)" class="px-2 py-0.5 rounded-[5px] text-[10.5px] font-mono font-semibold uppercase">
                    {{ run.status }}
                  </span>
                </td>
                <td class="px-4 py-2.5 text-[11.5px] gh-text-secondary max-w-[280px]">
                  {{ run.promotion_decision || run.error_message || '--' }}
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
              <option value="snow_cover_anomaly">snow_cover_anomaly</option>
              <option value="lst_anomaly">lst_anomaly</option>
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
            :disabled="isVerifying"
            class="px-3.5 py-1.5 rounded-[8px] gh-btn-primary text-[12.5px] font-semibold flex items-center gap-1.5 cursor-pointer"
          >
            <CheckCircle2 class="w-4 h-4" />
            <span>{{ isVerifying ? 'Verifying...' : 'Verify Against Latest Cube' }}</span>
          </button>
        </div>

        <!-- KPI Scoreboard Cards -->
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
                <option value="stac_api">STAC API</option>
                <option value="noaa_cpc">NOAA CPC</option>
                <option value="local_aws">Local AWS</option>
                <option value="local_zarr">Local Zarr</option>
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
    <!-- NATIVE MODAL 2: DISPATCH VERSIONED DOWNLOAD VIA GEOHARVEST       -->
    <!-- ================================================================ -->
    <dialog
      ref="downloadDialogRef"
      aria-labelledby="download-dialog-title"
      class="obs-dialog rounded-[12px] border gh-border gh-surface-primary gh-text-primary p-0 w-[min(480px,94vw)]"
      @close="resetDialogReturnValue(downloadDialogRef)"
    >
      <div class="px-5 py-3.5 border-b gh-border flex items-center justify-between">
        <h1 id="download-dialog-title" class="text-[15.5px] font-semibold">
          Download / Sync via GeoHarvest Downloader
        </h1>
        <button
          type="button"
          @click="downloadDialogRef?.close()"
          class="px-2 py-1 rounded-[6px] gh-btn-ghost text-[12px] cursor-pointer"
        >
          Close
        </button>
      </div>
      <form @submit.prevent="submitDownloadSync" class="p-5 space-y-3.5 text-[12.5px]">
        <div v-if="downloadTargetSource" class="p-3 rounded-[8px] gh-surface-secondary border gh-border font-mono text-[11.5px]">
          <div class="font-semibold gh-text-primary">{{ downloadTargetSource.name }}</div>
          <div class="gh-accent mt-0.5">{{ downloadTargetSource.asset_id }}</div>
        </div>
        <div class="grid grid-cols-2 gap-3">
          <div>
            <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">Start Date</label>
            <input
              v-model="downloadForm.date_start"
              type="date"
              autofocus
              class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
            />
          </div>
          <div>
            <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">End Date</label>
            <input
              v-model="downloadForm.date_end"
              type="date"
              class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
            />
          </div>
        </div>
        <div>
          <label class="block text-[11.5px] font-medium gh-text-secondary mb-1">
            Dataset Version Tag (optional)
          </label>
          <input
            v-model="downloadForm.dataset_version"
            type="text"
            placeholder="v20251201"
            class="w-full px-2.5 py-1.5 rounded-[6px] border gh-border font-mono"
          />
        </div>
        <div class="pt-3 border-t gh-border flex justify-end gap-2">
          <button
            type="button"
            @click="downloadDialogRef?.close()"
            class="px-3.5 py-1.5 rounded-[7px] gh-btn-secondary cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="submit"
            class="px-4 py-1.5 rounded-[7px] gh-btn-primary font-semibold cursor-pointer"
          >
            Enqueue in Downloads
          </button>
        </div>
      </form>
    </dialog>

    <!-- ================================================================ -->
    <!-- NATIVE MODAL 3: DELETE / ARCHIVE CONFIRMATION                    -->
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
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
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
  Play,
  CheckCircle2,
  Search,
} from 'lucide-vue-next'
import { api } from '../services/api'
import { useJobStore } from '../stores/jobStore'
import type {
  ObservatoryDataSource,
  ObservatoryProvider,
  ObservatoryRetrainSchedule,
  ObservatoryRetrainRun,
  ObservatoryAccuracySummary,
  ObservatoryQueryAudit,
} from '../types'

type ObservatoryTab = 'sources' | 'retrain' | 'accuracy' | 'queries'

const jobStore = useJobStore()
const activeTab = ref<ObservatoryTab>('sources')
const isRefreshing = ref(false)
const isRetraining = ref(false)
const isVerifying = ref(false)

const bannerMessage = ref<string | null>(null)
const bannerType = ref<'info' | 'error'>('info')
const lastDispatchedJobId = ref<string | null>(null)

const sources = ref<ObservatoryDataSource[]>([])
const schedules = ref<ObservatoryRetrainSchedule[]>([])
const retrainRuns = ref<ObservatoryRetrainRun[]>([])
const accuracy = ref<ObservatoryAccuracySummary | null>(null)
const queries = ref<ObservatoryQueryAudit[]>([])
const querySearch = ref('')

const accuracyFilters = ref({
  subregion: '',
  target_variable: '',
  lead_months: '',
})

const scheduleForm = ref({
  name: 'Monthly Ladakh Seasonal Refresh',
  interval_type: 'monthly_day' as 'interval_days' | 'monthly_day' | 'cron',
  interval_value: '6',
  sync_sources_before_retrain: true,
  auto_promote_on_improvement: true,
  max_rmse_regression_pct: 0.0,
})

const sourceDialogRef = ref<HTMLDialogElement | null>(null)
const downloadDialogRef = ref<HTMLDialogElement | null>(null)
const deleteDialogRef = ref<HTMLDialogElement | null>(null)

const editingSourceId = ref<string | null>(null)
const deleteTargetSource = ref<ObservatoryDataSource | null>(null)
const downloadTargetSource = ref<ObservatoryDataSource | null>(null)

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
  requires_spatial_aggregation: false,
})

const downloadForm = ref({
  date_start: '2024-01-01',
  date_end: '2025-12-01',
  dataset_version: '',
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
]

const activeDownloadCount = computed(() =>
  sources.value.reduce((acc, s) => acc + (s.active_download_jobs?.length || 0), 0)
)

const tabs = computed(() => [
  { id: 'sources' as const, label: 'Data Sources & Versions', icon: Database, badge: sources.value.length },
  { id: 'retrain' as const, label: 'Retraining Schedule', icon: CalendarClock, badge: schedules.value.length },
  { id: 'accuracy' as const, label: 'Prediction Accuracy', icon: Target, badge: accuracy.value?.total_predictions ?? 0 },
  { id: 'queries' as const, label: 'Questions Asked', icon: MessageSquareText, badge: queries.value.length },
])

function notify(msg: string, type: 'info' | 'error' = 'info', jobId: string | null = null) {
  bannerMessage.value = msg
  bannerType.value = type
  lastDispatchedJobId.value = jobId
}

function resetDialogReturnValue(dialogEl: HTMLDialogElement | null) {
  if (dialogEl) dialogEl.returnValue = ''
}

function providerLabel(provider: string): string {
  const map: Record<string, string> = {
    google_earth_engine: 'Google Earth Engine',
    copernicus_cds: 'Copernicus CDS',
    stac_api: 'STAC API',
    noaa_cpc: 'NOAA CPC',
    local_aws: 'Local AWS',
    local_zarr: 'Local Zarr',
    custom: 'Custom',
  }
  return map[provider] || provider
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

async function fetchSources() {
  sources.value = await api.listObservatorySources(true)
}

async function fetchSchedulesAndRuns() {
  const [schedList, runList] = await Promise.all([
    api.listObservatorySchedules(),
    api.listObservatoryRetrainRuns(),
  ])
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
  isRefreshing.value = true
  try {
    await Promise.all([fetchSources(), fetchSchedulesAndRuns(), fetchAccuracy(), fetchQueries()])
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

function openDownloadModal(src: ObservatoryDataSource) {
  downloadTargetSource.value = src
  downloadForm.value = {
    date_start: src.local_end_date || src.archive_start_date,
    date_end: new Date().toISOString().slice(0, 10),
    dataset_version: '',
  }
  downloadDialogRef.value?.showModal()
}

async function submitDownloadSync() {
  if (!downloadTargetSource.value) return
  try {
    const summary = await api.dispatchObservatoryDownload(downloadTargetSource.value.source_id, {
      date_start: downloadForm.value.date_start || null,
      date_end: downloadForm.value.date_end || null,
      dataset_version: downloadForm.value.dataset_version.trim() || null,
    })
    downloadDialogRef.value?.close()
    await Promise.all([fetchSources(), jobStore.fetchJobs()])
    notify(
      `Enqueued native GeoHarvest download job ${summary.job_id} (${summary.dataset_version}) for ${summary.source_name}.`,
      'info',
      summary.job_id
    )
  } catch (err: any) {
    notify(err.message || 'Failed to enqueue download job', 'error')
  }
}

async function submitSchedule() {
  try {
    await api.createObservatorySchedule({ ...scheduleForm.value })
    notify(`Created retraining schedule "${scheduleForm.value.name}".`)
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

async function triggerManualRetrain() {
  isRetraining.value = true
  try {
    const runs = await api.triggerObservatoryRetrain({ sync_sources: false })
    await fetchSchedulesAndRuns()
    if (runs.length > 0) {
      notify(`Retrain run ${runs[0].run_id} finished: ${runs[0].status} (${runs[0].promotion_decision || ''})`)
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
      notify(`Scheduled run ${runs[0].run_id} finished: ${runs[0].status}`)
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

onMounted(async () => {
  await refreshAll()
})
</script>

<style scoped>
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
</style>
