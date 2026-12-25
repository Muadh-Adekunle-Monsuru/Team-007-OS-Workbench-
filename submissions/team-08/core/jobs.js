// Reads and writes in a critical section must be indivisible to other workers.
// Only isolated experiments deliberately separate the operations or invert lock order.
const { barrier, lock, release } = require('./sync'),
  storage = require('./storage'),
  pipe = require('./ipc')
const sleep = (ms) =>
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms)
module.exports = ({ id, type, p, dir, shared: s, gate }, log) => {
  if (gate) {
    log('held')
    if (Atomics.wait(gate, 0, 1, 30000) === 'timed-out')
      throw Error('Gate timeout')
  }
  if (p.parties) barrier(s, 5, p.parties)
  switch (type) {
    case 'wait':
      sleep(p.ms)
      return p.ms
    case 'child':
      return pipe(p, log)
    case 'io':
      return storage.io(dir, id)
    case 'file':
      if (!lock(s, 1)) throw Error('File lock timeout')
      try {
        storage.append(dir, id)
        return 'OK'
      } finally {
        release(s, 1)
      }
    case 'cpu':
    case 'race':
      // E26: count privately, then publish the total under one lock.
      if (type === 'cpu' && p.lockOnce) {
        let local = 0
        for (let i = 0; i < p.n; i++) local++
        if (!lock(s, 2)) throw Error('Counter lock timeout')
        try {
          Atomics.store(s, 0, Atomics.load(s, 0) + local)
        } finally {
          release(s, 2)
        }
        return p.n
      }
      for (let i = 0; i < p.n; i++) {
        if (type === 'race' && !p.protected) {
          const old = Atomics.load(s, 0)
          barrier(s, 7)
          Atomics.store(s, 0, old + 1)
          barrier(s, 7)
        } else {
          if (!lock(s, 2)) throw Error('Counter lock timeout')
          try {
            Atomics.store(s, 0, Atomics.load(s, 0) + 1)
          } finally {
            release(s, 2)
          }
        }
      }
      return p.n
    case 'locks': {
      const order = p.unsafe ? p.order : 'AB',
        held = []
      try {
        for (const name of order) {
          const i = name === 'A' ? 3 : 4
          log('request', { name, requested: p.order })
          if (!lock(s, i, p.unsafe ? p.timeout || 200 : 4000)) {
            log('timeout', { name, ms: p.timeout || 200 })
            return 'timeout'
          }
          held.push(name)
          log('acquire', { name })
          if (p.unsafe && held.length === 1) barrier(s, 7)
        }
        sleep(50)
        return 'both'
      } finally {
        for (const name of held.reverse()) {
          release(s, name === 'A' ? 3 : 4)
          log('release', { name })
        }
      }
    }
    default:
      throw Error('Unknown job')
  }
}
