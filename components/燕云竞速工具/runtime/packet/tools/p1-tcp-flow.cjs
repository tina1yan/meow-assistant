'use strict'
const { isIP } = require('net')

const TCP_FIELDS = ['frame.number', 'frame.time_epoch', 'frame.interface_id', 'ip.src', 'tcp.srcport',
  'ip.dst', 'tcp.dstport', 'tcp.seq_raw', 'tcp.len', 'tcp.flags.syn', 'tcp.flags.fin',
  'tcp.flags.reset', 'tcp.payload', 'ipv6.src', 'ipv6.dst']

function nativeAddress(value) {
  if (typeof value !== 'string') return null
  if (!value.includes(':')) return isIP(value) === 4 ? value : null
  const [ip, scope, ...extra] = value.split('%')
  const family = isIP(ip)
  if (family !== 6 || extra.length || (scope !== undefined && (!/^\d+$/.test(scope) || Number(scope) > 0xffffffff))) return null
  const canonical = new URL('http://[' + ip + ']/').hostname.slice(1, -1)
  return Number(scope) ? `${canonical}%${Number(scope)}` : canonical
}

function captureAddress(value) {
  const ip = nativeAddress(value)?.split('%')[0]
  const mapped = ip?.match(/^::ffff:([\da-f]+):([\da-f]+)$/)
  return mapped ? mapped.slice(1).flatMap(word => [parseInt(word, 16) >> 8, parseInt(word, 16) & 255]).join('.') : ip
}

function flowKey(flow, address = nativeAddress) {
  return JSON.stringify([address(flow.serverAddress), flow.serverPort, address(flow.clientAddress), flow.clientPort])
}

function packetFlowKey(packet) {
  return JSON.stringify([packet.src, packet.sport, packet.dst, packet.dport])
}

function tcpFlows(module) {
  return [...(module.flows || []), ...(module.ipv6Flows || [])].filter(flow => !flow.captureUnavailable)
}

// International servers can connect directly over TCP or through a local
// accelerator (loopback TCP/UDP relay). Scope the owned flows explicitly so a
// direct attempt never mixes accelerator sockets into its capture scope.
function tcpFlowsForScope(module, scope) {
  const pick = scope === 'direct' ? flow => !flow.loopback : scope === 'loopback' ? flow => !!flow.loopback : () => true
  return { ...module, flows: (module.flows || []).filter(pick), ipv6Flows: (module.ipv6Flows || []).filter(pick) }
}

function tcpFilter(flows, bidirectional = false) {
  const direction = (src, sport, dst, dport) => `(src host ${src} and src port ${sport} and dst host ${dst} and dst port ${dport})`
  const clauses = new Set()
  for (const f of flows) {
    const src = captureAddress(f.serverAddress), dst = captureAddress(f.clientAddress)
    const family = isIP(src)
    if (!family || family !== isIP(dst) || ![f.serverPort, f.clientPort].every(p => Number.isInteger(p) && p > 0 && p <= 65535)) {
      throw Error('Invalid TCP capture tuple')
    }
    const incoming = direction(src, f.serverPort, dst, f.clientPort)
    const outgoing = direction(dst, f.clientPort, src, f.serverPort)
    clauses.add(`(${family === 6 ? 'ip6' : 'ip'} and (${incoming}${bidirectional ? ' or ' + outgoing : ''}))`)
  }
  return clauses.size ? `tcp and (${[...clauses].join(' or ')})` : 'tcp and port 0'
}

function parseTcpRow(line) {
  const a = line.replace(/\r$/, '').split('\t')
  if (a.length !== 13 && a.length !== 15) throw Error('Invalid capture row')
  const v4 = a[3] && a[5] && !a[13] && !a[14]
  const v6 = !a[3] && !a[5] && a[13] && a[14]
  if (!v4 && !v6) return null
  const src = v4 ? a[3] : a[13], dst = v4 ? a[5] : a[14], family = v4 ? 4 : 6
  if (isIP(src) !== family || isIP(dst) !== family || src.includes('%') || dst.includes('%')) return null
  return { frame: +a[0], time: a[1], iface: a[2], src: v4 ? src : captureAddress(src), sport: +a[4],
    dst: v4 ? dst : captureAddress(dst), dport: +a[6], seq: +a[7], len: +a[8],
    syn: a[9], fin: a[10], rst: a[11], hex: a[12] }
}

module.exports = { TCP_FIELDS, captureAddress, flowKey, packetFlowKey, tcpFlows, tcpFlowsForScope, tcpFilter, parseTcpRow }
