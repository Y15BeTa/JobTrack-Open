"""FR-015 博主监控：同步逻辑 + 数据层（offline，注入假实现，不联网）。

覆盖：
- 博主 CRUD（添加/重复添加/启停/删除）与帖子计数
- sync_blogger：首次全量、增量只抓新帖、老帖刷新点赞、详情条数上限、翻页
- run_once：单博主失败不影响其他；风控中止整轮并记录错误
"""
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from src.crawler import xhs_crawler
from src.scheduler import xhs_blogger_sync
from src.store.db import (
    Base, add_xhs_blogger, count_posts_by_blogger, delete_xhs_blogger,
    list_xhs_bloggers, make_session_factory, set_xhs_blogger_enabled,
)
from src.store.models import XhsBlogger, XhsPost

pytestmark = pytest.mark.offline

UID = "6417d1dd0000000011020325"


@pytest.fixture()
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    s = factory()
    yield s
    s.close()


def _note(nid, likes=10, title="标题"):
    return {"id": nid, "token": "t-" + nid, "title": title, "author": "Xx",
            "likes": likes, "comments": 0}


def _detail(note):
    return {"note_id": note["id"], "title": note["title"], "content": "正文",
            "author": "Xx", "like_count": note["likes"], "comment_count": 0}


def _post(session, note_id):
    return session.execute(select(XhsPost).where(XhsPost.note_id == note_id)).scalar_one()


# ---------- 数据层 ----------


def test_blogger_crud(session):
    b = add_xhs_blogger(session, user_id=UID, red_id="5521075000", nickname="Xx")
    assert b.id and b.enabled
    b2 = add_xhs_blogger(session, user_id=UID)          # 重复添加：返回原记录
    assert b2.id == b.id
    assert len(list_xhs_bloggers(session)) == 1
    set_xhs_blogger_enabled(session, b.id, False)
    assert not list_xhs_bloggers(session)[0].enabled
    assert delete_xhs_blogger(session, b.id) is True
    assert list_xhs_bloggers(session) == []
    assert delete_xhs_blogger(session, 999) is False


# ---------- 同步逻辑 ----------


def test_sync_blogger_first_run(session):
    b = add_xhs_blogger(session, user_id=UID)

    def posts_fn(uid, cursor=None):
        return [_note("n1", 5), _note("n2", 7)], ""

    stats = xhs_blogger_sync.sync_blogger(session, b, posts_fn=posts_fn, detail_fn=_detail)
    assert stats["new"] == 2 and stats["fetched"] == 2 and stats["errors"] == 0
    assert count_posts_by_blogger(session) == {UID: 2}
    row = _post(session, "n1")
    assert row.source == "博主" and row.blogger_user_id == UID
    assert row.keyword == "博主监控" and row.content == "正文"
    session.refresh(b)
    assert b.nickname == "Xx" and b.last_sync_at is not None and b.last_error == ""


def test_sync_blogger_incremental_and_like_refresh(session):
    b = add_xhs_blogger(session, user_id=UID)
    xhs_blogger_sync.sync_blogger(
        session, b, posts_fn=lambda uid, cursor=None: ([_note("n1", 5), _note("n2", 7)], ""),
        detail_fn=_detail)
    fetched = []

    def detail_capture(note):
        fetched.append(note["id"])
        return _detail(note)

    stats = xhs_blogger_sync.sync_blogger(
        session, b,
        posts_fn=lambda uid, cursor=None: ([_note("n1", 99), _note("n3", 1)], ""),
        detail_fn=detail_capture)
    assert stats["new"] == 1 and stats["updated"] == 1
    assert fetched == ["n3"]                       # 老帖不重复抓正文
    assert _post(session, "n1").like_count == 99   # 点赞顺带刷新


def test_sync_blogger_max_details_cap(session):
    b = add_xhs_blogger(session, user_id=UID)
    page = ([_note("n1"), _note("n2"), _note("n3")], "")

    s1 = xhs_blogger_sync.sync_blogger(
        session, b, max_details=2,
        posts_fn=lambda uid, cursor=None: page, detail_fn=_detail)
    assert s1["new"] == 2                          # 超出上限的 n3 本轮不抓
    s2 = xhs_blogger_sync.sync_blogger(
        session, b, max_details=2,
        posts_fn=lambda uid, cursor=None: page, detail_fn=_detail)
    assert s2["new"] == 1                          # 下一轮补抓 n3
    assert count_posts_by_blogger(session) == {UID: 3}


def test_sync_blogger_pagination(session):
    b = add_xhs_blogger(session, user_id=UID)
    calls = []

    def posts_fn(uid, cursor=None):
        calls.append(cursor)
        if cursor is None:
            return [_note("n1")], "c2"
        return [_note("n2")], ""

    stats = xhs_blogger_sync.sync_blogger(session, b, posts_fn=posts_fn, detail_fn=_detail)
    assert stats["pages"] == 2 and stats["new"] == 2
    assert calls == [None, "c2"]


def test_sync_blogger_detail_failure_counted(session):
    b = add_xhs_blogger(session, user_id=UID)

    def failing_detail(note):
        return None

    stats = xhs_blogger_sync.sync_blogger(
        session, b,
        posts_fn=lambda uid, cursor=None: ([_note("n1")], ""),
        detail_fn=failing_detail)
    assert stats["new"] == 0 and stats["errors"] == 1
    assert count_posts_by_blogger(session) == {}


# ---------- run_once：失败隔离 + 风控熔断 ----------


def test_run_once_single_failure_continues(session, monkeypatch):
    b1 = add_xhs_blogger(session, user_id="a" * 24, nickname="甲")
    add_xhs_blogger(session, user_id="b" * 24, nickname="乙")
    b1_id = b1.id

    def posts_fn(uid, cursor=None):
        if uid == "a" * 24:
            raise RuntimeError("boom")
        return [_note("nB")], ""

    monkeypatch.setattr(xhs_crawler, "user_posts", posts_fn)
    monkeypatch.setattr(xhs_crawler, "fetch_note", _detail)
    total = xhs_blogger_sync.run_once(lambda: session)
    assert total["bloggers"] == 1 and total["new"] == 1 and total["errors"] == 1
    assert "boom" in session.get(XhsBlogger, b1_id).last_error   # 失败博主记了错
    assert count_posts_by_blogger(session) == {"b" * 24: 1}


def test_run_once_risk_aborts_round(session, monkeypatch):
    b1 = add_xhs_blogger(session, user_id="a" * 24, nickname="甲")
    b2_id = add_xhs_blogger(session, user_id="b" * 24, nickname="乙").id
    b1_id = b1.id

    def posts_fn(uid, cursor=None):
        raise xhs_crawler.XhsRiskControlError("验证码")

    monkeypatch.setattr(xhs_crawler, "user_posts", posts_fn)
    total = xhs_blogger_sync.run_once(lambda: session)
    assert total["aborted_risk"] is True and total["bloggers"] == 0
    assert "风控" in session.get(XhsBlogger, b1_id).last_error
    assert session.get(XhsBlogger, b2_id).last_error == ""   # 第二个博主未执行（下轮再跑）
