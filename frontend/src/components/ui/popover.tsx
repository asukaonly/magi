import { useOverlaySurface } from './overlay-surface';
import * as React from "react";
import * as PopoverPrimitive from "@radix-ui/react-popover";

import { cn } from "@/lib/utils";

const Popover = PopoverPrimitive.Root;
const PopoverTrigger = PopoverPrimitive.Trigger;
const PopoverAnchor = PopoverPrimitive.Anchor;

interface PopoverContentProps extends React.ComponentPropsWithoutRef<typeof PopoverPrimitive.Content> {
  /** Scroll the panel on overflow. Inside a dialog use a modal root so Radix admits wheel events in the portal. */
  constrainHeight?: boolean;
}

const PopoverContent = React.forwardRef<
  React.ElementRef<typeof PopoverPrimitive.Content>,
  PopoverContentProps
>(({ className, align = "center", sideOffset = 4, constrainHeight, collisionPadding, ...props }, ref) => {
  const theme = useOverlaySurface();
  return (
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Content
        ref={ref}
        align={align}
        sideOffset={sideOffset}
        collisionPadding={collisionPadding ?? (constrainHeight ? 8 : undefined)}
        className={cn(
          theme,
          "magi-floating z-(--z-floating) w-auto rounded-md border border-border bg-card p-3 text-card-foreground shadow-md outline-hidden dark:shadow-[0_14px_38px_hsl(var(--shadow-color)/0.48)]",
          className,
          constrainHeight && "max-h-(--radix-popover-content-available-height) overflow-y-auto overscroll-contain"
        )}
        {...props}
      />
    </PopoverPrimitive.Portal>
  );
});
PopoverContent.displayName = PopoverPrimitive.Content.displayName;

export { Popover, PopoverAnchor, PopoverTrigger, PopoverContent };
