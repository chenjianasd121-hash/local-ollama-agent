"""Bundle genuine training evidence for the UI and the local review."""

import argparse
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run.resolve()
    config = read(run / "configuration.json")
    first = read(run / "first-step.json")
    assert first["step"] == 1 and first["parameter_delta"] > 0
    report = {
        "schema": 1, "status": "first_step_verified", "model": config["model"], "revision": config["revision"],
        "configuration": config, "first_step": first,
    }
    if (run / "training-summary.json").is_file():
        report["training"] = read(run / "training-summary.json")
        assert (run / "adapter" / "adapter_model.safetensors").stat().st_size > 0
    if (run / "evaluation-summary.json").is_file():
        evaluation = read(run / "evaluation-summary.json")
        cases = [json.loads(line) for line in (run / "evaluation-cases.jsonl").read_text(encoding="utf-8").splitlines()]
        locked = [json.loads(line) for line in (run / "test.jsonl").read_text(encoding="utf-8").splitlines()]
        assert len(cases) == config["test_samples"] == len(locked)
        assert len({case["id"] for case in cases}) == len(cases)
        for case, expected in zip(cases, locked):
            assert all(case[key] == value for key,value in expected.items())
        assert evaluation["scores"]["全部"]["baseline"] == sum(case["baseline"]["passed"] for case in cases)
        assert evaluation["scores"]["全部"]["adapted"] == sum(case["adapted"]["passed"] for case in cases)
        report.update(status="verified",evaluation=evaluation,cases=cases)
    file = run / "model-lab-report.json"
    file.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(file)
    if report["status"] != "verified":
        return

    train = report["training"]
    compare = report["evaluation"]
    validation = read(run/"validation-loss.json")
    text = [
        "# 第五阶段 · Qwen3.5-4B 本机 QLoRA 验收", "",
        f"- 官方模型 {config['model']}，提交 {config['revision']}。显卡为 {config['gpu']}。",
        f"- 使用 {config['base_precision']}，计算精度 {config['compute_precision']}，LoRA 秩 {config['lora_rank']}，"
        f"序列预算 {config['max_length']} tokens，微批次 {config['micro_batch']}。",
        f"- 合成训练集 {config['train_samples']} 条，独立验证集 {config['validation_samples']} 条，"
        f"独立测试集 {config['test_samples']} 条。数据集随验收记录保存。", "",
        "## 真实训练", "",
        f"首步 Loss 为 **{first['loss']:.4f}**，适配器参数最大变化 **{first['parameter_delta']:.8f}**。"
        f"PyTorch CUDA 峰值已分配 **{first['peak_allocated_mib']:.2f} MiB**，"
        f"峰值已保留 **{first['peak_reserved_mib']:.2f} MiB**。",
        "",
        f"首步通过后继续 {train['further_sft_steps']} 个优化步，总计 {train['steps']} 步。"
        f"所有训练步的最大保留显存是 {train['max_reserved_mib']:.2f} MiB。",
        "",
        "## 同一独立测试集的对照", "",
        "| 指标 | 原模型 | 加载适配器 |", "| --- | --- | --- |",
    ]
    for name, score in compare["scores"].items():
        text.append(f"| {name} | {score['baseline']}/{score['cases']} | {score['adapted']}/{score['cases']} |")
    text += [
        f"| 响应耗时中位数 | {compare['baseline_median_ms']:.0f} ms | {compare['adapted_median_ms']:.0f} ms |",
        f"| 独立验证集平均 Loss | {validation['baseline']['mean_loss']:.4f} | {validation['adapted']['mean_loss']:.4f} |",
        "",
        "比较使用同一 Qwen3.5-4B 官方语言权重、NF4 配置、提示模板、贪心解码与计算器执行器。"
        "基线关闭适配器，候选加载训练生成的适配器。通过率只描述这批本地合成题。",
        "",
        "改善用例 " + ("、".join(compare["improved"]) or "无") + "。退化用例 " + ("、".join(compare["regressed"]) or "无") + "。",
        "",
        "## 可核对的文件", "",
        "- [首步实测](first-step.json) · [逐步训练日志](training.jsonl) · [训练配置](configuration.json)",
        "- [真实评测汇总](evaluation-summary.json) · [逐题输出](evaluation-cases.jsonl) · [独立测试集](test.jsonl)",
        "- [Loss 与显存曲线](training-curves.png) · [适配器权重](adapter/adapter_model.safetensors)",
    ]
    (run / "验收报告.md").write_text("\n".join(text)+"\n",encoding="utf-8")


if __name__ == "__main__":
    main()
