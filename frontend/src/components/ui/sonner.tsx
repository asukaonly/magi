import { Toaster } from 'sonner';
import { AlertTriangle, CheckCircle2, Info, XCircle } from 'lucide-react';
import type { CSSProperties } from 'react';

const toastVariables = {
  '--normal-bg': 'hsl(var(--card))',
  '--normal-border': 'hsl(var(--border))',
  '--normal-text': 'hsl(var(--card-foreground))',
  '--normal-bg-hover': 'hsl(var(--muted))',
  '--info-bg': 'hsl(var(--card))',
  '--info-border': 'hsl(var(--border))',
  '--info-text': 'hsl(var(--card-foreground))',
  '--success-bg': 'hsl(var(--card))',
  '--success-border': 'hsl(var(--border))',
  '--success-text': 'hsl(var(--card-foreground))',
  '--warning-bg': 'hsl(var(--card))',
  '--warning-border': 'hsl(var(--border))',
  '--warning-text': 'hsl(var(--card-foreground))',
  '--error-bg': 'hsl(var(--card))',
  '--error-border': 'hsl(var(--border))',
  '--error-text': 'hsl(var(--card-foreground))',
} as CSSProperties;

export function AppToaster({ theme }: { theme: 'light' | 'dark' }): JSX.Element {
  return (
    <Toaster
      theme={theme}
      position="top-right"
      offset={{ top: 44, right: 16 }}
      closeButton
      style={toastVariables}
      icons={{
        success: <CheckCircle2 className="h-4 w-4 text-status-success" />,
        info: <Info className="h-4 w-4 text-status-info" />,
        warning: <AlertTriangle className="h-4 w-4 text-status-warning" />,
        error: <XCircle className="h-4 w-4 text-status-error" />,
      }}
      toastOptions={{
        classNames: {
          toast:
            'border-0! bg-card! text-card-foreground! shadow-[0_12px_32px_hsl(var(--shadow-color)/0.1),inset_0_0_0_1px_hsl(var(--border)/0.85)]! dark:shadow-[0_16px_42px_hsl(var(--shadow-color)/0.5),inset_0_0_0_1px_hsl(var(--border))]!',
          title: 'font-medium! text-card-foreground!',
          description: 'text-muted-foreground!',
          closeButton:
            'border-0! bg-card! text-muted-foreground! shadow-[0_4px_12px_hsl(var(--shadow-color)/0.1),inset_0_0_0_1px_hsl(var(--border)/0.85)]! hover:bg-muted! hover:text-foreground!',
        },
      }}
    />
  );
}
