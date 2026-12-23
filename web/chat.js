const sidebar = document.querySelector('#sidebar');
const shell = document.querySelector('#shell');
const workspace = document.querySelector('#workspace');
const menu = document.querySelector('#menu');
const closeSidebarButton = document.querySelector('#close-sidebar');
const scrim = document.querySelector('#scrim');
const threads = document.querySelector('#threads');
const searchHistory = document.querySelector('#search-history');
const themeButton = document.querySelector('#theme');
const welcome = document.querySelector('#welcome');
const suggestions = document.querySelector('#suggestions');
const messages = document.querySelector('#messages');
const scrollArea = document.querySelector('#scroll-area');
const form = document.querySelector('#chat-form');
const prompt = document.querySelector('#prompt');
const sendButton = document.querySelector('#send');
const stopStreamButton = document.querySelector('#stop-stream');
const think = document.querySelector('#think');
const modelSelect = document.querySelector('#model-select');
const routeSelect = document.querySelector('#chat-route');
const imageInput = document.querySelector('#chat-image');
const imageButton = document.querySelector('#add-chat-image');
const imagePreview = document.querySelector('#chat-attachment');
const imageThumbnail = document.querySelector('#chat-attachment-preview');
const imageName = document.querySelector('#chat-attachment-name');
const error = document.querySelector('#error');
const announcement = document.querySelector('#announcement');
const historyActions = document.querySelector('#history-actions');
const exportButton = document.querySelector('#export-chat');
const deleteButton = document.querySelector('#delete-chat');
const profileKey = 'local-ollama-assistant-profile';
const profile = getProfile();
const themeKey = 'local-ollama-assistant-theme';
const chatSettingsKey = `local-ollama-chat-settings-${profile.id}`;
const compactLayout = window.matchMedia('(max-width: 760px)');

const conversations = [];
let active;
let generating = false;
let models = new Map();
let preferredModel = '';
let thinkingPreference = false;
let persistentHistory = false;
let historyRequested = false;
let routingAvailable = false;
let capabilities = {};
const chatSettings = loadChatSettings();
preferredModel = chatSettings.primary;

function loadChatSettings() {
  try {
    const value = JSON.parse(localStorage.getItem(chatSettingsKey) || '{}');
    return { primary: typeof value.primary === 'string' ? value.primary : '',
      fallback: typeof value.fallback === 'string' ? value.fallback : '', stream: value.stream !== false };
  } catch {
    return { primary: '', fallback: '', stream: true };
  }
}

function saveChatSettings() {
  try { localStorage.setItem(chatSettingsKey, JSON.stringify(chatSettings)); } catch { /* This page keeps the setting. */ }
}

window.chatModelSettings = {
  features: () => capabilities,
  read: () => ({ ...chatSettings, primary: modelSelect.value, installed: [...models.values()], busy: generating }),
  change(key, value) {
    if (key === 'primary' && !generating && models.has(value)) {
      modelSelect.value = value;
      preferredModel = value;
      chatSettings.primary = value;
      if (chatSettings.fallback === value) chatSettings.fallback = '';
    } else if (key === 'fallback' && (!value || (models.has(value) && value !== modelSelect.value))) {
      chatSettings.fallback = value;
    } else if (key === 'stream' && typeof value === 'boolean') {
      chatSettings.stream = value;
    }
    saveChatSettings();
    updateModelControls();
  },
};

