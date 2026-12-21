"""低价值数据清理（执行 docs/数据筛选规范.md 的删除动作）。

用法（在项目根目录下运行）：
    python -m src.ai.cleaner           # 预览：统计将被删除的条目（不删任何东西）
    python -m src.ai.cleaner --apply   # 执行删除（不可恢复；数据可重新抓取）

说明：只有已被 AI 明确标记为无价值（is_valuable=0）的数据会被删除；
未打标的数据默认有价值，不受影响。
"""
from __future__ import annotations

import argparse

from src.config import get as cfg
from src.store.db import (
    count_valueless, create_tables, delete_valueless, make_engine, make_session_factory,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="低价值数据清理（数据筛选规范）")
    parser.add_argument("--apply", action="store_true", help="执行删除（默认只预览）")
    args = parser.parse_args()

    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    create_tables(engine)
    session = make_session_factory(engine)()
    try:
        counts = count_valueless(session)
        print(f"标记为无价值：帖子 {counts['posts']} 条，评论 {counts['comments']} 条")
        if not args.apply:
            print("（预览模式，未删除；加 --apply 执行删除）")
            return
        deleted = delete_valueless(session)
        print(f"已删除：帖子 {deleted['posts']} 条，评论 {deleted['comments']} 条")
    finally:
        session.close()


if __name__ == "__main__":
    main()
