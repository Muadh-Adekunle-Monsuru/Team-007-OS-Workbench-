// The HTTP event loop serializes admission. SSE sends snapshots without blocking workers.
// Only loopback clients may control execution. No command or file path comes from a job.
const http = require('node:http'),
  fs = require('node:fs'),
  crypto = require('node:crypto')
process.chdir(__dirname)
for (const path of ['runtime', 'evidence/local'])
  fs.mkdirSync(path, { recursive: true })
const { Run, config } = require('./core/scheduler'),
  runner = require('./tests/runner'),
  exp = require('./core/export')
const port = Number(process.env.PORT || 3000),
  url = 'http://127.0.0.1:' + port,
  key = crypto.randomUUID()
const app = {
  results: exp.history(),
  busy: false,
  run: new Run({ workers: 3 }),
  active: null,
  error: null,
}
app.clients = () =>
  Promise.all(
    ['A', 'B'].map(async (prefix) => {
      for (let i = 0; i < 50; i++) {
        const res = await fetch(url + '/api/jobs', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Test': key },
          body: JSON.stringify({
            type: 'wait',
            tag: prefix + i,
            p: { ms: 10 },
          }),
        })
        if (!(await res.json()).id) throw Error('Client submission failed')
      }
    }),
  )
const streams = new Set(),
  files = {
    '/': 'index.html',
    '/styles.css': 'styles.css',
    '/app.js': 'app.js',
    '/charts.js': 'charts.js',
  }
