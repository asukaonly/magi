import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { memoryPortraitSelfApi, type SelfPortraitPayload } from '@/api/modules/memoryPortraitSelf';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetContent,
  SheetBody,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  useSheetExit,
} from '@/components/ui/sheet';
import MemoryCorrectionDialog from '@/components/memory/correction/MemoryCorrectionDialog';
import MemoryCorrectionHistory from '@/components/memory/correction/MemoryCorrectionHistory';
import type { MemoryCorrectionUiTarget } from '@/components/memory/correction/memoryCorrectionModel';
import PortraitWorldMap from '@/components/memory/portrait/PortraitWorldMap';
import PortraitRecentState from '@/components/memory/portrait/PortraitRecentState';
import PortraitIdentitySection, { usePortraitIdentity } from '@/components/memory/portrait/PortraitIdentitySection';
import type { PortraitPrefillRequest } from '@/components/memory/portrait/portraitStarterPrompts';
import PortraitAddFactRow from '@/components/memory/portrait/PortraitAddFactRow';
import { buildPortraitViewModel, needsPortraitTarget, type PortraitDisplayItem } from '@/components/memory/portrait/portraitGrouping';
import MemoryPageFrame from './MemoryPageFrame';
import { OverviewPendingCallout } from './overview/OverviewPendingSection';
import { DEFAULT_USER_ID } from '@/constants';

const PortraitEmptyState = ({ onSubmitted }: { onSubmitted: () => void }) => {
  const { t } = useTranslation('app');

  return (
    <section
      data-testid="memory-portrait-empty"
      className="mx-auto flex w-full max-w-[520px] flex-col items-center px-2 pb-12 pt-[clamp(3.5rem,14vh,7rem)] text-center"
    >
      <h1 className="font-editorial text-[1.65rem] font-semibold tracking-[-0.025em] text-[hsl(var(--memory-title))]">
        {t('memory.portrait.empty.title')}
      </h1>
      <p className="mt-3 max-w-[440px] text-sm leading-7 text-[hsl(var(--memory-body))]">
        {t('memory.portrait.empty.body')}
      </p>
      <div className="mt-6 w-full text-left">
        <PortraitAddFactRow onSubmitted={onSubmitted} showStarterPrompts />
      </div>
      <div className="mt-6 flex flex-wrap items-center justify-center gap-x-4 gap-y-2 text-xs text-[hsl(var(--memory-muted))]">
        <Link to="/chat" className="font-medium text-[hsl(var(--memory-body))] underline-offset-4 transition-colors hover:text-[hsl(var(--memory-title))] hover:underline">
          {t('memory.portrait.empty.actions.chat')}
        </Link>
        <span aria-hidden="true" className="text-[hsl(var(--memory-divider))]">·</span>
        <Link to="/memory/sources" className="font-medium text-[hsl(var(--memory-body))] underline-offset-4 transition-colors hover:text-[hsl(var(--memory-title))] hover:underline">
          {t('memory.portrait.empty.actions.sources')}
        </Link>
      </div>
      <p className="mt-8 text-[11px] leading-5 text-[hsl(var(--memory-muted)/0.78)]">
        {t('memory.portrait.empty.helper')}
      </p>
    </section>
  );
};

const PortraitLoadError = ({ onRetry }: { onRetry: () => void }) => {
  const { t } = useTranslation('app');

  return (
    <div className="max-w-md text-center">
      <h1 className="text-xl font-semibold text-[hsl(var(--memory-title))]">
        {t('memory.portrait.loadFailed.title')}
      </h1>
      <p className="mt-3 text-sm leading-6 text-[hsl(var(--memory-body))]">
        {t('memory.portrait.loadFailed.body')}
      </p>
      <Button className="mt-5" variant="secondary" onClick={onRetry}>
        {t('memory.portrait.loadFailed.retry')}
      </Button>
    </div>
  );
};

