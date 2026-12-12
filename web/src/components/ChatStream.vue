<!-- ============================================================================
 * ChatStream.vue — 连续消息流（主流 chat 形态的对话主体）
 *
 * 把两块来源拼成**一条**自顶向下的气泡流：
 *   · 往轮：conversations store 的 /history 原文（切会话时回填，服务端权威）；
 *   · 本轮：session store 的 question（user 气泡）+ Answer.vue（assistant 气泡，流式）。
 * 任务过程以**折叠卡内嵌每轮 assistant 气泡下方**（对标 AI SDK message.parts /
 * ChatGPT 工具调用折叠块模式），不再用右侧抽屉：
 *   · 实时轮：busy 期间自动展开（事件实时滚入），完成后可手动收起为一行；
 *   · 历史轮：收起为「过程 · 状态」一行，点击就地展开——拉落库帧重喂 applyFrame
 *     回放（store 单槽）；展开态全局手风琴互斥（同一时刻至多一张卡展开）。
 * 本件无 <style> 块：形状类落在 base.css（见 ThemeToggle.vue 头注同一理由）。
 * ==========================================================================-->
<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'

import Answer from './Answer.vue'
import { resetLink } from './answerLink.ts'
import AttachmentChips from './AttachmentChips.vue'
import EvidenceList from './EvidenceList.vue'
import Legend from './Legend.vue'
import MarkdownText from './MarkdownText.vue'
import Timeline from './Timeline.vue'
import { storeToRefs } from 'pinia'
import { useConversationsStore } from '../stores/conversations.ts'
import type { ChatAttachment } from '../api/sessions.ts'
import type { TaskRunInfo } from '../api/tasks.ts'
const props = defineProps<{
  currentQuestion?: string
  currentAttachments?: readonly ChatAttachment[]
}>()
const conversationsStore = useConversationsStore()
const { chatHistory, conversationsNotice, sessionTasks, activeSessionId } = storeToRefs(conversationsStore)

import { useSessionStore } from '../stores/session'
const sessionStore = useSessionStore()
const {
  answerText, busy, hasRound, question, authRole,
  displayEventCount, displayEvidenceCount, replayLoading, replayNote, replayTask, traceNote,
} = storeToRefs(sessionStore)
const { openTaskReplay, closeTaskReplay, abortCurrent, useExample } = sessionStore


/** 只展示 user/assistant 的对话轮次；tool/system 原文不铺给用户。 */
const turns = computed(() =>
  chatHistory.value.filter((m) => m.role === 'user' || m.role === 'assistant'),
)

/** 「查看过程」仅 admin 可见（服务端 /tasks* 还有 require_feature 硬闸，这里只是 UX）。 */
const canInspect = computed(() => authRole.value === 'admin')

/** 历史气泡 ↔ 任务配对（任务级可观测性，migration 034）。
 *  仅是回退配对：服务端还没在 history 消息里带 request_id，这里用 user 原文前 200 字
 *  == task.question_preview（同源截断）+ ti 递增消费，避免同文重复串位。
 *  格式/截断规则变化会对不上，此时宁可不给入口，也不编造绑定。
 *  正解是后端在 history payload 带 request_id 后改 ID 绑定（另立批次），不要在这里猜。 */
const taskByAssistantIndex = computed(() => {
  const map = new Map<number, TaskRunInfo>()
  const tasks = [...sessionTasks.value].sort((a, b) =>
    (a.started_at ?? '').localeCompare(b.started_at ?? ''))
  let ti = 0
  let pending: TaskRunInfo | null = null
  turns.value.forEach((m, i) => {
    if (m.role === 'user') {
      const candidate: TaskRunInfo | undefined = tasks[ti]
      pending = candidate !== undefined && m.content.slice(0, 200) === candidate.question_preview
        ? candidate
        : null
      if (pending !== null) ti += 1
      return
    }
    if (m.role === 'assistant' && pending !== null) {
      const bound: TaskRunInfo = pending
      map.set(i, bound)
      pending = null
    }
  })
  return map
})

