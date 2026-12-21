"""抓取任务队列数据层测试（FR-012，offline）：状态机与 CRUD。"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from src.store.db import (
    Base, claim_next_crawl_task, create_crawl_task, delete_crawl_task,
    finish_crawl_task, list_crawl_tasks, make_session_factory, reset_running_crawl_tasks,
)

pytestmark = pytest.mark.offline


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    s = make_session_factory(engine)()
    yield s
    s.close()


def test_create_and_list(session):
    t1 = create_crawl_task(session, keyword=" 上海 秋招 ", limit=5)
    t2 = create_crawl_task(session, keyword="大模型", sort="latest", fetch_comments=False)
    assert t1.keyword == "上海 秋招" and t1.status == "pending"      # 去除首尾空白
    assert t2.sort == "latest" and t2.fetch_comments == 0
    rows = list_crawl_tasks(session)
    assert [r.id for r in rows] == [t2.id, t1.id]                     # 倒序


def test_claim_fifo_and_finish(session):
    t1 = create_crawl_task(session, keyword="a")
    create_crawl_task(session, keyword="b")
    claimed = claim_next_crawl_task(session)
    assert claimed.id == t1.id and claimed.status == "running"
    assert claimed.started_at is not None
    done = finish_crawl_task(session, t1.id, status="done", message="ok",
                             posts_added=3, comments_added=10)
    assert done.status == "done" and done.posts_added == 3
    assert done.comments_added == 10 and done.finished_at is not None
    assert claim_next_crawl_task(session).keyword == "b"
    finish_crawl_task(session, 2, status="done")
    assert claim_next_crawl_task(session) is None                     # 无 pending 了


def test_delete_refuses_running(session):
    task = create_crawl_task(session, keyword="a")
    claim_next_crawl_task(session)
    assert delete_crawl_task(session, task.id) is False               # 进行中不可删
    finish_crawl_task(session, task.id, status="failed", message="x")
    assert delete_crawl_task(session, task.id) is True
    assert list_crawl_tasks(session) == []


def test_reset_running(session):
    task = create_crawl_task(session, keyword="a")
    claim_next_crawl_task(session)
    assert reset_running_crawl_tasks(session) == 1
    row = list_crawl_tasks(session)[0]
    assert row.id == task.id and row.status == "failed" and "中断" in row.message
