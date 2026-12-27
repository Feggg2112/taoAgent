/** 03 数据目录与关系：业务端只读表结构与关系图，管理端三栏配置台。 */
import { Database } from '@lucide/vue'
import type { FeatureRoutes } from '@/router/types'

export default {
  routes: [
    {
      path: '/sources/:sourceId?',
      name: 'sources',
      component: () => import('./BusinessSourcesView.vue'),
      meta: { title: '数据源', pages: ['P-18'] },
    },
    {
      path: '/admin/sources/:sourceId',
      name: 'admin-source-config',
      component: () => import('./AdminSourceConsoleView.vue'),
      meta: { title: '数据源配置', access: 'admin', nav: 'admin-sources', pages: ['P-23'] },
    },
  ],
  nav: [
    {
      to: 'sources',
      label: '数据源',
      icon: Database,
      audience: 'member',
      group: 'work',
      order: 20,
    },
  ],
} satisfies FeatureRoutes
