// Optional live control checks. Start only on an idle, disposable dashboard.
const assert = require('node:assert/strict')
const url = 'http://127.0.0.1:' + (process.env.PORT || 3000) + '/api/'
async function call(path, data, code = 200) {
  const r = await fetch(
    url + path,
    data === undefined
      ? {}
      : {
          method: path === 'config' ? 'PUT' : 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        },
  )
  assert.equal(r.status, code, path)
  return r.json()
}
async function idle() {
  for (let i = 0; i < 2000; i++) {
    const s = await call('state')
    if (s.error) throw Error(s.error)
    if (!s.busy && !s.queue.length && !s.running) return s
    await new Promise((resolve) => setTimeout(resolve, 20))
  }
  throw Error('Timeout')
}
async function main() {
  const original = await idle()
  await call('config', {
    workers: 1,
    capacity: 4,
    policy: 'Priority',
    budget: 10,
  })
  await call('control/pause', {})
  const batch = ['cpu', 'wait', 'file', 'child'].map((type, i) => ({
    type,
    priority: 4 - i,
    p: { n: 10000, ms: 100, a: 7, b: 5 },
  }))
  assert.equal((await call('jobs/batch', batch)).length, 4)
  assert.equal((await call('jobs', batch[0])).reason, 'Queue full')
  await call('config', original.config, 409)
  await call('control/resume', {})
  const s = await idle()
  assert.deepEqual(
    s.jobs.map((x) => x.result),
    [10000, 100, 'OK', 12],
  )
  assert.deepEqual(
    s.events.filter((e) => e.event === 'Running').map((e) => e.priority),
    [1, 2, 3, 4],
  )
  await call('control/stop', {}, 202)
  assert.ok((await idle()).stopped)
  await call('control/start', {})
  await call('config', original.config)
  for (const c of await call('tests')) {
    if (!c.factors) continue
    const variant = c.factors.at(-1)
    await call('experiments/run', { id: c.id, variant }, 202)
    await idle()
    const r = (await call('tests/results')).at(-1)
    assert.ok(r.pass && r.id === c.id && r.variant === variant)
    console.log(r.id, variant, 'verified')
  }
  for (const file of [
    'results.csv',
    'benchmarks.csv',
    'results.json',
    'traces.json',
    'experiment/T25',
  ]) {
    const r = await fetch(url + 'export/' + file)
    assert.ok(r.ok && (await r.text()).length > 100)
  }
  console.log(
    'Manual controls, all four job types, variations and downloads verified',
  )
}
main().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
