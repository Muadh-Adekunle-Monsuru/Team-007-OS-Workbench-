// Participation barriers ensure that separate threads actually contend for resources.
// Recovery checks inspect the process status and reservations after completion.
const fs = require('node:fs'),
  { until } = require('../core/scheduler')
module.exports = async ({ n, fresh, check, variant }) => {
  const rounds = n === 11 ? 3 : n === 13 ? 10 : 1
  for (let k = 0; k < rounds; k++) {
    const r = await fresh({
      workers: n === 18 ? 1 : 3,
      capacity: 100,
      budget: n === 16 ? 4 : n === 23 ? 8 : 100,
    })
    const add = (type, p = {}, units = 1, hold = false) =>
      r.submit({ type, p, units, hold }, true)
    const hold = async (units) => {
      add('wait', { ms: 100 }, units, true)
      await until(() => r.events.some((e) => e.event === 'held'))
    }
    r.resume()
    if (n === 11 || n === 12) {
      check('Fresh counter', r.shared[0] === 0, r.shared[0])
      for (let i = 0; i < (n === 11 ? 10 : 30); i++)
        add(n === 11 ? 'cpu' : 'file', { n: 10000, parties: i < 3 ? 3 : 0 })
    } else if (n === 13) {
      for (const order of ['AB', 'BA']) add('locks', { order, parties: 2 })
    } else if ([14, 15, 24].includes(n)) {
      const pattern =
        n === 14
          ? [false]
          : n === 15
            ? [true, false]
            : Array(variant || 2)
                .fill([false, true, false])
                .flat()
      for (const fail of pattern) {
        add('child', { a: 7, b: 5, fail })
        await r.drain()
      }
      const pipes = r.events.filter((e) => e.event === 'pipe')
      check(
        'Pipe responses and status',
        pipes.length === pattern.length &&
          pipes.every(
            (e, i) =>
              e.child > 0 &&
              e.parent !== e.child &&
              (pattern[i]
                ? e.exit === 2 && r.jobs[i].state === 'Failed'
                : e.exit === 0 && e.reply === '12' && r.jobs[i].result === 12),
          ),
        pipes,
      )
    } else if (n === 16 || n === 23) {
      const limit = r.config.budget
      await hold(n === 16 ? 3 : 6)
      const j = add('wait', { ms: 100 }, n === 16 ? 2 : variant || 4),
        reject = add('wait', { ms: 100 }, limit + 1)
      check(
        'Budget admission',
        j.state === 'Queued' && reject.reason === 'Impossible request',
        { waiting: j.units, reject },
      )
      r.release()
      await r.drain()
      check(
        'Deferred job completed',
        j.started >= r.jobs[0].finished &&
          j.state === 'Completed' &&
          r.events.every(
            (e) => e.used == null || (e.used >= 0 && e.used <= limit),
          ),
        r.events.filter((e) => e.used != null).map((e) => e.used),
      )
    } else if (n === 18) {
      await hold(1)
      add('wait', { ms: 100 })
      add('wait', { ms: 100 })
      const stop = r.stop(),
        rejected = add('wait', { ms: 100 })
      r.release()
      await stop
      check(
        'Drain and join',
        rejected.reason === 'Stopping' &&
          r.jobs.length === 3 &&
          !r.busy &&
          r.workers.every((w) => w.state === 'Joined') &&
          r.events.at(-1).event === 'stopped',
        r.events.at(-1),
      )
    }
    await r.drain()
    check('No reservations', r.resources.used === 0, r.resources.used)
    if (![15, 24].includes(n))
      check(
        'All completed',
        r.jobs.every((j) => j.state === 'Completed'),
        r.jobs.length,
      )
    if (n <= 13)
      check(
        'Multiple workers',
        new Set(r.jobs.map((j) => j.worker)).size >= 2,
        [...new Set(r.jobs.map((j) => j.worker))],
      )
    if (n === 11) check('Final counter', r.shared[0] === 100000, r.shared[0])
    if (n === 12) {
      const rows = fs
        .readFileSync(r.dir + '/records.jsonl', 'utf8')
        .trim()
        .split('\n')
        .map((line) => JSON.parse(line))
      check(
        'File integrity',
        rows.length === 30 &&
          r.jobs.length === 30 &&
          r.jobs.every(
            (j) =>
              rows.filter((x) => x.id === j.id && x.text === 'OK').length === 1,
          ),
        rows,
      )
    }
    if (n === 13)
      check(
        'Ordered locks',
        r.jobs.length === 2 &&
          r.jobs.every(
            (j) =>
              r.events
                .filter(
                  (e) =>
                    e.id === j.id && ['acquire', 'release'].includes(e.event),
                )
                .map((e) => e.name)
                .join('') === 'ABBA',
          ) &&
          r.jobs.at(-1).finished - r.released < 5000 &&
          performance.now() - r.released < 5000,
        performance.now() - r.released,
      )
  }
}
