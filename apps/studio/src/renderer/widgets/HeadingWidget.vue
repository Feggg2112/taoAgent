<script setup lang="ts">
/**
 * 标题组件（`heading`）。
 *
 * 展示纯文本标题；当关联了 `caliber_id` 且宿主传入口径说明时，
 * 支持在组件内展开与收起完整口径说明及变更对比。
 */

import { BookOpen, ChevronDown } from '@lucide/vue'
import { computed, inject, ref } from 'vue'
import type { HeadingWidget } from '@/protocol'
import { RENDERER_CONTEXT_KEY, type CaliberInfo } from '../types'

/** HeadingWidget 组件属性。 */
interface Props {
  /** 标题组件定义。 */
  widget: HeadingWidget
}

const props = defineProps<Props>()
const runtime = inject(RENDERER_CONTEXT_KEY)

const expanded = ref(false)

/** 匹配当前标题关联的口径说明对象。 */
const matchedCaliber = computed<CaliberInfo | null>(() => {
  const id = props.widget.props.caliber_id
  if (!id || !runtime) return null
  return (
    runtime.calibers.value.find((item) => item.caliber_id === id || item.id === id) ?? null
  )
})
</script>

<template>
  <section
    :data-widget-id="widget.id"
    data-widget-type="heading"
    tabindex="-1"
    class="flex flex-col gap-2 rounded-[14px] border border-border bg-card px-4 py-3 text-card-foreground shadow-[var(--as-shadow-card)] outline-none focus-visible:ring-2 focus-visible:ring-ring"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 class="m-0 text-[17px] leading-[1.35] font-[720] text-foreground">
        {{ widget.props.text }}
      </h2>
      <button
        v-if="matchedCaliber"
        type="button"
        :aria-expanded="expanded"
        data-testid="heading-caliber-toggle"
        class="inline-flex items-center gap-1 rounded-lg border border-border bg-secondary px-2.5 py-1 text-[12px] font-medium text-secondary-foreground transition-colors hover:border-primary/50 hover:bg-accent hover:text-primary"
        @click="expanded = !expanded"
      >
        <BookOpen :size="13" aria-hidden="true" />
        <span>{{ expanded ? '收起口径' : '查看口径' }}</span>
        <ChevronDown
          :size="13"
          class="transition-transform"
          :class="expanded && 'rotate-180'"
          aria-hidden="true"
        />
      </button>
    </div>

    <div
      v-if="matchedCaliber && expanded"
      data-testid="heading-caliber-detail"
      class="flex flex-col gap-2 rounded-[10px] border border-border bg-secondary/70 p-3 text-[12.5px]"
    >
      <div class="flex flex-wrap items-baseline gap-2">
        <span v-if="matchedCaliber.term" class="font-[660] text-foreground">
          {{ matchedCaliber.term }}
        </span>
        <p v-if="matchedCaliber.statement" class="m-0 text-muted-foreground">
          {{ matchedCaliber.statement }}
        </p>
      </div>

      <ul v-if="matchedCaliber.lines?.length" class="m-0 flex flex-col gap-1.5 p-0 list-none">
        <li
          v-for="(line, idx) in matchedCaliber.lines"
          :key="`${line.item}-${idx}`"
          class="rounded-md border border-border bg-card px-2.5 py-1.5"
        >
          <span class="font-medium text-foreground">{{ line.item }}：</span>
          <span class="text-muted-foreground">{{ line.text }}</span>
          <p
            v-if="line.changed_from"
            class="m-0 mt-1 text-[11.5px] text-warn-ink"
          >
            原口径：{{ line.changed_from }}
          </p>
        </li>
      </ul>
    </div>
  </section>
</template>
