'use strict'

const fs = require('node:fs/promises')
const { nickname } = require('./p1-local-character.cjs')

// Display-only state derived from decoded property events, not a battle ledger.
const SLOTS = new Map([
  [1058032, 'lin'], [200216, 'drum'], [200228, 'drum'], [200229, 'drum'],
  [200230, 'drum'], [240000094, 'drum'], [98752, 'yinyang'], [1870156, 'blood'],
  [1002148, 'pohe-control'], [1002149, 'pohe-team'],
  // 官方 0.5.7 overlay-buffs：崩解（两档上限）与四时无常调息（真实冷却优先、否则 30 秒估算）
  [10245311, 'bengjie'], [10245321, 'bengjie'], [10245331, 'bengjie'], [10245332, 'bengjie'],
  [10208233, 'sishi'],
  [431000, 'qiangren'], [1055004, 'qishi'], [1058031, 'zengshang'],
  [120012, 'buzhihan'], [120013, 'buzhihan'],
])
// 崩解：10245311/10245321 最高 3 层，10245331/10245332 最高 5 层（官方 overlay-buffs maxStacks）；起势最高 10 层
const STACK_LIMITS = new Map([[10245311, 3], [10245321, 3], [10245331, 5], [10245332, 5], [1055004, 10]])
// 官方 0.5.7 config/overlay-buffs.json cooldownEstimates：观测到任一触发 Buff 即起 30 秒估算，
// 真实冷却（10208233）出现时让位；parentBuffIds 被移除时估算作废。
const COOLDOWN_ESTIMATES = [{
  id: 10208233,
  parentIds: [10208220, 10208221, 10208222],
  triggerIds: new Set([10208223, 10208224, 10208225, 10208226, 10208228, 10208229, 10208230, 10208231]),
  cooldownSeconds: 30,
  label: '估算 · 30秒调息',
}]
const LIFE = new Set(['apply_candidate', 'update', 'snapshot', 'field_patch'])
const MAX_INSTANCES = 128
const MAX_CUSTOM_INSTANCES = 64
const MAX_CUSTOM_IDS = 24
const MAX_BOSS_IDS = 24
const MAX_BOSS_OVERRIDE_HISTORY = 8
const MAX_PRE_PULL_BOSS_EVENTS = 256
const PRE_PULL_BOSS_RETENTION_MS = 60000
const PRE_PULL_BOSS_UNTIMED_MS = 15000
const MAX_PARTY_NAMES = 500
const MAX_SELECTION_BYTES = 2048
const validId = id => typeof id === 'string' && id.length > 0 && id.length <= 160
const positive = seconds => Number.isFinite(seconds) && seconds > 0 && seconds <= 86400
const QI_STACK_MARKS = [200172, 200173]
const positiveStacks = value => Number.isSafeInteger(value) && value > 0

function stackCount(event, prior) {
  const count = event.charge_level
  if (Number.isSafeInteger(count) && count >= 0) return count
  return count == null && !Object.hasOwn(event.changes ?? {}, 'charge_level') ? prior?.stacks ?? null : null
}

function noCountdown(event, prior) {
  // The decoder scales the negative duration sentinel from deciseconds.
  const seconds = event.durationSeconds
  return seconds == null ? prior?.untimed === true
    : Number.isFinite(seconds) && seconds < 0 && seconds >= -86400
}

function displayable(row, now) {
  return row.untimed ? positiveStacks(row.stacks) : row.expiresAt != null && now < row.expiresAt
}

function displayFields(row) {
  const stacks = positiveStacks(row.stacks) ? { stacks: row.stacks } : {}
  if (row.untimed) return { stackOnly: true, ...stacks }
  return { expiresAt: row.expiresAt, visibleUntil: row.expiresAt, durationSeconds: row.durationSeconds, ...stacks }
}

