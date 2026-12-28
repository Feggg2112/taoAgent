<script setup lang="ts">
/**
 * 低代码看板可视化编辑器主组件（P-06，T-17）：
 * - 宿主控制左侧对话、组件和数据三轨，中央为多页签 12 列画布，选中组件再展开属性栏；
 * - 编辑器草稿状态由 Pinia Store（`useEditorStore`）托管，三类定义改动实时经 `@/protocol` 的 `validateBundle` 校验；
 * - 顶栏提供服务端校验（`POST /draft/validate`）、换绑字段/换数据源（`POST /draft/remap`）与带 `If-Match` 保存草稿（`PUT /draft`，遇 412 提示重载不覆盖）。
 */
import { Button, Dialog, DialogContent, DialogHeader, DialogTitle } from '@agent-studio/ui'
import { useQuery } from '@tanstack/vue-query'
import {
  AlertCircle,
  ArrowLeftRight,
  CheckCircle2,
  Ellipsis,
  Undo2,
  Redo2,
  Code2,
  LayoutGrid,
  LoaderCircle,
  RefreshCw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  X,
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { api, call, callWithRevision, ifMatch } from '@/api/client'
import { isProblem, toProblem } from '@/api/problem'
import { queryClient } from '@/api/query-client'
import type { components } from '@/api/schema'
import NoticeBar from '@/components/NoticeBar.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { showToast } from '@/composables/toast'
import type { ChartVariant, WidgetType } from '@/protocol'
import EditorCanvas from './EditorCanvas.vue'
import EditorLeftSidebar from './EditorLeftSidebar.vue'
import EditorPropertyPanel from './EditorPropertyPanel.vue'
import EditorRemapDialog from './EditorRemapDialog.vue'
import type { DraftDetail, DraftUpdatedPayload, EditorIssueItem, LowCodeEditorProps } from './types'
import { useEditorStore } from './useEditorStore'

type Schemas = components['schemas']

const props = defineProps<LowCodeEditorProps>()

const emit = defineEmits<{
  pageError: [code: string]
  closePanel: []
  confirmCaliber: []
  openChat: []
  /** 草稿经保存、生成计划、换绑或冲突重载产生新修订号后通知宿主。 */
  updated: [next: DraftUpdatedPayload]
}>()

const store = useEditorStore()

const definitionsOpen = ref(false)
const documents = { analysis: '分析计划', page: '页面布局', interaction: '交互联动' } as const
const documentKey = ref<keyof typeof documents>('analysis')

// 历史只覆盖当前草稿修订内的本地定义，服务端版本、口径确认与权限状态不参与回退。
const undoStack = ref<string[]>([])
const redoStack = ref<string[]>([])
const snapshot = computed(() => JSON.stringify({
  analysis: store.analysis, page: store.page, interaction: store.interaction,
}))
const savedSnapshot = ref(snapshot.value)
let restoring: string | null = null
watch([snapshot, () => store.boardId, () => store.revision, () => store.etag],
  ([current, board, revision, etag], [previous, oldBoard, oldRevision, oldEtag]) => {
    if (board !== oldBoard || revision !== oldRevision || etag !== oldEtag) {
      savedSnapshot.value = current
      undoStack.value = []
      redoStack.value = []
    } else if (current !== restoring && current !== previous && store.dirty) {
      undoStack.value.push(previous)
      if (undoStack.value.length > 50) undoStack.value.shift()
      redoStack.value = []
    }
    restoring = null
  },
)
function stepHistory(from: string[], to: string[]) {
  const target = from.pop()
  if (!target) return
  to.push(snapshot.value)
  restoring = target
  const { analysis, page, interaction } = JSON.parse(target)
  store.analysis = analysis
  store.page = page
  store.interaction = interaction
  store.dirty = target !== savedSnapshot.value
  store.serverIssues = []
  store.selectWidget(null)
  if (store.activeHolder?.id !== store.activeContainer.id && store.pages[0]) store.selectPage(store.pages[0].id)
}

// 同步宿主传入的草稿与 ETag；若与 Store 当前已保存修订号一致则跳过，避免打断选中态
watch(
  () => [props.boardId, props.sourceId, props.etag, props.draft.revision] as const,
  ([nextBoardId, nextSourceId, nextEtag, nextRev]) => {
    const sameBoard = store.boardId === nextBoardId && store.sourceId === nextSourceId
    const sameRev = store.revision === nextRev && store.etag === nextEtag
    if (!sameBoard || !sameRev) {
      store.hydrate({
        boardId: nextBoardId,
        sourceId: nextSourceId,
        draft: props.draft,
        etag: nextEtag,
      })
    }
  },
  { immediate: true },
)

/** 获取当前来源的开放表与字段目录（含未给 AI 的字段，手动编辑器均可使用）。 */
const catalogQuery = useQuery(
  {
    queryKey: computed(() => ['editor-source-catalog', store.sourceId]),
    enabled: computed(() => Boolean(store.sourceId)),
    queryFn: ({ signal }) =>
      call(
        api.GET('/api/v1/sources/{source_id}/catalog', {
          params: { path: { source_id: store.sourceId } },
          signal,
        }),
      ),
  },
  queryClient,
)

const catalog = computed<Schemas['CatalogView'] | null>(() => catalogQuery.data.value ?? null)

const pickedField = ref<{ tableId: string; field: Schemas['CatalogFieldView'] } | null>(null)
const issuesDrawerOpen = ref(false)
const remapOpen = ref(false)
const validating = ref(false)
const saving = ref(false)
const reloading = ref(false)
const toolbarError = ref('')

function handleAddWidget(type: WidgetType, chartVariant?: ChartVariant) {
  store.addWidget(type, { chartVariant })
  if (window.innerWidth < 1024) emit('closePanel')
  if (store.mobileDrawer === 'left') {
    store.mobileDrawer = 'none'
  }
}

function handlePickCatalogField(payload: { tableId: string; field: Schemas['CatalogFieldView'] }) {
  pickedField.value = { ...payload }
  if (window.innerWidth < 1024 || store.mobileDrawer === 'left') {
    emit('closePanel')
    store.mobileDrawer = 'right'
  }
}

/** 调用 `POST /boards/{boardId}/draft/validate` 执行服务端完整结构与引用校验并定位问题。 */
async function runServerValidate() {
  if (validating.value || !store.boardId) return
  validating.value = true
  toolbarError.value = ''
  try {
    const res = await call(
      api.POST('/api/v1/boards/{board_id}/draft/validate', {
        params: { path: { board_id: store.boardId } },
        body: {
          page: store.page as unknown as Schemas['PageDoc'],
          interaction: store.interaction as unknown as Schemas['Interaction'],
        },
      }),
    )
    store.setServerIssues(res.errors)
    if (res.errors.length > 0) {
      issuesDrawerOpen.value = true
      showToast(`服务端校验发现 ${res.errors.length} 项问题`, 'error')
    } else {
      showToast('服务端协议校验通过')
    }
  } catch (error) {
    toolbarError.value = isProblem(error) ? error.detail : '校验草稿失败，请稍后重试'
  } finally {
    validating.value = false
  }
}

/** 携带 `If-Match` 调用 `PUT /boards/{boardId}/draft` 保存草稿，遇 412 提示重新加载不悄悄覆盖。 */
async function saveDraft() {
  if (saving.value || !store.boardId) return
  saving.value = true
  toolbarError.value = ''
  try {
    const { data, response } = await api.PUT('/api/v1/boards/{board_id}/draft', {
      params: {
        path: { board_id: store.boardId },
        header: ifMatch(store.etag),
      },
      body: {
        page: store.page as unknown as Schemas['PageDoc'],
        interaction: store.interaction as unknown as Schemas['Interaction'],
      },
    })
    const saved = data as Schemas['DraftSaved']
    const nextEtag = response.headers.get('ETag') ?? `"${saved.revision}"`
    store.markSaved(saved, nextEtag)
    showToast(`草稿已保存（修订 #${saved.revision}）`)
    emit('updated', {
      revision: saved.revision,
      etag: nextEtag,
      draft: store.draftSnapshot,
    })
  } catch (rawError) {
    const error = toProblem(rawError)
    if (isProblem(error, 'REVISION_CONFLICT')) {
      store.setConflict({
        detail: error.detail,
        latestRevision:
          typeof error.details.revision === 'number' ? error.details.revision : null,
        updatedBy:
          typeof error.details.updated_by === 'string' ? error.details.updated_by : null,
      })
      return
    }
    toolbarError.value = isProblem(error) ? error.detail : '保存草稿失败，请稍后重试'
  } finally {
    saving.value = false
  }
}

/** 遇到 412 冲突或换绑后，主动从服务端重新加载最新草稿并回传给宿主。 */
async function reloadLatestDraft() {
  if (reloading.value || !store.boardId) return
  reloading.value = true
  toolbarError.value = ''
  try {
    const res = await callWithRevision(
      api.GET('/api/v1/boards/{board_id}/draft', {
        params: { path: { board_id: store.boardId } },
      }),
    )
    const latest = res.data as DraftDetail
    store.hydrate({
      boardId: store.boardId,
      sourceId: store.sourceId,
      draft: latest,
      etag: res.revision,
    })
    showToast(`已重新加载最新草稿（修订 #${latest.revision}）`)
    emit('updated', {
      revision: latest.revision,
      etag: res.revision,
      draft: latest,
    })
  } catch (error) {
    toolbarError.value = isProblem(error) ? error.detail : '重新加载草稿失败，请稍后重试'
  } finally {
    reloading.value = false
  }
}

function handlePlanUpdated(payload: DraftUpdatedPayload) {
  emit('updated', payload)
}

function handleRemapped(payload: { revision: number; etag: string }) {
  emit('updated', payload)
  void reloadLatestDraft()
}

function locateIssue(issue: EditorIssueItem) {
  store.setMode('edit')
  store.focusIssue(issue)
}
</script>

<template>
  <div
    class="flex min-h-0 flex-1 flex-col overflow-hidden bg-background"
    data-lowcode-editor
  >
    <Teleport :disabled="!toolHost" :to="toolHost ?? 'body'">
      <div v-show="store.mode === 'edit'" class="flex items-center gap-1" data-editor-toolbar>
        <div class="flex rounded-lg border border-border">
          <Button size="icon" class="size-7" variant="ghost" aria-label="撤销" :disabled="!undoStack.length || saving" @click="stepHistory(undoStack, redoStack)"><Undo2 :size="14" /></Button>
          <Button size="icon" class="size-7" variant="ghost" aria-label="重做" :disabled="!redoStack.length || saving" @click="stepHistory(redoStack, undoStack)"><Redo2 :size="14" /></Button>
        </div>
        <Button size="sm" class="px-2" variant="ghost" @click="definitionsOpen = true"><Code2 :size="14" />三类定义</Button>
        <Button size="icon" class="size-7" variant="ghost" aria-label="草稿工具" popovertarget="draft-tools">
          <Ellipsis :size="16" />
        </Button>
        <div id="draft-tools" popover="auto" class="fixed inset-auto top-14 right-4 m-0 max-w-[calc(100vw-32px)] rounded-xl border border-border bg-card p-3 text-foreground shadow-lg">
          <div class="flex flex-wrap items-center gap-2">
        <!-- 实时协议校验状态胶囊（由 @/protocol validateBundle 驱动） -->
        <button
          type="button"
          data-editor-validation-badge
          class="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-[600] transition-colors"
          :class="
            store.blockingIssueCount > 0
              ? 'border-danger-line bg-danger text-danger-ink'
              : store.allIssues.length > 0
                ? 'border-warn-line bg-warn text-warn-ink'
                : 'border-ok-line bg-ok text-ok-ink'
          "
          popovertarget="draft-tools" popovertargetaction="hide"
          @click="issuesDrawerOpen = !issuesDrawerOpen"
        >
          <AlertCircle v-if="store.allIssues.length > 0" :size="13" aria-hidden="true" />
          <CheckCircle2 v-else :size="13" aria-hidden="true" />
          <span v-if="store.blockingIssueCount > 0">
            {{ store.blockingIssueCount }} 项校验错误
          </span>
          <span v-else-if="store.allIssues.length > 0">
            {{ store.allIssues.length }} 项待完善
          </span>
          <span v-else>协议校验通过</span>
        </button>

        <StatusBadge v-if="store.dirty" tone="warn" data-editor-dirty-badge>
          未保存改动
        </StatusBadge>
        <span class="hidden font-mono text-[11.5px] text-muted-foreground sm:inline">
          修订 #{{ store.revision }}
        </span>

        <Button
          type="button"
          size="sm"
          variant="outline"
          data-editor-validate-btn
          :disabled="validating"
          @click="runServerValidate"
        >
          <LoaderCircle v-if="validating" :size="13" class="animate-spin" aria-hidden="true" />
          <ShieldCheck v-else :size="13" aria-hidden="true" />
          校验草稿
        </Button>

        <Button
          type="button"
          size="sm"
          variant="outline"
          data-editor-remap-btn
          @click="remapOpen = true"
        >
          <ArrowLeftRight :size="13" aria-hidden="true" />
          换绑数据
        </Button>

          </div>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          class="px-2"
          title="保存草稿"
          aria-label="保存草稿"
          data-editor-save-btn
          :disabled="saving || Boolean(store.conflictInfo)"
          @click="saveDraft"
        >
          <LoaderCircle v-if="saving" :size="13" class="animate-spin" aria-hidden="true" />
          <Save v-else :size="13" aria-hidden="true" />
          <span v-if="store.dirty">保存草稿</span>
        </Button>
      </div>
    </Teleport>

    <!-- 412 修订号冲突阻断提示条（绝不悄悄覆盖，提示重新加载最新草稿） -->
    <div v-if="store.conflictInfo" class="shrink-0 border-b border-border px-3.5 py-2" data-editor-conflict-banner>
      <NoticeBar tone="danger" title="草稿保存冲突（412），已阻止覆盖最新内容">
        <p class="m-0">
          {{ store.conflictInfo.detail }}
          <template v-if="store.conflictInfo.updatedBy">
            （最近修改者：{{
              store.conflictInfo.updatedBy === 'agent' ? '分析助手' : '另一窗口/用户'
            }}
            <template v-if="store.conflictInfo.latestRevision != null">
              ，最新修订 #{{ store.conflictInfo.latestRevision }}
            </template>
            ）
          </template>
        </p>
        <template #actions>
          <Button
            type="button"
            size="sm"
            variant="outline"
            data-editor-reload-conflict
            :disabled="reloading"
            @click="reloadLatestDraft"
          >
            <RefreshCw :size="13" :class="reloading && 'animate-spin'" aria-hidden="true" />
            重新加载最新草稿
          </Button>
        </template>
      </NoticeBar>
    </div>

    <div v-if="toolbarError" class="shrink-0 border-b border-border px-3.5 py-2">
      <NoticeBar tone="danger">{{ toolbarError }}</NoticeBar>
    </div>

    <!-- 校验错误定位面板（点击条目直接选中对应组件/页签） -->
    <section
      v-if="issuesDrawerOpen && store.allIssues.length > 0"
      class="max-h-44 shrink-0 overflow-y-auto border-b border-border bg-secondary/40 px-3.5 py-2.5"
      data-editor-issues-panel
    >
      <div class="mb-1.5 flex items-center justify-between">
        <span class="text-[12px] font-[700] text-foreground">
          校验定位列表（点击跳转到对应组件或页签）
        </span>
        <button
          type="button"
          class="rounded p-0.5 text-muted-foreground hover:text-foreground"
          aria-label="收起校验问题列表"
          @click="issuesDrawerOpen = false"
        >
          <X :size="13" aria-hidden="true" />
        </button>
      </div>
      <ul class="m-0 flex list-none flex-col gap-1 p-0">
        <li v-for="(issue, idx) in store.allIssues" :key="idx">
          <button
            type="button"
            :data-issue-item="issue.rule"
            class="flex w-full flex-wrap items-center gap-2 rounded-lg border border-border bg-card px-2.5 py-1.5 text-left text-[12px] hover:border-primary/40"
            @click="locateIssue(issue)"
          >
            <StatusBadge :tone="issue.draftOk ? 'warn' : 'danger'">{{ issue.rule }}</StatusBadge>
            <span class="text-foreground">{{ issue.message }}</span>
            <span v-if="issue.widgetId" class="font-mono text-[11px] text-muted-foreground">
              组件 {{ issue.widgetId }}
            </span>
            <span v-if="issue.path" class="ml-auto font-mono text-[11px] text-muted-foreground">
              {{ issue.document }}.{{ issue.path }}
            </span>
          </button>
        </li>
      </ul>
    </section>

    <!-- 主体三栏（桌面三栏，窄屏中间画布 + 底部抽屉切换左右栏） -->
    <div
      class="relative flex min-h-0 flex-1 overflow-hidden"
    >
      <!-- 对话、组件和数据共用一个侧栏位置 -->
      <EditorLeftSidebar
        v-if="panel !== null && store.mode === 'edit'"
        :panel="panel"
        class="w-[clamp(272px,22vw,344px)] shrink-0 max-lg:absolute max-lg:inset-y-0 max-lg:left-0 max-lg:z-20 max-lg:w-[min(344px,100%)] max-lg:shadow-xl"
        :catalog="catalog"
        :catalog-loading="catalogQuery.isPending.value"
        :catalog-error="catalogQuery.error.value"
        @add-widget="handleAddWidget"
        @pick-field="handlePickCatalogField"
        @retry-catalog="catalogQuery.refetch()"
      >
        <button type="button" class="rounded-md p-1 hover:bg-secondary" aria-label="收起侧栏" @click="emit('closePanel')"><X :size="15" /></button>
      </EditorLeftSidebar>

      <!-- 中央 12 列画布与实时预览 -->
      <EditorCanvas :render-key="renderKey" @page-error="emit('pageError', $event)" @confirm-caliber="emit('confirmCaliber')" @open-chat="emit('openChat')" />

      <!-- 选中组件后才为属性栏分配宽度 -->
      <EditorPropertyPanel
        v-if="store.selectedWidget && store.mode === 'edit'"
        class="hidden w-[280px] shrink-0 lg:flex"
        :catalog="catalog"
        :picked-field="pickedField"
        @plan-updated="handlePlanUpdated"
      />

      <!-- 窄屏底部快捷浮条（< 1024px 时出现，切为底部抽屉） -->
      <div
        class="fixed right-4 bottom-4 z-30 flex items-center gap-2 lg:hidden"
        v-if="store.mode === 'edit' && !railOpen && (!toolHost || store.selectedWidget)"
        data-editor-mobile-bar
      >
        <Button
          type="button"
          size="sm"
          variant="outline"
          class="bg-card shadow-[var(--as-shadow-popover)]"
          v-if="!toolHost"
          @click="store.mobileDrawer = store.mobileDrawer === 'left' ? 'none' : 'left'"
        >
          <LayoutGrid :size="14" aria-hidden="true" />
          组件 / 数据
        </Button>
        <Button
          type="button"
          size="sm"
          class="shadow-[var(--as-shadow-popover)]"
          @click="store.mobileDrawer = store.mobileDrawer === 'right' ? 'none' : 'right'"
        >
          <SlidersHorizontal :size="14" aria-hidden="true" />
          属性 / 联动
        </Button>
      </div>

      <!-- 窄屏底部抽屉容器 -->
      <div
        v-if="store.mode === 'edit' && store.mobileDrawer !== 'none'"
        class="fixed inset-0 z-40 flex flex-col justify-end bg-[var(--as-backdrop)] lg:hidden"
        data-editor-mobile-drawer
        @click.self="store.mobileDrawer = 'none'"
      >
        <div
          class="flex max-h-[82dvh] flex-col overflow-hidden rounded-t-2xl border-t border-border bg-card shadow-[var(--as-shadow-dialog)]"
        >
          <div class="flex shrink-0 items-center justify-between border-b border-border px-4 py-2.5">
            <span class="text-[13.5px] font-[700]">
              {{ store.mobileDrawer === 'left' ? '组件库与数据目录' : '属性与交互配置' }}
            </span>
            <Button
              type="button"
              size="icon"
              variant="ghost"
              class="size-7"
              aria-label="关闭底部抽屉"
              @click="store.mobileDrawer = 'none'"
            >
              <X :size="15" aria-hidden="true" />
            </Button>
          </div>
          <div class="flex min-h-0 flex-1 flex-col overflow-hidden">
            <EditorLeftSidebar
              v-if="store.mobileDrawer === 'left'"
              class="flex-1 border-r-0"
              :catalog="catalog"
              :catalog-loading="catalogQuery.isPending.value"
              :catalog-error="catalogQuery.error.value"
              @add-widget="handleAddWidget"
              @pick-field="handlePickCatalogField"
              @retry-catalog="catalogQuery.refetch()"
            />
            <EditorPropertyPanel
              v-else
              class="flex-1 border-l-0"
              :catalog="catalog"
              :picked-field="pickedField"
              @plan-updated="handlePlanUpdated"
            />
          </div>
        </div>
      </div>
    </div>

    <!-- 换绑字段 / 换数据源弹窗 -->
    <Dialog v-model:open="definitionsOpen">
      <DialogContent class="w-[min(94vw,760px)]">
        <DialogHeader><DialogTitle>三类定义</DialogTitle></DialogHeader>
        <div class="flex gap-2">
          <Button v-for="(label, key) in documents" :key="key" size="sm"
            :variant="documentKey === key ? 'default' : 'outline'" @click="documentKey = key">{{ label }}</Button>
        </div>
        <div class="scroll-area max-h-[60dvh]">
          <p v-for="(issue, index) in store.allIssues.filter(item => item.document === documentKey)" :key="index" class="text-xs text-warn-ink">{{ issue.path }} · {{ issue.message }}</p>
          <pre class="rounded-lg bg-secondary p-3 text-xs whitespace-pre-wrap break-all">{{ JSON.stringify(store[documentKey], null, 2) }}</pre>
        </div>
      </DialogContent>
    </Dialog>
    <EditorRemapDialog v-model:open="remapOpen" @remapped="handleRemapped" />
  </div>
</template>
