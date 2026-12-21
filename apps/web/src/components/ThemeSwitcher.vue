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
import {
  ACCENT_OPTIONS,
  APPEARANCE_OPTIONS,
  useThemeStore,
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
        class="h-8 gap-2 px-2.5 max-[820px]:size-8 max-[820px]:px-0"
      >
        <span class="inline-flex items-center shrink-0 max-[820px]:hidden" aria-hidden="true">
          <i
            v-for="(color, idx) in theme.currentAccentOption.chord"
            :key="idx"
            class="size-2.5 rounded-full border border-card transition-colors"
            :class="idx > 0 && '-ml-1'"
            :style="{ backgroundColor: color }"
          />
        </span>
        <component :is="CurrentModeIcon" :size="15" />
        <span class="text-[12.5px] max-[820px]:hidden">
          {{ theme.currentAccentOption.name }}
        </span>
      </Button>
    </DropdownMenuTrigger>

    <DropdownMenuContent align="end" class="w-[280px] p-3">
      <DropdownMenuLabel class="px-1 pt-0 pb-2 text-[11.5px] font-semibold text-muted-foreground">
        外观模式（深浅跟随）
      </DropdownMenuLabel>
      <div class="grid grid-cols-3 gap-1 rounded-lg border border-border bg-secondary p-1">
        <button
          v-for="item in APPEARANCE_OPTIONS"
          :key="item.id"
          type="button"
          class="inline-flex items-center justify-center gap-1 rounded-md px-2 py-1.5 text-[12px] font-medium transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          :class="
            theme.appearance === item.id
              ? 'bg-card text-primary shadow-xs font-semibold'
              : 'text-muted-foreground hover:text-foreground'
          "
          :aria-pressed="theme.appearance === item.id"
          @click="theme.setAppearance(item.id)"
        >
          <component :is="appearanceIcons[item.id]" :size="13" />
          <span>{{ item.name }}</span>
        </button>
      </div>

      <DropdownMenuLabel class="px-1 pt-3 pb-2 text-[11.5px] font-semibold text-muted-foreground">
        四色交响色系（品牌与全站同步）
      </DropdownMenuLabel>
      <div class="grid grid-cols-2 gap-1.5">
        <button
          v-for="item in ACCENT_OPTIONS"
          :key="item.id"
          type="button"
          class="flex items-center gap-2 rounded-lg border px-2.5 py-2 text-[12.5px] transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          :class="
            theme.accent === item.id
              ? 'border-primary bg-accent text-accent-foreground font-semibold'
              : 'border-border bg-card text-foreground hover:bg-accent/60'
          "
          :aria-pressed="theme.accent === item.id"
          @click="theme.setAccent(item.id)"
        >
          <span class="inline-flex items-center shrink-0" aria-hidden="true">
            <i
              v-for="(color, idx) in item.chord"
              :key="idx"
              class="size-2.5 rounded-full border border-card"
              :class="idx > 0 && '-ml-1'"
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
