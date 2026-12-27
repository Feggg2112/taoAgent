<script setup lang="ts">
/** 登录与注册表单的一个输入项。提示行常驻占位，报错出现时不顶动下面的按钮。 */
import { Eye, EyeOff } from '@lucide/vue'
import { ref, useTemplateRef } from 'vue'

/** AuthField 组件属性。 */
interface Props {
  /** 输入框的 `id` 和 `name`。 */
  name: string
  /** 标签文字。 */
  label: string
  /** 占位提示。 */
  placeholder?: string
  /** 是否密码框，密码框带显示开关。 @default false */
  secret?: boolean
  /** 密码管理器识别用的类型。 */
  autocomplete: string
  /** 平时显示的格式说明。 */
  hint?: string
  /** 错误说明，有值时替换格式说明。 */
  error?: string
  /** 提交期间锁定。 @default false */
  readonly?: boolean
}

const { secret = false, readonly = false } = defineProps<Props>()

/** 输入内容。 */
const model = defineModel<string>({ required: true })

const emit = defineEmits<{
  /** 离开输入框。 */
  leave: []
}>()

defineSlots<{
  /** 跟在错误说明后面的操作，例如“直接登录”。 */
  action?: () => unknown
}>()

const input = useTemplateRef('input')
const visible = ref(false)

/** 切换显示密码，保持光标位置。 */
function toggle() {
  const element = input.value
  if (!element) return
  const caret = element.selectionStart
  visible.value = !visible.value
  // 先改类型再恢复光标，浏览器切换类型时会把光标移到开头
  element.type = visible.value ? 'text' : 'password'
  element.focus()
  if (caret !== null) element.setSelectionRange(caret, caret)
}

defineExpose({
  /** 聚焦输入框。 */
  focus: () => input.value?.focus(),
})
</script>

<template>
  <div class="mb-1.5 flex flex-col gap-1">
    <label :for="name" class="text-[12px] font-semibold text-muted-foreground">{{ label }}</label>
    <div class="relative flex">
      <!-- 窄屏字号 16px，避免 iOS 聚焦时自动放大 -->
      <input
        :id="name"
        ref="input"
        v-model="model"
        :name="name"
        :type="secret && !visible ? 'password' : 'text'"
        :placeholder="placeholder"
        :autocomplete="autocomplete"
        :readonly="readonly"
        :aria-invalid="Boolean(error)"
        :aria-describedby="`${name}-message`"
        autocapitalize="off"
        spellcheck="false"
        class="h-10 w-full min-w-0 rounded-[10px] border border-input bg-card px-3 text-[14px] text-foreground transition-[border-color,box-shadow] outline-none placeholder:text-muted-foreground/65 focus:border-primary focus:shadow-[0_0_0_3px_color-mix(in_srgb,var(--primary)_14%,transparent)] aria-invalid:border-destructive max-[760px]:text-[16px]"
        :class="secret && 'pr-[42px]'"
        @blur="emit('leave')"
      />
      <button
        v-if="secret"
        type="button"
        :aria-label="visible ? '隐藏密码' : '显示密码'"
        :aria-pressed="visible"
        class="absolute top-[5px] right-[5px] grid size-[30px] place-items-center rounded-lg text-muted-foreground hover:bg-secondary hover:text-foreground"
        @click="toggle"
      >
        <component :is="visible ? EyeOff : Eye" :size="16" :stroke-width="1.8" aria-hidden="true" />
      </button>
    </div>
    <p
      :id="`${name}-message`"
      aria-live="polite"
      class="m-0 -mt-px min-h-4 text-[11.5px] leading-4"
      :class="error ? 'text-danger-ink' : 'text-muted-foreground'"
    >
      {{ error || hint }}<slot v-if="error" name="action" />
    </p>
  </div>
</template>
