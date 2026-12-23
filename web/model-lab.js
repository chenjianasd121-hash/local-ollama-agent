(() => {
  'use strict';
  const root = document.querySelector('#model-lab');
  const state = {page:'models', data:null, report:null, error:'', query:'', selected:'', filter:'all', test:''};
  let generation = 0;
  const metrics = ['全部','中文问答','指令遵循','结构化输出','知识问答','工具调用','响应耗时'];
  const esc = value => String(value ?? '—').replace(/[&<>"']/g, char =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const badge = (label,tone) => '<span class="rag-badge tools-badge" data-state="' + esc(tone) + '">' + esc(label) + '</span>';
  const facts = entries => '<dl class="rag-facts">' + entries.map(([label,value]) =>
    '<dt>' + esc(label) + '</dt><dd>' + esc(value) + '</dd>').join('') + '</dl>';
  const button = (label,action,id = '',style = '') => '<button type="button" class="rag-button ' + style +
    '" data-lab-action="' + action + '" data-id="' + esc(id) + '">' + esc(label) + '</button>';
  const size = value => Number.isFinite(value) ? (value/1e9).toFixed(2) + ' GB' : '—';
  const memory = value => Number.isFinite(value) ? value.toLocaleString('zh-CN') + ' MiB' : '—';

  async function json(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error('模型工作区暂不可用。');
    return response.json();
  }

  async function open(page) {
    const version = ++generation;
    Object.assign(state,{page, error:'', data:null, report:null});
    render();
    try {
      const [data,payload] = await Promise.all([json('/api/model-lab'),json('/api/model-lab/report')]);
      if (version !== generation) return;
      Object.assign(state,{data,report:payload.report});
    } catch (error) {
      if (version !== generation) return;
      state.error = error.message;
    }
    render();
  }

  function render(cursor) {
    const inventory = state.page === 'models';
    const header = inventory ? ['模型管理','查看本机模型来源、推理配置和微调产物。'] :
      ['评测中心','核对原模型与微调候选的真实结果。'];
    root.innerHTML = '<header class="rag-heading"><div><h1>' + header[0] + '</h1><p class="rag-muted">' + header[1] +
      '</p></div>' + button('刷新','refresh') + '</header>' +
      (state.error ? '<p class="rag-alert" role="alert">' + esc(state.error) + '</p>' :
        state.data ? inventory ? models() : evaluations() : '<p class="rag-muted" role="status">正在读取本机记录…</p>');
    if (Number.isInteger(cursor)) {
      const input = root.querySelector('#lab-search');
      input.focus();
      input.setSelectionRange(cursor,cursor);
    }
  }

  function models() {
    const {data,report} = state;
    const query = state.query.trim().toLowerCase();
    const list = data.models.filter(item => (state.filter === 'all' || item.kind === state.filter) &&
      (item.name + ' ' + (item.label ?? '')).toLowerCase().includes(query));
    const selected = list.find(item => item.name === state.selected) || list[0];
    if (selected) state.selected = selected.name;
    const gpu = data.gpu;
    const tabs = Object.entries({all:'全部',local:'推理',embedding:'嵌入'}).map(([id,label]) =>
      '<button class="personal-tab" data-lab-action="filter" data-id="' + id + '" aria-pressed="' +
      (state.filter===id) + '" type="button">' + label + '</button>').join('');
    const rows = list.map(item => '<tr' + (item === selected ? ' class="rag-selected"' : '') + '><td>' +
      '<button class="personal-row-title" data-lab-action="model" data-id="' + esc(item.name) + '" type="button">' + esc(item.label ?? item.name) +
      '</button><small class="rag-muted">' + (item.kind === 'embedding' ? '嵌入 · 知识库索引' : '本机推理') +
      '</small></td><td>' + esc(item.quantization) + '</td><td class="lab-size">' + size(item.bytes) + '</td></tr>').join('');
    return '<section class="rag-panel lab-summary" aria-label="本机环境"><div><h2>' + esc(gpu?.name ?? '显卡信息暂不可用') +
      '</h2><p class="rag-muted">' + (data.ollama ? 'Ollama ' + esc(data.ollama) : 'Ollama 未连接') +
      '</p></div><div><strong>' + (gpu ? memory(gpu.free_mib) + ' / ' + memory(gpu.total_mib) : '—') +
      '</strong><p class="rag-muted">当前可用显存 / 专用显存</p></div>' + status(report) + '</section>' +
      chatModelControls() +
      '<div class="lab-split ' + (selected ? 'lab-two' : '') + '"><section class="rag-panel" aria-label="本机模型">' +
      '<div class="rag-toolbar"><h2>本机模型</h2><input id="lab-search" class="rag-input rag-search" type="search" aria-label="搜索模型" placeholder="搜索模型" value="' +
      esc(state.query) + '"></div><div class="personal-tabs lab-tabs">' + tabs + '</div>' +
      (rows ? '<table class="rag-table lab-table"><thead><tr><th>模型标签</th><th>量化</th><th class="lab-size">标签大小</th></tr></thead><tbody>' +
      rows + '</tbody></table>' : '<p class="rag-empty">' + (data.status==='offline' ? 'Ollama 未连接。' : '没有匹配的本机模型。') + '</p>') +
      '</section>' + (selected ? modelDetail(selected,data.default) : '') + '</div>' +
      '<section class="rag-panel lab-summary lab-adapter" aria-label="微调适配器"><div><h2>微调适配器</h2><p class="rag-muted">' +
      (report.status === 'verified' ? '已完成本地训练和同条件评测。' : '候选训练与评测状态由本机记录提供。') +
      '</p></div>' + button('查看实测记录','evaluation','','rag-primary') + '</section>';
  }

  function chatModelControls() {
    if (!window.chatModelSettings?.features().controls) return '';
    const current = window.chatModelSettings.read();
    const options = (items, value) => items.map(item => '<option value="' + esc(item.name) + '"' +
      (item.name === value ? ' selected' : '') + '>' + esc(item.label ?? item.name) + '</option>').join('');
    const installed = current.installed;
    const alternate = installed.filter(item => item.name !== current.primary);
    return '<div class="lab-split lab-two lab-chat-settings">' +
      '<section class="rag-panel rag-detail lab-card" aria-label="普通聊天模型"><h2>普通聊天的备用模型</h2>' +
      '<p class="rag-muted">首选模型失败时尝试一次备用模型。每轮回复会标明实际使用的模型。</p>' +
      (installed.length ? '<label class="rag-field">首选模型<select class="rag-input" id="lab-primary-model"' +
        (current.busy ? ' disabled' : '') + '>' + options(installed, current.primary) + '</select></label>' +
        '<label class="rag-field">备用模型<select class="rag-input" id="lab-fallback-model"><option value="">不使用备用模型</option>' +
        options(alternate, current.fallback) + '</select></label>'
        : '<p class="rag-empty">暂时没有可选择的本机聊天模型。</p>') +
      '</section><section class="rag-panel rag-detail lab-card" aria-label="生成状态"><h2>生成状态</h2>' +
      '<label class="rag-controls"><input type="checkbox" id="lab-stream-output"' + (current.stream ? ' checked' : '') +
      '>普通聊天流式输出</label>' +
      '<p class="rag-muted">本机 Ollama 的纯文本回复会逐段显示。生成时可停止，原提问会留在输入框。' +
      '图片、知识问答和优化版沿用整段返回。</p></section></div>';
  }

  function modelDetail(model,defaultModel) {
    const active = model.name === defaultModel || model.name === defaultModel + ':latest';
    return '<aside class="rag-panel rag-detail lab-card" aria-label="模型详情"><div class="lab-head"><h2>模型详情</h2>' +
      badge(active ? '当前默认' : '已安装','enabled') + '</div><h3>' + esc(model.name) + '</h3>' +
      facts([['运行环境',model.engine ?? 'Ollama'],['来源',model.parent || model.family],['文件格式',model.format],
        ...(model.vision ? [['输入','文字与图片']] : []),
        ['量化',model.quantization],['标签大小',size(model.bytes)]]) +
      (model.parent ? '<p class="rag-notice">基于 ' + esc(model.parent) + ' 配置的本地标签。</p>' : '') + '</aside>';
  }

  function status(report) {
    if (report.status === 'verified') return badge('真实评测已完成','enabled');
    if (report.first_step) return badge('首步已验证','pending');
    if (report.status === 'blocked') return badge('训练未完成','failed');
    if (report.status === 'unavailable') return badge('记录暂不可读取','failed');
    return badge('未执行','pending');
  }

  function evaluations() {
    const report = state.report;
    const evaluation = report.evaluation;
    const ready = report.status === 'verified' && evaluation;
    const gate = report.first_step;
    const cases = report.cases ?? [];
    const current = cases.find(item => item.id === state.test) || cases[0];
    const rows = metrics.map(name => {
      const score = evaluation?.scores?.[name];
      const values = name === '响应耗时' && ready ? [evaluation.baseline_median_ms,evaluation.adapted_median_ms].map(
        number => number.toFixed(0) + ' ms') : score ? [score.baseline + ' / ' + score.cases,score.adapted + ' / ' + score.cases] : ['—','—'];
      const label = name === '全部' ? '总通过数' : name === '响应耗时' ? '响应耗时（中位数）' : name;
      return '<tr><td>' + esc(label) + '</td><td>' + esc(values[0]) + '</td><td>' + esc(values[1]) + '</td></tr>';
    }).join('');
    return '<section class="rag-panel lab-comparison"><div class="lab-head"><h2>模型对照</h2>' + status(report) +
      '</div><div class="lab-pair"><div><span class="rag-muted">基线</span><strong>' + esc(report.model ?? 'Qwen3.5-4B') +
      '</strong><small class="rag-muted">同一基础权重 · 关闭适配器</small></div><div><span class="rag-muted">候选</span><strong>' +
      (ready ? '已训练的 QLoRA 适配器' : '等待可评测适配器') +
      '</strong><small class="rag-muted">相同测试集、量化与生成配置</small></div></div>' +
      (report.reason ? '<p class="rag-alert">' + esc(report.reason) + '</p>' : '') +
      '</section><div class="lab-split lab-two"><section class="rag-panel lab-score" aria-label="分项结果"><div class="rag-toolbar"><h2>分项结果</h2></div>' +
      '<table class="rag-table lab-table"><thead><tr><th>指标</th><th>基线</th><th>候选</th></tr></thead><tbody>' + rows + '</tbody></table>' +
      (gate ? '<div class="lab-proof"><strong>首个 QLoRA 训练步</strong>' +
      facts([['Loss',gate.loss],['峰值已分配',memory(gate.peak_allocated_mib)],['峰值已保留',memory(gate.peak_reserved_mib)],
        ['优化步总数',report.training?.steps],['模型提交',report.revision?.slice(0,12)]]) + '</div>' : '') +
      '</section><aside class="rag-panel rag-detail lab-card" aria-label="逐题对比"><h2>逐题对比</h2>' +
      (current ? caseDetail(current,cases) : '<p class="rag-muted">完成同条件评测后可查看每道题的原回答、耗时和判定。</p>') + '</aside></div>';
  }

  function caseDetail(current,cases) {
    const options = cases.map(item => '<option' + (current.id === item.id ? ' selected' : '') +
      ' value="' + esc(item.id) + '">' + esc(item.id + ' · ' + item.group) + '</option>').join('');
    return '<label class="rag-field">评测用例<select class="rag-input" id="lab-case">' + options +
      '</select></label><p class="personal-quote">' + esc(current.prompt) + '</p>' +
      ['baseline','adapted'].map((mode,i) => '<div class="lab-answer"><div class="lab-head"><strong>' +
      (i ? '候选实测' : '基线实测') + '</strong>' + badge(current[mode].passed ? '通过' : '未通过',current[mode].passed ? 'enabled' : 'failed') +
      '</div><p>' + esc(current[mode].output) + '</p><small class="rag-muted">' +
      esc(current[mode].elapsed_ms) + ' ms</small></div>').join('');
  }

  root.addEventListener('input', event => {
    if (event.target.id === 'lab-search') { state.query = event.target.value; render(event.target.selectionStart); }
  });
  root.addEventListener('change', event => {
    if (event.target.id === 'lab-case') { state.test = event.target.value; render(); root.querySelector('#lab-case').focus(); }
    const key = { 'lab-primary-model': 'primary', 'lab-fallback-model': 'fallback', 'lab-stream-output': 'stream' }[event.target.id];
    if (key && window.chatModelSettings) {
      window.chatModelSettings.change(key, key === 'stream' ? event.target.checked : event.target.value);
      render();
      root.querySelector('#' + event.target.id)?.focus();
    }
  });
  root.addEventListener('click', event => {
    const control = event.target.closest('[data-lab-action]');
    if (!control) return;
    const {labAction,id} = control.dataset;
    if (labAction === 'refresh') open(state.page);
    if (labAction === 'model') { state.selected = id; render(); }
    if (labAction === 'filter') { state.filter = id; render(); }
    if (labAction === 'evaluation') window.workspaceNavigation.select('evaluation');
  });
  window.modelLabUI = {open};
})();
