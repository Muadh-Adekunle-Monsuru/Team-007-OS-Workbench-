// Each run owns a fresh directory. File descriptors are closed even on I/O errors.
// fsync requests a flush before the worker verifies the bytes it wrote.
const fs = require('node:fs'),
  path = require('node:path')
exports.dir = () => fs.mkdtempSync(path.join(__dirname, '../runtime/run-'))
exports.append = (dir, id) =>
  fs.appendFileSync(
    path.join(dir, 'records.jsonl'),
    JSON.stringify({ id, text: 'OK' }) + '\n',
  )
exports.io = (dir, id) => {
  const fd = fs.openSync(path.join(dir, id + '.bin'), 'w+')
  try {
    const b = Buffer.alloc(4096),
      out = Buffer.alloc(4096)
    for (let i = 0; i < 12; i++) {
      b.fill(i + 1)
      if (fs.writeSync(fd, b, 0, b.length, 0) !== 4096)
        throw Error('Short write')
      fs.fsyncSync(fd)
      if (fs.readSync(fd, out, 0, 4096, 0) !== 4096 || !b.equals(out))
        throw Error('Readback mismatch')
    }
    return 12
  } finally {
    fs.closeSync(fd)
  }
}