function getProfile() {
  const fresh = crypto.randomUUID();
  try {
    const saved = localStorage.getItem(profileKey);
    const id = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(saved ?? '') ? saved : fresh;
    localStorage.setItem(profileKey, id);
    return { id, reusable: true };
  } catch {
    return { id: fresh, reusable: false };
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setMobileSidebar(open) {
  const visible = compactLayout.matches && open;
  sidebar.classList.toggle('is-open', visible);
  workspace.inert = visible;
  scrim.hidden = !visible;
  menu.setAttribute('aria-expanded', String(compactLayout.matches ? visible : !shell.classList.contains('sidebar-collapsed')));
}

function openSidebar() {
  if (compactLayout.matches) setMobileSidebar(true);
  else shell.classList.remove('sidebar-collapsed');
  menu.setAttribute('aria-expanded', 'true');
  closeSidebarButton.focus();
}

function closeSidebar() {
  if (compactLayout.matches) setMobileSidebar(false);
  else {
    shell.classList.add('sidebar-collapsed');
    menu.setAttribute('aria-expanded', 'false');
  }
  menu.focus();
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  themeButton.setAttribute('aria-pressed', String(theme === 'dark'));
}

function initializeTheme() {
  try {
    applyTheme(localStorage.getItem(themeKey) === 'dark' ? 'dark' : 'light');
  } catch {
    applyTheme('light');
  }
}

function selectConversation(conversation, { closeNavigation = true } = {}) {
  active = conversation;
  window.knowledgeUI?.closeSources();
  if (closeNavigation) setMobileSidebar(false);
  render();
  if (!conversation.loaded && !conversation.loading) loadConversation(conversation);
}

function conversationFrom(summary = {}) {
  return {
    id: summary.id ?? crypto.randomUUID(),
    title: summary.title ?? '新对话',
    draft: '',
    image: null,
    readingImage: false,
    entries: [],
    revision: summary.revision ?? 0,
    loaded: !summary.revision,
    loading: false,
    deleting: false,
    pending: null,
    error: '',
  };
}

function newConversation() {
  searchHistory.value = '';
  const empty = conversations.find((conversation) => !conversation.revision && !conversation.pending && !conversation.draft && !conversation.image && !conversation.readingImage);
  if (empty) return selectConversation(empty);
  const conversation = conversationFrom();
  conversations.unshift(conversation);
  selectConversation(conversation);
}

async function requestHistory(path = '', method = 'GET') {
  const response = await fetch(`/api/conversations${path}`, {
    method,
    headers: { 'X-Local-Profile': profile.id },
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

async function loadConversation(conversation) {
  conversation.loading = true;
  conversation.error = '';
  if (active === conversation) render();
  try {
    const saved = await requestHistory(`/${conversation.id}`);
    Object.assign(conversation, saved, { loaded: true });
    return true;
  } catch (failure) {
    conversation.error = failure.message;
    return false;
  } finally {
    conversation.loading = false;
    if (active === conversation) render();
  }
}

async function restoreHistory() {
  historyRequested = true;
  const initial = active;
  try {
    const result = await requestHistory();
    const known = new Set(conversations.map((conversation) => conversation.id));
    const saved = result.conversations.filter(({ id }) => !known.has(id)).map(conversationFrom);
    conversations.push(...saved);
    if (saved.length && active === initial && !initial.revision && !initial.pending && !initial.draft &&
        !initial.image && !initial.readingImage) {
      conversations.splice(conversations.indexOf(initial), 1);
      selectConversation(saved[0], { closeNavigation: false });
    } else {
      renderThreads();
    }
  } catch {
    historyRequested = false;
    document.querySelector('#history-note').textContent = '历史记录暂时不可用';
  }
}

function renderThreads() {
  const query = searchHistory.value.trim().toLocaleLowerCase();
  const filtered = conversations.filter(({ title }) => title.toLocaleLowerCase().includes(query));
  const focusedId = threads.contains(document.activeElement) ? document.activeElement.dataset.conversation : null;
  threads.replaceChildren();
  for (const conversation of filtered) {
    const row = element('button', 'thread');
    row.type = 'button';
    row.dataset.conversation = conversation.id;
    row.title = conversation.title;
    row.setAttribute('aria-current', String(conversation === active));
    const icon = element('span', 'thread-icon');
    icon.setAttribute('aria-hidden', 'true');
    row.append(icon, element('span', '', conversation.title));
    row.addEventListener('click', () => {
      const wasMobile = compactLayout.matches;
      selectConversation(conversation);
      if (wasMobile) menu.focus();
    });
    threads.append(row);
    if (focusedId === conversation.id && !compactLayout.matches) row.focus({ preventScroll: true });
  }
  if (!filtered.length) threads.append(element('p', 'threads-empty', query ? '没有匹配的对话' : '暂无对话'));
}

function renderInline(destination, text) {
  for (const part of text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g)) {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      destination.append(element('strong', '', part.slice(2, -2)));
    } else if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      destination.append(element('code', '', part.slice(1, -1)));
    } else {
      destination.append(document.createTextNode(part));
    }
  }
}

function messageMeta(user, model) {
  const meta = element('div', 'message-meta');
  if (!user) {
    const mark = element('span', 'mark mark-small');
    mark.setAttribute('aria-hidden', 'true');
    for (let i = 0; i < 4; i += 1) mark.append(element('i'));
    meta.append(mark);
  }
  meta.append(element('span', 'message-label', user ? '你' : '本地助手'));
  if (!user && model) meta.append(element('span', 'message-model', modelLabel(model)));
  return meta;
}

async function saveGeneratedDocument(session, item, button) {
  button.disabled = true;
  try {
    await downloadLocalArtifact(`/api/conversations/${session}/documents/${item.id}`, item.filename);
  } catch (failure) {
    if (active.id === session) {
      active.error = failure.message || '无法下载文件，请稍后重试。';
      render();
    }
  } finally {
    button.disabled = false;
  }
}

async function downloadLocalArtifact(path, filename) {
  const response = await fetch(path, { headers: { 'X-Local-Profile': profile.id } });
  if (!response.ok) {
    const failure = await response.json();
    throw new Error(failure.error || '无法下载文件。');
  }
  const href = URL.createObjectURL(await response.blob());
  const anchor = document.createElement('a');
  anchor.href = href;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
  announcement.textContent = `正在下载 ${filename}`;
}

function messageNode(entry, index) {
  const user = entry.role === 'user';
  const article = element('article', `message ${user ? 'message-user' : 'message-assistant'}`);
  const body = element('div', 'message-body');
  article.append(messageMeta(user, entry.model), body);
  if (user) {
    body.textContent = entry.content;
    if (entry.image_name) {
      const attachment = element('span', 'chat-image-name', entry.image_name);
      if (entry.image_preview) {
        const image = element('img', 'chat-image');
        image.src = entry.image_preview;
        image.alt = entry.image_name;
        body.prepend(image);
      }
      body.append(attachment);
    }
    if (Number.isInteger(index) && window.personalUI && entry.content.length <= 650) {
      const save = element('button', 'copy-button memory-candidate-button', '存为记忆候选');
      save.type = 'button';
      const source = { id: active.id, revision: active.revision, index };
      save.addEventListener('click', () => window.personalUI.candidateFromChat(source));
      article.append(save);
    }
  } else {
    if (entry.rag && window.knowledgeUI) {
      window.knowledgeUI.renderAnswer(body, entry);
    } else {
      const blocks = entry.content.split(/```[^\n]*\n([\s\S]*?)```/g);
      for (const [index, block] of blocks.entries()) {
        if (index % 2) {
          const pre = element('pre');
          pre.append(element('code', '', block.trimEnd()));
          body.append(pre);
        } else {
          renderInline(body, block);
        }
      }
    }
    if (entry.documents?.length) {
      const attachments = element('div', 'message-documents');
      const session = active.id;
      for (const item of entry.documents) {
        const row = element('div', 'message-document');
        const download = element('button', 'rag-button', item.format === 'pdf' ? '下载 PDF' : '下载 Word');
        download.type = 'button';
        download.addEventListener('click', () => saveGeneratedDocument(session, item, download));
        row.append(element('span', 'message-document-name', item.filename), download);
        attachments.append(row);
      }
      article.append(attachments);
    }
    if (entry.workflow_id && window.workflowUI) {
      article.append(window.workflowUI.chatCard(entry.workflow_id));
    }
    if (entry.web_sources?.length) {
      const sources = element('section', 'rag-panel workflow-chat-card');
      sources.append(element('strong', '', '维基百科来源'));
      for (const item of entry.web_sources) {
        if (!/^https:\/\/(?:zh|en)\.wikipedia\.org\/\?curid=\d+$/.test(item.url)) continue;
        const result = element('div', 'rag-evidence');
        const link = element('a', '', item.title);
        link.href = item.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        result.append(link, element('p', 'rag-muted', item.snippet));
        sources.append(result);
      }
      article.append(sources);
    }
    const actions = element('div', 'message-actions');
    if (entry.route && window.knowledgeUI) actions.append(window.knowledgeUI.routeLabel(entry.route));
    if (entry.model_fallback) {
      const fallback = entry.model_fallback;
      const reason = {model_unavailable: '首选模型不可用', model_backend: '首选模型调用失败'}[fallback.reason] ?? '首选模型异常';
      const label = element('span', 'tool-chip', `已切换至 ${modelLabel(fallback.used)}`);
      label.title = reason;
      actions.append(label, element('span', 'rag-muted', reason));
    }
    if (entry.trace_id && window.knowledgeUI) {
      const details = element('button', 'copy-button', '查看执行详情');
      details.type = 'button';
      details.addEventListener('click', () => window.knowledgeUI.showTrace(entry.trace_id, entry.route));
      actions.append(details);
    }
    if (entry.memory_used?.length && window.personalUI) {
      const link = element('button', 'copy-button', `记忆参考 · ${entry.memory_used.length} 条`);
      link.type = 'button';
      link.title = entry.memory_used.map(item => item.title).join('、');
      link.addEventListener('click', () => window.workspaceNavigation.select('memory'));
      actions.append(link);
    }
    if (entry.memory_candidate && window.personalUI) {
      const label = { candidate: '记忆候选待确认', duplicate: '相同记忆已存在', blocked: '疑似敏感内容，未保存记忆' }[entry.memory_candidate];
      if (label) {
        const proposal = element('button', 'copy-button', label);
        proposal.type = 'button';
        proposal.addEventListener('click', () => window.workspaceNavigation.select('memory'));
        actions.append(proposal);
      }
    }
    if (entry.rag && window.knowledgeUI) {
      const sources = element('button', 'copy-button', '引用与检索结果');
      sources.type = 'button';
      sources.addEventListener('click', () => window.knowledgeUI.showSources(entry.rag));
      actions.append(sources);
    }
    const labels = { search_notes: '已查项目资料', match_job: '已对照岗位要求' };
    for (const tool of entry.tools ?? []) {
      if (Object.hasOwn(labels, tool)) actions.append(element('span', 'tool-chip', labels[tool]));
    }
    if (entry.tool_trace?.length && window.toolsUI) article.append(window.toolsUI.renderTrace(entry.tool_trace));
    if (entry.approval_id && window.toolsUI) {
      const review = element('button', 'copy-button tool-review-link', '查看创建任务审批');
      review.type = 'button';
      review.addEventListener('click', () => window.toolsUI.showApproval(entry.approval_id));
      actions.append(review);
    }
    if (navigator.clipboard?.writeText) {
      const copy = element('button', 'copy-button', '复制回复');
      copy.type = 'button';
      copy.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(entry.content);
          copy.textContent = '已复制';
          announcement.textContent = '已复制回复。';
        } catch {
          copy.textContent = '复制失败';
          announcement.textContent = '复制失败，请手动选择回复文字。';
        }
        setTimeout(() => { copy.textContent = '复制回复'; }, 1500);
      });
      actions.append(copy);
    }
    if (actions.childElementCount) article.append(actions);
  }
  return article;
}

