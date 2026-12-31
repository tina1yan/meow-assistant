$ErrorActionPreference='Stop'
$compiler=Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
Push-Location -LiteralPath $PSScriptRoot
try {
 $argsCompile=@('/nologo','/target:winexe','/optimize+','/codepage:65001','/platform:x64','/win32manifest:hud.manifest','/reference:System.Web.Extensions.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/out:MeowLens.exe')
 foreach($num in @(0,1,2,3,4,5,6,7,8,9,11,12,13,14,15,18,19,20,21,23,24,25,26)){ $argsCompile+=("/resource:..\voice-v3\v$num.wav,v$num.wav") }
 & $compiler @argsCompile '*.cs'
 if($LASTEXITCODE -ne 0){throw 'Build failed'}
}finally{ Pop-Location }

