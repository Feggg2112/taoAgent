/** 智能体与模型配置状态仓库，负责与后端 CRUD 同步并统一刷新列表。 */
import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api } from '@/api/client'
import type { AgentItem, AgentPayload, ModelItem, ModelPayload } from '@/types/spec'

/** 管理全局智能体列表、模型列表及其加载状态。 */
export const useConfigStore = defineStore('config', () => {
  const agents = ref<AgentItem[]>([])
  const models = ref<ModelItem[]>([])
  const loaded = ref(false)
  const loadError = ref('')

  /** 并行拉取最新智能体与模型列表，失败时记录错误信息并继续向上抛出。 */
  async function loadAll() {
    loadError.value = ''
    try {
      const [agentList, modelList] = await Promise.all([api.listAgents(), api.listModels()])
      agents.value = agentList
      models.value = modelList
      loaded.value = true
    } catch (err: unknown) {
      loadError.value = err instanceof Error ? err.message : '配置加载失败'
      throw err
    }
  }

  /** 新增或更新智能体后全量刷新配置列表。 */
  async function saveAgent(payload: AgentPayload, id?: string) {
    if (id) await api.updateAgent(id, payload)
    else await api.createAgent(payload)
    await loadAll()
  }

  /** 删除指定智能体后全量刷新配置列表。 */
  async function removeAgent(id: string) {
    await api.deleteAgent(id)
    await loadAll()
  }

  /** 新增或更新模型后全量刷新配置列表；`keepKey` 为 true 时保留已有密钥。 */
  async function saveModel(payload: ModelPayload, id?: string, keepKey = false) {
    if (id) await api.updateModel(id, payload, keepKey)
    else await api.createModel(payload)
    await loadAll()
  }

  /** 删除指定模型后全量刷新配置列表。 */
  async function removeModel(id: string) {
    await api.deleteModel(id)
    await loadAll()
  }

  /** 探测模型服务连通性并返回耗时（毫秒）。 */
  async function testModel(payload: ModelPayload, savedId = '') {
    return api.testModel(payload, savedId)
  }

  return {
    agents,
    models,
    loaded,
    loadError,
    loadAll,
    saveAgent,
    removeAgent,
    saveModel,
    removeModel,
    testModel,
  }
})
