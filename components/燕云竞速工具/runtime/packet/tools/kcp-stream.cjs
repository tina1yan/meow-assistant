'use strict'
const { isIP } = require('net')
function normalizeAddress(value) {
  const family = typeof value === 'string' && !value.includes('%') ? isIP(value) : 0
  if (!family) throw Error('Invalid capture IP address')
  return family === 6 ? new URL('http://[' + value + ']/').hostname.slice(1, -1) : value
}
// Passive KCP segment projection. Does not send ACKs or alter game transport.
function unwrapDatagram(bytes, remote = null, pid = null) {
  // UU's local UDP relay delivers server-to-game datagrams to its loopback proxy:
  // 8 zero bytes + game PID (LE32) + 4 zero bytes + remote IPv4:port + KCP body.
  // The zero command bytes cannot be a direct KCP header, so this is unambiguous.
  if (bytes.length >= 22 && bytes.readUInt32BE(0) === 0 && bytes.readUInt32BE(4) === 0 && bytes.readUInt32BE(12) === 0) {
    const endpoint = { address: [...bytes.subarray(16, 20)].join('.'), port: bytes.readUInt16BE(20) }
    const relayPid = bytes.readUInt32LE(8)
    if (relayPid === 0) throw Error('Invalid KCP relay process')
    if (pid !== null && pid !== undefined && relayPid !== pid) throw Error('KCP relay process changed')
    if (remote && (endpoint.address !== remote.address || endpoint.port !== remote.port)) throw Error('KCP relay endpoint changed')
    return { body: bytes.subarray(22), endpoint, pid: relayPid, envelope: 'uu-ipv4-inbound' }
  }
  if (bytes.length >= 34 && bytes.readUInt32BE(0) === 0) {
    const endpoint = { address: [...bytes.subarray(4, 8)].join('.'), port: bytes.readUInt16BE(8) }
    const directCommand = [81, 82, 83, 84].includes(bytes[4])
    const exactRemote = remote && endpoint.address === remote.address && endpoint.port === remote.port
    // Relay IP octets 81..84 collide with direct KCP command values. Resolve
    // only with the bound endpoint and complete datagram structure.
    if (!directCommand || exactRemote) {
      if (directCommand) {
        let direct = false, relay = false
        try { segments(bytes); direct = true } catch {}
        try { segments(bytes.subarray(10)); relay = true } catch {}
        if (direct && relay) throw Error('Ambiguous KCP envelope')
        if (direct) return { body: bytes, endpoint: null, envelope: 'direct' }
      }
      if (remote && !exactRemote) throw Error('KCP relay endpoint changed')
      return { body: bytes.subarray(10), endpoint, envelope: 'uu-ipv4' }
    }
  }
  return { body: bytes, endpoint: null, envelope: 'direct' }
}
function segments(bytes) {
  const rows = []; let pos = 0, conversation = null
  while (pos < bytes.length) {
    if (pos + 24 > bytes.length) throw Error('Truncated KCP header')
    const conv = bytes.readUInt32LE(pos), cmd = bytes[pos + 4], length = bytes.readUInt32LE(pos + 20)
    if (![81, 82, 83, 84].includes(cmd) || pos + 24 + length > bytes.length || (cmd !== 81 && length !== 0)) throw Error('Invalid KCP segment')
    if (conversation !== null && conversation !== conv) throw Error('Mixed KCP conversations')
    conversation = conv
    rows.push({ conversation: conv, command: cmd, fragment: bytes[pos + 5], sequence: bytes.readUInt32LE(pos + 12), data: bytes.subarray(pos + 24, pos + 24 + length) })
    pos += 24 + length
  }
  if (!rows.length) throw Error('Empty KCP datagram')
  return rows
}
const relative = (sn, reference) => reference + ((sn - (reference >>> 0)) | 0)
class KcpStream {
  constructor({ conversation, firstSequence, onBytes, gapMs = 3000 }) {
    this.conversation = conversation; this.next = firstSequence; this.onBytes = onBytes; this.gapMs = gapMs
    this.pending = new Map(); this.history = new Map(); this.bytes = 0; this.historyBytes = 0; this.offset = 0; this.gapSince = null
  }
  push(row, metadata = {}, now = Date.now()) {
    if (row.conversation !== this.conversation) throw Error('KCP conversation changed; bind again')
    if (row.command !== 81) return
    const previousNext = this.next
    const sequence = relative(row.sequence, this.next)
    if (sequence < this.next) {
      const old = this.history.get(sequence)
      if (!old || !old.equals(row.data)) throw Error('Conflicting or unverifiable KCP retransmission')
      return
    }
    const old = this.pending.get(sequence)
    if (old) { if (!old.data.equals(row.data)) throw Error('Conflicting KCP overlap'); return }
    this.pending.set(sequence, { ...row, metadata }); this.bytes += row.data.length
    if (this.bytes > 4 * 1024 * 1024 || this.pending.size > 65536) throw Error('KCP pending buffer exceeds limit')
    while (this.pending.has(this.next)) {
      const item = this.pending.get(this.next); this.pending.delete(this.next); this.bytes -= item.data.length
      this.history.set(this.next, item.data); this.historyBytes += item.data.length; this.next++
      while (this.historyBytes > 4 * 1024 * 1024 || this.history.size > 65536) {
        const first = this.history.keys().next().value; this.historyBytes -= this.history.get(first).length; this.history.delete(first)
      }
      this.onBytes(item.data, { ...item.metadata, seq: this.offset }); this.offset += item.data.length
    }
    this.gapSince = this.pending.size ? (this.next !== previousNext ? now : this.gapSince ?? now) : null
  }
  tick(now = Date.now()) { if (this.gapSince !== null && now - this.gapSince >= this.gapMs) throw Error('Unresolved KCP gap; continuity invalid') }
}
function parseUdpRow(line, flow = null) {
  const a = line.replace(/^\uFEFF/, '').split('\t')
  if (a.length !== 8 && a.length !== 10) throw Error('Invalid UDP capture row')
  if (a.length === 10 && ((a[3] && a[4]) || (a[6] && a[7]))) throw Error('Ambiguous capture IP addresses')
  const src = normalizeAddress(a.length === 8 ? a[3] : a[3] || a[4])
  const dst = normalizeAddress(a.length === 8 ? a[5] : a[6] || a[7])
  const sport = +(a.length === 8 ? a[4] : a[5]), dport = +(a.length === 8 ? a[6] : a[8])
  if (!Number.isInteger(sport) || sport < 1 || sport > 65535 || !Number.isInteger(dport) || dport < 1 || dport > 65535) throw Error('Invalid UDP capture ports')
  if (flow && ((flow.iface !== undefined && +a[2] !== flow.iface) || src !== normalizeAddress(flow.serverAddress) || sport !== flow.serverPort || dst !== normalizeAddress(flow.clientAddress) || dport !== flow.clientPort)) return null
  return { frame: +a[0], time: +a[1], iface: +a[2], src, sport, dst, dport, hex: a[a.length - 1] }
}
function decodeDatagram(row, remote = null, pid = null) {
  const { hex: capturedHex, ...metadata } = row
  const hex = capturedHex.replace(/:/g, '')
  if (!/^(?:[\da-f]{2})+$/i.test(hex)) throw Error('Missing UDP payload')
  const packet = unwrapDatagram(Buffer.from(hex, 'hex'), remote, pid)
  return { ...metadata, ...packet }
}
function parseRow(line, remote = null, flow = null, pid = null) {
  const row = parseUdpRow(line, flow)
  if (!row) return null
  const packet = decodeDatagram(row, remote, pid)
  return { ...packet, segments: segments(packet.body) }
}
// UU's loopback relay splits an oversized game datagram into fixed-size
// fragments carrying a 10-byte header (conversation, 12-bit total KCP length,
// 16-bit group id, 16-bit fragment index). It appends one XOR parity fragment
// after the data fragments. Rebuild the original KCP datagram before parsing so
// one large RPC message cannot look like a damaged KCP segment.
class KcpRowDecoder {
  constructor({ maxGroups = 64, maxParts = 16, expiryMs = 5000 } = {}) {
    this.groups = new Map(); this.completed = new Map()
    this.maxGroups = maxGroups; this.maxParts = maxParts; this.expiryMs = expiryMs
  }
  _expire(now) {
    for (const [key, group] of this.groups) if (now - group.at > this.expiryMs) this.groups.delete(key)
    for (const [key, at] of this.completed) if (now - at > this.expiryMs) this.completed.delete(key)
  }
  _fragment(a, hex) {
    if (a.length !== 10 || !/^(?:[\da-f]{2})+$/i.test(hex)) return null
    const bytes = Buffer.from(hex, 'hex')
    if (bytes.length < 20 || bytes.readUInt32BE(0) !== 0) return null
    const body = bytes.subarray(10)
    if (body.length < 11 || (body[4] & 0xF0) !== 0x80) return null
    const total = ((body[4] & 0x0F) << 8) | body[5]
    if (total < 25 || total <= body.length - 10) return null
    return { bytes, body, total, index: body.readUInt16LE(8), messageId: body.readUInt16LE(6), payload: body.subarray(10) }
  }
  // Returns the original line for an ordinary datagram, a normalized line with
  // the reassembled KCP datagram once a fragment group is complete, or null
  // while a fragment group is still incomplete or duplicates an earlier group.
  push(line) {
    const clean = line.replace(/^\uFEFF/, ''), a = clean.split('\t')
    const hex = a[a.length - 1]?.replace(/:/g, '')
    const fragment = this._fragment(a, hex)
    if (!fragment) return clean
    const time = Number(a[1]), now = Number.isFinite(time) ? time * 1000 : Date.now()
    this._expire(now)
    const key = JSON.stringify([a[2], a[3] || a[4], a[5], a[6] || a[7], a[8], fragment.body.readUInt32LE(0), fragment.messageId, fragment.body[4] & 0xF0])
    if (this.completed.has(key)) return null
    let group = this.groups.get(key)
    if (!group) {
      if (this.groups.size >= this.maxGroups) throw Error('UU fragment group limit exceeded')
      group = { total: fragment.total, parts: new Map(), at: now }
      this.groups.set(key, group)
    }
    if (group.total !== fragment.total || fragment.payload.length > fragment.total) throw Error('Conflicting UU fragment header')
    group.at = now
    const old = group.parts.get(fragment.index)
    if (old) {
      if (!old.equals(fragment.payload)) throw Error('Conflicting UU fragment payload')
      return null
    }
    if (group.parts.size >= this.maxParts) throw Error('UU fragment part limit exceeded')
    group.parts.set(fragment.index, fragment.payload)
    const parts = [...group.parts.entries()].sort((x, y) => x[0] - y[0])
    const chunkLength = Math.max(...parts.map(([, payload]) => payload.length))
    const dataCount = Math.ceil(group.total / chunkLength)
    if (parts.length < dataCount) return null
    const data = parts.slice(0, dataCount)
    for (let i = 1; i < data.length; i++) if (data[i][0] !== data[0][0] + i) return null
    const joined = Buffer.concat(data.map(([, payload]) => payload))
    if (joined.length < group.total) return null
    this.groups.delete(key); this.completed.set(key, now)
    const prefixHex = fragment.bytes.subarray(0, 10).toString('hex')
    a[a.length - 1] = prefixHex + joined.subarray(0, group.total).toString('hex')
    return a.join('\t')
  }
}
function assemble(packets) {
  const pushes = packets.flatMap(p => p.segments.filter(s => s.command === 81).map(s => ({ ...s, time: p.time })))
  if (!pushes.length) throw Error('No KCP stream data')
  const reference = pushes[0].sequence
  pushes.sort((a, b) => relative(a.sequence, reference) - relative(b.sequence, reference))
  const unique = new Map()
  for (const p of pushes) {
    const sn = relative(p.sequence, reference), old = unique.get(sn)
    if (old && !old.data.equals(p.data)) throw Error('Conflicting KCP retransmission')
    if (!old) unique.set(sn, p)
  }
  const rows = [...unique.values()]; let end = 0, last = null
  for (const row of rows) {
    const sn = relative(row.sequence, reference)
    if (last !== null && sn !== last + 1) throw Error('KCP gap in initialization')
    last = sn; end += row.data.length; row.end = end
  }
  return { cipher: Buffer.concat(rows.map(r => r.data)), rows, firstSequence: rows[0].sequence, conversation: rows[0].conversation }
}
module.exports = { unwrapDatagram, segments, KcpStream, KcpRowDecoder, parseRow, parseUdpRow, decodeDatagram, assemble, normalizeAddress }
