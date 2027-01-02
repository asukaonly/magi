import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Bell, CalendarClock, CalendarDays, CircleDot, Folder, Layers, MessageCircle, type LucideIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ChoiceField } from '@/components/ui/select';
import { TaskProjectPicker } from './TaskProjectPicker';
import { TaskInstantField } from './TaskInstantField';
import { taskInstant, unresolvedInstant } from '../utils/taskInstant';
import { DateTimeField } from '@/components/ui/date-time-field';
import { DiscardChangesDialog, useDiscardGuard } from '@/components/ui/discard-changes-dialog';
import { AutoResizeTextarea } from '@/components/ui/auto-resize-textarea';
import { Sheet, SheetBody, SheetContent, SheetFooter, SheetHeader, SheetTitle, useSheetExit } from '@/components/ui/sheet';
import { Input } from '@/components/ui/input';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { getRuntimeGeneration } from '@/runtime/config';
import { personalTaskStatuses, personalTasksApi, reminderDeliveryModes, type PersonalItem, type PersonalTaskFields } from '@/api/modules/personalTasks';

interface Props {
  item: PersonalItem | null;
  projectRevision: number;
  parentId?: string;
  onClose: () => void;
  onSaved: (item: PersonalItem) => void;
}

function initialFields(item: PersonalItem | null, parentId?: string) {
  return {
    title: item?.title ?? '',
    body: item?.body_md ?? '',
    kind: item?.kind ?? 'action',
    status: item?.status ?? 'active',
    parent: item?.parent_id ?? parentId ?? '',
    due: item?.due?.slice(0, 10) ?? '',
    defer: item?.defer_until?.slice(0, 10) ?? '',
    reminder: taskInstant(item?.remind_at ? Date.parse(item.remind_at) / 1000 : null),
    reminderDelivery: item?.reminder_delivery ?? 'notify',
  };
}

type Draft = ReturnType<typeof initialFields>;

function Property({icon: Icon, label, children}: {icon: LucideIcon; label: string; children: ReactNode}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 py-2">
      <span className="flex items-center gap-2.5 text-sm text-muted-foreground">
        <Icon className="size-4" aria-hidden />{label}
      </span>
      <div className="ml-auto w-48 max-w-full">{children}</div>
    </div>
  );
}

