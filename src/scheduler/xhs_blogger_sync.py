"""小红书博主监控同步（FR-015）——首次抓历史帖、之后增量抓新帖。

数据源：xiaohongshu-cli 的 search-user / user-posts / read（docs/可行性调查.md 2026-10-06 实测）。
反爬风险与纪律：低频只读（每日一轮 + 页面手动触发）；新帖才抓正文（每博主每轮 ≤ max_details
    条，防批量触发风控）；老帖只顺带刷新点赞数、不重复抓正文；遇验证码/风控立即中止整轮；
    不抓评论（省额度）。

用法（项目根目录下运行）：
    python -m src.scheduler.xhs_blogger_sync                # 同步全部启用的博主
    python -m src.scheduler.xhs_blogger_sync --blogger-id 3 # 只同步指定博主
"""
from __future__ import annotations

import argparse

from sqlalchemy import select

from src.config import get as cfg
from src.crawler import xhs_crawler
from src.store.db import (
    create_tables, list_xhs_bloggers, make_engine, make_session_factory,
    touch_xhs_blogger, upsert_xhs_post,
)
from src.store.models import XhsPost


def sync_blogger(session, blogger, *, max_pages: int = 5, max_details: int = 30,
                 posts_fn=None, detail_fn=None, save_post=None,
                 touch_fn=None) -> dict:
    """同步单个博主：翻页比对 → 新帖抓正文落库、老帖刷新点赞数。

    返回 {"new", "updated", "fetched", "errors", "pages"}；
    可注入假实现（离线测试用）：posts_fn/detail_fn/save_post/touch_fn。
    """
    posts_fn = posts_fn or xhs_crawler.user_posts
    detail_fn = detail_fn or xhs_crawler.fetch_note
    save_post = save_post or upsert_xhs_post
    touch_fn = touch_fn or touch_xhs_blogger

    stats = {"new": 0, "updated": 0, "fetched": 0, "errors": 0, "pages": 0}
    cursor: str | None = None
    nickname = ""
    for _ in range(max(1, max_pages)):
        notes, cursor = posts_fn(blogger.user_id, cursor=cursor)
        stats["pages"] += 1
        for note in notes:
            nickname = note.get("author") or nickname
            existing = session.execute(
                select(XhsPost).where(XhsPost.note_id == note["id"])
            ).scalar_one_or_none()
            if existing:
                # 老帖：顺带刷新点赞数（列表页免费拿到），不抓正文
                if note.get("likes") and note["likes"] != existing.like_count:
                    existing.like_count = note["likes"]
                    stats["updated"] += 1
                continue
            if stats["fetched"] >= max_details:
                continue     # 超出本轮详情上限：留待下一轮（仍未入库）
            detail = detail_fn(note)
            if not detail:
                stats["errors"] += 1
                continue
            save_post(
                session,
                note_id=detail["note_id"],
                title=detail["title"],
                author=detail["author"],
                content=detail["content"],
                link=xhs_crawler.note_url(note),
                keyword="博主监控",
                like_count=detail["like_count"],
                comment_count=detail["comment_count"],
                source="博主",
                blogger_user_id=blogger.user_id,
            )
            stats["fetched"] += 1
            stats["new"] += 1
        session.commit()
        if not cursor:
            break
    touch_fn(session, blogger.id, nickname=nickname)
    return stats


def run_once(factory, *, blogger_id: int | None = None, max_pages: int = 5,
             max_details: int = 30) -> dict:
    """同步全部启用博主（或指定一个），返回汇总统计。

    单博主失败不影响其他博主（NFR-002）；遇风控中止整轮（剩余博主下轮再跑）。
    """
    session = factory()
    total = {"bloggers": 0, "new": 0, "updated": 0, "errors": 0, "aborted_risk": False}
    try:
        targets = [
            b for b in list_xhs_bloggers(session)
            if (blogger_id is None and b.enabled) or b.id == blogger_id
        ]
        if not targets:
            print("[xhs-blogger] 没有需要同步的博主（未添加或全部暂停）", flush=True)
            return total
        for b in targets:
            label = b.nickname or b.red_id or b.user_id
            print(f"[xhs-blogger] 博主「{label}」开始同步…", flush=True)
            try:
                stats = sync_blogger(session, b, max_pages=max_pages,
                                     max_details=max_details)
            except xhs_crawler.XhsRiskControlError as e:
                session.rollback()
                touch_xhs_blogger(session, b.id, error=f"风控中止：{e}")
                total["aborted_risk"] = True
                print(f"[xhs-blogger] ⚠️ 触发风控，已中止整轮（剩余博主下轮再跑）：{e}",
                      flush=True)
                break
            except Exception as e:  # noqa: BLE001 —— 单博主失败不影响其他博主
                session.rollback()
                touch_xhs_blogger(session, b.id, error=f"{type(e).__name__}: {e}")
                total["errors"] += 1
                print(f"[xhs-blogger] 博主「{label}」失败：{type(e).__name__}: {e}",
                      flush=True)
                continue
            total["bloggers"] += 1
            total["new"] += stats["new"]
            total["updated"] += stats["updated"]
            total["errors"] += stats["errors"]
            print(f"[xhs-blogger] 完成：新增 {stats['new']}，点赞刷新 {stats['updated']}，"
                  f"正文失败 {stats['errors']}，翻页 {stats['pages']}", flush=True)
        return total
    finally:
        session.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="小红书博主监控同步（FR-015）")
    parser.add_argument("--blogger-id", type=int, default=None,
                        help="只同步指定博主（数据库 id；默认全部启用的）")
    parser.add_argument("--max-pages", type=int, default=5,
                        help="每博主最多翻页数（默认 5）")
    parser.add_argument("--max-details", type=int, default=30,
                        help="每博主本轮最多抓几条新帖正文（默认 30）")
    args = parser.parse_args()

    try:
        xhs_crawler.get_tool_exe()
    except xhs_crawler.XhsCrawlError as e:
        print(f"[xhs-blogger] {e}")
        print("[xhs-blogger] 提示：请先在 config.local.yaml 配置 sources.xiaohongshu 段。")
        return

    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    create_tables(engine)
    factory = make_session_factory(engine)

    stats = run_once(factory, blogger_id=args.blogger_id,
                     max_pages=args.max_pages, max_details=args.max_details)
    summary = (f"[xhs-blogger] 本轮完成：博主 {stats['bloggers']} 个，新增帖 {stats['new']}，"
               f"点赞刷新 {stats['updated']}，失败 {stats['errors']}")
    if stats["aborted_risk"]:
        summary += "（⚠️ 因风控中止，请检查账号后下次再跑）"
    print(summary, flush=True)


if __name__ == "__main__":
    main()
