<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useSessionStore } from '../stores/session.ts'
import {
  cancelEvaluation, compareEvaluations, createEvaluation, getCases, getEvaluation,
  getGate, getScores, listEvaluations, setBaseline,
  type CompareResult, type EvaluationCase, type EvaluationRun, type EvaluationScore,
  type GateResult,
} from '../api/evaluation.ts'
import { listReleaseGates } from '../api/quality.ts'
import { listReleases } from '../api/release.ts'

const route = useRoute()
const router = useRouter()
const store = useSessionStore()

const runs = ref<EvaluationRun[]>([])
const selected = ref<string[]>([])
const run = ref<EvaluationRun | null>(null)
const cases = ref<EvaluationCase[]>([])
const scores = ref<EvaluationScore[]>([])
const gate = ref<GateResult | null>(null)
const compare = ref<{ a: EvaluationRun | null; b: EvaluationRun | null; aScores: EvaluationScore[]; bScores: EvaluationScore[]; aCases: EvaluationCase[]; bCases: EvaluationCase[] }>({
  a: null, b: null, aScores: [], bScores: [], aCases: [], bCases: [],
})
const error = ref('')
const selectionHint = ref('')
const submitting = ref(false)
const createForm = ref({
  profile: 'router_quality_profile',
  dataset_version: 'golden.v1',
  timeout_minutes: 30,
})
const failedOnly = ref(false)
const compareResult = ref<CompareResult | null>(null)
const TERMINAL_STATUSES = new Set(['COMPLETED', 'ERROR', 'INCOMPLETE', 'CANCELLED', 'TIMEOUT'])
let pollTimer: number | undefined

const mode = computed(() => {
  if (route.params.a && route.params.b) return 'compare'
  if (route.params.id) return 'detail'
  return 'list'
})
const token = computed(() => store.authToken)

function pretty(raw?: string): string {
  try { return JSON.stringify(JSON.parse(raw || '{}'), null, 2) } catch { return raw || '' }
}

function short(value?: string, width = 8): string {
  return value ? value.slice(0, width) : '-'
}

const STATUS_LABELS: Record<string, string> = {
  CREATED: '已创建', PREPARING: '准备中', RUNNING: '运行中', SCORING: '评分中',
  COMPLETED: '已完成', ERROR: '出错', TIMEOUT: '超时', CANCELLED: '已取消', INCOMPLETE: '未完成',
}
const GATE_LABELS: Record<string, string> = {
  PASS: '通过', FAIL: '未通过', INCONCLUSIVE: '样本不足', ERROR: '出错', INCOMPLETE: '不完整',
}
function statusLabel(value?: string): string {
  return value ? STATUS_LABELS[value] ?? value : '-'
}
function gateLabel(value?: string | null): string {
  return value ? GATE_LABELS[value] ?? value : '待判定'
}
function datasetLabel(item: EvaluationRun): string {
  const name = item.dataset_path?.split('/').pop()
  return name ? `${name} · ${short(item.dataset_sha256)}` : short(item.dataset_sha256)
}

function toggle(id: string) {
  selectionHint.value = ''
  if (selected.value.includes(id)) {
    selected.value = selected.value.filter((item) => item !== id)
    return
  }
  if (selected.value.length >= 2) {
    selectionHint.value = '最多选择 2 个运行；请先取消一个再选择。'
    return
  }
  selected.value = [...selected.value, id]
}

function goCompare() {
  if (selected.value.length === 2) void router.push(`/evaluations/compare/${selected.value[0]}/${selected.value[1]}`)
}

function requestRelease(id: string) {
  void router.push({ path: '/quality', query: { candidate_run_id: id } })
}

/* 发布追踪：从该 Run 跳到绑定它的 Release Gate / Release（不新增后端聚合端点，
 * 用现有 Gate 列表的 candidate_run_id 与 Release 的 gate_id 在前端关联）。 */
