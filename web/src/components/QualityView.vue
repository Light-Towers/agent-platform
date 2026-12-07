<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { useSessionStore } from '../stores/session.ts'
import {
  evaluateReleaseGate, listReleaseGates, listScorecards, listTrends,
  type ReleaseGate, type Scorecard,
} from '../api/quality.ts'

const store = useSessionStore()
const token = computed(() => store.authToken)
const gates = ref<ReleaseGate[]>([])
const scorecards = ref<Scorecard[]>([])
const trends = ref<Scorecard[]>([])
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
          <th>ID</th><th>Release</th><th>Candidate</th><th>环境</th><th>判决</th><th>时间</th>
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
        </tr>
      </tbody>
    </table>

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
