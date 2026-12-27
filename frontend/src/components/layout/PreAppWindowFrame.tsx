import { createContext, useContext, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { DesktopTitleBar } from './DesktopTitleBar';

const TitleBarSlot = createContext<HTMLElement | null | undefined>(undefined);

/** Keep one native drag region while pre-app flows supply their own controls. */
export function PreAppTitleBarHost({ children }: { children: ReactNode }) {
  const [slot, setSlot] = useState<HTMLDivElement | null>(null);
  return <>
    <DesktopTitleBar>
      <div ref={setSlot} className="flex min-w-0 flex-1 items-center" />
    </DesktopTitleBar>
    <TitleBarSlot.Provider value={slot}>{children}</TitleBarSlot.Provider>
  </>;
}

export function PreAppTitleBarContent({ children }: { children: ReactNode }) {
  const slot = useContext(TitleBarSlot);
  if (slot === undefined) {
    return <header className="flex h-9 shrink-0 items-center px-2">{children}</header>;
  }
  return slot && createPortal(children, slot);
}

/**
 * Window frame used before the routed application shell is ready.
 */
export const PreAppWindowFrame = ({ children }: { children: ReactNode }) => (
  <div className="flex h-screen w-screen flex-col overflow-hidden bg-background">
    <PreAppTitleBarHost>
      <div className="relative min-h-0 flex-1 overflow-auto">{children}</div>
    </PreAppTitleBarHost>
  </div>
);
