import { Toaster } from 'sonner';
import { CheckCircle2 } from 'lucide-react';
import type { CSSProperties } from 'react';

const lightToastVariables = {
  '--normal-bg': 'hsl(var(--settings-shell-elevated))',
  '--normal-border': 'hsl(var(--settings-subnav-border) / 0.16)',
  '--normal-text': 'hsl(var(--foreground))',
  '--success-bg': 'hsl(var(--settings-shell-elevated))',
  '--success-border': 'hsl(var(--primary) / 0.2)',
  '--success-text': 'hsl(var(--primary))',
} as CSSProperties;

const darkToastVariables = {
  ...lightToastVariables,
  '--normal-bg-hover': 'hsl(var(--muted))',
  '--info-bg': 'var(--normal-bg)',
  '--info-text': 'var(--normal-text)',
  '--success-bg': 'hsl(var(--status-success-bg))',
  '--success-border': 'hsl(var(--status-success) / 0.2)',
  '--success-text': 'hsl(var(--status-success))',
  '--warning-bg': 'hsl(var(--status-warning-bg))',
  '--warning-text': 'hsl(var(--status-warning))',
  '--error-bg': 'hsl(var(--status-error-bg))',
  '--error-text': 'hsl(var(--status-error))',
} as CSSProperties;

export function AppToaster({ theme }: { theme: 'light' | 'dark' }): JSX.Element {
  return (
    <Toaster
      theme={theme}
      position="top-right"
      richColors
      closeButton
      style={theme === 'dark' ? darkToastVariables : lightToastVariables}
      icons={{
        success: <CheckCircle2 className="h-5 w-5 text-primary dark:text-current" />,
      }}
      toastOptions={{
        classNames: {
          toast:
            'border-0! shadow-[0_18px_46px_hsl(var(--shadow-color)/0.12),inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.16)]!',
          title: 'font-semibold!',
          icon: 'text-primary! dark:text-current!',
          closeButton:
            'border-0! shadow-[0_6px_16px_hsl(var(--shadow-color)/0.08),inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.2)]! hover:text-foreground!',
        },
      }}
    />
  );
}
