<script setup lang="ts">
/**
 * 管理员 AI 模型配置工作台（P-24）。
 *
 * - 双栏结构：左栏供应商列表（展示协议、启停、密钥「已设置/未设置」、模型数），右栏详情与模型列表；
 * - 密钥只写不回显，更新带 `If-Match`（`provider.revision`）；
 * - 「获取模型列表」（`POST /fetch-models`）与「能力检测」（`POST /checks`）均经 Worker 异步执行并轮询 `GET /tasks/{id}`；
 * - 模型启停、设为默认、调整推理档位走 `PATCH /api/v1/admin/models/{id}`，所有门禁判断严格以接口返回和报错为准，不前端自行推断。
 */
import { Button, Checkbox, Input, Label } from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  Activity,
  Cpu,
  Download,
  KeyRound,
  LoaderCircle,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Star,
} from '@lucide/vue'
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { api, call, ifMatch } from '@/api/client'
import { isAbort, isProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import NoticeBar from '@/components/NoticeBar.vue'
import PageHeader from '@/components/PageHeader.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import ProviderDialog from './ProviderDialog.vue'
import {
  ALL_EFFORTS,
  CHECK_STATUS_META,
  EFFORT_LABELS,
  pollTaskUntilSettled,
  PROTOCOL_LABELS,
  type ModelEffort,
} from './presets'

type Schemas = components['schemas']

/** 加载全部供应商及名下模型。 */
const providersQuery = useQuery(
  {
    queryKey: ['admin-model-providers'],
    queryFn: ({ signal }) => call(api.GET('/api/v1/admin/model-providers', { signal })),
  },
  queryClient,
)

const providers = computed<Schemas['ModelProviderDetail'][]>(
  () => providersQuery.data.value?.items ?? [],
)

const selectedProviderId = ref<string | null>(null)
const modelSearch = ref('')
const actionError = ref('')

const dialogOpen = ref(false)
const editingProvider = ref<Schemas['ModelProviderDetail'] | null>(null)

/** 只写密钥覆盖编辑态。 */
const rotatingKey = ref(false)
const newApiKey = ref('')
const keySaving = ref(false)
const providerToggling = ref(false)

/** 拉取模型列表与单项能力检测的异步任务状态。 */
const fetchingModelsProviderId = ref<string | null>(null)
const checkingModelIds = ref<Set<string>>(new Set())
const busyModelId = ref<string | null>(null)

/** 手动添加模型面板状态。 */
const addModelOpen = ref(false)
const addModelPending = ref(false)
const newModelForm = reactive({
  modelName: '',
  displayName: '',
  contextWindow: '',
  reasoningLevels: [] as ModelEffort[],
})

/** 单个模型推理档位编辑面板状态。 */
const editingEffortModelId = ref<string | null>(null)
const effortDraft = reactive<{
  levels: ModelEffort[]
  defaultEffort: ModelEffort | null
}>({
  levels: [],
  defaultEffort: null,
})

const pollControllers = new Set<AbortController>()

onBeforeUnmount(() => {
  for (const controller of pollControllers) controller.abort()
  pollControllers.clear()
})

watch(
  providers,
  (list) => {
    if (!list.length) {
      selectedProviderId.value = null
      return
    }
    if (!selectedProviderId.value || !list.some((item) => item.id === selectedProviderId.value)) {
      selectedProviderId.value = list[0]!.id
    }
  },
  { immediate: true },
)

const selectedProvider = computed(
  () => providers.value.find((item) => item.id === selectedProviderId.value) ?? null,
)

const filteredModels = computed<Schemas['ProviderModel'][]>(() => {
  const provider = selectedProvider.value
  if (!provider) return []
  const keyword = modelSearch.value.trim().toLowerCase()
  if (!keyword) return provider.models
  return provider.models.filter(
    (model) =>
      model.display_name.toLowerCase().includes(keyword) ||
      model.model_name.toLowerCase().includes(keyword),
  )
})

function formatDateTime(value: string | null): string {
  if (!value) return '从未'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

async function refreshProviders() {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['admin-model-providers'] }),
    queryClient.invalidateQueries({ queryKey: ['models'] }),
  ])
}

