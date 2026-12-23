from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import User, UserAlias

_BRACKET_RE = re.compile(r"[\(（\[【][^\)）\]】]*[\)）\]】]")
_SITE_SUFFIX_RE = re.compile(
    r"[-_/\s]*(?:TH|MY|VN|PH|ID|SG|TW|BR|MX|AR|SP|TK|Shopee|TikTok|Lazada|XH|SZ|GZ|HF|SH|海外仓|直发|大货|小货|精品|主线|测试|备用|离职)+$",
    re.IGNORECASE,
)
_DIGIT_SUFFIX_RE = re.compile(r"[-_/\s]*\d+$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def normalize_erp_salesperson(raw_name: str) -> str:
    """自动剥离 ERP 销售员姓名后缀（末尾数字、括号备注、站点代码、XH/GZ 等）。"""
    s = (raw_name or "").strip()
    if not s:
        return ""
    s = _BRACKET_RE.sub("", s).strip()
    for _ in range(3):
        prev = s
        s = _DIGIT_SUFFIX_RE.sub("", s).strip()
        s = _SITE_SUFFIX_RE.sub("", s).strip()
        if s == prev:
            break
    return re.sub(r"[-_/\s]+$", "", s).strip()


@dataclass
class OwnerMatchResult:
    raw_name: str
    normalized_name: str
    user: User | None
    match_rule: str  # exact_name | exact_alias | suffix_stripped | prefix_match | departed | unmatched


def resolve_erp_owner(db: Session, raw_name: str, include_inactive: bool = False) -> OwnerMatchResult:
    """默认严格只匹配在职员工，防止把任务派发给已离职同事；且防中文重名/前缀误撞（如“张伟伟”不匹配“张伟”）。"""
    raw = (raw_name or "").strip()
    norm = normalize_erp_salesperson(raw)
    if not raw:
        return OwnerMatchResult(raw_name=raw, normalized_name="", user=None, match_rule="unmatched")

    all_users = list(db.scalars(select(User)))
    active_users = [u for u in all_users if u.employment_status == "active"]
    pool = all_users if include_inactive else active_users

    by_exact: dict[str, User] = {}
    for u in pool:
        by_exact[u.display_name.strip().lower()] = u
        by_exact[u.login_name.strip().lower()] = u

    raw_lo, norm_lo = raw.lower(), norm.lower()
    if raw_lo in by_exact:
        return OwnerMatchResult(raw, norm, by_exact[raw_lo], "exact_name")

    # 与同步缓存一致在 Python 侧用 strip().lower() 字面匹配活跃别名，避免 SQLite lower/trim 与 Unicode 差异及通配符误撞。
    aliases = db.scalars(select(UserAlias).where(UserAlias.is_active.is_(True)))
    by_id = {u.id: u for u in pool}
    by_alias = {a.alias.strip().lower(): by_id[a.user_id] for a in aliases if a.user_id in by_id}
    if raw_lo in by_alias:
        return OwnerMatchResult(raw, norm, by_alias[raw_lo], "exact_alias")

    if norm_lo and norm_lo in by_exact:
        return OwnerMatchResult(raw, norm, by_exact[norm_lo], "suffix_stripped")
    if norm_lo and norm_lo in by_alias:
        return OwnerMatchResult(raw, norm, by_alias[norm_lo], "suffix_stripped")

    # 前缀匹配安全约束：匹配后剩余尾巴绝不能以中文开头（防止“张伟伟”误匹配到“张伟”）
    if len(norm) >= 2:
        candidates = []
        for u in pool:
            dname = u.display_name.strip()
            if len(dname) >= 2 and norm.startswith(dname):
                tail = norm[len(dname) :]
                if not tail or not _CJK_RE.match(tail[0]):
                    candidates.append(u)
        if candidates:
            candidates.sort(key=lambda u: -len(u.display_name))
            return OwnerMatchResult(raw, norm, candidates[0], "prefix_match")

    # 识别是否命中已离职员工（方便异常巡检提示，绝不静默派单）
    if not include_inactive:
        inactive_names = {u.display_name.strip().lower() for u in all_users if u.employment_status != "active"}
        if raw.lower() in inactive_names or (norm and norm.lower() in inactive_names):
            return OwnerMatchResult(raw, norm, None, "departed")

    return OwnerMatchResult(raw, norm, None, "unmatched")
