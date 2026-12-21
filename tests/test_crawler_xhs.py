"""小红书爬虫模块测试（offline）——只测解析与命令封装，不联网。

覆盖 FR-007 / FR-012 的解析环节：搜索条目提取、正文提取、评论展平、
计数解析、命令失败的错误处理。
"""
import json

import pytest

from src.crawler import xhs_crawler

pytestmark = pytest.mark.offline


SEARCH_PAYLOAD = {
    "ok": True,
    "data": {"items": [
        {"id": "n1", "xsec_token": "tok1",
         "note_card": {"display_title": "帖子一", "user": {"nickname": "甲"},
                       "interact_info": {"liked_count": "1.2万", "comment_count": "34"}}},
        {"id": "n1", "xsec_token": "tok1-dup",          # 重复 id → 去重
         "note_card": {"display_title": "帖子一（重复）"}},
        {"id": "n2", "xsec_token": "tok2",
         "note_card": {"display_title": "帖子二", "user": {"nickname": "乙"},
                       "interact_info": {"liked_count": "30", "comment_count": ""}}},
        {"id": "n3"},                                    # 无 note_card → 跳过
    ]},
}


def test_parse_count():
    assert xhs_crawler.parse_count("") == 0
    assert xhs_crawler.parse_count("3456") == 3456
    assert xhs_crawler.parse_count("1.2万") == 12000
    assert xhs_crawler.parse_count("abc") == 0


def test_extract_search_items():
    notes = xhs_crawler.extract_search_items(SEARCH_PAYLOAD)
    assert [n["id"] for n in notes] == ["n1", "n2"]
    assert notes[0]["likes"] == 12000 and notes[0]["token"] == "tok1"
    assert notes[0]["author"] == "甲"
    assert notes[1]["likes"] == 30 and notes[1]["comments"] == 0


def test_extract_search_items_failure():
    with pytest.raises(xhs_crawler.XhsCrawlError):
        xhs_crawler.extract_search_items({"ok": False, "error": "boom"})


def test_search_notes_sorts_and_limits(monkeypatch):
    payload = {"ok": True, "data": {"items": [
        {"id": "a", "note_card": {"display_title": "A", "interact_info": {"liked_count": "10"}}},
        {"id": "b", "note_card": {"display_title": "B", "interact_info": {"liked_count": "99"}}},
    ]}}
    calls = {}

    def fake_run(args, **kw):
        calls["args"] = args
        return json.dumps(payload), ""

    monkeypatch.setattr(xhs_crawler, "run_cli", fake_run)
    notes = xhs_crawler.search_notes("秋招", limit=1)
    assert calls["args"][0] == "search" and "--json" in calls["args"]
    assert [n["id"] for n in notes] == ["b"]        # popular：按点赞降序取 Top1


def test_note_url_and_detail():
    note = {"id": "n9", "token": "t9"}
    assert xhs_crawler.note_url(note) == "https://www.xiaohongshu.com/explore/n9?xsec_token=t9"

    detail = xhs_crawler.extract_note_detail({"data": {"items": [{"note_card": {
        "note_id": "n9", "title": "标题", "desc": "正文",
        "user": {"nickname": "作者"}, "interact_info": {"liked_count": "88"},
    }}]}})
    assert detail["note_id"] == "n9" and detail["content"] == "正文"
    assert detail["like_count"] == 88

    assert xhs_crawler.extract_note_detail({"data": {"items": []}}) is None


def test_flatten_comments():
    payload = {"data": {"comments": [
        {"id": "c1", "content": "一级评论", "like_count": "5",
         "user_info": {"nickname": "甲"},
         "sub_comments": [
             {"id": "c2", "content": "二级回复", "like_count": 1, "user_info": {"nickname": "乙"}},
         ]},
    ]}}
    flat = xhs_crawler.flatten_comments(payload)
    assert len(flat) == 2
    assert flat[0]["comment_id"] == "c1" and flat[0]["is_sub"] is False
    assert flat[1]["comment_id"] == "c2" and flat[1]["is_sub"] is True
    assert flat[1]["author"] == "乙"


def test_run_cli_missing_exe():
    with pytest.raises(xhs_crawler.XhsCrawlError):
        xhs_crawler.run_cli(["status", "--json"], exe="Z:/不存在的/xhs.exe")


def test_check_login_returns_error_when_failed(monkeypatch):
    def fake_run(args, **kw):
        raise xhs_crawler.XhsCrawlError("工具未配置")

    monkeypatch.setattr(xhs_crawler, "run_cli", fake_run)
    info = xhs_crawler.check_login()
    assert info["authenticated"] is False and "工具未配置" in info["error"]


# ---------- 风控/验证码熔断 ----------


