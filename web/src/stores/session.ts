/* ============================================================================
 * session.ts — 对话页的会话状态（工单件 §9.3 登记的 `src/stores/session.ts`）
 *
 * ⚠ **形态：模块级 composable，不是 Pinia。** 工单件 §9.3 那行原写「Pinia：对话态与事件
 *   时间线」，本批按**最终实现效果**改判为就地 composable，理由三条，都不是"少装一个包"：
 *   ① PR-2 的可变对象只有一个：`streamQuery` 每帧返回的**不可变快照**。没有跨组件写、
 *      没有派生状态图、没有 action 日志 —— Pinia 的三项收益在这里都不兑现。
 *   ② PR-4（灯阵页）按形态订正是**独立 HTML 入口**，跨文档本来就不共享内存状态，
 *      "全局 store 让两个页面共享一份状态"这一条主要收益在这个应用形态里落不了地。
 *   ③ 可测性持平甚至更好：本件的导出可以直接被 `web/scripts/verify-sse.mjs` 在 Node 里
 *      驱动（实测 Node 能 import `vue` 的 ref/computed），而 Pinia 还要 `createPinia` +
 *      `setActivePinia` 的仪式才能拿到同一个 instance。
 *   代价与义务：这是**模块级单例**，同一份状态不能被实例化两次 —— 与 Pinia 同一条限制，
 *   所以它没有因此多丢什么；工单件 §9.3 那行已随批订正。**复审触发条件**：出现第二个
 *   需要跨页/跨组件共享的可变状态（或需要 devtools 时间旅行）时，本件换 Pinia 是正解。
 *
 * 三条纪律的落点：
 *   · 唯一凭据是登录令牌，**不写 localStorage**（工单件 §2.3）。本模块自己一个存储 API
 *     都不调：令牌的存取全部代理给 `api/auth.ts`（那里是白名单件）。全仓 `web/src/**`
 *     的存储写者只有两件：`theme.ts`（`ap.ui.theme`，非凭据）与 `auth.ts`（`ap.auth.token`，
 *     sessionStorage）—— 这条由 `check-events.mjs` 的凭据齿双向校，不靠自觉。
 *     静态 X-API-Key 通道已退役，本模块不再有密钥 ref。
 *   · banner **跨轮累积**：一次 `streamQuery` 只可能命中四条错误分支里的一条（HTTP 早退
 *     或流内，见 sse.ts），所以单轮屏上最多只出现一支 ⇒ A8「四条分支文案互异」要能在
 *     同一屏上对比，只能靠累积。上限 8，超出丢最旧并**如实报折叠条数**（不静默丢）。
 *   · `streamQuery` 仍会抛的那一条（令牌含非 ASCII）在这里接住 —— A2 的"不白屏"要求
 *     页面最后一道有 catch，而不是让它冒到渲染之外。
 *
 * PR-2b 在本模块加的是**登录态机**（三值：`anonymous / checking / authenticated`）。
 * 三条不是显然的取舍，各自写在这里以免后人当手滑改掉：
 *   ① `ask()` 不加「已登录」前置判断。闸门在服务端（`verify_api_key` / `IdentityMiddleware`），
 *      前端这一层的可见性是 UX 而不是安全边界；给 `ask()` 加闸门的唯一效果是让行为件
 *      `verify-sse.mjs` §H 先伪造一个登录态，那不减风险只增耦合。
 *   ② 401 才掉登录态，403 不掉。后者是「已识别但无权」，把令牌清了等于因权限问题把人登出。
 *   ③ 刷新后的登录态靠 `/auth/me` 回读确认（不是解本地令牌自报身份），且 5xx/网络失败
 *      不等于「未登录」——那一支必须与 401 分开，否则登录面未启用（503）时界面会永久卡在登录页。
 *
 * G1（角色显隐）在本模块加的是**服务端断言的角色/能力集**（任务书 §四.2，2026-11-12 批 1）：
 *   · `authRoleRef`/`authFeaturesRef` 的值**只**来自登录响应（角色码）与 `/auth/me` 回读
 *     （码+集），本模块不写任何存储 —— 能力集跟着令牌的每一次确认重新断言，登出即清空；
 *     客户端持久化它会出现「改了角色、旧页面上还有旧能力」的幽灵窗口（N3 那条「下次登录
 *     生效」的客户端面就落在这里：旧令牌不解绑，新能力不出现）。
 *   · 组件一律经 `hasFeature(code)` 读显隐，不直接摸 `authFeatures.value`：问法只有一个
 *     实现位，前端只是把服务端断言过的集合转成布尔读法（渲染映射，不是权限判定）。
 *   · 首登后的能力集靠 `backfillIdentityAfterLogin()` 异步补齐（登录响应只带码不带集），
 *     理由三条都写在那个函数头上。
 * ==========================================================================*/
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  clearStoredToken,
  fetchAuthenticatedIdentity,
  loginWith,
  logoutRequest,
  readStoredToken,
  registerAndSignIn,
  storeToken,
  type AuthMode,
  type Credentials,
} from '../api/auth.ts'
import { announceToken, onSharedToken, requestToken } from '../api/tabSync.ts'
import { fetchTaskObservability, type TaskRunInfo } from '../api/tasks.ts'
import { streamQuery, type StreamQueryOptions } from '../api/sse.ts'
import { applyFrame, initialState, pushBanner, type StreamSnapshot, type Terminal, type TimelineEntry } from './sseReducer.ts'

