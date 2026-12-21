# 01 创建 Python 3.11 虚拟环境（落在 E 盘），并重定向所有缓存
#   .\scripts\01-setup-venv.ps1

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root '.venv'

Write-Host "=== 检查 Python 3.11 ===" -ForegroundColor Cyan
$v = & py -3.11 -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>&1
if ($v -ne '3.11') {
    Write-Host "未找到 Python 3.11（当前返回: $v）。请先安装 Python 3.11 x64。" -ForegroundColor Red
    Write-Host "注意：不能用 3.13，Windows 上 ray 不支持 3.13。" -ForegroundColor Yellow
    exit 1
}

if (Test-Path $Venv) {
    Write-Host "已存在 .venv，跳过创建（如需重建请先删除该目录）" -ForegroundColor Yellow
} else {
    Write-Host "=== 创建虚拟环境到 $Venv ===" -ForegroundColor Cyan
    & py -3.11 -m venv $Venv
}

Write-Host "=== 设置缓存重定向（仅本会话）===" -ForegroundColor Cyan
& (Join-Path $Root 'env.ps1')

Write-Host "=== 升级打包工具 ===" -ForegroundColor Cyan
# 注意：本机 `python` 命令会被运行时 shim 抢占，必须用 $PY 绝对路径
& $PY -m pip install --upgrade pip setuptools wheel --quiet
& $PY -m pip install --upgrade uv --quiet

Write-Host "`n环境就绪：" -ForegroundColor Green
& $PY -V
Write-Host "下一步：.\scripts\02-install-cuda-torch.ps1" -ForegroundColor Green
