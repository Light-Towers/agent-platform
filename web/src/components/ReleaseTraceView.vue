<!-- ============================================================================
 * ReleaseTraceView.vue — D0.3 发布追踪详情视图（plan-release-assurance-d0-workbench §2.5）
 * 以 release_id 为轴，一屏聚合 Run → Gate → Approval → Release → Deployment → Audit。
 * 数据全部复用现有 API（getRelease / getReleaseGate / getGateApprovals /
 * getEvaluation / getScores / listReleaseAudit），不新增后端聚合端点；
 * Deployment 身份从审计事件 payload 提取（DEPLOYMENT_INTENTED 携带 deployment_id）。
 * 每环展示：状态 / 时间 / 关键身份 / 证据 hash 短值 / 失败原因 / 下一跳链接。
 * 交叉权限降级：本页路由门禁是 release.view，Gate 与评测读取还需 evaluation.view，
 * 缺权限的环节降级为提示行，不阻塞整页。
 * ==========================================================================-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useSessionStore } from '../stores/session.ts'
import {
  getEvaluation, getScores,
  type EvaluationRun, type EvaluationScore,
} from '../api/evaluation.ts'
import {
  getGateApprovals, getReleaseGate,
  type GateApproval, type ReleaseGate,
} from '../api/quality.ts'
import {
  getRelease, listReleaseAudit,
  type Release, type ReleaseAuditEvent,
} from '../api/release.ts'
import { releaseNextAction, releaseReasonExplanation } from '../utils/release-status.ts'

const store = useSessionStore()
const route = useRoute()
const router = useRouter()
const token = computed(() => store.authToken)
const release = ref<Release | null>(null)
const gate = ref<ReleaseGate | null>(null)
const run = ref<EvaluationRun | null>(null)
const runScores = ref<EvaluationScore[]>([])
const approvals = ref<GateApproval[]>([])
const audit = ref<ReleaseAuditEvent[]>([])
const loading = ref(false)
const error = ref('')
const notes = ref<string[]>([])

function short(value?: string, width = 10): string {
  return value ? value.slice(0, width) : '-'
}

function timeOf(value?: string | null): string {
  return value ? value.slice(0, 19) : '-'
}

const DECISION_LABELS: Record<string, string> = {
  PASS: '通过', FAIL: '未通过', INCONCLUSIVE: '证据不足', ERROR: '出错', PENDING: '待判定',
}
const STATUS_LABELS: Record<string, string> = {
  DRAFT: '草稿', BLOCKED: '校验未通过', READY: '待授权', AUTHORIZED: '已授权',
  DEPLOYING: '部署中', DEPLOYED: '已部署', FAILED: '失败',
  ROLLING_BACK: '回滚中', ROLLED_BACK: '已回滚', CANCELLED: '已取消',
}
const RUN_STATUS_LABELS: Record<string, string> = {
  CREATED: '已创建', PREPARING: '准备中', RUNNING: '运行中', SCORING: '评分中',
  COMPLETED: '已完成', ERROR: '出错', TIMEOUT: '超时', CANCELLED: '已取消', INCOMPLETE: '未完成',
}
function decisionLabel(value?: string): string {
  return value ? DECISION_LABELS[value] ?? value : '待判定'
}
function statusLabel(value?: string): string {
  return value ? STATUS_LABELS[value] ?? value : '-'
}
function runStatusLabel(value?: string): string {
  return value ? RUN_STATUS_LABELS[value] ?? value : '-'
}

/* V1 唯一有效发布凭据 = Gate PASS + APPROVED；历史 ACCEPTED_WITH_RISK 仅作审计展示。 */
const matchedApproval = computed(() =>
  approvals.value.find((item) => item.id === release.value?.approval_id) ?? null
)
const approvalValid = computed(() => matchedApproval.value?.state === 'APPROVED')

