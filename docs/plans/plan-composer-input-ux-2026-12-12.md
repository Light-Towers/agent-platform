# Plan：对话输入区体验对齐 Dify / Open WebUI — 2026-12-12

> 类型：Plan + 实现（用户拍板「完整对齐」+「知识范围保留工具条」后编码）。
> 状态：**已实现；全部门禁绿；深浅两态真浏览器截图确认**。
> 基准：工作区 `2ad7b110`；参考 Dify 的 chat-input-area/index.tsx + operation.tsx、Open WebUI 的 MessageInput.svelte（实取源码，非记忆；外部项目路径不用反引号，避免被仓内文档引用校验当成待解析路径）。
> 约束：`docs/principles/README.md`（用户视角 / P3 机制统一）、check-tokens 断言 1/3/4、组件无 `<style>` 块（形状落 base.css）。

## 1. 调研结论（两家一致）

Dify 与 Open WebUI 输入区同构：

- 圆角卡片容器（边框 + 阴影）承载整个输入区，不是散件平铺；
- 自增高 textarea（`react-textarea-autosize` / RichTextInput，minRows=1、封顶内滚）替代单行 input；
- **Enter 发送 / Shift+Enter 换行**，且都专门防 IME 组合态误发（Dify `isComposingRef` + compositionend 延迟 50ms；Open WebUI `inOrNearComposition` + Safari 500ms）；
- 工具条沉到卡片底部一行：左附件/语音图标按钮，右发送钮（`variant=primary`，空内容 disabled）；
- 待发文件/图片以 chip/缩略图在 textarea 上方；
- 拖拽上传（`FileDrop` 包整卡）+ 粘贴图片；
- `canSend = !disabled && !!query.trim()`。

## 2. 当前差距（截图实证）

单行 `<input>`；一排散件（原生「选择文件」按钮 +「未选择任何文件」+ 知识范围 + 发送 + 提示）；发送钮仅 `aria-disabled` 视觉不禁用；无 Shift+Enter、无 IME 防护；无拖拽。

## 3. 改造项（用户选定：完整对齐 + 知识范围留工具条）

| # | 改动 | 文件 |
|---|---|---|
| 1 | 卡片化：`.composer` 改圆角+边框+阴影卡片，容纳 textarea + 工具条 | base.css |
| 2 | 自增高 `<textarea rows=1>` + `@input` 按 scrollHeight 调高，CSS `max-height` 封顶内滚 | ChatView.vue / base.css / tokens.css |
| 3 | Enter 发送 / Shift+Enter 换行 + `isComposing` 防护（compositionstart/end + 原生 `e.isComposing`） | ChatView.vue |
| 4 | 工具条下沉一行：左侧图片图标按钮（隐藏原生「选择文件」文字）+ 知识范围紧凑下拉，右侧发送钮 | ChatView.vue |
| 5 | 发送钮改原生 `disabled`，去掉「输入为空时不能提交」旁注；忙时文案仍为「等待 done…」 | ChatView.vue |
| 6 | 图片缩略图保留在卡片内工具条上方，单张可删 | ChatView.vue |
| 7 | 拖拽上传：卡片 `@dragover.prevent` / `@drop.prevent`，复用 `uploadImageFile` | ChatView.vue |
| 8 | 占位文案改为「输入问题，Enter 发送，Shift+Enter 换行（可直接粘贴/拖入图片）」 | ChatView.vue |

## 4. 不做的范围

- 不引 ProseMirror / react-textarea-autosize 等新依赖（原生 textarea + JS 自增高足够）。
- 不新增菜单层、不改路由 / 能力码 / 后端。
- 知识范围下拉不折叠进「更多」菜单（用户明确要留在工具条）。
- 不改 `canSubmit` 语义（已含非空 + 非忙）。

## 5. 验收

| 场景 | 通过标准 |
|---|---|
| 短输入 | 卡片内单行 textarea，工具条一行，知识范围在左、发送在右 |
| 长输入 | textarea 自动增高到封顶后内部滚动，不撑破布局 |
| Enter / Shift+Enter | Enter 发送；Shift+Enter 换行；中文输入法选字按 Enter 不发送 |
| 空输入 | 发送钮原生 disabled 且视觉置灰，无「输入为空时不能提交」旁注 |
| 图片 | 选文件/粘贴/拖拽三入口都进同一上传链路；缩略图可单张删除 |
| 门禁 | check:tokens / check:events / check:ui-consistency / lint / typecheck / verify:sse / build 全绿 |
| 渲染 | 真浏览器截图确认卡片两态（深色 `composer.png` / 浅色 `composer-light.png`，含输入 + 图片缩略图） |
