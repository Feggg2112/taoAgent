<script setup lang="ts">
/** 双维全局主题切换器：正交切换外观模式（浅色/深色/跟随系统）与四色交响色系。 */
import {
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@agent-studio/ui'
import { Check, Monitor, Moon, RotateCcw, Sun } from '@lucide/vue'
import { computed } from 'vue'
import { useAuthStore } from '@/stores/auth'
import {
  ACCENT_OPTIONS,
  APPEARANCE_OPTIONS,
  useThemeStore,
  type ThemeAccent,
  type ThemeAppearance,
} from '@/stores/theme'

/** ThemeSwitcher 组件属性。 */
interface Props {
  /** 是否在菜单底部展示「恢复默认主题与表格样式」入口（工作台存在预览时启用）。 @default false */
  showResetStyle?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  showResetStyle: false,
})

const emit = defineEmits<{
  /** 点击恢复默认主题与表格样式时触发。 */
  resetStyle: []
}>()

const theme = useThemeStore()
const auth = useAuthStore()

function selectAppearance(next: ThemeAppearance) {
  theme.setAppearance(next)
  void auth.syncThemePreference(theme.accent, next)
}

function selectAccent(next: ThemeAccent) {
  theme.setAccent(next)
  void auth.syncThemePreference(next, theme.appearance)
}

const appearanceIcons: Record<ThemeAppearance, typeof Sun> = {
  light: Sun,
  dark: Moon,
  system: Monitor,
}

const CurrentModeIcon = computed(() => appearanceIcons[theme.appearance])
</script>

<template>
  <DropdownMenu>
    <DropdownMenuTrigger as-child>
      <Button
        variant="outline"
        size="sm"
        aria-label="切换全局主题"
        class="h-8 gap-2 rounded-lg px-2.5 max-[820px]:size-8 max-[820px]:px-0"
      >
        <span class="inline-flex items-center shrink-0 max-[820px]:hidden" aria-hidden="true">
          <i
            v-for="(color, idx) in theme.currentAccentOption.chord"
            :key="idx"
            class="size-[9px] rounded-full border-[1.2px] border-card transition-colors duration-200"
            :class="idx > 0 && '-ml-[2.5px]'"
            :style="{ backgroundColor: color }"
          />
        </span>
        <component :is="CurrentModeIcon" :size="15" />
        <span class="text-[12.5px] max-[820px]:hidden">
          {{ theme.currentAccentOption.name }}
        </span>
      </Button>
    </DropdownMenuTrigger>

    <DropdownMenuContent align="end" class="w-[284px] rounded-[13px] p-3.5">
      <DropdownMenuLabel
        class="px-0.5 pt-0 pb-2 text-[11px] font-semibold tracking-[0.03em] text-muted-foreground"
      >
        外观模式
      </DropdownMenuLabel>
      <div class="grid grid-cols-3 gap-[2px] rounded-[9px] bg-secondary p-[3px]">
        <button
          v-for="item in APPEARANCE_OPTIONS"
          :key="item.id"
          type="button"
          class="inline-flex items-center justify-center gap-1 rounded-[7px] px-1.5 py-[5px] text-xs font-medium transition-all cursor-pointer outline-none focus-visible:outline-2 focus-visible:outline-primary"
          :class="
            theme.appearance === item.id
              ? 'bg-card text-primary shadow-[0_1px_3px_rgba(18,22,56,0.12)] font-semibold'
              : 'text-muted-foreground hover:text-foreground'
          "
          :aria-pressed="theme.appearance === item.id"
          @click="selectAppearance(item.id)"
        >
          <component :is="appearanceIcons[item.id]" :size="13" />
          <span>{{ item.name }}</span>
        </button>
      </div>

      <DropdownMenuLabel
        class="px-0.5 pt-3 pb-2 text-[11px] font-semibold tracking-[0.03em] text-muted-foreground"
      >
        四色交响色系
      </DropdownMenuLabel>
      <div class="grid grid-cols-2 gap-1.5">
        <button
          v-for="item in ACCENT_OPTIONS"
          :key="item.id"
          type="button"
          class="flex items-center gap-[7px] rounded-[9px] border px-[9px] py-[7px] text-[12.5px] transition-all cursor-pointer outline-none focus-visible:outline-2 focus-visible:outline-primary"
          :class="
            theme.accent === item.id
              ? 'border-primary bg-accent text-primary font-semibold'
              : 'border-border bg-card text-foreground hover:border-primary/45 hover:bg-accent/60'
          "
          :aria-pressed="theme.accent === item.id"
          @click="selectAccent(item.id)"
        >
          <span class="inline-flex items-center shrink-0" aria-hidden="true">
            <i
              v-for="(color, idx) in item.chord"
              :key="idx"
              class="size-[9px] rounded-full border-[1.2px] border-card"
              :class="idx > 0 && '-ml-[2.5px]'"
              :style="{ backgroundColor: color }"
            />
          </span>
          <span class="truncate">{{ item.name }}</span>
          <Check v-if="theme.accent === item.id" :size="13" class="ml-auto shrink-0 text-primary" />
        </button>
      </div>

      <template v-if="props.showResetStyle">
        <DropdownMenuSeparator class="my-2.5" />
        <DropdownMenuItem @select="emit('resetStyle')">
          <RotateCcw :size="14" />
          <span>恢复默认主题与表格样式</span>
        </DropdownMenuItem>
      </template>
    </DropdownMenuContent>
  </DropdownMenu>
</template>
