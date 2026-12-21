"""牛客职位同步（FR-006 牛客渠道）——拉取 → 导入「汇总招聘」。

用法（在项目根目录下运行）：
    python -m src.scheduler.nowcoder_sync --dry-run    # 只统计，不写库
    python -m src.scheduler.nowcoder_sync              # 全量抓取并导入
    python -m src.scheduler.nowcoder_sync --max-pages 2  # 调试：只抓前 2 页

配置（config 的 sources.aggregators.nowcoder）：
    enabled / city / recruit_type / page_size / max_pages（0=全量）/ ai_biz_type
收录时间：按用户口径使用「抓取时间」（source_updated）。
企业类型：牛客无此字段 → AI 兜底判断（有把握才填；结果缓存于 company_biz_types 表）。
"""
from __future__ import annotations

import argparse
from datetime import datetime

from src.ai import biz_classifier
from src.config import get as cfg
from src.crawler import nowcoder_crawler
from src.store.db import (
    create_tables, get_company_biz_types, make_engine, make_session_factory,
    normalize_biz_type, save_company_biz_types, upsert_aggregated_job,
)


def _conf() -> dict:
    """读取牛客抓取配置（带默认值）。"""
    conf = cfg("sources", "aggregators", "nowcoder", default={}) or {}
    return {
        "city": str(conf.get("city") or ""),
        "recruit_type": int(conf.get("recruit_type") or 1),
        "page_size": int(conf.get("page_size") or 20),
        "max_pages": int(conf.get("max_pages") or 0),
        "ai_biz_type": bool(conf.get("ai_biz_type", False)),
    }


def import_jobs(session, jobs: list[dict], *, source: str = "牛客",
                crawl_time: str = "", biz_types: dict[str, str] | None = None) -> int:
    """把解析后的职位导入汇总招聘（按 公司+岗位+城市 去重合并），返回条数。"""
    biz_map = biz_types or {}
    count = 0
    for job in jobs:
        if not (job.get("company") and job.get("title")):
            continue
        note_parts = []
        if job.get("graduation"):
            note_parts.append("届次：" + job["graduation"])
        if job.get("education"):
            note_parts.append("学历：" + job["education"])
        if job.get("deliver_end"):
            note_parts.append("投递截止：" + job["deliver_end"])
        if job.get("skills"):
            note_parts.append("技能：" + "/".join(job["skills"][:6]))
        if job.get("scale"):
            note_parts.append("规模：" + job["scale"])
        upsert_aggregated_job(
            session,
            company=job["company"],
            position=job["title"],
            city=job.get("city") or "",
            salary="",
            biz_type=normalize_biz_type(biz_map.get(job["company"] or "", "")),
            industry=job.get("industry") or "",
            link=job.get("link") or "",
            source=source,
            source_id=str(job.get("job_id") or ""),
            source_updated=crawl_time,
            note="；".join(note_parts),
            keep_note_if_exists=True,
        )
        count += 1
    return count


def resolve_biz_types(session, jobs: list[dict], *,
                      classify_fn=None) -> tuple[dict[str, str], int]:
    """解析本次抓取公司的企业类型：先查缓存，未缓存的批量交给 AI。

    返回 (公司→类型 映射, 本次新询问的公司数)；空串=已询问但不确定（不再重复问）。
    """
    items: list[dict] = []
    seen: set[str] = set()
    for job in jobs:
        name = (job.get("company") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        items.append({"company": name, "industry": job.get("industry") or "",
                      "scale": job.get("scale") or ""})
    if not items:
        return {}, 0
    cached = get_company_biz_types(session, [x["company"] for x in items])
    todo = [x for x in items if x["company"] not in cached]
    if not todo:
        return cached, 0
    classify_fn = classify_fn or biz_classifier.classify_companies
    classified = classify_fn(todo) or {}
    if classified:
        save_company_biz_types(session, classified, method="ai")
        cached.update(classified)
    return cached, len(todo)


def sync(session, *, crawl_fn=None, conf: dict | None = None, dry_run: bool = False,
         classify_fn=None) -> dict:
    """抓取 → （AI 兜底企业类型）→ 导入；crawl_fn / conf / classify_fn 可注入。"""
    conf = conf or _conf()
    if crawl_fn is None:
        crawl_fn = lambda: nowcoder_crawler.crawl_jobs(  # noqa: E731
            city=conf["city"], recruit_type=conf["recruit_type"],
            page_size=conf["page_size"], max_pages=conf["max_pages"])
    result = crawl_fn()
    jobs = result.get("jobs") or []
    imported = 0
    ai_new = 0
    if not dry_run:
        crawl_time = datetime.now().strftime("%Y-%m-%d %H:%M")
        biz_map: dict[str, str] = {}
        if conf.get("ai_biz_type", False):
            biz_map, ai_new = resolve_biz_types(session, jobs, classify_fn=classify_fn)
        imported = import_jobs(session, jobs, crawl_time=crawl_time, biz_types=biz_map)
    return {
        "fetched": len(jobs), "matched": len(jobs), "imported": imported,
        "pages": result.get("pages", 0), "total": result.get("total", 0),
        "ai_new": ai_new,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="牛客职位同步（FR-006 牛客渠道）")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    parser.add_argument("--max-pages", type=int, default=None, help="调试：最多抓前 N 页")
    parser.add_argument("--no-ai", action="store_true", help="不做 AI 企业类型判断")
    args = parser.parse_args()

    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    create_tables(engine)  # 幂等：确保新表/新列存在，独立运行时也能用
    session = make_session_factory(engine)()
    try:
        conf = _conf()
        if args.max_pages is not None:
            conf["max_pages"] = args.max_pages
        if args.no_ai:
            conf["ai_biz_type"] = False
        stats = sync(session, conf=conf, dry_run=args.dry_run)
    except nowcoder_crawler.NowcoderCrawlError as e:
        print(f"[nowcoder] 失败：{e}")
        raise SystemExit(1)
    finally:
        session.close()

    tail = "（dry-run 未写库）" if args.dry_run else f"导入 {stats['imported']} 条"
    ai_info = f"，AI 新判断 {stats['ai_new']} 家" if stats.get("ai_new") else ""
    print(f"[nowcoder] 抓取 {stats['pages']} 页 / {stats['fetched']} 条"
          f"（源站共 {stats['total']} 条）{ai_info} → {tail}")


if __name__ == "__main__":
    main()
