<!-- ============================================================================
 * EvidenceList.vue — 依据列表（工单件 §7 PR-2 那句「依据列表」的落点）
 * 数据只读 `session.ts` 的 `evidence`（结构化三字段：node / count / preview），
 * **不在这里再从时间线文本里扒一遍**：PR-1 之所以把片段塞进一句文案，是因为那时
 * 没有消费者；PR-2 交了这张列表，片段的家就在这里 ⇒ 同一段 200 字预览同屏出现两处
 * 是重复（`sse.ts` 的 evidence 分支因此只写「片段见依据列表」）。
 * 两种"没东西"是**不同的事实**，各一句（不许合成一句含糊话）：
 *   · 还没提问 = 这一轮根本没跑过；
 *   · 跑过但列表是空的 = 服务端没给 `count > 0 且 preview 非空` 的 evidence 帧。
 *     后半句刻意写成"没给"而不是"读不到"：客户端无从区分"没有命中"与"命中了但
 *     服务端没带片段"，把它写成后者就是替服务端编造诊断。
 * ⚠ 本件**单点挂载**（ChatView.vue 可核抽屉的 `<details>` 里一处），组件保持纯只读：
 *   展示态从 store 的 display* 读，联动态走 answerLink.ts 模块级 ref，不在本件另存一份。
 *   复审触发条件：若将来要在多处挂载，联动态必须仍是同一份模块级 ref，不能各自持有。
 * ⚠ 本件没有 <style> 块，理由见 ThemeToggle.vue 头注；`.evidence` / `.ev-row` 落在
 *   `base.css`。
 * ==========================================================================-->
<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import type { ChatAttachment } from '../api/sessions.ts'
import { useSessionStore } from '../stores/session'
const props = defineProps<{ attachments?: readonly ChatAttachment[] }>()
const attachmentCount = computed(() => props.attachments?.length ?? 0)
const sessionStore = useSessionStore()
// displayEvidence：回放历史任务时数据源切到服务端落库快照，实时轮仍是本轮 snap——
// 数据源切换单一在本件（store），组件不判源。
const { displayEvidence, hasRound, isReplaying, replayNote } = storeToRefs(sessionStore)

/* R5a：联动态住在单轮作用域模块（不进全局 Pinia），由 Answer 的角标与这里共用。
 * 回放态下「来源步骤」仍定位回放时间线里的 evidence 行（同一 applyFrame 产物，对齐成立）。 */
import { activeEvidenceIndex, expandEvidence, isEvidenceExpanded, locateStep } from './answerLink.ts'
const listRef = ref<HTMLElement | null>(null)

watch(activeEvidenceIndex, async (idx) => {
  if (idx === null) return
  await nextTick()
  const row = listRef.value?.querySelectorAll('.ev-row')[idx]
  row?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
})
</script>

<template>
  <div class="evidence">
    <p
      v-if="isReplaying && replayNote !== ''"
      class="hint"
    >
      {{ replayNote }}
    </p>

    <p
      v-else-if="isReplaying && displayEvidence.length === 0"
      class="hint"
    >
      该任务没有检索到可展示的依据片段<template v-if="attachmentCount > 0">
        ；本轮附带 {{ attachmentCount }} 个文件/图片，已作为模型输入参与作答（见上方附件）
      </template>。
    </p>

    <ul
      v-else-if="isReplaying"
      ref="listRef"
      class="ev-list"
    >
      <li
        v-for="(row, i) in displayEvidence"
        :key="i"
        class="ev-row"
        :class="{ 'ev-row--pulse': activeEvidenceIndex === i }"
      >
        <span class="ev__name">{{ row.node }}</span>
        <span class="num">{{ row.count }}</span>
        <p class="ev__body">
          {{ row.preview }}
        </p>
        <button
          type="button"
          class="ry-btn ry-btn--text ev__locate"
          @click="locateStep(i)"
        >
          来源步骤
        </button>
      </li>
    </ul>

    <p
      v-else-if="!hasRound"
      class="hint"
    >
      还没提问，这一轮没有依据。
    </p>

    <p
      v-else-if="displayEvidence.length === 0"
      class="hint"
    >
      这一轮没有检索到可展示的依据片段<template v-if="attachmentCount > 0">
        ；本轮附带 {{ attachmentCount }} 个文件/图片，已作为模型输入参与作答（见上方附件）
      </template>。
    </p>

    <button
      v-else-if="!isEvidenceExpanded"
      type="button"
      class="ry-btn ry-btn--text hint ev-collapsed"
      @click="expandEvidence"
    >
      已收集 {{ displayEvidence.length }} 条证据（点开查看片段）。
    </button>

    <ul
      v-else
      ref="listRef"
      class="ev-list"
    >
      <li
        v-for="(row, i) in displayEvidence"
        :key="i"
        class="ev-row"
        :class="{ 'ev-row--pulse': activeEvidenceIndex === i }"
      >
        <span class="ev__name">{{ row.node }}</span>
        <span class="num">{{ row.count }}</span>
        <p class="ev__body">
          {{ row.preview }}
        </p>
        <button
          type="button"
          class="ry-btn ry-btn--text ev__locate"
          @click="locateStep(i)"
        >
          来源步骤
        </button>
      </li>
    </ul>
  </div>
</template>
