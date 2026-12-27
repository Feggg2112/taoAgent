/** 02 数据源与文件：平台来源列表和个人文件。上传、换版和删除确认是这两个页面上的弹窗。 */
import { Database, FolderOpen } from '@lucide/vue'
import type { FeatureRoutes } from '@/router/types'

export default {
  routes: [
    {
      path: '/admin/sources',
      name: 'admin-sources',
      component: () => import('./AdminSourcesView.vue'),
      meta: { title: '数据源管理', access: 'admin', pages: ['P-21', 'P-22'] },
    },
    {
      path: '/files',
      name: 'files',
      component: () => import('./PersonalFilesView.vue'),
      meta: { title: '个人文件', pages: ['P-15', 'P-16', 'P-17'] },
    },
  ],
  nav: [
    {
      to: 'admin-sources',
      label: '数据源管理',
      icon: Database,
      audience: 'admin',
      group: 'platform',
      order: 10,
    },
    {
      to: 'files',
      label: '个人文件',
      icon: FolderOpen,
      audience: 'admin',
      group: 'private',
      order: 10,
    },
    {
      to: 'files',
      label: '个人文件',
      icon: FolderOpen,
      audience: 'member',
      group: 'work',
      order: 30,
    },
  ],
} satisfies FeatureRoutes
