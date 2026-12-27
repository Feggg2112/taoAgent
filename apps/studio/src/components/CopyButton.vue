<script setup lang="ts">
/** 复制按钮。复制成功后图标变成对勾两秒，失败时提示手动复制。 */
import { Button } from '@agent-studio/ui'
import { Check, Copy } from '@lucide/vue'
import { onScopeDispose, ref } from 'vue'
import { showToast } from '@/composables/toast'
import { copyText } from '@/lib/clipboard'

/** CopyButton 组件属性。 */
interface Props {
  /** 要复制的内容。 */
  text: string
  /** 按钮文字。只显示图标时也会用作读屏说明。 @default '复制' */
  label?: string
  /** 是否只显示图标。 @default false */
  iconOnly?: boolean
  /** 复制成功后的提示。 @default '已复制' */
  message?: string
}

const { text, label = '复制', iconOnly = false, message = '已复制' } = defineProps<Props>()

const copied = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
onScopeDispose(() => clearTimeout(timer))

async function copy() {
  if (!(await copyText(text))) {
    showToast('没有复制成功，请手动选中后复制', 'error')
    return
  }
  showToast(message)
  copied.value = true
  clearTimeout(timer)
  timer = setTimeout(() => (copied.value = false), 2000)
}
</script>

<template>
  <Button
    type="button"
    variant="outline"
    size="sm"
    :aria-label="iconOnly ? label : undefined"
    :title="iconOnly ? label : undefined"
    @click="copy"
  >
    <component :is="copied ? Check : Copy" :size="14" aria-hidden="true" />
    <template v-if="!iconOnly">{{ label }}</template>
  </Button>
</template>
