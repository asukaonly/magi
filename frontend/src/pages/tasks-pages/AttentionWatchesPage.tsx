import { PERSONAL_TASKS_RESOURCE } from '@/constants/task-resources';
import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { attentionWatchesApi, type AttentionWatch, type WatchFields, type WatchMutation } from '@/api/modules/attentionWatches';
import { personalTasksApi } from '@/api/modules/personalTasks';
import { Ellipsis } from 'lucide-react';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { Checkbox } from '@/components/ui/checkbox';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { DiscardChangesDialog, useDiscardGuard } from '@/components/ui/discard-changes-dialog';
import { useTaskContentKey } from './useTaskContentKey';
import { Button } from '@/components/ui/button';
import { TaskInstantField } from './components/TaskInstantField';
import { taskInstant, unresolvedInstant } from './utils/taskInstant';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { getRuntimeGeneration } from '@/runtime/config';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';
import { asEventHandler } from '@/utils/as-event-handler';
import { TasksPageFrame } from './TasksPageFrame';
import { cn } from '@/lib/utils';

const watchStatusToneClass = (status: string): string => {
  switch (status) {
    case 'matched':
      return 'status-success';
    case 'active':
      return 'status-info';
    case 'paused':
    case 'withdrawn':
      return 'status-warning';
    default:
      return 'bg-muted text-muted-foreground';
  }
};

const emptyFields = (): WatchFields => ({ title: '', condition: '', sources: [], expires_at: null, item_id: null });
type Editor = { watch: AttentionWatch | null; fields: WatchFields };

export const AttentionWatchesPage = () => {
  const scope = useTaskContentKey();
  return <AttentionWatchesView key={scope} scope={scope} />;
};