/* Deployment 身份：优先读审计 payload，回退 Release 行的 deployment_id 字段。 */
const deploymentId = computed(() => {
  for (const event of audit.value) {
    if (event.event_type !== 'DEPLOYMENT_INTENTED' && event.event_type !== 'ROLLBACK_INTENTED') continue
    try {
      const payload = JSON.parse(event.payload ?? '{}') as Record<string, unknown>
      const id = payload['deployment_id']
      if (typeof id === 'string' && id) return id
    } catch {
      /* payload 解析失败忽略，继续找下一条 */
    }
  }
  return String(release.value?.deployment_id ?? '')
})

async function load() {
  const releaseId = String(route.params.releaseId ?? '')
  if (!releaseId) {
    error.value = '缺少 release_id，无法加载发布追踪。'
    return
  }
  loading.value = true
  error.value = ''
  notes.value = []
  release.value = null
  gate.value = null
  run.value = null
  runScores.value = []
  approvals.value = []
  audit.value = []
  try {
    const rel = await getRelease(token.value, releaseId)
    release.value = rel
    try {
      audit.value = await listReleaseAudit(token.value, rel.id)
    } catch (exc) {
      notes.value.push(`审计事件不可读：${exc instanceof Error ? exc.message : String(exc)}`)
    }
    if (rel.gate_id) {
      try {
        gate.value = await getReleaseGate(token.value, rel.gate_id)
        approvals.value = await getGateApprovals(token.value, rel.gate_id)
      } catch (exc) {
        notes.value.push(
          `Gate / 审批不可读（可能缺 evaluation.view 能力码）：${exc instanceof Error ? exc.message : String(exc)}`,
        )
      }
      const runId = String(gate.value?.candidate_run_id ?? '')
      if (runId) {
        try {
          const [runDetail, scoreRows] = await Promise.all([
            getEvaluation(token.value, runId), getScores(token.value, runId),
          ])
          run.value = runDetail
          runScores.value = scoreRows
        } catch (exc) {
          notes.value.push(
            `评测 Run 详情不可读（可能缺 evaluation.view 能力码）：${exc instanceof Error ? exc.message : String(exc)}`,
          )
        }
      }
    } else {
      notes.value.push('该 Release 未绑定 Gate（异常状态；正常链路必有 Gate）。')
    }
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
    release.value = null
  } finally {
    loading.value = false
  }
}

function goGateDetail(): void {
  if (gate.value) void router.push({ path: '/quality', query: { gate_id: gate.value.id } })
}
function goRunDetail(): void {
  if (run.value) void router.push(`/evaluations/${encodeURIComponent(run.value.id)}`)
}
function goReleaseList(): void {
  void router.push('/releases')
}

onMounted(() => { void load() })
watch(() => route.params.releaseId, () => { void load() })
</script>

