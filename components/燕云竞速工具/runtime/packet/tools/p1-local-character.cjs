'use strict'

const LOGIN = 'login-avatar'
const STATISTIC = 'dungeon-statistic-recipient'
const DUNGEON_STATISTIC = 779606888
const MAX_NAMES = 5000
const validActor = actor => typeof actor === 'string' && /^[a-f0-9]{16}$/.test(actor)
const validGuid = guid => typeof guid === 'string' && /^[1-9][0-9]{0,19}$/.test(guid)
const isMap = value => value && typeof value === 'object' && !Array.isArray(value) && !ArrayBuffer.isView(value)

function nickname(value) {
  if (typeof value !== 'string' || value.length > 320 || Buffer.byteLength(value, 'utf8') > 256 ||
      /[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(value) || [...value].length > 160) return null
  return value.trim().normalize('NFC') || null
}

// A decoder-local confidence gate. GUIDs and recipient keys only join observed
// names; no saved settings, actor caches, Buff instances or damage ranks are inputs.
class LocalCharacter {
  constructor() {
    this.owner = null
    this.conflict = false
    this.names = new Map()
    this.roster = new Map()
    this.nicknameGuid = null
  }

  remember(row, at) {
    const name = nickname(row.name)
    if (!name || !validActor(row.idHash)) return
    const rosterName = row.nameSource === 'wire.team.players_base.nickname' ||
      row.nameSource === 'wire.loading_data.player_data.nickname'
    if (rosterName && Number.isFinite(at) && (this.roster.has(row.idHash) || this.roster.size < 500))
      this.roster.set(row.idHash, at)
    const prior = this.names.get(row.idHash)
    if (prior !== undefined) {
      if (prior !== name) this.names.set(row.idHash, null)
      return
    }
    if (this.names.size >= MAX_NAMES) {
      for (const key of this.names.keys()) {
        if (key === this.owner?.actor) continue
        this.names.delete(key)
        break
      }
    }
    this.names.set(row.idHash, name)
  }

  // Returns true if live player Buffs must not cross this role boundary.
  bind(event, rows = []) {
    if (!event) return false
    if (event.kind === LOGIN || event.kind === 'reset' ||
        (event.kind === 'remove' && event.guids?.includes(this.nicknameGuid)) ||
        (event.kind === 'entity-bind' && event.guid === this.nicknameGuid)) this.nicknameGuid = null
    const current = this.owner
    if (event.kind === LOGIN && validActor(event.actor) && validGuid(event.guid)) {
      const oldName = this.names.get(event.actor)
      const receivedName = nickname(rows.find(row => row.idHash === event.actor &&
        row.nameSource === 'wire.avatar.base.nickname' &&
        row.identityEvidence?.actorIdBasis === 'avatar.guid')?.name)
      const nameChanged = typeof oldName === 'string' && receivedName && oldName !== receivedName
      const changed = current !== null && (current.actor !== event.actor || this.conflict || Boolean(nameChanged))
      if (changed && current.actor !== event.actor) {
        this.names.clear()
        this.roster.clear()
      }
      if (changed || nameChanged || oldName === null) this.names.delete(event.actor)
      this.owner = {actor: event.actor, guid: event.guid, basis: LOGIN}
      this.conflict = false
      return changed
    }
    if (!current) return false
    if (event.kind === 'reset' ||
        (event.kind === 'remove' && Array.isArray(event.guids) && event.guids.includes(current.guid)) ||
        (event.kind === 'entity-bind' && event.guid === current.guid && event.actor !== current.actor)) {
      this.names.clear()
      this.roster.clear()
      this.owner = null
      this.conflict = false
      return true
    }
    return false
  }

  clearRoster(boundary) {
    this.nicknameGuid = null
    // Team/loading names can lead the actual scene reset by a few packets.
    for (const [actor, observedAt] of this.roster) {
      if (!(boundary >= observedAt && boundary - observedAt <= 3000)) this.roster.delete(actor)
    }
  }

  statistic(wrapper, decoded, actors) {
    const recipient = wrapper?.localRecipient
    if (wrapper?.methodIndex !== DUNGEON_STATISTIC || !validActor(recipient?.actor) || !validGuid(recipient.guid) ||
        !(decoded.stat_type === 1 && isMap(decoded.statistic) || decoded.stat_type === 2 && isMap(decoded.combat_stat)) ||
        !Array.isArray(actors) || actors.length > 500 ||
        !actors.some(row => (row.idHash ?? row.actorHash) === recipient.actor)) return
    if (this.owner === null) this.owner = {...recipient, basis: STATISTIC}
    else if (this.owner.actor !== recipient.actor) this.conflict = true
    else if (this.owner.basis === STATISTIC && !this.conflict) this.owner.guid = recipient.guid
    if (!this.conflict && this.owner.basis === STATISTIC) {
      this.nicknameGuid = recipient.guid
      return recipient
    }
    this.nicknameGuid = null
  }

  guidNickname(row, leaves) {
    if (leaves === true || (Array.isArray(leaves) && leaves.includes(this.nicknameGuid))) this.nicknameGuid = null
    if (!row || !this.nicknameGuid || row.guid !== this.nicknameGuid || this.conflict ||
        this.owner?.basis !== STATISTIC || !nickname(row.name)) return []
    return [{idHash: this.owner.actor, name: row.name, nameSource: 'wire.avatar.base.nickname',
      identityEvidence: {preset: row.preset, message: 'AoiProp', actorIdBasis: STATISTIC}}]
  }

  projection() {
    if (!this.owner) return null
    const name = this.names.get(this.owner.actor)
    if (this.conflict || name === null) return {conflict: true}
    return {actor: this.owner.actor, name: name ?? null, basis: this.owner.basis}
  }

  counterActor() {
    const role = this.projection()
    return role?.basis === STATISTIC && role.name === null ? role.actor : null
  }

  forRoster(actors, identities) {
    const role = this.projection()
    if (!role?.name || !Array.isArray(actors) || actors.length > 500) return null
    const matches = actors.filter(row => nickname(identities.get(row.idHash)?.name ?? row.name) === role.name)
    if (matches.length !== 1 || matches[0].idHash !== role.actor) return null
    // Only this name and its provenance enter a recording; no role key.
    return {name: role.name, basis: role.basis}
  }
}

module.exports = {LocalCharacter, nickname}
