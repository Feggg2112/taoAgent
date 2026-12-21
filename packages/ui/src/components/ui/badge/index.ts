import { cva, type VariantProps } from 'class-variance-authority'

/** 徽章与状态标签样式变体定义。 */
export const badgeVariants = cva(
  'inline-flex items-center justify-center rounded-[6px] border px-2 py-0.5 text-xs font-medium w-fit whitespace-nowrap shrink-0 max-w-full overflow-hidden text-ellipsis gap-1 transition-colors [&>svg]:size-3 [&>svg]:pointer-events-none',
  {
    variants: {
      variant: {
        default: 'border-transparent bg-primary text-primary-foreground',
        secondary: 'border-transparent bg-accent text-primary',
        outline: 'border-border bg-transparent text-foreground',
        success:
          'border-[color-mix(in_srgb,var(--success)_26%,var(--border))] bg-[color-mix(in_srgb,var(--success)_10%,var(--card))] text-[var(--success)]',
        warning:
          'border-[color-mix(in_srgb,var(--warning)_28%,var(--border))] bg-[color-mix(in_srgb,var(--warning)_11%,var(--card))] text-[var(--warning)]',
        destructive:
          'border-destructive/30 bg-[var(--as-danger-soft-bg)] text-[var(--as-danger-soft-ink)]',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  },
)

export type BadgeVariants = VariantProps<typeof badgeVariants>
export { default as Badge } from './Badge.vue'
