# 40 一条命令跑全流程：体检 → 定方案 → 分段解析 → 合并 → 保真构建
#   .\scripts\40-run-all.ps1 -Pdf "G:\某书.pdf"
#   .\scripts\40-run-all.ps1 -Pdf "G:\某书.pdf" -Probe          # 先试解析 6 页，用真实公式密度校准方案
#   .\scripts\40-run-all.ps1 -Pdf ... -PlanOnly                 # 只出体检 + 方案，不解析
#   .\scripts\40-run-all.ps1 -Pdf ... -SkipParse                # 跳过解析（已有产物），只重建 PDF
#   .\scripts\40-run-all.ps1 -Pdf ... -Layout reflow            # 改成电子书重排
#
# 各步可单独跑：30-profile-book.py / 31-plan.py / 12-parse-chunked.ps1 / 13-merge-chunks.py / 22-build.ps1

param(
    [Parameter(Mandatory = $true)][string]$Pdf,
    [string]$Book = '',
    [switch]$Probe,
    [switch]$PlanOnly,
    [switch]$SkipParse,
    [ValidateSet('preserve','reflow','auto')][string]$Layout = 'auto'
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

if (-not (Test-Path -LiteralPath $Pdf)) { throw "找不到 PDF：$Pdf" }
if (-not $Book) { $Book = [System.IO.Path]::GetFileNameWithoutExtension($Pdf) }
$dir = Join-Path $Root "output\$Book"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'logs') | Out-Null

$prof = Join-Path $dir 'book-profile.json'
$plan = Join-Path $dir 'plan.json'
$sw = [System.Diagnostics.Stopwatch]::StartNew()

# ---------- 1. 体检 ----------
Write-Host "`n[1/5] 书籍体检" -ForegroundColor Cyan
& $PY (Join-Path $PSScriptRoot '30-profile-book.py') $Pdf -o $prof
if ($LASTEXITCODE -ne 0) { throw "体检失败" }

# ---------- 2. 初次定方案 ----------
Write-Host "`n[2/5] 方案决策" -ForegroundColor Cyan
& $PY (Join-Path $PSScriptRoot '31-plan.py') --profile $prof -o $plan
if ($LASTEXITCODE -ne 0) { throw "方案决策失败" }

$p = Get-Content $plan -Raw | ConvertFrom-Json
if ($Layout -ne 'auto') {
    $p.layout = $Layout
    $p | ConvertTo-Json -Depth 8 | Set-Content $plan -Encoding utf8
    Write-Host "  已按命令行覆盖排版方式：$Layout" -ForegroundColor Yellow
}
if ($Book.Length -gt 40) {
    Write-Host "  提示：书名较长，产物目录也会很长；可用 -Book `"短名`" 指定目录名" -ForegroundColor DarkGray
}
if ($PlanOnly) {
    Write-Host "`n只出方案，已停止。方案文件：$plan" -ForegroundColor Green
    return
}

# ---------- 3. 可选：小样校准 ----------
if ($Probe -and -not $SkipParse) {
    Write-Host "`n[3/5] 抽样校准（前 6 页）" -ForegroundColor Cyan
    $probeZip = Join-Path $Root ".tmp\$Book-probe.zip"
    New-Item -ItemType Directory -Force -Path (Join-Path $Root '.tmp') | Out-Null
    $probeArgs = @('parse', $Pdf, '-o', $probeZip, '--format', 'zip', '--pages', '1-6',
                   '--tier', $p.tier, '--ocr-mode', $p.ocr_mode)
    & "$Root\.venv\Scripts\mineru-kit.exe" @probeArgs 2>&1 |
        Where-Object { $_ -notmatch 'rope_parameters|Qwen2VLConfig' } | Out-Null
    if (Test-Path $probeZip) {
        $probeDir = Join-Path $dir '_probe'
        if (Test-Path $probeDir) { Remove-Item $probeDir -Recurse -Force }
        Expand-Archive -LiteralPath $probeZip -DestinationPath $probeDir -Force
        $pm = Join-Path $dir 'probe-metrics.json'
        & $PY (Join-Path $PSScriptRoot '32-probe-metrics.py') (Join-Path $probeDir 'middle_json.json') -o $pm
        & $PY (Join-Path $PSScriptRoot '31-plan.py') --profile $prof --metrics $pm -o $plan
        $p = Get-Content $plan -Raw | ConvertFrom-Json
    } else {
        Write-Host "  抽样失败，沿用初判方案" -ForegroundColor Yellow
    }
} else {
    Write-Host "`n[3/5] 跳过抽样（-Probe 可开启）" -ForegroundColor DarkGray
}

# ---------- 4. 解析 ----------
if ($SkipParse) {
    Write-Host "`n[4/5] 跳过解析（-SkipParse）" -ForegroundColor DarkGray
} elseif ($p.chunk_pages -gt 0) {
    Write-Host "`n[4/5] 分段解析（每段 $($p.chunk_pages) 页，可中断续跑）" -ForegroundColor Cyan
    & (Join-Path $PSScriptRoot '12-parse-chunked.ps1') -Book $Book -Pdf $Pdf
    $have = (Get-ChildItem (Join-Path $dir '_chunks') -Filter 'chunk-*.zip' -File -ErrorAction SilentlyContinue).Count
    $need = [math]::Ceiling($p.pages / $p.chunk_pages)
    if ($have -lt $need) {
        Write-Host "`n还有段没跑完（$have/$need），先停在这里。再执行同一条命令即可续跑。" -ForegroundColor Yellow
        return
    }
    Write-Host "`n[4.5/5] 合并分段" -ForegroundColor Cyan
    & $PY (Join-Path $PSScriptRoot '13-merge-chunks.py') --book $Book
} else {
    Write-Host "`n[4/5] 整本解析" -ForegroundColor Cyan
    & (Join-Path $PSScriptRoot '10-parse-one.ps1') -Pdf $Pdf -Tier $p.tier -OutDir $dir
}

# ---------- 5. 构建 ----------
Write-Host "`n[5/5] 构建 PDF" -ForegroundColor Cyan
& (Join-Path $PSScriptRoot '22-build.ps1') -Book $Book -Layout $p.layout

$sw.Stop()
Write-Host ("`n全流程结束，用时 {0:N1} 分钟。产物目录：{1}" -f $sw.Elapsed.TotalMinutes, $dir) -ForegroundColor Green
Write-Host "重跑版式不必重新解析：.\scripts\22-build.ps1 -Book `"$Book`"" -ForegroundColor DarkGray
