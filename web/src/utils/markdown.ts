/* ============================================================================
 * markdown.ts — 聊天气泡的极简 Markdown 解析（零依赖、零 v-html、零 XSS）
 *
 * 为什么自己解析而不上 marked + DOMPurify：本平台气泡里出现的 Markdown 只有
 * 四种形态（加粗/行内代码/有序或无序列表/```代码块），引第三方库要改 pnpm-lock、
 * Dockerfile 与内网构建链，且 v-html 一旦漏 sanitize 就是把模型输出当 HTML 执行。
 * ⇒ 这里把文本解析成**结构化 token 数组**，模板只用 Vue 插值渲染，模型输出永远是文本。
 *
 * 支持的子集（够覆盖 /query 答案与 /history 原文里实际出现的格式）：
 *   · **加粗**  → 行内 strong
 *   · `行内码`  → 行内 code
 *   · \(...\)  → 行内数学文本（只做 LaTeX 轻量归一化，不解析成 HTML）
 *   · "1. xxx" / "- xxx" / "* xxx" → 有序/无序列表项（连续行合并成一个 list 块）
 *   · \[ ... \] → 独立数学块（内部行合并，不让反斜杠独占一行）
 *   · ``` 起止   → 代码块（内部原样，不做行内解析）
 *   · 其它      → 段落（连续行合并，空行分段）
 *
 * extended=true（知识库切片预览专用，聊天气泡默认 false 不受影响）额外支持 PDF→MD 的产物：
 *   · "# / ## / ###" 标题 → heading 块（隐藏 # 号，按层级渲染）
 *   · <table><tr><td> HTML 表格 → table 块（渲染成真表格）
 *   · <sub>/<sup> → 行内上下标；$$…$$ → 代码块；Wingdings \uf0e0 → •
 * 关键边界：<headquarters 0.7> 一类关系抽取元组**不是 HTML**，绝不按标签剥掉。
 * ==========================================================================*/

export type InlineToken =
  | { kind: 'text'; text: string }
  | { kind: 'strong'; text: string }
  | { kind: 'code'; text: string }
  | { kind: 'math'; text: string }
  | { kind: 'ref'; text: string }
  | { kind: 'sub'; text: string }
  | { kind: 'sup'; text: string }

export type MdBlock =
  | { kind: 'paragraph'; lines: readonly InlineToken[][] }
  | { kind: 'list'; ordered: boolean; items: readonly InlineToken[][] }
  | { kind: 'code'; lines: readonly string[] }
  | { kind: 'math'; lines: readonly string[] }
  | { kind: 'heading'; level: number; tokens: readonly InlineToken[] }
  | { kind: 'table'; rows: readonly (readonly InlineToken[][])[] }

/**
 * 数学公式只做可见字符归一化，不把 LaTeX 当 HTML 解析。
 * \(...\) / \[...\] 的定界符在 parseInline / parseMarkdown 中剥掉；
 * \quad / \, 这类排版命令转成空格，避免反斜杠原样上屏。
 */
function normalizeMath(expr: string): string {
  return expr
    .replace(/\\quad|\\qquad/g, ' ')
    .replace(/\\[,;!]/g, ' ')
    .replace(/\\left|\\right/g, '')
    .replace(/\\cdot/g, '·')
    .replace(/\\times/g, '×')
    .replace(/\s+/g, ' ')
    .trim()
}

/** 解析一行里的 **加粗**、`行内码` 与 `[n]` 引用角标；未闭合的标记按普通文本保留，不吞字。 */
export function parseInline(line: string, extended = false): InlineToken[] {
  const out: InlineToken[] = []
  let buf = ''
  let i = 0
  const flush = () => {
    if (buf) { out.push({ kind: 'text', text: buf }); buf = '' }
  }
  while (i < line.length) {
    if (line.startsWith('**', i)) {
      const end = line.indexOf('**', i + 2)
      if (end > i + 2) {
        flush()
        out.push({ kind: 'strong', text: line.slice(i + 2, end) })
        i = end + 2
        continue
      }
    }
    if (line[i] === '`') {
      const end = line.indexOf('`', i + 1)
      if (end > i + 1) {
        flush()
        out.push({ kind: 'code', text: line.slice(i + 1, end) })
        i = end + 1
        continue
      }
    }
    if (line.startsWith('\\(', i)) {
      const end = line.indexOf('\\)', i + 2)
      if (end > i + 2) {
        flush()
        out.push({ kind: 'math', text: normalizeMath(line.slice(i + 2, end)) })
        i = end + 2
        continue
      }
    }
    // <sub>/<sup> 只认**精确标签**：<headquarters 0.7> 一类关系元组不会被误剥（P4 边界先行）
    if (extended) {
      const sub = line.startsWith('<sub>', i) ? 'sub' : line.startsWith('<sup>', i) ? 'sup' : null
      if (sub) {
        const close = `</${sub}>`
        const end = line.indexOf(close, i + sub.length + 2)
        if (end > i + sub.length + 2) {
          flush()
          out.push({ kind: sub, text: line.slice(i + sub.length + 2, end) })
          i = end + close.length
          continue
        }
      }
    }
    // [n] 引用角标：只认 1–3 位数字，渲染层据此锚定证据卡片；其它方括号按文本保留。
    if (line[i] === '[') {
      const ref = line.slice(i + 1).match(/^(\d{1,3})\]/)
      if (ref) {
        flush()
        out.push({ kind: 'ref', text: ref[1] ?? '' })
        i += 1 + (ref[0]?.length ?? 0)
        continue
      }
    }
    buf += line[i]
    i += 1
  }
  flush()
  return out
}

