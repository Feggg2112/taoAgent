<script setup lang="ts">
/**
 * 访客只读分享页（P-20，`/s/:shareId`）。
 *
 * - 进入后立即从地址栏 `#k=` 提取密钥并用 `history.replaceState` 清除，避免泄露到历史或 Referer。
 * - 校验密码前与永久失效态均严格隐藏看板名称及失效原因。
 * - 使用 `useLockedTheme` 锁定发布时的深浅和主题色，不污染访客自身主题偏好。
 * - 访问途中收到 `SHARE_ENDED` 立刻清空页面数据并切至中性永久失效态。
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  FormField,
  Input,
} from '@agent-studio/ui'
import {
  BookOpen,
  Clock,
  Database,
  Eye,
  EyeOff,
  LoaderCircle,
  Lock,
  RefreshCw,
  ShieldAlert,
  TriangleAlert,
  Unlink2,
} from '@lucide/vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, call, isProblem } from '@/api/client'
import type { components } from '@/api/schema'
import BrandMark from '@/components/BrandMark.vue'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useCountdown } from '@/composables/countdown'
import { useLockedTheme } from '@/composables/locked-theme'
import { showToast } from '@/composables/toast'
import { formatDuration } from '@/lib/duration'
import { BoardRenderer, type QueryContext } from '@/renderer'
import { extractShareSecret, formatDateTime, formatRowScope } from './helpers'

type SharePage = components['schemas']['SharePage']

type GuestViewState =
  | 'loading'
  | 'password_required'
  | 'locked'
  | 'ended'
  | 'paused'
  | 'detached'
  | 'ready'
  | 'error'

const route = useRoute()
const shareId = computed(() => String(route.params.shareId ?? ''))

/** 仅保存在内存中的访问密钥，绝不写入本地存储或保留在地址栏。 */
const secretRef = ref<string | null>(null)
const viewState = ref<GuestViewState>('loading')
const pageData = ref<SharePage | null>(null)
const fatalError = ref<unknown>(null)
const renderKey = ref(0)

// 密码验证态
const passwordInput = ref('')
const showPassword = ref(false)
const passwordSubmitting = ref(false)
const passwordError = ref<string | null>(null)
const remainingAttempts = ref<number | null>(null)

// 输错 5 次锁定倒计时
const { remaining: lockRemaining, start: startLockCountdown } = useCountdown()

// 口径说明查看弹窗
const calibersOpen = ref(false)
const refreshingPage = ref(false)

// 在页面数据加载后锁定发布时的主题，离开或失效清空数据时自动解除锁定
useLockedTheme(() => pageData.value?.theme)

// 动态挂载 no-referrer 元标签，防止访客页跳转携带来源信息
let referrerMeta: HTMLMetaElement | null = null
onMounted(() => {
  if (!document.querySelector('meta[name="referrer"][content="no-referrer"]')) {
    referrerMeta = document.createElement('meta')
    referrerMeta.name = 'referrer'
    referrerMeta.content = 'no-referrer'
    document.head.append(referrerMeta)
  }
})
onUnmounted(() => {
  referrerMeta?.remove()
  referrerMeta = null
})

const rendererContext = computed<QueryContext>(() => ({
  kind: 'share',
  shareId: shareId.value,
  bindingNo: pageData.value?.data?.binding_no ?? null,
}))

/** 立刻清空所有旧数据并切换到中性永久失效态（不透露看板名和具体原因）。 */
function transitionToEnded() {
  pageData.value = null
  calibersOpen.value = false
  passwordInput.value = ''
  passwordError.value = null
  remainingAttempts.value = null
  fatalError.value = null
  viewState.value = 'ended'
  document.title = '只读分享 · Tao Agent'
}

/** 立刻清空旧数据并切换到维护暂停态。 */
function transitionToPaused() {
  pageData.value = null
  calibersOpen.value = false
  viewState.value = 'paused'
  document.title = '只读分享 · Tao Agent'
}

/** 立刻清空旧数据并切换到版本已解绑无数据态。 */
function transitionToDetached() {
  pageData.value = null
  calibersOpen.value = false
  viewState.value = 'detached'
  document.title = '只读分享 · Tao Agent'
}

/** 读取并立即从地址栏清除 `#k=` 密钥。 */
function consumeSecretFromLocation(): string | null {
  const hash = window.location.hash || route.hash || ''
  const extracted = extractShareSecret(hash)
  if (window.location.hash) {
    window.history.replaceState(
      window.history.state,
      '',
      `${window.location.pathname}${window.location.search}`,
    )
  }
  return extracted
}

