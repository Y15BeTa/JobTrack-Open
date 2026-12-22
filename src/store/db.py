"""数据库连接与 CRUD 存取层——只负责"怎么存取数据"。

- 根据配置（config）建立数据库连接（今天用 SQLite，以后切 PostgreSQL 只改连接串）
- 启动时根据 models.py 的定义自动建表
- 提供增删查函数（create_job / list_jobs / delete_job）

对应需求：FR-002 投递记录管理；NFR-001 数据库可扩展（SQLite → PostgreSQL）。
"""
from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import create_engine, delete, event, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from src.store.models import (
    Base, Job, JobStatus, XhsPost, XhsComment, XhsBlogger, CrawlTask, MonitoredCompany,
    Report, AggregatedJob, AggregatedJobSource, CompanyBizType,
)

# 在 config.py 接入配置前，默认用本地 SQLite（data/ 已 gitignore）。
# 后续切 PostgreSQL：把 DEFAULT_URL 换成 "postgresql+psycopg://user:pass@host/db"。
DEFAULT_DATABASE_URL = "sqlite:///./data/jobtrack.db"


def make_engine(database_url: str = DEFAULT_DATABASE_URL):
    """根据数据库连接串创建 SQLAlchemy engine。

    SQLite 自动启用 WAL + busy_timeout：网站/打标/抓取/同步多进程并发写更稳。
    """
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, connect_args=connect_args, future=True)
    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _record):  # noqa: ANN001
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()
    return engine


def create_tables(engine) -> None:
    """根据 models.py 定义建表（若不存在），并补齐后来新增的列与索引（轻量迁移）。"""
    Base.metadata.create_all(bind=engine)
    added = ensure_columns(engine)
    if added:
        print(f"[store] 数据库迁移：新增列 {', '.join(added)}")
    ensure_indexes(engine)
    backfilled = ensure_sources_backfill(engine)
    if backfilled:
        print(f"[store] 数据库迁移：补录来源记录 {backfilled} 条")


