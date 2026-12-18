/* P3 Release Management API。 */
import { applyCredentialHeaders } from './auth.ts'
import { useSessionStore } from '../stores/session.ts'

export interface Release {
  id: string
  release_id?: string
  environment?: string
  gate_id?: string
  approval_id?: string
  status?: string
  status_reason?: string
  deployment_id?: string
  created_at?: string
  /* 详情端点（GET /releases/{id}）额外返回的字段（与后端 RELEASE_FIELDS 对齐）。 */
  artifact_id?: string
  gate_fingerprint?: string
  requested_by?: string
  authorized_by?: string
  authorized_at?: string | null
  finished_at?: string | null
}

export interface ReleaseAuditEvent {
  id: string
  event_type?: string
  actor?: string
  payload_hash?: string
  created_at?: string
  /* 审计载荷原文（JSON 字符串）；deployment_id 等部署身份从这里取。 */
  payload?: string
}

function headers(token: string): Headers {
  const h = new Headers()
  applyCredentialHeaders(h, { token })
  return h
}

async function request(path: string, token: string, init?: RequestInit, fetchImpl?: typeof fetch): Promise<Record<string, unknown>> {
  const doFetch = fetchImpl ?? globalThis.fetch
  const h = headers(token)
  if (init?.body) h.set('Content-Type', 'application/json')
  const resp = await doFetch(path, { ...init, headers: h, cache: 'no-store' })
  if (resp.status === 401) {
    useSessionStore().handleSessionExpired()
    throw new Error('发布管理请求失败：登录令牌已过期')
  }
  const text = await resp.text().catch(() => '')
  if (!resp.ok) throw new Error(`发布管理请求失败：HTTP ${resp.status} ${text.slice(0, 200)}`)
  try {
    return JSON.parse(text) as Record<string, unknown>
  } catch {
    return {}
  }
}

function post(path: string, token: string, body: Record<string, unknown> = {}): Promise<Record<string, unknown>> {
  return request(path, token, { method: 'POST', body: JSON.stringify(body) })
}

export async function listReleases(token: string): Promise<Release[]> {
  const data = await request('/releases', token)
  return (data.items ?? []) as Release[]
}

/* Release 详情（GET /releases/{release_id}）：供发布追踪详情视图使用。 */
export async function getRelease(
  token: string,
  id: string,
  fetchImpl?: typeof fetch,
): Promise<Release> {
  return await request(
    `/releases/${encodeURIComponent(id)}`,
    token,
    undefined,
    fetchImpl,
  ) as unknown as Release
}

export async function createRelease(
  token: string,
  input: Record<string, unknown>,
): Promise<Release> {
  return await post('/releases', token, input) as unknown as Release
}

export async function validateRelease(token: string, id: string): Promise<Release> {
  return await post(`/releases/${encodeURIComponent(id)}/validate`, token) as unknown as Release
}

export async function authorizeRelease(token: string, id: string, reason: string): Promise<Release> {
  return await post(`/releases/${encodeURIComponent(id)}/authorize`, token, { reason }) as unknown as Release
}

export async function deployRelease(token: string, id: string): Promise<Release> {
  return await post(`/releases/${encodeURIComponent(id)}/deploy`, token) as unknown as Release
}

export async function recordDeploymentResult(
  token: string,
  id: string,
  deploymentId: string,
  success: boolean,
  detail: Record<string, unknown> = {},
): Promise<Release> {
  return await post(`/releases/${encodeURIComponent(id)}/deployment-result`, token, {
    deployment_id: deploymentId, success, detail,
  }) as unknown as Release
}

export async function rollbackRelease(token: string, id: string): Promise<Release> {
  return await post(`/releases/${encodeURIComponent(id)}/rollback-intent`, token) as unknown as Release
}

export async function listReleaseAudit(token: string, id: string): Promise<ReleaseAuditEvent[]> {
  const data = await request(`/releases/${encodeURIComponent(id)}/audit`, token)
  return (data.items ?? []) as ReleaseAuditEvent[]
}
