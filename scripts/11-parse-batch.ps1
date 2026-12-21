# 11 批量解析：遍历 input 下所有 PDF（含子目录），逐个串行处理
#   .\scripts\11-parse-batch.ps1
#   .\scripts\11-parse-batch.ps1 -Tier advanced -SkipDone
# 说明：16 GB 显存下并发 1 最稳；失败项记入 logs\failed.txt 便于重跑。

param(
    [ValidateSet('flash','basic','standard','advanced')][string]$Tier = 'standard',
    [string]$InputDir,
    [switch]$SkipDone
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

if (-not $InputDir) { $InputDir = Join-Path $Root 'input' }
if (-not (Test-Path $InputDir)) { throw "输入目录不存在：$InputDir" }

$pdfs = Get-ChildItem -LiteralPath $InputDir -Recurse -File -Include *.pdf,*.PDF | Sort-Object FullName
if (-not $pdfs) { Write-Host "输入目录下没有 PDF。" -ForegroundColor Yellow; exit 0 }

Write-Host ("共发现 {0} 个 PDF，档位 {1}" -f $pdfs.Count, $Tier) -ForegroundColor Cyan

$kit = Join-Path $Root '.venv\Scripts\mineru-kit.exe'
$failed = @()
$idx = 0
$total = [System.Diagnostics.Stopwatch]::StartNew()

foreach ($pdf in $pdfs) {
    $idx++
    $name = $pdf.BaseName
    $outDir = Join-Path $Root "output\$name"
    $mdOut = Join-Path $outDir "$name.md"

    if ($SkipDone -and (Test-Path $mdOut)) {
        Write-Host ("[{0}/{1}] 跳过（已有产物）{2}" -f $idx, $pdfs.Count, $name) -ForegroundColor DarkGray
        continue
    }

    Write-Host ("`n[{0}/{1}] {2}" -f $idx, $pdfs.Count, $pdf.FullName) -ForegroundColor Cyan
    if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }

    $zip = Join-Path (Join-Path $Root '.tmp') "$name.zip"
    $log = Join-Path $Root ("logs\parse-{0}-{1}.log" -f $name, (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $sw = [System.Diagnostics.Stopwatch]::StartNew()

    $cliArgs = @('parse', $pdf.FullName, '-o', $zip, '--format', 'zip')
    if ($Tier -ne 'standard') { $cliArgs += @('--tier', $Tier) }

    try {
        & $kit @cliArgs 2>&1 |
            Where-Object { $_ -notmatch 'rope_parameters|Qwen2VLConfig' } |
            Tee-Object -FilePath $log | Out-Null

        if (-not (Test-Path $zip)) { throw "未生成 zip" }

        Expand-Archive -LiteralPath $zip -DestinationPath $outDir -Force
        Remove-Item -LiteralPath $zip -Force

        $mdIn = Join-Path $outDir 'markdown.md'
        if (Test-Path $mdIn) { Move-Item -LiteralPath $mdIn -Destination $mdOut -Force }
        if (-not (Test-Path $mdOut)) { throw "无 Markdown 产物" }

        $sw.Stop()
        Write-Host ("    完成，用时 {0:N1} 分钟" -f $sw.Elapsed.TotalMinutes) -ForegroundColor Green
    } catch {
        $sw.Stop()
        Write-Host ("    失败：{0}" -f $_.Exception.Message) -ForegroundColor Red
        $failed += "$($pdf.FullName)`t$($_.Exception.Message)`t$log"
    }
}

$total.Stop()
Write-Host ("`n全部结束，总用时 {0:N1} 分钟" -f $total.Elapsed.TotalMinutes) -ForegroundColor Cyan

if ($failed.Count -gt 0) {
    $ff = Join-Path $Root 'logs\failed.txt'
    $failed | Set-Content -Path $ff -Encoding UTF8
    Write-Host ("失败 {0} 个，清单：{1}" -f $failed.Count, $ff) -ForegroundColor Red
    $failed | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkRed }
} else {
    Write-Host "全部成功。" -ForegroundColor Green
}