def ensure_columns(engine) -> list[str]:
    """轻量迁移：给已存在的表补齐后来新增的列（幂等，SQLite/PG 通用）。

    返回本次实际添加的列名列表（用于日志）。
    """
    from sqlalchemy import inspect, text

    migrations: dict[str, list[tuple[str, str]]] = {
        "xhs_posts": [
            ("is_valuable", "INTEGER NOT NULL DEFAULT 1"),
            ("value_reason", "VARCHAR(200) NOT NULL DEFAULT ''"),
            ("source", "VARCHAR(20) NOT NULL DEFAULT '搜索'"),
            ("blogger_user_id", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ],
        "xhs_comments": [
            ("tags", "TEXT NOT NULL DEFAULT '[]'"),
            ("label_status", "VARCHAR(20) NOT NULL DEFAULT 'pending'"),
            ("is_valuable", "INTEGER NOT NULL DEFAULT 1"),
            ("value_reason", "VARCHAR(200) NOT NULL DEFAULT ''"),
        ],
        "jobs": [
            ("parent_id", "INTEGER"),
            ("details", "TEXT NOT NULL DEFAULT '{}'"),
        ],
        "monitored_companies": [("details", "TEXT NOT NULL DEFAULT '{}'")],
        "aggregated_jobs": [
            ("source_details", "TEXT NOT NULL DEFAULT '{}'"),
            ("biz_type", "VARCHAR(50) NOT NULL DEFAULT ''"),
            ("industry", "VARCHAR(200) NOT NULL DEFAULT ''"),
            ("source_updated", "VARCHAR(20) NOT NULL DEFAULT ''"),
        ],
    }
    inspector = inspect(engine)
    added: list[str] = []
    with engine.begin() as conn:
        for table, columns in migrations.items():
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns:
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    added.append(f"{table}.{name}")
    return added


def ensure_indexes(engine) -> list[str]:
    """轻量迁移：创建必要索引（幂等）。

    评论唯一索引：并发写入时防止同一帖子重复评论。
    若历史数据已有重复，跳过创建并提示（不自动删除数据）。
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    if not inspector.has_table("xhs_comments"):
        return []
    with engine.begin() as conn:
        dup = conn.execute(text(
            "SELECT note_id, comment_id, COUNT(*) AS c FROM xhs_comments "
            "GROUP BY note_id, comment_id HAVING c > 1 LIMIT 1"
        )).first()
        if dup:
            print(f"[store] 检测到重复评论（note_id={dup[0]}），跳过唯一索引创建；"
                  f"建议先核对数据再重试。")
            return []
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_xhs_comments_note_comment "
            "ON xhs_comments (note_id, comment_id)"
        ))
    return ["uq_xhs_comments_note_comment"]


def make_session_factory(engine):
    """创建可用的 session 工厂。"""
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


# ---- CRUD：投递记录 ----
# 后续把 session 依赖交给 FastAPI 的 Dependency，这里先提供函数式接口，
# 便于在脚本 / 测试 / 路由中复用。


def create_job(session: Session, *, company: str, position: str, date,
               platform: str = "", status=None, link: str = "",
               note: str = "", parent_id: int | None = None) -> Job:
    """新增一条投递记录（parent_id 非空 = 挂在站点一级行下的二级岗位行）。"""
    job = Job(
        company=company,
        position=position,
        platform=platform,
        date=date,
        status=status or JobStatus.TODO,
        link=link,
        note=note,
        parent_id=parent_id,
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def list_jobs(session: Session) -> list[Job]:
    """按创建时间倒序返回全部投递记录。"""
    stmt = select(Job).order_by(Job.created_at.desc())
    return list(session.scalars(stmt))


def delete_job(session: Session, job_id: int) -> bool:
    """删除指定 id 的投递记录（级联删除其二级岗位行），返回是否删除成功。"""
    session.execute(delete(Job).where(Job.parent_id == job_id))
    result = session.execute(delete(Job).where(Job.id == job_id))
    session.commit()
    return result.rowcount > 0


# ---- CRUD：小红书帖子（FR-007 / 008 / 009） ----


def list_xhs_posts(session: Session) -> list[XhsPost]:
    """按抓取时间倒序返回全部小红书帖子。"""
    stmt = select(XhsPost).order_by(XhsPost.fetched_at.desc())
    return list(session.scalars(stmt))


def upsert_xhs_post(session: Session, *, note_id: str, title: str = "", author: str = "",
                    content: str = "", link: str = "", keyword: str = "",
                    like_count: int = 0, comment_count: int = 0, tags: str = "[]",
                    label_status: str = "pending", summary: str = "",
                    source: str = "搜索", blogger_user_id: str = "") -> XhsPost:
    """按 note_id 去重写入小红书帖子（FR-007：按 URL 去重）。

    source/blogger_user_id（FR-015）：首次写入时记录来源；老帖若原本来自搜索、
    后被博主监控再次收录，则补记为博主帖。
    """
    existing = session.execute(select(XhsPost).where(XhsPost.note_id == note_id)).scalar_one_or_none()
    if existing:
        existing.title = title or existing.title
        existing.content = content or existing.content
        existing.like_count = like_count or existing.like_count
        existing.comment_count = comment_count or existing.comment_count
        if blogger_user_id and not existing.blogger_user_id:
            existing.blogger_user_id = blogger_user_id
            existing.source = "博主"
        session.commit()
        session.refresh(existing)
        return existing
    post = XhsPost(
        note_id=note_id, title=title, author=author, content=content,
        link=link, keyword=keyword, like_count=like_count,
        comment_count=comment_count, tags=tags, label_status=label_status, summary=summary,
        source=source, blogger_user_id=blogger_user_id,
    )
    session.add(post)
    session.commit()
    session.refresh(post)
    return post


def update_xhs_tags(session: Session, post_id: int, *, tags: str, summary: str = "",
                    label_status: str = "done", valuable: bool = True,
                    value_reason: str = "") -> XhsPost | None:
    """更新帖子 AI 打标结果（含价值判定）。"""
    post = session.get(XhsPost, post_id)
    if not post:
        return None
    post.tags = tags
    post.summary = summary
    post.label_status = label_status
    post.is_valuable = 1 if valuable else 0
    post.value_reason = value_reason
    session.commit()
    session.refresh(post)
    return post


def save_comments(session: Session, *, note_id: str, comments: list[dict]) -> int:
    """批量保存评论（自动去重），返回新增条数。

    去重键：comment_id；缺失时退化为「作者+内容」哈希兜底。
    重复抓取不会产生重复行，包括同一批次内部的重复；
    数据库唯一索引兜底并发写入（重复时只跳过该条）。
    """
    existing = set(
        session.scalars(select(XhsComment.comment_id).where(XhsComment.note_id == note_id))
    )
    added = 0
    for c in comments:
        cid = str(c.get("comment_id") or "").strip()
        if not cid:
            raw = f"{c.get('author', '')}|{c.get('content', '')}"
            cid = "h:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
        if cid in existing:
            continue
        existing.add(cid)   # 同时防住本批次内部的重复
        try:
            with session.begin_nested():   # 保存点：重复时只回滚这一条
                session.add(XhsComment(
                    note_id=note_id,
                    comment_id=cid,
                    author=str(c.get("author") or ""),
                    content=str(c.get("content") or ""),
                    like_count=int(c.get("like_count") or 0),
                    is_sub=1 if c.get("is_sub") else 0,
                    tags=str(c.get("tags") or "[]"),
                    label_status=str(c.get("label_status") or "pending"),
                    is_valuable=1 if c.get("valuable", True) else 0,
                    value_reason=str(c.get("value_reason") or ""),
                ))
            added += 1
        except IntegrityError:
            continue
    session.commit()
    return added


def list_comments_for_notes(session: Session, note_ids: list[str]) -> dict[str, list[XhsComment]]:
    """批量取多条帖子的评论，按 note_id 分组、点赞降序。"""
    if not note_ids:
        return {}
    stmt = (
        select(XhsComment)
        .where(XhsComment.note_id.in_(note_ids))
        .order_by(XhsComment.like_count.desc())
    )
    grouped: dict[str, list[XhsComment]] = {}
    for c in session.scalars(stmt):
        grouped.setdefault(c.note_id, []).append(c)
    return grouped


# ---- CRUD：小红书博主监控（FR-015） ----


def add_xhs_blogger(session: Session, *, user_id: str, red_id: str = "",
                    nickname: str = "") -> XhsBlogger:
    """添加监控博主；已存在（同 user_id）时返回原记录并补充昵称/红书号。"""
    existing = session.execute(
        select(XhsBlogger).where(XhsBlogger.user_id == user_id)
    ).scalar_one_or_none()
    if existing:
        if nickname and not existing.nickname:
            existing.nickname = nickname
        if red_id and not existing.red_id:
            existing.red_id = red_id
        session.commit()
        session.refresh(existing)
        return existing
    blogger = XhsBlogger(user_id=user_id, red_id=red_id, nickname=nickname)
    session.add(blogger)
    session.commit()
    session.refresh(blogger)
    return blogger


def list_xhs_bloggers(session: Session) -> list[XhsBlogger]:
    """全部监控博主（按创建时间正序）。"""
    stmt = select(XhsBlogger).order_by(XhsBlogger.created_at.asc(), XhsBlogger.id.asc())
    return list(session.scalars(stmt))


def set_xhs_blogger_enabled(session: Session, blogger_id: int, enabled: bool) -> XhsBlogger | None:
    """启停博主监控。"""
    blogger = session.get(XhsBlogger, blogger_id)
    if not blogger:
        return None
    blogger.enabled = 1 if enabled else 0
    session.commit()
    session.refresh(blogger)
    return blogger


def delete_xhs_blogger(session: Session, blogger_id: int) -> bool:
    """删除监控博主（历史帖子保留）。"""
    blogger = session.get(XhsBlogger, blogger_id)
    if not blogger:
        return False
    session.delete(blogger)
    session.commit()
    return True


def touch_xhs_blogger(session: Session, blogger_id: int, *, nickname: str = "",
                      error: str = "") -> None:
    """同步后更新：时间戳 + 错误信息（error 为空表示本次成功）。"""
    blogger = session.get(XhsBlogger, blogger_id)
    if not blogger:
        return
    if nickname and nickname != blogger.nickname:
        blogger.nickname = nickname[:200]
    blogger.last_sync_at = datetime.utcnow()
    blogger.last_error = error[:200]
    session.commit()


def count_posts_by_blogger(session: Session) -> dict[str, int]:
    """各博主已入库帖子数：{user_id: n}。"""
    stmt = (
        select(XhsPost.blogger_user_id, func.count())
        .where(XhsPost.blogger_user_id != "")
        .group_by(XhsPost.blogger_user_id)
    )
    return {uid: n for uid, n in session.execute(stmt)}


def list_pending_comments(session: Session, *, statuses=("pending",),
                          limit: int | None = None) -> list[XhsComment]:
    """取待打标的评论（默认 only pending，按点赞降序）。"""
    stmt = (
        select(XhsComment)
        .where(XhsComment.label_status.in_(statuses))
        .order_by(XhsComment.like_count.desc())
    )
    rows = list(session.scalars(stmt))
    return rows[:limit] if limit else rows


def update_comment_label(session: Session, comment_pk: int, *, tags: str,
                         label_status: str = "done", valuable: bool = True,
                         value_reason: str = "") -> XhsComment | None:
    """更新单条评论的打标结果（含价值判定）。"""
    comment = session.get(XhsComment, comment_pk)
    if not comment:
        return None
    comment.tags = tags
    comment.label_status = label_status
    comment.is_valuable = 1 if valuable else 0
    comment.value_reason = value_reason
    session.commit()
    session.refresh(comment)
    return comment


# ---- 低价值数据清理（见 docs/数据筛选规范.md） ----


def count_valueless(session: Session) -> dict:
    """统计被标记为无价值的数据量（仅已打标的会标 0）。"""
    posts = session.scalar(
        select(func.count()).select_from(XhsPost).where(XhsPost.is_valuable == 0)
    ) or 0
    comments = session.scalar(
        select(func.count()).select_from(XhsComment).where(XhsComment.is_valuable == 0)
    ) or 0
    return {"posts": posts, "comments": comments}


def delete_valueless(session: Session) -> dict:
    """删除标记为无价值的数据；无价值帖子的评论一并删除。"""
    note_ids = list(session.scalars(select(XhsPost.note_id).where(XhsPost.is_valuable == 0)))
    comments_with_posts = 0
    if note_ids:
        comments_with_posts = session.execute(
            delete(XhsComment).where(XhsComment.note_id.in_(note_ids))
        ).rowcount or 0
    posts = session.execute(delete(XhsPost).where(XhsPost.is_valuable == 0)).rowcount or 0
    comments = session.execute(
        delete(XhsComment).where(XhsComment.is_valuable == 0)
    ).rowcount or 0
    session.commit()
    return {"posts": posts, "comments": comments + comments_with_posts}


# ---- CRUD：目标公司监控清单（FR-004） ----


def list_companies(session: Session) -> list[MonitoredCompany]:
    """按创建时间返回目标公司清单。"""
    stmt = select(MonitoredCompany).order_by(MonitoredCompany.created_at.desc())
    return list(session.scalars(stmt))


def add_company(session: Session, *, name: str, url: str = "", board: str = "", enabled: bool = True) -> MonitoredCompany:
    """添加一个监控公司。"""
    company = MonitoredCompany(name=name, url=url, board=board, enabled=1 if enabled else 0)
    session.add(company)
    session.commit()
    session.refresh(company)
    return company


def delete_company(session: Session, company_id: int) -> bool:
    """删除指定公司。"""
    result = session.execute(delete(MonitoredCompany).where(MonitoredCompany.id == company_id))
    session.commit()
    return result.rowcount > 0


def toggle_company(session: Session, company_id: int) -> bool:
    """切换公司监控开关，返回新状态。"""
    company = session.get(MonitoredCompany, company_id)
    if not company:
        return False
    company.enabled = 0 if company.enabled else 1
    session.commit()
    session.refresh(company)
    return bool(company.enabled)


# ---- CRUD：AI 日报（FR-010） ----


def latest_report(session: Session) -> Report | None:
    """取最近一份日报。"""
    stmt = select(Report).order_by(Report.created_at.desc())
    return session.execute(stmt).scalars().first()


# ---- 投递状态更新（FR-002 补充） ----


def update_job_status(session: Session, job_id: int, status: JobStatus) -> Job | None:
    """更新单条投递的状态（行内修改，不用删了重加）。"""
    job = session.get(Job, job_id)
    if not job:
        return None
    job.status = status
    session.commit()
    session.refresh(job)
    return job


# ---- CRUD：汇总招聘大表（FR-006） ----


SOURCE_SEP = "、"


def split_sources(value: str) -> list[str]:
    """来源字段拆词："飞书、牛客" → ["飞书", "牛客"]（兼容历史 "/" 写法）。"""
    parts = (value or "").replace("/", SOURCE_SEP).split(SOURCE_SEP)
    out: list[str] = []
    for part in parts:
        name = part.strip()
        if name and name not in out:
            out.append(name)
    return out


def _upsert_job_source(session: Session, job_id: int, *, source: str,
                       source_id: str = "", source_updated: str = "") -> None:
    """记录一条来源信息（同岗位同来源只保留一行，非空字段刷新）。"""
    if not source:
        return
    row = session.execute(
        select(AggregatedJobSource).where(
            AggregatedJobSource.job_id == job_id,
            AggregatedJobSource.source == source,
        )
    ).scalar_one_or_none()
    if row:
        row.source_id = source_id or row.source_id
        row.source_updated = source_updated or row.source_updated
    else:
        session.add(AggregatedJobSource(
            job_id=job_id, source=source,
            source_id=source_id or "", source_updated=source_updated or "",
        ))
    session.commit()


def _refresh_job_source_summary(session: Session, job: AggregatedJob) -> None:
    """按来源表刷新主行汇总：source="飞书、牛客"（排序），source_updated=最新时间。"""
    rows = list(session.scalars(
        select(AggregatedJobSource).where(AggregatedJobSource.job_id == job.id)
    ))
    if not rows:
        return
    job.source = SOURCE_SEP.join(sorted({r.source for r in rows}))
    latest = max((r.source_updated for r in rows if r.source_updated), default="")
    if latest:
        job.source_updated = latest
    session.commit()
    session.refresh(job)


def ensure_sources_backfill(engine) -> int:
    """轻量数据迁移：把历史行（单来源）补进来源表（幂等，仅供 create_tables 调用）。"""
    from sqlalchemy.orm import sessionmaker as _sessionmaker

    Session = _sessionmaker(bind=engine, expire_on_commit=False, future=True)
    added = 0
    with Session() as s:
        covered = set(s.scalars(select(AggregatedJobSource.job_id)))
        for job in s.scalars(select(AggregatedJob)):
            if job.id in covered or not job.source:
                continue
            for src in split_sources(job.source):
                s.add(AggregatedJobSource(
                    job_id=job.id, source=src,
                    source_id=job.source_id or "", source_updated=job.source_updated or "",
                ))
                added += 1
        s.commit()
    return added


def _dedupe_key(company: str, position: str, city: str) -> str:
    """去重键：公司+岗位+城市 规范化后的 sha1（大小写、空白不敏感）。"""
    raw = f"{company.strip().lower()}|{position.strip().lower()}|{city.strip().lower()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def upsert_aggregated_job(session: Session, *, company: str, position: str, city: str = "",
                          salary: str = "", biz_type: str = "", industry: str = "",
                          link: str = "", source: str = "手动",
                          source_id: str = "", source_updated: str = "", note: str = "",
                          keep_note_if_exists: bool = False, source_details: dict | None = None,
                          changes: dict | None = None) -> AggregatedJob:
    """按去重键写入汇总招聘：已存在则合并更新，不存在则新增。

    keep_note_if_exists=True 时：已有备注的行不再覆盖备注（供自动同步渠道使用，
    避免每天同步时覆盖人工填写的内推码等信息）。
    """
    key = _dedupe_key(company, position, city)
    existing = session.execute(
        select(AggregatedJob).where(AggregatedJob.dedupe_key == key)
    ).scalar_one_or_none()
    from src.store.workspace import dump, discovery, source_summary
    if changes is not None:
        category = "new"
        if existing:
            same = all(not v or v == getattr(existing, k) for k, v in (
                ("salary", salary), ("biz_type", biz_type), ("industry", industry), ("link", link)))
            category = "unchanged" if same and discovery(existing) == source_details else "changed"
        changes[category] = changes.get(category, 0) + 1
    if existing:
        if source_details is not None:
            previous = discovery(existing)
            # Only replace a generated summary. Keep free-form notes intact.
            if previous and existing.note == source_summary(previous):
                existing.note = note
            existing.source_details = dump(source_details)
        existing.salary = salary or existing.salary
        existing.biz_type = biz_type or existing.biz_type
        existing.industry = industry or existing.industry
        existing.link = link or existing.link
        if not (keep_note_if_exists and existing.note):
            existing.note = note or existing.note
        existing.source_id = source_id or existing.source_id
        existing.source_updated = source_updated or existing.source_updated
        existing.updated_at = datetime.utcnow()
        session.commit()
        session.refresh(existing)
        existing.source_id = source_id or existing.source_id
        session.commit()
        _upsert_job_source(session, existing.id, source=source,
                           source_id=source_id, source_updated=source_updated)
        _refresh_job_source_summary(session, existing)
        return existing
    row = AggregatedJob(
        company=company, position=position, city=city, salary=salary,
        biz_type=biz_type, industry=industry,
        link=link, source=source, source_id=source_id,
        source_updated=source_updated, note=note, dedupe_key=key,
        source_details=dump(source_details or {}),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    _upsert_job_source(session, row.id, source=source,
                       source_id=source_id, source_updated=source_updated)
    return row


def split_industry(value: str) -> list[str]:
    """行业类别拆词：按 "/" 拆成独立词条（去空白、去重、保持顺序）。

    例："电子/通信/半导体" → ["电子", "通信", "半导体"]。
    """
    tokens: list[str] = []
    for part in (value or "").split("/"):
        token = part.strip()
        if token and token not in tokens:
            tokens.append(token)
    return tokens


# 企业类型别名归并：源表里 "外企" / "中外合资" / "外企/合资" 属同一类，统一为一个分类
BIZ_TYPE_ALIASES = {
    "外企": "外企/合资",
    "中外合资": "外企/合资",
    "合资": "外企/合资",
}


def normalize_biz_type(value: str) -> str:
    """企业类型归一：按别名表合并同类写法（外企 / 中外合资 → 外企/合资）。"""
    v = (value or "").strip()
    return BIZ_TYPE_ALIASES.get(v, v)


def count_biz_types(session: Session) -> dict[str, int]:
    """企业类型统计（归一后），按数量降序、同数量按名称排序。"""
    counts: dict[str, int] = {}
    for r in session.scalars(select(AggregatedJob)):
        value = normalize_biz_type(r.biz_type)
        if value:
            counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


# ---- 公司企业类型缓存（AI 兜底判断用，见 src/ai/biz_classifier.py） ----


def get_company_biz_types(session: Session, companies: list[str]) -> dict[str, str]:
    """批量读取公司→企业类型缓存（含空结论：空串=已判断过但不确定）。"""
    names = [c.strip() for c in companies if c and c.strip()]
    if not names:
        return {}
    stmt = select(CompanyBizType).where(CompanyBizType.company.in_(names))
    return {row.company: row.biz_type for row in session.scalars(stmt)}


def save_company_biz_types(session: Session, mapping: dict[str, str],
                           *, method: str = "ai") -> int:
    """保存判断结果，返回写入条数。

    覆盖规则：已有 manual 记录不覆盖；已有 ai 记录仅在非空值时刷新。
    """
    saved = 0
    for company, biz_type in (mapping or {}).items():
        name = (company or "").strip()
        if not name:
            continue
        value = (biz_type or "").strip()
        row = session.execute(
            select(CompanyBizType).where(CompanyBizType.company == name)
        ).scalar_one_or_none()
        if row is None:
            session.add(CompanyBizType(company=name, biz_type=value, method=method))
            saved += 1
        elif row.method != "manual" and value and value != row.biz_type:
            row.biz_type = value
            row.method = method
            row.updated_at = datetime.utcnow()
            saved += 1
    session.commit()
    return saved


def _agg_sort_time(row) -> datetime:
    """汇总招聘排序键：优先来源更新时间（飞书"更新时间"），否则本地收录时间。"""
    if row.source_updated:
        try:
            return datetime.strptime(row.source_updated[:10], "%Y-%m-%d")
        except ValueError:
            pass
    return row.created_at


def list_aggregated_jobs(session: Session, *, source: str | None = None,
                         q: str | None = None, biz_type: str | None = None,
                         industry: str | None = None,
                         sort: str = "desc") -> list[AggregatedJob]:
    """返回汇总招聘列表：支持来源/企业类型/行业筛选、关键词搜索与时间排序。

    行业筛选按"词"匹配（"电子/通信/半导体" 可被 "通信" 命中）；
    时间排序优先用来源更新时间（如飞书"更新时间"），否则用本地收录时间。
    """
    stmt = select(AggregatedJob).order_by(AggregatedJob.created_at.desc())
    rows = list(session.scalars(stmt))
    if source:
        rows = [r for r in rows if source in split_sources(r.source)]
    if biz_type:
        want = normalize_biz_type(biz_type)
        rows = [r for r in rows if normalize_biz_type(r.biz_type) == want]
    if industry:
        rows = [r for r in rows if industry in split_industry(r.industry)]
    if q:
        ql = q.strip().lower()
        rows = [
            r for r in rows
            if ql in r.company.lower() or ql in r.position.lower()
            or ql in r.city.lower() or ql in r.industry.lower() or ql in r.biz_type.lower()
        ]
    rows.sort(key=lambda r: (_agg_sort_time(r), r.id), reverse=(sort == "desc"))
    return rows


def count_aggregated_by(session: Session, field: str) -> dict[str, int]:
    """按某字段统计数量（仅统计非空值），按数量降序返回。"""
    counts: dict[str, int] = {}
    for r in session.scalars(select(AggregatedJob)):
        value = (getattr(r, field, "") or "").strip()
        if value:
            counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def count_industry_tokens(session: Session) -> dict[str, int]:
    """行业类别按"词"统计（"电子/通信/半导体" 拆开各算一次），按数量降序。"""
    counts: dict[str, int] = {}
    for r in session.scalars(select(AggregatedJob)):
        for token in split_industry(r.industry):
            counts[token] = counts.get(token, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def count_aggregated_by_source(session: Session) -> dict[str, int]:
    """按来源统计数量（支持多来源合并行：一行可计入多个来源）。"""
    counts: dict[str, int] = {}
    for r in session.scalars(select(AggregatedJob)):
        for src in split_sources(r.source):
            counts[src] = counts.get(src, 0) + 1
    return counts


def delete_aggregated_job(session: Session, job_id: int) -> bool:
    """删除一条汇总招聘记录。"""
    result = session.execute(delete(AggregatedJob).where(AggregatedJob.id == job_id))
    session.commit()
    return result.rowcount > 0


# ---- CRUD：小红书抓取任务队列（FR-012） ----


def create_crawl_task(session: Session, *, keyword: str, sort: str = "popular",
                      limit: int = 10, fetch_comments: bool = True) -> CrawlTask:
    """新建一个抓取任务（默认 pending，等待工人执行）。"""
    task = CrawlTask(
        keyword=keyword.strip(),
        sort=sort,
        limit=int(limit),
        fetch_comments=1 if fetch_comments else 0,
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def list_crawl_tasks(session: Session, *, limit: int = 20) -> list[CrawlTask]:
    """按提交时间倒序返回最近的任务。"""
    stmt = select(CrawlTask).order_by(CrawlTask.id.desc()).limit(limit)
    return list(session.scalars(stmt))


def claim_next_crawl_task(session: Session, *, max_tries: int = 5) -> CrawlTask | None:
    """取最早的 pending 任务并原子置为 running（多工人并发安全：先抢到者执行）。

    做法：先选候选，再用「条件 UPDATE」认领——只有把 status 从 pending
    成功改成 running 的那一个调用者获得任务；被抢则重新选。
    """
    for _ in range(max_tries):
        task = session.execute(
            select(CrawlTask)
            .where(CrawlTask.status == "pending")
            .order_by(CrawlTask.id)
            .limit(1)
        ).scalars().first()
        if not task:
            return None
        result = session.execute(
            update(CrawlTask)
            .where(CrawlTask.id == task.id, CrawlTask.status == "pending")
            .values(status="running", started_at=datetime.utcnow(), message="执行中…")
        )
        session.commit()
        if result.rowcount:
            session.refresh(task)
            return task
    return None


def finish_crawl_task(session: Session, task_id: int, *, status: str,
                      message: str = "", posts_added: int = 0,
                      comments_added: int = 0) -> CrawlTask | None:
    """标记任务结束（done / failed），写入结果计数与消息。"""
    task = session.get(CrawlTask, task_id)
    if not task:
        return None
    task.status = status
    task.message = (message or "")[:500]
    task.posts_added = int(posts_added)
    task.comments_added = int(comments_added)
    task.finished_at = datetime.utcnow()
    session.commit()
    session.refresh(task)
    return task


def delete_crawl_task(session: Session, task_id: int) -> bool:
    """删除任务记录；running 中的不允许删（工人可能还在执行）。"""
    task = session.get(CrawlTask, task_id)
    if not task or task.status == "running":
        return False
    session.delete(task)
    session.commit()
    return True


def reset_running_crawl_tasks(session: Session) -> int:
    """工人启动时调用：把上次异常中断遗留的 running 任务标记为 failed。"""
    rows = list(session.scalars(select(CrawlTask).where(CrawlTask.status == "running")))
    for task in rows:
        task.status = "failed"
        task.message = "工人重启，任务中断（请重新提交）"
        task.finished_at = datetime.utcnow()
    session.commit()
    return len(rows)
