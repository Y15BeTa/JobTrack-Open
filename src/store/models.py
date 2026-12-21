"""数据模型定义——只描述"数据长什么样"，不包含任何存取逻辑。

对应需求：
- FR-002 投递记录字段（公司/岗位/平台/投递日期/状态/岗位链接/备注）
- INV-001 唯一 id + 创建时间戳
"""
from __future__ import annotations

from datetime import date as date_type, datetime
from enum import Enum

from sqlalchemy import Date, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import Enum as SAEnum


class Base(DeclarativeBase):
    """SQLAlchemy ORM 声明式基类，所有数据模型继承它。"""


class JobStatus(str, Enum):
    """投递状态（FR-002 定义的固定枚举）。"""

    TODO = "待投"
    APPLIED = "已投"
    WRITTEN = "笔试"
    INTERVIEW = "面试"
    OFFER = "offer"
    REJECTED = "拒"
    SILENT_REJECTED = "默拒"
    DISCOVERED = "线索"
    VERIFY = "待核实"
    PREPARING = "准备中"
    PAUSED = "暂缓"
    WITHDRAWN = "已撤回"


class Job(Base):
    """投递记录（对应 FR-002 的七个字段 + INV-001 的 id 与创建时间）。"""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    position: Mapped[str] = mapped_column(String(200), nullable=False)
    platform: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    date: Mapped[date_type] = mapped_column(Date, nullable=False)
    status: Mapped[JobStatus] = mapped_column(
        SAEnum(JobStatus, values_callable=lambda enum: [e.value for e in enum]),
        default=JobStatus.TODO,
        nullable=False,
    )
    link: Mapped[str] = mapped_column(Text, default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 一级/二级结构（FR-014）：站点（书签）行 = 一级，parent_id=None；
    # 站点同步来的岗位行 = 二级，parent_id 指向一级行 id
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    details: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )


class XhsPost(Base):
    """小红书秋招帖子（FR-007 抓取 / FR-008 AI 打标 / FR-009 标签筛选浏览）。"""

    __tablename__ = "xhs_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    note_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)  # 笔记ID，唯一去重
    title: Mapped[str] = mapped_column(Text, default="", nullable=False)
    author: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    link: Mapped[str] = mapped_column(Text, default="", nullable=False)
    keyword: Mapped[str] = mapped_column(String(200), default="", nullable=False)  # 通过哪个关键词抓到
    # 来源（FR-015）：搜索 / 博主
    source: Mapped[str] = mapped_column(String(20), default="搜索", nullable=False)
    # 博主监控来源的 user_id（非博主帖为空；用于按博主计数/筛选）
    blogger_user_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    like_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    comment_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # AI 标签：JSON 数组字符串，如 ["公司评价","AI行业","985硕士","算法岗"]
    tags: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    # AI 打标状态：pending / done / failed
    label_status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    # 投票/风评摘要（AI 提炼结果，可空）
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 价值判定（见 docs/数据筛选规范.md）：0=无价值（可清理）
    is_valuable: Mapped[bool] = mapped_column(Integer, default=1, nullable=False)
    value_reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )


class XhsComment(Base):
    """小红书帖子评论（FR-007：帖子与评论落库；FR-008：评论同样打标）。"""

    __tablename__ = "xhs_comments"

    # 数据库层唯一约束：并发写入时防止同一帖子重复评论（应用层另有去重）
    __table_args__ = (
        UniqueConstraint("note_id", "comment_id", name="uq_xhs_comments_note_comment"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    note_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)  # 所属帖子
    comment_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)  # 评论ID（去重用）
    author: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    like_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_sub: Mapped[bool] = mapped_column(Integer, default=0, nullable=False)  # 是否二级回复
    # AI 标签（结构化 JSON，与帖子同格式）
    tags: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    label_status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    # 价值判定（见 docs/数据筛选规范.md）：0=无价值（可清理）
    is_valuable: Mapped[bool] = mapped_column(Integer, default=1, nullable=False)
    value_reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )


class XhsBlogger(Base):
    """监控的小红书博主（FR-015）：首次同步抓历史帖，之后增量抓新帖。"""

    __tablename__ = "xhs_bloggers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)  # 内部 user_id（24 位 hex）
    red_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)   # 小红书号（用户可见）
    nickname: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Integer, default=1, nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )


