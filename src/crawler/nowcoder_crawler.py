"""牛客校招职位爬虫（FR-006：牛客渠道）。

数据源：牛客网校招职位列表（接口：POST www.nowcoder.com/np-api/u/job/square-search）。
可行性依据：docs/可行性调查.md —— 2026-09-26 实测：匿名可访问、分页有效、
上海校招共 317 条 / 16 页；字段含公司、城市、届次、投递截止、技能标签等。
反爬风险与纪律：商业平台——低频只读（每天一次全量约 16 个请求）、仅个人自用。

职责边界：本模块只负责「抓取 + 解析」，不直接写数据库
（落库由 src/scheduler/nowcoder_sync.py 走 src/store 完成）。
"""
from __future__ import annotations

import time
from datetime import datetime

import requests

API_URL = "https://www.nowcoder.com/np-api/u/job/square-search"

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://www.nowcoder.com/jobs/school/jobs",
}


class NowcoderCrawlError(RuntimeError):
    """牛客抓取失败（请求失败 / 响应异常）。"""


def job_page_url(job_id) -> str:
    """职位详情页链接。"""
    return f"https://www.nowcoder.com/jobs/detail/{job_id}"


def _ms_to_date(ms) -> str:
    """毫秒时间戳 → YYYY-MM-DD（空/非法返回空串）。"""
    try:
        value = int(ms)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    try:
        return datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d")
    except (OSError, OverflowError, ValueError):
        return ""


def parse_jobs(items: list[dict], *, recruit_type: int = 1) -> list[dict]:
    """把接口条目解析成统一职位结构（只保留目标招聘类型）。

    条目结构：{"data": {职位字段…}, "rc_type": …}；
    公司信息在 data.recommendInternCompany（tagId 即 companyId）。
    """
    out: list[dict] = []
    for item in items or []:
        data = (item or {}).get("data") or {}
        if not isinstance(data, dict):
            continue
        try:
            if int(data.get("recruitType") or 0) != int(recruit_type):
                continue
        except (TypeError, ValueError):
            continue
        job_id = data.get("id") or data.get("jobId")
        if not job_id:
            continue
        company_info = data.get("recommendInternCompany") or {}
        if not isinstance(company_info, dict):
            company_info = {}
        company = str(company_info.get("companyName")
                      or data.get("companyName") or "").strip()
        industries = company_info.get("industryTagNameList") or []
        if isinstance(industries, str):
            industries = [industries]
        city = str(data.get("jobCity") or "").strip()
        cities = data.get("jobCityList") or ([city] if city else [])
        skills = [x.strip() for x in str(data.get("jobKeys") or "").split(",") if x.strip()]
        out.append({
            "job_id": str(job_id),
            "title": str(data.get("jobName") or "").strip(),
            "company": company,
            "city": city,
            "cities": [str(c) for c in cities if c],
            "link": job_page_url(job_id),
            "graduation": str(data.get("graduationYear") or "").strip(),
            "education": str(data.get("education") or "").strip(),
            "deliver_end": _ms_to_date(data.get("deliverEnd")),
            "skills": skills,
            "industry": "/".join(str(x).strip() for x in industries if str(x).strip()),
            "scale": str(company_info.get("personScales")
                         or company_info.get("scaleTagName") or "").strip(),
        })
    return out


def fetch_page(page: int, *, city: str = "", recruit_type: int = 1,
               page_size: int = 20,
               session: requests.Session | None = None) -> tuple[list[dict], int, int]:
    """抓取一页，返回 (原始条目, total_count, total_page)。"""
    form = {
        "careerJobId": "", "jobCity": city, "query": "", "random": "false",
        "recommend": "false", "recruitType": str(recruit_type), "salaryType": "2",
        "pageSize": str(page_size), "requestFrom": "1", "order": "0",
        "pageSource": "5001", "page": str(page),
    }
    sess = session or requests
    try:
        response = sess.post(API_URL, data=form, headers=HEADERS, timeout=30)
    except requests.RequestException as e:
        raise NowcoderCrawlError(f"请求失败：{type(e).__name__}: {e}") from e
    try:
        payload = response.json()
    except ValueError as e:
        raise NowcoderCrawlError(
            f"响应不是 JSON（HTTP {response.status_code}），可能被限制访问"
        ) from e
    if not payload.get("success", True):
        raise NowcoderCrawlError(
            f"接口返回失败：{str(payload.get('msg'))[:120]}"
        )
    data = payload.get("data") or {}
    items = data.get("datas") or []
    return items, int(data.get("totalCount") or 0), int(data.get("totalPage") or 0)


def crawl_jobs(*, city: str = "", recruit_type: int = 1, page_size: int = 20,
               max_pages: int = 0, sleep_s: float = 1.0,
               session: requests.Session | None = None) -> dict:
    """全量抓取（默认翻完所有页），返回 {"jobs", "pages", "total"}。"""
    sess = session or requests.Session()
    jobs: list[dict] = []
    page = 1
    pages = 0
    total = 0
    while True:
        items, total, total_page = fetch_page(
            page, city=city, recruit_type=recruit_type,
            page_size=page_size, session=sess)
        jobs.extend(parse_jobs(items, recruit_type=recruit_type))
        pages += 1
        if max_pages and page >= max_pages:
            break
        if not items or not total_page or page >= total_page:
            break
        page += 1
        time.sleep(sleep_s)  # 礼貌间隔
    return {"jobs": jobs, "pages": pages, "total": total}
