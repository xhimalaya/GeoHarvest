export interface AOIValidationResponse {
  valid: boolean
  crs: string
  geometry_type: string
  area_km2: number
  bbox: [number, number, number, number]
  normalized_geometry: any
  error?: string | null
}

export interface AssetInfo {
  name: string
  title?: string
  url: string
  size_bytes?: number
  mime_type?: string
  band?: string
}

export interface SearchResultItem {
  id: string
  collection: string
  provider_id: string
  title?: string
  datetime?: string
  cloud_cover?: number
  resolution_meters?: number
  bbox: [number, number, number, number]
  geometry: any
  thumbnail_url?: string
  assets: Record<string, AssetInfo>
}

export interface SearchResponse {
  total_found: number
  items: SearchResultItem[]
  recommended_ids: string[]
  months: SearchMonth[]
}

export interface SearchMonth {
  month: string
  candidate_count: number
  coverage_percent: number | null
  truncated: boolean
}

export interface StorageEstimateResponse {
  scene_count: number
  asset_count: number
  raw_bytes: number
  processing_bytes: number
  output_bytes: number
  temporary_bytes: number
  safety_bytes: number
  required_bytes: number
  available_bytes: number
  has_sufficient_space: boolean
  formatted_raw: string
  formatted_required: string
  formatted_available: string
}

export interface DownloadProgress {
  id: string
  asset_name: string
  destination: string
  total_bytes: number
  downloaded_bytes: number
  status: 'PENDING' | 'DOWNLOADING' | 'PAUSED' | 'RETRYING' | 'VERIFYING' | 'COMPLETED' | 'FAILED' | 'CANCELLED'
  progress_percentage: number
  attempt_count: number
  speed_bytes_sec?: number
  error?: string | null
  scene_id?: string | null
  band?: string | null
  final_output_path?: string | null
}

export interface SceneBandProgress {
  download_id: string
  band: string
  label: string
  status: string
  downloaded_bytes: number
  total_bytes: number
  progress_percentage: number
  error?: string | null
}

export interface SceneProgressItem {
  scene_id: string
  collection?: string | null
  dataset_dir?: string | null
  datetime?: string | null
  year?: string | null
  month?: string | null
  mode: string
  stack_enabled: boolean
  status: string
  output_filename?: string | null
  final_output_path?: string | null
  relative_output_path?: string | null
  selected_bands: string[]
  completed_bands: number
  total_bands: number
  downloaded_bytes: number
  total_bytes: number
  progress_percentage: number
  bands: SceneBandProgress[]
  output_metadata?: Record<string, any> | null
  error?: string | null
}

export interface JobDetail {
  id: string
  name?: string | null
  type: string
  status: 'PENDING' | 'QUEUED' | 'RUNNING' | 'PAUSED' | 'RETRYING' | 'PROCESSING' | 'VERIFYING' | 'COMPLETED' | 'FAILED' | 'CANCELLED'
  progress: number
  created_at: string
  started_at?: string | null
  completed_at?: string | null
  error?: string | null
  total_downloads: number
  completed_downloads: number
  downloaded_bytes?: number
  total_bytes?: number
  speed_bytes_sec?: number
  eta_seconds?: number | null
  downloads?: DownloadProgress[]
  scenes?: SceneProgressItem[]
  job_metadata?: any
}


export interface StorageItem {
  name: string
  relative_path: string
  absolute_path: string
  is_dir: boolean
  size_bytes: number
  formatted_size: string
  modified_at: string
  item_count?: number | null
  extension?: string | null
  mime_type?: string | null
  is_image: boolean
  is_raster: boolean
  is_geojson: boolean
  is_metadata: boolean
}

export interface BreadcrumbItem {
  name: string
  path: string
}

export interface FileExplorerResponse {
  current_path: string
  parent_path?: string | null
  absolute_path: string
  breadcrumbs: BreadcrumbItem[]
  folders: StorageItem[]
  files: StorageItem[]
  total_folders: number
  total_files: number
  total_size_bytes: number
  formatted_total_size: string
}

