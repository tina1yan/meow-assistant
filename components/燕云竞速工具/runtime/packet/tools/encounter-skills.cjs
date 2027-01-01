// SPDX-License-Identifier: GPL-3.0-or-later
'use strict'
const catalog = require('../config/martial_styles.json')
class EncounterSkills {
  constructor(sessionId) { this.sessionId = sessionId; this.key = null; this.actors = new Map(); this.truncated = false }
  align(clock, scene) {
    const key = clock && scene?.present !== false ? JSON.stringify([this.sessionId, clock.startObservedAt, clock.spaceHash ?? null]) : null
    if (key !== this.key) { this.key = key; this.actors.clear(); this.truncated = false }
    return key
  }
  observe(events, clock, observedAt) {
    if (!this.key || !clock || !Number.isFinite(Date.parse(observedAt)) || Date.parse(observedAt) < Date.parse(clock.startObservedAt) || (clock.endObservedAt && Date.parse(observedAt) > Date.parse(clock.endObservedAt))) return
    for (const e of events) {
      if (!e || !(e.actionKind === 'cast' && !e.initial || !e.actionKind && Number.isFinite(e.amount) && e.amount > 0)) continue
      const id = e.sourceActorHash, skill = e.rawSkillId
      if (typeof id !== 'string' || !id.length || id.length > 160 || !Number.isSafeInteger(skill) || !catalog.skills[String(skill)]) continue
      if (!this.actors.has(id)) {
        if (this.actors.size >= 128) { this.truncated = true; continue }
        this.actors.set(id, { skills: new Set(), truncated: false })
      }
      const row = this.actors.get(id)
      if (row.skills.size >= 96 && !row.skills.has(skill)) row.truncated = true
      else row.skills.add(skill)
    }
  }
  snapshot(clock, scene, roster) {
    this.align(clock, scene)
    if (!this.key) return null
    const selected = new Set((roster || []).map(a => a.idHash))
    return { sessionId: this.sessionId, startObservedAt: clock.startObservedAt, spaceHash: clock.spaceHash ?? null,
      truncated: this.truncated, actors: [...this.actors].filter(([id]) => selected.has(id)).map(([id, row]) => ({ idHash: id, skillIds: [...row.skills].sort((a,b) => a-b), truncated: row.truncated })) }
  }
}
module.exports = { EncounterSkills }
