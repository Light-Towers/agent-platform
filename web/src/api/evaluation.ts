/* 评测只读 API：列表 / 详情 / 样本 / 分数 / 门禁决策。
 * 路径写绝对路径；凭据头复用 auth.ts 唯一装配点；401 走统一掉态出口。
 */
import { applyCredentialHeaders } from './auth.ts'
import { useSessionStore } from '../stores/session.ts'

export interface EvaluationRun {
  id: string
  tenant_id?: string
  git_commit?: string
  dataset_path?: string
  dataset_sha256?: string
  case_count?: number
  run_status?: string
  gate_decision?: string | null
  profile?: string
  evaluator_version?: string
  agent_version?: string
  dataset_version?: string
  is_baseline?: boolean
  evidence_status?: string
  metadata_snapshot?: string
  created_at?: string
  completed_at?: string | null
}

export interface EvaluationCase {
  id: string
  dataset_item_id?: string
  case_status?: string
  error_code?: string
  trace_id?: string
  trace_url?: string | null
  latency_ms?: number
  output?: string
}

export interface EvaluationScore {
  name: string
  value: number
  metric_version?: string
  persist_status?: string
}

export interface GateResult {
  decision: string
  policy_version?: string
  result_detail?: string
}

export interface CompareResult {
  compare_result_id: string
  baseline_run_id: string
  candidate_run_id: string
  comparable: boolean
  decision: string
  details: Record<string, unknown>
}

export interface CreateEvaluationInput {
  run_id?: string
  profile?: string
  dataset_version?: string
  timeout_minutes?: number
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
  return readResp(await doFetch(path, { headers: headers(token), cache: 'no-store' }), '评测查询')
}

async function post(path: string, token: string, fetchImpl?: typeof fetch): Promise<Record<string, unknown>> {
  const doFetch = fetchImpl ?? globalThis.fetch
  return readResp(await doFetch(path, {
    method: 'POST',
    headers: headers(token),
    cache: 'no-store',
  }), '评测操作')
}

export async function listEvaluations(
  token: string,
  params: { limit?: number; offset?: number; status?: string; keyword?: string } = {},
  fetchImpl?: typeof fetch,
): Promise<EvaluationRun[]> {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== '') query.set(key, String(value))
  })
  const data = await get(`/evaluations?${query.toString()}`, token, fetchImpl)
  return Array.isArray(data.items) ? data.items as EvaluationRun[] : []
}

export async function getEvaluation(token: string, id: string, fetchImpl?: typeof fetch): Promise<EvaluationRun | null> {
  const data = await get(`/evaluations/${encodeURIComponent(id)}`, token, fetchImpl)
  return data.id ? data as unknown as EvaluationRun : null
}

export async function getCases(
  token: string,
  id: string,
  caseStatus?: string,
  fetchImpl?: typeof fetch,
): Promise<EvaluationCase[]> {
  const query = caseStatus ? `?case_status=${encodeURIComponent(caseStatus)}` : ''
  const data = await get(`/evaluations/${encodeURIComponent(id)}/cases${query}`, token, fetchImpl)
  return Array.isArray(data.items) ? data.items as EvaluationCase[] : []
}

export async function getScores(token: string, id: string, fetchImpl?: typeof fetch): Promise<EvaluationScore[]> {
  const data = await get(`/evaluations/${encodeURIComponent(id)}/scores`, token, fetchImpl)
  return Array.isArray(data.items) ? data.items as EvaluationScore[] : []
}

export async function getGate(token: string, id: string, fetchImpl?: typeof fetch): Promise<GateResult | null> {
  const data = await get(`/evaluations/${encodeURIComponent(id)}/gate`, token, fetchImpl)
  return data.decision ? data as unknown as GateResult : null
}

export async function createEvaluation(
  token: string,
  input: CreateEvaluationInput,
  fetchImpl?: typeof fetch,
): Promise<{ run_id: string; status: string }> {
  const doFetch = fetchImpl ?? globalThis.fetch
  const h = headers(token)
  h.set('Content-Type', 'application/json')
  const data = await readResp(await doFetch('/evaluations', {
    method: 'POST',
    headers: h,
    body: JSON.stringify(input),
    cache: 'no-store',
  }), '创建评测')
  return data as unknown as { run_id: string; status: string }
}

export async function compareEvaluations(
  token: string,
  baseline: string,
  candidate: string,
  fetchImpl?: typeof fetch,
): Promise<CompareResult> {
  const doFetch = fetchImpl ?? globalThis.fetch
  const h = headers(token)
  h.set('Content-Type', 'application/json')
  const data = await readResp(await doFetch('/evaluations/compare', {
    method: 'POST',
    headers: h,
    body: JSON.stringify({ baseline, candidate }),
    cache: 'no-store',
  }), '评测对比')
  return data as unknown as CompareResult
}

export async function setBaseline(
  token: string,
  id: string,
  fetchImpl?: typeof fetch,
): Promise<void> {
  await post(`/evaluations/${encodeURIComponent(id)}/baseline`, token, fetchImpl)
}

export async function cancelEvaluation(
  token: string,
  id: string,
  fetchImpl?: typeof fetch,
): Promise<void> {
  await post(`/evaluations/${encodeURIComponent(id)}/cancel`, token, fetchImpl)
}
