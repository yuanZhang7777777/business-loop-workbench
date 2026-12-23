#!/usr/bin/env bash
set -euo pipefail
umask 077
root=${WB:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)}
env_file="${ENV_FILE:-$root/app.env}"
[[ -f "$env_file" && -r "$env_file" ]] || { echo "dingtalk_dispatch: ENV_FILE unavailable" >&2; exit 1; }
set -a
source "$env_file"
set +a

# 09:15 的两条 cron 必须串行，以免汇总撞上外发器的非阻塞锁后直接跳过。
mkdir -p "$root/data/locks"
exec 9>"$root/data/locks/dingtalk_dispatch_wrapper.lock"
flock -w 300 9 || { echo "dingtalk dispatch lock timeout" >&2; exit 1; }
cd "$root/backend"
exec "$root/venv/bin/python" -B -m app.services.dingtalk_dispatcher "$@"
