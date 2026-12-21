# 12 分段解析（可续跑）：整本书按页切成若干段，每段单独出一个 zip
#   .\scripts\12-parse-chunked.ps1 -Book "离散数学及其应用_第8版" -Pdf "G:\某书.pdf"
#   .\scripts\12-parse-chunked.ps1 -Book ... -Pdf ... -ChunkPages 100 -Only 3,4   # 只跑第 3、4 段
#
# 为什么要分段：
#   MinerU 只在全部跑完才写 zip，整本 854 页一把梭中途停 = 全白做。
#   分段后每段跑完立刻落盘，中断了重跑会自动跳过已完成的段。
#
# 产物：output\<Book>\_chunks\chunk-0001.zip …（默认保留，方便重跑/合并）
# 提示：本脚本只管分段出 zip，合并用 13-merge-chunks.py，构建用 22-build.ps1。

param(
    [Parameter(Mandatory = $true)][string]$Book,
    [Parameter(Mandatory = $true)][string]$Pdf,
    [int]$ChunkPages = 0,          # 0 = 读 plan.json，再不行按 100
    [string]$Tier = '',
    [string]$OcrMode = '',
    [int[]]$Only = @(),            # 只跑指定段号（从 1 开始）
    [switch]$KeepZip = $true
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

if (-not (Test-Path -LiteralPath $Pdf)) { throw "找不到输入：$Pdf" }

$dir = Join-Path $Root "output\$Book"
$chunkDir = Join-Path $dir '_chunks'
New-Item -ItemType Directory -Force -Path $chunkDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'logs') | Out-Null

# ---- 读 plan.json 补齐参数 ----
$plan = $null
$planPath = Join-Path $dir 'plan.json'
if (Test-Path $planPath) { $plan = Get-Content $planPath -Raw | ConvertFrom-Json }
if (-not $Tier)    { $Tier    = if ($plan) { $plan.tier } else { 'standard' } }
if (-not $OcrMode) { $OcrMode = if ($plan) { $plan.ocr_mode } else { 'auto' } }
if ($ChunkPages -le 0) {
    $ChunkPages = if ($plan -and $plan.chunk_pages) { [int]$plan.chunk_pages } else { 100 }
}
if ($ChunkPages -le 0) { $ChunkPages = 100 }

# ---- 页数 ----
$pages = & $PY -c "import pypdf,sys;print(len(pypdf.PdfReader(sys.argv[1]).pages))" $Pdf
$pages = [int]$pages.Trim()
$nchunks = [math]::Ceiling($pages / $ChunkPages)

Write-Host "书   : $Book" -ForegroundColor Cyan
Write-Host "页数 : $pages  分 $nchunks 段（每段 $ChunkPages 页）" -ForegroundColor Cyan
Write-Host "档位 : $Tier   OCR: $OcrMode" -ForegroundColor Cyan
Write-Host ""

$done = 0; $skipped = 0; $failed = @()
$swAll = [System.Diagnostics.Stopwatch]::StartNew()

for ($c = 1; $c -le $nchunks; $c++) {
    if ($Only.Count -gt 0 -and $Only -notcontains $c) { continue }

    $zip = Join-Path $chunkDir ('chunk-{0:D4}.zip' -f $c)
    if (Test-Path $zip) {
        Write-Host ("[{0}/{1}] 已存在，跳过：{2}" -f $c, $nchunks, (Split-Path $zip -Leaf)) -ForegroundColor DarkGray
        $skipped++; continue
    }

    $from = ($c - 1) * $ChunkPages + 1
    $to   = [math]::Min($c * $ChunkPages, $pages)
    $log  = Join-Path $Root ('logs\parse-{0}-c{1:D4}.log' -f $Book, $c)

    Write-Host ("[{0}/{1}] 第 {2}-{3} 页 …" -f $c, $nchunks, $from, $to) -ForegroundColor Cyan
    $sw = [System.Diagnostics.Stopwatch]::StartNew()

    $cliArgs = @('parse', $Pdf, '-o', $zip, '--format', 'zip',
                 '--pages', "$from-$to", '--tier', $Tier, '--ocr-mode', $OcrMode)
    try {
        & "$Root\.venv\Scripts\mineru-kit.exe" @cliArgs 2>&1 |
            Where-Object { $_ -notmatch 'rope_parameters|Qwen2VLConfig' } |
            Tee-Object -FilePath $log | Out-Null
        if (-not (Test-Path $zip)) { throw "未生成 zip" }
        $sw.Stop()
        $done++
        $rate = ($to - $from + 1) / [math]::Max(1, $sw.Elapsed.TotalSeconds)
        Write-Host ("      完成，{0:N1} 分钟（{1:N3} 页/秒）" -f $sw.Elapsed.TotalMinutes, $rate) -ForegroundColor Green
        Write-Host ("      剩余约 {0:N0} 分钟" -f (($nchunks - $c) * $sw.Elapsed.TotalMinutes)) -ForegroundColor DarkGray
    } catch {
        Write-Host ("      失败：{0}（日志 {1}）" -f $_.Exception.Message, $log) -ForegroundColor Red
        $failed += $c
    }
}

$swAll.Stop()
Write-Host ""
Write-Host ("本轮：完成 {0} 段 / 跳过 {1} 段 / 失败 {2} 段，累计 {3:N1} 分钟" -f `
    $done, $skipped, $failed.Count, $swAll.Elapsed.TotalMinutes) -ForegroundColor Green
if ($failed.Count) {
    Write-Host ("失败段：{0}　可只重跑这些段：-Only {1}" -f ($failed -join ','), ($failed -join ',')) -ForegroundColor Yellow
}

$have = (Get-ChildItem $chunkDir -Filter 'chunk-*.zip' -File).Count
if ($have -eq $nchunks) {
    Write-Host "全部 $nchunks 段就绪，下一步：" -ForegroundColor Green
    Write-Host "  & `$PY .\scripts\13-merge-chunks.py --book `"$Book`"" -ForegroundColor Green
} else {
    Write-Host ("已完成 {0}/{1} 段，再跑一次本脚本即可续上" -f $have, $nchunks) -ForegroundColor Yellow
}