function renderMessages() {
  const hasMessages = Boolean(active.revision || active.entries.length || active.pending);
  workspace.classList.toggle('show-welcome', !hasMessages);
  welcome.hidden = hasMessages;
  suggestions.hidden = hasMessages;
  messages.hidden = !hasMessages;
  messages.replaceChildren(...active.entries.map(messageNode));
  if (active.loading && !active.entries.length) {
    messages.append(element('p', 'history-state', '正在读取聊天记录…'));
  }
  if (active.pending) {
    const image = active.pending.image;
    messages.append(messageNode({ role: 'user', content: active.pending.question,
      image_name: image?.name, image_preview: image?.preview }));
    const pending = element('article', 'message message-pending');
    const body = element('div', 'message-body');
    body.classList.toggle('stream-draft', Boolean(active.pending.streamId));
    if (active.pending.delta) body.textContent = active.pending.delta;
    else body.append(element('span', 'pulse'), active.pending.rag ? '正在检索知识库并核对证据…'
      : active.pending.thinking ? '正在思考…' : '正在生成回复…');
    pending.append(messageMeta(false, active.pending.model), body);
    messages.append(pending);
  }
  scrollArea.scrollTop = scrollArea.scrollHeight;
}

function updateComposer() {
  const model = models.get(modelSelect.value);
  const unavailable = generating || !active.loaded || active.loading || active.deleting || active.readingImage || !model;
  sendButton.disabled = unavailable || (!prompt.value.trim() && !active.image);
  const stoppable = Boolean(active.pending?.streamId);
  sendButton.hidden = stoppable;
  stopStreamButton.hidden = !stoppable;
  stopStreamButton.disabled = Boolean(active.pending?.stopping);
  stopStreamButton.textContent = active.pending?.stopping ? '正在停止…' : '停止生成';
  imageButton.disabled = unavailable;
  imageButton.title = model?.vision ? '添加图片' : '请选择支持图片的模型';
  modelSelect.disabled = generating || models.size === 0;
  think.disabled = !model?.thinking;
  think.checked = !think.disabled && thinkingPreference;
  think.closest('label').title = think.disabled ? '当前模型未提供思考模式' : '为复杂问题启用思考模式';
  prompt.style.height = 'auto';
  prompt.style.height = `${prompt.scrollHeight}px`;
}

