// Results page: Chart.js drawings of measured data only. One hue, one axis per chart.
import { $, h, act, api, mono, reduced } from './util.js';
import { store } from './store.js';

const BLUE = '#1f4396', GREY = '#6b7482', INK = '#14181f', GRID = '#e9ecf0';
const charts = [];

const valueLabels = { id: 'valueLabels', afterDatasetsDraw(c, _, o) {
  if (!o.format) return;
  const { ctx } = c;
  ctx.save();
  ctx.font = '600 13px "JetBrains Mono"';
  ctx.fillStyle = INK;
  const flat = c.options.indexAxis === 'y';
  ctx.textAlign = flat ? 'left' : 'center';
  c.getDatasetMeta(0).data.forEach((bar, i) => {
    const text = o.format(c.data.datasets[0].data[i]);
    if (flat) ctx.fillText(text, bar.x + 8, bar.y + 4);
    else ctx.fillText(text, bar.x, Math.min(bar.y, ...(o.tops?.[i] != null ? [c.scales.y.getPixelForValue(o.tops[i])] : [])) - 10);
  });
  ctx.restore();
} };
const phaseBand = { id: 'phaseBand', beforeDatasetsDraw(c, _, o) {
  if (o.to == null) return;
  const { ctx, chartArea: a, scales: { x } } = c;
  const [l, r] = [x.getPixelForValue(0), x.getPixelForValue(o.to)];
  ctx.save();
  ctx.fillStyle = '#eef2fb';
  ctx.fillRect(l, a.top, Math.max(2, r - l), a.bottom - a.top);
  ctx.fillStyle = GREY;
  ctx.font = '500 12px Inter';
  ctx.textAlign = 'center';
  ctx.fillText('Workload', (l + r) / 2, a.top - 6);
  ctx.restore();
} };

function axis(title, extra = {}) {
  return { title: { display: !!title, text: title, color: GREY, font: { size: 13 } }, grid: { color: GRID }, border: { display: false }, ticks: { color: GREY, font: { size: 13 } }, ...extra };
}
const quiet = (title) => axis(title, { grid: { display: false }, border: { display: true, color: '#c9cfd8' } });

function draw(box, config, name) {
  const canvas = h('canvas', { role: 'img', 'aria-label': name });
  box.append(canvas);
  config.options = { responsive: true, maintainAspectRatio: false, animation: reduced.matches ? false : { duration: 250 }, ...config.options };
  config.options.plugins = { legend: { display: false }, ...config.options.plugins };
  charts.push(new Chart(canvas, { plugins: [valueLabels, phaseBand], ...config }));
}

function panel(title, hint, make) {
  const box = h('div', { class: 'box' });
  return { el: h('div', { class: 'chart' }, h('h3', {}, title), h('p', { class: 'hint' }, hint), box), make: () => make(box, title) };
}

function byWorkers(m, title, unit, key, digits) {
  const labels = m.summary.map((r) => String(r.workers));
  const tops = m.summary.map((r) => Math.max(...m.raw.filter((x) => x.workers === r.workers).map((x) => x[key])));
  return panel(title, 'Bar: median of three runs. Dots: each run.', (box, name) => draw(box, {
    data: { labels, datasets: [
      { type: 'bar', label: 'Median', data: m.summary.map((r) => r[`median_${key}`]), backgroundColor: BLUE, borderRadius: { topLeft: 4, topRight: 4 }, maxBarThickness: 46, order: 2 },
      { type: 'scatter', label: 'Run', data: m.raw.map((r) => ({ x: String(r.workers), y: r[key] })), pointRadius: 4, pointHoverRadius: 6, backgroundColor: '#fff', borderColor: GREY, borderWidth: 1.5, order: 1 },
    ] },
    options: { layout: { padding: { top: 24 } }, scales: { x: { type: 'category', labels, ...quiet('Workers') }, y: axis(unit, { beginAtZero: true }) },
      plugins: { valueLabels: { format: (v) => v.toFixed(digits), tops }, tooltip: { callbacks: { title: (i) => `${i[0].label || i[0].raw.x} workers`, label: (i) => `${i.dataset.label}: ${(i.raw.y ?? i.raw).toFixed(digits + 1)} ${unit}` } } } },
  }, name));
}

function speedup(m) {
  const measured = m.summary.map((r) => ({ x: r.workers, y: r.speedup }));
  const ideal = m.summary.map((r) => ({ x: r.workers, y: 12 / Math.ceil(12 / r.workers) }));
  return panel('Speedup over one worker', 'Ideal: 12 exact 250 ms waits, run in whole waves.', (box, name) => draw(box, {
    type: 'line',
    data: { datasets: [
      { label: 'Measured', data: measured, borderColor: BLUE, backgroundColor: BLUE, borderWidth: 2, pointRadius: 5 },
      { label: 'Ideal', data: ideal, borderColor: '#aab8dc', backgroundColor: '#fff', borderDash: [6, 6], borderWidth: 2, pointRadius: 2.5, order: -1 },
    ] },
    options: { interaction: { mode: 'index', intersect: false }, scales: { x: { type: 'linear', min: 0, max: 9, ...quiet('Workers'), ticks: { color: GREY, font: { size: 13 }, callback: (v) => ([1, 2, 4, 8].includes(v) ? v : ''), stepSize: 1 } }, y: axis('times faster', { beginAtZero: true, suggestedMax: 7 }) },
      plugins: { legend: { display: true, position: 'top', align: 'start', labels: { color: INK, boxWidth: 26, boxHeight: 1, font: { size: 13 } } }, tooltip: { callbacks: { title: (i) => `${i[0].parsed.x} workers`, label: (i) => `${i.dataset.label}: ${i.parsed.y.toFixed(2)}` } } } },
  }, name));
}

