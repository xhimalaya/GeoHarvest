<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Activity as Pulse, Pause, Play, X } from 'lucide-vue-next'
import { byId, edges, nodes, stages, type Activity, type Measurement } from './neuronGraph'

const props = defineProps<{ refresh: number }>()
const expanded = ref(false)
const showLog = ref(false)
const settingsOpen = ref(false)
const source = ref('latest')
const selected = ref('')
const runs = ref<Activity['runs']>([])
const events = ref<Measurement[]>([])
const task = ref('')
const focus = ref('')
const paused = ref(false)
const error = ref('')
const updated = ref('')
const page = ref(0)
const metric = ref('rmse')
const labels: Record<string,string> = { rmse:'RMSE', mae:'MAE', crps:'CRPS', acc:'ACC', empirical_cov_90:'90% coverage', weight:'Weight' }
const name = (id: string) => byId.get(id)?.name || id
const stamp = (s: string) => new Date(s).toLocaleString()
const key = (e: Measurement) => e.target ? e.target + '/' + e.lead : ''
const tasks = computed(() => [...new Set(events.value.map(key).filter(Boolean))].sort())
function taskName(id: string) {
  const [target, lead] = id.split('/')
  return (target === 'snow_cover_anomaly' ? 'Snow cover' : target === 'lst_anomaly' ? 'Land temperature' : target) + ' · ' + lead + ' mo'
}
const current = computed(() => runs.value.find(r => r.id === selected.value))
const synthetic = computed(() => events.value.some(e => e.synthetic))
const version = ref('')
const scoped = computed(() => events.value.filter(e => !e.target || key(e) === task.value))
const versions = computed(() => selected.value === 'ledger' ? [...new Set(scoped.value.map(e => e.message))].reverse() : [])
const filtered = computed(() => scoped.value.filter(e => !versions.value.length || e.message === version.value))
watch(versions, list => {
  if (!list.includes(version.value)) version.value = list[0] || ''
}, {flush:'sync'})
const latest = computed(() => new Map(filtered.value.map(e => [e.node,e])))
const comparison = computed(() => {
  const measured = Array.from(latest.value.values()).filter(e => e.metrics[metric.value] != null)
  const experts = measured.filter(e => stages[2].nodes.some(n => n.id === e.node && n.id !== 'E04'))
  const rows = experts.length ? experts : measured
  const direction = metric.value === 'acc' ? -1 : 1
  return rows.sort((a,b) => direction * (a.metrics[metric.value] - b.metrics[metric.value]))
})
const scale = computed(() => Math.max(0.0001, ...comparison.value.map(e => Math.abs(e.metrics[metric.value]))))
const log = computed(() => filtered.value.filter(e => !focus.value || e.node === focus.value).reverse())
const history = computed(() => log.value.slice(page.value*15,page.value*15+15))
const connected = computed(() => new Set(edges.filter(e => [e.start,e.end].includes(focus.value)).flatMap(e => [e.start,e.end])))
const chosen = computed(() => byId.get(focus.value))
const series = computed(() => log.value.filter(e => e.metrics[metric.value] != null && !('weight' in e.metrics)).slice().reverse())
const line = computed(() => {
  const y = series.value.map(e => e.metrics[metric.value])
  const lo = Math.min(...y), hi = Math.max(...y)
  return y.map((v,i) => [2+196*i/Math.max(1,y.length-1), hi === lo ? 22 : 41-38*(v-lo)/(hi-lo)].join(',')).join(' ')
})
function format(k:string,v:number) {
  if (v == null) return '—'
  if (['weight','empirical_cov_90'].includes(k)) return (v*100).toFixed(1)+'%'
  return k in labels ? v.toFixed(4) : String(v)
}
function detail(e?: Measurement) {
  if (!e) return 'No measurement'
  const m = e.metrics
  const k = metric.value in m ? metric.value : 'rmse' in m ? '' : Object.keys(m)[0]
  if (k) return (labels[k] || k) + ' ' + format(k,m[k])
  return 'rmse' in m ? labels[metric.value]+' —' : e.message
}
let timer: number
let controller: AbortController | null = null
async function read(force = false) {
  if (!force && (paused.value || document.hidden || controller)) return
  controller?.abort()
  const request = new AbortController()
  controller = request
  try {
    const params = new URLSearchParams({source:source.value,after:String(events.value.at(-1)?.seq || 0),cursor_run:selected.value})
    const r = await fetch('/api/v1/observatory/neurons?'+params,{signal:request.signal,cache:'no-store'})
    if (!r.ok) throw new Error('Could not read measurements (HTTP '+r.status+').')
    const data: Activity = await r.json()
    if (controller !== request) return
    runs.value = data.runs
    if (selected.value !== data.selected) { focus.value=''; page.value=0; task.value='' }
    selected.value = data.selected
    events.value = data.reset ? data.events : events.value.concat(data.events)
    if (!tasks.value.includes(task.value)) task.value = tasks.value[0] || ''
    updated.value = new Date().toLocaleTimeString()
    error.value = ''
  } catch (err) {
    if (!request.signal.aborted) error.value = String(err)
  } finally {
    if (controller === request) controller=null
  }
}
function inspect(id: string) {
  focus.value = focus.value === id ? '' : id
  showLog.value = Boolean(focus.value)
}
watch(source, () => {
  selected.value=''; events.value=[]; updated.value=''
  void read(true)
})
watch([task,focus,version], () => page.value=0)
watch(paused, v => v ? controller?.abort() : void read(true))
watch(() => props.refresh, () => void read(true))
onMounted(() => {
  void read()
  timer=window.setInterval(() => void read(),2000)
})
onUnmounted(() => { window.clearInterval(timer); controller?.abort() })
</script>

