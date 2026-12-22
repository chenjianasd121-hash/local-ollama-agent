# 个人智能助手与专属大模型平台架构

核查日期为 2026-12-22（本机时间）。本文件记录已核查的基线和待批准的架构。实施计划见 [ROADMAP.md](ROADMAP.md)。

## 1. 现有项目

工作目录为 `C:/Users/en/Documents/Codex/2026-12-21/c-users-en-codex-visualizations-2026/local-ollama-agent`。原桌面目录当前不存在。写入本规划前，工作区干净，本地 `main`、`origin/main` 与 GitHub `main` 均指向 `c9bddd647df5c61d9aaa2e3e25f6d62b62e52f47`。[基线提交](https://github.com/chenjianasd121-hash/local-ollama-agent/commit/c9bddd647df5c61d9aaa2e3e25f6d62b62e52f47)

| 部分 | 现有实现 |
| --- | --- |
| 网页 | [web/](../web/) 使用原生 HTML、CSS、JavaScript。同源调用 Python API。浏览器保存会话标识与主题偏好，支持模型与思考切换、新会话、会话标题搜索、回复复制、导出和删除。 |
| Web/API | [web_chat.py](../web_chat.py) 使用 Python 标准库 `ThreadingHTTPServer`。静态资源受路由白名单约束，服务绑定回环地址。Host、Origin、内容类型、消息长度和字段经过基本校验。同一进程的 Web 对话生成由一把锁串行化。 |
| 模型 | [chat_ollama.py](../chat_ollama.py) 通过标准库 HTTP 客户端调用 Ollama，当前以整条响应返回。`ollama_models.py` 按本地模型能力开放工具和思考界面。云端调用示例是独立的 CLI。 |
| Agent | [local_agent.py](../local_agent.py) 实现有限的模型—工具循环，单轮最多 4 次工具调用。已注册 `search_notes`、`match_job`，包含固定参数校验、来源文件名和项目指代澄清。缺少正式工具权限、逐步审计和统一执行期限。 |
| 搜索与工作流 | [knowledge_search.py](../knowledge_search.py) 在固定 `knowledge/` 扫描 Markdown 和 TXT，按关键词命中返回至多 3 个片段。独立脚本支持技能提取和岗位匹配。目录中的两份教学资料可用作公开测试样本。 |
| 存储 | [conversation_store.py](../conversation_store.py) 使用 SQLite。表 `conversations` 的联合主键为 `(profile, session)`，列有 `revision`、`title`、`updated_at`、`content`。JSON 内容保存对话、供模型使用的历史和最近一次提交。修订号用于冲突处理和同请求重试。用户可见历史排除模型思考文本。 |
| 工程 | 运行时依赖 Python 3.10+、浏览器和 Ollama。无前端构建、PostgreSQL 或 FastAPI 依赖。现有 `unittest` 覆盖对话历史与来源处理，`evals/` 有真实 Ollama 回归入口。未发现自动化 CI、依赖锁文件或项目许可证文件。 |

现有启动方式如下。运行中的网页已使用 `8767` 端口。此处命令用于后续维护记录。

```powershell
python -X utf8 web_chat.py --port 8767 --model my-local-assistant
```

Windows 默认数据文件为 `%LOCALAPPDATA%\LocalOllamaAssistant\conversations.sqlite3`，`--data-dir` 可切换数据目录。沿用当前浏览器访问的协议、主机和端口有助于保持历史关联。

### 当前接口

| 方法与路径 | 输入和返回 |
| --- | --- |
| `GET /`、`GET /style.css`、`GET /chat.js` | 同源静态页面。 |
| `GET /api/status` | 返回 `status`、默认模型、模型能力和历史开关。 |
| `GET /api/conversations` | 使用 `X-Local-Profile` 获取当前浏览器标识下的会话摘要。 |
| `GET /api/conversations/{session}` | 获取 `title`、`entries` 和 `revision`。 |
| `POST /api/chat` | 接收 `session`、`message`、`revision`、`think` 和可选 `model`。成功返回 `answer`、`tools`、`revision`、`model`，冲突返回 409，模型忙时返回 429。兼容未传 profile 时回退到 session 的旧行为。 |
| `DELETE /api/conversations/{session}` | 删除指定标识下的会话，网页有再次确认。 |

### 本次证据与状态

- **已实现并验证。** 本机 `127.0.0.1:8767` 和 `127.0.0.1:11434` 在监听。网页、CSS、JS 均返回 HTTP 200，响应字节与当前仓库文件一致。`/api/status` 返回 `ready`，两个现有模型均报告支持工具和思考。默认 SQLite 文件 36,864 字节，`user_version=0`、`journal_mode=delete`，只读 `quick_check` 返回 `ok`。本次仅查询结构和完整性。
- **已实现，历史验证。** 前端发布前跑过 11 项自动化测试，并用本机 Qwen 验证过网页问答、查资料、历史恢复、导出和手机布局。本次沿用这些历史证据，未重新发起生成、工具执行、历史写入或删除。第六章后的 36/36 属于旧回归语料上的关键词和工具调用检查。
- **已实现，本次未验证。** 云模型 CLI 示例、CLI 交互和全部业务路径均按源码登记。本次未发送任何云模型请求。
- **尚未实现。** 多知识库、文档索引与精确引用、长期记忆和任务、多权限审批及 MCP、运行日志/调度、可复现的权重微调及模型评测中心。

### 第三阶段实际架构

- 网页继续使用原生前端和本机 HTTP 服务。`agent_tools.py` 登记工具参数、来源、权限范围和执行策略；`agent_tool_handlers.py` 提供受限计算器及天气客户端；`tool_api.py` 提供配置和审批接口。
- 网页对话只给模型提供当前工作区已启用、适用于本轮的工具。模型收到经过验证的工具结果后可以继续调用。每轮最多允许四次调用，并设置编排时限和上游连接超时。创建任务会暂停当前运行，以服务端生成的待审批回复收尾。
- 审批和任务写入共用 `assistant_state.sqlite3`。新增 `tool_settings` 与 `tool_approvals` 表。批准决策在同一事务检查当前审批、工具修订和写入条件，再插入既有任务表与事件表，返回该任务 ID。原记忆和任务表结构与模式版本保持兼容。

## 2. 本机资源与模型

| 项目 | 实测或状态 |
| --- | --- |
| 系统与 CPU | Windows 11，Intel Core i7-14650HX，16 核 24 线程。 |
| 内存 | 操作系统可用总量 15.78 GiB。采样时空闲约 3.60 GiB。 |
| GPU | NVIDIA GeForce RTX 4060 Laptop GPU，8,188 MiB 专用显存，驱动 621.47。两个采样时点的空闲显存约 3,433 MiB 和 6,963 MiB，运行负载会改变结果。 |
| 磁盘 | C 盘约 279 GiB 可用，D 盘约 272 GiB 可用。 |
| Python / SQLite | 命令行 Python 3.10.6 / SQLite 3.37.2。当前网页进程使用内置 Python 3.12.14 / SQLite 3.53.1。两者均通过内存数据库的 FTS5 创建测试，内置版本上人工预切分的中文词元通过最小查询。 |
| Ollama | 客户端和服务均报告 0.40.25。现有 `qwen3.5:4b`、`my-local-assistant:latest` 均为 Q4_K_M，约 3.3 GB。采样时后者曾以 4096 上下文、100% GPU 加载。 |
| 训练与解析依赖 | 系统 Python 中未发现 PyTorch、Transformers、PEFT、bitsandbytes、pypdf、python-docx 或 FastAPI。本次未安装依赖，未执行 CUDA 内核、WSL 环境或训练兼容性测试。 |

两个 Ollama 标签的 `FROM` 权重文件列表一致，查询未发现适配器。`my-local-assistant` 使用 [Modelfile](../Modelfile) 配置系统提示词和参数，属于同权重的定制实例。RAG 在推理时提供检索证据，微调则在训练时更新适配器参数。项目当前没有已执行的独立训练。候选训练源 `Qwen/Qwen3.5-4B` 官方模型卡标记 Apache-2.0。实施时固定上游 revision、核对随模型保留的许可与说明，并记录数据的使用权。[官方模型卡](https://huggingface.co/Qwen/Qwen3.5-4B) · [Ollama Modelfile](https://docs.ollama.com/modelfile)

## 3. 拟采用的架构

维持本机单用户部署。把业务按职责拆成模块，沿用现有网页和 API，阶段性增加管理页。

```mermaid
flowchart LR
    Web["中文网页与本机 CLI"] --> API["兼容现有 API，加设 /api/v1"]
    API --> Agent["Agent 编排与预算"]
    API --> UseCases["知识库、记忆、任务、模型管理"]
    Agent --> Policy["工具注册与权限校验"]
    Policy --> UseCases
    Agent --> Ollama["本机 Ollama"]
    UseCases --> Ollama
    UseCases --> Data["SQLite 与受控本地文件目录"]
    UseCases --> Worker["索引与定时任务执行器"]
    Worker --> Agent
    Worker --> Data
```

| 层 | 拟定职责与边界 |
| --- | --- |
| 接口、配置与界面 | 保留已有入口和返回字段，新模块用 `/api/v1`，为更新操作引入版本校验和必要的幂等键。结构化错误提供错误码、安全消息及关联 ID。保留单源、本地回环地址和 CSP，上传采用元数据加有大小约束的二进制请求，避免手写复杂的 multipart 解析。 |
| 业务与编排 | Python 服务模块处理知识检索、记忆、任务、权限和执行状态。现有 CLI 和 Web 调用同一核心。对模型、存储、工具和调度保留明确接口，测试可以替换其中一层。 |
| 推理 | 复用 Ollama 聊天客户端，单独加嵌入客户端和模型能力记录。嵌入候选为小型 `qwen3-embedding:0.6b`，先在中文测试语料上验证召回和资源消耗。模型身份、版本和向量维数随索引保存。训练环境与日常运行环境隔离。[Ollama 嵌入接口](https://docs.ollama.com/api/embed) · [Ollama 模型库](https://ollama.com/library/qwen3-embedding) |
| 解析与检索 | 优先试用独立锁定版本的 pypdf 和 python-docx。PDF 保留实际页序，DOCX 记录段落或表格单元格，纯文本记录行段。图片型 PDF 显示需要 OCR 的状态，OCR 纳入后续评估。关键词使用 SQLite FTS5，中文先切分或生成词元。小库的向量存储可先用 SQLite BLOB，再对已过滤候选做余弦排序。混合检索用排名融合，可关闭或替换重排序器。是否引入向量扩展，以语料量、响应和资源实测为依据。 |
| 异步任务 | 文档索引与计划任务使用数据库队列和有限并发，本机初始配置各阶段按资源分配。状态、重试、租约和取消均可恢复。模型调用跨对话与任务共享资源预算。 |
| 技术选择 | 首阶段沿用标准库服务器、原生前端、SQLite 和 Ollama。若版本化 API、校验与流式路由的复杂度经评审超出可维护范围，再评估 FastAPI。Vue/TypeScript、LangGraph 和 PostgreSQL/pgvector 分别以界面复杂度、持续编排复杂度、大规模索引或多用户并发的实测需求为引入依据。 |

## 4. 数据、迁移与回滚

- 现有聊天库和浏览器标识保留。阶段一优先创建独立的 `platform.sqlite3`，数据目录仍在本机用户范围，文件放在受控子目录。新增平台库与旧库独立迁移。后续整合聊天库须单独评审。
- 按阶段新增 `knowledge_bases`、`documents`、`document_versions`、`chunks`、`embeddings`、`index_jobs`、标签关联表、`memories`、`tasks`、`approvals`、`schedules`、`runs`、`tool_events` 和模型评测记录。所有用户数据按本机 profile 范围隔离，关联校验在后端完成。
- 文档内容用 SHA-256 去重。检索只取启用库中的有效、就绪版本，并在打分前按库、文档和标签过滤。删除、归档或接受更新时先停用旧版本。新版本构建完成后一次性切换可见指针，失败时保留可解释的状态和重试入口。备份时保留数据库与受控文件的对应关系。
- 各数据域使用有序、受测试的迁移和模式版本。迁移前停用写入或取得一致性快照，使用 SQLite 在线备份并保存需复原的文件、版本和校验摘要。先在脱敏副本验证迁移及恢复，再处理实际数据。阶段初期采用可兼容旧版本的增量变更。回滚先保护升级后新增的数据，再切回旧代码和兼容数据库。显式恢复旧快照前须说明快照以后新增记录的处理方式，并取得用户同意。[SQLite 备份 API](https://www.sqlite.org/backup.html)

## 5. 防御与运行边界

| 当前边界或风险 | 计划措施 |
| --- | --- |
| 浏览器 profile UUID 用于本机分组，缺少身份认证和通用权限体系。 | 维持回环访问和同源校验。新写接口校验来源及会话归属，管理能力采用明确权限。开放公网、多用户认证或跨设备访问需另行设计。 |
| 新增上传、网页、笔记和 MCP 结果会扩大不可信输入面。 | 数据来源与指令角色分开，文档和网页仅以引用文本进入上下文。工具层独立鉴权，拒绝未注册工具和未知参数。上传限制大小、类型、页数、展开量、处理时间。隔离解析任务，禁止加载宏或执行文档内容。 |
| 文件路径、外部搜索和敏感动作容易跨越本机信任边界。 | 规范化并核验授权根目录和重解析点，限制读量。搜索默认关闭，配置后仅访问允许的服务。按只读、可写、敏感分类。敏感动作绑定工具、目标和参数，要求一次性审批并在执行前重验。普通聊天和网页内容无法授予权限。 |
| 对话存储可含原始用户及工具文本，缺少密钥防护和长期日志脱敏。 | 训练导入、记忆写入和审计分别过滤与脱敏。密钥使用本机安全存储或进程环境。限制日志大小与保留时间，避免记录原始隐私、凭据和模型思考。归档、导出、删除及数据保存边界均在界面明确。 |
| 全量历史、文档处理、嵌入和聊天可能竞争约 16 GiB 内存及 8 GiB 显存。 | 控制上下文、文件和工作队列规模。使用任务期限、退避、并发上限、租约恢复及取消。从小批量开始统计延迟和显存峰值。 |
| 引用文件名无法充分证明句子受证据支持。 | 知识问答模式使用受信后端分配的证据 ID，校验来源归属、片段和定位。原文与相似度分开显示。无有效证据、内容冲突或证据不足时给出说明或拒答。 |

新增 Python 代码沿用明确模块边界、snake_case、类型标注和 UTF-8。数据库访问使用参数化语句，接口输入在边界校验。新测试使用合成或获准脱敏数据和独立临时库。真实验证需记录版本、命令、失败样例与适用范围。

## 6. 第一阶段落地

- `rag_documents.py` 在限时子进程中解析 PDF、DOCX、TXT、Markdown，输出带页、段或行号的片段。`rag_store.py` 使用独立的 `platform.sqlite3`，原始文档的版本副本与索引随事务一起管理。首阶段把有配额的原文副本保存在平台库中，使版本发布、移除和备份都能以一个数据库文件为边界。
- `rag_service.py` 使用单个后台索引线程，工作由 SQLite 中带租约的任务状态管理。更新时旧索引立即不可见，新版本就绪后原子生效。未变化的片段可复用同文档、同模型版本的向量。聊天和嵌入共享本机模型并发锁。
- `rag_api.py` 负责知识库、文档、索引和证据接口。网页在普通聊天和知识问答间切换。知识回答直接引用模型选出的原文，后端校对片段 ID、版本及逐字匹配。每轮独立检索，历史记录只保存引用定位及已交付的回答。
- 原聊天库的数据定义保持兼容。旧版本退出索引后，历史会话保留当时已交付的聊天文字，引用原文入口会重新校验当前可见性。详见 [API](API.md) 与 [安全说明](SECURITY.md)。

## 7. 第二阶段落地

- `personal_store.py` 使用单独的 `assistant_state.sqlite3`，保存每个浏览器工作区的记忆开关、记忆、任务和任务事件。阶段二沿用 SQLite 与本机文件目录，旧的聊天和知识库都无需迁移。任务版本与事件在同一事务中更新。优先级、截止时间和更新时间用于列表排序。
- `personal_api.py` 暴露版本化的本机接口。对话和完成任务可成为候选来源，服务端根据当前 profile 校验归属。候选确认前不参加检索。记忆文本采用 Unicode 归一化去重，并以状态和日期实时排除停用、到期和被移除的条目。
- 普通聊天按新旧程度和当前问题相关性选择有限条目，把偏好和背景放入独立资料消息。记忆使用的 ID 和版本随对话内部记录保存。后续请求跳过依赖已失效记忆的轮次，记住候选的原始请求轮次也不参与后续推理。公开的聊天历史仍可查看原回复。RAG 知识问答仍在限定库内选取证据。
- 任务当前由用户手动开始、标记子任务、记录失败、完成或恢复。恢复到待处理状态时保留已完成子任务和失败历史。截止时间为本机日期时间，真正的定时调度仍属于第四阶段。
- 升级前为 `conversations.sqlite3` 和 `platform.sqlite3` 创建一致性快照，原地址启动后复核文件摘要。代码回滚可从第一阶段重新启动原有服务，同时保留独立的第二阶段数据库。
