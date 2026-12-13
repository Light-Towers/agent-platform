<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useSessionStore } from '../stores/session.ts'
import { confirmDestructive } from '../utils/confirm.ts'
import { listEvaluations, type EvaluationRun } from '../api/evaluation.ts'
import {
  acceptGateRisk, approveGate, compareEnvironments, evaluateReleaseGate,
  getGateApprovals, getGateEvidence, getReleaseGate, listReleaseGates,
  listScorecards, listTrends,
  type EnvironmentComparison, type GateApproval, type GateEvidence,
  type ReleaseGate, type Scorecard,
} from '../api/quality.ts'

const store = useSessionStore()
const route = useRoute()
const router = useRouter()
const token = computed(() => store.authToken)
const runs = ref<EvaluationRun[]>([])
const gates = ref<ReleaseGate[]>([])
const scorecards = ref<Scorecard[]>([])
const trends = ref<Scorecard[]>([])
const selectedGate = ref<ReleaseGate | null>(null)
const detailRef = ref<HTMLElement | null>(null)
const detailLoading = ref(false)
const evidence = ref<GateEvidence[]>([])
const approvals = ref<GateApproval[]>([])
const environmentComparison = ref<EnvironmentComparison | null>(null)
const approvalReason = ref('')
const error = ref('')
const form = ref({
  release_id: newReleaseId(),
  candidate_run_id: String(route.query.candidate_run_id ?? ''),
  compare_result_id: String(route.query.compare_result_id ?? ''),
  environment: 'staging',
  profile: 'router_quality_profile',
})

function short(value?: string, width = 10): string {
  return value ? value.slice(0, width) : '-'
}

function newReleaseId(): string {
  const suffix = globalThis.crypto?.randomUUID?.().slice(0, 8) ?? Date.now().toString(36)
  return `release-${suffix}`
}

function snapshotSummary(snapshot?: Record<string, unknown>): string {
  const entries = Object.entries(snapshot ?? {}).slice(0, 4)
  if (entries.length === 0) return '暂无指标快照'
  return entries.map(([key, value]) => `${key}=${String(value)}`).join(' · ')
}

const DECISION_LABELS: Record<string, string> = {
  PASS: '通过', FAIL: '未通过', INCONCLUSIVE: '证据不足', ERROR: '出错', PENDING: '待判定',
}
function decisionLabel(value?: string): string {
  return value ? DECISION_LABELS[value] ?? value : '待判定'
}
const canApprove = computed(() => selectedGate.value?.decision === 'PASS')
const canAcceptRisk = computed(() =>
  selectedGate.value?.decision === 'FAIL' || selectedGate.value?.decision === 'INCONCLUSIVE'
)

