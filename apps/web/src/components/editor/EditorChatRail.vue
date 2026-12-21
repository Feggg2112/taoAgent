<script setup lang="ts">
/**
 * 编辑器左侧轨 1：高保真 AI 对话工作栏（严格 5 段纵向结构）
 * 1. 会话顶栏（Gemini 式下拉菜单 + 新对话 + 收起侧栏）；
 * 2. 数据与实时字段上下文条（数据源浮层 + 「字段 N/M」实时显隐浮层）；
 * 3. 局部滚动消息流（不对称用户气泡 + 06-F 头像 AI 回复 + 可点击定位变更胶囊 + 末条回退 + 快捷试试）；
 * 4. 按需出现的已选组件上下文条；
 * 5. 支持拖拽上传的底部输入框（@ 引用浮层 + 智能体选择 + 发送按钮）。
 */
import { Button, Checkbox, Input } from '@agent-studio/ui'
import {
  ArrowUp,
  AtSign,
  Bot,
  Check,
  ChevronDown,
  Columns3,
  Database,
  FileSpreadsheet,
  PanelLeftClose,
  Paperclip,
  Pencil,
  Plus,
  RotateCcw,
  RotateCw,
  Sparkles,
  Trash2,
  Upload,
  X,
} from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '@/api/client'
import BrandMark from '@/components/BrandMark.vue'
import { showToast } from '@/composables/useToast'
import { useDashboardEditorStore } from '@/stores/editor'

const emit = defineEmits<{
  /** 请求收起左侧二级侧栏。 */
  collapse: []
  /** 请求切换数据集（交外层做换源影响诊断）。 */
  'switch-dataset': [id: string, name: string]
  /** 点击变更胶囊定位并脉冲高亮画布组件。 */
  'locate-node': [nodeId: string]
}>()

const editor = useDashboardEditorStore()

const draftInput = ref('')
const isComposing = ref(false)
const uploadingFile = ref(false)
const dragOverInput = ref(false)
const fileInputRef = ref<HTMLInputElement | null>(null)
const openPop = ref<'' | 'session' | 'dataset' | 'fields' | 'mention' | 'agent'>('')
const renamingConvId = ref<string | null>(null)
const renameDraft = ref('')
const listScrollRef = ref<HTMLDivElement | null>(null)
const rootRef = ref<HTMLElement | null>(null)

const activeConversation = computed(
  () =>
    editor.conversations.find((c) => c.id === editor.activeConversationId) ??
    editor.conversations[0] ??
    null,
)

const availableFields = computed(() => editor.activeDatasetDescriptor?.allowedColumns ?? [])
const visibleFieldCount = computed(
  () => availableFields.value.filter((f) => editor.isFieldVisibleInTable(f)).length,
)
const hasHiddenFields = computed(
  () => availableFields.value.length > 0 && visibleFieldCount.value < availableFields.value.length,
)
const currentNodes = computed(() => editor.currentPage?.nodes ?? [])

const activeAgentName = computed(() => {
  if (!editor.selectedAgentId) return editor.agents[0]?.name || '分析助手'
  return editor.agents.find((a) => a.id === editor.selectedAgentId)?.name || '分析助手'
})

const quickSuggestions = [
  '换成柱状图',
  '增加客户搜索框',
  '加粗金额列',
  '切换深色商务蓝主题',
] as const

watch(
  () => editor.messages.length,
  async () => {
    await nextTick()
    if (listScrollRef.value) {
      listScrollRef.value.scrollTop = listScrollRef.value.scrollHeight
    }
  },
)

function startRename(convId: string, currentTitle: string) {
  renamingConvId.value = convId
  renameDraft.value = currentTitle
}

async function commitRename(convId: string) {
  const clean = renameDraft.value.trim()
  renamingConvId.value = null
  if (clean) {
    await editor.renameConversation(convId, clean)
  }
}

function insertFieldMention(field: string) {
  draftInput.value = `${draftInput.value}${draftInput.value && !draftInput.value.endsWith(' ') ? ' ' : ''}「${field}」`
  openPop.value = ''
}

function lockNodeMention(nodeId: string) {
  editor.selectedNodeId = nodeId
  openPop.value = ''
}

function showAllFields() {
  for (const field of availableFields.value) {
    if (!editor.isFieldVisibleInTable(field)) {
      editor.toggleTableField(field)
    }
  }
}

