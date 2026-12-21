/** 应用路由表：包含工作台、智能体管理、模型管理及兜底重定向。 */
import { createRouter, createWebHistory } from 'vue-router'
import AgentsView from '@/views/AgentsView.vue'
import ModelsView from '@/views/ModelsView.vue'
import WorkspaceView from '@/views/WorkspaceView.vue'

/** Vue Router 实例，使用 History 模式并随路由元信息同步页面标题。 */
export const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'workspace',
      component: WorkspaceView,
      meta: { title: '智能体工作台 · Agent Studio' },
    },
    {
      path: '/agents',
      name: 'agents',
      component: AgentsView,
      meta: { title: '智能体管理 · Agent Studio' },
    },
    {
      path: '/models',
      name: 'models',
      component: ModelsView,
      meta: { title: '模型管理 · Agent Studio' },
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
