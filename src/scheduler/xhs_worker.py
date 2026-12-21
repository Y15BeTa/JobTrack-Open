"""抓取任务队列工人（FR-012）——执行网页提交的小红书抓取任务。

用法（在项目根目录下运行）：
    python -m src.scheduler.xhs_worker           # 单次：处理完当前 pending 任务后退出
    python -m src.scheduler.xhs_worker --watch   # 常驻：按间隔轮询任务队列

流程：原子领取一条任务 → 搜索（取 Top N）→ 逐条抓正文/评论 → 去重落库 → 标记 done/failed。
打标：本工人不调 LLM——新抓的帖子由 auto_tagger 守护按 config 间隔自动打标（FR-008）。
健壮性：单任务失败不影响后续（NFR-002）；启动时清理遗留任务（startup_cleanup）；
        遇验证码/风控立即停止本轮（任务保持排队，保护账号）。

配置（sources.xiaohongshu）：
    tool_exe                # xhs.exe 路径（未配置时工人拒绝启动）
    worker_interval_seconds # 轮询间隔（秒，默认 15）
"""
from __future__ import annotations

import argparse
import time

from src.config import get as cfg
from src.crawler import xhs_crawler
from src.store.db import (
    claim_next_crawl_task, finish_crawl_task, make_engine, make_session_factory,
    reset_running_crawl_tasks, save_comments, upsert_xhs_post,
)


def run_task(session, task, *, search_fn=None, note_fn=None, comments_fn=None,
             save_post=None, save_comments_fn=None) -> dict:
    """执行一条抓取任务，返回统计 {posts, comments, errors}。

    爬取与落库函数均可注入（离线测试用假实现，生产用真实实现）。
    """
    search_fn = search_fn or xhs_crawler.search_notes
    note_fn = note_fn or xhs_crawler.fetch_note
    comments_fn = comments_fn or xhs_crawler.fetch_comments
    save_post = save_post or upsert_xhs_post
    save_comments_fn = save_comments_fn or save_comments

    notes = search_fn(task.keyword, sort=task.sort, limit=task.limit)
    stats = {"posts": 0, "comments": 0, "errors": 0}
    print(f"  搜索到 {len(notes)} 条帖子，开始逐条抓取", flush=True)
    for i, note in enumerate(notes, 1):
        title = (note.get("title") or "").strip()[:26]
        print(f"  [{i}/{len(notes)}] 赞{note.get('likes', 0)} 《{title}》", flush=True)
        detail = note_fn(note)
        if not detail:
            stats["errors"] += 1
            print("      正文抓取失败（跳过此条）", flush=True)
            continue
        save_post(
            session,
            note_id=detail["note_id"],
            title=detail["title"],
            author=detail["author"],
            content=detail["content"],
            link=xhs_crawler.note_url(note),
            keyword=task.keyword,
            like_count=detail["like_count"],
            comment_count=detail["comment_count"],
        )
        stats["posts"] += 1
        if task.fetch_comments:
            comments = comments_fn(note)
            added = save_comments_fn(session, note_id=detail["note_id"], comments=comments)
            stats["comments"] += added
    return stats


def startup_cleanup(factory) -> int:
    """工人进程启动时调用一次：把上次异常中断遗留的 running 任务标记为 failed。

    只应在启动时调用（不再每轮执行），避免误伤其他工人正在执行的任务。
    """
    session = factory()
    try:
        return reset_running_crawl_tasks(session)
    finally:
        session.close()


