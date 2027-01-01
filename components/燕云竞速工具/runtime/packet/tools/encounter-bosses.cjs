'use strict'
const config = require('../config/boss-entities.json')
const fs = require('node:fs'), path = require('node:path')
const templatesByGroup = new Map(), templatesByDungeon = new Map()
const observationTemplates = new Set(config.observationTemplateIds || [])
for (const [sid, group] of Object.entries(config.bossNameTemplates || {})) {
  const dungeon = new Map()
  templatesByDungeon.set(Number(sid), dungeon)
  for (const [npcNo, ids] of Object.entries(group)) {
    dungeon.set(Number(npcNo), new Set(ids))
    if (!templatesByGroup.has(Number(npcNo))) templatesByGroup.set(Number(npcNo), new Set())
    for (const id of ids) templatesByGroup.get(Number(npcNo)).add(id)
  }
}
const noTemplates = new Set()

function uiResource(name) {
  const relative = `yylogs/resources/${name}`
  const file = [path.resolve(__dirname, '../../..', relative), path.resolve(__dirname, '../../../..', relative)]
    .find(value => fs.existsSync(value))
  return file ? require(file) : null
}

let multiplayerDungeons
function isMultiplayerDungeon(sid) {
  if (!Number.isSafeInteger(sid) || sid <= 0) return false
  if (multiplayerDungeons === undefined) {
    const catalog = uiResource('pve_dungeons.json')
    const entries = catalog?.schema === 'yylogs.pve-dungeon-catalog/1' ? catalog.entries : null
    multiplayerDungeons = new Set(Object.entries(entries || {}).filter(([, row]) =>
      typeof row?.name === 'string' && !row.name.startsWith('单人') &&
      (row.name.startsWith('多人') || /(?:^|[-·])(?:[2-9]|[1-9]\d)人(?:$|[-·]|普通|竞速|挑战|自选)/u.test(row.name)))
      .map(([id]) => Number(id)))
  }
  return multiplayerDungeons.has(sid)
}

function bossTemplates(sid, npcNo) {
  if (!Number.isSafeInteger(npcNo) || npcNo <= 0) return noTemplates
  return Number.isSafeInteger(sid) && sid > 0 ? templatesByDungeon.get(sid)?.get(npcNo) || noTemplates :
    templatesByGroup.get(npcNo) || noTemplates
}

let damageKinds
function isDamage(point) {
  if (damageKinds === undefined) {
    const catalog = uiResource('calcpoint_kinds.json')
    damageKinds = catalog?.schema === 'yylogs.calcpoint-kinds/1' && catalog.variant === 'ordinary' &&
      catalog.table === 'calcpoint' ? catalog.kinds : null
  }
  return damageKinds?.[point] === 1
}

// Presentation only. AOI may omit a boss's entity template while its wire ID
// is still the recipient of both party attacks and public Buff updates.
class DebuffTarget {
  constructor() { this.key = null; this.rows = new Map(); this.previous = undefined; this.inferred = null }
  observe(key, hits, buffs, roster, boundNpcs) {
    if (key !== this.key) { this.key = key; this.rows.clear(); this.previous = undefined; this.inferred = null }
    if (!key || !roster.size) return null
    const verified = boundNpcs.length === 1 && !roster.has(boundNpcs[0]) ? boundNpcs[0] : null
    if (verified) return verified
    let changed = roster !== this.previous
    this.previous = roster
    const get = actor => {
      if (!identity(actor) || roster.has(actor)) return null
      if (!this.rows.has(actor) && this.rows.size < 512) this.rows.set(actor, { damage: 0, hits: 0, buff: false })
      return this.rows.get(actor)
    }
    for (const row of hits) {
      if (!roster.has(row.sourceActorHash) || !Number.isFinite(row.amount) || row.amount <= 0 || !isDamage(row.rawCalcpointId)) continue
      const candidate = get(row.targetActorHash)
      if (candidate) { candidate.damage += row.amount; candidate.hits++; changed = true }
    }
    for (const row of buffs) {
      if (row.kind === 'invalidation') {
        if (row.targetActorHash == null) { this.rows.clear(); changed = true }
        else changed = this.rows.delete(row.targetActorHash) || changed
      } else if (row.bag === 'ac_buffs' && (row.targetClass == null || row.targetClass === 'Npc') &&
          roster.has(row.sourceActorHash) && ['apply_candidate', 'update', 'snapshot'].includes(row.kind)) {
        const candidate = get(row.targetActorHash)
        if (candidate && !candidate.buff) { candidate.buff = true; changed = true }
      }
    }
    if (!changed) return this.inferred
    let total = 0, strongest = null, second = 0
    for (const [actor, row] of this.rows) {
      if (roster.has(actor)) continue
      total += row.damage
      if (!strongest || row.damage > strongest[1].damage) {
        second = strongest?.[1].damage || 0
        strongest = [actor, row]
      } else second = Math.max(second, row.damage)
    }
    this.inferred = strongest && strongest[1].buff && strongest[1].hits >= 3 &&
      strongest[1].damage * 2 > total && strongest[1].damage >= 2 * second ? strongest[0] : null
    return this.inferred
  }
}

