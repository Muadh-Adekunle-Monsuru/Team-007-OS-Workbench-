// Small helpers. All text goes through textContent, never innerHTML.
export const $ = (id) => document.getElementById(id);

export function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}

export function s(tag, props = {}, ...kids) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(props)) if (v != null) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}

export const mono = (text) => h('span', { class: 'mono' }, String(text));
export const kv = (rows) => h('dl', { class: 'kv' }, rows.filter(Boolean).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]));

export function ms(v) {
  if (v == null) return '–';
  return v >= 10000 ? `${(v / 1000).toFixed(1)} s` : v >= 100 ? `${v.toFixed(0)} ms` : `${v.toFixed(1)} ms`;
}
export const clock = (wall) => {
  const d = new Date(wall * 1000);
  return `${d.toTimeString().slice(0, 8)}.${String(d.getMilliseconds()).padStart(3, '0')}`;
};

let toastTimer;
export function toast(text, error = false) {
  const el = $('toast');
  el.textContent = text;
  el.className = `toast${error ? ' error' : ''}`;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, error ? 6000 : 3000);
}

export async function api(path, body) {
  const res = await fetch(`/api/${path}`, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok && res.status !== 422) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

// Run an action and show the server's own reason if it refuses.
export async function act(path, body, done) {
  try {
    const out = await api(path, body);
    if (done) toast(done);
    return out;
  } catch (e) {
    toast(e instanceof TypeError ? 'The server is not reachable' : e.message, true);
    return null;
  }
}
export const reduced = matchMedia('(prefers-reduced-motion: reduce)');
