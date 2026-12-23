"""用合成组织验证在线认人与数仓同步的匹配优先级。"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture(scope="module")
def org():
    # 等测试环境初始化后再加载应用配置，避免收集用例时提前绑定全局数据库。
    from app.database import Base
    from app.models import Department, User, UserAlias
    from app.services.hermes_sync_mappers import OwnerResolverCache

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[Department.__table__, User.__table__, UserAlias.__table__])
    with Session(engine) as db:
        db.add_all([
            User(login_name="syn_a", display_name="合成甲", password_hash="unused", aliases=[
                UserAlias(alias="SYN别名甲"),
                UserAlias(alias="SYN禁用别名", is_active=False),
                UserAlias(alias="合成乙"),
                UserAlias(alias="合成乙(TK)"),
                UserAlias(alias="合成乙ABC"),
                UserAlias(alias="合成乙Ａ"),
            ]),
            User(login_name="syn_b", display_name="合成乙", password_hash="unused"),
            User(login_name="syn_c", display_name="合成丙", password_hash="unused",
                 employment_status="resigned", aliases=[UserAlias(alias="SYN离职别名")]),
        ])
        db.flush()
        yield db, OwnerResolverCache.from_db(db)
    engine.dispose()


@pytest.mark.parametrize("path", ["online", "cache"])
@pytest.mark.parametrize("raw, login, rule", [
    ("SYN别名甲(Temu)", "syn_a", "suffix_stripped"),
    ("SYN别名甲(Tiktok)", "syn_a", "suffix_stripped"),
    ("SYN别名甲SZ", "syn_a", "suffix_stripped"),
    ("syn别名甲（Shopee）", "syn_a", "suffix_stripped"),
    ("SYN别名甲", "syn_a", "exact_alias"),
    ("SYN离职别名(Shopee)", None, "unmatched"),
    ("SYN禁用别名(Shopee)", None, "unmatched"),
    ("合成乙", "syn_b", "exact_name"),
    ("合成乙(TK)", "syn_a", "exact_alias"),
    ("合成乙(Temu)", "syn_b", "suffix_stripped"),
    ("合成乙ABC(SZ)", "syn_a", "suffix_stripped"),
    ("合成乙Ａ", "syn_a", "exact_alias"),
    ("合成乙Ａ(SZ)", "syn_a", "suffix_stripped"),
    ("合成乙XYZ(SZ)", "syn_b", "prefix_match"),
    ("SYN_名甲", None, "unmatched"),
    ("SYN_名甲(Temu)", None, "unmatched"),
])
def test_alias_priority(org, path, raw, login, rule):
    from app.erp_matcher import resolve_erp_owner

    db, cache = org
    hit = resolve_erp_owner(db, raw) if path == "online" else cache.resolve_single(raw)
    assert (hit.user.login_name if hit.user else None, hit.match_rule) == (login, rule)


def test_inactive_requires_explicit_opt_in(org):
    from app.erp_matcher import resolve_erp_owner

    db, _ = org
    hit = resolve_erp_owner(db, "SYN离职别名(Shopee)", include_inactive=True)
    assert hit.user.login_name == "syn_c"
    assert hit.match_rule == "suffix_stripped"
    assert resolve_erp_owner(db, "SYN禁用别名(Shopee)", include_inactive=True).user is None
