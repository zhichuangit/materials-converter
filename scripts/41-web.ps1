# 启动 BookForge Web 工作台（FastAPI 后端 + 已构建的 React 前端）
# 用法：scripts\41-web.ps1 [-Port 8765] [-Reload]
param(
    [int]$Port = 8765,
    [switch]$Reload
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    Write-Error "未找到虚拟环境：$py`n请先运行 scripts\01-setup-venv.ps1"
    exit 1
}
if (-not (Test-Path (Join-Path $root 'web\dist\index.html'))) {
    Write-Host '[提示] 未发现 web\dist，前端尚未构建。开发期请在 web 目录执行 npm run dev（5173 端口，自动代理 /api）。'
}
Push-Location $root
try {
    Write-Host "BookForge 启动中： http://127.0.0.1:$Port"
    if ($Reload) { & $py -m bookforge serve --port $Port --reload } else { & $py -m bookforge serve --port $Port }
} finally {
    Pop-Location
}