export function PersonalTaskEditor({item, projectRevision, parentId, onClose, onSaved}: Props) {
  const {t} = useTranslation('app');
  const exit = useSheetExit();
  const [initial] = useState(() => initialFields(item, parentId));
  const [draft, setDraft] = useState(initial);
  const {title, body, kind, status, parent, due, defer, reminder, reminderDelivery} = draft;
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const request = useRef<{signature: string; id: string} | null>(null);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  const update = (patch: Partial<Draft>) => setDraft(previous => ({...previous, ...patch}));
  const canRemind = status === 'active' || status === 'waiting';
  const hasReminder = canRemind && reminder.seconds !== null;
  const reminderValid = !canRemind || !unresolvedInstant(reminder);
  const guard = useDiscardGuard({
    dirty: () => Object.entries(initial).some(([key, value]) => draft[key as keyof typeof draft] !== value),
    busy: pending || !exit.open,
  });
  const requestClose = () => guard.request(() => exit.close(onClose));

  async function save() {
    if (!title.trim() || !reminderValid || pending || !exit.open) return;
    setPending(true);
    setError('');
    const generation = getRuntimeGeneration();
    try {
      const fields: PersonalTaskFields = {
        title: title.trim(), body_md: body, kind, status, parent_id: kind === 'project' ? null : parent || null,
        due: due === initial.due ? item?.due ?? null : due || null,
        defer_until: defer === initial.defer ? item?.defer_until ?? null : defer || null,
        remind_at: !canRemind || reminder.seconds === null ? null
          : reminder === initial.reminder ? item?.remind_at ?? null : new Date(reminder.seconds * 1000).toISOString(),
        reminder_delivery: hasReminder ? reminderDelivery : (item?.reminder_delivery ?? 'notify'),
        timezone: item && (item.due || item.defer_until || item.remind_at)
          ? item.timezone : Intl.DateTimeFormat().resolvedOptions().timeZone,
      };
      const signature = JSON.stringify(fields);
      const requestId = request.current?.signature === signature ? request.current.id : crypto.randomUUID();
      request.current = {signature, id: requestId};
      const result = await personalTasksApi.mutate({
        request_id: requestId, action: item ? 'update' : 'create', item_id: item?.id,
        expected_version: item?.version ?? 0, fields,
      });
      if (!mounted.current || generation !== getRuntimeGeneration()) return;
      const saved = result.item;
      if (!saved) throw new Error('Saved personal item is unavailable');
      exit.close(() => {
        if (generation === getRuntimeGeneration()) onSaved(saved);
      });
    } catch (err: unknown) {
      if (!mounted.current || generation !== getRuntimeGeneration()) return;
      const conflict = typeof err === 'object' && err !== null && 'status' in err && err.status === 409;
      setError(t(conflict ? 'personalTasks.conflict' : 'personalTasks.saveFailed'));
      setPending(false);
    }
  }

  return (
    <Sheet open={exit.open} onOpenChange={open => { if (!open) requestClose(); }}>
      <SheetContent size="md" aria-describedby={undefined} onCloseAutoFocus={exit.onCloseAutoFocus}>
        <SheetHeader>
          <SheetTitle>{t(item ? 'personalTasks.edit' : 'personalTasks.create')}</SheetTitle>
        </SheetHeader>
        <form className="flex min-h-0 flex-1 flex-col" onSubmit={event => { event.preventDefault(); void save(); }}>
          <SheetBody>
            <fieldset disabled={pending} className="min-w-0">
              <Input id="personal-title" aria-label={t('personalTasks.title')} required maxLength={300}
                value={title} onChange={event => update({title: event.target.value})}
                placeholder={t('controls.titlePlaceholder')}
                className="rounded-none border-0 border-b border-transparent bg-transparent px-0 py-1 text-[22px] font-semibold focus-visible:border-ring focus-visible:ring-0 focus-visible:ring-offset-0" />
              <AutoResizeTextarea id="personal-body" aria-label={t('personalTasks.context')} rows={3} minHeight={72}
                value={body} onChange={event => update({body: event.target.value})} maxLength={100000}
                placeholder={t('controls.notesPlaceholder')}
                className="mt-2 max-h-64 resize-none rounded-none border-0 border-b border-transparent bg-transparent p-0 leading-6 shadow-none focus-visible:border-ring focus-visible:ring-0" />
              <div className="mt-4 border-y border-border/60 py-3">
                <Property icon={Layers} label={t('personalTasks.kind')}>
                  <SegmentedControl label={t('personalTasks.kind')} className="w-full" value={kind} disabled={pending}
                    options={(['action', 'project'] as const).map(value => ({ value, label: t('personalTasks.' + value) }))}
                    onChange={value => update({kind: value})} />
                </Property>
                <Property icon={CircleDot} label={t('personalTasks.status')}>
                  <ChoiceField ariaLabel={t('personalTasks.status')} value={status} disabled={pending}
                    options={personalTaskStatuses.map(value => ({value, label: t('personalTasks.statuses.' + value)}))}
                    onChange={value => update({status: value})} />
                </Property>
                {kind === 'action' && <Property icon={Folder} label={t('personalTasks.project')}>
                  <TaskProjectPicker value={parent} excludeId={item?.id} revision={projectRevision}
                    disabled={pending} onChange={value => update({parent: value})} />
                </Property>}
              </div>
              <div className="pt-3">
                <Property icon={CalendarClock} label={t('personalTasks.defer')}>
                  <DateTimeField label={t('personalTasks.defer')} value={defer} disabled={pending}
                    onChange={value => update({defer: value})} />
                </Property>
                <Property icon={CalendarDays} label={t('personalTasks.due')}>
                  <DateTimeField label={t('personalTasks.due')} value={due} disabled={pending}
                    onChange={value => update({due: value})} />
                </Property>
                <Property icon={Bell} label={t('personalTasks.reminder')}>
                  <TaskInstantField original={initial.reminder} label={t('personalTasks.reminder')} value={canRemind ? reminder : taskInstant(null)}
                    disabled={pending || !canRemind} onChange={value => update({reminder: value})} />
                </Property>
                {hasReminder && <Property icon={MessageCircle} label={t('personalTasks.reminderDelivery')}>
                  <SegmentedControl label={t('personalTasks.reminderDelivery')} className="w-full" value={reminderDelivery} disabled={pending}
                    options={reminderDeliveryModes.map(value => ({ value, label: t('personalTasks.reminderDeliveries.' + value) }))}
                    onChange={value => update({reminderDelivery: value})} />
                </Property>}
                <p className="mt-2 text-xs leading-5 text-muted-foreground">{t('personalTasks.timeHint')}</p>
              </div>
            </fieldset>
          </SheetBody>
          <SheetFooter>
            {error && <p role="alert" className="mr-auto text-sm text-destructive">{error}</p>}
            <Button type="button" variant="ghost" disabled={pending} onClick={requestClose}>{t('common.cancel')}</Button>
            <Button type="submit" disabled={pending || !title.trim() || !reminderValid}>{t(pending ? 'personalTasks.saving' : 'personalTasks.save')}</Button>
          </SheetFooter>
        </form>
        <DiscardChangesDialog {...guard.dialog} />
      </SheetContent>
    </Sheet>
  );
}