function openCreateDialog() {
  editingProvider.value = null
  actionError.value = ''
  dialogOpen.value = true
}

function openEditDialog(provider: Schemas['ModelProviderDetail']) {
  editingProvider.value = provider
  actionError.value = ''
  dialogOpen.value = true
}

async function handleProviderSaved(saved: Schemas['ModelProviderDetail']) {
  selectedProviderId.value = saved.id
  showToast(editingProvider.value ? '已更新供应商配置' : '已添加模型供应商')
  await refreshProviders()
}

/** 重新填写并覆盖密钥（带 If-Match，不回显）。 */
async function saveRotatedKey() {
  const provider = selectedProvider.value
  const trimmed = newApiKey.value.trim()
  if (!provider || !trimmed || keySaving.value) return
  keySaving.value = true
  actionError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/model-providers/{id}', {
        params: { path: { id: provider.id } },
        headers: ifMatch(provider.revision),
        body: { api_key: trimmed },
      }),
    )
    newApiKey.value = ''
    rotatingKey.value = false
    showToast('接口密钥已加密更新')
    await refreshProviders()
  } catch (error) {
    handleActionError(error, '更新密钥失败')
    if (isProblem(error, 'REVISION_CONFLICT')) await refreshProviders()
  } finally {
    keySaving.value = false
  }
}

/** 启停当前供应商（带 If-Match；是否允许停用由服务端判断）。 */
async function toggleProviderEnabled(provider: Schemas['ModelProviderDetail']) {
  if (providerToggling.value) return
  providerToggling.value = true
  actionError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/model-providers/{id}', {
        params: { path: { id: provider.id } },
        headers: ifMatch(provider.revision),
        body: { is_enabled: !provider.is_enabled },
      }),
    )
    showToast(provider.is_enabled ? '已停用供应商' : '已启用供应商')
    await refreshProviders()
  } catch (error) {
    handleActionError(error, '切换供应商状态失败')
    if (isProblem(error, 'REVISION_CONFLICT')) await refreshProviders()
  } finally {
    providerToggling.value = false
  }
}

/** 触发 Worker 获取供应商模型列表并轮询任务状态。 */
async function fetchProviderModels(provider: Schemas['ModelProviderDetail']) {
  if (fetchingModelsProviderId.value === provider.id) return
  fetchingModelsProviderId.value = provider.id
  actionError.value = ''
  const controller = new AbortController()
  pollControllers.add(controller)

  try {
    const taskRef = await call(
      api.POST('/api/v1/admin/model-providers/{id}/fetch-models', {
        params: { path: { id: provider.id } },
        signal: controller.signal,
      }),
    )
    const detail = await pollTaskUntilSettled(taskRef.task_id, { signal: controller.signal })
    await refreshProviders()
    if (detail.status === 'finished') {
      showToast('已同步供应商模型列表')
    } else if (detail.status === 'failed') {
      actionError.value = `获取模型列表失败（${detail.error_code ?? 'TASK_FAILED'}），请检查地址与密钥后重试`
    } else {
      actionError.value = '获取模型列表任务已取消'
    }
  } catch (error) {
    if (!isAbort(error)) handleActionError(error, '获取模型列表失败')
  } finally {
    pollControllers.delete(controller)
    if (fetchingModelsProviderId.value === provider.id) {
      fetchingModelsProviderId.value = null
    }
  }
}

