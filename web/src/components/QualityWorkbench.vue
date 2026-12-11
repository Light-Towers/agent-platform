<!-- 质量与发布工作台：任务中心，不承载业务写操作。 -->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { useSessionStore } from '../stores/session.ts'
import { listEvaluations, type EvaluationRun } from '../api/evaluation.ts'
import { listReleaseGates, listScorecards, type ReleaseGate, type Scorecard } from '../api/quality.ts'
import { listReleases, type Release } from '../api/release.ts'

const store = useSessionStore()
const token = computed(() => store.authToken)
const runs = ref<EvaluationRun[]>([])
const gates = ref<ReleaseGate[]>([])
const releases = ref<Release[]>([])
const scorecards = ref<Scorecard[]>([])
const error = ref('')
const loading = ref(false)

const pendingGates = computed(() =>
  gates.value.filter((gate) => ['PENDING', 'INCONCLUSIVE'].includes(gate.decision ?? ''))
)
const activeReleases = computed(() =>
  releases.value.filter((release) => ['READY', 'AUTHORIZED', 'DEPLOYING', 'FAILED'].includes(release.status ?? ''))
)
const recentRuns = computed(() => runs.value.slice(0, 5))
const recentScorecards = computed(() => scorecards.value.slice(0, 5))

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
    </div>

    <div class="quality-workbench__grid">
      <div class="ry-card">
        <h3>待处理</h3>
        <p>待审批 / 待判定 Gate：{{ pendingGates.length }}</p>
        <ul>
          <li
            v-for="gate in pendingGates.slice(0, 5)"
            :key="gate.id"
          >
            <RouterLink to="/quality">{{ gate.release_id || gate.id.slice(0, 8) }}</RouterLink> · {{ gate.decision || '待判定' }}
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
        <h3>发布状态</h3>
        <ul>
          <li
            v-for="release in activeReleases.slice(0, 5)"
            :key="release.id"
          >
            <RouterLink to="/releases">{{ release.release_id }}</RouterLink> · {{ release.environment }} · {{ release.status }}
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
