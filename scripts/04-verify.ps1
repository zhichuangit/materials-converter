# 04 全链路验证：CUDA / MinerU / 硬件识别 / 模型在位
#   .\scripts\04-verify.ps1

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
& (Join-Path $Root 'env.ps1')

$fail = 0

Write-Host "`n[1] Python 版本" -ForegroundColor Cyan
$v = python -c "import sys;print('%d.%d'%sys.version_info[:2])"
if ($v -eq '3.11') { Write-Host "  OK $v" -ForegroundColor Green }
else { Write-Host "  FAIL $v（必须是 3.11）" -ForegroundColor Red; $fail++ }

Write-Host "`n[2] PyTorch + CUDA" -ForegroundColor Cyan
python -c @"
import torch
print('  torch      :', torch.__version__)
print('  cuda avail :', torch.cuda.is_available())
if torch.cuda.is_available():
    print('  device     :', torch.cuda.get_device_name(0))
    print('  capability :', torch.cuda.get_device_capability(0))
    print('  vram GB    :', round(torch.cuda.get_device_properties(0).total_memory/1024**3,1))
"@
if ($LASTEXITCODE -ne 0) { Write-Host "  FAIL torch 导入异常" -ForegroundColor Red; $fail++ }

Write-Host "`n[3] MinerU 命令可用性" -ForegroundColor Cyan
foreach ($c in 'mineru','mineru-kit') {
    $p = Get-Command $c -ErrorAction SilentlyContinue
    if ($p) { Write-Host "  OK $c -> $($p.Source)" -ForegroundColor Green }
    else { Write-Host "  FAIL 缺少 $c 命令" -ForegroundColor Red; $fail++ }
}

Write-Host "`n[4] 硬件识别结果" -ForegroundColor Cyan
mineru-kit hardware info --json

Write-Host "`n[5] 模型在位情况" -ForegroundColor Cyan
mineru-kit models show

Write-Host "`n================ 结果 ================" -ForegroundColor Cyan
if ($fail -eq 0) {
    Write-Host "全部通过，可以开始解析：.\scripts\10-parse-one.ps1 -Pdf <文件>" -ForegroundColor Green
} else {
    Write-Host "有 $fail 项未通过，请按 docs\04-环境搭建手册.md 的故障速查处理" -ForegroundColor Red
}
