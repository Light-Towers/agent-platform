<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'

import { useSessionStore } from '../stores/session.ts'
import {
  authorizeRelease, createRelease, deployRelease, listReleaseAudit, listReleases,
  recordDeploymentResult, rollbackRelease, validateRelease,
  type Release, type ReleaseAuditEvent,
} from '../api/release.ts'

const store = useSessionStore()
const token = computed(() => store.authToken)
const releases = ref<Release[]>([])
const selected = ref<Release | null>(null)
const detailRef = ref<HTMLElement | null>(null)
const detailLoading = ref(false)
const audit = ref<ReleaseAuditEvent[]>([])
const deploymentId = ref('')
const reason = ref('')
const error = ref('')
const form = ref({
  release_id: '',
  environment: 'staging',
  gate_id: '',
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

async function refresh() {
  error.value = ''
  try {
    releases.value = await listReleases(token.value)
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

async function run(action: () => Promise<Release>) {
  error.value = ''
  try {
    const result = await action()
    if (result?.deployment_id) deploymentId.value = String(result.deployment_id)
    await refresh()
    if (selected.value) await select({ ...selected.value, ...result })
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  }
}

async function create() {
  await run(() => createRelease(token.value, { ...form.value }))
}

onMounted(() => { void refresh() })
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
        Release ID
        <input
          v-model="form.release_id"
          type="text"
        >
      </label>
      <label>
        Gate ID
        <input
          v-model="form.gate_id"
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
      <label>
        Git Rev
        <input
          v-model="form.git_rev"
          type="text"
        >
      </label>
      <label>
        Image Digest
        <input
          v-model="form.image_digest"
          type="text"
        >
      </label>
      <label>
        Config Version
        <input
          v-model="form.config_version"
          type="text"
        >
      </label>
      <button
        class="ry-btn"
        :disabled="!form.release_id || !form.gate_id"
        @click="create"
      >
        创建
      </button>
    </div>

    <h3>Release 列表</h3>
    <table class="ry-table">
      <thead>
        <tr><th>Release</th><th>环境</th><th>Gate</th><th>状态</th><th>操作</th></tr>
      </thead>
      <tbody>
        <tr
          v-for="release in releases"
          :key="release.id"
        >
          <td>{{ release.release_id }}</td>
          <td>{{ release.environment }}</td>
          <td>{{ short(release.gate_id) }}</td>
          <td>{{ release.status }}</td>
          <td>
            <button
              class="ry-btn"
              @click="select(release)"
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
      正在加载 Release 详情…
    </p>
    <div
      v-if="selected"
      ref="detailRef"
    >
      <h3>详情：{{ selected.release_id }}</h3>
      <pre>{{ JSON.stringify(selected, null, 2) }}</pre>
      <p>{{ selected.status_reason }}</p>
      <label>
        操作理由
        <input
          v-model="reason"
          type="text"
        >
      </label>
      <button
        class="ry-btn"
        @click="run(() => validateRelease(token, currentId()))"
      >
        Validate
      </button>
      <button
        class="ry-btn"
        @click="run(() => authorizeRelease(token, currentId(), reason))"
      >
        Authorize
      </button>
      <button
        class="ry-btn"
        @click="run(() => deployRelease(token, currentId()))"
      >
        Deploy
      </button>
      <button
        class="ry-btn"
        @click="run(() => rollbackRelease(token, currentId()))"
      >
        Rollback
      </button>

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
    </div>
  </section>
</template>
