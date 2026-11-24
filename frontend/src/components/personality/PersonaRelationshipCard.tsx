import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { toast } from 'sonner';
import { personasApi } from '@/api/modules/personas';
import { Badge } from '@/components/ui/badge';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { asEventHandler } from '@/utils/as-event-handler';

interface PersonaRelationshipCardProps {
  personaId: string;
}

export function PersonaRelationshipCard({ personaId }: PersonaRelationshipCardProps) {
  const { t } = useTranslation('app');
  const client = useQueryClient();
  const [deletingNormId, setDeletingNormId] = useState<string | null>(null);

  const relationship = useQuery({
    queryKey: ['persona-relationship', personaId],
    queryFn: ({ signal }) => personasApi.getRelationship(personaId, signal),
  });

  useCenterRefresh(async () => {
    await client.invalidateQueries({ queryKey: ['persona-relationship', personaId] });
  }, ['personality', 'personas', 'memory', 'config']);

  const handleDeleteNorm = async (normId: string) => {
    setDeletingNormId(normId);
    try {
      await personasApi.deleteRelationshipNorm(personaId, normId);
      await client.invalidateQueries({ queryKey: ['persona-relationship', personaId] });
    } catch {
      toast.error(t('personality.relationship.deleteFailed'));
    } finally {
      setDeletingNormId(null);
    }
  };

  return (
    <section
      data-testid="persona-relationship-card"
      className="space-y-3 rounded-xl border border-border/50 p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold">{t('personality.relationship.title')}</h2>
          {relationship.data ? (
            <Badge variant="secondary">
              {t(`personality.relationship.stages.${relationship.data.stage}`)}
            </Badge>
          ) : null}
          {relationship.data?.turning_point_reached ? (
            <Badge variant="outline">
              {t('personality.relationship.turningPointReached')}
            </Badge>
          ) : null}
        </div>
        {relationship.data ? (
          <p className="text-xs text-muted-foreground">
            {t('personality.relationship.stats', {
              interactions: relationship.data.total_interactions,
              days: relationship.data.active_days,
            })}
          </p>
        ) : null}
      </div>

      {relationship.isError ? (
        <InlineLoadError
          message={t('personality.relationship.loadFailed')}
          onRetry={asEventHandler(async () => {
            await relationship.refetch();
          })}
        />
      ) : null}

      {relationship.isPending ? (
        <p role="status" className="text-sm text-muted-foreground">
          {t('personality.relationship.loading')}
        </p>
      ) : null}

      {!relationship.isError && relationship.data ? (
        relationship.data.norms.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('personality.relationship.empty')}</p>
        ) : (
          <ul className="space-y-2">
            {relationship.data.norms.map((norm) => (
              <li
                key={norm.norm_id}
                className="flex items-start justify-between gap-3 rounded-lg bg-muted/25 px-3 py-2"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded bg-background/80 px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground shadow-[inset_0_0_0_1px_hsl(var(--border)/0.45)]">
                      {t(`personality.relationship.categories.${norm.category}`)}
                    </span>
                    <span className="text-sm leading-6 text-foreground">{norm.content}</span>
                  </div>
                  {norm.evidence_text.trim() ? (
                    <details className="text-xs text-muted-foreground">
                      <summary className="cursor-pointer select-none hover:text-foreground">
                        {t('personality.relationship.viewEvidence')}
                      </summary>
                      <p className="mt-1 rounded bg-background/60 px-2 py-1 leading-5 text-muted-foreground">
                        “{norm.evidence_text}”
                      </p>
                    </details>
                  ) : null}
                </div>
                <button
                  type="button"
                  disabled={deletingNormId !== null}
                  aria-label={t('personality.relationship.deleteNorm', { content: norm.content })}
                  onClick={asEventHandler(() => handleDeleteNorm(norm.norm_id))}
                  className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition hover:bg-muted hover:text-foreground disabled:opacity-40"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </section>
  );
}