async function uploadAndAttachFile(file: File) {
  if (editor.isDemo) {
    showToast('请先登录并创建个人看板后再上传表格文件')
    return
  }
  if (!/\.(xlsx|csv)$/i.test(file.name)) {
    showToast('仅支持上传 .xlsx 或 .csv 表格文件')
    return
  }
  uploadingFile.value = true
  try {
    const uploaded = await api.uploadFile(file)
    const firstSheet = uploaded.sheets?.[0]?.name ?? ''
    const displayName = (uploaded.name || file.name).replace(/\.(xlsx|csv)$/i, '')
    const createdDs = await api.createFileDataset({
      name: displayName,
      fileId: uploaded.id,
      sheetName: firstSheet,
    })
    editor.datasets = [createdDs, ...editor.datasets]
    openPop.value = ''
    emit('switch-dataset', createdDs.id, createdDs.name)
    showToast(`已上传并挂载「${createdDs.name}」`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '上传文件失败')
  } finally {
    uploadingFile.value = false
  }
}

function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) void uploadAndAttachFile(file)
}

function onComposerDrop(event: DragEvent) {
  dragOverInput.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) void uploadAndAttachFile(file)
}

async function handleSend() {
  const text = draftInput.value.trim()
  if (!text || editor.chatSending) return
  const targetPrefix = editor.selectedNode
    ? `针对「${editor.selectedNode.title || editor.selectedNode.id}」：`
    : ''
  const payload = text.includes('针对「') ? text : `${targetPrefix}${text}`
  draftInput.value = ''
  openPop.value = ''
  await editor.sendChat(payload)
}

function handleTextareaKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !isComposing.value) {
    event.preventDefault()
    void handleSend()
  }
}

const lastUserMessage = computed(() => {
  for (let i = editor.messages.length - 1; i >= 0; i--) {
    if (editor.messages[i].role === 'user') return editor.messages[i].content
  }
  return ''
})

const lastAssistantMessageId = computed(() => {
  for (let i = editor.messages.length - 1; i >= 0; i--) {
    if (editor.messages[i].role === 'assistant') return editor.messages[i].id
  }
  return ''
})

function handleOutsideClick(event: MouseEvent) {
  if (!openPop.value) return
  const target = event.target as Node | null
  if (rootRef.value && target && !rootRef.value.contains(target)) {
    openPop.value = ''
  }
}

function handleEscKey(event: KeyboardEvent) {
  if (event.key === 'Escape' && openPop.value) {
    openPop.value = ''
  }
}

onMounted(() => {
  document.addEventListener('click', handleOutsideClick)
  document.addEventListener('keydown', handleEscKey)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', handleOutsideClick)
  document.removeEventListener('keydown', handleEscKey)
})
</script>

