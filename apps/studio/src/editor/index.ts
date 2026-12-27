/**
 * 低代码看板可视化编辑器统一出口（P-06，T-17）。
 *
 * 对外公开主组件 `LowCodeEditor`、草稿状态 Pinia Store `useEditorStore`、
 * 组件库元数据 `WIDGET_LIBRARY` 与公开属性/事件类型定义。
 */

export { default as LowCodeEditor } from './LowCodeEditor.vue'
export { useEditorStore } from './useEditorStore'
export { WIDGET_LIBRARY } from './types'
export type {
  DraftDetail,
  DraftUpdatedPayload,
  EditorIssueItem,
  LowCodeEditorProps,
  PathCandidateOption,
  RevisionConflictInfo,
  WidgetLibraryItem,
} from './types'
