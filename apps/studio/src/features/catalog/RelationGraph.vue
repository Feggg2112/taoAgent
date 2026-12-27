<script setup lang="ts">
/**
 * 交互式 SVG 关系图画布组件（业务端 P-18 只读全局关系图与管理端 P-23 单表/全局关系图共用）。
 * 支持展示全部权限内表（含无关联孤立表）、精确字段对连线、基数与来历标注、
 * 鼠标滚轮缩放、背景拖拽平移、单节点拖动以及一键重置视图。
 */
import { Button } from '@agent-studio/ui'
import { Minus, Plus, RotateCcw } from '@lucide/vue'
import { computed, reactive, ref, watch } from 'vue'
import type { components } from '@/api/schema'
import {
  cardinalityShort,
  hasDistinctChineseName,
  originLabel,
  relationStatusMeta,
  tablePhysicalLabel,
} from './format'

type Schemas = components['schemas']

/** 关系图中的字段节点信息。 */
export interface GraphField {
  /** 字段编号。 */
  id: string
  /** 中文显示名。 */
  name: string
  /** 真实物理名。 */
  physical_name: string
  /** 逻辑类型。 */
  type: Schemas['CatalogFieldView']['type']
  /** 数据库声明的主外键标记。 */
  key: ('primary' | 'foreign') | null
  /** 是否开放（管理端可选展示）。 */
  is_open?: boolean
  /** 是否允许 AI 使用。 */
  ai_visible?: boolean
}

/** 关系图中的表节点信息。 */
export interface GraphTable {
  /** 表编号。 */
  id: string
  /** 中文显示名。 */
  name: string
  /** 真实表名（CSV 可能为 null）。 */
  physical_name: string | null
  /** 所属模式（PostgreSQL / SQL Server）。 */
  physical_schema?: string | null
  /** 业务标识是否已就绪。 */
  ready: boolean
  /** 展示字段列表。 */
  fields: GraphField[]
}

/** 关系图中的表间连线信息。 */
export interface GraphRelation {
  /** 关系编号。 */
  id: string
  /** 起始表编号。 */
  from_table: string
  /** 目标表编号。 */
  to_table: string
  /** 关系基数。 */
  cardinality: Schemas['CatalogRelationView']['cardinality']
  /** 关系来历：声明 / 推测 / 人工。 */
  origin: Schemas['CatalogRelationView']['origin']
  /** 关系状态（业务端恒为 confirmed）。 */
  status?: Schemas['RelationDetail']['status']
  /** 对应字段对清单。 */
  keys: Schemas['RelationKeyPair'][]
}

/** RelationGraph 组件属性。 */
interface Props {
  /** 需要展示的全部表（含孤立表）。 */
  tables: GraphTable[]
  /** 需要展示的关系列表。 */
  relations: GraphRelation[]
  /** 模式：`business` 为业务只读图，`admin` 区分关系确认状态。 */
  mode: 'business' | 'admin'
  /** 当前选中的关系编号，高亮连线与标签。 */
  selectedRelationId?: string | null
  /** 单表聚焦编号；传入时仅显示该表及其直接关联表，不传则显示全部表。 */
  focusTableId?: string | null
  /** 画布最小高度像素。 @default 460 */
  minHeight?: number
}

const {
  tables,
  relations,
  mode,
  selectedRelationId = null,
  focusTableId = null,
  minHeight = 460,
} = defineProps<Props>()

const emit = defineEmits<{
  /** 点击某条关系连线或标签。 */
  'select-relation': [relationId: string]
  /** 点击某张表节点。 */
  'select-table': [tableId: string]
}>()

const NODE_WIDTH = 248
const HEADER_HEIGHT = 48
const ROW_HEIGHT = 26
const NODE_BOTTOM_PAD = 10
const COL_GAP = 148
const ROW_GAP = 56
const CANVAS_PAD = 44
const MIN_SCALE = 0.35
const MAX_SCALE = 2.2

/** 画布缩放和平移状态。 */
const scale = ref(1)
const pan = reactive({ x: 0, y: 0 })
/** 用户手动拖拽节点产生的偏移量，重置视图时清空。 */
const nodeOffsets = reactive<Record<string, { dx: number; dy: number }>>({})

/** 当前正在进行的交互：背景平移或拖动某个表节点。 */
const dragState = ref<
  | { kind: 'pan'; startX: number; startY: number; originX: number; originY: number }
  | { kind: 'node'; tableId: string; startX: number; startY: number; originDx: number; originDy: number }
  | null