<template>
  <section class="ry-card">
    <h2>发布追踪详情</h2>
    <p class="hint">
      以 Release 为轴聚合：Run → Gate → Approval → Release → Deployment → Audit；
      全部来自现有 API 的状态字段，不在此重新计算资格。
    </p>
    <div class="ry-form-row">
      <router-link to="/releases">返回发布管理</router-link>
    </div>
    <p
      v-if="error"
      class="ry-tag ry-tag--danger"
    >
      {{ error }}
    </p>
    <p
      v-if="loading"
      class="hint"
    >
      正在加载发布追踪…
    </p>

    <template v-if="release">
      <h3>① 评测 Run</h3>
      <p
        v-if="!run"
        class="hint"
      >
        <template v-if="notes.length > 0">
          （见下方提示）
        </template>
        <template v-else>
          该链路尚未关联评测 Run。
        </template>
      </p>
      <dl
        v-else
        class="kv-list"
      >
        <dt>Run ID</dt><dd>{{ run.id }}</dd>
        <dt>运行状态</dt><dd>{{ runStatusLabel(run.run_status) }}</dd>
        <dt>评测门禁</dt><dd>{{ decisionLabel(run.gate_decision ?? undefined) }}</dd>
        <dt>代码版本</dt><dd>{{ short(run.git_commit) }}</dd>
        <dt>数据集</dt><dd>{{ run.dataset_version || '-' }} · {{ short(run.dataset_sha256) }}</dd>
        <dt>Profile</dt><dd>{{ run.profile || '-' }}</dd>
        <dt>开始时间</dt><dd>{{ timeOf(run.created_at) }}</dd>
        <dt>完成时间</dt><dd>{{ timeOf(run.completed_at) }}</dd>
      </dl>
      <table
        v-if="runScores.length > 0"
        class="ry-table"
      >
        <thead><tr><th>指标</th><th>值</th><th>版本</th></tr></thead>
        <tbody>
          <tr
            v-for="score in runScores"
            :key="score.name"
          >
            <td>{{ score.name }}</td><td>{{ score.value }}</td><td>{{ score.metric_version || '-' }}</td>
          </tr>
        </tbody>
      </table>
      <div class="ry-form-row">
        <button
          v-if="run"
          class="ry-btn ry-btn--text"
          @click="goRunDetail"
        >
          打开原始评测详情 →
        </button>
      </div>

      <h3>② Release Gate（质量准入）</h3>
      <p
        v-if="!gate"
        class="hint"
      >
        Gate 详情不可读（见下方提示）。
      </p>
      <dl
        v-else
        class="kv-list"
      >
        <dt>Gate ID</dt><dd>{{ gate.id }}</dd>
        <dt>判决</dt><dd>{{ decisionLabel(gate.decision) }}</dd>
        <dt>环境 / Profile</dt><dd>{{ gate.environment || '-' }} / {{ gate.profile || '-' }}</dd>
        <dt>候选运行</dt><dd>{{ short(gate.candidate_run_id, 12) }}</dd>
        <dt>Artifact 身份</dt>
        <dd>
          git {{ short(gate.candidate_git_rev) }} · image {{ short(gate.image_digest) }} · config {{ gate.service_config_version || '-' }}
        </dd>
        <dt>候选指纹</dt><dd>{{ short(gate.candidate_fingerprint) }}</dd>
        <dt>判决时间</dt><dd>{{ timeOf(gate.decided_at ?? gate.created_at) }}</dd>
      </dl>
      <div v-if="gate && (gate.reasons ?? []).length > 0">
        <p class="hint">
          判决原因：
        </p>
        <ul>
          <li
            v-for="(item, index) in gate.reasons ?? []"
            :key="index"
          >
            {{ item }}
          </li>
        </ul>
      </div>
      <p
        v-if="gate && gate.decision !== 'PASS'"
        class="ry-tag ry-tag--warning"
      >
        Gate 未通过：未通过 / 证据不足的 Gate 不可审批、不可创建可发布的 Release。
        下一跳：打开 Gate 详情查看证据与复核判决。
      </p>
      <div class="ry-form-row">
        <button
          v-if="gate"
          class="ry-btn ry-btn--text"
          @click="goGateDetail"
        >
          打开 Gate 详情（证据 / Replay / 审批）→
        </button>
      </div>

      <h3>③ 审批（Approval）</h3>
      <dl
        v-if="matchedApproval"
        class="kv-list"
      >
        <dt>审批 ID</dt><dd>{{ matchedApproval.id }}</dd>
        <dt>状态</dt>
        <dd>
          <span :class="approvalValid ? 'ry-tag ry-tag--success' : 'ry-tag'">{{ matchedApproval.state }}</span>
        </dd>
        <dt>审批人</dt><dd>{{ matchedApproval.actor || '-' }}</dd>
        <dt>理由</dt><dd>{{ matchedApproval.reason || '-' }}</dd>
        <dt>证据 Hash</dt><dd>{{ short(matchedApproval.evidence_hash) }}</dd>
        <dt>审批时间</dt><dd>{{ timeOf(matchedApproval.created_at) }}</dd>
      </dl>
      <p
        v-else
        class="ry-tag ry-tag--warning"
      >
        Release 绑定的审批不可读或不存在。V1 要求 Gate PASS + APPROVED 才能校验通过（READY）；
        若审批在授权后变化，Validate / Deploy 会被拒绝并要求重新校验。
      </p>
      <p
        v-if="matchedApproval && !approvalValid"
        class="ry-tag ry-tag--warning"
      >
        该审批不是 APPROVED 状态：V1 仅 APPROVED 构成有效发布凭据
        （历史 ACCEPTED_WITH_RISK 只作审计展示，不再放行）。
      </p>

      <h3>④ Release（本次发布）</h3>
      <dl class="kv-list">
        <dt>Release ID</dt><dd>{{ release.release_id || release.id }}</dd>
        <dt>状态</dt><dd>{{ statusLabel(release.status) }}</dd>
        <dt>环境</dt><dd>{{ release.environment || '-' }}</dd>
        <dt>创建 / 请求人</dt><dd>{{ timeOf(release.created_at) }} / {{ release.requested_by || '-' }}</dd>
        <dt>授权人 / 时间</dt><dd>{{ release.authorized_by || '-' }} / {{ timeOf(release.authorized_at) }}</dd>
        <dt>完成时间</dt><dd>{{ timeOf(release.finished_at) }}</dd>
        <dt>Gate 指纹</dt><dd>{{ short(release.gate_fingerprint) }}</dd>
        <dt>下一步</dt><dd>{{ releaseNextAction(release.status) }}</dd>
      </dl>
      <div v-if="release.status_reason">
        <p class="ry-tag ry-tag--warning">
          状态原因：{{ release.status_reason }}
          <template v-if="releaseReasonExplanation(release.status_reason)">
            — {{ releaseReasonExplanation(release.status_reason) }}
          </template>
        </p>
      </div>

      <h3>⑤ Deployment（部署）</h3>
      <dl
        v-if="deploymentId"
        class="kv-list"
      >
        <dt>Deployment ID</dt><dd>{{ deploymentId }}</dd>
        <dt>发布状态</dt><dd>{{ statusLabel(release.status) }}</dd>
        <dt>部署镜像</dt><dd>{{ short(gate?.image_digest) }}</dd>
        <dt>配置版本</dt><dd>{{ gate?.service_config_version || '-' }}</dd>
      </dl>
      <p
        v-else
        class="hint"
      >
        尚未发起部署：只有「已授权（AUTHORIZED）」的 Release 可以部署；部署结果由回调登记。
      </p>
      <p
        v-if="release.status === 'FAILED'"
        class="ry-tag ry-tag--danger"
      >
        部署失败：{{ release.status_reason || '未登记失败原因' }}。
        下一步：可执行「人工回滚」或按原因修复后重建 Release。
      </p>

      <h3>⑥ Audit（审计时间线）</h3>
      <p class="hint">
        审计事件由后端事务内写入（含 payload hash）；只读展示，按时间倒序。
      </p>
      <table
        v-if="audit.length > 0"
        class="ry-table"
      >
        <thead>
          <tr><th>事件</th><th>操作人</th><th>Payload Hash</th><th>时间</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="event in audit"
            :key="event.id"
          >
            <td>{{ event.event_type }}</td>
            <td>{{ event.actor || '-' }}</td>
            <td>{{ short(event.payload_hash) }}</td>
            <td>{{ timeOf(event.created_at) }}</td>
          </tr>
        </tbody>
      </table>
      <p
        v-else
        class="hint"
      >
        暂无审计事件。
      </p>
      <details
        v-for="event in audit"
        :key="`detail-${event.id}`"
        class="json-details"
      >
        <summary>{{ event.event_type }} · {{ timeOf(event.created_at) }}</summary>
        <pre>{{ event.payload ? JSON.stringify(JSON.parse(event.payload || '{}'), null, 2) : '（无载荷）' }}</pre>
      </details>

      <div
        v-if="notes.length > 0"
        class="stack"
      >
        <p
          v-for="(note, index) in notes"
          :key="index"
          class="hint"
        >
          {{ note }}
        </p>
      </div>

      <div class="ry-form-row">
        <button
          class="ry-btn ry-btn--text"
          @click="goReleaseList"
        >
          回发布管理操作本 Release →
        </button>
      </div>
    </template>
  </section>
</template>
