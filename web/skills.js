(() => {
  'use strict';
  const root = document.querySelector('#skills-workspace');
  const tools = document.querySelector('#tools-workspace');
  let skills = [], selected = '', guide = '', problem = '', pending = false, loaded = false, revision = 0;

  function button(label, listener, cls = '') {
    const node = element('button', `rag-button ${cls}`.trim(), label);
    node.type = 'button';
    node.addEventListener('click', listener);
    return node;
  }

  async function api(path, method = 'GET', body) {
    const headers = { 'X-Local-Profile': profile.id };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const response = await fetch(path, {method, headers, body: body === undefined ? undefined : JSON.stringify(body)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Skills 请求失败。');
    return result;
  }

  async function load() {
    const seq = ++revision;
    try {
      const result = await api('/api/skills');
      if (seq !== revision || root.hidden) return;
      skills = result.skills;
      if (!skills.some(item => item.id === selected)) selected = skills[0]?.id ?? '';
      const current = skills.find(item => item.id === selected);
      const detail = current?.enabled ? await api(`/api/skills/${encodeURIComponent(current.id)}`) : null;
      if (seq !== revision || root.hidden) return;
      guide = detail?.guide ?? '';
      problem = '';
      loaded = true;
    } catch (failure) {
      if (seq !== revision || root.hidden) return;
      problem = failure.message;
    }
    render();
  }

  function render() {
    if (root.hidden) return;
    const header = element('header', 'rag-heading');
    const heading = element('div');
    heading.append(element('h1', '', 'Skills 管理'),
      element('p', 'rag-muted', '按工作区启用内置 Skill。启用的报告 Skill 可在创建知识报告时选择。'));
    const actions = element('div', 'rag-controls');
    actions.append(button('返回工具中心', () => window.workspaceNavigation.select('tools')), button('刷新', load));
    header.append(heading, actions);
    root.replaceChildren(header);
    if (problem) {
      const error = element('p', 'rag-alert', problem);
      error.setAttribute('role', 'alert');
      root.append(error);
    }
    if (!loaded) {
      if (!problem) root.append(element('p', 'rag-muted', '正在读取 Skill 配置…'));
      return;
    }
    const layout = element('div', 'lab-split lab-two studio-workflow-layout');
    const list = element('section', 'rag-panel rag-detail lab-card');
    list.append(element('h2', '', '内置 Skills'));
    if (!skills.length) list.append(element('p', 'rag-empty', '当前没有登记的内置 Skill。'));
    for (const item of skills) {
      const row = element('div', 'rag-toolbar studio-row');
      const select = button(item.title, () => {
        selected = item.id;
        load();
      }, 'rag-link');
      if (item.id === selected) select.setAttribute('aria-current', 'true');
      row.append(select, element('span', 'tool-chip', item.enabled ? '已启用' : '已停用'));
      list.append(row);
    }
    layout.append(list);
    const current = skills.find(item => item.id === selected);
    if (current) {
      const detail = element('section', 'rag-panel rag-detail lab-card');
      const toggle = button(current.enabled ? '停用 Skill' : '启用 Skill', () => change(current), 'rag-primary');
      toggle.disabled = pending;
      const controls = element('div', 'rag-controls');
      controls.append(toggle);
      detail.append(element('h2', '', current.title), element('p', 'rag-muted',
        current.applies_to === 'knowledge_report' ? '适用范围：知识库报告' : current.applies_to),
      controls, guide ? renderGuide(guide)
        : element('p', 'rag-muted', '启用后可查看手册，并在创建报告时选择本 Skill。'));
      layout.append(detail);
    }
    root.append(layout);
  }

  function renderGuide(markdown) {
    const body = element('div', 'skill-guide');
    let list = null;
    for (const line of markdown.split('\n').map(line => line.trim()).filter(Boolean)) {
      if (line.startsWith('- ')) {
        if (!list) {
          list = element('ul');
          body.append(list);
        }
        list.append(element('li', '', line.slice(2)));
      } else {
        list = null;
        if (!line.startsWith('# ')) body.append(element('p', '', line));
      }
    }
    return body;
  }

  async function change(skill) {
    if (pending) return;
    pending = true;
    ++revision;
    render();
    try {
      await api(`/api/skills/${encodeURIComponent(skill.id)}`, 'PATCH', {enabled: !skill.enabled});
      await load();
    } catch (failure) {
      problem = failure.message;
    } finally {
      pending = false;
      render();
      root.querySelector('.rag-primary')?.focus();
    }
  }

  window.skillsUI = {
    open() { tools.hidden = true; root.hidden = false; loaded = false; problem = ''; render(); load(); },
    close() { ++revision; root.hidden = true; },
  };
})();