function state() {
  return {
    ...app.run.snapshot(),
    busy: app.busy,
    active: app.active?.id,
    round: app.active?.settings.length,
    error: app.error,
    attempts: app.results.length,
    last: app.results.at(-1)?.id,
  }
}
setInterval(() => {
  if (streams.size) {
    const message = 'data: ' + JSON.stringify(state()) + '\n\n'
    for (const res of streams) if (!res.writableNeedDrain) res.write(message)
  }
}, 200).unref()
async function replace(c) {
  await app.run.stop()
  app.run = new Run(c)
  await app.run.ready()
  app.run.resume()
}
function task(fn) {
  app.busy = true
  app.error = null
  return fn()
    .catch((e) => {
      app.error = e.message
      console.error(e)
    })
    .finally(() => {
      app.busy = false
      app.active = null
    })
}
const server = http.createServer(async (req, res) => {
  const send = (v, status = 200, type = 'application/json') => {
    res.writeHead(status, {
      'Content-Type': type,
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    })
    res.end(typeof v === 'string' ? v : JSON.stringify(v))
  }
  try {
    if (
      !['localhost:' + port, '127.0.0.1:' + port].includes(req.headers.host) ||
      (req.headers.origin &&
        req.headers.origin !== 'http://' + req.headers.host)
    )
      return send({ error: 'Local access only' }, 403)
    const path = req.url.split('?')[0],
      r = app.run
    if (req.method === 'GET') {
      if (Object.hasOwn(files, path))
        return send(
          fs.readFileSync('public/' + files[path], 'utf8'),
          200,
          path.endsWith('.js')
            ? 'text/javascript'
            : path.endsWith('.css')
              ? 'text/css'
              : 'text/html; charset=utf-8',
        )
      if (path === '/api/events') {
        res.writeHead(200, {
          'Content-Type': 'text/event-stream',
          'Cache-Control': 'no-cache',
        })
        streams.add(res)
        res.on('close', () => streams.delete(res))
        return
      }
      if (path === '/api/state') return send(state())
      if (path === '/api/tests') return send(runner.cases)
      if (path === '/api/tests/results') return send(app.results)
      if (path === '/api/benchmarks')
        return send(app.results.filter((x) => x.raw))
      if (path === '/api/metrics')
        return send({
          cpu: process.cpuUsage(),
          rss: process.memoryUsage.rss(),
          time: Date.now(),
        })
      if (path.startsWith('/api/export/')) {
        const data = exp.make(path.slice(12), app.results)
        res.setHeader(
          'Content-Disposition',
          'attachment; filename="' +
            path.split('/').pop() +
            (path.includes('.') ? '' : '.json') +
            '"',
        )
        return send(
          data,
          200,
          path.endsWith('.csv') ? 'text/csv' : 'application/json',
        )
      }
      if (/^\/api\/trace\/run-[a-zA-Z0-9_-]+$/.test(path))
        return send(
          fs.readFileSync(
            'evidence/local/' + path.split('/').pop() + '.json',
            'utf8',
          ),
        )
      if (path.startsWith('/api/jobs/'))
        return send(r.jobs.find((j) => j.id === path.split('/').pop()) || null)
      if (
        [
          '/api/config',
          '/api/jobs',
          '/api/workers',
          '/api/rejections',
        ].includes(path)
      )
        return send(r.snapshot()[path.slice(5)])
      return send({ error: 'Unknown route' }, 404)
    }
    if (
      !['POST', 'PUT'].includes(req.method) ||
      !req.headers['content-type']?.startsWith('application/json')
    )
      return send({ error: 'JSON required' }, 415)
    let body = ''
    for await (const chunk of req) {
      body += chunk
      if (body.length > 65536) throw Error('Request too large')
    }
    const b = JSON.parse(body || '{}')
    if (
      r !== app.run ||
      (app.busy &&
        !(
          path === '/api/jobs' &&
          req.headers['x-test'] === key &&
          app.active?.id === 'T08'
        ))
    )
      return send({ error: 'Run in progress' }, 409)
    if (path === '/api/jobs') return send(r.submit(b))
    if (path === '/api/jobs/batch' && Array.isArray(b) && b.length <= 100)
      return send(b.map((x) => r.submit(x)))
    if (path === '/api/control/pause') {
      r.paused = true
      r.log('paused')
      return send({ ok: true })
    }
    if (path === '/api/control/resume') {
      r.resume()
      return send({ ok: true })
    }
    if (path === '/api/control/release') {
      r.release()
      return send({ ok: true })
    }
    if (path === '/api/control/stop') {
      r.release()
      task(() => r.stop())
      return send({ ok: true }, 202)
    }
    if (r.busy) return send({ error: 'Finish accepted work first' }, 409)
    if (
      ['/api/config', '/api/control/start', '/api/control/reset'].includes(path)
    ) {
      const c = path === '/api/config' ? config(b) : r.config
      await task(() => replace(c))
      return send(app.error ? { error: app.error } : { ok: true })
    }
    const experiment = path === '/api/experiments/run'
    const ids =
      path === '/api/tests/run-all'
        ? runner.cases.map((c) => c.id)
        : path === '/api/tests/retry'
          ? [
              ...new Set(
                app.results.filter((x) => !x.variant).map((x) => x.id),
              ),
            ].filter(
              (id) =>
                !app.results.findLast((x) => x.id === id && !x.variant).pass,
            )
          : [
              experiment
                ? b.id
                : path.match(/^\/api\/tests\/(T\d\d)\/run$/)?.[1],
            ]
    const list = ids.map((id) => runner.cases.find((c) => c.id === id))
    if (
      !list.length ||
      list.some((c) => !c) ||
      (experiment && !list[0].factors?.includes(b.variant))
    )
      throw Error('No matching case or factor')
    task(async () => {
      await r.stop()
      for (const item of list)
        await runner.run(app, item, experiment ? b.variant : undefined)
      if (list.at(-1).id !== 'T18') await replace(r.config)
    })
    return send({ ids }, 202)
  } catch (e) {
    send({ error: e.message }, 400)
  }
})
server.on('error', async (e) => {
  console.error('Local server unavailable:', e.message)
  await app.run.stop()
  process.exitCode = 1
})
app.run.ready().then(() => {
  app.run.resume()
  server.listen(port, '127.0.0.1', () => console.log(url))
})
for (const sig of ['SIGINT', 'SIGTERM'])
  process.once(sig, async () => {
    while (app.busy) await new Promise((resolve) => setTimeout(resolve, 100))
    server.close()
    for (const s of streams) s.end()
    app.run.release()
    await app.run.stop()
    server.closeAllConnections()
  })
