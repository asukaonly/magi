import { useSyncExternalStore } from 'react';
import { Check, ChevronRight, Lightbulb } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import type { ReasoningChoice, ReasoningPreference } from '@/domain/chat/reasoning';
import type { ReasoningEffort } from '@/api/modules/config';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

type ComposerReasoningControlProps = {
  value: ReasoningPreference;
  efforts?: readonly ReasoningEffort[];
  fixedEffort?: ReasoningEffort;
  onChange: (value: ReasoningChoice) => void;
  disabled?: boolean;
};

const OPTIONS: ReasoningPreference[] = ['auto', 'fast', 'deep'];

// Allow the submenu to fit on either side of a centered 16rem menu.
const compactQuery = '(max-width: 34rem)';
const isCompact = () => window.matchMedia(compactQuery).matches;
const watchWidth = (notify: () => void) => {
  const query = window.matchMedia(compactQuery);
  query.addEventListener('change', notify);
  return () => query.removeEventListener('change', notify);
};

export const ComposerReasoningControl = ({
  value,
  efforts,
  fixedEffort,
  onChange,
  disabled = false,
}: ComposerReasoningControlProps) => {
  const { t } = useTranslation();
  const compact = useSyncExternalStore(watchWidth, isCompact);
  const selected = fixedEffort && efforts?.includes(fixedEffort) ? fixedEffort : null;
  const label = selected
    ? t(`chat.reasoning.effort.${selected}`)
    : t(`chat.reasoning.${value}.label`);

  const levels = efforts && efforts.length > 1 ? (
    <DropdownMenuRadioGroup value={selected ?? ''} aria-label={t('chat.reasoning.fixed')}>
      {efforts.map(effort => (
        <DropdownMenuRadioItem
          key={effort}
          value={effort}
          onSelect={() => onChange(effort)}
          className={cn('rounded-lg pr-4', compact ? 'py-1' : 'py-2')}
        >
          {t(`chat.reasoning.effort.${effort}`)}
        </DropdownMenuRadioItem>
      ))}
    </DropdownMenuRadioGroup>
  ) : null;

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          disabled={disabled}
          aria-label={t('chat.reasoning.controlLabel')}
          title={t('chat.reasoning.controlTitle', { mode: label })}
          className={cn(
            'flex h-8 shrink-0 items-center justify-center rounded-lg transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/35 dark:focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-45',
            selected ? 'gap-1 px-2' : 'w-8',
            !selected && value === 'auto'
              ? 'text-muted-foreground hover:bg-muted/45 hover:text-foreground'
              : 'bg-primary/10 text-primary hover:bg-primary/15',
          )}
        >
          <Lightbulb className="h-4 w-4" aria-hidden="true" />
          {selected ? <span className="text-xs font-medium">{label}</span> : null}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        side="top"
        sideOffset={8}
        collisionPadding={8}
        data-testid="composer-reasoning-menu"
        className="max-h-(--radix-dropdown-menu-content-available-height) w-64 max-w-(--radix-dropdown-menu-content-available-width) overflow-y-auto rounded-xl border-border/75 bg-card p-1.5 text-card-foreground shadow-[0_18px_48px_hsl(var(--shadow-color)/0.16)] dark:shadow-[0_18px_48px_hsl(var(--shadow-color)/0.5)]"
      >
        {OPTIONS.map((option) => {
          const active = !selected && value === option;
          return (
            <DropdownMenuItem
              key={option}
              onSelect={() => onChange(option)}
              className={cn(
                'items-start gap-2.5 rounded-lg px-2.5',
                compact ? 'py-1.5' : 'py-2.5',
                active && 'bg-accent/70 text-accent-foreground',
              )}
            >
              <Check className={cn('mt-0.5 h-4 w-4 shrink-0', !active && 'opacity-0')} aria-hidden />
              <span className="flex flex-col gap-0.5">
                <span>{t(`chat.reasoning.${option}.label`)}</span>
                <span className={cn('text-xs', !compact && 'leading-5', active ? 'text-accent-foreground/75' : 'text-muted-foreground')}>
                  {t(`chat.reasoning.${option}.description`)}
                </span>
              </span>
            </DropdownMenuItem>
          );
        })}
        {levels ? (
          <>
            <DropdownMenuSeparator />
            {compact ? (
              <>
                <div className="px-2.5 py-1 text-xs text-muted-foreground">
                  <div className="font-medium text-foreground">{t('chat.reasoning.fixed')}</div>
                  {t('chat.reasoning.fixedDescription')}
                </div>
                {levels}
              </>
            ) : (
              <DropdownMenuSub>
                <DropdownMenuSubTrigger
                  aria-label={t('chat.reasoning.fixed')}
                  className={cn(
                    'flex cursor-pointer select-none items-center gap-2.5 rounded-lg px-2.5 py-2.5 text-sm outline-hidden focus:bg-accent data-[state=open]:bg-accent',
                    selected && 'bg-accent/70 text-accent-foreground',
                  )}
                >
                  <Check className={cn('h-4 w-4 shrink-0 self-start mt-0.5', !selected && 'opacity-0')} aria-hidden />
                  <span className="flex flex-1 flex-col gap-0.5">
                    <span>{t('chat.reasoning.fixed')}</span>
                    <span className="text-xs leading-5 text-muted-foreground">{t('chat.reasoning.fixedDescription')}</span>
                  </span>
                  <ChevronRight className="h-4 w-4 text-muted-foreground" aria-hidden />
                </DropdownMenuSubTrigger>
                <DropdownMenuSubContent sideOffset={10} className="min-w-32" aria-label={t('chat.reasoning.fixed')}>
                  {levels}
                </DropdownMenuSubContent>
              </DropdownMenuSub>
            )}
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
};