function boundBossHistory(row) {
  let node = row
  for (let depth = 1; node?.previous && depth < MAX_BOSS_OVERRIDE_HISTORY; depth++) {
    node = node.previous
  }
  if (node?.previous) node.previous = null
  return row
}

function promotedBossFallback(current, now) {
  let node = current
  let fallback = null
  while (node?.previous) {
    node = node.previous
    if (displayable(node, now)) {
      fallback = node
      break
    }
  }
  if (!fallback) return null
  const retired = new Map(fallback.retired ?? [])
  for (let covered = current; covered && covered !== fallback; covered = covered.previous) {
    if (covered.instance != null) retired.set(covered.instance, covered.rawStart)
  }
  while (retired.size > MAX_BOSS_OVERRIDE_HISTORY) retired.delete(retired.keys().next().value)
  return {...fallback, retired}
}

function watchedIds(value, limit) {
  if (!Array.isArray(value) || value.length > limit ||
      value.some(id => !Number.isSafeInteger(id) || id <= 0)) return null
  return new Set(value)
}

function customIds(value) {
  const ids = watchedIds(value, MAX_CUSTOM_IDS)
  if (ids) for (const id of SLOTS.keys()) ids.delete(id)
  return ids
}

function sameIds(left, right) {
  return left.size === right.size && [...left].every(id => right.has(id))
}

// The service supplies a fixed, session-local filename. Accept only a small
// regular file with numeric watch lists. An unavailable or torn write
// is not a capture failure and must not drop the last good configuration.
async function readBuffSelection(file) {
  let handle
  try {
    const info = await fs.lstat(file)
    if (!info.isFile() || info.size > MAX_SELECTION_BYTES) return null
    handle = await fs.open(file, 'r')
    const opened = await handle.stat()
    if (!opened.isFile() || opened.dev !== info.dev || opened.ino !== info.ino ||
        opened.size > MAX_SELECTION_BYTES) return null
    const buffer = Buffer.alloc(MAX_SELECTION_BYTES + 1)
    const { bytesRead } = await handle.read(buffer)
    if (bytesRead > MAX_SELECTION_BYTES || bytesRead !== opened.size) return null
    const data = JSON.parse(buffer.toString('utf8', 0, bytesRead))
    if (data?.schemaVersion !== 1) return null
    const own = customIds(data.customBuffIds)
    const boss = watchedIds(Object.hasOwn(data, 'bossBuffIds') ? data.bossBuffIds : [], MAX_BOSS_IDS)
    return own && boss ? { customBuffIds: [...own], bossBuffIds: [...boss] } : null
  } catch {
    return null
  } finally {
    await handle?.close().catch(() => {})
  }
}

function activeBossTarget(clock, timer, bossIds) {
  const startedAt = Date.parse(clock?.startObservedAt)
  if (timer?.phase === 'active' && validId(timer.key) && validId(clock?.spaceHash) &&
      Number.isFinite(startedAt) && !clock.endObservedAt &&
      timer.startObservedAt === clock.startObservedAt &&
      timer.spaceHash === clock.spaceHash && Array.isArray(bossIds) &&
      bossIds.length === 1 && validId(bossIds[0])) {
    return { actor: bossIds[0], space: clock.spaceHash, pull: timer.key, startedAt }
  }
  return null
}

class LiveBuffMonitor {
  constructor() {
    this.instances = new Map()
    this.customInstances = new Map()
    this.estimates = new Map()
    this.estimateSeen = new Map()
    this.customBuffIds = new Set()
    this.bossBuffIds = new Set()
    this.bossDebuffs = new Map()
    this.bossActor = this.bossPull = this.bossSpace = null
    this.bossWeak = null
    this.pendingBossEvents = []
    this.localCharacter = null
    this.space = null
  }

  clearPlayerEffects() {
    this.instances.clear()
    this.customInstances.clear()
  }

