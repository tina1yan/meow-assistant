// SPDX-License-Identifier: GPL-3.0-or-later
// 无身份战斗空间（试炼/挑战等中途接入）的 Boss 血量/真气兜底。
//
// 这类空间抓包从战斗空间内部开始：没有 AreaCreateEntityMsg（实体类未知）、
// 没有 attr/salt、没有 SpaceData 重置。能看到的只有：
//   * attr/HP：加盐 64 位位型；缺 salt 直接用 xor 解读出的是假值（会把 82%
//     假读成 97%，随后校验失败又冻结在错值上）；
//   * attr/dynamic_attr['2']：明文真气当前值 / 上限（'2_MAX'）。
// 只有正常 resourceTarget 选不出 Boss 时才由管线回退到这里：
//   1. 按「非玩家角色 + 吃伤害 + 有原生观测」挑出 Boss actor；
//   2. HP 上限取本场 npcNo 的唯一模板在 boss-resource-defaults.json 里的整值；
//   3. HP 百分比用「满血 - 本场该 actor 累计伤害」逐条推算（单体/单人试炼里
//      每条伤害通知都能看到）；如果第一条 attr/HP 恰好出现在受伤前（满血），
//      还能反推出 salt 并用明文 HP 做二次校准，伤害记账与明文对不上就退回记账；
//      多人/队友也打了伤害或没有数值伤害时宁可不显示，不输出假百分比；
//   4. 真气直接按明文输出（上限先用 '2_MAX' 实测，其次默认表）。
// 有身份的副本路径（BossHealthStream / TargetResourceStream / EncounterTargets）
// 完全不受影响。
'use strict'
const fs = require('node:fs'), path = require('node:path')

const MASK64 = (1n << 64n) - 1n
const identity = value => typeof value === 'string' && value.length > 0 && value.length <= 160
const finite = value => typeof value === 'number' && Number.isFinite(value)
const damageValue = row => {
  const value = finite(row?.hurt) && row.hurt >= 0 ? row.hurt : (finite(row?.amount) && row.amount >= 0 ? row.amount : null)
  return value
}

function loadDefaults() {
  try {
    const file = path.join(__dirname, '..', 'config', 'boss-resource-defaults.json')
    const data = JSON.parse(fs.readFileSync(file, 'utf8'))
    return data && typeof data === 'object' && data.bosses && typeof data.bosses === 'object' ? data.bosses : {}
  } catch { return {} }
}
function doubleBits(value) {
  const buffer = Buffer.alloc(8)
  buffer.writeDoubleLE(value, 0)
  return buffer.readBigUInt64LE(0)
}
function unsaltDouble(raw, salt) {
  try {
    const bits = (BigInt.asUintN(64, BigInt(raw)) ^ BigInt.asUintN(64, salt)) & MASK64
    const buffer = Buffer.alloc(8)
    buffer.writeBigUInt64LE(bits, 0)
    const value = buffer.readDoubleLE(0)
    return Number.isFinite(value) ? value : null
  } catch { return null }
}
function pullKeyOf(clock, timer) {
  return `${clock.spaceHash}|${clock.startObservedAt}|${timer.key}`
}