function render() {
  renderThreads();
  renderMessages();
  prompt.value = active.draft;
  error.textContent = active.error;
  error.hidden = !active.error;
  historyActions.hidden = !active.entries.length;
  exportButton.disabled = active.deleting;
  deleteButton.hidden = !persistentHistory;
  deleteButton.disabled = generating || active.deleting;
  const image = active.pending ? null : active.image;
  imagePreview.hidden = !image;
  if (image) {
    imageThumbnail.src = image.preview;
    imageName.textContent = image.name;
  } else {
    imageThumbnail.removeAttribute('src');
    imageName.textContent = '';
  }
  updateComposer();
}

function modelLabel(name = '') {
  return models.get(name)?.label ?? (name.endsWith(':latest') ? name.slice(0, -7) : name);
}

function updateModels(installed, defaultModel, status) {
  const previousNames = [...models.keys()];
  models = new Map(installed.map((model) => [model.name, model]));
  const names = [...models.keys()];
  if (names.length || previousNames.length) {
    const selected = models.has(preferredModel) ? preferredModel : defaultModel;
    if (names.join('\n') !== previousNames.join('\n')) {
      modelSelect.replaceChildren(...installed.map((model) => {
        const option = element('option', '', modelLabel(model.name) + (model.vision ? ' · 支持图片' : ''));
        option.value = model.name;
        return option;
      }));
    }
    modelSelect.value = selected;
  }
  if (!names.length) {
    const label = status === 'missing' ? '没有可用的本地模型' : 'Ollama 未连接';
    modelSelect.replaceChildren(element('option', '', label));
    modelSelect.options[0].value = '';
  }
  updateModelControls();
}

