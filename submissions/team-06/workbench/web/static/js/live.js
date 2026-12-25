// Live page: counts, resources, event log and the control forms.
import { $, h, s, act, clock, toast } from './util.js';
import { store } from './store.js';
import { renderStage } from './stage.js';
import { renderTimeline } from './timeline.js';
import { refreshHover } from './jobs.js';

const GAP = 220; // ms between drawings: long enough for a 0.2 s slide to finish
let last = 0, timer = null;

export function drawSoon(instant = false) {
  if (instant) { clearTimeout(timer); timer = null; return draw(true); }
  if (timer) return;
  timer = setTimeout(() => { timer = null; draw(); }, Math.max(0, last + GAP - performance.now()));
}

function draw(instant = false) {
  last = performance.now();
  if ($('page-live').hidden || !store.config) return;
  renderStage(instant);
  renderTimeline();
  refreshHover();
  counts();
  resources();
  log();
  controls();
}
setInterval(() => { if (!$('page-live').hidden && store.running > 0 && !document.hidden) renderTimeline(); }, 100);

function counts() {
  const by = (st) => [...store.jobs.values()].filter((j) => j.state === st).length;
  const rows = [['Waiting', store.waiting], ['Running', store.running], ['Completed', by('Completed')], ['Failed', by('Failed'), 'bad'], ['Rejected', store.rejections.length, 'warn']];
  $('counts').replaceChildren(...rows.map(([k, v, c]) => h('div', {}, h('dt', {}, k), h('dd', { class: v && c }, String(v)))));
  const r = store.rejections.at(-1);
  const text = r ? `Last rejected: ${r.id}. ${r.reason}` : '';
  if ($('queue-note').textContent !== text) $('queue-note').replaceChildren(...(r ? [h('b', { class: 'warn' }, 'Last rejected: '), `${r.id}. ${r.reason}`] : []));
}

function spark(values, max) {
  const step = 100 / 59;
  const x0 = 100 - (values.length - 1) * step;
  const d = values.map((v, i) => `${i ? 'L' : 'M'}${(x0 + i * step).toFixed(2)},${(38 - (v / max) * 34).toFixed(2)}`).join(' ');
  return s('svg', { class: 'spark', viewBox: '0 0 100 40', preserveAspectRatio: 'none', 'aria-hidden': 'true' }, s('line', { x1: 0, x2: 100, y1: 39, y2: 39 }), s('path', { d }));
}
function resources() {
  const { units, memory, samples } = store;
  const now = samples.at(-1);
  const box = (k, v, el) => h('div', { class: 'res' }, h('div', { class: 'k' }, k, h('b', {}, v)), el);
  const meter = (b) => { const i = h('i'); i.style.width = `${(100 * b.used) / b.limit}%`; return h('div', { class: 'meter' }, i); };
  $('resources').replaceChildren(
    box('Units', `${units.used} of ${units.limit}`, meter(units)),
    box('MiB budget', `${memory.used} of ${memory.limit}`, meter(memory)),
    box('Process CPU', now ? `${now.cpu_percent.toFixed(1)} %` : '–', spark(samples.map((x) => x.cpu_percent), Math.max(100, ...samples.map((x) => x.cpu_percent)))),
    box('RSS', now ? `${now.rss_mib.toFixed(1)} MiB` : '–', spark(samples.map((x) => x.rss_mib), Math.max(1, ...samples.map((x) => x.rss_mib)) * 1.2)));
}

