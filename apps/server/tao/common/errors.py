"""统一的业务错误。

业务代码只抛 ``Problem`` 并给出代码，HTTP 状态、是否可重试由登记表决定，
接口层再转成 RFC 9457 格式。``detail`` 会直接给用户看，不能写数据库报错、语句或未开放的名称。
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ErrorSpec:
    """一个错误代码的固定属性，与《接口契约 · 错误代码》一一对应。"""

    status: int
    title: str
    retryable: bool = False


ERRORS: dict[str, ErrorSpec] = {
    "UNAUTHENTICATED": ErrorSpec(401, "请先登录"),
    "LOGIN_FAILED": ErrorSpec(401, "账号名或密码不正确"),
    "ACCOUNT_DISABLED": ErrorSpec(403, "账号已停用"),
    "FORBIDDEN": ErrorSpec(403, "没有权限访问"),
    "NOT_FOUND": ErrorSpec(404, "没有找到"),
    "VALIDATION_FAILED": ErrorSpec(422, "提交的内容不正确"),
    "IDEMPOTENCY_MISMATCH": ErrorSpec(422, "同一次提交的内容前后不一致"),
    "PRECONDITION_REQUIRED": ErrorSpec(428, "缺少修订号"),
    "REVISION_CONFLICT": ErrorSpec(412, "内容已被修改"),
    "STATE_CONFLICT": ErrorSpec(409, "当前状态不允许此操作"),
    "ACCESS_REVOKED": ErrorSpec(403, "没有权限查看这部分数据"),
    "SAMPLING_NOT_ALLOWED": ErrorSpec(403, "该表没有允许采样"),
    "SOURCE_PAUSED": ErrorSpec(503, "数据源正在维护"),
    "SOURCE_UNAVAILABLE": ErrorSpec(503, "数据源暂时无法读取", True),
    "SOURCE_BUSY": ErrorSpec(429, "数据源繁忙", True),
    "STRUCTURE_CHANGED": ErrorSpec(409, "数据结构已变化"),
    "PLAN_INVALID": ErrorSpec(422, "查询计划没有通过校验"),
    "CROSS_SOURCE": ErrorSpec(422, "一次只能使用一个数据源"),
    "CALIBER_INPUT_MISSING": ErrorSpec(409, "数据源里缺少口径需要的数据"),
    "CALIBER_UNCONFIRMED": ErrorSpec(409, "口径尚未确认"),
    "DATA_VERSION_CHANGED": ErrorSpec(409, "数据已更新，请重新加载"),
    "DATA_DETACHED": ErrorSpec(409, "该版本已解除数据绑定"),
    "BOARD_ARCHIVED": ErrorSpec(409, "看板已归档"),
    "FILE_IN_USE": ErrorSpec(409, "文件仍被引用"),
    "RELATION_UNCONFIRMED": ErrorSpec(409, "所需关系尚未确认"),
    "RELATION_REJECTED": ErrorSpec(409, "所需关系已被拒绝"),
    "PARAM_INVALID": ErrorSpec(422, "参数不正确"),
    "RESULT_TOO_LARGE": ErrorSpec(422, "结果超过上限，请缩小范围"),
    "QUERY_TIMEOUT": ErrorSpec(504, "查询超时", True),
    "VERIFICATION_FAILED": ErrorSpec(409, "结果与独立核对不一致"),
    "VERIFICATION_INCONCLUSIVE": ErrorSpec(409, "结果未核实", True),
    "VERIFICATION_INSUFFICIENT": ErrorSpec(409, "缺少核对依据"),
    "SAVE_BLOCKED": ErrorSpec(409, "还不能保存正式版本"),
    "TASK_ALREADY_FINISHED": ErrorSpec(409, "任务已结束"),
    "MODEL_UNAVAILABLE": ErrorSpec(503, "没有可用的模型", True),
    "AI_SCOPE_EMPTY": ErrorSpec(409, "该数据源没有授权给助手的内容"),
    "MODEL_INPUT_BLOCKED": ErrorSpec(409, "内容没有通过外发检查"),
    "SHARE_ENDED": ErrorSpec(410, "链接已失效"),
    "SHARE_SETTINGS_REQUIRED": ErrorSpec(409, "请确认分享设置"),
    "SHARE_PAUSED": ErrorSpec(503, "数据源正在维护，链接暂停访问"),
    "SHARE_DETACHED": ErrorSpec(409, "暂时没有数据"),
    "SHARE_PASSWORD_REQUIRED": ErrorSpec(401, "请输入访问密码"),
    "SHARE_PASSWORD_WRONG": ErrorSpec(401, "访问密码不正确"),
    "SHARE_LOCKED": ErrorSpec(429, "尝试次数过多，请稍后再试"),
    "HANDOVER_FAILED": ErrorSpec(503, "资产交接没有完成，已全部回退", True),
    "RATE_LIMITED": ErrorSpec(429, "操作过于频繁"),
    "INTERNAL": ErrorSpec(500, "服务暂时不可用", True),
}


class Problem(Exception):
    """可以直接返回给调用方的业务错误。

    Args:
        code: ``ERRORS`` 里登记的代码。
        detail: 用户能看懂的原因，缺省时使用标题。
        details: 结构化补充信息，只能放编号、规则代码和已开放的名称。
        retry_after: 需要等待的秒数，接口层据此写 ``Retry-After``。
    """

    def __init__(
        self,
        code: str,
        detail: str | None = None,
        *,
        details: dict | None = None,
        retry_after: int | None = None,
        title: str | None = None,
    ) -> None:
        spec = ERRORS[code]
        self.code = code
        self.status = spec.status
        self.title = title or spec.title
        self.retryable = spec.retryable
        self.detail = detail or self.title
        self.details = details or {}
        self.retry_after = retry_after
        super().__init__(f"{code}: {self.detail}")