export interface StorageDestinationInfo {
  default_directory: string
  active_directory: string
  is_custom: boolean
  exists: boolean
  is_writable: boolean
  disk_total_bytes: number
  disk_used_bytes: number
  disk_free_bytes: number
  disk_percent: number
}

export interface DirectoryPickerItem {
  name: string
  path: string
  is_writable: boolean
  modified_at: string
}

export interface DirectoryShortcut {
  name: string
  path: string
  icon: string
}

export interface DirectoryBrowseResponse {
  current_path: string
  parent_path?: string | null
  breadcrumbs: BreadcrumbItem[]
  directories: DirectoryPickerItem[]
  is_writable: boolean
  free_bytes: number
  formatted_free: string
  shortcuts: DirectoryShortcut[]
}


export interface SystemStatus {
  status: string
  version: string
  cpu_percent: number
  memory_percent: number
  disk_total_bytes: number
  disk_used_bytes: number
  disk_free_bytes: number
  disk_percent: number
  active_workers: number
  download_directory: string
}

export interface SourceCapabilities {
  supports_search: boolean
  supports_streaming: boolean
  supports_local_caching: boolean
  requires_auth: boolean
  max_concurrency: number
}

export interface SourceInfo {
  id: string
  name: string
  type: string
  description?: string
  capabilities: SourceCapabilities
}

export interface ConnectionTestResult {
  connected: boolean
  status_code?: number
  latency_ms?: number
  message: string
  error?: string | null
}

export interface CRSCandidate {
  epsg: string
  name: string
  type: string
}

export interface CRSRecommendation {
  recommended_crs: string
  recommended_name: string
  crosses_multiple_zones: boolean
  candidates: CRSCandidate[]
  centroid: [number, number]
  warning?: string | null
}

export interface RecipeStepInfo {
  name: string
  parameters?: Record<string, any>
}

export interface ProcessingRecipe {
  id: string
  name: string
  description: string
  steps: (string | RecipeStepInfo)[]
  required_bands?: string[]
  optional_bands?: string[]
  output_format?: string
}

export interface ProcessingTaskResult {
  id?: string
  task_id: string
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'
  recipe_id: string
  current_stage?: string
  error?: string | null
  checkpoint?: Record<string, any>
  output_assets?: string[]
  created_at?: string
  completed_at?: string
}

export interface LineageItem {
  id: string
  source_asset_id: string
  derived_asset_id: string
  operation: string
  recipe_id?: string
  parameters?: any
  created_at: string
}

export interface CatalogAsset {
  id: string
  name: string
  url: string
  size?: number
  status: string
  asset_type?: string
  local_path?: string
  parent_asset_id?: string
}

export interface CatalogDataset {
  id: string
  collection: string
  dataset_id: string
  title?: string
  bbox?: number[]
  geometry?: any
  metadata?: any
  assets: CatalogAsset[]
}

export interface BandDefinition {
  id: string
  name: string
  description: string
  wavelength_um?: string
  resolution_m: number
  approx_size_bytes: number
  is_default: boolean
}

export interface DomainInfo {
  id: string
  name: string
  description: string
  icon: string
  color: string
}

export interface EcosystemInfo {
  id: string
  name: string
  type: string
  access: string
  supported_mission_ids: string[]
  mission_count: number
}

export interface SatelliteConstellation {
  id: string
  collection_id: string
  name: string
  family?: string
  domain?: string
  sensor_type: string
  agency: string
  resolution_meters: number
  temporal_coverage?: string
  revisit_days?: number | null
  is_ladakh_priority?: boolean
  access_type?: string
  supported_ecosystems?: string[]
  description: string
  supports_cloud_filter: boolean
  supports_datetime_filter: boolean
  bands: BandDefinition[]
}