/** 同一轮的历史附件跟着 user 消息走；过程卡引用它，避免“回答谈图片、过程说未见附件”。 */
const attachmentsByAssistantIndex = computed(() => {
  const map = new Map<number, readonly ChatAttachment[]>()
  let pending: readonly ChatAttachment[] = []
  turns.value.forEach((m, i) => {
    if (m.role === 'user') {
      pending = m.attachments ?? []
      return
    }
    if (m.role === 'assistant' && pending.length > 0) {
      map.set(i, pending)
      pending = []
    }
  })
  return map
})

/* ---- 过程折叠卡（手风琴互斥）----
 * expanded = 展开的历史轮索引；liveOpen = 本轮实时卡展开。两者互斥：
 * EvidenceList/Timeline 读 store 的 display*（单槽），同一时刻只有一张卡的内容
 * 语义成立——展开历史轮（replay 激活）必须收起本轮卡，反之亦然。 */
const expanded = ref<number | null>(null)
const liveOpen = ref(false)

async function toggleProcess(i: number): Promise<void> {
  if (expanded.value === i) {
    // 收起：回放态清除，display* 回实时快照。
    expanded.value = null
    resetLink()  // 旧高亮 / 旧强制展开不得带到下一次展开
    closeTaskReplay()
    return
  }
  // 展开历史轮：本轮卡收起 + 回放激活（手风琴互斥）。
  liveOpen.value = false
  resetLink()
  expanded.value = i
  const task = taskByAssistantIndex.value.get(i)
  if (task) await openTaskReplay(task.request_id)
}

function toggleLive(): void {
  if (liveOpen.value) {
    liveOpen.value = false
    return
  }
  // 展开本轮：历史轮收起 + 回放清除（display* 由回放快照切回实时 snap）。
  if (expanded.value !== null) expanded.value = null
  resetLink()
  closeTaskReplay()
  liveOpen.value = true
}

/** busy（流式进行中）→ 实时卡自动展开：用户必须能实时看到过程。 */
watch(busy, (streaming) => {
  if (streaming) {
    expanded.value = null
    liveOpen.value = true
  }
})

/** 切会话：局部展开态与索引一起清（轮列表已换，旧索引指向不存在的轮）。 */
watch(activeSessionId, () => {
  expanded.value = null
  liveOpen.value = false
})

/** 入口带状态标签（LangSmith turn 卡把失败轮次醒目标出的模式）：失败/已拒绝优先标出。 */
function taskStatusLabel(task: TaskRunInfo | undefined): string {
  if (!task) return ''
  if (task.status === 'failed' || task.status === 'rejected') return '（已失败）'
  if (task.status === 'completed') return '（已完成）'
  return ''
}

/** 本轮 user 气泡：用提交时的显式快照，不直接绑输入框（发完即清，避免 watch 时序漂移）。 */
const currentQuestion = computed(() => props.currentQuestion ?? question.value.trim())

const scroller = ref<HTMLElement | null>(null)
/** 新消息或答案文本增长时滚到底（chat 的预期行为）。 */
watch([() => turns.value.length, answerText, busy], async () => {
  await nextTick()
  const el = scroller.value
  if (el) el.scrollTop = el.scrollHeight
})
</script>

