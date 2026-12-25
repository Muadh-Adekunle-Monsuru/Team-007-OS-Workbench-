// The metro map. Positions follow the store; GSAP only draws the slide between two real states.
import { $, h, s, reduced } from './util.js';
import { store, queue } from './store.js';
import { bindJob } from './jobs.js';

const CARD = { w: 78, h: 42, step: 86 };
const SLIDE = 0.2;
gsap.ticker.lagSmoothing(0); // slides follow real time even when frames are slow
const cards = new Map(); // job id -> { el, x, y, place, worker }
let geo = null;
let shownRun = null;
let labels = [];

function geometry(width, n) {
  const H = Math.max(316, n * 50 + 16);
  const xJ = Math.round(width * 0.43);
  const xM = Math.max(Math.round(width * 0.67), xJ + 54 + CARD.w + 84); // leaves room for the worker's state text
  const g = { W: width, H, n, yc: H / 2, xJ, xM, xDone: xM + 34, dock: xJ + 54 };
  g.rows = Array.from({ length: n }, (_, i) => (H / n) * (i + 0.5));
  g.slots = Math.max(1, Math.floor((xJ - 24 - 8) / CARD.step));
  g.cols = Math.max(2, Math.floor((width - g.xDone) / CARD.step));
  return g;
}

function bend(x, from, to, dir) { // vertical piece with rounded corners
  const r = Math.min(12, Math.abs(to - from) / 2);
  const k = Math.sign(to - from) * r;
  return Math.abs(to - from) < 1 ? '' : dir === 'out'
    ? `V${to - k} Q${x},${to} ${x + r},${to}` : `H${x - r} Q${x},${from} ${x},${from + k} V${to}`;
}

function drawTracks() {
  const { yc, xJ, xM, xDone, rows, dock, H } = geo;
  const svg = $('tracks');
  svg.replaceChildren(
    s('path', { d: `M8,${yc} H${xJ}`, 'data-route': 'trunk' }),
    ...rows.flatMap((y, i) => [
      s('path', { d: `M${xJ},${yc} ${bend(xJ, yc, y, 'out')} H${dock}`, 'data-route': `in-W${i + 1}` }),
      s('path', { d: `M${dock + CARD.w},${y} ${bend(xM, y, yc, 'in')} H${xM}`, 'data-route': `out-W${i + 1}` }),
      s('rect', { class: 'dock', x: dock, y: y - CARD.h / 2, width: CARD.w, height: CARD.h, rx: 6 }),
    ]),
    s('path', { d: `M${xM},${yc} H${xDone - 8}`, 'data-route': 'done' }),
    s('circle', { cx: xJ, cy: yc, r: 5 }), s('circle', { cx: xM, cy: yc, r: 5 }));
  $('stage').style.height = `${H}px`;
}

export function highlight(job) {
  const on = new Set();
  if (job) {
    on.add('trunk');
    if (job.worker) on.add(`in-${job.worker}`);
    if (job.finished != null) { on.add(`out-${job.worker}`); on.add('done'); }
  }
  for (const p of $('tracks').querySelectorAll('[data-route]')) p.classList.toggle('on', on.has(p.dataset.route));
  for (const [id, c] of cards) c.el.classList.toggle('hot', id === job?.id);
}

// Points along the drawn track between two places.
function route(from, to, worker) {
  const { yc, xJ, xM, dock } = geo;
  const y = geo.rows[Number(worker?.slice(1)) - 1] ?? yc;
  const half = { x: CARD.w / 2, y: CARD.h / 2 };
  const pt = (x, yy) => ({ x: x - half.x, y: yy - half.y });
  const enter = [pt(xJ, yc), pt(xJ, y), { x: dock, y: y - half.y }];
  const leave = [pt(xM, y), pt(xM, yc)];
  if (from === 'wait' && to === 'work') return enter;
  if (from === 'work' && to === 'done') return leave;
  if (from === 'wait' && to === 'done') return [...enter, ...leave];
  return [];
}

