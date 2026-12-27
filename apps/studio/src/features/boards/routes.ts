/** 07 看板编辑与复用：我的看板、已归档、草稿页与已保存版本页。 */
import { LayoutDashboard } from '@lucide/vue'
import type { FeatureRoutes } from '@/router/types'

const BoardsListView = () => import('./BoardsListView.vue')

export default {
  routes: [
    {
      path: '/boards',
      name: 'boards',
      component: BoardsListView,
      props: { archived: false },
      meta: { title: '我的看板', pages: ['P-13'] },
    },
    {
      path: '/boards/archived',
      name: 'boards-archived',
      component: BoardsListView,
      props: { archived: true },
      meta: { title: '已归档看板', nav: 'boards', pages: ['P-14'] },
    },
    // 草稿预览、口径确认、核对与保存版本页（保留原路由名 board-editor）
    {
      path: '/boards/:boardId/edit',
      name: 'board-editor',
      component: () => import('./BoardDraftView.vue'),
      meta: {
        title: '看板编辑器',
        layout: 'focus',
        pages: ['P-06', 'P-07', 'P-08', 'P-09', 'P-10', 'P-11'],
      },
    },
    // 不带版本号时打开最新正式版本（保留原路由名 board-page）
    {
      path: '/boards/:boardId/versions/:versionId?',
      name: 'board-page',
      component: () => import('./BoardVersionView.vue'),
      meta: { title: '看板', layout: 'focus', pages: ['P-12'] },
    },
  ],
  nav: [
    {
      to: 'boards',
      label: '我的看板',
      icon: LayoutDashboard,
      audience: 'member',
      group: 'work',
      order: 10,
    },
  ],
} satisfies FeatureRoutes
