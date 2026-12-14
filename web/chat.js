const sidebar = document.querySelector('#sidebar');
const menu = document.querySelector('#menu');
const scrim = document.querySelector('#scrim');
const threads = document.querySelector('#threads');
const welcome = document.querySelector('#welcome');
const messages = document.querySelector('#messages');
const scrollArea = document.querySelector('#scroll-area');
const form = document.querySelector('#chat-form');
const prompt = document.querySelector('#prompt');
const sendButton = document.querySelector('#send');
const think = document.querySelector('#think');
const modelSelect = document.querySelector('#model-select');
const error = document.querySelector('#error');
const announcement = document.querySelector('#announcement');
const historyActions = document.querySelector('#history-actions');
const exportButton = document.querySelector('#export-chat');
const deleteButton = document.querySelector('#delete-chat');
const profileKey = 'local-ollama-assistant-profile';
const profile = getProfile();

const conversations = [];
let active;
let generating = false;
let models = new Map();
let preferredModel = '';
let thinkingPreference = false;
let persistentHistory = false;
let historyRequested = false;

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

function setSidebar(open) {
  sidebar.classList.toggle('is-open', open);
  menu.setAttribute('aria-expanded', String(open));
  menu.setAttribute('aria-label', open ? '关闭对话侧栏' : '打开对话侧栏');
  scrim.hidden = !open;
}

function selectConversation(conversation) {
  active = conversation;
  setSidebar(false);
  render();
  if (!conversation.loaded && !conversation.loading) loadConversation(conversation);
}

function conversationFrom(summary = {}) {
  return {
    id: summary.id ?? crypto.randomUUID(),
    title: summary.title ?? '新对话',
    draft: '',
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
  const empty = conversations.find((conversation) => !conversation.revision && !conversation.pending && !conversation.draft);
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
    if (saved.length && active === initial && !initial.revision && !initial.pending && !initial.draft) {
      conversations.splice(conversations.indexOf(initial), 1);
      selectConversation(saved[0]);
    } else {
      renderThreads();
    }
  } catch {
    historyRequested = false;
    document.querySelector('#history-note').textContent = '历史记录暂时不可用';
  }
}

