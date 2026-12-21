"""飞书共享多维表格爬虫（FR-006：飞书渠道）。

数据源：飞书公开分享的多维表格（匿名只读，无需登录）。
可行性依据：docs/可行性调查.md —— 2026-09-25 实测：
  1. 分享视图免登录可读（Playwright 无头实测通过）；
  2. 数据接口 /space/api/v1/bitable/{token}/records（offset/limit 分页，单页上限 3000）；
  3. 响应内容为 base64+gzip 编码 JSON（recordMap 记录 + fieldMap 字段/选项映射）；
  4. 带匿名 cookies（data/feishu_cookies.json）时 requests 可直连，无需浏览器。
反爬风险与纪律：匿名只读、低频（一次全量约 6 个请求）、不绕过访问控制、
  仅个人自用不传播；接口异常即停止并提示刷新会话。

会话刷新（cookies 过期时运行一次）：
  用项目下 .venv-xhs 的 python 运行 tools/feishu_refresh_session.py

职责边界：本模块只负责「拉取 + 解码 + 解析 + 过滤」，不直接写数据库
（落库由 src/scheduler/feishu_sync.py 走 src/store 完成）。
"""
from __future__ import annotations

import base64
import gzip
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import requests

ROOT = Path(__file__).resolve().parents[2]
COOKIE_PATH = ROOT / "data" / "feishu_cookies.json"

PAGE_LIMIT = 3000  # 接口单页上限
TIMEOUT_S = 40

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36 Edg/142.0.0.0"
    ),
    "Accept": "application/json, text/plain, */*",
    "x-lgw-terminal-type": "2",
    "x-lsc-terminal": "web",
}

REFRESH_HINT = "匿名会话可能已过期：请运行 tools/feishu_refresh_session.py 刷新后重试"


class FeishuCrawlError(RuntimeError):
    """飞书抓取失败（配置缺失 / 会话失效 / 请求失败 / 解码失败）。"""


# ---------- 会话 ----------


def load_cookies(path: Path | None = None) -> dict:
    """读取匿名会话 cookies（Playwright 导出的数组 → {name: value}）。"""
    path = path or COOKIE_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise FeishuCrawlError(
            f"读取会话文件失败（{path.name}）：{e}。{REFRESH_HINT}"
        ) from e
    if isinstance(data, list):
        cookies = {c.get("name"): c.get("value") for c in data
                   if isinstance(c, dict) and c.get("name")}
    elif isinstance(data, dict):
        cookies = dict(data)
    else:
        cookies = {}
    if not cookies:
        raise FeishuCrawlError(f"会话文件为空：{path}。{REFRESH_HINT}")
    return cookies


# ---------- 解码 ----------


