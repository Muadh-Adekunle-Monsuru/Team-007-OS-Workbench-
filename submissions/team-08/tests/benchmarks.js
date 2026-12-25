// Measure from gate release to last completion, excluding thread creation.
// CPU time adds work across threads while wall time includes blocking.
const median = (xs) => [...xs].sort((a, b) => a - b)[1]
module.exports = async ({ n, fresh, check, out, variant }) => {
  out.raw = []
  out.medians = []
  // E26: same 12 jobs, 4 workers and total. Only the lock frequency changes.
  if (n === 22 && String(variant).startsWith('lock ')) {
    const rows = []
    for (let trial = 1; trial <= 15; trial++) {
      const r = await fresh({ workers: 4, capacity: 100 })
      for (let i = 0; i < 12; i++)
        r.submit(
          {
            type: 'cpu',
            p: { n: 10000, lockOnce: variant === 'lock once per job' },
          },
          true,
        )
      const cpu = process.cpuUsage()
      r.resume()
      await r.drain()
      const usage = process.cpuUsage(cpu),
        elapsed =
          (Math.max(...r.jobs.map((j) => j.finished)) - r.released) / 1000
      const row = {
        type: variant,
        workers: 4,
        trial,
        elapsed,
        throughput: 12 / elapsed,
        meanWait: r.jobs.reduce((s, j) => s + j.started - r.released, 0) / 12,
        cpuMs: (usage.system + usage.user) / 1000,
        trace: r.id,
      }
      rows.push(row)
      out.raw.push(row)
      if (r.shared[0] !== 120000) check('Total is 120000', false, r.shared[0])
    }
    const mid = (k) => rows.map((r) => r[k]).sort((a, b) => a - b)[7]
    check('Total is 120000 in every trial', out.pass, rows.length + ' trials')
    check('Median CPU time', true, mid('cpuMs').toFixed(1) + ' ms')
    check('Median elapsed', true, (mid('elapsed') * 1000).toFixed(1) + ' ms')
    return
  }
  for (const type of n === 22
    ? variant
      ? [variant]
      : ['cpu', 'io']
    : ['wait']) {
    for (const workers of n === 22
      ? [1, 4]
      : variant
        ? [variant]
        : n === 17
          ? [1, 2, 4]
          : [1, 2, 4, 8]) {
      const rows = []
      for (let trial = 1; trial <= 3; trial++) {
        const r = await fresh({ workers, capacity: 100 })
        for (let i = 0; i < 12; i++)
          r.submit(
            {
              type,
              p:
                type === 'cpu'
                  ? { n: 10000 }
                  : type === 'wait'
                    ? { ms: 250 }
                    : {},
            },
            true,
          )
        const cpu = process.cpuUsage()
        r.resume()
        await r.drain()
        const elapsed =
          (Math.max(...r.jobs.map((j) => j.finished)) - r.released) / 1000
        const usage = process.cpuUsage(cpu)
        const row = {
          type,
          workers,
          trial,
          elapsed,
          throughput: 12 / elapsed,
          meanWait: r.jobs.reduce((s, j) => s + j.started - r.released, 0) / 12,
          cpuMs: (usage.system + usage.user) / 1000,
          trace: r.id,
        }
        rows.push(row)
        out.raw.push(row)
        check(
          '12 completed',
          r.jobs.length === 12 &&
            r.jobs.every((j) => j.state === 'Completed') &&
            elapsed > 0 &&
            (type !== 'cpu' || r.shared[0] === 120000),
          row,
        )
      }
      const summary = { type, workers, trial: 'median' }
      for (const key of ['elapsed', 'throughput', 'meanWait', 'cpuMs'])
        summary[key] = median(rows.map((r) => r[key]))
      out.medians.push(summary)
    }
  }
}