function updateModelControls() {
  const model = models.get(modelSelect.value);
  modelSelect.title = model ? `${modelLabel(model.name)} · ${model.tools ? '支持工具调用' : '普通对话'}` : '当前没有可用模型';
  updateComposer();
}

async function encodeChatImage(file) {
  if (file.type ? !['image/png', 'image/jpeg', 'image/webp'].includes(file.type) : !/\.(png|jpe?g|webp)$/i.test(file.name)) {
    throw new Error('请选择 PNG、JPEG 或 WebP 图片。');
  }
  if (file.size > 12 * 1024 * 1024) throw new Error('请选择小于 12 MB 的原图。');
  let bitmap;
  try {
    bitmap = await createImageBitmap(file);
  } catch {
    throw new Error('无法读取这张图片，请选择 PNG、JPEG 或 WebP 图片。');
  }
  try {
    const scale = Math.min(1, 1920 / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const context = canvas.getContext('2d');
    context.fillStyle = '#ffffff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const preview = canvas.toDataURL('image/jpeg', 0.92);
    const data = preview.slice('data:image/jpeg;base64,'.length);
    if (!data || data.length > 4 * 1024 * 1024) throw new Error('这张图片压缩后仍然太大，请裁小后重试。');
    return { name: file.name, data, preview };
  } finally {
    bitmap.close();
  }
}

async function refreshStatus() {
  const status = document.querySelector('#status');
  const statusText = document.querySelector('#status-text');
  try {
    const response = await fetch('/api/status');
    if (!response.ok) throw new Error();
    const info = await response.json();
    routingAvailable = info.routing === true;
    capabilities = { controls: info.stream_control === true, workflows: info.workflows === true, skills: info.skills === true };
    routeSelect.hidden = !routingAvailable;
    prompt.maxLength = routingAvailable && ['auto', 'rag'].includes(routeSelect.value) ? 2500 : 12000;
    persistentHistory = info.history === true;
    const installed = info.models ?? (info.status === 'ready' ? [{ name: info.model, tools: true, thinking: true }] : []);
    updateModels(installed, info.model, info.status);
    status.dataset.state = info.status;
    statusText.textContent = { ready: info.ollama_online === false ? '本地优化版可用' : 'Ollama 已连接',
      offline: 'Ollama 未连接', missing: '没有本地聊天模型' }[info.status];
    const historyNote = document.querySelector('#history-note');
    historyNote.textContent = persistentHistory && profile.reusable ? '对话历史保存在本机' : '对话在当前页面可见';
    deleteButton.hidden = !persistentHistory;
    if (persistentHistory && !historyRequested) restoreHistory();
  } catch {
    updateModels([], '', 'offline');
    status.dataset.state = 'offline';
    statusText.textContent = '网页服务未连接';
  }
}

async function sendMessage(event) {
  event.preventDefault();
  const image = active.image;
  const question = prompt.value.trim() || (image ? '请描述这张图片，并列出能清楚读到的关键信息。' : '');
  const model = models.get(modelSelect.value);
  if (!question || !model || generating || !active.loaded || active.loading || active.deleting || active.readingImage) return;
  const route = routeSelect.value;
  const rag = !routingAvailable || route === 'rag' ? window.knowledgeUI?.scope() : null;
  if (routingAvailable && route === 'rag' && !rag) {
    window.knowledgeUI?.chooseScope();
    return;
  }
  if (image && (!model.vision || rag)) {
    active.error = rag ? '请切回普通对话后发送图片。' : '请先在顶部选择支持图片的模型。';
    render();
    return;
  }
  if ((rag || (routingAvailable && route === 'auto')) && question.length > 2500) {
    active.error = '自动识别和知识问答最多支持 2500 个字符。长文本可切换到普通聊天或工具任务。';
    render();
    return;
  }

  const conversation = active;
  const thinking = model.thinking && think.checked;
  const useStream = capabilities.controls && route === 'chat' && !image && model.streaming && chatSettings.stream;
  const fallback = capabilities.controls && route === 'chat' && chatSettings.fallback !== model.name &&
    models.has(chatSettings.fallback) && (!image || models.get(chatSettings.fallback).vision) ? chatSettings.fallback : '';
  generating = true;
  const pending = { question, thinking, model: model.name, rag, image, streamId: useStream ? crypto.randomUUID() : '',
    delta: '', stopping: false, cancelConfirmed: false };
  conversation.pending = pending;
  conversation.draft = '';
  conversation.error = '';
  render();
  announcement.textContent = '本地助手正在生成回复。';

  try {
    const response = await fetch(useStream ? '/api/chat/stream' : '/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Local-Profile': profile.id },
      body: JSON.stringify({
        session: conversation.id, message: question, revision: conversation.revision, think: thinking, model: model.name,
        ...(routingAvailable ? { route } : {}),
        ...(fallback ? { fallback_model: fallback } : {}),
        ...(useStream ? { stream_id: pending.streamId } : {}),
        ...(rag ? { rag } : {}),
        ...(image ? { image: { name: image.name, data: image.data } } : {}),
      }),
    });
    const result = response.headers.get('content-type')?.startsWith('text/event-stream')
      ? await consumeChatStream(response, delta => appendChatDelta(conversation, pending, delta)) : await response.json();
    const code = result.status ?? response.status;
    if (code === 409 && !result.code && persistentHistory && await loadConversation(conversation)) {
      throw new Error('已加载最新对话。请核对后重新发送。');
    }
    if (result.code === 'stream_cancelled') pending.cancelConfirmed = true;
    if (code >= 400) throw new Error(result.error);
    if (image) {
      for (const entry of conversation.entries) delete entry.image_preview;
      conversation.image = null;
    }
    conversation.entries.push(
      { role: 'user', content: question, ...(image ? { image_name: image.name, image_preview: image.preview } : {}) },
      { role: 'assistant', content: result.answer, tools: result.tools, model: result.model ?? model.name, rag: result.rag,
        memory_used: result.memory_used, memory_candidate: result.memory_candidate, approval_id: result.approval_id,
        tool_trace: result.tool_trace, documents: result.documents, route: result.route, trace_id: result.trace_id,
        model_fallback: result.model_fallback, workflow_id: result.workflow_id, web_sources: result.web_sources },
    );
    conversation.revision = result.revision;
    if (conversation.revision === 1) conversation.title = question.replace(/\s+/g, ' ').slice(0, 36);
    announcement.textContent = '本地助手已回复。';
    if (result.approval_id) window.toolsUI?.updateCount();
    if (rag && result.rag && conversation === active) window.knowledgeUI?.showSources(result.rag, null, false);
  } catch (failure) {
    if (!conversation.draft) conversation.draft = question;
    conversation.error = pending.cancelConfirmed ? '已停止生成，提问已恢复到输入框。'
      : failure instanceof TypeError ? '无法连接网页服务，请确认服务正在运行。' : failure.message;
    announcement.textContent = '';
  } finally {
    conversation.pending = null;
    generating = false;
    render();
  }
}

