$ErrorActionPreference = "SilentlyContinue"

foreach ($port in @(18092, 5174)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen
    if ($conns) {
        $pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($p in $pids) {
            Stop-Process -Id $p -Force
            Write-Host "已停止端口 $port 进程 PID=$p" -ForegroundColor Yellow
        }
    } else {
        Write-Host "端口 $port 未监听" -ForegroundColor Gray
    }
}
Write-Host "经营闭环工作台本地服务已全部停止。" -ForegroundColor Green
