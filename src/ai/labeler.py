"""AI 打标模块（FR-008）——用 DeepSeek 为小红书帖子与评论打标签 + 价值判定。

需求红线：只打原文（含评论）明确提到的标签，不确定的不打，宁可少打不错打。
价值判定规范见 docs/数据筛选规范.md（本文件中的提示词是其执行版，需同步更新）。
配置来自 config.local.yaml 的 ai 段；key 优先环境变量，其次私有 config。
"""
from __future__ import annotations

import json
import os
import time

import requests

from src.config import get as cfg

# 标签维度：存储 key -> 中文标签（展示用）
TAG_CATEGORIES = {
    "info_type": "类型",
    "audience": "人群",
    "industry": "行业",
    "role": "岗位",
    "company": "公司",
    "city": "城市",
    "salary": "薪资",
}

SYSTEM_PROMPT = "你是求职信息整理助手，负责为小红书帖子/评论打结构化标签并判断价值。"

# 价值判定规则（执行版，规范文档：docs/数据筛选规范.md）
VALUE_RULES = (
    "valuable 判定：默认 true（宁可保留，不可错删）。仅以下明确情形判为 false："
    "① 广告推广（卖课/卖资料/引流）；② 与求职无关的内容、乱码残句；③ 求搭子/扩列/找群；"
    "④ 无信息量的灌水与社交性回复：纯表情/单字/复读（如“dd”“蹲”）、纯感谢、纯夸赞、接好运、简短无实质的提问或回复。"
    "注意：内容缺失（如只有标题的图片帖）无法判断时保留（true）；帖子即使是情绪表达也保留。"
    "valuable=false 时 value_reason 必填一句话理由。"
)

# 评论批量打标：每批条数（控制成本）
COMMENTS_BATCH_SIZE = 8


# ---------- 通用 ----------


