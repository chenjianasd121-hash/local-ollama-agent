# 第一阶段测试报告

## 复现命令

```powershell
.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
.venv\Scripts\python.exe -B -X utf8 evals\rag_live.py --model qwen3.5:4b --sample-gpu --output live-rag.json
node evals\rag_browser.cjs <本机证据目录>
```

浏览器验收单独使用 Playwright，设置 `AGENT_TEST_BROWSER` 可指定本机 Edge/Chromium。没有该环境变量时，使用 Playwright 的默认 Chromium。报告与截图应存到仓库外的验证目录。模型、文档和浏览器测试使用临时端口、独立 SQLite 和教学资料，无需个人数据。

| 范围 | 本机结果 |
| --- | --- |
| 单元/API/SQLite | 17/17。含原有聊天测试 11 项及 RAG 测试 6 项。验证硬格式文档定位、重复上传、失效、缓存复用、版本冲突、重启、归档以及伪造引文拦截。 |
| Ollama 真实评测 | 用 `qwen3-embedding:0.6b` 索引 5 份 PDF、DOCX、TXT、Markdown 文件。用 `qwen3.5:4b` 生成证据筛选。12/12 可答题答对并引用正确文件和位置，6/6 无证据题明确拒答。 |
| 生命周期 | 验证跨库、跨 profile 和外部 Origin 拒绝，多种检索、文档与标签过滤，重复上传，替换后立即撤销旧证据，故障重试，归档恢复，移除后无法再检索。测试替换复用了 2 个片段向量。 |
| 实际浏览器 | Edge 实测从空知识库添加 Markdown、索引完成后切换范围、发起 Ollama 知识问答、点击引用查看原文、刷新恢复历史和手机视图。 |
| 运行部署 | Windows 启动脚本已运行，原址 HTTP 200，本机模型目录返回两个聊天模型。只读比较启动前后原聊天 SQLite 的 SHA-256 一致。备份的 SQLite `quick_check` 为 `ok`，会话数量一致。 |

首轮真实 API 测试的 18 道问答均通过。生命周期脚本随后因包含未 URL 编码的中文文件名而中止。修正后完整复跑通过。浏览器首轮在状态下拉框里误匹配了同名隐藏选项，改为定位文档行的真实状态后通过。

未测范围包括大型文档集、其他平台上的首装、长时间负载和非中文/英文语料。索引和问答小样本的时间均为本机实测，显存采样代表整卡用量。

最终暖机复跑中，5 份文件索引用时 1.469 秒。18 次问答的平均响应时间为 0.536 秒，范围为 0.265 至 0.735 秒。每隔 1.5 秒采样一次，共 10 次，整卡显存的最高采样值为 5,845 MiB。首轮冷启动索引耗时 32.70 秒，小样本时间随模型驻留和机器负载变化。

## 第二阶段 · 长期记忆和任务

```powershell
.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
.venv\Scripts\python.exe -B -X utf8 evals\personal_live.py --model qwen3.5:4b --output personal-live.json
node evals\personal_browser.cjs <本机证据目录>
.venv\Scripts\python.exe -B -X utf8 evals\rag_live.py --output rag-regression.json
```

| 范围 | 结果 |
| --- | --- |
| 单元、HTTP 和 SQLite | 24/24。第二阶段新增 7 项，覆盖文本去重、有效期、开关、来源与 profile 归属、并发版本冲突、依赖旧记忆的上下文排除和任务流转。 |
| 真实 Ollama 和服务重启 | 17/17。Qwen3.5-4B 已实测确认前后、编辑后、停用及全局关闭时的识别码行为。验证敏感候选拦截和移除，任务恢复保留子任务与失败记录。重建服务实例后，聊天、知识库、记忆状态和任务仍可使用。 |
| 实际浏览器 | Edge 实测记忆增补、真实回复引用记忆、对话候选来源回跳、开关，任务新建、完成子任务、失败、恢复和刷新状态。手机布局和深色已检查。 |
| 第一阶段完整复跑 | 12/12 有证据题正确回答并标注位置，6/6 无证据题明确拒答。知识库隔离、重试、替换和移除等生命周期均通过。 |
| 原址部署 | 已在 `127.0.0.1:8767` 启动第二阶段。聊天和知识库两份 SQLite 快照均通过完整性和记录数量核对。启动前后两个源文件的 SHA-256 一致。新增记忆与任务接口 HTTP 200，数据写入独立的 `assistant_state.sqlite3`。 |

测试输入是临时库中的合成条目及第一阶段教学文档。浏览器首轮发现手机侧栏会在会话自动恢复时关闭。已改为只有用户主动选择会话时关闭，移动端复测通过。规则敏感识别使用有代表性的合成样本，尚未覆盖所有凭据格式。任务测试覆盖手动流转，未运行计划调度或外部动作。
