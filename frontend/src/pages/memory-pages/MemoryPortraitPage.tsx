import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { memoryPortraitSelfApi, type SelfPortraitPayload } from '@/api/modules/memoryPortraitSelf';
import { profileApi } from '@/api/modules/profile';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import MemoryCorrectionDialog from '@/components/memory/correction/MemoryCorrectionDialog';
import MemoryCorrectionHistory from '@/components/memory/correction/MemoryCorrectionHistory';
import type { MemoryCorrectionUiTarget } from '@/components/memory/correction/memoryCorrectionModel';
import PortraitWorldMap from '@/components/memory/portrait/PortraitWorldMap';
import PortraitRecentState from '@/components/memory/portrait/PortraitRecentState';
import PortraitIdentitySection from '@/components/memory/portrait/PortraitIdentitySection';
import PortraitAddFactRow from '@/components/memory/portrait/PortraitAddFactRow';
import { buildPortraitViewModel, type PortraitDisplayItem } from '@/components/memory/portrait/portraitGrouping';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';
import { cn } from '@/lib/utils';
import MemoryPageFrame from './MemoryPageFrame';
import { MemoryPendingPage } from './MemoryPendingPage';
import { DEFAULT_USER_ID } from '@/constants';

type PortraitTab = 'portrait' | 'pending';

