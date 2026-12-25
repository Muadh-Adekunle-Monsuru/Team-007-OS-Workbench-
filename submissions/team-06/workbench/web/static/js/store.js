// Dashboard state. It changes only through a server snapshot or a real engine event.
export const store = {
  connected: false, run: 0, state: null, held: false, config: null, seq: 0,
  jobs: new Map(), workers: new Map(), rejections: [], log: [], samples: [],
  waiting: 0, running: 0, units: null, memory: null, tests: { active: false, current: null, pending: [] },
  offset: null, runStart: null,
};
const listeners = new Set();
export const subscribe = (fn) => listeners.add(fn);
const tell = (kind, detail) => listeners.forEach((fn) => fn(kind, detail));

// Estimate of the engine's monotonic clock, used only to draw running bars up to "now".
export const engineNow = () => performance.now() - store.offset;
function sync(t) {
  const off = performance.now() - t;
  if (store.offset === null || off < store.offset) store.offset = off;
}

function load(snap) {
  store.offset = null;
  sync(snap.now);
  Object.assign(store, {
    run: snap.run, state: snap.state, held: snap.held, config: snap.config, seq: snap.seq,
    waiting: snap.waiting, running: snap.running, units: snap.units, memory: snap.memory, tests: snap.tests,
    rejections: snap.rejections, log: snap.log, samples: snap.samples,
  });
  store.jobs = new Map(snap.jobs.map((j) => [j.id, j]));
  store.workers = new Map(snap.workers.map((w) => [w.id, w]));
}

function apply(e) {
  if (e.seq <= store.seq) return; // already part of the snapshot
  store.seq = e.seq;
  sync(e.t);
  if (e.type === 'sample') {
    store.samples.push(e.data);
    if (store.samples.length > 60) store.samples.shift();
    return;
  }
  const v = e.view || {};
  if (e.type === 'run_started') {
    store.run = e.run;
    store.config = e.data.config;
    store.jobs = new Map();
    store.rejections = [];
    store.log = [];
    store.workers = new Map(Array.from({ length: store.config.workers }, (_, i) => [`W${i + 1}`, { id: `W${i + 1}`, state: 'Starting', job: null }]));
  }
  for (const k of ['waiting', 'running', 'units', 'memory', 'state', 'held', 'tests']) if (k in v) store[k] = v[k];
  if (v.job) store.jobs.set(v.job.id, v.job);
  if (v.worker) store.workers.set(v.worker.id, v.worker);
  if (v.rejection) store.rejections.push(v.rejection);
  store.log.push(e);
  if (store.log.length > 400) store.log.splice(0, 200);
}

// The scheduler's own rule: by priority in priority mode, then by arrival.
export function queue() {
  const byPriority = store.config?.policy === 'priority';
  return [...store.jobs.values()].filter((j) => j.state === 'Queued')
    .sort((a, b) => (byPriority ? a.priority - b.priority : 0) || a.arrival - b.arrival);
}

export function connect() {
  const src = new EventSource('/api/events');
  const online = (yes) => {
    if (store.connected !== yes) { store.connected = yes; tell('connection'); }
  };
  src.addEventListener('snapshot', (m) => { load(JSON.parse(m.data)); online(true); tell('snapshot'); });
  src.addEventListener('events', (m) => {
    const events = JSON.parse(m.data);
    events.forEach(apply);
    tell('events', events);
  });
  src.onerror = () => {
    online(false);
    if (src.readyState === EventSource.CLOSED) setTimeout(connect, 2000);
  };
}
