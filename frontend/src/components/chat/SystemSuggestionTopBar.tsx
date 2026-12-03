import { ArrowRight, Lightbulb, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { SuggestionProposal } from '../../api/modules/systemSuggestions';

export interface SystemSuggestionTopBarProps {
  proposal: SuggestionProposal | null;
  onOpen: (proposal: SuggestionProposal) => void;
  onDismiss: (dedupeKey: string, kind: 'transient' | 'explicit' | 'never') => void;
}

export function SystemSuggestionTopBar({
  proposal,
  onOpen,
  onDismiss,
}: SystemSuggestionTopBarProps): JSX.Element | null {
  const { t, i18n } = useTranslation('onboarding');
  if (!proposal) return null;
  const locale = i18n.language === 'zh-CN' || i18n.language === 'zh' ? 'zh' : 'en';
  const rationale = proposal.rationale[locale] ?? proposal.rationale.en;

  return (
    <div className="mx-auto w-full max-w-[760px] px-2 pt-1">
      <div className="flex items-center gap-2.5 rounded-xl border border-border/55 bg-[hsl(var(--composer-background))] px-3.5 py-2 text-[13px] text-foreground shadow-[0_1px_3px_hsl(var(--foreground)/0.03)]">
        <Lightbulb aria-hidden="true" className="h-3.5 w-3.5 shrink-0 text-primary" />
        <button
          type="button"
          onClick={() => onOpen(proposal)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left transition hover:opacity-80"
        >
          <span className="min-w-0 flex-1 truncate">{rationale}</span>
          <ArrowRight aria-hidden="true" className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        </button>
        <button
          type="button"
          onClick={() => onDismiss(proposal.dedupe_key, 'transient')}
          className="shrink-0 rounded-md p-1 text-muted-foreground transition hover:bg-muted/60 hover:text-foreground"
          aria-label={t('systemSuggestion.dismiss')}
        >
          <X aria-hidden="true" className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}
