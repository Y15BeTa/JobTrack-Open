"""企业类型 AI 兜底判断测试（offline）：提示词、白名单解析、分批与失败处理。"""
import json

import pytest

from src.ai import biz_classifier as bc

pytestmark = pytest.mark.offline


def test_build_prompt_contains_companies():
    prompt = bc.build_prompt([
        {"company": "上海华为技术有限公司", "industry": "通信", "scale": "10000人以上"},
        {"company": "某不知名小公司", "industry": "", "scale": ""},
    ])
    assert "上海华为技术有限公司" in prompt and "某不知名小公司" in prompt
    assert "宁可留空" in prompt
    assert "民企" in prompt and "外企" in prompt and "央国企" in prompt


def test_parse_response_whitelist_and_unknown():
    text = json.dumps({"results": [
        {"company": "A公司", "biz_type": "民企"},
        {"company": "B公司", "biz_type": "互联网大厂"},   # 非白名单 → 空
        {"company": "不存在公司", "biz_type": "外企"},     # 不在输入列表 → 忽略
    ]}, ensure_ascii=False)
    out = bc.parse_response(text, [{"company": "A公司"}, {"company": "B公司"}])
    assert out == {"A公司": "民企", "B公司": ""}


def test_classify_companies_batching_and_failure():
    calls = []

    def fake_call(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) == 2:
            return ""      # 第二批失败：该批留待下次
        return json.dumps({"results": [{"company": "C1", "biz_type": "外企"}]})

    items = [{"company": f"C{i}"} for i in range(1, 26)]   # 25 家 → 2 批
    out = bc.classify_companies(items, call_fn=fake_call)
    assert len(calls) == 2
    assert out["C1"] == "外企"
    assert out["C2"] == ""            # 同批未返回 → 空（已询问）
    assert "C21" not in out           # 第二批失败 → 未产生结论
