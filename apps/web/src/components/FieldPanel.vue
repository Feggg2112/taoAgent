<script setup lang="ts">
/** 工作表字段标签列表组件，点击字段可将真实名称插入对话输入框。 */
import { Badge } from '@agent-studio/ui'
import type { FieldMeta } from '@/types/spec'
import { FIELD_TYPE_MARKS, FIELD_TYPE_TITLES } from '@/utils/format'

/** FieldPanel 组件属性。 */
interface Props {
  /** 当前工作表的字段元数据列表。 */
  fields: FieldMeta[]
}

const props = defineProps<Props>()
const emit = defineEmits<{
  /** 点击某个字段胶囊时触发，参数为真实字段名。 */
  insert: [fieldName: string]
}>()
</script>

<template>
  <div
    v-if="props.fields.length"
    id="fields"
    class="flex flex-wrap content-start gap-1.5 max-h-[clamp(180px,28dvh,320px)] overflow-auto as-thin-scroll"
  >
    <button
      v-for="field in props.fields"
      :key="field.name"
      type="button"
      class="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-border bg-card px-2 py-1 text-[12.5px] text-foreground cursor-pointer whitespace-normal break-words transition-colors hover:border-primary/60 hover:bg-accent hover:text-accent-foreground focus-visible:ring-2 focus-visible:ring-ring/50"
      :title="FIELD_TYPE_TITLES[field.type]"
      :data-field-name="field.name"
      :data-field-type="field.type"
      @click="emit('insert', field.name)"
    >
      <Badge variant="secondary" class="px-1.5 py-0 text-[11px] font-semibold text-primary">
        {{ FIELD_TYPE_MARKS[field.type] }}
      </Badge>
      <span>{{ field.name }}</span>
    </button>
  </div>
</template>