export interface CredentialField {
  id: string
  label: string
  description: string
  is_secret: boolean
  placeholder: string
  default_value: string
  env_var: string
}

export interface PlatformCredentialSpec {
  id: string
  name: string
  category: string
  description: string
  doc_url: string
  fields: CredentialField[]
}

export interface PlatformCredentialStatus {
  id: string
  name: string
  category: string
  description: string
  doc_url: string
  is_configured: boolean
  configured_field_count: number
  total_field_count: number
  fields: Record<string, string>
  updated_at?: string | null
}

export interface TestConnectionResponse {
  connected: boolean
  latency_ms: number
  message: string
  details?: Record<string, any>
}

export interface LiveWeatherReport {
  latitude: number
  longitude: number
  elevation_m?: number
  time: string
  temperature_c: number
  precipitation_mm?: number
  relative_humidity_percent: number
  cloud_cover_percent: number
  wind_speed_kmh: number
  weather_code: number
  weather_description: string
  optical_viability: 'OPTIMAL' | 'MODERATE' | 'OVERCAST'
  recommendation: string
}

export interface RadarFrameInfo {
  time: number
  path: string
  iso_time: string
}

export interface RadarFramesResponse {
  host: string
  latest_path?: string | null
  frames: RadarFrameInfo[]
}

export interface NasaGibsInfo {
  valid_date: string
  cloud_fraction_url_template: string
  true_color_url_template: string
  temperature_surface_url_template?: string
  temperature_air_url_template?: string
}

export interface MosaicRasterAsset {
  id: string
  asset_name: string
  destination: string
  filename: string
  size_bytes: number
  band?: string
}

export interface JobMosaicOptions {
  eligible: boolean
  reason?: string | null
  is_toposheet: boolean
  raster_assets: MosaicRasterAsset[]
  available_bands: string[]
  aoi_geometry?: any
  suggested_output_path?: string
}

export interface JobMosaicClipRequest {
  selected_download_ids?: string[]
  band?: string
  aoi_geometry?: any
  target_crs?: string
  nodata?: number
  to_cog?: boolean
  output_path?: string
}

export interface MosaicClipResult {
  status: string
  task_id: string
  job_id?: string
  output_path: string
  crs?: string
  width?: number
  height?: number
  count?: number
  clipped?: boolean
  is_cog?: boolean
  size_bytes?: number
  error?: string
}

export interface GeoServerLayerItem {
  id?: string
  name: string
  layer_name?: string
  qualified_name?: string
  title?: string
  layer_type?: string
  source_provider?: string
  collection?: string
  local_path?: string
  crs?: string
  bbox?: number[] | null
  wms_url?: string
  href?: string
}

export interface GeoServerLayersResponse {
  enabled: boolean
  workspace: string
  wms_url?: string
  count: number
  layers: GeoServerLayerItem[]
}

export type ObservatoryProvider =
  | 'google_earth_engine'
  | 'copernicus_cds'
  | 'nasa_earthdata'
  | 'stac_api'
  | 'noaa_cpc'
  | 'local_aws'
  | 'local_zarr'
  | 'field_observation'
  | 'custom'

export interface ObservatoryAOIOption {
  aoi_id: string
  name: string
  source: 'default' | 'saved'
  area_km2: number
  crs: string
  geometry_type: string
  bbox: number[]
  file_name: string
  is_default: boolean
  created_at?: string | null
  download_url?: string | null
}

export interface ObservatoryAOIState {
  active_aoi_id: string
  active_aoi: ObservatoryAOIOption
  available_aois: ObservatoryAOIOption[]
}

export interface ObservatoryDownloadVersion {
  job_id: string
  source_id: string
  source_name: string
  dataset_version: string
  provider: string
  asset_id: string
  date_start?: string | null
  date_end?: string | null
  status: 'queued' | 'downloading' | 'downloaded' | 'failed' | 'paused' | 'cancelled'
  native_status: string
  progress: number
  destination?: string | null
  created_at: string
  completed_at?: string | null
  error?: string | null
  aoi_id?: string | null
  aoi_name?: string | null
  bbox?: number[] | null
}

