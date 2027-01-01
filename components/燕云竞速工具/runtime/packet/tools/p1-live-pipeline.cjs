// SPDX-License-Identifier: GPL-3.0-or-later
// Adapted from YyslsLogs 0.2.1. Passive capture after a manually bound session.
// Cumulative server counters, notifications and buff observations stay separate.
'use strict'
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto')
const { spawn } = require('node:child_process'), readline = require('node:readline')
const { OrderedCipher, BlockStream, statisticFromBytes } = require('./p1-live-core.cjs')
const { damageEventsFromAreaSync } = require('./p1-rdps-damage-batch.cjs')
const { actionEventsFromAreaSync, actionEventFromProperty } = require('./action-events.cjs')
const { namesFromMatchWrapper, namesFromSettlement } = require('./p1-identity-names.cjs')
const { decodeStatisticPayload, settlementFromObject } = require('./p1-settlement-details.cjs')
const { connectionBoundary } = require('./p1-capture-flags.cjs')
const { captureAddress, parseTcpRow, tcpFilter } = require('./p1-tcp-flow.cjs')
const { bindingReason, safeImagePathDifference } = require('./p1-binding-diagnostic.cjs')
const { LedgerWriter } = require('./p1-ledger-writer.cjs')
const { SnapshotPublisher } = require('./p1-snapshot-publisher.cjs')
const { LiveBuffMonitor, activeBossTarget, readBuffSelection } = require('./live-buff-monitor.cjs')
const { LocalCharacter } = require('./p1-local-character.cjs')
const { BattleArchive } = require('./battle-archive.cjs')
const { BattleCheckpoint } = require('./battle-checkpoint.cjs')
const { BattleLedgers, LEDGERS } = require('./battle-ledgers.cjs')
const { BattleTimer, RECOVERED_SETTLEMENT } = require('./battle-timer.cjs')
const { EncounterSkills } = require('./encounter-skills.cjs')
const { BossHealth, LiveBossResources } = require('./boss-health.cjs')
const { OrphanBoss } = require('./p1-orphan-boss.cjs')
const { EncounterTargets, DebuffTarget, bossTemplates } = require('./encounter-bosses.cjs')
const { validIdentity, labelEvent } = require('./event-names.cjs')
const args = process.argv.slice(2), opts = {}
for (let i = 0; i < args.length; i += 2) opts[args[i].replace(/^--/, '')] = args[i + 1]
if (!opts.config || !opts.out) throw Error('config and new output directory required')
const configPath = path.resolve(opts.config), c = JSON.parse(fs.readFileSync(configPath))
const out = path.resolve(opts.out), mode = opts.replay ? 'replay' : 'live'
// Npcap 抓包时间戳在部分网卡上会超前于系统时钟，实时的 age 校验要求
// Date.now() - lastPacketObservedAt >= 0；超前的包时间会让血条/真气资源
// 一直被判定为过期。实时模式把未来时间戳夹到当前墙钟，重放保持原时间。
function observedAtFromPacketTime(time) {
  const ms = Number(time) * 1000
  if (!Number.isFinite(ms)) return new Date().toISOString()
  return new Date(mode === 'live' ? Math.min(ms, Date.now()) : ms).toISOString()
}
const observeBuffMonitor = mode === 'live' || !!opts['buff-selection']
const fanhuaDiagnostic = process.env.YYLOGS_FANHUA_DIAGNOSTIC === '1'
const tcpProbe = mode === 'live' && fanhuaDiagnostic && c.fanhuaTcpProbe
if (tcpProbe && c.cipherStateKind !== 'validated-midstream') throw Error('Diagnostic probe requires a validated anchor')
const probeDir = tcpProbe ? path.join(path.dirname(configPath), 'initialization') : null
const probeClosed = () => !probeDir || fs.existsSync(path.join(probeDir, 'capture-ended'))
if (fs.existsSync(out)) throw Error('Refusing to overwrite an existing capture')
fs.mkdirSync(out, { recursive: true })
const hash = b => crypto.createHash('sha256').update(b).digest('hex')
const state = require('./p1-cipher-anchor.cjs').loadCipherAnchor(c)
const sessionId = hash(Buffer.from(JSON.stringify([c.pid, c.processStartUtc, c.flow, c.serverEncryptedOrigin, c.initialStateSha256]))).slice(0, 24)
const source = { mode, sessionId }, ledger = new LedgerWriter(), publisher = new SnapshotPublisher()
const battleTimer = new BattleTimer(sessionId)
const bossHealth = new BossHealth(), bossResources = new LiveBossResources()
const orphanBoss = new OrphanBoss({ bossTemplates })
const battleLedgers = new BattleLedgers(out, source, ledger)
const archive = new BattleArchive(out, source, ledger, battleLedgers), identities = new Map()
const checkpoints = new BattleCheckpoint(out, source, ledger, battleLedgers)
if (c.identityCacheFile && fs.existsSync(c.identityCacheFile) && fs.statSync(c.identityCacheFile).size <= 2 * 1024 * 1024) {
  try {
    if (fs.lstatSync(c.identityCacheFile).isFile())
      for (const row of (JSON.parse(fs.readFileSync(c.identityCacheFile)).names || []).slice(-1000))
        if (validIdentity(row)) identities.set(row.idHash, { idHash: row.idHash, name: row.name, nameSource: row.nameSource, cached: true })
  } catch {}
}
const write = (file, data) => publisher.write(path.join(out, file), data)
const diagnosticBytes = new Map()
const append = (file, data) => {
  const name = file.replace(/\.jsonl$/, '')
  if (LEDGERS.includes(name)) { battleLedgers.append(name, data); return }
  const text = JSON.stringify(data) + '\n', size = (diagnosticBytes.get(file) || 0) + Buffer.byteLength(text)
  if (size <= 1024 * 1024) { ledger.append(path.join(out, file), text); diagnosticBytes.set(file, size) }
}
// New sessions may receive no fresh name packet. Make verified cached names
// available to replay immediately, including hits and buffs without counters.
if (identities.size) write('identities.json', { source, names: [...identities.values()] })
const counters = { packets: 0, blocks: 0, statistics: 0, damageEvents: 0, buffEvents: 0, rejectedEvents: 0, settlements: 0 }
let latest = { schemaVersion: 1, source, observedAt: null, actors: [], sequence: 0, npcNo: null, timeCostSeconds: 0,
  health: { status: 'starting', stale: true, gap: false, session: mode === 'live' ? 'pending' : 'recorded' } }
let clock = null, startContext = null, buffCoverage = { complete: false, attributionReady: false }, lastStatisticWall = 0
let counterDetail = null, sceneIdentity = null, resetCandidate = null
let lastPacketObservedAt = null
const partySkills = new EncounterSkills(sessionId)
const encounterTargets = new EncounterTargets()
const debuffTarget = new DebuffTarget()
let debuffRosterRows = null, debuffRoster = new Set()
const liveBuffs = new LiveBuffMonitor()
const localCharacter = new LocalCharacter()
// UI-only output must not hold up combat ledgers or their final flush.
const buffPublisher = new SnapshotPublisher()
let rdEstimate = null
let stopped = false, stopping = false, failing = false, capture, watcher, inputLines, tick, pumpTimer, startTimer, lastBindWall = 0
let pumpScheduled = false
let bindingVerified = false, bindingWatcherExited = false
let rawFd = null, rawReadFd = null, rawOffset = 0, rawSize = 0, rawPending = '', nextJob = 0, lastPublish = 0, publishTimer = null
let lastBuffPublish = 0, buffPublishTimer = null, buffSelectionRead = false
const pending = new Map()
fs.writeFileSync(path.join(out, 'manifest.json'), JSON.stringify({ schemaVersion: 1, source, startedAt: new Date().toISOString(),
  mode, sessionId, eventStorage: { scope: 'battle', format: 'YLZ1', compression: 'zlib', blockBytes: 262144, flushMilliseconds: 500 },
  configSha256: hash(fs.readFileSync(configPath)), pid: c.pid, processStartUtc: c.processStartUtc,
  limits: ['Only messages delivered to this client are visible.', 'Notification times are packet reception times.',
    'Cumulative counters are not summed with per-hit notifications.', 'Complete teammate casts/private buffs and rDPS remain unverified.'] }, null, 2))
