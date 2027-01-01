'use strict'
const fs = require('fs'), path = require('path'), crypto = require('crypto'), { spawn } = require('child_process'), readline = require('readline')
const { parseRow, parseUdpRow, decodeDatagram, segments, normalizeAddress, assemble, KcpRowDecoder } = require('./kcp-stream.cjs')
const { isIP } = require('net')
const sha = b => crypto.createHash('sha256').update(b).digest('hex')
const route = p => JSON.stringify([p.iface, p.src, p.sport, p.dst, p.dport, p.envelope, p.segments[0].conversation])
const sleep = ms => new Promise(r => setTimeout(r, ms))
const loopbackAddress = value => typeof value === 'string' && /^127\.(\d{1,3}\.){2}\d{1,3}$/.test(value)

function captureFilter(remote, m) {
  const family = typeof remote?.address === 'string' && !remote.address.includes('%') ? isIP(remote.address) : 0
  if (!family || !Number.isInteger(remote.port) || remote.port < 1 || remote.port > 65535) throw Error('KCP remote endpoint unavailable')
  const ip = family === 4 ? Buffer.from(remote.address.split('.').map(Number)).readUInt32BE().toString(16) : null
  const clauses = []
  const ports = [...new Set((m.udpEndpoints || []).map(e => e.clientPort))].filter(p => Number.isInteger(p) && p > 0 && p <= 65535)
  if (ports.length) clauses.push(`(src host ${remote.address} and src port ${remote.port} and (${ports.map(p => 'dst port ' + p).join(' or ')}))`)
  const pidBytes = Buffer.alloc(4)
  if (Number.isInteger(m.pid) && m.pid > 0 && m.pid <= 0xffffffff) pidBytes.writeUInt32LE(m.pid); else pidBytes.fill(0)
  const pidHex = pidBytes.readUInt32BE(0) ? pidBytes.toString('hex') : null
  const loopbackClients = [...new Set((m.flows || []).filter(f => f.loopback && Number.isInteger(f.clientPort) && f.clientPort > 0 && f.clientPort <= 65535).map(f => f.clientPort))]
  const relayDestPorts = [...new Set([...ports, ...loopbackClients])]
  // UU relays KCP over loopback in both directions with two observed headers:
  // 1) 10-byte envelope (4 zero bytes + remote IP + port) + raw KCP body;
  //    verified against the inbound RC4 snapshot as the server->client stream.
  // 2) 22-byte header (8 zero + game PID LE32 + 4 zero + remote IP:port) + raw KCP body.
  // Keep both in the capture; the offline RC4/RPC validator picks the unique stream.
  // Scope both to the bound process and the exact remote endpoint read from it.
  const peers = new Set()
  for (const f of m.flows || []) if (family === 4 && f.loopback && loopbackAddress(f.serverAddress) && Number.isInteger(f.serverPort) && f.serverPort > 0 && f.serverPort <= 65535) {
    if (relayDestPorts.length) peers.add(`(src host ${f.serverAddress} and src port ${f.serverPort} and (${relayDestPorts.map(p => 'dst port ' + p).join(' or ')}) and udp[8:4] = 0 and udp[12:4] = 0x${ip} and udp[16:2] = ${remote.port})`)
  }
  if (family === 4 && (ports.length || pidHex || loopbackClients.length)) peers.add(`(src host 127.0.0.1 and dst host 127.0.0.1 and udp[8:4] = 0 and udp[12:4] = 0x${ip} and udp[16:2] = ${remote.port})`)
  if (family === 4 && pidHex) peers.add(`(src host 127.0.0.1 and dst host 127.0.0.1 and udp[8:4] = 0 and udp[12:4] = 0 and udp[16:4] = 0x${pidHex} and udp[20:4] = 0 and udp[24:4] = 0x${ip} and udp[28:2] = ${remote.port})`)
  clauses.push(...peers)
  if (!clauses.length) throw Error('所选游戏没有可验证的 UDP 端点，请重新绑定')
  return 'udp and (' + clauses.join(' or ') + ')'
}