function slide(el, points, seconds, onComplete) {
  gsap.killTweensOf(el);
  const from = { x: gsap.getProperty(el, 'x'), y: gsap.getProperty(el, 'y') };
  const end = points[points.length - 1];
  if (reduced.matches || document.hidden) { gsap.set(el, end); onComplete?.(); return; }
  let prev = from;
  const legs = points.map((p) => { const d = Math.hypot(p.x - prev.x, p.y - prev.y); prev = p; return d; });
  const total = legs.reduce((a, b) => a + b, 0) || 1;
  gsap.to(el, { keyframes: points.map((p, i) => ({ ...p, duration: Math.max(0.001, (seconds * legs[i]) / total), ease: 'none' })), onComplete });
}

function look(job) {
  if (job.state === 'Queued') return job.blocked ? ['blocked', 'Blocked'] : ['queued', job.tag || `${job.type} p${job.priority}`];
  if (job.state === 'Running') return job.held ? ['held', 'Held'] : ['running', 'Running'];
  return [job.state.toLowerCase(), job.state];
}

function place() { // where every visible card belongs right now
  const out = new Map();
  const { yc, slots, xJ, dock, rows, xDone, cols } = geo;
  const top = yc - CARD.h / 2;
  const waiting = queue();
  waiting.slice(0, slots).forEach((j, i) => out.set(j.id, { x: xJ - 24 - CARD.w - i * CARD.step, y: top, place: 'wait' }));
  const done = [], failed = [];
  for (const j of store.jobs.values()) {
    if (j.state === 'Running') out.set(j.id, { x: dock, y: rows[Number(j.worker.slice(1)) - 1] - CARD.h / 2, place: 'work' });
    else if (j.state === 'Completed') done.push(j);
    else if (j.state === 'Failed') failed.push(j);
  }
  const newest = (a, b) => b.finished - a.finished;
  const grid = (list, y0, lines) => list.sort(newest).slice(0, cols * lines)
    .forEach((j, i) => out.set(j.id, { x: xDone + (i % cols) * CARD.step, y: y0 + Math.floor(i / cols) * 48, place: 'done' }));
  geo.failTop = 192;
  geo.failLines = Math.max(2, Math.floor((geo.H - geo.failTop - 2) / 48));
  grid(done, 24, 3);
  grid(failed, geo.failTop, geo.failLines);
  return { out, waiting, done, failed };
}

function label(cls, x, y, ...kids) {
  const el = h('div', { class: cls }, ...kids);
  el.style.left = `${x}px`;
  el.style.top = `${y}px`;
  return el;
}

function drawLabels({ waiting, done, failed }) {
  labels.forEach((l) => l.remove());
  const { yc, slots, xJ, dock, rows, xDone, cols, failTop, failLines } = geo;
  const cap = store.config.capacity;
  const full = waiting.length >= cap;
  labels = [
    label('lbl', 8, yc - 62, h('b', {}, 'Waiting line'), ` ${waiting.length} of ${cap} slots`, full && h('b', { class: 'bad' }, '  Queue full')),
    store.held && label('lbl warn', xJ - 118, yc + 30, 'Dispatch held'),
    waiting.length > slots && label('lbl', 8, yc + 30, `${waiting.length - slots} more behind`),
    label('lbl', xDone, 0, h('b', {}, 'Completed'), done.length > cols * 3 ? ` latest ${cols * 3} of ${done.length}` : ` ${done.length}`),
    label('lbl', xDone, failTop - 24, h('b', {}, 'Failed'), failed.length > cols * failLines ? ` latest ${cols * failLines} of ${failed.length}` : ` ${failed.length}`),
    ...rows.flatMap((y, i) => {
      const w = store.workers.get(`W${i + 1}`);
      return [label('lbl station', xJ + 16, y - 9, `W${i + 1}`), label('lbl wstate', dock + CARD.w + 6, y - 9, w?.state ?? '')];
    }),
  ].filter(Boolean);
  $('stage').append(...labels);
}

