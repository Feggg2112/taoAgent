<script setup lang="ts">
/**
 * 添加/编辑模型供应商居中弹窗（P-24）。
 *
 * - 新增时支持「预设供应商」模板预填与「自定义供应商」自由填写；
 * - 密钥框严格只写不回显（`type="password"`，无明文显隐开关，提交成功后立即清空）；
 * - 编辑更新时必带 `If-Match` 校验 `provider.revision`，发生 412 冲突时通知父页刷新。
 */
import {
  Button,
  Checkbox,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FormField,
  Input,
  Label,
} from '@agent-studio/ui'
import { LoaderCircle, ShieldCheck } from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import { api, call, ifMatch } from '@/api/client'
import { isProblem } from '@/api/problem'
import type { components } from '@/api/schema'
import NoticeBar from '@/components/NoticeBar.vue'
import {
  ALL_EFFORTS,
  EFFORT_LABELS,
  PROTOCOL_LABELS,
  PROVIDER_PRESETS,
  type ModelEffort,
  type ModelProtocol,
  type ProviderPreset,
} from './presets'

type Schemas = components['schemas']

/** ProviderDialog 组件属性。 */
export interface ProviderDialogProps {
  /** 编辑模式下传入当前供应商；为空表示新增供应商。 */
  provider?: Schemas['ModelProviderDetail'] | null
}

const props = withDefaults(defineProps<ProviderDialogProps>(), {
  provider: null,
})

/** 弹窗开关状态。 */
const open = defineModel<boolean>('open', { required: true })

const emit = defineEmits<{
  /** 新增或修改供应商成功后回传最新供应商详情。 */
  saved: [provider: Schemas['ModelProviderDetail']]
  /** 编辑时遇到 412 修订号冲突，提示父页刷新列表。 */
  conflict: []
}>()

const isEdit = computed(() => props.provider !== null)
const tabMode = ref<'preset' | 'custom'>('preset')
const selectedPresetId = ref<string>(PROVIDER_PRESETS[0]!.id)
const submitting = ref(false)
const submitError = ref('')

const form = reactive({
  name: '',
  protocol: 'openai_compatible' as ModelProtocol,
  baseUrl: '',
  apiKey: '',
  defaultEffort: 'medium' as ModelEffort,
  isEnabled: false,
})

function applyPreset(preset: ProviderPreset) {
  selectedPresetId.value = preset.id
  form.name = preset.name
  form.protocol = preset.protocol
  form.baseUrl = preset.baseUrl
  form.defaultEffort = preset.defaultEffort
}

function resetForm() {
  submitError.value = ''
  form.apiKey = ''
  if (props.provider) {
    tabMode.value = 'custom'
    form.name = props.provider.name
    form.protocol = props.provider.protocol
    form.baseUrl = props.provider.base_url
    form.defaultEffort = props.provider.default_effort
    form.isEnabled = props.provider.is_enabled
    return
  }
  tabMode.value = 'preset'
  form.isEnabled = false
  applyPreset(PROVIDER_PRESETS[0]!)
}

watch(
  [open, () => props.provider],
  ([isOpen]) => {
    if (isOpen) resetForm()
    else form.apiKey = ''
  },
  { immediate: true },
)

function switchTab(next: 'preset' | 'custom') {
  tabMode.value = next
  submitError.value = ''
  if (next === 'custom' && !isEdit.value) {
    form.name = ''
    form.protocol = 'openai_compatible'
    form.baseUrl = ''
    form.defaultEffort = 'off'
  } else if (next === 'preset' && !isEdit.value) {
    const preset =
      PROVIDER_PRESETS.find((item) => item.id === selectedPresetId.value) ?? PROVIDER_PRESETS[0]!
    applyPreset(preset)
  }
}