function syncClock(recordOrdinal = null) {
  const timer = battleTimer.snapshot()
  if (timer.phase === 'active' && timer.basis === 'server-battle-state' && timer.startObservedAt !== clock?.startObservedAt) {
    clock = { source: { sessionId }, spaceHash: timer.spaceHash, startObservedAt: timer.startObservedAt, endObservedAt: null,
      npcNo: timer.npcNo, timingBasis: 'server_state_received; packet reception, not a server event timestamp',
      identityContext: sceneIdentity?.spaceHash === timer.spaceHash ? sceneIdentity :
        startContext?.spaceHash === timer.spaceHash ? startContext.identityContext : null, outcomeEvidenceVersion: 1 }
    // A confirmed start can precede every counter and even the next live
    // snapshot. Retain this boundary across scene exits/service reconnects.
    write('latest-pull.json', { source, startObservedAt: clock.startObservedAt })
  }
  if (clock && timer.startObservedAt === clock.startObservedAt && timer.endObservedAt && !clock.endObservedAt) {
    clock.endObservedAt = timer.endObservedAt
    if (Number.isSafeInteger(recordOrdinal)) clock.endRecordOrdinal = recordOrdinal
    clock.endReason = timer.endReason || (timer.phase === 'interrupted' ? 'scene-reset' : 'server-duration')
    bossHealth.rememberEncounterEnd(clock, latest.actors)
  }
  battleLedgers.observeClock(clock)
}
function currentBossResourceTarget() {
  return encounterTargets.resourceTarget(clock, battleTimer.snapshot(), latest.encounterScene)
}
// 无实体创建包的战斗空间（试炼/挑战等）：正常目标为空时回退到「类未知」Boss 兜底。
function orphanPlayerActor(hash) {
  return hash === localCharacter.projection()?.actor || identities.has(hash)
}
function activeBossResourceTarget() {
  return currentBossResourceTarget() || orphanBoss.target(clock, battleTimer.snapshot(), latest.encounterScene)
}
function bossResourceTransportValid() {
  const age = Date.now() - Date.parse(lastPacketObservedAt)
  return mode === 'live' && !stopped && !stopping && !failing &&
    latest.health.session === 'valid' && !latest.health.gap &&
    ['healthy', 'waiting'].includes(latest.health.status) &&
    ordered.gapSince == null && kcp?.gapSince == null && age >= 0 && age <= 3500
}
function publish(force = false, archiveChange = true) {
  const delay = 500 - (Date.now() - lastPublish)
  const defer = !force && delay > 0
  if (defer && !publishTimer)
    publishTimer = setTimeout(() => { publishTimer = null; publish(true, false) }, delay)
  // Most combat packets only dirty the UI projection. Process them at the
  // display cadence; counters and explicit boundaries still archive in order.
  if (defer && !archiveChange) return
  syncClock()
  latest.encounterClock = clock && (clock.npcNo == null || clock.npcNo === latest.npcNo) ? clock : null
  latest.battleTimer = battleTimer.snapshot()
  latest.encounterIdentity = sceneIdentity
  latest.counterProgress = !clock && battleTimer.canPairSettlement()
  latest.identityCounter = !clock && latest.statisticMethod === 779606888 && latest.timeCostSeconds === 0 &&
    latest.npcNo > 0 && (latest.battleTimer.phase === 'unknown' || latest.battleTimer.phase === 'waiting')
  const roleActor = localCharacter.projection()?.actor
  latest.localActor = latest.actors.some(row => row.idHash === roleActor) ? roleActor : null
  latest.lastPacketObservedAt = lastPacketObservedAt
  latest.bossHealth = bossHealth.snapshot()
  latest.partySkills = partySkills.snapshot(clock, latest.encounterScene, latest.battleTimer.phase === 'finalized' ? latest.battleTimer.finalActors : latest.actors)
  latest.rdEstimate = rdEstimate?.sessionId === sessionId && rdEstimate?.startObservedAt === clock?.startObservedAt ? rdEstimate : null
  // Archive boundaries and counter sequences before UI publication is coalesced.
  if (archiveChange) try {
    const roster = latest.battleTimer.finalActors || latest.actors
    const recordNames = [...new Set([...latest.actors, ...roster].map(row => row.idHash))]
      .map(id => identities.get(id)).filter(Boolean)
    archive.update(latest, recordNames, localCharacter.forRoster(latest.actors, identities), lastPacketObservedAt)
  }
  catch (error) { append('archive-errors.jsonl', { message: error.message }) }
  if (defer) return
  if (publishTimer) { clearTimeout(publishTimer); publishTimer = null }
  lastPublish = Date.now()
  latest.publishedAt = new Date().toISOString()
  latest.buffCoverage = { complete: false, attributionReady: false, events: counters.buffEvents }
  latest.coverage = { complete: false, knownAcquisitionGaps: c.knownAcquisitionGaps || [], rejectedEventCount: counters.rejectedEvents,
    startupDiscardedPrefixBytes: blocks.skipped, clock: 'packet-reception' }
  write('latest.json', { ...latest,
    bossResources: bossResources.snapshot(activeBossResourceTarget(), bossResourceTransportValid()) })
  write('health.json', { ...latest.health, at: latest.publishedAt, ...counters, rawBacklogBytes: rawSize - rawOffset + Buffer.byteLength(rawPending), pendingProto: pending.size })
  write('buff-coverage.json', { ...buffCoverage, complete: false, attributionReady: false, source })
}
function publishBuffMonitor(force = false) {
  if (mode !== 'live') return
  const now = Date.now(), delay = 200 - (now - lastBuffPublish)
  if (!force && delay > 0) {
    if (!buffPublishTimer) buffPublishTimer = setTimeout(() => publishBuffMonitor(true), delay)
    return
  }
  clearTimeout(buffPublishTimer)
  buffPublishTimer = null
  lastBuffPublish = now
  try {
    // Decoded jobs are already ordered; temporarily hide the cards during a
    // gap. A recovered reorder can resume with the same absolute deadlines.
    const status = stopped ? 'stopped' : latest.health.status
    // Include named peers without watched Buffs, but never reuse the last
    // fight's names to disambiguate the active roster on a new pull.
    const hasRound = clock && !clock.endObservedAt &&
      latest.encounterClock?.startObservedAt === clock.startObservedAt &&
      latest.encounterScene?.present === true && latest.encounterScene.spaceHash === clock.spaceHash &&
      (liveBuffs.space == null || liveBuffs.space === clock.spaceHash) &&
      Date.parse(latest.observedAt) >= Date.parse(clock.startObservedAt)
    const hasCounter = usableCounter(new Date(now).toISOString())
    const meters = hasRound || hasCounter ? latest.actors : []
    const party = [...new Set([...localCharacter.roster.keys(), ...meters.map(row => row.idHash)])]
    if (!clock && liveBuffs.bossActor && !hasCounter) liveBuffs.consumeBossDebuffs([], now, null)
    const snapshot = liveBuffs.snapshot(source, { ...latest.health, status,
      gap: ordered.gapSince != null || kcp?.gapSince != null }, now, identities, party)
    buffPublisher.write(path.join(out, 'live-buffs.json'), snapshot)
  } catch { liveBuffs.clearScene() }
}
function usableCounter(observedAt) {
  const timer = battleTimer.snapshot()
  const elapsed = Date.parse(observedAt) - Date.parse(latest.observedAt)
  return !clock && latest.statisticMethod === 779606888 && latest.encounterScene?.present !== false &&
    !latest.health.gap && ordered.gapSince == null && kcp?.gapSince == null &&
    elapsed >= 0 && elapsed <= 5000 &&
    (battleTimer.canPairSettlement() ||
     timer.phase === 'active' && timer.basis === 'counter-first-activity' && timer.counterSequenceValid)
}
function observeLiveBuffs(message, observedAt, bossIds) {
  if (!observeBuffMonitor) return false
  try {
    const timer = battleTimer.snapshot()
    let target = activeBossTarget(clock, timer, bossIds)
    if (!target && usableCounter(observedAt)) {
      const boss = bossHealth.counterTarget(latest.npcNo, latest.actors)
      if (boss) target = { actor: boss.actorHash, space: liveBuffs.space || sessionId,
        pull: timer.key + ':counter', startedAt: Date.parse(boss.observedAt) }
    }
    return liveBuffs.consume(message.buffEvents || [], message.encounterEvents || [], observedAt, target)
  } catch {
    liveBuffs.clearScene()
    return true
  }
}
async function refreshBuffSelection() {
  if (!opts['buff-selection'] || stopped || buffSelectionRead) return
  buffSelectionRead = true
  try {
    const selection = await readBuffSelection(opts['buff-selection'])
    if (!stopped && selection) {
      const ownChanged = liveBuffs.setCustomBuffs(selection.customBuffIds)
      const bossChanged = liveBuffs.setBossDebuffs(selection.bossBuffIds)
      if (ownChanged || bossChanged) publishBuffMonitor()
    }
  } finally { buffSelectionRead = false }
}
function rejectReset(candidate) {
  resetCandidate = null
  // An interrupted timer cannot still receive victory/settlement. Ended
  // rounds can, even if this particular replacement was ruled out.
  if (!candidate.reopenProof && candidate.clock.endReason !== candidate.reason) return
  archive.confirmOutcome(candidate.clock, { sceneExitReady: true })
  if (clock?.spaceHash === candidate.clock.spaceHash &&
      clock.startObservedAt === candidate.clock.startObservedAt) clock.sceneExitReady = true
}
function confirmReset(context, observedAt) {
  const candidate = resetCandidate
  if (!candidate || !context || context.spaceHash === candidate.clock.spaceHash) return
  if (!Number.isSafeInteger(context.dungeonSid) || context.dungeonSid <= 0) {
    if (context.initialInBattle !== undefined) rejectReset(candidate)
    return
  }
  const elapsed = Date.parse(observedAt) - Date.parse(candidate.clock.endObservedAt)
  const sinceReset = Date.parse(observedAt) - Date.parse(candidate.resetAt)
  const reopen = candidate.reopenProof === true
  if (!(elapsed >= 0 && elapsed <= (reopen ? 10000 : 18000) && sinceReset >= 0)) { rejectReset(candidate); return }
  const proof = { resetAt: candidate.resetAt, reason: candidate.reason, replacementAt: observedAt,
    replacementSpace: context.spaceHash, dungeonSid: context.dungeonSid }
  if (candidate.sid) {
    if (reopen) {
      if (context.dungeonSid !== candidate.sid || context.dungeonGameId !== candidate.dungeonGameId) {
        rejectReset(candidate); return
      }
      const fresh = bossHealth.counterTarget(candidate.clock.npcNo, [], context.dungeonSid)
      if (!fresh || !context.npcs?.some(n => n.actorHash === fresh.actorHash &&
          n.dungeonSerialId >= 0 && n.npcTemplateNo === fresh.npcTemplateNo)) return
      // Identity and HP updates can arrive after the replacement Boss has
      // already taken a few hits. Treat a near-full, newly observed unique
      // Boss as fresh while keeping the same-run and actor-change checks.
      if (!fresh.available || !(fresh.maxHp > 0 && fresh.currentHp >= fresh.maxHp * 0.995) ||
          fresh.actorHash === candidate.bossActor || Date.parse(fresh.observedAt) < Date.parse(candidate.resetAt)) return
      const replacementNpc = context.npcs.find(n => n.actorHash === fresh.actorHash &&
        n.dungeonSerialId >= 0 && n.npcTemplateNo === fresh.npcTemplateNo)
      Object.assign(proof, { basis: 'same_run_fresh_boss_after_reset',
        dungeonGameId: context.dungeonGameId, previousBossActor: candidate.bossActor,
        bossActor: fresh.actorHash, bossTemplate: fresh.npcTemplateNo, bossHp: fresh.currentHp,
        bossMaxHp: fresh.maxHp, bossObservedAt: fresh.observedAt,
        replacementNpc: { actorHash: replacementNpc.actorHash, entityClass: replacementNpc.entityClass,
          npcTemplateNo: replacementNpc.npcTemplateNo, dungeonSerialId: replacementNpc.dungeonSerialId } })
    } else {
      const target = bossHealth.livingAtEnd(candidate.clock)
      if (!target || context.dungeonSid !== candidate.sid) { rejectReset(candidate); return }
      Object.assign(proof, { bossActor: target.actorHash, bossHp: target.currentHp,
        bossMaxHp: target.maxHp, bossObservedAt: target.observedAt })
    }
  } else {
    if (sinceReset > 2500 || context.initialAllDead !== true || context.initialFinished !== false ||
        context.initialInBattle !== false || !(context.dungeonGameId > 0)) { rejectReset(candidate); return }
    const templates = bossTemplates(context.dungeonSid, candidate.clock.npcNo)
    if (templates.size !== 1) { rejectReset(candidate); return }
    const fresh = bossHealth.counterTarget(candidate.clock.npcNo, [], context.dungeonSid)
    if (!fresh?.available || !(fresh.maxHp > 0 && fresh.currentHp === fresh.maxHp) ||
        Date.parse(fresh.observedAt) < Date.parse(candidate.resetAt) ||
        !context.npcs?.some(n => n.actorHash === fresh.actorHash && n.dungeonSerialId >= 0 &&
            templates.has(n.npcTemplateNo))) return
    Object.assign(proof, { basis: 'fresh_boss_after_party_wipe', dungeonGameId: context.dungeonGameId,
      bossActor: fresh.actorHash, bossTemplate: fresh.npcTemplateNo, bossHp: fresh.currentHp,
      bossMaxHp: fresh.maxHp, bossObservedAt: fresh.observedAt, initialAllDead: true,
      initialFinished: false, initialInBattle: false })
  }
  resetCandidate = null
  archive.confirmOutcome(candidate.clock, { resetConfirmation: proof })
  if (clock?.startObservedAt === candidate.clock.startObservedAt) clock.resetConfirmation = proof
}
function identify(rows, job) {
  let changed = false
  for (const row of rows) {
    if (!validIdentity(row)) continue
    localCharacter.remember(row, Date.parse(job.observedAt))
    const entry = { ...row, observedAt: job.observedAt, transportRecordOrdinal: job.recordOrdinal }
    identities.delete(row.idHash); identities.set(row.idHash, entry);
    if (identities.size > 1000) identities.delete(identities.keys().next().value)
    append('identity-events.jsonl', { ...entry, source })
    changed = true
  }
  if (changed) {
    write('identities.json', { source, names: [...identities.values()] })
    if (c.identityCacheFile) publisher.write(c.identityCacheFile, { names: [...identities.values()].map(
      ({idHash, name, nameSource}) => ({idHash, name, nameSource})) })
    latest.actors = latest.actors.map(a => ({ ...a, ...(identities.get(a.idHash) || {}) }))
  }
  return changed
}
function receive(m, job) {
  battleLedgers.beginBatch()
  const rdDamage = [], skillObservations = []
  const previousSkillKey = partySkills.align(clock, latest.encounterScene)
  const previousTargetKey = encounterTargets.align(clock)
  const previousRole = JSON.stringify(localCharacter.projection())
  const roleBoundary = localCharacter.bind(m.roleBinding, m.identityRows)
  if (roleBoundary) liveBuffs.clearPlayerEffects()
  if (Date.parse(job.observedAt) - Date.parse(lastPacketObservedAt) > 3500) { bossResources.reset(); orphanBoss.reset() }
  lastPacketObservedAt = job.observedAt
  if (latest.health.session === 'pending') latest.health = { ...latest.health, status: 'healthy', session: mode === 'live' ? 'valid' : 'recorded' }
  const stamp = { source, observedAt: job.observedAt, transportRecordOrdinal: job.recordOrdinal }
  let identityChanged = identify(m.identityRows || [], job)
  for (const wrapper of m.identities || []) {
    try { identityChanged = identify(namesFromMatchWrapper(Buffer.from(wrapper.data, 'base64'), wrapper.methodIndex), job) || identityChanged }
    catch (error) { append('rejected-identities.jsonl', { ...stamp, reason: error.message }) }
  }
  const activeSpace = liveBuffs.space || latest.encounterScene?.spaceHash || clock?.spaceHash
  const spaceReset = m.buffEvents?.some(e => e.kind === 'invalidation' && e.reason === 'space-data-reset')
  const encounterReset = m.encounterEvents?.some(e => e.kind === 'encounter-space-reset')
  if (!roleBoundary && !clock && (spaceReset || encounterReset)) {
    try {
      archive.saveCounterSceneExit(latest, battleTimer.snapshot(), job.observedAt, [...identities.values()],
        localCharacter.forRoster(latest.actors, identities), localCharacter.counterActor())
    } catch (error) { append('archive-errors.jsonl', { message: error.message }) }
  }
  if (spaceReset ||
      m.encounterEvents?.some(e => e.kind === 'encounter-space-reset' && e.spaceHash === activeSpace ||
        e.kind === 'boss-battle-state' && (e.initial || e.active) && activeSpace && e.spaceHash !== activeSpace)) {
    localCharacter.clearRoster(Date.parse(job.observedAt))
  }
  if (roleBoundary || spaceReset || encounterReset) {
    counterDetail = null
    bossResources.reset()
  }
  if (roleBoundary || spaceReset) battleTimer.breakCounterSequence(job.observedAt)
  let pendingNickname = m.identityGuidNickname
  function resolveGuidNickname(leaves) {
    const rows = localCharacter.guidNickname(pendingNickname, leaves)
    if (!rows.length) return
    pendingNickname = null
    const prior = identities.get(rows[0].idHash)
    if (!prior || prior.cached || prior.name !== rows[0].name)
      identityChanged = identify(rows, job) || identityChanged
    else localCharacter.remember(rows[0], Date.parse(job.observedAt))
  }
  if (!m.statistics?.length || m.identityGuidLeaves) resolveGuidNickname(m.identityGuidLeaves)
  if (m.maoniangMirror) write('maoniang-mirror.json', m.maoniangMirror)
  for (const e of m.buffEvents || []) append('buff-events.jsonl', { ...labelEvent(e, identities), ...stamp, sequence: ++counters.buffEvents })
  if (m.buffCoverage) buffCoverage = m.buffCoverage
  for (const row of m.actionSyncs || []) {
    append('sync-events.jsonl', { ...row, ...stamp, sequence: (counters.syncEvents = (counters.syncEvents || 0) + 1) })
    const result = actionEventFromProperty(row)
    for (const action of result.events) skillObservations.push(action)
    for (const action of result.events) append('action-events.jsonl', { ...labelEvent(action, identities), ...stamp, sequence: counters.actionEvents = (counters.actionEvents || 0) + 1 })
    for (const rejection of result.rejected) append('rejected-actions.jsonl', { ...rejection, ...stamp })
  }
  for (const wrapper of m.events || []) {
    const result = damageEventsFromAreaSync(Buffer.from(wrapper.data, 'base64'), wrapper.targetActorHash, wrapper.methodIndex)
    for (const e of result.events) {
      append('damage-events.jsonl', { ...labelEvent(e, identities), ...stamp, sequence: ++counters.damageEvents })
      rdDamage.push(e); skillObservations.push(e)
    }
    for (const rejection of result.rejected) { counters.rejectedEvents++; append('rejected-events.jsonl', { ...rejection, ...stamp }) }
    const actions = actionEventsFromAreaSync(Buffer.from(wrapper.data, 'base64'), wrapper.targetActorHash, wrapper.methodIndex)
    for (const action of actions.events) skillObservations.push(action)
    for (const action of actions.events) append('action-events.jsonl', { ...labelEvent(action, identities), ...stamp, sequence: counters.actionEvents = (counters.actionEvents || 0) + 1 })
    for (const rejection of actions.rejected) append('rejected-actions.jsonl', { ...rejection, ...stamp })
  }
  for (const e of m.encounterEvents || []) {
    if (e.kind === 'encounter-space-reset') {
      if (sceneIdentity?.spaceHash === e.spaceHash) sceneIdentity = null
    }
    if (e.kind === 'encounter-identity') {
      const old = sceneIdentity?.spaceHash === e.spaceHash ? sceneIdentity : {}
      sceneIdentity = { ...old, ...e, dungeonSid: e.dungeonSid ?? old.dungeonSid ?? null }
      if (clock && !clock.endObservedAt && clock.spaceHash === e.spaceHash)
        clock.identityContext = sceneIdentity
      publish(false, !!clock && !clock.endObservedAt)
    }
    if (e.kind === 'boss-battle-state' && (e.initial || e.active)) {
      latest.encounterScene = { spaceHash: e.spaceHash, present: true, observedAt: job.observedAt }
    } else if (e.kind === 'encounter-space-reset' &&
        e.spaceHash === (latest.encounterScene?.spaceHash || clock?.spaceHash)) {
      latest.encounterScene = { spaceHash: e.spaceHash, present: false, observedAt: job.observedAt }
    }
    append('encounter-events.jsonl', { ...labelEvent(e, identities), ...stamp })
    if (bossHealth.consume(e, job.observedAt)) publish(false, false)
    if (e.kind === 'boss-battle-state' || e.kind === 'dungeon-finish-state' || e.kind === 'encounter-space-reset') {
      const before = battleTimer.snapshot()
      if (e.kind === 'boss-battle-state' && e.active) startContext = e
      battleTimer.boundary(e, job.observedAt)
      syncClock(job.recordOrdinal)
      const after = battleTimer.snapshot()
      if (e.kind === 'encounter-space-reset' && clock?.spaceHash === e.spaceHash) {
        const sid = clock.identityContext?.dungeonSid
        const delay = Date.parse(job.observedAt) - Date.parse(clock.endObservedAt)
        const target = bossHealth.livingAtEnd(clock)
        const towerRun = sid === 272 && Number.isSafeInteger(clock.identityContext?.dungeonGameId) &&
          clock.identityContext.dungeonGameId > 0 && delay >= 0 && delay <= 5000 &&
          ['server-duration', 'server-battle-state', e.reason].includes(clock.endReason) &&
          ['observed_aoi_leave', 'observed_aoi_remove', 'space-data-reset', 'guid-rebound'].includes(e.reason)
        if (towerRun) {
          let previousBoss = encounterTargets.observedBoss(clock.identityContext, clock.npcNo)
          if (!previousBoss && target)
            previousBoss = { actor: target.actorHash, template: target.npcTemplateNo }
          if (!previousBoss) {
            const sampled = bossHealth.counterTarget(clock.npcNo, [], sid)
            if (sampled && clock.identityContext.npcs?.some(n => n.actorHash === sampled.actorHash &&
                n.entityClass === 'Npc' && n.dungeonSerialId >= 0)) {
              previousBoss = { actor: sampled.actorHash, template: sampled.npcTemplateNo }
            }
          }
          if (previousBoss) resetCandidate = { clock: { ...clock }, sid, resetAt: job.observedAt,
            reason: e.reason, reopenProof: true, dungeonGameId: clock.identityContext.dungeonGameId,
            bossActor: previousBoss.actor, bossTemplate: previousBoss.template }
          else if (target) resetCandidate = { clock: { ...clock }, sid, resetAt: job.observedAt,
            reason: e.reason }
        } else if (target &&
            Number.isSafeInteger(sid) && sid > 0 && delay >= 0 && delay <= 5000 &&
            ['server-duration', 'server-battle-state', e.reason].includes(clock.endReason) &&
            ['observed_aoi_leave', 'observed_aoi_remove', 'space-data-reset', 'guid-rebound'].includes(e.reason)) {
          resetCandidate = { clock: { ...clock }, sid, resetAt: job.observedAt, reason: e.reason }
        } else if (sid == null && !bossHealth.counterTarget(clock.npcNo, latest.actors) && delay >= 0 && delay <= 5000 &&
            clock.identityContext?.identityBasis === 'wire.dungeon-properties.guid' &&
            bossTemplates(null, clock.npcNo).size === 1 &&
            !encounterTargets.sawMappedBoss(clock.identityContext, clock.npcNo) &&
            ['server-duration', 'server-battle-state', e.reason].includes(clock.endReason) &&
            ['observed_aoi_leave', 'observed_aoi_remove', 'space-data-reset', 'guid-rebound'].includes(e.reason)) {
          resetCandidate = { clock: { ...clock }, resetAt: job.observedAt, reason: e.reason }
        }
        if (resetCandidate?.clock.startObservedAt === clock.startObservedAt &&
            resetCandidate.clock.spaceHash === clock.spaceHash) {
          if (clock.sceneExitReady) {
            try { archive.confirmOutcome(clock, { sceneExitReady: false }) }
            catch (error) { append('archive-errors.jsonl', { ...stamp, message: error.message }) }
            clock.sceneExitReady = false
          }
        } else if (before.phase === 'active' && after.phase === 'interrupted' &&
            clock.endObservedAt === job.observedAt) {
          clock.sceneExitReady = true
        }
      }
      if (e.kind === 'dungeon-finish-state' && clock?.endReason !== 'server-dungeon-finish' &&
          clock?.spaceHash === e.spaceHash && battleTimer.snapshot().startObservedAt === clock.startObservedAt &&
          battleTimer.snapshot().endReason === 'server-dungeon-finish') {
        try {
          archive.confirmOutcome(clock, { endReason: 'server-dungeon-finish', resetConfirmation: null })
          clock.endReason = 'server-dungeon-finish'
          clock.resetConfirmation = null
          resetCandidate = null
        } catch (error) { append('archive-errors.jsonl', { ...stamp, message: error.message }) }
      }
      if (e.kind === 'boss-battle-state' && e.initial && clock?.spaceHash !== e.spaceHash) {
        // Persist the old scene's terminal state before dropping its clock.
        publish(true); clock = null
      }
      if (clock?.spaceHash === e.spaceHash && after.endObservedAt && !clock.endObservedAt) clock.endObservedAt = after.endObservedAt
      if (before.phase !== after.phase || before.key !== after.key) append('timer-events.jsonl', { ...stamp, trigger: e.kind, battleTimer: after })
      // Terminal signals must not wait for another counter or the 500 ms coalescer.
      latest.encounterClock = clock; publish(true)
    }
  }
  if (resetCandidate) {
    const elapsed = Date.parse(job.observedAt) - Date.parse(resetCandidate.clock.endObservedAt)
    const maxWait = resetCandidate.reopenProof === true ? 10000 : 18000
    if (elapsed > maxWait) rejectReset(resetCandidate)
    else if (m.encounterEvents?.length) {
      try { confirmReset(sceneIdentity, job.observedAt) }
      catch (error) { append('archive-errors.jsonl', { ...stamp, message: error.message }) }
    }
  }
  for (const message of m.statistics || []) {
    try {
      const statisticMethod = typeof message === 'string' ? 779606888 : message.methodIndex
      if (![779606888, 337743449].includes(statisticMethod)) throw Error('Unsupported statistic method')
      const bytes = Buffer.from(typeof message === 'string' ? message : message.data, 'base64'), decoded = decodeStatisticPayload(bytes)
      if (decoded.stat_type === 2) {
        const detail = settlementFromObject(decoded)
        observeStatisticRecipient(message, decoded, detail.actors, m.id)
        resolveGuidNickname()
        const settledNames = statisticMethod === 779606888 ? namesFromSettlement(decoded, detail.actors) : []
        if (settledNames.length) {
          const rows = settledNames.filter(row => {
            const prior = identities.get(row.idHash)
            if (prior && !prior.cached && prior.name === row.name)
              localCharacter.remember(row, Date.parse(job.observedAt))
            return !prior || prior.cached
          })
          identityChanged = identify(rows, job) || identityChanged
        }
        const timer = battleTimer.snapshot()
        const counterOnly = !clock && timer.phase === 'active' && timer.basis === 'counter-first-activity'
        const decision = battleTimer.settlementDecision(detail, job.observedAt)
        const associationValidated = decision.accepted
        if (!associationValidated && (counterOnly && timer.counterSequenceValid || !clock && battleTimer.canPairSettlement()) &&
            statisticMethod === 779606888)
          counterDetail = { key: timer.key, row: { ...detail, ...stamp, statisticMethod } }
        append('settlement-details.jsonl', { ...detail, ...stamp, statisticMethod, sequence: ++counters.settlements,
          associationValidated, associationReason: decision.reason,
          encounterContext: clock ? { ...clock, association: 'receive-order-context' } : null })
        if (associationValidated) {
          try { archive.addSettlementNames(clock, settledNames) }
          catch (error) { append('archive-errors.jsonl', { ...stamp, message: error.message }) }
          append('timer-events.jsonl', { ...stamp, trigger: 'server-detailed-settlement', battleTimer: battleTimer.snapshot() })
          publish(true)
        }
        continue
      }
      const stat = { ...statisticFromBytes(bytes), statisticMethod,
        counterTiming: statisticMethod === 337743449 ? 'progress' : 'completed-duration' }
      observeStatisticRecipient(message, decoded, stat.actors, m.id)
      resolveGuidNickname()
      stat.actors = stat.actors.map(a => ({ ...a, ...(identities.get(a.idHash) || {}) }))
      const previous = latest
      const opening = !clock && battleTimer.canMatchCounterOpening(stat) ?
        battleLedgers.counterOpening(battleTimer.previous, stat, battleTimer.previousObservedAt, job.observedAt) : null
      const pairedDetail = !clock && counterDetail && counterDetail.key === previous.battleTimer?.key ? counterDetail.row : null
      battleTimer.statistic(stat, job.observedAt, opening, pairedDetail)
      syncClock(job.recordOrdinal)
      if (clock && stat.npcNo) { clock.npcNo ??= stat.npcNo; if (clock.npcNo === stat.npcNo) stat.encounterClock = { ...clock } }
      latest = { schemaVersion: 1, encounterScene: latest.encounterScene, ...stamp, ...stat, sequence: ++counters.statistics,
        battleTimer: battleTimer.snapshot(), lastPacketObservedAt,
        health: { status: 'healthy', gap: false, stale: false, session: mode === 'live' ? 'valid' : 'recorded' } }
      if (!clock && latest.battleTimer.phase === 'finalized' &&
          (previous.battleTimer?.phase === 'active' ||
           previous.battleTimer?.phase === 'unknown' && latest.battleTimer.basis === RECOVERED_SETTLEMENT)) {
        const names = [...identities.values()]
        try {
          archive.saveCounterSummary(latest, previous,
            counterDetail?.key === latest.battleTimer.key ? counterDetail.row : null,
            names, localCharacter.forRoster(stat.actors, identities), localCharacter.counterActor())
        } catch (error) { append('archive-errors.jsonl', { message: error.message }) }
      }
      if (counterDetail && (counterDetail.key !== latest.battleTimer.key ||
          latest.battleTimer.phase !== 'active' && !battleTimer.canPairSettlement() ||
          Date.parse(job.observedAt) - Date.parse(counterDetail.row.observedAt) > 5000)) counterDetail = null
      lastStatisticWall = Date.now(); append('statistics.jsonl', latest)
      // 服务端计数每秒才来一帧；立刻落盘，别让 500ms 节流把实时计数首帧拖半秒。
      publish(true)
    } catch (error) { counters.rejectedEvents++; append('rejected-statistics.jsonl', { ...stamp, reason: error.message }) }
  }
  resolveGuidNickname()
  const currentSkillKey = partySkills.align(clock, latest.encounterScene)
  // Boundary messages can contain old-scene events. Wait for unambiguous next-message evidence.
  if (currentSkillKey && currentSkillKey === previousSkillKey) partySkills.observe(skillObservations, clock, job.observedAt)
  if (skillObservations.length) publish(false, false)
  liveBuffs.localCharacter = localCharacter.projection()
  const roleChanged = previousRole !== JSON.stringify(liveBuffs.localCharacter)
  if ((roleChanged || identityChanged) && latest.actors.length)
    publish(false, !!clock && !clock.endObservedAt)
  let buffsChanged = false
  if (rdDamage.length || m.buffEvents?.length || m.encounterEvents?.length || m.statistics?.length) {
    const currentTargetKey = encounterTargets.align(clock)
    if (currentTargetKey && currentTargetKey === previousTargetKey && !clock.endObservedAt) {
      encounterTargets.consume(m.encounterEvents || [])
    }
    const bossIds = encounterTargets.ids(clock?.identityContext, clock?.npcNo)
    py.stdin.write(JSON.stringify({rdUpdate:{stamp,clock,buffs:m.buffEvents || [],damage:rdDamage,encounters:m.encounterEvents || [],bossIds}}) + '\n')
    if (observeBuffMonitor) {
      const verified = encounterTargets.verifiedIds(clock?.identityContext, clock?.npcNo)
      const key = clock && !clock.endObservedAt && bossTemplates(clock.identityContext?.dungeonSid, clock.npcNo).size > 0
        ? currentTargetKey : null
      if (latest.actors !== debuffRosterRows) {
        debuffRosterRows = latest.actors
        debuffRoster = new Set(latest.actors.map(row => row.idHash))
      }
      const actor = debuffTarget.observe(key, rdDamage, m.buffEvents || [], debuffRoster, verified)
      buffsChanged = observeLiveBuffs(m, job.observedAt, actor ? [actor] : [])
    }
    if (roleBoundary) liveBuffs.clearPlayerEffects()
  }
  if (rdDamage.length || m.encounterEvents?.length || m.statistics?.length || m.buffEvents?.length) {
    // Boundary messages can interleave observations belonging to the old
    // scene. Wait for the next unambiguous batch before reusing any values.
    const resourceValid = bossResourceTransportValid()
    const resourceTarget = resourceValid ? currentBossResourceTarget() : null
    const samePull = encounterTargets.key && encounterTargets.key === previousTargetKey &&
      !roleBoundary && !spaceReset && !encounterReset
    const orphan = orphanBoss.observe({ clock, timer: battleTimer.snapshot(), scene: latest.encounterScene,
      events: m.encounterEvents || [], damage: rdDamage, observedAt: job.observedAt,
      isPlayer: orphanPlayerActor, reset: roleBoundary || spaceReset || encounterReset,
      solo: (latest.actors?.length ?? 0) <= 1 })
    let observeTarget = resourceTarget
    let observeEvents = samePull ? m.encounterEvents || [] : []
    let observeBuffs = samePull ? m.buffEvents || [] : []
    if (!observeTarget && resourceValid && orphan) {
      observeTarget = orphan.target
      observeEvents = observeEvents.concat(orphan.events)
      observeBuffs = roleBoundary || spaceReset || encounterReset ? [] : m.buffEvents || []
    }
    // 血条/真气悬浮窗直接吃 latest.json：变化时不走 500ms 合并节流，立即发布快照。
    if (bossResources.observe(observeTarget, observeEvents, job.observedAt, observeBuffs)) publish(true, false)
  }
  if (roleBoundary || roleChanged || buffsChanged || identityChanged || m.statistics?.length)
    publishBuffMonitor()
  battleLedgers.retainCounterBatch(clock ? null : battleTimer.counterWindow(), job.observedAt)
  battleLedgers.finishBatch(clock)
}
function observeStatisticRecipient(message, decoded, actors, decoderJob) {
  const recipient = localCharacter.statistic(message, decoded, actors)
  if (fanhuaDiagnostic && recipient) {
    py.stdin.write(JSON.stringify({ fanhuaRecipient: { ...recipient, decoderJob } }) + '\n')
  }
}
const fanhuaDiagnosticArgs = fanhuaDiagnostic
  ? ['--fanhua-diagnostic-file', path.join(out, 'fanhua-diagnostic.jsonl')] : []
