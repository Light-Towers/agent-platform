/* ============================================================================
 * release-status.ts — Release 状态 → 下一步动作 / 原因解释的统一 mapping。
 * 单一实现（横切关注点全局优先）：QualityWorkbench 与 ReleaseTraceView 共用，
 * 只做文案 mapping，不前端推导资格——资格判定全部在后端状态机内完成。
 * ==========================================================================*/

/** Release 状态 → 当前可执行的下一步（来自后端状态机语义，不判断资格）。 */
export function releaseNextAction(status?: string): string {
  const map: Record<string, string> = {
    DRAFT: '可执行「校验」（Validate）：绑定 Gate / Approval / Coverage 复核。',
    BLOCKED: '按状态原因修复后重新「校验」。',
    READY: '可执行「授权发布」（Authorize）。',
    AUTHORIZED: '可执行「部署」（Deploy）。',
    DEPLOYING: '等待部署结果回调登记（成功 / 失败）。',
    FAILED: '可执行「人工回滚」，或按状态原因修复后重建 Release。',
    DEPLOYED: '已上线；如异常可执行「人工回滚」。',
  }
  return status ? map[status] ?? '暂无可执行动作。' : ''
}

/** 后端 status_reason → 人话解释；未知原因原样返回给调用方展示。 */
export function releaseReasonExplanation(reason?: string): string {
  if (!reason) return ''
  if (reason.startsWith('coverage invalid')) {
    return 'Coverage 门禁未通过：Candidate Run 未覆盖完整 Case 集合（skipped / error / 缺 Case 一律不计入有效执行）。'
  }
  if (reason.includes('gate=')) {
    return 'Gate / 审批绑定不满足 V1 要求（Gate PASS + Approval APPROVED）。'
  }
  if (reason === 'approval binding mismatch') {
    return '审批绑定校验不一致：Approval 记录与 Gate 判决时间 / 证据 hash 不匹配。'
  }
  if (reason === 'evidence source changed') {
    return '证据源已变化：Gate 绑定的证据在判决后被修改，需重新评测并重建 Gate。'
  }
  return ''
}
