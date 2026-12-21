# 21 重建 PDF：Markdown → LaTeX/Typst → PDF
#   .\scripts\21-rebuild-pdf.ps1 -Book "高等数学" -Engine typst
#   .\scripts\21-rebuild-pdf.ps1 -Book "高等数学" -Engine latex
# 前置：pandoc +（xelatex 或 typst）。公式密集的书优先 latex，迭代调版式优先 typst。
# 注意：MinerU 输出的插图默认是 webp，xelatex 不支持，脚本会自动转 png。

param(
    [Parameter(Mandatory = $true)][string]$Book,
    [ValidateSet('latex','typst')][string]$Engine = 'typst',
    [string]$Title
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

$dir = Join-Path $Root "output\$Book"
$md  = Join-Path $dir "$Book.md"
if (-not (Test-Path $md)) { throw "找不到 $md" }
if (-not $Title) { $Title = $Book }

# 解析外部工具（winget 装的工具未必在本进程 PATH 里，按候选路径兜底）
function Resolve-Tool([string]$name, [string[]]$candidates) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($c in $candidates) { if (Test-Path -LiteralPath $c) { return $c } }
    return $null
}

$pandoc = Resolve-Tool 'pandoc' @(
    "$env:LOCALAPPDATA\Pandoc\pandoc.exe",
    "C:\Program Files\Pandoc\pandoc.exe"
)
if (-not $pandoc) { throw "缺少 pandoc：winget install JohnMacFarlane.Pandoc" }

$typst = Resolve-Tool 'typst' @(
    (Join-Path $Root 'tools\typst\typst-x86_64-pc-windows-msvc\typst.exe'),
    "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Typst.Typst_Microsoft.Winget.Source_8wekyb3d8bbwe\typst-x86_64-pc-windows-msvc\typst.exe"
)
$xelatex = Resolve-Tool 'xelatex' @("C:\Program Files\MiKTeX\miktex\bin\x64\xelatex.exe")

if ($Engine -eq 'latex' -and -not $xelatex) {
    throw "缺少 xelatex：winget install MiKTeX.MiKTeX（或用 -Engine typst）"
}
if ($Engine -eq 'typst' -and -not $typst) {
    throw "缺少 typst：脚本期望 E:\ProjectsMonth202612\tools\typst\typst-x86_64-pc-windows-msvc\typst.exe"
}

# ---- 1. 图片格式归一化：webp -> png ----
$imgDir = Join-Path $dir 'images'
if (Test-Path $imgDir) {
    Write-Host "=== 转换插图 webp -> png ===" -ForegroundColor Cyan
    & $PY -c @"
import sys
from pathlib import Path
from PIL import Image
d = Path(r'$imgDir')
n = 0
for p in d.glob('*.webp'):
    out = p.with_suffix('.png')
    if not out.exists():
        Image.open(p).convert('RGBA').save(out, 'PNG', optimize=True)
        n += 1
print(f'转换 {n} 张，目录现有 {len(list(d.iterdir()))} 个文件')
"@
    # Markdown 里的引用同步改后缀
    $raw = Get-Content -LiteralPath $md -Raw -Encoding UTF8
    $fixed = $raw -replace '\.webp\)', '.png)'
    if ($fixed -ne $raw) {
        Set-Content -LiteralPath $md -Value $fixed -Encoding UTF8 -NoNewline
        Write-Host "已把 Markdown 中的 .webp 引用改为 .png" -ForegroundColor DarkGray
    }
}

# ---- 2a. 如果解析产物里有 middle_json，用它重建结构化的 Markdown ----
# MinerU 自带的 markdown.md 会把页眉/页码混进正文，并把章、节、示例全压成同一级；
# middle_json 里 doc_title / paragraph_title / image+caption / table 是分开的，重建质量高得多。
$mj = Join-Path $dir 'middle_json.json'
if (Test-Path $mj) {
    Write-Host "=== 从 middle_json 重建 Markdown（结构感知）===" -ForegroundColor Cyan
    $backup = Join-Path $dir '原始markdown-未结构化.md'
    if (-not (Test-Path $backup)) { Copy-Item -LiteralPath $md -Destination $backup -Force }
    & $PY (Join-Path $PSScriptRoot 'md_from_json.py') $mj -o $md
}