/** 终态三值的类型从本件再转一次：组件读的是本件的 `terminal`，不该为了拿一个类型
 *  而去 import 传输层（那条边会把 PR-2 的组件绑回 sse.ts 的形状上）。同一条理由也适用于
 *  登录面两态的名：LoginView 只从会话层取类型，将来凭据面换形状时只改本件一处。 */

export type { Terminal }
export type { AuthMode, Credentials }
export type AuthState = 'anonymous' | 'checking' | 'authenticated'

export const useSessionStore = defineStore('session', () => {

/** R5a：「停止生成」只中止本标签的在途 fetch，不碰服务端状态与已落快照。 */
let activeController: AbortController | null = null

/** 空态里那个示例问题按钮填进去的句子。刻意不是问数专属文案（与 poc.html 同一条理由）。 */
const EXAMPLE_QUESTION = '这个平台能帮我查什么？'

const question = ref('')
const streaming = ref(false)
/** 本轮已发起过（区分"空态引导"与"跑完了但答案是空的"两种屏上形态）。 */
const ranOnce = ref(false)
/** 知识范围（plan-knowledge-base-model 步骤 4）：''=全部知识库；非空=只在
 *  该 knowledge_id 内收窄 rag 召回。与 `question` 同级的**一次性输入**：不落存储、
 *  登出不清（它不是凭据，只是检索偏好）。可写导出的理由同 `question`：
 *  选择器的 v-model 目标必须可写。 */
const knowledgeScope = ref('')
/** 会话传图（plan-image-qa-fullstack）：本轮待发送的图片 ref，ask() 后清空。 */
const pendingImages = ref<string[]>([])
/** 本轮待发送的文档附件（chat-files 不透明 ref + 展示元数据），ask() 后清空。 */
const pendingFiles = ref<{ ref: string; name: string; mime: string }[]>([])
const snap = ref<StreamSnapshot>(initialState())
const bannerList = ref<string[]>([])
const foldedCount = ref(0)

/* ---- 任务级可观测性（回放态）----
 * 实时轮的数据住在 `snap`（易失：ask 开头/resetRound 即清）；历史任务的过程住在
 * 服务端（migration 034：task_runs/task_events/task_evidence）。`replay` 非 null =
 * 正在查看历史任务，两个过程面板（EvidenceList/Timeline）的数据源由 display* computed
 * 切到 `replay.snap`。回放重建**不走第二套渲染逻辑**：把服务端落库的帧 payload 逐帧
 * 重喂给与实时同一条 `applyFrame` 归约器——依据进表门（count>0 且 preview 非空）与
 * 时间线形状因此与实时完全一致，不存在"回放另拼一份文案"的实现漂移。 */
interface ReplayState {
  task: TaskRunInfo
  snap: StreamSnapshot
  loading: boolean
  error: '' | 'forbidden' | 'missing' | 'failed'
}
const replay = ref<ReplayState | null>(null)

/* ---- 登录态（PR-2b）----
 * `authToken` 是内存位（页面每次读都从这一份走），`sessionStorage` 只是「刷新后还能捡回来」
 * 的副本；两者不同步时以内存为准（`dropSession` 同时清两处，所以漂不了）。 */
const authState = ref<AuthState>(readStoredToken() !== '' ? 'checking' : 'anonymous')
const authToken = ref(readStoredToken())
const authTenant = ref('')
const authUser = ref('')
/** G1：服务端断言的角色码与能力集（读法与三条纪律见文件头；**不落存储**，登出即清）。 */
const authRoleRef = ref('')
const authFeaturesRef = ref<readonly string[]>([])
const authBusy = ref(false)
/** 登录面最近一次需要给人读的句（与 `bannerList` 分开：那些是对话本轮的事实，这一格是入口面的状态）。
 *  本件只到 `authNoticeText` 为止，给组件读的是下面那个 computed（与 `bannerList`/`banners` 同一对形状）。 */
const authNoticeText = ref('')
/** 同页两态（登录 / 创建账号）。默认落在**登录**上：登录页的主任务就是登录，
 *  创建账号降级为表单下方的次要入口；仍保留 409→登录态的自动补发（见 `submitCredentials`）。 */
const authMode = ref<AuthMode>('login')

/** 本轮已经晋升到 banner 的时间线条数。时间线在一轮内只追加，所以一个下标就够。 */
let promoted = 0

/** 一条时间线行是否该同时进顶部 banner（= 两个 describe* 收敛点的返回值所在）。 */
function isDiagnostic(row: TimelineEntry): boolean {
  return row.kind === 'transport' || row.event === 'error'
}

function pushBannerLocal(text: string): void {
  const next = pushBanner({ banners: bannerList.value, folded: foldedCount.value }, text)
  bannerList.value = [...next.banners]
  foldedCount.value = next.folded
}

/**
 * 把这一帧里**新增**的诊断行晋升进 banner。
 * 为什么要晋升而不是让 banner 直接读时间线：窄栏下时间线折叠成计数徽标（视觉件 §2.1），
 * 折叠时错误文案就在里面读不到了 —— 而 error 态的硬约束是「不许白屏」（§3）。
 */
function promote(s: StreamSnapshot): void {
  for (let i = promoted; i < s.timeline.length; i++) {
    const row = s.timeline[i]
    if (row !== undefined && isDiagnostic(row)) pushBannerLocal(row.text)
  }
  promoted = s.timeline.length
}

/* ---- 只读视图（组件只读这些，不各自维护流状态） ---- */
/* 除了 `question`（v-model 目标必须可写），其余一律走 computed 导出：
 * 模块级 composable 没有 store 实例那层封装，直接把 `ref` 递出去 = 外面能写它。
 * `busy` 只能由 `ask()` 的开/关改，`banners` 只能由 `promote()`/`clearBanners()` 改 ——
 * 这条边界靠类型挡住，不靠注释约定。 */
const timeline = computed<readonly TimelineEntry[]>(() => snap.value.timeline)
const evidence = computed(() => snap.value.evidence)
const richAnswer = computed(() => snap.value.rich)
const answerText = computed(() => snap.value.answer)
const terminal = computed(() => snap.value.terminal)
const threadId = computed(() => snap.value.threadId)
const requestId = computed(() => snap.value.requestId)
const eventCount = computed(() => snap.value.timeline.length)
const busy = computed(() => streaming.value)
const hasRound = computed(() => ranOnce.value)
const banners = computed<readonly string[]>(() => bannerList.value)
const dropped = computed(() => foldedCount.value)

/* ---- 回放态的只读视图（两个过程面板读 display*，不各自判源）----
 * 回放态显示历史任务快照，实时态显示本轮 snap——组件只认 display*，数据源切换只在此一处。 */
const isReplaying = computed(() => replay.value !== null)
const replayTask = computed<TaskRunInfo | null>(() => replay.value?.task ?? null)
const replayLoading = computed(() => replay.value?.loading === true)
const replayError = computed(() => replay.value?.error ?? '')
/** 回放态下面板的状态行文案（loading/无权/无留存/失败四支单一实现，两组件共用）。 */
const replayNote = computed(() => {
  const state = replay.value
  if (state === null) return ''
  if (state.loading) return '正在加载该任务的过程…'
  switch (state.error) {
    case 'forbidden':
      return '当前账号无权查看该任务的过程（查看过程仅管理员）。'
    case 'missing':
      return '该任务没有留存过程数据（可能产生于本能力上线前，或服务端未记录到帧）。'
    case 'failed':
      return '任务过程回放加载失败，请稍后重试。'
    default:
      return ''
  }
})
const displayTimeline = computed<readonly TimelineEntry[]>(() =>
  replay.value ? replay.value.snap.timeline : snap.value.timeline)
const displayEvidence = computed(() =>
  replay.value ? replay.value.snap.evidence : snap.value.evidence)
const displayTerminal = computed<Terminal>(() => {
  if (replay.value === null) return snap.value.terminal
  const status = replay.value.task.status
  if (status === 'completed') return 'completed'
  if (status === 'failed' || status === 'rejected' || status === 'cancelled') return 'failed'
  return 'open'  // running/未知：按未完成渲染，不猜终态
})
const displayRequestId = computed(() =>
  replay.value ? replay.value.task.request_id : snap.value.requestId)
const displayEventCount = computed(() => displayTimeline.value.length)
const displayEvidenceCount = computed(() => displayEvidence.value.length)

/** 提交按钮的可用性。只看两态：正在流、输入为空。 */
const canSubmit = computed(() => !streaming.value && question.value.trim() !== '')

/**
 * 「等待 done…」那句（视觉件 §3 loading 形态）。判据只看 `done`（A7），
 * spinner 不是完成信号 —— 所以这里不能用 `terminal === 'completed'` 之外的任何猜测。
 */
const waiting = computed(() => streaming.value)

/**
 * 请求号那一行。有就报原文，**没有就明说没有**：`describeStreamError` 的文案引导向
 * 「本页的 request_id」，而流内错误帧所在的响应头里本来就没有 `X-Trace-Id`（200 已发），
 * 这时给一个空占位比给一句指不到东西的引导诚实。
 */
const traceNote = computed(() =>
  snap.value.requestId === ''
    ? '本次响应未带请求号（流内 error 帧不含诊断细节）⇒ 需服务端按时间窗查日志'
    : `本次请求号 ${snap.value.requestId}`)

/* ---- 登录面的只读视图 ---- */
/** 对话界面是否可见。`checking` 也算不可见：那一瞬给屏上的是「正在确认」而不是一个空对话框。 */
const canChat = computed(() => authState.value === 'authenticated')
const loggedIn = computed(() => authState.value === 'authenticated')
const authPending = computed(() => authBusy.value || authState.value === 'checking')
/** 登录面那句给人读的提示（只读：本模块里能写它的是 `dropSession`/`submitCredentials`/`resumeSession`）。 */
const authNotice = computed(() => authNoticeText.value)
/** 手里还有没有令牌（登录页拿它决定要不要给「重试确认登录态」那一枚按钮）。 */
const hasStoredToken = computed(() => authToken.value !== '')

/**
 * 页眉身份那一行。三种读法各自一句，因为「未确认」与「未登录」是两件不同的事
 * —— 把它们合并成一句「未登录」就是把 503 读成了凭据问题（文件头③）。
 * 已登录那句里写的是**服务端 `/auth/me` 回读到的值**，不是本地令牌解出来的 claim。
 */
const identityNote = computed(() => {
  switch (authState.value) {
    case 'authenticated':
      return `已登录：${authTenant.value} / ${authUser.value} · 角色 ${authRoleRef.value}（身份由服务端断言回读）`
    case 'checking':
      return '正在向后端确认登录态…'
    default:
      return '未登录'
  }
})

/* ---- G1：角色显隐的只读视图（任务书 §四.2）---- */
/** 服务端断言的角色码（只读；本模块外不得写它，与上面那组只读 computed 同一条边界）。 */
const authRole = computed(() => authRoleRef.value)
/** 服务端断言的能力集（只读）。空集 = 本会话没有任何管理向能力 ⇒ 管理面入口全隐。 */
const authFeatures = computed<readonly string[]>(() => authFeaturesRef.value)

/**
 * 「这条能力码我有没有」的单一问法。组件一律经它做显隐判断，不散写
 * `authFeatures.value.includes(...)`：问法只有一个实现位，改判据形状时只动这里。
 * 这只是**渲染映射**不是权限判定 —— 判定（谁有什么码）在服务端 /auth/me。
 */
function hasFeature(code: string): boolean {
  return authFeaturesRef.value.includes(code)
}

/* ---- 动作 ---- */
/**
 * 发一问。`fetchImpl` 是测试注入位（`verify-sse.mjs` §G 靠它喂假流，不发网络）。
 * 返回值不外露 Promise 语义：调用方 `void ask()` 即可，状态全在导出视图里。
 */
async function ask(fetchImpl?: typeof fetch, sessionId?: string): Promise<void> {
  const q = question.value.trim()
  if (q === '' || streaming.value) return
  streaming.value = true
  ranOnce.value = true
  snap.value = initialState()
  promoted = 0
  // 回放态提交新问题：display* 立刻切回本轮 snap，流式期间过程面板不再指向旧任务。
  replay.value = null
  // `fetchImpl` 只能**条件展开**（与 `sse.ts` 里 `signal` 那一条同因，但形状不同）：
  //   ① `exactOptionalPropertyTypes` 下 `T | undefined` 摊进可选属性会当场红（可选≠可写 undefined）；
  //   ② `StreamQueryOptions` 的字段是 `readonly`，也不能先建对象再赋值。
  // ⇒ 写在这里的不是“两个属性”，是“只在不缺时才给那个属性”这一件事的两种写法之一。
  activeController = new AbortController()
  const opts: StreamQueryOptions = {
    query: q,
    token: authToken.value,
    signal: activeController.signal,
    onUpdate: onTick,
    ...(fetchImpl !== undefined ? { fetchImpl } : {}),
    ...(sessionId !== undefined && sessionId !== '' ? { sessionId } : {}),
    ...(knowledgeScope.value !== '' ? { knowledgeId: knowledgeScope.value } : {}),
    ...(pendingImages.value.length > 0 ? { images: [...pendingImages.value] } : {}),
    ...(pendingFiles.value.length > 0 ? { files: pendingFiles.value.map((f) => ({ ...f })) } : {}),
  }
  try {
    const final = await streamQuery(opts)
    snap.value = final
    promote(final)
    // A8 的「401 跳回登录页」就落在这四行。两个条件都是必要的：
    //   · 只看 401 会把未登录档也登出，而那一档本来就没有登录态可登；
    //   · 只看「令牌过期」会把 403（已识别但无权）也当过期，结果是权限问题把人踢下页面。
    if (final.httpStatus === 401) handleSessionExpired()
  } catch (err) {
    // 只有一条「令牌含非 ASCII」会走到这里（sse.ts 明写它是发出前的前置校验）。
    // 这句必须在屏上，不能只进 console：它就是这一轮的失败原因（A2 不白屏 / A4 可读）。
    const text = err instanceof Error ? err.message : String(err)
    pushBannerLocal(text)
    snap.value = { ...snap.value, terminal: 'failed' }
  } finally {
    activeController = null
    streaming.value = false
    pendingImages.value = []  // 图片是一次性的，发完即清（避免下一轮误带）
    pendingFiles.value = []
  }
}

/** R5a：中止在途问答；终态由 streamQuery 的 catch 折成一条 transport 行（failed）。 */
function abortCurrent(): void {
  activeController?.abort()
  activeController = null
}

function onTick(s: StreamSnapshot): void {
  snap.value = s
  promote(s)
}

/** 顶部提示区只清提示，**不动时间线**：事件行是本轮事实的记录，提示是给人的提醒。 */
function clearBanners(): void {
  bannerList.value = []
  foldedCount.value = 0
}

/** 切换会话时清掉本轮快照：那轮对话已从服务端 /history 回填成消息，本轮气泡不能再挂着
 *  造成重复显示。只重置"本轮"三态（答案/事件/徽标+hasRound），不动登录态、提示、问题输入。 */
function resetRound(): void {
  snap.value = initialState()
  ranOnce.value = false
  promoted = 0
  // 任务回放是服务端证据的面：切换会话必须回到实时态，不能把上一会话的任务过程带走。
  replay.value = null
}

/* ---- 任务过程回放动作 ---- */

/** 打开一个历史任务的过程回放：拉服务端落库帧，逐帧重喂 applyFrame 重建快照。 */
async function openTaskReplay(taskId: string, fetchImpl?: typeof fetch): Promise<void> {
  if (taskId === '') return
  const emptyTask: TaskRunInfo = {
    request_id: taskId, thread_id: '', session_id: '', status: '',
    question_preview: '', answer_preview: '', error: '',
    started_at: null, finished_at: null,
  }
  replay.value = { task: emptyTask, snap: initialState(), loading: true, error: '' }
  const result = await fetchTaskObservability(authToken.value, taskId, fetchImpl, handleSessionExpired)
  // 回放途中人可能已切走（再次点击/关闭）：只有仍是本任务时才落值，防旧响应盖新视图。
  if (replay.value === null || replay.value.task.request_id !== taskId) return
  if (result.kind === 'ok') {
    let rebuilt = initialState()
    rebuilt = { ...rebuilt, requestId: result.task.request_id, threadId: result.task.thread_id }
    for (const ev of result.events) {
      rebuilt = applyFrame(rebuilt, ev.event, JSON.stringify(ev.payload))
    }
    replay.value = { task: result.task, snap: rebuilt, loading: false, error: '' }
    return
  }
  const task = replay.value.task
  const error = result.kind === 'failed' ? 'failed' : result.kind
  const message = result.kind === 'failed'
    ? result.message
    : result.kind === 'forbidden'
      ? '无权查看该任务的过程（需要观测权限）'
      : '该任务不存在或已被清理'
  replay.value = {
    task: { ...task, error: message },
    snap: initialState(),
    loading: false,
    error,
  }
}

/** 关闭回放：面板数据源切回实时本轮快照。 */
function closeTaskReplay(): void {
  replay.value = null
}

/** 空态那个示例按钮：只填输入框，不直接发请求 —— 发不发由人按提交决定。 */
function useExample(): void {
  question.value = EXAMPLE_QUESTION
}

/* ---- 登录面动作 ---- */

/**
 * 登录/注册成功后的**异步**能力回读（G1 的首登补齐）。登录响应只带角色码不带 features 集
 * （auth_router.py 的 TokenResponse 自陈），而显隐判据是 features ⇒ 成功后补一发 `/auth/me`。
 * 三个不显然的写法，各有一条理由：
 *  ① **fire-and-forget，不 await**：把登录往返再拉长一程，会把「点了提交但屏上不动」拉得更久
 *     （文件头③那顾虑在这里同源）；能力晚到几百毫秒只影响管理面入口出现的时机，
 *     聊天主链路一毫秒都不等它。
 *  ② **不走 fetchImpl 注入位**：行为件 verify-sse.mjs §I 按「一次提交该发几发」钉死了假后端
 *     的调用计数与路径序列，回读混进注入位会把发数断言变成时序竞态。全局 fetch 在 Node
 *     （行为件运行处）对相对路径确定性失败 ⇒ 探针返回 unreachable ⇒ 下面那个分支不改任何
 *     状态 —— 行为件读到的仍是纯登录往返，发数断言不破。
 *  ③ **只在仍处于 authenticated 态时落值**：回读在途时人可能已登出，过期探针
 *     的值不得盖在新的会话态上。
 */
function backfillIdentityAfterLogin(): void {
  void (async () => {
    const probe = await fetchAuthenticatedIdentity()
    if (probe.kind !== 'asserted' || authState.value !== 'authenticated') return
    authTenant.value = probe.tenantId
    authUser.value = probe.userId
    authRoleRef.value = probe.role
    authFeaturesRef.value = probe.features
  })()
}

/**
 * 丢掉登录态的唯一出口。内存与 storage 同时清（只清一个就会出现「屏上说未登录、
 * 刷新又回到 checking」那一种自相矛盾）。为什么不兼清对话内容：那些是已经发生的读数，
 * 登出不抹除历史；而登录页不渲时间线，它们在下一轮 `ask()` 开头就被 `initialState()` 掉了。
 */
function dropSession(notice: string): void {
  clearStoredToken()
  authToken.value = ''
  authTenant.value = ''
  authUser.value = ''
  authRoleRef.value = ''
  authFeaturesRef.value = []
  authState.value = 'anonymous'
  authNoticeText.value = notice
  // 跨登录态清掉本轮实时快照与输入：换账号后 canChat=true 直接渲染 ChatView，
  // 残留的 snap 会把上一人的回答/依据/终态/徽标带给下一个人（replay 同理）。
  // 不清 chatHistory：那是已发生的读数，登出不抹除历史。
  resetRound()
  question.value = ''
}

/**
 * 任何 API 的 401 都走这里：**清令牌 + 屏上给可行动提示**（2026-11-16 加）。
 * 起因：401 掉登录态原来只在 `ask()` 的 SSE 路径里；`/kb/*`、`/datasources` 等
 * 独立 fetch 拿到 401 时只把服务端报文甩到屏上（`IDENTITY_TOKEN_INVALID` +
 * `Signature has expired`），用户既不知道会话已失效、也不知道下一步该做什么。
 *
 * ⚠ 只在仍处于 authenticated 时才掉态：未登录档本来就没有会话可清，
 *   而登录页上的 401（口令错）已由 `submitCredentials` 自己处理，不能在这里二次掉。
 * ⚠ 只处理 401，**不处理 403**：后者是"已识别但无权"，清令牌等于因权限问题把人登出。
 */
function handleSessionExpired(): void {
  if (authState.value !== 'authenticated') return
  dropSession('登录令牌已被服务端拒绝（过期或换钥），请重新登录')
}

/**
 * 提交登录或建号。返回布尔只给控件用（屏上成败以 `loggedIn` / `authNotice` 为准，
 * 不靠调用方自己再推一次）。
 *
 * **一次提交把用户原话那两句走完**（「如果没有用户就创建用户，如果有账号直接登录就行」）：
 * 建号态撞上 409（= 这个登录名已经有人）⇒ 本函数**当场**用同一份凭据改走登录，
 * 不再要人点第二次。2026-11-05 由「只切态、等人工再按」改判为「切态 + 自动补一发」，
 * 拍板与四条边界记在方案 §8 第五项。
 *
 * 三条边界，都是这条链能不能自动的前提，别当保守读：
 *   ① 只有 **409** 触发自动补发。其余状态码一律原样报给人：403 是「本部署未开放注册」，
 *      自动改走登录会把一条真实的配置读数读成「登录失败」；503 是没挂签名密钥，重试也一样红。
 *   ② 自动补发只朝**登录**方向走。反方向（登录 401 ⇒ 去建号）永远不做：后端明写不分
 *      「账号不存在」与「口令错」（A3，不泄露账号存在性），客户端手里根本没有「该建号」
 *      这个信息，自动切过去等于在前端重建一个存在性 oracle，症状是口令打错就静默多出一个人。
 *   ③ 补发失败时屏上落的是**第二发**的服务端文案（那句「登录名或口令不对」比「已被占用」
 *      更可行动），不拼第三份文案 —— 纪律②（`api/auth.ts` 文件头）：上屏的话只来自服务端信封。
 */
async function submitCredentials(input: Credentials, fetchImpl?: typeof fetch): Promise<boolean> {
  if (authBusy.value) return false
  authBusy.value = true
  authNoticeText.value = ''
  try {
    /* 意图要**在第一发之前**存下来，不能回头再读 `authMode.value`：那两枚切态按钮没被
     * `authBusy` 拦住（它们改的是 UX 态、不是凭据态），在途那一瞬人完全可以点一下。
     * 读当时值会把「建号撞 409」错判成「人自己切去了登录」，而那两条该走的发数不同。 */
    const startedAs = authMode.value
    let result = startedAs === 'register'
      ? await registerAndSignIn(input, fetchImpl)
      : await loginWith(input, fetchImpl)
    if (!result.ok) {
      if (startedAs !== 'register' || result.failure.status !== 409) {
        authNoticeText.value = result.failure.text
        return false
      }
      /* 边界①：只有 409 能走到这里。切态在先、补发在后，所以两件事各自成立：屏上的两态
       * 停在「登录」（人看到的与刚发生的请求一致），而登录那一发就紧跟着同一份凭据。 */
      authMode.value = 'login'
      result = await loginWith(input, fetchImpl)
      if (!result.ok) {
        authNoticeText.value = result.failure.text
        return false
      }
    }
    // 登录/注册成功后的身份直接取响应里那几个服务端给出的字段（不走 /auth/me：那一次往返
    // 已经在刷新路径上了，首登再花一次只会把「点了提交但屏上不动」拉长）。G1 的 features
    // 是唯一例外 —— 登录响应**不带集**，所以它由下面的异步回读补齐，不再阻塞提交那一发。
    authToken.value = result.session.token
    announceToken(result.session.token) // D-6：登录成功后同步给其它标签
    authTenant.value = result.session.tenantId
    authUser.value = result.session.userId
    authRoleRef.value = result.session.role
    authFeaturesRef.value = result.session.features
    authState.value = 'authenticated'
    authNoticeText.value = ''
    // 登录成功 = 新会话开始 ⇒ 清掉**上一会话**残留的提示。
    // banner 累积的设计目的是「一轮提问内的多条错误要在同一屏可对比」（App.vue 那句
    // 「跨轮累积」说的是轮次之间），跨**登录态**保留就越界了。
    // 症状（2026-11-16 用户实测）：登出后再登录，顶栏已显示登录身份，页面顶部却还挂着
    // 「已退出：登出请求 HTTP 200…」——两句话互相矛盾，且只有手点「清除提示」才会消失。
    // ⚠ 只清 banner，不动时间线（那是已经发生的读数，见 clearBanners 的注释）。
    clearBanners()
    backfillIdentityAfterLogin()
    return true
  } finally {
    authBusy.value = false
  }
}

/**
 * D-6：收到老标签共享的令牌后，走与刷新路径同一条 /auth/me 回读链确认，
 * 成功才落本标签的 sessionStorage（档位不变）；失败清掉，不把“共享来的”读成已登录。
 */
async function adoptSharedToken(token: string): Promise<void> {
  if (readStoredToken() !== '' || authState.value === 'authenticated') return
  authToken.value = token
  authState.value = 'checking'
  const probe = await fetchAuthenticatedIdentity()
  if (probe.kind === 'asserted') {
    storeToken(token)
    authTenant.value = probe.tenantId
    authUser.value = probe.userId
    authRoleRef.value = probe.role
    authFeaturesRef.value = probe.features
    authState.value = 'authenticated'
    authNoticeText.value = ''
    clearBanners()
    return
  }
  dropSession(probe.kind === 'expired'
    ? probe.text
    : '跨标签共享的令牌未通过服务端确认，请在本标签重新登录')
}

onSharedToken((token) => { void adoptSharedToken(token) })

/**
 * 刷新后确认可用的登录态（A8「刷新仍在登录」那一格的实物）。
 * 本件**不在模块加载时自发请求**：那样的话 `verify-sse.mjs` 在 Node 里 import 会话层就会
 * 当场发一个 fetch（能力声明变成隐形副作用）。调用人是 `App.vue` 的挂载点。
 * 无令牌时早退，不花一次往返去问「我登录了谁」。
 */
async function resumeSession(fetchImpl?: typeof fetch): Promise<void> {
  const token = readStoredToken()
  if (token === '') {
    // D-6：新标签没令牌时问仍开着的老标签要一份；在收到 share 前仍按未登录渲染。
    requestToken()
    authState.value = 'anonymous'
    return
  }
  authToken.value = token
  authState.value = 'checking'
  const probe = await fetchAuthenticatedIdentity(fetchImpl)
  if (probe.kind === 'asserted') {
    authTenant.value = probe.tenantId
    authUser.value = probe.userId
    authRoleRef.value = probe.role
    authFeaturesRef.value = probe.features
    authState.value = 'authenticated'
    authNoticeText.value = ''
    // 与 submitCredentials 那处同因：确认仍在登录 ⇒ 上一会话的提示已无意义。
    // 这一条还覆盖「点重试确认登录态」那一枚钮（那时页面没刷新，旧 banner 还在屏上）。
    clearBanners()
    return
  }
  if (probe.kind === 'expired') {
    dropSession(probe.text)
    return
  }
  // unreachable：令牌**留着**（它可能还是好的，只是后端这一跑没答上来），但界面不能停在
  // 「checking」上转圈，所以退回 anonymous + 一句写明“这不是未登录”的提示 + 重试按钮。
  authState.value = 'anonymous'
  authNoticeText.value = `${probe.text} ⇒ 这不等于未登录：令牌仍在 sessionStorage，可点「重试确认登录态」`
}

/**
 * 退出。**屏上那句必须带着「服务端不撤销」读**（方案 §6 的诚实口径）：后端那个端点是
 * 无状态的，已签发令牌在 exp 前仍可用，真正的撤销属 PR-3。登出能做到的只有「本地不再持有」。
 * 登出请求本身失败也不回滚本地态（否则一个挂掉的后端会让人无法退出当前标签页）。
 */
async function signOut(fetchImpl?: typeof fetch): Promise<void> {
  const status = await logoutRequest(fetchImpl)
  authToken.value = ''
  dropSession('本标签页已清除登录令牌')
  const sent = status === 0 ? '登出请求未能发出' : `登出请求 HTTP ${status}`
  pushBannerLocal(`已退出：${sent}。服务端不撤销已签发令牌（无状态 RS256，撤销属 PR-3），`
    + '所以令牌在过期前仍可能被接受；本标签页已不再持有它')
}

  return {
    EXAMPLE_QUESTION,
    timeline,
    evidence,
    richAnswer,
    answerText,
    terminal,
    threadId,
    requestId,
    eventCount,
    busy,
    hasRound,
    banners,
    dropped,
    question,
    authMode,
    authToken,
    knowledgeScope,
    pendingImages,
    pendingFiles,
    canSubmit,
    waiting,
    traceNote,
    canChat,
    loggedIn,
    authPending,
    authNotice,
    hasStoredToken,
    identityNote,
    authRole,
    authFeatures,
    hasFeature,
    ask,
    abortCurrent,
    clearBanners,
    resetRound,
    useExample,
    handleSessionExpired,
    submitCredentials,
    resumeSession,
    signOut,
    isReplaying,
    replayTask,
    replayLoading,
    replayError,
    replayNote,
    displayTimeline,
    displayEvidence,
    displayTerminal,
    displayRequestId,
    displayEventCount,
    displayEvidenceCount,
    openTaskReplay,
    closeTaskReplay,
  }
})