>(null)

/** 切换聚焦表或数据源结构变化时重置节点拖拽偏移，避免残留在画布外。 */
watch(
  () => [focusTableId, tables.map((t) => t.id).join(',')],
  () => {
    resetView()
  },
)

/** 过滤后的可见关系：单表模式仅保留涉及聚焦表的关系。 */
const visibleRelations = computed<GraphRelation[]>(() => {
  const tableIdSet = new Set(tables.map((t) => t.id))
  return relations.filter((rel) => {
    if (!tableIdSet.has(rel.from_table) || !tableIdSet.has(rel.to_table)) return false
    if (!focusTableId) return true
    return rel.from_table === focusTableId || rel.to_table === focusTableId
  })
})

/** 过滤后的可见表：单表模式展示聚焦表与相邻表，全局模式展示全部表（含孤立表）。 */
const visibleTables = computed<GraphTable[]>(() => {
  if (!focusTableId) return tables
  const neighborIds = new Set<string>([focusTableId])
  for (const rel of visibleRelations.value) {
    neighborIds.add(rel.from_table)
    neighborIds.add(rel.to_table)
  }
  return tables.filter((t) => neighborIds.has(t.id))
})

/** 存在至少一条可见关系的表编号集合。 */
const connectedTableIds = computed(() => {
  const ids = new Set<string>()
  for (const rel of visibleRelations.value) {
    ids.add(rel.from_table)
    ids.add(rel.to_table)
  }
  return ids
})

const connectedTables = computed(() =>
  visibleTables.value.filter((t) => connectedTableIds.value.has(t.id)),
)
const isolatedTables = computed(() =>
  visibleTables.value.filter((t) => !connectedTableIds.value.has(t.id)),
)

function nodeHeight(table: GraphTable): number {
  const rows = Math.max(table.fields.length, 1)
  return HEADER_HEIGHT + rows * ROW_HEIGHT + NODE_BOTTOM_PAD
}

interface PositionedNode {
  table: GraphTable
  x: number
  y: number
  width: number
  height: number
  isolated: boolean
}

/** 自动网格布局：上方排列有关联的表，下方独立分区排列孤立表，确保不重叠不裁切。 */
const layout = computed(() => {
  const nodes: PositionedNode[] = []
  const connectedCols = connectedTables.value.length <= 2 ? 2 : 3
  let cursorY = CANVAS_PAD

  // 排列有关联的表
  for (let i = 0; i < connectedTables.value.length; i += connectedCols) {
    const rowSlice = connectedTables.value.slice(i, i + connectedCols)
    let rowMaxH = 0
    rowSlice.forEach((table, colIdx) => {
      const h = nodeHeight(table)
      rowMaxH = Math.max(rowMaxH, h)
      const offset = nodeOffsets[table.id] ?? { dx: 0, dy: 0 }
      nodes.push({
        table,
        x: CANVAS_PAD + colIdx * (NODE_WIDTH + COL_GAP) + offset.dx,
        y: cursorY + offset.dy,
        width: NODE_WIDTH,
        height: h,
        isolated: false,
      })
    })
    cursorY += rowMaxH + ROW_GAP
  }

  // 孤立表区域：若有有关联的表则留出分割带标题
  const isolatedBandY =
    connectedTables.value.length > 0 && isolatedTables.value.length > 0 ? cursorY + 8 : null
  if (isolatedBandY !== null) {
    cursorY = isolatedBandY + 34
  }

  const isolatedCols = Math.max(2, Math.min(3, isolatedTables.value.length || 2))
  for (let i = 0; i < isolatedTables.value.length; i += isolatedCols) {
    const rowSlice = isolatedTables.value.slice(i, i + isolatedCols)
    let rowMaxH = 0
    rowSlice.forEach((table, colIdx) => {
      const h = nodeHeight(table)
      rowMaxH = Math.max(rowMaxH, h)
      const offset = nodeOffsets[table.id] ?? { dx: 0, dy: 0 }
      nodes.push({
        table,
        x: CANVAS_PAD + colIdx * (NODE_WIDTH + COL_GAP) + offset.dx,
        y: cursorY + offset.dy,
        width: NODE_WIDTH,
        height: h,
        isolated: true,
      })
    })
    cursorY += rowMaxH + ROW_GAP
  }

  const maxRight = nodes.reduce((acc, n) => Math.max(acc, n.x + n.width), 780) + CANVAS_PAD
  const maxBottom = nodes.reduce((acc, n) => Math.max(acc, n.y + n.height), minHeight) + CANVAS_PAD
  const byId = new Map(nodes.map((n) => [n.table.id, n]))

  return {
    nodes,
    byId,
    isolatedBandY,
    width: Math.max(820, maxRight),
    height: Math.max(minHeight, maxBottom),
  }
})

