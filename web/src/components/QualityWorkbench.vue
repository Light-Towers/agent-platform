<!-- 质量与发布工作台：任务中心，不承载业务写操作。
 * D0 工作台（plan-release-assurance-d0-workbench §3）：四类卡片只展示后端状态字段并
 * mapping 文案，不前端推导 Gate / Eligibility / Coverage 资格。
 * 待审批判定 = 后端返回的审批记录里无 APPROVED 状态（V1 唯一有效凭据），不是本地推断。 -->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { useSessionStore } from '../stores/session.ts'
import { listEvaluations, type EvaluationRun } from '../api/evaluation.ts'
import {
  getGateApprovals, listReleaseGates, listScorecards,
  type GateApproval, type ReleaseGate, type Scorecard,
} from '../api/quality.ts'
import { listReleases, type Release } from '../api/release.ts'
import { releaseNextAction, releaseReasonExplanation } from '../utils/release-status.ts'

const store = useSessionStore()
const token = computed(() => store.authToken)
const runs = ref<EvaluationRun[]>([])
const gates = ref<ReleaseGate[]>([])
const releases = ref<Release[]>([])
const scorecards = ref<Scorecard[]>([])
/* PASS Gate → 后端审批记录。无 APPROVED 记录即「待审批」（V1 有效凭据仅 APPROVED）。 */
const approvalByGate = ref<Record<string, GateApproval[]>>({})
const approvalScan = ref(false)
const error = ref('')
const loading = ref(false)

const pendingGates = computed(() =>
  gates.value.filter((gate) => ['PENDING', 'INCONCLUSIVE'].includes(gate.decision ?? ''))
)
const passGates = computed(() => gates.value.filter((gate) => gate.decision === 'PASS'))
const awaitingApprovals = computed(() => passGates.value.filter((gate) => {
  const rows = approvalByGate.value[gate.id]
  if (rows === undefined) return false /* 尚未扫描到的不展示，避免误报 */
  return !rows.some((row) => row.state === 'APPROVED')
}))
const activeReleases = computed(() =>
  releases.value.filter((release) => ['READY', 'AUTHORIZED', 'DEPLOYING', 'FAILED'].includes(release.status ?? ''))
)
const recentRuns = computed(() => runs.value.slice(0, 5))
const recentScorecards = computed(() => scorecards.value.slice(0, 5))

/* 状态 → 动作/原因的文案 mapping 收敛到 utils/release-status.ts（单一实现，与追踪详情页共用）。 */

async function scanApprovals() {
  if (passGates.value.length === 0) return
  approvalScan.value = true
  try {
    await Promise.all(passGates.value.slice(0, 10).map(async (gate) => {
      try {
        approvalByGate.value[gate.id] = await getGateApprovals(token.value, gate.id)
      } catch {
        /* 单个 Gate 审批查询失败不阻塞整页；该 Gate 保持「未知」不进待审批列表 */
      }
    }))
  } finally {
    approvalScan.value = false
  }
}

async function refresh() {
  error.value = ''
  loading.value = true
  try {
    const [runRows, gateRows, releaseRows, cardRows] = await Promise.all([
      listEvaluations(token.value),
      listReleaseGates(token.value),
      listReleases(token.value),
      listScorecards(token.value),
    ])
    runs.value = runRows
    gates.value = gateRows
    releases.value = releaseRows
    scorecards.value = cardRows
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    loading.value = false
  }
  void scanApprovals()
}

onMounted(() => { void refresh() })
</script>

