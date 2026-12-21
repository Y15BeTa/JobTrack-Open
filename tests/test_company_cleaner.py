"""公司名 AI 清洗测试（offline）：提示词、解析、分批、规则兜底。"""
import json

import pytest

from src.ai import company_cleaner as cc
from src.store.bookmarks import _clean_company, looks_like_raw_title

pytestmark = pytest.mark.offline


def test_build_prompt_contains_items_and_rules():
    prompt = cc.build_prompt([
        {"id": 1, "name": "西门子2027秋季校园招聘，正式上线！",
         "link": "https://mp.weixin.qq.com/s/x"},
        {"id": 2, "name": "内部推荐",
         "link": "https://app.mokahr.com/recommendation-apply/zte/73988"},
    ])
    assert "西门子2027秋季校园招聘" in prompt
    assert "zte" in prompt
    assert "严禁编造" in prompt


def test_parse_response_filters_unknown_ids():
    text = json.dumps({"results": [
        {"id": 1, "company": "西门子"},
        {"id": 99, "company": "不存在"},   # 不在输入 → 忽略
        {"id": 2, "company": "   "},      # 空 → 忽略
    ]}, ensure_ascii=False)
    out = cc.parse_response(text, [{"id": 1}, {"id": 2}])
    assert out == {1: "西门子"}


def test_clean_companies_batching_and_failure():
    calls = []

    def fake_call(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) == 2:
            return ""      # 第二批失败：跳过（由调用方回退规则）
        return json.dumps({"results": [{"id": 1, "company": "甲公司"}]})

    items = [{"id": i, "name": f"公司{i}"} for i in range(1, 26)]   # 25 家 → 2 批
    out = cc.clean_companies(items, call_fn=fake_call)
    assert len(calls) == 2
    assert out == {1: "甲公司"}


def test_rules_clean_common_titles():
    """规则层：口号/年份/前缀都能去掉。"""
    assert _clean_company("西门子2027秋季校园招聘，正式上线！", "") == "西门子"
    assert _clean_company("欢迎加入拓竹科技", "") == "拓竹科技"
    assert _clean_company("中科闻歌2027届校园招聘正式启动", "") == "中科闻歌"
    assert _clean_company("2027欧莱雅中国管理培训生项目", "") == "欧莱雅中国"


def test_looks_like_raw_title():
    """可疑判定：太短/像标题/含栏目词的会被送进 AI，干净名字不打扰。"""
    assert looks_like_raw_title("校园") is True
    assert looks_like_raw_title("招聘岗位") is True
    assert looks_like_raw_title("内部推荐") is True
    assert looks_like_raw_title("上海电气集团") is False
    assert looks_like_raw_title("中国航空发动机集团") is False
