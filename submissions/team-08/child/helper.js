// This process reads one request from stdin and sends the answer over stdout.
// The parent observes the kernel-assigned exit status even on failure.
const { a, b, fail } = JSON.parse(require('node:fs').readFileSync(0, 'utf8'))
if (fail) process.exitCode = 2
else process.stdout.write(String(a + b))
