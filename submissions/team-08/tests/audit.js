// Independent check of a complete run using only records already written to disk.
// Export a reviewed set without user paths, process IDs or absolute timestamps.
const fs = require('node:fs'),
  assert = require('node:assert/strict'),
  exp = require('../core/export')
const history = exp.history().filter((x) => !x.variant)
const first = history.findLastIndex(
  (x, i) => x.id === 'T01' && history[i + 24]?.id === 'T25',
)
assert.ok(first >= 0, 'Run the full suite first')
const rows = history.slice(first, first + 25)
const traces = JSON.parse(exp.make('traces.json', rows))
const find = (id) => traces.find((t) => t.id === id)
for (const [i, r] of rows.entries()) {
  assert.equal(r.id, 'T' + String(i + 1).padStart(2, '0'))
  assert.ok(r.pass && r.observed.every((o) => o.pass), r.id)
  for (const id of r.traces) {
    const t = find(id)
    assert.ok(
      t.stopped &&
        !t.running &&
        !t.used &&
        !t.queue.length &&
        t.workers.every((w) => w.state === 'Joined'),
    )
    assert.equal(t.jobs.length, new Set(t.jobs.map((j) => j.id)).size)
    for (const j of t.jobs) {
      const states = t.events
        .filter(
          (e) =>
            e.id === j.id &&
            ['Queued', 'Running', 'Completed', 'Failed'].includes(e.event),
        )
        .map((e) => e.event)
      assert.deepEqual(states, ['Queued', 'Running', j.state])
      assert.ok(j.submitted <= j.started && j.started <= j.finished)
      if (j.state === 'Failed')
        assert.ok(['T15', 'T24'].includes(r.id) && j.error === 'Child exit 2')
    }
    for (const e of t.events)
      if (e.used != null) assert.ok(e.used >= 0 && e.used <= t.config.budget)
  }
  if (!r.raw) continue
  for (const a of r.raw) {
    const t = find(a.trace),
      start = t.events.find((e) => e.event === 'resume').at
    const dispatch = t.events.filter((e) => e.event === 'Running'),
      end = t.events.findLast((e) => e.event === 'Completed').at
    assert.equal(dispatch.length, 12)
    assert.equal((end - start) / 1000, a.elapsed)
    assert.equal(
      12000 / (end - start) === a.throughput ||
        Math.abs(12000 / (end - start) - a.throughput) < 1e-8,
      true,
    )
    assert.ok(
      Math.abs(
        dispatch.reduce((s, e) => s + (e.at - start), 0) / 12 - a.meanWait,
      ) < 1e-7,
    )
  }
  for (const m of r.medians) {
    const trials = r.raw.filter(
      (a) => a.type === m.type && a.workers === m.workers,
    )
    assert.equal(trials.length, 3)
    for (const k of ['elapsed', 'throughput', 'meanWait', 'cpuMs'])
      assert.equal(trials.map((a) => a[k]).sort((x, y) => x - y)[1], m[k])
  }
}
const dir = 'evidence/sanitized/'
fs.mkdirSync(dir, { recursive: true })
const clean = (data) =>
  JSON.parse(
    JSON.stringify(data, (k, v) =>
      ['parent', 'child', 'time'].includes(k) ? undefined : v,
    ),
  )
const safe = clean(rows)
for (const [name, data] of Object.entries({
  'results.json': JSON.stringify(safe, null, 2),
  'traces.json': JSON.stringify(clean(traces)),
  'benchmarks.csv': exp.make('benchmarks.csv', safe),
  'results.csv': exp.make('results.csv', safe),
})) {
  assert.doesNotMatch(data, /\/Users\/|\/home\/|@/)
  fs.writeFileSync(dir + name, data)
}
console.log('Audited', rows.length, 'cases and', traces.length, 'traces')
console.table(rows[16].medians)
