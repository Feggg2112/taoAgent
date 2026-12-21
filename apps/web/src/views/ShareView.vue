<script setup lang="ts">
/**
 * 访客只读快照分享页（`/share/:token`）：
 * - 窗体内 `100dvh` 独立滚动舞台（`.fullscreen-stage`），严格锁定发布时的色系与已解析深浅外观，
 *   绝不读写访客个人偏好，离开页自动无痕还原；
 * - 右上角毛玻璃只读快照浮标（不含编辑/导航/对话/原文件下载入口）；
 * - 高保真居中 `420px` 密码门禁与失效/撤销/过期状态反馈。
 */
import { Button, Input } from '@agent-studio/ui'
import { Lock, ShieldAlert } from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, ApiHttpError, type PublicSharePayload } from '@/api/client'
import BrandMark from '@/components/BrandMark.vue'
import type { DashboardDataAdapter, DatasetDescriptor, DatasetQueryPayload } from '@/protocol'
import { DashboardRenderer } from '@/renderer'
import { useThemeStore } from '@/stores/theme'

const route = useRoute()
const theme = useThemeStore()

const token = computed(() => String(route.params.token || ''))
const loading = ref(true)
const errorState = ref<{ status: number; message: string } | null>(null)
const payload = ref<PublicSharePayload | null>(null)
const activePageId = ref('')

// 密码门禁状态
const shareSession = ref('')
const passwordInput = ref('')
const passwordError = ref('')
const verifying = ref(false)

const accentNameMap: Record<string, string> = {
  violet: '星云紫',
  blue: '商务蓝',
  emerald: '翡翠青',
  amber: '琥珀橙',
}

const snapshotBadgeText = computed(() => {
  if (!payload.value) return '访客只读快照'
  const acc = accentNameMap[payload.value.publishedAccent] || payload.value.publishedAccent
  const mode = payload.value.publishedMode === 'dark' ? '深色' : '浅色'
  return `访客只读快照 · V${payload.value.versionNumber} · ${acc} · ${mode}`
})

/** 访客只读快照查询适配器：仅请求 `/api/public/shares/{token}/query`。 */
const snapshotAdapter = computed<DashboardDataAdapter>(() => {
  const currentToken = token.value
  const sessionHeader = shareSession.value
  return {
    async query(datasetId: string, queryPayload: DatasetQueryPayload) {
      return api.queryPublicShare(currentToken, { datasetId, ...queryPayload }, sessionHeader)
    },
    async distinctValues(datasetId: string, field: string) {
      const res = await api.queryPublicShare(
        currentToken,
        {
          datasetId,
          groupBy: [field],
          metrics: [{ op: 'count', field: null, label: '_cnt' }],
          sort: [{ field, direction: 'asc' }],
          page: 1,
          pageSize: 100,
        },
        sessionHeader,
      )
      return res.rows
        .map((r) => r[0])
        .filter(
          (v): v is string | number | boolean =>
            v !== null && v !== undefined && String(v).trim() !== '',
        )
        .map((v) => String(v))
    },
  }
})

const datasetsMap = computed<Record<string, DatasetDescriptor>>(
  () => payload.value?.datasetsMeta ?? {},
)

async function loadShare() {
  loading.value = true
  errorState.value = null
  try {
    const res = await api.getPublicShare(token.value, shareSession.value)
    payload.value = res
    theme.enterIsolatedTheme(res.publishedAccent, res.publishedMode)
    if (res.schema?.pages?.length) {
      activePageId.value = res.schema.pages[0].id
    }
  } catch (err) {
    if (err instanceof ApiHttpError) {
      errorState.value = { status: err.status, message: err.message }
    } else {
      errorState.value = {
        status: 500,
        message: err instanceof Error ? err.message : '加载分享失败',
      }
    }
  } finally {
    loading.value = false
  }
}

async function submitPassword() {
  if (!passwordInput.value.trim() || verifying.value) return
  verifying.value = true
  passwordError.value = ''
  try {
    const res = await api.verifyPublicSharePassword(token.value, passwordInput.value.trim())
    shareSession.value = res.shareSession
    passwordInput.value = ''
    await loadShare()
  } catch (err) {
    passwordError.value = err instanceof Error ? err.message : '访问密码不正确，请重试'
  } finally {
    verifying.value = false
  }
}