# ---- 2b. 清洗 ----
# docvortex div 包装、行内标签、HTML 表格兜底、独立页码清理
Write-Host "=== 清洗 Markdown ===" -ForegroundColor Cyan
& $PY (Join-Path $PSScriptRoot 'clean_md.py') $md

# ---- 2c. 标题层级归一化（仅对未经 md_from_json 重建的旧文件兜底）----
$raw = Get-Content -LiteralPath $md -Raw -Encoding UTF8
if (-not (Test-Path $mj)) {
    & $PY (Join-Path $PSScriptRoot 'normalize_md.py') $md
    $raw = Get-Content -LiteralPath $md -Raw -Encoding UTF8
}

$build = Join-Path $dir '_build'
if (-not (Test-Path $build)) { New-Item -ItemType Directory -Force -Path $build | Out-Null }

# 编译在 _build 内进行，把插图一起放进去，保证相对路径 images/xxx.png 可解析
if (Test-Path $imgDir) {
    $buildImg = Join-Path $build 'images'
    if (-not (Test-Path $buildImg)) { New-Item -ItemType Directory -Force -Path $buildImg | Out-Null }
    Copy-Item -Path (Join-Path $imgDir '*') -Destination $buildImg -Force
}

if ($Engine -eq 'latex') {
    Write-Host "=== Markdown -> LaTeX ===" -ForegroundColor Cyan
    & $pandoc $md -o (Join-Path $build 'content.tex') `
        --resource-path=$dir -f markdown+tex_math_dollars+pipe_tables-citations --wrap=none

    $tpl = Get-Content -LiteralPath (Join-Path $Root 'config\book-template.tex') -Raw -Encoding UTF8
    # 书名里的 _ & # % 等在 LaTeX 文本模式会报错，先转义
    $titleTex = $Title -replace '([_&#%$])', '\$1'
    $tpl = $tpl.Replace('（书名）', $titleTex)
    Set-Content -LiteralPath (Join-Path $build 'book.tex') -Value $tpl -Encoding UTF8

    Write-Host "=== 编译（两遍，生成目录）===" -ForegroundColor Cyan
    Push-Location $build
    try {
        & $xelatex -interaction=nonstopmode -halt-on-error book.tex | Out-Null
        & $xelatex -interaction=nonstopmode -halt-on-error book.tex | Out-Null
    } finally { Pop-Location }

    $pdf = Join-Path $build 'book.pdf'
    if (-not (Test-Path $pdf)) { throw "编译失败，查看 $build\book.log" }
    $final = Join-Path $dir "$Book.pdf"
    Copy-Item -LiteralPath $pdf -Destination $final -Force
} else {
    Write-Host "=== Markdown -> Typst ===" -ForegroundColor Cyan
    & $pandoc $md -o (Join-Path $build 'content.typ') `
        --resource-path=$dir -f markdown+tex_math_dollars+pipe_tables-citations --wrap=none

    $tpl = Get-Content -LiteralPath (Join-Path $Root 'config\book-template.typ') -Raw -Encoding UTF8
    # 书名里的 _ * # $ @ [ ] 在 Typst 标记语法里有含义（_ 是斜体标记，会报 unclosed delimiter）
    $titleTyp = $Title -replace '([\\_*#$@\[\]<>])', '\$1'
    $tpl = $tpl.Replace('（书名）', $titleTyp)
    Set-Content -LiteralPath (Join-Path $build 'book.typ') -Value $tpl -Encoding UTF8

    Write-Host "=== 编译 ===" -ForegroundColor Cyan
    $final = Join-Path $dir "$Book.pdf"
    Push-Location $build
    try { & $typst compile book.typ $final } finally { Pop-Location }
}

if (Test-Path $final) {
    $mb = [math]::Round((Get-Item $final).Length / 1MB, 2)
    Write-Host "`n成品：$final（$mb MB）" -ForegroundColor Green
    Write-Host "请按 docs\07 的清单逐项验收。" -ForegroundColor Green
} else {
    Write-Host "未生成 PDF，请检查 $build 下的日志。" -ForegroundColor Red
}