/** 关系涉及的字段编号集合，用于在表节点中高亮关联字段。 */
const linkedFieldIds = computed(() => {
  const ids = new Set<string>()
  for (const rel of visibleRelations.value) {
    for (const pair of rel.keys) {
      ids.add(pair.from_field)
      ids.add(pair.to_field)
    }
  }
  return ids
})

interface RenderedEdge {
  key: string
  relationId: string
  relation: GraphRelation
  path: string
  startX: number
  startY: number
  endX: number
  endY: number
  labelX: number
  labelY: number
  label: string
  strokeColor: string
  dashArray: string
  selected: boolean
  pairIndex: number
  fromFieldLabel: string
  toFieldLabel: string
}

function fieldAnchorY(node: PositionedNode, fieldId: string): number {
  const idx = node.table.fields.findIndex((f) => f.id === fieldId)
  if (idx < 0) return node.y + HEADER_HEIGHT / 2
  return node.y + HEADER_HEIGHT + idx * ROW_HEIGHT + ROW_HEIGHT / 2
}

function fieldLabel(node: PositionedNode, fieldId: string): string {
  const found = node.table.fields.find((f) => f.id === fieldId)
  return found ? found.physical_name : fieldId
}

function edgeVisualStyle(rel: GraphRelation, selected: boolean): {
  strokeColor: string
  dashArray: string
} {
  if (selected) {
    return {
      strokeColor: 'var(--primary)',
      dashArray: rel.status === 'pending' ? '6 4' : rel.status === 'rejected' ? '4 4' : '',
    }
  }
  if (mode === 'business' || rel.status === 'confirmed' || !rel.status) {
    return { strokeColor: 'var(--as-ok-ink)', dashArray: '' }
  }
  switch (rel.status) {
    case 'pending':
      return { strokeColor: 'var(--primary)', dashArray: '6 4' }
    case 'deferred':
      return { strokeColor: 'var(--as-warn-ink)', dashArray: '3 3' }
    case 'rejected':
      return { strokeColor: 'var(--as-danger-ink)', dashArray: '4 4' }
  }
}

/** 计算每一组字段对的贝塞尔路径与中点标签。 */
const renderedEdges = computed<RenderedEdge[]>(() => {
  const list: RenderedEdge[] = []
  for (const rel of visibleRelations.value) {
    const fromNode = layout.value.byId.get(rel.from_table)
    const toNode = layout.value.byId.get(rel.to_table)
    if (!fromNode || !toNode) continue

    const selected = rel.id === selectedRelationId
    const { strokeColor, dashArray } = edgeVisualStyle(rel, selected)
    const statusText =
      mode === 'admin' && rel.status ? ` · ${relationStatusMeta(rel.status).label}` : ''
    const badgeLabel = `${cardinalityShort(rel.cardinality)} · ${originLabel(rel.origin)}${statusText}`

    const pairs = rel.keys.length ? rel.keys : [{ from_field: '', to_field: '' }]
    pairs.forEach((pair, pairIndex) => {
      const startY = fieldAnchorY(fromNode, pair.from_field)
      const endY = fieldAnchorY(toNode, pair.to_field)

      let startX: number
      let endX: number
      let cp1x: number
      let cp2x: number

      if (toNode.x >= fromNode.x + fromNode.width * 0.65) {
        startX = fromNode.x + fromNode.width
        endX = toNode.x
        const dx = Math.max(52, (endX - startX) * 0.48)
        cp1x = startX + dx
        cp2x = endX - dx
      } else if (fromNode.x >= toNode.x + toNode.width * 0.65) {
        startX = fromNode.x
        endX = toNode.x + toNode.width
        const dx = Math.max(52, (startX - endX) * 0.48)
        cp1x = startX - dx
        cp2x = endX + dx
      } else {
        // 同列上下排布时从右侧向外弧出，避免穿过卡片正文
        startX = fromNode.x + fromNode.width
        endX = toNode.x + toNode.width
        const arc = 76 + pairIndex * 18
        cp1x = Math.max(startX, endX) + arc
        cp2x = Math.max(startX, endX) + arc
      }

      // 三次贝塞尔曲线在 t = 0.5 处的精确中点
      const labelX = 0.125 * startX + 0.375 * cp1x + 0.375 * cp2x + 0.125 * endX
      const labelY = 0.5 * (startY + endY) + pairIndex * 18

      list.push({
        key: `${rel.id}:${pair.from_field}:${pair.to_field}:${pairIndex}`,
        relationId: rel.id,
        relation: rel,
        path: `M ${startX} ${startY} C ${cp1x} ${startY}, ${cp2x} ${endY}, ${endX} ${endY}`,
        startX,
        startY,
        endX,
        endY,
        labelX,
        labelY,
        label: badgeLabel,
        strokeColor,
        dashArray,
        selected,
        pairIndex,
        fromFieldLabel: fieldLabel(fromNode, pair.from_field),
        toFieldLabel: fieldLabel(toNode, pair.to_field),
      })
    })
  }
  return list
})