export interface ObservatoryDataSource {
  download_kind?: 'earth_engine' | 'csv' | 'file' | null
  source_id: string
  name: string
  provider: ObservatoryProvider
  asset_id: string
  variables: string[]
  band_mapping: Record<string, string>
  spatial_resolution: string
  temporal_cadence: string
  archive_start_date: string
  archive_end_date?: string | null
  latency_days: number
  aoi_default: string
  enabled: boolean
  requires_spatial_aggregation: boolean
  extra_params: Record<string, any>
  archived: boolean
  created_at: string
  updated_at: string
  local_start_date?: string | null
  local_end_date?: string | null
  missing_fraction?: number | null
  latest_qc_score?: number | null
  freshness_status: 'fresh' | 'stale' | 'missing' | 'downloading'
  ontology_mapped_variables: string[]
  auxiliary_variables: string[]
  active_download_jobs: ObservatoryDownloadVersion[]
  downloaded_versions: ObservatoryDownloadVersion[]
}

export interface ObservatoryRetrainSchedule {
  schedule_id: string
  name: string
  enabled: boolean
  interval_type: 'interval_days' | 'monthly_day' | 'cron'
  interval_value: string
  target_variables: string[]
  lead_months: number[]
  sync_sources_before_retrain: boolean
  auto_promote_on_improvement: boolean
  max_rmse_regression_pct: number
  next_run_at?: string | null
  last_run_at?: string | null
  created_at: string
  updated_at: string
}

export interface ObservatoryRetrainRun {
  run_id: string
  schedule_id?: string | null
  trigger: 'scheduled' | 'manual'
  status: 'queued' | 'downloading_data' | 'training' | 'evaluating' | 'promoted' | 'rejected' | 'failed'
  data_cutoff_date: string
  dataset_versions_used: Record<string, string>
  champion_metrics: Record<string, number>
  candidate_metrics: Record<string, number>
  promotion_decision?: string | null
  started_at: string
  finished_at?: string | null
  error_message?: string | null
}

export interface ObservatoryPrediction {
  prediction_id: string
  query_id?: string | null
  model_version: string
  issuance_date: string
  target_date: string
  lead_months: number
  unit_id: string
  subregion: string
  target_variable: string
  combined_pred: number
  lower_bound: number
  upper_bound: number
  expert_weights: Record<string, number>
  expert_predictions: Record<string, number>
  realized_value?: number | null
  abs_error?: number | null
  covered_by_interval?: boolean | null
  verification_status: 'pending' | 'verified'
}

export interface ObservatoryAccuracySummary {
  total_predictions: number
  verified_count: number
  pending_count: number
  rmse?: number | null
  mae?: number | null
  empirical_coverage?: number | null
  per_expert_mae: Record<string, number>
  per_expert_mean_weight: Record<string, number>
  records: ObservatoryPrediction[]
}

export interface ObservatoryQueryAudit {
  query_id: string
  asked_at: string
  question_text: string
  parsed_intent: Record<string, any>
  data_sources_used: Array<Record<string, any>>
  model_version: string
  activated_experts: string[]
  expert_weights: Record<string, number>
  summary_answer: string
  latency_ms: number
  prediction_ids: string[]
  verification_summary: Record<string, any>
}

export type FieldInstrumentType =
  | 'aws'
  | 'snow_survey'
  | 'water_sensor'
  | 'air_quality'
  | 'ceilometer'
  | 'radiation_sensor'
  | 'ground_thermal'
  | 'gps'

export type FieldDatasetPurpose = 'training' | 'calibration' | 'validation' | 'analysis_only'
export type FieldInputFormat = 'auto' | 'csv' | 'txt' | 'labelled_text'