<template>
  <section role="tabpanel" aria-labelledby="obs-tab-neurons" class="monitor">
    <div class="panel summary">
      <div class="controls">
        <h2>{{ expanded ? 'Neuron graph' : 'Model scores' }}</h2>
      <select v-model="task" aria-label="Forecast target and lead" :disabled="!tasks.length">
        <option v-if="!tasks.length" value="">Waiting for forecasts</option>
        <option v-for="t in tasks" :key="t" :value="t">{{ taskName(t) }}</option>
      </select>
      <select v-model="metric" aria-label="Graph score">
        <option v-for="m in ['rmse','mae','crps','acc']" :key="m" :value="m">{{ labels[m] }}</option>
      </select>
        <button class="gh-btn-secondary" :aria-expanded="settingsOpen" @click="settingsOpen=!settingsOpen">Options</button>
        <button class="gh-btn-secondary" @click="expanded=!expanded; focus=''; showLog=false">{{ expanded ? 'Simple view' : 'Neuron graph' }}</button>
      </div>
      <div class="controls settings" v-show="settingsOpen">
      <select v-model="source" aria-label="Measurement source">
        <option value="latest">Follow latest run</option>
        <option value="phase04">Lab · expert folds</option>
        <option value="phase05">Lab · E01–E09 scores</option>
        <option value="lab">Saved lab benchmarks</option>
        <option value="ledger">Verified ledger</option>
        <option v-for="r in runs" :key="r.id" :value="r.id">{{ r.id }} · {{ r.status }} · {{ stamp(r.started) }}</option>
      </select>
      <button @click="paused=!paused" class="gh-btn-secondary"><component :is="paused ? Play : Pause" :size="13"/>{{ paused ? 'Resume' : 'Pause' }}</button>
      </div>
      <select v-if="versions.length" v-model="version" aria-label="Model version">
        <option v-for="v in versions" :key="v" :value="v">{{ v }}</option>
      </select>
    <p v-if="error" class="gh-error" role="alert">{{ error }} Last successful refresh {{ updated || 'unavailable' }}.</p>
    <div class="caption">
      <span v-if="selected==='lab'"><b>Saved lab results</b> · May include synthetic data.</span>
      <span v-else-if="selected==='phase04' || selected==='phase05'"><b>Latest lab audit</b> · {{ selected==='phase04' ? 'Completed folds' : 'Completed benchmarks' }} · May use synthetic inputs. See log timestamps.</span>
      <span v-else-if="selected==='ledger'"><b>Verified ledger</b> · Errors by observation month and model version. Pending predictions excluded.</span>
      <span v-else-if="current"><b>{{ synthetic ? 'Synthetic · ' : '' }}{{ selected }}</b> · {{ current.status }} · {{ stamp(current.started) }}</span>
      <span v-else>Waiting for the first reading</span>
      <span>{{ paused ? 'Paused' : updated ? 'Checked ' + updated : '' }}</span>
    </div>
    <div v-if="!expanded" class="scores">
      <template v-if="comparison.length">
        <p>{{ metric === 'acc' ? 'Higher correlation is better.' : 'Lower error is better.' }} Select a model for its log.</p>
        <button v-for="e in comparison" :key="e.node" :aria-pressed="focus===e.node" @click="inspect(e.node)">
          <span>{{ name(e.node) }}</span>
          <span class="track"><span :style="{width: (metric === 'acc' ? (1+e.metrics.acc)/2 : Math.abs(e.metrics[metric])/scale)*100+'%'}"></span></span>
          <strong>{{ format(metric,e.metrics[metric]) }}</strong>
        </button>
      </template>
      <p v-else-if="updated && !error">No {{ labels[metric] }} scores yet. Choose another source in Options or check the log.</p>
    </div>
    </div>
    <div v-if="expanded" class="panel">
      <div class="caption legend">
        <b>Algorithm pathways</b>
        <span><i class="lit"></i>Measured {{ latest.size }}</span>
        <span><i></i>No measurement</span>
        <span>Links show possible dependencies. Select a node to trace its connections.</span>
      </div>
      <div class="canvas" tabindex="0" aria-label="Scrollable algorithm graph">
        <div class="sheet">
          <div v-for="(stage,i) in stages" :key="stage.name" class="stage" :style="{left:i*100/6+'%'}"><b>0{{ i+1 }}</b> {{stage.name}}</div>
          <svg viewBox="0 0 1200 560" preserveAspectRatio="none" aria-hidden="true">
            <path v-for="e in edges" :key="e.start+e.end" :d="e.path" :class="{hot: focus && [e.start,e.end].includes(focus), muted:focus && ![e.start,e.end].includes(focus)}"/>
          </svg>
          <button v-for="n in nodes" :key="n.id" class="neuron" :class="{seen:latest.has(n.id),picked:focus===n.id,dim:focus && !connected.has(n.id) && n.id!==focus}"
            :style="{left:n.x/12+'%',top:n.y/5.6+'%'}" :title="n.detail" :aria-pressed="focus===n.id"
            @click="inspect(n.id)">
            <strong>{{ n.name }}</strong>
            <span>{{ n.method }}</span>
            <small>{{ detail(latest.get(n.id)) }}</small>
          </button>
        </div>
      </div>
    </div>
    <button class="toggle-log" @click="showLog=!showLog; focus=''" :aria-expanded="showLog">
      {{ showLog ? 'Hide log' : 'Show activity log' }}
    </button>
    <div class="panel" v-if="showLog">
      <div class="inspect">
        <div>
          <h3>{{ chosen?.name || 'All algorithms' }} <span>{{ log.length }} {{ log.length === 1 ? 'event' : 'events' }}</span></h3>
          <p>{{ chosen?.detail || 'The graph shows the latest measurement per node. Lower RMSE, MAE and CRPS are better. Higher ACC is better.' }}</p>
          <p v-if="focus && latest.get(focus)">Latest · {{ latest.get(focus)?.message }} · {{ latest.get(focus)?.period }}</p>
        </div>
        <div v-if="focus && series.length>1" class="trend">
          <svg viewBox="0 0 200 44" :aria-label="labels[metric]+' trend'"><polyline :points="line" fill="none" stroke="currentColor" stroke-width="2"/></svg>
          {{ labels[metric] }} · {{ series.length }} readings · oldest to newest
        </div>
        <button v-if="focus" @click="focus=''" class="gh-btn-secondary"><X :size="14"/>All events</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Recorded</th><th>Algorithm</th><th>Window</th><th>Pairs / rows</th><th v-for="m in ['rmse','mae','crps','acc']" :key="m">{{ labels[m] }}</th><th>Diagnostics &amp; method</th></tr></thead>
          <tbody>
            <tr v-for="e in history" :key="e.seq">
              <td>{{ e.at ? stamp(e.at) : 'Ledger' }}</td><td><button v-if="byId.has(e.node)" @click="focus=e.node">{{ name(e.node) }}</button><span v-else>{{ e.node }}</span></td>
              <td>{{e.period || '—'}}</td><td>{{ e.samples || (e.target ? 0 : '—') }}</td>
              <td v-for="m in ['rmse','mae','crps','acc']" :key="m" :class="{strong:m===metric}">{{format(m,e.metrics[m])}}</td>
              <td>{{e.message}} <template v-for="(value,k) in e.metrics" :key="k"><span v-if="!['rmse','mae','crps','acc'].includes(String(k))"> · {{labels[k] || k}} {{format(String(k),value)}}</span></template></td>
            </tr>
            <tr v-if="!history.length"><td colspan="9" class="empty">No measurements for this selection. Choose another source or start a run from Retraining.</td></tr>
          </tbody>
        </table>
      </div>
      <div v-if="log.length>15" class="pages"><button :disabled="page===0" @click="page--">Previous</button>{{page+1}} / {{Math.ceil(log.length/15)}}<button :disabled="(page+1)*15>=log.length" @click="page++">Next</button></div>
    </div>
  </section>
