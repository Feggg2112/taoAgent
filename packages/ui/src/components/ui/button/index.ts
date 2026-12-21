import { cva, type VariantProps } from 'class-variance-authority'

/** 按钮样式变体定义（对齐 shadcn-vue new-york 规范与语义令牌）。 */
export const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md text-[13px] font-medium shrink-0 min-w-0 cursor-pointer transition-all outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50 active:scale-[0.98] [&_svg]:pointer-events-none [&_svg]:shrink-0',
  {
    variants: {
      variant: {
        default:
          'bg-primary text-primary-foreground shadow-[0_2px_10px_var(--as-glow)] hover:brightness-105',
        destructive: 'bg-destructive text-destructive-foreground shadow-xs hover:brightness-95',
        outline:
          'border border-border bg-card text-foreground shadow-xs hover:bg-accent hover:text-accent-foreground hover:border-primary/40',
        secondary:
          'border border-border bg-secondary text-secondary-foreground hover:bg-accent hover:text-accent-foreground',
        ghost: 'text-foreground hover:bg-accent hover:text-accent-foreground',
        link: 'text-primary underline-offset-4 hover:underline',
      },
      size: {
        default: 'h-9 px-3.5 py-2',
        sm: 'h-7.5 rounded-md gap-1.5 px-2.5 text-[12.5px]',
        lg: 'h-10 rounded-md px-5 text-sm',
        icon: 'size-8.5 p-0',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  },
)

export type ButtonVariants = VariantProps<typeof buttonVariants>
export { default as Button } from './Button.vue'
