import { $ } from './util.js';
import { store, subscribe, connect } from './store.js';
import { controls, drawSoon, initLive } from './live.js';
import { closeDrawer, drawerEvents, hideTip, initDrawer } from './jobs.js';
import { initTests, loadTests, testEvents, updateTests } from './tests.js';
import { renderResults } from './results.js';

const PAGES = ['live', 'tests', 'results'];
const page = () => (PAGES.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'live');

function show() {
  const now = page();
  for (const p of PAGES) {
    $(`page-${p}`).hidden = p !== now;
    const a = document.querySelector(`nav a[href="#${p}"]`);
    if (p === now) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  document.title = `${now[0].toUpperCase()}${now.slice(1)} · OS Workbench`;
  hideTip();
  closeDrawer();
  scrollTo(0, 0);
  if (now === 'live') drawSoon(true);
  if (now === 'results') renderResults();
}

function header() {
  const set = (id, text, cls) => { $(id).textContent = text; $(id).className = `tag ${cls}`; };
  const on = store.connected;
  set('conn-state', on ? 'Connected' : 'Reconnecting', on ? 'ok' : 'warn');
  if (on) set('pool-state', store.state, { Active: 'ok', Draining: 'warn', Stopped: 'bad' }[store.state]);
  else set('pool-state', 'Unknown', '');
  const { active, current, pending } = store.tests;
  const text = !on ? 'Connection lost. The page will restore the current state when the server answers.'
    : active ? `${current ?? 'Tests'} running on this engine, ${pending.length} waiting. Controls are locked until the tests finish.` : '';
  if ($('banner').textContent !== text) $('banner').textContent = text;
  $('banner').hidden = !text;
}

subscribe((kind, events) => {
  header();
  if (kind === 'snapshot') { drawSoon(true); loadTests(); if (page() === 'results') renderResults(); }
  if (kind === 'connection') { if (store.config) controls(); updateTests(); }
  if (kind === 'events') {
    drawSoon();
    drawerEvents(events);
    testEvents(events);
    if (page() === 'results' && events.some((e) => e.type === 'tests_idle' || (e.type === 'test_finished' && ['T17', 'T21', 'T22', 'T25'].includes(e.data.test)))) renderResults();
  }
});

initLive();
initDrawer();
initTests();
addEventListener('hashchange', show);
document.addEventListener('visibilitychange', () => { if (!document.hidden) drawSoon(true); });
document.fonts.ready.then(() => drawSoon(true));
show();
connect();
