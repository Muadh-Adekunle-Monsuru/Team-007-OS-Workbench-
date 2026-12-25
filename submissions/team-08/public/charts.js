// Bar lengths use the largest measured median in each comparison.
function charts() {
  $('charts').innerHTML = ['T17', 'T21', 'T22']
    .map((id) => {
      const r = latest(id)
      const heading =
        '<div class="row"><h2>' +
        id +
        ' · ' +
        cases.find((c) => c.id === id).name +
        '</h2>' +
        runButton(id) +
        '</div>'
      if (!r?.medians?.length)
        return '<article>' + heading + 'No measured runs yet.</article>'
      const max = Math.max(...r.medians.map((x) => x.throughput))
      const bars = r.medians
        .map(
          (x) =>
            '<div class="metric"><span>' +
            x.type +
            ' × ' +
            x.workers +
            '</span><i style="width:' +
            (x.throughput / max) * 55 +
            '%"></i>' +
            fmt(x.throughput) +
            ' jobs/s</div>',
        )
        .join('')
      const data = (rows) =>
        table(
          [
            'Workload',
            'Threads',
            'Trial',
            'Wall s',
            'Jobs/s',
            'Wait ms',
            'CPU ms',
          ],
          rows.map((x) => [
            x.type,
            x.workers,
            x.trial,
            x.elapsed.toFixed(4),
            fmt(x.throughput),
            fmt(x.meanWait),
            fmt(x.cpuMs),
          ]),
        )
      return (
        '<article>' +
        heading +
        status(r) +
        bars +
        '<div class="scroll">' +
        data(r.medians) +
        '</div><p>' +
        {
          T17: 'Overlapping timed waits reduce the number of waves. These measurements do not establish CPU speedup.',
          T21: 'With 12 waits, eight workers still require two waves. Only four workers can be busy in the second wave.',
          T22: 'CPU time sums all threads. The counter lock serializes increments. File jobs can block while the operating system flushes writes.',
        }[id] +
        '</p><details><summary>Raw trials · ' +
        r.raw.length +
        '</summary><div class="scroll">' +
        data(r.raw) +
        '</div></details></article>'
      )
    })
    .join('')
}

// The interval is assignment to completion as recorded by the scheduler.
// A separate lane per worker makes overlap and non-preemption visible.
function timeline(t) {
  const jobs = t.jobs.filter((j) => j.finished != null)
  if (!jobs.length) return ''
  const ids = [...new Set(jobs.map((j) => j.worker))]
  const start = Math.min(...jobs.map((j) => j.started))
  const span = Math.max(...jobs.map((j) => j.finished)) - start
  const pos = (x) => (100 * (x - start)) / span
  const lanes = ids
    .map((id, i) => {
      const bars = jobs
        .filter((j) => j.worker === id)
        .map((j) => {
          const label = esc(j.tag || '#' + j.arrival)
          const width = (100 * j.duration) / span
          return (
            '<div title="' +
            label +
            ' · ' +
            fmt(j.duration) +
            ' ms" style="left:' +
            pos(j.started) +
            '%;width:' +
            width +
            '%;background:' +
            (j.error
              ? 'var(--red)'
              : ['var(--mint)', 'var(--blue)', 'var(--gold)'][i % 3]) +
            '">' +
            (width > 6 ? label : '') +
            '</div>'
          )
        })
        .join('')
      return (
        '<div class="lane"><span>W' +
        id +
        '</span><div>' +
        bars +
        '</div></div>'
      )
    })
    .join('')
  return (
    '<div class="timing"><b>Peak ' +
    t.peak +
    ' / ' +
    t.config.workers +
    '</b> · ' +
    fmt(span) +
    ' ms · ' +
    t.rejections.length +
    ' rejected' +
    lanes +
    '</div>'
  )
}
