/** 各角色登录后的首页。 */
import { computed } from 'vue'
import type { RouteLocationRaw } from 'vue-router'
import { useSessionStore } from '@/stores/session'

/** 管理员进数据源管理，业务人员进新建看板。 */
export function homeRoute(isAdmin: boolean): RouteLocationRaw {
  return { name: isAdmin ? 'admin-sources' : 'home' }
}

/** 当前用户的首页，用于品牌标志和“返回首页”。 */
export function useHomeRoute() {
  const session = useSessionStore()
  return computed(() => homeRoute(session.isAdmin))
}