  clearScene() {
    this.clearPlayerEffects()
    this.estimates.clear()
    this.estimateSeen.clear()
    this.bossDebuffs.clear()
    this.bossActor = this.bossPull = this.bossSpace = null
    this.bossWeak = null
    this.pendingBossEvents = []
    this.space = null
  }

  // 开怪瞬间的 Debuff 常比战斗计时早几十毫秒到达；先短暂保留，等目标激活后以
  // 激活时刻补投，不触碰战斗计时本身。
  rememberPrePullBossEvents(events, at) {
    const cutoff = at - PRE_PULL_BOSS_RETENTION_MS
    if (this.pendingBossEvents.length) {
      this.pendingBossEvents = this.pendingBossEvents.filter(item => item.at >= cutoff && item.at <= at)
    }
    for (const e of events) {
      if (!e) continue
      if (e.kind === 'invalidation') {
        if (e.targetActorHash == null) this.pendingBossEvents = []
        else this.pendingBossEvents = this.pendingBossEvents.filter(item => item.row.targetActorHash !== e.targetActorHash)
        continue
      }
      if (e.bag !== 'ac_buffs' || !['apply_candidate', 'update', 'snapshot', 'field_patch', 'remove_candidate'].includes(e.kind)) continue
      if (e.targetClass != null && e.targetClass !== 'Npc') continue
      if (e.buffNo != null && !this.bossBuffIds.has(e.buffNo)) continue
      this.pendingBossEvents.push({ row: e, at })
    }
    if (this.pendingBossEvents.length > MAX_PRE_PULL_BOSS_EVENTS) {
      this.pendingBossEvents = this.pendingBossEvents.slice(-MAX_PRE_PULL_BOSS_EVENTS)
    }
  }

  takePrePullBossEvents(at) {
    if (!this.pendingBossEvents.length) return []
    const pending = this.pendingBossEvents
    this.pendingBossEvents = []
    const rows = []
    for (const item of pending) {
      const elapsed = Math.max(0, at - item.at)
      if (elapsed > PRE_PULL_BOSS_RETENTION_MS) continue
      const seconds = item.row.durationSeconds
      if (positive(seconds)) {
        const remaining = seconds - elapsed / 1000
        if (!positive(remaining)) continue
        rows.push({ ...item.row, durationSeconds: remaining, prepull: true })
      } else if (elapsed <= PRE_PULL_BOSS_UNTIMED_MS) {
        rows.push({ ...item.row, prepull: true })
      }
    }
    return rows
  }

  setCustomBuffs(ids) {
    const selected = customIds(ids)
    if (!selected) return false
    if (sameIds(selected, this.customBuffIds)) return false
    this.customBuffIds = selected
    for (const [key, row] of this.customInstances) {
      if (!selected.has(row.buffNo)) this.customInstances.delete(key)
    }
    return true
  }

  setBossDebuffs(ids) {
    const selected = watchedIds(ids, MAX_BOSS_IDS)
    if (!selected || sameIds(selected, this.bossBuffIds)) return false
    this.bossBuffIds = selected
    for (const id of this.bossDebuffs.keys()) {
      if (!selected.has(id)) this.bossDebuffs.delete(id)
    }
    return true
  }

