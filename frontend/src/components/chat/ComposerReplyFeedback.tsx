import { X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { replyFeedbackScopes, type ReplyFeedbackDraft, type ReplyFeedbackScope } from '@/domain/chat/reply-feedback';

type Props = {
  draft: ReplyFeedbackDraft;
  onScopeChange: (scope: ReplyFeedbackScope) => void;
  onCancel: () => void;
  disabled: boolean;
};

export function ComposerReplyFeedback({ draft, onScopeChange, onCancel, disabled }: Props) {
  const { t } = useTranslation('app');
  return (
    <div className="mx-3 mt-3 space-y-2 rounded-lg border border-border/50 bg-muted/25 px-3 py-2 text-xs">
      <div className="flex items-start justify-between gap-3">
        <blockquote className="line-clamp-2 min-w-0 border-l-2 border-primary/40 pl-2 text-sm">
          {draft.targetMessageExcerpt}
        </blockquote>
        <button
          type="button"
          aria-label={t('chat.replyFeedback.cancel')}
          onClick={onCancel}
          disabled={disabled}
          className="shrink-0 rounded p-1 text-muted-foreground hover:bg-muted/70 hover:text-foreground"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
      <fieldset disabled={disabled} className="flex flex-wrap items-center gap-1">
        <legend className="sr-only">{t('chat.replyFeedback.scope')}</legend>
        {replyFeedbackScopes.map(scope => (
          <label key={scope} className="cursor-pointer">
            <input
              type="radio" name="reply-feedback-scope" value={scope}
              checked={scope === draft.scope} onChange={() => onScopeChange(scope)}
              className="peer sr-only"
            />
            <span className="block rounded-md px-2 py-1.5 text-muted-foreground hover:bg-muted/60 peer-checked:bg-primary/10 peer-checked:font-medium peer-checked:text-primary peer-focus-visible:ring-2 peer-focus-visible:ring-ring">
              {t(`chat.replyFeedback.scopes.${scope}`)}
            </span>
          </label>
        ))}
      </fieldset>
      <p className="text-muted-foreground" role="status">
        {t(`chat.replyFeedback.notes.${draft.scope}`)}
      </p>
    </div>
  );
}
