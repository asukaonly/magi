import { Check, ChevronDown, FolderOpen, RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useChatWorkspaceContext } from '@/stores/chat-workspace-context';

const MANAGED_DEFAULT_WORKSPACE_PATTERN = /(?:^~|[\\/])\.magi[\\/]chat-workspace[\\/]*$/i;

export const getCompactWorkspaceLabel = (workspacePath: string | null | undefined): string | null => {
  const trimmed = String(workspacePath || '').trim();
  if (!trimmed || MANAGED_DEFAULT_WORKSPACE_PATTERN.test(trimmed)) {
    return null;
  }
  const normalized = trimmed.replace(/[\\/]+$/, '');
  const segments = normalized.split(/[\\/]/).filter(Boolean);
  return segments[segments.length - 1] || trimmed;
};

/**
 * Workspace selector. Lives in the AppTitleBar right slot when on the
 * chat route. Reads everything from ChatWorkspaceContext so we don't
 * duplicate the underlying API fetch.
 */
export const ChatWorkspacePicker = () => {
  const { t } = useTranslation('app');
  const ctx = useChatWorkspaceContext();
  if (!ctx) {
    return null;
  }
  const {
    workspaceDisplayPath,
    currentWorkspacePath,
    recentWorkspaces,
    hasSessionWorkspaceOverride,
    updatingWorkspace,
    onChangeWorkspace,
    onSelectWorkspace,
    onClearWorkspace,
  } = ctx;

  const normalizedCurrent = String(currentWorkspacePath || '').trim();
  const compactLabel = getCompactWorkspaceLabel(currentWorkspacePath);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          data-testid="chat-workspace-trigger"
          disabled={updatingWorkspace}
          aria-label={t('chat.workspace.recentMenu')}
          title={workspaceDisplayPath}
          className={cn(
            'group flex h-7 min-w-0 items-center rounded-md text-[12px] text-muted-foreground transition-colors hover:bg-[hsl(var(--sidebar-hover)/0.62)] hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/20 data-[state=open]:bg-[hsl(var(--sidebar-active)/0.58)] data-[state=open]:text-foreground disabled:pointer-events-none disabled:opacity-60',
            compactLabel ? 'max-w-[min(28vw,16rem)] gap-1.5 px-2' : 'w-7 justify-center px-0',
          )}
        >
          <FolderOpen className="h-3.5 w-3.5 shrink-0 opacity-75 transition-opacity group-hover:opacity-100" />
          {compactLabel ? (
            <>
              <span
                data-testid="chat-workspace-path"
                aria-label={t('chat.workspace.label')}
                className="min-w-0 flex-1 truncate font-medium tracking-normal"
                title={workspaceDisplayPath}
              >
                {compactLabel}
              </span>
              <ChevronDown className="h-3 w-3 shrink-0 opacity-55 transition-transform group-data-[state=open]:rotate-180" />
            </>
          ) : null}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        className="w-[min(28rem,80vw)] rounded-2xl border-[hsl(var(--app-chrome-divider)/0.5)] bg-[hsl(var(--app-chrome-elevated)/0.98)] p-2 shadow-[0_18px_50px_hsl(var(--shadow-color)/0.12)] backdrop-blur-sm"
      >
        <div className="px-2 py-1 text-xs font-medium text-muted-foreground">
          {t('chat.workspace.recentTitle')}
        </div>
        <DropdownMenuItem onSelect={onChangeWorkspace} className="rounded-xl px-3 py-2.5">
          <FolderOpen className="h-4 w-4" />
          {t('settings.actions.chooseDirectory')}
        </DropdownMenuItem>
        {hasSessionWorkspaceOverride && (
          <DropdownMenuItem onSelect={onClearWorkspace} className="rounded-xl px-3 py-2.5">
            <RotateCcw className="h-4 w-4" />
            {t('settings.actions.restoreDefaultDirectory')}
          </DropdownMenuItem>
        )}
        <DropdownMenuSeparator className="bg-border/60" />
        {recentWorkspaces.length > 0 ? (
          recentWorkspaces.map((workspacePath) => {
            const isCurrent = normalizedCurrent.length > 0 && workspacePath === normalizedCurrent;
            return (
              <DropdownMenuItem
                key={workspacePath}
                onSelect={() => onSelectWorkspace(workspacePath)}
                className="rounded-xl px-3 py-2.5 pr-3"
              >
                <Check className={`h-4 w-4 ${isCurrent ? 'opacity-100' : 'opacity-0'}`} />
                <span className="min-w-0 flex-1 truncate" title={workspacePath}>
                  {workspacePath}
                </span>
              </DropdownMenuItem>
            );
          })
        ) : (
          <div className="px-2 py-1.5 text-sm text-muted-foreground">
            {t('chat.workspace.noRecentDirectories')}
          </div>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
};
