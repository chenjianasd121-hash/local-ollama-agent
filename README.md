# Local Ollama Agent · 个人 AI 工作台

基于 Python、SQLite 和 Ollama 的本机 Agent。支持多知识库检索与原文引用、工具调用和权限审批、带单位的计算、PDF/Word 报告、长期记忆、定时任务与执行追踪。日常使用只需要本地推理模型和嵌入模型。图片问答取决于所选模型，QLoRA 训练与接入可按需配置。

## Windows 快速启动

安装 Git、Python 3.10 或更新版本和 Ollama。打开 PowerShell，执行下面的命令。初次准备会安装网页依赖，并在缺少时下载本机模型。

```powershell
git clone https://github.com/chenjianasd121-hash/local-ollama-agent.git
cd local-ollama-agent
.\start-agent.cmd -Prepare -Model qwen3.5:4b
```

打开 [本地工作台](http://127.0.0.1:8767/)。后续启动可去掉 `-Prepare`。要复现完整的报告流程，使用仓库附带的模拟资料。[演示与截图](docs/DEMO.md)

首次打开网页时，创建本机账号并把滑块拖到右端。已有聊天或知识库时，请在原来的浏览器配置和地址首次创建账号，账号会关联该浏览器原有的工作区。之后输入账号、密码并完成滑动验证即可登录。「记住我」将本机登录保留最多 30 天，可通过工作台右上角退出。

忘记密码时，在项目目录运行 `.\.venv\Scripts\python.exe -X utf8 local_auth.py reset-password`。如果启动时使用了 `--data-dir`，重设时传入同一个目录。重设后需要重新登录。

| 资料 | 内容 |
| --- | --- |
| [架构](docs/ARCHITECTURE.md) · [接口](docs/API.md) | 请求路由、检索、工作流状态、模型调用和 SQLite 持久化 |
| [演示](docs/DEMO.md) · [测试报告](docs/TEST_REPORT.md) | 模拟资料、浏览器验收、实测证据和复现命令 |
| [模型接入](docs/model-setup.md) · [QLoRA 训练](training/README.md) · [模型评测](docs/MODEL_REPORT.md) | 本地与授权云接入说明、适配器训练流程和独立对照 |
| [进度](docs/PROGRESS.md) · [更新记录](CHANGELOG.md) · [权限说明](docs/SECURITY.md) | 当前交付范围、历史变更和本机数据边界 |

## 在对话里查库、计算和生成文件

打开对话的「自动识别」，选定知识库或在消息里写出库名。例如输入「请查产量模拟库里白塔工位的每小时产量，算出 4 小时的总产量，再生成 PDF 和 Word 报告。」结果卡片会显示带单位的计算、原文、文件名、位置和版本，并提供两个下载按钮。发现多条不同的候选数值时，先展示来源等待你选择。

如需查公开资料，在「工具中心 → 维基百科资料搜索」确认联网范围并打开开关，然后发送「联网搜索：Python language」。结果包含中英文维基百科词条链接，取决于关键词语言。发送「现在几点了？」可直接读取本机时间。

## 工作台升级与本机扩展

聊天页面支持自动识别、知识问答、普通聊天和工具任务，可直接打开引用与执行详情。工作流可以从指定的知识库取证、计算并生成 PDF 和 Word。普通聊天可通过本机 API 使用流式响应或显式选择本机备用模型。MCP 只读示例与报告复核 Skill 默认停用。[接口与复现方式](docs/API.md) · [测试报告](docs/TEST_REPORT.md)

## 第二轮升级 · 自动路由与执行追踪

聊天 API 支持 `route: "auto"`，可以直接回答、查询当前工作区知识库、交给工具处理或请用户澄清。带来源的回答沿用原有文档版本、定位和引用校验。执行记录保存在本机，按工作区查阅。网页可切换自动识别和手动模式。[请求示例与 Trace API](docs/API.md#自动路由和执行追踪) · [实测报告](docs/TEST_REPORT.md#第二轮--请求追踪与-agentic-rag)

Python 核心使用标准库连接本机 Ollama，PDF 和 Word 解析使用独立依赖。

## 第五阶段 · 模型管理与评测

在工作台打开「模型管理」查看本机 Ollama 模型、量化格式和当前显存。打开「评测中心」核对 QLoRA 首步显存、对照成绩和逐题原始输出。评测记录由训练脚本写入，可按 [本机复跑说明](training/README.md) 在工作目录重现。训练依赖与日常助手环境隔离。

已经训练并验证适配器的机器，可以在本机应用数据目录配置 `qlora-runtime.json`。配置生效后，聊天页顶部的「模型」菜单会显示「Qwen3.5-4B · 优化版」。每轮按需加载模型，完成后释放显存。原有 Ollama 模型仍可在同一菜单中选择。 [本地模型接入说明](training/README.md#从网页使用已验证的适配器)

### 图片问答与多工具调用

1. Windows 上首次部署，在仓库目录运行 `.\start-agent.cmd -Prepare -Model qwen3.5:4b`，然后打开网页。已有环境可省略 `-Prepare`。[打开本地助手](http://127.0.0.1:8767/)
2. 在普通对话中，从顶部「模型」菜单选择标有「支持图片」的模型，再点输入框旁的「图片」。每条消息可附一张 PNG、JPEG 或 WebP，可问「这张截图报了什么错？」或「请读出单据编号」。
3. 网页会缩放大图。聊天记录保留最近一张图片供视觉模型追问，较早的图片保留文件名和当时的回复。

需要在菜单中使用「Qwen3.5-4B · 优化版」时，先准备本机适配器，再配置语言权重及可选的官方视觉权重。启用视觉后，优化版会显示「支持图片」标记，可以从同一入口上传。适配器和聊天、知识库数据保存在各自的本机环境。 [本地模型接入说明](training/README.md#从网页使用已验证的适配器)

需要多个工具时，在普通对话里写清调用顺序和上一工具的结果该怎样使用。例如让助手先用计算器计算金额差，再创建一项待办记录差额。发送前可在「工具中心」查看开关。天气工具需要先配置并启用，创建任务仍由你在「权限审批」批准。

### 生成 PDF 和 Word

1. 首次使用或从旧版升级时，关闭正在运行的本地助手，在仓库目录运行 `.\start-agent.cmd -Prepare`。脚本会安装文档依赖并启动网页。 [打开本地助手](http://127.0.0.1:8767/)
2. 在「工具中心」确认「生成文档」已启用，再回到普通对话，选择支持工具调用的模型。
3. 输入「把刚才的内容整理成一份巡检报告，同时生成 PDF 和 Word」，在回复下点击「下载 PDF」或「下载 Word」。Word 为可编辑的 `.docx`，PDF 可以搜索和复制文字。

生成文件会随本机对话保存，刷新后可以再次下载。删除对话会一并删除应用中保存的附件。中文 PDF 会尝试使用 Windows 的宋体等本机字体。使用自备字体时，在启动服务前将 `LOCAL_AGENT_PDF_FONT` 设置为可嵌入的中文 `.ttf` 或 `.ttc` 文件。

集成调用方式见 [文档生成和下载接口](docs/API.md#文档生成和下载)。

## 第四阶段 · 自动化中心与执行日志

在工作台打开「自动化中心」，新建单次、每天或每周执行的计划。首个计划可以选择计算器，填入 `12.5 - 0.4` 和稍晚的时间。保存后可在「执行日志」核对计划时间、实际开始、结果 `12.1`、步骤和触发方式。计划支持北京时间与 UTC、暂停、恢复、取消、漏跑跳过或补跑一次。

计划默认只读。计算器和项目资料在本机执行，天气工具按工具中心配置联网。运行前检查工具配置。对话中需要写入的动作仍通过权限审批，执行日志可以打开对应记录。调度依赖本机助手服务和电脑处于运行状态。

计划、运行和步骤保存在本机独立的 `automation.sqlite3`。升级前为已有三份 SQLite 文件备份，继续使用原地址和数据目录。验收时可用独立端口和 `--data-dir`。参见 [接口](docs/API.md) 和 [测试报告](docs/TEST_REPORT.md)。

## 第三阶段 · 工具中心与权限审批

在工作台侧栏进入「工具中心」，可查看工具参数和权限，并分别打开或停用。计算器和创建任务默认启用。天气查询需先在天气工具详情确认联网范围，再打开开关。天气由 Open-Meteo 提供，查询发送公开城市名和解析后的城市坐标，日期在本地筛选。默认接口适用于个人非商业用途。[Open-Meteo 服务条款](https://open-meteo.com/en/terms)

选择支持工具调用的本地聊天模型，输入「查询今天上海的天气，用计算器算出最高和最低气温的差，创建一个任务来记录温差」。聊天显示已执行的工具步骤。「查看审批」会打开标题、说明、优先级、截止时间和子任务的预览。审批须在 30 分钟内完成，成功写入后可从审批回执打开实际任务。

从第二阶段升级前，应为 `conversations.sqlite3`、`platform.sqlite3`、`assistant_state.sqlite3` 保存经过完整性检查的 SQLite 快照，再在原地址启动新版。阶段三向记忆任务库增添工具配置和审批表。回滚时先备份现有文件，并停用创建工具以终止待审批请求。旧版可读取原有的聊天、知识库、记忆和任务。独立验收可以使用单独的端口及 `--data-dir`。见 [测试报告](docs/TEST_REPORT.md) 和 [安全边界](docs/SECURITY.md)。

## 第二阶段 · 长期记忆与任务

在侧栏打开「长期记忆」，可分类型管理用户偏好、项目知识和历史任务。手动添加后的有效条目可供普通聊天参考。对话里输入「请记住：……」或从消息菜单选择「存为记忆候选」，候选需在长期记忆页确认。开关关闭后，普通聊天暂停使用长期记忆。

在「任务管理」可创建任务、拆分子任务、设置优先级与本机截止时间。手动开始后，可推进子任务、记录失败原因或完成任务。恢复失败任务时保留已完成的步骤和历史记录。完成的任务也可以保存为待确认记忆。

长期记忆和任务保存在独立的 `assistant_state.sqlite3`。从第一阶段升级时，备份现有聊天与知识库数据库，再在同一地址启动新版。运行方式和验证命令见下方及 [测试报告](docs/TEST_REPORT.md)。

## 第一阶段 · 专属知识库

Windows 首次准备环境，在项目目录运行下列命令。准备过程会安装锁定的 PDF、DOCX 解析依赖，并在缺少模型时下载免费本地权重。后续启动使用不带参数的命令。

```powershell
.\start-agent.cmd -Prepare
.\start-agent.cmd
```

打开 [本地助手](http://127.0.0.1:8767/)，创建知识库并添加 PDF、DOCX、TXT 或 Markdown。文档显示「已索引」后，回到对话，点「知识问答」选择知识库及检索范围。点击回答中的编号可查阅对应片段和定位。普通聊天仍可在同一个范围对话框中选择。

知识库使用独立的 `platform.sqlite3` 保存上传副本和索引，原聊天仍使用 `conversations.sqlite3`。二者都在用户数据目录中。`--data-dir` 可用于独立试验。扫描 PDF 需先生成文本层。手动启动、接口、安全边界和验证命令见 [API](docs/API.md)、[安全说明](docs/SECURITY.md) 与 [测试报告](docs/TEST_REPORT.md)。

### 来源与追问

查阅本地资料时，模型会尝试在回答中注明文件名。若调用搜索工具后回答没有包含文件名，程序会附上检索到的文件供核对。检索文件列表不保证每份文件都支持回答中的每句话。

对于“这个项目”等追问，程序会结合最近对话中的知识库文件名判断指代。无法确定唯一对象时会请用户补充名称。该判断基于文件名和常见中文表达，复杂指代仍可能需要手动说明。

运行回归测试

```powershell
python -X utf8 -m unittest discover -s tests -v
python -X utf8 evals/evaluate_agent.py --model qwen3.5:4b --repeat 3
```

第二条命令需要本机 Ollama 和指定模型。评测使用虚构案例，按关键词、禁用表达和工具名称进行初步核对，复杂语义仍需人工检查。可用 `--output results.json` 保存本地结果。

## 在浏览器里聊天

准备 Python 3.10 或更新版本和 Ollama。以下手动启动使用已经准备好的 Windows 虚拟环境。有其他 Python 环境时，激活已安装 `requirements.txt` 的环境即可。

```text
ollama pull qwen3.5:4b
ollama pull qwen3-embedding:0.6b
.venv\Scripts\python.exe -B -X utf8 web_chat.py --port 8767 --model qwen3.5:4b
```

打开 [本地聊天页](http://127.0.0.1:8767/)。系统只有 `python3` 命令时，替换上面的 `python`。使用右上角的菜单可以选择 Ollama 里已安装的本地聊天模型。创建了 `my-local-assistant` 后，可以将它选为默认模型。端口被占用时，指定其他端口并按终端输出的地址访问。

用 `ollama pull 模型名` 安装其他本地模型后，列表会自动更新。切换模型后，新消息会由新模型回答，并继续使用对话里的用户消息和正式回复。每条回复会显示实际使用的模型。普通聊天在所有列出的模型中可用，工具和思考模式取决于模型支持的能力。

想试 DeepSeek、GLM、Kimi、GPT 或通义千问，见 [模型接入指南](docs/model-setup.md)。指南包含本地模型安装、云端 API 单轮测试，以及继续接入 Agent 工具循环时的字段说明。

页面可以连续追问、切换思考模式、新建和切换对话。模型查资料或对照岗位后，回复下方会显示实际调用的工具。单独进行岗位对照时，页面直接展示工作流返回的已匹配技能和证据缺口。网页服务只监听本机地址。按 Ctrl+C 停止从终端启动的服务。

### 聊天记录

完成的对话保存在本机 SQLite 数据库里。使用同一个浏览器配置和相同的网页地址，刷新页面或重启服务后可以继续聊天。侧栏支持导出 Markdown 和删除本机对话。清除网站数据或更换网页地址会改变浏览器用于找回历史的标识。

Windows 的默认数据目录是 `%LOCALAPPDATA%\LocalOllamaAssistant`。macOS 使用 `~/Library/Application Support/LocalOllamaAssistant`，Linux 使用 XDG 数据目录，默认为 `~/.local/share/LocalOllamaAssistant`。需要把记录保存到指定位置时，通过 `--data-dir 路径` 启动。

想理解前后端如何连接，先看 [web/index.html](web/index.html) 的表单和 [web/chat.js](web/chat.js) 的 `sendMessage()`。浏览器向 `/api/chat` 发送消息，[web_chat.py](web_chat.py) 接收请求并调用现有的 `run_agent()`。

## 直接运行完整 Agent

打开 Ollama，在项目目录运行下面的命令。

```powershell
python -X utf8 local_agent.py --trace
```

在 `你 >` 后输入问题。回复结束会继续等待输入，同一会话可以接着前文追问，也可以写作、闲聊或调用工具。输入 `/clear` 清空上下文，输入 `/bye` 退出。历史保存在当前进程的内存里，模型能参考的长度受上下文窗口限制。`--trace` 会显示实际调用的工具名称。

默认使用快速模式。需要更多推理时间时，启动命令加上 `--think`。脚本会显示正式回答，思考输出由 Ollama 单独返回。把问题作为命令参数传入，可以只提问一次并在得到回答后退出。

```powershell
python -X utf8 local_agent.py --model my-local-assistant --think
python -X utf8 local_agent.py '用一句话解释什么是 AI Agent。'
```

| 输入 | 观察项 |
| --- | --- |
| 用一句话解释什么是 AI Agent。 | 模型直接回答。 |
| 查本地资料，极光任务看板用了哪个页面组件库？请标注来源。 | 调用 `search_notes`，从 `极光任务看板.md` 找到 Naive UI。 |
| 请对照技能。岗位要求 Python 和 Docker。项目经历是我用 Python 写了接口，还没实际使用 Docker。 | 调用 `match_job`，将 Python 列为已匹配项，将 Docker 列为待补充项。 |
| 请查本地资料，NeptuneLedgerXYZ 的数据加密策略是什么？ | 调用 `search_notes`，说明本地资料未提供相关信息。 |

## 按顺序读懂每一层

### 1. 跑起本地模型

```powershell
ollama run qwen3.5:4b
```

在 `>>>` 后输入问题，收到回复后可用 `/bye` 退出。Ollama 负责启动模型并提供接口，`qwen3.5:4b` 负责生成结果。

### 2. 用 Python 发一次请求

```powershell
python -X utf8 chat_ollama.py
```

打开 [chat_ollama.py](chat_ollama.py)，从 `ask_ollama()` 顺着看 `send_chat()`。程序向 `http://127.0.0.1:11434/api/chat` 发送 `model` 和 `messages`，并读取返回的 `message.content`。这是后续三个脚本复用的入口。

### 3. 让模型返回固定字段

```powershell
python -X utf8 extract_skills.py
```

按回车使用默认例子。查看 [extract_skills.py](extract_skills.py) 的 `SKILLS_SCHEMA`，它指定 `skills` 为字符串列表。模型返回 JSON 后，`json.loads()` 将它解析成 Python 数据。试试输入「今天天气不错」，预期得到空列表。

### 4. 把两个模型调用连成工作流

```powershell
python -X utf8 match_job.py
```

连续按两次回车使用示例。查看 [match_job.py](match_job.py)。`match_job()` 用同一个提取函数处理岗位要求和项目经历，再调用 `compare_skills()`。程序按完整名称匹配，忽略字母大小写，保留版本号差异。岗位示例只取明确要求的技能，`missing` 表示经历缺少相应证据。

练习时保留默认岗位，把经历改成「我用 Vue 3 和 TypeScript 开发前端，并用 Docker 部署」。预期 `missing` 里是 Pinia。

### 5. 让 Agent 自己选工具

在 [工具注册表](agent_tools.py) 和 [编排循环](local_agent.py) 对照工具参数与 `run_agent()`。模型返回 `tool_calls` 后，Python 校验并执行已登记的工具，把结果作为 `tool` 消息发回。单轮最多四次工具调用。工具中心与审批使用网页工作区，原有 CLI 支持查项目资料和岗位对照。

分别试一次普通问题、岗位对照和知识库问题。终端中的工具名称来自实际执行记录，可以用它判断模型选择了哪一步。

### 6. 接入自己的资料

把一份 UTF-8 编码的 `.md` 或 `.txt` 放进 [knowledge](knowledge) 目录。里面的两个项目文件是虚构练习样例。可以先写一个带独特项目名的小段落，例如项目名称、用到的组件库和部署方式，再提问「查本地资料，某项目如何部署？请标注来源」。

[knowledge_search.py](knowledge_search.py) 按段落切分资料，用文件名和正文里的中英文关键词评分，取最多三个相关片段。Agent 把片段放入上下文后回答，这个过程就是 RAG。当前的关键词检索适合小型笔记集合，提问时用上原文里的项目名或技术名更容易命中。

### 7. 创建自己的模型名称和默认角色

[Modelfile](Modelfile) 记录了基础模型、默认角色和运行参数。先用 `ollama list` 查看本机已有模型。需要从文件创建个人模型时运行下面的命令。

```powershell
ollama create my-local-assistant -f Modelfile
ollama run my-local-assistant
```

模型名由 `ollama create` 的参数指定。这个本地模型沿用 Qwen3.5 的权重，并加载你配置的默认角色和参数。编辑 `SYSTEM` 后，重新运行创建命令即可应用修改。

下面的命令会用个人模型运行 Agent。

```powershell
python -X utf8 local_agent.py --trace --model my-local-assistant
```

Agent 执行时由 `local_agent.py` 的 `SYSTEM_PROMPT` 提供工具使用规则。想调整普通聊天角色就编辑 `Modelfile`，想调整 Agent 什么时候查资料就编辑 `SYSTEM_PROMPT`。

## 遇到报错时

- 提示无法连接 `127.0.0.1:11434` 时，先从开始菜单打开 Ollama，再重试。
- 提示模型不存在时，执行 `ollama list` 核对名字。基础模型的名称是 `qwen3.5:4b`，个人模型的名称是 `my-local-assistant`。
- 知识库未命中时，检查文件位于 `knowledge` 目录下，格式为 UTF-8 `.md` 或 `.txt`，并换成资料里的项目名或具体关键词提问。

## 分享和验证

仓库包含源码、`Modelfile`、安装说明、演示资料和测试脚本。模型权重和适配器由使用者本地准备。聊天、知识库、训练输出和生成报告保存在各自的本地目录。`.gitignore` 会忽略常见配置、数据库和验收输出目录。

运行本机回归测试。测试使用临时数据库和模拟模型接口，在没有 Ollama 时也能运行。

```text
python -X utf8 -m unittest discover -s tests -v
```

当前网页服务用于本机学习。公开部署需要生产用的 HTTP 服务、HTTPS、访问控制和请求限流。

## 参考文档

- [Ollama Chat API](https://docs.ollama.com/api/chat)
- [Ollama 结构化输出](https://docs.ollama.com/capabilities/structured-outputs)
- [Ollama 工具调用](https://docs.ollama.com/capabilities/tool-calling)
- [Ollama Modelfile](https://docs.ollama.com/modelfile)
