import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, ArrowRight, BookOpen, Brain, History, LogOut, MessageCircle, RotateCcw, Search, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { cn } from '@/lib/utils';
import type { VisitSession } from '@/runtime/demo/visit';
import type { DemoScale, DemoSource } from '@/runtime/demo/contracts';
import { DemoChat } from './DemoChat';
import { DemoTimeline } from './DemoTimeline';
import { DemoExperiences } from './DemoExperiences';
import { DemoMemories, type MemorySection } from './DemoMemories';
import { DemoSearch } from './DemoSearch';
import { OriginalsSheet, type Selection } from './OriginalsSheet';
import type { DemoVisitProps, ReaderProps } from './visit';
import { answerAnchor } from './useConversationScroll';
import { useVisitActions } from './useVisitActions';

type Page =
  | { view: 'chat'; story: string }
  | { view: 'timeline'; day: string; recordId?: string; scale?: DemoScale; readChapters?: boolean }
  | { view: 'experiences'; experienceId?: string }
  | { view: 'memory'; memoryId?: string; section?: MemorySection }
  | { view: 'search'; query: string; source?: DemoSource };

interface Entry {
  page: Page;
  position: NonNullable<ReaderProps['position']>;
}

interface WorkspaceProps extends DemoVisitProps {
  session: VisitSession;
  restart: () => void;
}

export function DemoWorkspace({ session, ...props }: WorkspaceProps) {
  const actions = useVisitActions(session);
  return <Workspace key={actions.generation} {...props} client={session.client} actions={actions} />;
}

