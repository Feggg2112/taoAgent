<script setup lang="ts">
/** 受控操作按钮平权组件（高保真 ActionButtonTile）：支持 query / reset / switchPage 动作与轻提示。 */
import { Button } from '@agent-studio/ui'
import { MousePointerClick } from '@lucide/vue'
import { computed, inject } from 'vue'
import { showToast } from '@/composables/useToast'
import type { ActionButtonNode } from '@/protocol'
import { DASHBOARD_RUNTIME_KEY } from '../runtime'

interface Props {
  /** 操作按钮节点配置。 */
  node: ActionButtonNode
}

const props = defineProps<Props>()
const runtime = inject(DASHBOARD_RUNTIME_KEY)
const isDesign = computed(() => runtime?.mode.value === 'design')

const buttonVariant = computed(() => {
  if (props.node.props.variant === 'secondary') return 'secondary'
  if (props.node.props.variant === 'outline') return 'outline'
  return 'default'
})

function handleClick() {
  if (!runtime) return
  const action = props.node.props.action
  if (action === 'query') {
    runtime.commitQuery()
    showToast('已重新同步最新数据')
  } else if (action === 'reset') {
    runtime.resetFilters()
    showToast('已重置全部筛选条件')
  } else if (action === 'switchPage' && props.node.props.targetPageId) {
    runtime.switchPage(props.node.props.targetPageId)
  }
}
</script>

<template>
  <div
    class="flex h-full flex-col justify-between rounded-[14px] border border-border bg-card px-[17px] py-[15px] shadow-[var(--as-shadow-card)]"
  >
    <div
      class="truncate text-[12.5px] font-medium text-muted-foreground"
      :class="isDesign && 'pl-5 pr-6'"
    >
      {{ props.node.title || '快捷操作' }}
    </div>
    <div class="mt-2.5">
      <Button
        type="button"
        :variant="buttonVariant"
        class="w-full sm:w-auto"
        @click.stop="handleClick"
      >
        <MousePointerClick :size="14" />
        <span>{{ props.node.props.label }}</span>
      </Button>
    </div>
  </div>
</template>