export const MemoryPortraitPage = () => {
  const { t } = useTranslation('app');
  const [prefillRequest, setPrefillRequest] = useState<PortraitPrefillRequest | null>(null);
  const [payload, setPayload] = useState<SelfPortraitPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [correctionTarget, setCorrectionTarget] = useState<MemoryCorrectionUiTarget | null>(null);
  const [correctionAction, setCorrectionAction] = useState<'replace' | 'remove'>('replace');
  const [historyTarget, setHistoryTarget] = useState<MemoryCorrectionUiTarget | null>(null);
  const [historyRefreshKey, setHistoryRefreshKey] = useState(0);
  const location = useLocation();
  const addressEditRequest = location.hash === '#preferred_form_of_address' ? location.key : undefined;
  const identity = usePortraitIdentity();
  const displayName = identity.profile?.preferred_form_of_address || identity.profile?.display_name;
  const beginRead = useRequestOwner();

  const loadPortrait = useCallback(async (silent = false) => {
    const isCurrent = beginRead('portrait');
    if (!silent) setLoading(true);
    try {
      const nextPayload = await memoryPortraitSelfApi.get(DEFAULT_USER_ID);
      if (!isCurrent()) return true;
      setPayload(nextPayload);
      setLoadError(false);
      return true;
    } catch {
      if (!isCurrent()) return true;
      if (!silent) setLoadError(true);
      return false;
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [beginRead]);

  useEffect(() => {
    void loadPortrait();
  }, [loadPortrait]);

  useCenterRefresh(
    () => Promise.all([loadPortrait(true), identity.loadProfile(true)]),
    ['memory', 'personality', 'profile'],
  );

  const refreshAfterProfileChange = async () => {
    if (!await loadPortrait(true)) toast.warning(t('memory.portrait.refreshFailed'));
  };

  const viewModel = useMemo(
    () => (payload ? buildPortraitViewModel(payload.self_view) : null),
    [payload]
  );

  const heroMeta = useMemo(() => {
    if (!viewModel) return null;
    const parts: string[] = [];
    if (viewModel.totalUnderstandingCount > 0) {
      parts.push(t('memory.portrait.hero.understandings', { count: viewModel.totalUnderstandingCount }));
    }
    const interest = viewModel.recentItems.find((item) => item.claimKind === 'preference_interest' && !needsPortraitTarget(item));
    if (interest) {
      parts.push(t('memory.portrait.recent.kinds.preference_interest', {
        value: interest.text,
        defaultValue: interest.text,
      }));
    }
    return parts.length > 0 ? parts.join(' · ') : t('memory.portrait.hero.coldStart');
  }, [t, viewModel]);

  const focusNewFact = () => setPrefillRequest((last) => ({ id: (last?.id ?? 0) + 1 }));

  const toCorrectionTarget = (item: PortraitDisplayItem): MemoryCorrectionUiTarget | null => {
    if (!item.assertionId || item.correctionValue == null) return null;
    return {
      kind: 'assertion',
      id: item.assertionId,
      displaySentence: item.text,
      editableValue: item.correctionValue,
      traitName: item.correctionTraitName ?? undefined,
      valueOptions: item.correctionValueOptions,
      expectedUpdatedAt: item.updatedAt ?? undefined,
    };
  };

  const openCorrection = (item: PortraitDisplayItem, action: 'replace' | 'remove' = 'replace') => {
    const target = toCorrectionTarget(item);
    if (!target) return;
    setCorrectionAction(action);
    setCorrectionTarget(target);
  };

  const openHistory = (item: PortraitDisplayItem) => {
    const target = toCorrectionTarget(item);
    if (!target) return;
    setHistoryTarget(target);
    setHistoryRefreshKey((value) => value + 1);
  };

  if (!payload) {
    return (
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader>
        <section className="mx-auto flex min-h-[clamp(28rem,68vh,42rem)] w-full items-center justify-center px-4">
          {loading ? (
            <p role="status" className="flex items-center gap-2 text-sm text-[hsl(var(--memory-muted))]">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              {t('memory.portrait.loading', { defaultValue: '正在读取关于你的内容…' })}
            </p>
          ) : loadError ? (
            <PortraitLoadError onRetry={() => void loadPortrait()} />
          ) : null}
        </section>
      </MemoryPageFrame>
    );
  }

  if (payload.is_stale) {
    return (
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader>
        <section className="mx-auto flex min-h-[clamp(28rem,68vh,42rem)] w-full items-center justify-center px-4">
          <PortraitLoadError onRetry={() => void loadPortrait()} />
        </section>
      </MemoryPageFrame>
    );
  }

  const { world, recent, review } = payload.self_view;
  const reviewOnly = review.items.length > 0 && world.total_count === 0 && recent.items.length === 0;
  if (payload.is_cold_start && !reviewOnly && correctionTarget === null
      && !(addressEditRequest && identity.profile?.preferred_form_of_address)) {
    return (
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader>
        <PortraitEmptyState onSubmitted={() => void loadPortrait()} />
      </MemoryPageFrame>
    );
  }

  return (
    <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader>
      <div className="space-y-8 px-1 pb-10 pt-3">
        {viewModel ? (
          <>
            <header data-testid="portrait-hero">
              <h1 className="font-editorial text-[1.75rem] font-semibold tracking-[-0.03em] text-[hsl(var(--memory-title))]">
                {displayName || t('memory.portrait.hero.fallbackName')}
              </h1>
              {heroMeta ? (
                <p className="mt-2 text-[13px] text-[hsl(var(--memory-muted))]">{heroMeta}</p>
              ) : null}
            </header>
            {reviewOnly && <OverviewPendingCallout count={review.items.length} />}
            <PortraitWorldMap
              groups={viewModel.worldGroups}
              totalCount={viewModel.totalUnderstandingCount}
              onSelectStarterPrompt={(text) => setPrefillRequest((last) => ({ id: (last?.id ?? 0) + 1, text }))}
              onSupplement={focusNewFact}
              onCorrect={(item) => openCorrection(item, needsPortraitTarget(item) ? 'remove' : 'replace')}
              onViewHistory={openHistory}
              onChanged={() => { void loadPortrait(true); }}
            />
            <PortraitIdentitySection
              identity={identity}
              addressEditRequest={addressEditRequest}
              onProfileChanged={() => void refreshAfterProfileChange()}
              prefillRequest={prefillRequest}
              onFactSubmitted={() => void loadPortrait()}
            />
            <PortraitRecentState
              items={viewModel.recentItems}
              onChanged={() => { void loadPortrait(true); }}
              onSupplement={focusNewFact}
            />
          </>
        ) : null}
      </div>
      <MemoryCorrectionDialog
        open={correctionTarget !== null}
        target={correctionTarget}
        initialRecordErrorAction={correctionAction}
        onOpenChange={(open) => {
          if (!open) setCorrectionTarget(null);
        }}
        onSaved={async () => {
          setHistoryRefreshKey((value) => value + 1);
          if (!await loadPortrait()) {
            toast.warning(t('memory.portrait.refreshFailed', {
              defaultValue: '修正已经生效，但“关于你”暂时没有刷新。',
            }));
          }
        }}
        onConflict={async () => {
          if (!await loadPortrait()) {
            toast.warning(t('memory.correction.latestRefreshFailed', {
              defaultValue: '暂时无法读取最新内容，请稍后再试。',
            }));
          }
        }}
      />
      {historyTarget ? (
        <PortraitHistorySheet
          key={historyTarget.id}
          target={historyTarget}
          refreshKey={historyRefreshKey}
          onClose={() => setHistoryTarget(null)}
          refreshPortrait={() => loadPortrait(true)}
        />
      ) : null}
    </MemoryPageFrame>
  );
};

function PortraitHistorySheet({ target, refreshKey, onClose, refreshPortrait }: {
  target: MemoryCorrectionUiTarget;
  refreshKey: number;
  onClose: () => void;
  refreshPortrait: () => Promise<boolean>;
}) {
  const { t } = useTranslation('app');
  const exit = useSheetExit();
  return (
    <Sheet open={exit.open} onOpenChange={(open) => { if (!open) exit.close(onClose); }}>
      <SheetContent size="md" onCloseAutoFocus={exit.onCloseAutoFocus}>
        <SheetHeader>
          <SheetTitle>{t('memory.portrait.world.historyDrawerTitle')}</SheetTitle>
          <SheetDescription>{target.displaySentence}</SheetDescription>
        </SheetHeader>
        <SheetBody>
          <MemoryCorrectionHistory
            target={target}
            refreshKey={refreshKey}
            onReverted={async () => {
              toast.success(t('memory.correction.history.revertSuccess', { defaultValue: '已撤销这次修正' }));
              await refreshPortrait();
            }}
            onConflict={async () => {
              await refreshPortrait();
            }}
          />
        </SheetBody>
      </SheetContent>
    </Sheet>
  );
}

export default MemoryPortraitPage;
