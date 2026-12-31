$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$dir = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\test-bin'
New-Item -Path $dir -ItemType Directory -Force | Out-Null
$out = Join-Path $dir 'MirrorExamples.exe'
$sources = (Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot '..\src\lens') -Filter '*.cs' -File).FullName
& $compiler /nologo /optimize+ /codepage:65001 /platform:x64 /target:exe /main:ZhaoyingHud.MirrorExamples /reference:System.Drawing.dll /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll "/out:$out" $sources "$PSScriptRoot\MirrorExamples.cs"
if ($LASTEXITCODE) { throw 'Could not compile the synthetic mirror tests' }
& $out
if ($LASTEXITCODE) { throw 'Mirror tests failed' }
