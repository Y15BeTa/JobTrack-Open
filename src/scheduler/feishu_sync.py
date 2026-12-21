"""飞书汇总表同步（FR-006 飞书渠道）——拉取 → 过滤 → 导入「汇总招聘」。

用法（在项目根目录下运行）：
    python -m src.scheduler.feishu_sync --dry-run   # 只统计匹配数，不写库
    python -m src.scheduler.feishu_sync             # 正式导入（自动去重合并）
    python -m src.scheduler.feishu_sync --limit 500 # 调试：只取前 500 条记录

配置（config 的 sources.aggregators.feishu）：
    host / base_token / table_id / view_id / filters（batches、batch_mode、cities、city_mode）
会话：data/feishu_cookies.json（匿名，过期时运行 tools/feishu_refresh_session.py）
"""
from __future__ import annotations

import argparse

from src.config import get as cfg
from src.crawler import feishu_crawler
from src.store.workspace import source_summary
from src.store.db import (
    create_tables, make_engine, make_session_factory, normalize_biz_type,
    upsert_aggregated_job,
)


def _feishu_conf() -> dict:
    """读取并校验飞书配置。"""
    conf = cfg("sources", "aggregators", "feishu", default={}) or {}
    missing = [k for k in ("host", "base_token", "table_id", "view_id") if not conf.get(k)]
    if missing:
        raise feishu_crawler.FeishuCrawlError(
            f"飞书配置缺失：{', '.join(missing)}（见 config.local.yaml 的 sources.aggregators.feishu）"
        )
    return conf


def _filters_of(conf: dict) -> dict:
    """把配置里的 filters 段整理成 filter_rows 的参数。"""
    f = conf.get("filters") or {}
    return {
        "batches": [str(x) for x in (f.get("batches") or [])],
        "batch_mode": str(f.get("batch_mode") or "exact"),
        "cities": [str(x) for x in (f.get("cities") or [])],
        "city_mode": str(f.get("city_mode") or "contains"),
    }


def import_rows(session, rows: list[dict], *, source: str = "飞书", changes=None) -> int:
    """把解析行导入汇总招聘（按 公司+岗位+城市 去重合并），返回导入条数。"""
    count = 0
    for r in rows:
        if not r.get("company"):
            continue
        fields = {"batch": "/".join(r.get("batch_names") or []),
                  "cohort": "/".join(r.get("grade_names") or []),
                  "education": r.get("education") or "", "deadline": r.get("deadline") or ""}
        upsert_aggregated_job(
            session,
            company=r["company"],
            position=r.get("position") or "",
            city="/".join(r.get("city_names") or []),
            salary="",
            biz_type=normalize_biz_type(r.get("biz_type") or ""),
            industry="/".join(r.get("industry_names") or []),
            link=r.get("link") or "",
            source=source,
            source_id=r.get("record_id") or "",
            source_updated=r.get("updated") or "",
            note=source_summary(fields), source_details=fields, changes=changes,
            keep_note_if_exists=True,   # 不覆盖人工备注（内推码等）
        )
        count += 1
    return count


def sync(session, *, crawl_fn=None, filters: dict | None = None,
         dry_run: bool = False, changes=None, limit: int | None = None) -> dict:
    """拉取 → 过滤 → 导入；crawl_fn / filters 可注入（离线测试用）。"""
    if crawl_fn is None:
        conf = _feishu_conf()
        filters = filters or _filters_of(conf)
        crawl_fn = lambda: feishu_crawler.fetch_rows(  # noqa: E731
            host=conf["host"], base_token=conf["base_token"],
            table_id=conf["table_id"], view_id=conf["view_id"], limit=limit,
        )
    rows = [r for r in crawl_fn() if r.get("company")]
    kept = feishu_crawler.filter_rows(rows, **(filters or {
        "batches": [], "batch_mode": "exact", "cities": [], "city_mode": "contains",
    }))
    stats = {"fetched": len(rows), "matched": len(kept), "imported": 0}
    if not dry_run:
        stats["imported"] = import_rows(session, kept, changes=changes)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="飞书汇总表同步（FR-006 飞书渠道）")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    parser.add_argument("--limit", type=int, default=None, help="调试：只取前 N 条记录")
    args = parser.parse_args()

    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    create_tables(engine)  # 幂等：确保新表/新列存在，独立运行时也能用
    session = make_session_factory(engine)()
    try:
        stats = sync(session, dry_run=args.dry_run, limit=args.limit)
    except feishu_crawler.FeishuCrawlError as e:
        print(f"[feishu] 失败：{e}")
        raise SystemExit(1)
    finally:
        session.close()

    tail = "（dry-run 未写库）" if args.dry_run else f"导入 {stats['imported']} 条"
    print(f"[feishu] 拉取 {stats['fetched']} 条 → 匹配 {stats['matched']} 条 → {tail}")


if __name__ == "__main__":
    main()
