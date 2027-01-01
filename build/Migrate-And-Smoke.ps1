# Backup, copy the local packet engine into the meow layout, then check paths.
# Does not launch the game, start capture, or delete the old component folder.
param(
  [string]$InstallDir = "$env:LOCALAPPDATA\Programs\MeowAssistant",
  [string]$DataDir = "$env:LOCALAPPDATA\MeowAssistant"
)
$ErrorActionPreference = 'Stop'
if (!(Test-Path -LiteralPath $InstallDir)) {
  $alt = "$env:LOCALAPPDATA\Programs\MeowAssistantReader"
  if (Test-Path -LiteralPath $alt) { $InstallDir = $alt }
}
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $DataDir "backup-layout-$stamp"
New-Item -ItemType Directory -Force -Path $backup | Out-Null
foreach ($item in @(
  (Join-Path $InstallDir 'components\燕云竞速工具'),
  (Join-Path $DataDir 'logs_research'),
  (Join-Path $DataDir 'captures')
)) {
  if (Test-Path -LiteralPath $item) {
    Copy-Item -LiteralPath $item -Destination (Join-Path $backup (Split-Path $item -Leaf)) -Recurse -Force
  }
}
$exe = Join-Path $InstallDir '喵喵小助手.exe'
if (!(Test-Path -LiteralPath $exe)) { throw "missing $exe" }
& $exe --migrate-layout
$migrate = $LASTEXITCODE
$config = Join-Path $InstallDir 'engine\packet\config\client-build.json'
$captures = Join-Path $DataDir 'captures'
$configOk = Test-Path -LiteralPath $config
$capturesOk = Test-Path -LiteralPath $captures
$build = ''
if ($configOk) {
  $json = Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json
  foreach ($row in @($json.builds)) {
    if ($row.id) { $build = [string]$row.id }
  }
}
$pass = ($migrate -eq 0 -and $configOk -and $capturesOk)
[pscustomobject]@{
  pass = $pass
  backup = $backup
  migrateExit = $migrate
  config = $config
  configOk = $configOk
  captures = $captures
  capturesOk = $capturesOk
  lastBuildId = $build
  launchedGame = $false
  startedCapture = $false
  deletedOldFolder = $false
} | ConvertTo-Json
if (!$pass) { exit 1 }
