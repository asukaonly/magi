import { useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Activity, ArrowLeft, ArrowRight, Brain, Ellipsis, LogOut, Map, MessageCircle, Play, RotateCcw } from 'lucide-react';
import { PreAppTitleBarContent } from '@/components/layout/PreAppWindowFrame';
import {
  RecentSessionRow, RecentSessions, SidebarButton, SidebarColumn, SidebarHeader, SidebarIdentity, SidebarNavigation,
} from '@/components/layout/SidebarElements';
import { ModuleTabs, SidebarToggle, moduleLinkClass } from '@/components/layout/TitleBarElements';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem,
} from '@/components/ui/dropdown-menu';
import { demoAvatar } from '@/runtime/demo/companion';
import type { DemoStory } from '@/runtime/demo/contracts';

type Section = 'chat' | 'timeline' | 'memory';

interface SidebarProps {
  section: Section;
  stories: DemoStory[];
  story?: string;
  pending: number;
  onSelect: (section: Section) => void;
  onStory: (story: string) => void;
}

export function DemoSidebar({ section, stories, story, pending, onSelect, onStory }: SidebarProps) {
  const { t } = useTranslation('demo');
  return <SidebarColumn>
    <SidebarHeader>
      <SidebarIdentity
        avatar={<img alt="" src={demoAvatar} className="size-9 shrink-0 rounded-full object-cover" />}
        name={t('cast.assistant')} subtitle={t('companion')} />
    </SidebarHeader>
    <SidebarNavigation label={t('sample')}>
      <SidebarButton label={t('nav.chat')} icon={<MessageCircle size={16} />} active={section === 'chat'}
        onClick={() => onSelect('chat')} />
      <SidebarButton label={t('nav.timeline')} icon={<Activity size={16} />} active={section === 'timeline'}
        onClick={() => onSelect('timeline')} />
      <SidebarButton label={t('nav.memory')} icon={<Brain size={16} />} active={section === 'memory'}
        onClick={() => onSelect('memory')} count={pending} />
    </SidebarNavigation>
    <RecentSessions title={t('stories')}>
      <div className="space-y-0.5">
        {stories.map(item => <RecentSessionRow key={item.id}
          active={story === item.id} displayLabel={item.short} onSelect={() => onStory(item.id)} />)}
      </div>
    </RecentSessions>
  </SidebarColumn>;
}

export function DemoTimelineNavigation({ experiences, onCalendar, onExperiences }: {
  experiences: boolean; onCalendar: () => void; onExperiences: () => void;
}) {
  const { t } = useTranslation('demo');
  return <ModuleTabs label={t('nav.timeline')}>
    <button type="button" className={moduleLinkClass(!experiences)} aria-current={experiences ? undefined : 'page'}
      onClick={onCalendar}>{t('byTime')}</button>
    <button type="button" className={moduleLinkClass(experiences)} aria-current={experiences ? 'page' : undefined}
      onClick={onExperiences}>{t('nav.experiences')}</button>
  </ModuleTabs>;
}

interface TitleBarProps {
  guideVisible?: boolean;
  onToggleGuide?: () => void;
  collapsed: boolean;
  onToggle?: () => void;
  onBack?: () => void;
  onExit: () => void;
  exitLabel: string;
  onReset?: () => void;
  replay?: (close: () => void) => ReactNode;
  onSetup?: () => void;
  children?: ReactNode;
}

export function DemoTitleBar({ collapsed, onToggle, onBack, onExit, exitLabel, onReset, onSetup,
  guideVisible, onToggleGuide, replay, children }: TitleBarProps) {
  const { t } = useTranslation('demo');
  const [dialog, setDialog] = useState<'reset' | 'replay'>();
  const menu = useRef<HTMLButtonElement>(null);
  function restoreMenu(event: Event) {
    event.preventDefault();
    menu.current?.focus({ preventScroll: true });
  }
  const close = () => setDialog(undefined);
  return <PreAppTitleBarContent>
    {onToggle && <SidebarToggle collapsed={collapsed} onToggle={onToggle} />}
    <div className="pointer-events-none flex min-w-0 flex-1 items-center gap-1 pr-1.5 [&_button]:pointer-events-auto [&_nav]:pointer-events-auto">
      <div className="flex min-w-fit flex-1 items-center gap-1">
        {onBack && <Button size="icon-sm" variant="ghost" title={t('previous')} aria-label={t('previous')} onClick={onBack}>
          <ArrowLeft className="size-4" />
        </Button>}
        {collapsed && <span className="truncate text-xs text-muted-foreground">{t('sample')}</span>}
      </div>
      {children}
      <div className="flex min-w-fit flex-1 items-center justify-end gap-1">
        {onToggle && <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button ref={menu} size="icon-sm" variant="ghost" title={t('more')} aria-label={t('more')} disabled={!onReset}>
              <Ellipsis className="size-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" onCloseAutoFocus={event => { if (dialog) event.preventDefault(); }}>
            {onToggleGuide && <DropdownMenuItem onSelect={onToggleGuide}>
              <Map className="size-3.5" />{t(guideVisible ? 'guide.hide' : 'guide.show')}
            </DropdownMenuItem>}
            {replay && <DropdownMenuItem onSelect={() => setDialog('replay')}>
              <Play className="size-3.5" />{t('intro.replay')}
            </DropdownMenuItem>}
            <DropdownMenuItem onSelect={() => setDialog('reset')} disabled={!onReset}><RotateCcw className="size-3.5" />{t('reset')}</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>}
        <Button size="xs" variant={onSetup ? 'ghost' : 'outline'} title={exitLabel} aria-label={exitLabel} onClick={onExit}>
          <LogOut className="size-3.5" /><span className="hidden md:block">{exitLabel}</span>
        </Button>
        {onSetup && <Button size="xs" variant="outline" onClick={onSetup}>
          {t('setup')}<ArrowRight className="size-3.5" />
        </Button>}
      </div>
    </div>
    {replay && <Dialog open={dialog === 'replay'} onOpenChange={open => { if (!open) close(); }}>
      <DialogContent aria-describedby={undefined} onCloseAutoFocus={restoreMenu}
        className="flex h-[min(760px,calc(100dvh-5rem))] w-[calc(100vw-3rem)] max-w-[1080px] flex-col overflow-hidden bg-[hsl(var(--chat-surface))] pt-7">
        <DialogTitle className="sr-only">{t('intro.replay')}</DialogTitle>
        {replay(close)}
      </DialogContent>
    </Dialog>}
    <ConfirmDialog open={dialog === 'reset'} title={t('resetTitle')} description={t('resetDescription')} confirmLabel={t('reset')}
      onCloseAutoFocus={restoreMenu} onCancel={close}
      onConfirm={() => { close(); onReset?.(); }} />
  </PreAppTitleBarContent>;
}
