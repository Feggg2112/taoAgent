/** 账号表单的格式规则，与接口说明一致。只为尽早提示，最终以接口返回为准，常见弱密码由后端判断。 */

/** 表单字段，与接口字段同名，`confirm` 只在页面上使用。 */
export type AuthField = 'display_name' | 'login_name' | 'password' | 'confirm'

/** 表单内容。 */
export type AuthValues = Record<AuthField, string>

/** 登录页或注册页。 */
export type AuthMode = 'login' | 'register'

/** 各页需要填写的字段，按显示次序。 */
export const FIELDS: Record<AuthMode, readonly AuthField[]> = {
  login: ['login_name', 'password'],
  register: ['display_name', 'login_name', 'password', 'confirm'],
}

const LOGIN_NAME = /^[A-Za-z][A-Za-z0-9_]{2,19}$/

/** 姓名：必填，最多 20 个字，按字符数计算。 */
export function checkDisplayName(value: string): string {
  const name = value.trim()
  if (!name) return '请输入姓名'
  return Array.from(name).length > 20 ? '姓名最多 20 个字' : ''
}

/** 账号名：字母开头，3 至 20 位字母、数字或下划线。 */
export function checkLoginName(value: string): string {
  const name = value.trim()
  if (!name) return '请输入账号名'
  return LOGIN_NAME.test(name) ? '' : '账号名需以字母开头，3–20 位字母、数字或下划线'
}

/** 新密码：至少 8 位，同时含字母和数字。 */
export function checkNewPassword(value: string): string {
  if (!value) return '请输入密码'
  if (value.length < 8) return '密码至少 8 位'
  return /[A-Za-z]/.test(value) && /\d/.test(value) ? '' : '密码需同时包含字母和数字'
}

/**
 * 检查一个字段，返回错误说明，通过时返回空字符串。
 * 登录时只检查有没有填：格式不对也交给后端，按“账号名或密码不正确”统一回答。
 */
export function checkField(mode: AuthMode, field: AuthField, values: AuthValues): string {
  if (mode === 'login') {
    if (field === 'login_name') return values.login_name.trim() ? '' : '请输入账号名'
    return values.password ? '' : '请输入密码'
  }
  switch (field) {
    case 'display_name':
      return checkDisplayName(values.display_name)
    case 'login_name':
      return checkLoginName(values.login_name)
    case 'password':
      return checkNewPassword(values.password)
    case 'confirm':
      if (!values.confirm) return '请再次输入密码'
      return values.confirm === values.password ? '' : '两次输入的密码不一致'
  }
}
