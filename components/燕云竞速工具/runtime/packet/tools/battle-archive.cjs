'use strict'
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto')
const { nickname } = require('./p1-local-character.cjs')
const { COUNTER_SUMMARY, COUNTER_SCENE_EXIT, idFor } = require('./battle-ledgers.cjs')
const { RECOVERED_SETTLEMENT } = require('./battle-timer.cjs')
const FINAL_COUNTER_WINDOW_MS = 20000
const MAX_BATTLE_MS = (4 * 60 * 60 + 5) * 1000

function matchingSummaryDetail(detail, timer, session) {
  const delay = Date.parse(timer.endObservedAt) - Date.parse(detail?.observedAt)
  if (!detail || detail.source?.sessionId !== session || detail.statisticMethod !== 779606888 ||
      detail.timeCostSeconds !== timer.durationSeconds || !(delay >= 0 && delay <= 5000) ||
      detail.actors.length !== timer.finalActors.length) return false
  const ids = new Set(detail.actors.map(row => row.actorHash))
  const totals = new Map(detail.actors.map(row => [row.actorHash, row.totals]))
  return ids.size === detail.actors.length && timer.finalActors.every(row => {
    const settled = totals.get(row.idHash)
    return settled && settled.damage === row.damage && settled.heal === row.heal && settled.absorb_dmg === row.absorbDmg
  })
}
function coversRoster(before, after) {
  const final = new Map(after.map(actor => [actor.idHash, actor]))
  return final.size === after.length && before.every(previous => {
    const next = final.get(previous.idHash)
    return next && ['damage', 'heal'].every(key => !Number.isFinite(previous[key]) ||
      Number.isFinite(next[key]) && next[key] >= previous[key] - Math.max(0.01, Math.abs(previous[key]) * 1e-9))
  })
}
class BattleArchive {
  constructor(root, source, ledger = null, battleLedgers = null) { this.battleLedgers = battleLedgers; this.root = root; this.source = source; this.ledger = ledger; this.previous = new Map(); this.lastSequence = new Map(); this.counterActorBattle = null; this.counterActors = new Map(); this.terminalRole = null; this.terminal = null }
  rememberCounterActors(id, snapshot) {
    if (this.counterActorBattle !== id) {
      this.counterActorBattle = id
      this.counterActors.clear()
    }
    if (snapshot.statisticMethod !== 779606888 || snapshot.counterTiming === 'progress' ||
        !Array.isArray(snapshot.actors) || snapshot.actors.length > 500) return snapshot.actors || []
    if (!snapshot.actors.length) return [...this.counterActors.values()]
    const incoming = new Map()
    for (const actor of snapshot.actors) {
      if (typeof actor?.idHash !== 'string' || !actor.idHash || incoming.has(actor.idHash) ||
          !Number.isFinite(actor.damage) || actor.damage < 0 ||
          ['heal', 'absorbDmg'].some(key => actor[key] != null && (!Number.isFinite(actor[key]) || actor[key] < 0))) {
        return snapshot.actors
      }
      incoming.set(actor.idHash, actor)
    }
    const regressed = [...incoming].some(([idHash, actor]) => {
      const previous = this.counterActors.get(idHash)
      return previous && ['damage', 'heal', 'absorbDmg'].some(key => Number.isFinite(previous[key]) &&
        Number.isFinite(actor[key]) && actor[key] < previous[key] - Math.max(0.01, Math.abs(previous[key]) * 1e-9))
    })
    if (regressed) this.counterActors.clear()
    for (const [idHash, actor] of incoming) {
      const previous = this.counterActors.get(idHash)
      this.counterActors.set(idHash, previous ? { ...previous, ...actor } : { ...actor })
    }
    return [...this.counterActors.values()]
  }
  confirmOutcome(clock, patch) {
    const terminal = this.terminal
    const old = terminal?.battle.clock
    if (!old?.endObservedAt || old.spaceHash !== clock.spaceHash ||
        old.startObservedAt !== clock.startObservedAt || old.endObservedAt !== clock.endObservedAt ||
        this.battleLedgers?.isSealed(terminal.id) || old.endReason === 'server-dungeon-finish') return
    const updated = { ...old, ...patch }
    const battle = terminal.battle
    const next = { ...battle, clock: updated, statistics: { ...battle.statistics, encounterClock: updated } }
    const file = path.join(this.root, 'battles', terminal.id, 'battle.json')
    const text = JSON.stringify(next)
    fs.writeFileSync(file + '.tmp', text); fs.renameSync(file + '.tmp', file)
    terminal.battle = next
    this.previous.set(terminal.id, text)
  }
  addSettlementNames(clock, rows) {
    const terminal = this.terminal
    // Only the caller's validated same-pull settlement may fill a missing
    // name after the end flag. Other late packets and sealed records stay frozen.
    if (!rows.length || !clock?.endObservedAt || !terminal || terminal.blocked ||
        this.battleLedgers?.isSealed(terminal.id) ||
        terminal.battle.clock.startObservedAt !== clock.startObservedAt ||
        terminal.battle.clock.endObservedAt !== clock.endObservedAt) return
    const battle = terminal.battle
    const roster = new Set(battle.statistics.actors.map(row => row.idHash))
    const known = new Set(battle.identities.filter(row => !row.cached).map(row => row.idHash))
    const added = rows.filter(row => roster.has(row.idHash) && !known.has(row.idHash))
    if (!added.length) return
    const replaced = new Set(added.map(row => row.idHash))
    const next = {...battle, identities: [...battle.identities.filter(row => !replaced.has(row.idHash)), ...added]}
    const file = path.join(this.root, 'battles', terminal.id, 'battle.json')
    const text = JSON.stringify(next)
    fs.writeFileSync(file + '.tmp', text); fs.renameSync(file + '.tmp', file)
    terminal.battle = next
    this.previous.set(terminal.id, text)
  }
  saveCounterSummary(snapshot, previous, detail, names, localCharacter, localActor) {
    const timer = snapshot.battleTimer, prior = previous.battleTimer, scene = snapshot.encounterScene
    const start = Date.parse(timer.startObservedAt), end = Date.parse(timer.endObservedAt)
    const duration = timer.durationSeconds, session = this.source.sessionId
    const recovered = timer.basis === RECOVERED_SETTLEMENT && prior?.phase === 'unknown' &&
      matchingSummaryDetail(detail, timer, session)
    const observed = timer.basis === 'counter-first-activity' && prior?.phase === 'active'
    if (!this.battleLedgers || snapshot.encounterClock || previous.encounterClock || snapshot.source.sessionId !== session ||
        snapshot.statisticMethod !== 779606888 || !(observed || recovered) || !timer.counterSequenceValid ||
        timer.phase !== 'finalized' || prior.key !== timer.key ||
        timer.npcNo !== snapshot.npcNo || !Number.isSafeInteger(timer.npcNo) || timer.npcNo <= 0 ||
        scene?.present === false || (scene?.spaceHash ?? null) !== timer.spaceHash ||
        timer.settledAt !== snapshot.observedAt || timer.endObservedAt !== snapshot.observedAt ||
        !(end > start && end - start <= MAX_BATTLE_MS) || !(duration > 0 && duration * 1000 <= MAX_BATTLE_MS) ||
        Math.abs(end - start - duration * 1000) > 5000 ||
        !timer.finalActors?.some(row => row.damage > 0)) return
    this.persistCounter(timer, snapshot.observedAt, detail, names, localCharacter, localActor, false)
  }
  saveCounterSceneExit(snapshot, timer, sceneExit, names, localCharacter, localActor) {
    const session = this.source.sessionId
    const start = Date.parse(timer.startObservedAt), sampled = Date.parse(snapshot.observedAt), exited = Date.parse(sceneExit)
    if (!this.battleLedgers || snapshot.encounterClock || snapshot.source.sessionId !== session ||
        snapshot.statisticMethod !== 779606888 || snapshot.timeCostSeconds !== 0 ||
        timer.phase !== 'active' || timer.basis !== 'counter-first-activity' ||
        !timer.openingFrom || !timer.counterSequenceValid || snapshot.battleTimer?.key !== timer.key ||
        !(sampled > start && sampled - start + 1 <= MAX_BATTLE_MS && exited > sampled && exited - sampled <= 5000) ||
        timer.npcNo !== snapshot.npcNo || !Number.isSafeInteger(timer.npcNo) || timer.npcNo <= 0 ||
        !snapshot.actors?.some(row => row.damage > 0) || snapshot.encounterScene?.present === false) return
    const end = new Date(sampled + 1).toISOString()
    this.persistCounter({ ...timer, phase: 'interrupted', endObservedAt: end, finalActors: snapshot.actors,
      sceneExitObservedAt: sceneExit, lastCounterObservedAt: snapshot.observedAt, endReason: COUNTER_SCENE_EXIT },
      snapshot.observedAt, null, names, localCharacter, localActor, true)
  }
  persistCounter(timer, observedAt, detail, names, localCharacter, localActor, partial) {
    const session = this.source.sessionId, id = idFor(session, timer.startObservedAt)
    if (this.battleLedgers.battles.has(id)) return
    // The counter window is archival evidence, never the normal encounter clock.
    const clock = { source: {sessionId: session}, npcNo: timer.npcNo, spaceHash: timer.spaceHash,
      startObservedAt: timer.startObservedAt, endObservedAt: timer.endObservedAt,
      endReason: partial ? COUNTER_SCENE_EXIT : COUNTER_SUMMARY }
    const entry = this.battleLedgers.observeClock(clock, { summary: true })
    const actors = timer.finalActors
    const ids = new Set(actors.map(row => row.idHash))
    const counterObservations = this.battleLedgers.saveCounterObservations(entry, timer)
    const statistics = { source: {...this.source, mode: 'replay'}, observedAt,
      npcNo: timer.npcNo, actors, encounterClock: clock, battleTimer: timer,
      ...(timer.basis === RECOVERED_SETTLEMENT ? {statisticMethod: 779606888} : {}),
      ...(ids.has(localActor) ? {localActor} : {}) }
    if (matchingSummaryDetail(detail, timer, session)) this.battleLedgers.write(entry, 'settlement-details',
      { ...detail, encounterContext: clock, associationValidated: true })
    const battle = { schemaVersion: 1, id, source: this.source, clock, statistics, status: partial ? 'interrupted' : 'ended',
      identities: names.filter(row => ids.has(row.idHash)),
      scope: partial ? 'Partial counter window; scene exit without server settlement.' :
        counterObservations ? 'Server counter summary with partial party observations.' : 'Server counter and settlement summary only.',
      ...(counterObservations ? {counterObservations: true} : {}),
      ...(localCharacter ? {localCharacter} : {}),
      ...(!localCharacter && ids.has(localActor) ? {localCounterActor: localActor} : {}) }
    const file = path.join(entry.folder, 'battle.json')
    fs.writeFileSync(file + '.tmp', JSON.stringify(battle)); fs.renameSync(file + '.tmp', file)
  }
  update(snapshot, names, localCharacter = null, roleObservedAt = null) {
    let clock = snapshot.encounterClock
    if (!clock?.startObservedAt || !snapshot.observedAt || Date.parse(snapshot.observedAt) < Date.parse(clock.startObservedAt)) return
    const timer = snapshot.battleTimer
    if (!clock.endObservedAt && timer?.startObservedAt === clock.startObservedAt &&
        timer.endObservedAt && ['ended', 'finalized', 'interrupted'].includes(timer.phase)) {
      clock = { ...clock, endObservedAt: timer.endObservedAt, endReason: timer.endReason || 'server-duration' }
    }
    if (!clock.endObservedAt && ['stopped', 'invalid'].includes(snapshot.health?.status)) {
      clock = { ...clock, endObservedAt: snapshot.lastPacketObservedAt || snapshot.observedAt, endReason: 'capture-stopped' }
    }
    const id = crypto.createHash('sha256').update(this.source.sessionId + ':' + clock.startObservedAt).digest('hex').slice(0, 20)
    if (this.battleLedgers?.isSealed(id)) return
    const terminal = this.terminal?.id === id ? this.terminal : null
    if (terminal?.final || terminal?.blocked) return
    if (terminal && (snapshot.encounterScene?.present === false ||
        (snapshot.encounterScene?.spaceHash && clock.spaceHash && snapshot.encounterScene.spaceHash !== clock.spaceHash) ||
        (roleObservedAt && Date.parse(roleObservedAt) - Date.parse(terminal.battle.clock.endObservedAt) > FINAL_COUNTER_WINDOW_MS))) {
      terminal.blocked = true
      return
    }
    const finalAt = Date.parse(timer?.settledAt || snapshot.observedAt)
    const endAt = Date.parse(clock.endObservedAt)
    const finalActors = timer?.phase === 'finalized' && timer.startObservedAt === clock.startObservedAt &&
      timer.endObservedAt === clock.endObservedAt && finalAt >= endAt && finalAt <= endAt + FINAL_COUNTER_WINDOW_MS &&
      Array.isArray(timer.finalActors) && timer.finalActors.length ? timer.finalActors : null
    // The live counter is scene-wide and can become a solo/zero counter after
    // leaving the party. Update an ended round only from a same-round final
    // counter that still covers its previously observed roster.
    let actors = this.rememberCounterActors(id, snapshot)
    if (terminal) {
      if (!finalActors || terminal.battle.status !== 'ended') return
      if (!coversRoster(terminal.battle.statistics.actors, finalActors)) return
      snapshot = { ...terminal.battle.statistics, battleTimer: timer }
      actors = finalActors
      names = terminal.battle.identities
      localCharacter = terminal.battle.localCharacter
    } else if (clock.endObservedAt && finalActors) {
      if (coversRoster(actors || [], finalActors)) actors = finalActors
    }
    // Later packets can revisit the final counter before it is sealed. A
    // login/name from after the end must not re-label that previous pull.
    if (clock.endObservedAt && roleObservedAt && Date.parse(roleObservedAt) > Date.parse(clock.endObservedAt)) {
      const previous = this.terminalRole?.id === id ? this.terminalRole : null
      localCharacter = previous?.value ?? null
      if (previous?.row) {
        const original = previous.row
        names = [...names.filter(row => row.idHash !== original.idHash), original]
      }
    } else if (clock.endObservedAt) {
      const row = localCharacter && names.find(row => nickname(row.name) === localCharacter.name &&
        (actors || []).some(actor => actor.idHash === row.idHash))
      this.terminalRole = {id, value: row ? localCharacter : null, row}
    }
    const dir = path.join(this.root, 'battles', id); fs.mkdirSync(dir, { recursive: true })
    const record = { ...snapshot, actors: actors || [], encounterClock: clock, source: { ...snapshot.source, mode: 'replay' } }
    if (!this.battleLedgers && this.lastSequence.get(id) !== snapshot.sequence) {
      const file = path.join(dir, 'statistics.jsonl'), text = JSON.stringify(record) + '\n'
      if (this.ledger) this.ledger.append(file, text)
      else fs.appendFileSync(file, text)
      this.lastSequence.set(id, snapshot.sequence)
    }
    const battle = { schemaVersion: 1, id, source: this.source, clock, statistics: record, identities: names,
      ...(localCharacter ? { localCharacter } : {}),
      status: timer?.phase === 'interrupted' || clock.endReason === 'capture-stopped' ? 'interrupted' : clock.endObservedAt ? 'ended' : 'active',
      scope: this.battleLedgers ? 'Independent battle events with pre-pull state.' : 'Observed server messages; shared event ledgers in the session directory.' }
    const text = JSON.stringify(battle)
    if (this.previous.get(id) === text) return
    fs.writeFileSync(path.join(dir, 'battle.json.tmp'), text); fs.renameSync(path.join(dir, 'battle.json.tmp'), path.join(dir, 'battle.json'))
    this.previous.set(id, text)
    if (clock.endObservedAt) this.terminal = { id, battle, final: !!finalActors && actors === finalActors,
      blocked: battle.status !== 'ended' || snapshot.encounterScene?.present === false }
  }
}
module.exports = { BattleArchive }
