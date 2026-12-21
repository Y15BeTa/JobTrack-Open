"""Chrome 书签桥导入测试（offline：不联网、确定性）。

覆盖 REQ-JOB-FR-013：书签树导入投递台账、URL 去重、自动状态更新与人工状态保护。
"""
from datetime import date

import pytest

from src.store.bookmarks import import_bookmark_tree
from src.store.db import (
    create_job, create_tables, make_engine, make_session_factory, list_jobs,
    update_job_status,
)
from src.store.models import JobStatus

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


def _leaf(title, url):
    return {"title": title, "url": url}


def _folder(title, children):
    return {"title": title, "children": children}


def _tree(todo=(), applied=()):
    """构造一个和 Chrome chrome.bookmarks.getTree() 同构的最小书签树。"""
    return [_folder("", [_folder("书签栏", [
        _folder("待投", [_leaf(t, u) for t, u in todo]),
        _folder("已投", [_leaf(t, u) for t, u in applied]),
    ])])]


def test_import_creates_jobs_with_platform_and_status(session):
    """待投/已投文件夹下的链接入库：状态、平台、公司名解析正确。"""
    tree = _tree(
        todo=[("中国航天人才网", "https://www.spacetalent.com.cn/"),
              ("NVIDIA-校园招聘", "https://app.mokahr.com/campus-recruitment/nvidia/47111")],
        applied=[("海信招聘—海信集团招聘官网", "https://jobs.hisense.com/personal/deliveryRecord")],
    )
    stats = import_bookmark_tree(session, tree)
    assert stats == {"new": 3, "updated": 0, "deleted": 0, "kept": 0,
                     "skipped": 0, "total": 3}

    jobs = {j.link: j for j in list_jobs(session)}
    assert jobs["https://www.spacetalent.com.cn/"].status == JobStatus.TODO
    nvidia = jobs["https://app.mokahr.com/campus-recruitment/nvidia/47111"]
    assert nvidia.status == JobStatus.TODO
    assert nvidia.platform == "Moka"
    assert nvidia.company == "NVIDIA"
    hisense = jobs["https://jobs.hisense.com/personal/deliveryRecord"]
    assert hisense.status == JobStatus.APPLIED
    assert hisense.company == "海信集团"
    assert "已投" in hisense.note


def test_import_is_idempotent(session):
    """重复同步不产生重复记录、不重复计数。"""
    tree = _tree(applied=[("上海电气集团招聘官网", "https://sec.hotjob.cn/SU1/pb/posDetail.html")])
    import_bookmark_tree(session, tree)
    stats = import_bookmark_tree(session, tree)
    assert stats == {"new": 0, "updated": 0, "deleted": 0, "kept": 0,
                     "skipped": 1, "total": 1}
    assert len(list_jobs(session)) == 1


def test_todo_upgrades_to_applied(session):
    """同一 URL 从待投文件夹移到已投文件夹：状态自动升级。"""
    url = "https://wecruit.hotjob.cn/SU1/pb/index.html"
    import_bookmark_tree(session, _tree(todo=[("财通证券", url)]))
    assert list_jobs(session)[0].status == JobStatus.TODO

    stats = import_bookmark_tree(session, _tree(applied=[("财通证券", url)]))
    assert stats["updated"] == 1
    job = list_jobs(session)[0]
    assert job.status == JobStatus.APPLIED
    assert job.platform == "北森"


def test_manual_status_not_overwritten(session):
    """人工改过的状态（如笔试）不会被"已投"文件夹的同步覆盖。"""
    url = "https://jobs.hisense.com/personal/deliveryRecord"
    import_bookmark_tree(session, _tree(todo=[("海信", url)]))
    job = list_jobs(session)[0]
    update_job_status(session, job.id, JobStatus.WRITTEN)

    stats = import_bookmark_tree(session, _tree(applied=[("海信", url)]))
    assert stats["skipped"] == 1
    assert list_jobs(session)[0].status == JobStatus.WRITTEN


def test_bookmarks_outside_target_folders_ignored(session):
    """不在待投/已投文件夹里的书签不导入。"""
    tree = [_folder("", [_folder("书签栏", [
        _leaf("随便一个网站", "https://example.com/"),
    ])])]
    stats = import_bookmark_tree(session, tree)
    assert stats == {"new": 0, "updated": 0, "deleted": 0, "kept": 0,
                     "skipped": 0, "total": 0}
    assert list_jobs(session) == []


def test_removed_bookmark_deletes_auto_job(session):
    """书签移出目标文件夹 → 自动导入的记录同步删除。"""
    url = "https://jobs.example.com/a"
    import_bookmark_tree(session, _tree(todo=[("A 公司", url)]))
    assert len(list_jobs(session)) == 1

    stats = import_bookmark_tree(session, _tree())      # 两个文件夹都空了
    assert stats["deleted"] == 1
    assert list_jobs(session) == []


def test_removed_bookmark_keeps_progressed_job(session):
    """人工改过状态的记录不随书签删除（保留进度）。"""
    url = "https://jobs.example.com/b"
    import_bookmark_tree(session, _tree(applied=[("B 公司", url)]))
    job = list_jobs(session)[0]
    update_job_status(session, job.id, JobStatus.INTERVIEW)

    stats = import_bookmark_tree(session, _tree())
    assert stats["kept"] == 1 and stats["deleted"] == 0
    assert list_jobs(session)[0].status == JobStatus.INTERVIEW


def test_manual_job_never_deleted(session):
    """手动添加的记录（非书签导入）不会被删除同步动到。"""
    url = "https://jobs.example.com/c"
    create_job(session, company="手动公司", position="岗位", date=date.today(),
               link=url)
    import_bookmark_tree(session, _tree())
    assert len(list_jobs(session)) == 1


def test_deletion_skipped_without_target_folder(session):
    """整棵树没有目标文件夹（异常同步）→ 跳过删除（安全阀）。"""
    url = "https://jobs.example.com/d"
    import_bookmark_tree(session, _tree(todo=[("D 公司", url)]))
    weird = [_folder("", [_folder("书签栏", [_leaf("随便", "https://x.example/")])])]
    stats = import_bookmark_tree(session, weird)
    assert stats["deleted"] == 0
    assert len(list_jobs(session)) == 1


def test_parent_deletion_cascades_children(session):
    """一级行被书签删除同步带走时，其二级岗位行一并删除。"""
    url = "https://jobs.example.com/e"
    import_bookmark_tree(session, _tree(todo=[("E 公司", url)]))
    parent = list_jobs(session)[0]
    create_job(session, company="E 子公司", position="岗位1", date=date.today(),
               parent_id=parent.id)

    stats = import_bookmark_tree(session, _tree())
    assert stats["deleted"] == 1
    assert list_jobs(session) == []


def test_same_url_in_both_folders_prefers_applied(session):
    """同一 URL 同时出现在两个文件夹时，已投优先。"""
    url = "https://app.mokahr.com/campus-recruitment/x/1"
    stats = import_bookmark_tree(session, _tree(todo=[("X 公司", url)],
                                                applied=[("X 公司", url)]))
    assert stats["total"] == 1
    assert list_jobs(session)[0].status == JobStatus.APPLIED
