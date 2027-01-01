param([string]$Out = "$PSScriptRoot\..\out\shutdown")
$ErrorActionPreference = 'Stop'
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (!(Test-Path -LiteralPath $compiler)) { $compiler = "$env:WINDIR\Microsoft.NET\Framework\v4.0.30319\csc.exe" }
New-Item -ItemType Directory -Path $Out -Force | Out-Null
$target = Join-Path $Out 'M1关机动画工具.exe'
& $compiler /nologo /target:winexe /platform:anycpu /optimize+ /codepage:65001 "/out:$target" "$PSScriptRoot\M1OffTool.cs"
if ($LASTEXITCODE) { exit $LASTEXITCODE }
Get-FileHash -LiteralPath $target
