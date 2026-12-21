"""JobTrack — FastAPI 入口与路由。

栏目：投递跟踪（/）、汇总招聘（/aggregate）、招聘监控（/monitor）、
小红书画板（/xhs）、AI 日报（/report）。
数据访问统一走 src/store/，配置统一走 src/config.py。
"""
from __future__ import annotations

import base64
import hmac
import json
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import HTTPException, Depends, FastAPI, Form, Query, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from src.config import get as cfg
from src.crawler import feishu_crawler, nowcoder_crawler, xhs_crawler
from src.scheduler import feishu_sync, nowcoder_sync
from src.store.db import (
    create_tables, delete_job, list_jobs, make_engine, make_session_factory,
    add_company, delete_company, list_companies, toggle_company,
    list_xhs_posts, list_comments_for_notes, latest_report,
    upsert_aggregated_job, list_aggregated_jobs, count_aggregated_by_source,
    count_industry_tokens, split_industry, split_sources,
    count_biz_types, normalize_biz_type,
    delete_aggregated_job,
    create_crawl_task, delete_crawl_task, list_crawl_tasks,
    add_xhs_blogger, list_xhs_bloggers, set_xhs_blogger_enabled, delete_xhs_blogger,
    count_posts_by_blogger,
)
from src.store.bookmarks import import_bookmark_tree
from src.store.models import JobStatus
from src.store import workspace as desk

HOST = cfg("app", "host", default="127.0.0.1")
PORT = cfg("app", "port", default=8000)
DEBUG = cfg("app", "debug", default=False)

# ---------- 分享模式（给朋友看：口令 + 只读） ----------
# 优先级：环境变量 JOBTRACK_SHARE(1/0) > config 的 share.enabled
_share_env = os.environ.get("JOBTRACK_SHARE", "").strip().lower()
if _share_env in ("1", "true", "yes", "on"):
    SHARE_ENABLED = True
elif _share_env in ("0", "false", "no", "off"):
    SHARE_ENABLED = False
else:
    SHARE_ENABLED = bool(cfg("share", "enabled", default=False))
SHARE_USER = str(cfg("share", "username", default="friend") or "friend")
SHARE_PASSWORD = str(cfg("share", "password", default="") or "")
SHARE_READ_ONLY = bool(cfg("share", "read_only", default=True))
SHARE_HIDDEN = [str(p) for p in (cfg("share", "hidden_pages", default=[]) or [])]
SHARE_LOCAL_ADMIN = bool(cfg("share", "allow_local_admin", default=True))


def _is_local_admin(request: Request) -> bool:
    """本机直连（未经过 Cloudflare 隧道）视为管理员：不受分享模式限制。

    经隧道的请求会带 cf-connecting-ip 头，一律按外部访客处理。
    """
    if not SHARE_LOCAL_ADMIN:
        return False
    if request.headers.get("cf-connecting-ip"):
        return False
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost")

# 测试环境可用 JOBTRACK_DB_URL 覆盖数据库（避免触碰真实数据）
_db_url = os.environ.get("JOBTRACK_DB_URL") or cfg("database", "url", default="sqlite:///./data/jobtrack.db")
engine = make_engine(_db_url)
create_tables(engine)
SessionLocal = make_session_factory(engine)

BASE_DIR = Path(__file__).resolve().parent
app = FastAPI(title="JobTrack", debug=DEBUG)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
def _share_context(request: Request) -> dict:
    """给模板的分享状态：仅外部访客受限（本机直连 = 管理员完整权限）。"""
    return {"share_restricted": SHARE_ENABLED and not _is_local_admin(request)}


templates = Jinja2Templates(directory=str(BASE_DIR / "templates"),
                            context_processors=[_share_context])


def _to_local(dt: datetime | None) -> datetime | None:
    """把数据库中的 UTC 时间转为本地时区（展示用）。"""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).astimezone()


templates.env.filters["localtime"] = (
    lambda dt, fmt="%m-%d %H:%M": _to_local(dt).strftime(fmt) if dt else ""
)


def _application_date(job):
    """Keep recorded-on dates out of the legacy application-date column."""
    return desk.pack('jobs', job)['data'].get('application_date') or '未记录'


templates.env.filters["application_date"] = _application_date


