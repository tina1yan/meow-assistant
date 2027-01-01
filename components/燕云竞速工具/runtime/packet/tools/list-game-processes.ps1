param([ValidateRange(0,2147483647)][int]$GameProcessId=0)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$processes=if($GameProcessId -gt 0){Get-Process -Id $GameProcessId -ErrorAction SilentlyContinue}else{Get-Process -Name yysls,wwm -ErrorAction SilentlyContinue}
$rows=@($processes | ForEach-Object {
 $gameProcess=$_
 try {
  $module=$gameProcess.MainModule;$started=$gameProcess.StartTime
  if(-not $module -or [string]::IsNullOrWhiteSpace($module.FileName) -or -not $started){throw 'Process identity is inaccessible'}
  [pscustomobject]@{pid=$gameProcess.Id;name=$gameProcess.ProcessName;title=$gameProcess.MainWindowTitle;path=$module.FileName;startedAt=$started.ToUniversalTime().ToString('o');accessible=$true}
 }
 catch { [pscustomobject]@{pid=$gameProcess.Id;name=$gameProcess.ProcessName;title='';path='';startedAt='';accessible=$false} }
})
ConvertTo-Json -InputObject $rows -Compress
