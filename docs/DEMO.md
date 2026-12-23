# 工作台操作示例与复现

用两份虚构的白塔工位记录，演示同一轮对话如何查库、处理证据冲突、计算并导出文件。截图来自独立 Edge 配置和临时数据目录。

## 网页操作

1. 按 [快速启动](../README.md#windows-快速启动) 启动工作台，选择 `qwen3.5:4b`。
2. 在「知识库」创建「白塔浏览器模拟库」。上传 [一号班组记录](../examples/demo/synthetic-19.txt) 和 [二号班组记录](../examples/demo/synthetic-21.txt)，等两份文件都显示已索引。
3. 回到「对话」，切换「自动识别」，发送下面这条消息。

> 请查白塔浏览器模拟库里白塔工位的每小时产量，算出 4 小时的总产量，再生成 PDF 和 Word 报告。

出现「等你确认引用」时，卡片会列出每小时 19 件和 21 件两条来源。选择「采用 19 件/小时」，同一张卡片更新为 **19 件/小时 × 4 小时 = 76 件**，显示原文、文件位置和版本，并出现 PDF 与 Word 的下载按钮。选择另一条来源时，工作流会按你确认的数值计算。

| 等待选择原文 | 带引用的结果与下载 |
| --- | --- |
| ![两条冲突原文及选择按钮](media/demo-evidence-conflict.png) | ![76 件的计算、原文引用及下载入口](media/demo-report-result.png) |

## 架构要点

```mermaid
flowchart LR
    Chat["网页对话"] --> Route["自动路由"]
    Route --> Job["持久化知识工作流"]
    Job --> Evidence["检索并核验原文"]
    Evidence --> Decision{"候选数据是否冲突"}
    Decision -->|冲突| Confirm["等待用户确认出处"]
    Confirm --> Calculate["计算并保留单位"]
    Decision -->|一致| Calculate
    Calculate --> Report["生成 PDF 和 Word"]
    Report --> Chat
```

引用核验检查活动文档版本与工作区范围。计算器负责运算，报告使用同一份已确认的数值与原文。会话、执行状态和结果均保存在本机 SQLite。相关实现见 [工作流](../workflow.py)、[状态存储](../workflow_store.py) 和 [检索服务](../rag_service.py)。

## 自动复现

启动 Ollama 并准备 `qwen3.5:4b` 和 `qwen3-embedding:0.6b` 后，在仓库目录运行。脚本使用临时端口和数据目录，实际请求模型并解析生成文件。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -X utf8 evals\chat_report_live.py --output .\test-output\chat-report-live.json
```

需要验证联网搜索时，在第二条命令中加入 `--network`。隔离工作区会启用维基百科搜索，并发送公开关键词 `Python language`。在日常工作台上，可从「工具中心」确认范围并启用此工具。关键用例、失败记录和适用范围见 [测试报告](TEST_REPORT.md)。

## 当前适用范围

对话报告覆盖指定知识库的一次乘法，演示使用阿拉伯数字和明确单位。内置联网搜索覆盖中英文维基百科。MCP 示例提供本机只读字符统计。项目默认在回环地址运行，首次拉取可用已有 Ollama 模型，优化版适配器需按 [训练与接入说明](../training/README.md) 本地准备。
