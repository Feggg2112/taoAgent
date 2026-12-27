/** 路由与访问守卫。守卫只负责引导，真正的权限由接口判断。 */
import {
  createRouter,
  type RouteLocationNormalized,
  type RouteLocationRaw,
  type Router,
  type RouterHistory,
} from 'vue-router'
import { onUnauthenticated } from '@/api/client'
import { showToast } from '@/composables/toast'
import { useSessionStore } from '@/stores/session'
import { homeRoute } from './home'
import { featureRoutes } from './registry'
import type { Access } from './types'

const accessOf = (route: Pick<RouteLocationNormalized, 'meta'>): Access =>
  route.meta.access ?? 'user'

/**
 * 登录后要去的页面。`redirect` 来自地址栏，只接受站内路径，
 * 并且当前角色能打开，否则回到首页。
 */
export function afterLogin(router: Router, redirect: unknown, isAdmin: boolean): RouteLocationRaw {
  const home = homeRoute(isAdmin)
  // “//host” 和 “/\host” 会被浏览器当成其他站点
  if (typeof redirect !== 'string' || !/^\/(?![/\\])/.test(redirect)) return home
  const target = router.resolve(redirect)
  const access = accessOf(target)
  const allowed = access === 'user' || (access === 'admin' && isAdmin)
  return allowed && target.name !== 'forbidden' ? target.fullPath : home
}

/** 创建路由。测试时传入内存历史。 */
export function createAppRouter(history: RouterHistory): Router {
  const router = createRouter({
    history,
    routes: [
      ...featureRoutes,
      {
        path: '/:pathMatch(.*)*',
        name: 'not-found',
        component: () => import('@/components/NotFound.vue'),
        meta: { title: '没有找到页面', pages: [] },
      },
    ],
  })
  const session = useSessionStore()

  router.beforeEach(async (to) => {
    const access = accessOf(to)
    if (access === 'public') return true
    try {
      await session.ensure()
    } catch {
      // 不知道是否登录。App.vue 按 session.loadError 显示重试，登录页仍可打开
      return true
    }
    if (access === 'anonymous') return session.user ? homeRoute(session.isAdmin) : true
    if (!session.user) {
      const query = to.fullPath === '/' ? {} : { redirect: to.fullPath }
      return { name: 'login', query }
    }
    if (access === 'admin' && !session.isAdmin) return { name: 'forbidden', replace: true }
    return true
  })

  router.afterEach((to) => {
    document.title = `${to.meta.title} · Tao Agent`
  })

  // 发布新版本后旧页面的脚本已不存在，或刚好断网
  router.onError(() => showToast('页面没有加载出来，请检查网络后刷新', 'error'))

  onUnauthenticated(() => {
    session.clear()
    const current = router.currentRoute.value
    if (!current.matched.length || !['user', 'admin'].includes(accessOf(current))) return
    showToast('登录已失效，请重新登录')
    void router.push({ name: 'login', query: { redirect: current.fullPath } })
  })

  return router
}
