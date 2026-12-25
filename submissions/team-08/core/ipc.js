// spawnSync waits for a fixed child inside a worker, leaving HTTP responsive.
// The child's stdin/stdout pipes transfer data across independent address spaces.
const { spawnSync } = require('node:child_process')
module.exports = (p, log) => {
  const r = spawnSync(process.execPath, [require.resolve('../child/helper')], {
    input: JSON.stringify(p),
    encoding: 'utf8',
    timeout: 4000,
    killSignal: 'SIGKILL',
  })
  const info = {
    parent: process.pid,
    child: r.pid,
    reply: r.stdout || '',
    exit: r.status,
    signal: r.signal,
  }
  log('pipe', info)
  if (r.error) throw r.error
  if (r.status !== 0) throw Error('Child exit ' + r.status)
  if (r.stdout !== String(p.a + p.b)) throw Error('Invalid child response')
  return Number(r.stdout)
}
