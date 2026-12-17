<!-- ============================================================================
 * ChatView.vue — 对话视图（R4 从 App.vue 拆出，路由 `/chat/:sessionId?`）
 * 三栏：左会话目录 / 中消息流+提交 / 右可核抽屉（仅 admin 点开）。
 * URL 的 :sessionId 与 store 的 activeSessionId 双向同步：深链刷新直达、侧栏切换改地址栏。
 * 本件无 <style> 块，形状类落 base.css（理由见 ThemeToggle.vue 头注）。
 * ==========================================================================-->
<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'

import ChatStream from './ChatStream.vue'
import { useConversationsStore } from '../stores/conversations.ts'
import { useSessionStore } from '../stores/session.ts'
import { listKnowledgeBases, type KbKnowledgeBase } from '../api/kb.ts'
import { describeError } from '../api/errors.ts'
import { confirmDestructive } from '../utils/confirm.ts'

/** 会话删除二次确认（不可逆）：取消不删，确认才调 removeSession。 */
function onRemoveSession(id: string, title: string): void {
  if (!confirmDestructive({
    action: '删除会话',
    target: title,
    consequence: '该会话及全部对话历史将被永久移除。',
    reversible: false,
  })) return
  void removeSession(id)
}

const route = useRoute()
const router = useRouter()
const conversationsStore = useConversationsStore()
const sessionStore = useSessionStore()
const {
  activeSessionId, conversationsBusy, conversationsNotice, sessionList,
} = storeToRefs(conversationsStore)
const {
  loadHistory, loadSessions, newSession, removeSession, renameSession, selectSession, askCurrent,
} = conversationsStore
const {
  authToken, busy, canSubmit, knowledgeScope, pendingImages, pendingFiles, question, displayTerminal,
} = storeToRefs(sessionStore)
const { resetRound } = sessionStore
import { applyCredentialHeaders } from '../api/auth.ts'
import { extractImageFiles, extractImageFromClipboardData } from '../utils/clipboard.ts'
import type { ChatAttachment } from '../api/sessions.ts'

/* 会话传图（plan-image-qa-fullstack）：本地预览 + 上传后的不透明 ref。
 * 图片先 POST /chat/upload-image 存 PG，返回 ref 进 pendingImages，随 /query 发送。 */
const imagePreview = ref<string[]>([])
const fileUploadError = ref('')
const submittedQuestion = ref('')
const currentAttachments = ref<ChatAttachment[]>([])
const imageUploadError = ref('')

/**
 * 服务端错误信封 → 上屏文案。复用 api/errors.ts 的唯一解析点，不在这里另造第二份码表；
 * 只把稳定错误码拼到文案前，让 415 能直接区分类型/魔数/解码/预算问题。
 */
async function describeUploadError(resp: Response): Promise<string> {
  let code = ''
  try {
    const body: unknown = await resp.clone().json()
    if (body !== null && typeof body === 'object') {
      const candidate = (body as Record<string, unknown>).code
      if (typeof candidate === 'string' && candidate !== '') code = candidate
    }
  } catch { /* 非 JSON 信封交由 describeError 兜底 */ }
  const text = await describeError(resp)
  return code === '' ? text : `${code}：${text}`
}

const IMAGE_MIME_TO_EXT: Record<string, string> = {
  'image/png': '.png',
  'image/jpeg': '.jpg',
  'image/webp': '.webp',
  'image/gif': '.gif',
}
const IMAGE_EXT_TO_MIME: Record<string, string> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
}
const DOC_EXTS = new Set(['.pdf', '.docx', '.txt', '.md', '.markdown'])
const MAX_IMAGE_BYTES = 5 * 1024 * 1024
const MAX_DOC_BYTES = 20 * 1024 * 1024

function fileExt(name: string): string {
  return '.' + (name.split('.').pop() ?? '').toLowerCase()
}

function formatBytes(bytes: number): string {
  return `${(bytes / 1024 / 1024).toFixed(1)}MB`
}

/** 上传需要 session_id；没有会话时先建一个，避免合法文件因缺会话被服务端拒绝。 */
async function ensureSessionForUpload(): Promise<string> {
  if (activeSessionId.value) return activeSessionId.value
  await createSession()
  return activeSessionId.value
}

