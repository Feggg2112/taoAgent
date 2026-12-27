/** 汇总各功能的路由和侧栏入口。新增功能只需放一个 `src/features/<功能>/routes.ts`，不用改这里。 */
import type { RouteRecordRaw } from 'vue-router'
import type { FeatureRoutes, NavEntry, NavGroup } from './types'

const features = Object.values(
  import.meta.glob<FeatureRoutes>('../features/*/routes.ts', { eager: true, import: 'default' }),
)

/** 全部功能路由。 */
export const featureRoutes: RouteRecordRaw[] = features.flatMap((feature) => feature.routes)

const navEntries: NavEntry[] = features.flatMap((feature) => feature.nav ?? [])

/** 侧栏分组的次序和标题，没有标题的组之间只画分隔线。 */
const NAV_GROUPS: { id: NavGroup; label?: string }[] = [
  { id: 'create' },
  { id: 'work' },
  { id: 'share' },
  { id: 'platform', label: '平台管理空间' },
  { id: 'private', label: '个人私有空间' },
]

/** 某种角色能看到的侧栏，空的分组不返回。 */
export function navFor(audience: NavEntry['audience']) {
  return NAV_GROUPS.map((group) => ({
    ...group,
    entries: navEntries
      .filter((entry) => entry.audience === audience && entry.group === group.id)
      .sort((a, b) => a.order - b.order),
  })).filter((group) => group.entries.length)
}
