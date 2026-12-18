/* P2 质量治理 API：Release Gate / Scorecard / 趋势。 */
import { applyCredentialHeaders } from './auth.ts'
import { useSessionStore } from '../stores/session.ts'

export interface ReleaseGate {
  id: string
  release_id?: string
  candidate_run_id?: string
  baseline_run_id?: string
  compare_result_id?: string
  candidate_git_rev?: string
  image_digest?: string
  service_config_version?: string
  candidate_fingerprint?: string
  profile?: string
  environment?: string
  decision?: string
  reasons?: string[]
  created_at?: string
  decided_at?: string | null
}

export interface GateEvidence {
  id: string
  evidence_type?: string
  evidence_table?: string
  evidence_id?: string
  evidence_hash?: string
  /* 虚拟证据（policy/deployment）的历史快照原文（JSON 字符串）；普通证据无此列。 */
  evidence_snapshot?: string | null
  created_at?: string
}

/* Replay 只读复算结果：verdict ∈ MATCH / DECISION_MISMATCH / EVIDENCE_INVALID /
 * LEGACY_UNVERIFIABLE / POLICY_VERSION_MISMATCH / REPLAY_ERROR（与后端
 * release_gate_service.replay_release_gate_decision 返回结构对齐）。 */
export interface GateReplayResult {
  gate_id?: string
  stored_decision?: string
  replay_decision?: string
  replay_reasons?: string[]
  matches?: boolean
  verdict?: string
}

/* 虚拟证据表集合（与后端 VIRTUAL_EVIDENCE_TABLES 一致）：其可信性依赖随 Gate 固化的快照。 */
export const VIRTUAL_EVIDENCE_TABLES = ['policy', 'deployment'] as const

export function isVirtualEvidence(item: GateEvidence): boolean {
  return VIRTUAL_EVIDENCE_TABLES.includes((item.evidence_table ?? '').toLowerCase() as typeof VIRTUAL_EVIDENCE_TABLES[number])
}

export interface GateApproval {
  id: string
  actor?: string
  state?: string
  reason?: string
  evidence_hash?: string
  created_at?: string
}

export interface EnvironmentComparisonGroup {
  key: unknown[]
  comparable: boolean
  reason: string
  items: Scorecard[]
}

export interface EnvironmentComparison {
  comparable: boolean
  reason: string
  groups: EnvironmentComparisonGroup[]
  items: Scorecard[]
}

export interface Scorecard {
  id: string
  scope_key?: string
  environment?: string
  profile?: string
  snapshot?: Record<string, unknown>
  window_start?: string
  computed_at?: string
}

function headers(token: string): Headers {
  const h = new Headers()
  applyCredentialHeaders(h, { token })
  return h
}

async function readResp(resp: Response, action: string): Promise<Record<string, unknown>> {
  if (resp.status === 401) {
    useSessionStore().handleSessionExpired()
    throw new Error(`${action}失败：登录令牌已过期`)
  }
  const text = await resp.text().catch(() => '')
  if (!resp.ok) throw new Error(`${action}失败：HTTP ${resp.status} ${text.slice(0, 200)}`)
  try {
    return JSON.parse(text) as Record<string, unknown>
  } catch {
    return {}
  }
}

async function get(path: string, token: string, fetchImpl?: typeof fetch): Promise<Record<string, unknown>> {
  const doFetch = fetchImpl ?? globalThis.fetch
  return readResp(await doFetch(path, { headers: headers(token), cache: 'no-store' }), '质量治理查询')
}

async function post(path: string, token: string, body: Record<string, unknown>, fetchImpl?: typeof fetch): Promise<Record<string, unknown>> {
  const doFetch = fetchImpl ?? globalThis.fetch
  const h = headers(token)
  h.set('Content-Type', 'application/json')
  return readResp(await doFetch(path, {
    method: 'POST', headers: h, body: JSON.stringify(body), cache: 'no-store',
  }), '质量治理操作')
}

export async function listReleaseGates(token: string, fetchImpl?: typeof fetch): Promise<ReleaseGate[]> {
  const data = await get('/quality/release-gates', token, fetchImpl)
  return (data.items ?? []) as ReleaseGate[]
}

export async function evaluateReleaseGate(
  token: string,
  input: Record<string, unknown>,
  fetchImpl?: typeof fetch,
): Promise<ReleaseGate> {
  return await post('/quality/release-gates/evaluate', token, input, fetchImpl) as unknown as ReleaseGate
}

export async function listScorecards(token: string, fetchImpl?: typeof fetch): Promise<Scorecard[]> {
  const data = await get('/quality/scorecards', token, fetchImpl)
  return (data.items ?? []) as Scorecard[]
}

export async function listTrends(token: string, fetchImpl?: typeof fetch): Promise<Scorecard[]> {
  const data = await get('/quality/trends', token, fetchImpl)
  return (data.items ?? []) as Scorecard[]
}

export async function getReleaseGate(
  token: string,
  id: string,
  fetchImpl?: typeof fetch,
): Promise<ReleaseGate> {
  return await get(`/quality/release-gates/${encodeURIComponent(id)}`, token, fetchImpl) as unknown as ReleaseGate
}

export async function getGateEvidence(
  token: string,
  id: string,
  fetchImpl?: typeof fetch,
): Promise<GateEvidence[]> {
  const data = await get(`/quality/release-gates/${encodeURIComponent(id)}/evidence`, token, fetchImpl)
  return (data.items ?? []) as GateEvidence[]
}

export async function getGateApprovals(
  token: string,
  id: string,
  fetchImpl?: typeof fetch,
): Promise<GateApproval[]> {
  const data = await get(`/quality/release-gates/${encodeURIComponent(id)}/approvals`, token, fetchImpl)
  return (data.items ?? []) as GateApproval[]
}

export async function approveGate(
  token: string,
  id: string,
  reason: string,
  fetchImpl?: typeof fetch,
): Promise<GateApproval> {
  return await post(
    `/quality/release-gates/${encodeURIComponent(id)}/approve`,
    token,
    { reason },
    fetchImpl,
  ) as unknown as GateApproval
}

/* 只读复算 Gate 判决：基于历史证据快照，不读取当前 Policy/Registry；不写回、不改变 Gate 判决。 */
export async function replayGate(
  token: string,
  gateId: string,
  fetchImpl?: typeof fetch,
): Promise<GateReplayResult> {
  return await get(
    `/quality/release-gates/${encodeURIComponent(gateId)}/replay`,
    token,
    fetchImpl,
  )
}

export async function compareEnvironments(
  token: string,
  scopeKey?: string,
  fetchImpl?: typeof fetch,
): Promise<EnvironmentComparison> {
  const path = '/quality/environments/compare'
    + (scopeKey ? `?scope_key=${encodeURIComponent(scopeKey)}` : '')
  return await get(path, token, fetchImpl) as unknown as EnvironmentComparison
}