export function renderStage(instant = false) {
  if (!store.config) return;
  const stage = $('stage');
  const n = store.workers.size || store.config.workers;
  const width = stage.clientWidth;
  if (!width) return;
  if (!geo || geo.W !== width || geo.n !== n) { geo = geometry(width, n); drawTracks(); instant = true; }
  if (shownRun !== store.run) { // a clean run starts with an empty map
    for (const c of cards.values()) { gsap.killTweensOf(c.el); c.el.remove(); }
    cards.clear();
    stage.querySelectorAll('.group').forEach((g) => { gsap.killTweensOf(g); g.remove(); });
    shownRun = store.run;
  }
  const view = place();
  const passed = new Map(); // worker -> jobs that ran and finished since the last drawing

  for (const j of store.jobs.values()) {
    const target = view.out.get(j.id);
    let c = cards.get(j.id);
    const finished = j.finished != null;
    const skipped = finished && !instant && (c ? c.place === 'wait' : !j.drawnDone);
    if (skipped) passed.set(j.worker, [...(passed.get(j.worker) || []), j]);
    j.drawnDone = finished;
    if (!target) {
      if (c) { gsap.killTweensOf(c.el); c.el.remove(); cards.delete(j.id); }
      continue;
    }
    if (!c) {
      const el = h('button', { type: 'button', class: 'job' }, h('b', {}, j.id), h('span'));
      bindJob(el, j.id);
      stage.append(el);
      c = { el, place: target.place };
      cards.set(j.id, c);
      // A new card enters at the tail of the line. If a worker took the job at once, it starts from the head of the line.
      if (!instant && !finished) {
        const head = { x: geo.xJ - 24 - CARD.w, y: geo.yc - CARD.h / 2 };
        gsap.set(el, target.place === 'work' ? head : { x: Math.max(-CARD.w, target.x - CARD.step), y: target.y });
        c.place = 'wait';
        c.x = null;
      } else {
        gsap.set(el, { x: target.x, y: target.y });
        c.x = target.x;
      }
      c.y = target.y;
    }
    const [cls, text] = look(j);
    if (c.cls !== cls || c.text !== text) {
      c.el.className = `job ${cls}${c.el.classList.contains('hot') ? ' hot' : ''}`;
      c.el.lastChild.textContent = text;
      c.el.setAttribute('aria-label', `${j.id}, ${j.type}, ${text}`);
      Object.assign(c, { cls, text });
    }
    if (c.x !== target.x || c.y !== target.y) {
      if (instant || skipped) { gsap.killTweensOf(c.el); gsap.set(c.el, { x: target.x, y: target.y }); }
      else slide(c.el, [...route(c.place, target.place, j.worker), { x: target.x, y: target.y }], SLIDE);
      c.x = target.x;
      c.y = target.y;
    }
    if (skipped && !reduced.matches) gsap.fromTo(c.el, { opacity: 0 }, { opacity: 1, duration: 0.12, delay: SLIDE * 2 });
    c.place = target.place;
  }

  // Jobs that finished too fast to show one by one travel as one group per worker.
  if (!reduced.matches && !document.hidden) {
    for (const [worker, jobs] of passed) {
      const chip = h('div', { class: 'job group', 'aria-hidden': 'true' }, jobs.length === 1 ? jobs[0].id : `${jobs.length} jobs`);
      stage.append(chip);
      gsap.set(chip, { x: geo.xJ - 24 - CARD.w, y: geo.yc - CARD.h / 2 });
      slide(chip, [...route('wait', 'done', worker), { x: geo.xDone, y: geo.yc - CARD.h / 2 }], SLIDE * 2, () => chip.remove());
    }
  }
  drawLabels(view);
}
