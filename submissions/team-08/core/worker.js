// A mailbox holds one assignment. The worker sleeps in the OS until notified.
// Messages carry completion and trace records back to the sole queue owner.
const {
  workerData: { port, signal },
  receiveMessageOnPort,
} = require('node:worker_threads')
const execute = require('./jobs')
for (;;) {
  port.postMessage({ event: 'blocking' })
  const wake = Atomics.wait(signal, 0, 0)
  Atomics.store(signal, 0, 0)
  const job = receiveMessageOnPort(port).message
  if (job === 'stop') break
  const log = (event, detail = {}) =>
    port.postMessage({ event, detail, id: job.id, at: performance.now() })
  log('wake', { wake })
  try {
    log('done', { result: execute(job, log) })
  } catch (e) {
    log('done', { error: e.message })
  }
}
port.close()