/** 根据后端错误代码收敛访客页状态。 */
function handleShareProblem(error: unknown, fromPasswordSubmit = false) {
  if (!isProblem(error)) {
    pageData.value = null
    fatalError.value = error
    viewState.value = 'error'
    return
  }

  switch (error.code) {
    case 'SHARE_ENDED':
    case 'NOT_FOUND':
      transitionToEnded()
      return
    case 'SHARE_PAUSED':
      transitionToPaused()
      return
    case 'SHARE_DETACHED':
      transitionToDetached()
      return
    case 'SHARE_LOCKED':
      pageData.value = null
      passwordInput.value = ''
      passwordError.value = error.detail
      remainingAttempts.value = 0
      startLockCountdown(error.retryAfter ?? 15 * 60)
      viewState.value = 'locked'
      document.title = '只读分享 · Tao Agent'
      return
    case 'SHARE_PASSWORD_REQUIRED':
      pageData.value = null
      if (!secretRef.value) {
        // 缺少地址栏密钥时无法换取加密会话，按中性失效处理
        transitionToEnded()
        return
      }
      passwordError.value = null
      viewState.value = 'password_required'
      document.title = '只读分享 · Tao Agent'
      return
    case 'SHARE_PASSWORD_WRONG': {
      pageData.value = null
      passwordError.value = error.detail
      const left = error.details.remaining_attempts
      remainingAttempts.value = typeof left === 'number' ? left : null
      viewState.value = 'password_required'
      document.title = '只读分享 · Tao Agent'
      return
    }
    case 'UNAUTHENTICATED':
      if (!fromPasswordSubmit && secretRef.value) {
        void exchangeSession(null)
        return
      }
      transitionToEnded()
      return
    default:
      pageData.value = null
      fatalError.value = error
      viewState.value = 'error'
  }
}

/** 鉴权成功后加载访客只读页面定义。 */
async function loadSharePage(bumpRenderer = false) {
  if (!shareId.value) {
    transitionToEnded()
    return
  }
  refreshingPage.value = true
  try {
    const data = await call(
      api.GET('/api/v1/share/{share_id}/page', {
        params: { path: { share_id: shareId.value } },
      }),
    )
    pageData.value = data
    fatalError.value = null
    viewState.value = 'ready'
    document.title = `${data.title} · 只读分享 · Tao Agent`
    if (bumpRenderer) renderKey.value += 1
  } catch (error) {
    handleShareProblem(error)
  } finally {
    refreshingPage.value = false
  }
}

/** 用链接密钥（及可选密码）换取访客 Cookie。 */
async function exchangeSession(password: string | null) {
  if (!shareId.value || !secretRef.value) {
    transitionToEnded()
    return
  }
  const submittingPassword = password !== null
  if (submittingPassword) {
    passwordSubmitting.value = true
    passwordError.value = null
  } else {
    viewState.value = 'loading'
  }

  try {
    await call(
      api.POST('/api/v1/share/{share_id}/session', {
        params: { path: { share_id: shareId.value } },
        body: { secret: secretRef.value, password },
      }),
    )
    passwordInput.value = ''
    passwordError.value = null
    remainingAttempts.value = null
    await loadSharePage()
  } catch (error) {
    handleShareProblem(error, submittingPassword)
  } finally {
    passwordSubmitting.value = false
  }
}

/** 提交访客输入的访问密码。 */
async function submitPassword() {
  if (passwordSubmitting.value || lockRemaining.value > 0) return
  const pwd = passwordInput.value.trim()
  if (!pwd) {
    passwordError.value = '请输入访问密码'
    return
  }
  await exchangeSession(pwd)
}

/** 锁定倒计时结束后返回密码输入态。 */
function backToPasswordInput() {
  passwordError.value = null
  remainingAttempts.value = null
  viewState.value = 'password_required'
}

/** 重试当前访客页（用于维护暂停或网络异常恢复）。 */
async function retryGuestPage() {
  if (secretRef.value) {
    await exchangeSession(null)
  } else {
    viewState.value = 'loading'
    await loadSharePage(true)
  }
}

