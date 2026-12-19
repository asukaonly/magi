import { OverlaySurfaceProvider, useOverlaySurface, type OverlaySurface } from './overlay-surface';
import * as React from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '@/lib/utils';
import { useTranslation } from 'react-i18next';

const Sheet = DialogPrimitive.Root;
const SheetTrigger = DialogPrimitive.Trigger;
const SheetClose = DialogPrimitive.Close;
const SheetPortal = DialogPrimitive.Portal;

const SheetOverlay = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Overlay>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Overlay
    ref={ref}
    className={cn('magi-sheet-overlay fixed inset-0 z-(--z-sheet) bg-foreground/15 backdrop-blur-[1px] dark:bg-black/45', className)}
    {...props}
  />
));
SheetOverlay.displayName = DialogPrimitive.Overlay.displayName;

const sheetVariants = cva(
  'magi-sheet fixed z-(--z-sheet) flex flex-col overflow-hidden rounded-2xl border border-border/75 bg-background text-foreground shadow-xl outline-none',
  {
    variants: {
      size: {
        sm: 'w-[480px]',
        md: 'w-[600px]',
        lg: 'w-[680px]',
        xl: 'w-[800px]',
        trace: 'w-[980px]',
      },
    },
    defaultVariants: { size: 'md' },
  }
);

interface SheetContentProps
  extends React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content>,
    VariantProps<typeof sheetVariants> {
  surface?: OverlaySurface;
  closeLabel?: string;
  /** Remove this layer immediately when another modal takes focus in the same render. */
  handoff?: boolean;
}

const SheetContent = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Content>,
  SheetContentProps
>(({ size, className, children, surface, closeLabel, handoff, onOpenAutoFocus, onCloseAutoFocus, ...props }, ref) => {
  const { t } = useTranslation('app');
  const theme = useOverlaySurface(surface);
  const opener = React.useRef<HTMLElement | null>(null);
  return (
    <SheetPortal>
      <SheetOverlay data-handoff={handoff || undefined} />
      <DialogPrimitive.Content
        ref={ref}
        className={cn(sheetVariants({ size }), theme, className)}
        data-handoff={handoff || undefined}
        onOpenAutoFocus={(event) => {
          opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
          onOpenAutoFocus?.(event);
        }}
        onCloseAutoFocus={(event) => {
          onCloseAutoFocus?.(event);
          if (event.defaultPrevented) return;
          if (handoff || document.activeElement?.closest('[role="dialog"]')) {
            event.preventDefault();
          } else if (opener.current?.isConnected && opener.current !== document.body) {
            event.preventDefault();
            opener.current.focus({ preventScroll: true });
          }
        }}
        {...props}
      >
        <OverlaySurfaceProvider value={theme}>{children}</OverlaySurfaceProvider>
        <DialogPrimitive.Close className="absolute right-3 top-3 flex size-8 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring sm:right-4 sm:top-4">
          <X className="size-4" />
          <span className="sr-only">{closeLabel ?? t('common.close')}</span>
        </DialogPrimitive.Close>
      </DialogPrimitive.Content>
    </SheetPortal>
  );
});
SheetContent.displayName = DialogPrimitive.Content.displayName;

// Conditional editors must outlive the exit animation. Radix calls onCloseAutoFocus
// when presence ends, also when the user has disabled motion.
function useSheetExit() {
  const [open, setOpen] = React.useState(true);
  const pending = React.useRef<(() => void) | null>(null);
  React.useLayoutEffect(() => () => { pending.current = null; }, []);
  function close(afterExit: () => void) {
    pending.current = afterExit;
    setOpen(false);
  }
  function onCloseAutoFocus() {
    const afterExit = pending.current;
    pending.current = null;
    afterExit?.();
  }
  return { open, close, onCloseAutoFocus };
}

const SheetHeader = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn('flex max-h-[35%] shrink-0 flex-col gap-1.5 overflow-y-auto border-b border-border/60 py-4 pl-4 pr-14 text-left sm:py-5 sm:pl-6', className)} {...props} />
);

const SheetBody = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn('min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-4 sm:px-6', className)} {...props} />
);

const SheetFooter = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn('mt-auto flex shrink-0 items-center justify-end gap-2 border-t border-border/60 px-4 py-4 sm:px-6', className)} {...props} />
);

const SheetTitle = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Title>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Title ref={ref} className={cn('text-base font-semibold leading-6', className)} {...props} />
));
SheetTitle.displayName = DialogPrimitive.Title.displayName;

const SheetDescription = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Description>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Description ref={ref} className={cn('text-sm text-muted-foreground', className)} {...props} />
));
SheetDescription.displayName = DialogPrimitive.Description.displayName;

export {
  Sheet,
  SheetPortal,
  SheetOverlay,
  SheetTrigger,
  SheetClose,
  SheetContent,
  SheetHeader,
  SheetBody,
  useSheetExit,
  SheetFooter,
  SheetTitle,
  SheetDescription,
};