/** 手动添加一条模型记录。 */
async function submitManualModel() {
  const provider = selectedProvider.value
  const modelName = newModelForm.modelName.trim()
  if (!provider || !modelName || addModelPending.value) return

  const rawWindow = newModelForm.contextWindow.trim()
  let contextWindow: number | null = null
  if (rawWindow) {
    const parsed = Number(rawWindow)
    if (!Number.isInteger(parsed) || parsed <= 0) {
      actionError.value = '上下文窗口须为正整数（留空表示由接口默认）'
      return
    }
    contextWindow = parsed
  }

  addModelPending.value = true
  actionError.value = ''
  try {
    await call(
      api.POST('/api/v1/admin/model-providers/{id}/models', {
        params: { path: { id: provider.id } },
        body: {
          model_name: modelName,
          display_name: newModelForm.displayName.trim() || null,
          context_window: contextWindow,
          reasoning_levels: [...newModelForm.reasoningLevels],
        },
      }),
    )
    newModelForm.modelName = ''
    newModelForm.displayName = ''
    newModelForm.contextWindow = ''
    newModelForm.reasoningLevels = []
    addModelOpen.value = false
    showToast('已添加模型，请先执行三项能力检测')
    await refreshProviders()
  } catch (error) {
    handleActionError(error, '添加模型失败')
  } finally {
    addModelPending.value = false
  }
}

function toggleNewModelEffort(effort: ModelEffort, checked: boolean) {
  const next = new Set(newModelForm.reasoningLevels)
  if (checked) next.add(effort)
  else next.delete(effort)
  newModelForm.reasoningLevels = ALL_EFFORTS.filter((item) => next.has(item))
}

/** 触发 Worker 检测模型的对话、工具调用、结构化输出三项能力并轮询。 */
async function checkModel(model: Schemas['ProviderModel']) {
  if (checkingModelIds.value.has(model.id)) return
  const nextSet = new Set(checkingModelIds.value)
  nextSet.add(model.id)
  checkingModelIds.value = nextSet
  actionError.value = ''

  const controller = new AbortController()
  pollControllers.add(controller)

  try {
    const taskRef = await call(
      api.POST('/api/v1/admin/models/{id}/checks', {
        params: { path: { id: model.id } },
        signal: controller.signal,
      }),
    )
    const detail = await pollTaskUntilSettled(taskRef.task_id, { signal: controller.signal })
    await refreshProviders()
    if (detail.status === 'finished') {
      showToast(`「${model.display_name}」能力检测已完成`)
    } else if (detail.status === 'failed') {
      actionError.value = `「${model.display_name}」检测任务失败（${detail.error_code ?? 'TASK_FAILED'}）`
    }
  } catch (error) {
    if (!isAbort(error)) handleActionError(error, '发起能力检测失败')
  } finally {
    pollControllers.delete(controller)
    const after = new Set(checkingModelIds.value)
    after.delete(model.id)
    checkingModelIds.value = after
  }
}

/** 启停单个模型（以接口报错为准，不前端自行推断阻断）。 */
async function toggleModelEnabled(model: Schemas['ProviderModel']) {
  if (busyModelId.value === model.id) return
  busyModelId.value = model.id
  actionError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/models/{id}', {
        params: { path: { id: model.id } },
        body: { is_enabled: !model.is_enabled },
      }),
    )
    showToast(model.is_enabled ? `已停用「${model.display_name}」` : `已启用「${model.display_name}」`)
    await refreshProviders()
  } catch (error) {
    handleActionError(error, '调整模型状态失败')
  } finally {
    busyModelId.value = null
  }
}

/** 设为全平台默认模型（以接口门禁校验为准）。 */
async function setDefaultModel(model: Schemas['ProviderModel']) {
  if (busyModelId.value === model.id) return
  busyModelId.value = model.id
  actionError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/models/{id}', {
        params: { path: { id: model.id } },
        body: { is_default: true },
      }),
    )
    showToast(`已将「${model.display_name}」设为平台默认模型`)
    await refreshProviders()
  } catch (error) {
    handleActionError(error, '设置默认模型失败')
  } finally {
    busyModelId.value = null
  }
}

