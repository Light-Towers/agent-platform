/* ============================================================================
 * clipboard.ts — 剪贴板图片提取（会话粘贴图片提问）
 *
 * 单一实现：从 ClipboardEvent.items 挑出 image/* 项转成 File。
 * 边界（P4）：非图片项（文本/HTML）一律忽略 ⇒ 纯文本粘贴不受干预；
 * 返回空数组表示"没有图片"，调用方据此决定是否 preventDefault。
 * ==========================================================================*/

/** 从剪贴板条目里提取图片 File；无图片返回空数组。
 *  DataTransferItemList 是类数组（非 Array），故用 ArrayLike 而非 readonly []。 */
export function extractImageFiles(items: ArrayLike<DataTransferItem> | undefined): File[] {
  if (!items) return []
  const files: File[] = []
  for (const item of Array.from(items)) {
    if (!item.type.startsWith('image/')) continue
    const file = item.getAsFile()
    if (file) files.push(file)
  }
  return files
}

/** 从「网页/聊天工具复制图片」的剪贴板里补提图片。
 *  这类来源没有 image/* file item，图片藏在 text/html 的 <img src="data:..."> 或
 *  text/uri-list 的 data: URL 里。file item 已命中时不要调用本函数（避免重复上传）。
 *  仅接受 data:image/*;base64 与 data:image/*（URL 编码），不拉取外域 URL（隐私/边界面）。 */
export function extractImageFromClipboardData(data: DataTransfer | null | undefined): File | null {
  if (!data) return null
  const html = data.getData('text/html') ?? ''
  const m = html.match(/<img\b[^>]*\bsrc\s*=\s*["']?(data:image\/[^"'\s>]+)/i)
  const uri = m?.[1] ?? data.getData('text/uri-list')?.trim() ?? ''
  if (!uri.startsWith('data:image/')) return null
  return dataUrlToFile(uri)
}

/** data: URL → File；解析失败返回 null（不抛，让调用方走纯文本粘贴）。 */
function dataUrlToFile(url: string): File | null {
  const comma = url.indexOf(',')
  if (comma < 0) return null
  const meta = url.slice(0, comma)          // data:image/png;base64
  const payload = url.slice(comma + 1)
  const mime = meta.match(/^data:(image\/[a-z0-9.+-]+)/i)?.[1] ?? 'image/png'
  try {
    // 显式 Uint8Array<ArrayBuffer>：TS 6 的 BlobPart 要求 ArrayBufferView<ArrayBuffer>，
    // 不接受宽泛的 ArrayBufferLike（TextEncoder.encode/atob 的默认返回类型）。
    let bytes: Uint8Array<ArrayBuffer>
    if (/;base64/i.test(meta)) {
      const bin = atob(payload)
      bytes = new Uint8Array(new ArrayBuffer(bin.length))
      for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i)
    } else {
      const encoded = new TextEncoder().encode(decodeURIComponent(payload))
      bytes = new Uint8Array(new ArrayBuffer(encoded.byteLength))
      bytes.set(encoded)
    }
    const ext = mime.split('/')[1]?.split('+')[0] ?? 'png'
    return new File([bytes], `clipboard-image.${ext}`, { type: mime })
  } catch {
    return null
  }
}
