import { useId, type ReactNode } from 'react';
import { cn } from '@/lib/utils';

interface FieldAttributes {
  id: string;
  'aria-invalid': boolean;
  'aria-describedby'?: string;
}

interface FieldRowProps {
  id?: string;
  className?: string;
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  children: (attributes: FieldAttributes) => ReactNode;
}

/** Bind one label and its help text to the focusable control, even in a composite field. */
export function FieldRow({ id, className, label, hint, error, children }: FieldRowProps) {
  const generatedId = useId();
  const controlId = id ?? generatedId;
  const hintId = hint ? controlId + '-hint' : undefined;
  const errorId = error ? controlId + '-error' : undefined;

  return (
    <div className={cn('flex min-w-0 flex-col gap-2', className)}>
      <label className="text-sm font-medium" htmlFor={controlId}>{label}</label>
      {children({
        id: controlId,
        'aria-invalid': Boolean(error),
        'aria-describedby': [hintId, errorId].filter(Boolean).join(' ') || undefined,
      })}
      {errorId && <p id={errorId} role="alert" className="text-xs text-destructive">{error}</p>}
      {hintId && <p id={hintId} className="text-xs leading-5 text-muted-foreground">{hint}</p>}
    </div>
  );
}
