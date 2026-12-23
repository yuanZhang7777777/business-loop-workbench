#!/usr/bin/env bash
# 从仓库的 scripts/ops 运行。ENV_FILE 为可信、可由 bash 加载的应用配置。
set -euo pipefail
umask 077
root=${WB:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)}
env_file="${ENV_FILE:-$root/app.env}"
[[ -f "$env_file" && -r "$env_file" ]] || { echo "daily_sync: ENV_FILE unavailable" >&2; exit 1; }
dws_override=${DWS_BIN:-}
extract_override=${EXTRACT_PY:-}
set -a
source "$env_file"
set +a
if [[ -n "$dws_override" ]]; then export DWS_BIN="$dws_override"; fi
if [[ -n "$extract_override" ]]; then export EXTRACT_PY="$extract_override"; fi
mkdir -p "$root/data/locks"
exec 9>"$root/data/locks/workbench_sync.lock"
flock -n 9 || {
    rc=$?
    if (( rc != 1 )); then exit "$rc"; fi
    echo "daily_sync already running, skipped" >&2
    exit 0
}
python_bin="$root/venv/bin/python"
extract_py=${EXTRACT_PY:-$python_bin}
# 按 Hermes 实测耗时分配三段预算：抽数 ~9m(限900s) + 对账 ~5s(限120s) + 入库 ~80s(限360s) = 23m < 外层 25m。
extract_timeout="${EXTRACT_TIMEOUT:-${STAGE_TIMEOUT:-900}}"
reconcile_timeout="${RECONCILE_TIMEOUT:-${STAGE_TIMEOUT:-120}}"
import_timeout="${IMPORT_TIMEOUT:-${STAGE_TIMEOUT:-360}}"
run_timed() {
    local limit="$1"; shift
    if command -v timeout >/dev/null; then timeout -k 30s "$limit" "$@"; else "$@"; fi
}
cd "$root/backend"

stage=extract
staged=
finish() {
    local rc=$?
    trap - EXIT
    set +e
    if (( rc != 0 )); then
        echo "daily_sync failed stage=$stage exit=$rc" >&2
        "$python_bin" -B -m app.services.dingtalk_ops alert-sync-failure \
            --stage "$stage" --detail "daily_sync exit=$rc" || echo "sync alert failed" >&2
    fi
    # 导入中断时可能已提交，和发布失败一样保留同批次的包供核对恢复。
    if [[ "$stage" == publish ]] || { [[ "$stage" == import ]] && (( rc == 124 || rc >= 128 )); }; then
        echo "daily_sync staged bundle retained" >&2
    elif [[ -n "$staged" ]]; then
        rm -f -- "$staged"
        rmdir -- "$scratch"
    fi
    exit "$rc"
}
trap finish EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

# 沿用 config.py 的解析规则。通过两层对账和导入后再发布快照包。
bundle=$("$python_bin" -B -c 'from app.config import settings; print(settings.hermes_sync_bundle_path)')
parent=$(dirname "$bundle")
mkdir -p "$parent"
scratch=$(mktemp -d "$parent/.daily-sync.XXXXXXXX")
staged="$scratch/$(basename "$bundle")"
echo "[$(date -Is)] daily_sync start"
PYTHONPATH="$root/backend${HERMES_PROJECTS_ROOT:+:$HERMES_PROJECTS_ROOT}" \
    run_timed "$extract_timeout" "$extract_py" -B -m app.services.hermes_extractor --with-pg --out "$staged" \
    ${HERMES_PROJECTS_ROOT:+--hermes-root "$HERMES_PROJECTS_ROOT"}
stage=reconcile
run_timed "$reconcile_timeout" "$python_bin" -B -m app.services.hermes_reconcile --bundle "$staged"
stage=import
run_timed "$import_timeout" "$python_bin" -B -m app.services.hermes_sync --bundle "$staged"
stage=publish
mv -f -- "$staged" "$bundle"
staged=""
trap - EXIT TERM INT
rmdir -- "$scratch" || echo "daily_sync scratch cleanup failed" >&2

# 辅助台账失败保留旧快照，不影响已成功的主同步。
"$python_bin" -B -m app.services.clearance_ledger_sync || echo "clearance ledger refresh failed" >&2
echo "[$(date -Is)] daily_sync done"
