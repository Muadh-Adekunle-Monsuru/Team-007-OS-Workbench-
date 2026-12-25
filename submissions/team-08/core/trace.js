// A monotonic timestamp orders scheduling events independently of clock adjustments.
// Each run also records wall time for matching traces with exported results.
module.exports = (run, event, data = {}) => {
  const entry = {
    seq: run.events.length + 1,
    time: new Date().toISOString(),
    at: performance.now(),
    event,
    ...data,
  }
  run.events.push(entry)
  return entry
}
