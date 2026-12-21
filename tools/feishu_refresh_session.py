# -*- coding: utf-8 -*-
"""刷新飞书匿名会话 cookies（cookies 过期时运行一次）。

用 Playwright + 系统 Edge（零下载）无头打开分享页，把匿名 cookies 存到
data/feishu_cookies.json。不登录、不绕过访问控制，纯匿名会话。

运行（需要装有 playwright 的解释器，本项目用 .venv-xhs）：
    <项目目录>\\.venv-xhs\\Scripts\\python.exe tools\\feishu_refresh_session.py

分享页 URL 自动从 config.local.yaml 的 sources.aggregators.feishu 拼接。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import get as cfg  # noqa: E402


def build_url() -> str:
    conf = cfg("sources", "aggregators", "feishu", default={}) or {}
    host = (conf.get("host") or "").rstrip("/")
    token = conf.get("base_token") or ""
    if not host or not token:
        raise SystemExit("config.local.yaml 未配置 feishu.host / base_token")
    url = f"{host}/base/{token}"
    query = []
    if conf.get("table_id"):
        query.append(f"table={conf['table_id']}")
    if conf.get("view_id"):
        query.append(f"view={conf['view_id']}")
    if query:
        url += "?" + "&".join(query)
    return url


def main() -> None:
    from playwright.sync_api import sync_playwright

    url = build_url()
    with sync_playwright() as p:
        browser = None
        last_error: Exception | None = None
        for kwargs in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
            try:
                browser = p.chromium.launch(headless=True, **kwargs)
                print(f"[会话] 浏览器: {kwargs.get('channel') or '内置 chromium'}")
                break
            except Exception as e:  # noqa: BLE001
                last_error = e
        if browser is None:
            raise SystemExit(f"无法启动浏览器：{last_error}")

        page = browser.new_page(viewport={"width": 1440, "height": 900})
        print("[会话] 匿名打开分享页 ...")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(9000)
        cookies = page.context.cookies()
        browser.close()

    out = ROOT / "data" / "feishu_cookies.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(cookies, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[会话] 已保存 {len(cookies)} 条 cookies -> {out}")


if __name__ == "__main__":
    main()
