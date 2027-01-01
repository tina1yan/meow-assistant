'use strict'

const positive = v => typeof v === 'number' && Number.isFinite(v) && v > 0
const at = value => Number.isFinite(Date.parse(value)) ? Date.parse(value) : null
const total = stat => stat.actors.reduce((n, a) => n + a.damage + a.heal + a.absorbDmg, 0)
const damageTotal = stat => stat.actors.reduce((n, row) => n + row.damage, 0)
const periodic = stat => stat?.statisticMethod === 779606888 && stat.counterTiming !== 'progress'
const RECOVERED_SETTLEMENT = 'counter-confirmed-settlement'
function advancesCounter(previous, stat) {
  if (previous?.npcNo !== stat.npcNo || previous.actors.length !== stat.actors.length || stat.actors.length > 500) return false
  const prior = new Map(previous.actors.map(row => [row.idHash, row])), seen = new Set()
  return prior.size === previous.actors.length && stat.actors.every(row => {
    const old = prior.get(row.idHash)
    if (!old || seen.has(row.idHash)) return false
    seen.add(row.idHash)
    return ['damage', 'heal', 'absorbDmg'].every(key => Number.isFinite(row[key]) &&
      Number.isFinite(old[key]) && row[key] >= old[key] - Math.max(0.01, old[key] * 1e-9))
  })
}

