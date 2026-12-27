/** 08 只读分享：我的分享，以及访客打开的分享页。 */
import { Share2 } from '@lucide/vue'
import type { FeatureRoutes } from '@/router/types'

export default {
  routes: [
    {
      path: '/shares',
      name: 'shares',
      component: () => import('./MySharesView.vue'),
      meta: { title: '我的分享', pages: ['P-19'] },
    },
    // 访客页不读登录会话，页面里用 useLockedTheme 锁定发布主题。标题不能带看板名，设了密码时不得透露
    {
      path: '/s/:shareId',
      name: 'share-guest',
      component: () => import('./ShareGuestView.vue'),
      meta: { title: '只读分享', access: 'public', layout: 'blank', pages: ['P-20'] },
    },
  ],
  nav: [
    {
      to: 'shares',
      label: '我的分享',
      icon: Share2,
      audience: 'member',
      group: 'share',
      order: 10,
    },
  ],
} satisfies FeatureRoutes
