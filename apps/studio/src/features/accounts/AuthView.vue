<script setup lang="ts">
/** 登录页（P-01）与自主注册页（P-02）。沿用首页斜纹舞台与主题变量，错误一律按接口错误代码区分处理。 */
import { Button } from '@agent-studio/ui'
import { Check, Loader2 } from '@lucide/vue'
import { computed, nextTick, reactive, ref, useTemplateRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { isProblem, type ErrorCode } from '@/api/problem'
import BrandMark from '@/components/BrandMark.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import { errorGuide } from '@/components/error-guide'
import { useCountdown } from '@/composables/countdown'
import { useStripeField } from '@/composables/stripe-field'
import { formatDuration } from '@/lib/duration'
import { pause, play } from '@/lib/motion'
import { afterLogin } from '@/router'
import { useSessionStore } from '@/stores/session'
import AuthField from './AuthField.vue'
import {
  checkField,
  FIELDS,
  type AuthField as FieldKey,
  type AuthMode,
  type AuthValues,
} from './rules'

/** AuthView 组件属性。 */
interface Props {
  /** 当前模式：`login` 登录页（P-01），`register` 自主注册页（P-02）。 */
  mode: AuthMode
}

/** 顶部告警条状态。 */
interface AlertState {
  /** 接口错误代码，用于区分展示策略。 */
  code: ErrorCode | 'UNKNOWN'
  /** 告警语气。 */
  tone: 'warn' | 'danger'
  /** 标题。 */
  title: string
  /** 正文说明。 */
  detail: string
}

/** 模拟模式下的演示账号快捷项，仅在 `VITE_MOCK=1` 时编译保留。 */
interface DemoShortcut {
  /** 按钮显示文字。 */
  label: string
  /** 账号名。 */
  loginName: string
  /** 演示口令。 */
  password: string
}

const { mode } = defineProps<Props>()

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const isMock = import.meta.env.VITE_MOCK === '1'

const COPY: Record<
  AuthMode,
  {
    title: readonly [string, string]
    sub: string
    submit: string
    busy: string
    done: string
  }
> = {
  login: {
    title: ['欢迎', '回来'],
    sub: '登录后继续你的分析',
    submit: '登录',
    busy: '正在登录…',
    done: '登录成功',
  },
  register: {
    title: ['创建', '账号'],
    sub: '用自己的 Excel / CSV 开始第一个分析',
    submit: '注册并进入',
    busy: '正在创建账号…',
    done: '账号已创建',
  },
}

const DEMO_SHORTCUTS: readonly DemoShortcut[] = [
  { label: '林夏', loginName: 'linxia', password: 'demo1234' },
  { label: '管理员', loginName: 'admin', password: 'demo1234' },
  { label: '周宁(已停用)', loginName: 'zhouning', password: 'demo1234' },
]

const canvas = useTemplateRef('canvas')
const calmArea = useTemplateRef('calmArea')
const card = useTemplateRef('card')
const displayNameRef = useTemplateRef('displayNameRef')
const loginNameRef = useTemplateRef('loginNameRef')
const passwordRef = useTemplateRef('passwordRef')
const confirmRef = useTemplateRef('confirmRef')

const stripe = useStripeField(canvas, calmArea)
const { remaining, start: startCountdown } = useCountdown()

const values = reactive<AuthValues>({
  display_name: '',
  login_name: '',
  password: '',
  confirm: '',
})

const errors = reactive<AuthValues>({
  display_name: '',
  login_name: '',
  password: '',
  confirm: '',
})

const busy = ref<'idle' | 'loading' | 'done'>('idle')
const submitted = ref(false)
const alert = ref<AlertState | null>(null)
/** 注册遇到账号名已被占用时为真，用来在错误行尾附带“直接登录”入口。 */
const loginNameTaken = ref(false)
/** 表单内聚焦或有输入时让背景斜纹静下来。 */
const writing = ref(false)

/** 切到登录页时保留刚填过的账号名（用于重名冲突点击“直接登录”）。 */
let preserveLoginName = false

const copy = computed(() => COPY[mode])
const locked = computed(() => busy.value !== 'idle')
const rateLimited = computed(() => alert.value?.code === 'RATE_LIMITED' && remaining.value > 0)

/** 限速告警随倒计时每秒刷新剩余等待时长。 */
const alertText = computed(() => {
  if (!alert.value) return ''
  if (alert.value.code === 'RATE_LIMITED') {
    if (remaining.value > 0) {
      const lead = mode === 'login' ? '输错次数过多' : '注册请求过于频繁'
      return `${lead}，请 ${formatDuration(remaining.value)} 后再试。`
    }
    return alert.value.detail
  }
  return alert.value.detail
})

/** 提交按钮文字：限速冷却期间显示剩余等待时间。 */
const submitLabel = computed(() => {
  if (busy.value === 'loading') return copy.value.busy
  if (busy.value === 'done') return copy.value.done
  if (rateLimited.value) return `${formatDuration(remaining.value)}后可重试`
  return copy.value.submit
})

function fieldRef(key: FieldKey) {
  switch (key) {
    case 'display_name':
      return displayNameRef.value
    case 'login_name':
      return loginNameRef.value
    case 'password':
      return passwordRef.value
    case 'confirm':
      return confirmRef.value
  }
}

function clearErrors() {
  errors.display_name = ''
  errors.login_name = ''
  errors.password = ''
  errors.confirm = ''
  loginNameTaken.value = false
}

function resetForMode(nextMode: AuthMode) {
  clearErrors()
  alert.value = null
  submitted.value = false
  startCountdown(null)
  values.password = ''
  values.confirm = ''
  if (nextMode === 'register' || !preserveLoginName) {
    values.display_name = ''
  }
  preserveLoginName = false
}

watch(
  () => mode,
  (nextMode) => {
    resetForMode(nextMode)
  },
)

/** 在登录与注册页之间切换，保留地址栏中的 `redirect` 查询参数。 */
async function switchMode(nextMode: AuthMode, keepLoginName = false) {
  if (locked.value || nextMode === mode) return
  preserveLoginName = keepLoginName
  await router.replace({ name: nextMode, query: route.query })
  await nextTick()
  const focusTarget: FieldKey = keepLoginName ? 'password' : (FIELDS[nextMode][0] ?? 'login_name')
  fieldRef(focusTarget)?.focus()
}

function updateMood() {
  const hasText = Boolean(values.display_name || values.login_name || values.password || values.confirm)
  stripe.quiet(writing.value || hasText ? 1 : 0)
}

function handleFocusIn() {
  writing.value = true
  stripe.leave()
  updateMood()
}

function handleFocusOut(event: FocusEvent) {
  const current = event.currentTarget as HTMLElement | null
  const next = event.relatedTarget as Node | null
  if (current && next && current.contains(next)) return
  writing.value = false
  updateMood()
}

function handleFieldInput(field: FieldKey) {
  if (field === 'login_name') {
    loginNameTaken.value = false
    // 登录限速按账号名计数，换账号名后解除当前倒计时提示
    if (mode === 'login' && alert.value?.code === 'RATE_LIMITED') {
      alert.value = null
      startCountdown(null)
    }
  }
  if (alert.value && alert.value.code !== 'RATE_LIMITED') {
    alert.value = null
  }
  if (errors[field] || submitted.value) {
    errors[field] = checkField(mode, field, values)
  }
  if (field === 'password' && mode === 'register' && (errors.confirm || submitted.value)) {
    errors.confirm = checkField('register', 'confirm', values)
  }
  updateMood()
}

/** 仅对已有内容的输入框在失焦时做即时校验，空项留到提交时统一提示。 */
function handleFieldLeave(field: FieldKey) {
  if (locked.value || !values[field]) return
  errors[field] = checkField(mode, field, values)
}

/** 校验未通过或接口报错时轻抖卡片，减少动态效果或不支持 Web Animations 的环境下自动跳过。 */
function nudgeCard() {
  if (typeof card.value?.animate !== 'function') return
  void play(
    card.value,
    [0, -7, 6, -4, 2, 0].map((x) => ({ transform: `translateX(${x}px)` })),
    { duration: 280, easing: 'ease-out' },
  )
}

/** 从 `VALIDATION_FAILED` 的 `details.errors` 提取字段级提示并落回对应输入框。 */
function applyValidationDetails(details: Record<string, unknown>): FieldKey | null {
  const list = Array.isArray(details.errors) ? details.errors : []
  let first: FieldKey | null = null
  const allowed = new Set<string>(FIELDS[mode])
  for (const item of list) {
    if (typeof item !== 'object' || item === null) continue
    const record = item as Record<string, unknown>
    const rawField =
      typeof record.field === 'string'
        ? record.field
        : Array.isArray(record.loc)
          ? String(record.loc[record.loc.length - 1] ?? '')
          : ''
    const rawMessage =
      typeof record.message === 'string'
        ? record.message
        : typeof record.msg === 'string'
          ? record.msg
          : ''
    if (allowed.has(rawField) && rawMessage) {
      const key = rawField as FieldKey
      errors[key] = rawMessage
      first ??= key
    }
  }
  return first
}

/** 按接口错误代码展示对应提示与焦点，不通过文案猜测原因。 */
function handleProblem(error: unknown) {
  if (!isProblem(error)) {
    alert.value = {
      code: 'UNKNOWN',
      tone: 'danger',
      title: '操作没有完成',
      detail: '发生未知异常，请稍后重试。',
    }
    nudgeCard()
    return
  }

  switch (error.code) {
    case 'LOGIN_FAILED': {
      alert.value = {
        code: 'LOGIN_FAILED',
        tone: 'danger',
        title: '账号名或密码不正确',
        detail: '请检查账号名和密码后重试。',
      }
      nudgeCard()
      fieldRef('password')?.focus()
      return
    }
    case 'ACCOUNT_DISABLED': {
      // 无论后端返回精简或完整说明，都确保提示联系管理员且原有效分享不受影响
      const detail = error.detail.includes('分享')
        ? error.detail
        : `${error.detail}，请联系管理员。已经分享出去的有效链接不受影响。`
      alert.value = {
        code: 'ACCOUNT_DISABLED',
        tone: 'danger',
        title: '账号已停用',
        detail,
      }
      nudgeCard()
      fieldRef('login_name')?.focus()
      return
    }
    case 'RATE_LIMITED': {
      startCountdown(error.retryAfter)
      alert.value = {
        code: 'RATE_LIMITED',
        tone: 'warn',
        title: '操作过于频繁',
        detail: error.detail,
      }
      nudgeCard()
      return
    }
    case 'STATE_CONFLICT': {
      if (mode === 'register') {
        errors.login_name = error.detail || '这个账号名已被使用，请换一个'
        loginNameTaken.value = true
        nudgeCard()
        fieldRef('login_name')?.focus()
        return
      }
      break
    }
    case 'VALIDATION_FAILED': {
      const first = applyValidationDetails(error.details)
      if (first) {
        nudgeCard()
        fieldRef(first)?.focus()
        return
      }
      break
    }
  }

  const guide = errorGuide(error.code, error.retryable)
  alert.value = {
    code: error.code,
    tone: guide.tone,
    title: guide.title,
    detail: error.detail === guide.title ? '请稍后重试。' : error.detail,
  }
  nudgeCard()
}

/** 模拟模式下快速填入演示账号。 */
function fillDemo(shortcut: DemoShortcut) {
  if (locked.value || mode !== 'login') return
  clearErrors()
  alert.value = null
  startCountdown(null)
  values.login_name = shortcut.loginName
  values.password = shortcut.password
  updateMood()
  fieldRef('password')?.focus()
}

/** 点击品牌标志重播舞台光波。 */
function replayWave(event: MouseEvent) {
  stripe.wave(event.clientX, event.clientY)
}

async function submit() {
  if (locked.value || rateLimited.value) return
  submitted.value = true
  clearErrors()
  alert.value = null

  const fields = FIELDS[mode]
  for (const field of fields) {
    errors[field] = checkField(mode, field, values)
  }
  const firstInvalid = fields.find((field) => errors[field])
  if (firstInvalid) {
    nudgeCard()
    fieldRef(firstInvalid)?.focus()
    return
  }

  busy.value = 'loading'
  try {
    if (mode === 'login') {
      await session.login({
        login_name: values.login_name.trim(),
        password: values.password,
      })
    } else {
      await session.register({
        display_name: values.display_name.trim(),
        login_name: values.login_name.trim(),
        password: values.password,
      })
    }
    values.password = ''
    values.confirm = ''
    busy.value = 'done'
    await pause(220)
    await router.replace(afterLogin(router, route.query.redirect, session.isAdmin))
  } catch (error) {
    busy.value = 'idle'
    handleProblem(error)
  }
}
</script>

<template>
  <div
    class="relative isolate flex min-h-0 flex-1 flex-col overflow-hidden"
    :data-auth-mode="mode"
    @pointermove="stripe.point($event.clientX, $event.clientY)"
    @pointerleave="stripe.leave()"
  >
    <canvas
      ref="canvas"
      aria-hidden="true"
      class="pointer-events-none absolute inset-0 -z-10 size-full"
    />

    <div
      class="scroll-area flex flex-1 flex-col items-center px-5 py-6 max-[760px]:px-3 max-[760px]:py-3.5"
    >
      <div
        class="my-auto flex w-full max-w-[392px] shrink-0 flex-col items-center gap-[18px] max-[760px]:gap-3"
      >
        <div
          ref="calmArea"
          class="flex flex-col items-center gap-1.5 text-center transition-opacity duration-500"
          :class="writing && 'opacity-75'"
        >
          <button
            type="button"
            aria-label="重播 Tao Agent 舞台动效"
            class="as-brand-hover rounded-full p-0 drop-shadow-[0_14px_20px_color-mix(in_srgb,var(--c1)_20%,transparent)]"
            @click="replayWave"
          >
            <BrandMark :size="88" class="size-[min(88px,22vw)]" />
          </button>
          <h1
            class="m-0 text-[clamp(28px,6vw,38px)] leading-[1.25] font-medium tracking-[0.045em]"
            style="font-family: var(--font-display)"
          >
            <span>{{ copy.title[0] }}</span>
            <span
              class="bg-[linear-gradient(100deg,var(--c1)_0%,var(--c2)_50%,var(--c3)_100%)] bg-clip-text font-[680] text-transparent"
            >
              {{ copy.title[1] }}
            </span>
          </h1>
          <p class="m-0 text-[13px] text-muted-foreground">{{ copy.sub }}</p>
        </div>

        <section
          ref="card"
          class="relative w-full rounded-[19px] border-[1.5px] border-border bg-card px-5 pt-4 pb-[18px] shadow-[var(--as-shadow-panel)] transition-[border-color,box-shadow] focus-within:border-primary/55 focus-within:shadow-[0_0_0_3px_color-mix(in_srgb,var(--primary)_11%,transparent),0_18px_44px_var(--as-glow)]"
          @focusin="handleFocusIn"
          @focusout="handleFocusOut"
        >
          <!-- 登录 / 注册双段滑块切换 -->
          <div
            role="tablist"
            aria-label="登录或注册"
            class="relative mb-3.5 grid grid-cols-2 rounded-[11px] border border-border bg-secondary p-[3px]"
          >
            <span
              aria-hidden="true"
              class="pointer-events-none absolute top-[3px] bottom-[3px] left-[3px] w-[calc(50%-3px)] rounded-lg bg-card shadow-xs transition-transform duration-300"
              :class="mode === 'register' && 'translate-x-full'"
            />
            <button
              type="button"
              role="tab"
              data-auth-tab="login"
              :aria-selected="mode === 'login'"
              :disabled="locked"
              class="relative z-10 h-8 rounded-lg text-[13px] font-semibold transition-colors"
              :class="mode === 'login' ? 'text-primary' : 'text-muted-foreground hover:text-foreground'"
              @click="switchMode('login')"
            >
              登录
            </button>
            <button
              type="button"
              role="tab"
              data-auth-tab="register"
              :aria-selected="mode === 'register'"
              :disabled="locked"
              class="relative z-10 h-8 rounded-lg text-[13px] font-semibold transition-colors"
              :class="
                mode === 'register' ? 'text-primary' : 'text-muted-foreground hover:text-foreground'
              "
              @click="switchMode('register')"
            >
              注册
            </button>
          </div>

          <NoticeBar
            v-if="alert"
            class="mb-3"
            :tone="alert.tone"
            :title="alert.title"
            :data-error-code="alert.code"
          >
            <p class="m-0">{{ alertText }}</p>
          </NoticeBar>

          <form novalidate data-auth-form @submit.prevent="submit">
            <AuthField
              v-if="mode === 'register'"
              ref="displayNameRef"
              v-model="values.display_name"
              name="display_name"
              label="姓名"
              placeholder="怎么称呼你"
              autocomplete="name"
              hint="最多 20 个字，供管理员授权前核对本人"
              :error="errors.display_name"
              :readonly="locked"
              @update:model-value="handleFieldInput('display_name')"
              @leave="handleFieldLeave('display_name')"
            />

            <AuthField
              ref="loginNameRef"
              v-model="values.login_name"
              name="login_name"
              label="账号名"
              :placeholder="mode === 'register' ? '例如 linxia' : '输入账号名'"
              autocomplete="username"
              :hint="mode === 'register' ? '以字母开头，3–20 位字母、数字或下划线' : ''"
              :error="errors.login_name"
              :readonly="locked"
              @update:model-value="handleFieldInput('login_name')"
              @leave="handleFieldLeave('login_name')"
            >
              <template v-if="loginNameTaken" #action>
                <span>，</span>
                <button
                  type="button"
                  data-auth-goto-login
                  class="font-semibold text-primary underline-offset-2 hover:underline"
                  @click="switchMode('login', true)"
                >
                  直接登录
                </button>
              </template>
            </AuthField>

            <AuthField
              ref="passwordRef"
              v-model="values.password"
              name="password"
              label="密码"
              secret
              :placeholder="mode === 'register' ? '设置登录密码' : '输入密码'"
              :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
              :hint="mode === 'register' ? '至少 8 位，同时包含字母和数字' : ''"
              :error="errors.password"
              :readonly="locked"
              @update:model-value="handleFieldInput('password')"
              @leave="handleFieldLeave('password')"
            />

            <AuthField
              v-if="mode === 'register'"
              ref="confirmRef"
              v-model="values.confirm"
              name="confirm"
              label="确认密码"
              secret
              placeholder="再输入一次"
              autocomplete="new-password"
              :error="errors.confirm"
              :readonly="locked"
              @update:model-value="handleFieldInput('confirm')"
              @leave="handleFieldLeave('confirm')"
            />

            <Button
              type="submit"
              size="lg"
              data-auth-submit
              :disabled="locked || rateLimited"
              :aria-busy="busy === 'loading'"
              class="mt-0.5 w-full rounded-[10px]"
              :class="busy === 'done' && 'bg-success hover:brightness-100'"
            >
              <Loader2
                v-if="busy === 'loading'"
                :size="15"
                class="animate-spin"
                aria-hidden="true"
              />
              <Check v-else-if="busy === 'done'" :size="15" aria-hidden="true" />
              {{ submitLabel }}
            </Button>
          </form>

          <div
            class="mt-3 flex flex-col gap-1.5 text-center text-[12px] leading-[1.65] text-muted-foreground"
          >
            <template v-if="mode === 'login'">
              <p class="m-0">忘记密码？请联系平台管理员重置。</p>
              <p class="m-0">
                还没有账号？
                <RouterLink
                  :to="{ name: 'register', query: route.query }"
                  class="font-semibold text-primary underline-offset-2 hover:underline"
                >
                  立即注册
                </RouterLink>
              </p>
              <p
                v-if="isMock"
                class="m-0 mt-1 border-t border-border pt-2 text-[11.5px]"
                data-mock-shortcuts
              >
                模拟账号（口令 demo1234）：
                <template v-for="(item, index) in DEMO_SHORTCUTS" :key="item.loginName">
                  <span v-if="index > 0"> · </span>
                  <button
                    type="button"
                    :disabled="locked"
                    :data-demo-account="item.loginName"
                    class="font-semibold text-primary underline-offset-2 hover:underline"
                    @click="fillDemo(item)"
                  >
                    {{ item.label }}
                  </button>
                </template>
              </p>
            </template>
            <template v-else>
              <p class="m-0">
                使用唯一账号名和密码注册，无需邮箱；新账号默认为普通业务员，可上传个人文件，平台数据源需由管理员授权。
              </p>
              <p class="m-0">
                已有账号？
                <RouterLink
                  :to="{ name: 'login', query: route.query }"
                  class="font-semibold text-primary underline-offset-2 hover:underline"
                >
                  去登录
                </RouterLink>
              </p>
            </template>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>