// Match packet_records.encounter_boss_ids: dungeon mechanisms are identities,
// but only a unique Boss HUD template disambiguates multiple bound entities.
function encounterBossIds(context, npcNo, templateIds = config.observationTemplateIds || []) {
  const npcs = context?.npcs || []
  const identity = v => typeof v === 'string' && v.length > 0 && v.length <= 160
  if (npcs.some(n => Object.hasOwn(n, 'dungeonSerialId'))) {
    const bound = new Set(npcs.filter(n => identity(n.actorHash) && n.entityClass === 'Npc' &&
      Number.isSafeInteger(n.dungeonSerialId) && n.dungeonSerialId >= 0).map(n => n.actorHash))
    if (bound.size <= 1) return [...bound]
    const templates = new Set(templateIds)
    const configured = new Set(npcs.filter(n => bound.has(n.actorHash) && templates.has(n.npcTemplateNo)).map(n => n.actorHash))
    return configured.size === 1 ? [...configured] : []
  }
  const matched = new Set(npcs.filter(n => identity(n.actorHash) && n.npcTemplateNo === npcNo).map(n => n.actorHash))
  return matched.size === 1 ? [...matched] : []
}
// Prefer the current dungeon's mapped Boss template, then fall back to the
// entity with the most valid HP and Qi observations.
class EncounterTargets {
  constructor(catalog = config) { this.config = catalog; this.key = null; this.rows = new Map() }
  align(clock) {
    const key = clock?.startObservedAt ? JSON.stringify([clock.spaceHash, clock.startObservedAt]) : null
    if (key !== this.key) { this.key = key; this.rows.clear() }
    return key
  }
  consume(events) {
    if (!this.key) return
    for (const row of events) {
      if (row.kind === 'npc-health' && row.available === true && validHealth(row)) {
        const prior = this.rows.get(row.actorHash) || {hpCount:0,qiCount:0,qiState:false}
        this.rows.set(row.actorHash, {hpCount:prior.hpCount+1,
          qiCount:prior.qiCount+(prior.qiState ? 1 : 0),qiState:prior.qiState,
          template:row.npcTemplateNo ?? prior.template,visible:true})
      } else if (row.kind === 'target-qi-state' && identity(row.targetActorHash) &&
          typeof row.currentQi === 'number' && Number.isFinite(row.currentQi) && !row.reason) {
        const prior = this.rows.get(row.targetActorHash) || {hpCount:0,qiCount:0,qiState:false}
        this.rows.set(row.targetActorHash, {...prior,hpCount:prior.hpCount,qiCount:prior.qiCount+1,
          qiState:true,template:prior.template})
      } else if (row.kind === 'target-qi-state' && identity(row.targetActorHash) && row.reason) {
        const prior = this.rows.get(row.targetActorHash)
        if (prior) this.rows.set(row.targetActorHash, {...prior,qiState:false})
      } else if (row.kind === 'npc-health' && row.available === false &&
          !['unsupported-health-build','incomplete-health-snapshot'].includes(row.reason)) {
        const prior = this.rows.get(row.actorHash)
        this.rows.set(row.actorHash, {...prior, hpCount:prior?.hpCount || 0, qiCount:prior?.qiCount || 0,
          qiState:false,visible:false})
      }
    }
  }
  verifiedIds(context, npcNo, templates = bossTemplates(context?.dungeonSid, npcNo)) {
    const result = new Set()
    for (const npc of context?.npcs || []) {
      if (npc.entityClass === 'Npc' && npc.dungeonSerialId >= 0 && templates.has(npc.npcTemplateNo) &&
          this.rows.get(npc.actorHash)?.visible !== false) result.add(npc.actorHash)
    }
    for (const [actor, row] of this.rows) if (row.visible && templates.has(row.template)) result.add(actor)
    return [...result]
  }
  resourceTarget(clock, timer, scene) {
    if (timer?.phase !== 'active' || !identity(timer.key) || !identity(clock?.spaceHash) ||
        !Number.isFinite(Date.parse(clock.startObservedAt)) || clock.endObservedAt ||
        timer.startObservedAt !== clock.startObservedAt || timer.spaceHash !== clock.spaceHash ||
        scene?.present !== true || scene.spaceHash !== clock.spaceHash) return null
    const context = clock.identityContext?.spaceHash === clock.spaceHash ? clock.identityContext : null
    // Before the first counter publishes a Boss group, only use an unambiguous
    // catalog match from the confirmed dungeon. Never use the DPS damage target.
    const groups = templatesByDungeon.get(context?.dungeonSid)
    const templates = clock.npcNo == null && groups
      ? new Set([...groups.values()].flatMap(ids => [...ids]))
      : bossTemplates(context?.dungeonSid, clock.npcNo)
    let ids = this.verifiedIds(context, clock.npcNo, templates)
    // Some dungeons expose the Boss HUD entity in observationTemplateIds but
    // omit it from the per-dungeon/name mapping. Reuse it only when the
    // identity context binds exactly one such NPC and it has real samples.
    if (!ids.length && context?.npcs?.length) {
      const observed = new Set()
      for (const npc of context.npcs) {
        const row = this.rows.get(npc.actorHash)
        if (npc.entityClass === 'Npc' && Number.isSafeInteger(npc.dungeonSerialId) &&
            npc.dungeonSerialId >= 0 && observationTemplates.has(npc.npcTemplateNo) &&
            row?.visible !== false && row && row.hpCount + row.qiCount > 0) observed.add(npc.actorHash)
      }
      ids = [...observed]
    }
    return ids.length === 1 && identity(ids[0])
      ? { actor: ids[0], pull: timer.key, spaceHash: clock.spaceHash, startObservedAt: clock.startObservedAt,
        multiplayer: isMultiplayerDungeon(context?.dungeonSid),
        // 官方 0.5.7 双血条 / 气竭规则要用到的身份上下文（副本号、场次号、统计号、NPC 元组）
        dungeonSid: context?.dungeonSid ?? null, dungeonGameId: context?.dungeonGameId ?? null,
        statisticNpcNo: clock.npcNo ?? null, npcs: context?.npcs || [] } : null
  }
  observedBoss(context, npcNo) {
    const templates = bossTemplates(context?.dungeonSid, npcNo)
    const ids = this.verifiedIds(context, npcNo, templates).filter(actor => {
      const row = this.rows.get(actor)
      return row && row.visible !== false && row.hpCount + row.qiCount > 0
    })
    const candidates = ids.length ? ids : (context?.npcs || []).filter(npc => {
      const row = this.rows.get(npc.actorHash)
      return npc.entityClass === 'Npc' && Number.isSafeInteger(npc.dungeonSerialId) &&
        npc.dungeonSerialId >= 0 && observationTemplates.has(npc.npcTemplateNo) &&
        row?.visible !== false && row && row.hpCount + row.qiCount > 0
    }).map(npc => npc.actorHash)
    return candidates.length === 1
      ? { actor: candidates[0], template: this.rows.get(candidates[0])?.template ||
        context?.npcs?.find(npc => npc.actorHash === candidates[0])?.npcTemplateNo }
      : null
  }
  sawMappedBoss(context, npcNo) {
    const templates = bossTemplates(context?.dungeonSid, npcNo)
    return [...this.rows.values()].some(row => templates.has(row.template)) ||
      (context?.npcs || []).some(npc => npc.entityClass === 'Npc' && npc.dungeonSerialId >= 0 &&
        templates.has(npc.npcTemplateNo))
  }
  ids(context, npcNo) {
    const configured = this.config.bossNameTemplates?.[String(context?.dungeonSid)] || {}
    const named = new Set(configured[String(npcNo)] || Object.values(configured).flat())
    const npcs = new Map((context?.npcs || []).filter(n => identity(n.actorHash) &&
      (!n.entityClass || n.entityClass === 'Npc')).map(n => [n.actorHash,n]))
    const candidates = [...this.rows].filter(([actor,row]) => row.hpCount > 0 || npcs.has(actor))
    const matches = ([actor,row]) => named.has(row.template || npcs.get(actor)?.npcTemplateNo)
    const rows = candidates.sort((a,b) => Number(matches(b)) - Number(matches(a)) ||
      (b[1].hpCount + b[1].qiCount) - (a[1].hpCount + a[1].qiCount) ||
      b[1].hpCount - a[1].hpCount || b[1].qiCount - a[1].qiCount ||
      (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0))
    return rows.length ? [rows[0][0]] : encounterBossIds(context, npcNo)
  }
}
function identity(value) {
  return typeof value === 'string' && value.length > 0 && value.length <= 160
}
function validHealth(row) {
  return identity(row.actorHash) &&
    typeof row.currentHp === 'number' && Number.isFinite(row.currentHp) &&
    typeof row.maxHp === 'number' && Number.isFinite(row.maxHp) && row.maxHp > 0 &&
    row.maxHp <= 1e15 && row.currentHp >= 0 && row.currentHp <= row.maxHp
}
module.exports = { encounterBossIds, EncounterTargets, DebuffTarget, bossTemplates }
