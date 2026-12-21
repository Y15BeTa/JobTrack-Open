"""FR-016/017 and NFR-005: preservation, provenance, persistence and local UI."""
import json
import re
import shutil
import sqlite3
import subprocess
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

import app as app_module
from src.store.db import create_job, create_tables, list_jobs, make_engine, make_session_factory, update_job_status
from src.store.models import Base, Job, JobStatus
from src.store.workspace import ConflictError, delete_job_round, export_workspace, save_job_round, save_record, save_taxonomy, state
from src.workspace import backup_database

pytestmark = pytest.mark.offline


@pytest.fixture
def store():
    engine = make_engine("sqlite:///:memory:")
    create_tables(engine)
    factory = make_session_factory(engine)
    with factory() as session:
        yield session
    engine.dispose()


def job_data(**extra):
    return {"company": "Example", "position": "Agent intern", "status": "线索", "city": "待核实", **extra}


def test_workspace_uses_existing_jobs_and_preserves_unknown_application_date(store):
    result = save_record(store, "jobs", job_data(tags=["Agent", "春招"]))
    assert len(list_jobs(store)) == 1
    assert state(store)["jobs"][0]["data"]["application_date"] == ""
    assert result["data"]["status"] == "线索"
    assert result["data"]["tags"] == ["Agent", "春招"]


def test_old_records_are_visible_and_status_changes_invalidate_stale_editor(store):
    old = create_job(store, company="Existing", position="Developer", date=date(2026, 9, 1))
    record = state(store)["jobs"][0]
    assert record["data"]["application_date"] == ""
    update_job_status(store, old.id, JobStatus.INTERVIEW)
    with pytest.raises(ConflictError):
        save_record(store, "jobs", job_data(company="Existing"), old.id, record["revision"])
    assert store.get(Job, old.id).status == JobStatus.INTERVIEW


def test_sources_company_taxonomy_and_real_application_date(store):
    source = save_record(store, "sources", {"name": "Official index", "url": "https://example.org/jobs"})
    company = save_record(store, "companies", {"name": "Example", "tags": ["自定义分类"], "ownership": "民企"})
    job = save_record(store, "jobs", job_data(company_id=company["id"], source_ids=[source["id"]], application_date="2026-12-08", status="已投"))
    assert job["data"]["application_date"] == "2026-12-08"
    assert store.get(Job, job["id"]).date == date(2026, 12, 8)
    assert state(store)["companies"][0]["data"]["monitor_enabled"] is False
    taxonomy = state(store)["taxonomy"]
    taxonomy["tags"] = ["另一种分类"]
    save_taxonomy(store, taxonomy)
    assert state(store)["companies"][0]["data"]["tags"] == ["自定义分类"]
    assert export_workspace(store)["history"]


def test_missing_source_and_dangerous_url_are_rejected(store):
    with pytest.raises(ValueError, match="信息源不存在"):
        save_record(store, "jobs", job_data(source_ids=[9999]))
    with pytest.raises(ValueError, match="http"):
        save_record(store, "sources", {"name": "Bad", "url": "javascript:alert(1)"})


def test_file_database_persistence_and_complete_backup(tmp_path):
    path = tmp_path / "jobs.db"
    engine = make_engine("sqlite:///" + str(path))
    create_tables(engine)
    with make_session_factory(engine)() as session:
        save_record(session, "jobs", job_data(status="面试", source_note="原始来源"))
    backup = backup_database(engine)
    engine.dispose()
    engine = make_engine("sqlite:///" + str(path))
    with make_session_factory(engine)() as session:
        assert state(session)["jobs"][0]["data"]["status"] == "面试"
    with sqlite3.connect(backup) as connection:
        assert connection.execute("SELECT status FROM jobs").fetchone()[0] == "面试"
        assert connection.execute("SELECT COUNT(*) FROM workspace_events").fetchone()[0] == 1
    engine.dispose()