const py = spawn(c.python, [path.join(__dirname, 'p1-live-proto.py'),
  ...(c.clientBuildSha256 ? ['--client-build', c.clientBuildSha256] : []),
  ...(c.propertyResourceSha256 ? ['--property-resource', c.propertyResourceSha256] : []), ...fanhuaDiagnosticArgs],
  { windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] })
let readyResolve
const ready = new Promise(resolve => { readyResolve = resolve })
readline.createInterface({ input: py.stdout }).on('line', line => {
  if (stopped) return
  try {
    const m = JSON.parse(line)
    if (m.rdLive) {
      rdEstimate = m.rdLive
      publish(false, false)
      return
    }
    if (m.ready) { readyResolve(); return }
    const job = pending.get(m.id)
    if (!job || !m.ok) throw Error(m.error || 'Invalid decoder response')
    pending.delete(m.id); counters.blocks++; receive(m, job)
  } catch (e) { fail(e.message) }
})
py.stderr.on('data', b => ledger.append(path.join(out, 'decoder.stderr.txt'), b.toString()))
py.on('error', e => fail(e.message)); py.on('exit', () => { if (!stopped) fail('Decoder exited') })
py.stdin.on('error', () => { if (!stopped) fail('Decoder pipe closed') })
const blocks = new BlockStream((body, metadata) => {
  if (pending.size >= 65536) throw Error('Decoder queue exceeded capacity')
  const id = ++nextJob; pending.set(id, metadata)
  py.stdin.write(JSON.stringify({ id, body: body.toString('base64'), sessionId, recordOrdinal: metadata.recordOrdinal, observedAt: metadata.observedAt }) + '\n')
})
let probePrefix = tcpProbe ? tcpProbe.prefixBytes : 0, probeAtOrigin = !!tcpProbe
const ordered = new OrderedCipher(state, c.serverEncryptedOrigin, { onBytes: (b, m) => {
  if (probeAtOrigin && m.seq !== c.serverEncryptedOrigin) throw Error('Diagnostic probe has a gap at its validated origin')
  probeAtOrigin = false
  if (tcpProbe) {
    // The initialization proof already established the exact first frame.
    const skip = Math.min(probePrefix, b.length)
    probePrefix -= skip
    if (skip === b.length) return
    blocks.aligned = true
    blocks.push(b.subarray(skip), { ...m, seq: m.seq + skip })
  } else blocks.push(b, m)
}, gapMs: c.gapTimeoutMs ?? 3000 })
const kcp = c.transport === 'kcp' ? new (require('./kcp-stream.cjs').KcpStream)({ ...c.kcp, gapMs: c.gapTimeoutMs ?? 3000,
  onBytes: (data, metadata) => { if (!data.length) return; ordered.push({ data, ...metadata }); ordered.start(); ordered.drain() } }) : null