<template>
  <div class="chat-stream">
    <p
      v-if="conversationsNotice"
      class="banner"
    >
      <strong>{{ conversationsNotice }}</strong>
    </p>

    <div
      ref="scroller"
      class="chat-stream__scroll"
    >
      <div
        v-if="!turns.length && !hasRound"
        class="chat-stream__empty"
      >
        <p class="hint">
          还没有消息。在下面输入框提问（会自动建会话），或试试示例：
        </p>
        <button
          type="button"
          class="ry-btn"
          @click="useExample"
        >
          这个平台能帮我查什么？
        </button>
      </div>

      <ol
        v-else
        class="chat-stream__list"
      >
        <li
          v-for="(m, i) in turns"
          :key="`${m.index}-${m.id ?? ''}`"
          class="msg"
          :class="m.role === 'user' ? 'msg--user' : 'msg--assistant'"
        >
          <span class="msg__label">{{ m.role === 'user' ? '我' : '助手' }}</span>
          <div class="msg__bubble msg__bubble--md">
            <MarkdownText :text="m.content" />
          </div>
          <AttachmentChips
            v-if="m.role === 'user'"
            :attachments="m.attachments ?? []"
          />

          <!-- 过程折叠卡（内嵌消息流；展开态手风琴互斥，数据源 = store 单槽回放） -->
          <div
            v-if="m.role === 'assistant' && canInspect && taskByAssistantIndex.has(i)"
            class="process-card"
            :class="{ 'process-card--open': expanded === i }"
          >
            <button
              type="button"
              class="ry-btn ry-btn--text process-card__head"
              :aria-expanded="expanded === i"
              :aria-label="`查看这条回答的任务过程（依据与事件）`"
              @click="toggleProcess(i)"
            >
              过程{{ taskStatusLabel(taskByAssistantIndex.get(i)) }}
              <span
                v-if="expanded === i && replayLoading === false && replayNote === ''"
                class="hint"
              >· {{ displayEventCount }} 个事件 · {{ displayEvidenceCount }} 条依据</span>
              <span
                class="process-card__arrow"
                aria-hidden="true"
              >{{ expanded === i ? '▲' : '▼' }}</span>
            </button>
            <div
              v-if="expanded === i"
              class="process-card__body"
            >
              <p
                v-if="replayNote !== ''"
                class="hint"
              >
                {{ replayNote }}
              </p>
              <template v-else>
                <p class="hint">
                  任务号 {{ replayTask?.request_id }}<template v-if="replayTask?.error">
                    · 失败原因：{{ replayTask.error }}
                  </template>
                </p>
                <AttachmentChips :attachments="attachmentsByAssistantIndex.get(i) ?? []" />
                <Timeline @stop="abortCurrent" />
                <EvidenceList :attachments="attachmentsByAssistantIndex.get(i) ?? []" />
              </template>
            </div>
          </div>
        </li>

        <!-- 本轮：user 气泡 + assistant 气泡（Answer.vue 流式填内容）+ 实时过程卡 -->
        <template v-if="hasRound">
          <li
            v-if="currentQuestion !== ''"
            class="msg msg--user"
          >
            <span class="msg__label">我</span>
            <div class="msg__bubble msg__bubble--md">
              <MarkdownText :text="currentQuestion" />
            </div>
            <AttachmentChips :attachments="props.currentAttachments ?? []" />
          </li>
          <li class="msg msg--assistant">
            <span class="msg__label">助手</span>
            <div class="msg__bubble msg__bubble--live">
              <Answer />
            </div>
            <div
              v-if="canInspect"
              class="process-card process-card--live"
              :class="{ 'process-card--open': liveOpen }"
            >
              <button
                type="button"
                class="ry-btn ry-btn--text process-card__head"
                :aria-expanded="liveOpen"
                :aria-label="'查看本轮的实时过程（依据与事件）'"
                @click="toggleLive"
              >
                实时过程
                <span class="hint">· {{ displayEventCount }} 个事件{{ busy ? '（进行中）' : '' }}</span>
                <span
                  class="process-card__arrow"
                  aria-hidden="true"
                >{{ liveOpen ? '▲' : '▼' }}</span>
              </button>
              <div
                v-show="liveOpen"
                class="process-card__body"
              >
                <p
                  v-if="traceNote !== ''"
                  class="hint"
                >
                  {{ traceNote }}
                </p>
                <AttachmentChips :attachments="props.currentAttachments ?? []" />
                <Timeline @stop="abortCurrent" />
                <EvidenceList :attachments="props.currentAttachments ?? []" />
              </div>
            </div>
          </li>
        </template>
      </ol>
    </div>

    <!-- 事件图例（随过程卡走：仅 admin 且有内容展开时显示） -->
    <Legend v-if="canInspect && (liveOpen || expanded !== null)" />
  </div>
</template>
