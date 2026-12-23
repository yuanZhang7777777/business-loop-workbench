"""确定性门禁回归测试：scripts/gate/check_architecture.py 与 check_forbidden.py 新增规则。

每条机械规则至少 1 个「真实历史同类错误反例（必须拦截且给出替代写法）」+ 1 个「合法写法正例（必须放行）」。
100% 合成数据：零真实员工姓名、零真实业务数据、零写 backend/data、零端口、零 git 写操作。
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, (REPO_ROOT / rel_path).resolve())
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


arch = _load_module("wb_gate_architecture", "scripts/gate/check_architecture.py")
forbidden = _load_module("wb_gate_forbidden_ext", "scripts/gate/check_forbidden.py")

GOOD_CONFIG = textwrap.dedent(
    """
    import os

    def _as_bool(val, default):
        return default if not val else val.lower() in {"1", "true"}

    def load_settings():
        quick_login = _as_bool(os.getenv("DEV_QUICK_LOGIN"), False)
        return dict(dingtalk_dry_run=_as_bool(os.getenv("DINGTALK_DRY_RUN"), True), dev_quick_login=quick_login)
    """
)


def _make_repo(tmp_path: Path, files: dict[str, str], *, with_config: bool = True) -> Path:
    """在临时目录构造最小仓库骨架（backend/app/**），只写 tmp_path。"""
    all_files = {"backend/app/config.py": GOOD_CONFIG} if with_config else {}
    all_files.update(files)
    for rel, body in all_files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body), encoding="utf-8")
    return tmp_path


def _rules(result: dict) -> list[str]:
    return [f["rule"] for f in result["findings"]]


# ---------------------------------------------------------------- 当前 main 必须零违规（防止门禁误伤存量）

def test_real_repository_is_clean_under_new_rules():
    res = arch.run_architecture_check(REPO_ROOT)
    assert res["scanned_files"] >= 30
    assert res["ok"] is True, res["findings"]
    assert forbidden.scan_forbidden_styles(REPO_ROOT)["ok"] is True


# ---------------------------------------------------------------- 规则 1：sqlite326-compat

def test_sqlite326_blocks_real_3ddc074_regression_from_git_history():
    """直接取真实事故修复前版本（3ddc074^）回放，证明该检查能拦住同一个线上 bug。"""
    proc = subprocess.run(
        ["git", "show", "3ddc074^:backend/app/services/dingtalk_ops.py"],
        cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if proc.returncode != 0:
        pytest.skip("git history for 3ddc074 not available in this checkout")
    hits = [f for f in arch.check_file("backend/app/services/dingtalk_ops.py", proc.stdout)
            if f["rule"] == "sqlite326-compat"]
    assert hits, "3ddc074 修复前的 nulls_last() 必须被拦截"
    assert "is_(None)" in hits[0]["fix"]


def test_sqlite326_bad_orm_and_raw_sql_fail_with_fix(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, {
        "backend/app/services/synth_digest.py": """
            from sqlalchemy import func, select, text

            def bad_order(WorkItem):
                return select(WorkItem).order_by(WorkItem.deadline_at.asc().nulls_last(), WorkItem.id.asc())

            def bad_raw(conn):
                return conn.execute(text("SELECT id FROM work_items ORDER BY deadline_at NULLS LAST"))

            def bad_returning(tbl):
                return tbl.insert().values(x=1).returning(tbl.c.id)

            def bad_math(T):
                return select(func.floor(T.amount))

            def bad_filter(T):
                return select(func.count(T.id).filter(T.status == "pending"))
            """,
    })
    res = arch.run_architecture_check(repo)
    assert res["ok"] is False
    lines = sorted(f["line"] for f in res["findings"] if f["rule"] == "sqlite326-compat")
    assert lines == [5, 8, 11, 14, 17]
    assert arch.main(["--repo", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "backend/app/services/synth_digest.py:5 [sqlite326-compat]" in out
    assert "-> 改用:" in out and "is_(None).asc()" in out


def test_sqlite326_good_patterns_and_pg_exemptions_pass(tmp_path: Path):
    repo = _make_repo(tmp_path, {
        "backend/app/services/synth_digest.py": '''
            """文档字符串里提到 NULLS LAST 只是说明，不应误报。"""
            from sqlalchemy import case, func, select, text

            def good_order(WorkItem):
                # NULLS LAST 的 SQLite 3.26 兼容写法
                return select(WorkItem).order_by(WorkItem.deadline_at.is_(None).asc(), WorkItem.deadline_at.asc())

            def good_agg(T, db):
                q = db.query(T).filter(T.id > 0)
                return select(func.sum(case((T.status == "pending", 1), else_=0)), func.round(T.amount, 2)), q

            def pg_only(cur):
                cur.execute("SELECT a FROM meta.t ORDER BY b DESC NULLS LAST")  # gate-allow: pg-only
            ''',
        "backend/app/services/hermes_extract_sources.py": """
            def pg(cur):
                cur.execute("SELECT DISTINCT ON (a) a FROM meta.t ORDER BY a, b DESC NULLS LAST")
            """,
    })
    res = arch.run_architecture_check(repo)
    assert res["ok"] is True, res["findings"]


# ---------------------------------------------------------------- 规则 2：upstream-readonly

def test_upstream_readonly_blocks_direct_helper_and_param_flows(tmp_path: Path):
    repo = _make_repo(tmp_path, {
        "backend/app/services/synth_writer.py": """
            import shutil
            from pathlib import Path

            def direct(cfg):
                target = cfg.reprice_tracking_dir / "patched_summary.json"
                target.write_text("{}", encoding="utf-8")

            def _resolve_root(cfg):
                fb = Path(cfg.hermes_projects_root) / "output"
                return fb if fb.is_dir() else cfg.hermes_automation_root

            def via_helper(cfg):
                root = _resolve_root(cfg)
                shutil.rmtree(root / "stale_runs")

            def _dump(path, payload):
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(payload)

            def via_param(cfg):
                _dump(cfg.unshipped_delivery_root / "shift_run_manifest.json", "{}")
            """,
    })
    res = arch.run_architecture_check(repo)
    hits = [f for f in res["findings"] if f["rule"] == "upstream-readonly"]
    assert sorted(f["line"] for f in hits) == [7, 15, 18]
    assert any("settings.reprice_tracking_dir" in f["message"] for f in hits)
    assert all("real_snapshot_cache_dir" in f["fix"] for f in hits)


def test_upstream_readonly_allows_reads_and_cache_writes(tmp_path: Path):
    repo = _make_repo(tmp_path, {
        "backend/app/services/synth_reader.py": """
            import json
            import os
            from pathlib import Path

            def snapshot(cfg):
                root, cache_path = Path(cfg.hermes_automation_root), cfg.real_snapshot_cache_dir / "hub.json"
                latest = max(root.glob("*.json"), default=None)
                payload = json.loads(latest.read_text(encoding="utf-8")) if latest else {}
                with open(root / "summary.json", "r", encoding="utf-8") as fh:
                    payload["raw"] = fh.read()
                label = str(cfg.hermes_automation_root).replace("\\\\", "/")
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache_path.parent / f".{latest.name}.tmp"
                tmp.write_text(json.dumps(payload), encoding="utf-8")
                os.replace(tmp, cache_path)
                return label
            """,
    })
    res = arch.run_architecture_check(repo)
    assert res["ok"] is True, res["findings"]


# ---------------------------------------------------------------- 规则 3：ingest-single-point

def test_ingest_single_point_blocks_second_parser(tmp_path: Path):
    repo = _make_repo(tmp_path, {
        "backend/app/routers/synth_router.py": """
            import openpyxl
            from ..config import settings

            def shadow_parse():
                return openpyxl.load_workbook(settings.big_goods_exec_root / "synthetic.xlsx", read_only=True)
            """,
    })
    res = arch.run_architecture_check(repo)
    hits = [f for f in res["findings"] if f["rule"] == "ingest-single-point"]
    assert sorted(f["line"] for f in hits) == [2, 6]
    assert any("get_big_goods_exec_snapshot()" in f["fix"] for f in hits)
    assert any("real_data_ingestor.py" in f["fix"] for f in hits)


def test_ingest_single_point_allows_whitelisted_ingestor(tmp_path: Path):
    repo = _make_repo(tmp_path, {
        "backend/app/services/real_data_ingestor.py": """
            import openpyxl

            def get_big_goods_exec_snapshot(cfg):
                return openpyxl.load_workbook(cfg.big_goods_exec_root / "synthetic.xlsx", read_only=True)
            """,
        "backend/app/routers/synth_router.py": """
            from ..services.real_data_ingestor import get_big_goods_exec_snapshot

            def page(cfg):
                return get_big_goods_exec_snapshot(cfg)
            """,
    })
    res = arch.run_architecture_check(repo)
    assert res["ok"] is True, res["findings"]


# ---------------------------------------------------------------- 规则 4：safety-defaults

@pytest.mark.parametrize(
    ("config_body", "expect_fragment"),
    [
        (GOOD_CONFIG.replace('os.getenv("DINGTALK_DRY_RUN"), True', 'os.getenv("DINGTALK_DRY_RUN"), False'),
         "DINGTALK_DRY_RUN 默认值为 False"),
        (GOOD_CONFIG.replace('os.getenv("DEV_QUICK_LOGIN"), False', 'os.getenv("DEV_QUICK_LOGIN"), True'),
         "DEV_QUICK_LOGIN 默认值为 True"),
        (GOOD_CONFIG.replace('_as_bool(os.getenv("DINGTALK_DRY_RUN"), True)', "False"),
         "config.py 不再读取安全开关 DINGTALK_DRY_RUN"),
    ],
)
def test_safety_defaults_flipped_or_removed_fail(tmp_path: Path, config_body: str, expect_fragment: str):
    repo = _make_repo(tmp_path, {"backend/app/config.py": config_body}, with_config=False)
    res = arch.run_architecture_check(repo)
    hits = [f for f in res["findings"] if f["rule"] == "safety-defaults"]
    assert len(hits) == 1 and expect_fragment in hits[0]["message"]
    assert "_as_bool(os.getenv(" in hits[0]["fix"]


def test_safety_defaults_bypass_outside_config_fails_and_settings_read_passes(tmp_path: Path):
    bad = _make_repo(tmp_path / "bad", {
        "backend/app/services/synth_notify.py": """
            import os

            def is_dry_run():
                return os.getenv("DINGTALK_DRY_RUN", "false") == "true"
            """,
    })
    hits = [f for f in arch.run_architecture_check(bad)["findings"] if f["rule"] == "safety-defaults"]
    assert len(hits) == 1 and hits[0]["line"] == 5
    assert "settings.dingtalk_dry_run" in hits[0]["fix"]

    good = _make_repo(tmp_path / "good", {
        "backend/app/services/synth_notify.py": """
            from ..config import settings

            def is_dry_run():
                return settings.dingtalk_dry_run
            """,
    })
    assert arch.run_architecture_check(good)["ok"] is True


# ---------------------------------------------------------------- check_forbidden 新增规则（E13 视觉）

def test_forbidden_large_radius_and_radial_gradient_fail_with_hint(tmp_path: Path, capsys):
    src = tmp_path / "frontend" / "src"
    src.mkdir(parents=True)
    (src / "bad.css").write_text(
        ".card { border-radius: 12px; }\n.hero { background: radial-gradient(circle, #5c4ce6, #ffffff); }\n",
        encoding="utf-8",
    )
    (src / "bad.tsx").write_text(
        "export const a = { borderRadius: 16 };\n"
        "export const theme = { token: { borderRadiusLG: '0.75rem' } };\n",
        encoding="utf-8",
    )
    res = forbidden.scan_forbidden_styles(tmp_path)
    got = sorted((f["file"].rsplit("/", 1)[-1], f["line"], f["rule"]) for f in res["findings"])
    assert got == [
        ("bad.css", 1, "large-border-radius"),
        ("bad.css", 2, "radial-conic-gradient"),
        ("bad.tsx", 1, "large-border-radius"),
        ("bad.tsx", 2, "large-border-radius"),
    ]
    assert forbidden.main(["--repo", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "-> 改用:" in out and "8px" in out


def test_forbidden_small_pill_dot_radius_and_comments_pass(tmp_path: Path):
    src = tmp_path / "frontend" / "src"
    src.mkdir(parents=True)
    (src / "ok.css").write_text(
        "/* 禁止 border-radius: 16px 与 radial-gradient( */\n"
        ".card { border-radius: 8px; }\n.pill { border-radius: 99px; }\n.dot { border-radius: 50%; }\n"
        ".tab { border-radius: 6px 6px 0 0; }\n.v { border-radius: var(--wb-radius); }\n",
        encoding="utf-8",
    )
    (src / "ok.tsx").write_text(
        "// borderRadius: 24 是禁用示例\n"
        "export const s = { borderRadius: 10, padding: 12 };\n"
        "export const p = { borderRadius: 99 };\n"
        "export const d = { borderRadius: '50%' };\n"
        "export const t = { borderRadius: token.borderRadiusSM };\n",
        encoding="utf-8",
    )
    res = forbidden.scan_forbidden_styles(tmp_path)
    assert res["ok"] is True, res["findings"]
