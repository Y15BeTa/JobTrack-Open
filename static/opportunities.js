'use strict';
// Use the browser's local calendar, including across daylight saving changes.
function localDate(offset=0) {
  const d=new Date();
  d.setDate(d.getDate()+offset);
  return [d.getFullYear(), String(d.getMonth()+1).padStart(2,'0'), String(d.getDate()).padStart(2,'0')].join('-');
}
const beforeApply = d => ['待投','准备中','线索','待核实'].includes(d.status);
const submitted = d => ['已投','笔试','面试','offer'].includes(d.status);
const closed = d => ['拒','默拒','已撤回','暂缓'].includes(d.status);
const openCall = d => d.validity!=='已截止' && (!d.deadline || d.deadline>=localDate());
const isHistory = d => d.validity==='历史待复核';
const internship = d => ['日常实习','暑期实习','转正实习','科研助理 / RA'].includes(d.opportunity_type);
function internshipChecks(d) {
  const gaps=[];
  if(!d.city?.trim()) gaps.push('工作地点');
  if(d.pay!=='有薪') gaps.push('薪酬');
  if(d.eligibility_result!=='符合资格') gaps.push('资格');
  if(d.validity!=='已确认在招') gaps.push('在招情况');
  if(!d.start_on) gaps.push('到岗日期');
  if(!d.attendance?.trim()) gaps.push('出勤与时长');
  return gaps;
}
const due = d => !closed(d) && !!d.next_on && d.next_on<=localDate();
const deadlineSoon = d => beforeApply(d) && openCall(d) && !!d.deadline && d.deadline<=localDate(6);
const ATTENDED_RESULTS=['已参加','已通过'];
const FLOW_VIEWS={'真人面试':'面试','AI 面试':'AI面试','笔试':'笔试','测评':'测评'};
const attendedStage=stage=>(d,r)=>(db.rounds||[]).some(x=>r&&x.job_id===r.id&&x.stage===stage&&ATTENDED_RESULTS.includes(x.result));
const viewsForJobs={
  '全部机会':()=>true,
  '测评':attendedStage('测评'),
  '笔试':attendedStage('笔试'),
  'AI 面试':attendedStage('AI面试'),
  '真人面试':attendedStage('面试'),
  '七天内截止':deadlineSoon,
  '待投与准备中':d=>['待投','准备中'].includes(d.status)&&openCall(d),
  '已投后续':submitted,
  '投递记录（含已结束）':d=>submitted(d)||!!d.application_date||['拒','默拒','已撤回'].includes(d.status),
  '最关注':d=>d.priority==='最关注'||(d.tags||[]).includes('最关注'),
  '待核实':d=>!d.validity||d.validity==='待核实',
  '实习 / RA 候选':d=>internship(d)&&!closed(d)&&(submitted(d)||openCall(d)),
  '已过申请期':d=>beforeApply(d)&&!openCall(d),
  '历史待复核':isHistory
};
function matchView(d, record){
  if(entity==='sources'){
    const v=filters.view||'通用渠道';
    return v==='全部渠道'||(v==='公司官网（历史保留）'?d.source_type==='企业官网':d.source_type!=='企业官网');
  }
  if(entity!=='jobs')return true;
  const view=filters.view||'全部机会';
  return viewsForJobs[view](d, record);
}
function attendedFlowCount(rows,view){
  const stage=FLOW_VIEWS[view]; if(!stage)return null;
  const seen=new Set();
  for(const r of rows){if(!viewsForJobs[view](r.data,r))continue;for(const x of db.rounds||[])if(x.job_id===r.id&&x.stage===stage&&ATTENDED_RESULTS.includes(x.result))seen.add((r.data.company||'')+'|'+x.occurred_on)}
  return seen.size;
}
function renderStats(rows){
  const stats=$('stats');
  stats.hidden=entity!=='jobs';
  if(stats.hidden)return;
  const active=filters.view||'全部机会';
  stats.innerHTML=['七天内截止','待投与准备中','已投后续','最关注','测评','笔试','AI 面试','真人面试'].map(view=>{
    const total=FLOW_VIEWS[view]?attendedFlowCount(rows.filter(r=>!r.data.archived),view):rows.filter(r=>!r.data.archived&&viewsForJobs[view](r.data,r)).length;
    return `<button class="stat" data-view="${view}" aria-pressed="${view===active}"><strong>${total}</strong><span>${FLOW_VIEWS[view]?`已做-${view}`:view}</span></button>`;
  }).join('');
  stats.querySelectorAll('button').forEach(button=>button.onclick=()=>{
    filters.view=active===button.dataset.view?'全部机会':button.dataset.view;
    $('view').value=filters.view;renderRows();
  });
}
function sortJobs(rows){
  const key=d=>{
    if(filters.order==='最新录入')return '';
    if(filters.order==='最近投递')return d.application_date?'0'+String(99999999-Number(d.application_date.replaceAll('-',''))):'9';
    if(filters.order==='跟进日期')return d.next_on||'z';
    if(filters.order==='截止日期'||filters.view==='七天内截止')return d.deadline||'z';
    if(isHistory(d)||d.archived||closed(d))return '9';
    if(due(d))return '0'+d.next_on;
    if(beforeApply(d)&&!openCall(d))return '8';
    return '1'+([d.next_on,beforeApply(d)&&d.deadline].filter(Boolean).sort()[0]||'z');
  };
  rows.sort((a,b)=>key(a.data).localeCompare(key(b.data))||b.id-a.id);
}
function jobCells(r){
  const d=r.data;
  const cats=[...new Set([d.opportunity_type,d.batch,...tagsFor(d)].filter(v=>v&&v!=='待核实'))];
  const title=(v,css='')=>`<div class="short ${css}" title="${esc(v)}">${esc(v)}</div>`;
  const gaps=internship(d)&&filters.view==='实习 / RA 候选'?internshipChecks(d):[];
  const roundCount=(db.rounds||[]).filter(x=>x.job_id===r.id).length;
  const date=d.application_date?`投于 ${esc(d.application_date)}`:submitted(d)?'日期待补':'';
  const deadline=beforeApply(d)&&d.deadline?`<div class="${deadlineSoon(d)?'urgent':'sub'}">${openCall(d)?'截止':'已截止'} ${esc(d.deadline)}</div>`:'';
  const follow=d.next_on?`<div class="${due(d)?'urgent':'sub'}">跟进 ${esc(d.next_on)}</div>`:'';
  return [
    title(firm(d)?.data.name||d.company,'record-title')+title(d.position)+`<div class="sub short">${esc(d.city||'地点待核实')} ${link(d.link||d.source_url,'原站')}</div>`,
    `<div title="${esc(cats.join(' · '))}">${badges(cats.slice(0,2))}${cats.length>2?`<small>另 ${cats.length-2} 项</small>`:''}</div>`+title(d.platform||labelsForSources(d).join('、'),'sub'),
    badge(d.status,submitted(d)?'success':'status')+`<div class="sub">${date||esc(d.validity||'待核实')}</div>`+title(d.progress,'sub clamp')+(roundCount?`<div class="sub">流程记录 ${roundCount} 条</div>`:''),
    title(d.next_action||'—')+follow+deadline+(r.source_change?badge('来源有变化','warn'):'')+(gaps.length?`<div class="sub">待核实 · ${gaps.join('、')}</div>`:'')
  ];
}
function editorFields(row,data){
  const fields=db.schemas[entity];
  const primary=entity!=='jobs'?[]:row?
    ['status','application_date','next_action','next_on','progress','resume','deadline','priority']:
    ['company','position','source_url','city','status','opportunity_type','deadline','batch'];
  const grid=list=>`<div class="form-grid">${list.map(f=>fieldHTML(f,data)).join('')}</div>`;
  const rest=fields.filter(f=>!primary.includes(f.key));
  const groups=[...new Set(rest.map(f=>f.group))];
  let head='';
  if(entity==='jobs'){
    if(row)head=`<div class="job-summary"><b>${esc(data.company)}</b> · ${esc(data.position)}　${link(data.link,'申请入口')} ${link(data.source_url,'原公告')}</div>`;
    if(row?.source_change)head+=`<div class="intro">来源有更新，请复核。最新截止信息为 ${esc(row.source_change.deadline||'未注明')}，学历要求为 ${esc(row.source_change.education||'未注明')}。<label class="check"><input type="checkbox" id="review-source">我已核对，保存后关闭本次提示</label></div>`;
    head+=grid(primary.map(key=>fields.find(f=>f.key===key)));
    head+='<div class="quiet" id="date-help"></div>';
  }
  return head+groups.map((g,i)=>`<details ${entity!=='jobs'&&i===0?'open':''}><summary>${esc(g)}</summary>${grid(rest.filter(f=>f.group===g))}</details>`).join('')+
    `<datalist id="known-tags">${db.taxonomy.tags.map(v=>`<option value="${esc(v)}">`).join('')}</datalist>`;
}
function bindJobEditor(){
  const status=$('field-status'),applied=$('field-application_date');
  const updateHelp=()=>{
    $('date-help').innerHTML=submitted({status:status.value})&&!applied.value?
      `<button type="button" id="today-applied">投递日期填今天 · ${localDate()}</button>　日期不确定可留空`:'';
    if($('today-applied'))$('today-applied').onclick=()=>{applied.value=localDate();applied.dispatchEvent(new Event('change',{bubbles:true}));};
    if(!editing&&submitted({status:status.value}))applied.closest('details').open=true;
  };
  status.onchange=applied.onchange=updateHelp;updateHelp();
  const company=$('field-company'),association=$('field-company_id');
  association.onchange=()=>{const c=db.companies.find(r=>r.id===Number(association.value));if(c)company.value=c.data.name};
  company.oninput=()=>{const matches=db.companies.filter(r=>r.data.name===company.value.trim());association.value=matches.length===1?matches[0].id:''};
  company.setAttribute('list','known-companies');
  $('form-fields').insertAdjacentHTML('beforeend',`<datalist id="known-companies">${db.companies.filter(r=>!r.data.archived).map(r=>`<option value="${esc(r.data.name)}">`).join('')}</datalist>`);
}