// Before protocol validation there can be several UDP sockets/conversations.
// Reject an entire damaged candidate, never one segment of a retained stream.
class KcpCandidates {
  constructor(m, remote, onReject = () => {}, maxCandidates = 128) {
    this.m = m; this.remote = { address: normalizeAddress(remote.address), port: remote.port }
    this.onReject = onReject; this.maxCandidates = maxCandidates
    this.groups = new Map(); this.invalidFlows = new Set(); this.flows = new Set()
    this.decoder = new KcpRowDecoder()
  }
  accepts(p) {
    const local = (this.m.udpEndpoints || []).some(e => e.clientPort === p.dport &&
      (e.clientAddress === (isIP(p.dst) === 6 ? '::' : '0.0.0.0') || normalizeAddress(e.clientAddress) === p.dst))
    if (p.src === this.remote.address && p.sport === this.remote.port) return local
    // UU's local UDP relay always stays on loopback; the BPF + decodeDatagram
    // scope the stream by game PID, exact remote endpoint and KCP structure.
    if (loopbackAddress(p.src) && loopbackAddress(p.dst)) return true
    return (this.m.flows || []).some(f => f.loopback && loopbackAddress(f.serverAddress) &&
      ((p.src === f.serverAddress && p.sport === f.serverPort &&
        (local || (p.dst === f.clientAddress && p.dport === f.clientPort) ||
          // UU relays KCP through its own loopback UDP socket, not the game's UDP endpoint.
          // The capture BPF and decodeDatagram keep this scoped to the bound remote endpoint.
          loopbackAddress(p.dst))) ||
       // UU's local UDP relay delivers server packets to the loopback proxy port.
       // decodeDatagram validates the game PID and remote endpoint header.
       (loopbackAddress(p.src) && p.dst === f.serverAddress && p.dport === f.serverPort)))
  }
  rejectFlow(tuple, error, line) {
    this.invalidFlows.add(tuple)
    for (const group of this.groups.values()) if (group.tuple === tuple) { group.error = error.message; group.rows = [] }
    this.onReject(error, line, { scope: 'udp-flow', key: tuple })
  }
  push(line) {
    const row = parseUdpRow(line)
    // Apply process endpoint scope in user space too, before interpreting bytes.
    if (!this.accepts(row)) return
    const tuple = JSON.stringify([row.iface, row.src, row.sport, row.dst, row.dport])
    if (this.invalidFlows.has(tuple)) return
    this.flows.add(tuple)
    if (this.flows.size > this.maxCandidates) throw Error('KCP candidate flow limit exceeded')
    let normalized
    try { normalized = this.decoder.push(line) }
    catch (e) { this.rejectFlow(tuple, e, line); return }
    if (!normalized) return
    let packet
    try { packet = decodeDatagram(parseUdpRow(normalized), this.remote, this.m.pid ?? null) }
    catch (e) { this.rejectFlow(tuple, e, line); return }
    if (packet.body.length < 4) { this.rejectFlow(tuple, Error('Truncated KCP conversation'), line); return }
    const key = JSON.stringify([row.iface, row.src, row.sport, row.dst, row.dport, packet.envelope, packet.body.readUInt32LE(0)])
    if (!this.groups.has(key)) {
      if (this.groups.size >= this.maxCandidates) throw Error('KCP candidate conversation limit exceeded')
      this.groups.set(key, { tuple, rows: [], error: null })
    }
    const group = this.groups.get(key)
    if (group.error) return
    try { packet.segments = segments(packet.body) }
    catch (e) {
      if (e.message === 'Mixed KCP conversations') this.rejectFlow(tuple, e, line)
      else { group.error = e.message; group.rows = []; this.onReject(e, line, { scope: 'kcp-candidate', key }) }
      return
    }
    group.rows.push({ line: normalized, packet })
  }
  valid(key) {
    const group = this.groups.get(key)
    return group && !group.error && !this.invalidFlows.has(group.tuple)
  }
}

// Only a contiguous sequence prefix received before the lower time bound
// can establish bytes already consumed. An early later-sequence packet alone
// cannot move the lower cursor past a missing earlier packet.
function snapshotCursorBounds(rows, stamp, tolerance = 3) {
  if (!Number.isFinite(stamp) || !Number.isFinite(tolerance) || tolerance < 0) throw Error('Invalid KCP snapshot time bounds')
  let minCursor = 0, maxCursor = 0, contiguous = true, previousEnd = 0
  for (const row of rows) {
    if (!Number.isFinite(row.time) || !Number.isSafeInteger(row.end) || row.end < previousEnd) throw Error('Invalid KCP ordered row bounds')
    if (contiguous && row.time < stamp - tolerance) minCursor = row.end
    else contiguous = false
    if (row.time <= stamp + tolerance) maxCursor = Math.max(maxCursor, row.end)
    previousEnd = row.end
  }
  return { minCursor, maxCursor }
}

