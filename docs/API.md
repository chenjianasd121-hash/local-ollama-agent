# 本地知识库 API

开发与运行地址为 `http://127.0.0.1:8767`。所有知识库接口均要求 `X-Local-Profile` 为当前浏览器的 UUID，使用原助手建立的浏览器本机标识。以下路径从 `/api/v1` 开始。

| 请求 | 载荷与结果 |
| --- | --- |
| `GET /libraries` | 返回当前浏览器的知识库、文档数和配置的嵌入模型。 |
| `POST /libraries` | JSON `{"name":"项目资料","description":"接口和部署"}`。201 返回 `library`。 |
| `PATCH /libraries/{library_id}` | 可选 JSON 字段 `name`、`description`、`archived`。使用 `archived: true` 归档、`false` 恢复。 |
| `GET /libraries/{library_id}/documents` | 返回 `documents` 与每份文档的版本、标签、索引状态和进度。 |
| `POST /libraries/{library_id}/documents?name=guide.pdf&tag=部署` | URL 编码文件名与标签，请求体为文件二进制，`Content-Type: application/octet-stream`。重复标签参数可传多次。排队返回 202，同库内容重复返回 200 与 `duplicate: true`。 |
| `PUT /documents/{id}/content?name=guide.pdf&version=1` | 上传替换文件。必须带当前版本，可传标签。版本冲突返回 409。接受后旧版即退出检索。 |
| `PATCH /documents/{id}` | JSON `{"tags":["部署"]}`。 |
| `POST /documents/{id}/retry` | 失败重试或就绪文档重新索引，202 返回状态。 |
| `DELETE /documents/{id}?version=1` | 删除知识库中的上传副本与索引，需带当前版本。 |
| `POST /search` | JSON `{"question":"端口是多少？","scope":{"library_id":"<UUID>","mode":"hybrid","rerank":true}}`。返回候选及片段正文。 |
| `GET /chunks/{id}` | 获取当前可见的引文原文、文件名、版本及定位。来源已失效、归档或不属于当前浏览器时返回 404。 |

可用 `scope` 字段为 `library_id`、`document_id`、`tag`、`mode`、`rerank`。检索方式为 `keyword`、`vector` 或 `hybrid`。问答每轮限定一个库。`similarity` 是向量余弦相似度，关键词模式中为 null。`score` 是相应模式的排名分数。

现有 `POST /api/chat` 的普通请求和响应仍兼容。显式传 `rag` 才使用知识问答。

```json
{
  "session": "9523053b-3dc8-40ac-b102-350cc330cecb",
  "revision": 0,
  "message": "极光任务看板使用哪个组件库？",
  "model": "qwen3.5:4b",
  "think": false,
  "rag": {
    "library_id": "edb508b9-7682-4369-97cb-24798b2f5cab",
    "mode": "hybrid",
    "rerank": true
  }
}
```

知识问答的成功响应增加 `rag`。其中 `state` 为 `answered` 或 `insufficient`，`citations` 保存序号与片段 ID，`candidates` 保存候选定位和分数。正文中的 [1] 与引用编号对应。历史界面展开时通过片段接口重新校验并读取原文。`revision` 的重试去重语义保持一致，检索范围也参加重复请求判断。

索引状态为 `queued → parsing → embedding → ready`，任一步骤失败会记录 `failed` 和可读错误。返回的 `done`、`total`、`reused` 是该文档的实际片段计数。向量模型变更后可重新索引，或暂时切换关键词检索。

错误对象包含面向用户的 `error` 和稳定的 `code`。常见状态为参数 400、不可见 404、状态或版本冲突 409、超限 413、格式 415、本机模型繁忙 429、数据库或模型暂不可用 503。
