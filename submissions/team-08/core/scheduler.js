// Only the main thread mutates the waiting queue, so admission and dispatch are serialized.
// Running assignments stay with their worker until completion, including in priority mode.
const pool = require('./pool'),
  Budget = require('./resources'),
  storage = require('./storage'),
  trace = require('./trace')
const { words, release } = require('./sync')
const { setTimeout: delay } = require('node:timers/promises')
const defaults = { workers: 1, capacity: 20, policy: 'FCFS', budget: 100 }
const valid = (v, max, min = 1) => Number.isInteger(v) && v >= min && v <= max
function config(c) {
  const { workers, capacity, policy, budget } = { ...defaults, ...c }
  const v = { workers, capacity, policy, budget }
  if (
    !valid(v.workers, 8) ||
    !valid(v.capacity, 500) ||
    !valid(v.budget, 1024) ||
    !['FCFS', 'Priority'].includes(v.policy)
  )
    throw Error('Invalid settings')
  return v
}
async function until(fn, ms = 15000) {
  const end = performance.now() + ms
  while (!fn()) {
    if (performance.now() > end) throw Error('Timed out waiting for condition')
    await delay(4)
  }
}
class Run {
  constructor(c = {}) {
    this.config = config(c)
    this.dir = storage.dir()
    this.id = this.dir.split('/').pop()
    this.shared = words(10)
    this.resources = new Budget(this.config.budget)
    this.jobs = []
    this.queue = []
    this.events = []
    this.rejections = []
    this.gates = new Map()
    this.waiters = []
    this.running = 0
    this.peak = 0
    this.paused = true
    this.stopping = false
    this.stopped = false
    this.workers = Array.from({ length: this.config.workers }, (_, i) =>
      pool.create(this, i),
    )
    this.log('created', this.config)
  }
  log(event, data) {
    return trace(this, event, data)
  }
  get busy() {
    return this.queue.length + this.running
  }
  async ready() {
    await until(() => this.workers.every((w) => w.state === 'Idle'))
  }
  resume() {
    this.paused = false
    this.released = this.log('resume').at
    this.dispatch()
  }
  release() {
    if (!this.gates.size) return
    for (const g of this.gates.values()) release(g)
    this.gates.clear()
    this.log('gate released')
  }
  submit(input = {}, internal = false) {
    const { type, priority = 1, units = 1, tag = '', hold = false } = input
    const raw = input.p || {},
      p = internal ? raw : {}
    if (!internal) {
      if (type === 'wait') p.ms = raw.ms
      if (type === 'cpu') p.n = raw.n
      if (type === 'child') Object.assign(p, { a: raw.a, b: raw.b })
    }
    const reject = (reason) => {
      const r = this.log('rejected', { reason, type, tag, units, priority, p })
      this.rejections.push(r)
      return r
    }
    if (this.stopping) return reject('Stopping')
    if (
      !(
        internal
          ? ['cpu', 'wait', 'file', 'child', 'io', 'locks', 'race']
          : ['cpu', 'wait', 'file', 'child']
      ).includes(type)
    )
      return reject('Unknown job type')
    if (
      typeof tag !== 'string' ||
      tag.length > 80 ||
      !valid(priority, 999, 0) ||
      !valid(units, 1024 * 1024)
    )
      return reject('Invalid parameters')
    if (type === 'wait' && !valid(p.ms, 10000, 0))
      return reject('Wait must be 0–10000 ms')
    if (type === 'cpu' && !valid(p.n, 1000000))
      return reject('Invalid increments')
    if (type === 'child' && ![p.a, p.b].every((n) => valid(n, 1e9, -1e9)))
      return reject('Invalid integers')
    if (units > this.config.budget) return reject('Impossible request')
    if (this.queue.length >= this.config.capacity) return reject('Queue full')
    const id = this.id + '-' + (this.jobs.length + 1)
    const j = {
      id,
      type,
      priority,
      units,
      tag,
      p,
      state: 'Queued',
      arrival: this.jobs.length + 1,
    }
    if (hold && internal) {
      const g = words(1)
      g[0] = 1
      this.gates.set(id, g)
    }
    j.submitted = this.log('Queued', { id, tag, type, priority, units, p }).at
    this.jobs.push(j)
    this.queue.push(j)
    if (this.config.policy === 'Priority')
      this.queue.sort(
        (a, b) => a.priority - b.priority || a.arrival - b.arrival,
      )
    this.dispatch()
    return j
  }
  dispatch() {
    if (this.paused) return
    while (this.queue.length) {
      const w = this.workers.find((w) => w.state === 'Idle'),
        j = this.queue[0]
      if (!w || !this.resources.fits(j.units)) return
      this.queue.shift()
      this.resources.change(j.units)
      w.state = 'Running'
      w.job = j
      this.peak = Math.max(this.peak, ++this.running)
      j.worker = w.id
      j.state = 'Running'
      j.started = this.log('Running', {
        id: j.id,
        worker: w.id,
        priority: j.priority,
        tag: j.tag,
        used: this.resources.used,
        running: this.running,
      }).at
      j.wait = j.started - j.submitted
      w.send({
        id: j.id,
        type: j.type,
        p: j.p,
        dir: this.dir,
        shared: this.shared,
        gate: this.gates.get(j.id),
      })
    }
  }
  finish(w, detail, workerEnd) {
    const j = w.job
    w.job = null
    if (w.state !== 'Joined') w.state = 'Returning'
    this.running--
    this.resources.change(-j.units)
    Object.assign(j, detail)
    j.state = j.error ? 'Failed' : 'Completed'
    j.finished = this.log(j.state, {
      id: j.id,
      worker: w.id,
      used: this.resources.used,
      running: this.running,
      workerEnd,
      ...detail,
    }).at
    j.duration = j.finished - j.started
    if (!this.busy) for (const wake of this.waiters.splice(0)) wake()
    this.dispatch()
  }
  async drain() {
    if (!this.busy) return
    await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(Error('Run timeout')), 60000)
      this.waiters.push(() => {
        clearTimeout(timeout)
        resolve()
      })
    })
  }
  async stop() {
    if (this.closing) return this.closing
    this.stopping = true
    this.log('stopping')
    if (this.paused) this.resume()
    this.closing = (async () => {
      while (
        this.busy ||
        this.workers.some((w) => !['Idle', 'Joined'].includes(w.state))
      )
        await delay(5)
      for (const w of this.workers)
        if (w.state === 'Idle') {
          w.state = 'Stopping'
          w.send('stop')
        }
      await Promise.all(this.workers.map((w) => w.join))
      this.stopped = true
      this.log('stopped', {
        waiting: this.queue.length,
        running: this.running,
        used: this.resources.used,
      })
    })()
    return this.closing
  }
  snapshot() {
    const completed = this.jobs.filter((j) => j.state === 'Completed'),
      last = this.events.findLast((e) => e.event === 'Completed')
    const start = this.events.find((e) => e.event === 'Running')?.at
    return {
      id: this.id,
      config: this.config,
      workers: this.workers.map((w) => ({
        id: w.id,
        state: w.state,
        job: w.job?.id,
      })),
      queue: this.queue.map((j) => j.id),
      jobs: this.jobs,
      rejections: this.rejections,
      events: this.events.slice(-250),
      running: this.running,
      peak: this.peak,
      paused: this.paused,
      stopped: this.stopped,
      stopping: this.stopping,
      used: this.resources.used,
      counter: Atomics.load(this.shared, 0),
      throughput:
        completed.length && start
          ? (1000 * completed.length) / (last.at - start)
          : null,
    }
  }
}
module.exports = { Run, until, config }
