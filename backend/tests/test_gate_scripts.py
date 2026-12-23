"""Synthetic unit tests for project helper scripts (scripts/tools/) and read-only gate scripts.

100% synthetic fixtures (zero real PII, zero writes to backend/data/workbench.db,
zero port bindings, zero git mutations on the main repository).
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, rel_path: str):
    mod_path = (REPO_ROOT / rel_path).resolve()
    spec = importlib.util.spec_from_file_location(name, mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


upstream_chk = _load_module("wb_tools_upstream", "scripts/tools/upstream_contract_check.py")
check_lines = _load_module("wb_gate_lines", "scripts/gate/check_lines.py")
check_hygiene = _load_module("wb_gate_hygiene", "scripts/gate/check_hygiene.py")
check_pii = _load_module("wb_gate_pii", "scripts/gate/check_pii.py")
check_forbidden = _load_module("wb_gate_forbidden", "scripts/gate/check_forbidden.py")
smoke_roles = _load_module("wb_gate_smoke", "scripts/gate/smoke_roles.py")
export_openapi = _load_module("wb_gate_openapi", "scripts/gate/export_openapi.py")


# --- 1. Helper scripts presence check ---

def test_helper_scripts_exist():
    for name in ("upstream_contract_check.py", "check_login_entry.py"):
        assert (REPO_ROOT / "scripts" / "tools" / name).is_file(), f"Missing scripts/tools/{name}"


# --- 2. check_lines.py tests (normal limit + legacy git ratchet) ---

def _git(cwd: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr}"


def test_check_lines_normal_and_legacy_ratchet(tmp_path: Path):
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.name", "Synth Tester")
    _git(tmp_path, "config", "user.email", "synth@example.test")

    legacy_rel = "backend/app/routers/dashboard.py"
    normal_rel = "backend/app/services/fresh_mod.py"
    legacy_path = tmp_path / legacy_rel
    normal_path = tmp_path / normal_rel
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    normal_path.parent.mkdir(parents=True, exist_ok=True)

    legacy_path.write_text("\n".join(f"# L{i}" for i in range(900)) + "\n", encoding="utf-8")
    normal_path.write_text("\n".join(f"# N{i}" for i in range(100)) + "\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "chore: synth base")
    _git(tmp_path, "tag", "v1.0-m1-synth")

    # Equal to baseline -> PASS
    res_eq = check_lines.check_lines(tmp_path, base_ref="v1.0-m1-synth", roots=("backend/app",))
    assert res_eq["ok"] is True

    # Shorter than baseline -> PASS
    legacy_path.write_text("\n".join(f"# L{i}" for i in range(850)) + "\n", encoding="utf-8")
    res_shorter = check_lines.check_lines(tmp_path, base_ref="v1.0-m1-synth", roots=("backend/app",))
    assert res_shorter["ok"] is True

    # Longer than baseline -> FAIL
    legacy_path.write_text("\n".join(f"# L{i}" for i in range(901)) + "\n", encoding="utf-8")
    res_longer = check_lines.check_lines(tmp_path, base_ref="v1.0-m1-synth", roots=("backend/app",))
    assert res_longer["ok"] is False
    assert res_longer["violations"][0]["file"] == legacy_rel

    # Restore legacy, break normal >= 800 -> FAIL
    legacy_path.write_text("\n".join(f"# L{i}" for i in range(900)) + "\n", encoding="utf-8")
    normal_path.write_text("\n".join(f"# N{i}" for i in range(800)) + "\n", encoding="utf-8")
    res_normal_big = check_lines.check_lines(tmp_path, base_ref="v1.0-m1-synth", roots=("backend/app",))
    assert res_normal_big["ok"] is False
    assert res_normal_big["violations"][0]["file"] == normal_rel


# --- 5. check_hygiene.py tests ---

def test_check_hygiene_tracked_and_hardcoded_paths(tmp_path: Path):
    clean = check_hygiene.check_tracked_files(["AGENTS.md", "backend/app/main.py", "scripts/gate.ps1"])
    assert clean == []

    dirty = check_hygiene.check_tracked_files([
        "seed-reference/raw.xlsx",
        ".env",
        "backend/data/workbench.db",
        "frontend/node_modules/pkg/index.js",
        "temp/foo.db",
    ])
    assert len(dirty) == 5

    app_dir = tmp_path / "backend" / "app"
    svc_dir = app_dir / "services"
    svc_dir.mkdir(parents=True)

    # config.py is explicitly exempted from hardcoded path rule
    win_root = "E:" + "/Project/example"
    nix_root = "/home/" + "lxc/example"
    (app_dir / "config.py").write_text(f'DEFAULT_DIR = "{win_root}"\n', encoding="utf-8")

    # Comments and docstrings should NOT trigger false positives
    (svc_dir / "clean_svc.py").write_text(
        f'"""Docstring mentioning {nix_root} only as documentation."""\n'
        f'# Comment mentioning {win_root}\n'
        'def get_label() -> str:\n'
        '    return "safe_value"\n',
        encoding="utf-8",
    )
    res_clean = check_hygiene.run_hygiene_check(tmp_path, skip_git=True)
    assert res_clean["ok"] is True

    # Executable code string literal MUST fail
    (svc_dir / "bad_svc.py").write_text(
        f'def leak_path() -> str:\n    return "{nix_root}/data"\n',
        encoding="utf-8",
    )
    res_bad = check_hygiene.run_hygiene_check(tmp_path, skip_git=True)
    assert res_bad["ok"] is False
    assert len(res_bad["path_violations"]) == 1
    assert res_bad["path_violations"][0]["file"] == "backend/app/services/bad_svc.py"


# --- 6. check_pii.py tests ---

def test_check_pii_synthetic_denylist_and_generic_patterns(tmp_path: Path):
    tests_dir = tmp_path / "backend" / "tests"
    tests_dir.mkdir(parents=True)
    denylist = tmp_path / "backend" / "data" / "pii_denylist.txt"
    denylist.parent.mkdir(parents=True)
    denylist.write_text("# synthetic denylist\n合成敏感名甲\n合成敏感名乙\n", encoding="utf-8")

    clean_file = tests_dir / "test_clean.py"
    clean_file.write_text('USER = "合成运营甲"\nSKU = "SYN-001"\n', encoding="utf-8")

    res_clean = check_pii.scan_pii(tmp_path, roots=("backend/tests",), denylist_path=denylist, env_value="")
    assert res_clean["ok"] is True
    assert res_clean["denylist_term_count"] == 2
    assert res_clean["warnings"] == []

    # Denylist hit
    hit_file = tests_dir / "test_hit.py"
    hit_file.write_text('LEAK = "测试包含合成敏感名甲的样本"\n', encoding="utf-8")
    res_hit = check_pii.scan_pii(tmp_path, roots=("backend/tests",), denylist_path=denylist, env_value="")
    assert res_hit["ok"] is False
    assert any(f["rule"] == "denylist-term" for f in res_hit["findings"])

    # Missing denylist emits warning, yet generic patterns still catch doc ID & phone
    hit_file.unlink()
    syn_doc_id = "".join(("YMyQ", "A2dX")) + "SYN0001"
    syn_phone = "138" + "0013" + "8000"
    (tests_dir / "test_generic.py").write_text(
        f'DOC = "{syn_doc_id}"\nPHONE = "{syn_phone}"\n',
        encoding="utf-8",
    )
    res_gen = check_pii.scan_pii(
        tmp_path,
        roots=("backend/tests",),
        denylist_path=tmp_path / "nonexistent.txt",
        env_value="",
    )
    assert res_gen["ok"] is False
    assert len(res_gen["warnings"]) >= 1
    rules = {f["rule"] for f in res_gen["findings"]}
    assert "real-dingtalk-doc-id" in rules
    assert "cn-mobile-number" in rules


# --- 7. check_forbidden.py tests ---

def test_check_forbidden_styles_comments_vs_code(tmp_path: Path):
    src = tmp_path / "frontend" / "src"
    src.mkdir(parents=True)
    (src / "ok.css").write_text(
        "/* E13: do not use linear-gradient or backdrop-filter */\n.card { background: #ffffff; }\n",
        encoding="utf-8",
    )
    (src / "ok.tsx").write_text(
        "// forbidden: linear-gradient(90deg, red, blue)\nexport const x = 'https://example.test';\n",
        encoding="utf-8",
    )
    assert check_forbidden.scan_forbidden_styles(tmp_path)["ok"] is True

    (src / "bad.css").write_text(
        ".hero { background: linear-gradient(90deg, #5c4ce6, #333); }\n",
        encoding="utf-8",
    )
    (src / "bad.tsx").write_text(
        "export const s = { backdropFilter: 'blur(8px)' };\n",
        encoding="utf-8",
    )
    res = check_forbidden.scan_forbidden_styles(tmp_path)
    assert res["ok"] is False
    found_rules = {f["rule"] for f in res["findings"]}
    assert found_rules == {"linear-gradient", "backdrop-filter"}


# --- 8. upstream_contract_check.py tests ---

def _build_synthetic_upstream(base: Path) -> tuple[Path, Path]:
    scwp_dir = base / "sku_panel_data"
    scwp_dir.mkdir(parents=True)
    (scwp_dir / "core.abc123.bin.gz").write_bytes(b"gz-core")
    (scwp_dir / "trend.def456.bin").write_bytes(b"raw-trend")
    (scwp_dir / "finance.ghi789.bin.gz").write_bytes(b"gz-fin")
    (scwp_dir / "meta.json").write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "financeSchemaVersion": 1,
                "latestDay": "2026-12-16",
                "rowCount": 12,
                "files": {
                    "core": "data/core.abc123.bin",
                    "trend": "data/trend.def456.bin",
                    "finance": "data/finance.ghi789.bin",
                },
            }
        ),
        encoding="utf-8",
    )

    auto_dir = base / "automation_output"
    a1 = auto_dir / "v2_daily_blank_runtime" / "runs" / "20261216_072000_apply"
    a1.mkdir(parents=True)
    (a1 / "summary.json").write_text('{"status": "completed"}', encoding="utf-8")

    wk = auto_dir / "v2_weekly_runtime" / "weekly_receipts"
    wk.mkdir(parents=True)
    # Include a log-wrapped JSON payload to test tolerant decoding
    (wk / "pos_done_20261211.json").write_text('Duration: 1.2s\n{"period": "20261211"}', encoding="utf-8")
    (wk / "reprice_done_20261214.json").write_text('{"period": "20261214"}', encoding="utf-8")

    bg = auto_dir / "shopee_reprice_big_goods" / "sheet_20d_sync" / "receipts"
    bg.mkdir(parents=True)
    (bg / "sync_receipt_20261216.json").write_text('{"status": "applied"}', encoding="utf-8")

    (auto_dir / "aibp00704_active_strategies_registry.json").write_text('[{"strategyId": "S1"}]', encoding="utf-8")

    a6 = auto_dir / "aibp00704_shipped_daily" / "2026-12-15" / "run_092500"
    a6.mkdir(parents=True)
    (a6 / "shipped_run_manifest.json").write_text('{"shipDate": "2026-12-15"}', encoding="utf-8")
    return scwp_dir, auto_dir


def test_upstream_contract_check_pass_and_fail(tmp_path: Path):
    scwp_dir, auto_dir = _build_synthetic_upstream(tmp_path)
    ok_rep = upstream_chk.run_contract_check(sku_panel_dir=scwp_dir, automation_dir=auto_dir)
    assert ok_rep["ok"] is True
    assert ok_rep["passed"] == 7
    assert ok_rep["failed"] == 0

    # Break SCWP binary file & A6 JSON -> must fail non-zero
    (scwp_dir / "core.abc123.bin.gz").unlink()
    (auto_dir / "aibp00704_shipped_daily" / "2026-12-15" / "run_092500" / "shipped_run_manifest.json").write_text(
        "corrupted-not-json", encoding="utf-8"
    )
    bad_rep = upstream_chk.run_contract_check(sku_panel_dir=scwp_dir, automation_dir=auto_dir)
    assert bad_rep["ok"] is False
    assert bad_rep["failed"] == 2
    assert upstream_chk.main(["--sku-panel-dir", str(scwp_dir), "--automation-dir", str(auto_dir)]) == 1


# --- 9. smoke_roles.py & export_openapi.py tests ---

def test_smoke_roles_isolated_synthetic_run(tmp_path: Path):
    result = smoke_roles.run_smoke_roles(REPO_ROOT, work_dir=tmp_path / "smoke_run")
    assert result["ok"] is True, f"Smoke failures: {result['failures']}"
    assert result["roles_tested"] == ["manager", "supervisor", "operator", "admin"]
    expected_total = (len(smoke_roles.SMOKE_ENDPOINTS) + len(smoke_roles.MANAGER_ADMIN_SMOKE_ENDPOINTS)) * 4
    assert result["passed_checks"] == expected_total


def test_export_openapi_validation_real_and_duplicate():
    schema = export_openapi.load_openapi_schema(REPO_ROOT)
    rep = export_openapi.validate_openapi_schema(schema)
    assert rep["ok"] is True
    assert rep["path_count"] >= 40
    assert rep["duplicates"] == {}

    dup_schema: dict[str, Any] = {
        "openapi": "3.1.0",
        "paths": {
            "/api/a": {"get": {"operationId": "dup_op"}},
            "/api/b": {"get": {"operationId": "dup_op"}},
        },
    }
    bad = export_openapi.validate_openapi_schema(dup_schema)
    assert bad["ok"] is False
    assert "dup_op" in bad["duplicates"]
