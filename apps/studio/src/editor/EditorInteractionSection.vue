<script setup lang="ts">
/**
 * 属性面板「交互与联动」分节：
 * - 管理 `interaction.variables`（成员变量 / 检索变量 / 时间变量、全看板或单页作用域、候选值来源与受控组件参数 `targets`）；
 * - 管理 `interaction.rules`（支持 `set_variable` + `toggle`、`open_panel` 下钻面板与参数映射、`reset_variables`、`refresh`、`go_to_page`）。
 */
import { Button, Checkbox, Input } from '@agent-studio/ui'
import { Plus, Trash2 } from '@lucide/vue'
import { computed, reactive } from 'vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { Action, Output, PanelMap, Variable, VariableType } from '@/protocol'
import { widgetDisplayTitle, widgetPlanParams, widgetTriggerEvent } from './helpers'
import { useEditorStore } from './useEditorStore'

const store = useEditorStore()

// ---------------------------------------------------------------- 变量新增草稿

const newVar = reactive({
  type: 'member' as VariableType,
  label: '',
  scopeKind: 'board' as 'board' | 'page',
  membersPlanId: '',
  membersParamId: '',
})

const memberPlanParams = computed<Array<{ planId: string; planTitle: string; paramId: string }>>(
  () => {
    const out: Array<{ planId: string; planTitle: string; paramId: string }> = []
    for (const plan of store.plans) {
      for (const param of plan.params ?? []) {
        if (param.type === 'member') {
          out.push({ planId: plan.id, planTitle: plan.title, paramId: param.id })
        }
      }
    }
    return out
  },
)

function createVariable() {
  const label = newVar.label.trim() || (newVar.type === 'search' ? '关键词' : newVar.type === 'time_window' ? '时间周期' : '筛选条件')
  const scope =
    newVar.scopeKind === 'page' && store.activePageId
      ? ({ kind: 'page', page_id: store.activePageId } as const)
      : ({ kind: 'board' } as const)

  if (newVar.type === 'member') {
    const fallback = memberPlanParams.value[0]
    const planId = newVar.membersPlanId || fallback?.planId || ''
    const paramId = newVar.membersParamId || fallback?.paramId || ''
    if (!planId || !paramId) return
    store.addVariable({
      type: 'member',
      label,
      scope,
      default: null,
      members_from: { plan_id: planId, param_id: paramId },
      targets: [],
    })
  } else if (newVar.type === 'search') {
    store.addVariable({
      type: 'search',
      label,
      scope,
      default: null,
      targets: [],
    })
  } else {
    store.addVariable({
      type: 'time_window',
      label,
      scope,
      default: null,
      targets: [],
    })
  }
  newVar.label = ''
}

function compatibleTargetsForVariable(variable: Variable) {
  const list: Array<{ widgetId: string; widgetLabel: string; paramId: string }> = []
  for (const entry of store.allPlacedWidgets) {
    if (
      variable.scope.kind === 'page' &&
      entry.container.kind === 'page' &&
      entry.container.id !== variable.scope.page_id
    ) {
      continue
    }
    const params = widgetPlanParams(entry.widget, store.analysis)
    for (const p of params) {
      if (p.type === variable.type) {
        list.push({
          widgetId: entry.widget.id,
          widgetLabel: widgetDisplayTitle(entry.widget),
          paramId: p.id,
        })
      }
    }
  }
  return list
}

function isTargetChecked(variable: Variable, widgetId: string, paramId: string): boolean {
  return Boolean(
    variable.targets?.some((t) => t.widget_id === widgetId && t.param_id === paramId),
  )
}

// ---------------------------------------------------------------- 交互规则新增草稿

const triggerableWidgets = computed(() =>
  store.allPlacedWidgets
    .map((entry) => ({
      widget: entry.widget,
      event: widgetTriggerEvent(entry.widget.type),
      label: widgetDisplayTitle(entry.widget),
    }))
    .filter(
      (
        item,
      ): item is {
        widget: (typeof store.allPlacedWidgets)[number]['widget']
        event: NonNullable<ReturnType<typeof widgetTriggerEvent>>
        label: string
      } => item.event !== null,
    ),
)

