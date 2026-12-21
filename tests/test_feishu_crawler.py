"""飞书爬虫与同步测试（FR-006，offline）：解码 / 解析 / 过滤 / 导入，全离线。"""
import base64
import datetime as dt
import gzip
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from src.crawler import feishu_crawler as fc
from src.scheduler import feishu_sync
from src.store.db import Base, list_aggregated_jobs, make_session_factory

pytestmark = pytest.mark.offline


def enc(obj) -> str:
    """与抓取接口一致的编码：JSON → gzip → base64。"""
    return base64.b64encode(
        gzip.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
    ).decode("ascii")


def _ms(year: int, month: int, day: int) -> int:
    return int(dt.datetime(year, month, day, 12, 0).timestamp() * 1000)


FIELD_MAP = {
    "fldC": {"name": "公司", "type": 1},
    "fldP": {"name": "招聘岗位", "type": 1},
    "fldCity": {"name": "工作地点", "type": 4, "property": {"options": [
        {"id": "optSH", "name": "上海"},
        {"id": "optSHWH", "name": "上海 武汉"},
        {"id": "optBJ", "name": "北京"},
    ]}},
    "fldB": {"name": "批次", "type": 4, "property": {"options": [
        {"id": "optQ", "name": "秋招"},
        {"id": "optQTQ", "name": "秋招提前批"},
        {"id": "optQZC", "name": "秋招专场"},
    ]}},
    "fldBiz": {"name": "企业类型", "type": 3, "property": {"options": [
        {"id": "optMQ", "name": "民企"},
        {"id": "optWQ", "name": "外企"},
    ]}},
    "fldInd": {"name": "行业类别", "type": 4, "property": {"options": [
        {"id": "optAI", "name": "AI/互联网"},
        {"id": "optZZ", "name": "制造业"},
    ]}},
    "fldG": {"name": "招聘届次", "type": 4, "property": {"options": [
        {"id": "opt27", "name": "2027届"},
    ]}},
    "fldEdu": {"name": "学历要求", "type": 1},
    "fldLink": {"name": "公告链接", "type": 1},
    "fldApply": {"name": "简历投递链接", "type": 1},
    "fldDate": {"name": "更新时间", "type": 5},
}


def _record_map() -> dict:
    return {
        "rec1": {
            "fldC": {"value": [{"type": "text", "text": "测试公司A"}]},
            "fldP": {"value": [{"type": "text", "text": "算法工程师"}]},
            "fldCity": {"value": ["optSH", "optSHWH"]},
            "fldB": {"value": ["optQ", "optQTQ"]},
            "fldG": {"value": ["opt27"]},
            "fldBiz": {"value": "optMQ"},
            "fldInd": {"value": ["optAI"]},
            "fldEdu": {"value": [{"type": "text", "text": "硕士"}]},
            "fldLink": {"value": [{"type": "url", "text": "公告",
                                   "link": "https://example.com/ann/1"}]},
            "fldApply": {"value": [{"type": "url", "text": "投递",
                                    "link": "https://example.com/apply/1"}]},
            "fldDate": {"value": _ms(2026, 9, 20)},
        },
        "rec2": {
            "fldC": {"value": [{"type": "text", "text": "测试公司B"}]},
            "fldP": {"value": [{"type": "text", "text": "运营岗"}]},
            "fldCity": {"value": ["optBJ"]},
            "fldB": {"value": ["optQZC"]},
            # 只有公告链接（href 藏在 link 属性里）→ 回退提取
            "fldLink": {"value": [{"type": "url", "text": "公告",
                                   "link": "https://example.com/ann/2"}]},
        },
        "rec3": {
            "fldC": {"value": [{"type": "text", "text": "测试公司C"}]},
            "fldP": {"value": [{"type": "text", "text": "数据工程师"}]},
            "fldCity": {"value": ["optSHWH"]},
            "fldB": {"value": ["optQ"]},
            "fldBiz": {"value": "optWQ"},
            # 邮箱投递 → mailto
            "fldApply": {"value": [{"type": "text", "text": "投递邮箱："},
                                   {"type": "url", "text": "hr@test.com",
                                    "link": "mailto:hr@test.com"}]},
        },
    }


# ---------- 解码 ----------


def test_decode_payload_roundtrip():
    obj = {"a": 1, "中文": ["x"], "nested": {"k": None}}
    assert fc.decode_payload(enc(obj)) == obj
    assert fc.decode_payload({"已是": "对象"}) == {"已是": "对象"}


def test_decode_payload_invalid():
    with pytest.raises(fc.FeishuCrawlError):
        fc.decode_payload("这不是合法的 base64 gzip 数据 ###")


# ---------- 解析 ----------