def test_migration_preserves_old_job_and_is_idempotent(tmp_path):
    engine = make_engine("sqlite:///" + str(tmp_path / "legacy.db"))
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE jobs (id INTEGER PRIMARY KEY, company VARCHAR(200), position VARCHAR(200), platform VARCHAR(100), date DATE, status VARCHAR(20), link TEXT, note TEXT, parent_id INTEGER, created_at DATETIME)"))
        connection.execute(text("INSERT INTO jobs VALUES(1,'Legacy','Role','','2026-09-01','已投','','original',NULL,'2026-09-01 00:00:00')"))
        connection.execute(text("CREATE TABLE monitored_companies (id INTEGER PRIMARY KEY, name VARCHAR(200), url TEXT, board VARCHAR(50), enabled INTEGER, created_at DATETIME)"))
        connection.execute(text("INSERT INTO monitored_companies VALUES(1,'Existing company','','',1,'2026-09-01 00:00:00')"))
    create_tables(engine)
    create_tables(engine)
    with make_session_factory(engine)() as session:
        row = state(session)["jobs"][0]
        assert row["data"]["company"] == "Legacy"
        assert row["data"]["note"] == "original"
        assert row["data"]["application_date"] == "2026-09-01"
        assert state(session)["companies"][0]["data"]["name"] == "Existing company"
    engine.dispose()


@pytest.fixture
def web():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    def override():
        with factory() as session:
            yield session
    app_module.app.dependency_overrides[app_module.get_db] = override
    with TestClient(app_module.app, client=("127.0.0.1", 50001)) as client:
        yield client
    app_module.app.dependency_overrides.clear()
    engine.dispose()


HEADERS = {"X-JobTrack-Request": "workspace"}


def test_job_round_is_event_level_and_never_changes_job_status(store):
    """FR-025: a missed round is an event, not a terminal opportunity status."""
    job = save_record(store, "jobs", job_data(status="已投"))
    ev = save_job_round(store, {"job_id": job["id"], "occurred_on": "2026-10-29", "stage": "笔试",
                                "result": "未参加（仅本次）", "note": "途虎笔试", "source": "用户确认"})
    assert ev["job_id"] == job["id"] and ev["result"] == "未参加（仅本次）"
    assert state(store)["jobs"][0]["data"]["status"] == "已投"
    assert state(store)["rounds"] == [ev]
    assert state(store)["round_options"]["stages"] == ["投递", "测评", "笔试", "面试", "AI面试", "结果", "其他"]
    edited = save_job_round(store, {"job_id": job["id"], "occurred_on": "2026-10-29", "stage": "笔试",
                                    "result": "未参加（仅本次）", "note": "补充：后续可再投", "source": "用户确认"}, ev["id"])
    assert edited["note"].endswith("后续可再投")
    assert state(store)["jobs"][0]["data"]["status"] == "已投"
    with pytest.raises(ValueError):
        save_job_round(store, {"job_id": job["id"], "occurred_on": "2026-10-29", "stage": "未知环节", "result": "已参加"})
    delete_job_round(store, ev["id"])
    assert state(store)["rounds"] == []
    assert state(store)["jobs"][0]["data"]["status"] == "已投"


def test_workspace_round_routes_keep_status_and_support_export(web):
    job = web.post("/api/workspace/save/jobs", json={"data": job_data(status="已投")}, headers=HEADERS).json()
    data = {"job_id": job["id"], "occurred_on": "2026-10-29", "stage": "笔试", "result": "未参加（仅本次）",
            "note": "途虎笔试", "source": "用户确认"}
    assert web.post("/api/workspace/round/save", json={"data": data}).status_code == 403
    saved = web.post("/api/workspace/round/save", json={"data": data}, headers=HEADERS)
    assert saved.status_code == 200
    assert saved.json()["result"] == "未参加（仅本次）"
    assert web.get("/api/workspace/data").json()["jobs"][0]["data"]["status"] == "已投"
    assert len(web.get("/api/workspace/data").json()["rounds"]) == 1
    assert web.get("/api/workspace/export.json").json()["rounds"][0]["id"] == saved.json()["id"]
    assert web.post("/api/workspace/round/save", json={"data": {**data, "stage": "bad"}}, headers=HEADERS).status_code == 422
    assert web.post("/api/workspace/round/delete", json={"id": saved.json()["id"]}, headers=HEADERS).status_code == 200
    assert web.get("/api/workspace/data").json()["rounds"] == []


def test_workspace_routes_save_edit_export_and_archive(web):
    assert web.get("/workspace").status_code == 200
    result = web.post("/api/workspace/save/jobs", json={"data": job_data()}, headers=HEADERS)
    assert result.status_code == 200
    assert "未记录" in web.get("/").text
    row = result.json()
    edited = web.post("/api/workspace/save/jobs", json={"id": row["id"], "revision": row["revision"], "data": job_data(status="准备中", archived=True)}, headers=HEADERS)
    assert edited.status_code == 200
    assert web.get("/api/workspace/data").json()["jobs"][0]["data"]["archived"] is True
    assert web.post("/api/workspace/save/jobs", json={"id": row["id"], "revision": row["revision"], "data": job_data()}, headers=HEADERS).status_code == 409
    exported = web.get("/api/workspace/export.json")
    assert exported.json()["format"] == "jobtrack-workspace-v1"
    assert len(exported.json()["history"]) == 2