<template>
  <div ref="rootRef" class="flex h-full min-h-0 flex-col bg-card">
    <input
      ref="fileInputRef"
      type="file"
      accept=".xlsx,.csv"
      class="hidden"
      @change="onFileChange"
    />
    <!-- 1. 会话顶栏（46px：Gemini 式下拉 + 新对话 + 收起侧栏） -->
    <div
      class="relative flex h-[46px] flex-none items-center justify-between gap-1 border-b border-border px-3"
    >
      <div class="relative min-w-0">
        <button
          type="button"
          class="flex max-w-[205px] cursor-pointer items-center gap-1.5 rounded-[8px] border border-transparent bg-transparent px-2 py-[5px] text-left text-[13.5px] font-[650] text-foreground transition-colors hover:border-border hover:bg-secondary hover:text-primary"
          @click.stop="openPop = openPop === 'session' ? '' : 'session'"
        >
          <span class="truncate">{{ activeConversation?.title || '新对话' }}</span>
          <ChevronDown :size="14" class="shrink-0 opacity-65" />
        </button>

        <!-- Gemini 式会话菜单浮层 -->
        <div
          v-if="openPop === 'session'"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] left-0 w-[276px] p-1.5"
        >
          <div class="as-pop-fixed">
            <div class="px-2.5 pt-1 pb-1 text-[11px] font-semibold text-muted-foreground">
              本看板历史会话（{{ editor.conversations.length }}）
            </div>
          </div>
          <div class="as-pop-scroll">
            <div
              v-for="conv in editor.conversations"
              :key="conv.id"
              class="group/s flex items-center gap-1.5 rounded-[8px] px-[5px] py-[3px] transition-colors"
              :class="conv.id === editor.activeConversationId ? 'bg-accent' : 'hover:bg-secondary'"
            >
              <Input
                v-if="renamingConvId === conv.id"
                :model-value="renameDraft"
                class="h-7 flex-1 border-primary text-xs"
                @update:model-value="(v) => (renameDraft = v)"
                @keydown.enter="commitRename(conv.id)"
                @keydown.escape="renamingConvId = null"
                @blur="commitRename(conv.id)"
              />
              <button
                v-else
                type="button"
                class="min-w-0 flex-1 cursor-pointer truncate border-0 bg-transparent px-1 py-1 text-left text-[13px]"
                :class="
                  conv.id === editor.activeConversationId
                    ? 'font-semibold text-primary'
                    : 'text-foreground'
                "
                @click="
                  () => {
                    editor.selectConversation(conv.id)
                    openPop = ''
                  }
                "
              >
                {{ conv.title }}
              </button>
              <div
                class="flex items-center gap-0.5 transition-opacity"
                :class="
                  conv.id === editor.activeConversationId
                    ? 'opacity-100'
                    : 'opacity-0 group-hover/s:opacity-100'
                "
              >
                <button
                  type="button"
                  class="cursor-pointer rounded-[6px] p-1 text-muted-foreground hover:bg-card hover:text-primary"
                  title="重命名会话"
                  aria-label="重命名会话"
                  @click.stop="startRename(conv.id, conv.title)"
                >
                  <Pencil :size="12.5" />
                </button>
                <button
                  type="button"
                  class="cursor-pointer rounded-[6px] p-1 text-muted-foreground hover:bg-card hover:text-destructive disabled:opacity-35"
                  :disabled="editor.conversations.length <= 1"
                  title="删除会话"
                  aria-label="删除会话"
                  @click.stop="editor.deleteConversation(conv.id)"
                >
                  <Trash2 :size="12.5" />
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="flex shrink-0 items-center gap-0.5">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          class="size-7.5"
          :disabled="editor.messages.length === 0"
          title="开启新对话"
          aria-label="开启新对话"
          @click="editor.createNewConversation()"
        >
          <Plus :size="15" />
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          class="size-7.5"
          title="收起侧栏"
          aria-label="收起侧栏"
          @click="emit('collapse')"
        >
          <PanelLeftClose :size="15" />
        </Button>
      </div>
    </div>

    <!-- 2. 数据与实时字段上下文条（42px） -->
    <div
      class="relative flex h-[42px] flex-none items-center justify-between gap-1.5 border-b border-border bg-secondary px-3 text-xs"
    >
      <!-- 数据源附件胶囊与向下展开浮层 -->
      <div class="relative min-w-0">
        <button
          type="button"
          class="inline-flex max-w-[162px] cursor-pointer items-center gap-1.5 rounded-[8px] border border-[color-mix(in_srgb,var(--primary)_24%,transparent)] bg-accent px-2 py-1 text-xs font-medium text-primary transition-colors hover:border-primary/50"
          @click.stop="openPop = openPop === 'dataset' ? '' : 'dataset'"
        >
          <Paperclip :size="13" class="shrink-0" />
          <span class="truncate">{{ editor.activeDatasetDescriptor?.name || '选择数据集' }}</span>
          <ChevronDown :size="12" class="shrink-0 opacity-75" />
        </button>

        <div
          v-if="openPop === 'dataset'"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] left-0 w-[264px] p-1.5"
        >
          <div class="as-pop-fixed">
            <button
              v-if="!editor.isDemo"
              type="button"
              class="as-pop-upload"
              :disabled="uploadingFile"
              @click="fileInputRef?.click()"
            >
              <Upload :size="13.5" />
              <span>{{ uploadingFile ? '上传并解析中…' : '上传 Excel / CSV' }}</span>
            </button>
            <div class="px-2.5 pt-1.5 pb-1 text-[11px] font-semibold text-muted-foreground">
              当前看板数据源
            </div>
          </div>
          <div class="as-pop-scroll">
            <div
              v-if="editor.datasets.length === 0"
              class="px-2.5 py-3 text-center text-xs text-muted-foreground"
            >
              当前使用内置多页示例数据
            </div>
            <button
              v-for="ds in editor.datasets"
              :key="ds.id"
              type="button"
              class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-[7px] text-left text-[12.5px] transition-colors hover:bg-accent hover:text-primary"
              :class="
                editor.schema.defaultDatasetId === ds.id
                  ? 'bg-accent font-semibold text-primary'
                  : 'text-foreground'
              "
              @click="
                () => {
                  openPop = ''
                  emit('switch-dataset', ds.id, ds.name)
                }
              "
            >
              <Database v-if="ds.isSystem" :size="13.5" class="shrink-0" />
              <FileSpreadsheet v-else :size="13.5" class="shrink-0" />
              <span class="truncate">{{ ds.name }}</span>
              <Check
                v-if="editor.schema.defaultDatasetId === ds.id"
                :size="13"
                class="ml-auto shrink-0 text-primary"
              />
            </button>
          </div>
        </div>
      </div>

      <!-- 实时字段显隐按钮与浮层 -->
      <div class="relative shrink-0">
        <button
          type="button"
          class="inline-flex cursor-pointer items-center gap-1 rounded-[7px] px-2 py-1 text-xs font-medium transition-colors"
          :class="
            hasHiddenFields
              ? 'bg-accent text-primary font-semibold'
              : 'border border-border bg-card text-foreground hover:border-primary/50 hover:bg-accent hover:text-primary'
          "
          :aria-expanded="openPop === 'fields'"
          @click.stop="openPop = openPop === 'fields' ? '' : 'fields'"
        >
          <Columns3 :size="13" />
          <span>字段 {{ visibleFieldCount }}/{{ availableFields.length }}</span>
        </button>

        <div
          v-if="openPop === 'fields'"
          class="as-pop-layer as-pop-down absolute top-[calc(100%+6px)] right-0 w-[238px] p-2.5"
        >
          <div class="as-pop-fixed mb-1.5 flex-row items-center justify-between">
            <span class="text-xs font-semibold text-foreground">实时字段显隐</span>
            <button
              type="button"
              class="cursor-pointer text-[11.5px] font-medium text-primary hover:underline"
              @click="showAllFields"
            >
              全选
            </button>
          </div>
          <div
            v-if="availableFields.length === 0"
            class="py-3 text-center text-xs text-muted-foreground"
          >
            请先绑定数据集
          </div>
          <div v-else class="as-pop-scroll space-y-1">
            <div
              v-for="field in availableFields"
              :key="field"
              class="flex items-center justify-between gap-2 rounded-[8px] px-2 py-1.5 text-xs hover:bg-secondary"
            >
              <span class="truncate font-medium text-foreground">{{ field }}</span>
              <div class="flex shrink-0 items-center gap-2">
                <label
                  class="inline-flex cursor-pointer items-center gap-1 text-[11px] text-muted-foreground"
                >
                  <Checkbox
                    :model-value="editor.isFieldVisibleInTable(field)"
                    @update:model-value="editor.toggleTableField(field)"
                  />
                  明细
                </label>
                <label
                  class="inline-flex cursor-pointer items-center gap-1 text-[11px] text-muted-foreground"
                >
                  <Checkbox
                    :model-value="editor.isFieldInFilterBar(field)"
                    @update:model-value="editor.toggleFilterField(field)"
                  />
                  筛选
                </label>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 3. 对话消息流（独立局部滚动） -->
    <div ref="listScrollRef" class="as-thin-scroll min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5">
      <div
        v-if="editor.messages.length === 0"
        class="rounded-xl border border-dashed border-border bg-secondary/40 p-3.5 text-xs leading-relaxed text-muted-foreground"
      >
        直接描述你想要的看板结构或微调指令，对话与 12 列画布共享同一撤销栈。
      </div>

      <template v-for="msg in editor.messages" :key="msg.id">
        <!-- 用户气泡（右对齐、不对称圆角） -->
        <div
          v-if="msg.role === 'user'"
          class="ml-[18px] rounded-[14px_14px_3px_14px] bg-accent px-[13px] py-2.5 text-[13.5px] leading-[1.55] whitespace-pre-wrap break-words text-foreground animate-[tilePopIn_0.22s_var(--as-ease-out)]"
        >
          {{ msg.content }}
        </div>

        <!-- 错误消息 -->
        <div v-else-if="msg.role === 'error'" class="space-y-2">
          <div class="as-err-box whitespace-pre-wrap break-words">{{ msg.content }}</div>
          <Button
            v-if="lastUserMessage"
            type="button"
            variant="outline"
            size="mini"
            @click="editor.sendChat(lastUserMessage)"
          >
            <RotateCw :size="12" />
            <span>重试上一条</span>
          </Button>
        </div>

        <!-- AI 回复块（26×26 06-F 头像框 + 可点击定位变更胶囊 + 末条回退） -->
        <div v-else class="as-brand-hover py-1 animate-[tilePopIn_0.26s_var(--as-ease-out)]">
          <div class="flex items-center gap-2">
            <div
              class="grid size-[26px] shrink-0 place-items-center rounded-[8px] border border-border bg-secondary"
            >
              <BrandMark :size="20" />
            </div>
            <span class="text-xs font-semibold text-foreground">{{ activeAgentName }}</span>
            <Button
              v-if="msg.id === lastAssistantMessageId && editor.canUndo"
              type="button"
              variant="ghost"
              size="mini"
              class="ml-auto h-6 px-1.5 text-[11.5px]"
              @click="editor.undo()"
            >
              <RotateCcw :size="11.5" />
              <span>回退</span>
            </Button>
          </div>
          <p
            class="mt-1.5 text-[13.5px] leading-[1.6] whitespace-pre-wrap break-words text-foreground"
          >
            {{ msg.content }}
          </p>
          <!-- 最近一条回复附当前页组件定位变更胶囊 -->
          <div
            v-if="msg.id === lastAssistantMessageId && currentNodes.length > 0"
            class="mt-2 flex flex-wrap gap-1.5"
          >
            <button
              v-for="node in currentNodes.slice(0, 4)"
              :key="node.id"
              type="button"
              class="inline-flex cursor-pointer items-center gap-1 rounded-[7px] border border-border bg-secondary px-2 py-[3px] text-xs font-medium text-foreground transition-all hover:-translate-y-px hover:border-primary hover:bg-accent hover:text-primary"
              @click="emit('locate-node', node.id)"
            >
              <Sparkles :size="11" class="text-primary" />
              <span class="max-w-[116px] truncate">{{ node.title || node.id }}</span>
            </button>
          </div>
        </div>
      </template>

      <!-- AI 思考中（06-F 往复编织循环） -->
      <div
        v-if="editor.chatSending"
        class="flex items-center gap-2 py-1 text-xs text-muted-foreground"
      >
        <div
          class="grid size-[26px] shrink-0 place-items-center rounded-[8px] border border-border bg-secondary"
        >
          <BrandMark :size="20" thinking />
        </div>
        <span>AI 正在编排 12 列页面协议…</span>
      </div>

      <!-- 快捷试试建议胶囊 -->
      <div class="pt-1">
        <div class="mb-1.5 text-[11.5px] text-muted-foreground">快捷试试</div>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="hint in quickSuggestions"
            :key="hint"
            type="button"
            class="cursor-pointer rounded-[7px] border border-border bg-card px-2 py-1 text-xs text-foreground transition-colors hover:border-primary/55 hover:bg-accent hover:text-primary"
            @click="editor.sendChat(hint)"
          >
            {{ hint }}
          </button>
        </div>
      </div>
    </div>

    <!-- 4. 已选组件上下文条（按需出现） -->
    <div
      v-if="editor.selectedNode"
      class="mx-3 mb-1.5 flex flex-none items-center justify-between gap-2 rounded-[9px] border border-[color-mix(in_srgb,var(--primary)_28%,var(--border))] bg-accent px-2.5 py-[5px] text-xs"
    >
      <span class="truncate font-medium text-primary">
        已选组件：{{ editor.selectedNode.title || editor.selectedNode.id }}
      </span>
      <button
        type="button"
        class="cursor-pointer rounded p-0.5 text-primary/75 hover:bg-card/60 hover:text-primary"
        title="取消选中"
        aria-label="取消选中组件"
        @click="editor.selectedNodeId = null"
      >
        <X :size="13" />
      </button>
    </div>

    <!-- 5. 底部对话输入框 -->
    <div class="relative mx-3 mt-1.5 mb-3 flex-none">
      <!-- @ 引用向上展开浮层 -->
      <div
        v-if="openPop === 'mention'"
        class="as-pop-layer as-pop-up absolute bottom-[calc(100%+8px)] left-0 w-[252px] p-2"
      >
        <div class="as-pop-fixed">
          <div class="px-1.5 pb-1 text-[11px] font-semibold text-muted-foreground">
            锁定当前页组件
          </div>
        </div>
        <div class="as-pop-scroll max-h-[180px] space-y-1">
          <button
            v-for="node in currentNodes"
            :key="node.id"
            type="button"
            class="flex w-full cursor-pointer items-center justify-between rounded-[8px] px-2 py-1.5 text-left text-xs text-foreground hover:bg-accent hover:text-primary"
            @click="lockNodeMention(node.id)"
          >
            <span class="truncate">{{ node.title || node.id }}</span>
            <span class="text-[10.5px] text-muted-foreground">锁定</span>
          </button>
          <div
            v-if="availableFields.length > 0"
            class="px-1.5 pt-2 pb-1 text-[11px] font-semibold text-muted-foreground"
          >
            插入数据字段
          </div>
          <div class="flex flex-wrap gap-1 px-1 pb-1">
            <button
              v-for="field in availableFields"
              :key="field"
              type="button"
              class="cursor-pointer rounded-[6px] border border-border bg-secondary px-2 py-0.5 text-xs text-foreground hover:border-primary hover:bg-accent hover:text-primary"
              @click="insertFieldMention(field)"
            >
              {{ field }}
            </button>
          </div>
        </div>
      </div>

      <!-- 智能体选择向上展开浮层 -->
      <div
        v-if="openPop === 'agent'"
        class="as-pop-layer as-pop-up absolute bottom-[calc(100%+8px)] left-16 w-[224px] p-1.5"
      >
        <div class="as-pop-fixed px-2 py-1 text-[11px] font-semibold text-muted-foreground">
          切换协作智能体
        </div>
        <div class="as-pop-scroll">
          <button
            v-if="editor.agents.length === 0"
            type="button"
            class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] bg-accent px-2.5 py-1.5 text-left text-xs font-semibold text-primary"
            @click="openPop = ''"
          >
            <Bot :size="13.5" />
            <span>默认分析助手</span>
            <Check :size="13" class="ml-auto" />
          </button>
          <button
            v-for="ag in editor.agents"
            :key="ag.id"
            type="button"
            class="flex w-full cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-1.5 text-left text-xs hover:bg-accent hover:text-primary"
            :class="
              (editor.selectedAgentId || editor.agents[0]?.id) === ag.id
                ? 'bg-accent font-semibold text-primary'
                : 'text-foreground'
            "
            @click="
              () => {
                editor.selectedAgentId = ag.id
                openPop = ''
              }
            "
          >
            <Bot :size="13.5" class="shrink-0" />
            <span class="truncate">{{ ag.name }}</span>
          </button>
        </div>
      </div>

      <div
        class="rounded-[14px] border border-[color-mix(in_srgb,var(--primary)_35%,var(--border))] bg-card p-2.5 shadow-[0_3px_14px_rgba(86,55,192,0.06)] transition-all focus-within:border-primary focus-within:shadow-[0_6px_20px_var(--as-glow)]"
        :class="
          dragOverInput &&
            'border-primary bg-accent shadow-[0_0_0_3px_color-mix(in_srgb,var(--primary)_22%,transparent)]'
        "
        @dragover.prevent="dragOverInput = true"
        @dragleave.self="dragOverInput = false"
        @drop.prevent="onComposerDrop"
      >
        <textarea
          v-model="draftInput"
          rows="2"
          :placeholder="
            editor.selectedNode
              ? `针对「${editor.selectedNode.title || editor.selectedNode.id}」输入修改指令…`
              : '继续对话修改看板（Enter 发送，Shift+Enter 换行）'
          "
          class="block min-h-[54px] w-full resize-none border-0 bg-transparent p-1 text-[13.5px] leading-[1.55] text-foreground placeholder:text-muted-foreground focus:outline-none"
          @compositionstart="isComposing = true"
          @compositionend="isComposing = false"
          @keydown="handleTextareaKeydown"
        />

        <div class="mt-1.5 flex items-center justify-between gap-1.5">
          <div class="flex items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              size="mini"
              @click.stop="openPop = openPop === 'mention' ? '' : 'mention'"
            >
              <AtSign :size="13.5" />
              <span>引用</span>
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="mini"
              class="max-w-[120px]"
              @click.stop="openPop = openPop === 'agent' ? '' : 'agent'"
            >
              <Bot :size="13.5" class="shrink-0" />
              <span class="truncate">{{ activeAgentName }}</span>
            </Button>
          </div>

          <Button
            type="button"
            size="icon"
            class="size-[30px] rounded-[9px]"
            :disabled="!draftInput.trim() || editor.chatSending"
            title="发送指令"
            aria-label="发送指令"
            @click="handleSend"
          >
            <ArrowUp :size="15" />
          </Button>
        </div>
      </div>
    </div>
  </div>
</template>
