import { useCallback, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { DesktopSurface, WorkspacePanel } from '@/components/layout/DesktopSurface';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { PanelStatus } from '@/components/ui/panel-status';
import { cn } from '@/lib/utils';
import type { VisitSession } from '@/runtime/demo/visit';
import type { DemoScale, DemoSource } from '@/runtime/demo/contracts';
import { DemoChat } from './DemoChat';
import { DemoTimeline } from './DemoTimeline';
import { DemoExperiences } from './DemoExperiences';
import { DemoMemoryNavigation, DemoMemories } from './DemoMemories';
import { memoryPosition, type MemorySection } from './memoryNavigation';
import { DemoSourceDetail, type SourceView } from './DemoSourceDetail';
import { DemoSearch, type SearchDates } from './DemoSearch';
import { DemoSidebar, DemoTimelineNavigation, DemoTitleBar } from './DemoNavigation';
import { OriginalsSheet, type Selection } from './OriginalsSheet';
import type { DemoVisitProps, ReaderProps } from './visit';
import { answerAnchor } from './useConversationScroll';
import { useVisitActions } from './useVisitActions';
import { useGuideProgress } from './useGuideProgress';
import { OpeningStory } from './intro/OpeningStory';

type Page =
  | { view: 'chat'; story: string }
  | { view: 'timeline'; day: string; recordId?: string; scale?: DemoScale; readChapters?: boolean }
  | { view: 'experiences'; experienceId?: string }
  | { view: 'memory'; section: MemorySection; source?: DemoSource; filters?: SourceView }
  | { view: 'search'; query: string; source?: DemoSource; dates?: SearchDates };

interface Entry {
  page: Page;
  position: NonNullable<ReaderProps['position']>;
}

interface WorkspaceProps extends DemoVisitProps {
  suspended?: boolean;
  session: VisitSession;
  restart: () => void;
}

export function DemoWorkspace({ session, ...props }: WorkspaceProps) {
  const actions = useVisitActions(session);
  return <Workspace key={actions.generation} {...props} client={session.client} actions={actions} />;
}

function Workspace({ client, actions, onExit, restart, returnToSetup, skipOpening, suspended }: Omit<WorkspaceProps, 'session'> & {
  client: VisitSession['client']; actions: ReturnType<typeof useVisitActions>;
}) {
  const { t } = useTranslation('demo');
  const { t: setupT } = useTranslation('onboarding');
  const { state, busy, problem, decide, effect, dismissEffect } = actions;
  const [intro, setIntro] = useState<'story' | 'type' | 'ready'>(() =>
    (!skipOpening || actions.generation > 0) && !state.transcript.length && !Object.keys(state.decisions).length
    && state.prompts.some(item => item.id === 'train') ? 'story' : 'ready');
  const finishIntro = useCallback((animate: boolean) => setIntro(animate ? 'type' : 'ready'), []);
  const [showGuide, setShowGuide] = useState(() => intro === 'story');
  const { visited, markRead } = useGuideProgress();
  const main = useRef<HTMLElement>(null);
  const [confirmExit, setConfirmExit] = useState(false);
  const [pages, setPages] = useState<Entry[]>([{ page: { view: 'chat', story: 'sky' }, position: {} }]);
  // Keep attempted openings across page changes, including an ambiguous write.
  const [opened, setOpened] = useState<ReadonlySet<string>>(() => new Set());
  const [askedManually, setAskedManually] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [selection, setSelection] = useState<Selection>();
  const [sheetOpen, setSheetOpen] = useState(false);
  const { page, position } = pages[pages.length - 1];
  const today = state.edition.as_of.slice(0, 10);
  const unavailable = problem === 'unavailable';
  const section = page.view === 'experiences' ? 'timeline' : page.view === 'search' ? 'memory' : page.view;
  const memorySection = page.view === 'memory' ? page.section : 'recall';
  const pendingCount = state.actions.camp?.length ? 1 : 0;
  const exitLabel = returnToSetup ? setupT('sampleVisit.resume') : t('exit');
  const exitTitle = returnToSetup ? setupT('sampleVisit.resumeTitle') : t('exitTitle');
  const askedTrain = state.transcript.some(turn => turn.id === 'train');
  function exit() {
    onExit(returnToSetup ? 'location' : 'welcome');
  }
  function requestExit() {
    if (askedManually || actions.deciding || Object.keys(state.decisions).length > 0) setConfirmExit(true);
    else exit();
  }
  function startSetup() {
    onExit('location');
  }

  function navigate(next: Page, replace = false, restore: Entry['position'] = {}) {
    setIntro('ready');
    dismissEffect();
    setSheetOpen(false);
    setPages(stack => [...(replace ? stack.slice(0, -1) : stack.slice(-24)), { page: next, position: restore }]);
  }
  function open(selected: Selection) {
    setSelection(selected);
    setSheetOpen(true);
  }
  const reader: ReaderProps = {
    state, client, busy, decide, position, markRead,
    guide: showGuide ? {
      visited,
      hide: () => {
        main.current?.focus({ preventScroll: true });
        setShowGuide(false);
      },
      showPreference: () => openMemory('portrait', 'cup'),
      showSources: () => openMemory('sources'),
      finish: () => {
        setShowGuide(false);
        if (askedTrain) resume({ view: 'chat', story: 'sky' });
        else selectSection('chat');
      },
      setupAction: returnToSetup
        ? { label: t('guide.resume'), onClick: requestExit }
        : { label: setupT('welcome.getStarted'), onClick: startSetup },
    } : undefined,
    ask: id => {
      setIntro('ready');
      setAskedManually(true);
      actions.ask(id);
    },
    continueFriday: askedTrain && !state.transcript.some(turn => turn.id === 'weekend'),
    openEvidence: (ids, title) => open({ type: 'evidence', ids, title }),
    openThread: (id, recordId) => open({ type: 'thread', id, recordId }),
    goDay: (day, recordId) => navigate({ view: 'timeline', day, recordId }),
    goStory: (story, answerId) => navigate({ view: 'chat', story }, false, answerId ? { anchor: answerAnchor(answerId) } : {}),
    goFriday: () => navigate({ view: 'chat', story: 'rest' }),
    goExperience: experienceId => navigate({ view: 'experiences', experienceId }),
  };
  function resume(target: Page) {
    const previous = [...pages].reverse().find(entry => entry.page.view === target.view &&
      (target.view !== 'chat' || (entry.page.view === 'chat' && entry.page.story === target.story)));
    if (previous?.page === page) return;
    // Restoring a session creates a new history entry with its own scroll position and citations.
    navigate(previous?.page ?? target, false, previous ? structuredClone(previous.position) : {});
  }

  function selectSection(next: 'chat' | 'timeline' | 'memory') {
    if (next === section) return;
    if (next === 'timeline') resume({ view: 'timeline', day: today });
    if (next === 'memory') resume({ view: 'memory', section: 'overview' });
    if (next === 'chat') {
      const recent = [...pages].reverse().map(entry => entry.page).find(item => item.view === 'chat');
      resume(recent ?? { view: 'chat', story: 'sky' });
    }
  }

  function backToSources() {
    const prior = pages.at(-2)?.page;
    if (prior?.view === 'memory' && prior.section === 'sources' && !prior.source) {
      setPages(items => items.slice(0, -1));
    } else navigate({ view: 'memory', section: 'sources' }, true);
  }

  function switchMemoryTab(next: MemorySection) {
    if (next === 'sources' && page.view === 'memory' && page.source) return backToSources();
    if (next !== memorySection) navigate({ view: 'memory', section: next }, page.view === 'memory');
  }

  function openMemory(next: MemorySection, id?: string) {
    navigate({ view: 'memory', section: next }, false, memoryPosition(next, id));
  }

  function content() {
    switch (page.view) {
      case 'chat': {
        const story = state.stories.find(item => item.id === page.story);
        const opening = !!story && !opened.has(story.id)
          && !state.transcript.some(turn => story.dialogues.includes(turn.id));
        // Commands share one visit revision. Wait for the latest authorized prompts
        // before mounting an empty chat, and never queue an abandoned chat.
        if (opening && busy && !story.dialogues.includes(actions.pendingPromptId ?? '')) {
          return <PanelStatus loading message={t('app:common.loading')} className="my-auto" />;
        }
        return <DemoChat {...reader} storyId={page.story} opening={opening && page.story !== 'sky'}
          animateDraft={intro === 'type'}
          startOpening={id => {
            setOpened(previous => new Set(previous).add(page.story));
            actions.ask(id);
          }}
          requestedId={actions.pendingPromptId}
          goMemory={id => openMemory('portrait', id)}
          find={(query, source) => navigate({ view: 'search', query, source })} />;
      }
      case 'timeline': return <DemoTimeline {...reader} {...page} onPeriodChange={period => navigate({ ...page, ...period }, true)} />;
      case 'experiences': return <DemoExperiences {...reader} experienceId={page.experienceId} />;
      case 'memory': return page.source
        ? <DemoSourceDetail key={page.source} {...reader} source={page.source} filters={page.filters}
            onBack={backToSources} onSearch={(query, source) => {
              const { start, end } = page.filters ?? {};
              navigate({ view: 'search', query, source, dates: start && end ? { start, end } : undefined });
            }}
            onChange={filters => navigate({ ...page, filters }, true, position)} />
        : <DemoMemories {...reader} section={page.section}
            browse={source => navigate({ view: 'memory', section: 'sources', source })} onSectionChange={openMemory} />;
      case 'search': return <DemoSearch {...reader} query={page.query} source={page.source} dates={page.dates}
        search={(query, source, dates) => navigate({ view: 'search', query, source, dates }, true)} />;
    }
  }

  if (intro === 'story') return <div className="absolute inset-0 flex flex-col overflow-hidden bg-[hsl(var(--app-chrome-surface))] text-foreground">
    <DemoTitleBar collapsed exitLabel={exitLabel} onExit={exit} onSetup={returnToSetup ? undefined : () => {
      // Give the setup dialog a stable return point inside the player.
      main.current?.focus({ preventScroll: true });
      startSetup();
    }} />
    <DesktopSurface>
      <WorkspacePanel sidebarCollapsed>
        <OpeningStory playerRef={main} client={client} revision={state.revision} suspended={!!suspended} onFinish={finishIntro} />
      </WorkspacePanel>
    </DesktopSurface>
  </div>;

  return <div className="absolute inset-0 flex flex-col overflow-hidden bg-[hsl(var(--app-chrome-surface))] text-foreground">
    <DemoTitleBar
      collapsed={collapsed || unavailable}
      guideVisible={showGuide}
      onToggleGuide={() => setShowGuide(value => !value)}
      onToggle={unavailable ? undefined : () => setCollapsed(value => !value)}
      onBack={pages.length > 1 && !unavailable ? () => {
        dismissEffect();
        setPages(items => items.slice(0, -1));
      } : undefined}
      onReset={busy || unavailable ? undefined : actions.reset}
      replay={close => <OpeningStory client={client} revision={state.revision} suspended={false} replay onFinish={close} />}
      onSetup={returnToSetup ? undefined : startSetup}
      exitLabel={exitLabel}
      onExit={requestExit}
    >
      {!unavailable && section === 'timeline' && <DemoTimelineNavigation experiences={page.view === 'experiences'}
        onCalendar={() => resume({ view: 'timeline', day: today })}
        onExperiences={() => { if (page.view !== 'experiences') reader.goExperience(); }} />}
      {!unavailable && section === 'memory' && <DemoMemoryNavigation section={memorySection} pendingCount={pendingCount}
        onSectionChange={switchMemoryTab} onSearch={() => resume({ view: 'search', query: '' })} />}
    </DemoTitleBar>
    <DesktopSurface>
      {!unavailable && !collapsed && <DemoSidebar section={section}
        story={page.view === 'chat' ? page.story : undefined} stories={state.stories} pending={pendingCount}
        onStory={story => resume({ view: 'chat', story })} onSelect={selectSection} />}
      <WorkspacePanel sidebarCollapsed={collapsed || unavailable}>
        <main ref={main} tabIndex={-1} className={cn('flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden outline-hidden',
          section === 'timeline' && 'timeline-reading-surface')}>
          {problem && <div role="alert" className="flex items-center justify-between gap-2 px-6 py-3 text-sm">
            {t(`change.${problem}`)}
            {unavailable && <Button size="sm" onClick={restart}>{t('restart')}</Button>}
          </div>}
          {effect && !(effect.id === 'camp' && page.view === 'memory') && <div role="status" className="flex items-center justify-between gap-2 bg-muted/50 px-6 py-2 text-sm">
            {t(`feedback.${effect.id}.${effect.decision}`)}<Button size="icon-sm" variant="ghost" aria-label={t('close')} onClick={dismissEffect}><X className="size-4" /></Button>
          </div>}
          {!unavailable && <div key={page.view === 'chat' ? page.story : page.view} className="flex min-h-0 flex-1 flex-col overflow-hidden">{content()}</div>}
        </main>
      </WorkspacePanel>
    </DesktopSurface>
    {selection && !unavailable && <OriginalsSheet {...reader} selection={selection} open={sheetOpen} onClose={() => setSheetOpen(false)} />}
    <ConfirmDialog open={confirmExit} title={exitTitle} description={t('resetDescription')} confirmLabel={exitLabel}
      onCancel={() => setConfirmExit(false)} onConfirm={() => { setConfirmExit(false); exit(); }} />
  </div>;
}