const tracing = ref(false)
const traceHint = ref('')
async function traceRelease() {
  const runId = String(run.value?.id ?? '')
  if (!runId) return
  traceHint.value = ''
  tracing.value = true
  try {
    const [gateRows, releaseRows] = await Promise.all([
      listReleaseGates(token.value), listReleases(token.value),
    ])
    const boundGates = gateRows.filter((gate) => gate.candidate_run_id === runId)
    const gateIdSet = new Set(boundGates.map((gate) => gate.id))
    const boundReleases = releaseRows.filter(
      (release) => release.gate_id && gateIdSet.has(release.gate_id),
    )
    const firstRelease = boundReleases[0]
    const firstGate = boundGates[0]
    if (firstRelease !== undefined) {
      await router.push(`/releases/trace/${encodeURIComponent(firstRelease.id)}`)
      return
    }
    if (firstGate !== undefined) {
      await router.push({ path: '/quality', query: { gate_id: firstGate.id } })
      return
    }
    traceHint.value = '该 Run 尚未绑定 Release Gate / Release；可在质量治理页用它创建准入。'
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    tracing.value = false
  }
}

/* Case 状态分类：V1 fail-closed —— 只有明确 success 计入有效执行（Coverage），
 * skipped / error / 未知状态一律不计入（与后端 validate_run_coverage 口径一致）。 */
const CASE_STATUS_META: Record<string, { label: string; tag: string }> = {
  success: { label: '成功（计入 Coverage）', tag: 'ry-tag ry-tag--success' },
  error: { label: '出错（不计入）', tag: 'ry-tag ry-tag--danger' },
  skipped: { label: '跳过（不计入）', tag: 'ry-tag ry-tag--warning' },
}
function caseStatusMeta(status?: string): { label: string; tag: string } {
  return status
    ? CASE_STATUS_META[status] ?? { label: `未知：${status}（不计入）`, tag: 'ry-tag' }
    : { label: '未知（不计入）', tag: 'ry-tag' }
}

function requestReleaseFromCompare() {
  void router.push({
    path: '/quality',
    query: {
      candidate_run_id: compareResult.value?.candidate_run_id ?? String(route.params.b ?? ''),
      compare_result_id: compareResult.value?.compare_result_id ?? '',
    },
  })
}

async function loadList() {
  runs.value = await listEvaluations(token.value)
}

async function loadDetail(id: string) {
  const [detail, sampleRows, scoreRows, gateRow] = await Promise.all([
    getEvaluation(token.value, id),
    getCases(token.value, id, failedOnly.value ? 'error' : undefined),
    getScores(token.value, id),
    getGate(token.value, id),
  ])
  run.value = detail
  cases.value = sampleRows
  scores.value = scoreRows
  gate.value = gateRow
}

async function loadCompare(a: string, b: string) {
  const [aRun, bRun, aScores, bScores, aCases, bCases, result] = await Promise.all([
    getEvaluation(token.value, a), getEvaluation(token.value, b),
    getScores(token.value, a), getScores(token.value, b),
    getCases(token.value, a), getCases(token.value, b),
    compareEvaluations(token.value, a, b),
  ])
  compare.value = { a: aRun, b: bRun, aScores, bScores, aCases, bCases }
  compareResult.value = result
}

const diffCases = computed(() => {
  const left = new Map(compare.value.aCases.map((item) => [item.dataset_item_id, item]))
  return compare.value.bCases.filter((item) => {
    const other = left.get(item.dataset_item_id)
    return !other || other.case_status !== item.case_status || pretty(other.output) !== pretty(item.output)
  })
})

function hasActiveRun(): boolean {
  if (mode.value === 'list') {
    return runs.value.some((item) => !TERMINAL_STATUSES.has(item.run_status || ''))
  }
  if (mode.value === 'detail') {
    return !!run.value && !TERMINAL_STATUSES.has(run.value.run_status || '')
  }
  return false
}

function pollTick() {
  const currentMode = mode.value
  const id = String(route.params.id ?? '')
  const task = currentMode === 'list'
    ? loadList()
    : currentMode === 'detail' && id
      ? loadDetail(id)
      : Promise.resolve()
  void task.then(syncPolling).catch(() => undefined)
}