  // UI-only 冷却估算（官方 BuffCooldownEstimates 口径）：绝不伪造真实 Buff 事件。
  // 观测到「四时无常」效果触发（apply / 带 start_ts 的 update）即记 30 秒；
  // 同一 rawStartTimestamp 只算一次；真实调息 Buff（10208233）或被移除时作废。
  consumeCooldownEstimates(e, actor, at) {
    for (const rule of COOLDOWN_ESTIMATES) {
      const key = actor + ':' + rule.id
      if (e.kind === 'remove_candidate' &&
          (e.buffNo === rule.id || rule.parentIds.includes(e.buffNo))) {
        this.estimates.delete(key)
        continue
      }
      if (!rule.triggerIds.has(e.buffNo) || e.initial || !['apply_candidate', 'update'].includes(e.kind)) continue
      if (e.kind === 'update' && e.changes?.start_ts == null) continue
      if (!Number.isFinite(e.rawStartTimestamp) || !Number.isFinite(e.durationSeconds) || e.durationSeconds <= 0) continue
      if (e.sourceActorHash && e.sourceActorHash !== actor) continue
      const signature = String(e.rawStartTimestamp)
      const previous = this.estimateSeen.get(key)
      // The same application may be reported through both own/public bags.
      if (previous && (previous.signature === signature || at <= previous.at)) continue
      this.estimateSeen.set(key, { actor, signature, at })
      this.estimates.set(key, { actor, rule, at, expiresAt: at + rule.cooldownSeconds * 1000,
        triggerBuffId: e.buffNo })
    }
  }

