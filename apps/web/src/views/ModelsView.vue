<script setup lang="ts">
/** 模型管理页面：管理 OpenAI 兼容模型配置、四种认证方式、连接测试与默认模型标记。 */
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
  Checkbox,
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
} from '@agent-studio/ui'
import { Plus } from '@lucide/vue'
import { computed, onMounted, reactive, ref } from 'vue'
import EmptyState from '@/components/EmptyState.vue'
import { useConfigStore } from '@/stores/config'
import type { ModelItem, ModelPayload } from '@/types/spec'

/** 支持的认证来源：明文密钥、OPENAI_API_KEY、自定义环境变量或无需认证。 */
type AuthMode = 'direct' | 'OPENAI_API_KEY' | 'custom' | ''

/** Reka SelectItem 不允许空字符串 value，映射「无需认证」。 */
const NO_AUTH = '__no_auth__'

const config = useConfigStore()

const intro = ref('配置 OpenAI 兼容服务。默认模型用于没有单独绑定模型的智能体。')
const dialogOpen = ref(false)
const editingId = ref('')
const hasSavedKey = ref(false)
const feedback = ref('')
const testing = ref(false)
const saving = ref(false)

const deleteTarget = ref<ModelItem | null>(null)
const deleteError = ref('')
const formEl = ref<HTMLFormElement | null>(null)

const form = reactive({
  name: '',
  baseUrl: '',
  model: '',
  authMode: 'direct' as AuthMode,
  customKeyEnv: '',
  apiKey: '',
  timeout: '45',
  isDefault: false,
})

/** 按当前所选认证方式展示安全风险或配置提示。 */
const authTip = computed(() => {
  if (form.authMode === 'direct') {
    return '密钥将以明文保存在本机项目的 config/models.json 中。'
  }
  if (form.authMode === 'custom') {
    return '仅填写变量名，例如 AGENT_DEMO_KEY。请勿粘贴密钥。'
  }
  if (form.authMode === 'OPENAI_API_KEY') {
    return '请在启动服务前将密钥设置为 OPENAI_API_KEY 环境变量。'
  }
  return '仅适用于无需 API Key 的服务。'
})

/** 打开模型编辑/新建弹窗，并按已保存配置还原对应认证模式。 */
function openEditor(item?: ModelItem) {
  editingId.value = item?.id || ''
  hasSavedKey.value = Boolean(item?.hasApiKey)
  feedback.value = ''
  form.name = item?.name || ''
  form.baseUrl = item?.baseUrl || ''
  form.model = item?.model || ''
  form.apiKey = ''
  form.timeout = String(item?.timeout ?? 45)
  form.isDefault = Boolean(item?.isDefault)

  if (!item?.id || item.hasApiKey) {
    form.authMode = 'direct'
    form.customKeyEnv = ''
  } else if (item.keyEnv && item.keyEnv !== 'OPENAI_API_KEY') {
    form.authMode = 'custom'
    form.customKeyEnv = item.keyEnv
  } else {
    form.authMode = (item.keyEnv as AuthMode) || ''
    form.customKeyEnv = ''
  }
  dialogOpen.value = true
}

/**
 * 校验表单并组装模型提交载荷（与后端白名单环境变量正则保持一致）。
 * @throws 密钥为空/含非法字符或环境变量名不符合规范时抛出错误。
 */
function buildPayload(): ModelPayload {
  let apiKey = ''
  let keyEnv = ''

  if (form.authMode === 'direct') {
    apiKey = form.apiKey.trim()
    if (!apiKey && !hasSavedKey.value) throw new Error('请填写 API Key')
    if (/[^!-~]/.test(apiKey)) throw new Error('密钥含空格或无效字符')
  } else if (form.authMode === 'custom') {
    keyEnv = form.customKeyEnv.trim()
    if (!/^AGENT_[A-Z0-9_]+_KEY$/.test(keyEnv)) {
      throw new Error(
        '请填写环境变量名，例如 AGENT_DEMO_KEY。中间只能用大写字母、数字和下划线。请勿填写密钥本身。',
      )
    }
  } else if (form.authMode === 'OPENAI_API_KEY') {
    keyEnv = 'OPENAI_API_KEY'
  }

  return {
    name: form.name.trim(),
    baseUrl: form.baseUrl.trim(),
    model: form.model.trim(),
    apiKey,
    keyEnv,
    timeout: Number(form.timeout),
    isDefault: form.isDefault,
  }
}

/** 触发模型连通性测试；编辑态未输入新密钥时传递 savedId 复用原有密钥。 */
async function onTest() {
  if (formEl.value && !formEl.value.reportValidity()) return
  testing.value = true
  feedback.value = '正在测试…'
  try {
    const payload = buildPayload()
    const savedId =
      editingId.value && form.authMode === 'direct' && payload.apiKey === '' ? editingId.value : ''
    const result = await config.testModel(payload, savedId)
    feedback.value = `连接成功，JSON 验证通过 · ${result.ms} ms`
  } catch (err: unknown) {
    feedback.value = err instanceof Error ? err.message : '测试失败'
  } finally {
    testing.value = false
  }
}

