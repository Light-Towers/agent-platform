<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useSessionStore } from '../stores/session.ts'
import {
  getCases, getEvaluation, getGate, getScores, listEvaluations,
  type EvaluationCase, type EvaluationRun, type EvaluationScore, type GateResult,
} from '../api/evaluation.ts'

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
  selected.value = selected.value.includes(id)
    ? selected.value.filter((item) => item !== id)
    : [...selected.value, id].slice(-2)
}

function goCompare() {
  if (selected.value.length === 2) void router.push(`/evaluations/compare/${selected.value[0]}/${selected.value[1]}`)
}

async function loadList() {
  runs.value = await listEvaluations(token.value)
}

async function loadDetail(id: string) {
  const [detail, sampleRows, scoreRows, gateRow] = await Promise.all([
    getEvaluation(token.value, id), getCases(token.value, id), getScores(token.value, id), getGate(token.value, id),
  ])
  run.value = detail
  cases.value = sampleRows
  scores.value = scoreRows
  gate.value = gateRow
}

async function loadCompare(a: string, b: string) {
  const [aRun, bRun, aScores, bScores, aCases, bCases] = await Promise.all([
    getEvaluation(token.value, a), getEvaluation(token.value, b),
    getScores(token.value, a), getScores(token.value, b),
    getCases(token.value, a), getCases(token.value, b),
  ])
  compare.value = { a: aRun, b: bRun, aScores, bScores, aCases, bCases }
}

const diffCases = computed(() => {
  const left = new Map(compare.value.aCases.map((item) => [item.dataset_item_id, item]))
  return compare.value.bCases.filter((item) => {
    const other = left.get(item.dataset_item_id)
    return !other || other.case_status !== item.case_status || other.output !== item.output
  })
})

onMounted(() => {
  void refresh()
})
watch(() => [route.params.id, route.params.a, route.params.b], () => { void refresh() })

async function refresh() {
  error.value = ''
  try {
    if (mode.value === 'list') await loadList()
    else if (mode.value === 'detail') await loadDetail(String(route.params.id))
    else await loadCompare(String(route.params.a), String(route.params.b))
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
      <button
        class="ry-btn"
        :disabled="selected.length !== 2"
        @click="goCompare"
      >
        对比选中的两次运行
      </button>
      <table class="ry-table">
        <thead><tr><th>选</th><th>Run ID</th><th>代码版本</th><th>数据集</th><th>样本</th><th>状态</th><th>门禁</th><th>开始时间</th></tr></thead>
        <tbody>
          <tr
            v-for="item in runs"
            :key="item.id"
            :class="{ 'is-active': selected.includes(item.id) }"
            @click="toggle(item.id)"
          >
            <td>
              <input
                type="checkbox"
                :checked="selected.includes(item.id)"
                @click.stop="toggle(item.id)"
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
      <table class="ry-table">
        <thead><tr><th>样本</th><th>状态</th><th>错误码</th><th>耗时</th><th>Trace</th></tr></thead>
        <tbody>
          <tr
            v-for="item in cases"
            :key="item.id"
          >
            <td>{{ item.dataset_item_id }}</td><td>{{ item.case_status }}</td>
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
      <h3>实验对比</h3>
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
