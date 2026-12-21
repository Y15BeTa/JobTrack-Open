"""路由层测试 —— 用 TestClient 直接调用 FastAPI 路由（offline：不联网、确定性）。

覆盖：
- 5 个页面 GET 渲染
- 投递：添加 / 行内改状态 / 删除
- 招聘监控：添加 / 切换开关 / 删除
- 汇总招聘：添加去重 / 筛选搜索 / 导出 CSV
- 小红书画板：帖子渲染 / 标签筛选

注意：所有测试跑在内存 SQLite 上（dependency_overrides 覆盖 get_db），
不触碰真实数据库 data/jobtrack.db。
运行：python -m pytest tests/ -m offline
"""
from datetime import date
from types import SimpleNamespace

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

import app as app_module
from src.crawler import xhs_crawler
from src.store.db import (
    Base, create_job, make_session_factory,
    list_jobs, list_companies, list_aggregated_jobs, upsert_xhs_post, save_comments,
    list_crawl_tasks, upsert_aggregated_job,
    add_xhs_blogger, list_xhs_bloggers,
)

pytestmark = pytest.mark.offline


@pytest.fixture()
def web():
    """隔离测试环境：内存 SQLite + 依赖覆盖，测试后还原。"""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,   # 内存库必须共享同一连接，否则每个 session 看到空库
        future=True,
    )
    Base.metadata.create_all(engine)
    TestSession = make_session_factory(engine)

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app_module.app.dependency_overrides[app_module.get_db] = override_get_db
    with TestClient(app_module.app) as client:
        yield SimpleNamespace(client=client, session=TestSession)
    app_module.app.dependency_overrides.clear()


# ---------- 页面渲染 ----------


def test_home_page(web):
    r = web.client.get("/")
    assert r.status_code == 200
    assert "添加投递" in r.text


def test_aggregate_page(web):
    db = web.session()
    upsert_aggregated_job(db, company="页面测试公司", position="岗位A",
                          biz_type="民企", industry="AI/互联网", source="飞书",
                          source_updated="2026-09-20")
    db.close()
    r = web.client.get("/aggregate")
    assert r.status_code == 200
    assert "汇总大表" in r.text
    assert "添加招聘信息" not in r.text          # 手动添加表单已移除
    assert "企业类型" in r.text and "行业类别" in r.text
    assert "页面测试公司" in r.text and "民企" in r.text
    assert "09-20" in r.text                     # 时间列显示来源"更新时间"


def test_monitor_page(web):
    r = web.client.get("/monitor")
    assert r.status_code == 200
    assert "目标公司清单" in r.text


def test_xhs_page(web):
    r = web.client.get("/xhs")
    assert r.status_code == 200
    assert "小红书画板" in r.text


def test_report_page(web):
    r = web.client.get("/report")
    assert r.status_code == 200
    assert "AI 汇总日报" in r.text


def test_favicon_assets_and_links(web):
    ico = web.client.get("/static/favicon.ico")
    assert ico.status_code == 200
    svg = web.client.get("/static/favicon.svg")
    assert svg.status_code == 200
    assert "image/svg+xml" in svg.headers["content-type"]
    png = web.client.get("/static/apple-touch-icon.png")
    assert png.status_code == 200
    page = web.client.get("/")
    assert 'rel="icon"' in page.text
    assert "apple-touch-icon" in page.text


# ---------- 投递跟踪 ----------


def test_add_job_then_listed(web):
    r = web.client.post("/jobs", data={
        "company": "测试公司甲", "position": "测试岗位甲",
        "date_str": "2026-09-23", "status": "已投",
    })
    assert r.status_code == 200
    assert "测试公司甲" in r.text
    db = web.session()
    jobs = list_jobs(db)
    assert len(jobs) == 1 and jobs[0].company == "测试公司甲"
    db.close()


def test_update_job_status_route(web):
    web.client.post("/jobs", data={
        "company": "测试公司乙", "position": "岗位乙", "date_str": "2026-09-23",
    })
    r = web.client.post("/jobs/1/status", data={"status": "面试"})
    assert r.status_code == 200
    db = web.session()
    assert list_jobs(db)[0].status.value == "面试"
    db.close()


def test_delete_job_route(web):
    web.client.post("/jobs", data={
        "company": "测试公司丙", "position": "岗位丙", "date_str": "2026-09-23",
    })
    r = web.client.post("/jobs/1/delete")
    assert r.status_code == 200
    assert "测试公司丙" not in r.text
    db = web.session()
    assert list_jobs(db) == []
    db.close()


