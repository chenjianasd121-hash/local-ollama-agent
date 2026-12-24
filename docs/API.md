# 本地知识库 API

## 网页登录

默认网页启动先到 `/login`。首次创建账号时保留原浏览器工作区标识。登录成功后，浏览器携带服务端会话 Cookie。工作台 API 依据会话绑定的工作区执行，未登录调用数据接口返回 `401`。

`GET /api/auth/status` 返回登录和初始化状态，`POST /api/auth/logout` 销毁当前会话，退出请求使用 JSON 空对象。登录页完成滑动校验后使用一次性凭证提交账号。桌面、触摸和键盘均可操作滑块。

## 对话里的知识报告与公开资料搜索

在 `POST /api/chat` 中使用 `route: "auto"`，通过 `rag.library_id` 或问题里的库名指定知识库。支持「查证问题 → 乘以 4 或算出 4 小时总量 → 生成 PDF 和 Word」这一类明确的一次乘法请求。返回的 `workflow_id` 会随助理消息持久化。客户端可查询 `GET /api/workflows/{id}`，其中 `output.retrieve.quantity` 给出数值、单位、计量周期及原文，`output.calculate.display` 给出完整式子。两种成品沿用工作流下载接口。

状态为 `waiting_input` 时，`output.conflict.choices` 列出需确认的来源。向 `POST /api/workflows/{id}/evidence` 发送 `{"choice_id":"<id>"}` 继续执行。同一工作区重复确认同一选择沿用现有结果。

`web_search` 复用 `POST /api/tools/web_search/configure` 与 `PATCH /api/tools/web_search`，需要确认联网范围并启用。明确发送「联网搜索：关键词」的对话可返回 `web_sources`，包含 `title`、`snippet`、`url`。本机时间工具标识为 `local_time`。

## 工作流、流式聊天、MCP 与 Skills

以下接口使用本机回环服务和 `X-Local-Profile`。普通聊天可在 `POST /api/chat` 中指定 `route: "chat"` 和本机 `fallback_model`。首选模型不可用时回退一次，成功回复记录实际模型及降级原因。附件仍受所选模型的视觉能力限制。

`POST /api/chat/stream` 使用原聊天 JSON，当前只接受 Ollama 本机纯文本 `route: "chat"`。SSE 包含 `delta` 和最终 `result`，流启动后的失败通过 `error` 返回。发出第一段正文之前可以按请求切换一次本机备用模型。

若需停止，开始时传入 UUID 格式的 `stream_id`，随后由相同工作区向 `POST /api/chat/stream/cancel` 发送 `{"stream_id":"<UUID>"}`。成功响应为 `{"cancelled":true}`，主流以 `stream_cancelled` 结束。停止与会话保存互斥。已保存或不存在的流返回 409。

| 工作流接口 | 行为 |
| --- | --- |
| `POST /api/workflows` | 创建本机任务。使用 `request_id` 去重，首次 202，同参数重放 200，改参数复用 ID 409。 |
| `GET /api/workflows`、`GET /api/workflows/{id}` | 查看最近任务或步骤、失败原因、追踪 ID 与报告。 |
| `POST /api/workflows/{id}/actions` | 提交 `{"action":"pause"}`、`resume` 或 `cancel`。运行中的停止命令在当前有时限的步骤结束时生效。 |
| `GET /api/workflows/{id}/artifacts/{file_id}` | 下载工作区内的 PDF 或 Word。 |

```json
{
  "request_id": "43b3b422-d26e-44ca-bac3-6ca120b0ebaf",
  "title": "模拟青石工位产量报告",
  "question": "青石工位每日产量是多少件？",
  "scope": {"library_id": "7b09d094-dee7-4b62-b924-fcde83a1709d", "mode": "hybrid"},
  "expression": "$value * 5",
  "format": "both",
  "mode": "adaptive"
}
```

`$value` 必须恰好出现一次，引用需提供一个明确数值。格式支持 `pdf`、`docx` 与 `both`。默认运行方式为 `fixed`，`adaptive` 增加模型复核与一次受限复查机会。可选 `skill: "report-review"` 需先在本工作区启用。传入 `start_paused: true` 时任务从暂停状态开始，由用户恢复后执行。