function appendChatDelta(conversation, pending, delta) {
  if (typeof delta !== 'string') return;
  pending.delta += delta;
  if (active !== conversation) return;
  const draft = messages.querySelector('.stream-draft');
  if (!draft) return;
  const nearBottom = scrollArea.scrollHeight - scrollArea.scrollTop - scrollArea.clientHeight < 100;
  draft.textContent = pending.delta;
  if (nearBottom) scrollArea.scrollTop = scrollArea.scrollHeight;
}

async function consumeChatStream(response, onDelta) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let result;
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop();
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/);
        const event = lines.find(line => line.startsWith('event: '))?.slice(7);
        const data = lines.filter(line => line.startsWith('data: ')).map(line => line.slice(6)).join('\n');
        if (!data) continue;
        const payload = JSON.parse(data);
        if (event === 'delta') onDelta(payload.text);
        else if (event === 'result' || event === 'error') result = payload;
      }
      if (done) break;
    }
    if (!result) throw new Error('生成连接提前结束，请核对会话后重试。');
    return result;
  } finally {
    reader.releaseLock();
  }
}

async function stopActiveStream() {
  const conversation = active;
  const pending = conversation.pending;
  if (!pending?.streamId || pending.stopping) return;
  pending.stopping = true;
  updateComposer();
  try {
    // A stop press can arrive before the request has acquired the server lock.
    for (let attempt = 0; attempt < 4 && conversation.pending === pending; attempt++) {
      const response = await fetch('/api/chat/stream/cancel', {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Local-Profile': profile.id },
        body: JSON.stringify({ stream_id: pending.streamId }),
      });
      if (response.ok) {
        pending.cancelConfirmed = true;
        announcement.textContent = '正在停止本机生成。';
        return;
      }
      if (response.status !== 409) throw new Error('暂时无法停止生成，请重试。');
      await new Promise(resolve => setTimeout(resolve, 100));
    }
  } catch (failure) {
    if (conversation.pending === pending) conversation.error = failure.message;
  } finally {
    if (conversation.pending === pending && !pending.cancelConfirmed) {
      pending.stopping = false;
      if (active === conversation) render();
    }
  }
}
function exportConversation() {
  const { title, entries } = active;
  if (!entries.length) return;
  const text = [`# ${title}`, ...entries.map((entry) => {
    const role = entry.role === 'user' ? '你' : `本地助手 · ${modelLabel(entry.model)}`;
    const references = entry.rag?.citations.map(({id, number}) => {
      const candidate = entry.rag.candidates.find(item => item.id === id);
      return candidate ? `[${number}] ${candidate.name} · ${candidate.location} · v${candidate.version}` : '';
    }).filter(Boolean).join('\n') ?? '';
    const attachment = entry.image_name ? `\n\n图片 · ${entry.image_name}` : '';
    return `## ${role}\n\n${entry.content}${attachment}${references ? '\n\n' + references : ''}`;
  })].join('\n\n');
  const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `${title.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').replace(/[. ]+$/, '') || '对话'}.md`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function deleteConversation() {
  const conversation = active;
  if (generating || conversation.deleting || !persistentHistory || !conversation.entries.length) return;
  if (!window.confirm(`删除「${conversation.title}」的本机记录？`)) return;
  conversation.deleting = true;
  render();
  try {
    await requestHistory(`/${conversation.id}`, 'DELETE');
    conversations.splice(conversations.indexOf(conversation), 1);
    if (active === conversation) {
      if (conversations.length) selectConversation(conversations[0]);
      else newConversation();
    }
  } catch (failure) {
    conversation.error = failure.message;
  } finally {
    conversation.deleting = false;
    render();
  }
}

document.querySelector('#new-chat').addEventListener('click', () => {
  newConversation();
  prompt.focus();
});
menu.addEventListener('click', openSidebar);
closeSidebarButton.addEventListener('click', closeSidebar);
scrim.addEventListener('click', closeSidebar);
compactLayout.addEventListener('change', () => {
  const restoreFocus = sidebar.contains(document.activeElement);
  setMobileSidebar(false);
  if (restoreFocus && (compactLayout.matches || shell.classList.contains('sidebar-collapsed'))) menu.focus();
});
searchHistory.addEventListener('input', renderThreads);
themeButton.addEventListener('click', () => {
  const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  applyTheme(theme);
  try { localStorage.setItem(themeKey, theme); } catch { /* Theme lasts for this page. */ }
});
modelSelect.addEventListener('change', () => {
  window.chatModelSettings.change('primary', modelSelect.value);
});
stopStreamButton.addEventListener('click', stopActiveStream);
routeSelect.addEventListener('change', () => {
  active.error = '';
  prompt.maxLength = ['auto', 'rag'].includes(routeSelect.value) ? 2500 : 12000;
  prompt.placeholder = routeSelect.value === 'rag' ? '向所选知识库提问…' : '给本地助手发消息…';
  if (routeSelect.value === 'rag') window.knowledgeUI?.chooseScope();
  render();
});
imageButton.addEventListener('click', () => {
  const scoped = routingAvailable ? routeSelect.value === 'rag' : window.knowledgeUI?.scope();
  if (!models.get(modelSelect.value)?.vision || scoped) {
    active.error = scoped ? '请选择自动识别或普通聊天后添加图片。' : '请先在顶部选择支持图片的模型。';
    render();
    return;
  }
  imageInput.click();
});
imageInput.addEventListener('change', async () => {
  const file = imageInput.files[0];
  imageInput.value = '';
  if (!file) return;
  const conversation = active;
  conversation.readingImage = true;
  updateComposer();
  try {
    conversation.image = await encodeChatImage(file);
    conversation.error = '';
  } catch (failure) {
    conversation.error = failure.message;
  } finally {
    conversation.readingImage = false;
    if (conversation === active) render();
  }
});
document.querySelector('#remove-chat-image').addEventListener('click', () => {
  active.image = null;
  active.error = '';
  render();
  imageButton.focus();
});
think.addEventListener('change', () => {
  thinkingPreference = think.checked;
});
exportButton.addEventListener('click', exportConversation);
deleteButton.addEventListener('click', deleteConversation);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !scrim.hidden) {
    event.preventDefault();
    closeSidebar();
  }
  if (event.key === 'Tab' && !scrim.hidden) {
    const controls = [...sidebar.querySelectorAll('button:not(:disabled), input')].filter((node) => node.getClientRects().length);
    const first = controls[0];
    const last = controls.at(-1);
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first?.focus();
    }
  }
});
for (const button of document.querySelectorAll('[data-prompt]')) {
  button.addEventListener('click', () => {
    if (button.dataset.route) routeSelect.value = button.dataset.route;
    active.draft = button.dataset.prompt;
    prompt.value = active.draft;
    updateComposer();
    prompt.focus();
  });
}
prompt.addEventListener('input', () => {
  active.draft = prompt.value;
  updateComposer();
});
prompt.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    if (!sendButton.disabled) form.requestSubmit();
  }
});
form.addEventListener('submit', sendMessage);

initializeTheme();
newConversation();
refreshStatus();
window.setInterval(refreshStatus, 20_000);
