# 接入本地模型与云端 API

项目网页通过 Ollama 的本地接口运行 Agent。已经安装的对话模型会自动出现在网页右上角。需要试用云端模型时，可以先运行本仓库的独立测试脚本，验证服务商、模型 ID 和账号权限。

## 1. 在网页里使用其他 Ollama 模型

启动 Ollama，选择一个与你机器配置相符的模型下载。下面的命令可各自独立执行。

```text
ollama pull deepseek-r1:8b
ollama pull glm4:9b
ollama pull gpt-oss:20b
```

| 模型 | Ollama 模型文件约占空间 | 说明 |
| --- | ---: | --- |
| `deepseek-r1:8b` | 5.2 GB | DeepSeek 的 8B 蒸馏推理模型。[模型说明](https://ollama.com/library/deepseek-r1:8b) |
| `glm4:9b` | 5.5 GB | GLM 系列的本地模型。聊天和工具使用受模型能力影响。[模型说明](https://ollama.com/library/glm4:9b) |
| `gpt-oss:20b` | 14 GB | OpenAI 发布的开放权重模型。运行时还要容纳上下文和推理开销，8 GB 显存无法完整容纳这些权重。[模型说明](https://ollama.com/library/gpt-oss:20b) |

初次启动项目网页时运行下面的命令。电脑已经下载 `qwen3.5:4b` 时，可以直接拿它当默认模型。

```text
ollama pull qwen3.5:4b
python -X utf8 web_chat.py --port 8767 --model qwen3.5:4b
```

打开 [本地聊天页](http://127.0.0.1:8767/)，等待右上角列表更新后选择已安装模型。可以先发「请用一句话解释 AI Agent」，再请助手查找示例资料里的极光任务看板，观察模型是否支持工具调用。`ollama list` 检查下载的模型，`ollama ps` 检查正在加载的模型和 CPU/GPU 分配。[Ollama 命令说明](https://docs.ollama.com/cli)

网页列表面向本地推理。对于 Ollama 的云端模型标签或 Kimi、OpenAI 的托管 API，按下面的云端步骤验证。

## 2. 用云端 API 测试 DeepSeek、GLM、Kimi、GPT 和通义千问

到对应开发者平台开通 API、生成密钥，并确认账号可用的模型和额度。云端推理消耗服务商的额度或余额。先用一条普通测试问题，实际费用以平台的模型价格和用量账单为准。

| 服务商 | 脚本参数 | API 基础地址 | 示例模型 ID | 密钥环境变量 |
| --- | --- | --- | --- | --- |
| DeepSeek | `deepseek` | `https://api.deepseek.com` | `deepseek-flash` | `DEEPSEEK_API_KEY` [官方说明](https://api-docs.deepseek.com/) |
| 智谱 BigModel | `glm` | `https://open.bigmodel.cn/api/paas/v4` | `glm-4.7-flash` | `ZHIPUAI_API_KEY` [官方说明](https://docs.bigmodel.cn/cn/guide/models/free/glm-4.7-flash) |
| 月之暗面 Kimi | `kimi` | `https://api.moonshot.cn/v1` | `kimi-k3.1-pro` | `MOONSHOT_API_KEY` [官方说明](https://platform.kimi.com/docs/get-api-key) |
| OpenAI GPT | `openai` | `https://api.openai.com/v1` | `gpt-5.4-mini` | `OPENAI_API_KEY` [官方说明](https://developers.openai.com/api/docs/models/gpt-5.4-mini) |
| 阿里云百炼（北京） | `dashscope` | `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | `DASHSCOPE_API_KEY` [官方说明](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope) |

进入项目目录，任选一条命令运行。[测试脚本](../examples/cloud_chat.py) 只用 Python 标准库。未设置环境变量时，它会在交互终端里提示输入密钥，输入过程隐藏字符。

```text
python -X utf8 examples/cloud_chat.py deepseek deepseek-flash "用一句话解释什么是 AI Agent。"
python -X utf8 examples/cloud_chat.py glm glm-4.7-flash "用一句话解释什么是 AI Agent。"
python -X utf8 examples/cloud_chat.py kimi kimi-k3.1-pro "用一句话解释什么是 AI Agent。"
python -X utf8 examples/cloud_chat.py openai gpt-5.4-mini "用一句话解释什么是 AI Agent。"
python -X utf8 examples/cloud_chat.py dashscope qwen-plus "用一句话解释什么是 AI Agent。" --workspace-id "你的北京工作空间ID"
```

百炼示例请替换为控制台里的北京工作空间 ID，也可设置 `DASHSCOPE_WORKSPACE_ID` 环境变量。其他地域的基础地址可在 [百炼地址总览](https://help.aliyun.com/zh/model-studio/base-url) 查询。

脚本把命令中的这一条问题发送给所选服务商，读取 `choices[0].message.content`。云端验证入口是命令行脚本，网页继续使用本机 Ollama。密钥放在进程环境或由终端交互输入，知识库资料按用户同意的范围处理。

| 现象 | 先检查什么 |
| --- | --- |
| `401` 或 `403` | 密钥是否属于表里对应的服务商，账号是否开通模型。 |
| `404` | 模型 ID、地区对应的接口地址及账户的模型权限。 |
| `429` | 官方控制台里的请求速率、并发限制或剩余额度。 |
| 普通聊天成功，工具调用失败 | 模型是否支持 tools，消息是否按服务商文档格式回传工具结果。 |

## 3. 把云端供应商接到 Agent 的学习顺序

1. 用上面的单轮脚本验证连接。它使用公共的 Chat Completions 请求形状，便于横向比较服务商。单独开发 OpenAI 功能时，也可以按官方快速开始采用 Responses API。[OpenAI 快速开始](https://developers.openai.com/api/docs/quickstart)
2. 在后端增加供应商配置，将已有 `messages` 交给选定的模型。当前调用入口在 [chat_ollama.py](../chat_ollama.py)，网页请求由 [web_chat.py](../web_chat.py) 发起 Agent 运行。服务器负责读取密钥，前端只选择后端提供的模型标识。
3. 适配 [local_agent.py](../local_agent.py) 的工具循环。Ollama 原生接口和 Chat Completions 的工具消息存在字段差异。例如 Chat Completions 把函数参数放在 JSON 字符串里，并用 `tool_call_id` 把结果关联到模型发来的 `id`。DeepSeek 的思考模式和 Kimi 的某些工具请求需要完整回传 `reasoning_content`，再验证多工具调用和结构化输出。[Ollama 工具调用](https://docs.ollama.com/capabilities/tool-calling) · [OpenAI 函数调用](https://developers.openai.com/api/docs/guides/function-calling) · [DeepSeek 思考模式](https://api-docs.deepseek.com/guides/thinking_mode/) · [Kimi 工具调用接口](https://platform.kimi.com/docs/api/chat)

## 4. 对照上下文工程课堂练习

课堂练习把基础地址、密钥和模型 ID 变成独立配置。它使用 OpenAI 兼容客户端，所以 Ollama 的兼容地址写作 `http://127.0.0.1:11434/v1`，本地密钥可用非空占位值。这个项目的网页走的是 Ollama 原生接口，地址为 `http://127.0.0.1:11434/api/chat`。这两种接口各有对应的请求和返回格式。[Ollama 兼容接口说明](https://docs.ollama.com/api/openai-compatibility)

课堂演示里的 `set VAR=value` 适用于 Windows CMD。PowerShell 用 `$env:VAR = 'value'`，Bash 和 Zsh 用 `export VAR='value'`。示例里的模型 ID 以各家现在的模型目录为准，例如 DeepSeek 的上手文档使用 `deepseek-flash`，Kimi 的上手文档使用 `kimi-k3.1-pro`。[DeepSeek 快速开始](https://api-docs.deepseek.com/) · [Kimi 快速开始](https://platform.kimi.com/docs/get-api-key)

可以用这个项目复现课堂的两项练习。先告诉网页一个临时代号，再追问它，用 `messages` 理解对话上下文。然后用 `python -X utf8 local_agent.py --trace` 请求查找示例项目，观察工具调用的名称和模型最后引用的文件。工具一次返回多项调用时，需要处理每一项，追加对应结果，再留一轮给模型输出总结。课堂里的 KV Cache 代码是前缀命中的离线模拟，实际速度和计费取决于运行时和服务商实现。