export interface ParsedFieldObservation {
  row_index: number
  station_id: string
  observed_at_raw: string
  observed_at_utc: string
  timezone_assumed: boolean
  parameter: string
  source_column: string
  raw_value: string
  raw_unit?: string | null
  standard_value?: number | null
  standard_unit: string
  categorical_value?: string | null
  latitude?: number | null
  longitude?: number | null
  elevation_m?: number | null
  subregion?: string | null
  qc_status: 'valid' | 'warning' | 'invalid'
  qc_flags: string[]
  is_duplicate: boolean
}

export interface AmbiguousColumnDiagnostic {
  raw_column: string
  reason: 'ambiguous_match' | 'unrecognized_header'
  candidate_parameters: string[]
  resolved_to?: string | null
}

export interface MissingUnitDiagnostic {
  raw_column: string
  parameter: string
  assumed_unit: string
  row_count: number
  warning: string
}

export interface InvalidMeasurementDiagnostic {
  row_index: number
  station_id: string
  observed_at_utc: string
  parameter: string
  raw_value: string
  standard_value?: number | null
  standard_unit: string
  reason: string
}

export interface DuplicateObservationDiagnostic {
  row_index: number
  station_id: string
  observed_at_utc: string
  parameter: string
  source: 'within_batch' | 'existing_store'
}

export interface ParameterSummaryStats {
  parameter: string
  unit: string
  count: number
  valid_count: number
  flagged_count: number
  min?: number | null
  max?: number | null
  mean?: number | null
  std?: number | null
  date_range_utc?: [string, string] | null
  stations: string[]
}

export interface FieldParseReport {
  detected_format: 'csv' | 'txt' | 'labelled_text'
  instrument_type: FieldInstrumentType
  default_timezone: string
  timezone_confirmed: boolean
  timezone_assumed_requires_confirmation: boolean
  column_mappings: Record<string, string>
  detected_units: Record<string, string>
  unit_conversions: string[]
  observations: ParsedFieldObservation[]
  ambiguous_columns: AmbiguousColumnDiagnostic[]
  missing_units: MissingUnitDiagnostic[]
  invalid_measurements: InvalidMeasurementDiagnostic[]
  duplicate_observations: DuplicateObservationDiagnostic[]
  blocking_errors: string[]
  warnings: string[]
  summary_stats: Record<string, ParameterSummaryStats>
  total_rows: number
  valid_count: number
  warning_count: number
  invalid_count: number
  duplicate_count: number
  stations: string[]
  date_start_utc?: string | null
  date_end_utc?: string | null
}

export interface FieldDatasetRecord {
  dataset_id: string
  name: string
  instrument_type: FieldInstrumentType
  purpose: FieldDatasetPurpose
  support_type: string
  subregion_hint?: string | null
  default_timezone: string
  timezone_confirmed: boolean
  row_count: number
  valid_row_count: number
  flagged_row_count: number
  duplicate_count: number
  date_start_utc?: string | null
  date_end_utc?: string | null
  parameters: string[]
  stations: string[]
  summary: Record<string, any>
  purpose_locked: boolean
  linked_source_id?: string | null
  created_at: string
  archived: boolean
}

export interface FieldPurposeAuditRecord {
  audit_id: string
  dataset_id: string
  old_purpose: FieldDatasetPurpose
  new_purpose: FieldDatasetPurpose
  reason: string
  changed_at: string
}

export interface FieldCubeComparisonPoint {
  month: string
  field_mean: number
  field_count: number
  cube_value: number
  diff: number
}

export interface FieldCubeComparisonResult {
  dataset_id?: string | null
  station_id?: string | null
  parameter: string
  unit: string
  cube_path: string
  matched_unit_id: string
  matched_subregion: string
  matched_elevation_band_m: [number, number]
  obs_support: string
  target_support: string
  spatial_support_compatible: boolean
  support_note: string
  n_paired_months: number
  bias?: number | null
  rmse?: number | null
  mae?: number | null
  correlation?: number | null
  series: FieldCubeComparisonPoint[]
}