async function handleSubmit() {
  if (submitting.value) return
  const name = form.name.trim()
  const baseUrl = form.baseUrl.trim()
  if (!name) {
    submitError.value = '请填写供应商名称'
    return
  }
  if (!baseUrl) {
    submitError.value = '请填写接口地址'
    return
  }

  submitting.value = true
  submitError.value = ''

  const rawKey = form.apiKey.trim()

  try {
    let saved: Schemas['ModelProviderDetail']
    if (props.provider) {
      const body: Schemas['ModelProviderUpdate'] = {
        name,
        protocol: form.protocol,
        base_url: baseUrl,
        default_effort: form.defaultEffort,
        is_enabled: form.isEnabled,
      }
      // 仅当管理员重新输入新密钥时才覆盖，未输入则保持服务端原加密密钥不变
      if (rawKey) body.api_key = rawKey
      saved = await call(
        api.PATCH('/api/v1/admin/model-providers/{id}', {
          params: { path: { id: props.provider.id } },
          headers: ifMatch(props.provider.revision),
          body,
        }),
      )
    } else {
      saved = await call(
        api.POST('/api/v1/admin/model-providers', {
          body: {
            name,
            protocol: form.protocol,
            base_url: baseUrl,
            api_key: rawKey || null,
            default_effort: form.defaultEffort,
            is_enabled: form.isEnabled,
          },
        }),
      )
    }

    // 提交成功后立即清空密钥输入，严禁在内存中残留或回显
    form.apiKey = ''
    emit('saved', saved)
    open.value = false
  } catch (error) {
    if (isProblem(error, 'REVISION_CONFLICT')) {
      submitError.value = '该供应商配置刚被其他操作修改，已触发列表刷新，请核对后重试'
      emit('conflict')
    } else if (isProblem(error)) {
      submitError.value = error.detail
    } else {
      submitError.value = '保存供应商失败，请稍后重试'
    }
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent class="max-h-[86dvh] overflow-y-auto sm:max-w-[620px]">
      <div data-provider-dialog class="flex flex-col gap-4">
        <DialogHeader>
          <DialogTitle>{{ isEdit ? '编辑模型供应商' : '添加模型供应商' }}</DialogTitle>
          <DialogDescription>
            {{
              isEdit
                ? '修改连接地址、默认推理强度或覆盖接口密钥。密钥只写不读，后端加密托管。'
                : '可从常用预设快速预填协议与地址，也可自定义兼容接口；保存后数据结构完全一致。'
            }}
          </DialogDescription>
        </DialogHeader>

        <!-- 新增模式支持预设 / 自定义切换 -->
        <div
          v-if="!isEdit"
          role="tablist"
          aria-label="供应商添加方式"
          class="grid grid-cols-2 gap-1.5 rounded-xl border border-border bg-secondary p-1"
        >
          <button
            type="button"
            role="tab"
            data-provider-tab="preset"
            :aria-selected="tabMode === 'preset'"
            class="rounded-lg px-3 py-1.5 text-[12.5px] font-semibold transition-colors"
            :class="
              tabMode === 'preset'
                ? 'bg-card text-primary shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="switchTab('preset')"
          >
            预设供应商
          </button>
          <button
            type="button"
            role="tab"
            data-provider-tab="custom"
            :aria-selected="tabMode === 'custom'"
            class="rounded-lg px-3 py-1.5 text-[12.5px] font-semibold transition-colors"
            :class="
              tabMode === 'custom'
                ? 'bg-card text-primary shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="switchTab('custom')"
          >
            自定义供应商
          </button>
        </div>

        <!-- 预设模板网格 -->
        <div
          v-if="!isEdit && tabMode === 'preset'"
          class="grid grid-cols-2 gap-2 max-[560px]:grid-cols-1"
        >
          <button
            v-for="preset in PROVIDER_PRESETS"
            :key="preset.id"
            type="button"
            :data-preset-card="preset.id"
            class="flex flex-col gap-0.5 rounded-xl border px-3 py-2 text-left transition-colors"
            :class="
              selectedPresetId === preset.id
                ? 'border-primary bg-accent/60'
                : 'border-border bg-card hover:border-primary/40'
            "
            @click="applyPreset(preset)"
          >
            <span class="text-[13px] font-semibold text-foreground">{{ preset.name }}</span>
            <span class="text-[11.5px] text-muted-foreground">{{ preset.summary }}</span>
          </button>
        </div>

        <NoticeBar v-if="submitError" data-provider-form-error tone="danger">
          <p class="m-0">{{ submitError }}</p>
        </NoticeBar>

        <form class="flex flex-col gap-3" @submit.prevent="handleSubmit">
          <FormField label="供应商名称" for-id="provider-name" required>
            <Input
              id="provider-name"
              v-model="form.name"
              data-provider-name-input
              placeholder="例如：DeepSeek 官方"
              :disabled="submitting"
            />
          </FormField>

          <div class="grid grid-cols-2 gap-3 max-[560px]:grid-cols-1">
            <FormField label="通信协议" for-id="provider-protocol" required>
              <select
                id="provider-protocol"
                v-model="form.protocol"
                data-provider-protocol-select
                :disabled="submitting"
                class="h-9 w-full rounded-md border border-input bg-card px-3 text-[13px] text-foreground focus-visible:outline-2 focus-visible:outline-ring"
              >
                <option
                  v-for="(label, key) in PROTOCOL_LABELS"
                  :key="key"
                  :value="key"
                >
                  {{ label }}
                </option>
              </select>
            </FormField>

            <FormField label="默认推理强度" for-id="provider-effort">
              <select
                id="provider-effort"
                v-model="form.defaultEffort"
                data-provider-effort-select
                :disabled="submitting"
                class="h-9 w-full rounded-md border border-input bg-card px-3 text-[13px] text-foreground focus-visible:outline-2 focus-visible:outline-ring"
              >
                <option v-for="effort in ALL_EFFORTS" :key="effort" :value="effort">
                  {{ EFFORT_LABELS[effort] }}
                </option>
              </select>
            </FormField>
          </div>

          <FormField
            label="接口地址（Base URL）"
            for-id="provider-base-url"
            description="请使用完整 http(s) 地址；内网地址须已配置在部署白名单内。"
            required
          >
            <Input
              id="provider-base-url"
              v-model="form.baseUrl"
              data-provider-url-input
              placeholder="https://api.openai.com/v1"
              :disabled="submitting"
            />
          </FormField>

          <FormField
            :label="isEdit ? '重新填写接口密钥（留空则保持原密钥）' : '接口密钥（API Key）'"
            for-id="provider-api-key"
            :description="
              isEdit
                ? props.provider?.has_key
                  ? '当前状态：已设置（后端加密存储，绝不回显）'
                  : '当前状态：未设置'
                : '提交后后端加密保存，列表与详情仅显示「已设置」，不会回显明文。'
            "
          >
            <Input
              id="provider-api-key"
              v-model="form.apiKey"
              data-provider-key-input
              type="password"
              autocomplete="new-password"
              :placeholder="isEdit ? '输入新密钥以覆盖，留空不变' : 'sk-...'"
              :disabled="submitting"
            />
          </FormField>

          <div class="flex items-center justify-between rounded-xl border border-border bg-secondary/50 px-3 py-2">
            <div class="flex items-center gap-2">
              <Checkbox
                id="provider-enabled"
                :model-value="form.isEnabled"
                :disabled="submitting"
                @update:model-value="form.isEnabled = Boolean($event)"
              />
              <Label for="provider-enabled" class="cursor-pointer text-[13px] font-medium">
                启用该供应商
              </Label>
            </div>
            <span class="inline-flex items-center gap-1 text-[11.5px] text-muted-foreground">
              <ShieldCheck :size="13" aria-hidden="true" />
              模型须单独检测通过后才可启用
            </span>
          </div>

          <DialogFooter class="pt-2">
            <Button
              type="button"
              variant="outline"
              :disabled="submitting"
              @click="open = false"
            >
              取消
            </Button>
            <Button
              type="submit"
              data-provider-submit-btn
              :disabled="submitting"
              :aria-busy="submitting"
            >
              <LoaderCircle v-if="submitting" :size="14" class="animate-spin" aria-hidden="true" />
              {{ isEdit ? '保存更改' : '保存供应商' }}
            </Button>
          </DialogFooter>
        </form>
      </div>
    </DialogContent>
  </Dialog>
</template>
