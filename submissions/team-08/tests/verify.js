const assert = require('node:assert/strict')
const url = 'http://127.0.0.1:' + (process.env.PORT || 3000) + '/api/'
async function get(path, post = false) {
  const r = await fetch(
    url + path,
    post
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        }
      : {},
  )
  const b = await r.json()
  assert.ok(r.ok, b.error)
  return b
}
async function main() {
  const start = (await get('state')).attempts
  await get('tests/run-all', true)
  let last = ''
  for (;;) {
    await new Promise((r) => setTimeout(r, 400))
    const s = await get('state')
    if (s.error) throw Error(s.error)
    if (last !== s.active) {
      console.log(s.active || 'Finished')
      last = s.active
    }
    if (!s.busy) break
  }
  const rows = (await get('export/results.json')).slice(start)
  assert.equal(new Set(rows.map((r) => r.id)).size, 25)
  for (const r of rows) {
    console.log(
      r.id,
      r.pass ? 'PASS' : 'FAIL',
      Math.round(r.duration),
      r.observed.filter((o) => !o.pass),
    )
    if (!r.pass) process.exitCode = 1
  }
  for (const [id, count] of [
    ['T17', 9],
    ['T21', 12],
    ['T22', 12],
  ]) {
    const row = rows.find((x) => x.id === id)
    assert.equal(row.raw.length, count)
    assert.equal(row.medians.length, count / 3)
  }
  const traces = await get('export/traces.json')
  for (const r of rows)
    for (const id of r.traces)
      assert.ok(
        traces.some(
          (t) =>
            t.id === id &&
            t.stopped &&
            t.used === 0 &&
            t.running === 0 &&
            t.queue.length === 0,
        ),
      )
}
main().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