function renderThreads() {
  threads.replaceChildren();
  for (const conversation of conversations) {
    const row = element('button', 'thread');
    row.type = 'button';
    row.setAttribute('aria-current', String(conversation === active));
    const icon = element('span', 'thread-icon');
    icon.setAttribute('aria-hidden', 'true');
    row.append(icon, element('span', '', conversation.title));
    row.addEventListener('click', () => selectConversation(conversation));
    threads.append(row);
  }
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

function messageNode(entry) {
  const user = entry.role === 'user';
  const article = element('article', `message ${user ? 'message-user' : 'message-assistant'}`);
  const body = element('div', 'message-body');
  article.append(element('div', 'message-label', user ? '你' : `本地助手 · ${modelLabel(entry.model)}`), body);
  if (user) {
    body.textContent = entry.content;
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
    const labels = { search_notes: '已查项目资料', match_job: '已对照岗位要求' };
    for (const tool of entry.tools) {
      if (Object.hasOwn(labels, tool)) article.append(element('span', 'tool-chip', labels[tool]));
    }
  }
  return article;
}

function renderMessages() {
  const hasMessages = Boolean(active.revision || active.entries.length || active.pending);
  welcome.hidden = hasMessages;
  messages.hidden = !hasMessages;
  messages.replaceChildren(...active.entries.map(messageNode));
  if (active.loading && !active.entries.length) {
    messages.append(element('p', 'history-state', '正在读取聊天记录…'));
  }
  if (active.pending) {
    messages.append(messageNode({ role: 'user', content: active.pending.question }));
    const pending = element('article', 'message message-pending');
    const body = element('div', 'message-body');
    body.append(element('span', 'pulse'), active.pending.thinking ? '正在思考…' : '正在生成回复…');
    pending.append(element('div', 'message-label', `本地助手 · ${modelLabel(active.pending.model)}`), body);
    messages.append(pending);
  }
  scrollArea.scrollTop = scrollArea.scrollHeight;
}

function updateComposer() {
  const model = models.get(modelSelect.value);
  sendButton.disabled = generating || !active.loaded || active.loading || active.deleting || !model || !prompt.value.trim();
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
  updateComposer();
}

function modelLabel(name) {
  return name.endsWith(':latest') ? name.slice(0, -7) : name;
}

function updateModels(installed, defaultModel, status) {
  const previousNames = [...models.keys()];
  models = new Map(installed.map((model) => [model.name, model]));
  const names = [...models.keys()];
  if (names.length || previousNames.length) {
    const selected = models.has(preferredModel) ? preferredModel : defaultModel;
    if (names.join('\n') !== previousNames.join('\n')) {
      modelSelect.replaceChildren(...installed.map((model) => {
        const option = element('option', '', modelLabel(model.name));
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

async function refreshStatus() {
  const status = document.querySelector('#status');
  const statusText = document.querySelector('#status-text');
  try {
    const response = await fetch('/api/status');
    if (!response.ok) throw new Error();
    const info = await response.json();
    persistentHistory = info.history === true;
    const installed = info.models ?? (info.status === 'ready' ? [{ name: info.model, tools: true, thinking: true }] : []);
    updateModels(installed, info.model, info.status);
    status.dataset.state = info.status;
    statusText.textContent = { ready: 'Ollama 已连接', offline: 'Ollama 未连接', missing: '没有本地聊天模型' }[info.status];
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
  const question = prompt.value.trim();
  const model = models.get(modelSelect.value);
  if (!question || !model || generating || !active.loaded || active.loading || active.deleting) return;

  const conversation = active;
  const thinking = model.thinking && think.checked;
  generating = true;
  conversation.pending = { question, thinking, model: model.name };
  conversation.draft = '';
  conversation.error = '';
  render();
  announcement.textContent = '本地助手正在生成回复。';

  try {
    const response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Local-Profile': profile.id },
      body: JSON.stringify({
        session: conversation.id, message: question, revision: conversation.revision, think: thinking, model: model.name,
      }),
    });
    const result = await response.json();
    if (response.status === 409 && persistentHistory && await loadConversation(conversation)) {
      throw new Error('已加载最新对话。请核对后重新发送。');
    }
    if (!response.ok) throw new Error(result.error);
    conversation.entries.push(
      { role: 'user', content: question },
      { role: 'assistant', content: result.answer, tools: result.tools, model: result.model ?? model.name },
    );
    conversation.revision = result.revision;
    if (conversation.revision === 1) conversation.title = question.replace(/\s+/g, ' ').slice(0, 36);
    announcement.textContent = '本地助手已回复。';
  } catch (failure) {
    if (!conversation.draft) conversation.draft = question;
    conversation.error = failure instanceof TypeError ? '无法连接网页服务，请确认服务正在运行。' : failure.message;
    announcement.textContent = '';
  } finally {
    conversation.pending = null;
    generating = false;
    render();
  }
}

function exportConversation() {
  const { title, entries } = active;
  if (!entries.length) return;
  const text = [`# ${title}`, ...entries.map((entry) => {
    const role = entry.role === 'user' ? '你' : `本地助手 · ${modelLabel(entry.model)}`;
    return `## ${role}\n\n${entry.content}`;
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
menu.addEventListener('click', () => setSidebar(scrim.hidden));
scrim.addEventListener('click', () => setSidebar(false));
modelSelect.addEventListener('change', () => {
  preferredModel = modelSelect.value;
  updateModelControls();
});
think.addEventListener('change', () => {
  thinkingPreference = think.checked;
});
exportButton.addEventListener('click', exportConversation);
deleteButton.addEventListener('click', deleteConversation);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !scrim.hidden) {
    setSidebar(false);
    menu.focus();
  }
});
for (const button of document.querySelectorAll('[data-prompt]')) {
  button.addEventListener('click', () => {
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

newConversation();
refreshStatus();
window.setInterval(refreshStatus, 20_000);