function openEffortEditor(model: Schemas['ProviderModel']) {
  if (editingEffortModelId.value === model.id) {
    editingEffortModelId.value = null
    return
  }
  editingEffortModelId.value = model.id
  effortDraft.levels = [...model.reasoning_levels]
  effortDraft.defaultEffort = model.default_effort
}

function toggleDraftEffort(effort: ModelEffort, checked: boolean) {
  const next = new Set(effortDraft.levels)
  if (checked) next.add(effort)
  else next.delete(effort)
  effortDraft.levels = ALL_EFFORTS.filter((item) => next.has(item))
  if (effortDraft.defaultEffort && !effortDraft.levels.includes(effortDraft.defaultEffort)) {
    effortDraft.defaultEffort = effortDraft.levels[0] ?? null
  }
}

async function saveModelEffort(model: Schemas['ProviderModel']) {
  if (busyModelId.value === model.id) return
  busyModelId.value = model.id
  actionError.value = ''
  try {
    await call(
      api.PATCH('/api/v1/admin/models/{id}', {
        params: { path: { id: model.id } },
        body: {
          reasoning_levels: [...effortDraft.levels],
          default_effort: effortDraft.levels.length ? effortDraft.defaultEffort : null,
        },
      }),
    )
    editingEffortModelId.value = null
    showToast(`已更新「${model.display_name}」推理档位`)
    await refreshProviders()
  } catch (error) {
    handleActionError(error, '更新推理档位失败')
  } finally {
    busyModelId.value = null
  }
}

function handleActionError(error: unknown, fallback: string) {
  actionError.value = isProblem(error) ? error.detail : fallback
}
</script>

