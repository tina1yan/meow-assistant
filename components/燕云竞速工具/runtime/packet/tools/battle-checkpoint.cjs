'use strict'
const fs = require('node:fs'), path = require('node:path')
const { COUNTER_SUMMARY } = require('./battle-ledgers.cjs')
const LEDGERS = ['damage-events', 'buff-events', 'action-events', 'sync-events', 'encounter-events', 'timer-events', 'settlement-details', 'statistics']

// Run on the decoder event loop: flush complete frames, then publish immutable
// metadata and byte boundaries. Appends after this point belong to a later view.
class BattleCheckpoint {
  constructor(root, source, ledger, battleLedgers = null) { this.battleLedgers = battleLedgers; this.root = root; this.source = source; this.ledger = ledger; this.last = null }
  poll() {
    const request = path.join(this.root, 'checkpoint-request.json')
    if (!fs.existsSync(request)) return
    let value
    try {
      if (fs.lstatSync(request).isSymbolicLink() || fs.statSync(request).size > 4096) throw Error('Invalid checkpoint request')
      value = JSON.parse(fs.readFileSync(request, 'utf8'))
      if (value.schema !== 'yylogs.packet-checkpoint-request/1' || !/^[a-f0-9]{32}$/.test(value.token) ||
          !Array.isArray(value.battles) || !value.battles.length || value.battles.length > 32 ||
          value.battles.some(id => typeof id !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(id))) throw Error('Invalid checkpoint request')
    } catch { return }
    if (value.token === this.last) return
    const result = { schema: 'yylogs.packet-checkpoint/1', token: value.token, session: this.source.sessionId,
      observedAt: new Date().toISOString(), battles: [], files: {}, identities: [] }
    try {
      this.ledger.flush()
      const identities = path.join(this.root, 'identities.json')
      if (fs.existsSync(identities)) {
        if (fs.lstatSync(identities).isSymbolicLink() || fs.statSync(identities).size > 1024 * 1024) throw Error('Invalid identity snapshot')
        const names = JSON.parse(fs.readFileSync(identities, 'utf8'))
        if (names.source?.sessionId === this.source.sessionId) result.identities = names.names || []
      }
      for (const id of value.battles) {
        const file = path.join(this.root, 'battles', id, 'battle.json')
        if (fs.lstatSync(file).isSymbolicLink() || fs.statSync(file).size > 1024 * 1024) throw Error('Invalid battle archive')
        const text = fs.readFileSync(file, 'utf8'), battle = JSON.parse(text)
        const partial = battle.status === 'interrupted' && battle.statistics?.battleTimer?.phase === 'interrupted' &&
          battle.clock?.endReason !== 'capture-stopped'
        const complete = battle.status === 'ended' && ['server-battle-state', 'server-dungeon-finish', 'server-duration', COUNTER_SUMMARY].includes(battle.clock?.endReason)
        if (battle.id !== id || battle.source?.sessionId !== this.source.sessionId || !(complete || partial) || !battle.clock?.endObservedAt) throw Error('Battle is not complete or a bounded partial encounter')
        if (this.battleLedgers) {
          this.battleLedgers.seal(id)
          const files = {}, events = path.join(this.root, 'battles', id, 'events')
          for (const name of LEDGERS) for (const suffix of ['.jsonl', '.jsonl.ylz']) {
            const event = path.join(events, name + suffix)
            if (fs.existsSync(event)) {
              if (fs.lstatSync(event).isSymbolicLink()) throw Error('Invalid battle event path')
              files[name + suffix] = fs.statSync(event).size
            }
          }
          result.battles.push({ id, text, storage: 'battle', files })
        } else result.battles.push({ id, text })
      }
      for (const name of this.battleLedgers ? [] : LEDGERS) {
        for (const suffix of ['.jsonl', '.jsonl.ylz']) {
          const file = path.join(this.root, name + suffix)
          if (fs.existsSync(file)) {
            if (fs.lstatSync(file).isSymbolicLink()) throw Error('Invalid ledger path')
            result.files[name + suffix] = fs.statSync(file).size
          }
        }
      }
    } catch (error) { result.error = error.message }
    const dir = path.join(this.root, 'checkpoints'); fs.mkdirSync(dir, { recursive: true })
    const file = path.join(dir, value.token + '.json')
    fs.writeFileSync(file + '.tmp', JSON.stringify(result)); fs.renameSync(file + '.tmp', file)
    this.last = value.token
  }
}
module.exports = { BattleCheckpoint, LEDGERS }
