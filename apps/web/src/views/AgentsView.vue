<script setup lang="ts">
/** 智能体管理页面：提供智能体列表展示、组合式弹窗新建/编辑及危险删除确认。 */
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  Badge,
  Button,
  Card,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FormField,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Textarea,
} from '@agent-studio/ui'
import { Plus } from '@lucide/vue'
import { onMounted, reactive, ref } from 'vue'
import EmptyState from '@/components/EmptyState.vue'
import { useConfigStore } from '@/stores/config'
import type { AgentItem } from '@/types/spec'

/** Reka SelectItem 不允许空字符串 value，映射「跟随默认模型」。 */
const FOLLOW_DEFAULT = '__follow_default__'

const config = useConfigStore()

const intro = ref('为不同业务场景设置字段别名、查询规则和模型。')
const dialogOpen = ref(false)
const editingId = ref('')
const feedback = ref('')
const saving = ref(false)

const deleteTarget = ref<AgentItem | null>(null)
const deleteError = ref('')

const form = reactive({
  name: '',
  description: '',
  modelId: '',
  systemPrompt: '',
  knowledgeText: '',
  fieldAliasesText: '',
  defaultPageSize: '20',
})

function modelBadgeLabel(modelId: string) {
  if (!modelId) return '跟随默认模型'
  if (modelId === 'offline') return '离线演示'
  return config.models.find((m) => m.id === modelId)?.name || '已绑模型'
}

/** 打开编辑弹窗；未传入 item 时初始化为空的新建表单。 */
function openEditor(item?: AgentItem) {
  editingId.value = item?.id || ''
  feedback.value = ''
  form.name = item?.name || ''
  form.description = item?.description || ''
  form.modelId = item?.modelId || ''
  form.systemPrompt = item?.systemPrompt || ''
  form.knowledgeText = (item?.knowledge || []).join('\n')
  form.fieldAliasesText = Object.entries(item?.fieldAliases || {})
    .map(([k, v]) => `${k}=${v}`)
    .join('\n')
  form.defaultPageSize = String(item?.defaultPageSize ?? 20)
  dialogOpen.value = true
}

/**
 * 将多行 `别名=表头` 文本解析为映射对象。
 * @throws 任一非空行不符合 `别名=表头` 格式时抛出提示错误。
 */
function parseAliases(raw: string): Record<string, string> {
  const entries = raw
    .split('\n')
    .filter((line) => line.trim())
    .map((line) => {
      const pair = line.split('=').map((part) => part.trim())
      if (pair.length !== 2 || pair.some((part) => !part)) {
        throw new Error('请按 别名=表头 填写')
      }
      return pair as [string, string]
    })
  return Object.fromEntries(entries)
}

async function onSubmit() {
  feedback.value = ''
  saving.value = true
  try {
    const payload = {
      name: form.name.trim(),
      description: form.description.trim(),
      modelId: form.modelId,
      systemPrompt: form.systemPrompt.trim(),
      knowledge: form.knowledgeText
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean),
      fieldAliases: parseAliases(form.fieldAliasesText),
      defaultPageSize: Number(form.defaultPageSize),
    }
    await config.saveAgent(payload, editingId.value || undefined)
    dialogOpen.value = false
  } catch (err: unknown) {
    feedback.value = err instanceof Error ? err.message : '保存失败'
  } finally {
    saving.value = false
  }
}

async function confirmDelete() {
  if (!deleteTarget.value) return
  deleteError.value = ''
  try {
    await config.removeAgent(deleteTarget.value.id)
    deleteTarget.value = null
  } catch (err: unknown) {
    deleteError.value = err instanceof Error ? err.message : '删除失败'
    deleteTarget.value = null
  }
}

onMounted(() => {
  config.loadAll().catch((err: unknown) => {
    intro.value = err instanceof Error ? err.message : '加载失败'
  })
})
</script>

