// Gates make queue ordering reproducible without changing the scheduling policy.
// Two independent HTTP clients exercise concurrent admission through the real API.
const { until } = require('../core/scheduler'),
  { setTimeout: delay } = require('node:timers/promises')
module.exports = async ({ n, fresh, check, clients }) => {
  const r = await fresh({
    workers: n === 5 ? 3 : 1,
    capacity: n === 6 ? 2 : n === 8 ? 100 : 20,
    policy: n === 10 ? 'Priority' : 'FCFS',
  })
  const wait = (ms = 100, tag = '', priority = 1, hold = false) =>
    r.submit({ type: 'wait', p: { ms }, tag, priority, hold }, true)
  const held = () => until(() => r.events.some((e) => e.event === 'held'))
  const order = () =>
    r.events
      .filter((e) => e.event === 'Running')
      .map((e) => e.tag)
      .join('')
  let before
  if (n !== 9) r.resume()
  switch (n) {
    case 1:
      wait(250)
      break
    case 2:
      wait(-1)
      wait()
      break
    case 3:
      for (let i = 0; i < 20; i++) wait(50)
      break
    case 4:
    case 5:
      for (let i = 0; i < 6; i++) wait(300)
      break
    case 6:
      wait(100, 'A', 1, true)
      await held()
      wait()
      wait()
      wait()
      before = r.queue.length
      r.release()
      break
    case 7:
      await delay(3000)
      wait()
      break
    case 8:
      await clients()
      break
    case 9:
      wait(100, 'A', 3)
      wait(100, 'B', 1)
      wait(100, 'C', 2)
      r.resume()
      break
    case 10:
      wait(100, 'A', 3, true)
      await held()
      wait(100, 'B', 2)
      wait(100, 'C')
      wait(100, 'D')
      before = r.running === 1 && r.queue.length === 3
      r.release()
  }
  await r.drain()
  const jobs = r.jobs,
    count = jobs.length,
    first = jobs[0],
    ok = jobs.every(
      (j) =>
        j.state === 'Completed' &&
        j.submitted <= j.started &&
        j.started <= j.finished &&
        r.events.filter(
          (e) => e.id === j.id && ['Completed', 'Failed'].includes(e.event),
        ).length === 1,
    )
  check('Completed exactly once', ok && count > 0, count)
  switch (n) {
    case 1:
      check(
        'Lifecycle',
        count === 1 &&
          r.events
            .filter((e) => e.id === first.id)
            .map((e) => e.event)
            .join() === 'Queued,Running,wake,Completed',
        first,
      )
      break
    case 2:
      check(
        'Invalid wait rejected',
        count === 1 &&
          first.p.ms === 100 &&
          r.rejections.length === 1 &&
          r.rejections[0].p.ms === -1,
        r.rejections,
      )
      break
    case 3:
      check(
        'Distinct IDs',
        count === 20 && new Set(jobs.map((j) => j.id)).size === 20,
        count,
      )
      break
    case 4:
    case 5:
      check(
        'Peak concurrency',
        count === 6 &&
          r.peak === r.config.workers &&
          (n === 5 ||
            jobs.every((j, i) => !i || j.started >= jobs[i - 1].finished)),
        r.peak,
      )
      break
    case 6:
      check(
        'Waiting slots',
        before === 2 &&
          count === 3 &&
          r.rejections.length === 1 &&
          r.rejections[0].reason === 'Queue full',
        { before, rejected: r.rejections },
      )
      break
    case 7: {
      const a = r.events.find((e) => e.event === 'blocking'),
        b = r.events.find((e) => e.event === 'wake')
      check('Blocked then notified', b?.wake === 'ok' && b.at - a.at >= 2990, {
        blockedMs: b.at - a.at,
        wake: b.wake,
      })
      break
    }
    case 8: {
      const tags = new Set(jobs.map((j) => j.tag))
      check(
        'All client tags',
        count === 100 &&
          ['A', 'B'].every((k) =>
            Array.from({ length: 50 }, (_, i) => tags.has(k + i)).every(
              Boolean,
            ),
          ),
        [...tags],
      )
      break
    }
    case 9:
      check('FCFS', order() === 'ABC', order())
      break
    case 10:
      check(
        'Non-preemptive stable priority',
        before && order() === 'ACDB' && jobs[2].started >= first.finished,
        order(),
      )
  }
}
