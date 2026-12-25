import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { experiencePath } from '@/components/timeline/experiences/navigation';
import { Info, Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { type L1Event, memoryApi } from '@/api/modules/memory';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { MemoryCorrectionDialog } from '@/components/memory/correction/MemoryCorrectionDialog';
import type { MemoryCorrectionUiTarget } from '@/components/memory/correction/memoryCorrectionModel';
import { getReadablePredicateLabel } from '@/components/memory/l2KnowledgeModelHelpers';
import { getAssertionDisplayText, getAssertionStatusLabel } from '@/utils/memory-assertion-copy';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { APP_EVENTS } from '@/constants/events';
import { MemoryEvidenceRecords } from './MemoryEvidenceRecords';
import { memoryEvidenceIds, type MemoryEvidenceTarget } from '@/domain/memory/evidence';

type Detail = { original?: L1Event; title: string; eventIds: string[]; correction: MemoryCorrectionUiTarget | null; status?: string };

interface EvidenceAction {
  target: MemoryEvidenceTarget;
  label?: string;
  compact?: boolean;
  onChanged?: () => void;
  onCorrect?: () => void;
  /** Delegate to a list-owned reader when results can be reordered during a read. */
  onOpen?: (target: MemoryEvidenceTarget, trigger: HTMLButtonElement) => void;
}

export function MemoryEvidenceButton({ target, onChanged, onCorrect, onOpen, label, compact = false }: EvidenceAction) {
  const { t } = useTranslation('app');
  const [open, setOpen] = useState(false);
  const actionLabel = label || t('memory.evidence.open');
  if (target.experienceId) return <div className="flex items-center gap-2">
    <Link to={experiencePath(target.experienceId)} className="text-xs text-primary hover:underline">{t('timeline.find.openExperience')}</Link>
    {target.eventIds?.length ? <MemoryEvidenceButton target={{ title: target.title, eventIds: target.eventIds }} onChanged={onChanged} onOpen={onOpen} label={t('timeline.find.original')} /> : null}
  </div>;
  return <>
    <Button
      type="button"
      variant="ghost"
      size="sm"
      aria-label={compact ? actionLabel : undefined}
      title={compact ? actionLabel : undefined}
      className={compact
        ? 'ml-1 inline-flex h-6 w-6 items-center justify-center rounded-md p-0 text-[hsl(var(--memory-muted)/0.75)] opacity-0 transition-opacity hover:text-[hsl(var(--memory-title))] focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100'
        : 'h-7 rounded-md px-2 text-xs text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))]'}
      onClick={event => onOpen ? onOpen(target, event.currentTarget) : setOpen(true)}
    >
      {compact ? <Info className="h-3.5 w-3.5" aria-hidden="true" /> : actionLabel}
    </Button>
    {open ? <MemoryEvidenceDetail target={target} onChanged={onChanged} onCorrect={onCorrect} onClose={() => setOpen(false)} /> : null}
  </>;
}

export function MemoryEvidenceDetail({ target, onChanged, onCorrect, onClose, restoreFocus }: {
  target: MemoryEvidenceTarget;
  onChanged?: () => void;
  onCorrect?: () => void;
  onClose: () => void;
  restoreFocus?: () => void;
}) {
  const { t } = useTranslation('app');
  const scope = JSON.stringify(target);
  const targetRef = useRef(target);
  targetRef.current = target;
  const ownRequest = useRequestOwner(scope);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [missing, setMissing] = useState(false);
  const [correcting, setCorrecting] = useState(false);
  const [correctionTarget, setCorrectionTarget] = useState<MemoryCorrectionUiTarget | null>(null);
  const load = useCallback(async (silent = false) => {
    const current = ownRequest('detail');
    const currentTarget = targetRef.current;
    if (!silent) {
      setLoading(true);
      setFailed(false);
      setMissing(false);
      setDetail(null);
    }
    try {
      const ref = currentTarget.recordRef;
      let next: Detail = { title: '', eventIds: memoryEvidenceIds(currentTarget.eventIds), correction: null };
      const unavailable = () => {
        if (!current()) return;
        setDetail(null);
        setFailed(false);
        setMissing(true);
        setCorrecting(false);
        setCorrectionTarget(null);
      };
      if (ref?.kind === 'assertion') {
        const result = await memoryApi.getL2Assertions({ assertion_id: ref.id, include_inactive: true, limit: 1 });
        const record = result.items.find((item) => item.assertion_id === ref.id);
        if (!record) { unavailable(); return; }
        else next = {
          title: getAssertionDisplayText(record), eventIds: memoryEvidenceIds(record.evidence_events), status: record.status || record.validation_state,
          correction: { kind: 'assertion', id: record.assertion_id, displaySentence: getAssertionDisplayText(record), editableValue: record.trait_value, traitName: record.trait_name, valueOptions: record.value_options, expectedUpdatedAt: record.updated_at ?? undefined },
        };
      } else if (ref?.kind === 'relationship') {
        const result = await memoryApi.getL2Relations({ triple_id: ref.id, include_inactive: true, limit: 1 });
        const record = result.items.find((item) => item.triple_id === ref.id);
        if (!record) { unavailable(); return; }
        else {
          const subjectName = record.subject_name || t('memory.evidence.unnamedEntity');
          const objectName = record.object_name || t('memory.evidence.unnamedEntity');
          const predicateLabel = getReadablePredicateLabel(t, record.predicate);
          const title = t('memory.pages.knowledge.readable.relation', { subject: subjectName, predicate: predicateLabel, object: objectName });
          next = { title, eventIds: memoryEvidenceIds(record.evidence_event_ids), status: record.status, correction: {
            kind: 'edge', id: record.triple_id, displaySentence: title, expectedUpdatedAt: record.updated_at,
            relationship: { subjectId: record.subject_id, subjectType: record.subject_type, subjectName, predicate: record.predicate, predicateLabel, objectId: record.object_id, objectType: record.object_type, objectName },
            entityOptions: [{ id: record.subject_id, name: subjectName, type: record.subject_type }, { id: record.object_id, name: objectName, type: record.object_type }],
          } };
        }
      } else if (ref?.kind === 'event') {
        const result = await memoryApi.getL1Events({ event_id: ref.id, limit: 1 });
        const record = result.items.find((item) => item.event_id === ref.id);
        if (!record) { unavailable(); return; }
        next = { title: '', original: record, eventIds: [ref.id], correction: null };
      }
      if (current()) {
        setFailed(false);
        setMissing(false);
        setDetail(next);
      }
    } catch {
      if (current()) {
        setDetail(null);
        setFailed(true);
      }
    }
    finally { if (current()) setLoading(false); }
  }, [ownRequest, t]);
  useEffect(() => { void load(); return () => { ownRequest('detail'); }; }, [load, ownRequest]);
  useEffect(() => {
    const invalidate = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (event.type === APP_EVENTS.CENTER_STATE_CHANGED && detail && typeof detail === 'object'
        && 'resource' in detail && typeof detail.resource === 'string'
        && !['memory', 'chat'].includes(detail.resource)) return;
      ownRequest('detail');
      setDetail(null);
      setMissing(false);
      setFailed(false);
      setLoading(true);
      if (event.type === APP_EVENTS.MEMORY_CLEAR_STARTED || event.type === APP_EVENTS.CENTER_MAINTENANCE) {
        setCorrecting(false);
        setCorrectionTarget(null);
      }
    };
    const events = [APP_EVENTS.CENTER_STATE_CHANGED, APP_EVENTS.MEMORY_CLEAR_STARTED, APP_EVENTS.CENTER_MAINTENANCE];
    events.forEach((event) => window.addEventListener(event, invalidate));
    return () => events.forEach((event) => window.removeEventListener(event, invalidate));
  }, [ownRequest]);
  useCenterRefresh(() => load(true), ['memory', 'chat']);
  const changed = () => { onChanged?.(); void load(); };
  const hasSummaryCard = Boolean(detail && (detail.title || detail.status || detail.correction || onCorrect));
  return <>
    <Dialog open={!correcting} onOpenChange={(value) => { if (!value) onClose(); }}>
      <DialogContent
        className="max-h-[85vh] max-w-lg overflow-y-auto p-0"
        onCloseAutoFocus={restoreFocus && !correcting ? event => { event.preventDefault(); restoreFocus(); } : undefined}
      >
        <DialogHeader className="border-b border-[hsl(var(--memory-divider)/0.5)] px-6 py-4">
          <DialogTitle className="text-base font-semibold text-[hsl(var(--memory-title))]">{t('memory.evidence.title')}</DialogTitle>
          <DialogDescription className="text-xs leading-5 text-[hsl(var(--memory-muted))]">{t('memory.evidence.description')}</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 px-6 py-5">
          {loading && !detail ? (
            <p role="status" className="flex items-center gap-2 py-2 text-sm text-[hsl(var(--memory-muted))]">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              <span>{t('memory.identity.loading')}</span>
            </p>
          ) : null}
          {failed ? (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-destructive/25 bg-destructive/5 px-4 py-3 text-sm">
              <p className="text-[hsl(var(--memory-title))]">{t('memory.evidence.loadFailed')}</p>
              <Button variant="outline" size="sm" className="h-8 rounded-lg px-3 text-xs" onClick={() => { void load(); }}>{t('common.retry')}</Button>
            </div>
          ) : null}
          {missing ? (
            <p className="rounded-xl border border-dashed border-[hsl(var(--memory-border)/0.75)] bg-[hsl(var(--memory-panel-subtle)/0.42)] px-4 py-3 text-sm text-[hsl(var(--memory-muted))]">
              {t('memory.evidence.recordUnavailable')}
            </p>
          ) : null}
          {detail ? <>
            {hasSummaryCard ? (
              <div className="rounded-xl border border-[hsl(var(--memory-border)/0.6)] bg-[hsl(var(--memory-panel-subtle)/0.48)] p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-2">
                    {detail.title ? (
                      <p className="whitespace-pre-wrap wrap-break-word text-[15px] font-medium leading-6 text-[hsl(var(--memory-title))]">
                        {detail.title}
                      </p>
                    ) : null}
                    {detail.status ? (
                      <span className="inline-flex items-center rounded-md bg-[hsl(var(--memory-accent-soft)/0.72)] px-2 py-0.5 text-[11px] font-medium text-[hsl(var(--memory-title))]">
                        {getAssertionStatusLabel(detail.status, t)}
                      </span>
                    ) : null}
                  </div>
                  {detail.correction ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-8 shrink-0 rounded-lg px-3 text-xs"
                      onClick={() => { setCorrectionTarget(detail.correction); setCorrecting(true); }}
                    >
                      {t('memory.evidence.correct')}
                    </Button>
                  ) : onCorrect ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-8 shrink-0 rounded-lg px-3 text-xs"
                      onClick={() => { onClose(); onCorrect(); }}
                    >
                      {t('memory.pending.actions.editReview')}
                    </Button>
                  ) : null}
                </div>
              </div>
            ) : null}
            <MemoryEvidenceRecords original={detail.original} eventIds={detail.eventIds} onChanged={changed} />
          </> : null}
        </div>
      </DialogContent>
    </Dialog>
    <MemoryCorrectionDialog open={correcting} target={correctionTarget} onOpenChange={setCorrecting} onSaved={changed} onConflict={changed} />
  </>;
}
