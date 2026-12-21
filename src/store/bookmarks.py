"""Chrome 书签桥：把扩展推送的书签树导入投递台账（FR-002 的批量导入通道）。

数据来源：本机 Chrome 扩展「JobTrack 书签桥」调用 chrome.bookmarks.getTree()
推送的书签树（含账号书签）。
同步规则：
- 只收录「待投 / 已投」文件夹（含其子文件夹）下的 http(s) 链接；
- 按 URL 去重；重复同步时状态只做自动态之间的更新（如 待投 → 已投），
  人工改过的状态（笔试/面试/offer/拒/默拒）不会被覆盖；
- 投递日期未知，暂用导入当天；岗位信息留空待补，备注保留来源文件夹；
- 书签从「待投/已投」移出（或删除）时，自动导入的记录同步删除；
  但人工改过状态（笔试/面试/offer/拒/默拒）的记录保留，避免丢进度。
"""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlparse

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.store.models import Job, JobStatus

FOLDER_TODO = "待投"
FOLDER_APPLIED = "已投"
AUTO_STATUSES = {JobStatus.TODO, JobStatus.APPLIED}
NOTE_PREFIX = "Chrome 书签自动导入"

# 常见网申系统域名 → 平台名（未知域名直接用主机名）
PLATFORM_BY_DOMAIN = {
    "zhiye.com": "北森",
    "hotjob.cn": "北森",
    "mokahr.com": "Moka",
    "jobs.feishu.cn": "飞书招聘",
    "zhaopin.com": "智联招聘",
    "iguopin.com": "国聘",
    "weixin.qq.com": "公众号",
    "nowcoder.com": "牛客",
}

# 标题尾缀（长的在前，避免"招聘官网"被"招聘"先截断）与泛化词
_STRIP_SUFFIXES = ("管理培训生项目", "管理培训生", "招聘官网", "招聘平台",
                   "招聘主页", "校园招聘", "网申门户", "人才网", "招聘", "校招",
                   "官网")
_GENERIC = {"校园招聘", "社会招聘", "招聘", "校招", "招聘官网", "招聘平台",
            "网申门户", "落地页", "首页", "主页", "详细", "职位详情",
            "校园", "秋招", "春招"}
# 口号/栏目词：公司名里出现这些基本可判定"没洗干净"（交 AI 兜底）
_SLOGAN_MARKERS = ("启动", "上线", "开启", "官宣", "集结", "重磅", "招募", "来袭",
                   "即将", "报名", "宣讲", "诚聘", "热招", "高校", "青年",
                   "offer", "Offer", "OFFER")
# 标题常见前缀口号
_FLUFF_PREFIXES = ("欢迎加入", "欢迎投递", "重磅", "官宣", "集结")
_YEAR_RE = re.compile(r"20\d{2}")


def _platform_of(url: str) -> str:
    """按域名识别招聘系统（北森/Moka/智联…），未知返回主机名。"""
    host = (urlparse(url).netloc or "").lower().split(":")[0]
    for domain, name in PLATFORM_BY_DOMAIN.items():
        if host == domain or host.endswith("." + domain):
            return name
    return host


def _cut_year(s: str) -> str:
    """去掉年份：开头年份直接删；中间年份处截断（"西门子2027秋季..." → "西门子"）。"""
    m = _YEAR_RE.search(s)
    if not m:
        return s
    if m.start() > 0:
        cut = s[: m.start()].strip(" -—_|·！!，,。")
        if cut:
            return cut
    elif m.end() < len(s):
        return s[m.end():].strip(" -—_|·！!，,。") or s
    return s


def _strip_fluff(s: str) -> str:
    """去掉开头口号（"欢迎加入拓竹科技" → "拓竹科技"）。"""
    for pre in _FLUFF_PREFIXES:
        if s.startswith(pre) and len(s) > len(pre):
            return s[len(pre):].strip(" -—_|·！!，,。")
    return s


def _looks_slogan(s: str) -> bool:
    return any(m in s for m in _SLOGAN_MARKERS)