const PortraitEmptyState = ({ onSubmitted }: { onSubmitted: () => void }) => {
  const { t } = useTranslation('app');

  return (
    <section
      data-testid="memory-portrait-empty"
      className="mx-auto flex min-h-[clamp(32rem,72vh,46rem)] w-full max-w-5xl items-start px-2 pt-[clamp(5rem,14vh,8.5rem)]"
    >
      <div className="max-w-xl">
        <h1 className="text-[clamp(1.7rem,2.8vw,2.25rem)] font-semibold tracking-[-0.035em] text-[hsl(var(--memory-title))]">
          {t('memory.portrait.empty.title')}
        </h1>
        <p className="mt-4 text-sm leading-7 text-[hsl(var(--memory-body))]">
          {t('memory.portrait.empty.body')}
        </p>
        <PortraitAddFactRow onSubmitted={onSubmitted} />
        <div className="mt-7 flex flex-wrap items-center gap-2">
          <Button asChild size="sm" variant="secondary" className="rounded-mem-sm px-4">
            <Link to="/chat">{t('memory.portrait.empty.actions.chat')}</Link>
          </Button>
          <Button asChild size="sm" variant="ghost" className="rounded-mem-sm px-4">
            <Link to="/memory/sources">{t('memory.portrait.empty.actions.sources')}</Link>
          </Button>
        </div>
        <p className="mt-8 text-xs leading-5 text-[hsl(var(--memory-muted))]">
          {t('memory.portrait.empty.helper')}
        </p>
      </div>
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
  const [searchParams, setSearchParams] = useSearchParams();
  const activeTab: PortraitTab = searchParams.get('tab') === 'pending' ? 'pending' : 'portrait';
  const pendingCount = usePendingMemoryCountStore((state) => state.totalCount);
  const pendingCountLoaded = usePendingMemoryCountStore((state) => state.loaded);
  const refreshPendingCount = usePendingMemoryCountStore((state) => state.refresh);
  const [payload, setPayload] = useState<SelfPortraitPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [correctionTarget, setCorrectionTarget] = useState<MemoryCorrectionUiTarget | null>(null);
  const [correctionAction, setCorrectionAction] = useState<'replace' | 'remove'>('replace');
  const [historyTarget, setHistoryTarget] = useState<MemoryCorrectionUiTarget | null>(null);
  const [historyRefreshKey, setHistoryRefreshKey] = useState(0);
  const [displayName, setDisplayName] = useState<string | null>(null);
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

  const loadProfile = useCallback(async () => {
    const isCurrent = beginRead('profile');
    try {
      const profile = await profileApi.getMe();
      if (isCurrent()) setDisplayName(profile.display_name || profile.preferred_form_of_address || null);
    } catch { /* Retain the confirmed display name while disconnected. */ }
  }, [beginRead]);
  useEffect(() => { void loadProfile(); }, [loadProfile]);
  useEffect(() => {
    if (!pendingCountLoaded && activeTab === 'portrait') {
      void refreshPendingCount();
    }
  }, [activeTab, pendingCountLoaded, refreshPendingCount]);
  useCenterRefresh(
    () => Promise.all([loadPortrait(true), loadProfile(), ...(activeTab === 'portrait' ? [refreshPendingCount()] : [])]),
    ['memory', 'personality', 'profile', 'notifications'],
  );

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
    const interest = viewModel.recentItems.find((item) => item.claimKind === 'preference_interest');
    if (interest) {
      parts.push(t('memory.portrait.recent.kinds.preference_interest', {
        value: interest.text,
        defaultValue: interest.text,
      }));
    }
    return parts.length > 0 ? parts.join(' · ') : t('memory.portrait.hero.coldStart');
  }, [t, viewModel]);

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

  const selectTab = (nextTab: PortraitTab) => {
    const nextParams = new URLSearchParams(searchParams);
    if (nextTab === 'pending') {
      nextParams.set('tab', 'pending');
    } else {
      nextParams.delete('tab');
    }
    setSearchParams(nextParams, { replace: true });
  };

  const tabSwitcher = (
    <div className="mx-auto max-w-5xl px-2 pt-1">
      <div
        role="tablist"
        aria-label={t('memory.portrait.title')}
        data-testid="portrait-mode-tabs"
        className="inline-flex items-center gap-1 rounded-lg bg-[hsl(var(--memory-panel-subtle)/0.7)] p-1"
      >
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'portrait'}
          onClick={() => selectTab('portrait')}
          className={cn(
            'inline-flex h-8 items-center rounded-md px-3.5 text-sm transition-colors',
            activeTab === 'portrait'
              ? 'bg-[hsl(var(--memory-panel-elevated))] font-semibold text-[hsl(var(--memory-title))] shadow-xs'
              : 'font-medium text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))]'
          )}
        >
          {t('memory.portrait.tabs.about')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'pending'}
          onClick={() => selectTab('pending')}
          className={cn(
            'inline-flex h-8 items-center gap-1.5 rounded-md px-3.5 text-sm transition-colors',
            activeTab === 'pending'
              ? 'bg-[hsl(var(--memory-panel-elevated))] font-semibold text-[hsl(var(--memory-title))] shadow-xs'
              : 'font-medium text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))]'
          )}
        >
          <span>{t('memory.portrait.tabs.pending')}</span>
          {pendingCount !== null && pendingCount > 0 ? (
            <span
              data-testid="portrait-pending-tab-badge"
              className="inline-flex min-w-5 items-center justify-center rounded-full bg-[hsl(var(--memory-accent-soft))] px-1.5 py-0.5 text-[11px] font-semibold tabular-nums text-[hsl(var(--memory-title))]"
            >
              {Math.min(pendingCount, 99)}
            </span>
          ) : null}
        </button>
      </div>
    </div>
  );

  if (activeTab === 'pending') {
    return (
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader>
        {tabSwitcher}
        <MemoryPendingPage embedded />
      </MemoryPageFrame>
    );
  }

  if (!payload) {
    return (
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader>
        {tabSwitcher}
        <section className="mx-auto flex min-h-[clamp(28rem,68vh,42rem)] w-full max-w-5xl items-center justify-center px-4">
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
        {tabSwitcher}
        <section className="mx-auto flex min-h-[clamp(28rem,68vh,42rem)] w-full max-w-5xl items-center justify-center px-4">
          <PortraitLoadError onRetry={() => void loadPortrait()} />
        </section>
      </MemoryPageFrame>
    );
  }

  if (payload.is_cold_start && correctionTarget === null) {
    return (
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader>
        {tabSwitcher}
        <PortraitEmptyState onSubmitted={() => void loadPortrait()} />
      </MemoryPageFrame>
    );
  }

  return (
    <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader>
      {tabSwitcher}
      <div className="mx-auto max-w-5xl px-2 pb-10 pt-6 [&>section+section]:mt-10 [&>section+section]:border-t [&>section+section]:border-[hsl(var(--memory-divider)/0.5)] [&>section+section]:pt-10">
        {viewModel ? (
          <>
            <header data-testid="portrait-hero" className="mb-8">
              <h1 className="text-[1.75rem] font-semibold tracking-[-0.03em] text-[hsl(var(--memory-title))]">
                {displayName ?? t('memory.portrait.hero.fallbackName')}
              </h1>
              {heroMeta ? (
                <p className="mt-2 text-[13px] text-[hsl(var(--memory-muted))]">{heroMeta}</p>
              ) : null}
            </header>
            <PortraitWorldMap
              groups={viewModel.worldGroups}
              totalCount={viewModel.totalUnderstandingCount}
              onCorrect={openCorrection}
              onViewHistory={openHistory}
              onChanged={() => { void loadPortrait(true); }}
            />
            <PortraitIdentitySection onFactSubmitted={() => void loadPortrait()} />
            <PortraitRecentState items={viewModel.recentItems} onChanged={() => { void loadPortrait(true); }} />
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
      <Sheet
        open={historyTarget !== null}
        onOpenChange={(open) => {
          if (!open) setHistoryTarget(null);
        }}
      >
        <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-lg">
          <SheetHeader>
            <SheetTitle>{t('memory.portrait.world.historyDrawerTitle')}</SheetTitle>
            {historyTarget ? (
              <SheetDescription>{historyTarget.displaySentence}</SheetDescription>
            ) : null}
          </SheetHeader>
          {historyTarget ? (
            <div className="mt-4">
              <MemoryCorrectionHistory
                target={historyTarget}
                refreshKey={historyRefreshKey}
                onReverted={async () => {
                  toast.success(t('memory.correction.history.revertSuccess', { defaultValue: '已撤销这次修正' }));
                  await loadPortrait(true);
                }}
                onConflict={async () => {
                  await loadPortrait(true);
                }}
              />
            </div>
          ) : null}
        </SheetContent>
      </Sheet>
    </MemoryPageFrame>
  );
};

export default MemoryPortraitPage;
