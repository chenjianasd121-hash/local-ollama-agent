(() => {
  'use strict';

  const root = document.querySelector('#tools-workspace');
  const dialog = document.querySelector('#tools-modal');
  const navCount = document.querySelector('#approvals-count');
  const permissions = { read: '只读', write: '可写', sensitive: '敏感' };
  const toolStates = { enabled: '已启用', disabled: '已停用', unconfigured: '待配置' };
  const approvalStates = { pending: '待审批', approved: '已批准', rejected: '已拒绝', expired: '已过期' };
  const priorities = { low: '低', normal: '普通', high: '高' };
  const icons = { search_notes: '查', match_job: '比', calculate: '＝', weather: '天', create_task: '＋',
    web_search: '搜', local_time: '时' };
  const state = { page: 'tools', selected: '', query: '', filter: '', tab: 'pending',
    records: [], busy: false, mutating: false, notice: '', problem: '' };
  let requestToken = 0;
  let requestedApproval = '';

  const esc = value => String(value ?? '').replace(/[&<>"']/g, char =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const labelTime = value => value ? new Date(typeof value === 'number' ? value * 1000 : value).toLocaleString('zh-CN', { hour12: false }) : '';
  const isTools = () => state.page === 'tools';
  const keyOf = item => isTools() ? item.name : item.id;
  const current = () => state.records.find(item => keyOf(item) === state.selected);
  const statusOf = item => !item.configured ? 'unconfigured' : item.enabled ? 'enabled' : 'disabled';
  const badge = (key, label) => `<span class="rag-badge tools-badge" data-state="${esc(key)}">${esc(label)}</span>`;
  const facts = values => values.map(([label, value]) => `<dt>${esc(label)}</dt><dd>${esc(value)}</dd>`).join('');
  const action = (label, key, style = '', {id = '', disabled = false} = {}) =>
    `<button type="button" class="rag-button ${style}" data-tools-action="${key}"${id ? ` data-record="${esc(id)}"` : ''}
      ${disabled ? 'disabled' : ''}>${esc(label)}</button>`;

  async function api(path = '', method = 'GET', body) {
    const response = await fetch(`/api/tools${path}`, {
      method,
      headers: { 'X-Local-Profile': profile.id, ...(body === undefined ? {} : {'Content-Type': 'application/json'}) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const result = await response.json().catch(() => null);
    if (!response.ok || !result) throw new Error(result?.error ?? '工具服务请求失败，请稍后重试。');
    return result;
  }

  function setCount(approvals) {
    const count = approvals.filter(item => item.status === 'pending').length;
    navCount.textContent = count;
    navCount.hidden = count === 0;
    navCount.setAttribute('aria-label', `${count} 项待审批`);
  }

  async function updateCount() {
    if (state.busy || state.mutating) return;
    const token = requestToken;
    try {
      const result = await api('/approvals');
      if (token !== requestToken || state.mutating) return;
      setCount(result.approvals);
      if (!root.hidden && !isTools() && !dialog.open && !root.contains(document.activeElement)) {
        state.records = result.approvals;
        renderResults();
      }
    } catch {
      // The approval workspace reports request failures when opened.
    }
  }

  function matches() {
    const query = state.query.trim().toLocaleLowerCase();
    return state.records.filter(item => {
      if (isTools()) return (!state.filter || item.permission === state.filter) &&
        `${item.label} ${item.name} ${item.source}`.toLocaleLowerCase().includes(query);
      return (item.status === 'pending') === (state.tab === 'pending') &&
        `${item.parameters.title} ${item.tool} 创建任务`.toLocaleLowerCase().includes(query);
    });
  }

  function chooseVisible(records = matches()) {
    if (!records.some(item => keyOf(item) === state.selected)) state.selected = records.length ? keyOf(records[0]) : '';
  }

  async function load({preserveProblem = false} = {}) {
    const token = ++requestToken;
    const page = state.page;
    state.busy = true;
    if (!preserveProblem) state.problem = '';
    render();
    try {
      const result = page === 'tools' ? await api() : await api('/approvals');
      if (token !== requestToken) return;
      state.records = page === 'tools' ? result.tools : result.approvals;
      if (page === 'approvals') {
        const requested = state.records.find(item => item.id === requestedApproval);
        if (requested) {
          state.selected = requested.id;
          state.tab = requested.status === 'pending' ? 'pending' : 'handled';
        } else if (requestedApproval) {
          state.notice = '该审批已无法在当前工作区查看。';
        }
        requestedApproval = '';
        setCount(result.approvals);
      }
      chooseVisible();
    } catch (error) {
      if (token === requestToken && !state.problem) state.problem = error.message;
    } finally {
      if (token === requestToken) {
        state.busy = false;
        render();
      }
    }
  }

  function open(page) {
    Object.assign(state, { page, query: '', filter: '', tab: 'pending', selected: '', records: [],
      mutating: false, notice: '', problem: '' });
    root.scrollTop = 0;
    return load();
  }

  function table(columns, rows) {
    const titles = columns.map(([label, optional]) => `<th scope="col"${optional ? ' class="rag-optional"' : ''}>${label}</th>`).join('');
    return `<table class="rag-table tools-rows"><thead><tr>${titles}</tr></thead><tbody>${rows}</tbody></table>`;
  }

  function toolRows(records) {
    const rows = records.map(item => {
      const status = statusOf(item);
      const iconKind = ['weather', 'web_search'].includes(item.name) ? 'tool-remote' : item.permission === 'write' ? 'tool-write' : '';
      return `<tr${state.selected === item.name ? ' class="rag-selected"' : ''}>
        <td><div class="rag-file-name"><span class="rag-file-icon ${iconKind}" aria-hidden="true">${icons[item.name] ?? '工'}</span>
          <div><button type="button" class="personal-row-title" data-tools-action="select" data-record="${esc(item.name)}">${esc(item.label)}</button>
          <small class="rag-muted personal-row-note">${esc(item.source)}</small></div></div></td>
        <td class="rag-optional">${badge(item.permission, permissions[item.permission])}</td><td>${badge(status, toolStates[status])}</td>
        <td class="rag-optional">${action(item.configured ? '查看' : '配置', 'detail', 'rag-link', { id: item.name })}</td></tr>`;
    }).join('');
    return table([['工具'], ['权限', true], ['状态'], ['操作', true]], rows) + `<p class="rag-table-end">${records.length} 个工具</p>`;
  }

  function toolDetail(item) {
    const status = statusOf(item);
    const required = item.approval === 'always';
    const note = !item.configured ? '先确认联网范围，再启用此工具。'
      : !item.enabled ? '此工具已停用。'
      : required ? '每次调用都会先展示拟写入的内容，等你批准后才执行。' : '工具启用后，可按当前范围调用。';
    const inputList = item.parameters.map(parameter =>
      `<li><code>${esc(parameter.name)}</code><span>${esc(parameter.description)}${parameter.required ? '' : '（可选）'}</span></li>`).join('');
    const toggle = `<button type="button" class="personal-toggle" role="switch" aria-checked="${item.enabled}"
      aria-label="启用${esc(item.label)}" data-tools-action="toggle" ${state.mutating ? 'disabled' : ''}>
      <span aria-hidden="true"></span>${item.enabled ? '已启用' : '已停用'}</button>`;
    return `<div class="personal-detail-top"><h2>工具详情</h2>${badge(status, toolStates[status])}</div>
      <div><h3>${esc(item.label)}</h3><p class="rag-muted">${esc(item.description)}</p></div>
      <dl class="rag-facts">${facts([['工具标识', item.name], ['来源', item.source], ['权限', permissions[item.permission]],
        ['访问范围', item.scope], ['审批方式', required ? '逐次审批' : '无需逐次审批']])}</dl>
      ${item.name === 'weather' ? '<p class="rag-muted">天气数据来源 <a href="https://open-meteo.com/en/docs" rel="noopener noreferrer" target="_blank">Open-Meteo</a></p>' : ''}
      <p class="personal-section-label">输入参数</p><ul class="tools-args">${inputList}</ul>
      <p class="${item.configured ? 'rag-notice' : 'tools-note'}">${note}</p>
      <div class="rag-controls personal-detail-actions">${item.configured ? toggle : action('配置联网服务', 'configure', 'rag-primary', {disabled: state.mutating})}
      ${['weather', 'web_search'].includes(item.name) && item.configured ? action('查看联网范围', 'configure', 'rag-link', {disabled: state.mutating}) : ''}</div>`;
  }

  function traceLabel(status) {
    return { returned: '已获得结果', failed: '失败', pending: '待审批', approved: '已批准',
      rejected: '已拒绝', expired: '已过期', succeeded: '已完成' }[status] ?? '已记录';
  }

  function traceHtml(trace, title = '本轮工具步骤') {
    if (!trace?.length) return '';
    return `<div class="tools-chain"><h3>${title}</h3><ol>${trace.map((step, index) =>
      `<li><span class="tools-chain-step" aria-hidden="true">${index + 1}</span>
        <div><strong>${esc(step.label ?? step.name)}</strong><small class="rag-muted">${esc(step.summary)}</small></div>
        ${badge(step.status === 'returned' ? 'succeeded' : step.status, traceLabel(step.status))}</li>`).join('')}</ol></div>`;
  }

  function approvalRows(records) {
    const rows = records.map(item => `<tr${state.selected === item.id ? ' class="rag-selected"' : ''}>
      <td><button type="button" class="personal-row-title" data-tools-action="select" data-record="${esc(item.id)}">创建任务 · ${esc(item.parameters.title)}</button>
        <small class="rag-muted personal-row-note">${esc(item.target)}</small></td>
      <td class="rag-optional">${badge('write', permissions.write)}</td><td>${badge(item.status, approvalStates[item.status])}</td>
      <td class="rag-optional">${action('查看详情', 'detail', 'rag-link', {id: item.id})}</td></tr>`).join('');
    const item = current();
    const trace = item?.trace.map(step => {
      if (step.name !== item.tool || step.status !== 'pending' || item.status === 'pending') return step;
      const summary = { approved: item.task_id ? '任务已写入当前工作区。' : '已授权，等待执行回执。',
        rejected: '用户已拒绝此次写入。', expired: '本次授权已过期。' };
      return {...step, status: item.task_id ? 'succeeded' : item.status, summary: summary[item.status]};
    });
    return table([['操作'], ['权限', true], ['状态'], ['操作', true]], rows) + traceHtml(trace);
  }

  function approvalDetail(item) {
    const args = item.parameters;
    const status = item.status;
    const steps = args.steps?.length ? `<ul>${args.steps.map(step => `<li>${esc(step)}</li>`).join('')}</ul>` : '未设置';
    const expires = labelTime(item.expires);
    const notices = {
      pending: '审批只授权此次创建。目标或参数变更后需要重新确认。',
      approved: item.task_id ? '已取得任务创建回执。' : '已取得批准，正在等待执行结果。',
      rejected: '你已拒绝本次请求。',
      expired: '本次审批已经过期。可回到对话发起新请求。',
    };
    const controls = status === 'pending' ? action('批准一次', 'approve', 'rag-primary', {disabled: state.mutating}) +
      action('拒绝', 'reject', 'rag-danger', {disabled: state.mutating})
      : item.task_id ? action('查看已创建的任务', 'open-task', 'rag-primary') : '';
    return `<div class="personal-detail-top"><h2>审批详情</h2>${badge(status, approvalStates[status])}</div>
      <div><h3>创建任务「${esc(args.title)}」</h3><p class="rag-muted">目标为当前工作区任务列表。</p></div>
      ${item.question ? `<p class="personal-section-label">原始请求</p><p class="personal-quote">${esc(item.question)}</p>` : ''}
      <p class="personal-section-label">${status === 'pending' ? '将要写入的内容' : item.task_id ? '已写入的内容' : '请求写入的内容'}</p>
      <dl class="tools-payload">${facts([['目标', item.target], ['任务名', args.title], ['说明', args.description || '未填写'],
        ['优先级', priorities[args.priority] ?? args.priority], ['截止时间', args.due?.replace('T', ' ') || '未设置']])}
        <dt>子任务</dt><dd>${steps}</dd></dl>
      <p class="${status === 'rejected' ? 'rag-alert' : status === 'approved' ? 'rag-notice' : 'tools-note'}">${notices[status] ?? ''}
        ${status === 'pending' && expires ? `<br>有效至 ${esc(expires)}` : ''}</p>
      ${controls ? `<div class="rag-controls personal-detail-actions">${controls}</div>` : ''}`;
  }

  function controls() {
    const label = isTools() ? '搜索工具' : '搜索审批';
    const filters = Object.entries(permissions).map(([key, name]) =>
      `<option value="${key}"${key === state.filter ? ' selected' : ''}>${name}</option>`).join('');
    return `<div class="rag-toolbar"><h2>${isTools() ? '已注册工具' : '审批请求'}</h2><div class="rag-controls">
      <input id="tools-search" class="rag-input rag-search" type="search" autocomplete="off"
        aria-label="${label}" placeholder="${label}" value="${esc(state.query)}">
      ${isTools() ? `<select id="tools-filter" class="rag-input" aria-label="权限筛选"><option value="">全部权限</option>${filters}</select>` : ''}
      </div></div>`;
  }

  function renderResults() {
    const result = root.querySelector('#tools-results');
    const detail = root.querySelector('#tools-detail');
    const records = matches();
    chooseVisible(records);
    const selected = current();
    const noRecords = state.query.trim() || state.filter ? '没有符合条件的记录。'
      : isTools() ? '暂无可用工具。' : state.tab === 'pending' ? '暂无待审批请求。' : '暂无已处理审批。';
    result.innerHTML = state.busy ? '<p class="rag-empty" role="status">正在读取…</p>'
      : !records.length ? `<p class="rag-empty">${state.problem ? '暂时无法显示记录。' : noRecords}</p>`
      : isTools() ? toolRows(records) : approvalRows(records);
    detail.hidden = !selected || state.busy;
    detail.innerHTML = detail.hidden ? '' : isTools() ? toolDetail(selected) : approvalDetail(selected);
  }

  function render() {
    const tabs = [['pending', '待审批'], ['handled', '已处理']].map(([key, label]) =>
      `<button type="button" class="personal-tab" data-tools-action="tab" data-record="${key}"
        aria-pressed="${key === state.tab}">${label}</button>`).join('');
    const enabled = state.records.filter(item => statusOf(item) === 'enabled').length;
    const needsNetworkConfiguration = state.records.some(item => ['weather', 'web_search'].includes(item.name) && !item.configured);
    root.innerHTML = `<header class="rag-heading"><div><h1>${isTools() ? '工具中心' : '权限审批'}</h1><p class="rag-muted">
      ${isTools() ? '配置 Agent 可用的工具，查看调用范围和权限。' : '查看请求的操作与参数，再决定是否授权。'}</p></div>
      <div class="rag-controls">${action('刷新', 'refresh')}${isTools() ?
        (window.chatModelSettings?.features().controls && window.chatModelSettings.features().skills ? action('Skills 管理', 'skills', 'rag-primary') : '')
        : action('审批规则', 'rules')}</div></header>
      ${state.problem ? `<div class="rag-alert" role="alert">${esc(state.problem)} ${action('刷新', 'refresh', 'rag-link')}</div>` : ''}
      ${state.notice ? `<p class="rag-notice" role="status">${esc(state.notice)}</p>` : ''}
      ${isTools() && !state.busy ? `<div class="rag-panel tools-summary"><p class="rag-muted"><strong>${enabled} 个工具已启用</strong>
        ${needsNetworkConfiguration ? '联网工具需要先确认访问范围。' : ''}</p>${badge('write', '本机写入需审批')}</div>` : ''}
      <div class="tools-split${isTools() ? '' : ' approval-view'}"><section class="rag-panel" aria-label="${isTools() ? '工具列表' : '审批列表'}">
        ${controls()}${isTools() ? '' : `<div class="personal-tabs tools-tabs" aria-label="审批状态">${tabs}</div>`}<div id="tools-results"></div></section>
        <aside class="rag-panel rag-detail personal-detail tools-detail" id="tools-detail" aria-label="${isTools() ? '工具详情' : '审批详情'}" tabindex="-1" hidden></aside>
      </div>`;
    renderResults();
  }

  function modal({title, description, body, submitLabel, submit}) {
    dialog.innerHTML = `<h2 id="tools-modal-title">${esc(title)}</h2><p class="rag-muted">${esc(description)}</p>
      <form class="rag-form">${body}<p class="rag-alert" role="alert" hidden></p><div class="rag-controls rag-modal-actions">
        <button class="rag-button" type="button" data-tools-close>${submit ? '取消' : '关闭'}</button>
        ${submit ? `<button class="rag-button rag-primary" type="submit">${esc(submitLabel)}</button>` : ''}</div></form>`;
    dialog.showModal();
    const cancel = dialog.querySelector('[data-tools-close]');
    cancel.onclick = () => dialog.close();
    dialog.querySelector('form').onsubmit = async event => {
      event.preventDefault();
      if (!submit || state.mutating) return;
      const button = event.currentTarget.querySelector('button[type="submit"]');
      const alert = dialog.querySelector('.rag-alert');
      button.disabled = true;
      cancel.disabled = true;
      alert.hidden = true;
      state.mutating = true;
      try {
        await submit();
        dialog.close();
      } catch (failure) {
        alert.textContent = failure.message;
        alert.hidden = false;
      } finally {
        state.mutating = false;
        button.disabled = false;
        cancel.disabled = false;
        render();
        if (!dialog.open) root.querySelector('[data-tools-action="toggle"]')?.focus();
      }
    };
  }

  function configure(item) {
    modal({ title: '工具联网范围', description: `启用后，${item.label}会访问 ${item.source}。`,
      body: `<dl class="tools-payload">${facts([['服务', item.source], ['请求范围', item.scope]])}</dl>
        ${item.configured ? '' : '<label class="rag-field"><input type="checkbox" required>我确认上述联网范围</label>'}`,
      submitLabel: '确认联网范围',
      submit: item.configured ? null : async () => {
        const result = await api(`/${encodeURIComponent(item.name)}/configure`, 'POST', {confirmed: true, revision: item.revision});
        replaceRecord(result.tool);
        state.notice = `已保存联网范围。现在可以启用${item.label}。`;
      },
    });
  }

  function rules() {
    modal({ title: '审批规则', description: 'Agent 调用工具时会检查工具开关、参数和权限。',
      body: `<dl class="tools-payload">${facts([['只读', '计算器在本地运行，天气按已确认的范围联网。'],
        ['可写', '创建任务逐次审批，审批与本次目标及参数绑定。'], ['敏感', '本阶段没有启用敏感工具。']])}</dl>`,
    });
  }

  function replaceRecord(item) {
    const key = keyOf(item);
    state.records = state.records.map(record => keyOf(record) === key ? item : record);
  }

  async function mutate(key) {
    const item = current();
    if (state.mutating || !item) return;
    const token = requestToken;
    state.mutating = true;
    state.problem = '';
    state.notice = '';
    render();
    try {
      if (key === 'toggle') {
        const result = await api(`/${encodeURIComponent(item.name)}`, 'PATCH', {enabled: !item.enabled, revision: item.revision});
        if (token !== requestToken) return;
        replaceRecord(result.tool);
        state.notice = `「${result.tool.label}」${toolStates[statusOf(result.tool)]}。`;
      } else {
        const result = await api(`/approvals/${encodeURIComponent(item.id)}/decision`, 'POST', {decision: key});
        if (token !== requestToken) {
          updateCount();
          return;
        }
        replaceRecord(result.approval);
        setCount(state.records);
        state.tab = result.approval.status === 'pending' ? 'pending' : 'handled';
        state.notice = result.approval.task_id ? '本次操作已获批准，任务已创建。'
          : key === 'reject' ? '已拒绝本次操作。' : '已记录本次审批。';
      }
    } catch (error) {
      if (token !== requestToken) return;
      state.problem = error.message;
      state.mutating = false;
      await load({preserveProblem: true});
    } finally {
      if (token === requestToken) {
        state.mutating = false;
        render();
        const focus = key === 'toggle' ? root.querySelector('[data-tools-action="toggle"]') : root.querySelector('#tools-detail');
        focus?.focus({preventScroll: true});
      }
    }
  }

  root.addEventListener('click', event => {
    const button = event.target.closest('button[data-tools-action]');
    if (!button || state.mutating) return;
    const { toolsAction: key, record } = button.dataset;
    if (key === 'select' || key === 'detail') {
      state.selected = record;
      renderResults();
      const detail = root.querySelector('#tools-detail');
      detail.focus({preventScroll: true});
      detail.scrollIntoView({block: 'nearest'});
    } else if (key === 'tab') {
      state.tab = record;
      state.notice = '';
      render();
      root.querySelector(`[data-tools-action="tab"][data-record="${state.tab}"]`)?.focus();
    } else if (key === 'refresh') {
      state.notice = '';
      load();
    } else if (key === 'rules') {
      rules();
    } else if (key === 'skills') {
      window.skillsUI?.open();
    } else if (key === 'configure') {
      configure(current());
    } else if (key === 'open-task') {
      window.personalUI?.openTask(current()?.task_id);
    } else if (['toggle', 'approve', 'reject'].includes(key)) {
      mutate(key);
    }
  });

  root.addEventListener('input', event => {
    if (event.target.id !== 'tools-search') return;
    state.query = event.target.value;
    renderResults();
  });
  root.addEventListener('change', event => {
    if (event.target.id !== 'tools-filter') return;
    state.filter = event.target.value;
    renderResults();
  });
  dialog.addEventListener('cancel', event => {
    if (state.mutating) event.preventDefault();
  });

  function showApproval(id) {
    requestedApproval = id;
    window.workspaceNavigation.select('approvals');
  }

  function renderTrace(trace) {
    const details = element('details', 'tools-chat-trace');
    details.append(element('summary', '', '查看工具步骤'));
    if (trace?.length) details.insertAdjacentHTML('beforeend', traceHtml(trace));
    return details;
  }

  window.toolsUI = { open, showApproval, updateCount, renderTrace };
  updateCount();
  window.setInterval(updateCount, 20_000);
})();
