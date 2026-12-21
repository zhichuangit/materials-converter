# 环境激活脚本：每次新开终端先执行
#   & E:\ProjectsMonth202612\env.ps1
# 作用：把缓存/临时/模型目录全部指向 E 盘（C 盘只剩 30 GB，必须这么做），
#       并激活 Python 3.11 虚拟环境。

$Root = $PSScriptRoot
if (-not $Root) { $Root = 'E:\ProjectsMonth202612' }
if (-not (Test-Path (Join-Path $Root 'scripts'))) { $Root = Split-Path -Parent $Root }

$env:PDF2BOOK_ROOT     = $Root
$env:UV_CACHE_DIR      = Join-Path $Root '.cache\uv'
$env:PIP_CACHE_DIR     = Join-Path $Root '.cache\pip'
$env:HF_HOME           = Join-Path $Root 'models\hf'
$env:HF_HUB_CACHE      = Join-Path $Root 'models\hf\hub'
$env:MODELSCOPE_CACHE  = Join-Path $Root 'models\modelscope'
$env:MINERU_MODEL_SOURCE = 'modelscope'
$env:TEMP              = Join-Path $Root '.tmp'
$env:TMP               = Join-Path $Root '.tmp'

foreach ($p in @($env:UV_CACHE_DIR, $env:PIP_CACHE_DIR, $env:HF_HOME,
                 $env:MODELSCOPE_CACHE, $env:TEMP)) {
    if (-not (Test-Path $p)) { New-Item -ItemType Directory -Force -Path $p | Out-Null }
}

$activate = Join-Path $Root '.venv\Scripts\Activate.ps1'
if (Test-Path $activate) {
    & $activate
    # 本机存在运行时 python shim，会抢占 PATH，这里强制把 venv 放到最前
    $env:Path = "$(Join-Path $Root '.venv\Scripts');" + ($env:Path -replace [regex]::Escape((Join-Path $Root '.venv\Scripts') + ';'), '')
    $global:PY = Join-Path $Root '.venv\Scripts\python.exe'
    $global:VENVBIN = Join-Path $Root '.venv\Scripts'
    $ver = & $global:PY -c "import sys;print('%d.%d.%d'%sys.version_info[:3])"
    if ($ver -like '3.11.*') {
        Write-Host "[env] 已激活虚拟环境：Python $ver" -ForegroundColor Green
    } else {
        Write-Host "[env] 警告：虚拟环境 Python 版本为 $ver，应为 3.11" -ForegroundColor Red
    }
} else {
    Write-Host "[env] 未找到 .venv，先运行 scripts\01-setup-venv.ps1" -ForegroundColor Yellow
}

Write-Host "[env] 根目录     : $Root"
Write-Host "[env] 模型目录   : $env:MODELSCOPE_CACHE"
Write-Host "[env] 临时目录   : $env:TEMP"
