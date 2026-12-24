(() => {
  const form = document.querySelector('#login-form');
  const username = document.querySelector('#username');
  const password = document.querySelector('#password');
  const remember = document.querySelector('#remember');
  const submit = document.querySelector('#login-submit');
  const feedback = document.querySelector('#login-feedback');
  const eye = document.querySelector('#toggle-password');
  const forgot = document.querySelector('#forgot-password');
  const recovery = document.querySelector('#recovery');
  const track = document.querySelector('#slide-track');
  const handle = document.querySelector('#slide-handle');
  const label = document.querySelector('#slide-label');
  const profileKey = 'local-ollama-assistant-profile';
  let setup = false;
  let sessionReady = false;
  let challenge = '';
  let ticket = '';
  let position = 0;
  let points = [0];
  let drag;
  let checking = false;
  let submitting = false;
  let challengeRequest;
  let ticketExpiry;

  async function request(path, data) {
    const response = await fetch('/api/auth/' + path, data === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '请求失败，请重试。');
    return result;
  }

  function explain(text = '') {
    feedback.textContent = text;
    feedback.hidden = !text;
  }

  function travel() {
    return Math.max(1, track.clientWidth - handle.offsetWidth);
  }

  function paint(value) {
    position = Math.min(100, Math.max(0, Math.round(value)));
    track.style.setProperty('--slide-position', (position / 100) * travel() + 'px');
    handle.setAttribute('aria-valuenow', position);
    handle.setAttribute('aria-valuetext', ticket ? '已完成' : position + '%');
  }

  function setState(state, text) {
    track.dataset.state = state;
    label.textContent = text;
    handle.setAttribute('aria-disabled', String(checking || Boolean(ticket)));
  }

  function resetSlider() {
    clearTimeout(ticketExpiry);
    ticket = '';
    drag = undefined;
    points = [0];
    paint(0);
    setState('idle', '向右滑动完成验证');
  }

  function newChallenge() {
    if (!challengeRequest) {
      challenge = '';
      challengeRequest = request('slide', {}).then(result => { challenge = result.challenge; })
        .catch(error => explain(error.message)).finally(() => { challengeRequest = undefined; });
    }
    return challengeRequest;
  }

  function record(value) {
    paint(value);
    if (position === points.at(-1)) return;
    if (points.length >= 127) points.splice(1, 1);
    points.push(position);
  }

  async function complete() {
    if (checking || ticket) return;
    if (!challenge) {
      resetSlider();
      await newChallenge();
      explain('已准备新验证，请重新滑动。');
      return;
    }
    checking = true;
    setState('checking', '正在校验…');
    try {
      const result = await request('slide/verify', {challenge, points});
      challenge = '';
      ticket = result.ticket;
      paint(100);
      explain();
      ticketExpiry = setTimeout(() => {
        resetSlider();
        explain('验证已过期，请重新滑动。');
        void newChallenge();
      }, 115_000);
    } catch (error) {
      resetSlider();
      explain(error.message);
      void newChallenge();
    } finally {
      checking = false;
      if (ticket) setState('done', '验证通过');
      else setState('idle', '向右滑动完成验证');
    }
  }

  handle.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0 || checking || ticket || !sessionReady) return;
    if (!challenge) {
      void newChallenge();
      explain('正在准备验证，请稍后再滑动。');
      return;
    }
    explain();
    handle.focus();
    drag = {id: event.pointerId, start: event.clientX, initial: position};
    handle.setPointerCapture(event.pointerId);
    setState('dragging', '向右滑动完成验证');
  });

  handle.addEventListener('pointermove', event => {
    if (drag?.id === event.pointerId) record(drag.initial + (event.clientX - drag.start) / travel() * 100);
  });

  handle.addEventListener('pointerup', event => {
    if (drag?.id !== event.pointerId) return;
    record(drag.initial + (event.clientX - drag.start) / travel() * 100);
    drag = undefined;
    if (position >= 98) void complete();
    else resetSlider();
  });

  for (const name of ['pointercancel', 'lostpointercapture']) {
    handle.addEventListener(name, () => { if (drag) resetSlider(); });
  }

  handle.addEventListener('keydown', event => {
    const moves = {ArrowRight: 10, ArrowUp: 10, ArrowLeft: -10, ArrowDown: -10};
    if (!(event.key in moves) && event.key !== 'Home') return;
    event.preventDefault();
    if (checking || ticket || drag || !sessionReady) return;
    if (!challenge) { void newChallenge(); return; }
    if (event.key === 'Home') { resetSlider(); return; }
    explain();
    setState('dragging', '向右滑动完成验证');
    record(position + moves[event.key]);
    if (position >= 98) void complete();
  });

  window.addEventListener('resize', () => paint(position));

  eye.addEventListener('click', () => {
    const reveal = password.type === 'password';
    password.type = reveal ? 'text' : 'password';
    eye.setAttribute('aria-pressed', String(reveal));
    eye.setAttribute('aria-label', reveal ? '隐藏密码' : '显示密码');
  });
  forgot.addEventListener('click', () => {
    recovery.hidden = !recovery.hidden;
    forgot.setAttribute('aria-expanded', String(!recovery.hidden));
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submitting || !sessionReady) return;
    if (!ticket) {
      explain('请先完成滑动验证。');
      handle.focus();
      return;
    }
    submitting = true;
    submit.disabled = true;
    submit.textContent = setup ? '正在创建…' : '正在登录…';
    clearTimeout(ticketExpiry);
    explain();
    let profileHint = null;
    try { profileHint = localStorage.getItem(profileKey); } catch { /* storage may be disabled */ }
    try {
      const result = await request('login', {username: username.value, password: password.value,
        remember: remember.checked, setup, ticket, profile_hint: profileHint});
      try { localStorage.setItem(profileKey, result.profile); } catch { /* cookie still carries the session */ }
      location.replace('/');
    } catch (error) {
      resetSlider();
      explain(error.message);
      void newChallenge();
    } finally {
      submitting = false;
      submit.disabled = false;
      submit.textContent = setup ? '创建并登录' : '登录';
    }
  });

  request('status').then(status => {
    if (!status.enabled || status.authenticated) { location.replace('/'); return; }
    setup = status.setup_required;
    document.querySelector('#setup-note').hidden = !setup;
    document.querySelector('#login-title').textContent = setup ? '创建本机账号' : '账号登录';
    password.autocomplete = setup ? 'new-password' : 'current-password';
    submit.textContent = setup ? '创建并登录' : '登录';
    sessionReady = true;
    submit.disabled = false;
    void newChallenge();
  }).catch(error => explain(error.message));
})();
