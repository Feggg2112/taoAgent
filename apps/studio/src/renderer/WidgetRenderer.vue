<script setup lang="ts">
/**
 * 11 种协议组件的统一分发渲染器。
 *
 * 按 `tao.page/1.0` 的 `widget.type` 精确映射到对应只读组件；
 * 遇到未知类型时渲染受控兜底提示，不崩溃同页其他组件。
 */

import type { Widget } from '@/protocol'
import type { ParamMap } from './types'
import ActionWidget from './widgets/ActionWidget.vue'
import ChartWidget from './widgets/ChartWidget.vue'
import DonutWidget from './widgets/DonutWidget.vue'
import FilterBarWidget from './widgets/FilterBarWidget.vue'
import HeadingWidget from './widgets/HeadingWidget.vue'
import KpiWidget from './widgets/KpiWidget.vue'
import SearchBoxWidget from './widgets/SearchBoxWidget.vue'
import SegmentFilterWidget from './widgets/SegmentFilterWidget.vue'
import SelectFilterWidget from './widgets/SelectFilterWidget.vue'
import TableWidget from './widgets/TableWidget.vue'
import TextWidget from './widgets/TextWidget.vue'

/** WidgetRenderer 组件属性。 */
interface Props {
  /** 待渲染的单个页面组件定义。 */
  widget: Widget
  /** 所在页签编号（下钻面板内为 `null`）。 */
  pageId?: string | null
  /** 下钻面板传入的参数覆盖。 */
  paramOverride?: ParamMap | null
  /** 取数目的。 @default 'render' */
  purpose?: 'render' | 'drill'
}

withDefaults(defineProps<Props>(), {
  pageId: null,
  paramOverride: null,
  purpose: 'render',
})
</script>

<template>
  <HeadingWidget v-if="widget.type === 'heading'" :widget="widget" />
  <TextWidget v-else-if="widget.type === 'text'" :widget="widget" />
  <KpiWidget
    v-else-if="widget.type === 'kpi'"
    :widget="widget"
    :page-id="pageId"
    :param-override="paramOverride"
    :purpose="purpose"
  />
  <ChartWidget
    v-else-if="widget.type === 'chart'"
    :widget="widget"
    :page-id="pageId"
    :param-override="paramOverride"
    :purpose="purpose"
  />
  <DonutWidget
    v-else-if="widget.type === 'donut'"
    :widget="widget"
    :page-id="pageId"
    :param-override="paramOverride"
    :purpose="purpose"
  />
  <TableWidget
    v-else-if="widget.type === 'table'"
    :widget="widget"
    :page-id="pageId"
    :param-override="paramOverride"
    :purpose="purpose"
  />
  <FilterBarWidget v-else-if="widget.type === 'filter_bar'" :widget="widget" />
  <SelectFilterWidget v-else-if="widget.type === 'select_filter'" :widget="widget" />
  <SegmentFilterWidget v-else-if="widget.type === 'segment_filter'" :widget="widget" />
  <SearchBoxWidget v-else-if="widget.type === 'search_box'" :widget="widget" />
  <ActionWidget v-else-if="widget.type === 'action'" :widget="widget" />
  <section
    v-else
    role="alert"
    class="rounded-[14px] border border-warn-line bg-warn px-4 py-3 text-[12.5px] text-warn-ink"
  >
    暂不支持该组件类型
  </section>
</template>
