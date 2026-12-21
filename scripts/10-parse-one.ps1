# 10 解析单个 PDF / 图片（整本，zip 路线）
#   .\scripts\10-parse-one.ps1 -Pdf "E:\ProjectsMonth202612\input\测试.pdf"
#   .\scripts\10-parse-one.ps1 -Pdf <文件> -Tier advanced
#
# 为什么用 --format zip：
#   markdown 格式会把插图内联成 base64 data URI，整本书的 md 会膨胀到几十 MB；
#   zip 格式则输出 markdown.md + images\*.webp + middle_json.json + structured_content.json，
#   解压后即为标准交付结构。

param(
    [Parameter(Mandatory = $true)][string]$Pdf,
    [ValidateSet('flash','basic','standard','advanced')][string]$Tier = 'standard',
    [string]$OutDir
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

if (-not (Test-Path -LiteralPath $Pdf)) { throw "找不到输入文件：$Pdf" }

$name = [System.IO.Path]::GetFileNameWithoutExtension($Pdf)
if (-not $OutDir) { $OutDir = Join-Path $Root "output\$name" }
if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }

$zip = Join-Path (Join-Path $Root '.tmp') "$name.zip"
$log = Join-Path $Root ("logs\parse-{0}-{1}.log" -f $name, (Get-Date -Format 'yyyyMMdd-HHmmss'))

Write-Host "输入 : $Pdf" -ForegroundColor Cyan
Write-Host "档位 : $Tier" -ForegroundColor Cyan
Write-Host "输出 : $OutDir" -ForegroundColor Cyan
Write-Host ""

$sw = [System.Diagnostics.Stopwatch]::StartNew()
$cliArgs = @('parse', $Pdf, '-o', $zip, '--format', 'zip')
if ($Tier -ne 'standard') { $cliArgs += @('--tier', $Tier) }

& "$Root\.venv\Scripts\mineru-kit.exe" @cliArgs 2>&1 |
    Where-Object { $_ -notmatch 'rope_parameters|Qwen2VLConfig' } |
    Tee-Object -FilePath $log

if (-not (Test-Path $zip)) { throw "未生成 zip，请查日志：$log" }

Expand-Archive -LiteralPath $zip -DestinationPath $OutDir -Force
Remove-Item -LiteralPath $zip -Force

# 统一命名：markdown.md -> <书名>.md
$mdIn = Join-Path $OutDir 'markdown.md'
$mdOut = Join-Path $OutDir "$name.md"
if (Test-Path $mdIn) { Move-Item -LiteralPath $mdIn -Destination $mdOut -Force }

$sw.Stop()
Write-Host ("耗时 {0:N1} 分钟，日志：{1}" -f $sw.Elapsed.TotalMinutes, $log) -ForegroundColor Green

$imgs = Join-Path $OutDir 'images'
$n = if (Test-Path $imgs) { (Get-ChildItem $imgs -File).Count } else { 0 }
Write-Host "产物：$mdOut（插图 $n 张）" -ForegroundColor Green
Write-Host "下一步质检：.\scripts\20-quality-check.ps1 -Book `"$name`"" -ForegroundColor Green
