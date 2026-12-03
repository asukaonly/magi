import { useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { z } from 'zod';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { Button } from '@/components/ui/button';

const draftSchema = z.object({ suggestedDraft: z.string().min(1).max(5000) });

export function SuggestedChatDraft({ onInsert, disabled }: { onInsert: (text: string) => void; disabled: boolean }) {
  const location = useLocation();
  const navigate = useAppNavigate();
  const { t } = useTranslation('app');
  const parsed = draftSchema.safeParse(location.state);
  if (!parsed.success) return null;
  const clear = () => navigate(location.pathname + location.search, { replace: true, state: null });
  return (
    <div className="mx-auto mb-2.5 w-full max-w-[760px] px-2">
      <div className="rounded-xl border border-border/55 bg-[hsl(var(--composer-background)/0.88)] px-4 py-3 text-sm shadow-[0_1px_3px_hsl(var(--foreground)/0.03)]">
        <p className="line-clamp-3 whitespace-pre-wrap leading-6 text-foreground/90">{parsed.data.suggestedDraft}</p>
        <div className="mt-2 flex gap-2">
          <Button
            size="sm"
            disabled={disabled}
            onClick={() => {
              onInsert(parsed.data.suggestedDraft);
              clear();
            }}
          >
            {t('personality.thoughts.insertDraft')}
          </Button>
          <Button size="sm" variant="ghost" onClick={clear}>
            {t('personality.thoughts.cancel')}
          </Button>
        </div>
      </div>
    </div>
  );
}
