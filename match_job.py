import json
from urllib.error import URLError

from chat_ollama import DEFAULT_MODEL
from extract_skills import extract_skills


def compare_skills(required: list[str], experience: list[str]) -> dict[str, list[str]]:
    experience_names = {skill.strip().casefold() for skill in experience}
    seen = set()
    result = {"matched": [], "missing": []}

    for skill in required:
        label = skill.strip()
        name = label.casefold()
        if not name or name in seen:
            continue
        seen.add(name)
        category = "matched" if name in experience_names else "missing"
        result[category].append(label)

    return result


def match_job(
    job_description: str, project_experience: str, *, model: str = DEFAULT_MODEL,
    think: bool | str | None = False,
) -> dict[str, list[str]]:
    required = extract_skills(
        job_description,
        criteria="提取岗位明确要求掌握的技术。排除仅作为加分项或明确无需掌握的技术。",
        model=model,
        think=think,
    )
    experience = extract_skills(
        project_experience,
        criteria=(
            "提取本人实际使用过或明确掌握的技术。"
            "排除本人明确未使用或未掌握、仅计划学习以及仅由他人使用的技术。"
        ),
        model=model,
        think=think,
    )
    return {"required": required, "experience": experience, **compare_skills(required, experience)}


if __name__ == "__main__":
    job = input("输入岗位要求（直接回车使用示例）：").strip()
    job = job or "岗位要求熟悉 Vue 3、TypeScript、Pinia 和 Docker。"
    project = input("输入项目经历（直接回车使用示例）：").strip()
    project = project or "我用 Vue 3 和 TypeScript 开发前端，用 Pinia 管理状态。"

    try:
        result = match_job(job, project)
    except (URLError, TimeoutError, ValueError) as error:
        raise SystemExit(f"岗位对照失败：{error}") from None

    print(json.dumps(result, ensure_ascii=False, indent=2))