const newRule = reactive({
  widgetId: '',
  action: 'set_variable' as Action['action'],
  variableId: '',
  fromOutput: '',
  toggle: true,
  panelId: '',
  titleOutput: '',
  panelMaps: [] as Array<{
    widget_id: string
    param_id: string
    mode: 'output' | 'param'
    source: string
  }>,
  resetVarIds: [] as string[],
  targetPageId: '',
})

const selectedTriggerWidget = computed(
  () => triggerableWidgets.value.find((w) => w.widget.id === newRule.widgetId) ?? null,
)

const triggerOutputs = computed<Output[]>(() => {
  const w = selectedTriggerWidget.value?.widget
  if (!w) return []
  if (w.type !== 'chart' && w.type !== 'donut' && w.type !== 'table') return []
  const planId = w.binding?.plan_id
  if (!planId) return []
  return store.plans.find((p) => p.id === planId)?.outputs ?? []
})

const triggerParams = computed(() => {
  const w = selectedTriggerWidget.value?.widget
  if (!w) return []
  return widgetPlanParams(w, store.analysis)
})

const panelTargetWidgets = computed(() => {
  const pn = store.panels.find((p) => p.id === newRule.panelId)
  if (!pn) return []
  return (pn.widgets ?? []).map((w) => ({
    widget: w,
    label: widgetDisplayTitle(w),
    params: widgetPlanParams(w, store.analysis),
  }))
})

function onTriggerWidgetChange(widgetId: string) {
  newRule.widgetId = widgetId
  const found = triggerableWidgets.value.find((w) => w.widget.id === widgetId)
  if (!found) return
  if (found.event === 'reset') {
    newRule.action = 'reset_variables'
  } else if (found.event === 'click') {
    newRule.action =
      found.widget.type === 'action' && found.widget.props.kind === 'next_page'
        ? 'go_to_page'
        : 'refresh'
  } else if (found.event === 'row_action') {
    newRule.action = 'open_panel'
  } else {
    newRule.action = 'set_variable'
  }
}

function addPanelMapRow() {
  const firstTarget = panelTargetWidgets.value[0]
  newRule.panelMaps.push({
    widget_id: firstTarget?.widget.id ?? '',
    param_id: firstTarget?.params[0]?.id ?? '',
    mode: 'output',
    source: triggerOutputs.value[0]?.id ?? '',
  })
}

function toggleResetVar(varId: string, checked: boolean) {
  if (checked) {
    if (!newRule.resetVarIds.includes(varId)) newRule.resetVarIds.push(varId)
  } else {
    newRule.resetVarIds = newRule.resetVarIds.filter((id) => id !== varId)
  }
}

function createRule() {
  const trigger = selectedTriggerWidget.value
  if (!trigger) return

  let action: Action | null = null
  if (newRule.action === 'set_variable') {
    if (!newRule.variableId || !newRule.fromOutput) return
    action = {
      action: 'set_variable',
      variable_id: newRule.variableId,
      from_output: newRule.fromOutput,
      toggle: newRule.toggle,
    }
  } else if (newRule.action === 'reset_variables') {
    const ids = newRule.resetVarIds.length
      ? [...newRule.resetVarIds]
      : store.variables.map((v) => v.id)
    if (!ids.length) return
    action = { action: 'reset_variables', variable_ids: ids }
  } else if (newRule.action === 'open_panel') {
    if (!newRule.panelId) return
    const map: PanelMap[] = newRule.panelMaps
      .filter((m) => m.widget_id && m.param_id && m.source)
      .map((m) =>
        m.mode === 'output'
          ? { widget_id: m.widget_id, param_id: m.param_id, from_output: m.source }
          : { widget_id: m.widget_id, param_id: m.param_id, from_param: m.source },
      )
    action = {
      action: 'open_panel',
      panel_id: newRule.panelId,
      title_output: newRule.titleOutput || null,
      map,
      back: { focus_widget_id: trigger.widget.id },
    }
  } else if (newRule.action === 'refresh') {
    action = { action: 'refresh' }
  } else if (newRule.action === 'go_to_page') {
    if (!newRule.targetPageId) return
    action = { action: 'go_to_page', page_id: newRule.targetPageId }
  }

  if (!action) return
  store.addRule({
    on: { widget_id: trigger.widget.id, event: trigger.event },
    do: action,
  })
  newRule.panelMaps = []
}

