"""pytest 测试 —— 投递跟踪数据层与状态枚举（offline：不联网、确定性）。

覆盖 requirements.yaml：REQ-JOB-FR-002（投递记录管理）、INV-001（唯一id+时间戳）。
运行：pytest tests/ -m offline
"""
from datetime import date, datetime

import pytest

from src.store.db import (
    create_tables, make_engine, make_session_factory, create_job, list_jobs, delete_job,
    update_job_status,
    upsert_aggregated_job, list_aggregated_jobs, count_aggregated_by_source,
    count_aggregated_by, count_industry_tokens, split_industry,
    normalize_biz_type, count_biz_types,
    delete_aggregated_job,
    save_comments, list_comments_for_notes,
    upsert_xhs_post, list_xhs_posts, update_xhs_tags, update_comment_label,
    count_valueless, delete_valueless, ensure_columns,
)
from src.store.models import AggregatedJob, JobStatus

pytestmark = pytest.mark.offline


@pytest.fixture()
def session():
    """每个测试用独立的内存 SQLite，不污染真实 data/。"""
    engine = make_engine("sqlite:///:memory:")
    create_tables(engine)
    Session = make_session_factory(engine)
    db = Session()
    try:
        yield db
    finally:
        db.close()


# ---------- FR-002：投递记录管理 ----------


def test_create_job_returns_row_with_id(session):
    """新增投递后能拿到带自增 id 的记录。"""
    job = create_job(session, company="小米", position="AI应用开发", date=date(2026, 9, 23))
    assert job.id is not None
    assert job.company == "小米"
    assert job.position == "AI应用开发"


def test_create_job_uses_todo_status_by_default(session):
    """未指定状态时默认为"待投"。"""
    job = create_job(session, company="A", position="B", date=date(2026, 9, 23))
    assert job.status == JobStatus.TODO


def test_create_job_all_fields(session):
    """七个字段都能写入并读回。"""
    job = create_job(
        session, company="联影医疗", position="算法工程师", date=date(2026, 9, 22),
        platform="牛客", status=JobStatus.INTERVIEW, link="https://x", note="二面",
    )
    assert job.platform == "牛客"
    assert job.status == JobStatus.INTERVIEW
    assert job.link == "https://x"
    assert job.note == "二面"


def test_list_jobs_ordered_and_full(session):
    """能列出全部投递记录。"""
    create_job(session, company="小米", position="A", date=date(2026, 9, 23))
    create_job(session, company="联影", position="B", date=date(2026, 9, 22))
    jobs = list_jobs(session)
    assert len(jobs) == 2


def test_delete_job(session):
    """删除投递后列表不再包含它，返回 True。"""
    job = create_job(session, company="小米", position="A", date=date(2026, 9, 23))
    assert len(list_jobs(session)) == 1
    assert delete_job(session, job.id) is True
    assert len(list_jobs(session)) == 0


def test_delete_job_cascades_children(session):
    """删除一级行时级联删除其二级岗位行。"""
    parent = create_job(session, company="联影", position="", date=date(2026, 9, 27))
    create_job(session, company="联影", position="算法", date=date(2026, 9, 27),
               parent_id=parent.id)
    assert delete_job(session, parent.id) is True
    assert list_jobs(session) == []


def test_create_job_with_parent_link(session):
    """二级岗位行：parent_id 指向一级行。"""
    parent = create_job(session, company="国聘", position="", date=date(2026, 9, 27))
    child = create_job(session, company="中远海运", position="数据分析",
                       date=date(2026, 9, 27), parent_id=parent.id)
    assert child.parent_id == parent.id
    assert parent.parent_id is None


def test_delete_nonexistent_returns_false(session):
    """删除不存在的 id 返回 False 且不报错。"""
    assert delete_job(session, 9999) is False


# ---------- INV-001：唯一 id + 创建时间戳 ----------


def test_created_at_is_set(session):
    """新记录应带创建时间戳。"""
    job = create_job(session, company="小米", position="A", date=date(2026, 9, 23))
    assert job.created_at is not None


# ---------- 状态枚举完整性 ----------