function clampScale(next: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, Math.round(next * 100) / 100))
}

function zoomIn() {
  scale.value = clampScale(scale.value + 0.15)
}

function zoomOut() {
  scale.value = clampScale(scale.value - 0.15)
}

function resetView() {
  scale.value = 1
  pan.x = 0
  pan.y = 0
  for (const key of Object.keys(nodeOffsets)) {
    delete nodeOffsets[key]
  }
}

function handleWheel(event: WheelEvent) {
  const factor = event.deltaY < 0 ? 1.08 : 0.92
  scale.value = clampScale(scale.value * factor)
}

function startPan(event: PointerEvent) {
  if (event.button !== 0) return
  dragState.value = {
    kind: 'pan',
    startX: event.clientX,
    startY: event.clientY,
    originX: pan.x,
    originY: pan.y,
  }
}

function startNodeDrag(tableId: string, event: PointerEvent) {
  if (event.button !== 0) return
  const current = nodeOffsets[tableId] ?? { dx: 0, dy: 0 }
  dragState.value = {
    kind: 'node',
    tableId,
    startX: event.clientX,
    startY: event.clientY,
    originDx: current.dx,
    originDy: current.dy,
  }
}

function handlePointerMove(event: PointerEvent) {
  const state = dragState.value
  if (!state) return
  if (state.kind === 'pan') {
    pan.x = state.originX + (event.clientX - state.startX)
    pan.y = state.originY + (event.clientY - state.startY)
    return
  }
  nodeOffsets[state.tableId] = {
    dx: state.originDx + (event.clientX - state.startX) / scale.value,
    dy: state.originDy + (event.clientY - state.startY) / scale.value,
  }
}

function stopDrag() {
  dragState.value = null
}

/** 根据标签字数估算 SVG 药丸宽度。 */
function labelPillWidth(text: string): number {
  return Math.max(76, text.length * 10.5 + 16)
}

const zoomPercent = computed(() => `${Math.round(scale.value * 100)}%`)
</script>

