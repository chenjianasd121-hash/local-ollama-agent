# 本机 Qwen3.5-4B QLoRA 验收

训练脚本使用独立虚拟环境和仓库外的工作目录。大模型权重、合成语料快照、运行日志与适配器均写入工作目录。现有 Ollama 模型可继续提供推理。若推理已占用显存，训练前可卸载驻留权重并保留标签。

## 环境

- 使用 Python 3.12 和可访问显卡的 CUDA 版 PyTorch，先检查 CUDA 与 BF16 支持。
- 本机使用 PyTorch 2.14.1+cu126、Transformers 5.12.0、PEFT 0.22.0、Accelerate 1.16.0、bitsandbytes 0.51.0。CUDA 轮子和 NVIDIA 驱动需匹配。绘图可在独立环境安装 Matplotlib。
- 官方选择 Qwen/Qwen3.5-4B 的固定提交 851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a。下载核对官方文件大小和 LFS SHA-256。文本训练直接复制发布权重中的语言模型张量，保留位置和字节，剔除视觉与 MTP 组件。

[PyTorch 安装](https://pytorch.org/get-started/locally/) · [官方模型卡](https://huggingface.co/Qwen/Qwen3.5-4B) · [bitsandbytes 安装说明](https://huggingface.co/docs/bitsandbytes/v0.51.0/en/installation)

## 在 Windows 上复跑

从仓库根目录取得脚本位置，再切换到已准备的本机训练目录。将示例中的两个路径换成实际绝对路径。

```powershell
$repo = (Get-Location).Path
$work = 'D:\local-agent-training'
$python = 'D:\local-agent-training-env\Scripts\python.exe'
New-Item -ItemType Directory -Force -Path $work | Out-Null
Set-Location -LiteralPath $work
& $python -B -X utf8 "$repo\training\prepare_model.py"
& $python -B -X utf8 "$repo\training\prepare_text_model.py"
& $python -B -X utf8 "$repo\training\train_qlora.py" --output .\experiment-01 --repo $repo --max-length 256 --more-steps 16
& $python -B -X utf8 "$repo\training\report.py" .\experiment-01
& $python -B -X utf8 "$repo\training\plot_training.py" .\experiment-01
```

大文件中断时可用同目录下的 resume_streams.py 从已保留的前缀续传。运行使用全新输出目录。首个优化步须具有有限损失、非零梯度及可检测的适配器参数更新，才开始后续训练。

脚本保存 44 条合成训练样本、4 条独立验证题和 16 条独立测试题，以及样本 SHA-256、基础提交、量化配置与运行环境。评测固定同一语言权重、NF4 设置、模板和贪心解码，只开关适配器。计算器题在取得符合参数约束的工具请求后执行仓库的计算器。

训练完成后若需要从保存的权重单独复跑评测，可将旧的逐题和汇总评测文件移至备份目录，然后在相同工作目录运行：

```powershell
& $python -B -X utf8 "$repo\training\train_qlora.py" --output .\experiment-01 --repo $repo --evaluate-only
```

如需在本地评测中心展示实测记录，可将 report.py 生成并核对的 model-lab-report.json 放到助手的数据目录。报告保存首步峰值、分项成绩和逐题输出。使用 Ollama 运行转换后的模型时，需要单独核验转换结果和推理兼容性。

## 从网页使用已验证的适配器

在完成上面的本机训练后，从 PowerShell 写入网页配置。把训练目录、Python 路径和适配器目录替换为实际路径。示例默认启用图片能力，视觉预处理配置由上面的下载脚本一并获取。

```powershell
$trainingDir = 'D:\local-agent-training'
$trainingPython = 'D:\local-agent-training-env\Scripts\python.exe'
$adapterDir = Join-Path $trainingDir 'experiment-01\adapter'
$officialDir = Join-Path $trainingDir 'official-model'
$appData = Join-Path $env:LOCALAPPDATA 'LocalOllamaAssistant'
New-Item -Path $appData -ItemType Directory -Force | Out-Null
$adapterHash = (Get-FileHash -LiteralPath (Join-Path $adapterDir 'adapter_model.safetensors') -Algorithm SHA256).Hash
[ordered]@{
    python = $trainingPython
    base = Join-Path $trainingDir 'text-model'
    tokenizer = $officialDir
    adapter = $adapterDir
    adapter_sha256 = $adapterHash.ToLowerInvariant()
    vision_base = $officialDir
} | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath (Join-Path $appData 'qlora-runtime.json')
```

视觉环境还需安装与本机 PyTorch 构建匹配的 torchvision 及 Pillow。验收环境使用 PyTorch `2.14.1+cu126`、torchvision `0.29.1+cu126` 和 Pillow `13.0.0`。 [PyTorch 与 torchvision 安装](https://pytorch.org/get-started/locally/)

在仓库目录重启网页服务，再从聊天页顶部选择「Qwen3.5-4B · 优化版」。启用视觉时会显示「支持图片」标记，可在普通对话中上传图片。视觉编码器使用同一官方提交的原始权重，图片最长边按 1024 像素处理。运行时逐个核对加载后的适配器张量。

`vision_base` 为可选字段，省略时优化版提供文字对话和工具调用。首次发消息时，网页通过本机训练环境加载权重，整轮结束后释放显存。原 Ollama 模型仍可在同一个菜单中使用。使用 `--data-dir` 启动独立工作区时，把 `qlora-runtime.json` 写入该目录。