| 扩展接口 | 行为 |
| --- | --- |
| `PATCH /api/tools/mcp_text_length` | 使用原工具修订号与开关授权本机只读示例。 |
| `GET /api/tools/mcp/tools` | 已启用的工作区发现内置 MCP 工具和参数结构。 |
| `POST /api/tools/mcp/call` | 例如 `{"tool":"mcp_text_length","text":"晴空ABC"}` 返回 `{"result":{"characters":5}}`。 |
| `GET /api/skills`、`GET /api/skills/{id}` | 查看内置清单或当前工作区已启用的 Skill 手册。 |
| `PATCH /api/skills/{id}` | 提交 `{"enabled":true}`，按工作区启用内置 Skill。 |

## 自动路由和执行追踪

`POST /api/chat` 接受可选的 `route`，原请求格式继续兼容。

| 值 | 行为 |
| --- | --- |
| `auto` | 需要 `X-Local-Profile`。自动决定 `chat`、`rag`、`agent`、`mixed` 或 `clarify`。可以附带 `rag` 显式限定范围。 |
| `chat` | 直接生成，关闭工具调用。 |
| `agent` | 使用现有工具循环和权限检查。 |
| `rag` | 使用随请求提供的知识库范围。 |
| 省略 | 保留原行为。传入 `rag` 时执行原知识问答，否则使用原聊天与工具入口。 |

```json
{
  "session": "43b3b422-d26e-44ca-bac3-6ca120b0ebaf",
  "message": "岚桥示例库里的监听端口是多少？",
  "revision": 0,
  "think": false,
  "model": "qwen3.5:4b",
  "route": "auto"
}
```

回答增加 `route.kind`、`route.reason` 和适用时的 `route.scope`。知识引用沿用 `rag.citations` 与 `rag.candidates`，通过 `GET /api/v1/chunks/{id}` 取当前可见原文。受支持的知识报告类混合请求返回 `workflow_id`，其余混合请求继续返回查证结果。

聊天、`POST /api/v1/search` 和审批决定响应提供 `X-Trace-Id`。已保存的聊天回复含首次执行的 `trace_id`。幂等重发时回复不变，本次响应头对应一条 `replay: true` 的新记录。相同工作区可用 `GET /api/traces/{id}` 取状态、耗时、事件、实际 Token 和审批关联。计数不可用时保持 `null`。跨工作区、过期或不存在的记录返回 404。

## 文档生成和下载

使用同源的 `POST /api/chat`，在普通对话消息中请求生成 PDF 或 Word。打开「生成文档」工具后，支持工具调用的模型可以在一轮中生成两种格式。成功响应的 `documents` 数组包含文件 `id`、`filename`、`format` 和 `bytes`。读取会话历史时，同样可以从对应的助手消息获取附件元数据。

使用 `GET /api/conversations/{session}/documents/{id}` 下载文件。请求携带原会话的 `X-Local-Profile`，成功时返回相应格式的二进制内容及下载文件名。会话或文件不存在、已经删除或属于其他浏览器标识时返回 404。

## 知识库接口

开发与运行地址为 `http://127.0.0.1:8767`。所有知识库接口均要求 `X-Local-Profile` 为当前浏览器的 UUID，使用原助手建立的浏览器本机标识。以下路径从 `/api/v1` 开始。

| 请求 | 载荷与结果 |
| --- | --- |
| `GET /libraries` | 返回当前浏览器的知识库、文档数和配置的嵌入模型。 |
| `POST /libraries` | JSON `{"name":"项目资料","description":"接口和部署"}`。201 返回 `library`。 |
| `PATCH /libraries/{library_id}` | 可选 JSON 字段 `name`、`description`、`archived`。使用 `archived: true` 归档、`false` 恢复。 |
| `GET /libraries/{library_id}/documents` | 返回 `documents` 与每份文档的版本、标签、索引状态和进度。 |
| `POST /libraries/{library_id}/documents?name=guide.pdf&tag=部署` | URL 编码文件名与标签，请求体为文件二进制，`Content-Type: application/octet-stream`。重复标签参数可传多次。排队返回 202，同库内容重复返回 200 与 `duplicate: true`。 |
| `PUT /documents/{id}/content?name=guide.pdf&version=1` | 上传替换文件。必须带当前版本，可传标签。版本冲突返回 409。接受后旧版即退出检索。 |
| `PATCH /documents/{id}` | JSON `{"tags":["部署"]}`。 |
| `POST /documents/{id}/retry` | 失败重试或就绪文档重新索引，202 返回状态。 |
| `DELETE /documents/{id}?version=1` | 删除知识库中的上传副本与索引，需带当前版本。 |
| `POST /search` | JSON `{"question":"端口是多少？","scope":{"library_id":"<UUID>","mode":"hybrid","rerank":true}}`。返回候选及片段正文。 |
| `GET /chunks/{id}` | 获取当前可见的引文原文、文件名、版本及定位。来源已失效、归档或不属于当前浏览器时返回 404。 |