def test_workspace_rejects_external_reads_and_cross_site_writes(web):
    assert web.get("/api/workspace/data", headers={"cf-connecting-ip": "203.0.113.1"}).status_code == 403
    assert web.post("/api/workspace/save/jobs", json={"data": job_data()}).status_code == 403
    assert web.post("/api/workspace/save/jobs", json={"data": job_data()}, headers={**HEADERS, "Origin": "https://example.org"}).status_code == 403


def test_invalid_workspace_request_preserves_records(web):
    assert web.post("/api/workspace/save/jobs", json={"data": job_data(status="made up")}, headers=HEADERS).status_code == 422
    assert web.post("/api/workspace/save/jobs", json={"data": job_data(application_date="not-a-date")}, headers=HEADERS).status_code == 422
    assert web.get("/api/workspace/data").json()["jobs"] == []


def test_shared_navigation_and_current_page(web):
    """FR-022: all routes expose the same destinations, with one current page."""
    expected = None
    for path in ("/workspace", "/aggregate", "/xhs", "/report", "/monitor", "/"):
        response = web.get(path)
        assert response.status_code == 200
        assert '/static/jobtrack.css' in response.text
        nav = re.search(r"<nav\b[^>]*>(.*?)</nav>", response.text, re.S).group(1)
        links = re.findall(r'<a [^>]*href="([^"]+)"[^>]*>([^<]+)</a>', nav)
        if expected is None:
            expected = links
            assert {href for href, _ in links} >= {
                "/workspace", "/workspace#companies", "/workspace#sources", "/workspace#taxonomy",
                "/aggregate", "/xhs#bloggers", "/report", "/monitor", "/",
            }
        assert links == expected
        active = re.findall(r'<a [^>]*href="([^"]+)"[^>]*aria-current="page"', nav)
        assert active == ["/xhs#bloggers" if path == "/xhs" else path]


def test_workspace_discovery_navigation_and_legacy_controls(web, monkeypatch):
    """Navigation must expose existing discovery tools without starting them."""
    original = app_module.cfg
    def configured(*keys, default=None):
        if keys == ("sources", "aggregators"):
            return {"feishu": {"enabled": True}, "nowcoder": {"enabled": True}}
        if keys == ("sources", "aggregators", "nowcoder", "enabled"):
            return True
        return original(*keys, default=default)
    monkeypatch.setattr(app_module, "cfg", configured)
    page = web.get("/workspace").text
    assert 'href="/aggregate"' in page
    assert 'href="/xhs#bloggers"' in page
    assert "飞书 / 牛客导入" in page
    assert "公共信息渠道" in page
    assert "公司与机构" in page
    aggregate = web.get("/aggregate").text
    assert 'action="/aggregate/sync"' in aggregate
    assert 'action="/aggregate/sync-nowcoder"' in aggregate
    assert "每天 09:00 自动同步" not in aggregate
    xhs = web.get("/xhs").text
    assert 'action="/xhs/bloggers"' in xhs
    assert 'action="/xhs/crawl"' in xhs
    assert "每日 09:00 自动同步一次" not in xhs
    assert ">监控中<" not in xhs
    for route in ["/", "/aggregate", "/xhs", "/monitor"]:
        assert 'href="/workspace#companies"' in web.get(route).text


def test_compact_form_does_not_invent_dates_or_drop_history(web):
    web.post('/jobs', data={'company':'Research Lab','position':'RA','status':'准备中'})
    url = '/api/workspace/data'
    item = web.get(url).json()['jobs'][0]
    assert not item['data']['application_date']
    assert item['data']['validity'] == '待核实'
    web.post('/jobs/1/status', data={'status':'已投','date_str':'2026-12-12'})
    item = web.get(url).json()['jobs'][0]
    assert item['data']['application_date'] == '2026-12-12'
    assert len(web.get('/api/workspace/history/jobs/1').json()) == 2
    web.post('/api/workspace/save/jobs', headers=HEADERS, json={'id':1,'revision':item['revision'],
             'data':job_data(company='Research Lab', status='已投', archived=True, resume='dev-v1')})
    assert 'Research Lab' not in web.get('/').text
    assert web.get(url).json()['jobs'][0]['data']['resume'] == 'dev-v1'


