// Reserve capacity before dispatch and return it on every terminal path.
// An impossible request is rejected immediately so it cannot block the queue.
module.exports = class Budget {
  constructor(limit) {
    this.limit = limit
    this.used = 0
  }
  fits(n) {
    return this.used + n <= this.limit
  }
  change(delta) {
    this.used += delta
    if (this.used < 0 || this.used > this.limit)
      throw Error('Resource invariant violated')
  }
}