function actionLabel(action: Action): string {
  switch (action.action) {
    case 'set_variable':
      return `设变量 ${action.variable_id} ← ${action.from_output}${action.toggle ? '（再次点击取消）' : ''}`
    case 'reset_variables':
      return `重置变量 ${action.variable_ids.join(', ')}`
    case 'open_panel':
      return `打开面板 ${action.panel_id}（映射 ${action.map?.length ?? 0} 项）`
    case 'refresh':
      return '刷新全部计划'
    case 'go_to_page':
      return `切换至页签 ${action.page_id}`
  }
}
</script>

<template>
  <div class="flex flex-col gap-4" data-editor-interaction-section>
    <!-- 1. 筛选变量管理 -->
    <section class="flex flex-col gap-2.5">
      <h4 class="m-0 text-[12.5px] font-[700] text-foreground">
        筛选变量（{{ store.variables.length }}）
      </h4>

      <div
        v-for="variable in store.variables"
        :key="variable.id"
        :data-variable-card="variable.id"
        class="flex flex-col gap-2 rounded-xl border border-border bg-secondary/25 p-2.5"
      >
        <div class="flex items-center justify-between gap-1.5">
          <div class="flex min-w-0 items-center gap-1.5">
            <StatusBadge tone="primary">{{ variable.type }}</StatusBadge>
            <span class="truncate text-[12.5px] font-[650]">{{ variable.label }}</span>
          </div>
          <button
            type="button"
            class="rounded p-1 text-muted-foreground hover:bg-danger hover:text-danger-ink"
            :aria-label="`删除变量 ${variable.label}`"
            @click="store.removeVariable(variable.id)"
          >
            <Trash2 :size="12" aria-hidden="true" />
          </button>
        </div>

        <p class="m-0 font-mono text-[11px] text-muted-foreground">
          {{ variable.id }} · 作用域：{{
            variable.scope.kind === 'board' ? '全看板' : `页签 ${variable.scope.page_id}`
          }}
        </p>

        <!-- 监听该变量的组件参数目标 -->
        <div class="flex flex-col gap-1">
          <span class="text-[11px] font-[600] text-muted-foreground">控制目标（targets）</span>
          <p
            v-if="compatibleTargetsForVariable(variable).length === 0"
            class="m-0 text-[11px] text-muted-foreground"
          >
            暂无带同类型参数的已绑定组件
          </p>
          <label
            v-for="target in compatibleTargetsForVariable(variable)"
            :key="`${target.widgetId}:${target.paramId}`"
            class="flex items-center gap-2 text-[11.5px]"
          >
            <Checkbox
              :model-value="isTargetChecked(variable, target.widgetId, target.paramId)"
              :data-var-target="`${variable.id}:${target.widgetId}:${target.paramId}`"
              @update:model-value="
                store.toggleVariableTarget(variable.id, target.widgetId, target.paramId)
              "
            />
            <span class="truncate">{{ target.widgetLabel }} · {{ target.paramId }}</span>
          </label>
        </div>
      </div>

      <!-- 新建变量表单 -->
      <div class="flex flex-col gap-2 rounded-xl border border-dashed border-border p-2.5">
        <span class="text-[11.5px] font-[650]">新增变量</span>
        <Input
          v-model="newVar.label"
          data-new-var-label
          placeholder="变量名称（如：区域）"
          class="h-8 text-[12px]"
        />
        <div class="grid grid-cols-2 gap-1.5">
          <select
            v-model="newVar.type"
            data-new-var-type
            class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          >
            <option value="member">成员（member）</option>
            <option value="search">检索（search）</option>
            <option value="time_window">时间窗（time_window）</option>
          </select>
          <select
            v-model="newVar.scopeKind"
            data-new-var-scope
            class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          >
            <option value="board">全看板（board）</option>
            <option value="page">当前页（page）</option>
          </select>
        </div>

        <select
          v-if="newVar.type === 'member'"
          data-new-var-members-from
          class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          @change="
            (e) => {
              const [planId = '', paramId = ''] = (e.target as HTMLSelectElement).value.split('|')
              newVar.membersPlanId = planId
              newVar.membersParamId = paramId
            }
          "
        >
          <option value="">选择候选值来源（plan · param）</option>
          <option
            v-for="item in memberPlanParams"
            :key="`${item.planId}|${item.paramId}`"
            :value="`${item.planId}|${item.paramId}`"
          >
            {{ item.planTitle }} · {{ item.paramId }}
          </option>
        </select>

        <Button
          type="button"
          size="mini"
          variant="outline"
          data-add-variable-btn
          :disabled="newVar.type === 'member' && memberPlanParams.length === 0"
          @click="createVariable"
        >
          <Plus :size="12" aria-hidden="true" />
          添加变量
        </Button>
      </div>
    </section>

    <!-- 2. 交互规则管理 -->
    <section class="flex flex-col gap-2.5 border-t border-border pt-3">
      <h4 class="m-0 text-[12.5px] font-[700] text-foreground">
        交互规则（{{ store.rules.length }}）
      </h4>

      <div
        v-for="rule in store.rules"
        :key="rule.id"
        :data-rule-card="rule.id"
        class="flex items-start justify-between gap-2 rounded-xl border border-border bg-secondary/25 p-2.5 text-[12px]"
      >
        <div class="flex min-w-0 flex-col gap-0.5">
          <span class="font-mono text-[11px] text-muted-foreground">
            {{ rule.on.widget_id }} · {{ rule.on.event }}
          </span>
          <span class="font-[600] text-foreground">{{ actionLabel(rule.do) }}</span>
        </div>
        <button
          type="button"
          class="rounded p-1 text-muted-foreground hover:bg-danger hover:text-danger-ink"
          :aria-label="`删除规则 ${rule.id}`"
          @click="store.removeRule(rule.id)"
        >
          <Trash2 :size="12" aria-hidden="true" />
        </button>
      </div>

      <!-- 新建规则表单 -->
      <div class="flex flex-col gap-2 rounded-xl border border-dashed border-border p-2.5">
        <span class="text-[11.5px] font-[650]">新增联动 / 下钻规则</span>

        <select
          :value="newRule.widgetId"
          data-new-rule-widget
          class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          @change="onTriggerWidgetChange(($event.target as HTMLSelectElement).value)"
        >
          <option value="">选择触发组件</option>
          <option
            v-for="item in triggerableWidgets"
            :key="item.widget.id"
            :value="item.widget.id"
          >
            {{ item.label }} ({{ item.event }})
          </option>
        </select>

        <select
          v-model="newRule.action"
          data-new-rule-action
          class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
        >
          <option value="set_variable">联动设变量（set_variable）</option>
          <option value="open_panel">打开下钻面板（open_panel）</option>
          <option value="reset_variables">重置筛选变量（reset_variables）</option>
          <option value="refresh">刷新当前看板（refresh）</option>
          <option value="go_to_page">切换页签（go_to_page）</option>
        </select>

        <!-- set_variable 配置 -->
        <template v-if="newRule.action === 'set_variable'">
          <select
            v-model="newRule.variableId"
            data-rule-set-var
            class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          >
            <option value="">选择目标变量</option>
            <option v-for="v in store.variables" :key="v.id" :value="v.id">
              {{ v.label }} ({{ v.id }})
            </option>
          </select>
          <select
            v-model="newRule.fromOutput"
            data-rule-from-output
            class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          >
            <option value="">选择行内输出字段</option>
            <option v-for="o in triggerOutputs" :key="o.id" :value="o.id">
              {{ o.label }} ({{ o.id }})
            </option>
          </select>
          <label class="flex items-center gap-2 text-[12px]">
            <Checkbox
              :model-value="newRule.toggle"
              data-rule-toggle
              @update:model-value="(v) => (newRule.toggle = Boolean(v))"
            />
            <span>再次点击同一项取消筛选（toggle）</span>
          </label>
        </template>

        <!-- open_panel 配置 -->
        <template v-else-if="newRule.action === 'open_panel'">
          <select
            v-model="newRule.panelId"
            data-rule-panel-select
            class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          >
            <option value="">选择目标下钻面板</option>
            <option v-for="pn in store.panels" :key="pn.id" :value="pn.id">
              {{ pn.title }} ({{ pn.id }})
            </option>
          </select>
          <select
            v-model="newRule.titleOutput"
            class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          >
            <option value="">副标题输出（可选）</option>
            <option v-for="o in triggerOutputs" :key="o.id" :value="o.id">
              {{ o.label }} ({{ o.id }})
            </option>
          </select>
          <div class="flex flex-col gap-1">
            <div class="flex items-center justify-between">
              <span class="text-[11px] font-[600] text-muted-foreground">下钻参数映射</span>
              <Button type="button" size="mini" variant="ghost" @click="addPanelMapRow">
                <Plus :size="11" aria-hidden="true" />
                加映射
              </Button>
            </div>
            <div
              v-for="(m, idx) in newRule.panelMaps"
              :key="idx"
              class="flex flex-col gap-1 rounded-lg border border-border p-1.5"
            >
              <select
                v-model="m.widget_id"
                class="h-7 rounded border border-input bg-card px-1.5 text-[11.5px]"
              >
                <option value="">目标组件</option>
                <option v-for="tw in panelTargetWidgets" :key="tw.widget.id" :value="tw.widget.id">
                  {{ tw.label }}
                </option>
              </select>
              <div class="grid grid-cols-2 gap-1">
                <Input v-model="m.param_id" placeholder="目标 param_id" class="h-7 text-[11.5px]" />
                <select
                  v-model="m.mode"
                  class="h-7 rounded border border-input bg-card px-1 text-[11.5px]"
                >
                  <option value="output">行输出</option>
                  <option value="param">透传参数</option>
                </select>
              </div>
              <select
                v-model="m.source"
                class="h-7 rounded border border-input bg-card px-1.5 text-[11.5px]"
              >
                <option value="">选择来源</option>
                <template v-if="m.mode === 'output'">
                  <option v-for="o in triggerOutputs" :key="o.id" :value="o.id">
                    {{ o.label }} ({{ o.id }})
                  </option>
                </template>
                <template v-else>
                  <option v-for="p in triggerParams" :key="p.id" :value="p.id">
                    {{ p.id }} ({{ p.type }})
                  </option>
                </template>
              </select>
            </div>
          </div>
        </template>

        <!-- reset_variables 配置 -->
        <template v-else-if="newRule.action === 'reset_variables'">
          <div class="flex flex-col gap-1 text-[12px]">
            <label
              v-for="v in store.variables"
              :key="v.id"
              class="flex items-center gap-2"
            >
              <Checkbox
                :model-value="newRule.resetVarIds.includes(v.id)"
                @update:model-value="(val) => toggleResetVar(v.id, Boolean(val))"
              />
              <span>{{ v.label }} ({{ v.id }})</span>
            </label>
          </div>
        </template>

        <!-- go_to_page 配置 -->
        <template v-else-if="newRule.action === 'go_to_page'">
          <select
            v-model="newRule.targetPageId"
            data-rule-page-select
            class="h-8 rounded-md border border-input bg-card px-2 text-[12px]"
          >
            <option value="">选择目标页签</option>
            <option v-for="pg in store.pages" :key="pg.id" :value="pg.id">
              {{ pg.title }} ({{ pg.id }})
            </option>
          </select>
        </template>

        <Button
          type="button"
          size="mini"
          variant="outline"
          data-add-rule-btn
          :disabled="!newRule.widgetId"
          @click="createRule"
        >
          <Plus :size="12" aria-hidden="true" />
          添加规则
        </Button>
      </div>
    </section>
  </div>
</template>