async function bootstrapKcp({ m, recovery, boot, interfaces, python, tshark, node, run, children, profile, data, closing }) {
  const remote = recovery.remoteEndpoint, filter = captureFilter(remote, m)
  const dir = path.join(boot, 'kcp'); fs.mkdirSync(dir)
  fs.writeFileSync(path.join(dir, 'module.json'), JSON.stringify(m))
  const evidence = fs.openSync(path.join(dir, 'capture.private.tsv'), 'a')
  const fields = ['frame.number', 'frame.time_epoch', 'frame.interface_id', 'ip.src', 'ipv6.src', 'udp.srcport', 'ip.dst', 'ipv6.dst', 'udp.dstport', 'udp.payload']
  // Keep one capture alive through validation and handoff: KCP sequence numbers
  // count segments, so gaps cannot be skipped using TCP byte sequence arithmetic.
  const capture = spawn(tshark, ['-l', '-n', '-B', '16', '-f', filter, ...interfaces.flatMap(i => ['-i', i]), '-s', '0', '-T', 'fields', '-E', 'separator=/t', '-E', 'occurrence=f', ...fields.flatMap(f => ['-e', f])], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  children.add(capture); capture.once('close', () => children.delete(capture))
  let bufferedBytes = 0, selected = null, selectedFlow = null, target = null, failed = null, stopped = false, evidenceOpen = true
  const recordError = (e, line, isolation = null) => {
    fs.appendFileSync(path.join(dir, 'parse-errors.private.jsonl'), JSON.stringify({ error: e.message, row: line.slice(0, 65536), truncated: line.length > 65536, isolation }) + '\n')
  }
  const candidates = new KcpCandidates(m, remote, recordError)
  const stop = () => { if (stopped) return; stopped = true; capture.kill(); if (evidenceOpen) { fs.closeSync(evidence); evidenceOpen = false } }
  capture.on('error', e => { failed = e; target?.stdin.destroy(e) })
  capture.on('close', code => { if (!stopped) { failed = Error('KCP capture stopped: ' + code); target?.stdin.end() } })
  capture.stderr.on('data', b => fs.appendFileSync(path.join(dir, 'capture.stderr.txt'), b))
  const forward = line => {
    if (!target || target.stdin.destroyed) return
    // Node buffers child stdin writes itself; pausing capture.stdout on a
    // transient write()==false can strand the live capture if no drain event
    // follows (observed with the initial handoff burst), so keep it flowing.
    target.stdin.write(line + '\n')
  }
  readline.createInterface({ input: capture.stdout }).on('line', line => {
    if (stopped || failed) return
    try {
      if (!target) {
        bufferedBytes += Buffer.byteLength(line) + 1
        if (bufferedBytes > 32 * 1024 * 1024) throw Error('KCP initialization buffer exceeded limit')
        fs.writeSync(evidence, line + '\n')
      }
      if (!selected) { candidates.push(line); return }
      const normalized = candidates.decoder.push(line)
      if (!normalized) return
      const packet = parseRow(normalized, remote, selectedFlow, m.pid ?? null)
      if (!packet) return
      if (route(packet) !== selected) throw Error('KCP conversation changed; bind again')
      if (target) forward(normalized)
      else candidates.groups.get(selected).rows.push({ line: normalized, packet })
    } catch (e) {
      try { recordError(e, line) } catch {}
      failed = e; if (target) target.stdin.destroy(e)
    }
  })
  const check = () => { if (closing()) throw Error('采集已停止'); if (failed) throw failed }
  try {
    for (let i = 0; i < 30; i++) { await sleep(200); check() }
    await run(python, [path.join(__dirname, 'p2-read-state.py'), dir]); check()
    const state = JSON.parse(fs.readFileSync(path.join(dir, 'rpc-state-recovery.json')))
    if (state.status !== 'snapshot-ready' || state.transportProtocol !== 'KCP' || JSON.stringify(state.remoteEndpoint) !== JSON.stringify(remote)) throw Error('初始化期间 KCP 连接改变')
    for (let i = 0; i < 30; i++) { await sleep(200); check() }
    const answers = []; let ordinal = 0
    for (const [key, group] of candidates.groups) {
      if (!candidates.valid(key)) continue
      try {
        const packets = group.rows.map(r => r.packet)
        const stream = assemble(packets), stamp = Date.parse(state.snapshotAtUtc) / 1000
        const bounds = snapshotCursorBounds(stream.rows, stamp)
        if (stream.rows.length < 3 || !bounds.maxCursor) continue
        const candidate = path.join(dir, 'candidate-' + ++ordinal); fs.mkdirSync(candidate)
        const cipherFile = path.join(candidate, 'cipher.private.bin'); fs.writeFileSync(cipherFile, stream.cipher)
        const first = packets[0], flow = { serverAddress: first.src, serverPort: first.sport, clientAddress: first.dst, clientPort: first.dport }
        const align = { stateFile: state.stateObject, expectedVtable: state.expectedVtable, cipherFile,
          minCursor: bounds.minCursor, maxCursor: bounds.maxCursor, maxPrefix: 4096, python,
          outDir: path.join(candidate, 'aligned'), metadata: { pid: m.pid, flow, transport: 'kcp', remoteEndpoint: remote,
            kcpConversation: stream.conversation, kcpFirstSequence: stream.firstSequence, gaps: 0, overlapsVerified: true, captureStartTcpSequence: 0 } }
        const file = path.join(candidate, 'align.private.json'); fs.writeFileSync(file, JSON.stringify(align))
        await run(node, [path.join(__dirname, 'align-rc4-late-state.cjs'), file], { timeout: 120000 }); check()
        const report = path.join(align.outDir, 'report.json'), r = JSON.parse(fs.readFileSync(report))
        if (!r.unique || !r.roundTrip) continue
        const gameUdpPorts = [...new Set((m.udpEndpoints || []).map(e => e.clientPort).filter(p => Number.isInteger(p) && p > 0 && p <= 65535))]
        const loopbackRelay = loopbackAddress(first.src) && loopbackAddress(first.dst)
        const gameUdpAddress = (m.udpEndpoints || []).find(e => gameUdpPorts.includes(e.clientPort))?.clientAddress || first.dst
        const loopbackProxyPorts = new Set((m.flows || []).filter(f => f.loopback).map(f => f.serverPort))
        const relayPorts = [flow.serverPort, flow.clientPort].filter(p => !loopbackProxyPorts.has(p))
        const relayPort = relayPorts[0] ?? flow.clientPort
        const relayAddress = relayPort === flow.serverPort ? flow.serverAddress : flow.clientAddress
        answers.push({ key, config: { identityCacheFile: path.join(data, 'identity-cache.json'), clientBuildSha256: profile.imageSha256,
          pid: m.pid, processStartUtc: m.processStartUtc, processPath: m.modulePath, transport: 'kcp',
          flow, captureInterface: interfaces[first.iface], python, tshark, serverEncryptedOrigin: 0,
          bindingUdpPorts: loopbackRelay ? gameUdpPorts : [flow.clientPort], bindingUdpFamily: isIP(loopbackRelay ? gameUdpAddress : flow.clientAddress),
          ...(loopbackRelay ? { kcpLoopbackRelay: true, bindingRelayUdpPorts: [relayPort], bindingRelayUdpFamily: isIP(relayAddress) } : {}),
          kcp: { conversation: stream.conversation, firstSequence: stream.firstSequence, envelope: first.envelope, remoteEndpoint: remote },
          initialStateFile: path.join(align.outDir, r.anchor.stateFile), initialStateSha256: r.anchor.stateSha256,
          cipherStateKind: 'validated-midstream', cipherAnchorReport: report, cipherAnchorReportSha256: sha(fs.readFileSync(report)),
          gapTimeoutMs: 3000, knownAcquisitionGaps: [{ kind: 'joined-existing-session', note: 'Earlier combat is unavailable.' }] } })
      } catch (e) { fs.appendFileSync(path.join(dir, 'alignment-errors.log'), e.message + '\n') }
    }
    check()
    const viable = answers.filter(answer => {
      if (!candidates.valid(answer.key)) return false
      try { assemble(candidates.groups.get(answer.key).rows.map(r => r.packet)); return true }
      catch (e) { fs.appendFileSync(path.join(dir, 'alignment-errors.log'), e.message + '\n'); return false }
    })
    if (viable.length !== 1) throw Error(viable.length ? 'KCP 有多个协议校验结果，未选择连接' : 'KCP 尚未得到唯一通过协议校验的状态，记录已保留')
    // Recheck the entire candidate because capture continues during alignment.
    const answer = viable[0]
    selected = answer.key; selectedFlow = { ...answer.config.flow, iface: JSON.parse(answer.key)[0] }
    return { config: answer.config, stop, attach(child) {
      target = child; target.stdin.on('error', () => stop())
      child.once('exit', stop)
      const initial = candidates.groups.get(selected).rows.map(r => r.line).join('\n') + '\n'
      candidates.groups.clear(); bufferedBytes = 0
      if (evidenceOpen) { fs.closeSync(evidence); evidenceOpen = false }
      target.stdin.write(initial)
    } }
  } catch (e) { stop(); throw e }
}
module.exports = { bootstrapKcp, captureFilter, KcpCandidates, snapshotCursorBounds }
