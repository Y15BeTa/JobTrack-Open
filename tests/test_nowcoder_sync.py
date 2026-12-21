"""牛客同步 + 多来源合并测试（offline）。

覆盖 FR-006：牛客渠道导入、多来源合并的基础层逻辑
（同一岗位来自多个渠道 → 合并成一行，来源汇总展示、可分别筛选）。
"""
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from src.scheduler import nowcoder_sync
from src.store.db import (
    Base, count_aggregated_by_source, list_aggregated_jobs, make_session_factory,
    upsert_aggregated_job,
)
from src.store.models import AggregatedJobSource

pytestmark = pytest.mark.offline


@pytest.fixture()
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    db = make_session_factory(engine)()
    yield db
    db.close()


def test_sync_imports_nowcoder_jobs(session):
    jobs = [{
        "job_id": "467584", "title": "Agent开发", "company": "九方云",
        "city": "上海", "link": "https://www.nowcoder.com/jobs/detail/467584",
        "graduation": "2027届", "education": "", "deliver_end": "2027-01-01",
        "skills": ["Python"], "industry": "互联网综合", "scale": "1000-9999人",
    }, {
        "job_id": "2", "title": "", "company": "无标题公司",   # 标题空 → 跳过
    }]
    stats = nowcoder_sync.sync(
        session, crawl_fn=lambda: {"jobs": jobs, "pages": 1, "total": 2},
        conf={"city": "上海", "recruit_type": 1, "page_size": 20, "max_pages": 0},
        classify_fn=lambda items: {})
    assert stats["fetched"] == 2 and stats["imported"] == 1

    rows = list_aggregated_jobs(session)
    assert len(rows) == 1
    row = rows[0]
    assert row.source == "牛客" and row.source_id == "467584"
    assert row.source_updated                       # 收录时间 = 抓取时间
    assert "届次：2027届" in row.note and "投递截止：2027-01-01" in row.note


def test_multi_source_merge_single_row(session):
    """同一岗位来自飞书 + 牛客 → 合并成一行，两个来源都在（基础层逻辑）。"""
    upsert_aggregated_job(session, company="测试公司", position="算法工程师", city="上海",
                          source="飞书", source_id="recX", source_updated="2026-09-24")
    upsert_aggregated_job(session, company="测试公司", position="算法工程师", city="上海",
                          source="牛客", source_id="467584", source_updated="2026-09-26 04:10")

    rows = list_aggregated_jobs(session)
    assert len(rows) == 1
    row = rows[0]
    assert row.source == "牛客、飞书"                  # 汇总（排序后）
    assert row.source_updated == "2026-09-26 04:10"  # 取最新时间
    assert len(list_aggregated_jobs(session, source="飞书")) == 1
    assert len(list_aggregated_jobs(session, source="牛客")) == 1
    assert count_aggregated_by_source(session) == {"飞书": 1, "牛客": 1}

    sources = {(x.source, x.source_id) for x in session.scalars(select(AggregatedJobSource))}
    assert sources == {("飞书", "recX"), ("牛客", "467584")}


def test_sync_ai_biz_types_and_cache(session):
    """AI 企业类型：首次判断并落库/缓存；再次同步直接命中缓存、不再调 AI。"""
    jobs = [
        {"job_id": "1", "title": "岗位A", "company": "九方云", "city": "上海"},
        {"job_id": "2", "title": "岗位B", "company": "测试公司", "city": "上海"},
    ]
    calls = []

    def fake_classify(items):
        calls.append([x["company"] for x in items])
        return {"九方云": "民企", "测试公司": "合资"}     # 合资 → 归一为 外企/合资

    conf = {"city": "上海", "recruit_type": 1, "page_size": 20, "max_pages": 0,
            "ai_biz_type": True}
    crawl_fn = lambda: {"jobs": jobs, "pages": 1, "total": 2}  # noqa: E731
    stats = nowcoder_sync.sync(session, crawl_fn=crawl_fn, conf=conf,
                               classify_fn=fake_classify)
    assert stats["ai_new"] == 2 and len(calls) == 1

    rows = {r.company: r for r in list_aggregated_jobs(session)}
    assert rows["九方云"].biz_type == "民企"
    assert rows["测试公司"].biz_type == "外企/合资"       # 写入时已归一

    calls.clear()
    stats = nowcoder_sync.sync(session, crawl_fn=crawl_fn, conf=conf,
                               classify_fn=fake_classify)
    assert calls == [] and stats["ai_new"] == 0          # 缓存命中，不再问 AI


def test_company_biz_type_cache_manual_wins(session):
    """缓存读写：空结论也会被缓存；manual 记录不被 AI 覆盖。"""
    from src.store.db import get_company_biz_types, save_company_biz_types

    save_company_biz_types(session, {"A公司": "民企", "B公司": ""}, method="ai")
    cached = get_company_biz_types(session, ["A公司", "B公司", "C公司"])
    assert cached == {"A公司": "民企", "B公司": ""}

    save_company_biz_types(session, {"A公司": "外企"}, method="manual")
    save_company_biz_types(session, {"A公司": "央国企"}, method="ai")
    assert get_company_biz_types(session, ["A公司"])["A公司"] == "外企"