// Legacy time_cost is a completed duration; progress counters never finalize. Retain it
// through subsequent zero-time idle updates. Never start at bind/window-open.
class BattleTimer {
  constructor(sessionId) {
    this.sessionId = sessionId; this.ordinal = 0; this.current = null
    this.previous = null; this.zeroAt = null; this.spaceHash = null
    this.counterStable = false; this.counterProgress = 0; this.counterRestart = false
    this.stateKnown = false; this.pendingStart = null; this.previousObservedAt = null
  }
  start(observedAt, basis, npcNo = null, spaceHash = null) {
    this.current = { key: this.sessionId + ':' + ++this.ordinal, phase: 'active',
      startObservedAt: observedAt, endObservedAt: null, basis, npcNo, spaceHash,
      durationSeconds: null, correctionSeconds: null, finalActors: null }
    this.current.spaceHash ??= this.spaceHash
  }
  breakCounterSequence(observedAt) {
    this.zeroAt = null
    this.counterStable = false
    this.counterProgress = 0
    if (this.current?.basis === RECOVERED_SETTLEMENT && this.current.phase === 'finalized') this.counterRestart = true
    if (this.current?.phase === 'unknown') { this.current = null; this.previous = null }
    if (this.current?.basis !== 'counter-first-activity' || this.current.phase !== 'active') return
    Object.assign(this.current, { phase: 'interrupted', endObservedAt: observedAt,
      endReason: 'scene-reset', counterSequenceValid: false })
    this.previous = null
  }
  boundary(event, observedAt) {
    if (event.kind === 'encounter-space-reset') {
      if (!event.spaceHash || at(observedAt) === null || this.current?.phase === 'active' &&
          at(observedAt) < at(this.current.startObservedAt)) return
      if (!this.current?.spaceHash || this.current.spaceHash === event.spaceHash) this.breakCounterSequence(observedAt)
      if (at(observedAt) !== null && this.current?.phase === 'active' &&
          this.current.spaceHash === event.spaceHash && at(observedAt) >= at(this.current.startObservedAt)) {
        Object.assign(this.current, { phase: 'interrupted', endObservedAt: observedAt,
          endReason: event.reason || 'scene-reset' })
      }
      if (this.pendingStart?.spaceHash === event.spaceHash) this.pendingStart = null
      if (this.spaceHash === event.spaceHash) { this.spaceHash = null; this.stateKnown = false }
      return
    }
    if (event.kind === 'dungeon-finish-state') {
      // The game raises E_DUNGEON_FINISH from this property before requesting
      // the settlement. A completed scene snapshot is not a new victory.
      if (at(observedAt) !== null && !event.initial && event.finished === true &&
          ['active', 'ended', 'finalized'].includes(this.current?.phase) &&
          this.current.spaceHash === event.spaceHash && at(observedAt) >= at(this.current.startObservedAt)) {
        if (this.current.phase === 'active') {
          Object.assign(this.current, { phase: 'ended', endObservedAt: observedAt,
            endReason: 'server-dungeon-finish' })
          this.zeroAt = null
        } else if (at(observedAt) >= at(this.current.endObservedAt) &&
                   at(observedAt) - at(this.current.endObservedAt) <= 5000) {
          this.current.endReason = 'server-dungeon-finish'
        }
      }
      return
    }
    if (event.kind !== 'boss-battle-state' || at(observedAt) === null) return
    this.stateKnown = true
    if (event.initial && this.spaceHash !== event.spaceHash) this.pendingStart = null
    if (!event.active) this.pendingStart = null
    if (event.initial || event.active) this.spaceHash = event.spaceHash
    const firstObservedUpdate = event.previousActive == null && !event.initial &&
      event.identityContext?.identityBasis === 'wire.dungeon-properties.guid'
    if (event.active && !event.initial && (event.previousActive === false && event.stateChanged || firstObservedUpdate)) {
      // Leaving/reopening a completed dungeon can briefly raise the old scene's
      // flag again. Keep the result until reset counters confirm another pull.
      if (this.current?.spaceHash === event.spaceHash && ['ended', 'finalized', 'interrupted'].includes(this.current.phase)) {
        this.pendingStart = { observedAt, spaceHash: event.spaceHash, sawZero: false }
        return
      }
      this.start(observedAt, 'server-battle-state', null, event.spaceHash)
      this.previous = null; this.zeroAt = null
    } else if (!event.active && this.current?.phase === 'active' &&
        (!this.current.spaceHash || this.current.spaceHash === event.spaceHash)) {
      this.current.phase = 'ended'; this.current.endObservedAt = observedAt
      this.current.endReason = 'server-battle-state'
      this.pendingStart = null
    } else if (event.initial && this.current?.phase === 'active' &&
        this.current.spaceHash && this.current.spaceHash !== event.spaceHash) {
      this.current.phase = 'interrupted'; this.current.endObservedAt = observedAt
      this.previous = null; this.zeroAt = null
    }
  }
  settlementDecision(detail, observedAt) {
    const current = this.current, previous = this.previous
    // STAT_JIESUAN is sent before the next periodic counter. It has no attempt
    // ID, so only associate an immediate response with an observed ended pull
    // and exactly the same roster. Keep incomplete/late replies in the ledger.
    const delay = at(observedAt) - at(current?.endObservedAt)
    const activeDelay = at(observedAt) - at(this.previousObservedAt)
    const missingEndBoundary = current?.phase === 'active' && Number.isFinite(activeDelay) &&
      activeDelay >= 0 && activeDelay <= 5000
    const reject = reason => ({ accepted: false, reason })
    if (!['ended', 'finalized'].includes(current?.phase) && !missingEndBoundary) return reject('no-recent-end-boundary')
    if (!current.startObservedAt) return reject('missing-start-time')
    if (!previous) return reject('missing-counter')
    if (!positive(detail.timeCostSeconds)) return reject('invalid-duration')
    if (!missingEndBoundary && (!Number.isFinite(delay) || delay < 0 || delay > 5000)) return reject('outside-end-window')
    if (detail.timeCostSeconds > (at(observedAt) - at(current.startObservedAt)) / 1000 + 5) return reject('duration-exceeds-observed-fight')
    // The periodic final counter can arrive just before STAT_JIESUAN. Require
    // an exact completed duration and full roster/totals before accepting its
    // skill detail; receive order must not discard an already finalized pull.
    if (current.phase === 'finalized') {
      if (current.durationSeconds !== detail.timeCostSeconds) return reject('final-duration-mismatch')
      const final = new Map((current.finalActors || []).map(a => [a.idHash, a]))
      if (final.size !== detail.actors.length || new Set(detail.actors.map(a => a.actorHash)).size !== final.size ||
          detail.actors.some(a => !final.has(a.actorHash) ||
            [['damage', 'damage'], ['heal', 'heal'], ['absorb_dmg', 'absorbDmg']].some(([src, dst]) =>
              a.totals[src] !== final.get(a.actorHash)[dst]))) return reject('final-roster-or-total-mismatch')
    }
    const old = new Map(previous.actors.map(a => [a.idHash, a]))
    if (detail.actors.length !== old.size || new Set(detail.actors.map(a => a.actorHash)).size !== old.size ||
        detail.actors.some(a => !old.has(a.actorHash))) return reject('counter-roster-mismatch')
    // Without a separately observed end boundary, the settlement may close an
    // active pull only when every cumulative total matches the latest counter.
    if (missingEndBoundary && detail.actors.some(a => {
      const counter = old.get(a.actorHash)
      return a.totals.damage !== counter.damage || a.totals.heal !== counter.heal ||
        a.totals.absorb_dmg !== counter.absorbDmg
    })) return reject('counter-total-mismatch')
    const actors = detail.actors.map(a => ({ ...old.get(a.actorHash),
      damage: a.totals.damage, heal: a.totals.heal, absorbDmg: a.totals.absorb_dmg }))
    this.statistic({ npcNo: current.npcNo, timeCostSeconds: detail.timeCostSeconds, actors }, observedAt)
    return this.current?.phase === 'finalized'
      ? { accepted: true, reason: 'exact-counter-match' }
      : reject('timer-finalization-failed')
  }
  settlement(detail, observedAt) {
    return this.settlementDecision(detail, observedAt).accepted
  }
  canPairSettlement() {
    return this.current?.phase === 'unknown' && this.counterProgress >= 2
  }
  matchingSettlement(stat, detail, observedAt) {
    const detailAt = at(detail?.observedAt), priorAt = at(this.previousObservedAt)
    if (detailAt === null || priorAt === null) return false
    const before = detailAt - priorAt, after = at(observedAt) - detailAt
    if (!this.canPairSettlement() || !periodic(stat) || !periodic(this.previous) ||
        !positive(stat.timeCostSeconds) || stat.timeCostSeconds > 4 * 60 * 60 + 5 || stat.npcNo <= 0 ||
        !detail || detail.statisticMethod !== 779606888 || detail.source?.sessionId !== this.sessionId ||
        detail.timeCostSeconds !== stat.timeCostSeconds || detail.actors.length !== stat.actors.length ||
        !(before >= 0 && after >= 0 && before + after <= 5000) ||
        !advancesCounter(this.previous, stat)) return false
    const actors = new Map(detail.actors.map(row => [row.actorHash, row.totals]))
    return actors.size === stat.actors.length && stat.actors.every(row => {
      const value = actors.get(row.idHash)
      return value && value.damage === row.damage && value.heal === row.heal && value.absorb_dmg === row.absorbDmg
    })
  }
  statistic(stat, observedAt, opening = null, detail = null) {
    if (at(observedAt) === null || !stat.actors.length) return
    let current = this.current
    const progressOnly = stat.counterTiming === 'progress'
    const completedDuration = !progressOnly && positive(stat.timeCostSeconds)
    if (this.counterRestart && periodic(stat) && stat.npcNo > 0 && stat.timeCostSeconds === 0) {
      this.counterRestart = false
      this.current = current = null
      this.previous = null
    }
    // A progress carrier cannot replace an established encounter with another NPC.
    if (progressOnly && current?.npcNo != null && current.npcNo !== stat.npcNo) return
    if (current?.npcNo != null && current.npcNo !== stat.npcNo) {
      this.current = current = null; this.previous = null; this.zeroAt = null; this.pendingStart = null
    }
    const previous = this.previous, sum = total(stat)
    const damage = damageTotal(stat), sampleDelay = at(observedAt) - at(this.previousObservedAt)
    const recovered = this.matchingSettlement(stat, detail, observedAt)
    if (this.pendingStart && !completedDuration) {
      if (sum === 0) this.pendingStart.sawZero = true
      else if (damage > 0 && this.pendingStart.sawZero) {
        const pending = this.pendingStart; this.pendingStart = null
        this.start(pending.observedAt, 'server-battle-state', stat.npcNo, pending.spaceHash)
        current = this.current; this.zeroAt = null
      }
    }
    // Partial corrections (including tiny floating-point changes after a
    // settlement) are not resets. Use counters only without scene-state support.
    const reset = previous?.npcNo === stat.npcNo && total(previous) > 0 && sum === 0
    const justStarted = current?.phase === 'active' && current.basis === 'server-battle-state' &&
      at(observedAt) - at(current.startObservedAt) < 5000
    if (opening && this.canMatchCounterOpening(stat)) {
      this.start(opening, 'counter-first-activity', stat.npcNo)
      current = this.current
      current.openingFrom = this.previousObservedAt
      current.counterSequenceValid = true
      this.zeroAt = null
    } else if (!progressOnly && !this.stateKnown && !completedDuration && reset && !justStarted) {
      this.start(observedAt, 'counter-reset', stat.npcNo)
      current = this.current; this.zeroAt = sum === 0 ? observedAt : null
      // Some encounters reset counters well before combat actually starts.
      // Arm at zero, then use the last zero before the first positive update.
      if (sum === 0) Object.assign(current, { phase: 'armed', startObservedAt: null, resetObservedAt: observedAt })
    } else if (!progressOnly && !this.stateKnown && !completedDuration && damage > 0 && this.zeroAt &&
        (!current || ['armed', 'finalized', 'ended', 'interrupted', 'unknown'].includes(current.phase))) {
      if (current?.phase === 'armed') Object.assign(current, { phase: 'active', startObservedAt: this.zeroAt, basis: 'counter-first-activity' })
      else { this.start(this.zeroAt, 'counter-first-activity', stat.npcNo); current = this.current }
      current.counterSequenceValid = previous?.npcNo === stat.npcNo && total(previous) === 0
    }
    if (current?.phase === 'active' && current.basis === 'counter-first-activity' && current.counterSequenceValid && !opening) {
      current.counterSequenceValid = !progressOnly && sampleDelay >= 0 && sampleDelay <= 5000 && advancesCounter(previous, stat)
    }
    if (!current && sum > 0) {
      this.current = current = { key: this.sessionId + ':' + ++this.ordinal, phase: 'unknown',
        startObservedAt: null, endObservedAt: null, npcNo: stat.npcNo, basis: 'missing-start',
        durationSeconds: null, correctionSeconds: null, finalActors: null }
    }
    if (current) current.npcNo ??= stat.npcNo
    if (current?.basis === RECOVERED_SETTLEMENT && current.phase === 'finalized' && completedDuration) {
      // Repeats can contain a zeroed member after leaving. Keep the exact pair.
      return
    }
    if (completedDuration) {
      const elapsed = current?.startObservedAt ? (at(observedAt) - at(current.startObservedAt)) / 1000 : null
      // A delayed settlement from the previous pull must not stop a newly
      // observed pull that is much shorter than that settlement.
      if (current?.phase === 'active' && elapsed !== null && stat.timeCostSeconds > elapsed + 5) return
      if (!current) {
        this.start(observedAt, 'server-duration', stat.npcNo)
        current = this.current; current.startObservedAt = null
      }
      if (recovered) Object.assign(current, {
        basis: RECOVERED_SETTLEMENT, counterSequenceValid: true, spaceHash: this.spaceHash,
        startObservedAt: new Date(at(observedAt) - Math.round(stat.timeCostSeconds * 1000)).toISOString(),
        lastCounterObservedAt: this.previousObservedAt,
      })
      const end = recovered ? observedAt : current.endObservedAt || observedAt
      const observedDuration = current.startObservedAt ? (at(end) - at(current.startObservedAt)) / 1000 : null
      Object.assign(current, { phase: 'finalized', endObservedAt: end,
        durationSeconds: stat.timeCostSeconds, settledAt: observedAt,
        correctionSeconds: observedDuration === null ? null : stat.timeCostSeconds - observedDuration,
        finalActors: stat.actors.map(a => ({ ...a })) })
      this.zeroAt = null
    } else this.zeroAt = sum === 0 ? observedAt : null
    this.counterProgress = current?.phase === 'unknown' && periodic(stat) && periodic(previous) &&
      previous.timeCostSeconds === 0 && stat.timeCostSeconds === 0 &&
      sampleDelay >= 0 && sampleDelay <= 5000 && advancesCounter(previous, stat) &&
      damageTotal(previous) > 0 && damage > damageTotal(previous) ? this.counterProgress + 1 : 0
    this.counterStable = !progressOnly && !completedDuration && previous === this.previous &&
      previous?.statisticMethod === 779606888 && previous.timeCostSeconds === 0 &&
      at(observedAt) >= at(this.previousObservedAt) && at(observedAt) - at(this.previousObservedAt) <= 5000 &&
      advancesCounter(previous, stat) && advancesCounter(stat, previous)
    this.previous = stat; this.previousObservedAt = observedAt
  }
  snapshot() {
    return this.current ? { ...this.current } : { phase: 'waiting', durationSeconds: null }
  }
  counterWindow() {
    if (this.stateKnown || !this.previous) return null
    const t = this.current
    if (t?.phase === 'active' && t.basis === 'counter-first-activity') {
      return t.counterSequenceValid ? {start: t.startObservedAt, key: t.key,
        openingFrom: t.openingFrom, roster: new Set(this.previous.actors.map(row => row.idHash))} : null
    }
    const start = this.zeroAt || (t?.phase === 'unknown' && this.previous.statisticMethod === 779606888 &&
      this.previous.npcNo > 0 ? this.previousObservedAt : null)
    return start ? {start, key: null,
      roster: new Set(this.previous.actors.map(row => row.idHash))} : null
  }
  canMatchCounterOpening(stat) {
    return !this.stateKnown && this.current?.phase === 'unknown' && this.counterStable &&
      stat.statisticMethod === 779606888 && stat.timeCostSeconds === 0 && stat.npcNo === this.previous?.npcNo
  }
}

module.exports = { BattleTimer, RECOVERED_SETTLEMENT }
