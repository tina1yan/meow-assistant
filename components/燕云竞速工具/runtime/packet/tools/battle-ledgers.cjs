'use strict'
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto')
const LEDGERS = ['damage-events', 'buff-events', 'action-events', 'sync-events', 'encounter-events', 'timer-events', 'settlement-details', 'statistics']
const COUNTER_SUMMARY = 'server-counter-summary'
const COUNTER_SCENE_EXIT = 'server-counter-scene-exit'
const idFor = (session, start) => crypto.createHash('sha256').update(session + ':' + start).digest('hex').slice(0, 20)
const COUNTER_EVENT_LIMIT = 50000
const COUNTER_BYTE_LIMIT = 8 * 1024 * 1024
const COUNTER_SPAN_MS = (4 * 60 * 60 + 5) * 1000
function counterEvent(name, row, roster) {
  if (name === 'damage-events' || name === 'action-events') return roster.has(row.sourceActorHash)
  if (name === 'buff-events') return roster.has(row.targetActorHash) ||
    (row.kind === 'invalidation' && row.targetActorHash == null)
  return name === 'encounter-events' && row.kind === 'member-health' && roster.has(row.actorHash)
}

// Receive one decoded message as a transaction: its boundary can arrive after
// its hits/Buffs. Route only after that message's clock has been resolved.
class BattleLedgers {
  constructor(root, source, writer) {
    this.root = root; this.source = source; this.writer = writer
    this.battles = new Map(); this.buffs = new Map(); this.states = new Map(); this.actions = new Map(); this.batch = null
  }
  beginBatch() { if (this.batch) throw Error('Nested battle event batch'); this.batch = []; this.batchRemembered = new Set() }
  append(name, row) {
    if (!LEDGERS.includes(name)) throw Error('Unknown battle ledger')
    if (!this.batch) throw Error('Battle event outside a receive transaction')
    this.batch.push([name, row])
  }
  observeClock(clock, { summary = false } = {}) {
    if (!clock?.startObservedAt) return
    const id = idFor(this.source.sessionId, clock.startObservedAt)
    let entry = this.battles.get(id)
    if (entry) { entry.clock = { ...clock }; return }
    if (this.batch && !summary) {
      const start = Date.parse(clock.startObservedAt)
      for (let i = 0; i < this.batch.length; i++) {
        if (Date.parse(this.batch[i][1].observedAt) < start) {
          this.remember(...this.batch[i])
          this.batchRemembered.add(i)
        }
      }
    }
    const folder = path.join(this.root, 'battles', id), events = path.join(folder, 'events')
    fs.mkdirSync(events, { recursive: true })
    entry = { id, folder, events, clock: { ...clock }, sealed: false, summary }
    this.battles.set(id, entry)
    this.writeLayout(entry)
    if (summary) return entry
    const start = Date.parse(clock.startObservedAt)
    // Preserve state rather than carrying every event from every earlier pull.
    // Seed just before the pull so the existing importer applies expiry and
    // baseline rules exactly as it does for session ledgers.
    for (const { row, expiry } of this.buffs.values()) {
      if (Date.parse(row.observedAt) >= start || (expiry !== null && expiry <= start)) continue
      const seed = { ...row, initial: true, observedAt: new Date(start - 1).toISOString() }
      if (expiry !== null) seed.durationSeconds = (expiry - start + 1) / 1000
      this.write(entry, 'buff-events', seed)
    }
    const seeds = [...this.states.values()].filter(row => Date.parse(row.observedAt) < start)
    seeds.sort((a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt))
    for (const row of seeds) this.write(entry, 'encounter-events', row)
    for (const row of this.actions.values()) this.write(entry, 'action-events', {
      ...row, observedAt: clock.startObservedAt, actionKind: 'snapshot', initial: true
    })
  }
  writeLayout(entry) {
    const file = path.join(entry.folder, 'event-layout.json')
    fs.writeFileSync(file + '.tmp', JSON.stringify({ schema: 'yylogs.battle-events/1', session: this.source.sessionId,
      battle: entry.id, sealed: entry.sealed, format: 'YLZ1', prePullState: true }))
    fs.renameSync(file + '.tmp', file)
  }
  write(entry, name, row) {
    if (!entry.sealed) this.writer.append(path.join(entry.events, name + '.jsonl'), JSON.stringify(row) + '\n')
  }
  retainCounterBatch(candidate, observedAt) {
    if (!candidate) { this.counter = null; return }
    const { start, roster } = candidate
    if (candidate.openingFrom && this.counter?.start === candidate.openingFrom && this.counter.key == null) {
      this.counter.start = start
      this.counter.key = candidate.key
    }
    if (this.counter?.start !== start || (this.counter.key != null && this.counter.key !== candidate.key)) {
      this.counter = { start, key: candidate.key, rows: [], bytes: 0, overflow: false }
    }
    this.counter.key = candidate.key
    const window = this.counter, elapsed = Date.parse(observedAt) - Date.parse(start)
    if (window.overflow || elapsed < 0) return
    for (const [name, row] of this.batch) {
      if (!counterEvent(name, row, roster)) continue
      window.bytes += Buffer.byteLength(JSON.stringify(row))
      if (window.rows.length >= COUNTER_EVENT_LIMIT || window.bytes > COUNTER_BYTE_LIMIT || elapsed > COUNTER_SPAN_MS) {
        window.rows = []; window.overflow = true; return
      }
      window.rows.push([name, row])
    }
  }
  counterOpening(previous, stat, previousAt, observedAt) {
    const window = this.counter
    const lower = Date.parse(previousAt), upper = Date.parse(observedAt)
    if (!window || window.overflow || window.key != null || window.start !== previousAt ||
        !(upper > lower && upper - lower <= 5000) || stat.npcNo !== previous.npcNo ||
        !stat.npcNo || stat.actors.length !== previous.actors.length) return null
    const prior = new Map(previous.actors.map(row => [row.idHash, row]))
    const damages = new Map(stat.actors.map(row => [row.idHash, 0]))
    if (damages.size !== stat.actors.length || prior.size !== previous.actors.length || prior.size !== damages.size ||
        stat.actors.some(row => !prior.has(row.idHash) || row.heal !== 0 || row.absorbDmg !== 0)) return null
    const oldDamage = previous.actors.reduce((n, row) => n + row.damage, 0)
    const newDamage = stat.actors.reduce((n, row) => n + row.damage, 0)
    if (!(newDamage > 0 && newDamage * 4 < oldDamage)) return null
    const relative = 'yylogs/resources/calcpoint_kinds.json'
    const catalog = [path.resolve(__dirname, '../../..', relative), path.resolve(__dirname, '../../../..', relative)]
      .find(file => fs.existsSync(file))
    if (!catalog) return null
    const config = require(catalog)
    if (config.schema !== 'yylogs.calcpoint-kinds/1' || config.variant !== 'ordinary' || config.table !== 'calcpoint') return null
    let opening = null
    for (const batch of [window.rows, this.batch]) for (const [name, row] of batch) {
      const at = Date.parse(row.observedAt)
      const actor = row.sourceActorHash
      if (name !== 'damage-events' || !damages.has(actor) || !(at > lower && at < upper) || row.amount === 0) continue
      if (config.kinds[row.rawCalcpointId] !== 1 || !row.targetActorHash ||
          damages.has(row.targetActorHash) || !Number.isFinite(row.amount) || row.amount < 0) return null
      damages.set(actor, damages.get(actor) + row.amount)
      if (opening == null || at < Date.parse(opening)) opening = row.observedAt
    }
    return opening && stat.actors.every(row => Math.abs(damages.get(row.idHash) - row.damage) <=
      Math.max(.01, row.damage * 1e-9)) ? opening : null
  }
  saveCounterObservations(entry, timer) {
    const window = this.counter
    if (!window || window.overflow || window.start !== timer.startObservedAt || window.key !== timer.key) return false
    const roster = new Set(timer.finalActors.map(row => row.idHash))
    const start = Date.parse(window.start), end = Date.parse(timer.endObservedAt)
    let wrote = false
    for (const [name, row] of window.rows) {
      const at = Date.parse(row.observedAt)
      if (row.source?.sessionId !== this.source.sessionId || !(at >= start && at < end) ||
          !counterEvent(name, row, roster)) continue
      this.write(entry, name, row)
      wrote = true
    }
    return wrote
  }
  remember(name, row) {
    if (name === 'action-events') {
      const actor = row.sourceActorHash, queue = row.queue || 'skill'
      if (row.actionKind === 'visibility') {
        for (const key of this.actions.keys()) if (!actor || key.startsWith(actor + ':')) this.actions.delete(key)
      } else if (actor && ['cast', 'snapshot'].includes(row.actionKind)) {
        this.actions.set(actor + ':' + queue, row)
      } else if (actor && ['end', 'boundary'].includes(row.actionKind)) {
        const key = actor + ':' + queue, current = this.actions.get(key)
        if (current && row.rawSkillId === current.rawSkillId &&
            (!row.identifierHash || row.identifierHash === current.identifierHash)) this.actions.delete(key)
      }
      if (this.actions.size > 4096) throw Error('Pre-pull action state exceeded capacity')
    } else if (name === 'buff-events') {
      const target = row.targetActorHash
      if (row.kind === 'invalidation') {
        for (const [key, value] of this.buffs) if (!target || value.row.targetActorHash === target) this.buffs.delete(key)
        return
      }
      if (!target || !row.buffNo) return
      const key = target + ':' + (row.buffInstanceHash || String(row.buffNo))
      if (['remove_candidate', 'remove', 'scope_lost', 'unavailable'].includes(row.kind)) { this.buffs.delete(key); return }
      const old = this.buffs.get(key)
      let expiry = old?.expiry ?? null
      if (typeof row.durationSeconds === 'number' && Number.isFinite(row.durationSeconds) &&
          (!old || row.rawStartTimestamp !== old.row.rawStartTimestamp || row.durationSeconds !== old.row.durationSeconds)) {
        expiry = Date.parse(row.observedAt) + row.durationSeconds * 1000
      }
      this.buffs.set(key, { row, expiry })
      // Expired state is not needed by a later pull. No silent live-state eviction.
      if (this.buffs.size > 10000) {
        const now = Date.parse(row.observedAt)
        for (const [k, v] of this.buffs) if (v.expiry !== null && v.expiry <= now) this.buffs.delete(k)
      }
      if (this.buffs.size > 50000) throw Error('Pre-pull Buff state exceeded capacity')
    } else if (name === 'encounter-events') {
      const actor = row.actorHash || row.targetActorHash
      if (row.kind === 'rd-attribute' && actor) {
        if (row.invalidated) {
          for (const [key, value] of this.states) if (value.kind === 'rd-attribute' && value.actorHash === actor) this.states.delete(key)
        } else if (!['W_DEF', 'W_ATK_PEN_RDC'].includes(row.attribute) || row.initial) {
          this.states.set(row.kind + ':' + actor + ':' + row.attribute, row)
        }
      } else if (['npc-health', 'member-health', 'target-qi-state'].includes(row.kind) && actor) {
        this.states.set(row.kind + ':' + actor, row)
      } else if (row.kind === 'encounter-space-reset') {
        // Player Buff/HP and RD attribute history survive an encounter-space
        // transition; only scene-bound Boss resource state becomes stale.
        for (const [key, value] of this.states) {
          if (value.kind === 'npc-health' || value.kind === 'target-qi-state') this.states.delete(key)
        }
      }
      if (this.states.size > 50000) throw Error('Pre-pull entity state exceeded capacity')
    }
  }
  finishBatch(clock) {
    const batch = this.batch
    const remembered = this.batchRemembered
    this.batch = null
    this.batchRemembered = null
    const start = Date.parse(clock?.startObservedAt)
    const id = Number.isFinite(start) ? idFor(this.source.sessionId, clock.startObservedAt) : null
    const seedCurrentBatch = id && !this.battles.has(id)
    // The decoder can discover a pull boundary in the same receive batch as
    // earlier state messages. Remember those first so observeClock seeds the
    // pull with the state that existed immediately before it began.
    if (seedCurrentBatch) {
      for (let i = 0; i < batch.length; i++) {
        const [name, row] = batch[i]
        if (Date.parse(row.observedAt) < start) { this.remember(name, row); remembered.add(i) }
      }
    }
    this.observeClock(clock)
    for (let i = 0; i < batch.length; i++) {
      const [name, row] = batch[i]
      const context = row.encounterContext || row.encounterClock || row.battleTimer
      const timeScoped = ['damage-events', 'buff-events', 'action-events', 'sync-events', 'encounter-events'].includes(name)
      if (!timeScoped && context?.startObservedAt) {
        const entry = this.battles.get(idFor(this.source.sessionId, context.startObservedAt))
        if (entry && !entry.summary) this.write(entry, name, row)
      } else {
        const at = Date.parse(row.observedAt)
        const terminalAction = name === 'action-events' && ['end', 'boundary', 'visibility'].includes(row.actionKind)
        for (const entry of this.battles.values()) {
          const c = entry.clock
          const terminalZero = name === 'encounter-events' && row.kind === 'npc-health' &&
            row.available === true && row.currentHp === 0 && Number.isSafeInteger(c.endRecordOrdinal) &&
            row.transportRecordOrdinal <= c.endRecordOrdinal
          if (!entry.summary && !entry.sealed && at >= Date.parse(c.startObservedAt) &&
              (!c.endObservedAt || at < Date.parse(c.endObservedAt) ||
                (at === Date.parse(c.endObservedAt) && (terminalAction || terminalZero)))) this.write(entry, name, row)
        }
      }
      if (!remembered.has(i)) this.remember(name, row)
    }
  }
  isSealed(id) { return this.battles.get(id)?.sealed === true }
  seal(id) {
    const entry = this.battles.get(id)
    if (!entry) throw Error('Independent battle events missing')
    this.writer.closeDirectory(entry.events)
    entry.sealed = true; this.writeLayout(entry)
  }
}
module.exports = { BattleLedgers, LEDGERS, idFor, COUNTER_SUMMARY, COUNTER_SCENE_EXIT }
