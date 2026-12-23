"""只读刷新钉钉清仓台账，校验失败时保留上一份快照。"""
import argparse
import csv
import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import load_settings
from .clearance_ledger import DOCUMENT_URL, SHEET_ID, _read, build_snapshot


def _dws_bin() -> str:
    binary = load_settings().dws_bin or shutil.which("dws")
    if binary:
        return binary
    fallback = Path.home() / ".local" / "node" / "bin" / "dws"
    if fallback.is_file():
        return str(fallback)
    raise FileNotFoundError("未找到 dws，请配置 DWS_BIN")


def _sheet(directory: Path, command: str, *args):
    binary = _dws_bin()
    # cron 的 PATH 不一定包含执行 dws 脚本所需的同目录 node。
    env = os.environ.copy()
    if Path(binary).is_absolute():
        env["PATH"] = str(Path(binary).parent) + os.pathsep + env.get("PATH", "")
    raw = subprocess.check_output([
        binary, "sheet", command, "--node", DOCUMENT_URL.rsplit("/", 1)[1],
        "--sheet-id", SHEET_ID, *args, "--format", "json",
    ], cwd=directory, timeout=90, stderr=subprocess.PIPE, env=env)
    if command == "info":
        meta = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(meta, dict) or not meta.get("success"):
            raise ValueError("无法取得台账元数据")
        return meta


def _extent(sheet) -> int:
    meta = sheet("info")
    last = int(meta["nonEmptyRange"]["lastRow"])
    if not (meta.get("success") and meta["id"] == SHEET_ID and meta["name"] == "淘汰清仓台账"
            and meta["visibility"] == "visible" and 4 <= last <= 100_000
            and meta["nonEmptyRange"]["range"] == f"A1:K{last}"):
        raise ValueError("台账页签、可见性或范围异常")
    return last


def refresh(target: Path, *, max_attempts: int = 3, sleep_fn=time.sleep) -> dict:
    if max_attempts < 1:
        raise ValueError("尝试次数必须大于零")
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
        directory = Path(scratch)

        def sheet(command, *args):
            for attempt in range(1, max_attempts + 1):
                try:
                    return _sheet(directory, command, *args)
                except (subprocess.SubprocessError, OSError, ValueError):
                    if attempt == max_attempts:
                        raise
                    if command == "export-csv":
                        (directory / args[-1]).unlink(missing_ok=True)
                    sleep_fn(2 * attempt)

        captured = datetime.now(timezone.utc)
        last = _extent(sheet)
        rows = []
        for lo in range(1, last + 1, 500):
            hi = min(last, lo + 499)
            name = f"part-{lo}.csv"
            sheet("export-csv", "--range", f"A{lo}:K{hi}", "--output", "./" + name)
            with (directory / name).open(encoding="utf-8-sig", newline="") as f:
                rows.extend(csv.reader(f))
            if len(rows) != hi:
                raise ValueError("分段读取不完整，保留原快照")
        if _extent(sheet) != last:
            raise ValueError("读取期间台账范围发生变化，请重试")
        snap = build_snapshot(rows, captured)

    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        staged.write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        try:
            staged.chmod(0o600)
        except OSError:
            if os.name != "nt":
                raise
        stat = staged.stat()
        _, valid = _read(staged, stat.st_mtime_ns, stat.st_size)
        if not valid:
            raise ValueError("台账暂无有效记录，保留原快照")
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    return {"ok": True, "captured_at": snap["captured_at"], "records": last - 3, "total": len(valid)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读刷新钉钉清仓台账")
    parser.add_argument("--out", type=Path, default=load_settings().clearance_ledger_path)
    parser.add_argument("--retries", type=int, default=3, help="每次调用最多尝试次数（含首次）")
    args = parser.parse_args(argv)
    try:
        result = refresh(args.out, max_attempts=args.retries)
    except Exception as exc:
        # dws 的命令行、stderr 和文件系统异常可能带有敏感信息。
        result = {"ok": False, "error": type(exc).__name__}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
