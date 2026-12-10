import { cva, type VariantProps } from 'class-variance-authority';
import type { ButtonHTMLAttributes } from 'react';
import { cn } from '@/lib/cn';

/* One elevation model: flat fill or 1px line, soft shadow at most, colour change on hover. No offset shadows, no
 * translate on press. Primary follows --color-accent in both themes. */
const button = cva(
  'inline-flex items-center justify-center gap-1.5 rounded-lg text-sm font-medium tracking-tight whitespace-nowrap transition-[color,background-color,border-color,box-shadow,transform] duration-150 ease-out active:scale-[0.98] disabled:opacity-50 disabled:pointer-events-none cursor-pointer select-none no-underline',
  {
    variants: {
      variant: {
        primary:
          'border border-transparent bg-accent text-accent-fg shadow-[0_1px_2px_rgb(0_0_0/0.14),inset_0_1px_0_rgb(255_255_255/0.22)] hover:bg-accent-hover hover:shadow-[0_4px_16px_-3px_var(--color-accent-glow),inset_0_1px_0_rgb(255_255_255/0.26)]',
        outline:
          'surface-native border border-line bg-panel text-fg hover:border-accent/50 hover:bg-accent-subtle/60',
        ghost: 'border border-transparent text-fg hover:bg-fg/[0.06]',
        danger: 'border border-bad/40 bg-bad-subtle text-bad-fg hover:border-bad hover:bg-bad/15',
      },
      size: { sm: 'h-7 px-2.5 text-xs', md: 'h-9 px-3.5', icon: 'h-9 w-9' },
    },
    defaultVariants: { variant: 'outline', size: 'md' },
  },
);

export type ButtonVariant = NonNullable<VariantProps<typeof button>['variant']>;
export type ButtonSize = NonNullable<VariantProps<typeof button>['size']>;

/** The button look as a class string, for a `Link` or `<a>` that should look like a button. */
export function buttonClass(variant?: ButtonVariant | null, size?: ButtonSize | null, className?: string) {
  return cn(button({ variant, size }), className);
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof button> {}

export function Button({ className, variant, size, type = 'button', ...p }: ButtonProps) {
  return <button type={type} className={cn(button({ variant, size }), className)} {...p} />;
}
