// Worker threads reuse their OS execution contexts across jobs.
// Each worker announces readiness before dispatch and exits through a joined stop.
const { Worker, MessageChannel } = require('node:worker_threads'),
  { words } = require('./sync')
exports.create = (run, num) => {
  const { port1: port, port2 } = new MessageChannel(),
    signal = words(1)
  const thread = new Worker(require.resolve('./worker'), {
    workerData: { port: port2, signal },
    transferList: [port2],
  })
  const w = {
    id: thread.threadId,
    state: 'Starting',
    send(job) {
      port.postMessage(job)
      Atomics.store(signal, 0, 1)
      Atomics.notify(signal, 0)
    },
  }
  w.join = new Promise((resolve) =>
    thread.once('exit', (code) => {
      const unexpected = w.state !== 'Stopping'
      w.state = 'Joined'
      port.close()
      if (unexpected) {
        if (w.job) run.finish(w, { error: w.error || 'Worker exited ' + code })
        run.log('worker error', {
          worker: w.id,
          error: w.error || String(code),
        })
        if (!run.stopping || run.queue.length)
          run.workers[num] = exports.create(run, num)
      }
      run.log('joined', { worker: w.id, code })
      resolve()
    }),
  )
  thread.on('error', (e) => (w.error = e.message))
  port.on('message', (m) => {
    if (m.event === 'blocking') {
      w.state = 'Idle'
      run.log('blocking', { worker: w.id })
      run.dispatch()
    } else if (m.event === 'done') run.finish(w, m.detail, m.at)
    else
      run.log(m.event, { worker: w.id, id: m.id, ...m.detail, workerAt: m.at })
  })
  return w
}
