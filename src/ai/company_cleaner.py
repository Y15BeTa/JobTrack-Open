"""公司名 AI 清洗（书签导入的标题 → 规范公司名）。

背景：书签标题常是公众号文章式口号（如"西门子2027秋季校园招聘，正式上线！"）。
规则清洗在 src/store/bookmarks.py（_clean_company），能处理常见格式；剩余"怪名字"
（含口号/年份/栏目词、过短过长）由本模块兜底：批量交给 LLM 提取公司名。
拿不准时要求原样返回，严禁编造。

用法（在项目根目录下运行）：
    python -m src.ai.company_cleaner            # 预览（只打印将修改的条目）
    python -m src.ai.company_cleaner --apply    # 执行更新
    python -m src.ai.company_cleaner --no-ai    # 只用规则（不烧 token）

与小红书打标（labeler）、牛客企业类型判断（biz_classifier）用的是同一条
LLM 管道（config 的 ai 段 / DEEPSEEK_API_KEY），同样"宁缺勿错"。
"""
from __future__ import annotations

import argparse

from sqlalchemy import select

from src.ai.labeler import _call_llm, _extract_json
from src.config import get as cfg
from src.store.bookmarks import _clean_company, looks_like_raw_title
from src.store.db import create_tables, make_engine, make_session_factory
from src.store.models import Job

BATCH_SIZE = 20


def build_prompt(items: list[dict]) -> str:
    """items: [{id, name, link?}]；一次清洗一批。"""
    lines = []
    for it in items:
        src = (it.get("link") or "")[:160]
        lines.append(f'{it["id"]}. 标题式名称：{it["name"]}'
                     + (f'；来源链接：{src}' if src else ""))
    return f"""下面一组"公司名"是从浏览器书签标题抄来的，可能混入了口号/年份/届次/栏目词。
请逐条提取真正的公司（或机构）名称，只输出一个 JSON 对象：

{{"results": [{{"id": 1, "company": "提取出的公司名"}}]}}

规则：
- 只提取公司/机构名本身：如"西门子2027秋季校园招聘，正式上线！"→"西门子"；
  "集结技术青年！麦当劳中国 IT2027 届校园招聘高燃启动！"→"麦当劳中国"；
- 可参考来源链接里的可识别信息（域名/路径，如 /zte/ → 中兴）辅助判断；
- 判断不了、或原本就是正常公司名 → company 原样返回该条目；
- 严禁编造、猜测不存在的公司名。

条目：
{chr(10).join(lines)}"""


def parse_response(text: str, items: list[dict]) -> dict[int, str]:
    """解析清洗响应：{id: 公司名}（忽略不在输入中的 id / 空值）。"""
    data = _extract_json(text)
    wanted = {it["id"] for it in items}
    out: dict[int, str] = {}
    for r in data.get("results") or []:
        if not isinstance(r, dict):
            continue
        try:
            rid = int(r.get("id"))
        except (TypeError, ValueError):
            continue
        name = str(r.get("company") or "").strip()
        if rid in wanted and name:
            out[rid] = name[:60]
    return out


def clean_companies(items: list[dict], *, call_fn=None,
                    batch_size: int = BATCH_SIZE) -> dict[int, str]:
    """批量清洗（每批一次 LLM 调用；失败批次跳过，由调用方回退规则结果）。"""
    call_fn = call_fn or _call_llm
    out: dict[int, str] = {}
    for i in range(0, len(items), batch_size):
        batch = items[i:i + batch_size]
        text = call_fn(build_prompt(batch))
        if not text:
            continue
        try:
            out.update(parse_response(text, batch))
        except Exception as e:  # noqa: BLE001
            print(f"[company_cleaner] 第 {i // batch_size + 1} 批解析失败: {e}")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="公司名 AI 清洗（书签导入的行）")
    parser.add_argument("--apply", action="store_true", help="写库（默认只预览）")
    parser.add_argument("--no-ai", action="store_true", help="只用规则清洗")
    args = parser.parse_args()

    engine = make_engine(cfg("database", "url", default="sqlite:///./data/jobtrack.db"))
    create_tables(engine)
    session = make_session_factory(engine)()

    jobs = list(session.scalars(select(Job)))
    cands = [j for j in jobs
             if "书签" in (j.note or "") and looks_like_raw_title(j.company, j.link)]
    if not cands:
        print("[company_cleaner] 没有需要清洗的公司名")
        session.close()
        return

    items = [{"id": j.id, "name": j.company, "link": j.link} for j in cands]
    ai_map: dict[int, str] = {}
    if not args.no_ai:
        print(f"[company_cleaner] 待清洗 {len(items)} 条，交给 AI…")
        ai_map = clean_companies(items)

    changes = []
    for j in cands:
        new = (ai_map.get(j.id) or "").strip() or _clean_company(j.company, j.link)
        if new and new != j.company:
            changes.append((j, new))

    print(f"\n将修改 {len(changes)} 条：")
    for j, new in changes:
        print(f"  #{j.id} 「{j.company}」 → 「{new}」")

    if not args.apply:
        print("\n（预览模式，未写库；加 --apply 执行）")
        session.close()
        return

    for j, new in changes:
        j.company = new
    session.commit()
    print(f"\n已更新 {len(changes)} 条")
    session.close()


if __name__ == "__main__":
    main()