def test_collect_once_and_preserve_user_edits(web):
    for role in ['研究助理','博士项目']:
        web.post('/aggregate/add', data={'company':'University','position':role,'city':'上海/北京','link':'https://example.org/jobs'})
    url = '/api/workspace/collect/1'
    assert web.post(url).status_code == 403
    assert web.post(url,headers={**HEADERS,'Origin':'https://example.org'}).status_code == 403
    assert web.post('/api/workspace/collect/999', headers=HEADERS).status_code == 404
    item = web.post(url,headers=HEADERS).json()
    assert item['data']['status'] == '线索' and item['data']['city'] != '上海'
    assert item['data']['source_url'] == 'https://example.org/jobs'
    updated = web.post('/api/workspace/save/jobs', headers=HEADERS, json={'id':item['id'],'revision':item['revision'],
       'data':job_data(company='University',position='RA',status='面试',next_on='2027-01-01')}).json()
    assert web.post(url,headers=HEADERS).json() == updated
    assert '研究助理' not in web.get('/aggregate?pool=new').text
    assert '博士项目' in web.get('/aggregate?pool=new').text
    assert '研究助理' not in web.get('/aggregate?city=sh').text
    assert '研究助理' in web.get('/aggregate', params={'city': '北京'}).text
    assert '研究助理' not in web.get('/aggregate', params={'city': '广州'}).text
    assert '面试' in web.get('/aggregate?pool=saved').text
    web.post('/api/workspace/collect/2',headers=HEADERS)
    assert len(web.get('/api/workspace/data').json()['jobs']) == 2


def test_source_deadline_is_fresh_and_application_is_independent(store):
    from src.scheduler.feishu_sync import import_rows
    from src.store.db import list_aggregated_jobs
    from src.store.workspace import collect, discovery
    row = dict(company='Test', position='Developer', city_names=['上海'],batch_names=['秋招'],deadline='2026-12-16')
    import_rows(store,[row]); source = list_aggregated_jobs(store)[0]
    original = collect(store,source.id)
    assert original['data']['deadline']=='2026-12-16'
    import_rows(store,[dict(row,deadline='2026-12-23')]); store.refresh(source)
    assert '2026-12-23' in source.note
    source.note='私人备注';store.commit()
    import_rows(store,[dict(row,deadline='2026-12-28')]);store.refresh(source)
    assert source.note=='私人备注' and discovery(source)['deadline']=='2026-12-28'
    assert collect(store,source.id)==original
    assert state(store)['jobs'][0]['source_change']['deadline']=='2026-12-28'
    latest = state(store)['jobs'][0]
    save_record(store,'jobs',job_data(company='Test',position='Developer'),original['id'],
                latest['revision'],reviewed=latest['source_change'])
    assert 'source_change' not in state(store)['jobs'][0]
    import_rows(store,[dict(row,batch_names=['春招'])]); store.refresh(source)
    assert collect(store,source.id)['id'] != original['id']


def test_shared_website_and_ambiguous_deadlines(store):
    from src.scheduler.feishu_sync import import_rows
    from src.store.db import list_aggregated_jobs
    from src.store.workspace import collect, filter_discovery, collection_key
    row = dict(company='College', position='RA', city_names=['上海'],
               deadline='招满为止', link='https://example.org/careers')
    changes = {}
    import_rows(store,[row,row,dict(row,position='Developer',deadline='2030/11/9')],changes=changes)
    assert changes == {'new':2,'unchanged':1}
    roles = {a.position:a for a in list_aggregated_jobs(store)}
    first=collect(store,roles['RA'].id)
    assert not first['data'].get('deadline') and '招满为止' in first['data']['source_note']
    remaining=filter_discovery(store,list(roles.values()),pool='new',local=True)
    assert len(remaining)==1 and remaining[0].related[0][0]==first['id']
    with pytest.raises(ConflictError):
        collect(store,remaining[0].id,collection_key(roles['RA']))
    second=collect(store,remaining[0].id)
    assert second['data']['deadline']=='2030-11-09' and second['id']!=first['id']
    assert not any(r.related or r.saved for r in filter_discovery(store,list(roles.values())))


