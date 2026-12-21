"""小红书爬虫模块（FR-007 / FR-012）——调用 xiaohongshu-cli 抓取帖子与评论。

数据源：小红书网页版（xiaohongshu-cli 走逆向 API，独立 venv 安装）。
可行性依据：docs/可行性调查.md（2026-09-24 登录/搜索/正文/评论全部实测通过）。
反爬风险与纪律：只读低频；工具内置随机请求延迟；单任务限量（≤ max_limit）；
    不频繁切换账号；遇验证码（NeedVerifyError）立即停止；仅使用工具小号。

职责边界：本模块只负责「调用工具 + 解析数据」，不直接写数据库
（落库由 src/scheduler/xhs_worker 走 src/store 完成）。
解析函数（parse_count / extract_* / flatten_comments / note_url）全部可离线测试。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from src.config import get as cfg


class XhsCrawlError(RuntimeError):
    """小红书抓取失败（工具路径未配置 / 命令失败 / 输出无法解析）。"""


class XhsRiskControlError(XhsCrawlError):
    """触发风控/验证码——必须立即停止本轮抓取（保护账号）。"""


_RISK_PATTERNS = (
    "needverify", "need_verify", "verify_type", "验证码", "风控", "captcha",
    "扫码验证", "security check", "登录已过期",
)


def _raise_if_risk(*texts: str) -> None:
    """输出里出现风控/验证码特征 → 立即抛出（停止本轮）。"""
    blob = " ".join(t for t in texts if t).lower()
    if any(p in blob for p in _RISK_PATTERNS):
        raise XhsRiskControlError("检测到验证码/风控信号，已停止抓取；请稍后检查账号状态")


def get_tool_exe() -> str:
    """读取 xiaohongshu-cli 可执行文件路径（config: sources.xiaohongshu.tool_exe）。"""
    exe = (cfg("sources", "xiaohongshu", "tool_exe", default="") or "").strip()
    if not exe:
        raise XhsCrawlError(
            "未配置 xiaohongshu-cli 路径：请在 config.local.yaml 的 "
            "sources.xiaohongshu.tool_exe 填入 xhs.exe 的完整路径"
        )
    return exe


def parse_count(v) -> int:
    """把 '1.2万' / '3456' / '' 这类计数解析成整数。"""
    s = str(v).strip()
    if not s:
        return 0
    if s.endswith("万"):
        try:
            return int(float(s[:-1]) * 10000)
        except ValueError:
            return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def run_cli(args: list[str], *, exe: str | None = None, timeout: int = 180) -> tuple[str, str]:
    """执行一次 xhs 命令，返回 (stdout, stderr)。"""
    exe = exe or get_tool_exe()
    try:
        proc = subprocess.run([exe, *args], capture_output=True, timeout=timeout)
    except FileNotFoundError as e:
        raise XhsCrawlError(f"找不到 xhs 可执行文件：{exe}") from e
    except subprocess.TimeoutExpired as e:
        raise XhsCrawlError(f"xhs 命令超时（{timeout}s）：{' '.join(args[:3])}") from e
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    _raise_if_risk(err)
    return out, err


def _load_json(out: str, err: str, what: str) -> dict:
    """解析工具输出为 JSON；失败给出可读错误。"""
    try:
        payload = json.loads(out)
    except json.JSONDecodeError as e:
        detail = (out or err)[:200].replace("\n", " ")
        _raise_if_risk(out, err)
        raise XhsCrawlError(f"{what}返回无法解析为 JSON：{detail}") from e
    if not isinstance(payload, dict):
        raise XhsCrawlError(f"{what}返回格式异常：{str(payload)[:200]}")
    return payload


def note_url(note: dict) -> str:
    """拼帖子的原始链接（带 xsec_token，供落库与回看）。"""
    return f"https://www.xiaohongshu.com/explore/{note['id']}?xsec_token={note.get('token', '')}"


def extract_search_items(payload: dict) -> list[dict]:
    """从 `xhs search --json` 输出中提取帖子条目（去重 + 计数解析）。"""
    if not payload.get("ok"):
        msg = str(payload.get("error") or payload.get("message") or payload)[:200]
        _raise_if_risk(msg)
        raise XhsCrawlError(f"搜索失败：{msg}")
    items = (payload.get("data") or {}).get("items") or []
    notes, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        nc = it.get("note_card") or {}
        nid = it.get("id")
        if not nc or not nid or nid in seen:
            continue
        seen.add(nid)
        inter = nc.get("interact_info") or {}
        notes.append({
            "id": nid,
            "token": it.get("xsec_token", ""),
            "title": (nc.get("display_title") or "").strip(),
            "author": ((nc.get("user") or {}).get("nickname") or "").strip(),
            "likes": parse_count(inter.get("liked_count", 0)),
            "comments": parse_count(inter.get("comment_count", 0)),
        })
    return notes


def extract_note_detail(payload: dict) -> dict | None:
    """从 `xhs read --json` 输出中提取帖子正文信息；无数据返回 None。"""
    items = (payload.get("data") or {}).get("items") or []
    items = [it for it in items if isinstance(it, dict)]
    if not items:
        return None
    nc = items[0].get("note_card") or {}
    note_id = nc.get("note_id") or items[0].get("id") or ""
    if not note_id:
        return None
    inter = nc.get("interact_info") or {}
    return {
        "note_id": str(note_id),
        "title": (nc.get("title") or "").strip(),
        "content": (nc.get("desc") or "").strip(),
        "author": ((nc.get("user") or {}).get("nickname") or "").strip(),
        "like_count": parse_count(inter.get("liked_count", 0)),
        "comment_count": parse_count(inter.get("comment_count", 0)),
    }


def flatten_comments(payload: dict) -> list[dict]:
    """从 `xhs comments --json` 输出中展平一级评论 + 二级回复。"""
    comments = (payload.get("data") or {}).get("comments") or []
    flat: list[dict] = []
    for c in comments:
        if not isinstance(c, dict):
            continue
        ui = c.get("user_info") or c.get("user") or {}
        flat.append({
            "comment_id": str(c.get("id") or ""),
            "author": (ui.get("nickname") or ui.get("nick_name") or "").strip(),
            "content": (c.get("content") or "").strip(),
            "like_count": parse_count(c.get("like_count", 0)),
            "is_sub": False,
        })
        for sc in (c.get("sub_comments") or []):
            if not isinstance(sc, dict):
                continue
            sui = sc.get("user_info") or sc.get("user") or {}
            flat.append({
                "comment_id": str(sc.get("id") or ""),
                "author": (sui.get("nickname") or sui.get("nick_name") or "").strip(),
                "content": (sc.get("content") or "").strip(),
                "like_count": parse_count(sc.get("like_count", 0)),
                "is_sub": True,
            })
    return flat


# ---------- 博主监控（FR-015）：用户解析 + 博主帖子列表 ----------

_USER_ID_RE = re.compile(r"^[0-9a-f]{24}$")
_PROFILE_URL_RE = re.compile(r"/user/profile/([0-9a-f]{24})")


def extract_users(payload: dict) -> list[dict]:
    """从 `xhs search-user --json` 输出中提取用户条目（昵称/红书号/user_id）。"""
    if not payload.get("ok"):
        msg = str(payload.get("error") or payload.get("message") or payload)[:200]
        _raise_if_risk(msg)
        raise XhsCrawlError(f"搜索用户失败：{msg}")
    users: list[dict] = []
    for item in (payload.get("data") or {}).get("user_info_dtos") or []:
        base = (item or {}).get("user_base_dto") or {}
        uid = str(base.get("user_id") or "").strip()
        if not uid:
            continue
        users.append({
            "user_id": uid,
            "nickname": str(base.get("user_nickname") or "").strip(),
            "red_id": str(base.get("red_id") or "").strip(),
            "desc": str(base.get("desc") or "").strip(),
        })
    return users


def search_users(keyword: str, *, exe: str | None = None) -> list[dict]:
    """按昵称/小红书号搜索用户（`xhs search-user`）。"""
    out, err = run_cli(["search-user", keyword, "--json"], exe=exe)
    return extract_users(_load_json(out, err, "搜索用户"))


def resolve_user(identifier: str, *, exe: str | None = None) -> dict:
    """把用户输入（user_id / 主页链接 / 小红书号 / 昵称）解析为博主信息。

    返回 {"user_id", "nickname", "red_id"}；找不到或多义时抛 XhsCrawlError。
    """
    s = (identifier or "").strip()
    if not s:
        raise XhsCrawlError("请输入小红书号、主页链接或昵称")
    m = _PROFILE_URL_RE.search(s)
    if m:
        return {"user_id": m.group(1), "nickname": "", "red_id": ""}
    if _USER_ID_RE.match(s):
        return {"user_id": s, "nickname": "", "red_id": ""}
    users = search_users(s, exe=exe)
    for u in users:                       # 红书号精确匹配优先
        if u["red_id"] == s:
            return u
    for u in users:                       # 其次昵称精确匹配
        if u["nickname"] == s:
            return u
    if len(users) == 1:
        return users[0]
    if not users:
        raise XhsCrawlError(f"没找到匹配「{s}」的用户（可改用主页链接或小红书号）")
    raise XhsCrawlError(f"「{s}」搜到多个用户，请改用主页链接或小红书号")


def extract_user_posts(payload: dict) -> tuple[list[dict], str]:
    """从 `xhs user-posts --json` 输出中提取帖子条目，返回 (notes, next_cursor)。"""
    if not payload.get("ok"):
        msg = str(payload.get("error") or payload.get("message") or payload)[:200]
        _raise_if_risk(msg)
        raise XhsCrawlError(f"拉取博主帖子失败：{msg}")
    data = payload.get("data") or {}
    notes, seen = [], set()
    for nc in data.get("notes") or []:
        if not isinstance(nc, dict):
            continue
        nid = nc.get("note_id")
        if not nid or nid in seen:
            continue
        seen.add(nid)
        inter = nc.get("interact_info") or {}
        notes.append({
            "id": nid,
            "token": nc.get("xsec_token", ""),
            "title": str(nc.get("display_title") or "").strip(),
            "author": ((nc.get("user") or {}).get("nickname") or "").strip(),
            "likes": parse_count(inter.get("liked_count", 0)),
            "comments": 0,          # 博主列表接口不返回评论数
        })
    cursor = str(data.get("cursor") or "")
    if not data.get("has_more"):
        cursor = ""                  # 空 cursor = 已到最后一页
    return notes, cursor


def user_posts(user_id: str, *, cursor: str | None = None,
               exe: str | None = None) -> tuple[list[dict], str]:
    """拉取某博主一页帖子（`xhs user-posts`），返回 (notes, next_cursor)。"""
    args = ["user-posts", user_id, "--json"]
    if cursor:
        args += ["--cursor", cursor]
    out, err = run_cli(args, exe=exe)
    return extract_user_posts(_load_json(out, err, "博主帖子"))


def search_notes(keyword: str, *, sort: str = "popular", limit: int = 10,
                 exe: str | None = None) -> list[dict]:
    """搜索关键词，返回帖子条目（popular 按点赞降序截断到 limit 条）。"""
    out, err = run_cli(["search", keyword, "--sort", sort, "--json"], exe=exe)
    notes = extract_search_items(_load_json(out, err, "搜索"))
    if sort == "popular":
        notes.sort(key=lambda x: x["likes"], reverse=True)
    return notes[:limit]


def fetch_note(note: dict, *, exe: str | None = None) -> dict | None:
    """抓单条帖子正文；失败返回 None（不中断整批）；风控信号直接中止。"""
    out, err = run_cli(["read", note_url(note), "--json"], exe=exe)
    _raise_if_risk(err)
    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        _raise_if_risk(str(out)[:500])
        return None
    return extract_note_detail(payload)


def fetch_comments(note: dict, *, exe: str | None = None) -> list[dict]:
    """抓单条帖子的评论；失败返回空列表（不中断整批）；风控信号直接中止。"""
    out, err = run_cli(["comments", note_url(note), "--json"], exe=exe)
    _raise_if_risk(err)
    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict) or not payload.get("ok"):
        _raise_if_risk(str(out)[:500])
        return []
    return flatten_comments(payload)


def check_login(*, exe: str | None = None, timeout: int = 30) -> dict:
    """查询当前登录状态（`xhs status --json`），失败不抛错、以 error 字段返回。"""
    try:
        out, err = run_cli(["status", "--json"], exe=exe, timeout=timeout)
        payload = _load_json(out, err, "登录状态")
    except XhsCrawlError as e:
        return {"authenticated": False, "name": "", "user_id": "", "error": str(e)}
    if not payload.get("ok"):
        msg = str(payload.get("error") or payload.get("message") or "未登录")[:200]
        return {"authenticated": False, "name": "", "user_id": "", "error": msg}
    data = payload.get("data") or {}
    user = data.get("user") or {}
    return {
        "authenticated": bool(data.get("authenticated")),
        "name": (user.get("name") or user.get("nickname") or "").strip(),
        "user_id": str(user.get("id") or ""),
        "error": "",
    }


def cookie_saved_at() -> float | None:
    """读取登录态文件（~/.xiaohongshu-cli/cookies.json）的保存时间（epoch 秒）。"""
    path = Path.home() / ".xiaohongshu-cli" / "cookies.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        saved_at = data.get("saved_at")
        return float(saved_at) if saved_at else None
    except (OSError, ValueError, TypeError):
        return None
