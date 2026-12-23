#!/usr/bin/env python3
"""Read-only architecture red-line gate for backend/app/**/*.py (stdlib AST only, zero side effects).

把 AGENTS.md 里"写了文字但此前没有机械拦截"的高危红线升级为确定性检查：

1. sqlite326-compat      Hermes 生产库为 SQLite 3.26（真实事故 3ddc074：NULLS LAST 线上报错）。
                         拦截 ORM 的 nulls_last()/nulls_first()/returning()/聚合 .filter()/数学函数，
                         以及原生 SQL 字符串里的 NULLS LAST|FIRST、RETURNING、IIF()、->>、FILTER (WHERE、DROP COLUMN 等。
2. upstream-readonly     AGENTS §C8 / §F15：三大实盘、Hermes 产出、插件源目录只读，绝不回写。
                         模块内污点分析：源自 settings.<上游目录> 的路径一旦流入写/删/移动 API 即 FAIL。
3. ingest-single-point   AGENTS §C9：三大实盘源只在 real_data_ingestor.py 解析；Excel 解析库只允许出现在白名单模块。
4. safety-defaults       AGENTS §F14：DINGTALK_DRY_RUN 默认必须 True、DEV_QUICK_LOGIN 默认必须 False，
                         且只能由 config.py 读取环境变量（其他模块必须走 settings）。

每条违规输出 `文件:行 [规则] 为什么危险` + `-> 改用: 具体文件/函数/写法`。
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterator

APP_DIR_REL = "backend/app"
CONFIG_REL = "backend/app/config.py"
INGESTOR_REL = "backend/app/services/real_data_ingestor.py"

# ---------------------------------------------------------------- 规则 1：SQLite 3.26 兼容
# 只连 hermes_bi PG16 的模块（原生 SQL 字符串规则豁免；ORM 规则仍生效）。单条 SQL 也可用行内注释 `# gate-allow: pg-only`。
PG_ONLY_MODULES: dict[str, str] = {
    "backend/app/services/hermes_extract_sources.py": "仅经 _connect_pg_readonly 只读连接 hermes_bi PG16（含 DISTINCT ON）",
}
PG_ONLY_PRAGMA = "gate-allow: pg-only"

NULLS_ORDER_FUNCS = frozenset({"nulls_last", "nulls_first", "nullslast", "nullsfirst"})
# SQLite 3.26 不存在的 SQL 函数（数学函数 3.35+ 且需编译开关；iif 3.32+；unixepoch 3.38+；greatest/least/string_agg 不存在）
SQLITE326_MISSING_FUNCS = frozenset({
    "floor", "ceil", "ceiling", "ln", "log2", "log10", "exp", "pow", "power", "sqrt", "trunc",
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "degrees", "radians", "pi",
    "iif", "unixepoch", "greatest", "least", "string_agg",
})
SQL_CONTEXT_RE = re.compile(r"(?i)\b(SELECT|INSERT|UPDATE|DELETE|ORDER\s+BY|WHERE|CREATE|ALTER)\b")
_FIX_NULLS = (
    "改写为 `col.is_(None).asc(), col.asc()`（等价 NULLS LAST）或 `col.is_(None).desc(), col.asc()`（等价 NULLS FIRST），"
    "参照 backend/app/services/dingtalk_ops.py enqueue_daily_digest（3ddc074）"
)
_FIX_RETURNING = "先 `db.add(obj); db.flush()` 再读 `obj.id`，或单独 SELECT 回读，不要依赖 RETURNING（SQLite 3.35+）"
_FIX_FILTER = "改用 `func.sum(case((cond, 1), else_=0))` / `func.count(case((cond, col)))`（FILTER 子句需 SQLite 3.30+）"
_FIX_MATH = "在 Python 侧计算，或用 SQLite 3.26 已有函数改写（如 round/abs/max/min、CAST(x AS INTEGER)、CASE WHEN）"
SQL_STRING_PATTERNS: tuple[tuple[re.Pattern[str], bool, str, str], ...] = (
    # (pattern, 是否要求字符串内含 SQL 关键字上下文, 危险说明, 修复指引)
    (re.compile(r"(?i)\bNULLS\s+(LAST|FIRST)\b"), False,
     "原生 SQL 使用 NULLS LAST/FIRST，SQLite 3.30+ 才支持（3ddc074 线上报错）",
     "改写为 `ORDER BY col IS NULL, col`（NULLS LAST）或 `ORDER BY col IS NOT NULL, col`（NULLS FIRST）"),
    (re.compile(r"(?i)\bRETURNING\b"), True, "原生 SQL 使用 RETURNING，SQLite 3.35+ 才支持", _FIX_RETURNING),
    (re.compile(r"(?i)\bIIF\s*\("), False, "原生 SQL 使用 IIF()，SQLite 3.32+ 才支持",
     "改用 `CASE WHEN cond THEN a ELSE b END` / SQLAlchemy `case()`"),
    (re.compile(r"->>"), True, "原生 SQL 使用 ->> JSON 运算符，SQLite 3.38+ 才支持",
     "改用 `json_extract(col, '$.key')`"),
    (re.compile(r"(?i)\bFILTER\s*\(\s*WHERE\b"), False, "原生 SQL 使用聚合 FILTER (WHERE …)，SQLite 3.30+ 才支持",
     "改用 `SUM(CASE WHEN cond THEN 1 ELSE 0 END)`"),
    (re.compile(r"(?i)\bDROP\s+COLUMN\b"), False, "原生 SQL 使用 ALTER TABLE … DROP COLUMN，SQLite 3.35+ 才支持",
     "保留旧列只读弃用，或在 database.py 迁移里走『建新表 → 拷数据 → 改名』"),
    (re.compile(r"(?i)\b(FLOOR|CEIL|CEILING|LN|LOG2|LOG10|EXP|POWER?|SQRT|TRUNC|GREATEST|LEAST|UNIXEPOCH)\s*\("), True,
     "原生 SQL 调用 SQLite 3.26 不存在的函数", _FIX_MATH),
)

# ---------------------------------------------------------------- 规则 2：上游只读
UPSTREAM_ATTRS = frozenset({
    "reprice_tracking_dir", "big_goods_exec_root", "unshipped_delivery_root", "hermes_projects_root",
    "hermes_automation_root", "sku_panel_web_assets_dir", "sku_panel_web_data_dir", "hermes_logs_dir",
})
UPSTREAM_PARAM_SEEDS = UPSTREAM_ATTRS | {"hermes_root", "upstream_root", "upstream_dir"}
_PATH_CTORS = frozenset({
    "Path", "PurePath", "PosixPath", "WindowsPath", "PurePosixPath", "PureWindowsPath", "str", "fspath",
    "sorted", "list", "tuple", "reversed", "next", "iter", "max", "min", "set", "frozenset",
})
_PATH_METHODS = frozenset({
    "joinpath", "resolve", "absolute", "with_name", "with_suffix", "with_stem", "expanduser",
    "glob", "rglob", "iterdir", "as_posix", "strip", "rstrip", "lstrip",
})
_OS_PATH_FUNCS = frozenset({"os.path.join", "os.path.abspath", "os.path.realpath", "os.path.normpath",
                            "os.path.expanduser", "os.path.dirname", "os.fspath"})
_WRITE_METHODS = frozenset({"write_text", "write_bytes", "unlink", "mkdir", "rmdir", "touch", "rename",
                            "symlink_to", "hardlink_to", "chmod", "lchmod"})
_SAVE_METHODS = frozenset({"save", "to_excel", "to_csv", "to_parquet", "to_json"})
_ANY_ARG_WRITERS = frozenset({
    "os.remove", "os.unlink", "os.rmdir", "os.removedirs", "os.mkdir", "os.makedirs", "os.rename", "os.renames",
    "os.replace", "os.chmod", "os.truncate", "shutil.rmtree", "shutil.move", "rmtree", "move",
})
_DST_WRITERS = frozenset({"shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.copytree", "copyfile", "copy2"})
_MODE_OPENERS = frozenset({"open", "io.open", "codecs.open", "gzip.open", "bz2.open", "lzma.open",
                           "tarfile.open", "zipfile.ZipFile", "ZipFile"})
_FIX_UPSTREAM = (
    "缓存/中间产物写到 settings.real_snapshot_cache_dir（参照 real_data_ingestor 的 tmp + os.replace 原子写、"
    "hermes_automation_hub._write_disk_cache）；其余落盘只用 config.py 定义的 backend/data 下路径"
)

# ---------------------------------------------------------------- 规则 3：实盘解析单点
SNAPSHOT_SOURCE_ATTRS: dict[str, str] = {
    "reprice_tracking_dir": "get_reprice_tracking_snapshot()",
    "big_goods_exec_root": "get_big_goods_exec_snapshot()",
    "unshipped_delivery_root": "get_unshipped_snapshot() / select_unshipped_shift()",
}
SNAPSHOT_ATTR_ALLOWLIST: dict[str, str] = {
    CONFIG_REL: "默认值唯一出处",
    INGESTOR_REL: "三大实盘唯一解析点",
    "backend/app/services/automation_logs.py": "存量基线：仅枚举 S3 shift manifest 做运行日志与路径脱敏，不解析业务口径",
}
EXCEL_LIBS = frozenset({"openpyxl", "python_calamine", "xlrd", "pandas", "pyxlsb", "xlwings"})
EXCEL_MODULE_ALLOWLIST: dict[str, str] = {
    INGESTOR_REL: "三大实盘唯一解析点",
    "backend/app/services/hermes_automation_hub.py": "Hermes 6 大定时任务回执只读解析（基线 M7）",
    "backend/app/services/hermes_extract_sources.py": "Hermes 侧抽数器，仅在 Hermes 生产只读运行",
}

# ---------------------------------------------------------------- 规则 4：安全开关默认值
SAFETY_ENV_DEFAULTS: dict[str, bool] = {"DINGTALK_DRY_RUN": True, "DEV_QUICK_LOGIN": False}
_SAFETY_REASON = {
    "DINGTALK_DRY_RUN": "默认必须为 True（沙盒），否则本地/新环境一启动就可能把消息真发给员工",
    "DEV_QUICK_LOGIN": "默认必须为 False，否则生产会暴露免密切身份入口",
}
_TRUTHY = {"1", "true", "yes", "on"}


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for cand in (cur, *cur.parents):
        if (cand / "AGENTS.md").is_file() and (cand / "backend").is_dir():
            return cand
    return Path.cwd().resolve()


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _finding(rel: str, line: int, rule: str, message: str, fix: str) -> dict[str, Any]:
    return {"file": rel, "line": line, "rule": rule, "message": message, "fix": fix}


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body and isinstance(node.body[0], ast.Expr):
                val = node.body[0].value
                if isinstance(val, ast.Constant) and isinstance(val.value, str):
                    ids.add(id(val))
    return ids


# ================================================================ 规则 1 实现
def _is_sqla_func(node: ast.AST) -> bool:
    """func.xxx / sa.func.xxx / sqlalchemy.func.xxx 的属性节点。"""
    return isinstance(node, ast.Attribute) and (
        (isinstance(node.value, ast.Name) and node.value.id == "func")
        or (isinstance(node.value, ast.Attribute) and node.value.attr == "func")
    )


def check_sqlite_compat(rel: str, tree: ast.AST, lines: list[str]) -> list[dict[str, Any]]:
    rule = "sqlite326-compat"
    out: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
        if name in NULLS_ORDER_FUNCS:
            out.append(_finding(rel, node.lineno, rule,
                                f"ORM 调用 {name}() 会生成 NULLS LAST/FIRST，Hermes 生产 SQLite 3.26 直接报错（3ddc074）",
                                _FIX_NULLS))
        elif isinstance(f, ast.Attribute) and name == "returning":
            out.append(_finding(rel, node.lineno, rule, "ORM 调用 .returning() 会生成 RETURNING（SQLite 3.35+）",
                                _FIX_RETURNING))
        elif _is_sqla_func(f) and name.lower() in SQLITE326_MISSING_FUNCS:
            out.append(_finding(rel, node.lineno, rule, f"func.{name}() 在 SQLite 3.26 中不存在，生产查询会报 no such function",
                                _FIX_MATH))
        elif isinstance(f, ast.Attribute) and name == "filter" and isinstance(f.value, ast.Call) \
                and _is_sqla_func(f.value.func):
            out.append(_finding(rel, node.lineno, rule,
                                "聚合函数 .filter(...) 会生成 FILTER (WHERE …)，SQLite 3.30+ 才支持", _FIX_FILTER))

    if rel in PG_ONLY_MODULES:
        return out
    doc_ids = _docstring_ids(tree)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or id(node) in doc_ids:
            continue
        start, end = node.lineno, getattr(node, "end_lineno", None) or node.lineno
        if any(PG_ONLY_PRAGMA in lines[i - 1] for i in range(start, min(end, len(lines)) + 1)):
            continue
        has_ctx = bool(SQL_CONTEXT_RE.search(node.value))
        for pat, need_ctx, why, fix in SQL_STRING_PATTERNS:
            if pat.search(node.value) and (has_ctx or not need_ctx):
                out.append(_finding(rel, start, rule, why, f"{fix}（确属只连 PG16 的 SQL 可在该行加 `# {PG_ONLY_PRAGMA}`）"))
    return out


# ================================================================ 规则 2 实现（模块内污点分析）
_SCOPE_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _scope_nodes(scope: ast.AST) -> list[ast.AST]:
    """当前作用域内的全部节点（不深入嵌套函数 / 类 / lambda 的函数体）。"""
    body = scope.body if isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)) else []
    nodes: list[ast.AST] = []
    stack: list[ast.AST] = list(reversed(body))
    while stack:
        node = stack.pop()
        nodes.append(node)
        if isinstance(node, _SCOPE_TYPES):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(node))))
    return nodes


class _UpstreamTaint:
    def __init__(self, rel: str, tree: ast.Module) -> None:
        self.rel = rel
        self.tree = tree
        self.scopes: list[tuple[ast.AST, ast.AST | None]] = []  # (scope, enclosing scope)
        self._collect(tree, None)
        self.funcs: dict[str, ast.AST] = {
            s.name: s for s, _ in self.scopes if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.nodes = {id(s): _scope_nodes(s) for s, _ in self.scopes}
        self.param_seed: dict[int, dict[str, str]] = {}
        for s, _ in self.scopes:
            seed: dict[str, str] = {}
            if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for p in self._params(s):
                    if p in UPSTREAM_PARAM_SEEDS:
                        seed[p] = f"参数 {p}"
            self.param_seed[id(s)] = seed
        self.returns: dict[str, str] = {}
        self.scope_taint: dict[int, dict[str, str]] = {}

    def _collect(self, scope: ast.AST, parent: ast.AST | None) -> None:
        self.scopes.append((scope, parent))
        for node in _scope_nodes(scope):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._collect(node, scope)
            elif isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        self._collect(item, scope)

    @staticmethod
    def _params(fn: ast.AST) -> list[str]:
        a = fn.args  # type: ignore[attr-defined]
        return [x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)]

    # -- 表达式污点：返回污点来源描述或 None
    def taint(self, node: ast.AST | None, env: dict[str, str]) -> str | None:
        if node is None:
            return None
        if isinstance(node, ast.Name):
            return env.get(node.id)
        if isinstance(node, ast.Attribute):
            if node.attr in UPSTREAM_ATTRS:
                return f"settings.{node.attr}"
            return self.taint(node.value, env) if node.attr in ("parent", "parents") else None
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute):
                if f.attr in _PATH_METHODS or (f.attr == "replace" and len(node.args) == 2):
                    return self.taint(f.value, env)
                if _dotted(f) in _OS_PATH_FUNCS and node.args:
                    return self.taint(node.args[0], env)
                return None
            if isinstance(f, ast.Name):
                if f.id in _PATH_CTORS:
                    return next((s for s in (self.taint(a, env) for a in node.args) if s), None)
                return self.returns.get(f.id)
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
            return self.taint(node.left, env)
        if isinstance(node, ast.JoinedStr):
            first = node.values[0] if node.values else None
            return self.taint(first.value, env) if isinstance(first, ast.FormattedValue) else None
        if isinstance(node, ast.IfExp):
            return self.taint(node.body, env) or self.taint(node.orelse, env)
        if isinstance(node, ast.BoolOp):
            return next((s for s in (self.taint(v, env) for v in node.values) if s), None)
        if isinstance(node, (ast.Subscript, ast.Starred, ast.Await, ast.NamedExpr)):
            return self.taint(node.value, env)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return next((s for s in (self.taint(e, env) for e in node.elts) if s), None)
        if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            return self.taint(node.elt, env)
        return None

    def _bind(self, target: ast.AST, value: ast.AST, env: dict[str, str]) -> bool:
        if isinstance(target, (ast.Tuple, ast.List)):
            if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts):
                return any([self._bind(t, v, env) for t, v in zip(target.elts, value.elts)])
            src = self.taint(value, env)
            changed = False
            if src:
                for t in target.elts:
                    t = t.value if isinstance(t, ast.Starred) else t
                    if isinstance(t, ast.Name) and t.id not in env:
                        env[t.id] = src
                        changed = True
            return changed
        if isinstance(target, ast.Name) and target.id not in env:
            src = self.taint(value, env)
            if src:
                env[target.id] = src
                return True
        return False

    def _solve_scope(self, scope: ast.AST, inherited: dict[str, str]) -> dict[str, str]:
        env = {**inherited, **self.param_seed[id(scope)]}
        nodes = self.nodes[id(scope)]
        for _ in range(20):
            changed = False
            for n in nodes:
                pairs: list[tuple[ast.AST, ast.AST]] = []
                if isinstance(n, ast.Assign):
                    pairs = [(t, n.value) for t in n.targets]
                elif isinstance(n, ast.AnnAssign) and n.value is not None:
                    pairs = [(n.target, n.value)]
                elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                    pairs = [(n.target, n.iter)]
                elif isinstance(n, ast.NamedExpr):
                    pairs = [(n.target, n.value)]
                for t, v in pairs:
                    changed |= self._bind(t, v, env)
            if not changed:
                break
        return env

    def solve(self) -> None:
        for _ in range(10):
            changed = False
            for scope, parent in self.scopes:
                inherited = self.scope_taint.get(id(parent), {}) if parent is not None else {}
                env = self._solve_scope(scope, inherited)
                self.scope_taint[id(scope)] = env
                for n in self.nodes[id(scope)]:
                    if isinstance(n, ast.Return) and isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        src = self.taint(n.value, env)
                        if src and scope.name not in self.returns:
                            self.returns[scope.name] = src
                            changed = True
                    elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in self.funcs:
                        callee = self.funcs[n.func.id]
                        params = self._params(callee)
                        seed = self.param_seed[id(callee)]
                        bound = [(params[i], a) for i, a in enumerate(n.args) if i < len(params)]
                        bound += [(k.arg, k.value) for k in n.keywords if k.arg in params]
                        for pname, arg in bound:
                            src = self.taint(arg, env)
                            if src and pname not in seed:
                                seed[pname] = src
                                changed = True
            if not changed:
                break

    @staticmethod
    def _write_mode(call: ast.Call, pos: int) -> bool:
        mode: ast.AST | None = call.args[pos] if len(call.args) > pos else None
        for k in call.keywords:
            if k.arg == "mode":
                mode = k.value
        return isinstance(mode, ast.Constant) and isinstance(mode.value, str) and any(c in mode.value for c in "wax+")

    def _sink(self, call: ast.Call, env: dict[str, str]) -> tuple[str, str] | None:
        f = call.func
        dotted = _dotted(f)
        if isinstance(f, ast.Attribute):
            recv = self.taint(f.value, env)
            if recv:
                if f.attr in _WRITE_METHODS:
                    return f".{f.attr}()", recv
                if f.attr == "replace" and len(call.args) == 1 and not call.keywords:
                    return ".replace()", recv
                if f.attr == "open" and self._write_mode(call, 0):
                    return ".open(写模式)", recv
            if f.attr in _SAVE_METHODS and call.args:
                src = self.taint(call.args[0], env)
                if src:
                    return f".{f.attr}()", src
        if dotted in _ANY_ARG_WRITERS:
            src = next((s for s in (self.taint(a, env) for a in call.args) if s), None)
            if src:
                return f"{dotted}()", src
        if dotted in _DST_WRITERS:
            dst = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "dst"), None)
            src = self.taint(dst, env)
            if src:
                return f"{dotted}(dst=…)", src
        if dotted in _MODE_OPENERS and call.args and self._write_mode(call, 1):
            src = self.taint(call.args[0], env)
            if src:
                return f"{dotted}(写模式)", src
        return None

    def findings(self) -> list[dict[str, Any]]:
        self.solve()
        out: list[dict[str, Any]] = []
        for scope, _ in self.scopes:
            env = self.scope_taint.get(id(scope), {})
            for n in self.nodes[id(scope)]:
                if isinstance(n, ast.Call):
                    hit = self._sink(n, env)
                    if hit:
                        op, src = hit
                        out.append(_finding(
                            self.rel, n.lineno, "upstream-readonly",
                            f"对上游只读路径（源自 {src}）执行写操作 {op}：三大实盘 / Hermes 产出 / 插件源目录一律只读，"
                            "回写会污染上游自动化产物（AGENTS §C8、§F15）",
                            _FIX_UPSTREAM,
                        ))
        return out


def check_upstream_readonly(rel: str, tree: ast.Module) -> list[dict[str, Any]]:
    if rel == CONFIG_REL:
        return []
    return _UpstreamTaint(rel, tree).findings()


# ================================================================ 规则 3 实现
def check_ingest_single_point(rel: str, tree: ast.AST) -> list[dict[str, Any]]:
    rule = "ingest-single-point"
    out: list[dict[str, Any]] = []
    if rel not in SNAPSHOT_ATTR_ALLOWLIST:
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in SNAPSHOT_SOURCE_ATTRS:
                out.append(_finding(
                    rel, node.lineno, rule,
                    f"直接读取三大实盘源目录 settings.{node.attr}：解析口径只允许在 real_data_ingestor.py 一处实现（AGENTS §C9），"
                    "第二处解析会造成口径漂移",
                    f"调用 {INGESTOR_REL} 的 {SNAPSHOT_SOURCE_ATTRS[node.attr]} 获取已解析快照",
                ))
    if rel not in EXCEL_MODULE_ALLOWLIST:
        for node in ast.walk(tree):
            mods: list[str] = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                mods = [node.module]
            for m in mods:
                if m.split(".")[0] in EXCEL_LIBS:
                    out.append(_finding(
                        rel, node.lineno, rule,
                        f"在白名单外引入 Excel 解析库 {m}：实盘 Excel 只允许在 real_data_ingestor.py 解析（AGENTS §C9）",
                        f"三大实盘需求加到 {INGESTOR_REL}；Hermes 定时任务回执加到 hermes_automation_hub.py；"
                        "确需新增解析点须先在基线登记再扩充 EXCEL_MODULE_ALLOWLIST",
                    ))
    return out


# ================================================================ 规则 4 实现
def _env_name(call: ast.AST) -> str | None:
    """os.getenv("X") / os.environ.get("X") / getenv("X") → X。"""
    if isinstance(call, ast.Call) and _dotted(call.func) in ("os.getenv", "os.environ.get", "getenv", "environ.get"):
        if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
            return call.args[0].value
    return None


def _effective_default(getenv: ast.Call, parent: ast.AST | None) -> bool | None:
    if isinstance(parent, ast.Call) and parent.args and parent.args[0] is getenv and len(parent.args) >= 2:
        arg = parent.args[1]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, bool):
            return arg.value
        return None
    if len(getenv.args) >= 2 and isinstance(getenv.args[1], ast.Constant) and isinstance(getenv.args[1].value, str):
        return getenv.args[1].value.strip().lower() in _TRUTHY
    if len(getenv.args) < 2 and not isinstance(parent, ast.Call):
        return False  # 裸 os.getenv("X") 缺省为 None（假值）
    return None


def check_safety_defaults(rel: str, tree: ast.AST) -> list[dict[str, Any]]:
    rule = "safety-defaults"
    out: list[dict[str, Any]] = []
    if rel != CONFIG_REL:
        for node in ast.walk(tree):
            name = _env_name(node)
            if name is None and isinstance(node, ast.Subscript) and _dotted(node.value) in ("os.environ", "environ"):
                sl = node.slice
                name = sl.value if isinstance(sl, ast.Constant) and isinstance(sl.value, str) else None
            if name in SAFETY_ENV_DEFAULTS:
                out.append(_finding(
                    rel, node.lineno, rule,
                    f"在 config.py 之外直接读取安全开关 {name}，会绕过统一默认值（AGENTS §F14）",
                    f"改读 `settings.{name.lower()}`（由 {CONFIG_REL} 统一解析）",
                ))
        return out

    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    seen: set[str] = set()
    for node in ast.walk(tree):
        name = _env_name(node)
        if name not in SAFETY_ENV_DEFAULTS:
            continue
        seen.add(name)
        expected = SAFETY_ENV_DEFAULTS[name]
        actual = _effective_default(node, parents.get(id(node)))  # type: ignore[arg-type]
        if actual is not expected:
            shown = "无法静态确认" if actual is None else str(actual)
            out.append(_finding(
                rel, node.lineno, rule,
                f"{name} 默认值为 {shown}，{_SAFETY_REASON[name]}",
                f"保持 `_as_bool(os.getenv(\"{name}\"), {expected})`；需要切换请只在部署 .env 里显式设置",
            ))
    for name in SAFETY_ENV_DEFAULTS:
        if name not in seen:
            out.append(_finding(
                rel, 1, rule, f"config.py 不再读取安全开关 {name}，默认值失去唯一出处（AGENTS §F14）",
                f"在 load_settings() 中恢复 `_as_bool(os.getenv(\"{name}\"), {SAFETY_ENV_DEFAULTS[name]})`",
            ))
    return out


# ================================================================ 汇总
RULES: tuple[str, ...] = ("sqlite326-compat", "upstream-readonly", "ingest-single-point", "safety-defaults")


def _iter_app_files(repo_root: Path) -> Iterator[tuple[str, Path]]:
    app_dir = (repo_root / APP_DIR_REL).resolve()
    if not app_dir.is_dir():
        return
    for p in sorted(app_dir.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        yield p.relative_to(repo_root.resolve()).as_posix(), p


def check_file(rel: str, source: str) -> list[dict[str, Any]]:
    try:
        tree = ast.parse(source, filename=rel)
    except SyntaxError as exc:
        return [_finding(rel, exc.lineno or 1, "syntax", f"SyntaxError: {exc.msg}", "修复语法错误后重跑门禁")]
    lines = source.splitlines()
    checks: tuple[Callable[[], list[dict[str, Any]]], ...] = (
        lambda: check_sqlite_compat(rel, tree, lines),
        lambda: check_upstream_readonly(rel, tree),
        lambda: check_ingest_single_point(rel, tree),
        lambda: check_safety_defaults(rel, tree),
    )
    out: list[dict[str, Any]] = []
    for fn in checks:
        out.extend(fn())
    return out


def run_architecture_check(repo_root: Path) -> dict[str, Any]:
    scanned = 0
    findings: list[dict[str, Any]] = []
    for rel, path in _iter_app_files(repo_root):
        scanned += 1
        findings.extend(check_file(rel, path.read_text(encoding="utf-8", errors="replace")))
    findings.sort(key=lambda f: (f["file"], f["line"], f["rule"]))
    return {"ok": not findings, "scanned_files": scanned, "rules": list(RULES), "findings": findings}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only architecture red-line checker (AST, stdlib only)")
    p.add_argument("--repo", type=Path, help="Repository root (auto-detected by default)")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    repo_root = (args.repo or find_repo_root()).resolve()
    result = run_architecture_check(repo_root)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(f"[PASS] Architecture: {result['scanned_files']} {APP_DIR_REL}/*.py checked "
              f"against {len(RULES)} rule(s) ({', '.join(RULES)}), 0 violation(s)")
    else:
        print(f"[FAIL] Architecture: {len(result['findings'])} violation(s):")
        for f in result["findings"]:
            print(f"  - {f['file']}:{f['line']} [{f['rule']}] {f['message']}")
            print(f"      -> 改用: {f['fix']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
