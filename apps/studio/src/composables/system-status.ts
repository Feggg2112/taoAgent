/** 系统状态。只用来提示助手能不能用，不影响已保存页面和分享。 */
import { useQuery } from '@tanstack/vue-query'
import { computed } from 'vue'
import { api, call } from '@/api/client'

/** 每分钟读取一次 Worker 和默认模型的状态。读取失败时不提示，避免误报。 */
export function useSystemStatus() {
  const query = useQuery({
    queryKey: ['system-status'],
    queryFn: ({ signal }) => call(api.GET('/api/v1/system/status', { signal })),
    refetchInterval: 60_000,
  })
  /** 助手不可用的原因：`worker` 后台没有运行，`model` 没有可用模型。可用或未知时为空。 */
  const assistantIssue = computed<'worker' | 'model' | null>(() => {
    const status = query.data.value
    if (!status) return null
    if (!status.worker.online) return 'worker'
    return status.model.available ? null : 'model'
  })
  return { ...query, assistantIssue }
}
