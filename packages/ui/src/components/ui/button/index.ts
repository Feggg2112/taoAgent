import { cva, type VariantProps } from 'class-variance-authority'

/** 按钮样式变体定义（对齐 shadcn-vue new-york 与高保真设计规范）。 */
export const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-lg text-[13px] font-medium shrink-0 min-w-0 cursor-pointer transition-all duration-150 outline-none focus-visible:outline-2 focus-visible:outline-primary focus-visible:outline-offset-2 disabled:pointer-events-none disabled:opacity-40 active:scale-[0.97] [&_svg]:pointer-events-none [&_svg]:shrink-0',
  {
    variants: {
      variant: {
        default:
          'bg-primary text-primary-foreground shadow-[0_2px_10px_var(--as-glow)] hover:brightness-[1.07] hover:-translate-y-px hover:shadow-[0_4px_16px_var(--as-glow)]',
        destructive: 'bg-destructive text-destructive-foreground shadow-xs hover:brightness-95',
        outline:
          'border border-border bg-card text-foreground shadow-xs hover:bg-accent hover:text-primary hover:border-primary/55',
        secondary:
          'border border-border bg-secondary text-secondary-foreground hover:bg-accent hover:text-primary hover:border-primary/55',
        ghost: 'text-muted-foreground hover:bg-accent hover:text-primary',
        link: 'text-primary underline-offset-4 hover:underline',
      },
      size: {
        default: 'h-9 px-3.5 py-2',
        sm: 'h-7.5 rounded-lg gap-1.5 px-2.5 text-[12.5px]',
        mini: 'h-6.5 rounded-[7px] gap-1 px-2 py-1 text-xs',
        lg: 'h-10 rounded-lg px-5 text-sm',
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