/** 处理渲染器在取数或交互途中上报的页面级错误。 */
function handleRendererError(code: string) {
  if (code === 'SHARE_ENDED' || code === 'NOT_FOUND') {
    transitionToEnded()
    return
  }
  if (code === 'SHARE_PAUSED') {
    transitionToPaused()
    return
  }
  if (code === 'SHARE_DETACHED') {
    transitionToDetached()
    return
  }
  if (code === 'SHARE_PASSWORD_REQUIRED') {
    pageData.value = null
    viewState.value = secretRef.value ? 'password_required' : 'ended'
    return
  }
  if (code === 'DATA_VERSION_CHANGED') {
    showToast('数据已更新，正在为您刷新页面')
    void loadSharePage(true)
    return
  }
  if (code === 'UNAUTHENTICATED') {
    if (secretRef.value) {
      void exchangeSession(null)
    } else {
      transitionToEnded()
    }
  }
}

/** 初始化或切换分享编号时重新提取密钥并鉴权。 */
async function initGuest() {
  pageData.value = null
  fatalError.value = null
  passwordInput.value = ''
  passwordError.value = null
  remainingAttempts.value = null
  startLockCountdown(null)

  const extracted = consumeSecretFromLocation()
  if (extracted) {
    secretRef.value = extracted
    await exchangeSession(null)
    return
  }

  // 地址栏无 hash（如刷新页面后），尝试沿用已下发的访客会话 Cookie
  viewState.value = 'loading'
  await loadSharePage()
}

watch(
  shareId,
  () => {
    void initGuest()
  },
  { immediate: true },
)
</script>

