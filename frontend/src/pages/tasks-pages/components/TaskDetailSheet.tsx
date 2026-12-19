import type { ReactNode } from 'react';
import { Sheet, SheetContent, useSheetExit } from '@/components/ui/sheet';

interface TaskDetailSheetProps {
  size: 'md' | 'lg';
  children: ReactNode;
  onClose: () => void;
  guard?: (close: () => void) => void;
  handoff?: boolean;
  described?: boolean;
}

// Mount with the selected identity as its key. Only a user dismissal waits for
// animation. A changed selection, deletion or content reset unmounts immediately.
export function TaskDetailSheet({ size, children, onClose, guard, handoff, described = true }: TaskDetailSheetProps) {
  const exit = useSheetExit();
  const close = () => exit.close(onClose);
  return (
    <Sheet open={exit.open && !handoff} onOpenChange={open => {
      if (open || !exit.open || handoff) return;
      if (guard) guard(close);
      else close();
    }}>
      <SheetContent size={size} handoff={handoff} onCloseAutoFocus={exit.onCloseAutoFocus}
        {...(described ? {} : { 'aria-describedby': undefined })}>
        {children}
      </SheetContent>
    </Sheet>
  );
}
