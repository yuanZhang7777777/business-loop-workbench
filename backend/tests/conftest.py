"""在收集用例、导入应用之前隔离数据库和外发通道。"""
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


def pytest_configure(config):
    # 模块级 engine 在首次导入时即绑定连接，等 fixture 执行再切库已经太迟。
    temp = TemporaryDirectory(prefix="workbench-pytest-", ignore_cleanup_errors=True)
    config.add_cleanup(temp.cleanup)
    env = pytest.MonkeyPatch()
    config.add_cleanup(env.undo)
    env.setenv("DATABASE_URL", f"sqlite:///{(Path(temp.name) / 'sandbox.db').as_posix()}")
    env.setenv("DINGTALK_DRY_RUN", "true")
    env.delenv("WB_PORTAL_URLS_JSON", raising=False)