const LOG = {
  run_started: (e) => `Clean run started${e.data.label ? ` for ${e.data.label}` : ''}: ${e.data.config.workers} workers, ${e.data.config.capacity} slots, ${e.data.config.policy === 'fcfs' ? 'FCFS' : 'priority'}`,
  job_queued: (e) => `queued at priority ${e.data.priority}`,
  job_started: (e) => `started on ${e.worker} (priority ${e.data.priority})`,
  job_completed: (e) => `completed on ${e.worker} after ${e.data.run_ms.toFixed(1)} ms`,
  job_failed: (e) => `failed: ${e.data.error}`,
  job_held: (e) => `held on ${e.worker}`, job_released: () => 'released from its gate',
  job_blocked: (e) => `blocked: ${e.data.reason}`,
  job_rejected: (e) => `${e.data.id} rejected. ${e.data.reason}`,
  lock_requested: (e) => `requested lock ${e.data.lock}`, lock_acquired: (e) => `acquired lock ${e.data.lock}`,
  lock_released: (e) => `released lock ${e.data.lock}`, lock_timeout: (e) => `gave up on lock ${e.data.lock} after ${e.data.timeout_ms} ms`,
  child_started: (e) => `started child process ${e.data.child_pid}`, child_exited: (e) => `child ${e.data.child_pid} exited with code ${e.data.exit_code}`,
  race_done: (e) => `finished counting (${e.data.locked ? 'locked' : 'unlocked'})`,
  dispatch_held: () => 'Dispatch held', dispatch_released: (e) => `Dispatch released with ${e.data.waiting} waiting`,
  stop_requested: (e) => `Graceful stop requested: ${e.data.waiting} waiting, ${e.data.running} running`,
  engine_stopped: (e) => `Pool stopped: ${e.data.waiting} waiting, ${e.data.running} running, ${e.data.workers_joined} workers joined, files ${e.data.files_closed ? 'closed' : 'open'}`,
  worker_waiting: (e) => `${e.worker} blocked in Condition.wait()`, worker_woken: (e) => `${e.worker} woken`, worker_exited: (e) => `${e.worker} exited`,
  test_started: (e) => `${e.data.test} started: ${e.data.title}`, test_finished: (e) => `${e.data.test} finished: ${e.data.result}`,
};
let logSeq = null;
function log() {
  const waits = $('log-waits').checked;
  const key = `${store.log.at(-1)?.seq}-${store.run}-${waits}`;
  if (key === logSeq) return;
  logSeq = key;
  const rows = store.log.filter((e) => LOG[e.type] && (waits || !/^worker_(waiting|woken)$/.test(e.type))).slice(-120).reverse();
  $('log').replaceChildren(...rows.map((e) => h('li', {}, h('time', {}, clock(e.wall)),
    h('span', { class: /failed|timeout/.test(e.type) ? 'bad' : /rejected|blocked|held/.test(e.type) ? 'warn' : '' }, e.job && h('span', { class: 'mono' }, `${e.job} `), LOG[e.type](e)))));
}

let shownConfig = '';
export function controls() {
  const testing = store.tests.active;
  const off = testing || !store.connected;
  const unfinished = store.waiting + store.running;
  for (const id of ['job-form', 'settings-form']) for (const el of $(id).elements) el.disabled = off;
  $('settings-form').querySelector('button').disabled = off || unfinished > 0;
  $('settings-hint').textContent = unfinished ? `Locked: ${unfinished} unfinished job${unfinished > 1 ? 's' : ''}.` : 'Clears the map and starts new workers.';
  const anyHeld = store.held || [...store.jobs.values()].some((j) => j.held);
  $('btn-hold').disabled = off || store.held || store.state === 'Stopped';
  $('btn-release').disabled = off || !anyHeld;
  $('btn-stop').disabled = off || store.state !== 'Active';
  $('btn-start').disabled = off || store.state !== 'Stopped';
  $('btn-reset').disabled = off || unfinished > 0;
  const cfg = JSON.stringify(store.config);
  if (cfg !== shownConfig) { // show the settings really in use, without touching edits otherwise
    shownConfig = cfg;
    for (const k of ['policy', 'workers', 'capacity']) $('settings-form').elements[k].value = store.config[k];
  }
}

const num = (v) => (v.trim() === '' || Number.isNaN(Number(v)) ? v : Number(v));
export function initLive() {
  const f = $('job-form').elements;
  const showFields = () => document.querySelectorAll('#job-form [data-for]').forEach((d) => { d.hidden = d.dataset.for !== f.type.value; });
  f.type.addEventListener('change', showFields);
  showFields();
  $('job-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const params = {
      wait: () => ({ ms: num(f.ms.value) }), cpu: () => ({ increments: num(f.increments.value) }), file: () => ({ operation: f.operation.value }),
      child: () => ({ numbers: f.numbers.value.split(',').map(num), fault: f.fault.checked }),
    }[f.type.value]();
    const out = await act('jobs', { type: f.type.value, params, priority: num(f.priority.value), units: num(f.units.value), memory_mib: num(f.memory_mib.value), hold: f.hold.checked, count: num(f.count.value) });
    if (!out) return;
    const [a, r] = [out.accepted.length, out.rejected.length];
    toast(r ? `${a} accepted, ${r} rejected. ${out.rejected[0].reason}` : `${a} job${a > 1 ? 's' : ''} accepted`, r > 0);
  });
  $('settings-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const c = $('settings-form').elements;
    shownConfig = '';
    act('settings', { policy: c.policy.value, workers: num(c.workers.value), capacity: num(c.capacity.value) }, 'Clean run started with the new settings');
  });
  $('btn-hold').addEventListener('click', () => act('hold', {}));
  $('btn-release').addEventListener('click', () => act('release', {}));
  $('btn-stop').addEventListener('click', () => act('stop', {}, 'Stopping. Accepted jobs finish first'));
  $('btn-start').addEventListener('click', () => act('start', {}, 'Worker pool started'));
  $('btn-reset').addEventListener('click', () => act('reset', {}, 'Reset to default settings. Test results are kept'));
  $('log-waits').addEventListener('change', log);
  new ResizeObserver(() => drawSoon()).observe($('stage'));
}