# ---------- 招聘监控 ----------


def test_monitor_flow(web):
    r = web.client.post("/monitor/add", data={
        "name": "测试监控公司", "url": "https://example.com/careers", "board": "官网",
    })
    assert "测试监控公司" in r.text
    db = web.session()
    comps = list_companies(db)
    assert len(comps) == 1 and comps[0].enabled == 1
    cid = comps[0].id
    db.close()

    web.client.post(f"/monitor/{cid}/toggle")
    db = web.session()
    assert list_companies(db)[0].enabled == 0
    db.close()

    r = web.client.post(f"/monitor/{cid}/delete")
    assert "测试监控公司" not in r.text


# ---------- 汇总招聘 ----------


def test_aggregate_add_and_dedupe(web):
    data = {"company": "测试汇总甲", "position": "汇总岗位", "city": "上海",
            "salary": "20K", "source": "牛客"}
    web.client.post("/aggregate/add", data=data)
    data["salary"] = "30K"
    r = web.client.post("/aggregate/add", data=data)   # 重复录入 → 合并
    assert "测试汇总甲" in r.text
    db = web.session()
    rows = list_aggregated_jobs(db)
    assert len(rows) == 1 and rows[0].salary == "30K"
    db.close()


def test_aggregate_filter_and_search(web):
    web.client.post("/aggregate/add", data={
        "company": "甲渠道公司", "position": "岗A", "city": "上海", "source": "牛客"})
    web.client.post("/aggregate/add", data={
        "company": "乙渠道公司", "position": "岗B", "city": "北京", "source": "国聘"})
    r = web.client.get("/aggregate", params={"source": "牛客"})
    assert "甲渠道公司" in r.text and "乙渠道公司" not in r.text
    r = web.client.get("/aggregate", params={"q": "北京"})
    assert "乙渠道公司" in r.text and "甲渠道公司" not in r.text


def test_aggregate_export_csv(web):
    web.client.post("/aggregate/add", data={
        "company": "导出公司", "position": "导出岗位", "city": "上海", "source": "手动"})
    r = web.client.get("/aggregate/export.csv")
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert r.text.startswith("\ufeff")           # BOM（Excel 兼容）
    assert "公司,岗位" in r.text and "导出公司" in r.text
    assert "企业类型,行业类别" in r.text          # 列口径已更新
    assert "薪资" not in r.text and "城市" not in r.text


# ---------- 小红书画板 ----------


def test_xhs_tag_filter_multi_select(web):
    """标签筛选：单选、多选（AND）、无匹配提示、分类配色类名。"""
    db = web.session()
    upsert_xhs_post(db, note_id="note-t1", title="双标签帖子T1",
                    tags=json.dumps({"info_type": ["公司评价"], "industry": ["AI"]},
                                    ensure_ascii=False),
                    link="https://xhs.example/1")
    upsert_xhs_post(db, note_id="note-t2", title="单标签帖子T2",
                    tags=json.dumps({"info_type": ["公司评价"]}, ensure_ascii=False),
                    link="https://xhs.example/2")
    db.close()

    r = web.client.get("/xhs")
    assert "双标签帖子T1" in r.text and "单标签帖子T2" in r.text
    assert "tag-info_type" in r.text            # 分类配色类名（筛选栏与帖子共用）

    # 单选仍可用
    r = web.client.get("/xhs", params={"tag": "AI"})
    assert "双标签帖子T1" in r.text and "单标签帖子T2" not in r.text

    # 多选 = AND：必须同时满足
    r = web.client.get("/xhs", params=[("tag", "公司评价"), ("tag", "AI")])
    assert "双标签帖子T1" in r.text and "单标签帖子T2" not in r.text

    # 多选无匹配 → 给出提示
    r = web.client.get("/xhs", params=[("tag", "公司评价"), ("tag", "不存在标签")])
    assert "双标签帖子T1" not in r.text
    assert "没有同时匹配所选标签的帖子" in r.text