@app.middleware("http")
async def share_mode_guard(request: Request, call_next):
    """分享模式：口令校验（浏览器弹窗）+ 只读限制 + 隐藏栏目；未开启时零开销。"""
    if not SHARE_ENABLED or _is_local_admin(request):
        return await call_next(request)
    if SHARE_PASSWORD:
        header = request.headers.get("authorization", "")
        ok = False
        if header.lower().startswith("basic "):
            try:
                user, _, pwd = base64.b64decode(header[6:]).decode("utf-8").partition(":")
                ok = (hmac.compare_digest(user, SHARE_USER)
                      and hmac.compare_digest(pwd, SHARE_PASSWORD))
            except (ValueError, UnicodeDecodeError):
                ok = False
        if not ok:
            return Response(status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="JobTrack"'})
    if SHARE_READ_ONLY:
        if request.method == "POST":
            return Response("分享模式为只读：操作已禁用", status_code=403)
        if request.url.path.startswith("/xhs/login"):
            return Response("分享模式下不可用", status_code=403)
    if SHARE_HIDDEN and request.url.path in SHARE_HIDDEN:
        return Response("该栏目未开放", status_code=403)
    return await call_next(request)


def get_db():
    """FastAPI 依赖：每个请求一个 session。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


ALL_STATUSES = [s.value for s in JobStatus]

from src.workspace import install_workspace
install_workspace(app, engine, get_db, templates, _is_local_admin)


def _group_jobs(all_jobs: list, status: str | None) -> list[tuple]:
    """整理成一级（站点/书签行）+ 二级（岗位行）分组：[(parent, kids), ...]。

    筛选语义：一级行命中 → 展示其全部二级；未命中 → 只展示命中的二级。
    """
    parents = [j for j in all_jobs if j.parent_id is None]
    children: dict[int, list] = {}
    for j in all_jobs:
        if j.parent_id is not None:
            children.setdefault(j.parent_id, []).append(j)
    groups = []
    for p in parents:
        kids = children.get(p.id, [])
        if status:
            if p.status.value == status:
                groups.append((p, kids))
            else:
                matched = [k for k in kids if k.status.value == status]
                if matched:
                    groups.append((p, matched))
        else:
            groups.append((p, kids))
    return groups


@app.get("/")
def index(request: Request, status: str | None = None, db: Session = Depends(get_db)):
    """首页：展示投递列表（一级站点 + 二级岗位分组；可按状态筛选）。"""
    all_jobs = [j for j in list_jobs(db) if not desk.loads(j.details).get("archived")]
    groups = _group_jobs(all_jobs, status)
    # 统计各状态数量（含二级行），用于筛选栏
    counts = {s: 0 for s in ALL_STATUSES}
    for j in all_jobs:
        counts[j.status.value] += 1
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "groups": groups,
            "statuses": ALL_STATUSES,
            "counts": counts,
            "current_status": status or "",
        },
    )


@app.post("/jobs")
def add_job(
    company: str = Form(...),
    position: str = Form(...),
    plat: str = Form(""),
    date_str: str = Form(""),
    status: str = Form(JobStatus.TODO.value),
    link: str = Form(""),
    note: str = Form(""),
    db: Session = Depends(get_db),
):
    """添加一条投递记录。"""
    try:
        desk.save_record(db, 'jobs', dict(company=company, position=position, platform=plat,
            status=status, link=link, note=note, validity='待核实', application_date=date_str if status in desk.SUBMITTED else ''))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return redirect_to("/")


@app.post("/jobs/{job_id}/delete")
def del_job(job_id: int, db: Session = Depends(get_db)):
    """删除指定投递记录。"""
    delete_job(db, job_id)
    return redirect_to("/")


@app.post("/jobs/{job_id}/status")
def set_job_status(request: Request, job_id: int, status: str = Form(...), date_str: str = Form(""),
                   db: Session = Depends(get_db)):
    """行内更新投递状态（不删记录，直接改状态）。"""
    if status in ALL_STATUSES:
        try:
            desk.compact_status(db, job_id, status, date_str)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return redirect_to(request.headers.get("referer", "/"))


# ---------- Chrome 书签桥（本机扩展推送） ----------


@app.post("/api/bookmarks/sync")
async def bookmarks_sync(request: Request, db: Session = Depends(get_db)):
    """接收 Chrome 扩展推送的书签树，自动维护「待投/已投」投递记录（仅本机）。"""
    if not _is_local_admin(request):
        return Response("仅限本机访问", status_code=403)
    try:
        data = await request.json()
    except ValueError:
        return Response("无效 JSON", status_code=400)
    tree = data.get("tree") if isinstance(data, dict) else data
    if not isinstance(tree, list):
        return Response("tree 字段必须是数组", status_code=400)
    return import_bookmark_tree(db, tree)


# ---------- 小红书画板 ----------


TAG_CAT_LABELS = {
    "info_type": "类型", "audience": "人群", "industry": "行业", "role": "岗位",
    "company": "公司", "city": "城市", "salary": "薪资",
}


def _tags_map(post) -> dict:
    """解析结构化标签（JSON dict）为 {类别: [标签]}；非 dict 格式返回空。"""
    try:
        data = json.loads(post.tags) if post.tags else {}
    except (json.JSONDecodeError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        k: [str(v).strip() for v in (data.get(k) or []) if str(v).strip()]
        for k in TAG_CAT_LABELS
    }


def _tags_href(selected: list[str]) -> str:
    """生成多选标签的筛选链接（点击标签 = 加入/移除选中）。"""
    if not selected:
        return "/xhs"
    return "/xhs?" + urlencode([("tag", t) for t in selected])


@app.get("/xhs")
def xhs(request: Request, tag: list[str] | None = Query(default=None),
        blogger: str | None = Query(default=None),
        blogger_err: str | None = Query(default=None),
        db: Session = Depends(get_db)):
    """小红书画板：帖子列表 + 多选标签筛选（大类分组）+ 博主筛选 + 评论展示。"""
    all_posts = list_xhs_posts(db)
    selected = list(tag or [])
    for p in all_posts:
        p.tags_map = _tags_map(p)
        p.tags_list = [v for vals in p.tags_map.values() for v in vals]
    posts = [p for p in all_posts if all(t in p.tags_list for t in selected)] if selected else all_posts
    if blogger:
        posts = [p for p in posts if p.blogger_user_id == blogger]

    # 顶部筛选栏：按大类分组统计 + 每个标签的切换链接
    cat_counter: dict[str, dict[str, int]] = {k: {} for k in TAG_CAT_LABELS}
    for p in all_posts:
        for cat, vals in p.tags_map.items():
            for v in vals:
                cat_counter[cat][v] = cat_counter[cat].get(v, 0) + 1
    tags_by_cat: dict[str, list[dict]] = {}
    for cat, counter in cat_counter.items():
        if not counter:
            continue
        items = []
        for t, n in sorted(counter.items(), key=lambda kv: -kv[1]):
            if t in selected:
                new_sel = [x for x in selected if x != t]
            else:
                new_sel = selected + [t]
            items.append({
                "name": t, "count": n,
                "href": _tags_href(new_sel),
                "active": t in selected,
            })
        tags_by_cat[cat] = items

    comments_map = list_comments_for_notes(db, [p.note_id for p in posts])
    for p in posts:
        p.comments = comments_map.get(p.note_id, [])
        for c in p.comments:
            c.tags_map = _tags_map(c)
    settings = _xhs_crawl_settings()
    return templates.TemplateResponse(
        request,
        "xhs.html",
        {
            "posts": posts,
            "tags_by_cat": tags_by_cat,
            "selected": selected,
            "cat_labels": TAG_CAT_LABELS,
            "tasks": list_crawl_tasks(db),
            "task_status_labels": TASK_STATUS_LABELS,
            "login_account": _read_json_file(XHS_ACCOUNT_PATH),
            "crawl_default_limit": settings["default_limit"],
            "crawl_max_limit": settings["max_limit"],
            "crawl_keywords": settings["keywords"],
            "bloggers": list_xhs_bloggers(db),
            "blogger_counts": count_posts_by_blogger(db),
            "blogger_filter": blogger or "",
            "blogger_err": blogger_err or "",
        },
    )


# ---------- 小红书爬虫控制台（FR-012） ----------


XHS_QR_PATH = BASE_DIR / "data" / "xhs_qr.png"
XHS_LOGIN_STATE_PATH = BASE_DIR / "data" / "xhs_login_state.json"
XHS_ACCOUNT_PATH = BASE_DIR / "data" / "xhs_account.json"

TASK_STATUS_LABELS = {
    "pending": "排队中", "running": "进行中", "done": "完成",
    "failed": "失败", "canceled": "已取消",
}

_xhs_login_proc = None  # 当前扫码登录子进程（进程内全局）


def _xhs_crawl_settings() -> dict:
    """读取 config 中的抓取参数（带默认值兜底）。"""
    return {
        "default_limit": int(cfg("sources", "xiaohongshu", "default_limit", default=10) or 10),
        "max_limit": int(cfg("sources", "xiaohongshu", "max_limit", default=20) or 20),
        "keywords": [str(k) for k in (cfg("sources", "xiaohongshu", "keywords", default=[]) or [])],
    }


def _read_json_file(path: Path) -> dict:
    """读取 JSON 文件（不存在或损坏时返回空 dict）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json_file(path: Path, data: dict) -> None:
    """写入 JSON 文件（自动建父目录）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _start_login_process() -> bool:
    """启动（或重启）扫码登录子进程；返回是否成功拉起。"""
    global _xhs_login_proc
    tool_python = (cfg("sources", "xiaohongshu", "tool_python", default="") or "").strip()
    if not tool_python:
        return False
    if _xhs_login_proc is not None and _xhs_login_proc.poll() is None:
        _xhs_login_proc.terminate()
        try:
            _xhs_login_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _xhs_login_proc.kill()
    script = str(BASE_DIR / "src" / "crawler" / "xhs_login.py")
    try:
        _xhs_login_proc = subprocess.Popen(
            [tool_python, script],
            cwd=str(BASE_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as e:
        print(f"[xhs] 无法启动登录进程：{e}")
        _xhs_login_proc = None
        return False
    return True


@app.get("/xhs/login/status")
def xhs_login_status():
    """现场查询登录状态（1 次低风险请求），登录成功时缓存到 data/xhs_account.json。"""
    info = xhs_crawler.check_login()
    info["cookie_saved_at"] = xhs_crawler.cookie_saved_at()
    info["checked_at"] = datetime.now().isoformat(timespec="seconds")
    if info.get("authenticated"):
        _write_json_file(XHS_ACCOUNT_PATH, info)
    return info


@app.post("/xhs/login/start")
def xhs_login_start():
    """启动扫码登录子进程（重复点击 = 重新生成二维码）。"""
    started = _start_login_process()
    return {
        "started": started,
        "message": "" if started else "未配置 tool_python 路径（见 config.local.yaml）",
    }


@app.get("/xhs/login/state")
def xhs_login_state():
    """扫码登录的当前状态（供网页轮询）。"""
    state = _read_json_file(XHS_LOGIN_STATE_PATH)
    running = _xhs_login_proc is not None and _xhs_login_proc.poll() is None
    qr_mtime = XHS_QR_PATH.stat().st_mtime if XHS_QR_PATH.exists() else 0
    return {
        "state": state.get("state", "idle"),
        "message": state.get("message", ""),
        "updated_at": state.get("updated_at", 0),
        "qr_mtime": qr_mtime,
        "running": running,
    }


@app.get("/xhs/login/qr.png")
def xhs_login_qr():
    """返回最新登录二维码图片（禁用缓存，避免扫到旧码）。"""
    if not XHS_QR_PATH.exists():
        return Response(status_code=404)
    return FileResponse(XHS_QR_PATH, media_type="image/png",
                        headers={"Cache-Control": "no-store"})


@app.post("/xhs/crawl")
def xhs_crawl_add(keyword: str = Form(...), limit: int = Form(10),
                  sort: str = Form("popular"), fetch_comments: str = Form(""),
                  db: Session = Depends(get_db)):
    """提交抓取任务（进入队列，由 xhs_worker 后台执行）。"""
    settings = _xhs_crawl_settings()
    kw = keyword.strip()[:100]
    if kw:
        limit = max(1, min(int(limit), settings["max_limit"]))
        if sort not in ("popular", "latest"):
            sort = "popular"
        create_crawl_task(db, keyword=kw, sort=sort, limit=limit,
                          fetch_comments=fetch_comments not in ("", "0", "false", "False"))
    return redirect_to("/xhs")


@app.post("/xhs/tasks/{task_id}/delete")
def xhs_task_delete(task_id: int, db: Session = Depends(get_db)):
    """删除抓取任务记录（进行中的不可删）。"""
    delete_crawl_task(db, task_id)
    return redirect_to("/xhs")


@app.get("/xhs/tasks.json")
def xhs_tasks_json(db: Session = Depends(get_db)):
    """最近抓取任务 JSON（供页面轮询刷新任务列表）。"""
    tasks = list_crawl_tasks(db)
    return {
        "tasks": [
            {
                "id": t.id, "keyword": t.keyword, "sort": t.sort, "limit": t.limit,
                "fetch_comments": bool(t.fetch_comments), "status": t.status,
                "message": t.message, "posts_added": t.posts_added,
                "comments_added": t.comments_added,
                "created_at": _to_local(t.created_at).strftime("%m-%d %H:%M") if t.created_at else "",
            }
            for t in tasks
        ],
        "active": any(t.status in ("pending", "running") for t in tasks),
    }


# ---------- 小红书博主监控（FR-015） ----------


_xhs_blogger_sync_proc = None  # 博主同步子进程（进程内全局）


def _blogger_sync_running() -> bool:
    return _xhs_blogger_sync_proc is not None and _xhs_blogger_sync_proc.poll() is None


@app.post("/xhs/bloggers")
def xhs_blogger_add(identifier: str = Form(...), db: Session = Depends(get_db)):
    """添加监控博主：红书号 / 主页链接 / 昵称 → 解析为 user_id 后入库。"""
    try:
        info = xhs_crawler.resolve_user(identifier)
    except xhs_crawler.XhsCrawlError as e:
        return redirect_to("/xhs?" + urlencode({"blogger_err": str(e)[:120]}))
    add_xhs_blogger(db, user_id=info["user_id"], red_id=info.get("red_id", ""),
                    nickname=info.get("nickname", ""))
    return redirect_to("/xhs#bloggers")


@app.post("/xhs/bloggers/{blogger_id}/toggle")
def xhs_blogger_toggle(blogger_id: int, db: Session = Depends(get_db)):
    """暂停 / 恢复某个博主的监控。"""
    bloggers = list_xhs_bloggers(db)
    cur = next((b for b in bloggers if b.id == blogger_id), None)
    if cur:
        set_xhs_blogger_enabled(db, blogger_id, not bool(cur.enabled))
    return redirect_to("/xhs#bloggers")


@app.post("/xhs/bloggers/{blogger_id}/delete")
def xhs_blogger_delete(blogger_id: int, db: Session = Depends(get_db)):
    """删除博主监控（已抓到的帖子保留在画板）。"""
    delete_xhs_blogger(db, blogger_id)
    return redirect_to("/xhs#bloggers")


@app.post("/xhs/bloggers/sync")
def xhs_blogger_sync_start():
    """启动博主同步后台子进程（已在跑则不重复启动）。"""
    global _xhs_blogger_sync_proc
    if _blogger_sync_running():
        return redirect_to("/xhs#bloggers")
    log_path = BASE_DIR / "data" / "xhs_blogger_sync.log"
    try:
        log = open(log_path, "a", encoding="utf-8")
        _xhs_blogger_sync_proc = subprocess.Popen(
            [sys.executable, "-m", "src.scheduler.xhs_blogger_sync"],
            cwd=str(BASE_DIR), stdout=log, stderr=log,
        )
    except OSError as e:
        print(f"[xhs] 无法启动博主同步进程：{e}")
        return redirect_to("/xhs?" + urlencode({"blogger_err": f"启动失败：{e}"}))
    return redirect_to("/xhs#bloggers")


@app.get("/xhs/bloggers/sync/state")
def xhs_blogger_sync_state():
    """博主同步子进程是否在运行（供页面轮询）。"""
    return {"running": _blogger_sync_running()}


# ---------- AI 日报 ----------


@app.get("/report")
def report(request: Request, db: Session = Depends(get_db)):
    """AI 汇总日报页。"""
    rep = latest_report(db)
    return templates.TemplateResponse(request, "report.html", {"report": rep})


# ---------- 招聘监控 ----------


@app.get("/monitor")
def monitor(request: Request, db: Session = Depends(get_db)):
    """目标公司监控清单页。"""
    companies = list_companies(db)
    return templates.TemplateResponse(request, "monitor.html", {"companies": companies})


@app.post("/monitor/add")
def monitor_add(name: str = Form(...), url: str = Form(""), board: str = Form(""),
                db: Session = Depends(get_db)):
    """添加一个监控公司。"""
    add_company(db, name=name, url=url, board=board)
    return redirect_to("/monitor")


@app.post("/monitor/{company_id}/toggle")
def monitor_toggle(company_id: int, db: Session = Depends(get_db)):
    """切换公司监控开关。"""
    toggle_company(db, company_id)
    return redirect_to("/monitor")


@app.post("/monitor/{company_id}/delete")
def monitor_delete(company_id: int, db: Session = Depends(get_db)):
    """删除监控公司。"""
    delete_company(db, company_id)
    return redirect_to("/monitor")


# ---------- 汇总招聘（FR-006） ----------


PER_PAGE = 100  # 汇总大表每页条数

# 企业类型徽章配色（归一后的分类 → CSS 类）
BIZ_BADGE_CLASS = {
    "民企": "badge-民企",
    "外企/合资": "badge-外企",
    "央国企": "badge-央国企",
}


@app.get("/aggregate")
def aggregate(request: Request, city: str = "", pool: str = "", since: str = "", source: str | None = None, q: str | None = None,
              biz_type: str | None = None, industry: str | None = None,
              sort: str = "desc", page: int = 1, db: Session = Depends(get_db)):
    """汇总招聘大表：来源/企业类型/行业筛选 + 关键词搜索 + 时间排序 + 分页。"""
    if sort not in ("asc", "desc"):
        sort = "desc"
    rows = list_aggregated_jobs(db, source=source, q=q, biz_type=biz_type,
                                industry=industry, sort=sort)
    local = _is_local_admin(request)
    rows = desk.filter_discovery(db, rows, city, since, pool, local)
    total = len(rows)
    pages = max(1, -(-total // PER_PAGE))
    page = max(1, min(page, pages))
    page_rows = rows[(page - 1) * PER_PAGE: page * PER_PAGE]
    for r in page_rows:
        r.fields = desk.discovery(r)
        r.collect_key = desk.collection_key(r)
        r.industry_tokens = split_industry(r.industry)
        r.sources_list = split_sources(r.source)
        r.biz_display = normalize_biz_type(r.biz_type)
        r.biz_class = BIZ_BADGE_CLASS.get(r.biz_display, "badge-pending")
        if r.source_updated:
            r.time_display = r.source_updated[5:]              # 2026-09-25 → 09-25
            r.time_title = f"来源更新时间：{r.source_updated}"
        else:
            local_dt = _to_local(r.created_at)
            r.time_display = local_dt.strftime("%m-%d %H:%M")
            r.time_title = f"收录于 {local_dt.strftime('%Y-%m-%d %H:%M')}"

    counts = count_aggregated_by_source(db)
    biz_counts = count_biz_types(db)
    industry_counts = count_industry_tokens(db)

    def agg_url(**changes) -> str:
        """生成保留当前筛选的链接（空值省略；默认排序与第 1 页省略）。"""
        params = {
            "source": source or "", "q": q or "",
            "biz_type": biz_type or "", "industry": industry or "",
            "sort": sort, "page": "", "city":city, "pool":pool, "since":since,
        }
        for key, value in changes.items():
            params[key] = "" if value is None else str(value)
        pairs = [(k, v) for k, v in params.items()
                 if v and not (k == "sort" and v == "desc") and not (k == "page" and v == "1")]
        return "/aggregate" + ("?" + urlencode(pairs) if pairs else "")

    source_links = [{
        "label": f"全部 ({sum(counts.values())})",
        "href": agg_url(source=""), "active": not source,
    }] + [{
        "label": f"{name} ({n})",
        "href": agg_url(source=name), "active": source == name,
    } for name, n in counts.items()]

    export_pairs = [(k, v) for k, v in {
        "city":city, "pool":pool, "since":since,
        "source": source or "", "q": q or "", "biz_type": biz_type or "",
        "industry": industry or "", "sort": sort if sort != "desc" else "",
    }.items() if v]
    export_url = "/aggregate/export.csv" + ("?" + urlencode(export_pairs) if export_pairs else "")

    page_links = [{"n": p, "url": agg_url(page=p), "active": p == page}
                  for p in range(max(1, page - 3), min(pages, page + 3) + 1)]
    return templates.TemplateResponse(
        request,
        "aggregate.html",
        {
            "rows": page_rows, "local":local, "city":city, "pool":pool, "since":since,
            "total": total,
            "page": page,
            "pages": pages,
            "prev_url": agg_url(page=page - 1) if page > 1 else None,
            "next_url": agg_url(page=page + 1) if page < pages else None,
            "page_links": page_links,
            "source_links": source_links,
            "biz_counts": biz_counts,
            "industry_counts": industry_counts,
            "current_source": source or "",
            "biz_type": biz_type or "",
            "industry": industry or "",
            "sort": sort,
            "q": q or "",
            "export_url": export_url,
            "channels": _aggregator_channels(),
            "nowcoder_enabled": bool(
                cfg("sources", "aggregators", "nowcoder", "enabled", default=False)
            ),
        },
    )


def _aggregator_channels() -> list[dict]:
    """从配置读取各聚合渠道的开关状态（FR-006：每个渠道可独立开关）。"""
    agg = cfg("sources", "aggregators", default={}) or {}
    feishu = (agg.get("feishu") or {}).get("enabled", False)
    nowcoder = (agg.get("nowcoder") or {}).get("enabled", False)
    guopin = (agg.get("guopin") or {}).get("enabled", False)
    return [
        {"name": "飞书共享表格", "enabled": bool(feishu)},
        {"name": "牛客校招", "enabled": bool(nowcoder)},
        {"name": "国聘网", "enabled": bool(guopin)},
    ]


@app.post("/aggregate/add")
def aggregate_add(company: str = Form(...), position: str = Form(...),
                  city: str = Form(""), salary: str = Form(""), source: str = Form("手动"),
                  link: str = Form(""), note: str = Form(""),
                  db: Session = Depends(get_db)):
    """手动添加一条汇总招聘（自动按 公司+岗位+城市 去重合并）。"""
    upsert_aggregated_job(
        db, company=company, position=position, city=city,
        salary=salary, link=link, source=source, note=note,
    )
    return redirect_to("/aggregate")


@app.post("/aggregate/{job_id}/delete")
def aggregate_delete(job_id: int, db: Session = Depends(get_db)):
    """删除一条汇总招聘。"""
    delete_aggregated_job(db, job_id)
    return redirect_to("/aggregate")


@app.post("/aggregate/sync")
def aggregate_sync(db: Session = Depends(get_db)):
    """手动触发一次飞书同步（阻塞约 30~60 秒），完成后带结果回到大表。"""
    try:
        changes = {}
        stats = feishu_sync.sync(db, changes=changes)
    except feishu_crawler.FeishuCrawlError as e:
        return redirect_to("/aggregate?sync_err=" + quote(str(e)[:160]))
    return redirect_to(
        f"/aggregate?sync_ok={stats['imported']}&sync_match={stats['matched']}&{urlencode(changes)}"
    )


@app.post("/aggregate/sync-nowcoder")
def aggregate_sync_nowcoder(db: Session = Depends(get_db)):
    """手动触发一次牛客同步（阻塞约 10~30 秒），完成后带结果回到大表。"""
    try:
        stats = nowcoder_sync.sync(db)
    except nowcoder_crawler.NowcoderCrawlError as e:
        return redirect_to("/aggregate?nc_err=" + quote(str(e)[:160]))
    return redirect_to(
        f"/aggregate?nc_ok={stats['imported']}&nc_match={stats['matched']}"
    )


@app.get("/aggregate/export.csv")
def aggregate_export(request: Request, city: str = "", pool: str = "", since: str = "", source: str | None = None, q: str | None = None,
                     biz_type: str | None = None, industry: str | None = None,
                     sort: str = "desc", db: Session = Depends(get_db)):
    """导出汇总招聘为 CSV（Excel 可直接打开，带 BOM；支持与页面一致的筛选）。"""
    rows = list_aggregated_jobs(db, source=source, q=q, biz_type=biz_type,
                                industry=industry, sort=sort)

    rows = desk.filter_discovery(db, rows, city, since, pool, _is_local_admin(request))

    def esc(x: str) -> str:
        return '"' + (x or "").replace('"', '""') + '"'

    def time_text(r) -> str:
        if r.source_updated:
            return r.source_updated
        return _to_local(r.created_at).strftime("%Y-%m-%d %H:%M")

    lines = ["公司,岗位,企业类型,行业类别,来源,链接,备注,收录时间,地点,来源截止日期"]
    for r in rows:
        lines.append(",".join([
            esc(r.company), esc(r.position),
            esc(normalize_biz_type(r.biz_type)), esc(r.industry),
            esc(r.source), esc(r.link), esc(r.note),
            esc(time_text(r)), esc(r.city), esc(desk.discovery(r)["deadline"]),
        ]))
    content = "\ufeff" + "\n".join(lines)
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=jobtrack_aggregate.csv"},
    )


def redirect_to(url: str):
    """POST 后重定向回首页，避免刷新重复提交。"""
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url=url, status_code=303)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host=HOST, port=PORT, reload=DEBUG)