async function refresh() {
  error.value = ''
  try {
    const [runRows, gateRows, cardRows, trendRows] = await Promise.all([
      listEvaluations(token.value),
      listReleaseGates(token.value),
      listScorecards(token.value),
      listTrends(token.value),
    ])
    runs.value = runRows
    gates.value = gateRows
    scorecards.value = cardRows
    trends.value = trendRows
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

async function createGate() {
  error.value = ''
  try {
    await evaluateReleaseGate(token.value, { ...form.value })
    await refresh()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

async function loadGate(id: string) {
  error.value = ''
  detailLoading.value = true
  try {
    const [gate, evidenceRows, approvalRows] = await Promise.all([
      getReleaseGate(token.value, id),
      getGateEvidence(token.value, id),
      getGateApprovals(token.value, id),
    ])
    selectedGate.value = gate
    evidence.value = evidenceRows
    approvals.value = approvalRows
    await nextTick()
    detailRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  } catch (exc) {
    selectedGate.value = null
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    detailLoading.value = false
  }
}

async function doApprove() {
  if (!selectedGate.value) return
  error.value = ''
  if (approvalReason.value.trim() === '') {
    error.value = '批准发布必须填写理由。'
    return
  }
  if (!confirmDestructive({
    action: '批准发布',
    target: selectedGate.value.release_id || short(selectedGate.value.id),
    consequence: '该 Gate 将允许进入 Release 创建与授权流程。',
    reversible: false,
  })) return
  try {
    await approveGate(token.value, selectedGate.value.id, approvalReason.value)
    approvalReason.value = ''
    await loadGate(selectedGate.value.id)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

async function doAcceptRisk() {
  if (!selectedGate.value) return
  error.value = ''
  if (approvalReason.value.trim() === '') {
    error.value = '接受风险必须填写理由。'
    return
  }
  if (!confirmDestructive({
    action: '接受质量风险',
    target: selectedGate.value.release_id || short(selectedGate.value.id),
    consequence: '该 Gate 的非 PASS 判决将被标记为风险接受。',
    reversible: false,
  })) return
  try {
    await acceptGateRisk(token.value, selectedGate.value.id, approvalReason.value)
    approvalReason.value = ''
    await loadGate(selectedGate.value.id)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

function createReleaseFromGate() {
  if (!selectedGate.value) return
  void router.push({ path: '/releases', query: { gate_id: selectedGate.value.id } })
}

async function loadEnvironmentComparison() {
  error.value = ''
  try {
    environmentComparison.value = await compareEnvironments(token.value)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

onMounted(() => { void refresh() })
</script>

<template>
  <section class="ry-card">
    <h2>质量治理</h2>
    <p
      v-if="error"
      class="ry-tag"
    >
      {{ error }}
    </p>

    <h3>创建发布准入</h3>
    <div class="ry-form-row">
      <label>
        Release ID（系统生成）
        <input
          v-model="form.release_id"
          type="text"
          readonly
        >
      </label>
      <button
        type="button"
        class="ry-btn"
        @click="form.release_id = newReleaseId()"
      >
        重新生成
      </button>
      <label>
        Candidate Run
        <select v-model="form.candidate_run_id">
          <option value="">请选择评测运行</option>
          <option
            v-for="item in runs"
            :key="item.id"
            :value="item.id"
          >
            {{ short(item.id, 12) }} · {{ item.git_commit ? short(item.git_commit) : '无版本' }} · {{ decisionLabel(item.gate_decision ?? '') }}
          </option>
        </select>
      </label>
      <label>
        Compare Result ID（可选）
        <input
          v-model="form.compare_result_id"
          type="text"
          placeholder="从评测对比页带入"
        >
      </label>
      <label>
        环境
        <input
          v-model="form.environment"
          type="text"
        >
      </label>
      <button
        class="ry-btn"
        :disabled="!form.release_id || !form.candidate_run_id"
        @click="createGate"
      >
        创建 Gate
      </button>
    </div>

    <h3>Release Gate</h3>
    <table class="ry-table">
      <thead>
        <tr>
          <th>ID</th><th>Release</th><th>Candidate</th><th>环境</th><th>判决</th><th>时间</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-if="gates.length === 0">
          <td colspan="7">
            暂无 Release Gate。可先选择 Candidate Run 创建准入。
          </td>
        </tr>
        <tr
          v-for="gate in gates"
          :key="gate.id"
        >
          <td>{{ short(gate.id) }}</td>
          <td>{{ gate.release_id }}</td>
          <td>{{ short(gate.candidate_run_id) }}</td>
          <td>{{ gate.environment }}</td>
          <td>{{ gate.decision }}</td>
          <td>{{ gate.decided_at ?? gate.created_at }}</td>
          <td>
            <button
              class="ry-btn"
              @click="loadGate(gate.id)"
            >
              详情
            </button>
          </td>
        </tr>
      </tbody>
    </table>

    <p
      v-if="detailLoading"
      class="hint"
    >
      正在加载 Gate 详情…
    </p>
    <div
      v-if="selectedGate"
      ref="detailRef"
    >
      <h3>Gate 详情：{{ short(selectedGate.id) }}</h3>
      <dl class="kv-list">
        <dt>发布 ID</dt><dd>{{ selectedGate.release_id || '-' }}</dd>
        <dt>准入结果</dt><dd>{{ decisionLabel(selectedGate.decision) }}</dd>
        <dt>候选运行</dt><dd>{{ short(selectedGate.candidate_run_id, 12) }}</dd>
        <dt>环境</dt><dd>{{ selectedGate.environment || '-' }}</dd>
        <dt>判决时间</dt><dd>{{ selectedGate.decided_at ?? selectedGate.created_at ?? '-' }}</dd>
      </dl>
      <button
        class="ry-btn"
        :disabled="!canApprove && !canAcceptRisk"
        @click="createReleaseFromGate"
      >
        创建 Release
      </button>
      <details class="json-details">
        <summary>技术详情（原始 JSON）</summary>
        <pre>{{ JSON.stringify(selectedGate, null, 2) }}</pre>
      </details>
      <h4>证据</h4>
      <table class="ry-table">
        <thead>
          <tr><th>类型</th><th>表</th><th>引用</th><th>Hash</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="item in evidence"
            :key="item.id"
          >
            <td>{{ item.evidence_type }}</td>
            <td>{{ item.evidence_table }}</td>
            <td>{{ short(item.evidence_id) }}</td>
            <td>{{ short(item.evidence_hash) }}</td>
          </tr>
        </tbody>
      </table>
      <h4>审批</h4>
      <input
        v-model="approvalReason"
        type="text"
        placeholder="审批理由"
      >
      <p class="hint">
        {{ canApprove ? 'PASS Gate 可批准发布。' : canAcceptRisk ? 'FAIL / 证据不足 Gate 可接受风险。' : '当前判决不可执行审批或风险接受。' }}
      </p>
      <button
        class="ry-btn"
        :disabled="!canApprove || approvalReason.trim() === ''"
        @click="doApprove"
      >
        批准发布
      </button>
      <button
        class="ry-btn"
        :disabled="!canAcceptRisk || approvalReason.trim() === ''"
        @click="doAcceptRisk"
      >
        接受风险
      </button>
      <ul>
        <li
          v-for="item in approvals"
          :key="item.id"
        >
          {{ item.state }} · {{ item.actor }} · {{ item.reason }}
        </li>
      </ul>
    </div>

    <h3>环境对比</h3>
    <button
      class="ry-btn"
      @click="loadEnvironmentComparison"
    >
      刷新环境对比
    </button>
    <p v-if="environmentComparison">
      可比：{{ environmentComparison.comparable ? '是' : '否' }} · {{ environmentComparison.reason }}
    </p>
    <ul v-if="environmentComparison?.groups">
      <li
        v-for="(group, index) in environmentComparison.groups"
        :key="index"
      >
        分组 {{ index + 1 }}：{{ group.comparable ? '可比' : '证据不足' }} · {{ group.reason }}
      </li>
    </ul>

    <h3>Scorecard</h3>
    <p class="hint">
      route_accuracy_mean 为有效部署样本均值（含 Gate 未通过的 Run）；pass_count 单独统计 Gate PASS 数量。
    </p>
    <table class="ry-table">
      <thead>
        <tr><th>Scope</th><th>环境</th><th>Profile</th><th>快照</th><th>计算时间</th></tr>
      </thead>
      <tbody>
        <tr v-if="scorecards.length === 0">
          <td colspan="5">
            暂无 Scorecard。
          </td>
        </tr>
        <tr
          v-for="card in scorecards"
          :key="card.id"
        >
          <td>{{ card.scope_key }}</td>
          <td>{{ card.environment }}</td>
          <td>{{ card.profile }}</td>
          <td>{{ snapshotSummary(card.snapshot) }}</td>
          <td>{{ card.computed_at }}</td>
        </tr>
      </tbody>
    </table>

    <h3>趋势</h3>
    <ul>
      <li
        v-for="trend in trends"
        :key="trend.id"
      >
        {{ trend.environment }} · {{ trend.window_start }} · {{ snapshotSummary(trend.snapshot) }}
      </li>
    </ul>
    <p
      v-if="trends.length === 0"
      class="hint"
    >
      暂无趋势数据。
    </p>
  </section>
</template>