  consumeBossDebuffs(events, at, context, encounters = []) {
    const active = this.bossBuffIds.size > 0 && validId(context?.actor) && validId(context.pull) &&
      validId(context.space) && (this.space == null || context.space === this.space) &&
      context.actor !== this.localCharacter?.actor && Number.isFinite(context.startedAt)
    const actor = active ? context.actor : null, pull = active ? context.pull : null
    const space = active ? context.space : null
    let changed = actor !== this.bossActor || pull !== this.bossPull || space !== this.bossSpace
    if (changed) {
      this.bossActor = actor
      this.bossPull = pull
      this.bossSpace = space
      this.bossDebuffs.clear()
      this.bossWeak = null
    }
    if (!actor || at < context.startedAt) return changed
    let clearQiMarks = false
    for (const e of encounters) {
      if (e?.kind !== 'target-qi-state' || e.targetActorHash !== actor) continue
      if (e.reason || e.weak === false) clearQiMarks = true
      const weak = !e.reason && typeof e.weak === 'boolean' ? e.weak : null
      if (this.bossWeak !== weak) {
        this.bossWeak = weak
        changed = true
      }
    }
    if (events.some(e => e?.kind === 'invalidation' &&
        (e.targetActorHash == null || e.targetActorHash === actor))) {
      const hadRows = this.bossDebuffs.size > 0
      this.bossDebuffs.clear()
      return changed || hadRows // Don't reuse a possibly stale row in this batch.
    }
    for (const e of events) {
      if (e?.targetActorHash !== actor || e.bag !== 'ac_buffs' ||
          (e.targetClass != null && e.targetClass !== 'Npc') || !validId(e.buffInstanceHash)) continue
      const instance = e.buffInstanceHash
      const lifecycle = LIFE.has(e.kind) &&
        !(e.kind === 'field_patch' && (e.resourceChangeObserved === true || e.rawOperation != null))
      if (e.kind === 'remove_candidate' || (lifecycle && Number.isSafeInteger(e.buffNo))) {
        // Instance removal (including a partial record with no Buff ID), or
        // reuse of the instance ID for a different effect, ends that instance.
        // If it was covering an older still-valid instance, reveal that older
        // instance instead of leaving the whole effect absent.
        for (const [id, row] of this.bossDebuffs) {
          let candidate = row, parent = null
          while (candidate) {
            const matches = candidate.instance === instance &&
              (e.kind === 'remove_candidate' ? e.buffNo == null || e.buffNo === id : e.buffNo !== id)
            if (matches) {
              if (parent) {
                parent.previous = candidate.previous
              } else {
                const fallback = promotedBossFallback(candidate, at)
                if (fallback) this.bossDebuffs.set(id, fallback)
                else this.bossDebuffs.delete(id)
              }
              changed = true
              break
            }
            parent = candidate
            candidate = candidate.previous
          }
        }
      }
      if (!lifecycle || !this.bossBuffIds.has(e.buffNo)) continue
      if (this.bossWeak === false && QI_STACK_MARKS.includes(e.buffNo) &&
          (e.initial || e.kind === 'snapshot')) continue

      const current = this.bossDebuffs.get(e.buffNo)
      const prior = current?.instance === instance ? current : null
      const rawStart = Number.isFinite(e.rawStartTimestamp) ? e.rawStartTimestamp : null
      const provider = validId(e.sourceActorHash) ? e.sourceActorHash : null
      const startChanged = rawStart != null && rawStart !== prior?.rawStart
      const explicitStart = rawStart != null && e.changes?.start_ts === rawStart
      // A replayed older generation is not a new application. Only compare
      // start markers for this effect and recipient, never to wall-clock time.
      if (at < (current?.observedAt ?? at) ||
          (rawStart != null && current?.rawStart != null && rawStart < current.rawStart)) continue
      // A standalone patch can only start a newly watched effect if the
      // decoder already knew the instance and observed its start change.
      if (e.kind === 'field_patch' && !prior &&
          !(e.hadKnownState === true && explicitStart)) continue
      const timedSeed = e.prepull === true && positive(e.durationSeconds) &&
        (e.kind === 'apply_candidate' || e.kind === 'snapshot')
      const initialApply = timedSeed || (e.initial && e.kind === 'apply_candidate' && explicitStart)
      const fresh = (initialApply || !e.initial && e.kind !== 'snapshot') &&
        ((e.kind === 'apply_candidate' && (!prior || startChanged || provider !== prior.provider ||
           (prior.startedAt == null && !e.hadKnownState))) ||
         (timedSeed && e.kind === 'snapshot') ||
         (!e.initial && explicitStart && startChanged && (prior || rawStart !== current?.rawStart)))
      if (current && !prior && !fresh) continue
      // A duplicate from a retired instance at the same start marker cannot
      // reverse an ordered overwrite. A new marker can be a real reapplication.
      if (fresh && !prior && current?.retired.get(instance) === rawStart) continue
      const sameGeneration = prior && !startChanged && (e.kind !== 'snapshot' || rawStart != null)
      const startedAt = fresh ? at : sameGeneration ? prior.startedAt : null
      const seconds = positive(e.durationSeconds) ? e.durationSeconds
        : e.durationSeconds == null && sameGeneration ? prior.durationSeconds : null
      const untimed = noCountdown(e, sameGeneration && !fresh ? prior : null)
      const stacks = stackCount(e, sameGeneration && !fresh ? prior : null)
      const expiresAt = startedAt != null && seconds != null ? startedAt + seconds * 1000 : null
      // Only keep the current observation per exact effect ID, even if the
      // new application has no duration yet. Removal never revives its predecessor.
      const retired = current?.retired ?? new Map()
      if (current && !prior) {
        retired.set(current.instance, current.rawStart)
        if (retired.size > 8) retired.delete(retired.keys().next().value)
        retired.delete(instance)
      }
      const previous = current && !prior ? current : prior?.previous ?? null
      const next = boundBossHistory({ instance, provider, startedAt, observedAt: at, retired, previous,
        stacks, untimed, expiresAt,
        rawStart: rawStart ?? (sameGeneration ? prior.rawStart : null), durationSeconds: seconds })
      this.bossDebuffs.set(e.buffNo, next)
      changed = true
    }
    if (clearQiMarks) {
      // Do not carry the previous phase's stacks into the next depletion.
      for (const id of QI_STACK_MARKS) if (this.bossDebuffs.delete(id)) changed = true
    }
    return changed
  }