const kcpDecoder = kcp ? new (require('./kcp-stream.cjs').KcpRowDecoder)() : null
const tcpServer = kcp ? null : captureAddress(c.flow.serverAddress)
const tcpClient = kcp ? null : captureAddress(c.flow.clientAddress)
function packet(line) {
  if (!line.trim()) return
  if (kcp) {
    const normalized = kcpDecoder.push(line)
    if (!normalized) return
    const p = require('./kcp-stream.cjs').parseRow(normalized, c.kcp.remoteEndpoint, c.flow, c.pid ?? null)
    if (!p) return
    if (p.envelope !== c.kcp.envelope) throw Error('KCP envelope changed')
    counters.packets++
    for (const row of p.segments) kcp.push(row, { frame: p.frame, observedAt: observedAtFromPacketTime(p.time) })
    return
  }
  const a = mode === 'replay' ? line.split('\t') : null; let p
  if (a?.length === 8) {
    p = { frame: +a[0], time: a[1], src: captureAddress(a[3]), sport: +a[4], seq: +a[5], len: +a[6], hex: a[7] }
    if (String(c.replayInterfaceId) !== a[2]) throw Error('Unexpected replay interface')
  } else {
    p = parseTcpRow(line)
    if (!p) return
    const fromServer = p.src === tcpServer && p.sport === c.flow.serverPort
    const toClient = p.dst === tcpClient && p.dport === c.flow.clientPort
    if (tcpProbe && (p.iface !== String(tcpProbe.interfaceId) || !fromServer || !toClient)) return
    if (!fromServer) {
      const reverse = p.src === tcpClient && p.sport === c.flow.clientPort && p.dst === tcpServer && p.dport === c.flow.serverPort
      if (reverse && connectionBoundary(p)) connectionChanged()
      return
    }
    if (!toClient) throw Error('Unexpected connection')
    if (connectionBoundary(p)) connectionChanged()
  }
  if (p.src !== tcpServer || p.sport !== c.flow.serverPort) return
  const bytes = Buffer.from(p.hex, 'hex')
  if (bytes.length !== p.len) throw Error('Truncated packet')
  if (!bytes.length) return
  counters.packets++; ordered.push({ seq: p.seq, data: bytes, frame: p.frame, observedAt: observedAtFromPacketTime(p.time) })
  if (ordered.next !== null) ordered.drain()
}
// Windows append-only handles cannot be truncated. Use explicit write offsets
// on a read/write handle so reuse starts at byte zero after ftruncate, even
// though the OS file pointer still refers to the previous buffer generation.
function writeRaw(line) {
  const bytes = Buffer.from(line + '\n')
  let offset = 0
  while (offset < bytes.length) {
    const n = fs.writeSync(rawFd, bytes, offset, bytes.length - offset, rawSize)
    if (n <= 0) throw Error('Capture spool write made no progress')
    offset += n; rawSize += n
  }
}
function pump() {
  if (stopped || (bindingWatcherExited && !stopping) || pending.size > 512) return
  try {
    if (tcpProbe && rawReadFd !== null) {
      const size = fs.fstatSync(rawReadFd).size
      if (size < rawSize || size > 32 * 1024 * 1024) throw Error('Diagnostic probe size or continuity invalid')
      rawSize = size
    }
    const began = Date.now()
    while (pending.size <= 512 && Date.now() - began < 4) {
      const nl = rawPending.indexOf('\n')
      if (nl >= 0) { const line = rawPending.slice(0, nl); rawPending = rawPending.slice(nl + 1); packet(line); continue }
      if (rawOffset >= rawSize) {
        if (rawFd !== null && !rawPending && rawSize >= 8 * 1024 * 1024) {
          fs.ftruncateSync(rawFd, 0); rawSize = rawOffset = 0
        }
        break
      }
      const bytes = Buffer.alloc(Math.min(65536, rawSize - rawOffset)), n = fs.readSync(rawReadFd, bytes, 0, bytes.length, rawOffset)
      rawOffset += n; rawPending += bytes.subarray(0, n).toString('utf8')
      if (rawPending.length > 16 * 1024 * 1024) throw Error('Oversized capture row')
    }
  } catch (e) { fail(e.message) }
}
function schedulePump() {
  if (pumpScheduled || stopped) return
  pumpScheduled = true
  setImmediate(() => { pumpScheduled = false; if (!stopped) pump() })
}
function fail(reason, bindingFailure = null) {
  if (stopped) return
  failing = true
  latest.health = { status: 'invalid', stale: true, session: 'invalid', gap: /gap/i.test(reason), reason }
  if (bindingFailure) latest.health.bindingFailure = bindingFailure
  finish('invalid')
}
function failBinding(code, pathDifference) {
  if (stopped) return
  if (!bindingReason(code)) code = 'binding_watcher_invalid_response'
  const reason = bindingReason(code)
  const diagnostic = { code, reason, at: new Date().toISOString(), phase: bindingVerified ? 'recheck' : 'initial',
    transport: kcp ? 'kcp' : 'tcp' }
  const difference = safeImagePathDifference(code, pathDifference)
  if (difference) diagnostic.imagePathDifference = difference
  // This small per-session file survives subsequent retries and operator stop.
  write('binding-failure.json', diagnostic)
  fail(reason, diagnostic)
}
function connectionChanged() {
  // Keep the game's TCP reconnect reason structured so the service and UI do
  // not fall back to the generic "capture pipeline exited" recovery copy.
  failBinding('binding_transport_changed')
  throw Error('Connection changed; bind again')
}
function monitorBinding(child) {
  readline.createInterface({ input: child.stdout }).on('line', line => {
    if (stopped) return
    let result
    try { result = JSON.parse(line) } catch { return failBinding('binding_watcher_invalid_response') }
    if (result?.valid !== true || result.code != null) {
      return failBinding(result?.valid === false ? result.code : null, result?.imagePathDifference)
    }
    bindingVerified = true
    lastBindWall = Date.now()
  })
  child.on('error', () => failBinding('binding_watcher_unavailable'))
  // Stop taking new input at exit, but let stdout drain so an already emitted
  // specific failure wins over the generic close reason.
  child.on('exit', () => { bindingWatcherExited = true })
  child.on('close', () => { if (!stopped && !stopping) failBinding('binding_watcher_unavailable') })
  child.stderr.on('data', b => ledger.append(path.join(out, 'binding.stderr.txt'), b.toString()))
}
async function requestStop() {
  if (stopped || stopping) return
  stopping = true
  clearInterval(tick)
  const captureClosed = capture && capture.exitCode === null ? new Promise(resolve => capture.once('close', resolve)) : Promise.resolve()
  capture?.kill(); watcher?.kill()
  await Promise.race([captureClosed, wait(500)])
  inputLines?.close(); process.stdin.pause()
  // Decode the bytes already on disk before closing the ledgers. Keep a
  // bounded deadline and expose any remainder in completion.json.
  const deadline = Date.now() + 5000
  while (!stopped && Date.now() < deadline) {
    pump()
    if (rawOffset >= rawSize && !rawPending && !pending.size && probeClosed()) break
    await wait(10)
  }
  if (!stopped) finish()
}
function finish(status = 'stopped') {
  if (stopped) return
  stopped = true
  inputLines?.close(); process.stdin.destroy()
  for (const timer of [tick, pumpTimer, startTimer, publishTimer]) clearTimeout(timer)
  capture?.kill(); watcher?.kill(); py.kill()
  if (!failing) latest.health = { ...latest.health, status, stale: mode === 'live', session: mode === 'live' ? 'stopped' : 'recorded' }
  publishBuffMonitor(true)
  void buffPublisher.close(250)
  publish(true); ledger.close()
  if (rawFd !== null) fs.closeSync(rawFd)
  if (rawReadFd !== null) fs.closeSync(rawReadFd)
  write('completion.json', { at: new Date().toISOString(), status, failed: failing, ...counters, pendingMessages: pending.size,
    unparsedCaptureBytes: rawSize - rawOffset + Buffer.byteLength(rawPending), incompleteTailBytes: blocks.buf.length,
    ...(tcpProbe ? { diagnosticProbeClosed: probeClosed() } : {}),
    ...(latest.health.bindingFailure ? { bindingFailure: latest.health.bindingFailure } : {}) })
  publisher.close().then(() => { process.exitCode = failing ? 1 : 0 })
}
const wait = ms => new Promise(resolve => setTimeout(resolve, ms))
process.on('SIGINT', requestStop); process.on('SIGTERM', requestStop)
;(async () => {
  await Promise.race([ready, new Promise((_, reject) => { const t = setTimeout(() => reject(Error('Decoder startup timeout')), 10000); t.unref() })])
  if (stopped) return
  if (mode === 'replay') await refreshBuffSelection()
  else void refreshBuffSelection()
  publish(true)
  publishBuffMonitor(true)
  if (mode === 'replay') {
    fs.copyFileSync(opts.replay, path.join(out, 'transport.private.tsv'))
    const lines = readline.createInterface({ input: fs.createReadStream(opts.replay), crlfDelay: Infinity })
    for await (const line of lines) {
      packet(line); if (ordered.next === null && ordered.pending.length >= 8) ordered.start()
      while (pending.size > 512 && !stopped) await wait(10)
      if (stopped) return
    }
    ordered.start(); ordered.drain()
    if (ordered.pending.length || kcp?.pending.size) throw Error('Replay ends with a transport gap')
    while (pending.size && !stopped) await wait(10)
    finish('replay-complete'); return
  }
  watcher = spawn('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', path.join(__dirname, 'p1-live-session-watch.ps1'), '-Config', configPath], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  monitorBinding(watcher)
  for (let n = 0; n < 100 && (!bindingVerified || bindingWatcherExited) && !stopped; n++) await wait(100)
  if (stopped) return
  if (!bindingVerified || bindingWatcherExited) { failBinding('binding_watcher_timeout'); return }
  // In diagnostic mode the service retains ownership of the same capture.
  if (tcpProbe) rawReadFd = fs.openSync(path.join(probeDir, 'capture.private.tsv'), 'r')
  else {
    rawFd = fs.openSync(path.join(out, 'transport.private.tsv'), 'w+'); rawReadFd = fs.openSync(path.join(out, 'transport.private.tsv'), 'r')
  }
  if (kcp) {
    process.stdin.on('end', () => { if (!stopped && !stopping) { if (fs.existsSync(path.join(out, 'stop'))) requestStop(); else fail('KCP capture handoff closed') } })
    inputLines = readline.createInterface({ input: process.stdin }).on('line', s => { if (!stopped && (!bindingWatcherExited || stopping)) try { writeRaw(s); schedulePump() } catch (e) { fail(e.message) } })
  } else if (!tcpProbe) {
  const filter = tcpFilter([c.flow], true)
  // Read Npcap directly: tshark/dumpcap hold packets ~250ms in its capture timer,
  // while this helper emits the identical 15-column TSV within a few milliseconds.
  capture = spawn(c.python, ['-u', path.join(__dirname, 'p1-live-capture.py'), '-i', c.captureInterface, '-f', filter], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  capture.on('error', e => fail(e.message)); capture.on('exit', () => { if (!stopped && !stopping) fail('Capture process stopped') })
  capture.stderr.on('data', b => ledger.append(path.join(out, 'capture.stderr.txt'), b.toString()))
   readline.createInterface({ input: capture.stdout }).on('line', s => { if (!stopped && (!bindingWatcherExited || stopping)) try { writeRaw(s); schedulePump() } catch (e) { fail(e.message) } })
  }
  pumpTimer = setInterval(pump, 10)
  startTimer = setTimeout(() => { try { ordered.start() } catch (e) { fail(e.message) } }, 1000)
  const began = Date.now()
  tick = setInterval(() => {
    try {
      if (!pending.size) checkpoints.poll()
      if (fs.existsSync(path.join(out, 'stop')) || Date.now() - began > 1000 * Number(opts.duration || 43200)) { requestStop(); return }
      if (tcpProbe && probeClosed()) throw Error('Diagnostic probe capture ended')
      if (Date.now() - lastBindWall > 8000) { failBinding('binding_watcher_timeout'); return }
      if (bindingWatcherExited) return
      if (ordered.next === null) ordered.start()
      ordered.tick()
      kcp?.tick()
      latest.health = { status: lastStatisticWall ? 'healthy' : 'waiting', session: 'valid', stale: !lastStatisticWall || Date.now() - lastStatisticWall > 3500,
        gap: !!ordered.gapSince, reason: lastStatisticWall ? 'Waiting for next server counter' : 'Capture active; no server statistics yet' }
      void refreshBuffSelection()
      publishBuffMonitor()
      publish()
    } catch (e) { fail(e.message) }
  }, 1000)
})().catch(e => fail(e.message))
