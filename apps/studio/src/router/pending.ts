/** 尚未实现的页面。对应任务完成时，把 `pendingPage(…)` 换成真正的路由。 */
import type { RouteMeta, RouteRecordRaw } from 'vue-router'

/**
 * 声明一个“建设中”的页面。
 * @param task 负责实现它的任务编号，见《开发任务》。
 */
export function pendingPage(options: {
  path: string
  name: string
  task: string
  meta: RouteMeta
}): RouteRecordRaw {
  const { path, name, task, meta } = options
  return {
    path,
    name,
    meta,
    component: () => import('@/components/UnderConstruction.vue'),
    props: { title: meta.title, task },
  }
}
