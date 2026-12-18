<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useSessionStore } from '../stores/session.ts'
import { confirmDestructive } from '../utils/confirm.ts'
import { listEvaluations, type EvaluationRun } from '../api/evaluation.ts'
import {
  approveGate, compareEnvironments, evaluateReleaseGate,
  getGateApprovals, getGateEvidence, getReleaseGate, listReleaseGates,
  listScorecards, listTrends, replayGate, isVirtualEvidence,
  type EnvironmentComparison, type GateApproval, type GateEvidence,
  type GateReplayResult, type ReleaseGate, type Scorecard,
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
const replayResult = ref<GateReplayResult | null>(null)
const replayLoading = ref(false)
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

/* 失败状态解释（设计原则 4）：原因来自后端 reasons 字段，文案只 mapping，不前端推导。 */
function gateFailureExplanation(decision?: string): string {
  if (decision === 'FAIL') {
    return '质量未达标：Gate 判决未通过，原因见下方列表。未通过的 Gate 不可审批、不可创建 Release。'
      + '下一步：修复退化项后重新评测，再创建新的 Gate。'
  }
  if (decision === 'INCONCLUSIVE') {
    return '证据不足：缺少可比对（常见：缺 Baseline Run、Compare 结果不可比、证据引用缺失）。'
      + '下一步：补齐缺失证据或重新评测后再创建 Gate。'
  }
  if (decision === 'ERROR') {
    return '判决出错：复算或取证据时发生异常。下一步：检查评测与证据链是否完整后重试。'
  }
  if (decision === 'PENDING') {
    return '尚未判定：Gate 创建后等待判决。下一步：刷新或检查评测是否完成。'
  }
  return ''
}

/* Replay verdict 解释（六种，与后端 release_gate_service 的分类对齐）。 */
const REPLAY_VERDICT_EXPLANATIONS: Record<string, string> = {
  MATCH: '一致：基于历史快照复算出的判决与当时的存储判决相同，该 Gate 的证据链可复核。',
  DECISION_MISMATCH: '判决不一致：复算结果与存储判决不同，说明判决之后证据或绑定关系发生了变化。'
    + '下一步：核对证据列表与审批绑定；该 Gate 不应作为放行依据。',
  EVIDENCE_INVALID: '证据无效：历史快照缺失、hash 与源记录不一致或引用不存在，无法完成可信复算（fail-closed）。'
    + '下一步：重新评测并创建新 Gate；不可凭此放行。',
  LEGACY_UNVERIFIABLE: '历史不可验证：该 Gate 的证据产生于快照机制之前（缺 POLICY/DEPLOYMENT 快照），无法验证。'
    + '注意：无法验证 ≠ 通过；下一步：按新流程重新评测。',
  POLICY_VERSION_MISMATCH: '策略版本不一致：Gate 绑定的 Policy Hash 与证据快照中的策略不一致，复算中断。'
    + '下一步：确认策略变更记录，必要时重新评测。',
  REPLAY_ERROR: '复算出错：复算过程中发生未知异常。下一步：稍后重试；若持续出现请联系管理员。',
}
function replayVerdictExplanation(verdict?: string): string {
  return verdict ? REPLAY_VERDICT_EXPLANATIONS[verdict] ?? '' : ''
}
function replayVerdictTagClass(verdict?: string): string {
  if (verdict === 'MATCH') return 'ry-tag ry-tag--success'
  if (verdict === 'REPLAY_ERROR' || verdict === 'POLICY_VERSION_MISMATCH') return 'ry-tag ry-tag--warning'
  if (verdict) return 'ry-tag ry-tag--danger'
  return 'ry-tag'
}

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
  replayResult.value = null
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

/* 只读复算：调 GET /quality/release-gates/{id}/replay。复算基于历史快照，
 * 不读取当前 Policy/Registry，不写回、不改变 Gate 判决（后端 fail-closed）。 */
async function doReplay() {
  if (!selectedGate.value) return
  error.value = ''
  replayLoading.value = true
  try {
    replayResult.value = await replayGate(token.value, selectedGate.value.id)
  } catch (exc) {
    replayResult.value = null
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    replayLoading.value = false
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

/* 支持从评估记录「发布追踪」入口深链：?gate_id= 自动打开该 Gate 详情。 */
onMounted(() => {
  void refresh()
  const gateId = String(route.query.gate_id ?? '')
  if (gateId) void loadGate(gateId)
})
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
      <p
        v-if="selectedGate.decision !== 'PASS'"
        class="ry-tag ry-tag--warning"
      >
        {{ gateFailureExplanation(selectedGate.decision) }}
      </p>
      <div v-if="(selectedGate.reasons ?? []).length > 0">
        <h4>判决原因</h4>
        <ul>
          <li
            v-for="(item, index) in selectedGate.reasons ?? []"
            :key="index"
          >
            {{ item }}
          </li>
        </ul>
      </div>
      <button
        class="ry-btn"
        :disabled="!canApprove"
        @click="createReleaseFromGate"
      >
        创建 Release
      </button>

      <h4>复核判决（Replay）</h4>
      <p class="hint">
        复核基于创建 Gate 时固化的历史证据快照重算判决，不读取当前 Policy / Registry；
        只读操作，不会改变 Gate 判决。
      </p>
      <button
        class="ry-btn"
        :disabled="replayLoading"
        @click="doReplay"
      >
        {{ replayLoading ? '复核中…' : '复核判决' }}
      </button>
      <div
        v-if="replayResult"
        class="kv-list"
      >
        <dl class="kv-list">
          <dt>复核结论</dt>
          <dd><span :class="replayVerdictTagClass(replayResult.verdict)">{{ replayResult.verdict ?? '-' }}</span></dd>
          <dt>存储判决</dt><dd>{{ decisionLabel(replayResult.stored_decision) }}</dd>
          <dt>复算判决</dt><dd>{{ decisionLabel(replayResult.replay_decision) }}</dd>
        </dl>
        <p>{{ replayVerdictExplanation(replayResult.verdict) }}</p>
        <div v-if="(replayResult.replay_reasons ?? []).length > 0">
          <p class="hint">
            复算原因（后端逐条返回）：
          </p>
          <ul>
            <li
              v-for="(item, index) in replayResult.replay_reasons ?? []"
              :key="index"
            >
              {{ item }}
            </li>
          </ul>
        </div>
      </div>

      <details class="json-details">
        <summary>技术详情（原始 JSON）</summary>
        <pre>{{ JSON.stringify(selectedGate, null, 2) }}</pre>
      </details>
      <h4>证据</h4>
      <p class="hint">
        「虚拟证据」（POLICY / DEPLOYMENT）依赖随 Gate 固化的历史快照才能复算；
        缺快照的虚拟证据无法验证（不视为通过），只有普通证据可直接溯源源表。
      </p>
      <table class="ry-table">
        <thead>
          <tr><th>类型</th><th>表</th><th>引用</th><th>Hash</th><th>快照</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="item in evidence"
            :key="item.id"
          >
            <td>{{ item.evidence_type }}</td>
            <td>
              {{ item.evidence_table }}
              <span
                v-if="isVirtualEvidence(item)"
                class="ry-tag ry-tag--info"
              >虚拟证据</span>
            </td>
            <td>{{ short(item.evidence_id) }}</td>
            <td>{{ short(item.evidence_hash) }}</td>
            <td>
              <span
                v-if="!isVirtualEvidence(item)"
                class="hint"
              >普通证据（直接溯源源表）</span>
              <span
                v-else-if="item.evidence_snapshot"
                class="ry-tag ry-tag--success"
              >含历史快照</span>
              <span
                v-else
                class="ry-tag ry-tag--danger"
              >缺快照 · 不可验证（LEGACY_UNVERIFIABLE）</span>
            </td>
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
        {{ canApprove ? 'PASS Gate 可批准发布；审批人取服务端登录身份，不在此填写。' : 'V1 仅 PASS Gate 可发布；FAIL / 证据不足不可通过风险接受放行。' }}
      </p>
      <button
        class="ry-btn"
        :disabled="!canApprove || approvalReason.trim() === ''"
        @click="doApprove"
      >
        批准发布
      </button>
      <p class="hint">
        V1 规则：单管理员、允许自审、无撤销状态机；仅 APPROVED 状态构成有效发布凭据
        （历史 ACCEPTED_WITH_RISK 仅作审计展示）。
      </p>
      <table
        v-if="approvals.length > 0"
        class="ry-table"
      >
        <thead>
          <tr><th>状态</th><th>审批人</th><th>理由</th><th>证据 Hash</th><th>时间</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="item in approvals"
            :key="item.id"
          >
            <td>
              <span :class="item.state === 'APPROVED' ? 'ry-tag ry-tag--success' : 'ry-tag'">{{ item.state }}</span>
            </td>
            <td>{{ item.actor }}</td>
            <td>{{ item.reason || '-' }}</td>
            <td>{{ short(item.evidence_hash ?? '', 8) }}</td>
            <td>{{ item.created_at ? item.created_at.slice(0, 19) : '-' }}</td>
          </tr>
        </tbody>
      </table>
      <p
        v-else
        class="hint"
      >
        暂无审批记录。
      </p>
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
