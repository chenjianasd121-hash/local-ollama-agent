import json
from urllib.error import URLError

from chat_ollama import DEFAULT_MODEL, ask_ollama


SKILLS_SCHEMA = {
    "type": "object",
    "properties": {
        "skills": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["skills"],
    "additionalProperties": False,
}


def extract_skills(
    text: str, *, criteria: str = "提取原文明确出现的技术名称。", model: str = DEFAULT_MODEL,
    think: bool | str | None = False,
) -> list[str]:
    prompt = (
        f"{criteria} 将提取出的技术名称放入 skills 列表。"
        "逐字复制完整名称，保留原文紧随名称的版本号，例如保留 Vue 3。"
        "按出现顺序去重。没有符合条件的技术时返回空列表。\n"
        f"原文：{text}"
    )
    answer = ask_ollama(prompt, model=model, output_schema=SKILLS_SCHEMA, temperature=0, think=think)

    try:
        skills = json.loads(answer)["skills"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise ValueError("模型回复缺少可读取的 skills 字段。") from error

    if not isinstance(skills, list) or not all(isinstance(skill, str) for skill in skills):
        raise ValueError("模型回复中的 skills 必须是字符串列表。")
    return skills


if __name__ == "__main__":
    text = input("输入一段经历（直接回车使用示例）：").strip()
    text = text or "我用 Python、FastAPI 和 Docker 部署了一个服务。"
    try:
        skills = extract_skills(text)
    except (URLError, TimeoutError, ValueError) as error:
        raise SystemExit(f"技能提取失败：{error}") from None
    print(json.dumps({"skills": skills}, ensure_ascii=False))
