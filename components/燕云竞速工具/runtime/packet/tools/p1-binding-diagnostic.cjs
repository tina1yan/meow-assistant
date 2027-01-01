'use strict'

// Only fixed-code diagnostics are suitable for the recovery UI and for sharing.
const reasons = {
  binding_process_missing: 'Selected game process not found',
  binding_process_unavailable: 'Unable to verify selected game process',
  binding_start_time_changed: 'Game process start time differs from binding',
  binding_start_time_unavailable: 'Unable to verify game process start time',
  binding_image_path_changed: 'Game image path differs from binding',
  binding_image_path_unavailable: 'Unable to verify game image path',
  binding_transport_missing: 'Previously verified game connection not found',
  binding_transport_ambiguous: 'Previously verified game connection is not unique',
  binding_transport_unavailable: 'Unable to verify game connection',
  binding_transport_changed: 'Connection changed; bind again',
  binding_watcher_unavailable: 'Game binding watcher unavailable',
  binding_watcher_invalid_response: 'Invalid game binding watcher response',
  binding_watcher_timeout: 'Game binding verification timed out',
}

function bindingReason(code) {
  return typeof code === 'string' && Object.hasOwn(reasons, code) ? reasons[code] : null
}

const imagePathDifferences = new Set([
  'expected_path_missing', 'separator', 'prefix', 'device_namespace', 'file_name', 'drive', 'directory',
])

function safeImagePathDifference(code, value) {
  return code === 'binding_image_path_changed' && imagePathDifferences.has(value) ? value : null
}

module.exports = { bindingReason, safeImagePathDifference }