function imageMimeForUpload(file: File): string | null {
  const mime = file.type.toLowerCase()
  const ext = fileExt(file.name)
  if (IMAGE_MIME_TO_EXT[mime] !== undefined) return mime
  return IMAGE_EXT_TO_MIME[ext] ?? null
}

function isSupportedImage(file: File): boolean {
  return imageMimeForUpload(file) !== null
}

/** 单张图片上传（P3 单一实现）：选文件与粘贴两条入口共用同一套校验/上传/预览。 */
async function uploadImageFile(file: File): Promise<void> {
  if (!isSupportedImage(file)) {
    imageUploadError.value = '仅支持 png / jpeg / webp / gif 图片'
    return
  }
  if (file.size > MAX_IMAGE_BYTES) {
    imageUploadError.value = `图片超过 ${formatBytes(MAX_IMAGE_BYTES)}，当前 ${formatBytes(file.size)}`
    return
  }
  if (pendingImages.value.length >= 4) {
    imageUploadError.value = '最多 4 张图片'
    return
  }
  const sessionId = await ensureSessionForUpload()
  if (!sessionId) {
    imageUploadError.value = '会话创建失败，请稍后重试'
    return
  }
  const canonicalMime = imageMimeForUpload(file)
  if (canonicalMime === null) {
    imageUploadError.value = '仅支持 png / jpeg / webp / gif 图片'
    return
  }
  const form = new FormData()
  form.append('file', new File([file], file.name, { type: canonicalMime }))
  form.append('session_id', sessionId)
  const headers = new Headers()
  applyCredentialHeaders(headers, { token: authToken.value })
  try {
    const resp = await fetch('/chat/upload-image', { method: 'POST', headers, body: form })
    if (!resp.ok) {
      imageUploadError.value = await describeUploadError(resp)
      return
    }
    const data = await resp.json() as { image_ref?: string }
    if (data.image_ref) {
      pendingImages.value = [...pendingImages.value, data.image_ref]
      imagePreview.value = [...imagePreview.value, URL.createObjectURL(file)]
    }
  } catch {
    imageUploadError.value = '图片上传失败（服务端不可达）'
  }
}

/** 单个附件的统一分流：图片走 /chat/upload-image，文档走 /chat/upload-file。
 *  是否图片由 MIME + 扩展名共同判定，避免系统 MIME 缺失。 */
async function uploadAttachment(file: File): Promise<void> {
  if (isSupportedImage(file)) {
    await uploadImageFile(file)
    return
  }
  await uploadChatFile(file)
}

/** 统一附件入口：用户只看到一个「文件」按钮，图片和文档都从这里进入。 */
async function onPickAttachment(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ''  // 允许重复选同一文件
  imageUploadError.value = ''
  fileUploadError.value = ''
  for (const file of files) await uploadAttachment(file)
}

/** 对话文档上传：白名单与后端一致；最多 4 份，返回 ref 随 /query 发送。 */
async function uploadChatFile(file: File): Promise<void> {
  const ext = fileExt(file.name)
  if (!DOC_EXTS.has(ext)) {
    fileUploadError.value = '仅支持 pdf / docx / txt / md 文档'
    return
  }
  if (file.size > MAX_DOC_BYTES) {
    fileUploadError.value = `文档超过 ${formatBytes(MAX_DOC_BYTES)}，当前 ${formatBytes(file.size)}`
    return
  }
  if (pendingFiles.value.length >= 4) {
    fileUploadError.value = '最多 4 份文档'
    return
  }
  const sessionId = await ensureSessionForUpload()
  if (!sessionId) {
    fileUploadError.value = '会话创建失败，请稍后重试'
    return
  }
  const form = new FormData()
  form.append('file', file)
  form.append('session_id', sessionId)
  const headers = new Headers()
  applyCredentialHeaders(headers, { token: authToken.value })
  try {
    const resp = await fetch('/chat/upload-file', { method: 'POST', headers, body: form })
    if (!resp.ok) {
      fileUploadError.value = await describeUploadError(resp)
      return
    }
    const data = await resp.json() as { file_ref?: string; name?: string; mime?: string }
    if (data.file_ref) {
      pendingFiles.value = [...pendingFiles.value, {
        ref: data.file_ref,
        name: data.name || file.name,
        mime: data.mime || file.type || '',
      }]
      fileUploadError.value = ''
    }
  } catch {
    fileUploadError.value = '文档上传失败（服务端不可达）'
  }
}

