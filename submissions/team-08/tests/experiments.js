// Deliberate races and circular waits use disposable pools with bounded waits.
// Process samples are timestamped independently of the job dispatch history.
const monitor = require('../core/monitor'),
  { setTimeout: delay } = require('node:timers/promises')
module.exports = async ({ n, fresh, check, out, variant }) => {
  if (n === 25) {
    const r = await fresh({ workers: variant || 3, capacity: 100 }),
      sample = monitor()
    for (let i = 0; i < 90; i++) r.submit({ type: 'cpu', p: { n: 10000 } })
    await delay(40)
    out.samples = [sample('before')]
    r.resume()
    while (r.busy) {
      await delay(5)
      if (r.running) out.samples.push(sample('during'))
    }
    await delay(40)
    out.samples.push(sample('after'))
    check(
      '90 CPU jobs',
      r.jobs.length === 90 &&
        r.jobs.every((j) => j.state === 'Completed') &&
        r.shared[0] === 900000,
      r.shared[0],
    )
    check(
      'CPU and RSS samples',
      out.samples.length >= 3 &&
        out.samples.every((s) => Number.isFinite(s.cpu) && s.rss > 0),
      out.samples.length,
    )
    return
  }
  // E26: 20 forced deadlocks. Only the second job's timeout changes.
  if (n === 20 && /^\d+\/\d+ ms$/.test(variant)) {
    const ms = variant.match(/\d+/g).map(Number),
      trials = 20
    let bothGaveUp = 0,
      cycles = 0
    for (let i = 0; i < trials; i++) {
      const r = await fresh({ workers: 2 })
      ;['AB', 'BA'].forEach((order, k) =>
        r.submit(
          {
            type: 'locks',
            p: { order, unsafe: true, parties: 2, timeout: ms[k] },
          },
          true,
        ),
      )
      r.resume()
      await r.drain()
      if (r.events.some((e) => e.event === 'timeout')) cycles++
      if (r.jobs.every((j) => j.result === 'timeout')) bothGaveUp++
    }
    check('Timeout in every trial', cycles === trials, cycles + ' of ' + trials)
    check(
      'Trials where both gave up',
      true,
      bothGaveUp + ' of ' + trials + ' (' + (100 * bothGaveUp) / trials + '%)',
    )
    return
  }
  for (const safe of variant ? [variant === 'safe'] : [false, true]) {
    const r = await fresh({ workers: 2 })
    for (const order of ['AB', 'BA'])
      r.submit(
        n === 19
          ? { type: 'race', p: { protected: safe, n: 100, parties: 2 } }
          : { type: 'locks', p: { order, unsafe: !safe, parties: 2 } },
        true,
      )
    r.resume()
    await r.drain()
    check(
      'Both threads finish',
      r.jobs.every((j) => j.state === 'Completed'),
      r.jobs.map((j) => j.result),
    )
    if (n === 19)
      check(
        safe ? 'Locked' : 'Unlocked',
        safe ? r.shared[0] === 200 : r.shared[0] < 200,
        r.shared[0],
      )
    else
      check(
        safe ? 'Ordered completion' : 'Circular wait interrupted',
        safe
          ? r.jobs.every((j) => j.result === 'both')
          : r.events.some((e) => e.event === 'timeout'),
        r.jobs.map((j) => j.result),
      )
  }
}
