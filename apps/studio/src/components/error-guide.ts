/** 错误代码对应的标题、语气和下一步。具体原因用接口返回的 `detail`。 */
import type { ErrorCode } from '@/api/problem'

/**
 * 下一步操作：
 * - `retry`：原样再试一次
 * - `reload`：重新加载整页，内容或账号已经变了
 * - `login`：去登录
 * - `home`：回到首页
 * - `none`：重试没有用，要先按说明处理
 */
export type ErrorAction = 'retry' | 'reload' | 'login' | 'home' | 'none'

/** 一种错误的呈现方式。 */
export interface ErrorGuide {
  /** 标题。 */
  title: string
  /** `warn` 表示等待或处理后就能恢复，`danger` 表示确实失败或被拒绝。 */
  tone: 'warn' | 'danger'
  /** 提供哪种操作。 */
  action: ErrorAction
}

const guide = (tone: ErrorGuide['tone'], title: string, action: ErrorAction): ErrorGuide => ({
  title,
  tone,
  action,
})

/** 每个代码都要有一条，新增代码时漏写会在类型检查时报错。 */
const GUIDES: Record<ErrorCode, ErrorGuide> = {
  UNAUTHENTICATED: guide('warn', '请先登录', 'login'),
  LOGIN_FAILED: guide('danger', '账号名或密码不正确', 'none'),
  ACCOUNT_DISABLED: guide('danger', '账号已停用', 'none'),
  FORBIDDEN: guide('danger', '没有权限访问', 'home'),
  NOT_FOUND: guide('warn', '内容不存在，或你没有权限查看', 'home'),
  VALIDATION_FAILED: guide('danger', '提交的内容不正确', 'none'),
  IDEMPOTENCY_MISMATCH: guide('danger', '提交的内容前后不一致', 'reload'),
  PRECONDITION_REQUIRED: guide('danger', '页面缺少修订信息', 'reload'),
  REVISION_CONFLICT: guide('warn', '内容已被修改', 'reload'),
  STATE_CONFLICT: guide('warn', '当前状态不允许此操作', 'none'),
  ACCESS_REVOKED: guide('danger', '没有权限查看这部分数据', 'none'),
  SAMPLING_NOT_ALLOWED: guide('danger', '该表没有允许采样', 'none'),
  SOURCE_PAUSED: guide('warn', '数据源正在维护', 'retry'),
  SOURCE_UNAVAILABLE: guide('danger', '数据源暂时无法读取', 'retry'),
  SOURCE_BUSY: guide('warn', '数据源繁忙', 'retry'),
  STRUCTURE_CHANGED: guide('danger', '数据结构已变化', 'none'),
  PLAN_INVALID: guide('danger', '查询没有通过校验', 'none'),
  CROSS_SOURCE: guide('danger', '一次只能使用一个数据源', 'none'),
  CALIBER_INPUT_MISSING: guide('warn', '缺少口径需要的数据', 'none'),
  CALIBER_UNCONFIRMED: guide('warn', '口径尚未确认', 'none'),
  DATA_VERSION_CHANGED: guide('warn', '数据已更新', 'reload'),
  DATA_DETACHED: guide('warn', '该版本已解除数据绑定', 'none'),
  BOARD_ARCHIVED: guide('warn', '看板已归档', 'none'),
  FILE_IN_USE: guide('warn', '文件仍被引用', 'none'),
  RELATION_UNCONFIRMED: guide('warn', '所需关系尚未确认', 'none'),
  RELATION_REJECTED: guide('danger', '所需关系已被拒绝', 'none'),
  PARAM_INVALID: guide('danger', '筛选条件不正确', 'none'),
  RESULT_TOO_LARGE: guide('warn', '结果超过上限，请缩小范围', 'none'),
  QUERY_TIMEOUT: guide('danger', '查询超时', 'retry'),
  VERIFICATION_FAILED: guide('danger', '结果与独立核对不一致', 'none'),
  VERIFICATION_INCONCLUSIVE: guide('warn', '结果未核实', 'retry'),
  VERIFICATION_INSUFFICIENT: guide('warn', '缺少核对依据', 'none'),
  SAVE_BLOCKED: guide('warn', '还不能保存正式版本', 'none'),
  TASK_ALREADY_FINISHED: guide('warn', '任务已结束', 'none'),
  MODEL_UNAVAILABLE: guide('warn', '没有可用的模型', 'retry'),
  AI_SCOPE_EMPTY: guide('warn', '该数据源没有授权给助手的内容', 'none'),
  MODEL_INPUT_BLOCKED: guide('danger', '内容没有通过外发检查', 'none'),
  SHARE_ENDED: guide('danger', '链接已失效', 'none'),
  SHARE_SETTINGS_REQUIRED: guide('warn', '请确认分享设置', 'none'),
  SHARE_PAUSED: guide('warn', '数据源正在维护', 'retry'),
  SHARE_DETACHED: guide('warn', '暂时没有数据', 'none'),
  SHARE_PASSWORD_REQUIRED: guide('warn', '请输入访问密码', 'none'),
  SHARE_PASSWORD_WRONG: guide('danger', '访问密码不正确', 'none'),
  SHARE_LOCKED: guide('warn', '尝试次数过多', 'retry'),
  HANDOVER_FAILED: guide('danger', '资产交接没有完成，已全部回退', 'retry'),
  RATE_LIMITED: guide('warn', '操作过于频繁', 'retry'),
  INTERNAL: guide('danger', '服务暂时不可用', 'retry'),
  NETWORK_ERROR: guide('danger', '网络连接失败', 'retry'),
  TIMEOUT: guide('danger', '等待超时', 'retry'),
  BAD_RESPONSE: guide('danger', '服务暂时不可用', 'retry'),
  SESSION_CHANGED: guide('warn', '登录账号已变化', 'reload'),
}

/** 取某个代码的呈现方式。后端先上线了新代码时，按能否重试给出通用说法。 */
export function errorGuide(code: string, retryable: boolean): ErrorGuide {
  return (
    (GUIDES as Record<string, ErrorGuide | undefined>)[code] ??
    guide('danger', '操作没有完成', retryable ? 'retry' : 'none')
  )
}
