import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router';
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
import MemoryPageFrame from './MemoryPageFrame';
import { DEFAULT_USER_ID } from '@/constants';

const PortraitEmptyState = ({ onSubmitted }: { onSubmitted: () => void }) => {
  const { t } = useTranslation('app');

  return (
    <section
      data-testid="memory-portrait-empty"
      className="mx-auto mt-6 w-full max-w-2xl rounded-2xl border border-[hsl(var(--memory-border)/0.65)] bg-[hsl(var(--memory-panel))] px-6 py-8 shadow-[0_1px_3px_hsl(var(--memory-shadow)/0.025)] sm:px-8 sm:py-10"
    >
      <h1 className="font-editorial text-2xl font-semibold tracking-[-0.025em] text-[hsl(var(--memory-title))]">
        {t('memory.portrait.empty.title')}
      </h1>
      <p className="mt-3 text-sm leading-7 text-[hsl(var(--memory-body))]">
        {t('memory.portrait.empty.body')}
      </p>
      <PortraitAddFactRow onSubmitted={onSubmitted} />
      <div className="mt-5 flex flex-wrap items-center gap-2">
        <Button asChild size="sm" variant="secondary" className="h-9 rounded-lg px-4">
          <Link to="/chat">{t('memory.portrait.empty.actions.chat')}</Link>
        </Button>
        <Button asChild size="sm" variant="ghost" className="h-9 rounded-lg px-4 text-[hsl(var(--memory-body))] hover:text-[hsl(var(--memory-title))]">
          <Link to="/memory/sources">{t('memory.portrait.empty.actions.sources')}</Link>
        </Button>
      </div>
      <p className="mt-6 border-t border-[hsl(var(--memory-divider)/0.45)] pt-4 text-xs leading-5 text-[hsl(var(--memory-muted))]">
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
  useCenterRefresh(
    () => Promise.all([loadPortrait(true), loadProfile()]),
    ['memory', 'personality', 'profile'],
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

  if (!payload) {
    return (
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader className="max-w-[920px]">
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
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader className="max-w-[920px]">
        <section className="mx-auto flex min-h-[clamp(28rem,68vh,42rem)] w-full items-center justify-center px-4">
          <PortraitLoadError onRetry={() => void loadPortrait()} />
        </section>
      </MemoryPageFrame>
    );
  }

  if (payload.is_cold_start && correctionTarget === null) {
    return (
      <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader className="max-w-[920px]">
        <PortraitEmptyState onSubmitted={() => void loadPortrait()} />
      </MemoryPageFrame>
    );
  }

  return (
    <MemoryPageFrame title={t('memory.portrait.title')} description={t('memory.portrait.subtitle')} hideHeader className="max-w-[920px]">
      <div className="px-1 pb-10 pt-3 [&>section+section]:mt-10 [&>section+section]:border-t [&>section+section]:border-[hsl(var(--memory-divider)/0.5)] [&>section+section]:pt-10">
        {viewModel ? (
          <>
            <header data-testid="portrait-hero" className="mb-8">
              <h1 className="font-editorial text-[1.75rem] font-semibold tracking-[-0.03em] text-[hsl(var(--memory-title))]">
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