function AttentionWatchesView({ scope }: { scope: string }) {
  const { t } = useTranslation('app');
  const [params, setParams] = useSearchParams();
  const selected = params.get('watch');
  const linkedItem = params.get('item');
  const [offset, setOffset] = useState(0);
  const [editor, setEditor] = useState<Editor | null>(null);
  const [deleting, setDeleting] = useState<AttentionWatch | null>(null);
  const deleteTrigger = useRef<HTMLButtonElement | null>(null);
  const createTrigger = useRef<HTMLButtonElement>(null);
  const [pending, setPending] = useState(false);
  const operationIds = useRef(new Map<string, string>());
  const generation = getRuntimeGeneration();
  const own = useRequestOwner(scope);
  const client = useQueryClient();
  const page = useQuery({ queryKey: ['attention-watches', scope, offset],
    queryFn: ({ signal }) => attentionWatchesApi.list(offset, signal) });
  const detail = useQuery({ queryKey: ['attention-watch', scope, selected], enabled: Boolean(selected),
    queryFn: ({ signal }) => attentionWatchesApi.get(selected ?? '', signal) });
  const refresh = async () => { await Promise.all([
    client.invalidateQueries({ queryKey: ['attention-watches', scope] }),
    client.invalidateQueries({ queryKey: ['attention-watch', scope] }),
  ]); };
  useCenterRefresh(refresh, [PERSONAL_TASKS_RESOURCE, 'memory', 'notifications']);
  const linkedLoadError = t('attentionWatches.loadFailed');
  useEffect(() => {
    if (!linkedItem) return;
    const controller = new AbortController();
    void personalTasksApi.get(linkedItem, controller.signal).then(({ item }) => {
      if (!controller.signal.aborted) {
        setEditor(existing => existing ?? { watch: null, fields: { ...emptyFields(), title: item.title, item_id: item.id } });
      }
    }).catch(() => { if (!controller.signal.aborted) toast.error(linkedLoadError); });
    return () => controller.abort();
  }, [linkedItem, linkedLoadError]);

  const mutate = async (command: Omit<WatchMutation, 'request_id'>) => {
    if (pending) return;
    const current = own('mutation');
    const key = JSON.stringify(command);
    const requestId = operationIds.current.get(key) ?? crypto.randomUUID();
    operationIds.current.set(key, requestId);
    setPending(true);
    let deleted = false;
    try {
      const result = await attentionWatchesApi.mutate({ ...command, request_id: requestId });
      if (!current() || generation !== getRuntimeGeneration()) return;
      operationIds.current.delete(key);
      setEditor(null);
      deleted = command.action === 'delete';
      await setParams(result.watch ? { watch: result.watch.id } : {});
      await refresh();
    } catch {
      if (current()) { toast.error(t('attentionWatches.actionFailed')); await refresh(); }
    } finally {
      if (current()) {
        setPending(false);
        // Close when the refreshed list and its focus targets are enabled again.
        if (deleted) {
          deleteTrigger.current = null;
          setDeleting(null);
        }
      }
    }
  };
  const confirmDelete = (watch: AttentionWatch, trigger: HTMLButtonElement | null) => {
    deleteTrigger.current = trigger;
    setDeleting(watch);
  };
  const act = (watch: AttentionWatch, action: WatchMutation['action']) => mutate({ action, watch_id: watch.id, expected_version: watch.version });
  const items = page.isError ? [] : page.data?.items ?? [];
  const selectedExtra = !detail.isError && detail.data && !items.some((item) => item.id === detail.data.id) ? detail.data : null;
  return <TasksPageFrame onRefresh={asEventHandler(refresh)} refreshing={page.isFetching}
    loadError={page.isError || detail.isError ? t('attentionWatches.loadFailed') : null}
    actions={<Button ref={createTrigger} disabled={pending} onClick={() => setEditor({ watch: null, fields: emptyFields() })}>{t('attentionWatches.create')}</Button>}>
    <div className="mx-auto max-w-4xl space-y-4">
      <p className="text-sm leading-6 text-muted-foreground">{t('attentionWatches.scope')}</p>
      <details className="text-xs leading-5 text-muted-foreground"><summary className="cursor-pointer">{t('attentionWatches.limits')}</summary><p className="mt-2">{t('attentionWatches.budget')}</p></details>
      {page.isPending ? <p role="status">{t('attentionWatches.loading')}</p> : null}
      {!page.isError && page.data && !items.length && !selectedExtra ? <p className="py-10 text-center text-muted-foreground">{t('attentionWatches.empty')}</p> : null}
      {selectedExtra ? <WatchCard watch={selectedExtra} selected pending={pending} onAction={act} onEdit={(watch) => setEditor({ watch, fields: watch })} onDelete={confirmDelete} onChanged={refresh} /> : null}
      {items.map((watch) => <WatchCard key={watch.id} watch={watch} selected={watch.id === selected} pending={pending}
        onAction={act} onEdit={(item) => setEditor({ watch: item, fields: item })} onDelete={confirmDelete} onChanged={refresh} />)}
      {offset > 0 || page.data?.next_offset != null ? <div className="flex gap-2"><Button variant="ghost" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 50))}>{t('attentionWatches.previous')}</Button>
        <Button variant="ghost" disabled={page.data?.next_offset == null} onClick={() => setOffset(page.data?.next_offset ?? offset)}>{t('attentionWatches.next')}</Button></div> : null}
    </div>
    {editor ? <WatchEditor key={editor.watch?.id ?? editor.fields.item_id ?? 'create'} editor={editor} sources={page.data?.sources ?? []} pending={pending}
      onClose={() => { if (!pending) { setEditor(null); if (linkedItem) void setParams({}); } }}
      onSave={(fields) => mutate({ action: editor.watch ? 'update' : 'create', watch_id: editor.watch?.id, expected_version: editor.watch?.version ?? 0, fields })} /> : null}
    <ConfirmDialog
      open={deleting !== null}
      title={t('attentionWatches.delete')}
      description={t('attentionWatches.deleteConfirm', { title: deleting?.title ?? '' })}
      confirmLabel={t('attentionWatches.delete')}
      busy={pending}
      destructive
      onCancel={() => setDeleting(null)}
      onConfirm={asEventHandler(async () => { if (deleting) await act(deleting, 'delete'); })}
      onCloseAutoFocus={event => {
        event.preventDefault();
        const trigger = deleteTrigger.current;
        (trigger?.isConnected ? trigger : createTrigger.current)?.focus({ preventScroll: true });
      }}
    />
  </TasksPageFrame>;
}

function activeNotice(watch: AttentionWatch) {
  const status = watch.check_status;
  if (status === 'invalidated' || status === 'failed' || status === 'deferred' || status === 'source_unavailable' || status === 'needs_review') {
    return status;
  }
  return status === 'checking' ? 'checking' : watch.has_backlog ? 'backlog' : null;
}

