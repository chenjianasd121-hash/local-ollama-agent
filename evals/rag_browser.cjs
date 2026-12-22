// Run after installing Playwright in a test environment. No browser dependencies are needed by the app.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { mkdir, mkdtemp, realpath, rm } = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');

async function serverAddress(server) {
  const lines = readline.createInterface({ input: server.stdout });
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('Local test server did not start')), 12000);
    server.once('error', reject);
    server.once('exit', code => reject(new Error(`Local test server exited with ${code}`)));
    lines.on('line', line => {
      const found = /http:\/\/127\.0\.0\.1:\d+/.exec(line);
      if (found) {
        clearTimeout(timer);
        resolve(found[0]);
      }
    });
  });
}

async function run() {
  const root = path.resolve(__dirname, '..');
  const evidence = path.resolve(process.argv[2] ?? path.join(os.tmpdir(), 'agent-rag-browser-evidence'));
  await mkdir(evidence, { recursive: true });
  const scratch = await mkdtemp(path.join(os.tmpdir(), 'agent-rag-browser-'));
  const python = process.env.AGENT_TEST_PYTHON ?? path.join(root, '.venv', 'Scripts', 'python.exe');
  const server = spawn(python, ['-B', '-u', '-X', 'utf8', 'web_chat.py', '--port', '0', '--model', 'qwen3.5:4b', '--data-dir', scratch],
    { cwd: root, windowsHide: true, stdio: ['ignore', 'pipe', 'inherit'] });
  const stopped = new Promise(resolve => server.once('close', resolve));
  let browser;
  try {
    const address = await serverAddress(server);
    browser = await chromium.launch({ executablePath: process.env.AGENT_TEST_BROWSER, headless: true });
    const desktop = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await desktop.newPage();
    page.setDefaultTimeout(25000);
    const failures = [];
    page.on('pageerror', error => failures.push(error.message));
    const show = (locator, timeout) => locator.waitFor({ state: 'visible', timeout });
    const nav = (surface, label) => surface.getByRole('navigation', { name: '工作台导航' }).getByRole('button', { name: label, exact: true });
    await page.goto(address);
    await show(page.locator('#model-select:enabled'));
    await nav(page, '知识库').click();
    await show(page.getByText('还没有可使用的知识库。', { exact: false }));
    await page.getByRole('button', { name: '新建知识库' }).click();
    await page.getByRole('dialog').getByLabel('名称', { exact: true }).fill('前端验收');
    await page.getByRole('dialog').getByLabel('描述', { exact: true }).fill('浏览器自动化使用的合成验收资料');
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await show(page.getByText('前端验收', { exact: true }));
    await page.getByRole('button', { name: '查看文档', exact: true }).click();
    await show(page.getByText('这个知识库还没有文档。', { exact: true }));
    await page.getByRole('button', { name: '添加文档' }).click();
    const upload = { name: '极光任务看板.md', mimeType: 'text/markdown',
      buffer: Buffer.from('# 极光任务看板\n\n极光任务看板的页面组件库选用 Naive UI。') };
    await page.locator('input[type="file"]').setInputFiles(upload);
    await page.getByRole('dialog').getByLabel('标签（逗号分隔）').fill('前端');
    await page.getByRole('button', { name: '开始处理' }).click();
    await show(page.locator('.rag-table .rag-badge[data-state="ready"]'), 45000);
    await show(page.getByRole('heading', { name: '文档详情' }));
    await page.screenshot({ path: path.join(evidence, 'documents.png') });
    await nav(page, '对话').click();
    await page.getByRole('button', { name: '知识问答', exact: true }).click();
    await page.getByLabel('知识库', { exact: true }).selectOption({ label: '前端验收' });
    await page.getByLabel('限定文档').locator('option', { hasText: '极光任务看板.md' }).waitFor({ state: 'attached' });
    await page.getByLabel('检索方式').selectOption('hybrid');
    await page.getByRole('button', { name: '应用', exact: true }).click();
    await page.locator('#prompt').fill('极光任务看板采用哪个页面组件库？');
    await page.getByRole('button', { name: '发送消息' }).click();
    await show(page.getByRole('button', { name: '查看引用 1' }), 110000);
    await page.getByRole('button', { name: '查看引用 1' }).click();
    await show(page.locator('.rag-focused').getByRole('button', { name: '查看原文' }));
    assert.match(await page.locator('.message-assistant').innerText(), /Naive UI/);
    await page.screenshot({ path: path.join(evidence, 'citations.png') });
    await page.locator('.rag-focused').getByRole('button', { name: '查看原文' }).click();
    await show(page.getByRole('dialog').getByText(/Naive UI/));
    await page.getByRole('dialog').getByRole('button', { name: '关闭' }).click();
    await page.reload();
    await show(page.getByRole('button', { name: '查看引用 1' }));
    await page.getByRole('button', { name: '查看引用 1' }).click();
    await show(page.locator('.rag-focused .rag-quote'));
    const storage = await desktop.storageState();
    const touch = await browser.newContext({ storageState: storage, viewport: { width: 390, height: 844 },
      isMobile: true, hasTouch: true });
    const phone = await touch.newPage();
    phone.setDefaultTimeout(10000);
    phone.on('pageerror', error => failures.push(error.message));
    await phone.goto(address);
    await show(phone.getByRole('button', { name: '查看引用 1' }));
    await phone.getByRole('button', { name: '查看引用 1' }).click();
    await show(phone.locator('.rag-focused .rag-quote'));
    assert(await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    await phone.screenshot({ path: path.join(evidence, 'mobile.png') });
    assert.deepEqual(failures, []);
    console.log('PASS real upload, index progress, scoped Ollama answer, citation source, history restore, and mobile fit');
  } finally {
    if (browser) await browser.close();
    server.kill();
    await stopped;
    const temp = await realpath(os.tmpdir());
    const resolved = await realpath(scratch);
    if (/^agent-rag-browser-[a-z0-9]+$/i.test(path.relative(temp, resolved))) {
      await rm(resolved, { recursive: true, force: true });
    }
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
