"""企业类型 AI 兜底判断（给没有企业类型字段的来源用，如牛客）。

原则（对应数据真实性红线）：只判断**有把握**的知名公司；拿不准一律留空（宁缺勿错）。
批量调用：每批最多 BATCH_SIZE 家；结果由调用方缓存到 company_biz_types 表，
避免重复烧 token。

职责边界：纯「构造提示词 + 解析结果 + 调用 LLM」，不碰数据库。
"""
from __future__ import annotations

from src.ai.labeler import _call_llm, _extract_json

BATCH_SIZE = 20
ALLOWED = ("民企", "外企", "央国企", "合资")


def build_prompt(items: list[dict]) -> str:
    """items: [{"company": 名称, "industry": 行业, "scale": 规模}]。"""
    lines = []
    for i, item in enumerate(items, 1):
        extra = "；".join(x for x in [
            f"行业：{item.get('industry')}" if item.get("industry") else "",
            f"规模：{item.get('scale')}" if item.get("scale") else "",
        ] if x)
        lines.append(f"{i}. {item['company']}" + (f"（{extra}）" if extra else ""))
    return f"""请判断下面 {len(items)} 家中国招聘公司的「企业类型」，只输出一个 JSON 对象。

可选类型（必须从中选一个，或留空）：
- 民企：民营企业（如华为、字节跳动、宁德时代）
- 外企：外商独资 / 外资控股（如特斯拉上海、宝洁、西门子）
- 央国企：中央企业或国有企业（如国家电网、中国移动、上汽集团）
- 合资：中外合资（如上海大众、广汽丰田）
- ""：不认识 / 名称无法判断 / 信息不足 —— **宁可留空，不要猜**

公司列表：
{chr(10).join(lines)}

输出格式（只输出 JSON，不要其他内容）：
{{"results": [{{"company": "公司名", "biz_type": ""}}, ...]}}

注意：只有你**确知**该公司性质时才填；不确定一律填空字符串。"""


def parse_response(text: str, items: list[dict]) -> dict[str, str]:
    """解析 LLM 输出 → {company: biz_type}；仅保留白名单值，其余一律空串。"""
    data = _extract_json(text)
    results = data.get("results") or []
    valid_names = {item["company"] for item in items}
    out = {item["company"]: "" for item in items}
    for entry in results:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("company") or "").strip()
        if name not in valid_names:
            continue
        value = str(entry.get("biz_type") or "").strip()
        out[name] = value if value in ALLOWED else ""
    return out


def classify_companies(items: list[dict], *, call_fn=None) -> dict[str, str]:
    """批量判断（按 BATCH_SIZE 分批）；call_fn 可注入（离线测试用）。

    某一批调用失败时该批整体留待下次（不写入错误结论）。
    """
    call_fn = call_fn or _call_llm
    out: dict[str, str] = {}
    for i in range(0, len(items), BATCH_SIZE):
        batch = items[i:i + BATCH_SIZE]
        text = call_fn(build_prompt(batch))
        if not text:
            continue
        out.update(parse_response(text, batch))
    return out
