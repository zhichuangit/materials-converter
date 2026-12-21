# 02 安装 MinerU[full] + cu128 版 PyTorch（sm_120 / RTX 50 系必需）
#   .\scripts\02-install-cuda-torch.ps1
# 说明：Windows 默认 PyPI 源给的是 CPU 版 torch，必须显式装 cu128 轮子，
#       否则 nvidia-smi 正常但 torch.cuda.is_available() 为 False 或报
#       "no kernel image is available"。

param(
    [switch]$UseMirror = $true   # 国内网络：pip 走阿里云镜像（cu128 轮子仍走官方源）
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

$uvArgs = @('pip', 'install', '--python', $PY)

Write-Host "=== 1/3 安装 mineru[full]（含 Torch + Windows 的 LMDeploy）===" -ForegroundColor Cyan
Write-Host "目标解释器：$PY" -ForegroundColor DarkGray
if ($UseMirror) {
    & uv @uvArgs -U "mineru[full]>=4.0,<5" -i https://mirrors.aliyun.com/pypi/simple
} else {
    & uv @uvArgs -U "mineru[full]>=4.0,<5"
}

Write-Host "`n=== 2/3 强制替换为 CUDA 12.8 版 PyTorch ===" -ForegroundColor Cyan
Write-Host "（RTX 5060 Ti = Blackwell sm_120，需要 PyTorch >= 2.7 + cu128 内核）" -ForegroundColor Yellow
& uv @uvArgs --force-reinstall "torch>=2.7.0,<3" torchvision `
    --index-url https://download.pytorch.org/whl/cu128

Write-Host "`n=== 3/3 验证 ===" -ForegroundColor Cyan
& $PY -c "import torch; print('torch', torch.__version__); print('cuda_available', torch.cuda.is_available()); print('device', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'NO CUDA')"

Write-Host "`n若 cuda_available 为 True 且 device 显示 RTX 5060 Ti，安装成功。" -ForegroundColor Green
Write-Host "下一步：.\scripts\03-fetch-models.ps1" -ForegroundColor Green