class CrawlTask(Base):
    """小红书抓取任务队列（FR-012：网站在线提交，后台工人执行）。

    状态机：pending → running → done / failed；canceled 保留给人工取消。
    """

    __tablename__ = "crawl_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    keyword: Mapped[str] = mapped_column(String(200), nullable=False)  # 搜索关键词
    sort: Mapped[str] = mapped_column(String(20), default="popular", nullable=False)  # popular / latest
    limit: Mapped[int] = mapped_column(Integer, default=10, nullable=False)  # 抓取帖子数上限
    fetch_comments: Mapped[bool] = mapped_column(Integer, default=1, nullable=False)  # 是否抓评论
    # pending / running / done / failed / canceled
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)  # 进度或失败原因
    posts_added: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 本次处理帖子数
    comments_added: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 评论新增条数
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )


class MonitoredCompany(Base):
    """目标公司招聘监控清单（FR-004）。"""

    __tablename__ = "monitored_companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)  # 公司名
    url: Mapped[str] = mapped_column(Text, default="", nullable=False)  # 招聘页/ATS 链接
    board: Mapped[str] = mapped_column(String(50), default="", nullable=False)  # greenhouse/ashby/lever/官网
    enabled: Mapped[bool] = mapped_column(Integer, default=1, nullable=False)  # SQLite 无 bool，用 0/1
    details: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )


class WorkspaceSource(Base):
    """FR-017：常用信息库入口；具体公告另存在机会记录中。"""
    __tablename__ = "workspace_sources"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    details: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class WorkspaceSetting(Base):
    __tablename__ = "workspace_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    value: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class WorkspaceEvent(Base):
    __tablename__ = "workspace_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity: Mapped[str] = mapped_column(String(30), nullable=False)
    record_id: Mapped[int] = mapped_column(Integer, nullable=False)
    before: Mapped[str] = mapped_column(Text, nullable=False)
    after: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class JobRound(Base):
    """按次记录机会流程事件（FR-025）：单次结果不改变机会整体状态。"""

    __tablename__ = "job_rounds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    occurred_on: Mapped[date_type] = mapped_column(Date, nullable=False)
    stage: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    result: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class Report(Base):
    """AI 汇总日报（FR-010）。"""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)  # 日报正文（AI 生成的 Markdown）
    # 覆盖时间范围（ISO 字符串）
    period_start: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    period_end: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    source_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 引用帖子数
    # 是否 AI 生成 + 免责声明标记
    is_ai_generated: Mapped[bool] = mapped_column(Integer, default=1, nullable=False)
    # 推送状态：none / sent / failed
    push_status: Mapped[str] = mapped_column(String(20), default="none", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )


class AggregatedJob(Base):
    """汇总招聘信息大表（FR-006）：多源抓取/手动录入，去重清洗后统一存放。"""

    __tablename__ = "aggregated_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    position: Mapped[str] = mapped_column(String(200), nullable=False)
    city: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    salary: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    # 企业类型（民企/外企/央国企…）与行业类别（来源：飞书汇总表等）
    biz_type: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    industry: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    link: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 来源渠道：手动 / 飞书 / 牛客 / 国聘 / 其他
    source: Mapped[str] = mapped_column(String(50), default="手动", nullable=False)
    # 来源内的原始 id（自动抓取时用于追溯）
    source_id: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    # 来源侧的最后更新时间（如飞书"更新时间"字段，YYYY-MM-DD；空=未知）
    source_updated: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_details: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    # 去重键：规范化后 公司+岗位+城市 的哈希（唯一），重复抓取时合并而不是重复插入
    dedupe_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )


class AggregatedJobSource(Base):
    """汇总招聘的「来源记录」——多来源合并的基础层。

    一条岗位（AggregatedJob）可能被多个渠道覆盖：每个来源一行，
    存来源名、来源内的原始 ID 与来源侧更新时间（如飞书"更新时间"、
    牛客抓取时间）。主表的 source / source_updated 由本表汇总而来。
    """

    __tablename__ = "aggregated_job_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)  # → aggregated_jobs.id
    source: Mapped[str] = mapped_column(String(50), nullable=False)           # 飞书 / 牛客 / 手动
    source_id: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    source_updated: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("job_id", "source", name="uq_agg_sources_job_source"),
    )


class CompanyBizType(Base):
    """公司 → 企业类型 判断缓存（AI 兜底判断 / 人工校正）。

    method: "ai"（AI 推断）/ "manual"（人工校正，AI 不覆盖）。
    空字符串表示"已判断过但不确定"（缓存以避免重复烧 token）。
    """

    __tablename__ = "company_biz_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    biz_type: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    method: Mapped[str] = mapped_column(String(10), default="ai", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )
