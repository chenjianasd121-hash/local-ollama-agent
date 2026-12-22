// Browser verification of the real local API. Playwright is a test-only dependency.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');

async function readAddress(server) {
  const lines = readline.createInterface({input: server.stdout});
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('Test server did not start')), 12000);
    server.once('error', reject);
    server.once('exit', code => reject(new Error(`Test server exited with ${code}`)));
    lines.on('line', line => {
      const address = /http:\/\/127\.0\.0\.1:\d+/.exec(line)?.[0];
      if (address) {
        clearTimeout(timer);
        resolve(address);
      }
    });
  });
}

async function run() {
  const root = path.resolve(__dirname, '..');
  const evidence = path.resolve(process.argv[2] ?? path.join(os.tmpdir(), 'agent-personal-browser-evidence'));
  await fs.mkdir(evidence, {recursive: true});
  const scratch = await fs.mkdtemp(path.join(os.tmpdir(), 'agent-personal-browser-'));
  const python = process.env.AGENT_TEST_PYTHON || path.join(root, '.venv', 'Scripts', 'python.exe');
  const server = spawn(python, ['-B','-u','-X','utf8','web_chat.py','--port','0','--model','qwen3.5:4b','--data-dir',scratch],
    {cwd:root, windowsHide:true, stdio:['ignore','pipe','inherit']});
  const stopped = new Promise(resolve => server.once('close', resolve));
  let browser;
  try {
    const base = await readAddress(server);
    browser = await chromium.launch({executablePath: process.env.AGENT_TEST_BROWSER, headless: true});
    const context = await browser.newContext({viewport:{width:1440,height:900}});
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const show = (node, timeout) => node.waitFor({state:'visible', timeout});
    const nav = (target, label) => target.getByRole('navigation', {name:'工作台导航'}).getByRole('button', {name:label, exact:true});
    const form = page.getByRole('dialog');
    const save = () => form.getByRole('button', {name:'保存',exact:true}).click();
    await page.goto(base);
    await show(page.locator('#model-select:enabled'));
    await nav(page,'长期记忆').click();
    await show(page.getByText(/还没有记忆/));
    await page.getByRole('button',{name:/添加记忆/}).click();
    await form.getByLabel('名称',{exact:true}).fill('确认词偏好');
    await form.getByLabel('内容',{exact:true}).fill('我的演示确认词为 VIOLET-2890。在我问到演示确认词时，只回复这个编号。');
    await save();
    await show(page.getByRole('button',{name:'确认词偏好',exact:true}));
    await page.screenshot({path:path.join(evidence,'memory.png')});
    await nav(page,'对话').click();
    await page.locator('#prompt').fill('我的演示确认词是什么？只回复编号。');
    await page.getByRole('button',{name:'发送消息',exact:true}).click();
    await show(page.getByRole('button',{name:'记忆参考 · 1 条',exact:true}),110000);
    assert.match(await page.locator('.message-assistant').innerText(),/VIOLET-2890/);
    await page.screenshot({path:path.join(evidence,'chat-memory.png')});
    await page.getByRole('button',{name:'存为记忆候选',exact:true}).click();
    await form.getByRole('button',{name:'加入待确认',exact:true}).click();
    await page.getByRole('button',{name:'来自对话的候选'}).click();
    await show(page.getByText(/候选尚未确认/));
    await page.getByRole('button',{name:'查看来源',exact:true}).click();
    await show(form.getByText(/我的演示确认词是什么/));
    await form.getByRole('button',{name:'打开来源对话',exact:true}).click();
    await show(page.getByRole('button',{name:'记忆参考 · 1 条',exact:true}));
    await nav(page,'长期记忆').click();
    await page.getByRole('switch',{name:'对话使用记忆'}).click();
    await show(page.getByText('已暂停把长期记忆用于新对话。',{exact:true}));

    await nav(page,'任务管理').click();
    await show(page.getByText(/还没有任务/));
    await page.getByRole('button',{name:/新建任务/}).click();
    await form.getByLabel('任务名称').fill('浏览器验收');
    await form.getByLabel('说明（选填）').fill('以合成内容检查任务失败和恢复流程。');
    await form.getByLabel('优先级',{exact:true}).selectOption('high');
    await form.getByLabel('子任务（每行一项）').fill('检查状态\n保存报告');
    await save();
    await page.getByRole('button',{name:'开始处理'}).click();
    await page.getByRole('button',{name:'完成子任务 检查状态'}).click();
    await page.getByRole('button',{name:'记录失败'}).click();
    await form.getByLabel('失败原因').fill('测试输出目录不可写。');
    await form.getByRole('button',{name:'记录失败',exact:true}).click();
    await show(page.locator('.personal-detail .rag-alert').filter({hasText:'测试输出目录不可写'}));
    await page.screenshot({path:path.join(evidence,'tasks.png')});
    await page.getByRole('button',{name:'恢复任务'}).click();
    await form.getByRole('button',{name:'确认恢复'}).click();
    await show(page.getByRole('button',{name:'开始处理'}));
    assert.match(await page.locator('.personal-events').innerText(),/测试输出目录不可写/);
    assert.match(await page.locator('.personal-steps li').first().innerText(), /已完成/);
    await page.reload();
    await nav(page,'任务管理').click();
    await show(page.getByRole('button',{name:'开始处理'}));
    assert.match(await page.locator('.personal-detail').innerText(), /1 \/ 2 项/);

    const mobile = await browser.newContext({storageState:await context.storageState(), viewport:{width:390,height:844},isMobile:true,hasTouch:true});
    const phone = await mobile.newPage();
    phone.on('pageerror', error => errors.push(error.message));
    await phone.goto(base);
    await phone.locator('#menu').click();
    await nav(phone,'任务管理').click();
    await show(phone.getByRole('heading',{name:'任务管理',exact:true}));
    await show(phone.getByRole('button',{name:'开始处理'}));
    assert(await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    await phone.getByRole('button',{name:'深色主题'}).click();
    await phone.screenshot({path:path.join(evidence,'mobile.png')});
    assert.deepEqual(errors, []);
    console.log('PASS real memory UI and Qwen answer, review candidate, global switch, task fail/recover, reload, mobile and dark mode');
  } finally {
    if (browser) await browser.close();
    server.kill();
    await stopped;
    const temp = await fs.realpath(os.tmpdir());
    const actual = await fs.realpath(scratch);
    if (/^agent-personal-browser-[a-z0-9]+$/i.test(path.relative(temp, actual))) {
      await fs.rm(actual, {recursive:true,force:true});
    }
  }
}
run().catch(error => {console.error(error); process.exitCode = 1;});
