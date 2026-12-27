/** 04 模型与助手：供应商、模型和能力检测。 */
import { Cpu } from '@lucide/vue'
import type { FeatureRoutes } from '@/router/types'

export default {
  routes: [
    {
      path: '/admin/models',
      name: 'admin-models',
      component: () => import('./AdminModelsView.vue'),
      meta: { title: 'AI 配置', access: 'admin', pages: ['P-24'] },
    },
  ],
  nav: [
    {
      to: 'admin-models',
      label: 'AI 配置',
      icon: Cpu,
      audience: 'admin',
      group: 'platform',
      order: 30,
    },
  ],
} satisfies FeatureRoutes