def decode_payload(raw):
    """把接口返回的 base64+gzip 载荷解码为 Python 对象；非字符串原样返回。"""
    if not isinstance(raw, str):
        return raw
    try:
        blob = base64.b64decode(raw)
        if blob[:2] == b"\x1f\x8b":
            blob = gzip.decompress(blob)
        return json.loads(blob.decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise FeishuCrawlError(f"数据解码失败：{type(e).__name__}: {e}") from e


# ---------- 网络 ----------


def _get_json(url: str, cookies: dict, session: requests.Session | None = None) -> dict:
    sess = session or requests
    try:
        r = sess.get(url, headers=HEADERS, cookies=cookies, timeout=TIMEOUT_S)
    except requests.RequestException as e:
        raise FeishuCrawlError(f"请求失败：{type(e).__name__}: {e}") from e
    try:
        payload = r.json()
    except ValueError as e:
        raise FeishuCrawlError(
            f"响应不是合法 JSON（HTTP {r.status_code}）。{REFRESH_HINT}"
        ) from e
    if payload.get("code") != 0:
        raise FeishuCrawlError(
            f"接口返回 code={payload.get('code')} msg={payload.get('msg')}。{REFRESH_HINT}"
        )
    return payload


def fetch_field_map(host: str, base_token: str, table_id: str, view_id: str,
                    cookies: dict, session: requests.Session | None = None) -> dict:
    """拉取字段表：返回 fieldMap {字段ID: {name, type, property.options...}}。"""
    params = [
        ("tableID", table_id), ("viewID", view_id),
        ("recordLimit", "200"), ("ondemandLimit", "200"),
        ("needBase", "true"), ("viewLazyLoad", "true"), ("ondemandVer", "2"),
        ("openType", "0"), ("noMissCS", "true"), ("optimizationFlag", "1"),
        ("removeFmlExtra", "true"),
    ]
    url = f"{host}/space/api/v1/bitable/{base_token}/clientvars?{urlencode(params)}"
    payload = _get_json(url, cookies, session)
    table = decode_payload((payload.get("data") or {}).get("table"))
    field_map = (table or {}).get("fieldMap") if isinstance(table, dict) else None
    if not field_map:
        raise FeishuCrawlError(f"字段表为空或格式异常。{REFRESH_HINT}")
    return field_map


def fetch_records_page(host: str, base_token: str, table_id: str, view_id: str,
                       offset: int, limit: int, cookies: dict,
                       session: requests.Session | None = None) -> dict:
    """拉取一页记录，返回解码后的 payload（recordMap / tableRecordNum）。"""
    params = [
        ("tableId", table_id), ("viewId", view_id),
        ("depRev", "{}"), ("viewLazyLoad", "true"),
        ("offset", str(offset)), ("limit", str(limit)),
        ("tableID", table_id), ("viewID", view_id), ("removeFmlExtra", "true"),
    ]
    url = f"{host}/space/api/v1/bitable/{base_token}/records?{urlencode(params)}"
    payload = _get_json(url, cookies, session)
    data = decode_payload((payload.get("data") or {}).get("records"))
    if not isinstance(data, dict) or "recordMap" not in data:
        raise FeishuCrawlError(f"记录数据格式异常。{REFRESH_HINT}")
    return data


def fetch_records(host: str, base_token: str, table_id: str, view_id: str,
                  cookies: dict, *, limit: int | None = None,
                  session: requests.Session | None = None,
                  sleep_s: float = 1.0) -> dict:
    """分页拉取全部记录，返回 {record_id: 原始字段}；limit 可限制条数（调试用）。"""
    sess = session or requests.Session()
    records: dict = {}
    total: int | None = None
    offset = 0
    empty_pages = 0
    while True:
        page = fetch_records_page(host, base_token, table_id, view_id,
                                  offset, PAGE_LIMIT, cookies, sess)
        page_map = page.get("recordMap") or {}
        if total is None:
            total = int(page.get("tableRecordNum") or 0)
        new = 0
        for rid, fields in page_map.items():
            if rid not in records:
                records[rid] = fields
                new += 1
        if limit and len(records) >= limit:
            break
        if total and len(records) >= total:
            break
        if not page_map or new == 0:
            empty_pages += 1
            if not page_map or empty_pages >= 2:   # 连续空页 → 停止，避免死循环
                break
        else:
            empty_pages = 0
        offset += len(page_map)
        time.sleep(sleep_s)  # 礼貌间隔
    if limit:
        records = dict(list(records.items())[:limit])
    if total and len(records) < total:
        print(f"[feishu] 提示：本次拉取 {len(records)}/{total} 条"
              f"（可能分页遗漏，或表格恰好正在被编辑）", flush=True)
    return records


# ---------- 解析 ----------


def read_text(value) -> str:
    """文本/链接类字段：拼接 text 段。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = []
        for seg in value:
            if isinstance(seg, dict):
                t = seg.get("text") or seg.get("name") or ""
                if t:
                    parts.append(str(t))
            elif isinstance(seg, str):
                parts.append(seg)
        return "".join(parts).strip()
    return str(value).strip()


_LINK_PLACEHOLDERS = {"投递", "公告", "投递链接", "公告链接", "链接", "查看", "详情"}
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def read_link(value) -> str:
    """链接类字段：优先取真实 URL（seg.link 或 http 文本），邮箱转 mailto；
    纯占位文字（"投递""公告"这类）视为空。

    飞书链接单元格常见为 [{"type": "url", "text": "公告", "link": "https://..."}]，
    真实地址在 link 属性里；也有 [{"text": "投递邮箱："}, {"text": "x@y.com", "link": "mailto:x@y.com"}]。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return "" if value.strip() in _LINK_PLACEHOLDERS else value.strip()
    if isinstance(value, dict):
        value = [value]
    if isinstance(value, list):
        urls: list[str] = []
        mails: list[str] = []
        texts: list[str] = []
        for seg in value:
            if isinstance(seg, str):
                seg = {"text": seg}
            if not isinstance(seg, dict):
                continue
            link = str(seg.get("link") or "").strip()
            text = str(seg.get("text") or "").strip()
            for cand in (link, text):
                if cand.startswith(("http://", "https://")):
                    urls.append(cand)
            if link.startswith("mailto:"):
                mails.append(link)
            elif text and not text.startswith(("http://", "https://")):
                m = _EMAIL_RE.search(text)
                if m:
                    mails.append("mailto:" + m.group(0))
            if text:
                texts.append(text)
        if urls:
            return urls[0]
        if mails:
            return mails[0]
        joined = "".join(texts).strip()
        return "" if joined in _LINK_PLACEHOLDERS else joined
    return str(value).strip()


def read_options(value, options: dict) -> list[str]:
    """单选/多选字段：选项 ID → 名称（未映射的原样保留）。"""
    if value is None:
        return []
    vals = value if isinstance(value, list) else [value]
    out: list[str] = []
    for v in vals:
        if isinstance(v, str):
            name = options.get(v, v)
            if name and name not in out:
                out.append(name)
    return out


def read_date(value) -> str:
    """日期字段：毫秒时间戳 → YYYY-MM-DD。"""
    if not isinstance(value, (int, float)) or value <= 0:
        return ""
    try:
        return datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d")
    except (OSError, OverflowError, ValueError):
        return ""


def _build_index(field_map: dict) -> dict:
    """{字段名: {"options": {选项ID: 名称}}}。"""
    index: dict = {}
    for _fid, fl in (field_map or {}).items():
        if not isinstance(fl, dict) or not fl.get("name"):
            continue
        options = {}
        prop = fl.get("property") or {}
        for opt in (prop.get("options") or []) if isinstance(prop, dict) else []:
            if isinstance(opt, dict) and opt.get("id"):
                options[opt["id"]] = str(opt.get("name") or "")
        index[fl["name"]] = {"options": options}
    return index


def _value_of(record: dict, field_map: dict, name: str):
    """按字段名取某条记录的原始值。"""
    for fid, fl in (field_map or {}).items():
        if isinstance(fl, dict) and fl.get("name") == name:
            return (record.get(fid) or {}).get("value")
    return None


def parse_rows(record_map: dict, field_map: dict) -> list[dict]:
    """把原始 recordMap 解析成可读行（字段名+选项名+日期）。"""
    index = _build_index(field_map)

    def names(value, field_name):
        return read_options(value, index.get(field_name, {}).get("options", {}))

    rows = []
    for rid, record in (record_map or {}).items():
        if not isinstance(record, dict):
            continue
        company = read_text(_value_of(record, field_map, "公司"))
        position = read_text(_value_of(record, field_map, "招聘岗位"))
        link = read_link(_value_of(record, field_map, "简历投递链接")) or \
            read_link(_value_of(record, field_map, "公告链接"))
        rows.append({
            "record_id": rid,
            "company": company,
            "position": position,
            "city_names": names(_value_of(record, field_map, "工作地点"), "工作地点"),
            "batch_names": names(_value_of(record, field_map, "批次"), "批次"),
            "grade_names": names(_value_of(record, field_map, "招聘届次"), "招聘届次"),
            "industry_names": names(_value_of(record, field_map, "行业类别"), "行业类别"),
            "biz_type": "、".join(names(_value_of(record, field_map, "企业类型"), "企业类型")),
            "education": read_text(_value_of(record, field_map, "学历要求")),
            "link": link,
            "deadline": read_text(_value_of(record, field_map, "截止时间")),
            "updated": read_date(_value_of(record, field_map, "更新时间")),
            "batch_text": " ".join(names(_value_of(record, field_map, "批次"), "批次")),
        })
    return rows


# ---------- 过滤 ----------


def _match_any(values: list[str], wants: list[str], mode: str) -> bool:
    """包含判定：exact=选项精确匹配；contains=文本子串包含。"""
    if not wants:
        return True
    if mode == "contains":
        joined = " ".join(values)
        return any(w and w in joined for w in wants)
    wanted = set(wants)
    return any(v in wanted for v in values)


def filter_rows(rows: list[dict], *, batches: list[str], batch_mode: str = "exact",
                cities: list[str], city_mode: str = "contains") -> list[dict]:
    """按「批次 + 工作地点」过滤（两者同时满足）。"""
    kept = []
    for r in rows:
        batch_vals = r.get("batch_names") or ([r.get("batch_text")] if r.get("batch_text") else [])
        if not _match_any(batch_vals, batches, batch_mode):
            continue
        if not _match_any(r.get("city_names") or [], cities, city_mode):
            continue
        kept.append(r)
    return kept


# ---------- 便捷入口 ----------


def fetch_rows(*, host: str, base_token: str, table_id: str, view_id: str,
               limit: int | None = None, cookies: dict | None = None,
               sleep_s: float = 1.0) -> list[dict]:
    """完整抓取流程：字段表 → 记录分页 → 解析为可读行（不做过滤）。"""
    cookies = cookies or load_cookies()
    field_map = fetch_field_map(host, base_token, table_id, view_id, cookies)
    record_map = fetch_records(host, base_token, table_id, view_id, cookies,
                               limit=limit, sleep_s=sleep_s)
    return parse_rows(record_map, field_map)