<template>
  <section class="quality-workbench">
    <div class="ry-card">
      <h2>质量与发布工作台</h2>
      <p
        v-if="error"
        class="hint"
      >
        {{ error }}
      </p>
      <p
        v-if="loading"
        class="hint"
      >
        正在加载工作台…
      </p>
      <p class="hint">
        本页只读：所有可执行动作与不可执行原因均来自后端状态字段，点进详情后再操作。
      </p>
    </div>

    <div class="quality-workbench__grid">
      <div class="ry-card">
        <h3>待处理 Gate（{{ pendingGates.length }}）</h3>
        <p class="hint">
          PENDING / INCONCLUSIVE 的准入：点进去看原因与缺失证据。
        </p>
        <ul>
          <li
            v-for="gate in pendingGates.slice(0, 5)"
            :key="gate.id"
          >
            <RouterLink :to="{ path: '/quality', query: { gate_id: gate.id } }">
              {{ gate.release_id || gate.id.slice(0, 8) }}
            </RouterLink>
            · {{ gate.decision || '待判定' }}
            <span
              v-if="(gate.reasons ?? []).length > 0"
              class="hint"
            >· {{ (gate.reasons ?? [])[0] }}</span>
          </li>
        </ul>
        <p
          v-if="pendingGates.length === 0"
          class="hint"
        >
          暂无待处理准入。
        </p>
      </div>

      <div class="ry-card">
        <h3>待审批 Gate（{{ awaitingApprovals.length }}）</h3>
        <p class="hint">
          PASS 且尚无 APPROVED 审批记录（V1 唯一有效发布凭据）。{{ approvalScan ? '（正在核对审批记录…）' : '' }}
        </p>
        <ul>
          <li
            v-for="gate in awaitingApprovals.slice(0, 5)"
            :key="gate.id"
          >
            <RouterLink :to="{ path: '/quality', query: { gate_id: gate.id } }">
              {{ gate.release_id || gate.id.slice(0, 8) }}
            </RouterLink>
            · 去审批区批准发布
          </li>
        </ul>
        <p
          v-if="awaitingApprovals.length === 0"
          class="hint"
        >
          暂无待审批准入（PASS Gate 均已有 APPROVED 记录或无 PASS Gate）。
        </p>
      </div>

      <div class="ry-card">
        <h3>活跃发布（{{ activeReleases.length }}）</h3>
        <ul>
          <li
            v-for="release in activeReleases.slice(0, 5)"
            :key="release.id"
          >
            <RouterLink :to="`/releases/trace/${encodeURIComponent(release.id)}`">
              {{ release.release_id || release.id.slice(0, 8) }}
            </RouterLink>
            · {{ release.environment }} · {{ release.status }}
            <div class="hint">
              下一步：{{ releaseNextAction(release.status) }}
            </div>
            <div
              v-if="release.status_reason"
              class="hint"
            >
              原因：{{ release.status_reason }}
              <template v-if="releaseReasonExplanation(release.status_reason)">
                — {{ releaseReasonExplanation(release.status_reason) }}
              </template>
            </div>
          </li>
        </ul>
        <p
          v-if="activeReleases.length === 0"
          class="hint"
        >
          暂无进行中的发布。
        </p>
      </div>

      <div class="ry-card">
        <h3>质量趋势</h3>
        <p class="hint">
          Scorecard / Trends 是评测窗口内的指标均值，不代表线上运行质量。
        </p>
        <ul>
          <li
            v-for="card in recentScorecards"
            :key="card.id"
          >
            {{ card.environment }} · {{ card.profile }} · {{ card.computed_at ? card.computed_at.slice(0, 19) : '-' }}
          </li>
        </ul>
        <p
          v-if="recentScorecards.length === 0"
          class="hint"
        >
          暂无 Scorecard。
        </p>
      </div>
    </div>

    <div class="ry-card">
      <h3>最近评测</h3>
      <ul>
        <li
          v-for="run in recentRuns"
          :key="run.id"
        >
          <RouterLink :to="`/evaluations/${run.id}`">{{ run.id.slice(0, 8) }}</RouterLink> · {{ run.run_status }} · {{ run.gate_decision || '待判定' }}
        </li>
      </ul>
      <p
        v-if="recentRuns.length === 0"
        class="hint"
      >
        暂无评测记录。
      </p>
    </div>

    <div class="ry-card">
      <h3>功能入口</h3>
      <div class="ry-form-row">
        <RouterLink
          to="/evaluations"
          class="ry-btn"
        >评估记录</RouterLink>
        <RouterLink
          to="/quality"
          class="ry-btn"
        >质量治理</RouterLink>
        <RouterLink
          to="/releases"
          class="ry-btn"
        >发布管理</RouterLink>
      </div>
    </div>
  </section>
</template>
