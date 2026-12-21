"""批量打标运行器测试（offline：注入假打标函数，不联网）。

覆盖 FR-008 的运行逻辑：帖子与评论打标、状态流转、失败标记、价值判定落库。
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from src.ai.tagger import run_pending, select_posts
from src.store.db import (
    Base, list_comments_for_notes, list_xhs_posts, make_session_factory,
    save_comments, upsert_xhs_post,
)

pytestmark = pytest.mark.offline


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    db = make_session_factory(engine)()
    try:
        yield db
    finally:
        db.close()


def fake_label(title, content, comments=None, **kwargs):
    """假的帖子打标函数：不联网，返回固定结构。"""
    return {"info_type": ["学习经验"], "audience": [], "industry": ["互联网"], "role": [],
            "company": [], "city": [], "salary": [], "summary": f"摘要:{title[:6]}",
            "valuable": True, "value_reason": ""}


def fake_comment_label(comments):
    """假的评论批量打标函数：第 2 条判为无价值。"""
    out = {}
    for i in range(1, len(comments) + 1):
        out[i] = {"info_type": ["公司评价"], "audience": [], "industry": [], "role": [],
                  "company": [], "city": [], "salary": [], "summary": "",
                  "valuable": i != 2, "value_reason": "" if i != 2 else "纯灌水"}
    return out


def test_run_pending_tags_post_and_comments(session):
    """帖子与评论都被打标；价值判定落库（第 2 条评论无价值）。"""
    upsert_xhs_post(session, note_id="n1", title="帖子一", content="内容")
    save_comments(session, note_id="n1", comments=[
        {"comment_id": "c1", "author": "甲", "content": "有用信息", "like_count": 9},
        {"comment_id": "c2", "author": "乙", "content": "dd", "like_count": 1},
    ])
    stats = run_pending(session, label_fn=fake_label, comment_label_fn=fake_comment_label)
    assert stats["total"] == 1 and stats["ok"] == 1
    assert stats["comments_total"] == 2 and stats["comments_ok"] == 2

    post = list_xhs_posts(session)[0]
    assert post.label_status == "done" and post.is_valuable == 1
    comments = list_comments_for_notes(session, ["n1"])["n1"]
    by_cid = {c.comment_id: c for c in comments}
    assert by_cid["c1"].label_status == "done"
    assert by_cid["c1"].is_valuable == 1
    assert "公司评价" in by_cid["c1"].tags
    assert by_cid["c2"].is_valuable == 0
    assert by_cid["c2"].value_reason == "纯灌水"


def test_run_pending_skips_done(session):
    """已完成的帖子与评论不会重复消耗。"""
    upsert_xhs_post(session, note_id="n2", title="帖子二")
    save_comments(session, note_id="n2", comments=[
        {"comment_id": "c9", "author": "甲", "content": "x", "like_count": 1},
    ])
    run_pending(session, label_fn=fake_label, comment_label_fn=fake_comment_label)
    stats = run_pending(session, label_fn=fake_label, comment_label_fn=fake_comment_label)
    assert stats["total"] == 0
    assert stats["comments_total"] == 0


def test_run_pending_failure_marks_failed(session):
    """打标失败标记 failed；守护进程口径（只打 pending）不会反复重试。"""
    upsert_xhs_post(session, note_id="n3", title="帖子三")
    save_comments(session, note_id="n3", comments=[
        {"comment_id": "c3", "author": "甲", "content": "y", "like_count": 1},
    ])
    stats = run_pending(session, label_fn=lambda *a, **k: None,
                        comment_label_fn=lambda *a, **k: None)
    assert stats["failed"] == 1
    assert stats["comments_failed"] == 1
    assert list_xhs_posts(session)[0].label_status == "failed"
    stats = run_pending(session, label_fn=fake_label, comment_label_fn=fake_comment_label,
                        statuses=("pending",))
    assert stats["total"] == 0


def test_select_posts_status_filter():
    """状态筛选：默认 pending+failed，可自定义，redo 全选。"""
    class P:
        def __init__(self, s):
            self.label_status = s

    posts = [P("pending"), P("done"), P("failed")]
    assert select_posts(posts, statuses=("pending",)) == [posts[0]]
    assert select_posts(posts) == [posts[0], posts[2]]
    assert select_posts(posts, redo=True) == posts
