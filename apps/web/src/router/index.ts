/** 应用路由表：统一采用多用户 AI 看板平台（工作台首页、看板编辑器与访客只读分享页）。 */
import { createRouter, createWebHistory } from 'vue-router'
import DashboardEditorView from '@/views/DashboardEditorView.vue'
import ShareView from '@/views/ShareView.vue'
import StudioHomeView from '@/views/StudioHomeView.vue'

/** Vue Router 实例，使用 History 模式并随路由元信息同步页面标题。 */
export const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'studio',
      component: StudioHomeView,
      meta: { title: 'Agent Studio · AI 看板工作台' },
    },
    {
      path: '/dashboards/:id',
      name: 'dashboard-editor',
      component: DashboardEditorView,
      meta: { title: '看板编辑器 · Agent Studio' },
    },
    {
      path: '/share/:token',
      name: 'public-share',
      component: ShareView,
      meta: { title: '只读看板分享 · Agent Studio' },
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/',
    },
  ],
})

router.afterEach((to) => {
  if (typeof to.meta.title === 'string') {
    document.title = to.meta.title
  }
})
