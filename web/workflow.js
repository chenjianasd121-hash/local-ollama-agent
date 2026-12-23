(() => {
  'use strict';
  const root = document.querySelector('#workflow-workspace');
  const dialog = document.querySelector('#workflow-modal');
  const logView = document.querySelector('#automation-workspace');
  const names = { queued: '排队中', running: '执行中', paused: '已暂停', waiting_input: '等你确认引用', held: '正在连接',
    succeeded: '已完成', failed: '失败', cancelled: '已取消' };
  const steps = { retrieve: '检索', calculate: '计算', review: '自适应复核', report: '生成报告' };
  const errors = { workflow_invalid_result: '检索结果或算式未通过校验。',
    workflow_insufficient_evidence: '当前范围没有可核验的数值证据。',
    workflow_ambiguous_value: '引文包含多个不同数值，请收窄问题。',
    workflow_quantity_missing: '当前范围内没有找到可核验、带单位的数值。',
    workflow_unit_mismatch: '原文计量周期与计算请求不一致。',
    workflow_scope_too_broad: '命中了过多可能的数值，请缩小查询范围。',
    workflow_sources_changed: '来源已更新或失效，恢复后会重新检索。',
    workflow_review_needed: '模型复核发现疑义，请确认问题和证据。',
    workflow_unavailable: '本机工作流暂不可用。', model_busy: '本机模型正在处理另一项请求。',
    model_unavailable: '所选本机模型不可用。', tool_disabled: '所需工具已停用。', skill_disabled: '所选 Skill 已停用。' };
  let records = [], selected = '', current = null, problem = '', loaded = false;
  let revision = 0, mutating = false, polling = false, creating = false;
  const text = (value, className = 'rag-muted') => element('p', className, value);
  const action = (label, handler, style = '') => {
    const node = element('button', `rag-button ${style}`.trim(), label);
    node.type = 'button';
    node.addEventListener('click', handler);
    return node;
  };

  async function api(path = '', { method = 'GET', body } = {}) {
    const headers = { 'X-Local-Profile': profile.id };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '工作流请求失败。');
    return result;
  }

  async function load(showLoading = false) {
    const seq = ++revision;
    if (showLoading) {
      loaded = false;
      problem = '';
      render();
    }
    try {
      const { workflows } = await api('/api/workflows');
      if (seq !== revision || root.hidden) return;
      const target = workflows.some(item => item.id === selected) ? selected : workflows[0]?.id ?? '';
      const detail = target ? (await api(`/api/workflows/${target}`)).workflow : null;
      if (seq !== revision || root.hidden) return;
      const changed = !loaded || problem || JSON.stringify(detail) !== JSON.stringify(current) ||
        JSON.stringify(records) !== JSON.stringify(workflows);
      [records, selected, current, problem, loaded] = [workflows, target, detail, '', true];
      if (changed) render();
    } catch (failure) {
      if (seq === revision && !root.hidden) {
        problem = failure.message;
        render();
      }
    }
  }

  function render() {
    if (root.hidden) return;
    const header = element('header', 'rag-heading');
    const heading = element('div');
    heading.append(element('h1', '', '知识工作流'), text('从知识库取证，完成计算并生成可下载的报告。'));
    const buttons = element('div', 'rag-controls');
    const create = action('创建知识报告', createForm, 'rag-primary');
    create.disabled = mutating;
    buttons.append(action('返回执行日志', () => window.workspaceNavigation.select('runs')),
      action('刷新', () => load(true)), create);
    header.append(heading, buttons);
    root.replaceChildren(header);
    if (problem) root.append(text(problem, 'rag-alert'));
    if (!loaded) {
      if (!problem) root.append(text('正在读取工作流…'));
      return;
    }
    const layout = element('div', 'lab-split lab-two studio-workflow-layout');
    const list = element('section', 'rag-panel rag-detail lab-card');
    list.setAttribute('aria-label', '工作流记录');
    list.append(element('h2', '', '工作流记录'));
    if (!records.length) list.append(text('暂无知识工作流。创建报告时可选择立即执行或先暂停。', 'rag-empty'));
    for (const row of records) {
      const group = element('div', 'rag-toolbar studio-row');
      const title = action(row.title, async () => {
        selected = row.id;
        await load();
        root.querySelector('#workflow-detail')?.focus();
      }, 'rag-link');
      if (row.id === selected) title.setAttribute('aria-current', 'true');
      group.append(title, text(namesFor(row)));
      list.append(group);
    }
    layout.append(list);
    if (current) layout.append(detail(current));
    root.append(layout);
  }

  function namesFor(row) {
    return { pause: '正在暂停', cancel: '正在取消' }[row.command] ?? names[row.state] ?? row.state;
  }

  function detail(row) {
    const panel = element('section', 'rag-panel rag-detail lab-card');
    panel.id = 'workflow-detail';
    panel.tabIndex = -1;
    panel.setAttribute('aria-label', '工作流执行详情');
    const status = element('span', 'tool-chip studio-status', namesFor(row));
    status.id = 'workflow-status';
    panel.append(element('h2', '', row.title), status);
    const explanation = row.output.last_failure;
    if (row.error) panel.append(text(errors[row.error] || row.error, 'rag-alert'));
    const list = element('ol', 'trace-events');
    for (const [index, step] of row.steps.entries()) {
      const data = row.output[step.kind];
      const state = step.complete ? '已完成' : index === row.cursor && row.state === 'running' ? '执行中' : '待执行';
      const item = element('li', 'rag-evidence');
      item.append(element('strong', '', `${steps[step.kind]} · ${state}`));
      if (step.kind === 'retrieve' && data) {
        item.append(text(data.answer));
        for (const source of data.sources ?? []) {
          item.append(text(`${source.name} · ${source.location} · 版本 ${source.version}`));
        }
      }
      if (step.kind === 'calculate' && data) item.append(text(data.display ?? `${data.expression} = ${data.result_text}`));
      if (data?.trace_id) item.append(action('查看执行详情', () => window.knowledgeUI?.showTrace(data.trace_id), 'rag-link'));
      list.append(item);
    }
    panel.append(list);
    if (row.state === 'waiting_input') panel.append(choicesPanel(row, () => load()));
    if (explanation?.trace_id) panel.append(action('查看失败追踪', () => window.knowledgeUI?.showTrace(explanation.trace_id), 'rag-link'));
    const controls = element('div', 'rag-controls');
    const command = (label, key) => {
      const button = action(label, () => mutate(row.id, key));
      button.disabled = mutating || Boolean(row.command);
      controls.append(button);
    };
    if (['queued', 'running'].includes(row.state)) command('暂停工作流', 'pause');
    if (row.state === 'paused') command('恢复工作流', 'resume');
    if (row.state === 'failed') command('重试工作流', 'resume');
    if (['queued', 'running', 'paused', 'waiting_input'].includes(row.state)) command('取消工作流', 'cancel');
    for (const file of row.artifacts) {
      const button = action(file.format === 'pdf' ? '下载 PDF' : '下载 Word', async () => {
        button.disabled = true;
        try {
          await downloadLocalArtifact(`/api/workflows/${row.id}/artifacts/${file.id}`, file.filename);
        } catch (failure) {
          problem = failure.message;
          render();
        } finally { button.disabled = false; }
      });
      controls.append(button);
    }
    panel.append(controls);
    return panel;
  }

  function choicesPanel(row, onSelected) {
    const box = element('div', 'workflow-choices');
    box.append(text('我找到了不一致的证据。请确认本次按哪条原文计算。', 'rag-notice'));
    for (const fact of row.output?.conflict?.choices ?? []) {
      const item = element('div', 'rag-evidence');
      const unit = fact.unit + (fact.basis ? '/' + fact.basis : '');
      const pick = action(`采用 ${fact.value} ${unit}`, async () => {
        const buttons = [...box.querySelectorAll('button')];
        for (const button of buttons) button.disabled = true;
        try {
          await api(`/api/workflows/${row.id}/evidence`, {method: 'POST', body: {choice_id: fact.choice_id}});
          await onSelected();
        } catch (failure) {
          item.append(text(failure.message, 'rag-alert'));
          for (const button of buttons) button.disabled = false;
        }
      });
      item.append(text(fact.quote, 'rag-quote'), text(`${fact.source.name} · ${fact.source.location} · 版本 ${fact.source.version}`), pick);
      box.append(item);
    }
    return box;
  }

  function chatCard(id) {
    const card = element('section', 'rag-panel workflow-chat-card');
    card.dataset.workflow = id;
    card.setAttribute('aria-label', '本轮知识工作流');
    card.append(text('正在读取本轮工作流…'));
    let showing = '';
    let reading = false;
    let timer;
    async function refresh() {
      if (reading || !card.isConnected) return;
      clearTimeout(timer);
      reading = true;
      try {
        const {workflow: row} = await api(`/api/workflows/${id}`);
        if (!card.isConnected) return;
        const signature = JSON.stringify(row);
        if (signature !== showing) {
          showing = signature;
          const heading = element('div', 'rag-toolbar');
          heading.append(element('strong', '', '知识工作流'), element('span', 'tool-chip', namesFor(row)));
          card.replaceChildren(heading);
          if (row.state === 'waiting_input') card.append(choicesPanel(row, refresh));
          if (row.error) card.append(text(errors[row.error] ?? row.error, 'rag-alert'));
          const quantity = row.output?.retrieve?.quantity;
          if (quantity) {
            card.append(text(`原文「${quantity.quote}」`, 'rag-quote'),
              text(`${quantity.source.name} · ${quantity.source.location} · 版本 ${quantity.source.version}`));
          }
          if (row.output?.calculate?.display) card.append(element('strong', 'workflow-calculation', row.output.calculate.display));
          const controls = element('div', 'rag-controls');
          for (const file of row.artifacts) {
            const label = file.format === 'pdf' ? '下载 PDF' : '下载 Word';
            controls.append(action(label, async () => {
              try {
                await downloadLocalArtifact(`/api/workflows/${id}/artifacts/${file.id}`, file.filename);
              } catch (failure) { card.append(text(failure.message, 'rag-alert')); }
            }));
          }
          if (row.output?.report?.trace_id) controls.append(action('查看报告执行详情',
            () => window.knowledgeUI?.showTrace(row.output.report.trace_id), 'rag-link'));
          card.append(controls);
        }
        if (['queued', 'running', 'held'].includes(row.state)) timer = setTimeout(refresh, 550);
      } catch (failure) {
        showing = '';
        if (card.isConnected) card.replaceChildren(text(failure.message, 'rag-alert'), action('重试加载', refresh));
      } finally {
        reading = false;
      }
    }
    setTimeout(refresh, 0);
    return card;
  }
  async function mutate(id, key) {
    if (mutating) return;
    mutating = true;
    ++revision;
    render();
    try {
      await api(`/api/workflows/${id}/actions`, {method: 'POST', body: {action: key}});
      await load();
    } catch (failure) {
      problem = failure.message;
    } finally {
      mutating = false;
      render();
    }
  }

  function field(label, control, name) {
    const node = element('label', 'rag-field', label);
    control.name = name;
    control.classList.add('rag-input');
    node.append(control);
    return node;
  }

  function selectable(entries) {
    const select = element('select');
    for (const [value, label] of entries) select.append(new Option(label, value));
    return select;
  }

  async function createForm() {
    const heading = element('h2', '', '创建知识报告');
    heading.id = 'workflow-modal-title';
    const body = element('div');
    body.append(text('正在读取当前工作区的知识库…'));
    const close = action('关闭', () => dialog.close());
    dialog.replaceChildren(heading, body, close);
    dialog.showModal();
    try {
      const [{ libraries }, { skills }] = await Promise.all([
        api('/api/v1/libraries'),
        window.chatModelSettings.features().skills ? api('/api/skills') : Promise.resolve({skills: []}),
      ]);
      if (!dialog.open) return;
      const visible = libraries.filter(item => !item.archived);
      if (!visible.length) {
        body.replaceChildren(text('暂无可用知识库。请先创建知识库并索引资料。', 'rag-empty'));
        return;
      }
      const form = element('form', 'rag-form');
      const title = element('input');
      title.required = true;
      title.maxLength = 80;
      const question = element('textarea');
      question.required = true;
      question.maxLength = 1000;
      question.rows = 2;
      const expression = element('input');
      expression.required = true;
      expression.maxLength = 130;
      expression.placeholder = '$value * 5';
      const submit = element('button', 'rag-button rag-primary', '创建工作流');
      submit.type = 'submit';
      const alert = text('', 'rag-alert');
      alert.hidden = true;
      alert.setAttribute('role', 'alert');
      const footer = element('div', 'rag-controls');
      footer.append(submit);
      form.append(field('报告标题', title, 'title'), field('查证问题', question, 'question'),
        field('知识库范围', selectable(visible.map(item => [item.id, item.name])), 'library'),
        field('算式', expression, 'expression'), text('$value 代表引用中核实的一个数值。'),
        field('报告格式', selectable([['both', 'PDF 和 Word'], ['pdf', 'PDF'], ['docx', 'Word']]), 'format'),
        field('运行方式', selectable([['fixed', '固定流程'], ['adaptive', '自适应复核']]), 'mode'),
        field('Skill', selectable([['', '不使用 Skill'], ...skills.filter(item => item.enabled && item.applies_to === 'knowledge_report')
          .map(item => [item.id, item.title])]), 'skill'),
        field('创建后的状态', selectable([['run', '立即执行'], ['pause', '先暂停']]), 'start'), alert, footer);
      body.replaceChildren(form);
      title.focus();
      let fingerprint = '', key = '';
      form.addEventListener('submit', async event => {
        event.preventDefault();
        if (submit.disabled) return;
        const values = Object.fromEntries(new FormData(form));
        const payload = {title: values.title.trim(), question: values.question.trim().replace(/\s*\r?\n\s*/g, ' '),
          scope: {library_id: values.library},
          expression: values.expression.trim(), format: values.format, mode: values.mode, start_paused: values.start === 'pause'};
        if (values.skill) payload.skill = values.skill;
        const serialized = JSON.stringify(payload);
        if (serialized !== fingerprint) {
          key = crypto.randomUUID();
          fingerprint = serialized;
        }
        submit.disabled = true;
        creating = true;
        close.disabled = true;
        alert.hidden = true;
        try {
          const { workflow } = await api('/api/workflows', {method: 'POST', body: {...payload, request_id: key}});
          selected = workflow.id;
          if (dialog.open) dialog.close();
          await load();
          root.querySelector('#workflow-detail')?.focus();
        } catch (failure) {
          alert.textContent = failure.message;
          alert.hidden = false;
        } finally {
          creating = false;
          submit.disabled = false;
          close.disabled = false;
        }
      });
    } catch (failure) {
      if (dialog.open) body.replaceChildren(text(failure.message, 'rag-alert'));
    }
  }

  window.workflowUI = {
    chatCard,
    open() { logView.hidden = true; root.hidden = false; load(true); },
    close() { ++revision; root.hidden = true; if (dialog.open) dialog.close(); },
  };
  dialog.addEventListener('cancel', event => { if (creating) event.preventDefault(); });
  window.setInterval(async () => {
    if (root.hidden || document.hidden || mutating || polling || dialog.open ||
        !records.some(item => item.state === 'queued' || item.state === 'running')) return;
    polling = true;
    try { await load(); } finally { polling = false; }
  }, 650);
})();
