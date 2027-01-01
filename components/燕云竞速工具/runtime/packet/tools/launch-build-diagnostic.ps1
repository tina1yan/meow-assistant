param([Parameter(Mandatory=$true)][string]$ClientDirectory)
$ErrorActionPreference='Stop'
# Match the desktop's settings order; never enumerate or choose a game here.
$appName='LQ '+[char]0x71D5+[char]0x4E91+' Logs'
$preferenceRoot=Join-Path $env:APPDATA $appName
$legacyData=Join-Path $preferenceRoot 'data'
$dataDir=Join-Path $env:APPDATA 'LQ-yysls-Logs\data'
$captureOverride=$null
foreach($config in @((Join-Path $ClientDirectory 'desktop.local.json'),(Join-Path $preferenceRoot 'paths.json'))){
 if(Test-Path -LiteralPath $config){
  $settings=Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json
  if($settings.dataDir){$dataDir=$settings.dataDir}
  if($settings.captureRoot){$captureOverride=$settings.captureRoot}
 }
}
if($dataDir -eq $legacyData){$dataDir=Join-Path $env:APPDATA 'LQ-yysls-Logs\data'}
$captures=if($captureOverride){$captureOverride}else{Join-Path $dataDir 'captures'}
# A directory selected mid-session applies only after stopping. Inspect that active session.
$runningFile=Join-Path $preferenceRoot 'running-client.json'
if(Test-Path -LiteralPath $runningFile){
 $running=Get-Content -LiteralPath $runningFile -Raw -Encoding UTF8 | ConvertFrom-Json
 if($running.captureRoot -and (Get-Process -Id $running.pid -ErrorAction SilentlyContinue)){$captures=$running.captureRoot}
}
& (Join-Path $PSScriptRoot 'collect-build-diagnostic.ps1') -BindingFile (Join-Path $captures 'binding.private.json') -OutputDirectory (Join-Path $captures 'compatibility')
exit $LASTEXITCODE