function WatchCard({ watch, selected, pending, onAction, onEdit, onDelete, onChanged }: {
  watch: AttentionWatch; selected: boolean; pending: boolean;
  onAction: (watch: AttentionWatch, action: WatchMutation['action']) => Promise<void>;
  onEdit: (watch: AttentionWatch) => void;
  onDelete: (watch: AttentionWatch, trigger: HTMLButtonElement | null) => void;
  onChanged: () => Promise<void>;
}) {
  const { t, i18n } = useTranslation('app');
  const menuTrigger = useRef<HTMLButtonElement>(null);
  const navigate = useAppNavigate();
  const formatTime = (value: number) => new Date(value * 1000).toLocaleString(i18n.language);
  const notice = watch.status === 'matched' && watch.check_status === 'invalidated'
    ? 'withdrawn'
    : watch.status === 'active' ? activeNotice(watch) : null;
  const status = watch.status === 'matched' && watch.check_status === 'invalidated' ? 'withdrawn' : watch.status;
  return <article className={cn('space-y-3 rounded-xl border bg-card p-4', selected ? 'border-primary/70' : 'border-border/65')}>
    <div className="flex items-start justify-between gap-3">
      <h2 className="font-medium text-foreground">{watch.title}</h2>
      <span className={cn('shrink-0 rounded-sm px-1.5 py-0.5 text-[11px] font-medium', watchStatusToneClass(status))}>
        {t(`attentionWatches.statuses.${status}`)}
      </span>
    </div>
    <p className="whitespace-pre-wrap text-sm leading-6 text-foreground/90">{watch.condition}</p>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
      <span>{watch.sources.map((source) => getMemorySourceLabel(t, source)).join(' · ')}</span>
      <span aria-hidden="true" className="opacity-50">·</span>
      <span className="tabular-nums">
        {watch.last_checked_at ? t('attentionWatches.lastChecked', { time: formatTime(watch.last_checked_at) }) : t('attentionWatches.notChecked')}
        {watch.expires_at ? ` · ${t('attentionWatches.expires', { time: formatTime(watch.expires_at) })}` : ''}
      </span>
    </div>
    {notice ? <p role="status" className="text-xs text-muted-foreground">{t(`attentionWatches.checks.${notice}`)}</p> : null}
    {watch.result ? <div className="space-y-2.5 rounded-lg bg-muted/50 p-3.5">
      <p className="whitespace-pre-wrap text-sm leading-6 text-foreground">{watch.result.summary}</p>
      {watch.result.next_step ? <p className="text-sm text-muted-foreground">{watch.result.next_step}</p> : null}
      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        <MemoryEvidenceButton target={{ title: watch.title, eventIds: watch.result.citations.map((citation) => citation.event_id) }} onChanged={asEventHandler(onChanged)} />
        <Button size="sm" variant="outline" onClick={() => navigate('/chat', { state: { suggestedDraft: t('attentionWatches.discussPrompt', { title: watch.title, result: watch.result?.summary }) } })}>{t('attentionWatches.discuss')}</Button>
      </div>
    </div> : null}
    <div className="flex flex-wrap items-center justify-end gap-1 border-t border-border/45 pt-3">
      <Button size="sm" variant="outline" disabled={pending} onClick={asEventHandler(() => onAction(watch, watch.status === 'active' ? 'pause' : 'resume'))}>{t(watch.status === 'active' ? 'attentionWatches.pause' : 'attentionWatches.resume')}</Button>
      <Button size="sm" variant="ghost" disabled={pending} onClick={() => onEdit(watch)}>{t('attentionWatches.edit')}</Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button ref={menuTrigger} size="icon" variant="ghost" className="h-8 w-8" disabled={pending} aria-label={t('attentionWatches.moreActions', { title: watch.title })}><Ellipsis size={15} /></Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          {(watch.status === 'active' || watch.status === 'paused') &&
            <DropdownMenuItem onSelect={asEventHandler(() => onAction(watch, 'stop'))}>{t('attentionWatches.stop')}</DropdownMenuItem>}
          <DropdownMenuItem className="text-destructive" onSelect={() => onDelete(watch, menuTrigger.current)}>{t('attentionWatches.delete')}</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  </article>;
}