/** 是否列表行；返回有序标记与去掉标记后的正文。 */
function listLine(line: string): { ordered: boolean; body: string } | null {
  const ol = line.match(/^(\d+)\.\s+(.*)$/)
  if (ol) return { ordered: true, body: ol[2] ?? '' }
  const ul = line.match(/^[-*]\s+(.*)$/)
  if (ul) return { ordered: false, body: ul[1] ?? '' }
  return null
}

/** 把整段文本解析成块数组。extended=false 保持聊天气泡既有行为。 */
export function parseMarkdown(text: string, extended = false): MdBlock[] {
  const src = extended ? text.replace(/\uf0e0/g, '•') : text // PDF Wingdings 项目符号归一
  const lines = src.replace(/\r\n?/g, '\n').split('\n')
  const blocks: MdBlock[] = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i] ?? ''

    // 代码块：``` 起，到下一个 ``` 止（或到末尾，宽大地收尾）
    if (line.trimStart().startsWith('```')) {
      const code: string[] = []
      i += 1
      while (i < lines.length && !(lines[i] ?? '').trimStart().startsWith('```')) {
        code.push(lines[i] ?? '')
        i += 1
      }
      if (i < lines.length) i += 1 // 跳过收尾 ```
      blocks.push({ kind: 'code', lines: code })
      continue
    }

    // LaTeX \[...\]：聊天答案是多行定界符，合并成一个数学块，不让反斜杠独占行。
    if (line.trimStart().startsWith('\\[')) {
      const mathLines: string[] = []
      const first = line.trim().slice(2)
      if (first.trimEnd().endsWith('\\]')) {
        mathLines.push(normalizeMath(first.trimEnd().slice(0, -2)))
        i += 1
      } else {
        if (first.trim() !== '') mathLines.push(normalizeMath(first))
        i += 1
        while (i < lines.length && !(lines[i] ?? '').trim().startsWith('\\]')) {
          mathLines.push(normalizeMath(lines[i] ?? ''))
          i += 1
        }
        if (i < lines.length) i += 1
      }
      blocks.push({ kind: 'math', lines: mathLines })
      continue
    }

    // LaTeX $$…$$（PDF 切片里的公式块）→ 代码块，extended-only
    if (extended && line.trimStart().startsWith('$$')) {
      const code: string[] = []
      i += 1
      while (i < lines.length && !(lines[i] ?? '').trimStart().startsWith('$$')) {
        code.push(lines[i] ?? '')
        i += 1
      }
      if (i < lines.length) i += 1
      blocks.push({ kind: 'code', lines: code })
      continue
    }

    // HTML 表格（PDF 转换产物）：<table><tr><td>…</td></tr></table>，可能跨多行，extended-only
    if (extended && /^<table\b/i.test(line.trimStart())) {
      const buf: string[] = []
      while (i < lines.length) {
        buf.push(lines[i] ?? '')
        const closed = (lines[i] ?? '').includes('</table>')
        i += 1
        if (closed) break
      }
      const html = buf.join('\n')
      const rows: InlineToken[][][] = []
      const trRe = /<tr\b[^>]*>([\s\S]*?)<\/tr>/gi
      let tr: RegExpExecArray | null
      while ((tr = trRe.exec(html))) {
        const cells: InlineToken[][] = []
        const tdRe = /<t[dh]\b[^>]*>([\s\S]*?)<\/t[dh]>/gi
        let td: RegExpExecArray | null
        while ((td = tdRe.exec(tr[1] ?? ''))) cells.push(parseInline((td[1] ?? '').trim(), extended))
        if (cells.length) rows.push(cells)
      }
      if (rows.length) blocks.push({ kind: 'table', rows })
      else blocks.push({ kind: 'paragraph', lines: buf.map((l) => parseInline(l, extended)) })
      continue
    }

    // Markdown 标题 #/##/### → heading 块（隐藏 #），extended-only
    if (extended) {
      const h = line.match(/^(#{1,6})\s+(.+)$/)
      if (h) {
        blocks.push({ kind: 'heading', level: (h[1] ?? '').length, tokens: parseInline(h[2] ?? '', extended) })
        i += 1
        continue
      }
    }

    // 空行：结束当前段落
    if (line.trim() === '') { i += 1; continue }

    // 列表：连续同类型列表行合成一块
    const first = listLine(line)
    if (first) {
      const items: InlineToken[][] = []
      while (i < lines.length) {
        const item = listLine(lines[i] ?? '')
        if (!item || item.ordered !== first.ordered) break
        items.push(parseInline(item.body, extended))
        i += 1
      }
      blocks.push({ kind: 'list', ordered: first.ordered, items })
      continue
    }

    // 段落：连续非特殊行合成一块（行间用软换行，模板里每行一个 span）
    const para: InlineToken[][] = []
    while (i < lines.length) {
      const l = lines[i] ?? ''
      const isNewBlock = (
        l.trimStart().startsWith('\\[') || (
          extended && (
            /^#{1,6}\s+/.test(l) || /^<table\b/i.test(l.trimStart()) || l.trimStart().startsWith('$$')
          )
        )
      )
      if (l.trim() === '' || l.trimStart().startsWith('```') || listLine(l) || isNewBlock) break
      para.push(parseInline(l, extended))
      i += 1
    }
    if (para.length) blocks.push({ kind: 'paragraph', lines: para })
  }
  return blocks
}
