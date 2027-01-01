'use strict'
const catalog = require('../config/boss-entities.json')
class BossHealth {
  constructor(config = catalog) { this.config = config; this.entities = new Map(); this.revision = 0; this.ending = null }
  counterTarget(npcNo, actors, sid = null) {
    if (!Number.isSafeInteger(npcNo) || npcNo <= 0) return null
    const catalog = this.config.bossNameTemplates || {}
    const groups = Number.isSafeInteger(sid) && sid > 0 ? [catalog[sid] || {}] : Object.values(catalog)
    const templates = new Set(groups.flatMap(rows => rows[npcNo] || []))
    if (templates.size !== 1) return null
    const candidates = [...this.entities.values()].filter(row => templates.has(row.npcTemplateNo) &&
      !actors.some(actor => actor.idHash === row.actorHash))
    return candidates.length === 1 ? candidates[0] : null
  }
  rememberEncounterEnd(clock, actors) {
    const sample = this.counterTarget(clock.npcNo, actors, clock.identityContext?.dungeonSid)
    const end = Date.parse(clock.endObservedAt), age = end - Date.parse(sample?.observedAt)
    this.ending = sample?.available && age >= 0 && age <= 5000 &&
      sample.maxHp > 0 && sample.currentHp <= sample.maxHp && sample.currentHp > sample.maxHp * .005
      ? { space: clock.spaceHash, start: clock.startObservedAt, sample, end, lowHpSeen: false } : null
  }
  livingAtEnd(clock) {
    const ending = this.ending
    return ending && !ending.lowHpSeen && ending.space === clock.spaceHash &&
      ending.start === clock.startObservedAt && ending.end === Date.parse(clock.endObservedAt) ? ending.sample : null
  }
  consume(event, observedAt) {
    if (event.kind !== 'npc-health') return false
    const id = String(event.npcTemplateNo), meta = this.config.entities[id]
    if (!event.actorHash) return false
    const ending = this.ending
    // The end sample must survive late HP updates and AOI invalidation. A
    // subsequent near-zero sample for that same entity still vetoes reset.
    if (ending?.sample.actorHash === event.actorHash && ending.sample.npcTemplateNo === event.npcTemplateNo &&
        Date.parse(observedAt) >= ending.end && event.available === true && event.maxHp > 0 &&
        Number.isFinite(event.currentHp) && event.currentHp >= 0 && event.currentHp <= event.maxHp * .005) {
      ending.lowHpSeen = true
    }
    if (!meta) return this.entities.delete(event.actorHash)
    if (event.reason?.startsWith('observed_aoi_') || ['guid_rebound', 'space-data-reset', 'space-snapshot', 'entity-class-changed'].includes(event.reason)) {
      this.entities.delete(event.actorHash)
    } else {
      this.entities.set(event.actorHash, { actorHash: event.actorHash, npcTemplateNo: event.npcTemplateNo,
        currentHp: event.currentHp, maxHp: event.maxHp, available: !!event.available,
        virtualCurrentHp: event.virtualCurrentHp, virtualMaxHp: event.virtualMaxHp,
        virtualAvailable: event.virtualAvailable === true,
        group: meta.group || null, role: meta.role || null, observedAt })
    }
    this.revision++; return true
  }
  snapshot() {
    const rows = [...this.entities.values()], groups = new Set(rows.map(r => r.group).filter(Boolean))
    for (const group of groups) for (const id of Object.keys(this.config.groups[group].members)) {
      if (!rows.some(r => r.group === group && String(r.npcTemplateNo) === id)) {
        rows.push({ actorHash: group + ':' + id, npcTemplateNo: Number(id), group,
          role: this.config.entities[id].role, available: false, currentHp: null, maxHp: null,
          virtualCurrentHp: null, virtualMaxHp: null, virtualAvailable: false, observedAt: null })
      }
    }
    rows.sort((a,b) => String(a.group || a.npcTemplateNo).localeCompare(String(b.group || b.npcTemplateNo)) ||
      (a.role === 'body' ? -1 : b.role === 'body' ? 1 : a.actorHash.localeCompare(b.actorHash)))
    return { schemaVersion: 1, revision: this.revision, rows }
  }
}
const ratio = (current, max) => Number.isFinite(current) && Number.isFinite(max) &&
  0 <= current && current <= max && max > 0 && max <= 1e15 ? current / max : null