function removeFile(index: number): void {
  pendingFiles.value = pendingFiles.value.filter((_, i) => i !== index)
}

/** 粘贴图片提问：剪贴板里的图片 File 直接走与选文件相同的上传链路。
 *  图片是"附带"不是文字，阻止默认行为避免被塞进 question 输入框。 */
async function onPasteImage(event: ClipboardEvent): Promise<void> {
  let files = extractImageFiles(event.clipboardData?.items)
  // 网页/聊天工具复制的图片没有 image file item，藏在 text/html 的 data: URI 里——补兜底。
  if (files.length === 0) {
    const extra = extractImageFromClipboardData(event.clipboardData)
    if (extra) files = [extra]
  }
  if (files.length === 0) return  // 纯文本粘贴照常，不干预
  event.preventDefault()
  imageUploadError.value = ''
  for (const file of files) await uploadImageFile(file)
}

/* 知识范围清单：本视图的局部 UI 态。拉取失败不拦提问，只退化成「全部知识库」一项。 */
const knowledgeBases = ref<readonly KbKnowledgeBase[]>([])
const knowledgeBasesNotice = ref('')
async function refreshKnowledgeBases(): Promise<void> {
  try {
    knowledgeBases.value = await listKnowledgeBases(authToken.value)
    knowledgeBasesNotice.value = ''
  } catch (err) {
    knowledgeBasesNotice.value = err instanceof Error ? err.message : String(err)
  }
}

/* 深链 → store：子组件的 mounted 先于父组件 App 的 mounted，故这里先落选中 id，
 * App 随后的 loadSessions 不会用「最近活跃」把深链覆盖掉。 */
watch(() => route.params.sessionId, async (sid) => {
  if (typeof sid === 'string' && sid !== '' && sid !== activeSessionId.value) {
    await selectSession(sid)
  }
}, { immediate: true })

/* store → 地址栏：侧栏切换与新建后把当前会话写进 URL，前进/后退因此可还原。 */
async function pickSession(id: string): Promise<void> {
  await selectSession(id)
  await router.push({ name: 'chat', params: { sessionId: id } })
}
async function createSession(): Promise<void> {
  await newSession()
  if (activeSessionId.value) await router.push({ name: 'chat', params: { sessionId: activeSessionId.value } })
}

onMounted(() => { void refreshKnowledgeBases() })

/* ---- 输入卡交互（对齐 Dify / Open WebUI）----
 * textarea 自增高：一行起，按 scrollHeight 写高度，封顶走 --composer-max-h（CSS 内滚）。
 * 用 textarea 而不是 contenteditable：本仓只做轻量对齐，不引 ProseMirror 那套编辑器。 */
