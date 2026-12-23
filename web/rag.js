(() => {
  'use strict';

  const manager = document.querySelector('#rag-workspace');
  const chat = document.querySelector('#chat-workflow');
  const sources = document.querySelector('#rag-sources');
  const dialog = document.querySelector('#rag-modal');
  const scopeButton = document.querySelector('#rag-scope');
  const buttons = [...document.querySelectorAll('[data-workspace]')];
  const labels = { chat: '对话', libraries: '知识库', documents: '文档与索引', memory: '长期记忆', tasks: '任务管理',
    tools: '工具中心', approvals: '权限审批', automation: '自动化中心', runs: '执行日志',
    models: '模型管理', evaluation: '评测中心' };
  const stateLabels = { queued: '等待处理', parsing: '正在解析', embedding: '正在向量化', ready: '已索引', failed: '处理失败' };
  const modeLabels = { keyword: '关键词检索', vector: '向量检索', hybrid: '混合检索' };
  const routes = { chat: '普通聊天', rag: '知识问答', agent: '工具任务', mixed: '混合请求', clarify: '需要澄清' };
  const reasons = { previous_library: '沿用上轮授权的知识库', named_library: '匹配到消息中的库名',
    only_library: '当前工作区只有一个可用库', ambiguous_library: '需要指定知识库', direct: '直接回答',
    manual_scope: '使用手动选择的范围', action: '依据任务动作分流', unavailable_previous_library: '上轮知识库不可用' };
  const statuses = { completed: '完成', fallback: '回退', failed: '失败', waiting: '待审批', approved: '已批准',
    rejected: '已拒绝' };
  let page = 'chat';
  let libraries = [];
  let libraryId = '';
  let documents = [];
  let selected = '';
  let ragScope = null;
  let busy = false;
  let archiveView = false;
  let search = '';
  let indexState = '';
  let notice = '';
  let sourceRequest = 0;
  let syncRequest = 0;

  function button(title, action, style = '') {
    const node = element('button', `rag-button ${style}`.trim(), title);
    node.type = 'button';
    node.addEventListener('click', action);
    return node;
  }

  function selectBox(label, entries, current) {
    const node = element('select', 'rag-input');
    node.setAttribute('aria-label', label);
    for (const [value, title] of entries) {
      const option = element('option', '', title);
      option.value = value;
      node.append(option);
    }
    node.value = current;
    if (node.selectedIndex === -1 && node.options.length) node.selectedIndex = 0;
    return node;
  }

  function box(message, className = 'rag-muted') {
    return element('p', className, message);
  }

  async function api(path, { method = 'GET', body, raw = false } = {}) {
    const headers = { 'X-Local-Profile': profile.id };
    if (body !== undefined) headers['Content-Type'] = raw ? 'application/octet-stream' : 'application/json';
    const response = await fetch(`/api/v1/${path}`, { method, headers, body: raw ? body : JSON.stringify(body) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '知识库请求失败。');
    return result;
  }

  function syncScope() {
    const library = libraries.find(item => item.id === ragScope?.library_id);
    scopeButton.textContent = library ? `知识问答 · ${library.name}` : '知识问答';
    scopeButton.setAttribute('aria-pressed', String(Boolean(ragScope)));
  }

  async function load(showBusy = false) {
    const seq = ++syncRequest;
    const listedPage = page;
    if (showBusy) {
      busy = true;
      render();
    }
    try {
      const result = await api('libraries');
      if (seq !== syncRequest) return;
      libraries = result.libraries;
      if (!libraries.some(lib => lib.id === libraryId)) libraryId = libraries.find(lib => !lib.archived)?.id ?? libraries[0]?.id ?? '';
      if (listedPage === 'documents' && libraryId) {
        const requestedLibrary = libraryId;
        const result = await api(`libraries/${libraryId}/documents`);
        if (seq !== syncRequest || requestedLibrary !== libraryId) return;
        documents = result.documents;
      } else if (listedPage === 'documents') {
        documents = [];
      }
      syncScope();
    } catch (failure) {
      if (seq === syncRequest) notice = failure.message;
    } finally {
      if (seq === syncRequest) {
        busy = false;
        if (page === 'libraries' || page === 'documents') render();
      }
    }
  }

  function switchPage(next) {
    window.workflowUI?.close();
    window.skillsUI?.close();
    page = next;
    search = '';
    indexState = '';
    notice = '';
    chat.hidden = page !== 'chat';
    const managesKnowledge = page === 'libraries' || page === 'documents';
    const managesPersonal = page === 'memory' || page === 'tasks';
    const managesTools = page === 'tools' || page === 'approvals';
    const managesAutomation = page === 'automation' || page === 'runs';
    const managesModels = page === 'models' || page === 'evaluation';
    manager.hidden = !managesKnowledge;
    document.querySelector('#personal-workspace').hidden = !managesPersonal;
    document.querySelector('#tools-workspace').hidden = !managesTools;
    document.querySelector('#automation-workspace').hidden = !managesAutomation;
    document.querySelector('#model-lab').hidden = !managesModels;
    document.querySelector('#chat-sidebar').hidden = page !== 'chat';
    const history = document.querySelector('#history-actions');
    history.classList.toggle('rag-on-management', page !== 'chat');
    const title = document.querySelector('#workspace-label');
    title.hidden = page === 'chat';
    title.textContent = labels[page];
    document.querySelector('.model-picker').hidden = page !== 'chat';
    for (const node of buttons) {
      if (node.dataset.workspace === page) node.setAttribute('aria-current', 'page');
      else node.removeAttribute('aria-current');
    }
    setMobileSidebar(false);
    if (managesKnowledge) load(true);
    if (managesPersonal) window.personalUI?.open(page);
    if (managesTools) window.toolsUI?.open(page);
    if (managesAutomation) window.automationUI?.open(page);
    if (managesModels) window.modelLabUI?.open(page);
  }

  function textField(label, name, value = '', max = 240, required = false) {
    const input = element('input', 'rag-input');
    input.name = name;
    input.value = value;
    input.maxLength = max;
    input.required = required;
    const wrapper = element('label', 'rag-field', label);
    wrapper.append(input);
    return wrapper;
  }

  function banner(title, description, action) {
    const heading = element('header', 'rag-heading');
    const intro = element('div');
    intro.append(element('h1', '', title), box(description));
    heading.append(intro);
    if (action) heading.append(action);
    return heading;
  }

  function table(columns) {
    const table = element('table', 'rag-table');
    const head = table.createTHead().insertRow();
    for (const [title, optional] of columns) {
      const heading = element('th', optional ? 'rag-optional' : '', title);
      heading.scope = 'col';
      head.append(heading);
    }
    return table;
  }

  function addRow(body, cells, highlight = false) {
    const row = body.insertRow();
    if (highlight) row.className = 'rag-selected';
    for (const [content, optional] of cells) {
      const cell = row.insertCell();
      if (optional) cell.className = 'rag-optional';
      if (typeof content === 'string') cell.textContent = content;
      else cell.append(content);
    }
  }

  function nameCell(name, description, mark) {
    const wrapper = element('div', 'rag-file-name');
    const identity = element('div');
    identity.append(element('strong', '', name));
    if (description) identity.append(box(description));
    wrapper.append(element('span', 'rag-file-icon', mark), identity);
    return wrapper;
  }

  function badge(state, label) {
    const node = element('span', 'rag-badge', label ?? stateLabels[state]);
    node.dataset.state = state;
    return node;
  }

  function inputFilter(placeholder) {
    const field = element('input', 'rag-input rag-search');
    field.type = 'search';
    field.value = search;
    field.placeholder = placeholder;
    field.setAttribute('aria-label', placeholder);
    field.addEventListener('input', () => {
      search = field.value;
      renderTable();
    });
    return field;
  }

  function openModal(title, description, fields, submit, action) {
    const heading = element('h2', '', title);
    heading.id = 'rag-modal-title';
    const form = element('form', 'rag-form');
    const alert = box('', 'rag-alert');
    alert.hidden = true;
    alert.setAttribute('role', 'alert');
    const footer = element('footer', 'rag-controls rag-modal-actions');
    footer.append(button(action ? '取消' : '关闭', () => dialog.close()));
    if (action) {
      const save = element('button', 'rag-button rag-primary', submit);
      save.type = 'submit';
      footer.append(save);
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        save.disabled = true;
        alert.hidden = true;
        try {
          await action(new FormData(form));
          dialog.close();
        } catch (failure) {
          alert.textContent = failure.message;
          alert.hidden = false;
        } finally {
          save.disabled = false;
        }
      });
    }
    form.append(...fields, alert, footer);
    dialog.replaceChildren(heading, box(description), form);
    dialog.showModal();
  }

  function editLibrary(library) {
    const fields = [textField('名称', 'name', library?.name ?? '', 60, true),
      textField('描述', 'description', library?.description ?? '', 240)];
    openModal(library ? '编辑知识库' : '新建知识库', '将文档按项目或主题分组。', fields, '保存', async (data) => {
      await api(library ? `libraries/${library.id}` : 'libraries', {
        method: library ? 'PATCH' : 'POST', body: Object.fromEntries(data),
      });
      await load();
    });
  }

  function archiveLibrary(library) {
    const archived = !library.archived;
    openModal(archived ? '归档知识库' : '恢复知识库',
      archived ? `「${library.name}」归档后会退出知识问答，可以在归档列表恢复。`
        : `恢复「${library.name}」后，可以重新在知识问答中选择它。`,
      [], '确认', async () => {
        await api(`libraries/${library.id}`, { method: 'PATCH', body: { archived } });
        if (archived && ragScope?.library_id === library.id) ragScope = null;
        await load();
      });
  }

  function openDocuments(ident) {
    libraryId = ident;
    selected = '';
    switchPage('documents');
  }

  function tagList(value) {
    return [...new Set(value.split(/[,，]/).map(item => item.trim()).filter(Boolean))];
  }

  function upload(library, document) {
    const label = element('label', 'rag-field', document ? '选择新版文档' : '选择文档');
    const input = element('input', 'rag-input');
    input.type = 'file';
    input.name = 'files';
    input.accept = '.pdf,.docx,.txt,.md,.markdown';
    input.required = true;
    input.multiple = !document;
    label.append(input);
    openModal(document ? '上传新版本' : '添加文档',
      document ? '接受新版本时，旧版会停止参与检索。索引就绪后再使用新版。'
        : '支持 PDF、DOCX、TXT 和 Markdown，每份不超过 16 MiB。', [label,
        textField('标签（逗号分隔）', 'tags', document?.tags.join('，') ?? '', 240)], '开始处理', async (data) => {
      const files = data.getAll('files');
      if (!files.length || files.length > 12) throw new Error('请一次选择 1 至 12 份文档。');
      const results = [];
      for (const file of files) {
        try {
          const query = new URLSearchParams({ name: file.name });
          for (const tag of tagList(data.get('tags'))) query.append('tag', tag);
          if (document) query.set('version', document.version);
          const path = document ? `documents/${document.id}/content` : `libraries/${library.id}/documents`;
          const result = await api(`${path}?${query}`, { method: document ? 'PUT' : 'POST', body: file, raw: true });
          selected = result.document.id;
          results.push(result.duplicate ? `${file.name}：内容重复，已使用既有文档。` : `${file.name}：已加入索引队列。`);
        } catch (failure) {
          results.push(`${file.name}：${failure.message}`);
        }
      }
      notice = results.join('\n');
      await load();
    });
  }

  function docAction(doc, action) {
    if (action === 'tags') {
      openModal('编辑标签', doc.name, [textField('标签（逗号分隔）', 'tags', doc.tags.join('，'))], '保存', async data => {
        await api(`documents/${doc.id}`, { method: 'PATCH', body: { tags: tagList(data.get('tags')) } });
        await load();
      });
    } else if (action === 'delete') {
      openModal('移除文档', `「${doc.name}」的存档版本和索引会从当前知识库移除。本机原始文件保留。`,
        [], '确认移除', async () => {
          await api(`documents/${doc.id}?version=${doc.version}`, { method: 'DELETE' });
          selected = '';
          await load();
        });
    } else {
      openModal(doc.state === 'failed' ? '重试索引' : '重新索引',
        `为「${doc.name}」重新建立索引。处理完成后可用于知识问答。`, [], '加入队列', async () => {
          await api(`documents/${doc.id}/retry`, { method: 'POST' });
          await load();
        });
    }
  }

  function details(doc, library) {
    const panel = element('aside', 'rag-panel rag-detail');
    panel.append(element('h2', '', '文档详情'), nameCell(doc.name, library.name, doc.kind.toUpperCase()));
    const facts = element('dl', 'rag-facts');
    for (const [key, value] of [['版本', `v${doc.version}`], ['索引状态', stateLabels[doc.state]],
      ['片段', doc.total ? `${doc.done} / ${doc.total}` : '—'],
      ['复用向量', String(doc.reused)], ['可参与检索', doc.state === 'ready' && !library.archived ? '是' : '否']]) {
      facts.append(element('dt', '', key), element('dd', '', value));
    }
    panel.append(facts);
    const pipeline = element('ol', 'rag-pipeline');
    const parsed = doc.total > 0 || doc.state === 'ready';
    const steps = [
      ['解析与分块', parsed ? '完成' : doc.state === 'parsing' ? '处理中' : doc.state === 'failed' ? '失败' : '等待'],
      ['向量化', doc.state === 'ready' ? '完成' : doc.state === 'embedding' ? '处理中' : parsed && doc.state === 'failed' ? '失败' : '等待'],
      ['发布索引', doc.state === 'ready' ? '完成' : '等待'],
    ];
    for (const [step, state] of steps) {
      const item = element('li', '', step);
      item.append(element('span', '', state));
      pipeline.append(item);
    }
    panel.append(pipeline);
    if (doc.state === 'embedding' && doc.total) {
      const progress = element('progress', 'rag-progress');
      progress.max = doc.total;
      progress.value = doc.done;
      progress.setAttribute('aria-label', '向量化进度');
      panel.append(progress);
    }
    if (doc.error) panel.append(box(doc.error, 'rag-alert'));
    const actions = element('div', 'rag-controls');
    if (!library.archived) {
      actions.append(button('编辑标签', () => docAction(doc, 'tags')),
        button('上传新版本', () => upload(library, doc)));
      if (['failed', 'ready'].includes(doc.state)) actions.append(button(doc.state === 'failed' ? '重试' : '重新索引', () => docAction(doc, 'retry')));
      actions.append(button('移除', () => docAction(doc, 'delete'), 'rag-danger'));
    }
    panel.append(actions);
    return panel;
  }

  function renderTable() {
    const container = manager.querySelector('.rag-table-content');
    if (!container) return;
    const filter = search.trim().toLowerCase();
    const matches = values => values.join(' ').toLowerCase().includes(filter);
    container.replaceChildren();
    if (page === 'libraries') {
      const items = libraries.filter(lib => Boolean(lib.archived) === archiveView && matches([lib.name, lib.description]));
      if (!items.length) {
        container.append(box(filter ? '没有符合筛选条件的知识库。' : archiveView
          ? '暂无已归档知识库。' : '还没有可使用的知识库。创建后即可添加本机文档。', 'rag-empty'));
        return;
      }
      const grid = table([['名称'], ['文档', true], ['状态'], ['操作']]);
      const body = grid.createTBody();
      for (const library of items) {
        const actions = element('div', 'rag-controls');
        actions.append(button('查看文档', () => openDocuments(library.id), 'rag-link'),
          button('编辑', () => editLibrary(library), 'rag-link'),
          button(library.archived ? '恢复' : '归档', () => archiveLibrary(library), 'rag-link'));
        addRow(body, [[nameCell(library.name, library.description, '库')], [String(library.document_count), true],
          [badge(library.archived ? 'archived' : 'ready', library.archived ? '已归档' : '启用')], [actions]]);
      }
      container.append(grid, box(`${items.length} 个知识库`, 'rag-table-end'));
    } else {
      const items = documents.filter(doc => matches([doc.name, ...doc.tags]) && (!indexState || doc.state === indexState));
      if (!items.length) {
        container.append(box(filter || indexState ? '没有符合筛选条件的文档。' : '这个知识库还没有文档。', 'rag-empty'));
        return;
      }
      const grid = table([['文档'], ['标签', true], ['索引状态'], ['操作']]);
      const body = grid.createTBody();
      for (const doc of items) {
        addRow(body, [[nameCell(doc.name, `v${doc.version}`, doc.kind.toUpperCase())], [doc.tags.join('、') || '—', true],
          [badge(doc.state)], [button('详情', () => { selected = doc.id; render(); }, 'rag-link')]], doc.id === selected);
      }
      container.append(grid, box(`${items.length} 份文档`, 'rag-table-end'));
    }
  }

  function render() {
    if (page === 'chat') return;
    manager.replaceChildren();
    const library = libraries.find(item => item.id === libraryId);
    manager.append(page === 'libraries'
      ? banner('知识库', '按主题组织资料，并控制知识问答的检索范围。', button('新建知识库', () => editLibrary(), 'rag-primary'))
      : banner('文档与索引', '跟踪解析、向量化与索引状态。',
        library && !library.archived ? button('添加文档', () => upload(library), 'rag-primary') : null));
    if (busy) {
      manager.append(box('正在读取本机知识库…', 'rag-empty'));
      return;
    }
    if (notice) {
      const status = box(notice, 'rag-notice');
      status.setAttribute('role', 'status');
      manager.append(status);
    }
    const panel = element('section', 'rag-panel');
    const toolbar = element('div', 'rag-toolbar');
    const filters = element('div', 'rag-controls');
    if (page === 'libraries') {
      const archive = selectBox('知识库状态', [['active', '使用中'], ['archived', '已归档']], archiveView ? 'archived' : 'active');
      archive.addEventListener('change', () => { archiveView = archive.value === 'archived'; renderTable(); });
      filters.append(inputFilter('搜索知识库'), archive);
    } else if (library) {
      const choose = selectBox('当前知识库', libraries.map(item => [item.id, item.name]), libraryId);
      choose.addEventListener('change', () => openDocuments(choose.value));
      const state = selectBox('索引状态', [['', '全部状态'], ...Object.entries(stateLabels)], indexState);
      state.addEventListener('change', () => { indexState = state.value; renderTable(); });
      filters.append(choose, inputFilter('搜索文档'), state);
      filters.append(button('刷新', () => load(), 'rag-link'));
    } else {
      manager.append(box('先创建知识库，再添加文档。', 'rag-empty'),
        button('返回知识库', () => switchPage('libraries')));
      return;
    }
    toolbar.append(element('h2', '', page === 'libraries' ? '我的知识库' : library.name), filters);
    panel.append(toolbar, element('div', 'rag-table-content'));
    const split = element('div', 'rag-split');
    split.append(panel);
    const doc = page === 'documents' ? documents.find(item => item.id === selected) : null;
    if (doc && library) split.append(details(doc, library));
    manager.append(split);
    renderTable();
  }

  async function chooseScope() {
    scopeButton.disabled = true;
    try {
      libraries = (await api('libraries')).libraries;
      const librarySelect = selectBox('知识库', [['', '自动识别'], ...libraries.filter(item => !item.archived)
        .map(item => [item.id, item.name])], ragScope?.library_id ?? '');
      const docSelect = selectBox('限定文档', [['', '全部文档']], '');
      const tagSelect = selectBox('限定标签', [['', '全部标签']], '');
      const mode = selectBox('检索方式', Object.entries(modeLabels), ragScope?.mode ?? 'hybrid');
      const rerank = element('input');
      rerank.type = 'checkbox';
      rerank.checked = ragScope?.rerank ?? true;
      function wrap(label, node) {
        const holder = element('label', 'rag-field', label);
        holder.append(node);
        return holder;
      }
      const error = box('', 'rag-muted');
      async function updateOptions(saved) {
        const id = librarySelect.value;
        for (const node of [docSelect, tagSelect, mode, rerank]) node.disabled = true;
        docSelect.replaceChildren(new Option('全部文档', ''));
        tagSelect.replaceChildren(new Option('全部标签', ''));
        error.textContent = id ? '正在读取文档范围…' : '自动识别会根据本轮提问选择处理路径。';
        if (!id) return;
        try {
          const result = await api(`libraries/${id}/documents`);
          if (librarySelect.value !== id) return;
          const ready = result.documents.filter(item => item.state === 'ready');
          for (const item of ready) docSelect.append(new Option(item.name, item.id));
          for (const tag of new Set(ready.flatMap(item => item.tags))) tagSelect.append(new Option(tag, tag));
          if (saved) {
            docSelect.value = [...docSelect.options].some(option => option.value === saved.document_id) ? saved.document_id : '';
            tagSelect.value = [...tagSelect.options].some(option => option.value === saved.tag) ? saved.tag : '';
          }
          error.textContent = ready.length ? '' : '该知识库暂无已索引文档。';
        } catch (failure) {
          if (librarySelect.value === id) error.textContent = failure.message;
        } finally {
          if (librarySelect.value === id) for (const node of [docSelect, tagSelect, mode, rerank]) node.disabled = false;
        }
      }
      openModal('知识问答范围', '一次问答使用一个知识库，可按文档或标签缩小范围。',
        [wrap('模式 / 知识库', librarySelect), wrap('文档', docSelect), wrap('标签', tagSelect),
          wrap('检索方式', mode), wrap('启用候选重排序', rerank), error], '应用', async () => {
          ragScope = librarySelect.value ? { library_id: librarySelect.value, document_id: docSelect.value,
            tag: tagSelect.value, mode: mode.value, rerank: rerank.checked } : null;
          syncScope();
          document.querySelector('#chat-route').value = ragScope ? 'rag' : 'auto';
          prompt.maxLength = 2500;
          prompt.placeholder = ragScope ? '向所选知识库提问…' : '给本地助手发消息…';
        });
      librarySelect.addEventListener('change', () => updateOptions());
      await updateOptions(ragScope);
    } catch (failure) {
      openModal('知识库暂不可用', failure.message, []);
    } finally {
      scopeButton.disabled = false;
    }
  }

  function closeSources() {
    sourceRequest += 1;
    sources.hidden = true;
  }

  async function showSources(result, focusId = null, focus = true) {
    const seq = ++sourceRequest;
    const title = element('h2', '', '引用与检索结果');
    title.tabIndex = -1;
    const head = element('div', 'rag-toolbar');
    head.append(title, button('关闭', closeSources, 'rag-link'));
    sources.replaceChildren(head, box(modeLabels[result.mode] ?? '知识库检索'));
    sources.hidden = false;
    if (focus) title.focus();
    if (!result.candidates.length) sources.append(box('当前范围未检索到可展示的片段。', 'rag-empty'));
    const numbers = new Map(result.citations.map(item => [item.id, item.number]));
    const slots = result.candidates.map(candidate => {
      const card = element('article', candidate.id === focusId ? 'rag-evidence rag-focused' : 'rag-evidence');
      const role = numbers.has(candidate.id) ? `引用 ${numbers.get(candidate.id)}` : '候选 · 未用于回答';
      const score = typeof candidate.similarity === 'number' ? `向量相似度 ${candidate.similarity.toFixed(2)}`
        : `检索分数 ${candidate.score.toFixed(3)}`;
      const excerpt = box('正在读取当前原文…');
      card.append(element('strong', '', candidate.name), box(`${role} · ${candidate.location} · v${candidate.version}`), excerpt, box(score));
      sources.append(card);
      if (focus && candidate.id === focusId) card.scrollIntoView({ block: 'nearest' });
      return { candidate, excerpt, card };
    });
    if (focus && compactLayout.matches) sources.scrollIntoView({ block: 'start' });
    await Promise.all(slots.map(async ({candidate, excerpt, card}) => {
      try {
        const result = await api(`chunks/${candidate.id}`);
        if (seq !== sourceRequest) return;
        excerpt.textContent = result.chunk.text;
        excerpt.className = 'rag-quote';
        card.append(button('查看原文', () => openModal(candidate.name, candidate.location,
          [box(result.chunk.text, 'rag-quote')] ), 'rag-link'));
      } catch {
        if (seq === sourceRequest) excerpt.textContent = '此来源当前不可访问，可能已更新、移除或归档。';
      }
    }));
  }

  function renderAnswer(body, entry) {
    const numbers = new Map(entry.rag.citations.map(item => [item.number, item.id]));
    const described = new Set();
    for (const line of entry.content.split('\n\n')) {
      const paragraph = element('p');
      const match = line.match(/^(.*) \[(\d+)\]$/);
      const id = match && numbers.get(Number(match[2]));
      if (id) {
        paragraph.append(document.createTextNode(match[1] + ' '));
        const cite = button(match[2], () => showSources(entry.rag, id), 'rag-citation');
        cite.setAttribute('aria-label', `查看引用 ${match[2]}`);
        paragraph.append(cite);
      } else paragraph.textContent = line;
      body.append(paragraph);
      const source = id && entry.rag.candidates.find(item => item.id === id);
      if (source && !described.has(id)) {
        described.add(id);
        const card = element('article', 'rag-evidence inline-citation');
        card.append(element('strong', '', `[${match[2]}] ${source.name}`),
          box(`${source.location} · 版本 ${source.version}`),
          button('查看当前原文', () => showSources(entry.rag, id), 'rag-link'));
        body.append(card);
      }
    }
  }

  function routeLabel(route) {
    const label = element('span', 'tool-chip', routes[route.kind] ?? '已选择处理路径');
    const reason = reasons[route.reason];
    if (reason) label.title = reason;
    return label;
  }

  async function showTrace(ident, route) {
    const seq = ++sourceRequest;
    const contents = element('div', 'trace-content');
    const state = box('正在读取执行记录…');
    state.setAttribute('role', 'status');
    contents.append(state);
    if (chat.hidden) {
      openModal('执行详情', '本机记录', [contents]);
    } else {
      const title = element('h2', '', '执行详情');
      title.tabIndex = -1;
      const head = element('div', 'rag-toolbar');
      head.append(title, button('关闭', closeSources, 'rag-link'));
      sources.replaceChildren(head, contents);
      sources.hidden = false;
      title.focus();
      if (compactLayout.matches) sources.scrollIntoView({ block: 'start' });
    }
    try {
      const response = await fetch(`/api/traces/${encodeURIComponent(ident)}`, { headers: { 'X-Local-Profile': profile.id } });
      const result = await response.json();
      if (seq !== sourceRequest) return;
      if (!response.ok) throw new Error(result.error || '执行记录目前不可用。');
      const trace = result.trace;
      state.textContent = `${trace.http_status < 400 ? '已完成' : '请求未完成'} · ${trace.elapsed_ms} ms`;
      contents.append(box(trace.id, 'rag-muted trace-id'));
      if (route && reasons[route.reason]) contents.append(box(reasons[route.reason]));
      if (!trace.events.length) contents.append(box(trace.replay ? '本轮复用了此前的执行结果。' : '此请求没有记录到执行步骤。', 'rag-empty'));
      const list = element('ol', 'trace-events');
      for (const event of trace.events) {
        const title = { routing: '选择处理路径', rewrite: '改写追问', retrieval: modeLabels[event.mode] ?? '检索',
          model: event.operation === 'embed' ? '嵌入模型' : '生成模型', context: '整理上下文', fallback: '切换备用模型',
          workflow_step: '工作流步骤', skill: '加载 Skill', mcp: '本机 MCP',
          tool: '调用工具', approval: '权限审批' }[event.kind] ?? '执行步骤';
        const item = element('li', 'rag-evidence');
        item.append(element('strong', '', `${title} · ${statuses[event.status] ?? event.status} · ${event.elapsed_ms} ms`));
        if (event.kind === 'retrieval') item.append(box(`${event.candidates} 段候选`));
        if (event.kind === 'tool') item.append(box(event.tool));
        if (event.kind === 'model') {
          const counts = [];
          if (Number.isInteger(event.input_tokens)) counts.push(`输入 ${event.input_tokens}`);
          if (Number.isInteger(event.output_tokens)) counts.push(`输出 ${event.output_tokens}`);
          item.append(box(event.model), box(counts.length ? counts.join(' / ') + ' Token' : '本次调用未报告 Token'));
        }
        list.append(item);
      }
      contents.append(list);
    } catch (failure) {
      if (seq === sourceRequest) state.textContent = failure instanceof TypeError ? '无法连接本地服务。' : failure.message;
    }
  }

  for (const node of buttons) node.addEventListener('click', () => switchPage(node.dataset.workspace));
  scopeButton.addEventListener('click', chooseScope);
  window.setInterval(() => {
    if (page === 'documents' && !busy && !dialog.open && !manager.contains(document.activeElement)
        && documents.some(item => ['queued', 'parsing', 'embedding'].includes(item.state))) load();
  }, 1600);
  window.knowledgeUI = { scope: () => ragScope, chooseScope, closeSources, showSources, renderAnswer, routeLabel, showTrace };
  window.workspaceNavigation = { select: switchPage };
})();
