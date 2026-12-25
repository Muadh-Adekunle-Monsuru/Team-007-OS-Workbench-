// One row per worker. Bars use the engine's own start and finish times.
import { $, h, s } from './util.js';
import { store, engineNow } from './store.js';
import { bindJob } from './jobs.js';

const LEFT = 44, ROW = 34, AXIS = 24, SPAN = 30000;
const bars = new Map();
let svg, back, front, run, focusId = null;

export function hotBar(id) {
  for (const [k, b] of bars) b.g.classList.toggle('hot', k === id);
}

function setup() {
  back = s('g');
  front = s('g');
  svg = s('svg', {}, back, front);
  $('timeline').append(svg);
  $('timeline').addEventListener('keydown', (e) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if ((e.key === 'Enter' || e.key === ' ') && focusId) { e.preventDefault(); bars.get(focusId)?.g.dispatchEvent(new MouseEvent('click')); }
    if (!step) return;
    e.preventDefault();
    const ids = [...bars.keys()];
    const next = ids[Math.max(0, Math.min(ids.length - 1, ids.indexOf(focusId) + step))];
    if (next) { rove(next); bars.get(next).g.focus(); }
  });
}
function rove(id) {
  bars.get(focusId)?.g.setAttribute('tabindex', '-1');
  focusId = id;
  bars.get(id)?.g.setAttribute('tabindex', '0');
}

export function renderTimeline() {
  if (!store.config) return;
  if (!svg) setup();
  const width = $('timeline').clientWidth;
  if (!width) return;
  if (run !== store.run) { bars.forEach((b) => b.g.remove()); bars.clear(); run = store.run; focusId = null; }

  const jobs = [...store.jobs.values()].filter((j) => j.started != null);
  const n = store.workers.size;
  const H = n * ROW + AXIS;
  const active = jobs.some((j) => j.finished == null);
  const first = jobs.length ? Math.min(...jobs.map((j) => j.started)) : 0;
  const last = jobs.length ? (active ? engineNow() : Math.max(...jobs.map((j) => j.finished))) : 1000;
  const from = Math.max(first, last - SPAN);
  const span = Math.max(last - from, 20) * 1.02;
  const x = (t) => LEFT + ((t - from) / span) * (width - LEFT - 6);
  svg.setAttribute('height', H);
  svg.setAttribute('viewBox', `0 0 ${width} ${H}`);

  const steps = [5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000];
  const step = steps.find((v) => span / v <= 8) || 10000;
  const ticks = [];
  for (let t = Math.ceil((from - first) / step) * step; t <= from - first + span; t += step) {
    const px = x(first + t);
    ticks.push(s('line', { class: 'tick', x1: px, x2: px, y1: 0, y2: n * ROW }));
    if (px < width - 40) ticks.push(s('text', { x: px, y: H - 6 }, step >= 500 ? `${(t / 1000).toFixed(step % 1000 ? 1 : 0)} s` : `${t} ms`));
  }
  back.replaceChildren(...(jobs.length ? ticks : []), ...Array.from({ length: n }, (_, i) => s('g', {},
    s('line', { class: 'rowline', x1: 0, x2: width, y1: (i + 1) * ROW, y2: (i + 1) * ROW }), s('text', { class: 'w', x: 4, y: i * ROW + 22 }, `W${i + 1}`))));

  const seen = new Set();
  for (const j of jobs.slice(-400)) {
    const end = j.finished ?? last;
    if (end < from) continue;
    seen.add(j.id);
    let b = bars.get(j.id);
    if (!b) {
      const rect = s('rect', { rx: 3, height: ROW - 10 });
      const text = s('text', {}, j.id);
      const g = s('g', { role: 'button', tabindex: '-1' }, rect, text);
      bindJob(g, j.id);
      g.addEventListener('focus', () => rove(j.id));
      front.append(g);
      b = { g, rect, text };
      bars.set(j.id, b);
      if (!focusId) rove(j.id);
    }
    const x0 = Math.max(LEFT, x(Math.max(j.started, from)));
    const w = Math.max(2, x(end) - x0 - 1);
    const y = (Number(j.worker.slice(1)) - 1) * ROW;
    b.g.setAttribute('class', `bar ${j.state.toLowerCase()}${b.g.classList.contains('hot') ? ' hot' : ''}`);
    b.g.setAttribute('aria-label', `${j.id} on ${j.worker}, ${j.state}`);
    b.rect.setAttribute('x', x0);
    b.rect.setAttribute('y', y + 5);
    b.rect.setAttribute('width', w);
    b.text.setAttribute('x', x0 + 7);
    b.text.setAttribute('y', y + 21);
    const name = w > 118 && j.state !== 'Completed' ? `${j.id} ${j.state}` : j.id;
    if (b.text.textContent !== name) b.text.textContent = name;
    b.text.style.display = w > 50 ? '' : 'none';
  }
  for (const [id, b] of bars) if (!seen.has(id)) { b.g.remove(); bars.delete(id); if (focusId === id) focusId = null; }
  if (!focusId && bars.size) rove(bars.keys().next().value);
  $('timeline-note').textContent = !jobs.length ? 'No job has started in this run' : last - first > SPAN ? 'Last 30 s, time since the first job started' : 'Time since the first job started';
}
