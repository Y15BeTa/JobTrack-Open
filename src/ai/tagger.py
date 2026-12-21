"""批量打标运行器（FR-008）——为待打标的帖子调用 AI 并落库。

用法（在项目根目录下运行）：
    python -m src.ai.tagger            # 打标所有 pending/failed 的帖子
    python -m src.ai.tagger --limit 5  # 只打前 5 条（控制成本）
    python -m src.ai.tagger --redo     # 全部重打（忽略已有结果）

对应需求 FR-008：打标结果落库、失败有日志与重试、成本受控（可限量）。
"""
from __future__ import annotations

import argparse
import json

from src.ai.labeler import (
    COMMENTS_BATCH_SIZE, TAG_CATEGORIES, label_comments_batch, label_post, resolve_api_key,
)
from src.config import get as cfg
from src.store.db import (
    list_comments_for_notes, list_pending_comments, list_xhs_posts, make_engine,
    make_session_factory, update_comment_label, update_xhs_tags,
)


def select_posts(posts, *, redo: bool = False, statuses=("pending", "failed")):
    """选出需要打标的帖子：默认 pending/failed，redo 时全选。"""
    if redo:
        return list(posts)
    return [p for p in posts if p.label_status in statuses]


def label_pending_comments(session, *, batch_size: int = COMMENTS_BATCH_SIZE,
                           label_fn=None, limit: int | None = None) -> dict:
    """批量为待打标评论打标（按批调用 LLM，控制成本），返回统计。

    limit 限制本次最多处理的评论条数（与帖子 limit 配套控制成本）。
    """
    label_fn = label_fn or label_comments_batch
    comments = list_pending_comments(session, limit=limit)
    stats = {"comments_total": len(comments), "comments_ok": 0, "comments_failed": 0}
    for i in range(0, len(comments), batch_size):
        batch = comments[i:i + batch_size]
        payload = [{"author": c.author, "content": c.content} for c in batch]
        result = label_fn(payload)
        if result is None:
            for c in batch:
                update_comment_label(session, c.id, tags=c.tags, label_status="failed")
            stats["comments_failed"] += len(batch)
            continue
        for idx, c in enumerate(batch, 1):
            labeled = result.get(idx)
            if not labeled:
                update_comment_label(session, c.id, tags=c.tags, label_status="failed")
                stats["comments_failed"] += 1
                continue
            update_comment_label(
                session, c.id,
                tags=json.dumps(labeled, ensure_ascii=False),
                label_status="done",
                valuable=labeled.get("valuable", True),
                value_reason=labeled.get("value_reason", ""),
            )
            stats["comments_ok"] += 1
    if comments:
        print(f"[tagger] 评论打标：共 {len(comments)} 条，成功 {stats['comments_ok']}，失败 {stats['comments_failed']}", flush=True)
    return stats


def run_pending(session, *, limit: int | None = None, redo: bool = False,
                max_comments: int = 5, label_fn=None, comment_label_fn=None,
                statuses=("pending", "failed")) -> dict:
    """为帖子与评论批量打标，返回统计。

    limit 同时限制帖子与评论的处理条数（控制成本）。
    label_fn / comment_label_fn 可注入（默认调真实 LLM），便于离线测试与替换实现。
    """
    label_fn = label_fn or label_post
    posts = select_posts(list_xhs_posts(session), redo=redo, statuses=statuses)
    if limit:
        posts = posts[:limit]
    stats = {"total": len(posts), "ok": 0, "failed": 0}
    if posts:
        comments_map = list_comments_for_notes(session, [p.note_id for p in posts])
        for i, p in enumerate(posts, 1):
            top_comments = [c.content for c in comments_map.get(p.note_id, [])[:max_comments]]
            print(f"[{i}/{len(posts)}] 《{p.title[:24]}》 赞{p.like_count} 评论节选{len(top_comments)}条 ...", flush=True)
            labeled = label_fn(p.title, p.content, top_comments)
            if labeled is None:
                update_xhs_tags(session, p.id, tags=p.tags, summary=p.summary, label_status="failed")
                stats["failed"] += 1
                print("      -> 失败（已标记 failed，可稍后重跑）", flush=True)
                continue
            update_xhs_tags(
                session, p.id,
                tags=json.dumps(labeled, ensure_ascii=False),
                summary=labeled.get("summary", ""),
                label_status="done",
                valuable=labeled.get("valuable", True),
                value_reason=labeled.get("value_reason", ""),
            )
            stats["ok"] += 1
            tags_preview = " / ".join(
                f"{TAG_CATEGORIES[k]}:{','.join(v)}"
                for k, v in labeled.items() if k in TAG_CATEGORIES and v
            )
            flag = "" if labeled.get("valuable", True) else "  [无价值: " + labeled.get("value_reason", "")[:24] + "]"
            print(f"      -> OK  {tags_preview[:70]}{flag}", flush=True)
    else:
        print("没有需要打标的帖子。")

    stats.update(label_pending_comments(session, label_fn=comment_label_fn, limit=limit))
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="为小红书帖子批量打标（FR-008）")
    parser.add_argument("--limit", type=int, default=None, help="最多打标几条帖子（评论同样限制该数量）")
    parser.add_argument("--redo", action="store_true", help="忽略已有结果，全部重打")
    args = parser.parse_args()

    if not resolve_api_key():
        print("错误：未配置 DeepSeek API key。")
        print("  方式一：设置环境变量 DEEPSEEK_API_KEY")
        print("  方式二：在 config.local.yaml 的 ai.api_key 填入")
        raise SystemExit(1)

    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    session = make_session_factory(engine)()
    try:
        stats = run_pending(session, limit=args.limit, redo=args.redo)
    finally:
        session.close()
    print(f"\n完成：帖子 {stats['total']}（成功 {stats['ok']}，失败 {stats['failed']}）；"
          f"评论 {stats['comments_total']}（成功 {stats['comments_ok']}，失败 {stats['comments_failed']}）")


if __name__ == "__main__":
    main()
