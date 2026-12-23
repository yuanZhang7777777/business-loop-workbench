"""保留原有脚本及 refresh(target) 入口，刷新逻辑由后端服务统一维护。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.services.clearance_ledger_sync import main, refresh


if __name__ == "__main__":
    raise SystemExit(main())
