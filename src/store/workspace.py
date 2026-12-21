"""FR-016/017: shared JobTrack records, taxonomy, provenance and edit history.

No network calls. Personal initialization belongs in ignored data/, never here.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from datetime import date, datetime, timezone

from sqlalchemy import select

from src.store.models import AggregatedJob, Job, JobRound, JobStatus, MonitoredCompany, WorkspaceEvent, WorkspaceSetting, WorkspaceSource

MODELS = {"jobs": Job, "companies": MonitoredCompany, "sources": WorkspaceSource}
DEFAULTS = {
    "ownership": ["央企", "地方国企", "民企", "外企 / 合资", "科研机构", "高校", "待核实"],
    "scale": ["大厂", "中小厂", "待核实", "不适用"],
    "industry_group": ["互联网与软件", "非互联网行业", "科研教育", "待核实"],
    "industry": ["AI", "通信", "金融 / 银行", "母婴 / 消费品", "医疗健康", "工业制造", "汽车", "交通物流", "游戏", "其他"],
    "batch": ["春招", "秋招", "秋招提前批", "滚动招聘", "专项申请", "待核实"],
    "opportunity_type": ["校招正式岗", "日常实习", "暑期实习", "转正实习", "科研助理 / RA", "博士项目", "待核实"],
    "tags": ["央国企", "大厂", "中小厂", "实验室实习", "申博士项目", "传统行业", "春招", "秋招", "日常实习", "转正实习", "行业头部", "行业头部候选", "重要"],
    "validity": ["待核实", "已确认在招", "历史待复核", "已截止", "仅机构观察"],
    "pay": ["待核实", "有薪", "无薪", "奖助学金 / 津贴"],
    "eligibility_result": ["待核实", "符合资格", "不符合"],
    "priority": ["先了解", "优先核实", "准备投递", "跟进中", "暂缓"],
    "source_type": ["企业官网", "官方汇总", "学校就业", "经验社区", "熟人线索", "本地档案"],
    "source_status": ["已核验入口", "历史入口待复核", "用户线索", "暂不可访问"],
    "passport": ["待核实", "无需统一保管", "需保管可报备", "其他安排"],
}
LABELS = {"ownership": "机构性质", "scale": "规模", "industry_group": "行业大类", "industry": "细分行业", "batch": "招聘批次", "opportunity_type": "机会类型", "tags": "自由标签", "validity": "招聘有效性", "pay": "收入性质", "eligibility_result": "资格核验", "priority": "跟进优先级", "source_type": "信息源类型", "source_status": "入口核验", "passport": "护照政策"}
ROUND_STAGES = ["投递", "测评", "笔试", "面试", "AI面试", "结果", "其他"]
ROUND_RESULTS = ["邀约", "待参加", "已参加", "未参加（仅本次）", "已通过", "未通过", "待结果", "其他"]


def field(key, label, kind="text", group="基本信息", **extra):
    return {"key": key, "label": label, "type": kind, "group": group, **extra}


CLASS_FIELDS = [field("ownership", "机构性质", "choice"), field("scale", "规模", "choice"), field("industry_group", "行业大类", "choice"), field("industry", "细分行业", "choice"), field("tags", "自由标签", "tags")]
SOURCE_FIELDS = [field("source_ids", "关联公共渠道（选填）", "sources", "来源与材料"), field("source_url", "具体公告 / 原帖链接", "url", "来源与材料"), field("source_note", "来源原文与核验说明", "textarea", "来源与材料"), field("checked_on", "内容核验日期", "date", "来源与材料"), field("material_path", "材料位置（相对求职目录）", "text", "来源与材料")]
SCHEMAS = {
    "jobs": [
        field("company", "公司 / 学校 / 机构", required=True), field("company_id", "关联公司资料（选填）", "companies"), field("position", "岗位 / 项目名称", required=True),
        field("city", "实际工作地点", placeholder="填写城市或远程"), field("opportunity_type", "机会类型", "choice"), field("batch", "招聘批次", "choice"), field("cohort", "招聘届次"), field("tags", "自由标签", "tags"),
        field("status", "投递状态", "status", "投递与下一步"), field("progress", "阶段说明（可自定义）", "text", "投递与下一步", placeholder="例如：二面待约 / 联系带教确认到岗"), field("application_date", "真实投递日期（未投留空）", "date", "投递与下一步"), field("priority", "跟进优先级", "choice", "投递与下一步"), field("next_action", "下一步小动作", "text", "投递与下一步"), field("next_on", "下次跟进日期", "date", "投递与下一步"), field("deadline", "官方申请截止日期", "date", "投递与下一步"),
        field("validity", "招聘有效性", "choice", "资格与到岗"), field("eligibility_result", "资格核验结果", "choice", "资格与到岗"), field("eligibility", "毕业时间 / 学籍 / 专业资格", "textarea", "资格与到岗"), field("pay", "收入性质", "choice", "资格与到岗"), field("salary", "薪酬或津贴原文", "text", "资格与到岗"), field("start_on", "可接受到岗日期", "date", "资格与到岗"), field("attendance", "每周天数 / 持续月数", "text", "资格与到岗"), field("passport", "护照政策", "choice", "资格与到岗"), field("skill_gap", "要求、已有证据与待补缺口", "textarea", "资格与到岗"),
        field("resume", "投递简历版本 / 文件名", "text", "投递与下一步"), field("link", "申请入口（区别于公告链接）", "url", "来源与材料"), field("platform", "投递平台 / 方式", "text", "来源与材料"), *SOURCE_FIELDS, field("note", "备注", "textarea", "来源与材料"), field("archived", "归档（保留记录）", "checkbox", "来源与材料"),
    ],
    "companies": [field("name", "机构名称", required=True), field("url", "官方招聘入口", "url"), *CLASS_FIELDS, field("city", "地点线索", placeholder="机构所在地不等于岗位所在地"), field("directions", "想找的岗位方向"), field("head_evidence", "行业头部认定依据", "textarea"), field("next_action", "下一步"), *SOURCE_FIELDS, field("note", "备注", "textarea", "来源与材料"), field("archived", "归档", "checkbox", "来源与材料")],
    "sources": [field("name", "信息库名称", required=True), field("url", "常用入口", "url"), field("source_type", "信息源类型", "choice"), field("tags", "覆盖标签", "tags"), field("source_status", "入口核验", "choice"), field("checked_on", "核验日期", "date"), field("usage", "怎么找 / 筛选关键词", "textarea"), field("cadence", "建议查看频率（仅便笺）"), field("note", "备注", "textarea"), field("archived", "归档", "checkbox")],
}


def loads(raw):
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def taxonomy(session):
    setting = session.scalar(select(WorkspaceSetting).where(WorkspaceSetting.key == "taxonomy"))
    result = {key: list(values) for key, values in DEFAULTS.items()}
    if setting:
        result.update(loads(setting.value))
    return result


SUBMITTED = {"已投", "笔试", "面试", "offer", "拒", "默拒", "已撤回"}


def pack(entity, row):
    data = loads(row.details)
    if entity == "jobs":
        data.update(company=row.company, position=row.position, platform=row.platform, status=row.status.value, link=row.link, note=row.note)
        if not data.get("workspace_managed"):
            # Historical TODO dates were automatically filled by the old form.
            data.setdefault("application_date", row.date.isoformat() if row.status.value in SUBMITTED else "")
            data.setdefault("validity", "历史待复核")
        data["recorded_date"] = row.date.isoformat()
        data["parent_id"] = row.parent_id
    elif entity == "companies":
        data.update(name=row.name, url=row.url, monitor_enabled=bool(row.enabled))
    else:
        data.update(name=row.name, url=row.url)
    result = {"id": row.id, "created_at": row.created_at.isoformat(), "data": data}
    result["revision"] = hashlib.sha256(dump(result).encode()).hexdigest()[:24]
    return result


def state(session):
    result = {"schema_version": 1, "schemas": SCHEMAS, "labels": LABELS, "taxonomy": taxonomy(session), "statuses": [s.value for s in JobStatus], "round_options": {"stages": ROUND_STAGES, "results": ROUND_RESULTS}, **{entity: [pack(entity, row) for row in session.scalars(select(model).order_by(model.id.desc()))] for entity, model in MODELS.items()}}
    result["rounds"] = list_job_rounds(session)
    linked = [r for r in result['jobs'] if r['data'].get('aggregate_id')]
    if linked:
        ids = {r['data']['aggregate_id'] for r in linked}
        rows = {a.id: a for a in session.scalars(select(AggregatedJob).where(AggregatedJob.id.in_(ids)))}
        for record in linked:
            data = record['data']
            source = rows.get(data['aggregate_id'])
            if source and collection_key(source) == data['collection_key']:
                fields = discovery(source)
                if fields != data.get('reviewed_source', data['source_snapshot']):
                    record['source_change'] = fields
    return result


class ConflictError(ValueError):
    pass


def validate(session, entity, data):
    if not isinstance(data, dict) or len(dump(data)) > 80000:
        raise ValueError("记录格式错误或内容过长")
    fields = {f["key"]: f for f in SCHEMAS[entity]}
    extra = set(data) - set(fields)
    if extra:
        raise ValueError("未知字段：" + ", ".join(sorted(extra)))
    for key, value in data.items():
        kind = fields[key]["type"]
        if kind in ("tags", "sources"):
            if not isinstance(value, list) or len(value) > 100:
                raise ValueError(f"{fields[key]['label']}应为列表")
            if kind == "tags" and any(not isinstance(x, str) or len(x) > 100 for x in value):
                raise ValueError("标签应为短文本")
            if kind == "sources" and any(type(x) is not int or session.get(WorkspaceSource, x) is None for x in value):
                raise ValueError("关联信息源不存在")
        elif kind == "checkbox":
            if type(value) is not bool:
                raise ValueError("归档字段应为布尔值")
        elif key == "company_id":
            if value not in ("", None) and (type(value) is not int or session.get(MonitoredCompany, value) is None):
                raise ValueError("关联机构不存在")
        elif not isinstance(value, str) or len(value) > 20000:
            raise ValueError(f"{fields[key]['label']}应为文本")
        if kind == "date" and value:
            date.fromisoformat(value)
        if kind == "url" and value:
            from urllib.parse import urlparse
            parsed = urlparse(value)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("链接请填写完整的 http 或 https 地址")
    for key, f in fields.items():
        if f.get("required") and not str(data.get(key, "")).strip():
            raise ValueError(f"请填写{f['label']}")
    if entity == "jobs" and data.get("status", JobStatus.DISCOVERED.value) not in [s.value for s in JobStatus]:
        raise ValueError("请选择有效的投递状态；轮次可自由填写在阶段说明中")


def save_record(session, entity, data, record_id=None, revision=None, *, provenance=None, reviewed=None):
    if entity not in MODELS:
        raise ValueError("未知的记录类别")
    validate(session, entity, data)
    model = MODELS[entity]
    row = session.get(model, record_id) if record_id else None
    if record_id and row is None:
        raise ValueError("记录不存在")
    before = pack(entity, row) if row else {}
    if row and revision != before["revision"]:
        raise ConflictError("记录已在其他页面更新，请关闭编辑框并刷新后再改。你的输入仍保留在编辑框中。")
    existing = loads(row.details) if row else {}
    data = {**existing, **data, **(provenance or {})}
    if entity == "jobs":
        if reviewed is not None:
            source = session.get(AggregatedJob, data['aggregate_id']) if data.get('aggregate_id') else None
            if not source or collection_key(source) != data['collection_key'] or discovery(source) != reviewed:
                raise ConflictError('来源再次变化，请重新核对')
            data['reviewed_source'] = reviewed
        if not row:
            row = Job(company="", position="", date=date.today())
        for key in ("company", "position", "platform", "link", "note"):
            if key in data:
                setattr(row, key, data[key])
        row.status = JobStatus(data.get("status", row.status.value if row.status else JobStatus.DISCOVERED.value))
        if before and not existing.get('workspace_managed'):
            data.setdefault('validity', before['data'].get('validity','历史待复核'))
        data["workspace_managed"] = True
        data.setdefault("application_date", before.get("data", {}).get("application_date", ""))
        if data.get('application_date') and row.status.value in {'线索','待核实','准备中','待投'} and (
                data['application_date'] != before.get('data', {}).get('application_date')):
            raise ValueError('填写投递日期前，请将状态改为已投或后续阶段')
        if data.get("application_date"):
            row.date = date.fromisoformat(data["application_date"])
    else:
        if not row:
            row = model(name=data["name"])
            if entity == "companies":
                row.enabled = 0  # Watching a company does not enable a crawler.
        row.name = data["name"]
        row.url = data.get("url", row.url or "")
    core = {"company", "position", "platform", "status", "link", "note"} if entity == "jobs" else {"name", "url"}
    row.details = dump({k: v for k, v in data.items() if k not in core})
    session.add(row)
    session.flush()
    after = pack(entity, row)
    session.add(WorkspaceEvent(entity=entity, record_id=row.id, before=dump(before), after=dump(after)))
    session.commit()
    return after


def save_taxonomy(session, values):
    if not isinstance(values, dict) or set(values) != set(DEFAULTS):
        raise ValueError("分类维度不完整，请刷新后再保存")
    for options in values.values():
        if not isinstance(options, list) or len(options) > 200 or any(not isinstance(x, str) or not x.strip() or len(x) > 100 for x in options):
            raise ValueError("每个选项应为非空短文本")
    before = taxonomy(session)
    row = session.scalar(select(WorkspaceSetting).where(WorkspaceSetting.key == "taxonomy"))
    if not row:
        row = WorkspaceSetting(key="taxonomy")
        session.add(row)
    row.value = dump({k: list(dict.fromkeys(v)) for k, v in values.items()})
    session.flush()
    session.add(WorkspaceEvent(entity="taxonomy", record_id=row.id, before=dump(before), after=row.value))
    session.commit()


def history(session, entity=None, record_id=None):
    query = select(WorkspaceEvent).order_by(WorkspaceEvent.id.desc())
    if entity:
        query = query.where(WorkspaceEvent.entity == entity, WorkspaceEvent.record_id == record_id)
    return [{"id": r.id, "entity": r.entity, "record_id": r.record_id, "created_at": r.created_at.isoformat(), "before": loads(r.before), "after": loads(r.after)} for r in session.scalars(query)]


def _round_dict(row):
    return {"id": row.id, "job_id": row.job_id, "occurred_on": row.occurred_on.isoformat(), "stage": row.stage,
            "result": row.result, "note": row.note, "source": row.source, "created_at": row.created_at.isoformat()}


def list_job_rounds(session, job_id=None):
    query = select(JobRound).order_by(JobRound.occurred_on.desc(), JobRound.id.desc())
    if job_id is not None:
        query = query.where(JobRound.job_id == int(job_id))
    return [_round_dict(row) for row in session.scalars(query)]


def save_job_round(session, data, record_id=None):
    """Create/update one per-date flow event. Never changes jobs.status (FR-025)."""
    if not isinstance(data, dict):
        raise ValueError("流程记录格式错误")
    allowed = {"job_id", "occurred_on", "stage", "result", "note", "source"}
    extra = set(data) - allowed
    if extra:
        raise ValueError("未知字段：" + ", ".join(sorted(extra)))
    job_id = data.get("job_id")
    if type(job_id) is not int or session.get(Job, job_id) is None:
        raise ValueError("关联的机会不存在")
    period = data.get("occurred_on", "")
    if not isinstance(period, str) or not period:
        raise ValueError("请填写日期")
    try:
        occurred_on = date.fromisoformat(period)
    except ValueError:
        raise ValueError("日期应为 YYYY-MM-DD") from None
    stage = str(data.get("stage", "")).strip()
    result = str(data.get("result", "")).strip()
    if stage not in ROUND_STAGES:
        raise ValueError("请选择有效的环节")
    if result not in ROUND_RESULTS:
        raise ValueError("请选择有效的结果")
    note = str(data.get("note", "") or "")
    source = str(data.get("source", "") or "")
    if len(note) > 20000 or len(source) > 100:
        raise ValueError("流程记录内容过长")
    row = session.get(JobRound, record_id) if record_id else None
    if record_id and row is None:
        raise ValueError("流程记录不存在")
    before = _round_dict(row) if row else {}
    if row is None:
        row = JobRound(job_id=job_id, occurred_on=occurred_on, stage=stage, result=result, note=note, source=source)
    else:
        row.job_id = job_id
        row.occurred_on = occurred_on
        row.stage = stage
        row.result = result
        row.note = note
        row.source = source
    session.add(row)
    session.flush()
    after = _round_dict(row)
    session.add(WorkspaceEvent(entity="round", record_id=row.id, before=dump(before), after=dump(after)))
    session.commit()
    return after


def delete_job_round(session, record_id):
    try:
        record_id = int(record_id)
    except (TypeError, ValueError):
        raise ValueError("流程记录不存在") from None
    row = session.get(JobRound, record_id)
    if row is None:
        raise ValueError("流程记录不存在")
    before = _round_dict(row)
    session.delete(row)
    session.add(WorkspaceEvent(entity="round", record_id=record_id, before=dump(before), after="{}"))
    session.commit()
    return {"ok": True}


def export_workspace(session):
    result = state(session)
    return {"format": "jobtrack-workspace-v1", "exported_at": datetime.now(timezone.utc).isoformat(), **{k: result[k] for k in ("schema_version", "jobs", "companies", "sources", "taxonomy", "rounds")}, "history": history(session)}


SOURCE_LABELS = {'batch': '批次', 'cohort': '届次', 'education': '学历', 'deadline': '截止'}


def source_summary(fields):
    return '；'.join(f'{label}：{fields[key]}' for key, label in SOURCE_LABELS.items() if fields.get(key))


def discovery(row):
    fields = loads(row.source_details)
    if fields:
        return fields
    # Older imports have no structured metadata. Read only the known prefixes.
    parts = dict(part.split('：', 1) for part in (row.note or '').split('；') if '：' in part)
    return {key: parts.get(label, '') for key, label in SOURCE_LABELS.items()}


def collection_key(row):
    fields = discovery(row)
    return dump([row.dedupe_key, fields['batch'], fields['cohort']])


def collected_jobs(session):
    result = {}
    for job in session.scalars(select(Job)):
        key = loads(job.details).get('collection_key')
        if key:
            result[key] = pack('jobs', job)
    return result


def filter_discovery(session, rows, city='', since='', pool='', local=False):
    saved = collected_jobs(session) if local else {}
    related = defaultdict(list)
    if local:
        for job in session.scalars(select(Job)):
            details = loads(job.details)
            for url in {job.link, details.get('source_url')}:
                if url:
                    related[url].append((job.id, job.company, job.position, job.status.value))
    filtered = []
    for row in rows:
        if city.strip() and city.strip().casefold() not in (row.city or '').casefold():
            continue
        if since and row.created_at.replace(tzinfo=timezone.utc).astimezone().date().isoformat() < since:
            continue
        row.saved = saved.get(collection_key(row)) if saved else None
        if local and ((pool == 'new' and row.saved) or (pool == 'saved' and not row.saved)):
            continue
        row.related = related.get(row.link, []) if not row.saved else []
        filtered.append(row)
    return filtered


def collect(session, row_id, expected_key=None):
    row = session.get(AggregatedJob, row_id)
    if row is None:
        raise LookupError('这条汇总记录已不存在')
    key = collection_key(row)
    if expected_key and expected_key != key:
        raise ConflictError('公告批次已经变化，请刷新汇总后重新收集')
    existing = collected_jobs(session).get(key)
    if existing:
        return existing
    fields = discovery(row)
    url = row.link if row.link.lower().startswith(('https://', 'http://')) else ''
    data = dict(company=row.company, position=row.position or '招聘公告（岗位待确认）',
                status='线索', validity='待核实', city=row.city, platform=row.source,
                source_url=url, source_note=source_summary(fields) or row.note,
                cohort=fields['cohort'], batch=fields['batch'], salary=row.salary)
    try:
        data['deadline'] = datetime.strptime(fields['deadline'].strip().replace('/', '-'), '%Y-%m-%d').date().isoformat()
    except ValueError:
        pass  # Keep rolling and approximate dates as text.
    matches = session.scalars(select(MonitoredCompany).where(MonitoredCompany.name == row.company)).all()
    if len(matches) == 1:
        data['company_id'] = matches[0].id
    return save_record(session, 'jobs', data, provenance={
        'collection_key': key, 'aggregate_id': row.id, 'source_snapshot': fields,
        'original_url': row.link, 'original_source': row.source, 'original_source_id': row.source_id})


def compact_status(session, job_id, status, applied_on=''):
    row = session.get(Job, job_id)
    if row is None:
        raise LookupError('机会不存在')
    current = pack('jobs', row)
    data = dict(company=row.company, position=row.position, status=status)
    if applied_on:
        data['application_date'] = applied_on
    return save_record(session, 'jobs', data, job_id, current['revision'])
