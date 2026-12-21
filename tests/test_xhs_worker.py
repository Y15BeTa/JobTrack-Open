"""抓取队列工人测试（FR-012，offline）：用假爬虫函数验证状态机与落库。"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from src.scheduler import xhs_worker
from src.store.db import (
    Base, create_crawl_task, list_comments_for_notes, list_crawl_tasks,
    list_xhs_posts, make_session_factory,
)

pytestmark = pytest.mark.offline


@pytest.fixture()
def factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def _fake_search(notes_by_keyword=None):
    def fake(keyword, *, sort="popular", limit=10, exe=None):
        notes = (notes_by_keyword or {}).get(keyword, [])
        return notes[:limit]
    return fake


def _fake_note(note, *, exe=None):
    return {"note_id": note["id"], "title": note["title"], "content": "正文" + note["id"],
            "author": note["author"], "like_count": note["likes"],
            "comment_count": note["comments"]}


def _fake_comments(note, *, exe=None):
    return [{"comment_id": "c-" + note["id"], "author": "丙", "content": "评论", "like_count": 1}]


def test_run_once_success(factory):
    session = factory()
    create_crawl_task(session, keyword="秋招", limit=2)
    session.close()
    notes = [
        {"id": "n1", "token": "t1", "title": "一", "author": "甲", "likes": 10, "comments": 2},
        {"id": "n2", "token": "t2", "title": "二", "author": "乙", "likes": 5, "comments": 0},
    ]

    stats = xhs_worker.run_once(factory, search_fn=_fake_search({"秋招": notes}),
                                note_fn=_fake_note, comments_fn=_fake_comments)
    assert stats == {"done": 1, "failed": 0, "aborted_risk": False}

    session = factory()
    task = list_crawl_tasks(session)[0]
    assert task.status == "done" and task.posts_added == 2 and task.comments_added == 2
    posts = list_xhs_posts(session)
    assert len(posts) == 2
    assert posts[0].link.startswith("https://www.xiaohongshu.com/explore/")
    grouped = list_comments_for_notes(session, ["n1", "n2"])
    assert len(grouped["n1"]) == 1 and len(grouped["n2"]) == 1
    session.close()


def test_run_once_skips_comments_when_disabled(factory):
    session = factory()
    create_crawl_task(session, keyword="秋招", fetch_comments=False)
    session.close()
    notes = [{"id": "n1", "token": "t1", "title": "一", "author": "甲", "likes": 1, "comments": 0}]

    stats = xhs_worker.run_once(factory, search_fn=_fake_search({"秋招": notes}),
                                note_fn=_fake_note, comments_fn=_fake_comments)
    assert stats["done"] == 1
    session = factory()
    assert list_comments_for_notes(session, ["n1"]) == {}
    session.close()


def test_run_once_failure_does_not_block_next_task(factory):
    session = factory()
    create_crawl_task(session, keyword="会失败")
    create_crawl_task(session, keyword="会成功")
    session.close()

    calls = {"n": 0}

    def flaky_search(keyword, *, sort="popular", limit=10, exe=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise xhs_worker.xhs_crawler.XhsCrawlError("模拟失败")
        return []

    stats = xhs_worker.run_once(factory, search_fn=flaky_search)
    assert stats == {"done": 1, "failed": 1, "aborted_risk": False}

    session = factory()
    tasks = {t.keyword: t for t in list_crawl_tasks(session)}
    assert tasks["会失败"].status == "failed" and "模拟失败" in tasks["会失败"].message
    assert tasks["会成功"].status == "done" and tasks["会成功"].posts_added == 0
    session.close()


def test_startup_cleanup_resets_stale_running(factory):
    session = factory()
    create_crawl_task(session, keyword="遗留任务")
    from src.store.db import claim_next_crawl_task
    claim_next_crawl_task(session)          # 模拟上次中断遗留的 running
    session.close()

    assert xhs_worker.startup_cleanup(factory) == 1
    session = factory()
    task = list_crawl_tasks(session)[0]
    assert task.status == "failed" and "中断" in task.message
    session.close()


def test_run_once_stops_on_risk_control(factory):
    session = factory()
    create_crawl_task(session, keyword="风控任务")
    create_crawl_task(session, keyword="后面的任务")
    session.close()

    def risk_search(keyword, *, sort="popular", limit=10, exe=None):
        raise xhs_worker.xhs_crawler.XhsRiskControlError("检测到验证码")

    stats = xhs_worker.run_once(factory, search_fn=risk_search)
    assert stats == {"done": 0, "failed": 1, "aborted_risk": True}
    session = factory()
    tasks = {t.keyword: t for t in list_crawl_tasks(session)}
    assert tasks["风控任务"].status == "failed" and "风控" in tasks["风控任务"].message
    assert tasks["后面的任务"].status == "pending"    # 剩余任务保持排队，等人工处理
    session.close()
