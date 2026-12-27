/**
 * 看板只读渲染器与执行依据抽屉统一出口。
 *
 * 供草稿预览、已保存运行页（`features/boards`）与访客只读分享页（`features/sharing`）直接导入。
 */

export { default as BoardRenderer } from './BoardRenderer.vue'
export { default as EvidenceDrawer } from './EvidenceDrawer.vue'
export { useInteraction } from './useInteraction'
export { formatCell, formatNumberString } from './format'
export type {
  BoardRendererProps,
  CaliberInfo,
  QueryContext,
} from './types'
