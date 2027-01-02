import { PERSONAL_TASKS_RESOURCE } from '@/constants/task-resources';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { createPageSnapshots, usePageSnapshot } from '@/hooks/usePageSnapshot';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import { Check, ChevronDown, ChevronRight, Folder, MessageCircle, Plus, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { personalTasksApi, type PersonalItem, type PersonalItemPage, type PersonalItemDetail, type PersonalTaskStatus, type PersonalTaskMutation } from '@/api/modules/personalTasks';
import { messagesApi } from '@/api/modules/messages';
import { DEFAULT_USER_ID } from '@/constants';
import { useConversationStore } from '@/stores/conversation-store';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { getRuntimeGeneration } from '@/runtime/config';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { Button } from '@/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { Textarea } from '@/components/ui/textarea';
import { MarkdownBlock } from '@/components/ui/markdown-block';
import { TaskDetailSheet } from './components/TaskDetailSheet';
import { SheetBody, SheetHeader, SheetTitle, SheetDescription } from '@/components/ui/sheet';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { DiscardChangesDialog, useDiscardGuard } from '@/components/ui/discard-changes-dialog';
import { useTaskContentKey } from './useTaskContentKey';
import { TasksPageFrame } from './TasksPageFrame';
import { PersonalTaskEditor } from './components/PersonalTaskEditor';
import { PersonalTaskReview } from './components/PersonalTaskReview';

const primaryViews = ['next', 'inbox', 'projects', 'review'];
const moreViews = ['waiting', 'someday', 'all', 'completed', 'cancelled'];

const pageCache = createPageSnapshots<PersonalItemPage | null>(null);

function isDetailUnavailable(error: unknown) {
  return typeof error === 'object' && error !== null && 'status' in error &&
    (error.status === 401 || error.status === 403 || error.status === 404 || error.status === 410);
}

export const PersonalTasksPage = () => <PersonalTasksView key={useTaskContentKey()} />;

const PersonalTasksView = () => {
  const {t, i18n} = useTranslation('app');
  const navigate = useAppNavigate();
  const [params, setParams] = useSearchParams();
  const selected = params.get('item');
  const [view, setView] = useState<string>('next');
  const [typedSearch, setTypedSearch] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const scope = JSON.stringify([view, search, offset, i18n.language]);
  const [page, setPage] = usePageSnapshot(pageCache, scope);
  const [detail, setDetail] = useState<PersonalItemDetail | null>(null);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(!page);
  const [error, setError] = useState(false);
  const [detailRetry, setDetailRetry] = useState(0);
  const [failedDetail, setFailedDetail] = useState<{ itemId: string; retrying: boolean } | null>(null);
  const detailError = failedDetail?.itemId === selected ? failedDetail : null;
  const [editor, setEditor] = useState<{item: PersonalItem | null; parentId?: string} | null>(null);
  const [deleting, setDeleting] = useState<PersonalItem | null>(null);
  const deleteTrigger = useRef<HTMLButtonElement | null>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState<{ itemId: string; text: string } | null>(null);
  const note = draft?.itemId === selected ? draft.text : '';
  useEffect(() => {
    setDraft(previous => previous?.itemId === selected ? previous : null);
  }, [selected]);
  const [pending, setPending] = useState(false);
  const [historyPending, setHistoryPending] = useState(false);
  const progressGuard = useDiscardGuard({ dirty: Boolean(note.trim()), busy: pending, scope: selected ?? '' });
  const ownRequest = useRequestOwner(String(getRuntimeGeneration()));
  const operationIds = useRef(new Map<string, string>());
  const conversationIds = useRef(new Map<string, {create: string; turn: string}>());
  const selection = useRef(selected);
  selection.current = selected;
  const [projectRevision, setProjectRevision] = useState(0);
  const refresh = useCallback(() => {
    setRevision(n => n + 1);
    setProjectRevision(n => n + 1);
  }, []);
  useEffect(() => {
    if (typedSearch === search) return;
    const timer = window.setTimeout(() => { setSearch(typedSearch); setOffset(0); }, 200);
    return () => window.clearTimeout(timer);
  }, [typedSearch, search]);
  const select = (id: string | null) => {
    if (id !== selected) void setParams(id ? {item: id} : {});
  };
  const formatTime = (value: string) => value.length === 10 ? value : new Date(value).toLocaleString(i18n.language);
  const mutate = async (command: Omit<PersonalTaskMutation, 'request_id'>) => {
    const key = JSON.stringify(command);
    const id = operationIds.current.get(key) ?? crypto.randomUUID();
    operationIds.current.set(key, id);
    const result = await personalTasksApi.mutate({...command, request_id: id});
    operationIds.current.delete(key);
    if (result.reminders_pending) toast.warning(t('personalTasks.reminderPending'));
    return result;
  };

  useEffect(() => {
    const controller = new AbortController();
    setLoading(!pageCache.cache.get(scope));
    void personalTasksApi.list({view, search, offset}, controller.signal).then((result) => {
      if (!controller.signal.aborted) { setPage(result); setError(false); }
    }).catch(() => { if (!controller.signal.aborted) setError(true); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [view, search, offset, revision, scope, setPage]);

  useEffect(() => {
    setDetail(previous => previous?.item.id === selected ? previous : null);
    setFailedDetail(previous => previous?.itemId === selected ? {itemId: selected, retrying: true} : null);
    if (!selected) return;
    const controller = new AbortController();
    void personalTasksApi.get(selected, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setDetail(result);
      setFailedDetail(null);
    }).catch((cause: unknown) => {
      if (controller.signal.aborted) return;
      if (isDetailUnavailable(cause)) {
        setDetail(null);
        setDraft(null);
      }
      setFailedDetail({itemId: selected, retrying: false});
    });
    return () => controller.abort();
  }, [selected, revision, detailRetry]);

  useCenterRefresh(refresh, view === 'review' ? [PERSONAL_TASKS_RESOURCE, 'memory', 'notifications'] : [PERSONAL_TASKS_RESOURCE]);

  const updateItem = async (item: PersonalItem, status?: PersonalTaskStatus, progress?: string) => {
    if (pending) return;
    const generation = getRuntimeGeneration();
    const currentRequest = ownRequest('mutation');
    setPending(true);
    try {
      const result = await mutate({action: progress ? 'progress' : 'update',
        item_id: item.id, expected_version: item.version, fields: {status: status ?? item.status}, note: progress});
      if (!currentRequest() || generation !== getRuntimeGeneration()) return;
      const updated = result.item;
      if (updated) setDetail((previous) => previous?.item.id === updated.id ? {...previous, item: updated} : previous);
      if (progress && selection.current === item.id) setDraft(previous => previous === draft ? null : previous);
      refresh();
    } catch { if (currentRequest() && generation === getRuntimeGeneration()) toast.error(t('personalTasks.changeFailed')); }
    finally { if (currentRequest()) setPending(false); }
  };

  const confirmDelete = (item: PersonalItem, trigger: HTMLButtonElement) => {
    deleteTrigger.current = trigger;
    setDeleting(item);
  };

  const remove = async () => {
    if (!deleting || pending) return;
    const generation = getRuntimeGeneration();
    const currentRequest = ownRequest('mutation');
    setPending(true);
    try {
      const result = await mutate({action: 'delete', item_id: deleting.id,
        expected_version: deleting.version, cascade: deleting.kind === 'project'});
      if (!currentRequest() || generation !== getRuntimeGeneration()) return;
      deleteTrigger.current = null;
      setDeleting(null);
      if (selection.current && result.deleted_ids.includes(selection.current)) select(null);
      refresh();
    } catch { if (currentRequest() && generation === getRuntimeGeneration()) toast.error(t('personalTasks.deleteFailed')); }
    finally { if (currentRequest()) setPending(false); }
  };

  const continueItem = async (item?: PersonalItem) => {
    if (pending) return;
    const generation = getRuntimeGeneration();
    const currentRequest = ownRequest('mutation');
    setPending(true);
    try {
      const key = item?.id ?? 'review';
      const ids = conversationIds.current.get(key) ?? {create: crypto.randomUUID(), turn: crypto.randomUUID()};
      conversationIds.current.set(key, ids);
      const created = await messagesApi.createNewSession(DEFAULT_USER_ID, ids.create);
      if (!created.success || !created.session_id) throw new Error('Conversation creation failed');
      const session = await messagesApi.getSession(DEFAULT_USER_ID, created.session_id);
      if (!currentRequest() || generation !== getRuntimeGeneration()) return;
      const sent = await messagesApi.sendMessage({session_id: session.session_id, user_id: DEFAULT_USER_ID,
        client_turn_id: ids.turn, personal_task_id: item?.id,
        message: item ? t('personalTasks.continuePrompt', {title: item.title}) : t('personalTasks.reviewPrompt')});
      if (!sent.success) throw new Error('Conversation turn was not accepted');
      if (!currentRequest() || generation !== getRuntimeGeneration()) return;
      useConversationStore.getState().upsertSession(session);
      useConversationStore.getState().setCurrentSessionId(session.session_id);
      navigate('/');
    } catch { if (currentRequest() && generation === getRuntimeGeneration()) toast.error(t('personalTasks.continueFailed')); }
    finally { if (currentRequest()) setPending(false); }
  };

  const openConversation = async (sessionId: string) => {
    if (pending) return;
    const currentRequest = ownRequest('source');
    setPending(true);
    const generation = getRuntimeGeneration();
    try {
      const session = await messagesApi.getSession(DEFAULT_USER_ID, sessionId);
      if (!currentRequest() || generation !== getRuntimeGeneration()) return;
      useConversationStore.getState().upsertSession(session);
      useConversationStore.getState().setCurrentSessionId(session.session_id);
      navigate('/');
    } catch { if (currentRequest()) toast.error(t('personalTasks.sourceUnavailable')); }
    finally { if (currentRequest()) setPending(false); }
  };

  const loadHistory = async () => {
    if (!detail || detail.next_history_offset === null || historyPending) return;
    const currentRequest = ownRequest('history');
    const generation = getRuntimeGeneration();
    setHistoryPending(true);
    try {
      const result = await personalTasksApi.get(detail.item.id, undefined, detail.next_history_offset);
      if (!currentRequest() || generation !== getRuntimeGeneration() || selection.current !== result.item.id) return;
      if (result.item.version !== detail.item.version) { refresh(); return; }
      setDetail((previous) => previous?.item.id === result.item.id && previous.item.version === result.item.version
        ? {...result, changes: [...previous.changes, ...result.changes]} : previous);
    } catch { if (currentRequest()) toast.error(t('personalTasks.loadFailed')); }
    finally { if (currentRequest()) setHistoryPending(false); }
  };

  const selectView = (next: string) => {
    setView(next);
    setOffset(0);
  };

  const moreViewSelected = moreViews.includes(view);
  const current = detail?.item.id === selected ? detail : null;
  return <TasksPageFrame onRefresh={refresh} refreshing={loading} loadError={error ? t('personalTasks.loadFailed') : null} actions={
    <Button onClick={event => { event.currentTarget.focus(); setEditor({item: null}); }}><Plus className="mr-1 h-4 w-4" />{t('personalTasks.create')}</Button>
  } toolbar={<div className="flex min-w-0 flex-1 flex-wrap items-center gap-1">
    {primaryViews.map((value) => <Button key={value} size="sm" aria-pressed={view === value}
      variant={view === value ? 'secondary' : 'ghost'} onClick={() => selectView(value)}>
      {t(`personalTasks.views.${value}`)}
      {page?.counts[value] ? <span className="text-xs tabular-nums text-muted-foreground">{page.counts[value]}</span> : null}
    </Button>)}
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant={moreViewSelected ? 'secondary' : 'ghost'}>
          {t(moreViewSelected ? `personalTasks.views.${view}` : 'personalTasks.moreViews')}
          <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" aria-label={t('personalTasks.moreViews')}>
        <DropdownMenuRadioGroup value={view} onValueChange={selectView}>
          {moreViews.map((value) => (
            <DropdownMenuRadioItem key={value} value={value}>
              {t(`personalTasks.views.${value}`)}
              {page?.counts[value] ? <span className="ml-auto text-xs tabular-nums text-muted-foreground">{page.counts[value]}</span> : null}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
    <Input ref={searchInput} className="ml-auto h-8 w-36" aria-label={t('personalTasks.search')}
      placeholder={t('personalTasks.searchPlaceholder')} value={typedSearch} onChange={event => setTypedSearch(event.target.value)} />
  </div>}>
    <div className="mx-auto max-w-4xl space-y-4">
      <h1 className="sr-only">{t('personalTasks.heading')}</h1>
      {view === 'inbox' ? <p className="rounded-lg bg-muted/50 p-3 text-sm text-muted-foreground">{t('personalTasks.inboxHint')}</p> : null}
      {view === 'review' && !typedSearch && !search && offset === 0 ? <>
        <div className="flex items-center justify-between gap-3">
          <h2 className="font-semibold">{t('personalTasks.brief.title')}</h2>
          <Button size="sm" disabled={pending} onClick={() => { void continueItem(); }}>{t('personalTasks.review')}</Button>
        </div>
        <PersonalTaskReview key={revision} disabled={pending} onSelect={select} onView={selectView} onRetry={refresh} />
        <h2 className="pt-2 text-sm font-medium text-muted-foreground">{t('personalTasks.brief.open')}</h2>
      </> : null}
      {loading && !page ? <p role="status">{t('personalTasks.loading')}</p> : null}
      {page?.items.length === 0 && !error ? <div className="rounded-xl border border-dashed p-12 text-center text-muted-foreground">{t('personalTasks.empty')}</div> : null}
      <ul className="divide-y divide-border/55">
        {page?.items.map((item) => <li key={item.id} className="group flex items-start gap-3 rounded-lg px-3.5 py-2.5 transition-colors hover:bg-muted/60 focus-within:bg-muted/60" data-testid="personal-task-row">
          <button type="button" aria-label={t(item.status === 'completed' ? 'personalTasks.reopenItem' : 'personalTasks.completeItem', {title: item.title})}
            disabled={pending} onClick={() => { void updateItem(item, item.status === 'completed' ? 'active' : 'completed'); }}
            className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-input transition-colors hover:border-primary hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring motion-safe:active:scale-95 dark:border-muted-foreground/75">
            {item.status === 'completed' ? <Check className="h-4 w-4" /> : item.kind === 'project' ? <Folder className="h-3 w-3" /> : null}
          </button>
          <button type="button" className="min-w-0 flex-1 self-stretch rounded-sm text-left focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring" onClick={() => select(item.id)}>
            <span className={`block font-medium ${item.status === 'completed' ? 'text-muted-foreground line-through' : ''}`}>{item.title}</span>
            <span className="mt-1 flex flex-wrap gap-3 text-xs text-muted-foreground">
              <span>{t(`personalTasks.statuses.${item.status}`)}</span>
              {item.origin === 'source' ? <span>{t('personalTasks.sourceSuggestion')}</span> : null}
              {item.due ? <span>{t('personalTasks.due')}: {formatTime(item.due)}</span> : null}
              {item.remind_at && item.reminder_synced_revision !== item.reminder_revision ? <span>{t('personalTasks.reminderPending')}</span> : null}
            </span>
          </button>
          <Button type="button" variant="ghost" size="icon" disabled={pending}
            aria-label={t('personalTasks.deleteItem', {title: item.title})}
            onClick={(event) => confirmDelete(item, event.currentTarget)}
            className="h-8 w-8 shrink-0 self-center text-muted-foreground transition-opacity hover:bg-destructive/10 hover:text-destructive group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:hover)]:opacity-0">
            <Trash2 className="h-4 w-4" aria-hidden="true" />
          </Button>
        </li>)}
      </ul>
      {page && page.total > 50 ? <div className="flex items-center justify-between text-sm"><Button variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>{t('personalTasks.previous')}</Button>
        <span>{t('personalTasks.count', {count: page.total})}</span><Button variant="outline" disabled={page.next_offset === null} onClick={() => { if (page.next_offset !== null) setOffset(page.next_offset); }}>{t('personalTasks.next')}</Button></div> : null}
    </div>
    {selected && (
      <TaskDetailSheet key={`detail:${selected}`} size="lg" handoff={editor !== null}
        guard={progressGuard.request} onClose={() => select(null)}>
        <SheetHeader><SheetTitle>{current?.item.title ?? t('personalTasks.detail')}</SheetTitle><SheetDescription>{t('personalTasks.detailHint')}</SheetDescription></SheetHeader>
        <SheetBody className="space-y-6">
          {detailError && <InlineLoadError message={t('personalTasks.detailFailed')}
            retrying={detailError.retrying} onRetry={() => setDetailRetry(n => n + 1)} />}
          {current && <fieldset disabled={!!detailError} className="min-w-0 space-y-6">
            <div className="flex flex-wrap gap-2">
              <Button disabled={pending} onClick={() => progressGuard.request(() => { void continueItem(current.item); })}><MessageCircle className="mr-2 h-4 w-4" />{t('personalTasks.continue')}</Button>
              <Button variant="outline" disabled={pending} onClick={() => setEditor({item: current.item})}>{t('personalTasks.edit')}</Button>
              {!['completed', 'cancelled'].includes(current.item.status) ? <Button variant="outline" disabled={pending} onClick={() => progressGuard.request(() => navigate(`/tasks/watches?item=${encodeURIComponent(current.item.id)}`))}>{t('attentionWatches.watchItem')}</Button> : null}
              {current.item.status !== 'completed' ? <Button variant="outline" disabled={pending} onClick={() => { void updateItem(current.item, 'completed'); }}>{t('personalTasks.complete')}</Button> : null}
              <Button variant="ghost" disabled={pending} onClick={(event) => confirmDelete(current.item, event.currentTarget)}>{t('personalTasks.delete')}</Button>
            </div>
            <div className="flex flex-wrap gap-2">{(['active', 'waiting', 'someday', 'cancelled'] as const).map((status) => <Button key={status} size="sm" variant={current.item.status === status ? 'secondary' : 'ghost'} disabled={pending || current.item.status === status}
              onClick={() => { void updateItem(current.item, status); }}>{t(`personalTasks.statuses.${status}`)}</Button>)}</div>
            {current.item.origin === 'source' && current.item.status === 'inbox' ? <p className="rounded-lg bg-muted p-3 text-sm">{t('personalTasks.inboxHint')}</p> : null}
            <dl className="grid grid-cols-2 gap-2 text-sm">
              {(['due', 'defer_until', 'remind_at'] as const).map((field) => current.item[field] ? <div key={field}><dt className="text-muted-foreground">{t(`personalTasks.fields.${field}`)}</dt><dd>{formatTime(current.item[field])}</dd></div> : null)}
              {current.item.remind_at ? <div><dt className="text-muted-foreground">{t('personalTasks.fields.reminder_delivery')}</dt><dd>{t(`personalTasks.reminderDeliveries.${current.item.reminder_delivery}`)}</dd></div> : null}
            </dl>
            {current.item.remind_at ? <p className="text-xs text-muted-foreground">{current.item.reminder_delivered_revision === current.item.reminder_revision ? t('personalTasks.reminderDelivered') : current.item.reminder_synced_revision !== current.item.reminder_revision ? t('personalTasks.reminderPending') : new Date(current.item.remind_at).getTime() < Date.now() ? t('personalTasks.reminderUnsent') : null}</p> : null}
            {current.item.body_md ? <MarkdownBlock>{current.item.body_md}</MarkdownBlock> : <p className="text-sm text-muted-foreground">{t('personalTasks.noContext')}</p>}
            {current.item.references.length ? <div className="space-y-2"><h2 className="font-medium">{t('personalTasks.sources')}</h2><div className="flex flex-wrap gap-2">{current.item.references.map((reference) => <span key={`${reference.kind}:${reference.id}`}>
              {reference.kind === 'memory' ? <MemoryEvidenceButton target={{title: reference.label, recordRef: {kind: 'event', id: reference.id}}} />
                : reference.kind === 'chat' && reference.session_id ? <Button variant="outline" size="sm" disabled={pending} onClick={() => progressGuard.request(() => { if (reference.session_id) void openConversation(reference.session_id); })}>{reference.label || t('personalTasks.openConversation')}</Button>
                  : <span className="text-xs text-muted-foreground">{reference.label || t(`personalTasks.referenceKinds.${reference.kind}`)}</span>}
            </span>)}</div></div> : null}
            {current.item.kind === 'project' ? <div className="space-y-2"><div className="flex items-center justify-between"><h2 className="font-medium">{t('personalTasks.actions')}</h2><Button size="sm" variant="ghost" disabled={pending} onClick={() => progressGuard.request(() => { setDraft(null); setEditor({item: null, parentId: current.item.id}); })}>{t('personalTasks.addAction')}</Button></div>
              <p className="text-xs text-muted-foreground">{t('personalTasks.progressCount', {done: current.children.filter((child) => child.status === 'completed').length, total: current.children.length})}</p>
              {current.children.map((child) => <button type="button" key={child.id} disabled={pending} onClick={() => progressGuard.request(() => select(child.id))} className="flex w-full items-center justify-between rounded-lg border p-3 text-left text-sm"><span>{child.title}</span><ChevronRight className="h-4 w-4" /></button>)}</div> : null}
          </fieldset>}
          {current && <div className="space-y-2"><h2 className="font-medium">{t('personalTasks.progress')}</h2>
            <Textarea aria-label={t('personalTasks.progress')} disabled={pending} placeholder={t('personalTasks.progressHint')} value={note} onChange={(e) => setDraft({itemId: current.item.id, text: e.target.value})} maxLength={10000} />
            <Button variant="outline" disabled={pending || !!detailError || !note.trim()} onClick={() => { void updateItem(current.item, undefined, note.trim()); }}>{t('personalTasks.recordProgress')}</Button>
            <ol className="space-y-3 pt-3">{current.changes.map((change) => <li key={change.id} className="border-l-2 pl-3"><div className="flex gap-2 text-xs text-muted-foreground"><span>{t(`personalTasks.changes.${change.action}`, {defaultValue: t('personalTasks.changes.update')})}</span><span>{new Date(change.created_at * 1000).toLocaleString(i18n.language)}</span><span>{t(`personalTasks.actors.${change.actor}`, {defaultValue: change.actor})}</span></div>{Object.entries(change.action === 'create' ? {} : change.changes).map(([field, value]) => {
              const after = value && typeof value === 'object' && 'after' in value ? value.after : null;
              const formattedAfter = typeof after !== 'string'
                ? t('personalTasks.cleared')
                : field === 'status'
                  ? t(`personalTasks.statuses.${after}`)
                  : field === 'kind'
                    ? t(`personalTasks.${after}`)
                    : field === 'reminder_delivery'
                      ? t(`personalTasks.reminderDeliveries.${after}`, {defaultValue: after})
                      : after;
              return <p key={field} className="mt-1 text-sm">{t(`personalTasks.fields.${field}`, {defaultValue: field})}{['body_md', 'parent_id'].includes(field) ? `: ${t('personalTasks.contextUpdated')}` : `: ${formattedAfter}`}</p>;
            })}{change.note ? <MarkdownBlock>{change.note}</MarkdownBlock> : null}</li>)}</ol>{current.next_history_offset !== null ? <Button variant="ghost" disabled={historyPending || !!detailError} onClick={() => { void loadHistory(); }}>{t('personalTasks.moreHistory')}</Button> : null}
          </div>}
        </SheetBody>
      </TaskDetailSheet>
    )}
    {editor ? <PersonalTaskEditor key={editor.item ? `edit:${editor.item.id}` : 'new'} item={editor.item} parentId={editor.parentId} projectRevision={projectRevision} onClose={() => setEditor(null)} onSaved={(item) => { setEditor(null); select(item.id); refresh(); }} /> : null}
    <DiscardChangesDialog {...progressGuard.dialog} />
    <ConfirmDialog
      open={deleting !== null}
      busy={pending}
      destructive
      title={t('personalTasks.deleteTitle')}
      description={t(deleting?.kind === 'project' ? 'personalTasks.deleteProjectHint' : 'personalTasks.deleteHint', {title: deleting?.title ?? ''})}
      confirmLabel={t('personalTasks.delete')}
      onCancel={() => setDeleting(null)}
      onConfirm={() => { void remove(); }}
      onCloseAutoFocus={(event) => {
        event.preventDefault();
        const trigger = deleteTrigger.current;
        (trigger?.isConnected ? trigger : searchInput.current)?.focus();
      }}
    />
  </TasksPageFrame>;
};