<template>
  <main class="mx-auto my-9 max-w-[var(--as-manage-max-width)] px-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="m-0 text-[22px] font-bold text-foreground">智能体管理</h1>
        <p id="intro" class="mt-1.5 mb-0 text-[13.5px] text-muted-foreground">{{ intro }}</p>
      </div>
      <Button id="new" variant="default" @click="openEditor()">
        <Plus :size="16" />
        <span>新建智能体</span>
      </Button>
    </div>

    <p
      v-if="deleteError"
      class="mt-4 rounded-lg border border-destructive/30 bg-[var(--as-danger-soft-bg)] px-3.5 py-2.5 text-[13px] text-[var(--as-danger-soft-ink)]"
      role="alert"
    >
      {{ deleteError }}
    </p>

    <div id="list" class="mt-5 flex flex-col gap-3">
      <EmptyState
        v-if="!config.agents.length"
        variant="list"
        description="还没有智能体，请新建一个助手。"
      />
      <Card
        v-for="item in config.agents"
        :key="item.id"
        class="flex-row items-center justify-between gap-4 px-5 py-4 max-[640px]:flex-col max-[640px]:items-start"
      >
        <div class="min-w-0 flex-1 break-words">
          <div class="flex flex-wrap items-center gap-2">
            <b class="text-[15px] font-semibold text-foreground">{{ item.name }}</b>
            <Badge variant="secondary">{{ modelBadgeLabel(item.modelId) }}</Badge>
            <Badge variant="outline">{{ item.defaultPageSize }} 条/页</Badge>
          </div>
          <p class="mt-1 mb-0 text-[13px] text-muted-foreground">
            {{ item.description || '未填写描述' }}
          </p>
        </div>
        <div class="flex shrink-0 items-center gap-2">
          <Button variant="outline" size="sm" @click="openEditor(item)">编辑</Button>
          <Button
            variant="ghost"
            size="sm"
            class="text-destructive hover:bg-[var(--as-danger-soft-bg)] hover:text-[var(--as-danger-soft-ink)]"
            @click="deleteTarget = item"
          >
            删除
          </Button>
        </div>
      </Card>
    </div>

    <Dialog v-model:open="dialogOpen">
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{{ editingId ? '编辑' : '新建' }}智能体</DialogTitle>
          <DialogDescription>配置智能体的用途、绑定模型与默认分页大小。</DialogDescription>
        </DialogHeader>
        <form
          id="editor"
          class="flex flex-col gap-3.5"
          autocomplete="off"
          @submit.prevent="onSubmit"
        >
          <FormField label="名称" for-id="agent-name">
            <Input id="agent-name" v-model="form.name" name="name" required />
          </FormField>
          <FormField label="描述" for-id="agent-desc">
            <Input id="agent-desc" v-model="form.description" name="description" />
          </FormField>
          <FormField label="绑定模型">
            <Select
              :model-value="form.modelId || FOLLOW_DEFAULT"
              @update:model-value="
                (val) => (form.modelId = val === FOLLOW_DEFAULT ? '' : String(val ?? ''))
              "
            >
              <SelectTrigger aria-label="绑定模型">
                <SelectValue placeholder="请选择绑定模型" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem :value="FOLLOW_DEFAULT">
                  跟随默认模型（未设置时使用离线演示）
                </SelectItem>
                <SelectItem value="offline">始终离线演示</SelectItem>
                <SelectItem v-for="m in config.models" :key="m.id" :value="m.id">
                  {{ m.name }}
                </SelectItem>
              </SelectContent>
            </Select>
          </FormField>
          <FormField label="系统提示词" for-id="agent-prompt">
            <Textarea id="agent-prompt" v-model="form.systemPrompt" name="systemPrompt" rows="3" />
          </FormField>
          <FormField label="业务知识（每行一条）" for-id="agent-knowledge">
            <Textarea id="agent-knowledge" v-model="form.knowledgeText" name="knowledge" rows="3" />
          </FormField>
          <FormField label="字段别名（每行一个 别名=表头）" for-id="agent-aliases">
            <Textarea
              id="agent-aliases"
              v-model="form.fieldAliasesText"
              name="fieldAliases"
              rows="3"
              placeholder="客户=客户名称"
            />
          </FormField>
          <FormField label="每页记录数（1–200）" for-id="agent-page-size">
            <Input
              id="agent-page-size"
              v-model="form.defaultPageSize"
              name="defaultPageSize"
              type="number"
              min="1"
              max="200"
              required
            />
          </FormField>
          <p v-if="feedback" id="feedback" class="m-0 text-[13px] text-destructive break-words">
            {{ feedback }}
          </p>
          <DialogFooter>
            <Button id="cancel" type="button" variant="outline" @click="dialogOpen = false">
              取消
            </Button>
            <Button type="submit" variant="default" :disabled="saving">保存</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>

    <AlertDialog
      :open="Boolean(deleteTarget)"
      @update:open="(val) => !val && (deleteTarget = null)"
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>删除智能体</AlertDialogTitle>
          <AlertDialogDescription>
            {{ deleteTarget ? `确定删除「${deleteTarget.name}」？此操作不可撤销。` : '' }}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <AlertDialogAction variant="destructive" @click="confirmDelete">删除</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </main>
</template>
