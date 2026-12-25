// Append-only attempts reference individual trace files by run ID.
// CSV quotes structured cells so nested observations survive a round trip.
const fs = require('node:fs')
exports.history = () =>
  fs.existsSync('evidence/local/results.jsonl')
    ? fs
        .readFileSync('evidence/local/results.jsonl', 'utf8')
        .trim()
        .split('\n')
        .filter(Boolean)
        .map((x) => JSON.parse(x))
    : []
exports.csv = (rows, keys) =>
  [
    keys.join(','),
    ...rows.map((r) =>
      keys
        .map(
          (k) =>
            '"' +
            String(
              typeof r[k] === 'object' ? JSON.stringify(r[k]) : (r[k] ?? ''),
            ).replaceAll('"', '""') +
            '"',
        )
        .join(','),
    ),
  ].join('\r\n')
exports.make = (path, rows) => {
  if (path === 'results.csv')
    return exports.csv(rows, [
      'id',
      'time',
      'variant',
      'settings',
      'input',
      'expected',
      'observed',
      'pass',
      'traces',
    ])
  if (path === 'benchmarks.csv')
    return exports.csv(
      rows.flatMap((r) =>
        [...(r.raw || []), ...(r.medians || [])].map((x) => ({
          ...x,
          id: r.id,
          time: r.time,
          variant: r.variant,
        })),
      ),
      [
        'id',
        'time',
        'variant',
        'type',
        'workers',
        'trial',
        'elapsed',
        'throughput',
        'meanWait',
        'cpuMs',
        'trace',
      ],
    )
  if (path === 'traces.json')
    return JSON.stringify(
      rows.flatMap((r) =>
        r.traces.map((id) =>
          JSON.parse(fs.readFileSync('evidence/local/' + id + '.json')),
        ),
      ),
    )
  if (path === 'results.json') return JSON.stringify(rows)
  if (/^experiment\/T\d\d$/.test(path))
    return JSON.stringify(rows.filter((x) => x.id === path.split('/')[1]))
  throw Error('Unknown export')
}