def test_xhs_comments_render(web):
    """帖子的评论（含标签）在画板上可展开显示。"""
    db = web.session()
    upsert_xhs_post(db, note_id="note-c1", title="带评论的帖子T9", content="正文内容X", link="https://xhs.example/2")
    save_comments(db, note_id="note-c1", comments=[
        {"comment_id": "cc1", "author": "评论者甲", "content": "评论内容Z9", "like_count": 3,
         "tags": '{"info_type": ["公司评价"]}', "label_status": "done"},
    ])
    db.close()
    r = web.client.get("/xhs")
    assert r.status_code == 200
    assert "带评论的帖子T9" in r.text
    assert "评论内容Z9" in r.text
    assert "评论 (1)" in r.text
    assert "公司评价" in r.text          # 评论标签渲染


# ---------- 爬虫控制台（FR-012） ----------


def test_xhs_console_renders(web):
    r = web.client.get("/xhs")
    assert r.status_code == 200
    assert "爬虫控制台" in r.text
    assert "检查登录状态" in r.text and "提交抓取任务" in r.text


def test_crawl_task_submit_and_validation(web):
    r = web.client.post("/xhs/crawl", data={
        "keyword": "上海 秋招", "limit": "999", "sort": "popular", "fetch_comments": "1"})
    assert r.status_code == 200
    assert "上海 秋招" in r.text          # 重定向回 /xhs 并渲染任务行
    db = web.session()
    tasks = list_crawl_tasks(db)
    assert len(tasks) == 1
    assert tasks[0].limit == app_module._xhs_crawl_settings()["max_limit"]   # 超上限被截断
    assert tasks[0].fetch_comments == 1
    db.close()

    web.client.post("/xhs/crawl", data={"keyword": "   "})                    # 空关键词不建任务
    db = web.session()
    assert len(list_crawl_tasks(db)) == 1
    db.close()


def test_crawl_task_delete_route(web):
    web.client.post("/xhs/crawl", data={"keyword": "k1"})
    r = web.client.post("/xhs/tasks/1/delete")
    assert r.status_code == 200
    db = web.session()
    assert list_crawl_tasks(db) == []
    db.close()


def test_tasks_json(web):
    web.client.post("/xhs/crawl", data={"keyword": "上海 秋招", "limit": "3", "sort": "latest"})
    data = web.client.get("/xhs/tasks.json").json()
    assert data["tasks"][0]["keyword"] == "上海 秋招"
    assert data["tasks"][0]["limit"] == 3
    assert data["active"] is True


def test_login_status_route(web, monkeypatch, tmp_path):
    monkeypatch.setattr(app_module.xhs_crawler, "check_login",
                        lambda **kw: {"authenticated": True, "name": "测试小号", "user_id": "u1"})
    monkeypatch.setattr(app_module.xhs_crawler, "cookie_saved_at", lambda: 1700000000.0)
    monkeypatch.setattr(app_module, "XHS_ACCOUNT_PATH", tmp_path / "acc.json")
    data = web.client.get("/xhs/login/status").json()
    assert data["authenticated"] is True and data["name"] == "测试小号"
    assert data["cookie_saved_at"] == 1700000000.0


def test_login_state_route(web, monkeypatch, tmp_path):
    state_file = tmp_path / "state.json"
    state_file.write_text(
        json.dumps({"state": "scanned", "message": "已扫码", "updated_at": 1.0}),
        encoding="utf-8",
    )
    monkeypatch.setattr(app_module, "XHS_LOGIN_STATE_PATH", state_file)
    monkeypatch.setattr(app_module, "XHS_QR_PATH", tmp_path / "qr.png")
    data = web.client.get("/xhs/login/state").json()
    assert data["state"] == "scanned" and data["message"] == "已扫码"
    assert data["qr_mtime"] == 0 and data["running"] is False


def test_login_start_route(web, monkeypatch):
    monkeypatch.setattr(app_module, "_start_login_process", lambda: True)
    assert web.client.post("/xhs/login/start").json()["started"] is True
    monkeypatch.setattr(app_module, "_start_login_process", lambda: False)
    data = web.client.post("/xhs/login/start").json()
    assert data["started"] is False and data["message"]


def test_crawl_task_fetch_comments_zero(web):
    """表单传 "0" 时不应被当成"抓评论"（bool("0") 陷阱）。"""
    web.client.post("/xhs/crawl", data={"keyword": "k0", "fetch_comments": "0"})
    db = web.session()
    assert list_crawl_tasks(db)[0].fetch_comments == 0
    db.close()