onMounted(() => {
  void loadShare()
})

watch(token, () => {
  shareSession.value = ''
  void loadShare()
})

onBeforeUnmount(() => {
  theme.exitIsolatedTheme()
})
</script>

<template>
  <div class="as-thin-scroll h-dvh overflow-y-auto bg-background text-foreground">
    <!-- 右上角毛玻璃只读快照浮标（不含编辑、对话、返回工作台或原文件下载入口） -->
    <div v-if="payload && !payload.requiresPassword && !errorState" class="as-preview-float">
      <BrandMark :size="18" />
      <span class="text-xs font-semibold text-foreground">
        {{ snapshotBadgeText }}
      </span>
    </div>

    <!-- 加载中 -->
    <div v-if="loading" class="grid h-dvh place-items-center text-sm text-muted-foreground">
      <div class="flex flex-col items-center gap-3">
        <BrandMark :size="36" thinking />
        <span>正在加载冻结只读快照…</span>
      </div>
    </div>

    <!-- 链接失效 / 过期 / 已撤销 -->
    <div v-else-if="errorState" class="grid h-dvh place-items-center p-5">
      <div
        class="w-[min(420px,95vw)] rounded-[16px] border border-border bg-card p-7 text-center shadow-[var(--as-shadow-panel)]"
      >
        <div
          class="mx-auto mb-3 flex size-11 items-center justify-center rounded-xl bg-[var(--as-danger-soft-bg)] text-destructive"
        >
          <ShieldAlert :size="22" />
        </div>
        <h1 class="text-[16.5px] font-bold text-foreground">无法打开此分享链接</h1>
        <p class="mt-2 text-xs leading-relaxed text-muted-foreground">
          {{ errorState.message }}
        </p>
      </div>
    </div>

    <!-- 加密分享居中密码门禁（420px 高保真认证卡） -->
    <div v-else-if="payload?.requiresPassword" class="grid h-dvh place-items-center p-5">
      <div
        class="as-anim-view w-[min(420px,95vw)] space-y-4 rounded-[16px] border border-border bg-card p-7 shadow-[var(--as-shadow-panel)]"
      >
        <div class="flex items-center justify-center gap-2">
          <BrandMark :size="28" />
          <span class="text-[16px] font-bold tracking-[-0.03em] text-foreground">Agent Studio</span>
          <span class="as-brand-tag">SNAPSHOT</span>
        </div>

        <div class="space-y-1 text-center">
          <div
            class="mx-auto mb-2 flex size-10 items-center justify-center rounded-xl bg-accent text-primary"
          >
            <Lock :size="18" />
          </div>
          <h1 class="text-[16.5px] font-bold text-foreground">请输入访问密码</h1>
          <p class="text-xs text-muted-foreground">
            「{{ payload.dashboardTitle }}」已开启只读快照密码保护
          </p>
        </div>

        <form class="flex flex-col gap-3" @submit.prevent="submitPassword">
          <Input
            :model-value="passwordInput"
            type="password"
            placeholder="输入访问密码后按回车"
            aria-label="分享访问密码"
            @update:model-value="(v) => (passwordInput = v)"
          />
          <div v-if="passwordError" role="alert" class="as-err-box">
            {{ passwordError }}
          </div>
          <Button type="submit" :disabled="verifying" class="h-9.5 w-full">
            {{ verifying ? '验证中…' : '验证并查看只读看板' }}
          </Button>
        </form>
      </div>
    </div>

    <!-- 纯净只读快照多页看板（锁定发布主题，隐藏所有编辑手柄与虚线框） -->
    <main
      v-else-if="payload?.schema"
      class="mx-auto max-w-[1600px] px-[clamp(14px,2vw,28px)] pt-[18px] pb-12"
    >
      <DashboardRenderer
        v-model:active-page-id="activePageId"
        :schema="payload.schema"
        mode="share"
        :data-adapter="snapshotAdapter"
        :datasets="datasetsMap"
      />
    </main>
  </div>
</template>