function Workspace({ client, actions, onExit, restart, returnToSetup }: Omit<WorkspaceProps, 'session'> & {
  client: VisitSession['client']; actions: ReturnType<typeof useVisitActions>;
}) {
  const { t } = useTranslation('demo');
  const { t: setupT } = useTranslation('onboarding');
  const { state, busy, problem, decide, effect, dismissEffect } = actions;
  const [confirming, setConfirming] = useState<'exit' | 'reset'>();
  const [pages, setPages] = useState<Entry[]>([{ page: { view: 'chat', story: 'sky' }, position: {} }]);
  const [selection, setSelection] = useState<Selection>();
  const [sheetOpen, setSheetOpen] = useState(false);
  const { page, position } = pages[pages.length - 1];
  const today = state.edition.as_of.slice(0, 10);
  const currentStory = [...pages].reverse().map(entry => entry.page).find(item => item.view === 'chat')?.story ?? 'sky';
  const exitLabel = returnToSetup ? setupT('sampleVisit.resume') : t('exit');
  const exitTitle = returnToSetup ? setupT('sampleVisit.resumeTitle') : t('exitTitle');
  function exit() {
    onExit(returnToSetup ? 'location' : 'welcome');
  }

  function navigate(next: Page, replace = false, restore: Entry['position'] = {}) {
    dismissEffect();
    setSheetOpen(false);
    setPages(stack => [...(replace ? stack.slice(0, -1) : stack.slice(-24)), { page: next, position: restore }]);
  }
  function open(selected: Selection) {
    setSelection(selected);
    setSheetOpen(true);
  }
  const reader: ReaderProps = {
    state, client, busy, ask: actions.ask, decide, position,
    continueFriday: state.transcript.some(turn => turn.id === 'train')
      && !state.transcript.some(turn => turn.id === 'weekend'),
    openEvidence: (ids, title) => open({ type: 'evidence', ids, title }),
    openThread: (id, recordId) => open({ type: 'thread', id, recordId }),
    goDay: (day, recordId) => navigate({ view: 'timeline', day, recordId }),
    goStory: (story, answerId) => navigate({ view: 'chat', story }, false, answerId ? { anchor: answerAnchor(answerId) } : {}),
    goFriday: () => navigate({ view: 'chat', story: 'rest' }),
    goExperience: experienceId => navigate({ view: 'experiences', experienceId }),
  };
  const sideLinks = [
    { view: 'chat', icon: MessageCircle, go: () => reader.goStory(currentStory) },
    { view: 'timeline', icon: History, go: () => reader.goDay(today) },
    { view: 'experiences', icon: BookOpen, go: () => reader.goExperience() },
    { view: 'memory', icon: Brain, go: () => navigate({ view: 'memory' }) },
    { view: 'search', icon: Search, go: () => navigate({ view: 'search', query: '' }) },
  ] as const;

  function content() {
    switch (page.view) {
      case 'chat': return <DemoChat {...reader} storyId={page.story}
        goMemory={memoryId => navigate({ view: 'memory', memoryId })}
        find={(query, source) => navigate({ view: 'search', query, source })} />;
      case 'timeline': return <DemoTimeline {...reader} {...page} onPeriodChange={period => navigate({ ...page, ...period }, true)} />;
      case 'experiences': return <DemoExperiences {...reader} experienceId={page.experienceId} />;
      case 'memory': return <DemoMemories {...reader} memoryId={page.memoryId} section={page.section ?? 'about'}
        onSectionChange={(section, anchor) => navigate({ ...page, section }, true, { anchor })} />;
      case 'search': return <DemoSearch {...reader} query={page.query} source={page.source}
        search={(query, source) => navigate({ view: 'search', query, source }, true)} />;
    }
  }

  return <div className="absolute inset-0 flex flex-col overflow-hidden bg-[hsl(var(--app-chrome-surface))] text-foreground">
    <header className="flex shrink-0 flex-wrap items-center gap-2 px-4 pb-2 pt-1">
      {pages.length > 1 && problem !== 'unavailable' && <Button size="sm" variant="ghost"
        onClick={() => { dismissEffect(); setPages(items => items.slice(0, -1)); }}>
        <ArrowLeft className="size-3.5" />{t('previous')}
      </Button>}
      <span className="mr-auto pl-1 text-sm font-medium">{t('sample')}</span>
      <Button size="sm" variant={returnToSetup ? 'outline' : 'ghost'} onClick={() => {
        if (state.transcript.length || Object.keys(state.decisions).length) setConfirming('exit');
        else exit();
      }}><LogOut className="size-4" />{exitLabel}</Button>
      <Button size="sm" variant="ghost" disabled={busy || problem === 'unavailable'} onClick={() => setConfirming('reset')}><RotateCcw className="size-3.5" />{t('reset')}</Button>
      {!returnToSetup && <Button size="sm" variant="outline" onClick={() => onExit('location')}>{t('setup')}<ArrowRight className="size-3.5" /></Button>}
    </header>
    <div className="flex min-h-0 flex-1 flex-col gap-2 px-2 pb-2 md:flex-row">
      {problem !== 'unavailable' && <nav aria-label={t('sample')} className="flex shrink-0 gap-1 overflow-auto px-1 md:w-48 md:flex-col lg:w-52">
        {sideLinks.map(({ view, icon: Icon, go }) =>
          <Button key={view} variant="ghost" className={navClass(page.view === view)} aria-current={page.view === view ? 'page' : undefined}
            onClick={() => { if (page.view !== view) go(); }}>
            <Icon className="size-4" />{t(`nav.${view}`)}
            {view === 'memory' && page.view !== view && !!state.actions.camp?.length &&
              <span className="ml-auto text-xs font-normal text-muted-foreground">{t('memory.pending')}</span>}
          </Button>)}
        <h2 className="mx-3 mb-1 mt-4 hidden border-t border-border/70 pt-4 text-xs text-muted-foreground md:block">{t('stories')}</h2>
        {state.stories.map(story => {
          const selected = page.view === 'chat' && page.story === story.id;
          return <Button key={story.id} variant="ghost" aria-current={selected ? 'true' : undefined}
            className={cn(navClass(false), 'gap-2 text-[13px] font-normal',
              selected ? 'font-medium text-accent-foreground' : 'text-muted-foreground')}
            onClick={() => { if (!selected) reader.goStory(story.id); }}>
            <span aria-hidden className={cn('size-1.5 shrink-0 rounded-full', selected && 'bg-primary')} />
            {story.short}
          </Button>;
        })}
        <p className="mt-auto hidden px-3 py-4 text-xs leading-5 text-muted-foreground md:block">{t('companion')}</p>
      </nav>}
      <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-xl border border-border/70 bg-[hsl(var(--chat-surface))]">
        {problem && <div role="alert" className="flex items-center justify-between gap-2 px-6 py-3 text-sm">
          {t(`change.${problem}`)}
          {problem === 'unavailable' && <Button size="sm" onClick={restart}>{t('restart')}</Button>}
        </div>}
        {effect && !(effect.id === 'camp' && page.view === 'memory') && <div role="status" className="flex items-center justify-between gap-2 bg-muted/50 px-6 py-2 text-sm">
          {t(`feedback.${effect.id}.${effect.decision}`)}<Button size="icon-sm" variant="ghost" aria-label={t('close')} onClick={dismissEffect}><X className="size-4" /></Button>
        </div>}
        {problem !== 'unavailable' && <div key={page.view === 'chat' ? page.story : page.view} className="flex min-h-0 flex-1 flex-col overflow-hidden">{content()}</div>}
      </main>
    </div>
    {selection && problem !== 'unavailable' && <OriginalsSheet {...reader} selection={selection} open={sheetOpen} onClose={() => setSheetOpen(false)} />}
    <ConfirmDialog open={!!confirming} title={confirming === 'exit' ? exitTitle : t('resetTitle')}
      description={t('resetDescription')} confirmLabel={confirming === 'exit' ? exitLabel : t('reset')}
      onCancel={() => setConfirming(undefined)} onConfirm={() => {
        setConfirming(undefined);
        if (confirming === 'exit') exit();
        else actions.reset();
      }} />
  </div>;
}

function navClass(active: boolean) {
  return cn('shrink-0 justify-start gap-3 rounded-lg px-3', active &&
    'bg-[hsl(var(--sidebar-active))] text-[hsl(var(--sidebar-active-foreground))] hover:bg-[hsl(var(--sidebar-active))]');
}