</template>

<style scoped>
.summary{padding:18px 20px;display:grid;gap:14px;grid-template-columns:minmax(0,1fr)}
h2{font-size:16px;font-weight:600;margin-right:auto}
.settings{padding-block:10px;border-block:1px solid var(--border)}
.scores{border-top:1px solid var(--border);padding-top:14px}
.scores p{color:var(--text-secondary);margin-bottom:8px}
.scores button{display:grid;grid-template-columns:minmax(100px,23%) 1fr 64px;gap:12px;align-items:center;text-align:left;width:100%;padding:9px 6px;border-radius:6px;font-size:13px}
.scores button:hover,.scores button[aria-pressed=true]{background:var(--selected-bg)}
.scores strong{text-align:right;font-variant-numeric:tabular-nums}
.track,.track span{display:block;height:8px;border-radius:5px;background:var(--surface-secondary)}
.track span{background:var(--accent-turquoise)}
.toggle-log{justify-self:start;font-size:13px;font-weight:600;color:var(--accent-text);padding:5px}

.monitor{display:grid;grid-template-columns:minmax(0,1fr);gap:12px;min-width:0;font-size:12px;color:var(--text-primary)}
.controls,.status,.caption,.controls button,.inspect,.inspect button,.pages{display:flex;align-items:center;flex-wrap:wrap;gap:9px}
.status{font-weight:600}.tracking,.strong,td button,.stage b,.trend{color:var(--accent-text)}
.controls select,.controls button,.inspect button,.pages button{border:1px solid var(--border);border-radius:7px;padding:7px 10px;min-height:32px;cursor:pointer}
.controls select{background:var(--surface-elevated);max-width:min(280px,100%)}
.caption{justify-content:space-between;color:var(--text-secondary);font-size:11.5px}
.panel{min-width:0;overflow:hidden;background:var(--surface-primary);border:1px solid var(--border);border-radius:12px}
.legend{justify-content:flex-start;padding:11px 16px;gap:15px;border-bottom:1px solid var(--border)}
.legend b,h3{font-weight:650;color:var(--text-primary);font-size:14px}
i{display:inline-block;width:8px;height:8px;border-radius:50%;border:1px solid var(--text-muted);margin-right:4px}
.lit{background:var(--accent-text);border-color:var(--accent-text)}
.canvas,.table-wrap{overflow:auto}
.sheet{position:relative;height:540px;min-width:1130px;background:radial-gradient(var(--border) .7px,transparent .9px) 0 0/15px 15px}
.stage{position:absolute;top:14px;width:16.666%;text-align:center;font-weight:600;letter-spacing:.01em}.stage b{margin-right:4px;font:11px monospace}
.sheet svg{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
path{fill:none;stroke:var(--text-muted);opacity:.33;stroke-width:1.2}
path.muted{opacity:.09}path.hot{stroke:var(--accent-text);opacity:1;stroke-width:2}
.neuron{position:absolute;width:13.5%;height:58px;transform:translate(-50%,-50%);text-align:left;border:1px solid var(--border);background:var(--surface-elevated);border-radius:8px;padding:4px 9px;box-shadow:0 2px 3px #12272309;cursor:pointer}
.neuron:before,.neuron:after{content:"";width:6px;height:6px;background:var(--surface-elevated);border:1px solid var(--text-muted);position:absolute;border-radius:50%;top:calc(50% - 3px);left:-4px}
.neuron:after{left:auto;right:-4px}
.neuron strong,.neuron span,.neuron small{display:block;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;line-height:16px}
.neuron strong{font-size:12px}.neuron span,.neuron small,h3 span{font-size:11px;color:var(--text-secondary)}
.neuron small{font:10.5px/15px ui-monospace,monospace}
.seen{border-color:var(--accent-border);box-shadow:inset 3px 0 var(--accent-text)}.seen small{color:var(--accent-text);font-weight:600}
.seen:before,.seen:after{background:var(--accent-text);border-color:var(--accent-text)}
.neuron:hover,.picked{outline:2px solid var(--accent-text);background:var(--selected-bg)}.dim{opacity:.53}.dim:hover,.dim:focus{opacity:1}
.inspect{padding:14px 16px;justify-content:space-between}.inspect>div:first-child{flex:1;min-width:210px}
.inspect p{color:var(--text-secondary);margin-top:4px}.trend{font-size:10px;width:206px}.trend svg{width:100%}
table{width:100%;text-align:left;font-size:11.5px;white-space:nowrap;font-variant-numeric:tabular-nums}
th,td{padding:9px 12px;border-top:1px solid var(--border)}th{color:var(--text-secondary);background:var(--surface-secondary);font-weight:600}
td:last-child{min-width:180px;max-width:360px;white-space:normal;overflow-wrap:anywhere}
td button,.strong{font-weight:600}td button:hover{text-decoration:underline}
.pages{padding:10px 16px;justify-content:flex-end}.empty{text-align:center;padding:24px}button:disabled{opacity:.5;cursor:default}
</style>
