"""在 npm run build 后运行。Playwright 拦截全部请求，使用合成 iframe，不启动服务。"""
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def main():
    dist = Path(__file__).resolve().parents[1] / "dist"
    requests, errors = [], []
    user = {"id": 1, "role": "operator", "display_name": "合成运营", "has_seen_guide": True,
            "data_scope": {"level": "self", "label": "仅本人"}}
    api = {
        "/api/auth/me": {"user": user, "dev_quick_login": False, "dingtalk_dry_run": True},
        "/api/auth/dev-users": {"enabled": False, "users": []},
        "/api/plugins/sku-panel/status": {"enabled": True, "status": "fresh", "visible_rows": 1},
        "/api/tasks/floating-summary": {"my_todo_tasks": [], "to_verify_tasks": [], "total_badge_count": 0},
    }

    def intercept(route):
        path = urlsplit(route.request.url).path
        if path == "/api/plugins/sku-panel/app/index.html":
            route.fulfill(content_type="text/html", body="<body>synthetic</body>")
        elif path == "/api/dashboard/dispatch":
            requests.append(route.request.post_data_json["targets"][0])
            route.fulfill(json={"created_count": 1, "item_ids": [], "skipped_duplicates": []})
        elif path in api:
            route.fulfill(json=api[path])
        else:
            asset = (dist / (path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(dist) and asset.is_file(), path
            route.fulfill(path=asset, content_type={".js": "application/javascript", ".css": "text/css",
                                                  ".html": "text/html; charset=utf-8"}[asset.suffix])

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"), headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(8000)
        page.route("**/*", intercept)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto("http://127.0.0.1/#/pallet/panel-trend")
        base = {"sku": "SYN-01", "country": "泰国", "dept": "合成部", "loc": "平销款", "warehouse": "合成仓"}
        for extra in ({}, {"note": "  诊断建议  ", "taskTitle": "  整改建议  "},
                      {"note": "注" * 401, "taskTitle": "题" * 181}):
            page.frame_locator("iframe").locator("body").evaluate(
                """(_, payload) => parent.postMessage({type:"wb:dispatch", source:"sku-country-panel-web", payload},
                                                        location.origin)""", {**base, **extra})
            page.get_by_role("button", name="确认派发").click()
            page.get_by_role("dialog").wait_for(state="hidden")
        prefix = "[全量货盘] SYN-01 (泰国) "
        context = "全量货盘极速趋势（开发部：合成部 · 定位：平销款 · 主仓：合成仓）"
        assert [r["title"] for r in requests] == [prefix + t for t in ("平销款 趋势整改", "整改建议", "题" * 180)]
        assert [r["note"] for r in requests] == [context, context + "；诊断建议", context + "；" + "注" * 400]
        assert not errors, errors
        browser.close()
        print("PASS: legacy dispatch, trimmed AI advice, length limits, zero console errors")


if __name__ == "__main__":
    main()