可用 `scope` 字段为 `library_id`、`document_id`、`tag`、`mode`、`rerank`。检索方式为 `keyword`、`vector` 或 `hybrid`。问答每轮限定一个库。`similarity` 是向量余弦相似度，关键词模式中为 null。`score` 是相应模式的排名分数。

现有 `POST /api/chat` 的普通请求和响应仍兼容。显式传 `rag` 才使用知识问答。

```json
{
  "session": "9523053b-3dc8-40ac-b102-350cc330cecb",
  "revision": 0,
  "message": "极光任务看板使用哪个组件库？",
  "model": "qwen3.5:4b",
  "think": false,
  "rag": {
    "library_id": "edb508b9-7682-4369-97cb-24798b2f5cab",
    "mode": "hybrid",
    "rerank": true
  }
}
```

知识问答的成功响应增加 `rag`。其中 `state` 为 `answered` 或 `insufficient`，`citations` 保存序号与片段 ID，`candidates` 保存候选定位和分数。正文中的 [1] 与引用编号对应。历史界面展开时通过片段接口重新校验并读取原文。`revision` 的重试去重语义保持一致，检索范围也参加重复请求判断。

索引状态为 `queued → parsing → embedding → ready`，任一步骤失败会记录 `failed` 和可读错误。返回的 `done`、`total`、`reused` 是该文档的实际片段计数。向量模型变更后可重新索引，或暂时切换关键词检索。

错误对象包含面向用户的 `error` 和稳定的 `code`。常见状态为参数 400、不可见 404、状态或版本冲突 409、超限 413、格式 415、本机模型繁忙 429、数据库或模型暂不可用 503。

## 第二阶段 · 记忆与任务

以下相对路径以 `/api/v1/personal/` 开始，继续使用原有 `X-Local-Profile` 及同源校验。所有新增写接口只写入 `assistant_state.sqlite3`。

| 请求 | 载荷和返回 |
| --- | --- |
| `GET memories` | 返回 `settings`、`memories`。条目带 `version`、`state`、`usable`、来源、到期日。 |
| `POST memories` | `title`、`content`、`category`、可选 `expires`（本机日期）。201 返回 `memory`。 |
| `PATCH memories/{id}` | 传 `version` 和要修改的字段。将 `state` 传为 `active` 可确认候选或启用条目。`disabled` 为停用。 |
| `DELETE memories/{id}?version=1` | 版本一致时移除条目，返回 `deleted`。 |
| `PATCH memory-settings` | `{"enabled":false,"revision":0}`，返回更新后的开关和修订号。 |
| `POST memory-candidates` | 对话来源传 `source:"chat"`、会话 ID `id`、用户消息 `index`、`revision` 和可选 `category`。任务来源传 `source:"task"`、`id`、`version`。服务端校验归属和来源状态，201 返回候选。 |
| `GET tasks`、`GET tasks/{id}` | 返回按优先级与截止时间排序的任务。单任务详情附处理事件。 |
| `POST tasks`、`PATCH tasks/{id}` | `title`、`description`、`priority`、`due` 和 `steps` 字符串列表。编辑须带 `version` 并保留同名已完成步骤。 |
| `POST tasks/{id}/actions` | 一律传 `version`。动作 `start`、`step`（另传 `step_id`、布尔 `done`）、`complete`、`fail`（另传 `reason`）、`recover`。返回含事件的最新任务。 |

普通聊天可选返回 `memory_used`，它列出供模型参考的记忆 ID、名称及版本。以「请记住：」开头的普通聊天请求在成功保存回复后可产生 `memory_candidate` 状态，包含待确认、重复或被敏感规则拦截。`rag` 请求不注入长期记忆。

过期条目由本机日期计算。任务 `due` 使用本机时间 `YYYY-MM-DDTHH:MM`。常见错误包括越权或不存在 404、版本冲突和非法任务流转 409、疑似敏感记忆 422。

