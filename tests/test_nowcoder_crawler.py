"""牛客爬虫解析测试（offline）：字段归一、类型过滤、日期转换。"""
import pytest

from src.crawler import nowcoder_crawler as nc

pytestmark = pytest.mark.offline


def _item(job_id="1", recruit_type=1, **over):
    data = {
        "id": job_id, "recruitType": recruit_type,
        "jobName": "测试岗位", "jobCity": "上海", "jobCityList": ["上海"],
        "graduationYear": "2027届", "deliverEnd": 1798732799000,
        "jobKeys": "算法,Python",
        "recommendInternCompany": {
            "companyName": "测试公司", "industryTagNameList": ["互联网综合"],
            "personScales": "1000-9999人",
        },
    }
    data.update(over)
    return {"data": data, "rc_type": recruit_type}


def test_parse_jobs_and_filter():
    items = [
        _item("1"),
        _item("2", recruit_type=2),          # 实习 → 过滤掉
        {"data": None},
        _item("3", jobName=""),              # 标题为空：解析保留，导入层跳过
    ]
    jobs = nc.parse_jobs(items, recruit_type=1)
    assert [j["job_id"] for j in jobs] == ["1", "3"]
    job = jobs[0]
    assert job["company"] == "测试公司"
    assert job["city"] == "上海"
    assert job["graduation"] == "2027届"
    assert job["link"] == "https://www.nowcoder.com/jobs/detail/1"
    assert job["industry"] == "互联网综合"
    assert job["skills"] == ["算法", "Python"]
    assert job["deliver_end"].startswith("20")     # 日期格式


def test_ms_to_date():
    assert nc._ms_to_date(0) == ""
    assert nc._ms_to_date(None) == ""
    assert nc._ms_to_date(1798732799000).startswith("20")


def test_parse_jobs_missing_company():
    job = nc.parse_jobs([_item("9", recommendInternCompany=None)], recruit_type=1)[0]
    assert job["company"] == ""
