// Process CPU deltas include all threads. One saturated core represents 100%.
// RSS counts resident pages and is independent of the logical resource budget.
module.exports = function monitor() {
  let cpu = process.cpuUsage(),
    t = performance.now()
  return (phase) => {
    const now = performance.now(),
      next = process.cpuUsage()
    const v = {
      phase,
      time: new Date().toISOString(),
      at: now,
      cpu:
        (next.user - cpu.user + (next.system - cpu.system)) / (10 * (now - t)),
      rss: process.memoryUsage.rss() / 1048576,
    }
    cpu = next
    t = now
    return v
  }
}