<template>
  <div
    data-admin-models-view
    class="flex min-h-0 flex-1 flex-col overflow-hidden px-5 pt-4 pb-5 max-[760px]:px-3"
  >
    <PageHeader
      title="AI 配置"
      description="配置模型供应商与接口密钥（只写不回显），经 Worker 完成三项能力检测后启用并设为默认。"
    >
      <template #actions>
        <Button type="button" size="sm" variant="outline" @click="refreshProviders()">
          <RefreshCw :size="14" aria-hidden="true" />
          刷新
        </Button>
        <Button type="button" size="sm" data-add-provider-btn @click="openCreateDialog">
          <Plus :size="14" aria-hidden="true" />
          添加供应商
        </Button>
      </template>
    </PageHeader>

    <NoticeBar
      v-if="actionError"
      data-models-action-error
      class="mb-3 shrink-0"
      tone="danger"
      title="操作未完成"
    >
      <p class="m-0">{{ actionError }}</p>
    </NoticeBar>

    <SkeletonBlock
      v-if="providersQuery.isPending.value"
      :lines="5"
      :line-height="44"
      label="正在加载模型供应商"
    />

    <ErrorState
      v-else-if="providersQuery.isError.value"
      :error="providersQuery.error.value"
      :retrying="providersQuery.isRefetching.value"
      @retry="providersQuery.refetch()"
    />

    <EmptyState
      v-else-if="!providers.length"
      title="还没有配置模型供应商"
      description="添加预设或自定义模型供应商，经三项能力检测通过后即可向助手开放模型。"
      :icon="Cpu"
    >
      <Button type="button" size="sm" @click="openCreateDialog">
        <Plus :size="14" aria-hidden="true" />
        添加供应商
      </Button>
    </EmptyState>

    <!-- 284px : 1fr 双栏工作台（窄屏切单列） -->
    <div
      v-else
      class="grid min-h-0 flex-1 grid-cols-[284px_1fr] gap-4 overflow-hidden max-[960px]:grid-cols-1 max-[960px]:overflow-y-auto"
    >
      <!-- 左栏：供应商列表 -->
      <aside
        aria-label="供应商列表"
        class="scroll-area flex flex-col gap-2 rounded-2xl border border-border bg-card p-3 shadow-[var(--as-shadow-card)]"
      >
        <div class="flex items-center justify-between px-1 pb-1 text-[12px] font-semibold text-muted-foreground">
          <span>供应商（{{ providers.length }}）</span>
        </div>

        <button
          v-for="item in providers"
          :key="item.id"
          type="button"
          :data-provider-item="item.id"
          class="flex flex-col gap-1.5 rounded-xl border p-3 text-left transition-colors"
          :class="
            selectedProviderId === item.id
              ? 'border-primary bg-accent/60'
              : 'border-border bg-card hover:bg-secondary/60'
          "
          @click="selectedProviderId = item.id; rotatingKey = false; newApiKey = ''; actionError = ''"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="truncate text-[13.5px] font-semibold text-foreground">{{ item.name }}</span>
            <StatusBadge :tone="item.is_enabled ? 'ok' : 'neutral'">
              {{ item.is_enabled ? '已启用' : '已停用' }}
            </StatusBadge>
          </div>
          <div class="flex flex-wrap items-center gap-1.5 text-[11.5px] text-muted-foreground">
            <span>{{ PROTOCOL_LABELS[item.protocol] }}</span>
            <span>·</span>
            <span :data-provider-key-status="item.id">
              密钥：{{ item.has_key ? '已设置' : '未设置' }}
            </span>
          </div>
          <div class="flex items-center justify-between text-[11.5px] text-muted-foreground">
            <span>共 {{ item.models.length }} 个模型</span>
            <span
              v-if="item.models.some((m) => m.is_default)"
              class="inline-flex items-center gap-0.5 font-semibold text-primary"
            >
              <Star :size="11" aria-hidden="true" />
              含默认模型
            </span>
          </div>
        </button>
      </aside>

      <!-- 右栏：供应商详情与名下模型 -->
      <main
        v-if="selectedProvider"
        class="scroll-area flex flex-col gap-4 pr-0.5"
      >
        <!-- 上卡：供应商基本信息与只写密钥盒 -->
        <section
          :data-provider-detail="selectedProvider.id"
          class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]"
        >
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <h2 class="m-0 text-[16px] font-bold text-foreground">{{ selectedProvider.name }}</h2>
                <StatusBadge tone="neutral">{{ PROTOCOL_LABELS[selectedProvider.protocol] }}</StatusBadge>
                <StatusBadge :tone="selectedProvider.is_enabled ? 'ok' : 'neutral'">
                  {{ selectedProvider.is_enabled ? '已启用' : '已停用' }}
                </StatusBadge>
              </div>
              <p class="m-0 mt-1 break-all font-mono text-[12px] text-muted-foreground">
                {{ selectedProvider.base_url }}
              </p>
            </div>

            <div class="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-edit-provider-btn
                @click="openEditDialog(selectedProvider)"
              >
                <Pencil :size="13" aria-hidden="true" />
                编辑
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-toggle-provider-btn
                :disabled="providerToggling"
                @click="toggleProviderEnabled(selectedProvider)"
              >
                {{ selectedProvider.is_enabled ? '停用供应商' : '启用供应商' }}
              </Button>
              <Button
                type="button"
                size="sm"
                data-fetch-models-btn
                :disabled="fetchingModelsProviderId === selectedProvider.id"
                @click="fetchProviderModels(selectedProvider)"
              >
                <LoaderCircle
                  v-if="fetchingModelsProviderId === selectedProvider.id"
                  :size="13"
                  class="animate-spin"
                  aria-hidden="true"
                />
                <Download v-else :size="13" aria-hidden="true" />
                {{ fetchingModelsProviderId === selectedProvider.id ? '获取中…' : '获取模型列表' }}
              </Button>
            </div>
          </div>

          <!-- 密钥只写盒（绝不回显明文） -->
          <div
            data-key-masked-box
            class="flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-border bg-secondary/50 px-3 py-2.5 text-[12.5px]"
          >
            <div class="flex items-center gap-2">
              <KeyRound :size="14" class="shrink-0 text-primary" aria-hidden="true" />
              <div>
                <span class="font-semibold text-foreground">接口密钥：</span>
                <span :class="selectedProvider.has_key ? 'text-ok-ink' : 'text-warn-ink'">
                  {{ selectedProvider.has_key ? '已设置（后端加密托管，不回显）' : '未设置' }}
                </span>
              </div>
            </div>
            <div class="flex items-center gap-2">
              <template v-if="!rotatingKey">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  data-rotate-key-btn
                  @click="rotatingKey = true; newApiKey = ''"
                >
                  {{ selectedProvider.has_key ? '重新填写' : '填写密钥' }}
                </Button>
              </template>
              <form
                v-else
                class="flex flex-wrap items-center gap-1.5"
                @submit.prevent="saveRotatedKey"
              >
                <Input
                  v-model="newApiKey"
                  data-rotate-key-input
                  type="password"
                  autocomplete="new-password"
                  placeholder="输入新接口密钥"
                  class="h-8 w-[220px] text-[12.5px]"
                  :disabled="keySaving"
                />
                <Button
                  type="submit"
                  size="sm"
                  data-rotate-key-save
                  :disabled="keySaving || !newApiKey.trim()"
                >
                  保存密钥
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  :disabled="keySaving"
                  @click="rotatingKey = false; newApiKey = ''"
                >
                  取消
                </Button>
              </form>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-muted-foreground">
            <span>默认推理强度：{{ EFFORT_LABELS[selectedProvider.default_effort] }}</span>
            <span>上次拉取列表：{{ formatDateTime(selectedProvider.models_fetched_at) }}</span>
            <span>修订号：#{{ selectedProvider.revision }}</span>
          </div>
        </section>

        <!-- 下卡：名下模型列表与三项能力检测 -->
        <section class="flex flex-col gap-3 rounded-2xl border border-border bg-card p-4 shadow-[var(--as-shadow-card)]">
          <div class="flex flex-wrap items-center justify-between gap-2.5">
            <div>
              <h3 class="m-0 text-[15px] font-bold text-foreground">
                名下模型（{{ selectedProvider.models.length }}）
              </h3>
              <p class="m-0 mt-0.5 text-[12px] text-muted-foreground">
                助手依赖工具调用与结构化输出能力；三项全部检测通过后方可设为平台默认模型。
              </p>
            </div>

            <div class="flex flex-wrap items-center gap-2">
              <div class="relative">
                <Search
                  :size="13"
                  class="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  v-model="modelSearch"
                  data-model-search
                  placeholder="搜索模型名…"
                  class="h-8 w-[190px] pl-8 text-[12.5px]"
                />
              </div>
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-open-manual-model-btn
                @click="addModelOpen = !addModelOpen"
              >
                <Plus :size="13" aria-hidden="true" />
                手动添加模型
              </Button>
            </div>
          </div>

          <!-- 手动添加模型表单 -->
          <form
            v-if="addModelOpen"
            data-manual-model-form
            class="flex flex-col gap-3 rounded-xl border border-border bg-secondary/50 p-3"
            @submit.prevent="submitManualModel"
          >
            <div class="grid grid-cols-3 gap-2.5 max-[760px]:grid-cols-1">
              <div class="flex flex-col gap-1">
                <Label for="manual-model-id" class="text-[12px]">模型标识（model_name）*</Label>
                <Input
                  id="manual-model-id"
                  v-model="newModelForm.modelName"
                  data-manual-model-name
                  placeholder="例如：gpt-4.1"
                  :disabled="addModelPending"
                />
              </div>
              <div class="flex flex-col gap-1">
                <Label for="manual-model-display" class="text-[12px]">展示名称（可选）</Label>
                <Input
                  id="manual-model-display"
                  v-model="newModelForm.displayName"
                  data-manual-model-display
                  placeholder="例如：GPT-4.1"
                  :disabled="addModelPending"
                />
              </div>
              <div class="flex flex-col gap-1">
                <Label for="manual-model-ctx" class="text-[12px]">上下文窗口（可选）</Label>
                <Input
                  id="manual-model-ctx"
                  v-model="newModelForm.contextWindow"
                  data-manual-model-ctx
                  placeholder="例如：128000"
                  :disabled="addModelPending"
                />
              </div>
            </div>

            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-3 text-[12px]">
                <span class="font-medium text-muted-foreground">支持的推理档位：</span>
                <label
                  v-for="effort in ALL_EFFORTS"
                  :key="effort"
                  class="inline-flex cursor-pointer items-center gap-1.5"
                >
                  <Checkbox
                    :model-value="newModelForm.reasoningLevels.includes(effort)"
                    :disabled="addModelPending"
                    @update:model-value="toggleNewModelEffort(effort, Boolean($event))"
                  />
                  <span>{{ EFFORT_LABELS[effort] }}</span>
                </label>
              </div>
              <div class="flex items-center gap-1.5">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  :disabled="addModelPending"
                  @click="addModelOpen = false"
                >
                  取消
                </Button>
                <Button
                  type="submit"
                  size="sm"
                  data-manual-model-submit
                  :disabled="addModelPending || !newModelForm.modelName.trim()"
                >
                  添加
                </Button>
              </div>
            </div>
          </form>

          <EmptyState
            v-if="!filteredModels.length"
            title="暂无模型"
            description="点击上方「获取模型列表」从供应商同步，或点击「手动添加模型」登记模型标识。"
            :icon="Cpu"
          />

          <!-- 模型条目列表 -->
          <div v-else class="flex flex-col gap-2.5">
            <article
              v-for="model in filteredModels"
              :key="model.id"
              :data-model-row="model.id"
              class="flex flex-col gap-2.5 rounded-xl border border-border bg-card p-3.5 transition-colors hover:border-primary/30"
            >
              <div class="flex flex-wrap items-start justify-between gap-2.5">
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="text-[14px] font-bold text-foreground">{{ model.display_name }}</span>
                    <span class="font-mono text-[12px] text-muted-foreground">{{ model.model_name }}</span>
                    <StatusBadge v-if="model.is_default" data-default-badge tone="primary" :icon="Star">
                      平台默认
                    </StatusBadge>
                    <StatusBadge :tone="model.is_enabled ? 'ok' : 'neutral'">
                      {{ model.is_enabled ? '已启用' : '未启用' }}
                    </StatusBadge>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-muted-foreground">
                    <span v-if="model.context_window">
                      上下文 {{ model.context_window.toLocaleString('zh-CN') }} tokens
                    </span>
                    <span>
                      推理档位：
                      {{
                        model.reasoning_levels.length
                          ? model.reasoning_levels.map((lv) => EFFORT_LABELS[lv]).join(' / ')
                          : '不支持'
                      }}
                    </span>
                    <span v-if="model.default_effort">
                      默认档位：{{ EFFORT_LABELS[model.default_effort] }}
                    </span>
                  </div>
                </div>

                <div class="flex flex-wrap items-center gap-1.5">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    :data-check-model-btn="model.id"
                    :disabled="checkingModelIds.has(model.id)"
                    @click="checkModel(model)"
                  >
                    <LoaderCircle
                      v-if="checkingModelIds.has(model.id)"
                      :size="13"
                      class="animate-spin"
                      aria-hidden="true"
                    />
                    <Activity v-else :size="13" aria-hidden="true" />
                    {{ checkingModelIds.has(model.id) ? '检测中…' : '能力检测' }}
                  </Button>

                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    :data-effort-model-btn="model.id"
                    @click="openEffortEditor(model)"
                  >
                    推理档位
                  </Button>

                  <Button
                    type="button"
                    size="sm"
                    :variant="model.is_enabled ? 'outline' : 'default'"
                    :data-toggle-model-btn="model.id"
                    :disabled="busyModelId === model.id"
                    @click="toggleModelEnabled(model)"
                  >
                    {{ model.is_enabled ? '停用' : '启用' }}
                  </Button>

                  <Button
                    v-if="!model.is_default"
                    type="button"
                    size="sm"
                    variant="outline"
                    :data-default-model-btn="model.id"
                    :disabled="busyModelId === model.id"
                    @click="setDefaultModel(model)"
                  >
                    <Star :size="12" aria-hidden="true" />
                    设为默认
                  </Button>
                </div>
              </div>

              <!-- 三项能力检测状态与耗时 -->
              <div
                class="grid grid-cols-3 gap-2 rounded-lg border border-border/80 bg-secondary/40 p-2 text-[12px] max-[640px]:grid-cols-1"
              >
                <div class="flex items-center justify-between gap-2 px-1">
                  <span class="text-muted-foreground">对话能力</span>
                  <StatusBadge
                    :data-check-chat="model.id"
                    :tone="CHECK_STATUS_META[model.checks.chat].tone"
                  >
                    {{ CHECK_STATUS_META[model.checks.chat].label }}
                  </StatusBadge>
                </div>
                <div class="flex items-center justify-between gap-2 px-1">
                  <span class="text-muted-foreground">工具调用</span>
                  <StatusBadge
                    :data-check-tools="model.id"
                    :tone="CHECK_STATUS_META[model.checks.tools].tone"
                  >
                    {{ CHECK_STATUS_META[model.checks.tools].label }}
                  </StatusBadge>
                </div>
                <div class="flex items-center justify-between gap-2 px-1">
                  <span class="text-muted-foreground">结构化输出</span>
                  <StatusBadge
                    :data-check-structured="model.id"
                    :tone="CHECK_STATUS_META[model.checks.structured].tone"
                  >
                    {{ CHECK_STATUS_META[model.checks.structured].label }}
                  </StatusBadge>
                </div>
              </div>

              <div class="flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-muted-foreground">
                <span>
                  耗时：{{ model.checks.latency_ms != null ? `${model.checks.latency_ms} ms` : '—' }}
                  · 最近检测：{{ formatDateTime(model.checks.checked_at) }}
                </span>
                <span v-if="model.checks.error_code" class="font-medium text-danger-ink">
                  错误代码：{{ model.checks.error_code }}
                </span>
              </div>

              <!-- 展开调整推理档位 -->
              <div
                v-if="editingEffortModelId === model.id"
                :data-effort-editor="model.id"
                class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-secondary/60 px-3 py-2 text-[12px]"
              >
                <div class="flex flex-wrap items-center gap-3">
                  <span class="font-medium text-foreground">支持档位：</span>
                  <label
                    v-for="effort in ALL_EFFORTS"
                    :key="effort"
                    class="inline-flex cursor-pointer items-center gap-1"
                  >
                    <Checkbox
                      :model-value="effortDraft.levels.includes(effort)"
                      @update:model-value="toggleDraftEffort(effort, Boolean($event))"
                    />
                    <span>{{ EFFORT_LABELS[effort] }}</span>
                  </label>
                  <select
                    v-if="effortDraft.levels.length"
                    v-model="effortDraft.defaultEffort"
                    aria-label="模型默认推理强度"
                    class="h-7 rounded-md border border-input bg-card px-2 text-[12px]"
                  >
                    <option v-for="lv in effortDraft.levels" :key="lv" :value="lv">
                      默认：{{ EFFORT_LABELS[lv] }}
                    </option>
                  </select>
                </div>
                <div class="flex items-center gap-1.5">
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    @click="editingEffortModelId = null"
                  >
                    取消
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    :data-save-effort-btn="model.id"
                    :disabled="busyModelId === model.id"
                    @click="saveModelEffort(model)"
                  >
                    保存档位
                  </Button>
                </div>
              </div>
            </article>
          </div>
        </section>
      </main>
    </div>

    <ProviderDialog
      v-model:open="dialogOpen"
      :provider="editingProvider"
      @saved="handleProviderSaved"
      @conflict="refreshProviders()"
    />
  </div>
</template>
