/* P2 质量治理 API：Release Gate / Scorecard / 趋势。 */
import { applyCredentialHeaders } from './auth.ts'
import { useSessionStore } from '../stores/session.ts'

export interface ReleaseGate {
  id: string
  release_id?: string
  candidate_run_id?: string
  baseline_run_id?: string
  compare_result_id?: string
  profile?: string
  environment?: string
  decision?: string
  reasons?: string[]
  created_at?: string
  decided_at?: string | null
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
