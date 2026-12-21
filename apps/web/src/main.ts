/** 前端应用启动入口：挂载 Pinia、初始化双维全局主题、路由与全局样式。 */
import { createPinia } from 'pinia'
import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router'
import { useThemeStore } from './stores/theme'
import './styles/main.css'

const pinia = createPinia()
const app = createApp(App)
app.use(pinia)
useThemeStore(pinia).init()
app.use(router)
app.mount('#app')