<template>
  <div class="stage-wash flex h-dvh w-full flex-col overflow-hidden" data-guest-view>
    <!-- 访客顶栏：无侧栏、无主题切换器、无内部导航链接 -->
    <header
      class="z-30 flex h-[54px] shrink-0 items-center justify-between gap-3 border-b border-border bg-card px-4 max-[760px]:px-3"
    >
      <div class="flex min-w-0 items-center gap-2.5">
        <div class="inline-flex shrink-0 items-center gap-2">
          <BrandMark />
          <span class="text-[15px] font-[750] tracking-[-0.02em] whitespace-nowrap">Tao Agent</span>
        </div>

        <template v-if="viewState === 'ready' && pageData">
          <span class="h-4 w-px shrink-0 bg-border" aria-hidden="true" />
          <h1
            data-guest-title
            class="m-0 truncate text-[14.5px] font-[680] text-foreground"
            :title="pageData.title"
          >
            {{ pageData.title }}
          </h1>
          <StatusBadge tone="primary">只读分享</StatusBadge>
          <StatusBadge tone="neutral">V{{ pageData.version_no }}</StatusBadge>
        </template>
        <StatusBadge v-else tone="neutral">只读分享</StatusBadge>
      </div>

      <div
        v-if="viewState === 'ready' && pageData"
        class="flex shrink-0 items-center gap-2 overflow-x-auto"
      >
        <span
          v-if="pageData.data"
          class="hidden text-[12px] whitespace-nowrap text-muted-foreground md:inline"
        >
          文件版本 F{{ pageData.data.file_version_no }} · 上传于
          {{ formatDateTime(pageData.data.uploaded_at) }}
        </span>
        <StatusBadge v-if="pageData.row_scope.length" tone="info" class="hidden sm:inline-flex">
          {{ formatRowScope(pageData.row_scope) }}
        </StatusBadge>
        <Button
          v-if="pageData.calibers.length"
          type="button"
          variant="outline"
          size="sm"
          data-guest-calibers-btn
          @click="calibersOpen = true"
        >
          <BookOpen :size="14" aria-hidden="true" />
          口径说明
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          :disabled="refreshingPage"
          data-guest-refresh-btn
          @click="loadSharePage(true)"
        >
          <RefreshCw
            :size="14"
            :class="refreshingPage && 'animate-spin'"
            aria-hidden="true"
          />
          刷新
        </Button>
      </div>
    </header>

    <!-- 内容区 -->
    <main class="scroll-area flex min-h-0 flex-1 flex-col">
      <!-- 1. 加载态 -->
      <div
        v-if="viewState === 'loading'"
        class="mx-auto my-auto w-full max-w-[460px] p-6"
        data-guest-state="loading"
      >
        <div class="rounded-2xl border border-border bg-card p-6 shadow-[var(--as-shadow-card)]">
          <SkeletonBlock :lines="4" :line-height="18" label="正在验证分享链接" />
        </div>
      </div>

      <!-- 2. 需要访问密码（严禁显示看板名称） -->
      <div
        v-else-if="viewState === 'password_required'"
        class="mx-auto my-auto w-full max-w-[440px] p-5"
        data-guest-state="password_required"
      >
        <form
          class="flex flex-col gap-4 rounded-2xl border border-border bg-card p-6 shadow-[var(--as-shadow-panel)]"
          @submit.prevent="submitPassword"
        >
          <div class="flex flex-col items-center gap-2 text-center">
            <div class="grid size-12 place-items-center rounded-2xl bg-accent text-primary">
              <Lock :size="22" aria-hidden="true" />
            </div>
            <h2 class="m-0 text-[17px] font-[700]">受密码保护的只读分享</h2>
            <p class="m-0 text-[13px] text-muted-foreground">
              请输入分享人提供的访问密码以查看内容。
            </p>
          </div>

          <NoticeBar
            v-if="passwordError"
            tone="danger"
            data-guest-password-error
          >
            {{ passwordError }}
            <template v-if="remainingAttempts !== null">
              （还可尝试 {{ remainingAttempts }} 次）
            </template>
          </NoticeBar>

          <FormField label="访问密码" for-id="guest-share-password">
            <div class="relative">
              <Input
                id="guest-share-password"
                v-model="passwordInput"
                name="share_password"
                :type="showPassword ? 'text' : 'password'"
                autocomplete="current-password"
                placeholder="请输入访问密码"
                class="pr-9"
              />
              <button
                type="button"
                :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                class="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground"
                @click="showPassword = !showPassword"
              >
                <EyeOff v-if="showPassword" :size="15" aria-hidden="true" />
                <Eye v-else :size="15" aria-hidden="true" />
              </button>
            </div>
          </FormField>

          <Button
            type="submit"
            class="w-full"
            data-guest-password-submit
            :disabled="passwordSubmitting"
            :aria-busy="passwordSubmitting"
          >
            <LoaderCircle
              v-if="passwordSubmitting"
              :size="14"
              class="animate-spin"
              aria-hidden="true"
            />
            {{ passwordSubmitting ? '正在验证…' : '验证并查看' }}
          </Button>
        </form>
      </div>

      <!-- 3. 连续输错 5 次：单访客暂停 15 分钟倒计时 -->
      <div
        v-else-if="viewState === 'locked'"
        class="mx-auto my-auto w-full max-w-[440px] p-5"
        data-guest-state="locked"
      >
        <div
          role="alert"
          class="flex flex-col items-center gap-3 rounded-2xl border border-warn-line bg-warn p-6 text-center text-warn-ink shadow-[var(--as-shadow-card)]"
        >
          <Clock :size="28" aria-hidden="true" />
          <h2 class="m-0 text-[17px] font-[700]">尝试次数过多，已暂时暂停</h2>
          <p class="m-0 text-[13px] leading-[1.6]">
            <template v-if="lockRemaining > 0">
              请在 <strong data-guest-lock-countdown>{{ formatDuration(lockRemaining) }}</strong> 后再试。
            </template>
            <template v-else>暂停时间已结束，您现在可以重新输入密码。</template>
          </p>
          <p class="m-0 text-[12px] opacity-85">
            此限制仅针对您当前浏览会话，不会影响其他访问者。
          </p>
          <Button
            v-if="lockRemaining === 0 && secretRef"
            type="button"
            variant="outline"
            size="sm"
            data-guest-lock-retry
            @click="backToPasswordInput"
          >
            重新输入密码
          </Button>
        </div>
      </div>

      <!-- 4. 中性永久失效态（绝不透露看板名和具体失效原因） -->
      <div
        v-else-if="viewState === 'ended'"
        class="mx-auto my-auto w-full max-w-[440px] p-5"
        data-guest-state="ended"
      >
        <div
          role="alert"
          class="flex flex-col items-center gap-3 rounded-2xl border border-danger-line bg-danger p-6 text-center text-danger-ink shadow-[var(--as-shadow-card)]"
        >
          <ShieldAlert :size="28" aria-hidden="true" />
          <h2 class="m-0 text-[17px] font-[700]">链接已失效</h2>
          <p class="m-0 text-[13px] leading-[1.6]">
            该分享链接已失效，请联系分享人重新分享。
          </p>
        </div>
      </div>

      <!-- 5. 数据源维护暂停态（维护结束后自动恢复） -->
      <div
        v-else-if="viewState === 'paused'"
        class="mx-auto my-auto w-full max-w-[440px] p-5"
        data-guest-state="paused"
      >
        <div
          role="alert"
          class="flex flex-col items-center gap-3 rounded-2xl border border-warn-line bg-warn p-6 text-center text-warn-ink shadow-[var(--as-shadow-card)]"
        >
          <TriangleAlert :size="28" aria-hidden="true" />
          <h2 class="m-0 text-[17px] font-[700]">数据源维护中</h2>
          <p class="m-0 text-[13px] leading-[1.6]">
            当前数据源正在维护，暂无法读取数据。维护结束后原链接将自动恢复，请稍后再试。
          </p>
          <Button type="button" variant="outline" size="sm" @click="retryGuestPage">
            <RefreshCw :size="14" aria-hidden="true" />
            稍后重试
          </Button>
        </div>
      </div>

      <!-- 6. 绑定版本已解除数据绑定 -->
      <div
        v-else-if="viewState === 'detached'"
        class="mx-auto my-auto w-full max-w-[440px] p-5"
        data-guest-state="detached"
      >
        <div
          role="alert"
          class="flex flex-col items-center gap-3 rounded-2xl border border-danger-line bg-danger p-6 text-center text-danger-ink shadow-[var(--as-shadow-card)]"
        >
          <Unlink2 :size="28" aria-hidden="true" />
          <h2 class="m-0 text-[17px] font-[700]">暂时没有数据</h2>
          <p class="m-0 text-[13px] leading-[1.6]">
            该分享绑定的版本已解除数据绑定，当前无法展示数据。请等待分享人重新绑定数据或重新分享。
          </p>
        </div>
      </div>

      <!-- 7. 其他服务或网络异常 -->
      <div
        v-else-if="viewState === 'error'"
        class="mx-auto my-auto w-full max-w-[460px] p-5"
        data-guest-state="error"
      >
        <ErrorState :error="fatalError" @retry="retryGuestPage" />
      </div>

      <!-- 8. 鉴权通过：渲染锁定主题只读画布 -->
      <div
        v-else-if="viewState === 'ready' && pageData"
        class="flex min-h-0 flex-1 flex-col gap-3 p-4 sm:p-5"
        data-guest-state="ready"
      >
        <div
          v-if="pageData.row_scope.length || pageData.data"
          class="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-card/80 px-3.5 py-2 text-[12px] text-muted-foreground"
        >
          <Database :size="13" class="shrink-0 text-primary" aria-hidden="true" />
          <span>当前为只读分享视图，每次刷新均实时查询数据</span>
          <span v-if="pageData.row_scope.length">· 允许范围：{{ formatRowScope(pageData.row_scope) }}</span>
          <span>· {{ pageData.allow_detail ? '允许查看明细' : '仅展示汇总' }}</span>
          <span v-if="pageData.data">
            · 文件版本 F{{ pageData.data.file_version_no }}（{{ formatDateTime(pageData.data.uploaded_at) }}）
          </span>
        </div>

        <BoardRenderer
          :key="renderKey"
          :context="rendererContext"
          :page="pageData.page"
          :interaction="pageData.interaction"
          :calibers="pageData.calibers"
          :readonly-guest="true"
          :on-page-error="handleRendererError"
        />
      </div>
    </main>

    <!-- 访客版口径一句话说明弹窗 -->
    <Dialog v-model:open="calibersOpen">
      <DialogContent class="w-[min(94vw,520px)]">
        <DialogHeader>
          <DialogTitle class="flex items-center gap-2">
            <BookOpen :size="16" class="text-primary" aria-hidden="true" />
            口径说明
          </DialogTitle>
          <DialogDescription>
            以下为本页面涉及指标的业务口径说明。
          </DialogDescription>
        </DialogHeader>
        <div v-if="pageData?.calibers.length" class="flex flex-col gap-2.5">
          <div
            v-for="item in pageData.calibers"
            :key="item.term"
            class="rounded-xl border border-border bg-secondary/50 p-3.5"
          >
            <p class="m-0 text-[13.5px] font-[650] text-foreground">{{ item.term }}</p>
            <p class="m-0 mt-1 text-[12.5px] leading-[1.6] text-muted-foreground">
              {{ item.statement }}
            </p>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>
