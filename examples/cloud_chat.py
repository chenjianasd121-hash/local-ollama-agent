"""Send one test question to an explicitly selected cloud API."""

import argparse
import json
import os
import re
import sys
from getpass import getpass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


PROVIDERS = {
    "deepseek": ("https://api.deepseek.com", "DEEPSEEK_API_KEY"),
    "dashscope": ("https://{workspace_id}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_API_KEY"),
    "glm": ("https://open.bigmodel.cn/api/paas/v4", "ZHIPUAI_API_KEY"),
    "kimi": ("https://api.moonshot.cn/v1", "MOONSHOT_API_KEY"),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
}


def ask_cloud(provider: str, model: str, question: str, api_key: str, *, workspace_id: str = "") -> str:
    base_url, _ = PROVIDERS[provider]
    if provider == "dashscope":
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", workspace_id) or len(workspace_id) > 63:
            raise ValueError("请填写百炼北京工作空间 ID（--workspace-id 或 DASHSCOPE_WORKSPACE_ID）。")
        base_url = base_url.format(workspace_id=workspace_id)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": question}],
        "stream": False,
    }
    request = Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    with urlopen(request, timeout=120) as response:
        result = json.load(response)
    try:
        answer = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("接口回复缺少可读取的正文。") from error
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("模型没有返回正文。可尝试更短的问题或核对模型能力。")
    return answer.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="对指定云端模型发送一条测试问题。")
    parser.add_argument("provider", choices=PROVIDERS, help="云服务商。")
    parser.add_argument("model", help="该账号可用的模型 ID。")
    parser.add_argument("question", help="发送给该模型的测试文本。")
    parser.add_argument("--workspace-id", default=os.environ.get("DASHSCOPE_WORKSPACE_ID", ""), help="百炼北京工作空间 ID。")
    args = parser.parse_args()
    if not args.question.strip() or not args.model.strip():
        parser.error("模型 ID 和问题都需要非空文本。")

    _, key_name = PROVIDERS[args.provider]
    api_key = os.environ.get(key_name, "").strip()
    if not api_key and sys.stdin.isatty():
        api_key = getpass(f"输入 {key_name}（本次运行使用）> ").strip()
    if not api_key:
        parser.error(f"请在终端输入 API 密钥，或设置 {key_name} 环境变量。")

    try:
        print(ask_cloud(args.provider, args.model.strip(), args.question, api_key, workspace_id=args.workspace_id.strip()))
    except HTTPError as error:
        error.close()
        raise SystemExit(f"{args.provider} 接口返回 HTTP {error.code}。请核对模型 ID、密钥和账户额度。") from None
    except (URLError, TimeoutError):
        raise SystemExit(f"无法连接 {args.provider} 的云端接口。请检查网络后重试。") from None
    except ValueError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
