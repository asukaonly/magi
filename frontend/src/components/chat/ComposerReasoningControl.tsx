import { Check, Lightbulb } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import type { ReasoningPreference } from '@/domain/chat/reasoning';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

type ComposerReasoningControlProps = {
  value: ReasoningPreference;
  onChange: (value: ReasoningPreference) => void;
  disabled?: boolean;
};

const OPTIONS: ReasoningPreference[] = ['auto', 'fast', 'deep'];

export const ComposerReasoningControl = ({
  value,
  onChange,
  disabled = false,
}: ComposerReasoningControlProps) => {
  const { t } = useTranslation();
  const label = t(`chat.reasoning.${value}.label`);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          disabled={disabled}
          aria-label={t('chat.reasoning.controlLabel')}
          title={t('chat.reasoning.controlTitle', { mode: label })}
          className={cn(
            'flex h-8 w-8 items-center justify-center rounded-lg transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/35 dark:focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-45',
            value === 'auto'
              ? 'text-muted-foreground hover:bg-muted/45 hover:text-foreground'
              : 'bg-primary/10 text-primary hover:bg-primary/15',
          )}
        >
          <Lightbulb className="h-4 w-4" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        side="top"
        sideOffset={8}
        data-testid="composer-reasoning-menu"
        className="w-64 rounded-xl border-border/75 bg-card p-1.5 text-card-foreground shadow-[0_18px_48px_hsl(var(--shadow-color)/0.16)] dark:shadow-[0_18px_48px_hsl(var(--shadow-color)/0.5)]"
      >
        {OPTIONS.map((option) => (
          <DropdownMenuItem
            key={option}
            onSelect={() => onChange(option)}
            className={`flex items-start gap-2.5 rounded-lg px-2.5 py-2.5 ${value === option ? 'bg-accent/70 text-accent-foreground' : ''}`}
          >
            <Check className={`mt-0.5 h-4 w-4 ${value === option ? 'opacity-100' : 'opacity-0'}`} />
            <span className="flex flex-col gap-0.5">
              <span>{t(`chat.reasoning.${option}.label`)}</span>
              <span className={`text-xs leading-5 ${value === option ? 'text-accent-foreground/75' : 'text-muted-foreground'}`}>
                {t(`chat.reasoning.${option}.description`)}
              </span>
            </span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
};
