(() => {
  'use strict';

  const root = document.querySelector('#automation-workspace');
  const dialog = document.querySelector('#automation-modal');
  const state = {page:'automation', plans:[], tools:[], runs:[], summary:null, worker:false, ready:false,
    problem:'', notice:'', selectedPlan:'', selectedRun:'', detail:null, filter:'all', query:'',
    range:'7', trigger:'all', job:'', logStatus:'all', logQuery:'', busy:false};
  let requestVersion = 0;
  let detailVersion = 0;
  let modalReturn = null;
  let polling = false;
  const planStatuses = {all:'全部',active:'已启用',paused:'已暂停',done:'已完成',cancelled:'已取消'};
  const runStatuses = {queued:'排队中',running:'运行中',done:'成功',failed:'失败',cancelled:'已取消',waiting:'待审批',skipped:'已跳过'};
  const triggerLabels = {schedule:'按计划触发',manual:'手动触发',retry:'失败重试',recovery:'恢复补跑',chat:'对话调用'};
  const ranges = {today:'今天','7':'最近 7 天',all:'全部时间'};
  const cadences = {once:'单次',daily:'每天',weekly:'每周'};
  const days = ['周日','周一','周二','周三','周四','周五','周六'];
  const zones = {'Asia/Shanghai':'北京时间 · Asia/Shanghai', UTC:'UTC'};
  const toolLabels = {calculate:'计算器',search_notes:'查询项目资料',weather:'天气查询'};
  const toolPrompts = {calculate:['算术表达式','12.5 - 0.4'],search_notes:['项目关键词','极光任务看板'],weather:['城市名称','上海']};
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const badge = (style, label) => `<span class="rag-badge auto-badge" data-state="${esc(style)}">${esc(label)}</span>`;
  const facts = items => `<dl class="rag-facts">${items.map(([label, value]) => `<dt>${esc(label)}</dt><dd>${esc(value)}</dd>`).join('')}</dl>`;
  const button = (label, action, {style = '', id = '', disabled = false} = {}) =>
    `<button type="button" class="rag-button ${style}" data-auto-action="${action}"${id ? ` data-id="${esc(id)}"` : ''} ${disabled ? 'disabled' : ''}>${esc(label)}</button>`;
  const choices = (options, selected) => Object.entries(options).map(([value,label]) =>
    `<option value="${esc(value)}"${String(selected) === value ? ' selected' : ''}>${esc(label)}</option>`).join('');
  const search = (field, label) => `<input class="rag-input rag-search" type="search" data-auto-search="${field}"
    aria-label="${label}" placeholder="${label}" value="${esc(state[field])}">`;
  const filter = (field, label, options) => `<select class="rag-input" data-auto-filter="${field}"
    aria-label="${label}">${choices(options,state[field])}</select>`;
  const showStatus = item => item.stop_requested && item.status === 'running' ? '取消中' : runStatuses[item.status];
  const elapsed = value => value == null ? '—' : value < 1000 ? `${value} 毫秒` : `${(value / 1000).toFixed(2)} 秒`;

  function parts(at, zone = 'Asia/Shanghai') {
    return Object.fromEntries(new Intl.DateTimeFormat('zh-CN',{timeZone:zone, year:'numeric',month:'2-digit',day:'2-digit',
      hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(at * 1000).map(part => [part.type,part.value]));
  }

  function stamp(at, compact = false) {
    if (at == null) return '—';
    const p = parts(at);
    return compact ? `${p.month}-${p.day} ${p.hour}:${p.minute}` :
      `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}:${p.second}`;
  }

  async function api(path, method = 'GET', body) {
    const response = await fetch(`/api/automation/${path}`, {
      method, headers:{'X-Local-Profile':profile.id,...(body === undefined ? {} : {'Content-Type':'application/json'})},
      body:body === undefined ? undefined : JSON.stringify(body),
    });
    const value = await response.json().catch(() => null);
    if (!response.ok || !value) throw new Error(value?.error ?? '自动化请求失败，请稍后重试。');
    return value;
  }

  function render(keepFocus) {
    const focus = document.activeElement;
    const searchKey = keepFocus && root.contains(focus) ? focus.dataset.autoSearch : '';
    const offset = searchKey ? focus.selectionStart : null;
    const selectorKey = keepFocus && root.contains(focus) ? focus.dataset.autoFilter : '';
    const opened = keepFocus && root.querySelector('.auto-event-data[open]') ?
      [...root.querySelectorAll('.auto-event-data[open]')].map(item => item.dataset.event) : [];
    const plans = state.page === 'automation';
    root.innerHTML = `<header class="rag-heading">
      <div><h1>${plans ? '自动化中心' : '执行日志'}</h1><p class="rag-muted">${plans ?
        '安排 Agent 在指定时间执行，管理暂停、漏跑和失败重试。' : '查看自动化运行结果、工具步骤与失败原因。'}</p></div>
      <div class="auto-actions">${button('刷新','refresh')}
        ${!plans && window.chatModelSettings?.features().controls && window.chatModelSettings.features().workflows
          ? button('知识工作流','workflows',{style:'rag-primary'}) : ''}
        ${plans ? button('＋ 新建计划','new',{style:'rag-primary',disabled:!state.ready}) : button('日志说明','log-rules')}</div>
    </header>
    ${state.problem ? `<p class="rag-alert" role="alert">${esc(state.problem)}</p>` : ''}
    ${state.notice ? `<p class="rag-notice" role="status">${esc(state.notice)}</p>` : ''}
    ${state.ready ? plans ? renderPlans() : renderLogs() : state.problem ? '' : '<p class="rag-muted" role="status">正在读取本机记录…</p>'}`;
    if (searchKey) {
      const input = root.querySelector(`[data-auto-search="${searchKey}"]`);
      input?.focus();
      if (input && offset != null) input.setSelectionRange(offset,offset);
    } else if (selectorKey) {
      root.querySelector(`[data-auto-filter="${selectorKey}"]`)?.focus();
    }
    opened.forEach(key => { const node = root.querySelector(`.auto-event-data[data-event="${key}"]`); if (node) node.open = true; });
  }

  async function load({quiet = false} = {}) {
    const ticket = ++requestVersion;
    const page = state.page;
    try {
      const condition = new URLSearchParams({range:state.range});
      if (state.job) condition.set('plan',state.job);
      const configPromise = api('plans');
      const [config, history] = await Promise.all([configPromise, page === 'runs' ? api(`runs?${condition}`) : null]);
      if (ticket !== requestVersion || page !== state.page) return;
      const before = JSON.stringify([state.plans,state.tools,state.worker,state.runs,state.summary,state.detail,state.problem]);
      state.plans = config.plans;
      state.tools = config.tools;
      state.worker = config.worker_ready;
      state.ready = true;
      state.problem = '';
      if (history) {
        state.runs = history.runs;
        state.summary = history.summary;
        const selected = runMatches().find(run => run.id === state.selectedRun) || runMatches()[0];
        state.selectedRun = selected?.id || '';
        if (selected) {
          const detailTicket = ++detailVersion;
          const data = await api(`runs/${selected.id}`);
          if (ticket !== requestVersion || detailTicket !== detailVersion || state.page !== page) return;
          state.detail = data.run;
        } else {
          ++detailVersion;
          state.detail = null;
        }
      }
      if (!quiet || before !== JSON.stringify([state.plans,state.tools,state.worker,state.runs,state.summary,state.detail,state.problem])) render(quiet);
    } catch (error) {
      if (ticket === requestVersion) { state.problem = error.message; render(quiet); }
    }
  }

  function open(page) {
    state.page = page;
    state.ready = false;
    state.problem = '';
    state.notice = '';
    render();
    load();
  }

  function renderPlans() {
    const q = state.query.trim().toLowerCase();
    const plans = state.plans.filter(item => (state.filter === 'all' || item.status === state.filter) &&
      (!q || `${item.name} ${toolLabels[item.tool]}`.toLowerCase().includes(q)));
    const selected = plans.find(item => item.id === state.selectedPlan) || plans[0];
    state.selectedPlan = selected?.id ?? '';
    const next = state.plans.filter(plan => plan.status === 'active' && plan.next_at != null)
      .sort((a,b) => a.next_at - b.next_at)[0];
    const calendar = next ? parts(next.next_at) : null;
    const tabs = Object.entries(planStatuses).map(([key,label]) =>
      `<button type="button" class="personal-tab" data-auto-action="plan-tab" data-id="${key}" aria-pressed="${state.filter === key}">${label}</button>`).join('');
    return `<section class="rag-panel auto-next" aria-label="调度概况">
      <div class="auto-next-main">
        <div aria-hidden="true" class="auto-calendar"><small>${calendar ? `${Number(calendar.month)} 月` : '计划'}</small>
          <strong>${calendar?.day ?? '—'}</strong></div>
        <div><span class="rag-muted">下一次触发</span><h2>${esc(next?.name ?? '暂无计划')}</h2>
        <p class="rag-muted">${esc(next ? toolLabels[next.tool] : '启用计划后显示预计时间')}</p></div>
      </div>
      <div class="auto-actions"><div class="auto-time"><strong>${stamp(next?.next_at,true)}</strong><span class="rag-muted">北京时间 · UTC+8</span></div>
        ${state.worker ? '' : badge('failed','调度不可用')}${button('调度规则','rules')}</div>
    </section>
    <div class="auto-split ${selected ? 'auto-has-detail' : ''}">
      <section class="rag-panel" aria-label="定时计划">
        <div class="rag-toolbar"><h2>定时计划</h2>${search('query','搜索计划')}</div>
        <div class="personal-tabs auto-tabs" aria-label="计划状态">${tabs}</div>
        ${plans.length ? planTable(plans,selected) : `<div class="rag-empty"><h3>${state.plans.length ? '没有匹配的计划' : '暂无定时计划'}</h3>
          <p class="rag-muted">${state.plans.length ? '可调整搜索词或筛选状态。' : '创建计划后可查看预计触发时间。'}</p>
          ${state.plans.length ? button('清除筛选','clear-plans') : button('新建计划','new',{style:'rag-primary'})}</div>`}
      </section>
      ${selected ? planDetail(selected) : ''}
    </div>`;
  }

  function planTable(rows, selected) {
    const symbols = {calculate:'＝',search_notes:'查',weather:'天'};
    return `<table class="rag-table auto-table"><thead><tr><th scope="col">计划</th><th scope="col">下次触发</th>
      <th scope="col">状态</th></tr></thead><tbody>${rows.map(plan => `<tr${plan.id === selected.id ? ' class="rag-selected"' : ''}>
      <td><div class="auto-job-name"><span class="auto-job-icon" aria-hidden="true">${symbols[plan.tool]}</span><div>
        <button type="button" class="personal-row-title" data-auto-action="select-plan" data-id="${esc(plan.id)}"
          aria-pressed="${plan.id === selected.id}">${esc(plan.name)}</button>
        <small class="rag-muted">${esc(cadences[plan.frequency])} · ${esc(toolLabels[plan.tool])}</small></div></div></td>
        <td class="auto-short-time">${stamp(plan.next_at,true)}</td>
        <td>${badge(plan.status,planStatuses[plan.status])}</td></tr>`).join('')}</tbody></table>
      <p class="auto-caption">${rows.length} 个计划</p>`;
  }

  function scheduleLabel(plan) {
    if (plan.frequency === 'once') return `${plan.date} ${plan.time}`;
    if (plan.frequency === 'weekly') return `${days[plan.weekday]} ${plan.time}`;
    return `每天 ${plan.time}`;
  }

  function planDetail(plan) {
    const editable = ['active','paused'].includes(plan.status);
    const tool = state.tools.find(item => item.name === plan.tool);
    const canRun = Boolean(tool?.enabled && tool?.configured);
    return `<aside class="rag-panel rag-detail auto-detail" aria-label="计划详情">
      <div class="auto-detail-heading"><h2>计划详情</h2>${badge(plan.status,planStatuses[plan.status])}</div>
      <h3>${esc(plan.name)}</h3>
      ${facts([['执行计划',scheduleLabel(plan)],['计划时区',zones[plan.zone]],['错过触发时',plan.missed === 'once' ? '服务恢复后补跑一次' : '跳过这次'],
          ['失败重试',plan.retries ? '自动重试 1 次' : '由用户手动重试']])}
      <div class="auto-tool-input"><strong>${esc(toolLabels[plan.tool])}</strong><span>${esc(plan.content)}</span></div>
      <div class="auto-policy">${badge(canRun ? 'active' : 'paused',canRun ? '只读' : '工具不可用')}
      <span class="rag-muted">${canRun ? '按当前工具开关和联网配置执行' : '请在工具中心配置或启用该工具'}</span></div>
      <div class="auto-actions auto-detail-actions">
        ${plan.status !== 'cancelled' ? button('立即运行','run-now',{id:plan.id,style:'rag-primary',disabled:!canRun}) : ''}
        ${plan.status === 'active' ? button('暂停计划','pause',{id:plan.id}) : ''}
        ${plan.status === 'paused' ? button('恢复计划','resume',{id:plan.id}) : ''}
        ${editable ? button('编辑','edit',{id:plan.id}) : ''}
      </div>
      <div class="auto-history"><strong>最近一次运行</strong>
        <p class="rag-muted">${plan.latest ? `${stamp(plan.latest.started_at ?? plan.latest.queued_at,true)} · ${esc(showStatus(plan.latest))}` : '暂无运行记录'}</p></div>
      <div class="auto-actions auto-between">${button('查看执行日志','plan-logs',{id:plan.id,style:'rag-link'})}
        ${editable ? button('取消计划','cancel-plan',{id:plan.id,style:'rag-danger'}) : ''}</div>
    </aside>`;
  }

  function runMatches() {
    const q = state.logQuery.trim().toLowerCase();
    return state.runs.filter(run => (state.logStatus === 'all' || run.status === state.logStatus) &&
      (state.trigger === 'all' || run.trigger === state.trigger) &&
      (!q || `${run.name} ${run.reason} ${run.id}`.toLowerCase().includes(q)));
  }

  function renderLogs() {
    const counts = state.summary;
    if (!counts) return '<p class="rag-muted" role="status">正在读取执行日志…</p>';
    const hits = runMatches();
    const selected = hits.find(row => row.id === state.selectedRun);
    const plan = state.plans.find(row => row.id === state.job);
    const completed = counts.succeeded + counts.failed;
    const rate = completed ? `${Math.round(counts.succeeded * 100 / completed)}% 成功率` : '暂无成功或失败记录';
    const cards = [['运行次数',counts.total,`${counts.active} 次未结束`],['成功',counts.succeeded,rate,'success'],
      ['失败',counts.failed,'查看失败原因','failure'],
      ['平均耗时',elapsed(counts.mean_ms == null ? null : Math.round(counts.mean_ms)),'按成功和失败的运行计算']];
    return `<div class="auto-overview"><span class="rag-muted">运行概览 · 北京时间</span>${filter('range','时间范围',ranges)}</div>
      ${plan ? `<div class="auto-actions auto-scope"><strong>${esc(plan.name)}</strong>${button('查看全部计划','clear-job',{style:'rag-link'})}</div>` : ''}
      <section class="auto-metrics" aria-label="运行概览">${cards.map(([label,value,hint,style]) => {
        const content = `<span>${label}</span><strong>${esc(value)}</strong><small>${hint}</small>`;
        return style === 'failure' ? `<button class="rag-panel auto-metric failure" type="button" data-auto-action="failures"
          aria-pressed="${state.logStatus === 'failed'}">${content}</button>` : `<div class="rag-panel auto-metric ${style ?? ''}">${content}</div>`;
      }).join('')}</section>
      <div class="auto-split ${selected ? 'auto-has-detail' : ''} auto-log-split">
        <section class="rag-panel" aria-label="运行记录"><div class="rag-toolbar"><h2>运行记录</h2><div class="auto-actions">
          ${search('logQuery','搜索任务或错误')}${filter('logStatus','运行状态',{all:'全部状态',...runStatuses})}
          ${filter('trigger','触发方式',{all:'全部触发方式',...triggerLabels})}</div></div>
          ${hits.length ? runTable(hits,selected?.id,counts.total) : `<div class="rag-empty"><h3>${counts.total ? '没有匹配的运行' : '暂无运行记录'}</h3>
            <p class="rag-muted">${counts.total ? '调整名称、状态或触发方式筛选。' : '此范围内没有记录，计划触发后可以查看步骤。'}</p>
            ${counts.total ? button('清除筛选','clear-logs') : ''}</div>`}
        </section>
        ${selected ? state.detail?.id === selected.id ? runDetail(state.detail) :
          '<aside class="rag-panel rag-detail" aria-label="运行详情"><p class="rag-muted" role="status">正在读取运行详情…</p></aside>' : ''}
      </div>`;
  }

  function runTable(records, selected, total) {
    return `<table class="rag-table auto-table auto-log-table"><thead><tr>
      <th scope="col">自动化 / 触发时间</th><th scope="col">状态</th><th scope="col" class="auto-optional">触发方式</th>
      <th scope="col" class="auto-optional">耗时</th><th scope="col"><span class="visually-hidden">详情</span></th></tr></thead>
      <tbody>${records.map(run => `<tr${run.id === selected ? ' class="rag-selected"' : ''}>
      <td><button type="button" class="personal-row-title" data-auto-action="select-run" data-id="${esc(run.id)}"
        aria-pressed="${run.id === selected}">${esc(run.name)}</button><small class="rag-muted">${stamp(run.queued_at)}</small></td>
      <td>${badge(run.status,showStatus(run))}</td><td class="auto-optional">${esc(triggerLabels[run.trigger])}</td>
      <td class="auto-optional">${elapsed(run.duration_ms)}</td>
      <td>${button('查看','select-run',{id:run.id,style:'rag-link'})}</td></tr>`).join('')}</tbody></table>
      <p class="auto-caption">显示 ${records.length} 条${total > 200 ? ' · 每个范围最多显示最近 200 条，可缩小时间范围' : ''}</p>`;
  }

  function runDetail(run) {
    const result = run.result && Object.entries(run.result).map(([key,value]) => [key,String(value ?? '—')]);
    const delay = run.trigger === 'schedule' && run.scheduled_at != null && run.started_at != null
      ? [['触发延迟',elapsed(Math.max(0,Math.round((run.started_at-run.scheduled_at)*1000)))]] : [];
    const events = run.events.map((event,index) => `<li data-state="${event.status}"><div class="auto-detail-heading">
      <strong>${esc(event.name)}</strong>${badge(event.status,runStatuses[event.status])}</div>
      <span class="rag-muted">${stamp(event.at).slice(11)}${event.duration_ms == null ? '' : ` · ${elapsed(event.duration_ms)}`}</span>
      <p>${esc(event.detail)}</p>
      ${event.data ? `<details class="auto-event-data" data-event="${index}"><summary>查看输入与输出摘要</summary>
        ${facts(Object.entries(event.data).map(([key,value]) => [key,String(value ?? '—')]))}</details>` : ''}</li>`).join('');
    return `<aside class="rag-panel rag-detail auto-detail" aria-label="运行详情" tabindex="-1">
      <div class="auto-detail-heading"><h2>运行详情</h2>${badge(run.status,showStatus(run))}</div>
      <h3>${esc(run.name)}</h3><p class="rag-muted">${esc(triggerLabels[run.trigger])} · 第 ${run.attempt} 次尝试</p>
      ${facts([...(run.scheduled_at == null ? [] : [['计划触发',stamp(run.scheduled_at)]]),
          ['实际开始',run.started_at == null ? '未启动' : stamp(run.started_at)],...delay,['执行耗时',elapsed(run.duration_ms)],
          ['模型调用',`${run.model_calls} 次`],['Token 用量',run.model_calls === 0 ? '—' : run.tokens ?? '未返回'],
          ['API 费用','不适用 · 本地运行']])}
      ${run.reason ? `<p class="${run.status === 'failed' ? 'rag-alert' : 'rag-notice'}">${esc(run.reason)}</p>` : ''}
      ${result ? `<div class="auto-result"><strong>执行结果</strong>${facts(result)}</div>` : ''}
      <h4>执行步骤</h4>${events ? `<ol class="auto-timeline">${events}</ol>` : '<p class="rag-muted">暂无步骤记录。</p>'}
      <p class="rag-muted">日志仅保留脱敏摘要。</p>
      <div class="auto-detail-actions auto-actions">
        ${run.status === 'failed' && run.job_id ? button('重试本次运行','retry',{id:run.id,style:'rag-primary'}) : ''}
        ${['running','queued'].includes(run.status) ? button('取消本次运行','cancel-run',{id:run.id,style:'rag-danger',disabled:run.stop_requested}) : ''}
        ${run.approval_id ? button('查看权限审批','approval',{id:run.approval_id,style:run.status === 'waiting' ? 'rag-primary' : 'rag-link'}) : ''}
        ${run.parent_id ? button('查看原运行','previous',{id:run.parent_id,style:'rag-link'}) : ''}
      </div>
    </aside>`;
  }

  function modal(title, body) {
    if (!dialog.open) modalReturn = document.activeElement;
    dialog.innerHTML = `<h2 id="automation-modal-title">${esc(title)}</h2>${body}
      <p class="rag-alert" id="auto-dialog-error" role="alert" hidden></p>`;
    if (!dialog.open) dialog.showModal();
  }

  function modalFooter(label, style = 'rag-primary') {
    return `<footer class="auto-actions auto-modal-footer">${button('取消','close')}
      <button class="rag-button ${style}" type="submit">${esc(label)}</button></footer>`;
  }

  function confirm(title, detail, label, operation, style) {
    modal(title,`<form id="auto-confirm"><p class="rag-muted">${esc(detail)}</p>${modalFooter(label,style)}</form>`);
    connectForm(dialog.querySelector('#auto-confirm'),operation);
  }

  function connectForm(form, operation) {
    form.addEventListener('submit',async event => {
      event.preventDefault();
      if (state.busy) return;
      const errorBox = dialog.querySelector('#auto-dialog-error');
      errorBox.hidden = true;
      const submit = form.querySelector('button[type="submit"]');
      state.busy = true;
      submit.disabled = true;
      try {
        const after = await operation();
        dialog.close();
        if (after) await after();
        else await load();
      } catch (error) {
        if (dialog.open) {
          errorBox.textContent = error.message;
          errorBox.hidden = false;
        } else {
          state.problem = error.message;
          render();
        }
      } finally {
        state.busy = false;
        submit.disabled = false;
      }
    });
  }

  function planForm(plan) {
    const future = parts(Date.now() / 1000 + 120);
    const schedule = plan ?? {name:'',tool:'calculate',content:'',frequency:'once',weekday:1,
      date:`${future.year}-${future.month}-${future.day}`,time:`${future.hour}:${future.minute}`,zone:'Asia/Shanghai',
      missed:'once',retries:0};
    const job = label => `<label class="rag-field">${label}`;
    modal(plan ? '编辑定时计划' : '新建定时计划', `<p class="rag-muted">保存前核对下次触发、时区及漏跑策略。</p>
      <form class="auto-form" id="auto-plan-form">
        ${job('计划名称')}<input class="rag-input" name="name" maxlength="60" required value="${esc(schedule.name)}"></label>
        ${job('执行工具')}<select class="rag-input" name="tool">${choices(toolLabels,schedule.tool)}</select></label>
        ${job('重复方式')}<select class="rag-input" name="frequency">${choices(cadences,schedule.frequency)}</select></label>
        <label class="rag-field auto-wide"><span id="auto-input-label">运行输入</span>
          <input class="rag-input" name="content" required value="${esc(schedule.content)}"></label>
        <label class="rag-field" id="auto-form-date">运行日期
          <input type="date" class="rag-input" name="date" value="${esc(schedule.date || `${future.year}-${future.month}-${future.day}`)}"></label>
        <label class="rag-field" id="auto-form-weekday" hidden>每周日期
          <select class="rag-input" name="weekday">${choices(Object.fromEntries(days.entries()),schedule.weekday)}</select></label>
        ${job('运行时间')}<input type="time" class="rag-input" name="time" required value="${esc(schedule.time)}"></label>
        ${job('时区')}<select class="rag-input" name="zone">${choices(zones,schedule.zone)}</select></label>
        ${job('错过触发')}<select class="rag-input" name="missed">${choices({once:'恢复后仅补跑一次',skip:'跳过这次'},schedule.missed)}</select></label>
        ${job('失败重试')}<select class="rag-input" name="retries">${choices({'0':'由用户手动重试','1':'自动重试 1 次'},schedule.retries)}</select></label>
        <p class="rag-notice auto-wide"><strong id="auto-next-check"></strong><br><span id="auto-tool-check"></span></p>
        <div class="auto-wide">${modalFooter('保存计划')}</div>
      </form>`);
    const form = dialog.querySelector('#auto-plan-form');
    const update = () => {
      const values = Object.fromEntries(new FormData(form));
      const once = values.frequency === 'once';
      form.querySelector('#auto-form-date').hidden = !once;
      form.elements.date.required = once;
      form.querySelector('#auto-form-weekday').hidden = values.frequency !== 'weekly';
      const [label, example] = toolPrompts[values.tool];
      form.querySelector('#auto-input-label').textContent = label;
      form.elements.content.placeholder = example;
      form.elements.content.maxLength = values.tool === 'weather' ? 60 : 160;
      const enabled = state.tools.some(item => item.name === values.tool && item.enabled && item.configured);
      form.querySelector('#auto-tool-check').textContent = !enabled ? '当前工具不可用，运行前需从工具中心启用。' :
        values.tool === 'weather' ? '只读 · 运行前检查天气联网权限。' : '本机只读 · 写入需通过权限审批。';
      const next = nextPreview(values);
      form.querySelector('#auto-next-check').textContent = next ? `下次触发 ${stamp(next,true)}（北京时间）` :
        '请选择晚于现在的计划时间。';
    };
    form.addEventListener('input',update);
    form.addEventListener('change',update);
    update();
    connectForm(form,async () => {
      const values = Object.fromEntries(new FormData(form));
      values.weekday = Number(values.weekday);
      values.retries = Number(values.retries);
      if (values.frequency !== 'once') values.date = '';
      if (plan) values.revision = plan.revision;
      const saved = await api(plan ? `plans/${plan.id}` : 'plans',plan ? 'PATCH' : 'POST',values);
      state.selectedPlan = saved.plan.id;
      state.notice = '计划已保存。';
      state.query = '';
      state.filter = 'all';
    });
  }

  function nextPreview(values) {
    const now = Date.now();
    const p = parts(now / 1000,values.zone);
    const once = values.frequency === 'once';
    const offset = values.zone === 'UTC' ? 'Z' : '+08:00';
    const day = once ? values.date : `${p.year}-${p.month}-${p.day}`;
    let next = Date.parse(`${day}T${values.time}:00${offset}`);
    if (!Number.isFinite(next)) return null;
    if (once) return next > now ? next / 1000 : null;
    const weekly = values.frequency === 'weekly';
    if (weekly) {
      const localDay = new Date(`${day}T00:00:00Z`).getUTCDay();
      next += ((Number(values.weekday) - localDay + 7) % 7) * 86400000;
    }
    if (next <= now) next += (weekly ? 7 : 1) * 86400000;
    return next / 1000;
  }

  async function getDetail(id, focusDetail = false) {
    state.selectedRun = id;
    const ticket = ++detailVersion;
    if (state.detail?.id !== id) { state.detail = null; render(true); }
    if (!id) return;
    try {
      const {run} = await api(`runs/${id}`);
      if (ticket !== detailVersion || state.page !== 'runs') return;
      state.detail = run;
      render(!focusDetail);
      if (focusDetail) root.querySelector('[aria-label="运行详情"]')?.focus();
    } catch (error) {
      if (ticket === detailVersion) { state.problem = error.message; render(true); }
    }
  }

  function showLogs(id = '', job = '', range = '7') {
    state.job = job;
    state.selectedRun = id;
    state.detail = null;
    state.range = range;
    state.trigger = 'all';
    state.logStatus = 'all';
    state.logQuery = '';
    window.workspaceNavigation.select('runs');
  }

  async function updatePlan(plan, action) {
    try {
      await api(`plans/${plan.id}/state`,'POST',{action,revision:plan.revision});
      state.notice = action === 'pause' ? '计划已暂停。' : '计划已恢复。';
      await load();
    } catch (error) {
      await load();
      state.problem = error.message;
      render();
    }
  }

  function showRules(logs) {
    const rules = logs ? ['同一执行的计划触发、实际开始、步骤和耗时来自本机记录。',
      '日志保留脱敏摘要。普通对话正文、完整文件和凭据不会进入运行日志。',
      '模型未提供 Token 用量时显示未返回，本机运行的 API 费用不适用。'] :
      ['本机服务运行时触发。休眠或停机后的恢复行为由每条计划的漏跑策略决定。',
       '暂停影响以后触发。要停止已入队或开始的运行，请到执行日志操作。',
       '定时计划可使用只读工具。对话中的写入动作仍由权限审批决定。'];
    modal(logs ? '日志说明' : '调度规则', `<ul class="auto-rules">${rules.map(rule => `<li>${esc(rule)}</li>`).join('')}</ul>
      <div class="auto-actions auto-modal-footer">${button('关闭','close',{style:'rag-primary'})}</div>`);
  }

  function handle(key,id) {
    const plan = state.plans.find(item => item.id === id);
    const run = state.detail?.id === id ? state.detail : state.runs.find(item => item.id === id);
    switch (key) {
      case 'refresh': load(); break;
      case 'new': planForm(); break;
      case 'edit': if (plan) planForm(plan); break;
      case 'rules': showRules(false); break;
      case 'log-rules': showRules(true); break;
      case 'workflows': window.workflowUI?.open(); break;
      case 'close': if (!state.busy) dialog.close(); break;
      case 'plan-tab': state.filter = id; render(); break;
      case 'clear-plans': state.filter = 'all'; state.query = ''; render(); break;
      case 'select-plan':
        state.selectedPlan = id;
        render();
        if (innerWidth <= 900) root.querySelector('[aria-label="计划详情"]')?.scrollIntoView({block:'nearest'});
        break;
      case 'plan-logs': showLogs(plan?.latest?.id,id,'all'); break;
      case 'select-run': getDetail(id,true); break;
      case 'previous': showLogs(id,'','all'); break;
      case 'approval': window.toolsUI.showApproval(id); break;
      case 'clear-job': showLogs(); break;
      case 'clear-logs': state.logStatus = 'all'; state.trigger = 'all'; state.logQuery = ''; load(); break;
      case 'failures':
        state.logStatus = state.logStatus === 'failed' ? 'all' : 'failed';
        state.trigger = 'all'; state.logQuery = ''; load(); break;
      case 'pause': case 'resume': if (plan) updatePlan(plan,key); break;
      case 'cancel-plan':
        if (plan) confirm('取消计划',`以后不再自动触发「${plan.name}」。已有运行和日志仍会保留。`,'确认取消计划',async () => {
          await api(`plans/${plan.id}/state`,'POST',{action:'cancel',revision:plan.revision});
          state.notice = '计划已取消。';
        },'rag-danger');
        break;
      case 'run-now': case 'retry': {
        if (key === 'run-now' && !plan || key === 'retry' && !run) break;
        const request_id = crypto.randomUUID();
        confirm(key === 'run-now' ? '立即运行一次' : '重试本次运行',
          key === 'run-now' ? '创建一条手动运行，定时触发仍按原计划。' : '创建一条关联的运行，使用原失败运行的输入与权限。',
          key === 'run-now' ? '立即运行' : '确认重试',async () => {
            const data = await api(key === 'run-now' ? `plans/${id}/run` : `runs/${id}/retry`,'POST',{request_id});
            return () => showLogs(data.run.id);
          });
        break;
      }
      case 'cancel-run':
        if (run) confirm('取消这一次运行','已产生的步骤和结果仍可查询，计划的下次触发保持原时间。','确认取消运行',async () => {
          const data = await api(`runs/${run.id}/cancel`,'POST',{});
          state.detail = data.run;
          state.notice = data.run.status === 'cancelled' ? '已取消本次运行。' : '已提交取消请求。';
        },'rag-danger');
        break;
    }
  }

  root.addEventListener('click',event => {
    const control = event.target.closest('[data-auto-action]');
    if (control) handle(control.dataset.autoAction,control.dataset.id);
  });
  dialog.addEventListener('click',event => {
    if (event.target.closest('[data-auto-action="close"]') && !state.busy) dialog.close();
  });
  dialog.addEventListener('cancel',event => { if (state.busy) event.preventDefault(); });
  dialog.addEventListener('close',() => { if (modalReturn?.isConnected) modalReturn.focus(); });

  root.addEventListener('input',event => {
    const key = event.target.dataset.autoSearch;
    if (!key) return;
    state[key] = event.target.value;
    if (key === 'logQuery') {
      const selected = runMatches().find(item => item.id === state.selectedRun) || runMatches()[0];
      if (selected?.id !== state.selectedRun) getDetail(selected?.id ?? '');
    }
    render(true);
  });
  root.addEventListener('change',event => {
    const key = event.target.dataset.autoFilter;
    if (key) { state[key] = event.target.value; render(true); load({quiet:true}); }
  });

  window.setInterval(async () => {
    if (root.hidden || document.hidden || dialog.open || state.busy || polling || root.contains(document.activeElement) &&
      document.activeElement.matches('[data-auto-search], [data-auto-filter]')) return;
    polling = true;
    try { await load({quiet:true}); } finally { polling = false; }
  },3000);
  window.automationUI = {open};
})();