function syncPolling() {
  if (hasActiveRun() && pollTimer === undefined) {
    pollTimer = window.setInterval(pollTick, 3000)
  } else if (!hasActiveRun() && pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

async function submitCreate() {
  error.value = ''
  if (createForm.value.dataset_version.trim() === '') {
    error.value = '请先填写数据集版本。'
    return
  }
  submitting.value = true
  try {
    const created = await createEvaluation(token.value, {
      profile: createForm.value.profile,
      dataset_version: createForm.value.dataset_version,
      timeout_minutes: Number(createForm.value.timeout_minutes),
    })
    await loadList()
    syncPolling()
    await router.push(`/evaluations/${created.run_id}`)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    submitting.value = false
  }
}

async function markBaseline(id: string) {
  await setBaseline(token.value, id)
  await loadDetail(id)
}

async function cancelRun(id: string) {
  await cancelEvaluation(token.value, id)
  await loadDetail(id)
}

onMounted(() => { void refresh() })
onUnmounted(() => {
  if (pollTimer !== undefined) window.clearInterval(pollTimer)
})
watch(() => [route.params.id, route.params.a, route.params.b], () => { void refresh() })
watch(failedOnly, () => {
  if (mode.value === 'detail') void loadDetail(String(route.params.id))
})

async function refresh() {
  error.value = ''
  try {
    if (mode.value === 'list') {
      await loadList()
      syncPolling()
    } else if (mode.value === 'detail') {
      await loadDetail(String(route.params.id))
      syncPolling()
    } else await loadCompare(String(route.params.a), String(route.params.b))
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}
</script>

<template>
  <section class="ry-card">
    <h2>评估记录</h2>
    <p
      v-if="error"
      class="ry-tag"
    >
      {{ error }}
    </p>

    <div v-if="mode === 'list'">
      <h3>新建评测</h3>
      <div class="ry-form-row">
        <label>
          Profile
          <select v-model="createForm.profile">
            <option value="router_quality_profile">router_quality_profile</option>
            <option value="full_agent_profile">full_agent_profile</option>
          </select>
        </label>
        <label>
          数据集版本
          <input
            v-model="createForm.dataset_version"
            type="text"
          >
        </label>
        <label>
          超时（分钟）
          <input
            v-model.number="createForm.timeout_minutes"
            type="number"
            min="1"
            max="240"
          >
        </label>
        <button
          class="ry-btn"
          :aria-disabled="submitting"
          @click="submitCreate"
        >
          {{ submitting ? '创建中…' : '创建并运行' }}
        </button>
      </div>
      <div class="ry-form-row">
        <button
          class="ry-btn"
          :disabled="selected.length !== 2"
          @click="goCompare"
        >
          对比选中的两次运行
        </button>
        <span class="hint">已选 {{ selected.length }}/2。{{ selectionHint }}</span>
      </div>
      <table class="ry-table">
        <thead><tr><th>选</th><th>Run ID</th><th>代码版本</th><th>数据集</th><th>样本</th><th>状态</th><th>门禁</th><th>开始时间</th></tr></thead>
        <tbody>
          <tr v-if="runs.length === 0">
            <td colspan="8">
              暂无评测记录。填写上方表单创建第一次评测。
            </td>
          </tr>
          <tr
            v-for="item in runs"
            :key="item.id"
            :class="{ 'is-active': selected.includes(item.id) }"
          >
            <td>
              <input
                type="checkbox"
                :checked="selected.includes(item.id)"
                @change="toggle(item.id)"
              >
            </td>
            <td><router-link :to="`/evaluations/${item.id}`">{{ item.id }}</router-link></td>
            <td :title="item.git_commit">
              {{ short(item.git_commit) }}
            </td>
            <td :title="item.dataset_sha256">
              {{ datasetLabel(item) }}
            </td>
            <td>{{ item.case_count ?? 0 }} 条</td>
            <td>{{ statusLabel(item.run_status) }}</td>
            <td>{{ gateLabel(item.gate_decision) }}</td>
            <td>{{ item.created_at ? item.created_at.slice(0, 19) : '-' }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else-if="mode === 'detail'">
      <div class="ry-form-row">
        <router-link to="/evaluations">返回评估记录</router-link>
        <button
          v-if="run?.run_status === 'COMPLETED' && gate?.decision === 'PASS'"
          class="ry-btn"
          @click="requestRelease(String(run?.id ?? ''))"
        >
          申请发布
        </button>
        <button
          class="ry-btn"
          :disabled="!run?.id || tracing"
          @click="traceRelease"
        >
          {{ tracing ? '定位中…' : '发布追踪' }}
        </button>
        <button
          class="ry-btn"
          :disabled="!run?.id || run?.is_baseline"
          @click="markBaseline(String(run?.id ?? ''))"
        >
          设为基线
        </button>
        <button
          class="ry-btn"
          :disabled="!run?.id || TERMINAL_STATUSES.has(run?.run_status ?? '')"
          @click="cancelRun(String(run?.id ?? ''))"
        >
          取消运行
        </button>
        <label v-if="run">
          {{ run.profile }} · {{ run.evaluator_version }} · 基线：{{ run.is_baseline ? '是' : '否' }}
        </label>
      </div>
      <p
        v-if="traceHint"
        class="hint"
      >
        {{ traceHint }}
      </p>
      <h3>运行元数据</h3>
      <pre>{{ pretty(run?.metadata_snapshot) }}</pre>
      <h3>指标分数</h3>
      <table class="ry-table">
        <thead><tr><th>指标</th><th>值</th><th>版本</th><th>持久化</th></tr></thead>
        <tbody>
          <tr
            v-for="score in scores"
            :key="score.name"
          >
            <td>{{ score.name }}</td><td>{{ score.value }}</td>
            <td>{{ score.metric_version }}</td><td>{{ score.persist_status }}</td>
          </tr>
        </tbody>
      </table>
      <h3>样本明细</h3>
      <p class="hint">
        Coverage 口径：只有 case_status=success 计入有效执行；skipped / error / 未知状态一律不计入。
      </p>
      <label>
        <input
          v-model="failedOnly"
          type="checkbox"
        >
        只看失败
      </label>
      <table class="ry-table">
        <thead><tr><th>样本</th><th>状态</th><th>错误码</th><th>耗时</th><th>Trace</th></tr></thead>
        <tbody>
          <tr
            v-for="item in cases"
            :key="item.id"
          >
            <td>{{ item.dataset_item_id }}</td>
            <td>
              <span :class="caseStatusMeta(item.case_status).tag">{{ caseStatusMeta(item.case_status).label }}</span>
            </td>
            <td>{{ item.error_code }}</td><td>{{ item.latency_ms }}</td>
            <td>
              <a
                v-if="item.trace_url"
                :href="item.trace_url"
                target="_blank"
                rel="noopener"
              >查看</a>
            </td>
          </tr>
        </tbody>
      </table>
      <h3>门禁决策</h3>
      <p>{{ gate?.decision ?? '暂无决策' }} · 策略 {{ gate?.policy_version ?? '-' }}</p>
      <pre>{{ pretty(gate?.result_detail) }}</pre>
    </div>

    <div v-else>
      <div class="ry-form-row">
        <router-link to="/evaluations">返回评估记录</router-link>
        <button
          v-if="compareResult?.comparable && compareResult?.decision === 'PASS'"
          class="ry-btn"
          @click="requestReleaseFromCompare"
        >
          创建质量准入
        </button>
      </div>
      <h3>实验对比</h3>
      <p>
        后端判决：{{ compareResult?.decision ?? '待判定' }} · 可比：{{ compareResult?.comparable ? '是' : '否' }}
        <span v-if="compareResult?.compare_result_id"> · 结果 ID：{{ short(compareResult.compare_result_id, 12) }}</span>
      </p>
      <table class="ry-table">
        <thead><tr><th>指标</th><th>A {{ compare.a?.git_commit }}</th><th>B {{ compare.b?.git_commit }}</th><th>差值</th></tr></thead>
        <tbody>
          <tr
            v-for="score in compare.aScores"
            :key="score.name"
          >
            <td>{{ score.name }}</td><td>{{ score.value }}</td>
            <td>{{ compare.bScores.find((item) => item.name === score.name)?.value ?? '-' }}</td>
            <td>{{ (score.value - (compare.bScores.find((item) => item.name === score.name)?.value ?? score.value)).toFixed(3) }}</td>
          </tr>
        </tbody>
      </table>
      <h3>差异样本</h3>
      <table class="ry-table">
        <thead><tr><th>样本</th><th>A 状态</th><th>B 状态</th><th>B Trace</th></tr></thead>
        <tbody>
          <tr
            v-for="item in diffCases"
            :key="item.id"
          >
            <td>{{ item.dataset_item_id }}</td>
            <td>{{ compare.aCases.find((c) => c.dataset_item_id === item.dataset_item_id)?.case_status }}</td>
            <td>{{ item.case_status }}</td>
            <td>
              <a
                v-if="item.trace_url"
                :href="item.trace_url"
                target="_blank"
                rel="noopener"
              >查看</a>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
