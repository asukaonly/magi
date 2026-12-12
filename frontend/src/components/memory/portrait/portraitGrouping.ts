import type {
  PortraitSelfView,
  PortraitSelfViewItem,
  PortraitSelfViewWorldGroupId,
} from '@/api/modules/memoryPortraitSelf';

export type PortraitWorldGroupId = PortraitSelfViewWorldGroupId;

export interface PortraitDisplayItem {
  id: string;
  text: string;
  displayStatus?: PortraitSelfViewItem['display_status'];
  correctionValue?: string | null;
  correctionTraitName?: string | null;
  correctionValueOptions?: string[] | null;
  source: string;
  sourceKey: string | null;
  assertionId: string | null;
  updatedAt?: number | null;
  claimKind?: string | null;
  evidenceBasis?: PortraitSelfViewItem['evidence_basis'];
  expression?: PortraitSelfViewItem['expression'];
  basisCount?: number;
  basisRefs?: string[];
}

export interface PortraitWorldGroup {
  id: PortraitWorldGroupId;
  summary: string;
  items: PortraitDisplayItem[];
}

export interface PortraitViewModel {
  worldGroups: PortraitWorldGroup[];
  recentItems: PortraitDisplayItem[];
  totalUnderstandingCount: number;
}

const WORLD_GROUP_IDS: PortraitWorldGroupId[] = [
  'identity',
  'projects',
  'preferences',
  'work_style',
];

const INTERNAL_SOURCE_KEYS = new Set(['external_activity']);

const normalizeSourceKey = (value: string): string =>
  value.trim().toLowerCase().replace(/[\s-]+/g, '_');

const normalizeUserFacingSource = (
  source: string,
  sourceKey: string | null | undefined
): { label: string; key: string | null } => {
  const key = sourceKey || (source ? normalizeSourceKey(source) : null);
  if (key && INTERNAL_SOURCE_KEYS.has(key)) {
    return { label: '', key: null };
  }
  return { label: source, key: key ?? null };
};

export const needsPortraitTarget = (item: PortraitDisplayItem): boolean =>
  item.displayStatus === 'partial' && Boolean(item.assertionId && item.correctionValueOptions?.length);

export const isManualCorrection = (item: PortraitDisplayItem): boolean =>
  item.sourceKey === 'user_correction' && item.evidenceBasis === 'user_confirmed' && item.basisCount === 0;

const displayItem = (item: PortraitSelfViewItem): PortraitDisplayItem => {
  const source = normalizeUserFacingSource(item.source, item.source_key);
  return {
    id: item.id,
    text: item.text,
    displayStatus: item.display_status,
    correctionValue: item.correction_value ?? null,
    correctionTraitName: item.correction_trait_name,
    correctionValueOptions: item.correction_value_options,
    source: source.label,
    sourceKey: source.key,
    assertionId: item.assertion_id,
    updatedAt: item.updated_at ?? null,
    claimKind: item.claim_kind ?? null,
    evidenceBasis: item.evidence_basis,
    expression: item.expression,
    basisCount: item.basis_count,
    basisRefs: item.basis_refs,
  };
};

export const buildPortraitViewModel = (selfView: PortraitSelfView): PortraitViewModel => {
  const groupsById = new Map(selfView.world.groups.map((group) => [group.id, group]));
  return {
    worldGroups: WORLD_GROUP_IDS.map((id) => {
      const group = groupsById.get(id);
      const rawItems = group?.items ?? [];
      // Profile-projection fields (称呼、生日…) are already authoritative in the
      // 你是谁 section — repeating them here would state the same fact twice.
      const items = rawItems
        .filter((item) => item.source_key !== 'user_profile_projection')
        .map(displayItem);
      // A group whose items were all profile projections loses its summary too
      // (summaries are stitched from those same items server-side).
      const needsItemLabels = items.some((item) => item.expression || isManualCorrection(item) || needsPortraitTarget(item));
      const summary = (rawItems.length > 0 && items.length === 0) || needsItemLabels ? '' : group?.summary ?? '';
      return { id, summary, items };
    }),
    recentItems: selfView.recent.items.map(displayItem),
    totalUnderstandingCount: selfView.world.total_count,
  };
};