def test_status_enum_all_expected_values():
    """状态枚举包含 FR-002 约定的全部取值。"""
    values = [s.value for s in JobStatus]
    for expected in ["待投", "已投", "笔试", "面试", "offer", "拒", "默拒"]:
        assert expected in values


# ---------- FR-002 补充：行内状态更新 ----------


def test_update_job_status(session):
    """投递状态可以直接更新，不用删除重加。"""
    job = create_job(session, company="小米", position="A", date=date(2026, 9, 23))
    assert job.status == JobStatus.TODO
    updated = update_job_status(session, job.id, JobStatus.INTERVIEW)
    assert updated is not None
    assert updated.status == JobStatus.INTERVIEW
    assert list_jobs(session)[0].status == JobStatus.INTERVIEW


def test_update_job_status_nonexistent(session):
    """更新不存在的 id 返回 None 且不报错。"""
    assert update_job_status(session, 9999, JobStatus.APPLIED) is None


# ---------- FR-006：汇总招聘大表 ----------


def test_upsert_aggregated_job_dedupes(session):
    """相同 公司+岗位+城市 重复写入时合并去重，不产生重复行。"""
    a = upsert_aggregated_job(session, company="A公司", position="后端开发", city="上海")
    b = upsert_aggregated_job(session, company="a公司", position="后端开发", city="上海", salary="25K")
    assert a.id == b.id
    assert len(list_aggregated_jobs(session)) == 1
    assert b.salary == "25K"


def test_aggregated_job_filter_and_delete(session):
    """汇总招聘支持按来源筛选、关键词搜索与删除。"""
    upsert_aggregated_job(session, company="A公司", position="后端开发", city="上海", source="牛客")
    upsert_aggregated_job(session, company="B公司", position="算法工程师", city="北京", source="国聘")
    assert len(list_aggregated_jobs(session, source="牛客")) == 1
    assert len(list_aggregated_jobs(session, q="算法")) == 1
    assert len(list_aggregated_jobs(session, q="不存在")) == 0
    rows = list_aggregated_jobs(session)
    assert delete_aggregated_job(session, rows[0].id) is True
    assert len(list_aggregated_jobs(session)) == 1


def test_aggregated_count_by_source(session):
    """按来源统计数量正确。"""
    upsert_aggregated_job(session, company="A", position="X", city="上海", source="牛客")
    upsert_aggregated_job(session, company="B", position="Y", city="上海", source="牛客")
    upsert_aggregated_job(session, company="C", position="Z", city="上海", source="国聘")
    counts = count_aggregated_by_source(session)
    assert counts == {"牛客": 2, "国聘": 1}


# ---------- FR-007：评论落库 ----------


def test_save_comments_dedupes_by_comment_id(session):
    """评论按 comment_id 去重：重复抓取不产生重复行。"""
    n1 = save_comments(session, note_id="note-1", comments=[
        {"comment_id": "c1", "author": "甲", "content": "一", "like_count": 5},
        {"comment_id": "c2", "author": "乙", "content": "二", "like_count": 9},
    ])
    assert n1 == 2
    n2 = save_comments(session, note_id="note-1", comments=[
        {"comment_id": "c1", "author": "甲", "content": "一", "like_count": 5},
        {"comment_id": "c3", "author": "丙", "content": "三", "like_count": 1},
    ])
    assert n2 == 1


def test_list_comments_grouped_and_sorted(session):
    """按帖子分组返回，组内按点赞降序。"""
    save_comments(session, note_id="note-A", comments=[
        {"comment_id": "a1", "author": "甲", "content": "低赞", "like_count": 1},
        {"comment_id": "a2", "author": "乙", "content": "高赞", "like_count": 99},
    ])
    save_comments(session, note_id="note-B", comments=[
        {"comment_id": "b1", "author": "丙", "content": "B帖", "like_count": 3},
    ])
    grouped = list_comments_for_notes(session, ["note-A", "note-B"])
    assert [c.comment_id for c in grouped["note-A"]] == ["a2", "a1"]
    assert len(grouped["note-B"]) == 1
    assert list_comments_for_notes(session, []) == {}