/** 保存模型配置；编辑态未重填密钥时启用 keepKey 保留原密钥。 */
async function onSubmit() {
  feedback.value = ''
  saving.value = true
  try {
    const payload = buildPayload()
    const keepKey = Boolean(editingId.value && form.authMode === 'direct' && payload.apiKey === '')
    await config.saveModel(payload, editingId.value || undefined, keepKey)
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
    await config.removeModel(deleteTarget.value.id)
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
        <h1 class="m-0 text-[22px] font-bold text-foreground">模型管理</h1>
        <p id="intro" class="mt-1.5 mb-0 text-[13.5px] text-muted-foreground">{{ intro }}</p>
      </div>
      <Button id="new" variant="default" @click="openEditor()">
        <Plus :size="16" />
        <span>新建模型</span>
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
        v-if="!config.models.length"
        variant="list"
        description="尚未配置模型。工作台当前可使用离线示例。"
      />
      <Card
        v-for="item in config.models"
        :key="item.id"
        class="flex-row items-center justify-between gap-4 px-5 py-4 max-[640px]:flex-col max-[640px]:items-start"
      >
        <div class="min-w-0 flex-1 break-words">
          <div class="flex flex-wrap items-center gap-2">
            <b class="text-[15px] font-semibold text-foreground">{{ item.name }}</b>
            <Badge v-if="item.isDefault" variant="default">默认</Badge>
            <Badge variant="outline">{{ item.timeout }}s</Badge>
          </div>
          <p class="mt-1 mb-0 text-[13px] text-muted-foreground">
            {{ item.model }} · {{ item.baseUrl }}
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
          <DialogTitle>{{ editingId ? '编辑' : '新建' }}模型</DialogTitle>
          <DialogDescription>
            配置服务地址、模型标识与认证方式，保存前可测试连通性。
          </DialogDescription>
        </DialogHeader>
        <form
          id="editor"
          ref="formEl"
          class="flex flex-col gap-3.5"
          autocomplete="off"
          @submit.prevent="onSubmit"
        >
          <FormField label="名称" for-id="model-name">
            <Input id="model-name" v-model="form.name" name="name" required />
          </FormField>
          <FormField label="Base URL" for-id="model-url">
            <Input
              id="model-url"
              v-model="form.baseUrl"
              name="baseUrl"
              type="url"
              placeholder="https://api.openai.com/v1"
              required
            />
          </FormField>
          <FormField label="模型 ID" for-id="model-id">
            <Input id="model-id" v-model="form.model" name="model" required />
          </FormField>
          <FormField label="认证方式" :hint="authTip">
            <Select
              :model-value="form.authMode || NO_AUTH"
              @update:model-value="
                (val) => {
                  form.authMode = (val === NO_AUTH ? '' : String(val ?? '')) as AuthMode
                  feedback = ''
                }
              "
            >
              <SelectTrigger id="auth" aria-label="认证方式">
                <SelectValue placeholder="请选择认证方式" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="direct">直接保存 API Key</SelectItem>
                <SelectItem value="OPENAI_API_KEY">使用 OPENAI_API_KEY 环境变量</SelectItem>
                <SelectItem value="custom">使用自定义环境变量</SelectItem>
                <SelectItem :value="NO_AUTH">无需认证</SelectItem>
              </SelectContent>
            </Select>
          </FormField>
          <FormField v-if="form.authMode === 'custom'" label="自定义环境变量名" for-id="model-env">
            <Input
              id="model-env"
              v-model="form.customKeyEnv"
              name="keyEnv"
              placeholder="例如 AGENT_DEMO_KEY"
              required
            />
          </FormField>
          <FormField v-if="form.authMode === 'direct'" label="API Key" for-id="model-key">
            <Input
              id="model-key"
              v-model="form.apiKey"
              name="apiKey"
              type="password"
              autocomplete="new-password"
              :required="!hasSavedKey"
              :placeholder="hasSavedKey ? '已保存，留空沿用原密钥' : '请输入 API Key'"
            />
          </FormField>
          <FormField label="超时秒数（1–180）" for-id="model-timeout">
            <Input
              id="model-timeout"
              v-model="form.timeout"
              name="timeout"
              type="number"
              min="1"
              max="180"
              required
            />
          </FormField>
          <Checkbox v-model="form.isDefault">设为默认模型</Checkbox>
          <p v-if="feedback" id="feedback" class="m-0 text-[13px] text-primary break-words">
            {{ feedback }}
          </p>
          <DialogFooter class="sm:justify-between">
            <Button id="cancel" type="button" variant="outline" @click="dialogOpen = false">
              取消
            </Button>
            <div class="flex items-center justify-end gap-2">
              <Button
                id="test"
                type="button"
                variant="secondary"
                :disabled="testing"
                @click="onTest"
              >
                {{ testing ? '正在测试…' : '测试连接' }}
              </Button>
              <Button type="submit" variant="default" :disabled="saving">保存</Button>
            </div>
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
          <AlertDialogTitle>删除模型</AlertDialogTitle>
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
