"""自动打标守护（FR-008）：定期检查 pending 帖子并自动打标。

用法（在项目根目录下运行）：
    python -m src.scheduler.auto_tagger          # 单次：打完当前 pending 就退出
    python -m src.scheduler.auto_tagger --watch  # 常驻：按配置间隔循环检查

开关与间隔见 config 的 ai 段：
    ai.auto_enrich                # false 时本守护直接退出
    ai.auto_tag_interval_minutes  # 检查间隔（分钟，默认 10）

说明：只处理 pending（新抓取的）帖子；失败的留给手动 `python -m src.ai.tagger` 重跑，
避免失败任务在守护里反复消耗。
"""
from __future__ import annotations

import argparse
import time

from src.ai.labeler import resolve_api_key
from src.ai.tagger import run_pending
from src.config import get as cfg
from src.store.db import make_engine, make_session_factory


def run_once(factory) -> dict:
    """执行一轮打标（只处理 pending）。"""
    session = factory()
    try:
        return run_pending(session, statuses=("pending",))
    finally:
        session.close()


def watch(factory, interval_minutes: int) -> None:
    """常驻循环：每 interval_minutes 分钟检查一轮。"""
    interval_s = max(60, interval_minutes * 60)
    print(f"[auto-tagger] 已启动：每 {interval_minutes} 分钟检查一次待打标帖子（Ctrl+C 退出）", flush=True)
    while True:
        try:
            stats = run_once(factory)
            if stats["total"]:
                print(f"[auto-tagger] 本轮：处理 {stats['total']} 条，成功 {stats['ok']}，失败 {stats['failed']}", flush=True)
        except Exception as e:  # noqa: BLE001 —— 守护进程不允许因单轮异常退出
            print(f"[auto-tagger] 本轮异常（忽略并继续）: {type(e).__name__} {e}", flush=True)
        time.sleep(interval_s)


def main() -> None:
    parser = argparse.ArgumentParser(description="自动打标守护（FR-008）")
    parser.add_argument("--watch", action="store_true", help="常驻循环（默认只跑一轮）")
    parser.add_argument("--interval", type=int, default=None, help="覆盖检查间隔（分钟）")
    args = parser.parse_args()

    if not cfg("ai", "auto_enrich", default=False):
        print("[auto-tagger] 已在 config 中关闭（ai.auto_enrich = false），退出。")
        return
    if not resolve_api_key():
        print("[auto-tagger] 未配置 API key，退出。")
        return

    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    factory = make_session_factory(engine)
    interval = args.interval or int(cfg("ai", "auto_tag_interval_minutes", default=10) or 10)

    if args.watch:
        watch(factory, interval)
    else:
        stats = run_once(factory)
        print(f"完成：处理 {stats['total']} 条，成功 {stats['ok']}，失败 {stats['failed']}")


if __name__ == "__main__":
    main()