def test_save_comments_dedupes_within_batch(session):
    """同一批次内部的重复评论只存一条。"""
    n = save_comments(session, note_id="note-x", comments=[
        {"comment_id": "d1", "author": "甲", "content": "同一条", "like_count": 1},
        {"comment_id": "d1", "author": "甲", "content": "同一条", "like_count": 1},
    ])
    assert n == 1
    assert len(list_comments_for_notes(session, ["note-x"])["note-x"]) == 1


def test_save_comments_without_id_uses_hash_fallback(session):
    """没有 comment_id 时按「作者+内容」哈希兜底去重。"""
    n = save_comments(session, note_id="note-y", comments=[
        {"author": "乙", "content": "无ID评论", "like_count": 2},
        {"author": "乙", "content": "无ID评论", "like_count": 2},
        {"author": "丙", "content": "无ID评论", "like_count": 0},
    ])
    assert n == 2


# ---------- 数据筛选规范：无价值统计与删除 ----------


def test_valueless_count_and_delete(session):
    """无价值帖子连带其评论一起删；有价值的帖子与评论保留。"""
    upsert_xhs_post(session, note_id="A", title="好帖")
    upsert_xhs_post(session, note_id="B", title="广告帖")
    save_comments(session, note_id="A", comments=[
        {"comment_id": "a1", "author": "甲", "content": "有用", "like_count": 1},
        {"comment_id": "a2", "author": "乙", "content": "dd", "like_count": 0},
    ])
    save_comments(session, note_id="B", comments=[
        {"comment_id": "b1", "author": "丙", "content": "x", "like_count": 0},
    ])
    posts = {p.note_id: p for p in list_xhs_posts(session)}
    update_xhs_tags(session, posts["B"].id, tags="{}", label_status="done",
                    valuable=False, value_reason="广告")
    a_comments = {c.comment_id: c for c in list_comments_for_notes(session, ["A"])["A"]}
    update_comment_label(session, a_comments["a2"].id, tags="{}", label_status="done",
                         valuable=False, value_reason="灌水")

    assert count_valueless(session) == {"posts": 1, "comments": 1}
    deleted = delete_valueless(session)
    assert deleted["posts"] == 1
    assert deleted["comments"] == 2     # a2 + B 的评论 b1
    assert [p.note_id for p in list_xhs_posts(session)] == ["A"]
    assert [c.comment_id for c in list_comments_for_notes(session, ["A"])["A"]] == ["a1"]


# ---------- 轻量迁移 ----------


def test_ensure_columns_migrates_legacy_tables():
    """旧表缺列时自动补列（幂等），已有数据的表不受影响。"""
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE xhs_comments (id INTEGER PRIMARY KEY, note_id TEXT, comment_id TEXT, "
            "author TEXT, content TEXT, like_count INTEGER, is_sub INTEGER, created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE xhs_posts (id INTEGER PRIMARY KEY, note_id TEXT, title TEXT)"
        ))
    added = ensure_columns(engine)
    assert "xhs_comments.tags" in added and "xhs_posts.is_valuable" in added
    cols = {c["name"] for c in inspect(engine).get_columns("xhs_comments")}
    assert {"tags", "label_status", "is_valuable", "value_reason"} <= cols
    assert ensure_columns(engine) == []      # 幂等：再跑一次没有新增


def test_sqlite_wal_and_busy_timeout(tmp_path):
    """SQLite 引擎应启用 WAL 与 busy_timeout（多进程并发写更稳）。"""
    engine = make_engine(f"sqlite:///{tmp_path / 'wal.db'}")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar().lower() == "wal"
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 30000


def test_comment_unique_index_created(tmp_path):
    """create_tables 应为评论建唯一索引（并发防重复）。"""
    engine = make_engine(f"sqlite:///{tmp_path / 'idx.db'}")
    create_tables(engine)
    with engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND name='uq_xhs_comments_note_comment'"
        ).first()
    assert row is not None


def test_save_comments_skips_duplicates(session):
    """重复保存同一评论不会新增（应用层去重 + 数据库唯一索引双保险）。"""
    upsert_xhs_post(session, note_id="n-dup", title="t")
    added1 = save_comments(session, note_id="n-dup", comments=[
        {"comment_id": "c1", "author": "a", "content": "x"},
        {"comment_id": "c1", "author": "a", "content": "x"},   # 同批次重复
    ])
    added2 = save_comments(session, note_id="n-dup", comments=[
        {"comment_id": "c1", "author": "a", "content": "x"},
    ])
    assert added1 == 1 and added2 == 0


