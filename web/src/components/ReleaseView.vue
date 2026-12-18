<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { useSessionStore } from '../stores/session.ts'
import { confirmDestructive } from '../utils/confirm.ts'
import { getReleaseGate, listReleaseGates, type ReleaseGate } from '../api/quality.ts'
import {
  authorizeRelease, createRelease, deployRelease, listReleaseAudit, listReleases,
  recordDeploymentResult, rollbackRelease, validateRelease,
  type Release, type ReleaseAuditEvent,
} from '../api/release.ts'

const store = useSessionStore()
const route = useRoute()
const token = computed(() => store.authToken)
const releases = ref<Release[]>([])
const gates = ref<ReleaseGate[]>([])
const selected = ref<Release | null>(null)
const detailRef = ref<HTMLElement | null>(null)
const detailLoading = ref(false)
const audit = ref<ReleaseAuditEvent[]>([])
const deploymentId = ref('')
const reason = ref('')
const error = ref('')
const busy = ref('')
const form = ref({
  release_id: `release-${Date.now().toString(36)}`,
  environment: 'staging',
  gate_id: String(route.query.gate_id ?? ''),
  git_rev: '',
  image_digest: '',
  config_version: '',
})

function short(value?: string, width = 10): string {
  return value ? value.slice(0, width) : '-'
}

function currentId(): string {
  return selected.value?.id ?? ''
}

function newReleaseId(): string {
  const suffix = globalThis.crypto?.randomUUID?.().slice(0, 8) ?? Date.now().toString(36)
  return `release-${suffix}`
}

const STATUS_LABELS: Record<string, string> = {
  DRAFT: '草稿', BLOCKED: '校验未通过', READY: '待授权', AUTHORIZED: '已授权',
  DEPLOYING: '部署中', DEPLOYED: '已部署', FAILED: '失败',
  ROLLING_BACK: '回滚中', ROLLED_BACK: '已回滚', CANCELLED: '已取消',
}
const RESULT_LABELS: Record<string, string> = {
  PASS: '通过', FAIL: '未通过', INCONCLUSIVE: '证据不足', ERROR: '出错', PENDING: '待判定',
}
function statusLabel(value?: string): string {
  return value ? STATUS_LABELS[value] ?? value : '-'
}
const ACTION_LABELS: Record<string, string> = {
  Validate: '重新校验', Authorize: '授权发布', Deploy: '部署', Rollback: '人工回滚',
}
const availableActions = computed(() => {
  const status = selected.value?.status ?? ''
  const actions: Record<string, boolean> = {
    Validate: ['DRAFT', 'BLOCKED', 'READY'].includes(status),
    Authorize: status === 'READY',
    Deploy: status === 'AUTHORIZED',
    Rollback: status === 'DEPLOYED' || status === 'FAILED',
  }
  return actions
})
const visibleActions = computed(() =>
  Object.keys(ACTION_LABELS).filter((key) => availableActions.value[key])
)

