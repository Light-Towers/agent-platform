<!-- ============================================================================
 * Timeline.vue — 过程时间线（工单件 §7 PR-2「按类型分色」的落点）
 * 行形状逐字继承 `poc.html:183-187` 的三通道：图标 + 类型徽标（事件名原文）+ 正文。
 * 三通道不是装饰：族色只走图标与 3px 竖条，文本走 `--text-1`（视觉件 §2.2 的实算），
 * 而「事件名原文常显」同时承住工单件 §2.2「未识别事件不得静默吞掉」。
 * class 与图标**不在本件里判**：走 `icons.ts` 的 `rowClassOf` / `iconPathOf`，
 * 那两件是纯函数、能被 `verify-sse.mjs` §G 在 Node 里喂行断言（写在本件的 setup 里就出不来）。
 * ⚠ 本件没有 <style> 块，理由见 ThemeToggle.vue 头注；新增的 `.tl-toggle` / `.tl-wrap`
 *   落在 `base.css`，`.ev--transport` / `.term--*` 落在 `events.css`。
 * 折叠（R5a）：流式期展开、完成后 300ms 收敛为摘要、手动操作优先、失败/回放恒展开。
 *   宽屏与窄屏都由 `.tl-toggle` 按钮展开（base.css 全宽度显示）——旧版「宽屏常显、
 *   按钮不存在」与逐行 `display:none` 的双机制已退役，不要按旧约定改回去。
 * ==========================================================================-->
<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { storeToRefs } from 'pinia'
import { useSessionStore } from '../stores/session'
const sessionStore = useSessionStore()
// display*：回放历史任务时数据源切到服务端落库快照，实时轮仍是本轮 snap——组件不判源。
const {
  busy, displayEventCount, hasRound, displayTerminal, displayTimeline,
  isReplaying, replayNote,
} = storeToRefs(sessionStore)

import { iconPathOf, rowClassOf } from './icons'

/* R5a 渐进折叠：流式期展开；正常完成后延迟 300ms 收敛为摘要；手动操作优先；失败保持展开。
 * 回放态恒展开（加载中/无权/无留存/失败这些空态文案也被折叠就没人看得见了）。 */
import { activeEvidenceIndex, forceTimelineOpen } from './answerLink.ts'
const emit = defineEmits<{ stop: [] }>()
const manualOpen = ref(false)
const collapsed = ref(false)
let collapseTimer: ReturnType<typeof setTimeout> | null = null

/** 手动展开 / 流重启都要撤销在途收敛，否则 300ms 后会把用户刚点开的时间线再收回去。 */
function clearCollapseTimer(): void {
  if (collapseTimer !== null) {
    clearTimeout(collapseTimer)
    collapseTimer = null
  }
}

watch([busy, hasRound], ([streaming, ran]) => {
  clearCollapseTimer()
  if (streaming) { collapsed.value = false; return }
  if (ran && !manualOpen.value) {
    collapseTimer = setTimeout(() => {
      collapseTimer = null
      if (!busy.value && !manualOpen.value) collapsed.value = true
    }, 300)
  }
})

const expanded = computed(() =>
  isReplaying.value
    ? true
    : !collapsed.value || forceTimelineOpen.value || busy.value || displayTerminal.value === 'failed')

function onToggle(): void {
  clearCollapseTimer()
  manualOpen.value = !expanded.value
  collapsed.value = expanded.value
}

/** 证据卡片反向溯源：第 n 条依据对应时间线里第 n 个 evidence 行（回放快照同一形状，对齐成立）。 */
const highlightedRow = computed(() => {
  if (activeEvidenceIndex.value === null) return -1
  let seen = 0
  for (let i = 0; i < displayTimeline.value.length; i += 1) {
    if (displayTimeline.value[i]?.event === 'evidence') {
      if (seen === activeEvidenceIndex.value) return i
      seen += 1
    }
  }
  return -1
})
</script>

<template>
  <div class="tl-wrap">
    <button
      v-if="!isReplaying"
      type="button"
      class="ry-btn tl-toggle"
      :aria-expanded="expanded"
      aria-controls="tlList"
      @click="onToggle"
    >
      {{ expanded ? '收起事件' : '展开事件' }}
    </button>
    <button
      v-if="busy"
      type="button"
      class="ry-btn ry-btn--text tl-stop"
      @click="emit('stop')"
    >
      停止生成
    </button>
    <p
      v-if="!isReplaying && collapsed && !expanded"
      class="hint tl-summary"
    >
      本轮 {{ displayEventCount }} 个过程事件（已收敛；展开可看明细）
    </p>

    <div
      v-show="expanded"
      id="tlList"
      class="timeline"
      :class="{ open: expanded }"
    >
      <p
        v-if="isReplaying && replayNote !== ''"
        class="hint col-hint"
      >
        {{ replayNote }}
      </p>

      <p
        v-else-if="isReplaying && displayEventCount === 0"
        class="hint col-hint"
      >
        该任务没有留存任何事件帧。
      </p>

      <p
        v-else-if="!isReplaying && !hasRound && displayEventCount === 0"
        class="hint col-hint"
      >
        还没有事件。提问后这里会按类型逐条出现过程事件。
      </p>

      <div
        v-for="(row, i) in displayTimeline"
        :key="i"
        class="ev"
        :class="[rowClassOf(row), { 'ev--pulse': i === highlightedRow }]"
      >
        <svg
          class="ico ev__ico"
          viewBox="0 0 16 16"
          aria-hidden="true"
          focusable="false"
        ><path :d="iconPathOf(row)" /></svg>
        <span class="ev__name">{{ row.event }}</span>
        <span class="ev__body">{{ row.text }}</span>
      </div>

      <!-- loading：尾部三行骨架条（视觉件 §3）。三行是形态常量不是数据，不来自快照。 -->
      <template v-if="busy">
        <div class="skel" />
        <div class="skel" />
        <div class="skel" />
      </template>

      <p
        v-if="!isReplaying && hasRound && displayEventCount === 0 && !busy"
        class="hint"
      >
        这一轮没有读到任何事件帧。
      </p>
    </div>
  </div>
</template>
