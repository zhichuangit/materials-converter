# 00 硬件与前置环境体检
#   .\scripts\00-check-hardware.ps1

$ErrorActionPreference = 'Continue'
Write-Host "`n=== 1. CPU / 内存 ===" -ForegroundColor Cyan
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
"CPU     : $($cpu.Name)"
"核心/线程: $($cpu.NumberOfCores) / $($cpu.NumberOfLogicalProcessors)"
$ram = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
"内存    : $ram GB"

Write-Host "`n=== 2. 显卡 ===" -ForegroundColor Cyan
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    $smi = nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
    "NVIDIA  : $smi"
    $m = [regex]::Match((nvidia-smi 2>&1 | Out-String), 'CUDA(?:\s+UMD)?\s+Version:\s*([\d.]+)')
    if ($m.Success) {
        $cudaVer = $m.Groups[1].Value
        "驱动支持 CUDA 上限: $cudaVer"
        $major = [double](($cudaVer -replace '^(\d+\.\d+).*', '$1'))
        if ($major -lt 12.8) {
            Write-Host "  [!] 驱动偏旧，sm_120 需要 CUDA 12.8+，建议升级驱动" -ForegroundColor Red
        }
    } else {
        Write-Host "  [!] 未能从 nvidia-smi 解析到 CUDA 版本（新版驱动可能显示为 N/A），请用 nvidia-smi 原文确认" -ForegroundColor Yellow
    }
} else {
    Write-Host "  [!] 未找到 nvidia-smi，显卡驱动可能未装" -ForegroundColor Red
}

Write-Host "`n=== 3. Python 版本 ===" -ForegroundColor Cyan
py -0p 2>&1 | ForEach-Object { "  $_" }
$ok311 = $false
try { $v = (py -3.11 -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>&1); if ($v -eq '3.11') { $ok311 = $true } } catch {}
if ($ok311) { Write-Host "  [OK] Python 3.11 可用（本方案要求）" -ForegroundColor Green }
else { Write-Host "  [X] 缺少 Python 3.11，MinerU 在 Windows 上不能用 3.13" -ForegroundColor Red }

Write-Host "`n=== 4. CUDA Toolkit ===" -ForegroundColor Cyan
if (Get-Command nvcc -ErrorAction SilentlyContinue) {
    "nvcc    : $((nvcc --version | Select-String 'release') -join '')"
} else {
    Write-Host "  [!] 未装 CUDA Toolkit（不装也能跑 ONNX/llama.cpp，但档位与速度受限）" -ForegroundColor Yellow
}

Write-Host "`n=== 5. 磁盘空间 ===" -ForegroundColor Cyan
Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -ne $null } |
    Select-Object Name,
        @{n='已用GB';e={[math]::Round($_.Used/1GB,1)}},
        @{n='剩余GB';e={[math]::Round($_.Free/1GB,1)}} |
    Format-Table -AutoSize | Out-String | Write-Host

$c = Get-PSDrive C
if ($c.Free / 1GB -lt 40) {
    Write-Host "  [!] C 盘剩余不足 40 GB，务必先执行 env.ps1 重定向缓存" -ForegroundColor Yellow
}

Write-Host "`n=== 6. 工具链 ===" -ForegroundColor Cyan
foreach ($c in 'uv','git','winget','tesseract','ocrmypdf') {
    $p = Get-Command $c -ErrorAction SilentlyContinue
    if ($p) { "  $c -> $($p.Source)" } else { "  $c -> 未安装" }
}

Write-Host "`n体检完成。若 3.11 与 12.8+ CUDA 满足，可进入 scripts\01-setup-venv.ps1`n" -ForegroundColor Green