def run_once(factory, *, search_fn=None, note_fn=None, comments_fn=None) -> dict:
    """处理当前全部 pending 任务（逐条执行），返回 {done, failed, aborted_risk}。

    任务领取是原子操作（多工人并发安全）；遇验证码/风控立即停止本轮。
    """
    session = factory()
    try:
        stats = {"done": 0, "failed": 0, "aborted_risk": False}
        while True:
            task = claim_next_crawl_task(session)
            if not task:
                break
            print(f"[xhs-worker] 任务 #{task.id}：关键词「{task.keyword}」 "
                  f"Top {task.limit}（{task.sort}）", flush=True)
            try:
                result = run_task(session, task, search_fn=search_fn,
                                  note_fn=note_fn, comments_fn=comments_fn)
                message = (f"完成：帖子 {result['posts']} 条（新增/更新），"
                           f"评论新增 {result['comments']} 条")
                if result["errors"]:
                    message += f"，{result['errors']} 条正文抓取失败"
                finish_crawl_task(session, task.id, status="done", message=message,
                                  posts_added=result["posts"],
                                  comments_added=result["comments"])
                stats["done"] += 1
                print(f"[xhs-worker] 任务 #{task.id} 完成：{message}", flush=True)
            except xhs_crawler.XhsRiskControlError as e:
                # 风控：标记本条失败并立即停止本轮，剩余任务保持排队
                session.rollback()
                finish_crawl_task(session, task.id, status="failed",
                                  message=f"风控中止：{e}")
                stats["failed"] += 1
                stats["aborted_risk"] = True
                print(f"[xhs-worker] ⚠️ 触发风控，已停止本轮（剩余任务保持排队）：{e}", flush=True)
                break
            except Exception as e:  # noqa: BLE001 —— 单任务失败不影响后续任务
                session.rollback()   # 清除失败事务，保证后续 finish 能正常提交
                finish_crawl_task(session, task.id, status="failed",
                                  message=f"失败：{type(e).__name__}: {e}")
                stats["failed"] += 1
                print(f"[xhs-worker] 任务 #{task.id} 失败：{type(e).__name__}: {e}", flush=True)
        return stats
    finally:
        session.close()


def watch(factory, interval_s: int) -> None:
    """常驻循环：每 interval_s 秒检查一次任务队列。"""
    interval_s = max(5, interval_s)
    print(f"[xhs-worker] 已启动：每 {interval_s} 秒检查一次抓取任务（Ctrl+C 退出）", flush=True)
    while True:
        try:
            stats = run_once(factory)
            if stats["done"] or stats["failed"]:
                print(f"[xhs-worker] 本轮：完成 {stats['done']}，失败 {stats['failed']}", flush=True)
            if stats.get("aborted_risk"):
                print("[xhs-worker] ⚠️ 本轮因风控中止；请检查账号后再继续（任务仍在队列）", flush=True)
        except Exception as e:  # noqa: BLE001 —— 守护进程不允许因单轮异常退出
            print(f"[xhs-worker] 本轮异常（忽略并继续）: {type(e).__name__} {e}", flush=True)
        time.sleep(interval_s)


def main() -> None:
    parser = argparse.ArgumentParser(description="小红书抓取任务队列工人（FR-012）")
    parser.add_argument("--watch", action="store_true", help="常驻轮询（默认只跑一轮）")
    parser.add_argument("--interval", type=int, default=None, help="轮询间隔（秒）")
    args = parser.parse_args()

    try:
        xhs_crawler.get_tool_exe()
    except xhs_crawler.XhsCrawlError as e:
        print(f"[xhs-worker] {e}")
        print("[xhs-worker] 提示：请先在 config.local.yaml 配置 sources.xiaohongshu 段。")
        return

    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    factory = make_session_factory(engine)
    interval = args.interval or int(
        cfg("sources", "xiaohongshu", "worker_interval_seconds", default=15) or 15
    )

    reset_count = startup_cleanup(factory)  # 启动时清理上次中断遗留
    if reset_count:
        print(f"[xhs-worker] 启动清理：{reset_count} 个中断任务已标记失败", flush=True)

    if args.watch:
        watch(factory, interval)
    else:
        stats = run_once(factory)
        print(f"完成：成功 {stats['done']}，失败 {stats['failed']}")


if __name__ == "__main__":
    main()