def test_to_local_converts_utc():
    """展示时间应从 UTC 转为本地时区（不是直接当本地用）。"""
    from datetime import datetime as dt, timezone
    local = app_module._to_local(dt(2026, 1, 1, 0, 0))
    offset = dt.now(timezone.utc).astimezone().utcoffset()
    assert local is not None and local.utcoffset() == offset
    # 挂钟时间 = UTC 时间 + 本地时差（例：UTC 00:00 → 北京 08:00）
    assert local.replace(tzinfo=None) - dt(2026, 1, 1, 0, 0) == offset


# ---------- 汇总大表：分页 / 筛选 / 排序 / 手动同步 ----------


def test_aggregate_pagination_filters_sort(web):
    """每页 100 条；企业类型/行业筛选；时间升降序。"""
    db = web.session()
    for i in range(120):
        upsert_aggregated_job(
            db, company=f"分页公司{i:03d}", position=f"岗位{i}",
            biz_type="民企" if i % 2 == 0 else "外企",
            industry="金融业" if i % 3 == 0 else "制造业",
            source="飞书",
        )
    db.close()

    r = web.client.get("/aggregate")
    assert r.text.count("分页公司") == 100              # 第一页 100 条
    assert "共 120 条" in r.text and "第 1 / 2 页" in r.text
    r = web.client.get("/aggregate", params={"page": 2})
    assert r.text.count("分页公司") == 20

    r = web.client.get("/aggregate", params={"biz_type": "外企"})
    assert r.text.count("分页公司") == 60
    r = web.client.get("/aggregate", params={"industry": "金融业"})
    assert r.text.count("分页公司") == 40

    r = web.client.get("/aggregate", params={"sort": "asc"})
    assert "分页公司000" in r.text
    r = web.client.get("/aggregate", params={"sort": "desc"})
    assert "分页公司119" in r.text


def test_aggregate_sync_route(web, monkeypatch):
    """手动同步按钮：走真实 sync 管线（注入假抓取与假配置），结果回显。"""
    from src.scheduler import feishu_sync as fs

    rows = [{
        "record_id": "r1", "company": "同步公司A", "position": "岗位A",
        "city_names": ["上海"], "batch_names": ["秋招"], "grade_names": [],
        "industry_names": ["制造业"], "biz_type": "民企",
        "education": "", "link": "", "deadline": "", "updated": "", "batch_text": "秋招",
    }]
    monkeypatch.setattr(fs, "_feishu_conf", lambda: {
        "host": "https://example.feishu.cn", "base_token": "t",
        "table_id": "tb", "view_id": "v",
        "filters": {"batches": ["秋招"], "batch_mode": "exact",
                    "cities": ["上海"], "city_mode": "contains"},
    })
    monkeypatch.setattr(fs.feishu_crawler, "fetch_rows", lambda **kw: rows)

    r = web.client.post("/aggregate/sync")
    assert "sync_ok=1" in str(r.url)
    db = web.session()
    assert len(list_aggregated_jobs(db)) == 1
    db.close()


def test_aggregate_sync_route_error(web, monkeypatch):
    """同步失败（如会话过期）→ 页面显示错误提示。"""
    from src.crawler import feishu_crawler as fc
    from src.scheduler import feishu_sync as fs

    def boom(session, **kw):
        raise fc.FeishuCrawlError("会话过期")

    monkeypatch.setattr(fs, "sync", boom)
    r = web.client.post("/aggregate/sync")
    assert "sync_err" in str(r.url)


def test_aggregate_sync_nowcoder_route(web, monkeypatch):
    """牛客手动同步：走真实 sync 管线（注入假抓取），结果回显。"""
    from src.scheduler import nowcoder_sync as ns

    monkeypatch.setattr(ns, "sync",
                        lambda session, **kw: {"fetched": 5, "matched": 5,
                                               "imported": 3, "pages": 1, "total": 5})
    r = web.client.post("/aggregate/sync-nowcoder")
    assert "nc_ok=3" in str(r.url)


def test_aggregate_multi_source_badges_and_filter(web):
    """多来源合并行：来源徽章显示两个来源，任一来源筛选都能命中。"""
    db = web.session()
    upsert_aggregated_job(db, company="双源公司", position="岗位X", city="上海",
                          source="飞书", source_id="r1")
    upsert_aggregated_job(db, company="双源公司", position="岗位X", city="上海",
                          source="牛客", source_id="r2")
    db.close()

    r = web.client.get("/aggregate")
    assert r.text.count("双源公司") == 1
    assert ">飞书</span>" in r.text and ">牛客</span>" in r.text
    assert "双源公司" in web.client.get("/aggregate", params={"source": "牛客"}).text
    assert "双源公司" in web.client.get("/aggregate", params={"source": "飞书"}).text


