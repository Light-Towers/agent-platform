# Plan：聊天气泡数学公式版式优化（2026-12-16）

## 背景

指定会话中的数学回答内容正确，但页面把 `\(x+y\)` / `\[...\]` 当普通文本显示，导致版式割裂。前端 `markdown.ts` 明确只支持加粗/行内码/列表/代码块，零依赖、零 `v-html`，不能简单引入 KaTeX + v-html。

## 目标

1. 在不引入第三方 Markdown/LaTeX 库、不使用 `v-html` 的前提下，把常见公式标记渲染为可读文本；
2. 行内公式去掉 `\(...\)` 与 `$...$` 包装，按等宽数学样式展示；
3. 块级公式把 `\[...\]` 合并成一个独立公式块，避免每个反斜杠独占一行；
4. 保留原始文本安全边界，不解析 HTML、不执行脚本。

## 范围

- `web/src/utils/markdown.ts`：新增 math block 与 inline math token；
- `web/src/components/MarkdownText.vue`：渲染新 token；
- CSS：数学块/行内公式的可读样式；
- 前端事件/UI/token 门禁与 build。

## 不做

- 不引入 KaTeX / MathJax；
- 不渲染复杂 LaTeX 排版语义，只做安全、可读的纯文本归一化；
- 不修改历史会话中的回答原文；
- 不部署。