def _clean_company(title: str, url: str) -> str:
    """从书签标题猜公司名：去尾缀/口号/年份；拿不准的交给 AI 兜底（company_cleaner）。"""
    t = (title or "").strip() or (urlparse(url).netloc or url)
    parts = [p.strip() for p in re.split(r"[—–|·\-！!，,。]", t) if p.strip()]
    for p in reversed(parts):
        s = p
        for suf in _STRIP_SUFFIXES:
            if s.endswith(suf) and len(s) > len(suf):
                s = s[: -len(suf)].strip(" -—_|·！!，,。")
                break
        s = _cut_year(_strip_fluff(s))
        if not s or s in _GENERIC or _looks_slogan(s):
            continue
        return s
    s = _cut_year(_strip_fluff(t))
    return s or t


def looks_like_raw_title(name: str, url: str = "") -> bool:
    """公司名是否"没洗干净"（规则会改动它，或本身仍像标题/太短太长的）。"""
    s = (name or "").strip()
    if not s:
        return False
    if _clean_company(s, url) != s:
        return True
    if len(s) < 3 or len(s) > 12:
        return True
    if _YEAR_RE.search(s) or _looks_slogan(s):
        return True
    return any(k in s for k in ("招聘", "校招", "启动", "公告", "简章",
                                "管培生", "推荐"))


def _collect(node: dict, folder: str | None, path: list[str],
             out: list[dict]) -> bool:
    """递归遍历书签树，收集「待投 / 已投」文件夹下的链接。

    返回子树中是否出现过目标文件夹（供删除同步做安全阀）。
    """
    title = (node.get("title") or "").strip()
    children = node.get("children")
    if children is None:                       # URL 节点
        url = (node.get("url") or "").strip()
        if folder and url.startswith(("http://", "https://")):
            out.append({"title": title, "url": url, "status": folder,
                        "folder": "/".join(path)})
        return False
    seen = False                               # 文件夹节点：匹配则继承给子树
    new_folder = folder
    if FOLDER_TODO in title:
        new_folder = JobStatus.TODO.value
        seen = True
    elif FOLDER_APPLIED in title:
        new_folder = JobStatus.APPLIED.value
        seen = True
    for child in children:
        if isinstance(child, dict):
            child_path = path + [title] if title else path
            seen = _collect(child, new_folder, child_path, out) or seen
    return seen


def import_bookmark_tree(session: Session, tree: list) -> dict:
    """导入书签树（含删除同步），返回 {new, updated, deleted, kept, skipped, total}。

    删除语义：书签从「待投/已投」移出（或删除）后，对应自动导入记录同步删除；
    人工改过状态的记录保留（kept，避免丢进度）。
    安全阀：整棵树里没出现任何目标文件夹（异常同步）时跳过删除。
    """
    items: list[dict] = []
    folder_seen = False
    for root in tree or []:
        if isinstance(root, dict):
            folder_seen = _collect(root, None, [], items) or folder_seen

    # 同一 URL 出现在多处：已投优先（状态更靠后）
    merged: dict[str, dict] = {}
    for item in items:
        cur = merged.get(item["url"])
        if cur is None or (cur["status"] != JobStatus.APPLIED.value
                           and item["status"] == JobStatus.APPLIED.value):
            merged[item["url"]] = item

    existing = {j.link: j for j in session.scalars(select(Job)) if j.link}
    new = updated = skipped = 0
    today = date.today()
    for url, item in merged.items():
        job = existing.get(url)
        if job is None:
            session.add(Job(
                company=_clean_company(item["title"], url),
                position="",               # 书签里没有岗位信息，后续在页面补
                platform=_platform_of(url),
                date=today,
                status=JobStatus(item["status"]),
                link=url,
                note=f"{NOTE_PREFIX}（{item['folder']}）",
            ))
            new += 1
        elif job.status in AUTO_STATUSES and job.status.value != item["status"]:
            job.status = JobStatus(item["status"])
            updated += 1
        else:
            skipped += 1

    # 删除同步：书签已移出目标文件夹的自动导入记录
    deleted = kept = 0
    if folder_seen:
        for job in list(existing.values()):
            if job.link in merged:
                continue
            if not (job.note or "").startswith(NOTE_PREFIX):
                continue               # 手动添加的记录永不被删除同步动到
            if job.status in AUTO_STATUSES:
                session.execute(delete(Job).where(Job.parent_id == job.id))
                session.delete(job)
                deleted += 1
            else:
                kept += 1              # 人工进度记录保留

    if new or updated or deleted:
        session.commit()
    return {"new": new, "updated": updated, "deleted": deleted, "kept": kept,
            "skipped": skipped, "total": len(merged)}
