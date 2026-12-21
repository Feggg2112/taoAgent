<script setup lang="ts">
/** 未知组件或非法协议节点的安全降级卡片：说明拦截原因，绝不执行脚本或白屏崩溃。 */
import { Card, CardContent } from '@agent-studio/ui'
import { ShieldAlert } from '@lucide/vue'

interface Props {
  /** 未知或非法的组件类型名。 */
  nodeType: string
  /** 具体安全拦截或配置原因。 */
  reason?: string
}

const props = defineProps<Props>()
</script>

<template>
  <Card class="h-full border-destructive/40 bg-destructive/5">
    <CardContent class="flex h-full items-start gap-2.5 p-4 text-xs text-destructive">
      <ShieldAlert class="mt-0.5 h-4 w-4 shrink-0" />
      <div class="space-y-1">
        <div class="font-semibold">组件已安全拦截（{{ props.nodeType }}）</div>
        <p class="leading-relaxed opacity-90">
          {{ props.reason || '该组件未在页面协议注册表中声明，渲染器已阻止执行。' }}
        </p>
      </div>
    </CardContent>
  </Card>
</template>
