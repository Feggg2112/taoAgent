<script setup lang="ts">
/**
 * 账号登录 / 注册弹窗（高保真居中认证卡视觉）：
 * 展示 LOGO 06-F + STUDIO 标签、独立未登录双维主题切换器、浅强调说明条与表单校验。
 */
import { Button, Dialog, DialogContent, FormField, Input } from '@agent-studio/ui'
import { ref, watch } from 'vue'
import BrandMark from '@/components/BrandMark.vue'
import ThemeSwitcher from '@/components/ThemeSwitcher.vue'
import { showToast } from '@/composables/useToast'
import { useAuthStore } from '@/stores/auth'

interface Props {
  /** 是否打开认证弹窗。 */
  open: boolean
}

const props = defineProps<Props>()
const emit = defineEmits<{
  /** 更新弹窗开关状态。 */
  'update:open': [value: boolean]
  /** 登录或注册成功后触发。 */
  success: []
}>()

const auth = useAuthStore()
const tab = ref<'login' | 'register'>('login')
const username = ref('')
const password = ref('')
const displayName = ref('')
const localError = ref('')

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      localError.value = ''
    }
  },
)

async function submit() {
  localError.value = ''
  if (!username.value.trim() || !password.value) {
    localError.value = '请填写用户名与密码'
    return
  }
  try {
    if (tab.value === 'login') {
      await auth.login(username.value.trim(), password.value)
      showToast(`欢迎回来，${auth.user?.displayName || auth.user?.username || username.value}`)
    } else {
      await auth.register(username.value.trim(), password.value, displayName.value.trim())
      showToast('注册成功，已自动登录')
    }
    password.value = ''
    emit('update:open', false)
    emit('success')
  } catch (err) {
    localError.value = err instanceof Error ? err.message : '操作失败'
  }
}
</script>

<template>
  <Dialog :open="props.open" @update:open="(v) => emit('update:open', v)">
    <DialogContent :show-close-button="true" class="w-[min(420px,95vw)] rounded-[16px] p-7">
      <!-- 顶部品牌与未登录独立主题切换器 -->
      <div class="flex items-center justify-between gap-2 pr-6">
        <div class="as-brand-hover flex items-center gap-2">
          <BrandMark :size="30" />
          <span class="text-[16px] font-bold tracking-[-0.03em] text-foreground">Agent Studio</span>
          <span class="as-brand-tag">STUDIO</span>
        </div>
        <ThemeSwitcher />
      </div>

      <div class="space-y-2">
        <h2 class="text-[16.5px] font-bold tracking-[-0.02em] text-foreground">
          {{ tab === 'login' ? '欢迎回来' : '注册个人账号' }}
        </h2>
        <div class="as-notice">
          {{
            tab === 'login'
              ? '登录后即可持久化保存个人文件、多页看板草稿、版本快照与多段对话历史；未登录态主题与各账号主题相互独立。'
              : '自助注册账号默认为普通用户，个人上传文件与看板资源仅本人可见，密码请不少于 8 位。'
          }}
        </div>
      </div>

      <div class="as-seg" role="tablist" aria-label="认证模式">
        <button
          type="button"
          role="tab"
          :aria-selected="tab === 'login'"
          :class="{ on: tab === 'login' }"
          @click="tab = 'login'"
        >
          账号登录
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="tab === 'register'"
          :class="{ on: tab === 'register' }"
          @click="tab = 'register'"
        >
          注册新账号
        </button>
      </div>

      <form class="flex flex-col gap-3" @submit.prevent="submit">
        <FormField label="用户名" compact>
          <Input
            :model-value="username"
            placeholder="字母、数字、下划线或连字符（3~32位）"
            autocomplete="username"
            @update:model-value="(v) => (username = v)"
          />
        </FormField>

        <FormField v-if="tab === 'register'" label="显示名称（可选）" compact>
          <Input
            :model-value="displayName"
            placeholder="如：林悦"
            @update:model-value="(v) => (displayName = v)"
          />
        </FormField>

        <FormField label="密码" compact>
          <Input
            :model-value="password"
            type="password"
            placeholder="至少 8 位密码"
            :autocomplete="tab === 'login' ? 'current-password' : 'new-password'"
            @update:model-value="(v) => (password = v)"
          />
        </FormField>

        <div v-if="localError || auth.authError" role="alert" class="as-err-box">
          {{ localError || auth.authError }}
        </div>

        <Button type="submit" :disabled="auth.loading" class="mt-1 h-9.5 w-full">
          {{ auth.loading ? '处理中…' : tab === 'login' ? '登录' : '创建账号并进入' }}
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="sm"
          class="w-full text-xs"
          @click="tab = tab === 'login' ? 'register' : 'login'"
        >
          {{ tab === 'login' ? '没有账号？注册个人账号' : '已有账号？返回登录' }}
        </Button>
      </form>
    </DialogContent>
  </Dialog>
</template>