def _extract_json(text: str) -> dict:
    """从模型回复中提取 JSON 对象（容错 markdown 代码块包裹）。"""
    if not text or not text.strip():
        raise ValueError("空响应")
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`").strip()
        if t.startswith("json"):
            t = t[4:].strip()
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"响应中没有 JSON: {text[:120]}")
    return json.loads(t[start:end + 1])


def _to_bool(v, default: bool = True) -> bool:
    """宽松布尔解析：兼容 True/False、'true'/'false'、1/0 等（LLM 常回字符串）。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() not in ("", "false", "0", "no", "否")
    return default


def _normalize_label(data: dict) -> dict:
    """规范化单条打标结果：各维度补空、价值字段归一。"""
    result: dict = {}
    for key in TAG_CATEGORIES:
        vals = data.get(key) or []
        if isinstance(vals, str):
            vals = [vals] if vals.strip() else []
        result[key] = [str(v).strip() for v in vals if str(v).strip()]
    result["summary"] = str(data.get("summary") or "").strip()[:100]
    result["valuable"] = _to_bool(data.get("valuable", True))
    result["value_reason"] = str(data.get("value_reason") or "").strip()[:100]
    return result


# ---------- 帖子打标 ----------


def build_prompt(title: str, content: str, comments: list[str] | None = None) -> str:
    """构造帖子打标提示词（纯函数，可测试）。"""
    comments = comments or []
    comment_block = "\n".join(f"- {c}" for c in comments[:5]) or "（无）"
    return f"""请为下面这条小红书帖子打标签并判断价值，只输出一个 JSON 对象。

【帖子标题】{title or '（无）'}

【帖子正文】{content or '（无，可能是图片帖）'}

【热门评论（节选，可作为证据）】
{comment_block}

输出 JSON，字段与规则：
{{
  "info_type": [],    // 信息类型，可多选：公司评价 / 投递进度 / 学习经验 / 情绪发泄 / 岗位信息 / 薪资讨论 / 求职问答
  "audience": [],     // 人群属性，仅当原文明确自述时：如 985 / 211 / 双非 / 硕士 / 本科 / 留学生 / 文科转码
  "industry": [],     // 行业，如：互联网 / AI / 金融 / 快消 / 国企 / 外企 / 制造业
  "role": [],         // 岗位方向，如：算法 / 后端 / 前端 / 测试 / 数据 / 产品 / 运营
  "company": [],      // 原文提到的公司名（含评论里提到的）
  "city": [],         // 原文提到的城市/地区
  "salary": [],       // 原文明确提到的薪资（如 "30w" "25k"）
  "summary": "",      // 一句话摘要，客观概括内容，40字内
  "valuable": true,   // 是否有保留价值（见《数据筛选规范》）
  "value_reason": ""  // 判定理由；valuable=false 时必填一句话
}}

严格要求：
- 标签只填原文（含评论）明确出现的内容，没有证据就留空数组；严禁推测、脑补、编造。宁可少填，不可填错。
- {VALUE_RULES}"""


def parse_label_response(text: str) -> dict:
    """解析帖子打标响应。"""
    return _normalize_label(_extract_json(text))


# ---------- 评论批量打标 ----------


def build_comments_prompt(comments: list[dict]) -> str:
    """构造评论批量打标提示词（comments: [{author, content}, ...] 按序编号）。"""
    lines = "\n".join(
        f"{i}. [{c.get('author') or '匿名'}] {c.get('content') or ''}"
        for i, c in enumerate(comments, 1)
    )
    item = ('{"index": 1, "info_type": [], "audience": [], "industry": [], "role": [], '
            '"company": [], "city": [], "salary": [], "valuable": true, "value_reason": ""}')
    return f"""请为下面 {len(comments)} 条小红书评论分别打标签并判断价值，只输出一个 JSON 对象。

【评论列表】
{lines}

输出格式：
{{"results": [{item}, ...]}}

要求：
- 每条评论输出一个对象，index 与输入编号一致，共 {len(comments)} 个；
- 评论区通常很短，标签只填明确出现的，没有就留空数组；全空是正常的。宁可少填，不可填错；
- {VALUE_RULES}"""


def parse_comments_response(text: str, count: int) -> dict[int, dict]:
    """解析评论批量响应，返回 {index: 打标结果}。"""
    data = _extract_json(text)
    results = data.get("results") or []
    out: dict[int, dict] = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if 1 <= idx <= count:
            out[idx] = _normalize_label(item)
    if not out:
        raise ValueError(f"评论批量响应中没有有效 results（共 {count} 条）")
    return out


# ---------- API 调用 ----------


def resolve_api_key() -> str:
    """key 优先读环境变量，其次读私有 config（NFR-003）。"""
    env_name = cfg("ai", "api_key_env", default="DEEPSEEK_API_KEY") or "DEEPSEEK_API_KEY"
    key = os.environ.get(env_name, "").strip()
    if not key:
        key = (cfg("ai", "api_key", default="") or "").strip()
    return key


def _call_llm(user_prompt: str, *, api_key: str | None = None) -> str | None:
    """调用 LLM（带重试）；重试耗尽返回 None。"""
    key = (api_key or resolve_api_key()).strip()
    if not key:
        raise RuntimeError(
            "未配置 DeepSeek API key：请设置环境变量 DEEPSEEK_API_KEY，"
            "或在 config.local.yaml 的 ai.api_key 填入。"
        )

    base_url = cfg("ai", "base_url", default="https://api.deepseek.com/v1")
    model = cfg("ai", "model", default="deepseek-chat")
    temperature = cfg("ai", "temperature", default=0.3)
    max_tokens = cfg("ai", "max_tokens", default=1024)
    timeout = cfg("ai", "timeout_seconds", default=60)
    retries = int(cfg("ai", "retries", default=3) or 3)

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    url = base_url.rstrip("/") + "/chat/completions"

    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]
        except Exception as e:  # noqa: BLE001 —— 网络/解析错误统一重试
            last_err = e
            time.sleep(min(2 ** attempt, 8) * 0.5)
    print(f"[labeler] LLM 调用失败（{retries} 次重试后放弃）: {type(last_err).__name__} {last_err}")
    return None


def label_post(title: str, content: str, comments: list[str] | None = None,
               *, api_key: str | None = None) -> dict | None:
    """为一条帖子打标；失败返回 None（带重试与日志）。"""
    text = _call_llm(build_prompt(title, content, comments), api_key=api_key)
    if text is None:
        return None
    try:
        return parse_label_response(text)
    except Exception as e:  # noqa: BLE001
        print(f"[labeler] 帖子打标解析失败: {e}")
        return None


def label_comments_batch(comments: list[dict], *, api_key: str | None = None) -> dict[int, dict] | None:
    """为一批评论打标（一次调用）；失败返回 None。"""
    if not comments:
        return {}
    text = _call_llm(build_comments_prompt(comments), api_key=api_key)
    if text is None:
        return None
    try:
        return parse_comments_response(text, len(comments))
    except Exception as e:  # noqa: BLE001
        print(f"[labeler] 评论批量解析失败: {e}")
        return None
