import * as React from 'react';
import { LoadingSpinner } from './loading-spinner';
import { Slot } from '@radix-ui/react-slot';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '@/lib/utils';

const buttonVariants = cva(
  [
    'inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md text-sm font-medium transition-[background-color,color,box-shadow] duration-200 disabled:pointer-events-none disabled:opacity-45',
    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring/25 dark:focus-visible:ring-ring dark:focus-visible:ring-offset-2 dark:ring-offset-background',
  ],
  {
    variants: {
      variant: {
        default:
          'bg-primary text-primary-foreground shadow-[0_1px_2px_hsl(var(--shadow-color)/0.08),inset_0_1px_0_hsl(0_0%_100%/0.14)] hover:bg-primary/95 active:bg-primary',
        secondary:
          'bg-[hsl(var(--secondary)/0.86)] text-secondary-foreground hover:bg-secondary',
        outline:
          'border-0 bg-background/80 text-foreground shadow-[inset_0_0_0_1px_hsl(var(--border)/0.55)] hover:bg-accent/70 hover:text-accent-foreground hover:shadow-[inset_0_0_0_1px_hsl(var(--border)/0.7)]',
        ghost:
          'text-[hsl(var(--foreground)/0.78)] hover:bg-accent/70 hover:text-foreground',
        destructive:
          'bg-destructive text-destructive-foreground shadow-[0_1px_2px_hsl(var(--shadow-color)/0.08),inset_0_1px_0_hsl(0_0%_100%/0.14)] hover:bg-destructive/90',
      },
      size: {
        default: 'h-9 px-3.5 py-2',
        xs: 'h-7 gap-1 rounded-md px-2 text-xs',
        'icon-sm': 'h-7 w-7',
        sm: 'h-8 rounded-md px-3',
        lg: 'h-10 px-5',
        icon: 'h-9 w-9',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  }
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  busy?: boolean;
  asChild?: false;
}

type SlottedButtonProps = Omit<ButtonProps, 'asChild' | 'busy' | 'disabled'> & {
  asChild: true;
  busy?: never;
  disabled?: never;
};

const Button = React.forwardRef<HTMLButtonElement, ButtonProps | SlottedButtonProps>(
  ({ className, variant, size, asChild, busy, disabled, children, ...props }, ref) => {
    const classes = cn(buttonVariants({ variant, size, className }));
    if (asChild) {
      return <Slot className={classes} ref={ref} {...props}>{children}</Slot>;
    }
    return (
      <button className={classes} ref={ref} {...props} disabled={disabled || busy} aria-busy={busy || props['aria-busy']}>
        {busy && <LoadingSpinner className="h-3.5 w-3.5 shrink-0 text-current" />}
        {children}
      </button>
    );
  }
);
Button.displayName = 'Button';

export { Button, buttonVariants };
