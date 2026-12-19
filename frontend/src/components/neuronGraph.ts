// Left-to-right architecture. Links describe possible dependencies. Evidence of
// execution comes exclusively from the selected run, ledger or lab measurements.
export interface Measurement {
  seq: number
  at: string | null
  node: string
  message: string
  period: string
  target: string
  lead: number
  samples: number
  metrics: Record<string, number>
  synthetic: boolean | null
}

export interface Activity {
  runs: { id: string; status: string; started: string }[]
  selected: string
  reset: boolean
  events: Measurement[]
}

const node = (id: string, name: string, method: string, parents: string[], detail: string) =>
  ({ id, name, method, parents, detail })

const five = ['climatology', 'thermodynamic', 'atmospheric', 'satellite', 'dynamical_seas5']

export const stages = [
  { name: 'Inputs & checks', nodes: [
    node('scheduler', 'Scheduler', 'UTC / manual', [], 'Triggers a manual or recurring run and records interruptions and failures.'),
    node('sync', 'Source sync', 'Monthly feeds', ['scheduler'], 'Checks downloaded monthly observations before the cube snapshot is written.'),
    node('cube', 'Climate cube', 'Xarray · Zarr v3', ['sync', 'scheduler'], 'Time by elevation-band unit. The training snapshot excludes the 2021–2025 blind test.'),
    node('spatial', 'Spatial support', 'Unit matching', ['cube'], 'Checks time and spatial identifiers. Point stations require prior aggregation.'),
    node('qc', 'Sensor QC', 'Isolation Forest', ['cube'], 'Physical limits and Isolation Forest flag upstream sensor issues. Counts refer to flagged unit-months.'),
    node('anomaly', 'Anomalies', 'Monthly z-score', ['cube'], 'Standardizes each month with means and spreads fitted on the available training history.'),
  ] },
  { name: 'Features & graph', nodes: [
    node('thermodynamic_state', 'Thermal state', 'Temperature · radiation', ['anomaly'], 'Thermal state neuron. Air temperature, land surface temperature, radiation and soil moisture.'),
    node('atmospheric_teleconnection', 'Atmosphere', 'Wind · climate indices', ['anomaly'], 'Atmospheric neuron. Western disturbances, ENSO, NAO, precipitation, wind and humidity.'),
    node('cryosphere_optical_sar', 'Cryosphere', 'Optical · SAR', ['anomaly'], 'Cryosphere neuron. NDSI, cloud fraction, wet snow radar and thermal observations.'),
    node('ontology', 'Physical rules', 'NetworkX · YAML', ['spatial'], 'Physical ontology supplies constraints, permissible edges and sign checks.'),
    node('pcmci', 'Causal discovery', 'Tigramite PCMCI+', ['ontology','anomaly'], 'Searches for lagged relationships by region and season. Link counts are diagnostic.'),
    node('rolling', 'Hindcasts', 'Rolling origin', ['qc','anomaly','spatial'], 'Fit and issue in time order. Expert entries report errors on available pairs for each target period.'),
  ] },
  { name: 'Scientific experts', nodes: [
    node('climatology', 'Persistence', 'Damped AR(1)', ['rolling'], 'Damped persistence of monthly anomalies with shrinkage.'),
    node('thermodynamic', 'Thermodynamics', 'Energy + LightGBM', ['thermodynamic_state','rolling'], 'Degree-day and radiation prior with a residual learner. Ridge is used for short histories.'),
    node('atmospheric', 'Teleconnections', 'LightGBM / Ridge', ['atmospheric_teleconnection','pcmci','rolling'], 'Lagged atmospheric and moisture features, optionally informed by discovered drivers.'),
    node('satellite', 'Satellite fusion', 'LightGBM / Ridge', ['cryosphere_optical_sar','rolling'], 'Cloud-aware optical, radar and thermal estimation with modality dropout.'),
    node('dynamical_seas5', 'SEAS5', 'Ridge correction', ['rolling'], 'Corrects the seasonal dynamical input. A lab cube can contain a synthetic proxy.'),
    node('E04', 'E04 · Physics GNN', 'GATv2 + constraints', ['pcmci','ontology','rolling'], 'Spatial attention with physical penalties and optional causal feature boosts.'),
  ] },
  { name: 'Models & fusion', nodes: [
    node('E05', 'E05 · Equal mix', 'Available mean', five, 'Equal weights over available scientific pathways.'),
    node('E06', 'E06 · Stacking', 'Regularized simplex', five, 'Fits nonnegative weights summing to one. In training runs, the last expert entries show validation errors and fitted weights.'),
    node('E07', 'E07 · FFORMA', 'Contextual weights', five, 'Estimates conditional expert errors with LightGBM or Ridge and blends with stacking.'),
    node('E08', 'E08 · Physics mix', 'Constrained weights', [...five,'E04'], 'Adds the physics GNN and penalizes physical violations during routing.'),
    node('E01', 'E01 · Random forest', 'Bagged trees', ['rolling'], 'Independent regression benchmark on pooled spatial and lagged climate features.'),
    node('E02', 'E02 · XGBoost', 'Boosted trees', ['rolling'], 'Gradient-boosted regression benchmark.'),
    node('E03', 'E03 · Static GNN', 'GCNConv', ['rolling'], 'Graph convolution on a fixed spatial neighborhood.'),
  ] },
  { name: 'Validation & replay', nodes: [
    node('champion', 'Champion', 'Saved weights', [], 'A previously promoted stack evaluated on the same validation rows. E05 is the initial reference.'),
    node('metrics', 'Scoring', 'RMSE · MAE · CRPS', ['E05','E06','E07','E08','E01','E02','E03','E04'], 'Deterministic and probabilistic errors. ACC is anomaly correlation. Lower error and higher correlation are better.'),
    node('calibration', 'Uncertainty', 'Split conformal', ['E08'], 'Prediction intervals use held-out residuals. Coverage is the fraction of observations inside the interval.'),
    node('replay', 'Feedback', 'Delayed Hedge', ['E08'], 'Updates trust after the target becomes observable. The audit reports the change under a future-data mutation.'),
    node('physics', 'Guardrails', 'Physical bounds', ['E08'], 'Checks reconstructed physical values against the ontology, including snow cover limits.'),
  ] },
  { name: 'Decisions & output', nodes: [
    node('gate', 'Promotion gate', 'RMSE + CRPS', ['metrics','champion'], 'Compares scores against the incumbent. A synthetic run cannot replace a live champion.'),
    node('E09', 'E09 · Full replay', 'Adaptive ensemble', ['calibration','replay','physics'], 'Combines context weighting, verified feedback, conformal intervals and physical checks.'),
    node('combined', 'Verified forecast', 'Observation ledger', ['E09'], 'Measured errors for the combined forecasts recorded in the ledger. Select Verified ledger to inspect by model version.'),
  ] },
]

export const nodes = stages.flatMap((stage, col) => stage.nodes.map((n, i) => ({
  ...n, col, x: col * 200 + 100, y: 45 + (i + 0.5) * (490 / stage.nodes.length),
})))
export const byId = new Map(nodes.map(n => [n.id, n]))
export const edges = nodes.flatMap(end => end.parents.map(id => {
  const start = byId.get(id)!
  const x = start.x + 81, y = start.y, x2 = end.x - 81, y2 = end.y
  const mid = (x + x2) / 2
  let path = `M${x} ${y} C${mid} ${y} ${mid} ${y2} ${x2} ${y2}`
  if (start.col === end.col) path = `M${x} ${y} C${x+20} ${y} ${x+20} ${y2} ${x} ${y2}`
  if (end.col > start.col + 1) {
    const rail = 540 + (end.y % 10)
    path = `M${x} ${y} h14 V${rail} H${x2-14} V${y2} H${x2}`
  }
  return { start: id, end: end.id, path }
}))
