"""常用入口只从已核对的公司书签初始化，不在源码中保存内部地址。"""
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import write_audit
from .models import PortalLink

COMPANY_BOOKMARKS = (
    ("衡哲ERP", "company_system"),
    ("销售系统", "company_system"),
    ("运营管理系统", "company_system"),
    ("数仓 - 衡哲数据可视化", "internal_tool"),
    ("子SKU查询", "internal_tool"),
    ("WebMail - 邮件系统 | Winmail Server", "internal_tool"),
)
FORBIDDEN_FAKE_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "example.com", "test.com"}


def validate_real_url(url: str) -> str:
    clean = url.strip()
    try:
        parsed = urlparse(clean)
        host = (parsed.hostname or "").lower().rstrip(".")
        _ = parsed.port  # 触发对非法端口的校验
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="网址格式有误，请检查主机和端口") from exc
    if (parsed.scheme not in {"http", "https"} or not host or parsed.username is not None
            or "\\" in clean or any(c.isspace() for c in clean)):
        raise HTTPException(status_code=400, detail="请填写不含账号密码的完整 HTTP 或 HTTPS 网址")
    if host in FORBIDDEN_FAKE_HOSTS or host.endswith((".local", ".example")):
        raise HTTPException(status_code=400, detail="严禁保存占位假域名或本机测试地址（.local / localhost / example.com），请填写公司真实地址")
    return clean


def install_company_links(db: Session, urls: dict[str, str]) -> int:
    """仅显式导入六个核准书签，遇到人工配置冲突则停止，由调用方控制事务。"""
    if not isinstance(urls, dict) or set(urls) != set(dict(COMPANY_BOOKMARKS)):
        raise ValueError("需要完整的六项公司书签")
    existing = list(db.scalars(select(PortalLink)))
    additions = []
    seen = set()
    for index, (name, category) in enumerate(COMPANY_BOOKMARKS, 1):
        raw = urls[name]
        if not isinstance(raw, str) or len(raw) > 500 or "?" in raw or "=" in raw:
            raise ValueError(f"{name} 请提供不含登录参数的固定入口")
        url = validate_real_url(raw)
        if url in seen:
            raise ValueError("书签地址重复")
        seen.add(url)
        same = [r for r in existing if r.name == name or r.url == url]
        if same:
            if len(same) == 1 and same[0].name == name and same[0].url == url:
                continue
            raise ValueError(f"{name} 与已有配置冲突，请先核对")
        additions.append(PortalLink(category=category, name=name, url=url, sort_order=index * 10))
    if additions:
        db.add_all(additions)
        db.flush()
        for link in additions:
            write_audit(db, None, "portal_link_create", "portal_link", link.id, {"name": link.name})
    return len(additions)
