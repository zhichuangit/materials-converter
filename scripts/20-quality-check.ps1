# 20 自动质检（封装 quality_check.py）
#   .\scripts\20-quality-check.ps1 -Book "高等数学"
#   .\scripts\20-quality-check.ps1 -Book "高等数学" -Json

param(
    [Parameter(Mandatory = $true)][string]$Book,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

$dir = Join-Path $Root "output\$Book"
if (-not (Test-Path $dir)) { throw "找不到输出目录：$dir" }

$py = Join-Path $PSScriptRoot 'quality_check.py'
$args = @($py, $dir)
if ($Json) { $args += '--json' }

python @args
