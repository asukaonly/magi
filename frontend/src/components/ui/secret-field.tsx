import { forwardRef, useId, useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from './button';
import { Input, type InputProps } from './input';

type SecretFieldProps = Omit<InputProps, 'type'> & {
  showLabel: string;
  hideLabel: string;
};

export const SecretField = forwardRef<HTMLInputElement, SecretFieldProps>(
  ({ id, showLabel, hideLabel, className, disabled, ...props }, ref) => {
    const generatedId = useId();
    const controlId = id ?? generatedId;
    const [visible, setVisible] = useState(false);
    const Icon = visible ? EyeOff : Eye;
    return (
      <div className="relative min-w-0">
        <Input
          ref={ref}
          autoComplete="off"
          spellCheck={false}
          autoCapitalize="none"
          {...props}
          id={controlId}
          disabled={disabled}
          type={visible ? 'text' : 'password'}
          className={cn(className, 'pr-10')}
        />
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="absolute right-1.5 top-1/2 -translate-y-1/2 text-muted-foreground"
          aria-label={visible ? hideLabel : showLabel}
          aria-controls={controlId}
          disabled={disabled}
          onClick={() => setVisible((current) => !current)}
        >
          <Icon aria-hidden="true" className="h-4 w-4" />
        </Button>
      </div>
    );
  },
);
SecretField.displayName = 'SecretField';
