/** 账号与会话接口类型，直接复用后端 OpenAPI 生成的 `schema.d.ts`。 */
import type { components } from '@/api/schema'

/** 当前登录用户。 */
export type SessionUser = components['schemas']['SessionUser']

/** 角色：`admin` 平台管理员，`member` 普通业务人员。 */
export type Role = SessionUser['role']

/** 当前会话。未登录时 `user` 为 `null`，`csrf_token` 仍然返回以供登录和注册提交。 */
export type Session = components['schemas']['SessionCurrent']

/** 登录或注册成功后的会话响应，必定包含已登录用户。 */
export type SessionCreated = components['schemas']['SessionCreated']

/** 登录请求正文。 */
export type LoginInput = components['schemas']['SessionLogin']

/** 自行注册请求正文。 */
export type RegisterInput = components['schemas']['AccountRegister']