async function loadGateContext(id: string) {
  if (!id) return
  error.value = ''
  try {
    const gate = await getReleaseGate(token.value, id)
    form.value.git_rev = gate.candidate_git_rev ?? ''
    form.value.image_digest = gate.image_digest ?? ''
    form.value.config_version = gate.service_config_version ?? ''
    form.value.environment = gate.environment ?? 'staging'
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

async function refresh() {
  error.value = ''
  try {
    const [releaseRows, gateRows] = await Promise.all([
      listReleases(token.value), listReleaseGates(token.value),
    ])
    releases.value = releaseRows
    gates.value = gateRows
    if (form.value.gate_id) await loadGateContext(form.value.gate_id)
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

async function select(release: Release) {
  error.value = ''
  detailLoading.value = true
  selected.value = release
  deploymentId.value = ''
  audit.value = []
  try {
    audit.value = await listReleaseAudit(token.value, release.id)
    await nextTick()
    detailRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    detailLoading.value = false
  }
}

async function run(action: () => Promise<Release>, name = '') {
  error.value = ''
  busy.value = name
  try {
    const result = await action()
    if (result?.deployment_id) deploymentId.value = String(result.deployment_id)
    await refresh()
    if (selected.value) await select({ ...selected.value, ...result })
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    busy.value = ''
  }
}

async function runLifecycleAction(name: string, action: () => Promise<Release>) {
  if (!selected.value || !availableActions.value[name]) {
    error.value = '当前状态不允许执行该操作。'
    return
  }
  if (name !== 'Validate' && reason.value.trim() === '') {
    error.value = `${ACTION_LABELS[name] ?? name} 必须填写操作理由。`
    return
  }
  const consequenceByAction: Record<string, string> = {
    Validate: '重新计算 Release 的准入门槛与审批绑定。',
    Authorize: '该 Release 将进入可部署状态。',
    Deploy: '将按当前 Artifact 发起部署意图。',
    Rollback: '将按当前 Release Artifact 发起人工回滚意图。',
  }
  if (!confirmDestructive({
    action: ACTION_LABELS[name] ?? name,
    target: selected.value.release_id || short(selected.value.id),
    consequence: consequenceByAction[name] ?? '',
    reversible: name === 'Validate' || name === 'Rollback',
  })) return
  await run(action, name)
  if (error.value === '') reason.value = ''
}

async function create() {
  await run(() => createRelease(token.value, { ...form.value }), '创建')
}

onMounted(() => { void refresh() })
watch(() => form.value.gate_id, (id) => { void loadGateContext(id) })
</script>

<template>
  <section class="ry-card">
    <h2>发布管理</h2>
    <p
      v-if="error"
      class="ry-tag"
    >
      {{ error }}
    </p>

    <h3>创建 Release</h3>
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
        Gate
        <select v-model="form.gate_id">
          <option value="">请选择质量准入</option>
          <option
            v-for="gate in gates"
            :key="gate.id"
            :value="gate.id"
          >
            {{ gate.release_id || short(gate.id) }} · {{ RESULT_LABELS[gate.decision ?? ''] ?? gate.decision }}
          </option>
        </select>
      </label>
      <label>
        环境（来自 Gate）
        <input
          v-model="form.environment"
          type="text"
          readonly
        >
      </label>
      <label>
        Git Rev（来自 Gate）
        <input
          v-model="form.git_rev"
          type="text"
          readonly
        >
      </label>
      <label>
        Image Digest（来自 Gate）
        <input
          v-model="form.image_digest"
          type="text"
          readonly
        >
      </label>
      <label>
        Config Version（来自 Gate）
        <input
          v-model="form.config_version"
          type="text"
          readonly
        >
      </label>
      <button
        class="ry-btn"
        :aria-disabled="busy !== '' || !form.release_id || !form.gate_id"
        @click="create"
      >
        {{ busy === '创建' ? '创建中…' : '创建' }}
      </button>
    </div>
    <p class="hint">
      Release ID 自动生成；Artifact 身份从 Gate Candidate 带入，避免手工搬运 ID 和错绑版本。
    </p>

    <h3>Release 列表</h3>
    <table class="ry-table">
      <thead>
        <tr><th>Release</th><th>环境</th><th>Gate</th><th>状态</th><th>操作</th></tr>
      </thead>
      <tbody>
        <tr v-if="releases.length === 0">
          <td colspan="5">
            暂无 Release。可先创建质量准入，再从 Gate 创建。
          </td>
        </tr>
        <tr
          v-for="release in releases"
          :key="release.id"
        >
          <td>{{ release.release_id }}</td>
          <td>{{ release.environment }}</td>
          <td>{{ short(release.gate_id) }}</td>
          <td>{{ statusLabel(release.status) }}</td>
          <td>
            <button
              class="ry-btn"
              @click="select(release)"
            >
              详情
            </button>
            <RouterLink
              class="ry-btn ry-btn--text"
              :to="`/releases/trace/${encodeURIComponent(release.id)}`"
            >
              追踪
            </RouterLink>
          </td>
        </tr>
      </tbody>
    </table>

    <p
      v-if="detailLoading"
      class="hint"
    >
      正在加载 Release 详情…
    </p>
    <div
      v-if="selected"
      ref="detailRef"
    >
      <h3>详情：{{ selected.release_id }}</h3>
      <dl class="kv-list">
        <dt>当前状态</dt><dd>{{ statusLabel(selected.status) }}</dd>
        <dt>状态原因</dt><dd>{{ selected.status_reason || '-' }}</dd>
        <dt>环境</dt><dd>{{ selected.environment || '-' }}</dd>
        <dt>Gate</dt><dd>{{ short(selected.gate_id, 12) }}</dd>
        <dt>审批</dt><dd>{{ short(selected.approval_id, 12) }}</dd>
      </dl>
      <details class="json-details">
        <summary>技术详情（原始 JSON）</summary>
        <pre>{{ JSON.stringify(selected, null, 2) }}</pre>
      </details>

      <h4>可执行操作</h4>
      <p class="hint">
        仅显示当前状态允许的动作；高风险动作需要确认与理由。
      </p>
      <label>
        操作理由（除校验外必填）
        <input
          v-model="reason"
          type="text"
        >
      </label>
      <div class="ry-form-row">
        <button
          v-for="action in visibleActions"
          :key="action"
          class="ry-btn"
          :aria-disabled="busy !== ''"
          @click="runLifecycleAction(action, action === 'Validate'
            ? () => validateRelease(token, currentId())
            : action === 'Authorize'
              ? () => authorizeRelease(token, currentId(), reason)
              : action === 'Deploy'
                ? () => deployRelease(token, currentId())
                : () => rollbackRelease(token, currentId()))"
        >
          {{ busy === action ? '执行中…' : ACTION_LABELS[action] }}
        </button>
      </div>

      <div v-if="deploymentId">
        <label>
          Deployment ID
          <input
            v-model="deploymentId"
            type="text"
          >
        </label>
        <button
          class="ry-btn"
          @click="run(() => recordDeploymentResult(token, currentId(), deploymentId, true))"
        >
          部署成功
        </button>
        <button
          class="ry-btn"
          @click="run(() => recordDeploymentResult(token, currentId(), deploymentId, false))"
        >
          部署失败
        </button>
      </div>

      <h4>审计</h4>
      <ul>
        <li
          v-for="event in audit"
          :key="event.id"
        >
          {{ event.event_type }} · {{ event.actor }} · {{ short(event.payload_hash) }}
        </li>
      </ul>
      <p
        v-if="audit.length === 0"
        class="hint"
      >
        暂无审计事件。
      </p>
    </div>
  </section>
</template>
