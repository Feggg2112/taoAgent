/** 05 对话分析：新建看板首页。对话轨在看板编辑器里，路由见 boards。 */
import { Plus } from '@lucide/vue'
import type { FeatureRoutes } from '@/router/types'

export default {
  routes: [
    {
      path: '/',
      name: 'home',
      component: () => import('./NewBoardHomeView.vue'),
      meta: { title: '新建看板', pages: ['P-03'] },
    },
  ],
  nav: [
    {
      to: 'home',
      label: '新建看板',
      icon: Plus,
      audience: 'member',
      group: 'create',
      order: 10,
    },
  ],
} satisfies FeatureRoutes
