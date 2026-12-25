// Every trial gets fresh memory, files and workers. Assertions use only observed events.
// Save each attempt independently so later passes never erase failures.
const fs = require('node:fs'),
  { Run } = require('../core/scheduler')
const names = [
  'Job lifecycle',
  'Input validation',
  'Unique IDs',
  'Serial execution',
  'Concurrent workers',
  'Queue overflow',
  'Blocking idle',
  'Concurrent clients',
  'FCFS order',
  'Stable priority',
  'Shared counter',
  'File integrity',
  'Lock ordering',
  'Child IPC',
  'Child recovery',
  'Resource budget',
  'Wait benchmark',
  'Graceful stop',
  'Race condition',
  'Deadlock recovery',
  'Worker scaling',
  'CPU vs file I/O',
  'Memory budget',
  'Fault injection',
  'Process monitor',
]
const expected = [
  '250 ms wait with ordered states',
  'Reject −1 and complete 100 ms',
  '20 distinct completions',
  'Six jobs, peak 1 without overlap',
  'Six jobs, peak 3',
  'Two waiting, one rejection, three completions',
  'Block 3 seconds then wake',
  '100 unique client tags completed',
  'ABC',
  'ACDB',
  '100000 in three runs',
  '30 unique OK records',
  '10 ordered rounds under 5 s each',
  '7 + 5 returns 12 via pipe',
  'Exit 2 then return 12',
  '3 held, 2 deferred, 5 rejected, zero remaining',
  '9 trials and 3 medians',
  'Reject, drain three and join',
  'Lost updates vs 200 locked',
  'Timeout vs ordered completion',
  '12 trials and 4 medians',
  '12 trials with wall and CPU times',
  '6 held, 4 waiting, 9 rejected, zero remaining',
  'Four sums and two exits of 2',
  '90 jobs, timestamped CPU and RSS across three phases',
]
const factors = {
  19: ['unsafe', 'safe'],
  20: ['unsafe', 'safe', '200/200 ms', '200/250 ms'],
  21: [1, 2, 4, 8],
  22: ['cpu', 'io', 'lock every increment', 'lock once per job'],
  23: [3, 4, 5, 6],
  24: [1, 2, 3],
  25: [1, 2, 3, 4],
}
const cases = names.map((name, i) => ({
  id: 'T' + String(i + 1).padStart(2, '0'),
  name,
  expected: expected[i],
  factors: factors[i + 1],
}))
async function run(app, item, variant) {
  const n = Number(item.id.slice(1)),
    started = performance.now()
  const out = {
    ...item,
    time: new Date().toISOString(),
    variant,
    settings: [],
    input: [],
    observed: [],
    pass: true,
    traces: [],
  }
  if (variant)
    out.expected = 'Controlled variation ' + variant + ' · ' + item.name
  app.active = out
  let current
  async function finish() {
    if (!current) return
    current.release()
    await current.stop()
    const snap = current.snapshot()
    out.input.push(
      current.events.filter((e) => ['Queued', 'rejected'].includes(e.event)),
    )
    out.traces.push(current.id)
    fs.writeFileSync(
      'evidence/local/' + current.id + '.json',
      JSON.stringify({ ...snap, events: current.events }),
    )
    current = null
  }
  async function fresh(c) {
    await finish()
    current = app.run = new Run(c)
    out.settings.push(current.config)
    await current.ready()
    return current
  }
  function check(label, pass, value) {
    out.observed.push({ label, pass: !!pass, value })
    if (!pass) out.pass = false
  }
  try {
    const suite =
      n <= 10
        ? 'scheduling'
        : [17, 21, 22].includes(n)
          ? 'benchmarks'
          : [19, 20, 25].includes(n)
            ? 'experiments'
            : 'resources'
    await require('./' + suite)({
      n,
      fresh,
      check,
      out,
      variant,
      clients: app.clients,
    })
  } catch (e) {
    check('Execution error', false, e.message)
  }
  try {
    await finish()
  } catch (e) {
    check('Cleanup or storage', false, e.message)
  }
  out.duration = performance.now() - started
  if (!out.observed.length) out.pass = false
  app.results.push(out)
  fs.appendFileSync('evidence/local/results.jsonl', JSON.stringify(out) + '\n')
  return out
}
module.exports = { cases, run }