const inputRef = ref<HTMLTextAreaElement | null>(null)
function autoResize(): void {
  const el = inputRef.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${el.scrollHeight}px`
}

/* 输入法组合态：中文选字时按 Enter 是「确认候选字」不是「发送」，必须吞掉。
 * 原生 e.isComposing 覆盖主流浏览器；isComposing ref 兜 compositionstart/end 之间那一段。 */
const isComposing = ref(false)
function onComposingEnd(): void {
  // Safari 的 compositionend 早于 keydown，延迟一拍再放行，避免按 Enter 选字误发。
  setTimeout(() => { isComposing.value = false }, 50)
}
function onInputKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter') return
  if (event.isComposing || isComposing.value) return
  if (event.shiftKey) return  // Shift+Enter 换行，交给 textarea 默认行为
  event.preventDefault()
  void submit()
}

/* 拖拽上传：整个输入卡是投放区，图片走与选文件/粘贴相同的上传链路。 */
const isDragging = ref(false)
async function onDropImage(event: DragEvent): Promise<void> {
  isDragging.value = false
  const files = Array.from(event.dataTransfer?.files ?? [])
  imageUploadError.value = ''
  fileUploadError.value = ''
  for (const file of files) await uploadAttachment(file)
}

/** 单张移除待发图片：预览 URL 与上传 ref 必须同步摘除，否则会多发一张。 */
function removeImage(index: number): void {
  URL.revokeObjectURL(imagePreview.value[index] ?? '')
  imagePreview.value = imagePreview.value.filter((_, i) => i !== index)
  pendingImages.value = pendingImages.value.filter((_, i) => i !== index)
}

async function submit(): Promise<void> {
  // 本轮气泡的快照：ask() 发送后输入框/附件都会被清，先留住用户这一刻看到的内容。
  submittedQuestion.value = question.value.trim()
  currentAttachments.value = [
    ...pendingImages.value.map((ref) => ({ kind: 'image', ref, name: ref.split('/').pop() ?? '' })),
    ...pendingFiles.value.map((f) => ({ kind: 'file', ref: f.ref, name: f.name, mime: f.mime })),
  ]
  await askCurrent()
  // 成功：输入框与待发附件一次性清空。
  // 失败：恢复问题与附件快照，保证「重试本轮」不是只重发文字。
  if (displayTerminal.value === 'completed') {
    question.value = ''
    for (const url of imagePreview.value) URL.revokeObjectURL(url)
    imagePreview.value = []
  } else {
    pendingImages.value = currentAttachments.value
      .filter((a) => a.kind === 'image')
      .map((a) => a.ref)
    pendingFiles.value = currentAttachments.value
      .filter((a) => a.kind === 'file')
      .map((a) => ({ ref: a.ref, name: a.name ?? '', mime: a.mime ?? '' }))
  }
  imageUploadError.value = ''
  fileUploadError.value = ''
  await loadHistory()
  resetRound()
  await loadSessions()
  if (activeSessionId.value && route.params.sessionId !== activeSessionId.value) {
    await router.replace({ name: 'chat', params: { sessionId: activeSessionId.value } })
  }
  // 交互纪律（对标 AI SDK message.parts 模式）：过程**内嵌每轮气泡下方的折叠卡**，
  // 全部点击驱动、无自动跳转；答完要看过程就点消息流里该轮的「过程」卡。
}

const editingId = ref<string>('')
const draftTitle = ref('')
function startRename(s: { session_id: string; title: string }): void {
  editingId.value = s.session_id
  draftTitle.value = s.title
}
function cancelRename(): void {
  editingId.value = ''
  draftTitle.value = ''
}
async function commitRename(id: string): Promise<void> {
  const title = draftTitle.value.trim()
  if (!title) { cancelRename(); return }
  await renameSession(id, title)
  cancelRename()
}
</script>

<template>
  <div class="chat-shell">
    <!-- 左：会话目录 -->
    <aside class="chat-shell__sidebar ry-card">
      <div class="chat-shell__side-head">
        <h2 id="hSessions">
          会话
          <span class="count-badge">{{ sessionList.length }}</span>
        </h2>
        <button
          type="button"
          class="ry-btn ry-btn--primary"
          :aria-disabled="conversationsBusy"
          @click="createSession"
        >
          {{ conversationsBusy ? '…' : '+ 新建' }}
        </button>
      </div>
      <p
        v-if="conversationsNotice"
        class="banner"
      >
        <strong>{{ conversationsNotice }}</strong>
      </p>
      <ul class="session-list">
        <li
          v-for="s in sessionList"
          :key="s.session_id"
          class="session-list__item"
          :class="{ 'is-active': s.session_id === activeSessionId }"
        >
          <template v-if="editingId === s.session_id">
            <input
              v-model="draftTitle"
              class="ry-input session-list__edit"
              type="text"
              maxlength="200"
              :aria-label="`修改会话标题 ${s.title}`"
              @keydown.enter="commitRename(s.session_id)"
              @keydown.esc="cancelRename"
            >
            <button
              type="button"
              class="ry-btn ry-btn--text session-list__edit-ok"
              :aria-label="`保存标题 ${s.title}`"
              @click="commitRename(s.session_id)"
            >
              ✓
            </button>
            <button
              type="button"
              class="ry-btn ry-btn--text session-list__edit-cancel"
              :aria-label="'取消修改标题'"
              @click="cancelRename"
            >
              ✕
            </button>
          </template>
          <template v-else>
            <button
              type="button"
              class="ry-btn ry-btn--text session-list__pick"
              :aria-current="s.session_id === activeSessionId ? 'true' : undefined"
              @click="pickSession(s.session_id)"
            >
              {{ s.title || s.session_id }}
            </button>
            <button
              type="button"
              class="ry-btn ry-btn--text session-list__rename"
              :aria-label="`修改标题 ${s.title}`"
              @click="startRename(s)"
            >
              ✎
            </button>
            <button
              type="button"
              class="ry-btn ry-btn--text session-list__del"
              :aria-label="`删除会话 ${s.title}`"
              @click="onRemoveSession(s.session_id, s.title)"
            >
              ×
            </button>
          </template>
        </li>
      </ul>
      <p
        v-if="!sessionList.length"
        class="hint"
      >
        还没有会话。直接提问会自动建一个。
      </p>
    </aside>

    <!-- 中：消息流 + 提交区 -->
    <section class="chat-shell__main ry-card">
      <ChatStream
        :current-question="submittedQuestion"
        :current-attachments="currentAttachments"
      />
      <form
        class="composer chat-shell__composer"
        :class="{ 'is-dragging': isDragging }"
        @submit.prevent="submit"
        @dragover.prevent="isDragging = true"
        @dragleave.prevent="isDragging = false"
        @drop.prevent="onDropImage"
      >
        <div
          v-if="imagePreview.length > 0"
          class="composer__images"
        >
          <span
            v-for="(src, i) in imagePreview"
            :key="src"
            class="composer__thumb-wrap"
          >
            <img
              :src="src"
              class="composer__thumb"
              :alt="`待发送图片 ${i + 1}`"
            >
            <button
              type="button"
              class="composer__thumb-remove"
              :aria-label="`移除图片 ${i + 1}`"
              @click="removeImage(i)"
            >×</button>
          </span>
          <span class="hint">本轮附带 {{ imagePreview.length }} 张图片</span>
        </div>
        <div
          v-if="pendingFiles.length > 0"
          class="composer__images"
        >
          <span
            v-for="(f, i) in pendingFiles"
            :key="f.ref"
            class="attach-chip"
          >
            📄 {{ f.name }}
            <button
              type="button"
              class="composer__thumb-remove"
              :aria-label="`移除文件 ${f.name}`"
              @click="removeFile(i)"
            >×</button>
          </span>
          <span class="hint">本轮附带 {{ pendingFiles.length }} 份文档</span>
        </div>
        <textarea
          ref="inputRef"
          v-model="question"
          class="composer__input"
          rows="1"
          placeholder="输入问题，Enter 发送，Shift+Enter 换行（可粘贴图片或点「文件」上传图片/文档）"
          aria-label="问题"
          @input="autoResize"
          @paste="onPasteImage"
          @compositionstart="isComposing = true"
          @compositionend="onComposingEnd"
          @keydown="onInputKeydown"
        />
        <div class="composer__row">
          <span class="composer__attach">
            <button
              type="button"
              class="ry-btn"
              aria-label="上传文件或图片提问"
              title="上传图片或 pdf/docx/txt/md 文档"
            >＋ 文件</button>
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif,.pdf,.docx,.txt,.md,.markdown"
              multiple
              class="composer__file"
              aria-label="上传文件或图片提问"
              @change="onPickAttachment"
            >
          </span>
          <label class="o-head-sm">
            知识范围
            <select
              v-model="knowledgeScope"
              class="ry-input"
              aria-label="知识范围（检索收窄到所选知识库）"
            >
              <option value="">
                全部知识库
              </option>
              <option
                v-for="kb in knowledgeBases"
                :key="kb.knowledge_id"
                :value="kb.knowledge_id"
              >
                {{ kb.name || kb.knowledge_id }}（{{ kb.doc_count }} 篇）
              </option>
            </select>
          </label>
          <span
            v-if="imageUploadError !== '' || fileUploadError !== ''"
            class="hint"
          >{{ imageUploadError || fileUploadError }}</span>
          <span class="spacer" />
          <button
            v-if="displayTerminal === 'failed' && !busy"
            type="button"
            class="ry-btn ry-btn--text"
            @click="submit"
          >
            重试本轮
          </button>
          <button
            type="submit"
            class="ry-btn ry-btn--primary"
            :disabled="!canSubmit"
          >
            {{ busy ? '等待 done…' : '发送' }}
          </button>
        </div>
        <p
          v-if="knowledgeBasesNotice !== '' || knowledgeBases.length === 0"
          class="hint"
        >
          {{ knowledgeBasesNotice !== ''
            ? `知识库清单未取到：${knowledgeBasesNotice}（不影响提问，检索仍覆盖全部知识库）`
            : '服务端暂无已登记知识库；在知识库页上传并填写知识库 ID 后，这里会出现候选项。' }}
        </p>
      </form>
    </section>
  </div>
</template>
