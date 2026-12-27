/**
 * 模拟服务统一使用的 RFC 9457 错误响应构造器。
 * HTTP 状态码、标题与 `retryable` 与后端 `tao/common/errors.py` 和《接口契约 · 错误代码》保持一致。
 */
import { HttpResponse } from 'msw'
import type { ServerErrorCode } from '@/api/problem'

/** 单个错误代码的固定规范。 */
interface ErrorSpec {
  /** HTTP 状态码。 */
  status: number
  /** 简短中文标题。 */
  title: string
  /** 原样重试是否可能成功。 */
  retryable?: boolean
}

/** 全部服务端错误代码表，新增或删除代码时由 TypeScript 校验完整覆盖。 */
export const ERROR_SPECS: Record<ServerErrorCode, ErrorSpec> = {
  UNAUTHENTICATED: { status: 401, title: '请先登录' },
  LOGIN_FAILED: { status: 401, title: '账号名或密码不正确' },
  ACCOUNT_DISABLED: { status: 403, title: '账号已停用' },
  FORBIDDEN: { status: 403, title: '没有权限访问' },
  NOT_FOUND: { status: 404, title: '没有找到' },
  VALIDATION_FAILED: { status: 422, title: '提交的内容不正确' },
  IDEMPOTENCY_MISMATCH: { status: 422, title: '同一次提交的内容前后不一致' },
  PRECONDITION_REQUIRED: { status: 428, title: '缺少修订号' },
  REVISION_CONFLICT: { status: 412, title: '内容已被修改' },
  STATE_CONFLICT: { status: 409, title: '当前状态不允许此操作' },
  ACCESS_REVOKED: { status: 403, title: '没有权限查看这部分数据' },
  SAMPLING_NOT_ALLOWED: { status: 403, title: '该表没有允许采样' },
  SOURCE_PAUSED: { status: 503, title: '数据源正在维护' },
  SOURCE_UNAVAILABLE: { status: 503, title: '数据源暂时无法读取', retryable: true },
  SOURCE_BUSY: { status: 429, title: '数据源繁忙', retryable: true },
  STRUCTURE_CHANGED: { status: 409, title: '数据结构已变化' },
  PLAN_INVALID: { status: 422, title: '查询计划没有通过校验' },
  CROSS_SOURCE: { status: 422, title: '一次只能使用一个数据源' },
  CALIBER_INPUT_MISSING: { status: 409, title: '数据源里缺少口径需要的数据' },
  CALIBER_UNCONFIRMED: { status: 409, title: '口径尚未确认' },
  DATA_VERSION_CHANGED: { status: 409, title: '数据已更新，请重新加载' },
  DATA_DETACHED: { status: 409, title: '该版本已解除数据绑定' },
  BOARD_ARCHIVED: { status: 409, title: '看板已归档' },
  FILE_IN_USE: { status: 409, title: '文件仍被引用' },
  RELATION_UNCONFIRMED: { status: 409, title: '所需关系尚未确认' },
  RELATION_REJECTED: { status: 409, title: '所需关系已被拒绝' },
  PARAM_INVALID: { status: 422, title: '参数不正确' },
  RESULT_TOO_LARGE: { status: 422, title: '结果超过上限，请缩小范围' },
  QUERY_TIMEOUT: { status: 504, title: '查询超时', retryable: true },
  VERIFICATION_FAILED: { status: 409, title: '结果与独立核对不一致' },
  VERIFICATION_INCONCLUSIVE: { status: 409, title: '结果未核实', retryable: true },
  VERIFICATION_INSUFFICIENT: { status: 409, title: '缺少核对依据' },
  SAVE_BLOCKED: { status: 409, title: '还不能保存正式版本' },
  TASK_ALREADY_FINISHED: { status: 409, title: '任务已结束' },
  MODEL_UNAVAILABLE: { status: 503, title: '没有可用的模型', retryable: true },
  AI_SCOPE_EMPTY: { status: 409, title: '该数据源没有授权给助手的内容' },
  MODEL_INPUT_BLOCKED: { status: 409, title: '内容没有通过外发检查' },
  SHARE_ENDED: { status: 410, title: '链接已失效' },
  SHARE_SETTINGS_REQUIRED: { status: 409, title: '请确认分享设置' },
  SHARE_PAUSED: { status: 503, title: '数据源正在维护，链接暂停访问' },
  SHARE_DETACHED: { status: 409, title: '暂时没有数据' },
  SHARE_PASSWORD_REQUIRED: { status: 401, title: '请输入访问密码' },
  SHARE_PASSWORD_WRONG: { status: 401, title: '访问密码不正确' },
  SHARE_LOCKED: { status: 429, title: '尝试次数过多，请稍后再试' },
  HANDOVER_FAILED: { status: 503, title: '资产交接没有完成，已全部回退', retryable: true },
  RATE_LIMITED: { status: 429, title: '操作过于频繁' },
  INTERNAL: { status: 500, title: '服务暂时不可用', retryable: true },
}

/** 构造错误响应时的可选参数。 */
export interface ProblemOptions {
  /** 结构化补充信息。 */
  details?: Record<string, unknown>
  /** 需要等待的秒数，写入 `Retry-After` 响应头。 */
  retryAfter?: number
  /** 自定义标题，缺省使用错误代码表里的默认标题。 */
  title?: string
}

let requestSeq = 0

/** 判断字符串是否为已登记的服务端错误代码。 */
export function isServerErrorCode(value: string): value is ServerErrorCode {
  return Object.prototype.hasOwnProperty.call(ERROR_SPECS, value)
}

/** 生成符合 RFC 9457 的 `application/problem+json` 错误响应。 */
export function problemResponse(
  code: ServerErrorCode,
  detail?: string,
  options: ProblemOptions = {},
): Response {
  const spec = ERROR_SPECS[code]
  const requestId = `req_mock_${++requestSeq}`
  const headers: Record<string, string> = {
    'Content-Type': 'application/problem+json',
    'X-Request-Id': requestId,
  }
  if (typeof options.retryAfter === 'number' && Number.isFinite(options.retryAfter)) {
    headers['Retry-After'] = String(Math.max(1, Math.ceil(options.retryAfter)))
  }
  return HttpResponse.json(
    {
      type: 'about:blank',
      title: options.title ?? spec.title,
      status: spec.status,
      code,
      detail: detail ?? spec.title,
      retryable: Boolean(spec.retryable),
      request_id: requestId,
      details: options.details ?? {},
    },
    { status: spec.status, headers },
  )
}
