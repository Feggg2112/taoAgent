/** 09 资产交接：停用账号详情、直接撤销分享和一键交接，入口在“用户与权限”的行操作。 */
import type { FeatureRoutes } from '@/router/types'

const HandoversView = () => import('./HandoversView.vue')

export default {
  routes: [
    {
      path: '/admin/users/:userId',
      name: 'admin-user-detail',
      component: HandoversView,
      props: { mode: 'detail' },
      meta: { title: '账号详情与分享', access: 'admin', nav: 'admin-users', pages: ['P-26'] },
    },
    {
      path: '/admin/users/:userId/handover',
      name: 'admin-user-handover',
      component: HandoversView,
      props: { mode: 'handover' },
      meta: { title: '一键资产交接', access: 'admin', nav: 'admin-users', pages: ['P-27'] },
    },
  ],
} satisfies FeatureRoutes
