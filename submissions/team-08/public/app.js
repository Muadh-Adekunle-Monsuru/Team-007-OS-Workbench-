// The browser renders server snapshots. A trace retains short transitions between frames.
const $ = (id) => document.getElementById(id),
  val = (id) => $(id).value,
  num = (id) => Number(val(id)),
  fmt = (x) => (x == null ? '—' : Number(x).toFixed(2))
const esc = (x) =>
  String(x ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
const table = (heads, rows) =>
  '<table><thead><tr>' +
  heads.map((x) => '<th>' + x + '</th>').join('') +
  '</tr></thead><tbody>' +
  rows
    .map(
      (row) => '<tr>' + row.map((v) => '<td>' + v + '</td>').join('') + '</tr>',
    )
    .join('') +
  '</tbody></table>'
const pre = (x) => '<pre>' + esc(JSON.stringify(x, null, 2)) + '</pre>'
const pages = ['Dashboard', 'Tests', 'Experiments', 'Benchmarks', 'Evidence']
let cases = [],
  results = [],
  state = {},
  attempts = -1,
  settingsId,
  toast = '',
  timer
const latest = (id) => results.findLast((r) => r.id === id && r.variant == null)
const runButton = (id) =>
  '<button data-run="' + id + '">▷ Run ' + id + '</button>'
const inspect = (r) =>
  '<button data-result="' + results.indexOf(r) + '">Inspect</button>'
const status = (r) =>
  !r
    ? '<span>Not run</span>'
    : r.pass
      ? '<b class="good">PASS</b>'
      : '<b class="bad">FAIL</b>'
function notice() {
  const s = state
  $('notice').textContent =
    s.error ||
    (s.busy
      ? s.active
        ? 'Running ' +
          s.active +
          ' · trial ' +
          s.round +
          ' · Follow the live dashboard or wait for evidence.'
        : 'Updating worker pool…'
      : toast)
  $('notice').hidden = !$('notice').textContent
}
function message(text) {
  toast = text
  notice()
  clearTimeout(timer)
  timer = setTimeout(() => {
    toast = ''
    notice()
  }, 5000)
}
async function api(path, data) {
  const res = await fetch(
    '/api/' + path,
    data === undefined
      ? {}
      : {
          method: path === 'config' ? 'PUT' : 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        },
  )
  const body = await res.json()
  if (!res.ok || body.error) throw Error(body.error || 'Request failed')
  return body
}
window.onunhandledrejection = (e) => message(e.reason.message)
function page(id) {
  pages.forEach((x) => ($(x).hidden = x !== id))
  $('nav').innerHTML = pages
    .map(
      (x) =>
        '<button class="' +
        (x === id ? 'selected' : '') +
        '" data-page="' +
        x +
        '">' +
        (x === 'Tests' ? 'Test Center' : x) +
        '</button>',
    )
    .join('')
}
page('Dashboard')
function trace(events) {
  return table(
    ['Time', 'Event', 'Worker', 'Job', 'Details'],
    events.map(({ time, event, worker, id, seq, at, ...data }) => [
      time.slice(11, 23),
      '<b class="' +
        (['Failed', 'rejected', 'timeout'].includes(event)
          ? 'bad'
          : event === 'Completed'
            ? 'good'
            : event === 'Running'
              ? 'blue'
              : 'warm') +
        '">' +
        esc(event) +
        '</b>',
      worker || '—',
      esc(id?.split('-').pop() || '—'),
      esc(
        Object.entries(data)
          .filter(([k]) => !['workerAt', 'workerEnd'].includes(k))
          .map(([k, v]) => k + '=' + JSON.stringify(v))
          .join('  '),
      ),
    ]),
  )
}
function showResult(index) {
  const r = results[index]
  $('title').textContent = r.id + ' · ' + r.name
  $('content').innerHTML =
    status(r) +
    ' · ' +
    fmt(r.duration) +
    ' ms<p>' +
    esc(r.expected) +
    '</p>' +
    (r.samples
      ? '<div class="scroll">' +
        table(
          ['UTC', 'Phase', 'CPU %', 'RSS MiB'],
          r.samples.map((s) => [s.time, s.phase, fmt(s.cpu), fmt(s.rss)]),
        ) +
        '</div>'
      : '') +
    r.traces
      .map(
        (t, i) =>
          '<details data-trace="' +
          esc(t) +
          '"><summary>Trace ' +
          (i + 1) +
          ' · ' +
          esc(t) +
          ' · ' +
          r.settings[i].workers +
          ' workers</summary><div class="scroll"></div></details>',
      )
      .join('') +
    (r.medians
      ? '<details open><summary>Median values</summary>' +
        pre(r.medians) +
        '</details>'
      : '') +
    '<h3>Observed checks</h3>' +
    r.observed
      .map(
        (x) =>
          '<div>' + status(x) + ' ' + esc(x.label) + pre(x.value) + '</div>',
      )
      .join('') +
    '<details><summary>Inputs and settings</summary>' +
    pre([r.settings, r.input]) +
    '</details>'
  $('content')
    .querySelectorAll('[data-trace]')
    .forEach(
      (d) =>
        (d.ontoggle = async () => {
          if (d.open) {
            const t = await api('trace/' + d.dataset.trace)
            d.lastElementChild.innerHTML = timeline(t) + trace(t.events)
          }
        }),
    )
  $('detail').showModal()
  $('detail').scrollTop = 0
  const first = $('content').querySelector('[data-trace]')
  if (first && !r.samples && !r.raw) first.open = true
}
function renderResults() {
  const recent = results.at(-1)
  if (recent) {
    $('lastRun').hidden = false
    $('lastRun').innerHTML =
      'Latest test &nbsp; <b>' +
      recent.id +
      ' · ' +
      recent.name +
      (recent.variant ? ' · E26 / ' + esc(recent.variant) : '') +
      '</b> &nbsp; ' +
      status(recent) +
      inspect(recent)
  }
  const tried = cases.filter((c) => latest(c.id)),
    passed = tried.filter((c) => latest(c.id).pass).length
  $('retry').hidden = tried.length === passed
  $('summary').textContent =
    passed +
    ' passed · ' +
    (tried.length - passed) +
    ' failed · ' +
    (25 - tried.length) +
    ' not run   /   Latest published cases'
  $('cases').innerHTML = cases
    .map((c) => {
      const r = latest(c.id)
      return (
        '<div class="case"><strong>' +
        c.id +
        '</strong><div><b>' +
        c.name +
        '</b><span>' +
        c.expected +
        '</span></div>' +
        status(r) +
        (r ? inspect(r) : '') +
        runButton(c.id) +
        '</div>'
      )
    })
    .join('')
  $('archive').innerHTML =
    results
      .slice()
      .reverse()
      .map(
        (r) =>
          '<div class="case"><strong>' +
          r.id +
          '</strong><div>' +
          r.name +
          (r.variant ? ' · E26 / ' + esc(r.variant) : '') +
          '<span>' +
          new Date(r.time).toLocaleString() +
          ' · ' +
          fmt(r.duration) +
          ' ms</span></div>' +
          status(r) +
          inspect(r) +
          '</div>',
      )
      .join('') || 'No results yet.'
  const labels = [
    'Lock mode',
    'Lock order',
    'Workers',
    'Workload',
    'Waiting MiB',
    'Pattern repetitions',
    'Workers',
  ]
  $('labs').innerHTML = cases
    .filter((c) => c.factors)
    .map((c, i) => {
      const r = latest(c.id),
        v = results.filter((x) => x.id === c.id && x.variant).slice(-2)
      return (
        '<article><div class="row"><h2>' +
        c.id +
        ' · ' +
        c.name +
        '</h2>' +
        status(r) +
        '</div><p>' +
        c.expected +
        '</p><div class="actions">' +
        runButton(c.id) +
        (r ? inspect(r) : '') +
        '<a href="/api/export/experiment/' +
        c.id +
        '">JSON ↓</a></div><div class="divider"></div>' +
        labels[i] +
        '<div class="actions"><select aria-label="' +
        labels[i] +
        '" id="factor' +
        c.id +
        '">' +
        c.factors.map((x) => '<option>' + x + '</option>').join('') +
        '</select><button data-variant="' +
        c.id +
        '">Measure E26</button></div>' +
        v
          .map(
            (x) =>
              '<p>' +
              esc(x.variant) +
              ' · ' +
              status(x) +
              ' ' +
              inspect(x) +
              '</p>',
          )
          .join('') +
        '</article>'
      )
    })
    .join('')
  charts()
  document
    .querySelectorAll('section button')
    .forEach(
      (b) => (b.disabled = state.busy && !b.dataset.result && !b.dataset.job),
    )
}
function draw(s) {
  const previous = state
  state = s
  $('connection').className = ''
  $('connection').textContent =
    '● ' +
    (s.stopped ? 'Pool stopped' : s.paused ? 'Paused' : 'Live') +
    ' · Local'
  if (!s.busy && settingsId !== s.id) {
    settingsId = s.id
    for (const [k, v] of Object.entries(s.config)) if ($(k)) $(k).value = v
  }
  if (attempts !== s.attempts) {
    attempts = s.attempts
    api('tests/results').then((rows) => {
      results = rows
      renderResults()
      if (previous.id && rows.length && !state.busy)
        message(rows.at(-1).id + ' saved · Open Evidence to inspect results')
    })
  }
  notice()
  $('pause').hidden = s.stopped
  $('pause').textContent = s.paused ? 'Resume dispatch' : 'Pause dispatch'
  $('stop').textContent = s.stopped ? 'Start pool' : 'Graceful stop'
  $('stats').innerHTML = [
    ['Queued', s.queue.length, 'warm'],
    ['Running', s.running, 'blue'],
    ['Completed', s.jobs.filter((j) => j.state === 'Completed').length, 'good'],
    ['Failed', s.jobs.filter((j) => j.state === 'Failed').length, 'bad'],
    ['Throughput · jobs/s', fmt(s.throughput), ''],
  ]
    .map(
      ([label, x, color]) =>
        '<div class="stat"><span>' +
        label +
        '</span><b class="' +
        color +
        '">' +
        x +
        '</b></div>',
    )
    .join('')
  if (
    previous.id === s.id &&
    previous.events?.at(-1)?.seq === s.events.at(-1)?.seq &&
    previous.busy === s.busy &&
    previous.stopped === s.stopped
  )
    return
  $('pool').innerHTML = s.workers
    .map(
      (w) =>
        '<div class="worker"><b>Thread ' +
        w.id +
        '</b><div class="' +
        (w.job ? 'blue' : 'good') +
        '">● ' +
        w.state +
        (w.job ? ' · #' + w.job.split('-').pop() : '') +
        '</div></div>',
    )
    .join('')
  $('peak').textContent = 'Peak ' + s.peak + ' / ' + s.config.workers
  $('slots').textContent =
    s.config.policy + ' · ' + s.queue.length + ' / ' + s.config.capacity
  $('queue').innerHTML =
    s.queue
      .map(
        (id) =>
          '<b>#' +
          id.split('-').pop() +
          ' · P' +
          s.jobs.find((j) => j.id === id).priority +
          ' →</b>',
      )
      .join('') || 'Queue empty'
  $('usage').textContent =
    'Reserved ' +
    s.used +
    ' / ' +
    s.config.budget +
    ' units  ·  Counter ' +
    s.counter +
    '  ·  Rejected ' +
    s.rejections.length
  if (
    previous.id !== s.id ||
    previous.events?.at(-1)?.seq !== s.events.at(-1)?.seq
  ) {
    $('traceid').textContent = s.id + ' · UTC'
    $('events').innerHTML = trace(s.events.slice().reverse())
    $('history').innerHTML = table(
      ['ID', 'Type', 'Priority', 'State', 'Wait ms', 'Run ms', 'Result'],
      s.jobs
        .slice()
        .reverse()
        .map((j) => [
          '<button data-job="' + j.arrival + '">#' + j.arrival + '</button>',
          j.type,
          j.priority,
          j.state,
          fmt(j.wait),
          fmt(j.duration),
          esc(j.error ?? j.result ?? '—'),
        ]),
    )
  }
  document
    .querySelectorAll('section button')
    .forEach(
      (b) => (b.disabled = s.busy && !b.dataset.result && !b.dataset.job),
    )
}
function params() {
  $('params').innerHTML = {
    wait: [['ms', 'Duration (ms)', 250]],
    cpu: [['n', 'Increments', 10000]],
    child: [
      ['a', 'Integer A', 7],
      ['b', 'Integer B', 5],
    ],
    file: [],
  }[val('type')]
    .map(
      ([id, label, x]) =>
        '<label>' +
        label +
        '<input id="' +
        id +
        '" type="number" required value="' +
        x +
        '"></label>',
    )
    .join('')
}
params()
$('type').onchange = params
$('job').onsubmit = async (e) => {
  e.preventDefault()
  const input = {
    type: val('type'),
    priority: num('priority'),
    units: num('units'),
    p: Object.fromEntries(
      [...$('params').querySelectorAll('input')].map((x) => [
        x.id,
        Number(x.value),
      ]),
    ),
  }
  const rows = await api('jobs/batch', Array(num('batch')).fill(input)),
    rejected = rows.filter((x) => x.reason)
  message(
    rows.length -
      rejected.length +
      ' accepted' +
      (rejected.length
        ? ' · ' + rejected.length + ' rejected · ' + rejected[0].reason
        : ''),
  )
}
$('settings').onsubmit = async (e) => {
  e.preventDefault()
  await api('config', {
    workers: num('workers'),
    policy: val('policy'),
    capacity: num('capacity'),
    budget: num('budget'),
  })
  message('Settings applied')
}
document.onclick = async (e) => {
  const b = e.target.closest('button')
  if (!b) return
  const d = b.dataset
  if (d.page) return page(d.page)
  if (d.result != null) return showResult(+d.result)
  if (d.job) {
    $('title').textContent = 'Job #' + d.job
    $('content').innerHTML = pre(state.jobs[d.job - 1])
    return $('detail').showModal()
  }
  if (d.variant) {
    const c = cases.find((x) => x.id === d.variant)
    return api('experiments/run', {
      id: c.id,
      variant: c.factors.find((x) => String(x) === val('factor' + c.id)),
    })
  }
  if (d.run || b.id === 'trigger')
    return api('tests/' + (d.run || val('scenario')) + '/run', {})
  const path = {
    all: 'tests/run-all',
    retry: 'tests/retry',
    reset: 'control/reset',
    stop: state.stopped ? 'control/start' : 'control/stop',
    pause: state.paused ? 'control/resume' : 'control/pause',
  }[b.id]
  if (path) await api(path, {})
}
api('tests').then((data) => {
  cases = data
  $('scenario').innerHTML = cases
    .slice(4)
    .concat(cases.slice(0, 4))
    .map(
      (c) =>
        '<option value="' + c.id + '">' + c.id + ' · ' + c.name + '</option>',
    )
    .join('')
  const source = new EventSource('/api/events')
  source.onmessage = (e) => draw(JSON.parse(e.data))
  source.onerror = () => {
    $('connection').className = 'bad'
    $('connection').textContent = '● Reconnecting'
  }
})