<template>
  <div
    class="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-[var(--as-shadow-card)]"
    data-relation-graph
  >
    <!-- 顶部工具栏与图例 -->
    <div
      class="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-secondary/60 px-3.5 py-2 text-[12px]"
    >
      <div class="flex flex-wrap items-center gap-3 text-muted-foreground">
        <span>
          共 <strong class="text-foreground">{{ visibleTables.length }}</strong> 张表
          <template v-if="isolatedTables.length">
            （含 <strong class="text-foreground">{{ isolatedTables.length }}</strong> 张孤立表）
          </template>
          · <strong class="text-foreground">{{ visibleRelations.length }}</strong> 条关系
        </span>
        <span class="inline-flex items-center gap-1.5">
          <span class="inline-block h-[2px] w-4 rounded bg-[var(--as-ok-ink)]" />
          已确认
        </span>
        <template v-if="mode === 'admin'">
          <span class="inline-flex items-center gap-1.5">
            <span class="inline-block w-4 border-t-2 border-dashed border-primary" />
            待确认
          </span>
          <span class="inline-flex items-center gap-1.5">
            <span class="inline-block w-4 border-t-2 border-dotted border-[var(--as-warn-ink)]" />
            暂不确认
          </span>
          <span class="inline-flex items-center gap-1.5">
            <span
              class="inline-block w-4 border-t-2 border-dashed border-[var(--as-danger-ink)]"
            />
            已拒绝
          </span>
        </template>
      </div>

      <div class="flex items-center gap-1">
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-label="缩小关系图"
          data-graph-zoom-out
          @click="zoomOut"
        >
          <Minus :size="13" aria-hidden="true" />
        </Button>
        <span
          class="min-w-[46px] text-center font-mono text-[12px] text-foreground"
          data-graph-zoom
        >
          {{ zoomPercent }}
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-label="放大关系图"
          data-graph-zoom-in
          @click="zoomIn"
        >
          <Plus :size="13" aria-hidden="true" />
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          data-graph-reset
          @click="resetView"
        >
          <RotateCcw :size="13" aria-hidden="true" />
          重置视图
        </Button>
      </div>
    </div>

    <!-- 交互式 SVG 画布：支持滚轮缩放、拖拽背景平移、拖拽单个表节点 -->
    <div
      class="relative min-h-0 flex-1 overflow-hidden select-none"
      :style="{ minHeight: `${minHeight}px` }"
      :class="dragState ? 'cursor-grabbing' : 'cursor-grab'"
      @wheel.prevent="handleWheel"
      @pointerdown="startPan"
      @pointermove="handlePointerMove"
      @pointerup="stopDrag"
      @pointercancel="stopDrag"
      @pointerleave="stopDrag"
    >
      <svg
        class="block size-full"
        role="img"
        aria-label="数据表关系图"
        :viewBox="`0 0 ${layout.width} ${layout.height}`"
        preserveAspectRatio="xMidYMin meet"
      >
        <defs>
          <pattern id="tao-er-grid" width="24" height="24" patternUnits="userSpaceOnUse">
            <circle cx="1.5" cy="1.5" r="1" fill="var(--border)" opacity="0.65" />
          </pattern>
        </defs>

        <rect width="100%" height="100%" fill="url(#tao-er-grid)" />

        <g :transform="`translate(${pan.x} ${pan.y}) scale(${scale})`">
          <!-- 孤立表分区提示线 -->
          <g v-if="layout.isolatedBandY !== null">
            <line
              :x1="CANVAS_PAD"
              :y1="layout.isolatedBandY"
              :x2="layout.width - CANVAS_PAD"
              :y2="layout.isolatedBandY"
              stroke="var(--border)"
              stroke-dasharray="5 5"
              stroke-width="1.2"
            />
            <text
              :x="CANVAS_PAD"
              :y="layout.isolatedBandY + 20"
              fill="var(--muted-foreground)"
              font-size="12"
              font-weight="600"
            >
              {{ mode === 'business' ? '孤立表（无已确认关联）' : '孤立表（暂无表间关系）' }}
            </text>
          </g>

          <!-- 字段级精确连线层 -->
          <g v-for="edge in renderedEdges" :key="edge.key" :data-graph-edge="edge.relationId">
            <!-- 透明加宽命中层，方便点击选中细连线 -->
            <path
              :d="edge.path"
              fill="none"
              stroke="transparent"
              stroke-width="14"
              class="cursor-pointer"
              @pointerdown.stop
              @click.stop="emit('select-relation', edge.relationId)"
            />
            <path
              :d="edge.path"
              fill="none"
              :stroke="edge.strokeColor"
              :stroke-width="edge.selected ? 2.6 : 1.8"
              :stroke-dasharray="edge.dashArray || undefined"
              class="pointer-events-none transition-[stroke-width]"
            />
            <!-- 起止字段圆点锚标 -->
            <circle
              :cx="edge.startX"
              :cy="edge.startY"
              r="3.8"
              :fill="edge.strokeColor"
              class="pointer-events-none"
            />
            <circle
              :cx="edge.endX"
              :cy="edge.endY"
              r="4.2"
              fill="var(--card)"
              :stroke="edge.strokeColor"
              stroke-width="2"
              class="pointer-events-none"
            />
            <!-- 首对字段展示基数与来历标签药丸 -->
            <g
              v-if="edge.pairIndex === 0"
              class="cursor-pointer"
              :data-graph-edge-label="edge.relationId"
              @pointerdown.stop
              @click.stop="emit('select-relation', edge.relationId)"
            >
              <rect
                :x="edge.labelX - labelPillWidth(edge.label) / 2"
                :y="edge.labelY - 11"
                :width="labelPillWidth(edge.label)"
                height="22"
                rx="11"
                :fill="edge.selected ? 'var(--accent)' : 'var(--card)'"
                :stroke="edge.strokeColor"
                :stroke-width="edge.selected ? 1.6 : 1.1"
              />
              <text
                :x="edge.labelX"
                :y="edge.labelY + 4"
                text-anchor="middle"
                :fill="edge.strokeColor"
                font-size="11"
                font-weight="600"
              >
                {{ edge.label }}
              </text>
              <title>
                {{ edge.fromFieldLabel }} → {{ edge.toFieldLabel }}（{{ edge.label }}）
              </title>
            </g>
          </g>

          <!-- 表节点层 -->
          <g
            v-for="node in layout.nodes"
            :key="node.table.id"
            :transform="`translate(${node.x} ${node.y})`"
            :data-graph-node="node.table.id"
            :data-graph-isolated="String(node.isolated)"
            class="cursor-move"
            @pointerdown.stop="startNodeDrag(node.table.id, $event)"
            @click.stop="emit('select-table', node.table.id)"
          >
            <rect
              :width="node.width"
              :height="node.height"
              rx="12"
              fill="var(--card)"
              :stroke="node.isolated ? 'var(--border)' : 'var(--primary)'"
              :stroke-opacity="node.isolated ? 1 : 0.42"
              stroke-width="1.4"
            />
            <!-- 表头区 -->
            <rect
              :width="node.width"
              :height="HEADER_HEIGHT"
              rx="12"
              fill="var(--secondary)"
            />
            <rect
              :y="HEADER_HEIGHT - 10"
              :width="node.width"
              height="10"
              fill="var(--secondary)"
            />
            <line
              x1="0"
              :y1="HEADER_HEIGHT"
              :x2="node.width"
              :y2="HEADER_HEIGHT"
              stroke="var(--border)"
              stroke-width="1"
            />

            <!-- 主标题：真实表名 -->
            <text
              x="12"
              y="20"
              fill="var(--foreground)"
              font-size="12.5"
              font-weight="700"
              font-family="var(--as-mono-font)"
            >
              {{ tablePhysicalLabel(node.table).slice(0, 26) }}
            </text>
            <!-- 副标题：中文释义 + 未就绪提示 -->
            <text x="12" y="37" fill="var(--muted-foreground)" font-size="11">
              {{
                hasDistinctChineseName(node.table)
                  ? node.table.name.slice(0, 18)
                  : node.isolated
                    ? '孤立表'
                    : '已关联表'
              }}
            </text>
            <g v-if="!node.table.ready">
              <rect
                :x="node.width - 60"
                y="24"
                width="50"
                height="17"
                rx="8"
                fill="var(--as-warn-bg)"
                stroke="var(--as-warn-bd)"
              />
              <text
                :x="node.width - 35"
                y="36"
                text-anchor="middle"
                fill="var(--as-warn-ink)"
                font-size="10"
                font-weight="600"
              >
                未就绪
              </text>
            </g>

            <!-- 字段行列表 -->
            <g
              v-for="(field, idx) in node.table.fields"
              :key="field.id"
              :transform="`translate(0 ${HEADER_HEIGHT + idx * ROW_HEIGHT})`"
              :data-graph-field="field.id"
            >
              <rect
                v-if="linkedFieldIds.has(field.id)"
                x="4"
                y="2"
                :width="node.width - 8"
                :height="ROW_HEIGHT - 4"
                rx="6"
                fill="var(--accent)"
              />
              <text
                x="12"
                y="17"
                fill="var(--foreground)"
                font-size="11.5"
                font-family="var(--as-mono-font)"
              >
                {{ field.physical_name.slice(0, 18) }}
              </text>
              <text
                :x="node.width - 12"
                y="17"
                text-anchor="end"
                :fill="
                  field.key === 'primary'
                    ? 'var(--primary)'
                    : field.key === 'foreign'
                      ? 'var(--as-info-ink)'
                      : 'var(--muted-foreground)'
                "
                font-size="10.5"
                font-weight="600"
              >
                {{
                  field.key === 'primary'
                    ? 'PK'
                    : field.key === 'foreign'
                      ? 'FK'
                      : field.type
                }}
              </text>
            </g>

            <text
              v-if="!node.table.fields.length"
              x="12"
              :y="HEADER_HEIGHT + 18"
              fill="var(--muted-foreground)"
              font-size="11"
            >
              暂无已开放字段
            </text>
          </g>
        </g>
      </svg>
    </div>

    <div
      class="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-secondary/40 px-3.5 py-1.5 text-[11.5px] text-muted-foreground"
    >
      <span>操作提示：滚轮缩放画布，拖拽空白区域平移，拖动任意表卡片调整排布。</span>
      <span v-if="visibleTables.length === 1 && !visibleRelations.length">
        当前仅含单张表，无需跨表关联。
      </span>
    </div>
  </div>
</template>
