$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $ProjectRoot "backend"
$FrontendDir = Join-Path $ProjectRoot "frontend"

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  经营闭环工作台 v1.0 · 本地双热更新启动" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

# 清理占用 18092 / 5174 的旧进程
foreach ($port in @(18092, 5174)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conns) {
        $pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($p in $pids) {
            Write-Host "停止旧进程 PID=$p (端口 $port)..." -ForegroundColor Yellow
            Stop-Process -Id $p -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 500
    }
}

$env:DINGTALK_DRY_RUN = "true"
$env:DEV_QUICK_LOGIN = "true"

$lanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -like '192.168.*' -or $_.IPAddress -like '10.*' } |
    Select-Object -First 1 -ExpandProperty IPAddress)

Write-Host "[1/2] 启动后端 FastAPI (uvicorn --reload, 0.0.0.0:18092，支持局域网单端口访问)..." -ForegroundColor Green
Start-Process -FilePath "python" `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "18092", "--reload", "--reload-dir", "app" `
    -WorkingDirectory $BackendDir

Write-Host "[2/2] 启动前端 Vite HMR (127.0.0.1:5174)..." -ForegroundColor Green
Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "dev" `
    -WorkingDirectory $FrontendDir

# 等待后端健康就绪
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:18092/api/health" -TimeoutSec 2
        if ($resp.status -eq "ok") {
            $ready = $true
            break
        }
    } catch {
        Start-Sleep -Milliseconds 500
    }
}

if ($ready) {
    Write-Host ""
    Write-Host "启动成功！" -ForegroundColor Green
    Write-Host "  本机热更新访问：http://127.0.0.1:5174" -ForegroundColor Cyan
    if ($lanIp) {
        Write-Host "  经理/同事工作台访问：http://$($lanIp):18092" -ForegroundColor Yellow
        Write-Host "  经理产品说明网页   ：http://$($lanIp):18092/guide" -ForegroundColor Yellow
    }
    Write-Host "  后端 API 文档 ：http://127.0.0.1:18092/docs" -ForegroundColor Cyan
    Write-Host "  本地演示密码  ：Hz123456（登录页也支持一键填入与切角色）" -ForegroundColor Green
    Write-Host "  钉钉沙盒保护  ：已开启 (DINGTALK_DRY_RUN=true)" -ForegroundColor Gray
    Start-Process "http://127.0.0.1:5174"
} else {
    Write-Host "后端启动超时，请检查弹出窗口报错日志。" -ForegroundColor Red
}
