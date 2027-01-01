# Backup, copy the local packet engine into the meow layout, then smoke-test.
# Does not delete the old component folder.
param(
  [string]$InstallDir = "$env:LOCALAPPDATA\Programs\MeowAssistant",
  [string]$DataDir = "$env:LOCALAPPDATA\MeowAssistant",
  [int]$Seconds = 25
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
& $exe --capture-check
$capture = $LASTEXITCODE
$proc = Start-Process -FilePath $exe -ArgumentList '--self-test' -PassThru -WindowStyle Hidden
$deadline = (Get-Date).AddSeconds($Seconds)
while (!$proc.HasExited -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 400 }
if (!$proc.HasExited) { Stop-Process -Id $proc.Id -Force }
$self = if ($proc.HasExited) { $proc.ExitCode } else { 74 }
$pass = ($migrate -eq 0 -and $self -eq 0)
[pscustomobject]@{
  pass = $pass
  backup = $backup
  migrateExit = $migrate
  captureExit = $capture
  selfTestExit = $self
  deletedOldFolder = $false
} | ConvertTo-Json
if (!$pass) { exit 1 }
