# Plan：对话文件问答 + 历史附件回显 — 2026-12-12

> 类型：Plan + 实现（用户拍板「图片 + 文本类文档」+「历史完整回显」后编码）。
> 基准：工作区 `3c18efeb`（粘贴图片 data URI 修复已上线）；本文件是下一批。
> 约束：AGENTS.md 开发范式（非 T0 先 Spec）、`docs/principles/README.md`（用户视角 / P1 修类不修点 / P4 边界先行）、D2 决策（新端点 + 新表 + 契约变更，需用户拍板——已在本文件上方 question 拍板）。
> 调研证据：ses_d96780662ffecHGOVisIfEpHGN（逐条带行号）。

## 0. 两个问题

1. **历史问题里图片消失**：图片 bytes 在 PG `chat_images` 表，但没有和消息关联；落库时只写文本。
2. **对话要支持文件问答（带类型限制）**：当前只有 `/chat/upload-image` 图片通道。

## 1. 根因（精确定位）

图片丢失是「落库 → 读回 → 渲染」三层连续丢弃，不是单点：

| 层 | 丢失点 | 证据 |
|---|---|---|
| 落库 | `query_router.py:573` 调 `append_thread(..., req.query, ...)` 只传纯问题文本，images/context 从不传；`thread_persist.py:104` 写 `HumanMessage(content=纯文本字符串)` | 图片只进当轮 `PlannerContext.images`（`query_router.py:483`），字节留在 PG `chat_images`（`chat_images.py:29-39`，TTL 7d），无字段关联消息 |
| 读回 | `recall_exact.py:21-27` 对 multimodal content 只取 text parts，image parts 丢弃 | `HistoryItem.content: str`（`schemas.py:226`）也无承载位 |
| 渲染 | `ChatHistoryItem.content: string`（`sessions.ts:28`）；`ChatStream.vue:188` 用 `MarkdownText :text` 纯文本渲染；`markdown.ts:23-36` 无 image block | 即使 content 带 `![](url)` 也原样显示字符串 |

## 2. 设计（用户选定）

- **上传类型**：图片 `png/jpeg/webp/gif` + 文档 `pdf/docx/txt/md`。
- **文档处理**：后端抽文本拼进 prompt（不走 MinerU/KS，避免离线导入管线的 10min 轮询 + 入库语义）。docx 需 `python-docx` 可选依赖；pdf 复用 `pypdf`（`agent-platform[pdf]`）。
- **历史完整回显**：历史气泡显示图片缩略图 + 文件 chip，可点击查看原图。

## 3. 数据结构（前后端契约）

附件在前后端统一为一种形状（不绑定具体格式）：

```ts
type Attachment =
  | { kind: 'image'; ref: string; name: string; thumbUrl?: string }
  | { kind: 'file';  ref: string; name: string; mime: string }
```

- `HistoryItem`（schemas.py:223）+ `ChatHistoryItem`（sessions.ts:25）加 `attachments: list[Attachment] = []`。
- 落库：把附件元数据写进 `HumanMessage.additional_kwargs['attachments']`（LangChain 标准槽，不破坏 `content: str` 契约）；`append_thread` 增 `attachments` 参数（`thread_persist.py:64`）。
- 读回：`recall_exact._message_to_record` 从 `additional_kwargs` 取 attachments 原样带出（:41-47）。
- 图片 URL：历史缩略图走现有 `GET /img/{bucket}/{path}`（`image_router.py:66`）或新 `GET /chat/attachment/{ref}`（统一走鉴权 + 租户断言）。

## 4. 后端改动

| 文件 | 改动 |
|---|---|
| `chat_router.py` | 新 `POST /chat/upload-file`：白名单 pdf/docx/txt/md，大小上限，租户断言，存 PG（复用/扩展 `chat_images` 思路），返回 `{file_ref, name, mime}`；新 `GET /chat/attachment/{ref}` 取字节（图片走 `AuthImage` 式 Bearer）|
| `migrations/` | 新 `chat_files` 表（或扩展 `chat_images` 加 kind/mime/name 列）；TTL 7d |
| `import_router.py` | 抽取并扩展 `extract_text`：加 docx（`python-docx`），pdf 复用 `pypdf` |
| `query_router.py` | 新 `_resolve_files(context, tenant)` 把 ref 解析成文本；注入 `PlannerContext.files`；缓存键加文件签名（仿 `_image_signature`）；`append_thread` 调用带附件元数据 |
| `protocol.py` | `PlannerContext` 加 `files: list[str]` |
| `deterministic.py` | `_compose` 把解析文本并入 prompt blocks，走 `guard_input` 防注入 |
| `thread_persist.py` | `append_thread` 增 `attachments`，写入 `additional_kwargs` |
| `recall_exact.py` | `_message_to_record` 带出 attachments |
| `schemas.py` | `HistoryItem` 加 `attachments` |
| `config.py` | 文件类型白名单 / 大小上限 / TTL（配置与代码分离，P2） |

## 5. 前端改动

| 文件 | 改动 |
|---|---|
| `ChatView.vue` | 工具条加「文件」按钮 + accept 白名单；`pendingFiles` chip 列表（仿图片缩略图），可单删；与图片共用上传链路抽象 |
| `sse.ts` | `StreamQueryOptions` 加 `files?: readonly string[]`；body 写 `context.files` |
| `session.ts` | `pendingFiles` ref；`ask` 透传并在 `finally` 清空 |
| `sessions.ts` | `Attachment` 类型 + `ChatHistoryItem.attachments` |
| `ChatStream.vue` | 历史/本轮 user 气泡在 `MarkdownText` 旁渲染附件：图片缩略图（`AuthImage`）+ 文件 chip（名 + 类型）|
| 新/扩展 | `AttachmentChips.vue`（单一实现，历史与本轮共用，P3）|

## 6. 边界与不做

- 文档只抽文本进 prompt，不入库、不改知识库（避免污染）。
- 不接 MinerU/KS（全格式解析另立批次）。
- 上传解析设超时 + 失败降级（不让大文件阻塞 SSE 首帧）。
- 缓存键含附件签名（同文不同附件不串味）。
- 跨租户 ref 断言（仿 `chat_images.py:44`）。
- 不破坏现有 `content: str` 契约——附件走 `additional_kwargs`，老数据无附件时 `attachments=[]`。

## 7. 验收

| 场景 | 通过标准 |
|---|---|
| 上传图片提问 | 同现状，回答后历史气泡显示缩略图 |
| 上传 pdf/docx/txt/md 提问 | 文件 chip 显示；回答基于文档内容 |
| 刷新/切会话后再看历史 | 图片缩略图 + 文件 chip 仍在（完整回显）|
| 类型限制 | 非白名单类型被拒并给可读提示；超限大小被拒 |
| 旧会话（无附件） | `attachments=[]`，渲染与现状一致，零回归 |
| 跨租户 | 用 A 租户 ref 在 B 租户下取附件失败 |
| 门禁 | `make ci` 全绿 + 新增回归锁（落库带附件 / 读回带附件 / 契约字段齐）|
| 真浏览器 | 上传→回答→刷新→历史回显全链路截图 |

## 8. 复审触发

- 若 `python-docx`/`pypdf` 装不上或文档解析阻塞首帧超阈值 ⇒ 退回"仅图片 + 文本"并另立文档批次。
- 若 checkpointer 的 `additional_kwargs` 落 blob 丢失附件 ⇒ 改用独立 `channel_values.attachments` 通道。
