(() => {
  const button = document.querySelector('#sign-out');
  const message = document.querySelector('#account-message');
  let enabled = false;

  async function check() {
    try {
      const response = await fetch('/api/auth/status');
      if (!response.ok) return;
      const status = await response.json();
      enabled = status.enabled;
      button.hidden = !enabled;
      if (enabled && !status.authenticated) location.replace('/login');
    } catch { /* leave the workbench available after transient network errors */ }
  }

  button.addEventListener('click', async () => {
    if (!enabled) return;
    button.disabled = true;
    message.hidden = true;
    try {
      const response = await fetch('/api/auth/logout', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}',
      });
      if (!response.ok) throw new Error('退出登录失败，请重试。');
      location.replace('/login');
    } catch {
      message.textContent = '退出登录失败，请重试。';
      message.hidden = false;
      button.disabled = false;
    }
  });

  window.addEventListener('pageshow', check);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) void check(); });
  setInterval(check, 60_000);
})();
