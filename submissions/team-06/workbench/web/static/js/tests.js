// Tests page: run controls, verdicts, evidence and traces.
import { $, h, act, api, mono, ms, toast } from './util.js';
import { store } from './store.js';

let tests = [];
const open = new Set();
const rows = new Map();

export async function loadTests() {
  try { tests = (await api('tests')).tests; } catch { return; }
  build();
}

function status(t) {
  const { current, pending } = store.tests;
  if (current === t.test_id) return ['Running', 'info'];
  if (pending.includes(t.test_id)) return ['Waiting', 'warn'];
  if (!t.last) return ['Not run', ''];
  return t.last.result === 'pass' ? ['Pass', 'ok'] : ['Fail', 'bad'];
}

function build() {
  const groups = [...new Set(tests.map((t) => t.group))];
  rows.clear();
  $('test-list').replaceChildren(...groups.flatMap((g) => [h('h2', { class: 'group-title' }, g), h('div', { class: 'tests' }, tests.filter((t) => t.group === g).map(row))]));
  updateTests();
}

function row(t) {
  const st = h('b');
  const dur = h('span', { class: 'dur' });
  const toggle = h('button', { type: 'button', class: 'test-toggle', 'aria-controls': `body-${t.test_id}`, onclick: () => {
    if (!open.delete(t.test_id)) open.add(t.test_id);
    updateTests();
  } }, mono(t.test_id), h('span', {}, t.title), dur, st);
  const run = h('button', { type: 'button', 'aria-label': `Run ${t.test_id}`, onclick: () => act('tests/run', { ids: [t.test_id] }) }, 'Run');
  const body = h('div', { class: 'test-body', id: `body-${t.test_id}`, hidden: true });
  rows.set(t.test_id, { st, dur, toggle, run, body, shown: null });
  return h('div', { class: 'test' }, h('div', { class: 'test-row' }, toggle, run), body);
}

function settings(list) {
  return list.map((c) => `${c.workers} worker${c.workers > 1 ? 's' : ''}, ${c.capacity} slots, ${c.policy === 'fcfs' ? 'FCFS' : 'priority'}, ${c.units} units, ${c.memory_mib} MiB`).join('; ');
}

function detail(t) {
  const r = t.last;
  const top = h('div', { class: 'pair' }, h('div', {}, h('h3', {}, 'Input'), h('p', {}, t.input)), h('div', {}, h('h3', {}, 'Expected result'), h('p', {}, t.expected)));
  if (!r) return [top, h('p', { class: 'muted' }, 'No observed result yet. Run this test to record one.')];
  const box = h('div');
  const [path, range] = r.trace.split('#');
  const button = h('button', { type: 'button', class: 'linkish', onclick: async () => {
    if (box.firstChild) { box.replaceChildren(); button.textContent = 'Show trace'; return; }
    try {
      const res = await fetch(`/api/${path}`);
      if (!res.ok) throw new Error('The trace file was not found');
      const events = (await res.text()).trim().split('\n').map(JSON.parse);
      const t0 = events[0].t;
      box.replaceChildren(h('div', { class: 'trace', tabindex: '0', role: 'region', 'aria-label': `Trace of ${t.test_id}` }, events.map((e) =>
        `${String(e.seq).padStart(7)}  ${(e.t - t0).toFixed(2).padStart(10)} ms  ${e.type.padEnd(18)} ${(e.job || '').padEnd(6)} ${(e.worker || '').padEnd(3)} ${Object.keys(e.data).length ? JSON.stringify(e.data) : ''}`).join('\n')));
      button.textContent = 'Hide trace';
    } catch (e) { toast(e.message, true); }
  } }, 'Show trace');
  return [top,
    h('div', {}, h('h3', {}, 'Observed result'), h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Check'), h('th', {}, 'Observed'), h('th', {}, 'Result'))),
      h('tbody', {}, r.checks.map((c) => h('tr', {}, h('td', {}, c.name), h('td', {}, c.observed), h('td', {}, h('b', { class: c.ok ? 'ok' : 'bad' }, c.ok ? 'Pass' : 'Fail'))))))),
    h('p', { class: 'muted' }, `Settings: ${settings(r.settings)}. Run at ${new Date(r.run_at).toLocaleString('en-GB')}.`),
    h('div', {}, h('h3', {}, 'Trace'), h('p', {}, mono(path), ` events ${range}  `, button), box)];
}

export function updateTests() {
  if (!tests.length) return;
  const busy = store.tests.active || !store.connected;
  for (const t of tests) {
    const r = rows.get(t.test_id);
    const [text, cls] = status(t);
    r.st.textContent = text;
    r.st.className = cls;
    r.dur.textContent = t.last ? ms(t.last.duration_ms) : '';
    r.run.disabled = busy;
    const isOpen = open.has(t.test_id);
    r.toggle.setAttribute('aria-expanded', isOpen);
    r.body.hidden = !isOpen;
    const key = t.last?.trace ?? 'none';
    if (isOpen && r.shown !== key) { r.body.replaceChildren(...detail(t)); r.shown = key; }
  }
  $('run-all').disabled = $('tests-reset').disabled = busy;
  const published = tests.filter((t) => t.test_id.startsWith('T')); // E26 is individual work, counted separately
  const count = (v) => published.filter((t) => t.last?.result === v).length;
  const none = published.filter((t) => !t.last).length;
  const { active, current, pending } = store.tests;
  $('tests-summary').textContent = `${count('pass')} passed, ${count('fail')} failed, ${none} not run${active ? `. Running ${current ?? '...'}, ${pending.length} waiting` : ''}`;
}

export function testEvents(events) {
  let touched = false;
  for (const e of events) {
    if (e.type === 'test_finished') {
      const t = tests.find((x) => x.test_id === e.data.test);
      if (t) t.last = e.view.result;
    }
    if (/^tests?_/.test(e.type)) touched = true;
  }
  if (touched) updateTests();
}

export function initTests() {
  $('run-all').addEventListener('click', () => act('tests/run', { ids: 'all' }));
  $('tests-reset').addEventListener('click', () => act('reset', {}, 'Engine reset to default settings. Test results are kept'));
}
