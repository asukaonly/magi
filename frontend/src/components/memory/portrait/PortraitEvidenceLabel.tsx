import { useTranslation } from 'react-i18next';
import { isManualCorrection, needsPortraitTarget, type PortraitDisplayItem } from './portraitGrouping';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { portraitEvidenceIds } from '@/domain/memory/evidence';

interface EvidenceProps {
  item: PortraitDisplayItem;
  onChanged?: () => void;
  onSupplement?: () => void;
}

export const PortraitEvidenceLabel = ({ item, onChanged, onSupplement }: EvidenceProps) => {
  const { t, i18n } = useTranslation('app');
  const updatedAt = item.updatedAt && item.updatedAt > 0 ? new Date(item.updatedAt * 1000) : null;
  const date = updatedAt && Number.isFinite(updatedAt.getTime())
    ? updatedAt.toLocaleDateString(i18n.resolvedLanguage ?? i18n.language)
    : null;
  return <span className="block text-xs font-normal leading-5 text-[hsl(var(--memory-muted))]">
    {needsPortraitTarget(item) ? (
      onSupplement ? (
        <button type="button" onClick={onSupplement} className="mr-2 text-primary hover:underline">
          {t('memory.provenance.addIndependentFact')}
        </button>
      ) : null
    ) : isManualCorrection(item) ? (
      <span>{date ? t('memory.provenance.manualCorrectionUpdated', { date }) : t('memory.provenance.manualCorrection')}</span>
    ) : item.evidenceBasis ? <span>{t(`memory.provenance.${item.evidenceBasis}`)} · {t('memory.provenance.sources', { count: item.basisCount ?? 0 })}</span> : null}
    <MemoryEvidenceButton compact target={{ title: portraitItemText(item, t), recordRef: item.assertionId ? { kind: 'assertion', id: item.assertionId } : undefined, eventIds: portraitEvidenceIds(item.basisRefs), source: item.source, occurredAt: item.updatedAt }} onChanged={onChanged} />
  </span>;
};

export const portraitItemText = (item: PortraitDisplayItem, t: (key: string, options: Record<string, unknown>) => string): string => {
  if (needsPortraitTarget(item)) return t('memory.provenance.needsTarget', {});
  return item.expression
    ? t(`memory.provenance.behavior_${item.expression.horizon}`, { value: item.expression.value })
    : item.text;
};
