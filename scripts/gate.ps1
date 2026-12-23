<#
.SYNOPSIS
    经营闭环工作台 · 仓库级确定性只读门禁脚本（严禁副作用）。
.DESCRIPTION
    严格只读执行，绝不启停 18092 / 5174 端口服务，绝不写入 backend/data/workbench.db，
    绝不执行 SSH，绝不执行任何 git 写操作。
.PARAMETER Level
    门禁级别：quick（默认）| full | release
.PARAMETER BaseRef
    行数棘轮比较基线（默认自动取最新 v1.0-m* Tag，回退 HEAD~1）
.PARAMETER SkipBuild
    可选调试开关：跳过 frontend npm run build（将以 [WARN] 记录）
#>
[CmdletBinding()]
param(
    [ValidateSet("quick", "full", "release")]
    [string]$Level = "quick",

    [string]$BaseRef = "",

    [switch]$SkipBuild
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = "utf-8"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$GateDir = Join-Path $PSScriptRoot "gate"

$script:PassCount = 0
$script:WarnCount = 0
$script:FailCount = 0
$script:SummaryRows = New-Object System.Collections.Generic.List[string]

function Resolve-BaseRef {
    param([string]$Requested)
    if (-not [string]::IsNullOrWhiteSpace($Requested)) {
        return $Requested.Trim()
    }
    try {
        $tags = @(& git -C $RepoRoot tag --list "v1.0-m*" --sort=-creatordate 2>$null)
        if ($LASTEXITCODE -eq 0 -and $tags.Count -gt 0) {
            $first = ("$($tags[0])").Trim()
            if (-not [string]::IsNullOrWhiteSpace($first)) {
                return $first
            }
        }
    } catch {}
    & git -C $RepoRoot rev-parse --verify "HEAD~1" *> $null
    if ($LASTEXITCODE -eq 0) {
        return "HEAD~1"
    }
    return "HEAD"
}

function Record-StepResult {
    param(
        [ValidateSet("PASS", "WARN", "FAIL")]
        [string]$Status,
        [string]$Name,
        [string]$Detail
    )
    switch ($Status) {
        "PASS" { $script:PassCount++ }
        "WARN" { $script:WarnCount++ }
        "FAIL" { $script:FailCount++ }
    }
    $line = "[{0}] {1}: {2}" -f $Status, $Name, $Detail
    $script:SummaryRows.Add($line)
    Write-Host $line
}

function Invoke-GateStep {
    param(
        [string]$Name,
        [string]$WorkDir,
        [string]$Command,
        [string[]]$Arguments
    )
    Write-Host ("--- Running: {0} ---" -f $Name)
    $output = @()
    $code = 1
    $caughtErr = $null
    Push-Location $WorkDir
    try {
        $output = & $Command @Arguments 2>&1
        $code = if ($null -eq $LASTEXITCODE) { 0 } else { [int]$LASTEXITCODE }
    } catch {
        $caughtErr = $_.Exception.Message
        $code = 1
    } finally {
        Pop-Location
    }

    $lines = @()
    if ($null -ne $output) {
        foreach ($item in $output) {
            $txt = "$item"
            $lines += $txt
            Write-Host $txt
        }
    }
    if ($null -ne $caughtErr) {
        Write-Host $caughtErr
    }

    $hasWarn = @($lines | Where-Object { $_ -match '^\[WARN\]' }).Count -gt 0
    if ($code -ne 0) {
        $detail = if ($null -ne $caughtErr) { $caughtErr } else { "exit code {0}" -f $code }
        Record-StepResult -Status "FAIL" -Name $Name -Detail $detail
    } elseif ($hasWarn) {
        Record-StepResult -Status "WARN" -Name $Name -Detail "passed with warning(s)"
    } else {
        Record-StepResult -Status "PASS" -Name $Name -Detail "ok"
    }
}

$ResolvedBaseRef = Resolve-BaseRef -Requested $BaseRef
Write-Host ("============================================================")
Write-Host ("Workbench Read-Only Gate | Level={0} | BaseRef={1}" -f $Level, $ResolvedBaseRef)
Write-Host ("RepoRoot: {0}" -f $RepoRoot)
Write-Host ("============================================================")

# --- QUICK LEVEL ---
Invoke-GateStep -Name "pytest" -WorkDir (Join-Path $RepoRoot "backend") -Command "python" -Arguments @("-m", "pytest", "-q")

if ($SkipBuild) {
    Record-StepResult -Status "WARN" -Name "frontend-build" -Detail "skipped via -SkipBuild (run without -SkipBuild before commit)"
} else {
    $npmCmd = if (Get-Command npm.cmd -ErrorAction SilentlyContinue) { "npm.cmd" } else { "npm" }
    Invoke-GateStep -Name "frontend-build" -WorkDir (Join-Path $RepoRoot "frontend") -Command $npmCmd -Arguments @("run", "build")
    Invoke-GateStep -Name "login-entry" -WorkDir $RepoRoot -Command "python" -Arguments @(
        (Join-Path $PSScriptRoot "tools/check_login_entry.py")
    )
}

Invoke-GateStep -Name "check-lines" -WorkDir $RepoRoot -Command "python" -Arguments @(
    (Join-Path $GateDir "check_lines.py"),
    "--base-ref", $ResolvedBaseRef
)

Invoke-GateStep -Name "check-hygiene" -WorkDir $RepoRoot -Command "python" -Arguments @(
    (Join-Path $GateDir "check_hygiene.py")
)

# 架构红线（SQLite 3.26 兼容 / 上游只读 / 实盘解析单点 / 安全开关默认值），纯 AST 只读，秒级
Invoke-GateStep -Name "check-architecture" -WorkDir $RepoRoot -Command "python" -Arguments @(
    (Join-Path $GateDir "check_architecture.py")
)

# --- FULL LEVEL ---
if ($Level -in @("full", "release")) {
    Invoke-GateStep -Name "check-pii" -WorkDir $RepoRoot -Command "python" -Arguments @(
        (Join-Path $GateDir "check_pii.py")
    )

    Invoke-GateStep -Name "check-forbidden" -WorkDir $RepoRoot -Command "python" -Arguments @(
        (Join-Path $GateDir "check_forbidden.py")
    )

    Invoke-GateStep -Name "smoke-roles" -WorkDir $RepoRoot -Command "python" -Arguments @(
        (Join-Path $GateDir "smoke_roles.py")
    )

    Invoke-GateStep -Name "openapi-check" -WorkDir $RepoRoot -Command "python" -Arguments @(
        (Join-Path $GateDir "export_openapi.py"),
        "--check"
    )
}

# --- RELEASE LEVEL (read-only Playwright prerequisite check, never touches ports) ---
if ($Level -eq "release") {
    Write-Host "--- Running: release-visual-prereq (read-only) ---"
    $pwCmd = Get-Command "npx" -ErrorAction SilentlyContinue
    $pyPw = & python -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('playwright') else 1)" 2>$null
    $pyPwOk = ($LASTEXITCODE -eq 0)
    if ($pyPwOk -or $null -ne $pwCmd) {
        Write-Host "Release visual inspection checklist (baseline §6.11 - integrator runs after manual local start):"
        Write-Host "  1) Inspect all routes at 1280x800 and 1440x900 viewports (zero clipped tables / wrapped numbers / console errors)"
        Write-Host "  2) Verify manager / supervisor / operator three-role UI isolation & guide.html updated"
        Record-StepResult -Status "PASS" -Name "release-visual-prereq" -Detail ("playwright_py={0}, npx={1} (ports untouched)" -f $pyPwOk, ($null -ne $pwCmd))
    } else {
        Record-StepResult -Status "WARN" -Name "release-visual-prereq" -Detail "neither python playwright nor npx detected locally; verify visual inspection manually"
    }
}

Write-Host ("============================================================")
Write-Host ("Gate Summary: PASS={0} | WARN={1} | FAIL={2}" -f $script:PassCount, $script:WarnCount, $script:FailCount)
foreach ($row in $script:SummaryRows) {
    Write-Host ("  " + $row)
}
Write-Host ("============================================================")

if ($script:FailCount -gt 0) {
    exit 1
}
exit 0
