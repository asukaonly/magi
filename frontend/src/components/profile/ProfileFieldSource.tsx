import { useTranslation } from 'react-i18next';
import type { UserProfileProjection } from '@/api/modules/profile';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';

interface ProfileFieldSourceProps {
  profile: UserProfileProjection | null;
  fieldKey: string;
  onChanged?: () => void;
}

/** Source keys with a user-facing label; anything else is an internal detail
 * and stays hidden. */
const KNOWN_SOURCES = new Set(['settings_profile', 'chat', 'derived', 'user_authored']);

/** Renders the provenance label for a profile field (e.g. "来源：对话记忆"). */
export function ProfileFieldSource({ profile, fieldKey, onChanged }: ProfileFieldSourceProps) {
  const { t } = useTranslation('app');
  const source = profile?.field_sources?.[fieldKey];
  if (!source || typeof source !== 'object') {
    return null;
  }
  const record = source as Record<string, unknown>;
  const sourceLabel = String(record.source || '');
  if (!KNOWN_SOURCES.has(sourceLabel)) {
    return null;
  }
  return (
    <span className="inline-flex items-center text-[11px] leading-5 text-[hsl(var(--memory-muted)/0.82)]">
      {t('memory.portrait.identity.source', {
        source: t(`memory.portrait.identity.sources.${sourceLabel}`),
      })}
      <MemoryEvidenceButton compact target={{ title: t(`memory.portrait.identity.sources.${sourceLabel}`), recordRef: typeof record.assertion_id === 'string' ? { kind: 'assertion', id: record.assertion_id } : undefined }} onChanged={onChanged} />
    </span>
  );
}

export default ProfileFieldSource;
