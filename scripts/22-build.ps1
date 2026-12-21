# 22 构建 PDF（按 plan.json 选保真排版或电子书重排）
#   .\scripts\22-build.ps1 -Book "离散数学及其应用_第8版"
#   .\scripts\22-build.ps1 -Book ... -Layout reflow      # 强制电子书重排
#
# 保真（preserve，默认）：按原书页面尺寸与块坐标落位，页数、页眉页码、插图位置跟原件一致，
#                        但文字可搜索、公式是 LaTeX。输入用 merged\middle_json.json 或 middle_json.json。
# 重排（reflow）：调 21-rebuild-pdf.ps1，走 md → pandoc → typst/latex，版式是重新设计的。

param(
    [Parameter(Mandatory = $true)][string]$Book,
    [ValidateSet('preserve','reflow','auto')][string]$Layout = 'auto',
    [string]$Engine = ''
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

$dir = Join-Path $Root "output\$Book"
if (-not (Test-Path $dir)) { throw "目录不存在：$dir" }

# ---- 读方案 ----
$plan = $null
$planPath = Join-Path $dir 'plan.json'
if (Test-Path $planPath) { $plan = Get-Content $planPath -Raw | ConvertFrom-Json }
if ($Layout -eq 'auto') { $Layout = if ($plan) { $plan.layout } else { 'preserve' } }
if (-not $Engine) { $Engine = if ($plan) { $plan.engine } else { 'typst' } }

if ($Layout -eq 'reflow') {
    Write-Host "=== 电子书重排：转交 21-rebuild-pdf.ps1 ===" -ForegroundColor Cyan
    & (Join-Path $PSScriptRoot '21-rebuild-pdf.ps1') -Book $Book -Engine $Engine
    return
}

# ---- 输入：优先合并后的 middle_json ----
$mid = Join-Path $dir 'merged\middle_json.json'
$imgSrc = Join-Path $dir 'merged\images'
if (-not (Test-Path $mid)) {
    $mid = Join-Path $dir 'middle_json.json'
    $imgSrc = Join-Path $dir 'images'
}
if (-not (Test-Path $mid)) {
    throw "找不到 middle_json.json（$dir 或 $dir\merged）。先跑 12-parse-chunked.ps1 + 13-merge-chunks.py，或 10-parse-one.ps1。"
}

# ---- 页面尺寸 ----
$pw = $null; $ph = $null
if ($plan -and $plan.page_pt) { $pw = $plan.page_pt[0]; $ph = $plan.page_pt[1] }
if (-not $pw) {
    $profPath = Join-Path $dir 'book-profile.json'
    if (Test-Path $profPath) {
        $prof = Get-Content $profPath -Raw | ConvertFrom-Json
        $pw = $prof.page_pt[0]; $ph = $prof.page_pt[1]
    }
}
if (-not $pw) { throw "缺少页面尺寸：先跑 30-profile-book.py 生成 book-profile.json" }

# ---- typst ----
function Resolve-Tool([string]$name, [string[]]$candidates) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($c in $candidates) { if (Test-Path -LiteralPath $c) { return $c } }
    return $null
}
$typst = Resolve-Tool 'typst' @(
    (Join-Path $Root 'tools\typst\typst-x86_64-pc-windows-msvc\typst.exe'),
    "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Typst.Typst_Microsoft.Winget.Source_8wekyb3d8bbwe\typst-x86_64-pc-windows-msvc\typst.exe"
)
if (-not $typst) { throw "缺少 typst" }

$build = Join-Path $dir '_build'
New-Item -ItemType Directory -Force -Path (Join-Path $build 'images') | Out-Null

# ---- 1. 插图统一转 png（build_preserve 按 .png 引用）----
Write-Host "=== 插图归一化为 png ===" -ForegroundColor Cyan
& $PY -c @"
import sys
from pathlib import Path
from PIL import Image
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
dst.mkdir(parents=True, exist_ok=True)
n, skip, bad = 0, 0, 0
if src.is_dir():
    for f in src.iterdir():
        if not f.is_file():
            continue
        out = dst / (f.stem + '.png')
        if out.exists():
            skip += 1
            continue
        try:
            im = Image.open(f)
            if im.mode in ('RGBA', 'LA', 'P'):
                im = im.convert('RGBA')
            else:
                im = im.convert('RGB')
            im.save(out, 'PNG', optimize=True)
            n += 1
        except Exception as e:
            bad += 1
            print('  跳过', f.name, e, file=sys.stderr)
print(f'  转换 {n} 张，已有 {skip} 张，失败 {bad} 张')
"@ $imgSrc (Join-Path $build 'images')

# ---- 2. 生成保真排版 ----
Write-Host "=== 生成保真排版（$pw x $ph pt）===" -ForegroundColor Cyan
$layoutTyp = Join-Path $build 'layout.typ'
& $PY (Join-Path $PSScriptRoot 'build_preserve.py') $mid `
    --page-pt "$pw,$ph" -o $layoutTyp --images-dir images
if ($LASTEXITCODE -ne 0) { throw "build_preserve.py 失败" }

# ---- 3. 编译 ----
Write-Host "=== typst 编译 ===" -ForegroundColor Cyan
$outPdf = Join-Path $dir "$Book.pdf"
Push-Location $build
try {
    & $typst compile 'layout.typ' $outPdf
    if ($LASTEXITCODE -ne 0) { throw "typst 编译失败" }
} finally { Pop-Location }

$n = & $PY -c "import pypdf,sys;print(len(pypdf.PdfReader(sys.argv[1]).pages))" $outPdf
$mb = [math]::Round((Get-Item $outPdf).Length / 1MB, 1)
Write-Host ""
Write-Host ("完成：{0}（{1} 页 / {2} MB）" -f $outPdf, $n.Trim(), $mb) -ForegroundColor Green
Write-Host "原书页数对照：见 book-profile.json 的 pages 字段" -ForegroundColor DarkGray
