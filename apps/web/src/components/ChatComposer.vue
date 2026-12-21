<script setup lang="ts">
/** 对话输入区组件，集成示例指令胶囊、IME 安全的 Enter 发送及光标处字段插入。 */
import { Button, Textarea } from '@agent-studio/ui'
import { ArrowUp } from '@lucide/vue'
import { computed, ref } from 'vue'
import type { FieldMeta, PageSpec } from '@/types/spec'

/** ChatComposer 组件属性。 */
interface Props {
  /** 是否显示快捷示例指令栏（需同时加载表格且选中智能体）。 */
  showSuggest: boolean
  /** 规划请求进行中或无可用上下文时禁用发送。 */
  disabled: boolean
  /** 当前工作表字段列表，用于构造示例提示与字段分隔逗号。 */
  fields: FieldMeta[]
  /** 当前生效的页面规范，用于按已有列生成样式示例指令。 */
  spec: PageSpec | null
}

const props = defineProps<Props>()
const emit = defineEmits<{
  /** 用户提交非空自然语言指令时触发。 */
  send: [question: string]
}>()

const question = ref('')
const textareaRef = ref<InstanceType<typeof Textarea> | null>(null)

const canSend = computed(() => !props.disabled && question.value.trim().length > 0)

function submit() {
  if (!canSend.value) return
  const text = question.value.trim()
  question.value = ''
  emit('send', text)
}

/** 支持 Enter 发送、Shift+Enter 换行，并避开中文输入法候选确认（isComposing）。 */
function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    submit()
  }
}

function fill(text: string) {
  question.value = text
  textareaRef.value?.el?.focus()
}

/** 填充“选择字段与搜索项”示例指令（内置示例数据使用专属话术）。 */
function onPickSuggest() {
  const names = props.fields.map((f) => f.name)
  const isSample = names.join(',') === '客户名称,订单编号,销售金额,订单状态,创建日期,所属区域'
  fill(
    isSample
      ? '查询客户名称、销售金额、订单状态、创建日期，客户名称作为模糊搜索项，订单状态作为下拉框，创建日期支持时间范围查询'
      : `查询${names.slice(0, 3).join('、')}，${names[0]}作为搜索项`,
  )
}

/** 填充“蓝白商务风格”示例指令，按当前列自动附带金额与状态标签规则。 */
function onPaintSuggest() {
  const cols = props.spec?.columns ?? []
  const hasAmount = cols.some((c) => c.field === '销售金额')
  const hasStatus = cols.some((c) => c.field === '订单状态')
  fill(
    '改成蓝白商务风格，表头浅蓝色，加上斑马纹' +
      (hasAmount ? '，销售金额右对齐并保留两位小数' : '') +
      (hasStatus ? '，已完成显示绿色标签，待付款显示橙色标签' : ''),
  )
}

/** 填充“生成统计报表”示例指令，优先选用枚举文本列分组与数值列汇总。 */
function onReportSuggest() {
  const group =
    props.fields.find((f) => f.name === '所属区域') ||
    props.fields.find((f) => f.enumHint && f.type === 'string') ||
    props.fields.find((f) => f.type !== 'number')
  const metric = props.fields.find((f) => f.type === 'number')
  fill(
    '生成统计报表，' +
      (group ? `按${group.name}分组，` : '') +
      (metric ? `汇总${metric.name}和` : '') +
      '记录数，显示柱状图',
  )
}

/**
 * 在当前光标位置插入字段名；若前后紧邻其他字段名则自动补逗号分隔。
 * @param name 待插入的真实字段名。
 */
function insertField(name: string) {
  const el = textareaRef.value?.el
  if (!el) {
    question.value = `${question.value}${name}`.slice(0, 5000)
    return
  }
  const start = el.selectionStart ?? question.value.length
  const end = el.selectionEnd ?? question.value.length
  const before = question.value.slice(0, start)
  const after = question.value.slice(end)
  const prefix = props.fields.some((f) => before.endsWith(f.name)) ? ',' : ''
  const suffix = props.fields.some((f) => after.startsWith(f.name)) ? ',' : ''
  const insert = prefix + name + suffix
  if (before.length + insert.length + after.length > 5000) return
  question.value = before + insert + after
  requestAnimationFrame(() => {
    const pos = start + insert.length
    el.setSelectionRange(pos, pos)
    el.focus({ preventScroll: true })
  })
}

/** 清空当前输入草稿。 */
function clear() {
  question.value = ''
}

/** 暴露给工作台父组件的方法：插入字段名与清空输入框。 */
defineExpose({ insertField, clear })
</script>

<template>
  <div class="shrink-0">
    <div v-if="props.showSuggest" id="suggest" class="flex flex-wrap gap-1.5 mx-4 mt-1.5 mb-2">
      <Button
        id="pick"
        variant="outline"
        size="sm"
        class="h-7 px-2 text-xs text-primary border-primary/25 bg-card hover:bg-accent"
        @click="onPickSuggest"
      >
        选择字段与搜索项
      </Button>
      <Button
        id="paint"
        variant="outline"
        size="sm"
        class="h-7 px-2 text-xs text-primary border-primary/25 bg-card hover:bg-accent"
        @click="onPaintSuggest"
      >
        蓝白商务风格
      </Button>
      <Button
        id="reportDemo"
        variant="outline"
        size="sm"
        class="h-7 px-2 text-xs text-primary border-primary/25 bg-card hover:bg-accent"
        @click="onReportSuggest"
      >
        生成统计报表
      </Button>
    </div>

    <div
      id="composer"
      class="relative mx-4 mb-4 overflow-hidden rounded-xl border border-input bg-card p-3 shadow-[var(--as-shadow-composer)] transition-all focus-within:border-primary focus-within:ring-2 focus-within:ring-ring/35"
    >
      <!-- 四色交响顶线，响应全局主题色系 -->
      <div
        class="pointer-events-none absolute inset-x-0 top-0 h-[2px]"
        style="
          background: linear-gradient(90deg, var(--c1), var(--c2) 34%, var(--c3) 68%, var(--c4));
        "
        aria-hidden="true"
      />
      <Textarea
        id="question"
        ref="textareaRef"
        v-model="question"
        variant="bare"
        maxlength="5000"
        placeholder="描述你想要的字段、查询条件或样式…"
        aria-label="输入页面设计指令"
        @keydown="onKeydown"
      />
      <div class="mt-2 flex items-center justify-between gap-2">
        <small class="text-xs text-muted-foreground">Enter 发送 · Shift + Enter 换行</small>
        <Button
          id="send"
          variant="default"
          size="icon"
          aria-label="发送"
          :disabled="!canSend"
          @click="submit"
        >
          <ArrowUp :size="16" />
        </Button>
      </div>
    </div>
  </div>
</template>
