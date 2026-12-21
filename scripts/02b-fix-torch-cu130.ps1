# 02b 修复：安装 CUDA 版 PyTorch（cu130 源，适配 Blackwell sm_120）
#   .\scripts\02b-fix-torch-cu130.ps1
# 背景：cu128 源最高只有 torch 2.11，而 mineru 4.4 依赖 torch>=2.7 且解析到 2.15，
#       uv 会用 PyPI 的 CPU 轮子覆盖，导致 torch.cuda.is_available() = False。
#       这里用 pip 严格锁定 cu130 源的 +cu130 轮子，并 --no-deps 防止被 PyPI 覆盖。

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

$Idx = 'https://download.pytorch.org/whl/cu130'
$TorchVer = '2.14.1'
$TVVer = '0.29.1'

Write-Host "=== 安装 torch==$TorchVer+cu130 / torchvision==$TVVer+cu130 ===" -ForegroundColor Cyan
& $PY -m pip install --force-reinstall --no-deps `
    "torch==$TorchVer+cu130" "torchvision==$TVVer+cu130" `
    --index-url $Idx

Write-Host "`n=== 验证 ===" -ForegroundColor Cyan
& $PY -c @"
import torch, torchvision
print('torch      :', torch.__version__)
print('torchvision:', torchvision.__version__)
print('cuda avail :', torch.cuda.is_available())
if torch.cuda.is_available():
    print('device     :', torch.cuda.get_device_name(0))
    print('capability :', torch.cuda.get_device_capability(0))
    p = torch.cuda.get_device_properties(0)
    print('vram GB    :', round(p.total_memory/1024**3, 1))
    a = torch.randn(512, 512, device='cuda')
    b = a @ a
    print('matmul ok  :', tuple(b.shape), float(b.abs().mean()))
"@
