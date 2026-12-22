# 模型来源与评测记录

| 用途 | 模型 | 状态 |
| --- | --- | --- |
| 常规对话 | `my-local-assistant:latest`、`qwen3.5:4b` | 同一基础权重下的两个 Ollama 标签，前者定制系统提示词与推理参数。 |
| 第一阶段问答评测 | `qwen3.5:4b` | 通过本机 Ollama 跑完可答和证据不足题。 |
| 第一阶段嵌入 | `qwen3-embedding:0.6b` | 约 639 MB，已实际用于索引、混合检索与增量更新。索引保存模型摘要并校验向量维数。 |
| LoRA / QLoRA | 候选为官方 Qwen3.5-4B | 尚未执行。未生成训练日志、适配器或微调对比结果。 |

第一阶段验证的是检索、引用、拒答与文件状态。用量为真实运行环境的小型样本结果。模型资料见 [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B)、[Qwen3 Embedding](https://ollama.com/library/qwen3-embedding) 与 [测试报告](TEST_REPORT.md)。

第二阶段继续使用本机 `qwen3.5:4b`。真实检查覆盖候选未确认时不注入、经确认后注入、内容更新及停用后排除旧上下文。实际调用见 `evals/personal_live.py`。此阶段使用推理上下文，微调仍未执行。