def test_default_job_view_merges_history_and_status_filters_it():
    """FR-023: historical validity stays visible by default, with status as the filter."""
    source = Path(__file__).resolve().parents[1] / "static" / "opportunities.js"
    node = shutil.which("node")
    if not node:
        pytest.skip("node is required for JS view regression test")
    script = r"""
const fs = require('fs'), vm = require('vm');
const ctx = vm.createContext({entity: 'jobs', filters: {}, console});
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), ctx);
ctx.db = {rounds: [
  {job_id: 101, stage: '笔试', result: '已参加'},
  {job_id: 102, stage: '面试', result: '已参加'},
  {job_id: 103, stage: 'AI面试', result: '已参加'},
  {job_id: 103, stage: '笔试', result: '未参加（仅本次）'},
  {job_id: 104, stage: '测评', result: '已参加'}
]};
const result = vm.runInContext(`(() => {
  const submittedHistory = {status: '已投', validity: '历史待复核', application_date: '2026-09-27'};
  const pendingHistory = {status: '待投', validity: '历史待复核'};
  const mv = (v, d, r) => {filters.view = v; return matchView(d, r)};
  return {
    views: Object.keys(viewsForJobs),
    defaultSubmitted: matchView(submittedHistory),
    defaultPending: matchView(pendingHistory),
    submitted: (filters.view = '已投后续', matchView(submittedHistory)),
    records: (filters.view = '投递记录（含已结束）', matchView(submittedHistory)),
    historicalView: (filters.view = '历史待复核', matchView(submittedHistory)),
    written: mv('笔试', {}, {id: 101}),
    interviewed: mv('真人面试', {}, {id: 102}),
    aiInterviewed: mv('AI 面试', {}, {id: 103}),
    assessed: mv('测评', {}, {id: 104}),
    missedWritten: mv('笔试', {}, {id: 103}),
    statusOnly: mv('笔试', {status: '笔试'}, {id: 999}),
    mergedRemoved: !Object.hasOwn(viewsForJobs, '笔试 / 面试'),
    focus: mv('最关注', {priority: '最关注'}, {id: 1}),
    focusTag: mv('最关注', {priority: '先了解', tags: ['最关注']}, {id: 1}),
    focusNo: mv('最关注', {priority: '跟进中'}, {id: 1}),
    expiredRemoved: !Object.hasOwn(viewsForJobs, '到期跟进')
  };
})()`, ctx);
process.stdout.write(JSON.stringify(result));
"""
    out = subprocess.run(
        [node, "-", str(source)], input=script, encoding="utf-8", capture_output=True, check=True,
    )
    result = json.loads(out.stdout)
    assert result["views"][0] == "全部机会"
    assert "当期机会" not in result["views"]
    assert result["defaultSubmitted"] is True
    assert result["defaultPending"] is True
    assert result["submitted"] is True
    assert result["records"] is True
    assert result["historicalView"] is True
    assert result["written"] is True
    assert result["interviewed"] is True
    assert result["aiInterviewed"] is True
    assert result["assessed"] is True
    assert result["missedWritten"] is False
    assert result["statusOnly"] is False
    assert result["mergedRemoved"] is True
    assert result["focus"] is True
    assert result["focusTag"] is True
    assert result["focusNo"] is False
    assert result["expiredRemoved"] is True



def test_workspace_has_visible_exam_interview_stat_shortcut():
    root = Path(__file__).resolve().parents[1]
    js = (root / "static" / "opportunities.js").read_text(encoding="utf-8")
    html = (root / "templates" / "workspace.html").read_text(encoding="utf-8")
    assert "stats.innerHTML=['七天内截止','待投与准备中','已投后续','最关注','测评','笔试','AI 面试','真人面试']" in js
    assert "const isCard=['七天内截止','待投与准备中','已投后续','测评','笔试','AI 面试','真人面试','最关注']" in html
    assert "grid-template-columns:repeat(4,minmax(110px,1fr))" in html
    assert "attendedFlowCount" in js
    assert "已做-${view}" in js


def test_workspace_job_rows_expand_details(web):
    """点击机会行弹出浮动详情框；点框外/关闭按钮可关。"""
    page = web.get("/workspace").text
    assert "data-job-row=" in page
    assert "data-expand=" in page
    assert 'id="job-detail-dialog"' in page
    assert "function jobDetailHTML(" in page
    assert "function openJobDetail(" in page
    assert "dlg.showModal()" in page
    assert "if(ev.target===$('job-detail-dialog'))$('job-detail-dialog').close()" in page
    assert "job-detail-row" not in page
    assert "toggleJobDetail" not in page
    assert "点击任意一行弹出详情（点框外关闭）" in page


def test_workspace_jobs_intro_banner_removed(web):
    """用户要求：我的机会页顶部「浏览含上海的未收集公告」提示条已删除，其它 tab 的说明保留。"""
    page = web.get("/workspace").text
    assert "浏览含上海的未收集公告" not in page
    assert "或直接新增公司岗位、学校项目和实验室机会" not in page
    assert "公司资料负责回答" in page
    assert "只有具体公告时" in page