function workload(m, name, title) {
  const rows = m.summary.filter((r) => r.workload === name);
  const labels = rows.flatMap((r) => [`${r.workers}w elapsed`, `${r.workers}w CPU time`]);
  const data = rows.flatMap((r) => [r.median_elapsed_ms, r.median_process_cpu_ms]);
  return panel(title, 'Median of three runs, in milliseconds. w = workers.', (box) => draw(box, {
    type: 'bar', data: { labels, datasets: [{ label: name, data, backgroundColor: BLUE, borderRadius: { topRight: 4, bottomRight: 4 }, maxBarThickness: 26 }] },
    options: { indexAxis: 'y', layout: { padding: { right: 76 } }, scales: { x: axis('ms', { beginAtZero: true }), y: quiet('') },
      plugins: { valueLabels: { format: (v) => `${v.toFixed(1)} ms` }, tooltip: { callbacks: { label: (i) => `${i.raw.toFixed(2)} ms` } } } },
  }, title));
}

function monitor(m, key, title, unit) {
  return panel(title, 'One sample about every 10 ms. Shaded: jobs running.', (box, name) => draw(box, {
    type: 'line', data: { datasets: [{ label: title, data: m.raw.map((r) => ({ x: r.since_release_ms, y: r[key] })), borderColor: BLUE, backgroundColor: BLUE, borderWidth: 2, pointRadius: 0, pointHoverRadius: 5 }] },
    options: { interaction: { mode: 'nearest', axis: 'x', intersect: false }, layout: { padding: { top: 18 } },
      scales: { x: { type: 'linear', ...quiet('ms since the jobs were released') }, y: axis(unit, { beginAtZero: true }) },
      plugins: { phaseBand: { to: m.workload_ms }, tooltip: { callbacks: { title: (i) => `${i[0].parsed.x.toFixed(0)} ms`, label: (i) => `${i.parsed.y.toFixed(1)} ${unit}` } } } },
  }, name));
}

const nice = (k) => k.replace('elapsed_s', 'elapsed (s)').replace('_jobs_s', ' (jobs/s)').replace('_ms', ' (ms)').replace('_mib', ' (MiB)').replace('_percent', ' (%)').replaceAll('_', ' ');
function table(rows) {
  const keys = Object.keys(rows[0]);
  const num = (k) => typeof rows[0][k] === 'number';
  return h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': 'Measured values' }, h('table', {}, h('thead', {}, h('tr', {}, keys.map((k) => h('th', { class: num(k) && 'num' }, nice(k))))),
    h('tbody', {}, rows.map((r) => h('tr', {}, keys.map((k) => h('td', { class: num(k) && 'num' }, k === 'wall' ? new Date(r[k] * 1000).toISOString().slice(11, 23) : String(r[k] ?? '–'))))))));
}

const SECTIONS = [
  ['T17', 'Benchmark: 1, 2 and 4 workers', (m) => [byWorkers(m, 'Elapsed time', 's', 'elapsed_s', 2), byWorkers(m, 'Throughput', 'jobs/s', 'throughput_jobs_s', 1), byWorkers(m, 'Mean queue wait', 'ms', 'mean_wait_ms', 0)]],
  ['T21', 'Scaling: 1 to 8 workers', (m) => [byWorkers(m, 'Elapsed time', 's', 'elapsed_s', 2), speedup(m)]],
  ['T22', 'CPU work and file work', (m) => [workload(m, 'CPU', 'CPU: 10,000 locked increments per job'), workload(m, 'File I/O', 'File: 12 cycles of write, sync, read back per job')]],
  ['T25', 'CPU and memory during 90 CPU jobs', (m) => [monitor(m, 'cpu_percent', 'Process CPU', '%'), monitor(m, 'rss_mib', 'Resident memory (RSS)', 'MiB')]],
];

export async function renderResults() {
  let data;
  try { data = await api('results'); } catch { return; }
  await document.fonts.ready;
  charts.splice(0).forEach((c) => c.destroy());
  Chart.defaults.font.family = 'Inter';
  const make = [];
  $('results').replaceChildren(...SECTIONS.map(([id, title, build]) => {
    const r = data[id];
    const m = r?.metrics;
    const head = h('div', { class: 'panel-head' }, h('h2', {}, title), mono(id));
    if (!m?.summary?.length) {
      return h('section', { class: 'panel result' }, head, h('p', { class: 'muted' }, 'Not measured yet.'),
        h('p', {}, h('button', { type: 'button', disabled: store.tests.active, onclick: () => act('tests/run', { ids: [id] }, `${id} started`) }, `Run ${id}`)));
    }
    const parts = build(m);
    make.push(...parts.map((p) => p.make));
    return h('section', { class: 'panel result' }, head,
      h('p', { class: 'muted' }, `Measured ${new Date(r.run_at).toLocaleString('en-GB')}. Test result: `, h('b', { class: r.result === 'pass' ? 'ok' : 'bad' }, r.result === 'pass' ? 'Pass' : 'Fail')),
      h('div', { class: 'charts' }, parts.map((p) => p.el)),
      m.explanation && h('p', {}, m.explanation), m.note && h('p', { class: 'hint' }, m.note),
      h('details', {}, h('summary', {}, 'Summary rows'), table(m.summary)),
      h('details', {}, h('summary', {}, `Raw data (${m.raw.length} rows)`), table(m.raw)));
  }));
  make.forEach((f) => f());
}