# ---------- 分享模式（口令 + 只读 + 隐藏） ----------


def test_share_mode_auth_readonly_hides_console(web, monkeypatch):
    monkeypatch.setattr(app_module, "SHARE_ENABLED", True)
    monkeypatch.setattr(app_module, "SHARE_USER", "friend")
    monkeypatch.setattr(app_module, "SHARE_PASSWORD", "secret")
    monkeypatch.setattr(app_module, "SHARE_READ_ONLY", True)

    # 无口令 / 错误口令 → 401
    assert web.client.get("/aggregate").status_code == 401
    assert web.client.get("/aggregate", auth=("friend", "bad")).status_code == 401

    # 正确口令 → 正常浏览，但写操作控件已隐藏
    r = web.client.get("/aggregate", auth=("friend", "secret"))
    assert r.status_code == 200
    assert "手动同步飞书" not in r.text
    assert "xhs-login-badge" not in web.client.get("/xhs", auth=("friend", "secret")).text
    assert 'name="company"' not in web.client.get("/", auth=("friend", "secret")).text

    # 只读：POST 一律 403；登录相关接口禁用
    assert web.client.post("/aggregate/sync", auth=("friend", "secret")).status_code == 403
    assert web.client.get("/xhs/login/status", auth=("friend", "secret")).status_code == 403


def test_share_mode_hidden_pages(web, monkeypatch):
    monkeypatch.setattr(app_module, "SHARE_ENABLED", True)
    monkeypatch.setattr(app_module, "SHARE_PASSWORD", "secret")
    monkeypatch.setattr(app_module, "SHARE_READ_ONLY", True)
    monkeypatch.setattr(app_module, "SHARE_HIDDEN", ["/"])
    assert web.client.get("/", auth=("friend", "secret")).status_code == 403
    assert web.client.get("/aggregate", auth=("friend", "secret")).status_code == 200


def test_share_mode_local_admin_bypass(web, monkeypatch):
    """本机直连（无 CF 头）= 管理员：免口令、完整权限；外部访客仍受限。"""
    from fastapi.testclient import TestClient
    monkeypatch.setattr(app_module, "SHARE_ENABLED", True)
    monkeypatch.setattr(app_module, "SHARE_PASSWORD", "secret")
    monkeypatch.setattr(app_module, "SHARE_READ_ONLY", True)
    monkeypatch.setattr(app_module, "SHARE_LOCAL_ADMIN", True)

    # The sync control is rendered only for an enabled connector.
    monkeypatch.setattr(app_module, "_aggregator_channels", lambda: [{"name": "飞书", "enabled": True}])
    with TestClient(app_module.app, client=("127.0.0.1", 12345)) as local:
        r = local.get("/aggregate")
        assert r.status_code == 200
        assert "手动同步飞书" in r.text            # 管理员完整界面
    with TestClient(app_module.app, client=("203.0.113.9", 555)) as remote:
        assert remote.get("/aggregate").status_code == 401


# ---------- Chrome 书签桥（FR-013） ----------


def test_bookmarks_sync_imports_tree(web):
    """书签树推送到 /api/bookmarks/sync：入库 + 幂等（模拟本机扩展）。"""
    tree = [{"title": "", "children": [
        {"title": "书签栏", "children": [
            {"title": "已投", "children": [
                {"title": "海信招聘—海信集团招聘官网",
                 "url": "https://jobs.hisense.com/personal/deliveryRecord"},
            ]},
        ]},
    ]}]
    with TestClient(app_module.app, client=("127.0.0.1", 12345)) as local:
        r = local.post("/api/bookmarks/sync", json={"tree": tree})
        assert r.status_code == 200
        assert r.json() == {"new": 1, "updated": 0, "deleted": 0, "kept": 0,
                            "skipped": 0, "total": 1}

        r2 = local.post("/api/bookmarks/sync", json={"tree": tree})
        assert r2.json() == {"new": 0, "updated": 0, "deleted": 0, "kept": 0,
                             "skipped": 1, "total": 1}

    db = web.session()
    jobs = list_jobs(db)
    db.close()
    assert len(jobs) == 1 and jobs[0].status.value == "已投"


