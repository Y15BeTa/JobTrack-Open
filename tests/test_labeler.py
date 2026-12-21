"""AI 打标模块测试（offline：不联网，只测纯函数）。

覆盖 FR-008：帖子/评论打标、价值判定、提示词防脑补、响应解析容错。
"""
import pytest

from src.ai.labeler import (
    TAG_CATEGORIES,
    build_comments_prompt,
    build_prompt,
    parse_comments_response,
    parse_label_response,
)

pytestmark = pytest.mark.offline


def test_build_prompt_includes_all_inputs():
    """提示词包含标题、正文、评论与"不猜测"红线。"""
    p = build_prompt("标题X", "正文Y", ["评论Z"])
    assert "标题X" in p
    assert "正文Y" in p
    assert "评论Z" in p
    assert "宁可少填，不可填错" in p
    assert "valuable" in p  # 价值判定字段在提示词里


def test_build_prompt_handles_empty_content():
    """图片帖没有正文时给明确占位。"""
    p = build_prompt("标题", "", [])
    assert "（无，可能是图片帖）" in p


def test_parse_plain_json():
    out = parse_label_response(
        '{"info_type": ["公司评价"], "audience": [], "industry": ["AI"], '
        '"role": [], "company": ["字节"], "city": ["上海"], "salary": [], '
        '"summary": "一篇面经"}'
    )
    assert out["info_type"] == ["公司评价"]
    assert out["industry"] == ["AI"]
    assert out["company"] == ["字节"]
    assert out["summary"] == "一篇面经"
    assert out["valuable"] is True      # 缺省视为有价值
    assert out["value_reason"] == ""


def test_parse_value_judgment():
    """valuable=false 时带理由。"""
    out = parse_label_response(
        '{"info_type": [], "valuable": false, "value_reason": "广告引流帖子"}'
    )
    assert out["valuable"] is False
    assert out["value_reason"] == "广告引流帖子"


def test_parse_fenced_json_and_fill_missing_dims():
    """markdown 代码块包裹也能解析；缺失维度补空。"""
    text = '```json\n{"info_type": ["投递进度"], "summary": "x"}\n```'
    out = parse_label_response(text)
    assert out["info_type"] == ["投递进度"]
    assert out["audience"] == []


def test_parse_normalizes_string_and_number():
    """字符串/数字等非列表值做规范化。"""
    out = parse_label_response('{"info_type": "学习经验", "summary": 42}')
    assert out["info_type"] == ["学习经验"]
    assert out["summary"] == "42"


def test_parse_invalid_raises():
    with pytest.raises(ValueError):
        parse_label_response("没有 JSON 的回复")
    with pytest.raises(ValueError):
        parse_label_response("")


def test_parse_ignores_unknown_keys():
    out = parse_label_response('{"info_type": [], "unknown_thing": ["x"], "summary": ""}')
    assert "unknown_thing" not in out
    assert set(out.keys()) == set(TAG_CATEGORIES.keys()) | {"summary", "valuable", "value_reason"}


# ---------- 评论批量打标 ----------


def test_build_comments_prompt_lists_all_comments():
    p = build_comments_prompt([
        {"author": "甲", "content": "byd 挂了"},
        {"author": "乙", "content": "dd"},
    ])
    assert "1. [甲] byd 挂了" in p
    assert "2. [乙] dd" in p
    assert "共 2 个" in p
    assert "valuable" in p


def test_parse_comments_response_mapping():
    text = ('{"results": ['
            '{"index": 1, "company": ["byd"], "valuable": true},'
            '{"index": 2, "valuable": false, "value_reason": "纯灌水"}'
            ']}')
    out = parse_comments_response(text, 2)
    assert out[1]["company"] == ["byd"]
    assert out[1]["valuable"] is True
    assert out[2]["valuable"] is False
    assert out[2]["value_reason"] == "纯灌水"


def test_parse_comments_response_invalid():
    with pytest.raises(ValueError):
        parse_comments_response('{"results": []}', 2)
    with pytest.raises(ValueError):
        parse_comments_response("不是 JSON", 2)
