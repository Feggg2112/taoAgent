/** 应用入口。模拟模式下先启动模拟服务，再发第一个请求。 */
import { VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'
import { createApp } from 'vue'
import { createWebHistory } from 'vue-router'
import { queryClient } from '@/api/query-client'
import { createAppRouter } from '@/router'
import App from './App.vue'
import './styles/main.css'

async function start() {
  if (__MOCK__) {
    const { startMocks } = await import('@/mocks/browser')
    await startMocks()
  }
  const app = createApp(App)
  app.use(createPinia())
  app.use(VueQueryPlugin, { queryClient })
  app.use(createAppRouter(createWebHistory()))
  if (__LOCAL_ACCOUNTS__ && location.hostname === '127.0.0.1') {
    const { installAccounts } = await import('./local-accounts')
    installAccounts(app)
  }
  app.mount('#app')
}

void start()
