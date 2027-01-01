'use strict'
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto')
const PROPERTY_KEY_LOW = 0x78656427, PROPERTY_KEY_HIGH = 0xd38628ac
const MAX_INDEX_BYTES = 4 * 1024 * 1024, MAX_RESOURCE_BYTES = 2 * 1024 * 1024

function resourceFingerprint(gameRoot) {
  const patch = path.join(gameRoot, 'LocalData', 'Patch')
  const indexes = fs.readdirSync(patch).filter(name => /^LT\d+\.mpkinfo$/.test(name))
  if (!indexes.length || indexes.length > 100) throw Error('Unexpected LT index count')
  let match = null
  for (const name of indexes) {
    const file = path.join(patch, name), stat = fs.statSync(file)
    if (!stat.isFile() || stat.size < 8 || stat.size > MAX_INDEX_BYTES) throw Error('Invalid LT index size')
    const bytes = fs.readFileSync(file)
    if (bytes.length !== stat.size) throw Error('LT index changed')
    const count = bytes.readUInt32LE(4)
    if (bytes.readUInt32LE(0) !== 3 || bytes.length !== 24 + count * 20) throw Error('Invalid LT index layout')
    for (let i = 8; i < 8 + count * 20; i += 20) {
      if (bytes.readUInt32LE(i) !== PROPERTY_KEY_LOW || bytes.readUInt32LE(i + 4) !== PROPERTY_KEY_HIGH) continue
      const offset = bytes.readUInt32LE(i + 8), size = bytes.readUInt32LE(i + 12), packed = bytes.readUInt32LE(i + 16)
      if (!size || (packed & 1)) continue
      if (match || size > MAX_RESOURCE_BYTES) throw Error('Invalid property resource entry')
      match = {offset, size, pack: 'LT' + (packed >>> 1) + '.mpk'}
    }
  }
  if (!match) throw Error('Property resource not found')
  const fd = fs.openSync(path.join(patch, match.pack), 'r')
  try {
    const stat = fs.fstatSync(fd)
    if (!stat.isFile() || match.offset + match.size > stat.size) throw Error('Invalid property resource bounds')
    const bytes = Buffer.alloc(match.size)
    if (fs.readSync(fd, bytes, 0, bytes.length, match.offset) !== bytes.length ||
        bytes.subarray(0, 4).toString('ascii') !== 'LUAL') throw Error('Invalid property resource bytes')
    return crypto.createHash('sha256').update(bytes).digest('hex')
  } finally { fs.closeSync(fd) }
}

function selectPropertyResource(modulePath, profile) {
  if (!profile.propertyResources) return null
  let hash
  try { hash = resourceFingerprint(path.resolve(path.dirname(modulePath), '..', '..', '..')) } catch {}
  if (!hash || profile.propertyResources.filter(row => row.resourceSha256 === hash).length !== 1)
    throw Object.assign(Error('游戏补丁的战斗数据表无法识别，请更新 YYLOGS 后再试'), {code:'unsupported_property_resource'})
  return hash
}

module.exports = {resourceFingerprint, selectPropertyResource}