function WatchEditor({ editor, sources, pending, onClose, onSave }: { editor: Editor; sources: string[]; pending: boolean; onClose: () => void; onSave: (fields: WatchFields) => Promise<void> }) {
  const { t } = useTranslation('app');
  const [fields, setFields] = useState<WatchFields>(() => ({ title: editor.fields.title, condition: editor.fields.condition,
    sources: editor.fields.sources, expires_at: editor.fields.expires_at, item_id: editor.fields.item_id }));
  const [initialExpiry] = useState(() => taskInstant(fields.expires_at));
  const [expiry, setExpiry] = useState(initialExpiry);
  const expiryValid = !unresolvedInstant(expiry) && (expiry.seconds === null || expiry.seconds * 1000 > Date.now());
  const missingSource = fields.sources.some((source) => !sources.includes(source));
  const valid = fields.title.trim() && fields.condition.trim() && fields.sources.length > 0 && !missingSource && expiryValid;
  const initial = editor.fields;
  const guard = useDiscardGuard({
    dirty: fields.title !== initial.title || fields.condition !== initial.condition || expiry !== initialExpiry
      || fields.sources.length !== initial.sources.length || fields.sources.some(source => !initial.sources.includes(source)),
    busy: pending,
  });
  const requestClose = () => guard.request(onClose);
  return (
    <Dialog open onOpenChange={(open) => { if (!open) requestClose(); }}>
      <DialogContent dismissLocked={pending} className="flex max-h-[90dvh] w-[calc(100%-2rem)] max-w-xl flex-col overflow-hidden">
        <DialogHeader className="shrink-0 pr-16">
          <DialogTitle>{t(editor.watch ? 'attentionWatches.edit' : 'attentionWatches.create')}</DialogTitle>
          <DialogDescription>{t('attentionWatches.editorHint')}</DialogDescription>
        </DialogHeader>
        <form className="flex min-h-0 flex-col" onSubmit={asEventHandler(async (event) => {
          event.preventDefault();
          if (valid && !pending) {
            await onSave({ ...fields, expires_at: expiry.seconds });
          }
        })}>
          <div className="min-h-0 space-y-5 overflow-y-auto px-6 pb-5 pt-2">
            <label className="grid gap-2 text-sm font-medium">
              {t('attentionWatches.fields.title')}
              <Input disabled={pending} required maxLength={200} value={fields.title} placeholder={t('attentionWatches.titleExample')}
                onChange={(event) => setFields({ ...fields, title: event.target.value })} />
            </label>
            <label className="grid gap-2 text-sm font-medium">
              {t('attentionWatches.fields.condition')}
              <Textarea disabled={pending} required maxLength={1500} value={fields.condition} placeholder={t('attentionWatches.conditionExample')}
                onChange={(event) => setFields({ ...fields, condition: event.target.value })} />
            </label>
            <fieldset className="min-w-0">
              <legend className="mb-2 text-sm font-medium">{t('attentionWatches.fields.sources')}</legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {[...new Set([...sources, ...fields.sources])].map((source) => (
                  <label key={source} className="flex min-w-0 cursor-pointer items-center gap-2.5 rounded-md border border-border/70 px-3 py-2 text-sm hover:bg-muted/40 has-checked:border-primary has-checked:bg-primary/5">
                    <Checkbox disabled={pending} checked={fields.sources.includes(source)}
                      onChange={(event) => setFields({ ...fields, sources: event.target.checked
                        ? [...fields.sources, source] : fields.sources.filter((item) => item !== source) })} />
                    <span className="break-words">{getMemorySourceLabel(t, source)}</span>
                  </label>
                ))}
              </div>
              {missingSource ? <p role="alert" className="mt-2 text-sm text-destructive">{t('attentionWatches.sourceUnavailable')}</p> : null}
              {!sources.length ? <p className="text-sm text-muted-foreground">{t('attentionWatches.noSources')}</p> : null}
            </fieldset>
            <div className="grid gap-2 text-sm font-medium">
              {t('attentionWatches.fields.expires')}
              <TaskInstantField original={initialExpiry} label={t('attentionWatches.fields.expires')}
                value={expiry} disabled={pending} onChange={setExpiry} />
            </div>
            {!expiryValid && !unresolvedInstant(expiry) ? <p role="alert" className="text-sm text-destructive">{t('attentionWatches.invalidExpiry')}</p> : null}
            {fields.item_id ? <p className="text-xs text-muted-foreground">{t('attentionWatches.linked')}</p> : null}
            <details className="text-xs leading-5 text-muted-foreground">
              <summary className="cursor-pointer">{t('attentionWatches.limits')}</summary>
              <p className="mt-2">{t('attentionWatches.budget')}</p>
            </details>
          </div>
          <DialogFooter className="shrink-0">
            <Button type="button" variant="outline" disabled={pending} onClick={requestClose}>{t('common.cancel')}</Button>
            <Button type="submit" disabled={!valid || pending}>
              {pending ? t('common.saving') : t(editor.watch ? 'common.save' : 'attentionWatches.save')}
            </Button>
          </DialogFooter>
        </form>
        <DiscardChangesDialog {...guard.dialog} />
      </DialogContent>
    </Dialog>
  );
}