def test_aggregated_filters_and_sort(session):
    """企业类型/行业筛选与时间排序（FR-006 大表）。"""
    upsert_aggregated_job(session, company="A公司", position="后端开发", city="上海",
                          biz_type="民企", industry="金融业", source="飞书")
    upsert_aggregated_job(session, company="B公司", position="算法工程师", city="北京",
                          biz_type="外企", industry="制造业", source="飞书")
    assert len(list_aggregated_jobs(session, biz_type="民企")) == 1
    assert len(list_aggregated_jobs(session, industry="制造业")) == 1
    assert [r.company for r in list_aggregated_jobs(session, sort="asc")] == ["A公司", "B公司"]
    assert [r.company for r in list_aggregated_jobs(session, sort="desc")] == ["B公司", "A公司"]
    assert count_aggregated_by(session, "biz_type") == {"民企": 1, "外企": 1}

    # Windows 时钟分辨率较粗，两次插入可能同一时刻；并列时也要有稳定顺序。
    for row in session.query(AggregatedJob).all():
        row.created_at = datetime(2026, 1, 1)
    session.commit()
    assert [r.company for r in list_aggregated_jobs(session, sort="asc")] == ["A公司", "B公司"]
    assert [r.company for r in list_aggregated_jobs(session, sort="desc")] == ["B公司", "A公司"]


def test_industry_tokens_split_and_filter(session):
    """行业类别按 / 拆词：展示拆分、筛选按词命中、计数按词统计。"""
    assert split_industry("电子/通信/半导体") == ["电子", "通信", "半导体"]
    assert split_industry("制造业/ 金融业 /制造业") == ["制造业", "金融业"]
    assert split_industry("") == []

    upsert_aggregated_job(session, company="芯片公司", position="芯片岗",
                          industry="电子/通信/半导体", source="飞书")
    assert len(list_aggregated_jobs(session, industry="通信")) == 1
    assert len(list_aggregated_jobs(session, industry="半导体")) == 1
    assert len(list_aggregated_jobs(session, industry="电子/通信/半导体")) == 0  # 按词匹配，整串不命中
    counts = count_industry_tokens(session)
    assert counts.get("电子") == 1 and counts.get("半导体") == 1


def test_aggregated_source_updated_display_sort(session):
    """来源更新时间：写入/刷新，且排序优先使用它。"""
    upsert_aggregated_job(session, company="D公司", position="岗1", source="飞书",
                          source_updated="2026-09-01")
    upsert_aggregated_job(session, company="E公司", position="岗2", source="飞书",
                          source_updated="2026-09-20")
    assert [r.company for r in list_aggregated_jobs(session, sort="asc")] == ["D公司", "E公司"]
    assert [r.company for r in list_aggregated_jobs(session, sort="desc")] == ["E公司", "D公司"]
    # 再次同步时刷新为最新
    upsert_aggregated_job(session, company="D公司", position="岗1", source="飞书",
                          source_updated="2026-09-25")
    assert list_aggregated_jobs(session, sort="desc")[0].company == "D公司"
    assert list_aggregated_jobs(session)[0].source_updated == "2026-09-25"


def test_biz_type_normalized_category(session):
    """企业类型归并：外企 / 中外合资 并入「外企/合资」（筛选与统计一致）。"""
    assert normalize_biz_type("外企") == "外企/合资"
    assert normalize_biz_type("中外合资") == "外企/合资"
    assert normalize_biz_type("外企/合资") == "外企/合资"
    assert normalize_biz_type("民企") == "民企"

    upsert_aggregated_job(session, company="F公司", position="岗1", biz_type="中外合资")
    upsert_aggregated_job(session, company="G公司", position="岗2", biz_type="外企")
    upsert_aggregated_job(session, company="H公司", position="岗3", biz_type="外企/合资")
    assert len(list_aggregated_jobs(session, biz_type="外企/合资")) == 3
    assert count_biz_types(session) == {"外企/合资": 3}
