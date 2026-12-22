(() => {
  'use strict';

  const root = document.querySelector('#personal-workspace');
  const dialog = document.querySelector('#personal-modal');
  const categories = { preference: '用户偏好', project: '项目知识', task: '历史任务' };
  const memoryStates = { active: '生效', candidate: '待确认', disabled: '已停用', expired: '已过期' };
  const taskStates = { pending: '待处理', running: '进行中', failed: '失败', done: '已完成' };
  const priorities = { high: '高', normal: '普通', low: '低' };
  const eventLabels = { created: '创建', edited: '编辑', start: '开始', step: '子任务更新', complete: '完成', fail: '失败', recover: '恢复' };
  const state = { page: 'memory', query: '', filter: '', category: '', priority: '', selected: '',
    records: [], settings: null, taskDetail: null, notice: '', problem: '', loading: false };
  let loadToken = 0;
  let detailToken = 0;
  let requestedTask = '';

  const esc = value => String(value ?? '').replace(/[&<>"']/g, char =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const localTime = value => value ? new Date(value * 1000).toLocaleString('zh-CN', {hour12: false}) : '—';
  const due = value => value ? value.replace('T', ' ') : '未设置';
  const opt = (values, selected) => values.map(([key, title]) =>
    `<option value="${esc(key)}"${key === selected ? ' selected' : ''}>${esc(title)}</option>`).join('');
  const action = (text, key, style = '') => `<button type="button" class="rag-button ${style}" data-personal-action="${key}">${esc(text)}</button>`;
  const badge = (status, label) => `<span class="rag-badge personal-badge" data-state="${esc(status)}">${esc(label)}</span>`;
  const isMemory = () => state.page === 'memory';
  const current = () => state.records.find(item => item.id === state.selected);

  async function api(path, method = 'GET', body) {
    const response = await fetch(`/api/v1/personal/${path}`, {
      method, headers: {'X-Local-Profile': profile.id, ...(body === undefined ? {} : {'Content-Type': 'application/json'})},
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '本机请求失败，请稍后重试。');
    return result;
  }

  async function open(page) {
    if (state.page !== page) {
      Object.assign(state, { page, query: '', filter: '', category: '', priority: '', selected: '', records: [],
        taskDetail: null, notice: '', problem: '' });
    }
    if (page === 'tasks' && requestedTask) {
      Object.assign(state, { query: '', filter: '', priority: '' });
      state.selected = requestedTask;
      requestedTask = '';
    }
    await load();
  }

  async function load() {
    const token = ++loadToken;
    ++detailToken;
    state.loading = true;
    state.problem = '';
    render();
    try {
      const response = await api(isMemory() ? 'memories' : 'tasks');
      if (token !== loadToken) return;
      state.records = response.memories ?? response.tasks;
      if (isMemory()) state.settings = response.settings;
      chooseVisible();
    } catch (error) {
      if (token === loadToken) state.problem = error.message;
    } finally {
      if (token === loadToken) {
        state.loading = false;
        render();
        loadDetail();
      }
    }
  }

  function matches() {
    const query = state.query.trim().toLocaleLowerCase();
    return state.records.filter(item => (!state.filter || item.state === state.filter) &&
      (isMemory() ? !state.category || item.category === state.category : !state.priority || item.priority === state.priority) &&
      `${item.title} ${isMemory() ? item.content : item.description}`.toLocaleLowerCase().includes(query));
  }

  function chooseVisible() {
    const records = matches();
    if (!records.some(item => item.id === state.selected)) state.selected = records[0]?.id ?? '';
  }

  async function loadDetail() {
    if (isMemory() || state.loading || state.problem || !state.selected) return;
    const token = ++detailToken;
    const item = current();
    if (state.taskDetail?.id === item.id && state.taskDetail.version === item.version) return;
    const id = item.id;
    try {
      const result = await api(`tasks/${id}`);
      if (token !== detailToken || state.selected !== id || isMemory()) return;
      state.taskDetail = result.task;
      state.records = state.records.map(task => task.id === id ? result.task : task);
      refresh();
    } catch (error) {
      if (token === detailToken && state.selected === id && !isMemory()) {
        const detail = root.querySelector('#personal-details');
        detail?.insertAdjacentHTML('afterbegin', `<p class="rag-alert" role="alert">${esc(error.message)}</p>`);
      }
    }
  }

  function controls() {
    const states = isMemory() ? memoryStates : taskStates;
    const title = isMemory() ? '搜索记忆' : '搜索任务';
    const categoryTabs = [['', '全部'], ...Object.entries(categories)].map(([key, label]) =>
      `<button type="button" class="personal-tab" data-category="${key}" aria-pressed="${state.category === key}">${label}</button>`).join('');
    return `<div class="rag-toolbar"><h2>${isMemory() ? '记忆列表' : '任务列表'}</h2><div class="rag-controls">
      <input class="rag-input rag-search" id="personal-query" type="search" aria-label="${title}" placeholder="${title}" value="${esc(state.query)}">
      <select id="personal-filter" class="rag-input" aria-label="筛选状态">${opt([['', '全部状态'], ...Object.entries(states)], state.filter)}</select>
      ${isMemory() ? '' : `<select id="personal-priority" class="rag-input" aria-label="筛选优先级">${opt([['', '全部优先级'], ...Object.entries(priorities)], state.priority)}</select>`}
      ${action('刷新', 'refresh', 'rag-link')}</div></div>
      ${isMemory() ? `<div class="personal-tabs" aria-label="记忆类型">${categoryTabs}</div>` : ''}`;
  }

  function tables() {
    if (state.loading) return '<p class="rag-empty" role="status">正在读取本机数据…</p>';
    if (state.problem) return `<div class="rag-empty"><p role="alert">${esc(state.problem)}</p>${action('重新读取','refresh')}</div>`;
    const records = matches();
    if (!records.length) {
      const empty = isMemory() ? '还没有记忆。可以添加条目，或从对话和已完成任务中收集候选。'
        : '还没有任务。创建后可补充子任务、优先级和截止时间。';
      return `<p class="rag-empty">${state.records.length ? '没有符合条件的记录。' : empty}</p>`;
    }
    const columns = isMemory() ? [['记忆条目'], ['来源', true], ['状态'], ['有效期', true]]
      : [['任务'], ['状态'], ['优先级', true], ['截止时间', true]];
    const rows = records.map(item => {
      const marker = item.id === state.selected ? ' class="rag-selected"' : '';
      const note = isMemory() ? categories[item.category] : `${item.steps.filter(step => step.done).length}/${item.steps.length} 个子任务已完成`;
      return `<tr${marker}><td><button type="button" class="personal-row-title" data-record="${esc(item.id)}">${esc(item.title)}</button>
        <small class="rag-muted personal-row-note">${esc(note)}</small></td>
        ${isMemory() ? `<td class="rag-optional">${esc(item.source_label)}</td><td>${badge(item.state, memoryStates[item.state])}</td>
        <td class="rag-optional">${esc(item.expires || '长期有效')}</td>`
        : `<td>${badge(item.state, taskStates[item.state])}</td><td class="rag-optional">${badge(item.priority, priorities[item.priority])}</td>
        <td class="rag-optional">${esc(due(item.due))}</td>`}</tr>`;
    }).join('');
    return `<table class="rag-table"><thead><tr>${columns.map(([name, optional]) =>
      `<th scope="col"${optional ? ' class="rag-optional"' : ''}>${name}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table>
      <p class="rag-table-end">${records.length} ${isMemory() ? '条记忆' : '项任务'}</p>`;
  }

  function facts(items) {
    return `<dl class="rag-facts">${items.map(([key, value]) => `<dt>${esc(key)}</dt><dd>${esc(value)}</dd>`).join('')}</dl>`;
  }

  function memoryDetail(item) {
    const warning = item.state === 'candidate' ? '这条候选尚未确认。确认后才可用于新对话。'
      : item.state === 'expired' ? '已过期。更新有效期后可重新启用。' : !item.usable ? '当前对话不会使用这条记忆。' : '';
    const actions = item.state === 'candidate'
      ? action('确认保存', 'confirm-memory', 'rag-primary') + action('忽略候选', 'remove-memory', 'rag-danger')
      : action('编辑', 'edit-memory') + (item.state === 'expired' ? '' : action(item.state === 'disabled' ? '启用' : '停用', 'toggle-entry'))
      + action('删除', 'remove-memory', 'rag-danger');
    return `<div class="personal-detail-top"><h2>记忆详情</h2>${badge(item.state, memoryStates[item.state])}</div>
      <h3>${esc(item.title)}</h3><p class="rag-muted">${esc(categories[item.category])}</p>
      <p class="personal-quote">${esc(item.content)}</p>
      ${facts([['来源', item.source_label], ['有效期', item.expires || '长期有效'],
        ['对话可用', item.usable ? '是' : '否'], ['最近更新', localTime(item.updated)]])}
      ${item.source_kind !== 'manual' ? action('查看来源', 'source', 'rag-link') : ''}
      ${warning ? `<p class="rag-notice">${esc(warning)}</p>` : ''}
      <div class="rag-controls personal-detail-actions">${actions}</div>`;
  }

  function taskDetails(record) {
    const item = state.taskDetail?.id === record.id && state.taskDetail.version === record.version ? state.taskDetail : record;
    const complete = item.steps.filter(step => step.done).length;
    const steps = item.steps.map((step, index) => `<li><span>${index + 1}. ${esc(step.title)}</span>
      ${item.state === 'running' ? `<button type="button" class="rag-button personal-step-button" data-step="${esc(step.id)}"
        aria-pressed="${step.done}" aria-label="${step.done ? '撤销完成' : '完成子任务'} ${esc(step.title)}">${step.done ? '已完成' : '标记完成'}</button>`
        : badge(step.done ? 'done' : 'pending', step.done ? '已完成' : '待完成')}</li>`).join('');
    return `<div class="personal-detail-top"><h2>任务详情</h2>${badge(item.state, taskStates[item.state])}</div>
      <h3>${esc(item.title)}</h3>${item.description ? `<p class="rag-muted">${esc(item.description)}</p>` : ''}
      ${facts([['优先级', priorities[item.priority]], ['截止时间', due(item.due)], ['完成进度', `${complete} / ${item.steps.length} 项`]])}
      ${item.failure ? `<p class="rag-alert"><strong>失败原因</strong><br>${esc(item.failure)}</p>` : ''}
      <p class="personal-section-label">子任务</p><ol class="personal-steps">${steps}</ol>
      <p class="personal-section-label">处理记录</p>
      ${item.events ? `<ul class="personal-events">${item.events.map(event => `<li><small>${esc(eventLabels[event.kind] ?? event.kind)} · ${esc(localTime(event.created))}</small>
        ${esc(event.detail)}</li>`).join('')}</ul>` : '<p class="rag-muted" role="status">正在读取处理记录…</p>'}
      <div class="rag-controls personal-detail-actions">
        ${item.state === 'pending' ? action('开始处理', 'start-task', 'rag-primary') : ''}
        ${item.state === 'running' ? action('完成任务', 'complete-task', 'rag-primary') + action('记录失败', 'fail-task') : ''}
        ${item.state === 'failed' ? action('恢复任务', 'recover-task', 'rag-primary') : ''}
        ${item.state === 'done' ? action('存为记忆候选', 'task-memory') : ''}
        ${action('编辑任务', 'edit-task')}
      </div>`;
  }

  function headings() {
    const name = isMemory() ? '长期记忆' : '任务管理';
    const description = isMemory() ? '管理助手在后续对话中可用的偏好、项目知识和历史任务。'
      : '拆分工作、标记进度，或从失败的步骤继续。';
    return `<header class="rag-heading"><div><h1>${name}</h1><p class="rag-muted">${description}</p></div>
      ${action(isMemory() ? '＋ 添加记忆' : '＋ 新建任务', isMemory() ? 'create-memory' : 'create-task', 'rag-primary')}</header>`;
  }

  function summary() {
    if (isMemory()) {
      if (!state.settings) return '';
      const enabled = state.settings.enabled;
      return `<section class="rag-panel personal-setting"><div><strong>对话使用记忆</strong>
        <p class="rag-muted">${enabled ? '只使用已确认且仍有效的条目。' : '已暂停把长期记忆用于新对话。'}</p></div>
        <button type="button" class="personal-toggle" data-personal-action="memory-setting" role="switch"
          aria-label="对话使用记忆" aria-checked="${enabled}"><span aria-hidden="true"></span>${enabled ? '开启' : '关闭'}</button></section>`;
    }
    const counters = [['running','进行中'], ['failed','待恢复'], ['done','已完成']];
    return `<div class="personal-totals" aria-label="按任务状态筛选">${counters.map(([key, label]) =>
      `<button type="button" class="rag-button personal-total" data-total="${key}" aria-pressed="${state.filter === key}">
        ${label}<strong>${state.records.filter(item => item.state === key).length}</strong></button>`).join('')}</div>`;
  }

  function render() {
    root.innerHTML = `${headings()}<div id="personal-summary">${summary()}</div>
      <div id="personal-feedback">${state.notice ? `<p class="rag-notice" role="status">${esc(state.notice)}</p>` : ''}</div>
      <div class="personal-split"><section class="rag-panel" aria-label="${isMemory() ? '记忆列表' : '任务列表'}">
        ${controls()}<div id="personal-results">${tables()}</div></section>
        <aside class="rag-panel rag-detail personal-detail" id="personal-details" aria-label="${isMemory() ? '记忆详情' : '任务详情'}" hidden></aside></div>`;
    refreshDetail();
  }

  function refreshDetail() {
    const panel = root.querySelector('#personal-details');
    const item = !state.loading && !state.problem && current();
    panel.hidden = !item;
    panel.innerHTML = item ? (isMemory() ? memoryDetail(item) : taskDetails(item)) : '';
  }

  function refresh() {
    if (!root.querySelector('#personal-results')) return;
    root.querySelector('#personal-results').innerHTML = tables();
    root.querySelector('#personal-summary').innerHTML = summary();
    refreshDetail();
  }

  async function refreshFiltered() {
    chooseVisible();
    refresh();
    await loadDetail();
  }

  function modal(title, description, fields = '', submitText = '关闭', submit = null) {
    dialog.innerHTML = `<h2 id="personal-modal-title">${esc(title)}</h2><p class="rag-muted">${esc(description)}</p>
      <form class="rag-form">${fields}<p class="rag-alert" role="alert" hidden></p>
        <footer class="rag-controls rag-modal-actions">${submit ? '<button type="button" class="rag-button" data-dialog-close>取消</button>' : ''}
        <button type="submit" class="rag-button ${submit ? 'rag-primary' : ''}">${esc(submitText)}</button></footer></form>`;
    dialog.querySelector('[data-dialog-close]')?.addEventListener('click', () => dialog.close());
    dialog.showModal();
    const form = dialog.querySelector('form');
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const save = form.querySelector('button[type="submit"]');
      const alert = form.querySelector('[role="alert"]');
      save.disabled = true;
      alert.hidden = true;
      try {
        if (submit) await submit(new FormData(form));
        dialog.close();
      } catch (failure) {
        alert.textContent = failure.message;
        alert.hidden = false;
      } finally {
        save.disabled = false;
      }
    });
  }

  function field(label, name, options = {}) {
    const {value = '', required = false, max = 650, type = 'text'} = options;
    const input = type === 'textarea'
      ? `<textarea class="rag-input" name="${name}" maxlength="${max}"${required ? ' required' : ''}>${esc(value)}</textarea>`
      : `<input class="rag-input" type="${type}" name="${name}" value="${esc(value)}" maxlength="${max}"${required ? ' required' : ''}>`;
    return `<label class="rag-field">${label}${input}</label>`;
  }
  function choiceField(label, name, values, selected) {
    return `<label class="rag-field">${label}<select class="rag-input" name="${name}" aria-label="${label}">${opt(Object.entries(values), selected)}</select></label>`;
  }

  async function done(text, selected = '') {
    state.notice = text;
    if (selected) {
      state.selected = selected;
      state.query = state.filter = state.category = state.priority = '';
    }
    if (!root.hidden) await load();
  }

  function memoryForm(item) {
    modal(item ? '编辑记忆' : '添加记忆', '只填写你愿意长期保留的内容，密码或密钥会被拦截。',
      field('名称', 'title', {value: item?.title, max:70, required:true}) +
      choiceField('记忆类型', 'category', categories, item?.category ?? 'preference') +
      field('内容', 'content', {value:item?.content, type:'textarea', required:true}) +
      field('到期日（选填）', 'expires', {value:item?.expires, type:'date'}), '保存', async data => {
        const body = Object.fromEntries(data);
        if (item) body.version = item.version;
        const result = await api(item ? `memories/${item.id}` : 'memories', item ? 'PATCH' : 'POST', body);
        await done(item ? '记忆已更新。' : '记忆已添加。', result.memory.id);
      });
  }

  function taskForm(item) {
    modal(item ? '编辑任务' : '新建任务', '在本机手动管理任务和子任务，截止时间用于安排工作。',
      field('任务名称', 'title', {value:item?.title, max:85, required:true}) +
      field('说明（选填）', 'description', {value:item?.description, type:'textarea', max:600}) +
      choiceField('优先级', 'priority', priorities, item?.priority ?? 'normal') +
      field('截止时间（选填）', 'due', {value:item?.due, type:'datetime-local'}) +
      field('子任务（每行一项）', 'steps', {value:item?.steps.map(step => step.title).join('\n'), type:'textarea', required:true, max:2500}),
      '保存', async data => {
        const body = Object.fromEntries(data);
        body.steps = body.steps.split('\n').map(step => step.trim()).filter(Boolean);
        if (item) body.version = item.version;
        const result = await api(item ? `tasks/${item.id}` : 'tasks', item ? 'PATCH' : 'POST', body);
        state.taskDetail = result.task;
        await done(item ? '任务已更新。' : '任务已创建。', result.task.id);
      });
  }

  async function updateMemory(item, status, notice) {
    await api(`memories/${item.id}`, 'PATCH', {version: item.version, state: status});
    await done(notice, item.id);
  }

  async function taskAction(item, name, values, notice, { preserveFilter = false } = {}) {
    const result = await api(`tasks/${item.id}/actions`, 'POST', {version: item.version, action: name, ...values});
    state.taskDetail = result.task;
    await done(notice, preserveFilter ? '' : item.id);
  }

  function candidateFromChat(source) {
    modal('保存对话候选', '将这条用户消息放入待确认列表。核对内容后才能启用。',
      choiceField('记忆类型', 'category', categories, 'preference'), '加入待确认', async data => {
        await api('memory-candidates', 'POST', {source:'chat', ...source, category:data.get('category')});
        announcement.textContent = '已加入长期记忆的待确认列表。';
        window.workspaceNavigation.select('memory');
      });
  }

  const handlers = {
    refresh: load,
    'create-memory': () => memoryForm(),
    'edit-memory': () => memoryForm(current()),
    'create-task': () => taskForm(),
    'edit-task': () => taskForm(current()),
    'memory-setting': async () => {
      const previous = state.settings;
      const result = await api('memory-settings', 'PATCH', {enabled: !previous.enabled, revision: previous.revision});
      state.settings = result.settings;
      await done(result.settings.enabled ? '已开启对话记忆。' : '已关闭对话记忆。');
      root.querySelector('.personal-toggle')?.focus();
    },
    source: () => {
      const item = current();
      const fromChat = item.source_kind === 'chat';
      modal('记忆来源', item.source_label, `<p class="personal-quote">${esc(item.content)}</p>`,
        fromChat ? '打开来源对话' : '打开来源任务', async () => {
          if (fromChat) {
            const saved = await requestHistory(`/${item.source_id}`);
            let record = conversations.find(conversation => conversation.id === item.source_id);
            if (!record) {
              record = conversationFrom({id: item.source_id, title: saved.title, revision: saved.revision});
              conversations.unshift(record);
            }
            Object.assign(record, saved, {loaded: true});
            window.workspaceNavigation.select('chat');
            selectConversation(record);
          } else {
            await api(`tasks/${item.source_id}`);
            requestedTask = item.source_id;
            window.workspaceNavigation.select('tasks');
          }
        });
    },
    'confirm-memory': () => {
      const item = current();
      modal('确认保存记忆', '保存后，有效的记忆可用于新对话。', `<p class="personal-quote">${esc(item.content)}</p>`,
        '确认保存', () => updateMemory(item, 'active', '记忆已确认保存。'));
    },
    'toggle-entry': () => {
      const item = current(), enable = item.state === 'disabled';
      return updateMemory(item, enable ? 'active' : 'disabled', enable ? '记忆已启用。' : '记忆已停用。');
    },
    'remove-memory': () => {
      const item = current();
      modal(item.state === 'candidate' ? '忽略候选' : '删除记忆', `移除「${item.title}」后，新对话将无法使用它。`, '', '确认移除', async () => {
        await api(`memories/${item.id}?version=${item.version}`, 'DELETE');
        await done('已移除记忆。');
      });
    },
    'start-task': () => taskAction(current(), 'start', {}, '已开始处理任务。'),
    'complete-task': () => taskAction(current(), 'complete', {}, '任务已完成。'),
    'fail-task': () => {
      const item = current();
      modal('记录任务失败', '说明失败原因，便于下一次恢复。',
        field('失败原因', 'reason', {type:'textarea', max:350, required:true}),
        '记录失败', data => taskAction(item, 'fail', {reason:data.get('reason')}, '已记录失败原因。'));
    },
    'recover-task': () => {
      const item = current();
      modal('恢复失败任务', '任务将回到待处理，保留已完成子任务及历史失败记录。', '', '确认恢复',
        () => taskAction(item, 'recover', {}, '任务已恢复为待处理。'));
    },
    'task-memory': () => {
      const item = current();
      modal('保存任务候选', '将任务说明加入待确认的历史任务记忆。', '', '加入待确认', async () => {
        await api('memory-candidates', 'POST', {source:'task', id:item.id, version:item.version});
        window.workspaceNavigation.select('memory');
      });
    },
  };

  root.addEventListener('click', async event => {
    const node = event.target.closest('button');
    if (!node || node.disabled) return;
    try {
      if (node.dataset.record) {
        state.selected = node.dataset.record;
        refreshDetail();
        for (const item of root.querySelectorAll('[data-record]')) {
          item.closest('tr').classList.toggle('rag-selected', item.dataset.record === state.selected);
        }
        if (compactLayout.matches) root.querySelector('#personal-details').scrollIntoView({block:'start'});
        await loadDetail();
      } else if (Object.hasOwn(node.dataset, 'category')) {
        state.category = node.dataset.category;
        for (const item of root.querySelectorAll('[data-category]')) {
          item.setAttribute('aria-pressed', String(item.dataset.category === state.category));
        }
        await refreshFiltered();
      } else if (node.dataset.total) {
        state.filter = state.filter === node.dataset.total ? '' : node.dataset.total;
        root.querySelector('#personal-filter').value = state.filter;
        await refreshFiltered();
      } else if (node.dataset.step) {
        node.disabled = true;
        const item = current();
        const step = item.steps.find(entry => entry.id === node.dataset.step);
        await taskAction(item, 'step', {step_id:step.id, done:!step.done}, '子任务进度已更新。', {preserveFilter:true});
        root.querySelector(`[data-step="${step.id}"]`)?.focus();
      } else if (node.dataset.personalAction && Object.hasOwn(handlers, node.dataset.personalAction)) {
        node.disabled = true;
        await handlers[node.dataset.personalAction]();
      }
    } catch (error) {
      root.querySelector('#personal-feedback').innerHTML = `<p class="rag-alert" role="alert">${esc(error.message)}</p>`;
    } finally {
      node.disabled = false;
    }
  });
  root.addEventListener('input', event => {
    if (event.target.id === 'personal-query') {
      state.query = event.target.value;
      refreshFiltered();
    }
  });
  root.addEventListener('change', event => {
    if (event.target.id === 'personal-filter' || event.target.id === 'personal-priority') {
      state[event.target.id === 'personal-filter' ? 'filter' : 'priority'] = event.target.value;
      refreshFiltered();
    }
  });
  function openTask(id) {
    if (!id) return;
    requestedTask = id;
    window.workspaceNavigation.select('tasks');
  }

  window.personalUI = { open, candidateFromChat, openTask };
})();
