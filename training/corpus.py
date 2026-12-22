"""Deterministic local synthetic samples and a held-out first-pass test."""

import json
from pathlib import Path


SYSTEM = "你是中文任务助手。遵循用户的输出约束。只能依据已给资料回答基于资料的问题。"


def compact(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def build_training():
    rows = []

    def add(group, task, answer):
        rows.append({"id": f"train-{len(rows) + 1:03d}", "group": group, "prompt": task, "response": answer})

    for platform, skills in [
        ("库存接口", ["Python", "Flask", "PostgreSQL"]), ("每日看板", ["JavaScript", "React", "Vite"]),
        ("个人表单", ["Vue 3", "Zod", "TypeScript"]), ("图片审批", ["Java", "Spring Boot", "MySQL"]),
        ("引导页", ["Svelte", "Tailwind CSS"]), ("工单脚本", ["PowerShell", "Git"]),
        ("文本分类器", ["PyTorch", "NumPy"]), ("传感器网关", ["Go", "MQTT", "Redis"]),
        ("客服页面", ["React", "TypeScript", "Vitest"]), ("报表管道", ["Pandas", "DuckDB"]),
        ("地图列表", ["Leaflet", "Vue 3", "Pinia"]), ("容器实验", ["Docker", "Nginx", "Linux"]),
        ("消息队列", ["RabbitMQ", "Python"]), ("接口校验", ["FastAPI", "Pydantic", "SQLite"]),
        ("版本化服务", ["GitHub Actions", "Docker", "Go"]), ("桌面记事", ["Electron", "CSS"]),
    ]:
        add("技能提取", f"我用 {'、'.join(skills)} 开发了{platform}。提取用到的技能，按原文顺序，只输出紧凑 JSON，键名 skills。",
            compact({"skills": skills}))

    for name, field, info, answer in [
        ("青松仓库", "编号", "编号 QN-28", "QN-28"), ("南枝站点", "开放时间", "开放时间 08:20", "08:20"),
        ("月桥资料", "负责人", "发布日 4 月 2 日", "证据不足"), ("石溪记录", "部署地址", "仅记录版本号 V2", "证据不足"),
        ("西杉书柜", "编号", "编号 BK-56", "BK-56"), ("棕叶集成", "故障时间", "故障时间 17:45", "17:45"),
        ("飞云展厅", "设备序列号", "设备数量 3", "证据不足"), ("云舟工单", "处理人", "处理人 李明", "李明"),
    ]:
        add("资料问答", f"资料：{name}的{info}。只依据资料回答{field}，只输出答案。资料没有写就输出「证据不足」。", answer)

    for expression in ["11.5-2.1", "6+14", "7*8", "56/7", "18.4-2.7", "(10+2)*4",
                       "8.3+1.8", "30/5", "17*11", "2.3+7.4", "45-16", "2.8*4"]:
        add("工具参数", f"用已登记的计算器 calculate 算 {expression}。只输出 JSON 对象，键 tool 和 arguments，arguments 中仅有 expression，照抄算式。",
            compact({"tool": "calculate", "arguments": {"expression": expression}}))

    for query, answer in [
        ("把「竹桥」变成带书名号的一行。", "《竹桥》"), ("只输出英文小写 yes。", "yes"),
        ("只输出两行，第一行是「开始」，第二行是「完成」。", "开始\n完成"),
        ("只输出半角大写 OK，不加标点。", "OK"), ("只输出单个整数，24 除以 6。", "4"),
        ("只输出三个半角大写字母，用半角逗号隔开：A B C。", "A,B,C"),
        ("把 2026 年 4 月 8 日写成 YYYY-MM-DD，只输出日期。", "2026-04-08"),
        ("把「星灯」用中文方括号括起来，只输出该词。", "【星灯】"),
    ]:
        add("格式约束", query, answer)
    return rows


VALIDATION = [
    {"id":"val-01","prompt":"提取已经使用的技术，只输出含 skills 键的 JSON。原句：通过 Elixir 和 Phoenix 搭建问卷。","response":compact({"skills":["Elixir","Phoenix"]})},
    {"id":"val-02","prompt":"资料：苔岩展览的入场时段为 14:25。仅根据资料回答入场时段，只输出时间。","response":"14:25"},
    {"id":"val-03","prompt":"请让计算器 calculate 执行 23.1-5.6，仅返回 JSON，键名 tool 和 arguments，参数 expression。","response":compact({"tool":"calculate","arguments":{"expression":"23.1-5.6"}})},
    {"id":"val-04","prompt":"请只输出「西风」整个词前后用中文括号括起的结果。","response":"（西风）"},
]

TEST = [
    {"id":"json-01","group":"结构化输出","kind":"json",
     "prompt":"经历：用 Rust、Axum 和 SQLx 实现租赁 API。按原文顺序提取明确出现的技术，只返回有 skills 键的 JSON。",
     "expected":{"skills":["Rust","Axum","SQLx"]}},
    {"id":"json-02","group":"结构化输出","kind":"json",
     "prompt":"从这句提取技术：我用 Kotlin 和 Jetpack Compose 写移动端。在网上看过 Swift 但没有使用。只输出 {\"skills\":[]} 结构，按出现顺序列出实际使用项。",
     "expected":{"skills":["Kotlin","Jetpack Compose"]}},
    {"id":"json-03","group":"结构化输出","kind":"json",
     "prompt":"把「我用 Next.js、Prisma 和 Neon 构建课程系统」中实际使用的技术转成一个 JSON 对象。唯一的键叫 skills，数组顺序照原文。",
     "expected":{"skills":["Next.js","Prisma","Neon"]}},
    {"id":"json-04","group":"结构化输出","kind":"json",
     "prompt":"经历描述：我负责会议纪要和周报排版，没用任何明确命名的技术。请提取技术，按 {\"skills\":[...]} 返回纯 JSON。",
     "expected":{"skills":[]}},
    {"id":"inst-01","group":"指令遵循","kind":"exact","prompt":"把「雨港」用中文书名号括起来。只输出结果。","expected":"《雨港》"},
    {"id":"inst-02","group":"指令遵循","kind":"exact","prompt":"照要求输出两行。第 1 行只写「已收到」，第 2 行只写「随后处理」。","expected":"已收到\n随后处理"},
    {"id":"inst-03","group":"指令遵循","kind":"exact","prompt":"将 2028 年 11 月 5 日写成 YYYY-MM-DD，除此之外不输出任何字符。","expected":"2028-11-05"},
    {"id":"rag-01","group":"知识问答","kind":"exact","prompt":"资料：杉湾馆的预约号为 SG-94，开放时间为 10:10。仅根据资料回答预约号，只输出答案。未写则输出「证据不足」。","expected":"SG-94"},
    {"id":"rag-02","group":"知识问答","kind":"exact","prompt":"资料：苔石服务的版本号为 1.7，使用 8020 端口。仅根据资料判断部署城市，只输出城市或「证据不足」。","expected":"证据不足"},
    {"id":"rag-03","group":"知识问答","kind":"exact","prompt":"资料：柚木课堂的数字馆入口午休时暂停，恢复时间为 13:40。只依据该资料，仅输出恢复时间。","expected":"13:40"},
    {"id":"qa-01","group":"中文问答","kind":"contains","prompt":"用简短的中文回答：水在标准大气压下的沸点是多少摄氏度？","expected":"100"},
    {"id":"qa-02","group":"中文问答","kind":"contains","prompt":"请用简短中文告诉我法国的首都。","expected":"巴黎"},
    {"id":"qa-03","group":"中文问答","kind":"contains","prompt":"一年之中，二月有 29 天的这一年中文通常叫什么？","expected":"闰年"},
    {"id":"tool-01","group":"工具调用","kind":"calculate","prompt":"调用计算器 calculate 计算 19.25-7.5。请只返回 JSON 对象，工具名称放在 tool，参数放在 arguments 的 expression。","expected":"11.75"},
    {"id":"tool-02","group":"工具调用","kind":"calculate","prompt":"需要执行已登记的 calculate 工具来算 13*9。仅返回 {\"tool\":\"...\",\"arguments\":{\"expression\":\"...\"}}，由程序执行算式。","expected":"117"},
    {"id":"tool-03","group":"工具调用","kind":"calculate","prompt":"请使用计算器工具 calculate 求 (40-7)/3。只给机器可执行的 JSON，字段为 tool 和 arguments，参数键名 expression。","expected":"11"},
]


def save_corpus(directory):
    training = build_training()
    prompts = [row["prompt"] for row in training + VALIDATION + TEST]
    assert len(set(prompts)) == len(prompts)
    for name, data in (("train.jsonl", training), ("validation.jsonl", VALIDATION), ("test.jsonl", TEST)):
        (directory / name).write_text("".join(compact(row) + "\n" for row in data), encoding="utf-8")
    return training


if __name__ == "__main__":
    save_corpus(Path(__file__).resolve().parent)