  consume(events, encounters, observedAt, bossTarget = null) {
    const at = Date.parse(observedAt)
    if (!Number.isFinite(at)) return false
    let boundary = events.some(e => e?.kind === 'invalidation' && e.reason === 'space-data-reset')
    if (boundary) this.clearScene()
    for (const e of encounters) {
      if (!e) continue
      if (e.kind === 'encounter-space-reset' && (e.spaceHash === this.space || e.spaceHash === this.bossSpace)) {
        this.clearScene()
        boundary = true
      } else if (validId(e.spaceHash) &&
                 ((e.kind === 'boss-battle-state' && (e.initial || e.active)) ||
                  (e.kind === 'encounter-identity' && Number.isInteger(e.dungeonSid) && e.dungeonSid > 0))) {
        const previousSpace = this.space ?? this.bossSpace
        if (previousSpace && previousSpace !== e.spaceHash) {
          this.clearScene()
          boundary = true
        }
        this.space = e.spaceHash
      }
    }
    // A boundary batch can also contain old-scene properties.
    if (boundary) return true
    let changed = false
    for (const e of events) {
      if (!e) continue
      const actor = e.targetActorHash
      if (e.kind === 'invalidation') {
        for (const table of [this.instances, this.customInstances]) {
          if (actor == null) {
            changed ||= table.size > 0
            table.clear()
          } else {
            for (const [key, row] of table) {
              if (row.actor === actor) {
                table.delete(key)
                changed = true
              }
            }
          }
        }
        for (const map of [this.estimates, this.estimateSeen]) {
          for (const [key, row] of map) if (actor == null || row.actor === actor) map.delete(key)
        }
        continue
      }
      if (!validId(actor) || !['ac_buffs', 'oc_buffs'].includes(e.bag)) continue
      const playerEffect = e.targetClass == null || ['PlayerAvatar', 'Avatar', 'AIAvatar'].includes(e.targetClass)
      if (playerEffect) this.consumeCooldownEstimates(e, actor, at)
      if (!validId(e.buffInstanceHash)) continue
      const preset = SLOTS.get(e.buffNo)
      // Public and private Buff events are both candidates, never proof of
      // who is logged in. Retain their original deadlines while names arrive.
      const custom = this.customBuffIds.has(e.buffNo)
      const slot = playerEffect && actor !== bossTarget?.actor
        ? preset ?? (custom ? `custom:${e.buffNo}` : null) : null
      if (!slot && !this.instances.size && !this.customInstances.size) continue
      const key = JSON.stringify([actor, e.buffInstanceHash])
      const previousTable = this.instances.has(key) ? this.instances : this.customInstances
      const previous = previousTable.get(key)
      if (e.kind === 'remove_candidate') {
        if (previous && (e.buffNo == null || previous.buffNo === e.buffNo)) {
          previousTable.delete(key)
          changed = true
        }
        continue
      }
      if (!LIFE.has(e.kind)) continue
      if (!slot) {
        if (previous && Number.isInteger(e.buffNo)) {
          previousTable.delete(key)
          changed = true
        }
        continue
      }
      const prior = previous?.buffNo === e.buffNo ? previous : null
      const rawStart = Number.isFinite(e.rawStartTimestamp) ? e.rawStartTimestamp : null
      const provider = e.sourceActorHash ?? null
      // The resource observation copies the last property row (including its
      // start_ts patch or root opcode). Never treat it as a Buff lifecycle event.
      if (e.kind === 'field_patch' && (e.resourceChangeObserved === true || e.rawOperation != null)) {
        const left = e.resourceChangeRemaining
        if (slot === 'blood' && prior?.expiresAt != null && at >= prior.startedAt && at < prior.expiresAt &&
            rawStart === prior.rawStart && provider === prior.provider &&
            e.resourceChangeResource === -2 && Number.isFinite(left) && left >= 0 &&
            e.resourceChangeSuccess === (left === 0)) {
          // Once the threshold is reached, retain it for this application.
          const qualified = prior.healingQualified === true || left === 0
          if (qualified !== prior.healingQualified) {
            prior.healingQualified = qualified
            changed = true
          }
        }
        continue
      }
      if (e.kind === 'field_patch' && !prior) continue
      const sameStart = prior && rawStart != null && rawStart === prior.rawStart
      const startChanged = prior && rawStart != null && !sameStart
      const explicitStart = rawStart != null && e.changes?.start_ts === rawStart
      const fresh = !e.initial && e.kind !== 'snapshot' &&
        ((e.kind === 'apply_candidate' && (!prior || prior.startedAt == null || rawStart == null || startChanged)) ||
         (explicitStart && (!prior || startChanged)))
      const sameGeneration = prior && !startChanged && (e.kind !== 'snapshot' || sameStart)
      const firstSeen = (fresh || !sameGeneration) ? at : prior.firstSeen
      const startedAt = fresh ? at : sameGeneration ? prior.startedAt : null
      const seconds = positive(e.durationSeconds) ? e.durationSeconds
        : e.durationSeconds == null && sameGeneration ? prior.durationSeconds : null
      const expiresAt = startedAt != null && seconds != null ? startedAt + seconds * 1000 : null
      const untimed = noCountdown(e, sameGeneration && !fresh ? prior : null)
      const stacks = stackCount(e, sameGeneration && !fresh ? prior : null)
      const visibleUntil = untimed && positiveStacks(stacks) ? Infinity : expiresAt ?? (firstSeen + (seconds ?? 30) * 1000)
      const healingQualified = !fresh && sameGeneration && provider === prior.provider
        ? prior.healingQualified : undefined
      previousTable.delete(key)
      const table = preset ? this.instances : this.customInstances
      table.set(key, { actor, slot, buffNo: e.buffNo, provider, stacks, untimed, healingQualified,
        rawStart: rawStart ?? (sameGeneration ? prior.rawStart : null), firstSeen, startedAt,
        durationSeconds: seconds, expiresAt, visibleUntil, at })
      if (table.size > (preset ? MAX_INSTANCES : MAX_CUSTOM_INSTANCES)) {
        // Prefer evicting expired rows or redundant instances of this effect
        // over an unrelated recipient's only row.
        let expired, lowest, lowestDeadline = Infinity, copies = 0
        for (const entry of table) {
          const [, row] = entry
          if (row.visibleUntil <= at) { expired = entry; break }
          if (row.actor !== actor || row.slot !== slot) continue
          copies++
          const deadline = row.untimed && positiveStacks(row.stacks) ? Infinity : row.expiresAt ?? -Infinity
          if (!lowest || deadline < lowestDeadline) {
            lowest = entry
            lowestDeadline = deadline
          }
        }
        table.delete(expired?.[0] ?? (copies > 1 ? lowest[0] : table.keys().next().value))
      }
      changed = true
    }
    let bossEvents = events
    if (bossTarget) {
      const prePull = this.takePrePullBossEvents(at)
      if (prePull.length) bossEvents = prePull.concat(events)
    } else if (this.bossBuffIds.size) {
      this.rememberPrePullBossEvents(events, at)
    }
    const bossChanged = this.consumeBossDebuffs(bossEvents, at, bossTarget, encounters)
    return changed || bossChanged
  }