class OrphanBoss {
  constructor({ defaults = loadDefaults(), bossTemplates = () => new Set() } = {}) {
    this.defaults = defaults || {}
    this.learned = {}
    this.actorTemplates = new Map()
    this.bossTemplates = bossTemplates
    this.reset()
  }
  reset() {
    this.pull = null
    this.actors = new Map()
    this.selected = null
  }
  eligible(clock, timer, scene) {
    return timer?.phase === 'active' && identity(timer.key) && identity(clock?.spaceHash) &&
      Number.isFinite(Date.parse(clock?.startObservedAt)) && !clock.endObservedAt &&
      timer.startObservedAt === clock.startObservedAt && timer.spaceHash === clock.spaceHash &&
      scene?.present === true && scene.spaceHash === clock.spaceHash
  }
  templateFor(npcNo) {
    if (!Number.isSafeInteger(npcNo) || npcNo <= 0) return null
    let set
    try { set = this.bossTemplates(undefined, npcNo) } catch { return null }
    if (!set || set.size !== 1) return null
    const template = [...set][0]
    return Number.isSafeInteger(template) && template > 0 ? template : null
  }
  limitsFor(template) {
    if (template == null) return {}
    const row = this.learned[template] || {}
    const base = this.defaults[String(template)] || {}
    const maxHp = finite(base.maxHp) && base.maxHp > 0 ? base.maxHp : (finite(row.maxHp) && row.maxHp > 0 ? row.maxHp : null)
    const maxQi = finite(base.maxQi) && base.maxQi > 0 ? base.maxQi : (finite(row.maxQi) && row.maxQi > 0 ? row.maxQi : null)
    return { maxHp, maxQi }
  }
  node(actor) {
    let state = this.actors.get(actor)
    if (!state) {
      if (this.actors.size >= 64) return null
      state = { hpRawCount: 0, firstRaw: null, firstRawAtFull: false, hpLatest: null, hpFresh: false,
        salt: null, saltConfirmed: false, saltRejected: false,
        exactRaw: null, exactValue: null,
        damage: 0, damageAmount: 0, damageKnown: false, foreignDamage: false, hpEmitted: false,
        qiSeen: 0, qiLatest: null, qiFresh: false, qiInvalidated: false, qiMax: null,
        lastAt: 0 }
      this.actors.set(actor, state)
    }
    return state
  }
  learn(template, { maxHp, maxQi } = {}) {
    if (!Number.isSafeInteger(template) || template <= 0) return
    const row = this.learned[template] || (this.learned[template] = {})
    if (!finite(row.maxHp) && finite(maxHp) && maxHp > 0) row.maxHp = maxHp
    if (!finite(row.maxQi) && finite(maxQi) && maxQi > 0) row.maxQi = maxQi
  }
  // 正常副本的 npc-health / target-qi-state 也能给默认表补录（仅本进程内存）。
  learnFrom(events) {
    for (const row of events || []) {
      if (row?.kind === 'npc-health' && row.available === true && Number.isSafeInteger(row.npcTemplateNo) &&
          finite(row.maxHp) && row.maxHp > 0) {
        this.learn(row.npcTemplateNo, { maxHp: row.maxHp })
        if (identity(row.actorHash)) this.actorTemplates.set(row.actorHash, row.npcTemplateNo)
      } else if (row?.kind === 'target-qi-state' && identity(row.targetActorHash) &&
          !row.reason && finite(row.maxQi) && row.maxQi > 0) {
        const template = this.actorTemplates.get(row.targetActorHash)
        if (template != null) this.learn(template, { maxQi: row.maxQi })
      }
    }
  }
  // 本场该 actor 可用的 HP 真值：明文 salt 已校准时优先用解码值，否则用伤害记账推算。
  hpCurrent(state, limits, solo) {
    const maxHp = limits.maxHp
    if (!finite(maxHp) || maxHp <= 0) return null
    if (state.saltConfirmed && finite(state.exactValue)) {
      return { current: Math.max(0, Math.min(maxHp, state.exactValue)), max: maxHp }
    }
    if (!solo || state.foreignDamage || !state.damageKnown) return null
    return { current: Math.max(0, Math.min(maxHp, maxHp - state.damageAmount)), max: maxHp }
  }
  // 返回 { target, events }，或 null（不可用 / 尚未选出 Boss）。
  observe({ clock, timer, scene, events = [], damage = [], observedAt, isPlayer = () => false, reset = false, solo = true }) {
    this.learnFrom(events)
    if (reset || !this.eligible(clock, timer, scene)) { this.reset(); return null }
    const pull = pullKeyOf(clock, timer)
    if (this.pull !== pull) this.reset()
    this.pull = pull
    const now = Date.parse(observedAt)
    const time = Number.isFinite(now) ? now : 0
    const template = this.templateFor(clock.npcNo)
    const limits = this.limitsFor(template)
    for (const row of damage) {
      const target = row?.targetActorHash
      if (!identity(target) || isPlayer(target)) continue
      const state = this.node(target)
      if (!state) continue
      state.damage += 1
      if (time > state.lastAt) state.lastAt = time
      const source = row?.sourceActorHash
      if (!identity(source) || !isPlayer(source)) state.foreignDamage = true
      const amount = damageValue(row)
      if (amount != null) {
        state.damageKnown = true
        state.damageAmount += amount
        state.hpFresh = true
      }
    }
    for (const row of events || []) {
      if (row?.kind === 'orphan-hp') {
        const actor = row.actorHash
        if (!identity(actor) || isPlayer(actor)) continue
        const state = this.node(actor)
        if (!state) continue
        state.hpRawCount += 1
        state.exactRaw = row.hpRaw
        if (time > state.lastAt) state.lastAt = time
        if (state.firstRaw == null) {
          state.firstRaw = row.hpRaw
          // 只有第一条样本出现在本场累计伤害为 0 时，才可能是满血锚点；
          // 中途接入（第一条样本已经掉血）绝不能拿它当满血反推 salt。
          state.firstRawAtFull = state.damageAmount === 0
          if (state.firstRawAtFull && finite(limits.maxHp)) {
            try { state.salt = (doubleBits(limits.maxHp) ^ BigInt.asUintN(64, BigInt(state.firstRaw))) & MASK64 }
            catch { state.saltRejected = true; state.salt = null }
          }
        }
        if (state.salt == null && !state.saltRejected && state.firstRawAtFull && state.firstRaw != null &&
            finite(limits.maxHp)) {
          // npcNo/模板可能晚于首条样本才公布，拿到 maxHp 后回看满血锚点。
          try { state.salt = (doubleBits(limits.maxHp) ^ BigInt.asUintN(64, BigInt(state.firstRaw))) & MASK64 }
          catch { state.saltRejected = true; state.salt = null }
        }
        if (state.salt != null && !state.saltRejected) {
          const value = unsaltDouble(state.exactRaw, state.salt)
          const estimated = finite(limits.maxHp) && state.damageKnown
            ? Math.max(0, limits.maxHp - state.damageAmount) : null
          const tolerance = finite(limits.maxHp) ? Math.max(500, limits.maxHp * 0.005) : 500
          const plausible = value != null && value >= 0 && value <= limits.maxHp * (1 + 1e-9) &&
            (estimated == null || Math.abs(value - estimated) <= tolerance)
          if (!plausible) {
            state.saltRejected = true
            state.salt = null
            state.saltConfirmed = false
            state.exactValue = null
            state.hpFresh = true
          } else if (state.saltConfirmed || state.hpRawCount > 1 || estimated != null) {
            state.saltConfirmed = true
            state.exactValue = value
            state.hpFresh = true
          }
        } else if (state.damageKnown) {
          state.hpFresh = true
        }
      } else if (row?.kind === 'orphan-qi') {
        const actor = row.targetActorHash
        if (!identity(actor) || isPlayer(actor)) continue
        const state = this.node(actor)
        if (!state) continue
        if (time > state.lastAt) state.lastAt = time
        if (row.reason) {
          state.qiInvalidated = true
          state.qiFresh = false
          state.qiLatest = null
          continue
        }
        if (!finite(row.currentQi) || row.currentQi < 0) continue
        state.qiSeen += 1
        state.qiLatest = { current: row.currentQi, weak: row.weak === true || row.weak === false ? row.weak : null }
        state.qiFresh = true
        state.qiInvalidated = false
      } else if (row?.kind === 'orphan-qi-max') {
        const actor = row.targetActorHash
        if (!identity(actor) || isPlayer(actor)) continue
        const state = this.node(actor)
        if (state && finite(row.maxQi) && row.maxQi > 0) state.qiMax = row.maxQi
      }
    }
    this.select()
    const target = this.target(clock, timer, scene)
    if (!target) return null
    const state = this.actors.get(this.selected)
    if (!state) return null
    const out = []
    const hp = this.hpCurrent(state, limits, solo)
    if (hp && state.hpFresh) {
      out.push({ kind: 'npc-health', actorHash: this.selected, npcTemplateNo: template,
        currentHp: hp.current, maxHp: hp.max, available: true, reason: null, orphanDerived: true })
      state.hpFresh = false
      state.hpEmitted = true
    } else if (!hp && state.hpEmitted) {
      // 不能继续给出可信 HP 时主动收掉旧值（incomplete-health-snapshot 只清血量，不影响真气）
      out.push({ kind: 'npc-health', actorHash: this.selected, npcTemplateNo: template,
        available: false, reason: 'incomplete-health-snapshot', orphanDerived: true })
      state.hpEmitted = false
      state.hpFresh = false
    }
    if (state.qiFresh && state.qiLatest) {
      const maxQi = finite(state.qiMax) && state.qiMax > 0 ? state.qiMax : (limits.maxQi ?? null)
      out.push({ kind: 'target-qi-state', targetActorHash: this.selected, currentQi: state.qiLatest.current,
        ...(maxQi != null ? { maxQi } : {}), ...(state.qiLatest.weak != null ? { weak: state.qiLatest.weak } : {}),
        initial: false, orphanDerived: true })
      state.qiFresh = false
    }
    if (state.qiInvalidated) {
      out.push({ kind: 'target-qi-state', targetActorHash: this.selected, reason: 'orphan-attribute-removed' })
      state.qiInvalidated = false
    }
    return { target, events: out }
  }
  select() {
    const candidates = []
    for (const [actor, state] of this.actors) {
      if (!identity(actor)) continue
      if (state.hpRawCount === 0 && state.qiSeen === 0 && state.damage === 0) continue
      if (state.hpRawCount === 0 && state.qiSeen === 0) continue
      candidates.push([actor, state])
    }
    if (!candidates.length) { this.selected = null; return null }
    const score = state => [state.damage > 0 ? 1 : 0, state.damage,
      (state.hpRawCount > 0 ? 1 : 0) + (state.qiSeen > 0 ? 1 : 0), state.lastAt]
    const better = (a, b) => {
      for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] > b[i] ? 1 : -1
      return 0
    }
    const current = candidates.find(([actor]) => actor === this.selected)
    if (current && score(current[1])[0] === 1) return this.selected
    let best = current ? current[0] : null, bestScore = current ? score(current[1]) : null
    for (const [actor, state] of candidates) {
      const next = score(state)
      if (!bestScore || better(next, bestScore) > 0) { best = actor; bestScore = next }
    }
    this.selected = best
    return best
  }
  target(clock, timer, scene) {
    if (!this.selected || !this.eligible(clock, timer, scene)) return null
    if (this.pull !== pullKeyOf(clock, timer)) return null
    const context = clock.identityContext?.spaceHash === clock.spaceHash ? clock.identityContext : null
    return { actor: this.selected, pull: timer.key, spaceHash: clock.spaceHash, startObservedAt: clock.startObservedAt,
      multiplayer: false, dungeonSid: context?.dungeonSid ?? null, dungeonGameId: context?.dungeonGameId ?? null,
      statisticNpcNo: clock.npcNo ?? null, npcs: Array.isArray(context?.npcs) ? context.npcs : [], orphanFallback: true }
  }
}

module.exports = { OrphanBoss, loadDefaults, unsaltDouble, doubleBits }