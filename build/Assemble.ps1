param(
  [Parameter(Mandatory=$true)][string]$Python,
  [Parameter(Mandatory=$true)][string]$Compiler,
  [string]$QtCache="$env:LOCALAPPDATA\Programs\MeowAssistantReader\deps"
)
$ErrorActionPreference='Stop'
$Python=(Resolve-Path -LiteralPath $Python).Path
$Compiler=(Resolve-Path -LiteralPath $Compiler).Path
$qt=(Resolve-Path -LiteralPath $QtCache).Path
$root=Split-Path -Parent $PSScriptRoot
if(!(Test-Path -LiteralPath "$qt\PySide6\Qt6Widgets.dll")){throw "Qt widgets missing"}
$env:MEOW_WHEEL_CACHE=$qt
Push-Location -LiteralPath $root
try {
    foreach($file in @('Build-Assistant.cmd')){
        & "$root\src\$file"
        if($LASTEXITCODE -ne 0){throw "Build failed for $file"}
    }
    & "$root\src\lens\build.ps1"
    & $Python -I -B -X utf8 "$root\build\package.py"
    if($LASTEXITCODE -ne 0){throw "Bundling failed"}
    & $Compiler /Q "$root\build\Meow.iss"
    if($LASTEXITCODE -ne 0){throw "Installer build failed"}
    & $Python -I -B -X utf8 "$root\build\source_bundle.py"
    if($LASTEXITCODE -ne 0){throw "Source archive failed"}
    Get-ChildItem -LiteralPath "$root\install" -File | Where-Object { $_.Name -notlike 'QA-*' } | Get-FileHash -Algorithm SHA256
}finally{Pop-Location}
