function selectProfile(config, imageSha256) {
  const profiles = config.builds || [config]
  const matches = profiles.filter(p => p.imageSha256 === imageSha256)
  return matches.length === 1 ? matches[0] : null
}
function unsupportedBuild(edition) {
  const label = edition ? ` ${edition} ` : ''
  return {code: 'unsupported_client_build', message: `当前${label}游戏版本尚未适配，请更新 YYLOGS 后再试`}
}
function clientSupportError(modulePath, profile) {
  const variant = require('path').win32.basename(require('path').win32.dirname(modulePath)).toLowerCase()
  if (variant === 'win64rh') {
    // RH admission is separate from R's exact-image profiles. Never append a
    // duplicate hash to client-build.json: readers require one unique profile.
    const unsupported = unsupportedBuild('64rh')
    if (!profile) return unsupported
    let compatibility
    try { compatibility = require('../config/win64rh-builds.json') } catch { return unsupported }
    if (!compatibility || compatibility.schema !== 'yylogs.win64rh-builds/1' || !Array.isArray(compatibility.builds)) return unsupported
    const matches = compatibility.builds.filter(p => p.imageSha256 === profile.imageSha256 && p.decodingProfile === profile.id)
    return matches.length === 1 ? null : unsupported
  }
  if (!profile) return unsupportedBuild(variant === 'win64r' ? '64r' : null)
  return null
}
module.exports = { selectProfile, clientSupportError }