// 官方 0.5.7 app/boss-qi.cjs：气竭基础 10 秒，Boss 身上的延长实例每层 +0.2 秒。
const QI_RECOVERY_BASE_MS = 10000
const QI_EXTENSION_MS_PER_STACK = 200
const QI_MAX_STACKS_BY_BUFF = { 200172: 20, 200173: 10 }
const QI_MARK_KINDS = new Set(['apply_candidate', 'snapshot', 'update', 'field_patch'])
// 官方 0.5.7 config/encounter-display-names.json splitHp + scoped-catalog 同一条目的真身元组。
// 只在副本 / 场次 / 统计号 / 真身四元组全部对上时才切双血条；任何一项没观测到都按未知处理。
const SPLIT_HP_NPC_KEYS = ['npcTemplateNo', 'customValueId', 'serialId', 'dungeonSerialId']
const SPLIT_HP_RULES = [
  { dungeonSid: 248, dungeonGameId: 571, statisticNpcNo: 149,
    real: { npcTemplateNo: 22800004, customValueId: 228000043, serialId: 2, dungeonSerialId: 2 },
    fake: { npcTemplateNo: 22800007, customValueId: 228000073, serialId: 4, dungeonSerialId: 4 } },
  { dungeonSid: 250, dungeonGameId: 572, statisticNpcNo: 149,
    real: { npcTemplateNo: 22800004, customValueId: 228000042, serialId: 2, dungeonSerialId: 2 },
    fake: { npcTemplateNo: 22800007, customValueId: 228000072, serialId: 4, dungeonSerialId: 4 } },
]