  snapshot(source, health, now = Date.now(), identities = null, party = []) {
    const ready = (health.session === 'valid' || health.session === 'recorded') &&
      !health.gap && !['invalid', 'stopped', 'failed'].includes(health.status)
    // Counter freshness is unrelated to whether pre-pull Buff data is valid.
    const role = ready ? this.localCharacter : null
    const bossActor = ready && this.bossBuffIds.size && this.bossActor !== role?.actor ? this.bossActor : null
    const bossDebuffs = []
    if (bossActor) {
      for (const [buffNo, row] of this.bossDebuffs) {
        if (!displayable(row, now)) {
          const fallback = promotedBossFallback(row, now)
          if (fallback) this.bossDebuffs.set(buffNo, fallback)
        }
      }
      for (const [buffNo, row] of this.bossDebuffs) {
        if (this.bossWeak === false && QI_STACK_MARKS.includes(buffNo)) continue
        if (displayable(row, now)) bossDebuffs.push({ actor: bossActor, buffNo, ...displayFields(row),
          providerName: identities?.get(row.provider)?.name ?? null })
      }
    }
    const actorNames = Object.create(null)
    const addName = actor => {
      if (!validId(actor) || actor === bossActor || Object.hasOwn(actorNames, actor)) return
      const current = identities?.get(actor)
      const name = actor === role?.actor ? role.name : !current?.cached ? current?.name : null
      if (nickname(name))
        actorNames[actor] = name
    }
    const validParty = Array.isArray(party) && party.length <= MAX_PARTY_NAMES
    if (ready) {
      // Even a party member with no active Buff can make a nickname
      // non-unique. Never use the entire historical identity cache as roster.
      if (validParty)
        for (const actor of party) addName(actor)
      addName(role?.actor)
    }
    const envelope = { schemaVersion: 1, source, publishedAt: now, bossActor, bossDebuffs, actorNames,
      localCharacter: validParty && role && role.actor !== bossActor
        ? (role.conflict ? {conflict: true} : {name: role.name, basis: role.basis,
            ...(role.name === null && role.basis === 'dungeon-statistic-recipient' && validId(role.actor)
              ? {actor: role.actor} : {})}) : null }
    if (!ready) return { ...envelope, status: 'waiting', buffs: [] }
    const candidates = new Map()
    for (const table of [this.instances, this.customInstances]) {
      for (const [key, row] of table) {
        // Keep a short grace window for explicit duration corrections, without
        // displaying expired states or consulting the server's unrelated clock.
        if (now >= row.visibleUntil + 30000) table.delete(key)
        if (!displayable(row, now)) continue
        if ((row.slot === 'pohe-control' || row.slot === 'pohe-team') && row.stacks !== 1) continue
        const slotKey = JSON.stringify([row.actor, row.slot])
        const old = candidates.get(slotKey)
        if (!old || (row.untimed !== old.untimed ? row.at >= old.at
          : row.expiresAt > old.expiresAt || (row.expiresAt === old.expiresAt && row.at >= old.at))) {
          candidates.set(slotKey, row)
        }
      }
    }
    // 四时无常调息估算：真实冷却（slot sishi 的 10208233）在走时以真实剩余为准；
    // 真实条不存在或没有期限（只是常驻标记）时，让 30 秒估算条顶上。
    for (const [key, est] of [...this.estimates]) {
      if (est.expiresAt <= now) { this.estimates.delete(key); continue }
      const slotKey = JSON.stringify([est.actor, 'sishi'])
      const real = candidates.get(slotKey)
      if (real?.expiresAt != null) {
        // A real timed cooldown supersedes an estimate from the same activation.
        if (est.at <= real.expiresAt) this.estimates.delete(key)
        continue
      }
      candidates.set(slotKey, { actor: est.actor, slot: 'sishi', buffNo: est.rule.id,
        expiresAt: est.expiresAt, visibleUntil: est.expiresAt, durationSeconds: est.rule.cooldownSeconds,
        untimed: false, estimated: true, variant: est.rule.label, at: est.at })
    }
    const buffs = [...candidates.values()].map(row => {
      const {actor, slot, buffNo, healingQualified, estimated, variant} = row
      addName(actor)
      const fields = displayFields(row)
      const limit = STACK_LIMITS.get(buffNo)
      if (limit && Number.isSafeInteger(fields.stacks) && fields.stacks > limit) fields.stacks = limit
      return {actor, slot, buffNo, ...fields,
        ...(slot === 'blood' && typeof healingQualified === 'boolean' ? { healingQualified } : {}),
        ...(estimated === true ? { estimated: true } : {}),
        ...(typeof variant === 'string' && variant ? { variant } : {})}
    })
    return { ...envelope, status: 'observing', buffs }
  }
}

module.exports = { LiveBuffMonitor, activeBossTarget, readBuffSelection }