## 第三阶段 · 工具配置与审批

以下接口要求本机同源和当前工作区的 `X-Local-Profile`。写请求使用 JSON。参数和执行状态以服务端返回的数据为准。

| 请求 | 载荷和返回 |
| --- | --- |
| `GET /api/tools` | `tools` 包含工具名称、来源、权限、访问范围、参数、配置与启用状态、修订号。 |
| `PATCH /api/tools/{name}` | 例如 `{"enabled":false,"revision":0}`。返回更新后的 `tool`。天气服务须先确认联网范围。 |
| `POST /api/tools/weather/configure` | `{"confirmed":true,"revision":0}`。登记固定天气服务并返回 `tool`，启用需再提交开关。 |
| `GET /api/tools/approvals` | 返回当前工作区最近 300 条记录，优先列出待处理项。记录含 `status`、`target`、`parameters`、`trace`、`expires` 及写入后的 `task_id`。时间为 Unix 秒。 |
| `POST /api/tools/approvals/{id}/decision` | `{"decision":"approve"}` 或 `{"decision":"reject"}`。返回 `approval`。重复发送已成功的同一决策会返回原回执。 |

普通 `POST /api/chat` 以及会话里的助手历史条目可返回 `tool_trace`，记录工具名、用户可读摘要和 `returned`、`failed` 或 `pending` 状态。产生审批时追加 `approval_id`。审批参数包括 `title`、`description`、`priority`、`due` 和 `steps`。审批请求体只接受决策，任务数据来自已保存的审批。过期、拒绝、工具版本变动或来源对话被移除会阻止写入。

## 第四阶段 · 自动化与执行日志

下列路径以 `/api/automation/` 开头。请求携带工作区的 `X-Local-Profile`，写请求使用 JSON。时间戳用 Unix 秒，耗时用毫秒。

| 请求 | 主要字段 |
| --- | --- |
| `GET plans` | 返回当前工作区的计划、可选工具、执行器状态和服务时间。 |
| `POST plans`、`PATCH plans/{id}` | 保存计划。修改需要当前 `revision`。 |
| `POST plans/{id}/state` | 传 `action`（`pause`、`resume` 或 `cancel`）和当前 `revision`。 |
| `POST plans/{id}/run` | 传 `request_id` UUID，创建手动运行。同一请求重试取得原记录。 |
| `GET runs?range=7&plan={id}` | 按范围与可选计划查询运行与指标。范围为 `today`、`7` 或 `all`。列表最多返回 200 条最近运行，概览统计该范围内所有记录。 |
| `GET runs/{id}` | 获得运行详情、结果、步骤和耗时。批准记录可通过 `approval_id` 打开。 |
| `POST runs/{id}/retry` | 传 `request_id` UUID。根据原失败运行输入入队，并返回新的运行。 |
| `POST runs/{id}/cancel` | 请求体为 `{}`。排队中的运行立即取消，运行中的任务显示取消请求，待当前步骤退出后记录最终状态。 |

计划参数包括 `name`、`tool`（`calculate`、`search_notes`、`weather`）、`content`、`frequency`（`once`、`daily`、`weekly`）、`time`（`HH:MM`）、`zone`（`Asia/Shanghai` 或 `UTC`）、`missed`（`once` 或 `skip`）和 `retries`（0 或 1）。单次含 `date`（`YYYY-MM-DD`），每周按 `weekday` 指定 0 到 6，0 为星期日。

运行区分计划触发、恢复补跑、手动触发、重试和对话调用。执行状态由服务器给出。查询详情时，已批准、拒绝或过期的对话审批会同步到对应运行日志。

## 第五阶段 · 模型清单与评测记录

| 请求 | 主要字段 |
| --- | --- |
| `GET /api/model-lab` | 返回 `status`、`ollama`、`default`、本机模型清单 `models` 和 GPU 快照 `gpu`。显存以 MiB 计，快照不可用时为 `null`。 |
| `GET /api/model-lab/report` | 返回 `report`。状态为 `pending`、`unavailable`、`blocked`、`first_step_verified` 或 `verified`。通过的完整报告含首步显存、训练配置、对照统计及逐题结果。 |

两个端点为只读。评测数据读取自应用数据目录的 `model-lab-report.json`。文件缺失时显示「未执行」。训练通过独立命令运行，网页请求不会消耗 GPU 启动训练。
