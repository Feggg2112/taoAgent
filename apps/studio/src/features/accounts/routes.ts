/** 01 账号与权限：登录、注册、无权访问，以及用户与权限管理。主题切换（P-04）在公共外壳里。 */
import { Users } from '@lucide/vue'
import type { FeatureRoutes } from '@/router/types'

const AuthView = () => import('./AuthView.vue')

export default {
  routes: [
    {
      path: '/login',
      name: 'login',
      component: AuthView,
      props: { mode: 'login' },
      meta: { title: '登录', access: 'anonymous', layout: 'focus', pages: ['P-01'] },
    },
    {
      path: '/register',
      name: 'register',
      component: AuthView,
      props: { mode: 'register' },
      meta: { title: '注册', access: 'anonymous', layout: 'focus', pages: ['P-02'] },
    },
    {
      path: '/forbidden',
      name: 'forbidden',
      component: () => import('./ForbiddenView.vue'),
      meta: { title: '无权访问', pages: ['P-05'] },
    },
    {
      path: '/admin/users',
      name: 'admin-users',
      component: () => import('./AdminUsersView.vue'),
      meta: { title: '用户与权限', access: 'admin', pages: ['P-25'] },
    },
  ],
  nav: [
    {
      to: 'admin-users',
      label: '用户与权限',
      icon: Users,
      audience: 'admin',
      group: 'platform',
      order: 20,
    },
  ],
} satisfies FeatureRoutes
