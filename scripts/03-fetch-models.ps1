# 03 预下载模型权重到 E 盘并校验
#   .\scripts\03-fetch-models.ps1 -Tier standard

param(
    [ValidateSet('basic','standard','advanced')]
    [string]$Tier = 'standard'
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

Write-Host "=== 当前后端与引擎 ===" -ForegroundColor Cyan
mineru-kit models show

Write-Host "`n=== 下载/校验 $Tier 档所需模型 ===" -ForegroundColor Cyan
Write-Host "模型源：$env:MINERU_MODEL_SOURCE（国内建议 modelscope）" -ForegroundColor Yellow
Write-Host "落盘位置：$env:MODELSCOPE_CACHE / $env:HF_HOME" -ForegroundColor Yellow

mineru-kit models verify --tier $Tier

Write-Host "`n=== 磁盘占用 ===" -ForegroundColor Cyan
foreach ($p in @((Join-Path $Root 'models'), (Join-Path $Root '.cache'))) {
    if (Test-Path $p) {
        $gb = [math]::Round(((Get-ChildItem $p -Recurse -File -ErrorAction SilentlyContinue |
               Measure-Object Length -Sum).Sum) / 1GB, 2)
        "$p : $gb GB"
    }
}

Write-Host "`n若下载失败：先在设置里把 model.source 改为 modelscope，" -ForegroundColor Yellow
Write-Host "或从其他机器离线拷贝 models 目录后把 model.source 设为 local。" -ForegroundColor Yellow
Write-Host "下一步：.\scripts\04-verify.ps1" -ForegroundColor Green
