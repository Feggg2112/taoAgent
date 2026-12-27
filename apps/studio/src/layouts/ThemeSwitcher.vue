<script setup lang="ts">
/** 主题切换（P-04）：色系与外观分别选择，立即生效并按账号记住。分享页锁定主题时不显示。 */
import { Monitor, Moon, Sun } from '@lucide/vue'
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from 'reka-ui'
import { computed } from 'vue'
import { ACCENTS, MODES, useThemeStore } from '@/stores/theme'

const theme = useThemeStore()

const accentName = computed(
  () => ACCENTS.find((accent) => accent.id === theme.active.accent)?.name ?? '',
)
const MODE_ICONS = { light: Sun, dark: Moon, system: Monitor }
const CHORD = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)']
</script>

<template>
  <PopoverRoot v-if="!theme.locked">
    <PopoverTrigger
      class="inline-flex h-8 shrink-0 items-center gap-[7px] rounded-full border border-border bg-secondary px-2.5 text-[12.5px] font-[550] transition-colors hover:border-primary/35"
      :aria-label="`切换主题，当前${accentName}`"
    >
      <span class="inline-flex gap-[2.5px]" aria-hidden="true">
        <i
          v-for="color in CHORD"
          :key="color"
          class="size-[7px] rounded-full"
          :style="{ background: color }"
        />
      </span>
      <component
        :is="theme.resolvedMode === 'dark' ? Moon : Sun"
        :size="14"
        :stroke-width="1.8"
        aria-hidden="true"
      />
      <span class="max-[480px]:hidden">{{ accentName }}</span>
    </PopoverTrigger>
    <PopoverPortal>
      <PopoverContent
        align="end"
        :side-offset="8"
        :collision-padding="10"
        aria-label="主题"
        class="z-80 flex w-[276px] animate-[popDown_0.16s_var(--as-ease-out)] flex-col gap-3 rounded-[14px] border border-border bg-popover px-3.5 py-3 text-popover-foreground shadow-[var(--as-shadow-popover)] outline-none"
      >
        <fieldset class="m-0 border-0 p-0">
          <legend class="mb-1.5 p-0 text-[12px] font-semibold text-muted-foreground">外观</legend>
          <div class="grid grid-cols-3 gap-0.5 rounded-[10px] border border-border bg-secondary p-[3px]">
            <label
              v-for="mode in MODES"
              :key="mode.id"
              class="flex cursor-pointer items-center justify-center gap-1.5 rounded-[7px] py-[5px] text-[12px] font-[580] text-muted-foreground transition-colors has-checked:bg-card has-checked:text-primary has-checked:shadow-xs has-focus-visible:outline-2 has-focus-visible:outline-ring"
            >
              <input
                type="radio"
                name="theme-mode"
                class="sr-only"
                :value="mode.id"
                :checked="theme.choice.mode === mode.id"
                @change="theme.choose({ mode: mode.id })"
              />
              <component :is="MODE_ICONS[mode.id]" :size="13" aria-hidden="true" />{{ mode.name }}
            </label>
          </div>
        </fieldset>
        <fieldset class="m-0 border-0 p-0">
          <legend class="mb-1.5 p-0 text-[12px] font-semibold text-muted-foreground">色系</legend>
          <div class="grid grid-cols-2 gap-2">
            <label
              v-for="accent in ACCENTS"
              :key="accent.id"
              class="flex cursor-pointer items-center justify-between rounded-[10px] border-[1.5px] border-border bg-secondary px-2.5 py-[9px] text-[12.5px] font-semibold transition-colors has-checked:border-primary has-checked:bg-accent has-focus-visible:outline-2 has-focus-visible:outline-ring"
            >
              <input
                type="radio"
                name="theme-accent"
                class="sr-only"
                :value="accent.id"
                :checked="theme.choice.accent === accent.id"
                @change="theme.choose({ accent: accent.id })"
              />
              {{ accent.name }}
              <!-- 在色点外层标上色系，直接用该色系自己的主题变量，不另写色值 -->
              <span
                class="inline-flex gap-[2.5px]"
                aria-hidden="true"
                :data-accent="accent.id"
                :data-mode="theme.resolvedMode"
              >
                <i
                  v-for="color in CHORD"
                  :key="color"
                  class="size-[7px] rounded-full"
                  :style="{ background: color }"
                />
              </span>
            </label>
          </div>
        </fieldset>
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>
