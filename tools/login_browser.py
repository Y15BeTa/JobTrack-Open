"""专用浏览器档案登录助手（FR-014）：一次性登录招聘站点，登录态供投递状态同步复用。

用法（在项目根目录下运行，或双击 打开登录窗口.bat）：
    python tools/login_browser.py                  # 打开全部「已投」站点的登录页
    python tools/login_browser.py --platform 北森   # 只打开指定系统的站点
    python tools/login_browser.py --all-statuses   # 连「待投」的站点也打开
    python tools/login_browser.py --dry-run        # 只列清单，不开浏览器

说明：使用本机 Chrome（Playwright channel=chrome）+ 独立档案 data/browser_profile，
与你的日常浏览器互不干扰；逐个登录（扫码/短信均可）后关闭窗口即可，登录态留在档案里。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from src.config import get as cfg  # noqa: E402
from src.store.db import create_tables, make_engine, make_session_factory  # noqa: E402
from src.store.models import Job, JobStatus  # noqa: E402

SKIP_HOSTS = ("mp.weixin.qq.com",)  # 公众号文章不可登录/抓取


def collect_sites(platform: str | None, include_todo: bool) -> list[str]:
    """从投递记录（一级行）收集需要登录的站点，按 host 去重。"""
    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    create_tables(engine)
    session = make_session_factory(engine)()
    try:
        rows = list(session.scalars(select(Job)))
    finally:
        session.close()

    seen: set[str] = set()
    urls: list[str] = []
    for job in rows:
        if job.parent_id is not None:
            continue                                  # 只看一级站点行
        if not job.link or not job.link.startswith(("http://", "https://")):
            continue
        if not include_todo and job.status != JobStatus.APPLIED:
            continue                                  # 默认只登录「已投」站点
        if platform and platform not in (job.platform or ""):
            continue
        host = urlparse(job.link).netloc.lower()
        if any(host == h or host.endswith("." + h) for h in SKIP_HOSTS):
            continue
        if host in seen:
            continue
        seen.add(host)
        urls.append(job.link)
    return urls


def main() -> None:
    parser = argparse.ArgumentParser(description="招聘站点登录助手（专用浏览器档案）")
    parser.add_argument("--platform", default="", help="只打开该系统的站点（如：北森）")
    parser.add_argument("--all-statuses", action="store_true", help="连『待投』的站点也打开")
    parser.add_argument("--dry-run", action="store_true", help="只列清单，不开浏览器")
    args = parser.parse_args()

    urls = collect_sites(args.platform or None, args.all_statuses)
    if not urls:
        print("没有找到可登录的站点（检查筛选条件或投递记录）")
        return
    print(f"共 {len(urls)} 个站点：")
    for u in urls:
        print("  -", u)
    if args.dry_run:
        return

    from playwright.sync_api import sync_playwright

    profile_dir = ROOT / "data" / "browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(profile_dir), channel="chrome", headless=False,
            viewport={"width": 1360, "height": 900},
        )
        try:
            ok = 0
            for i, url in enumerate(urls):
                page = ctx.pages[0] if i == 0 and ctx.pages else ctx.new_page()
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    ok += 1
                except Exception as e:  # noqa: BLE001
                    print(f"  ! 打开失败：{url}（{type(e).__name__}）")
            print(f"\n已打开 {ok}/{len(urls)} 个站点，请逐个登录（扫码/短信均可）。")
            print("全部登录完成后：回到本窗口按回车结束（或先关闭浏览器窗口再回车）。")
            try:
                input()
            except EOFError:
                pass
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
    print("登录态已保存在 data/browser_profile（下次同步直接复用）。")


if __name__ == "__main__":
    main()