// Display state for only the confirmed Boss of the active pull. No sampling:
// values come from the same decoded events as the saved HP and Qi timelines.
class LiveBossResources {
  constructor(config = catalog) {
    this.entityMeta = new Map(Object.entries(config.entities || {}).map(([template, meta]) => [Number(template), meta]))
    this.groupMembers = new Map()
    for (const [template, meta] of this.entityMeta) {
      if (!meta?.group) continue
      const members = this.groupMembers.get(meta.group) || []
      members.push({ template, role: meta.role })
      this.groupMembers.set(meta.group, members)
    }
    this.reset()
  }
  reset() {
    this.key = null; this.multiplayer = false; this.hp = this.virtualHp = this.qi = null
    this.hpNumbers = this.virtualNumbers = null
    this.group = null; this.groupHp = new Map()
    this.clearQiRecovery()
    this.split = null
  }
  clearQiRecovery() {
    this.qiValue = null; this.qiMarks = new Map()
    this.qiWeak = false; this.qiRecovery = null
  }
  align(target) {
    const key = target ? JSON.stringify([target.spaceHash, target.pull, target.startObservedAt, target.actor]) : null
    const multiplayer = target?.multiplayer === true
    if (key === this.key) {
      if (this.multiplayer === multiplayer) return false
      this.multiplayer = multiplayer
      this.clearQiRecovery()
      return true
    }
    this.reset()
    this.key = key
    this.multiplayer = multiplayer
    return true
  }
  comparable() {
    return JSON.stringify([this.hp, this.virtualHp, this.qi, this.hpNumbers, this.virtualNumbers,
      this.qiWeak, this.qiRecovery, this.split])
  }
  observe(target, events, observedAt, buffEvents = []) {
    const changed = this.align(target)
    const time = Date.parse(observedAt)
    if (!target || !Number.isFinite(time) || time < Date.parse(target.startObservedAt)) return changed
    const before = this.comparable()
    for (const row of events) {
      if (row.kind === 'npc-health') {
        const meta = this.entityMeta.get(Number(row.npcTemplateNo)), invalid = row.available === false &&
          !['unsupported-health-build', 'incomplete-health-snapshot'].includes(row.reason)
        if (row.actorHash === target.actor) {
          const hpRatio = ratio(row.currentHp, row.maxHp)
          this.hp = row.available === true ? hpRatio : null
          this.hpNumbers = row.available === true && Number.isFinite(hpRatio)
            ? { current: row.currentHp, max: row.maxHp } : null
          if (meta?.group) this.group = meta.group
          if (invalid) {
            this.hp = this.hpNumbers = this.qi = null
            this.group = null
            this.groupHp.clear()
            this.virtualNumbers = null
            this.clearQiRecovery()
          }
        }
        if (meta?.group) {
          const rows = this.groupHp.get(meta.group) || new Map(), value = ratio(row.currentHp, row.maxHp)
          if (row.available === true && Number.isFinite(value))
            rows.set(row.actorHash, { template: Number(row.npcTemplateNo), value,
              current: row.currentHp, max: row.maxHp })
          else if (invalid) rows.delete(row.actorHash)
          if (rows.size) this.groupHp.set(meta.group, rows)
          else this.groupHp.delete(meta.group)
        }
      } else if (row.kind === 'target-qi-state' && row.targetActorHash === target.actor) {
        this.qi = row.reason ? null : ratio(row.currentQi, row.maxQi)
        this.observeQiState(row, time)
      }
    }
    // 官方 BossQi：Boss 身上 200172 / 200173 的实例层数决定气竭延长量（不再限定多人本）
    this.observeQiMarks(target, buffEvents, time)
    this.readQi(time)
    // A group's second HUD bar is the paired soul entity's real HP. Keep the
    // display absent for normal Bosses and whenever no valid companion sample
    // has been observed in this pull.
    if (this.group && this.hp != null) {
      const members = this.groupMembers.get(this.group) || []
      const souls = members.filter(member => member.role === 'soul')
      const rows = this.groupHp.get(this.group)
      const soulHp = souls.length === 1 && rows
        ? [...rows.values()].filter(row => row.template === souls[0].template) : []
      this.virtualHp = soulHp.length === 1 ? soulHp[0].value : null
      this.virtualNumbers = soulHp.length === 1 && Number.isFinite(this.virtualHp)
        ? { current: soulHp[0].current, max: soulHp[0].max } : null
    } else {
      this.virtualHp = null
      this.virtualNumbers = null
    }
    this.readSplit(target)
    return changed || before !== this.comparable()
  }
  // 官方 BossQi.resource：缺数 / 负数算这一条不可用；零真气只有在见过正数之后才叫「气竭」。
  observeQiState(row, time) {
    if (row.reason || !Number.isFinite(row.currentQi) || row.currentQi < 0) {
      this.qiValue = null
      this.qiMarks.clear()
      return
    }
    const previous = this.qiValue
    const weak = row.currentQi === 0 && row.weak === true && row.initial !== true
    const start = weak && previous?.weak ? previous.start : time
    this.qiValue = { current: row.currentQi, weak, start }
  }
  // 官方 BossQi.monitor：只认 Boss 身上 ac_buffs 里 200172 / 200173 的实例，层数按 charge_level 上限截。
  // 与官方唯一放宽处：抓包中途附着时实体类可能没标（null），此时按 Npc 认；显式标了别的类才排除。
  observeQiMarks(target, buffEvents, time) {
    for (const row of buffEvents) {
      if (row?.kind === 'invalidation') {
        if (row.bag && row.bag !== 'ac_buffs') continue
        if (row.reason === 'space-data-reset' || row.targetActorHash == null || row.targetActorHash === target.actor)
          this.qiMarks.clear()
        continue
      }
      if (!row || row.targetActorHash !== target.actor || row.bag !== 'ac_buffs' ||
          (row.targetClass != null && row.targetClass !== 'Npc') || !row.buffInstanceHash) continue
      const limit = QI_MAX_STACKS_BY_BUFF[row.buffNo]
      if (limit === undefined) continue
      if (row.kind === 'remove_candidate') { this.qiMarks.delete(row.buffInstanceHash); continue }
      if (!QI_MARK_KINDS.has(row.kind)) continue
      if (row.kind === 'field_patch' && !Object.hasOwn(row.changes || {}, 'charge_level')) continue
      // update 里是绝对层数：不加差值、不用技能等级
      const stacks = row.charge_level
      const valid = Number.isInteger(stacks) && stacks >= 0 && stacks <= limit
      this.qiMarks.set(row.buffInstanceHash, { at: time, stacks: valid ? stacks : null })
    }
  }
  // 官方 BossQi.read：倒计时 = 10s + 层数×0.2s − 已经过去的时间；同时挂多个实例或层数无效只给 weak。
  readQi(time) {
    this.qiWeak = false
    this.qiRecovery = null
    const value = this.qiValue
    if (!value || value.current !== 0 || value.weak !== true) return
    this.qiWeak = true
    const { start } = value
    if (!Number.isFinite(start) || time < start) return
    const marks = [...this.qiMarks.values()].filter(mark => mark.at >= start && mark.at <= time)
    if (marks.length > 1 || marks[0]?.stacks === null) return
    const extraMs = (marks[0]?.stacks ?? 0) * QI_EXTENSION_MS_PER_STACK
    const remaining = QI_RECOVERY_BASE_MS + extraMs - (time - start)
    // 到期本身不代表真气已经回了：这里只收起倒计时，weak 继续留着
    if (remaining > 0) this.qiRecovery = { startedAt: new Date(start).toISOString(),
      durationSeconds: (QI_RECOVERY_BASE_MS + extraMs) / 1000, extraMs, weak: true }
  }
  // 官方 splitReading：左真右假；假身只在战斗进行中（有有效目标）且恰好一个 peer 时才读。
  readSplit(target) {
    this.split = null
    const rule = SPLIT_HP_RULES.find(item => item.dungeonSid === target.dungeonSid &&
      item.dungeonGameId === target.dungeonGameId && target.statisticNpcNo === item.statisticNpcNo)
    if (!rule) return
    const npcs = Array.isArray(target.npcs) ? target.npcs : []
    const match = (npc, tuple) => SPLIT_HP_NPC_KEYS.every(key => npc?.[key] === tuple[key])
    if (!npcs.some(npc => npc?.actorHash === target.actor && match(npc, rule.real))) return
    const peers = npcs.filter(npc => npc?.actorHash && npc.actorHash !== target.actor &&
      (!npc.entityClass || npc.entityClass === 'Npc') && match(npc, rule.fake))
    let fake = null
    if (peers.length === 1) {
      const group = this.entityMeta.get(rule.fake.npcTemplateNo)?.group
      const value = this.groupHp.get(group)?.get(peers[0].actorHash)?.value
      if (Number.isFinite(value)) fake = value
    }
    // 缺测的一侧给 null，绝不继承另一侧
    this.split = { real: Number.isFinite(this.hp) ? this.hp : null, fake }
  }
  snapshot(target, transportValid) {
    if (!transportValid) target = null
    this.align(target)
    return { startObservedAt: target?.startObservedAt ?? null, spaceHash: target?.spaceHash ?? null,
      hp: this.hp, virtualHp: this.virtualHp, qi: this.qi,
      hpCurrent: this.hpNumbers?.current ?? null, hpMax: this.hpNumbers?.max ?? null,
      virtualHpCurrent: this.virtualNumbers?.current ?? null,
      virtualHpMax: this.virtualNumbers?.max ?? null,
      ...(this.qiWeak ? { qiWeak: true } : {}),
      ...(this.qiRecovery ? { qiRecovery: this.qiRecovery } : {}),
      ...(this.split ? { split: this.split } : {}) }
  }
}

module.exports = { BossHealth, LiveBossResources }