def test_bookmarks_sync_rejects_external(web):
    """带 cf-connecting-ip（隧道外部访客）一律 403。"""
    r = web.client.post("/api/bookmarks/sync", json={"tree": []},
                        headers={"cf-connecting-ip": "203.0.113.9"})
    assert r.status_code == 403


def test_bookmarks_sync_bad_payload(web):
    """tree 不是数组 → 400。"""
    with TestClient(app_module.app, client=("127.0.0.1", 12345)) as local:
        assert local.post("/api/bookmarks/sync",
                          json={"tree": "nope"}).status_code == 400


# ---------- 投递跟踪：公司名可点击 ----------


def test_home_company_name_links_to_url(web):
    """首页公司名可点击跳转原始链接（书签导入的行没有岗位名也能点进原页面）。"""
    web.client.post("/jobs", data={"company": "链接测试公司", "position": "岗位名",
                                   "link": "https://link-test.example/apply"})
    page = web.client.get("/")
    assert page.status_code == 200
    assert 'href="https://link-test.example/apply"' in page.text
    assert "链接测试公司" in page.text


def test_home_hierarchy_parent_child(web):
    """一级（站点）+ 二级（岗位）分组展示：父行显示子岗位数、子行挂在父行下。"""
    db = web.session()
    parent = create_job(db, company="国聘站点", position="", date=date(2026, 9, 27),
                        link="https://c.iguopin.example/job/apply")
    create_job(db, company="中远海运能源", position="数据分析师",
               date=date(2026, 9, 27), parent_id=parent.id,
               link="https://c.iguopin.example/job/detail/1")
    db.close()

    page = web.client.get("/")
    assert page.status_code == 200
    assert "国聘站点" in page.text and "中远海运能源" in page.text
    assert "1 个岗位" in page.text
    assert 'class="row-child"' in page.text


# ---------- 小红书博主监控（FR-015） ----------


def test_xhs_blogger_add_and_listed(web, monkeypatch):
    monkeypatch.setattr(xhs_crawler, "resolve_user",
                        lambda ident: {"user_id": "6417d1dd0000000011020325",
                                       "nickname": "Xx", "red_id": "5521075000"})
    r = web.client.post("/xhs/bloggers", data={"identifier": "5521075000"})
    assert r.status_code == 200
    page = web.client.get("/xhs")
    assert "博主监控" in page.text
    assert "Xx" in page.text and "5521075000" in page.text
    assert "立即同步博主" in page.text
    assert "已启用配置" in page.text
    assert ">监控中<" not in page.text


def test_xhs_blogger_add_error_shown(web, monkeypatch):
    def boom(ident):
        raise xhs_crawler.XhsCrawlError("没找到匹配的用户")

    monkeypatch.setattr(xhs_crawler, "resolve_user", boom)
    r = web.client.post("/xhs/bloggers", data={"identifier": "找不到的"})
    assert r.status_code == 200
    assert "没找到匹配的用户" in r.text


def test_xhs_blogger_toggle_and_delete(web):
    db = web.session()
    b = add_xhs_blogger(db, user_id="a" * 24, red_id="123", nickname="甲")
    db.close()
    assert web.client.post(f"/xhs/bloggers/{b.id}/toggle").status_code == 200
    db = web.session()
    assert list_xhs_bloggers(db)[0].enabled == 0
    db.close()
    assert web.client.post(f"/xhs/bloggers/{b.id}/delete").status_code == 200
    db = web.session()
    assert list_xhs_bloggers(db) == []
    db.close()


def test_xhs_blogger_filter_and_badge(web):
    db = web.session()
    uid = "b" * 24
    upsert_xhs_post(db, note_id="nb1", title="博主帖标题", author="Xx",
                    source="博主", blogger_user_id=uid)
    upsert_xhs_post(db, note_id="nk1", title="关键词帖标题", author="路人")
    db.close()

    page = web.client.get("/xhs")
    assert "博主帖标题" in page.text and "博主帖" in page.text
    filtered = web.client.get(f"/xhs?blogger={uid}")
    assert "博主帖标题" in filtered.text
    assert "关键词帖标题" not in filtered.text
    assert "只看该博主的帖子" in filtered.text


def test_xhs_blogger_sync_state(web):
    r = web.client.get("/xhs/bloggers/sync/state")
    assert r.status_code == 200 and r.json() == {"running": False}
