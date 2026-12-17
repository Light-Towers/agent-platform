/* ============================================================================
 * tasks.ts — 任务过程回放客户端（agent_server/api/task_router.py，migration 034）
 *
 * 任务级可观测性的读面：每次 /query 调用 = 一个任务（request_id 即 X-Trace-Id），
 * 事件时间线与依据列表由服务端持久化，这里负责两个端点：
 *   · GET /tasks?session_id=…            某会话的任务列表（历史气泡「查看过程」的数据源）
 *   · GET /tasks/{task_id}/observability 任务 + 事件 + 依据一次拿齐（回放重建用）
 * 凭据头复用 auth.ts 的 applyCredentialHeaders（全仓唯一装配点）；401 掉态由调用方
 * 经 onUnauthorized 回调注入 —— 本件不 import store，避免 session.ts ↔ tasks.ts 环。
 * 权限：服务端 require_feature("observability.view")（仅 admin）——403 是真实判据，
 * 前端把它显示为空态而不是隐藏按钮以外的伪造数据。
 * 路径写绝对路径（页面挂 /ui/，相对会被拼成 /ui/tasks，后端无此路由）。
 * ==========================================================================*/
import { applyCredentialHeaders } from './auth.ts'

export interface TaskRunInfo {
  request_id: string
  thread_id: string
  session_id: string
  status: string
  question_preview: string
  answer_preview: string
  error: string
  started_at?: string | null
  finished_at?: string | null
}

/** 事件记录：payload 是服务端下发过的 SSE 帧原样（回放重喂 applyFrame 重建快照）。 */
export interface TaskEventRecord {
  seq: number
  event: string
  payload: Record<string, unknown>
  created_at?: string | null
}

export interface TaskEvidenceRecord {
  seq: number
  node: string
  count: number
  preview: string
  created_at?: string | null
}

/** 四支显式结果：ok / forbidden(403) / missing(404) / failed(网络或 5xx)。
 *  刻意不用 throw 表达权限与缺失——那是「空态要区分」的判据，不能折叠成一个 Error。 */
export type TaskObservabilityResult =
  | {
      kind: 'ok'
      task: TaskRunInfo
      events: readonly TaskEventRecord[]
      evidence: readonly TaskEvidenceRecord[]
    }
  | { kind: 'forbidden' }
  | { kind: 'missing' }
  | { kind: 'failed'; message: string }

function headers(token: string): Headers {
  const h = new Headers()
  applyCredentialHeaders(h, { token })
  return h
}

/** 会话任务列表；失败抛错（调用方决定降级——任务列表是增强，不打断对话主链路）。 */
export async function listSessionTasks(
  token: string, sessionId: string, fetchImpl?: typeof fetch,
  onUnauthorized?: () => void,
): Promise<TaskRunInfo[]> {
  const doFetch = fetchImpl ?? globalThis.fetch
  const resp = await doFetch(`/tasks?session_id=${encodeURIComponent(sessionId)}`, {
    method: 'GET', headers: headers(token), cache: 'no-store',
  })
  if (resp.status === 401) {
    onUnauthorized?.()
    throw new Error('任务列表查询失败：登录令牌已过期，请重新登录后再试')
  }
  const text = await resp.text().catch(() => '')
  if (!resp.ok) throw new Error(`任务列表查询失败：HTTP ${resp.status} ${text.slice(0, 200)}`)
  try {
    const data = JSON.parse(text) as { tasks?: unknown }
    return Array.isArray(data.tasks) ? data.tasks as TaskRunInfo[] : []
  } catch {
    return []
  }
}

/** 任务过程回放数据（task + events + evidence）；四支结果见 TaskObservabilityResult。 */
export async function fetchTaskObservability(
  token: string, taskId: string, fetchImpl?: typeof fetch,
  onUnauthorized?: () => void,
): Promise<TaskObservabilityResult> {
  const doFetch = fetchImpl ?? globalThis.fetch
  let resp: Response
  try {
    resp = await doFetch(`/tasks/${encodeURIComponent(taskId)}/observability`, {
      method: 'GET', headers: headers(token), cache: 'no-store',
    })
  } catch (err) {
    return { kind: 'failed', message: `任务过程回放请求未能发出：${String(err)}` }
  }
  if (resp.status === 401) {
    onUnauthorized?.()
    return { kind: 'failed', message: '登录令牌已过期，请重新登录后再试' }
  }
  if (resp.status === 403) return { kind: 'forbidden' }
  if (resp.status === 404) return { kind: 'missing' }
  const text = await resp.text().catch(() => '')
  if (!resp.ok) return { kind: 'failed', message: `任务过程回放失败：HTTP ${resp.status} ${text.slice(0, 200)}` }
  try {
    const data = JSON.parse(text) as {
      task?: TaskRunInfo
      events?: TaskEventRecord[]
      evidence?: TaskEvidenceRecord[]
    }
    if (!data.task) return { kind: 'missing' }
    return {
      kind: 'ok',
      task: data.task,
      events: Array.isArray(data.events) ? data.events : [],
      evidence: Array.isArray(data.evidence) ? data.evidence : [],
    }
  } catch {
    return { kind: 'failed', message: '任务过程回放失败：服务端返回了无法解析的报文' }
  }
}
