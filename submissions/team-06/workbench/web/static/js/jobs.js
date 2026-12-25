// Shared job behaviour: hover and focus show times and the route, click opens the side panel.
import { $, h, api, kv, mono, ms } from './util.js';
import { store, engineNow } from './store.js';
import { highlight } from './stage.js';
import { hotBar } from './timeline.js';

let hovered = null;
let openId = null;
let returnTo = null;

const NAMES = {
  job_queued: 'Queued', job_started: 'Started', job_completed: 'Completed', job_failed: 'Failed', job_held: 'Held by test gate',
  job_released: 'Released from gate', job_blocked: 'Waiting for resources', lock_requested: 'Requested lock', lock_acquired: 'Acquired lock',
  lock_released: 'Released lock', lock_timeout: 'Timed out on lock', child_started: 'Child process started', child_exited: 'Child process exited',
  race_done: 'Finished counting',
};

function times(j) {
  const end = j.finished ?? engineNow();
  return [
    ['State', h('span', { class: stateClass(j) }, j.held && j.state === 'Running' ? 'Running (held)' : j.state)],
    ['Worker', j.worker ? mono(j.worker) : 'Not assigned yet'],
    ['Waited', mono(ms((j.started ?? engineNow()) - j.submitted))],
    ['Ran', mono(j.started == null ? '–' : ms(end - j.started))],
  ];
}
const stateClass = (j) => ({ Completed: 'ok', Failed: 'bad', Running: 'info' }[j.state] || (j.blocked ? 'warn' : ''));

export function showTip(id, anchor) {
  const j = store.jobs.get(id);
  if (!j) return hideTip();
  hovered = id;
  const tip = $('tip');
  tip.replaceChildren(h('b', { class: 'mono' }, j.id), j.tag ? `  ${j.tag}` : '', kv([...times(j), ['Priority', mono(j.priority)], j.blocked && ['Blocked', j.blocked]]));
  tip.hidden = false;
  const r = anchor.getBoundingClientRect();
  const t = tip.getBoundingClientRect();
  tip.style.left = `${Math.max(8, Math.min(innerWidth - t.width - 8, r.left + r.width / 2 - t.width / 2))}px`;
  tip.style.top = `${r.bottom + t.height + 12 > innerHeight ? r.top - t.height - 8 : r.bottom + 8}px`;
  highlight(j);
  hotBar(id);
}
export function hideTip() {
  hovered = null;
  $('tip').hidden = true;
  highlight(null);
  hotBar(null);
}
export function refreshHover() {
  if (!hovered) return;
  const j = store.jobs.get(hovered);
  if (j) highlight(j); else hideTip();
}

export function bindJob(el, id) {
  el.addEventListener('pointerenter', () => showTip(id, el));
  el.addEventListener('pointerleave', hideTip);
  el.addEventListener('focus', () => { if (el.matches(':focus-visible')) showTip(id, el); });
  el.addEventListener('blur', hideTip);
  el.addEventListener('click', () => openJob(id, el));
  el.addEventListener('dragstart', (e) => e.preventDefault());
}

export async function openJob(id, from) {
  openId = id;
  if (from) returnTo = from;
  const wasHidden = $('drawer').hidden;
  $('drawer').hidden = false;
  await fillDrawer();
  if (wasHidden) $('drawer-title').focus();
}

export function closeDrawer() {
  if ($('drawer').hidden) return;
  $('drawer').hidden = true;
  openId = null;
  if (returnTo?.isConnected) returnTo.focus();
  returnTo = null;
}

const words = (v) => Object.entries(v).map(([k, x]) => `${k.replaceAll('_', ' ')} ${typeof x === 'object' ? JSON.stringify(x) : x}`).join(', ');

async function fillDrawer() {
  const id = openId;
  let j;
  try { j = await api(`jobs/${id}`); } catch {
    if (openId === id) {
      $('drawer-title').textContent = id;
      $('drawer-body').replaceChildren(h('p', { class: 'muted' }, 'This job belongs to an earlier run. Its events are kept in the test trace.'));
    }
    return;
  }
  if (openId !== id) return;
  $('drawer-title').textContent = j.id;
  const rel = (t) => mono(`+${(t - j.submitted).toFixed(1)} ms`);
  const lockRows = j.locks.map((l) => h('li', {}, rel(l.t), `${l.event[0].toUpperCase()}${l.event.slice(1)} ${l.lock}`));
  if (j.type === 'cpu') lockRows.push(h('li', {}, mono('counter'), `${(j.result?.lock_acquisitions ?? j.params.increments).toLocaleString('en')} lock acquisitions, one per increment`));
  if (j.type === 'file' && j.params.operation === 'append') lockRows.push(h('li', {}, mono('result_file'), 'Held while the line is written'));
  const parent = j.result?.parent_pid ?? j.history.find((x) => x.data.parent_pid)?.data.parent_pid;
  $('drawer-body').replaceChildren(
    kv([...times(j), ['Type', j.type], ['Input', words(j.params)], ['Priority', mono(j.priority)], j.tag && ['Tag', j.tag],
      (j.units > 0 || j.memory_mib > 0) && ['Reserves', `${j.units} units, ${j.memory_mib} MiB`],
      j.error && ['Error', h('span', { class: 'bad' }, j.error)], j.result && ['Result', words(j.result)]]),
    h('h3', {}, 'Child process'),
    j.type === 'child' ? kv([['Parent PID', mono(parent ?? '–')], ['Child PID', mono(j.child_pid ?? '–')], ['Exit code', mono(j.exit_code ?? '–')], ['IPC channel', 'stdin and stdout pipes']])
      : h('p', { class: 'muted' }, 'None. This job type runs inside the worker thread.'),
    h('h3', {}, 'Locks'),
    lockRows.length ? h('ol', { class: 'steps' }, lockRows) : h('p', { class: 'muted' }, 'No shared resource was locked.'),
    h('h3', {}, 'History'),
    h('ol', { class: 'steps' }, j.history.map((x) => h('li', {}, rel(x.t), `${NAMES[x.type] || x.type}${x.data.lock ? ` ${x.data.lock}` : ''}${x.data.reason ? `: ${x.data.reason}` : ''}`))));
}

export function drawerEvents(events) {
  if (openId && events.some((e) => e.job === openId)) fillDrawer();
}
export function initDrawer() {
  $('drawer-close').addEventListener('click', closeDrawer);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { hideTip(); closeDrawer(); } });
}
