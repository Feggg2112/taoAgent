/** 服务端数据的缓存。只用来避免同一次渲染里重复请求，刷新和重开页面一律重取。 */
import { QueryClient } from '@tanstack/vue-query'
import { isProblem } from './problem'

/** 全局唯一的查询缓存。换账号时必须清空，避免上一个账号的数据留在页面上。 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 0,
      // 取数会真实查询源库，切换窗口时不自动重取
      refetchOnWindowFocus: false,
      // 只有断网自动重试一次。来源繁忙、未核实等由用户决定是否重试
      retry: (failures, error) => failures < 1 && isProblem(error, 'NETWORK_ERROR'),
    },
    mutations: { retry: false },
  },
})