def test_risk_control_detection():
    xhs_crawler._raise_if_risk("正常输出")                       # 不抛
    with pytest.raises(xhs_crawler.XhsRiskControlError):
        xhs_crawler._raise_if_risk("", "NeedVerifyError: verify_type=124")
    with pytest.raises(xhs_crawler.XhsRiskControlError):
        xhs_crawler._raise_if_risk("请完成验证码后重试")


def test_search_notes_raises_on_risk(monkeypatch):
    def fake_run(args, **kw):
        return "", "风控提示：请完成验证码"

    monkeypatch.setattr(xhs_crawler, "run_cli", fake_run)
    with pytest.raises(xhs_crawler.XhsRiskControlError):
        xhs_crawler.search_notes("秋招")


# ---------- 博主监控（FR-015）：用户解析 + 博主帖子 ----------


SEARCH_USER_PAYLOAD = {"ok": True, "data": {"user_info_dtos": [
    {"user_base_dto": {"user_id": "6417d1dd0000000011020325", "user_nickname": "Xx",
                       "red_id": "5521075000", "desc": "简介"}},
    {"user_base_dto": {}},
]}}


def test_extract_users():
    users = xhs_crawler.extract_users(SEARCH_USER_PAYLOAD)
    assert len(users) == 1
    assert users[0]["user_id"] == "6417d1dd0000000011020325"
    assert users[0]["nickname"] == "Xx" and users[0]["red_id"] == "5521075000"


def test_resolve_user_direct_ids():
    info = xhs_crawler.resolve_user("6417d1dd0000000011020325")
    assert info == {"user_id": "6417d1dd0000000011020325", "nickname": "", "red_id": ""}
    info = xhs_crawler.resolve_user(
        "https://www.xiaohongshu.com/user/profile/6417d1dd0000000011020325?xsec_token=abc")
    assert info["user_id"] == "6417d1dd0000000011020325"


def test_resolve_user_by_red_id_and_nickname(monkeypatch):
    monkeypatch.setattr(
        xhs_crawler, "search_users",
        lambda kw, **kw2: [{"user_id": "u1", "nickname": "别人", "red_id": "111"},
                           {"user_id": "u2", "nickname": "Xx", "red_id": "5521075000"}])
    assert xhs_crawler.resolve_user("5521075000")["user_id"] == "u2"   # 红书号精确优先
    assert xhs_crawler.resolve_user("Xx")["user_id"] == "u2"           # 昵称精确


def test_resolve_user_not_found_and_ambiguous(monkeypatch):
    monkeypatch.setattr(xhs_crawler, "search_users", lambda kw, **kw2: [])
    with pytest.raises(xhs_crawler.XhsCrawlError):
        xhs_crawler.resolve_user("不存在的人")
    monkeypatch.setattr(
        xhs_crawler, "search_users",
        lambda kw, **kw2: [{"user_id": "a", "nickname": "甲", "red_id": "1"},
                           {"user_id": "b", "nickname": "乙", "red_id": "2"}])
    with pytest.raises(xhs_crawler.XhsCrawlError):
        xhs_crawler.resolve_user("模糊词")


USER_POSTS_PAYLOAD = {"ok": True, "data": {
    "has_more": True, "cursor": "c2",
    "notes": [
        {"note_id": "n1", "xsec_token": "t1", "display_title": "第一天",
         "user": {"nickname": "Xx"}, "interact_info": {"liked_count": "24"}},
        {"note_id": "n1", "xsec_token": "t1-dup", "display_title": "重复"},   # 去重
        {"note_id": "n2", "xsec_token": "t2", "display_title": "第二天",
         "user": {"nickname": "Xx"}, "interact_info": {"liked_count": "1.2万"}},
    ],
}}


def test_extract_user_posts():
    notes, cursor = xhs_crawler.extract_user_posts(USER_POSTS_PAYLOAD)
    assert [n["id"] for n in notes] == ["n1", "n2"]
    assert notes[0]["likes"] == 24 and notes[1]["likes"] == 12000
    assert notes[0]["author"] == "Xx"
    assert cursor == "c2"


def test_extract_user_posts_last_page():
    payload = {"ok": True, "data": {"has_more": False, "cursor": "c9", "notes": []}}
    notes, cursor = xhs_crawler.extract_user_posts(payload)
    assert notes == [] and cursor == ""      # 最后一页：cursor 清空


def test_user_posts_passes_cursor(monkeypatch):
    calls = {}

    def fake_run(args, **kw):
        calls["args"] = args
        return json.dumps(USER_POSTS_PAYLOAD), ""

    monkeypatch.setattr(xhs_crawler, "run_cli", fake_run)
    xhs_crawler.user_posts("u1", cursor="c1")
    assert calls["args"][:3] == ["user-posts", "u1", "--json"]
    assert "--cursor" in calls["args"] and "c1" in calls["args"]