def test_parse_rows():
    rows = fc.parse_rows(_record_map(), FIELD_MAP)
    assert len(rows) == 3
    r1 = next(r for r in rows if r["record_id"] == "rec1")
    assert r1["company"] == "测试公司A"
    assert r1["position"] == "算法工程师"
    assert r1["city_names"] == ["上海", "上海 武汉"]
    assert r1["batch_names"] == ["秋招", "秋招提前批"]
    assert r1["grade_names"] == ["2027届"]
    assert r1["biz_type"] == "民企"
    assert r1["industry_names"] == ["AI/互联网"]
    assert r1["education"] == "硕士"
    assert r1["link"] == "https://example.com/apply/1"   # 优先「简历投递链接」+ 从 href 提取
    assert r1["updated"] == "2026-09-20"
    # 只有公告链接 → 回退提取 link 属性里的真实 URL
    r2 = next(r for r in rows if r["record_id"] == "rec2")
    assert r2["link"] == "https://example.com/ann/2" and r2["education"] == ""
    # 邮箱投递 → mailto
    r3 = next(r for r in rows if r["record_id"] == "rec3")
    assert r3["link"] == "mailto:hr@test.com"


def test_read_link_variants():
    """链接字段解析：href 提取 / 占位符丢弃 / 邮箱转 mailto / 回退文本。"""
    assert fc.read_link(
        [{"type": "url", "text": "公告", "link": "https://a.com/x"}]) == "https://a.com/x"
    assert fc.read_link(
        [{"type": "url", "text": "投递", "link": "https://b.com/y"}]) == "https://b.com/y"
    assert fc.read_link(
        [{"text": "投递邮箱："}, {"text": "hr@x.com", "link": "mailto:hr@x.com"}]
    ) == "mailto:hr@x.com"
    assert fc.read_link([{"type": "text", "text": "投递"}]) == ""      # 纯占位符
    assert fc.read_link([{"type": "text", "text": "请到官网投递"}]) == "请到官网投递"
    assert fc.read_link(None) == ""


# ---------- 过滤 ----------


def test_filter_rows_exact_and_contains():
    rows = fc.parse_rows(_record_map(), FIELD_MAP)
    kept = fc.filter_rows(
        rows,
        batches=["秋招", "秋招提前批"], batch_mode="exact",
        cities=["上海"], city_mode="contains",
    )
    ids = {r["record_id"] for r in kept}
    assert ids == {"rec1", "rec3"}          # rec2 是「秋招专场」，精确口径排除
    assert "rec3" in ids                    # 「上海 武汉」长串按"包含"命中

    # contains 口径：秋招专场 也命中
    kept2 = fc.filter_rows(
        rows,
        batches=["秋招", "秋招提前批"], batch_mode="contains",
        cities=["上海"], city_mode="contains",
    )
    assert {r["record_id"] for r in kept2} == {"rec1", "rec3"}


# ---------- 同步导入 ----------


def test_sync_import_and_dedupe():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    session = make_session_factory(engine)()
    rows = fc.parse_rows(_record_map(), FIELD_MAP)
    filters = {"batches": ["秋招", "秋招提前批"], "batch_mode": "exact",
               "cities": ["上海"], "city_mode": "contains"}

    stats = feishu_sync.sync(session, crawl_fn=lambda: rows, filters=filters)
    assert stats == {"fetched": 3, "matched": 2, "imported": 2}

    db_rows = list_aggregated_jobs(session)
    assert len(db_rows) == 2
    assert all(r.source == "飞书" for r in db_rows)
    r1 = next(r for r in db_rows if r.company == "测试公司A")
    assert r1.city == "上海/上海 武汉"
    assert r1.biz_type == "民企" and r1.industry == "AI/互联网"
    assert "2027届" in r1.note and "批次：秋招" in r1.note
    assert r1.source_id == "rec1"
    assert r1.source_updated == "2026-09-20"     # 来源"更新时间"落库
    r3 = next(r for r in db_rows if r.company == "测试公司C")
    assert r3.biz_type == "外企/合资"             # 导入时按别名归并（外企 → 外企/合资）

    # 人工改过的备注：重复同步时不覆盖（keep_note_if_exists）
    r1.note = "内推码：ABC123"
    session.commit()
    feishu_sync.sync(session, crawl_fn=lambda: rows, filters=filters)
    assert len(list_aggregated_jobs(session)) == 2
    assert next(
        r for r in list_aggregated_jobs(session) if r.company == "测试公司A"
    ).note == "内推码：ABC123"
    session.close()


def test_sync_dry_run_writes_nothing():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    session = make_session_factory(engine)()
    rows = fc.parse_rows(_record_map(), FIELD_MAP)
    filters = {"batches": ["秋招", "秋招提前批"], "batch_mode": "exact",
               "cities": ["上海"], "city_mode": "contains"}

    stats = feishu_sync.sync(session, crawl_fn=lambda: rows, filters=filters, dry_run=True)
    assert stats["matched"] == 2 and stats["imported"] == 0
    assert list_aggregated_jobs(session) == []
    session.close()
