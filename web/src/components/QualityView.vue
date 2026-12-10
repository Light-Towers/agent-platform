<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'

import { useSessionStore } from '../stores/session.ts'
import {
  acceptGateRisk, approveGate, compareEnvironments, evaluateReleaseGate,
  getGateApprovals, getGateEvidence, getReleaseGate, listReleaseGates,
  listScorecards, listTrends,
  type EnvironmentComparison, type GateApproval, type GateEvidence,
  type ReleaseGate, type Scorecard,
} from '../api/quality.ts'

const store = useSessionStore()
const token = computed(() => store.authToken)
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
  release_id: '',
  candidate_run_id: '',
  compare_result_id: '',
  environment: 'staging',
  profile: 'router_quality_profile',
})

function short(value?: string, width = 10): string {
  return value ? value.slice(0, width) : '-'
}

async function refresh() {
  error.value = ''
  try {
    const [gateRows, cardRows, trendRows] = await Promise.all([
      listReleaseGates(token.value), listScorecards(token.value), listTrends(token.value),
    ])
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
  try {
    await approveGate(token.value, selectedGate.value.id, approvalReason.value)
    await loadGate(selectedGate.value.id)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

async function doAcceptRisk() {
  if (!selectedGate.value) return
  error.value = ''
  try {
    await acceptGateRisk(token.value, selectedGate.value.id, approvalReason.value)
    await loadGate(selectedGate.value.id)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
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
        Release ID
        <input
          v-model="form.release_id"
          type="text"
        >
      </label>
      <label>
        Candidate Run
        <input
          v-model="form.candidate_run_id"
          type="text"
        >
      </label>
      <label>
        Compare Result ID
        <input
          v-model="form.compare_result_id"
          type="text"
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
      <pre>{{ JSON.stringify(selectedGate, null, 2) }}</pre>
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
      <button
        class="ry-btn"
        :disabled="selectedGate.decision !== 'PASS'"
        @click="doApprove"
      >
        批准发布
      </button>
      <button
        class="ry-btn"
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
      可比：{{ environmentComparison.comparable ? 'yes' : 'no' }} · {{ environmentComparison.reason }}
    </p>
    <ul v-if="environmentComparison?.groups">
      <li
        v-for="(group, index) in environmentComparison.groups"
        :key="index"
      >
        Group {{ index + 1 }}：{{ group.comparable ? 'COMPARABLE' : 'INCONCLUSIVE' }} · {{ group.reason }}
      </li>
    </ul>

    <h3>Scorecard</h3>
    <table class="ry-table">
      <thead>
        <tr><th>Scope</th><th>环境</th><th>Profile</th><th>快照</th><th>计算时间</th></tr>
      </thead>
      <tbody>
        <tr
          v-for="card in scorecards"
          :key="card.id"
        >
          <td>{{ card.scope_key }}</td>
          <td>{{ card.environment }}</td>
          <td>{{ card.profile }}</td>
          <td><pre>{{ JSON.stringify(card.snapshot ?? {}, null, 2) }}</pre></td>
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
        {{ trend.environment }} · {{ trend.window_start }} · {{ JSON.stringify(trend.snapshot ?? {}) }}
      </li>
    </ul>
  </section>
</template>
