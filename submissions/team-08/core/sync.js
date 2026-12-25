// Atomics.wait sleeps on a memory word. Compare-and-exchange makes lock ownership exclusive.
// A generation counter permits repeated barrier rounds without mixing arrivals.
const words = (n) => new Int32Array(new SharedArrayBuffer(4 * n))
function release(a, i = 0) {
  Atomics.store(a, i, 0)
  Atomics.notify(a, i)
}
function lock(a, i, ms = 5000) {
  const end = performance.now() + ms
  while (Atomics.compareExchange(a, i, 0, 1) !== 0) {
    const left = end - performance.now()
    if (left <= 0 || Atomics.wait(a, i, 1, left) === 'timed-out') return false
  }
  return true
}
function barrier(a, i, count = 2) {
  const gen = Atomics.load(a, i + 1)
  if (Atomics.add(a, i, 1) + 1 === count) {
    Atomics.store(a, i, 0)
    Atomics.add(a, i + 1, 1)
    Atomics.notify(a, i + 1)
  } else if (Atomics.wait(a, i + 1, gen, 5000) === 'timed-out')
    throw Error('Barrier timeout')
}
module.exports = { words, release, lock, barrier }
