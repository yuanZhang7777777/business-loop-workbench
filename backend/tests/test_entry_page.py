"""使用合成 SPA 模板，首屏标记不承担认证或授权。"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.spa import mount_spa


@pytest.fixture
def entry(tmp_path, request):
    (tmp_path / "index.html").write_text('<html data-entry="auto">工作台</html>', encoding="utf-8")
    (tmp_path / "guide.html").write_text("guide", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/app-123.js").write_text("ok", encoding="utf-8")
    site = FastAPI()
    mount_spa(site, tmp_path, dev_quick_login=getattr(request, "param", False), cookie_name="demo")
    with TestClient(site) as client:
        yield client


@pytest.mark.parametrize("path", ["/", "/index.html", "/tasks/13"])
def test_entry_does_not_leak_or_cache_session_hints(entry, path):
    entry.cookies.set("unrelated", "demo")
    public = entry.get(path)
    assert public.status_code == 200
    assert 'data-entry="login"' in public.text
    assert "no-store" in public.headers["cache-control"]
    assert "Cookie" in public.headers["vary"]
    entry.cookies.set("demo", "synthetic-unverified")
    restore = entry.get(path)
    assert 'data-entry="session"' in restore.text
    assert "synthetic-unverified" not in restore.text
    assert "no-store" in restore.headers["cache-control"]
    assert "set-cookie" not in restore.headers
    entry.cookies.clear()
    assert entry.get(path).text == public.text


@pytest.mark.parametrize("entry", [True], indirect=True)
def test_dev_entry_and_static_routes(entry):
    assert 'data-entry="dev"' in entry.get("/").text
    assert entry.get("/guide.html").text == "guide"
    assert "immutable" in entry.get("/assets/app-123.js").headers["cache-control"]
    assert entry.get("/assets/missing.js").status_code == 404
    assert entry.get("/api/no-such-route").status_code == 404
    assert entry.get("/..%2Fexample.txt").status_code == 404
