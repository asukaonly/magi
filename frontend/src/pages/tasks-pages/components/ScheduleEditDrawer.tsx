import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import {
  schedulesApi,
  type ScheduleDTO,
  type UpdateScheduleRequest,
} from '@/api';
import { Button } from '@/components/ui/button';
import { ChoiceField } from '@/components/ui/select';
import { DateTimeField } from '@/components/ui/date-time-field';
import { DiscardChangesDialog } from '@/components/ui/discard-changes-dialog';
import { Input } from '@/components/ui/input';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import {
  Sheet,
  SheetBody,
  SheetContent,
  SheetFooter,
  useSheetExit,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';
import { useRequestOwner } from '@/hooks/useRequestOwner';

import {
  getSchedulePrompt,
  getScheduleTargetKindFallback,
  getScheduleTargetKindLabelKey,
  getScheduleTitle,
  isPromptBackedSchedule,
} from '../utils/scheduleHelpers';
import { toFiniteNumber } from '../utils/scheduleFormatters';

export interface ScheduleEditDrawerProps {
  mode?: 'edit' | 'create';
  schedule: ScheduleDTO | null;
  onClose: () => void;
  onSaved: () => void;
  onReload?: () => Promise<void>;
}

const DEFAULT_CRON_CONFIG = {
  second: '0',
  minute: '0',
  hour: '*',
  day: '*',
  month: '*',
  day_of_week: '*',
};

const generateScheduleId = (): string => {
  return `user-${crypto.randomUUID()}`;
};

const secondsToLocalInput = (seconds: number | null): string => {
  if (!seconds) return '';
  const date = new Date(seconds * 1000);
  const offsetMs = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offsetMs).toISOString().slice(0, 16);
};

const drawerFieldLabelClass = 'text-sm font-medium text-muted-foreground';
const drawerSectionClass = 'border-b border-border/60 pb-5 last:border-0';

export function ScheduleEditDrawer(props: ScheduleEditDrawerProps) {
  if (props.mode !== 'create' && !props.schedule) return null;
  return <ScheduleForm key={props.schedule?.schedule_id ?? 'create'} {...props} />;
}

const ScheduleForm: React.FC<ScheduleEditDrawerProps> = ({
  mode = 'edit',
  schedule,
  onClose,
  onSaved,
  onReload,
}) => {
  const { t } = useTranslation('app');
  const isCreate = mode === 'create';
  const exit = useSheetExit();
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [createId] = useState(generateScheduleId);
  const beginRequest = useRequestOwner(isCreate ? 'create' : schedule?.schedule_id ?? 'closed');
  const initial = React.useMemo(() => ({
    displayName: '',
    enabled: schedule?.enabled ?? true,
    triggerType: schedule?.trigger.trigger_type ?? 'interval',
    intervalSeconds: schedule ? String(toFiniteNumber(schedule.trigger.config.seconds) ?? 300) : '3600',
    onceRunAt: schedule ? secondsToLocalInput(toFiniteNumber(schedule.trigger.config.run_at)) : '',
    cronConfig: JSON.stringify(schedule?.trigger.config ?? DEFAULT_CRON_CONFIG, null, 2),
    targetPrompt: schedule ? getSchedulePrompt(schedule) : '',
  }), [schedule]);
  const [draft, setDraft] = useState(initial);
  const {displayName, enabled, triggerType, intervalSeconds, onceRunAt, cronConfig, targetPrompt} = draft;
  function update(patch: Partial<typeof draft>) {
    setDraft(previous => ({...previous, ...patch}));
  }

  useEffect(() => {
    setConflict(false);
    setSaving(false);
    setConfirmDiscard(false);
    setDraft(initial);
  }, [initial]);

  function requestClose() {
    if (saving || !exit.open) return;
    if (Object.entries(initial).some(([key, value]) => draft[key as keyof typeof draft] !== value)) {
      setConfirmDiscard(true);
    } else exit.close(onClose);
  }

  const buildConfig = (): Record<string, unknown> | null => {
    if (triggerType === 'interval') {
      const seconds = Number(intervalSeconds);
      if (!Number.isFinite(seconds) || seconds < 1) {
        toast.error(t('tasks.scheduled.feedback.invalidInterval'));
        return null;
      }
      return { seconds };
    }
    if (triggerType === 'once') {
      const timestamp = Date.parse(onceRunAt) / 1000;
      if (!Number.isFinite(timestamp)) {
        toast.error(t('tasks.scheduled.feedback.invalidRunAt'));
        return null;
      }
      return { run_at: timestamp };
    }
    try {
      return JSON.parse(cronConfig || '{}') as Record<string, unknown>;
    } catch {
      toast.error(t('tasks.scheduled.feedback.invalidCron'));
      return null;
    }
  };

  const handleSave = async () => {
    if (saving || conflict) return;
    const config = buildConfig();
    if (config === null) return;

    if (isCreate) {
      const trimmedPrompt = targetPrompt.trim();
      if (!trimmedPrompt) {
        toast.error(t('tasks.scheduled.feedback.invalidPrompt'));
        return;
      }
      const trimmedName = displayName.trim();
      const isCurrent = beginRequest('save');
      setSaving(true);
      try {
        await schedulesApi.create({
          schedule_id: createId,
          display_name: trimmedName || t('tasks.scheduled.defaultDisplayName', { defaultValue: 'Untitled schedule' }),
          prompt: trimmedPrompt,
          trigger: { trigger_type: triggerType, config },
          enabled,
        });
        if (!isCurrent()) return;
        toast.success(t('tasks.scheduled.feedback.createSuccess'));
        onSaved();
        exit.close(onClose);
      } catch {
        if (isCurrent()) toast.error(t('tasks.scheduled.feedback.createFailed'));
      } finally {
        if (isCurrent()) setSaving(false);
      }
      return;
    }

    if (!schedule) return;
    const updateBody: UpdateScheduleRequest = {
      revision: schedule.revision,
      enabled,
      trigger: {
        trigger_type: triggerType,
        config,
      },
    };
    if (isPromptBackedSchedule(schedule)) {
      const prompt = targetPrompt.trim();
      if (!prompt) {
        toast.error(t('tasks.scheduled.feedback.invalidPrompt'));
        return;
      }
      updateBody.target_payload = {
        ...(schedule.target_payload || {}),
        prompt,
      };
    }
    const isCurrent = beginRequest('save');
    setSaving(true);
    try {
      await schedulesApi.update(schedule.schedule_id, updateBody);
      if (!isCurrent()) return;
      toast.success(t('tasks.scheduled.feedback.saveSuccess'));
      onSaved();
      exit.close(onClose);
    } catch (error) {
      if (!isCurrent()) return;
      const changed = error != null && typeof error === 'object' && 'status' in error && (error.status === 409 || error.status === 428);
      setConflict(changed);
      toast.error(t(changed ? 'tasks.scheduled.feedback.changedOnCenter' : 'tasks.scheduled.feedback.saveFailed'));
    } finally {
      if (isCurrent()) setSaving(false);
    }
  };

  const titleText = isCreate
    ? t('tasks.scheduled.actions.create')
    : schedule
      ? getScheduleTitle(schedule)
      : t('tasks.scheduled.edit.title');

  return (
    <Sheet open={exit.open} onOpenChange={next => { if (!next) requestClose(); }}>
      <SheetContent size="lg" aria-describedby={undefined} onCloseAutoFocus={exit.onCloseAutoFocus}>
        <SheetHeader>
          <SheetTitle className="leading-snug">{titleText}</SheetTitle>
        </SheetHeader>
        {(isCreate || schedule) ? (
          <div className="flex min-h-0 flex-1 flex-col text-sm">
            <SheetBody className="space-y-5">
              {conflict && (
                <div role="alert" className="rounded-lg border border-amber-500/40 p-4">
                  <p>{t('tasks.scheduled.feedback.changedOnCenter')}</p>
                  {onReload && <Button variant="outline" disabled={saving} onClick={() => {
                    const isCurrent = beginRequest('save');
                    setSaving(true);
                    void onReload().catch(() => {
                      if (isCurrent()) toast.error(t('tasks.scheduled.feedback.loadFailed'));
                    }).finally(() => { if (isCurrent()) setSaving(false); });
                  }}>{t('tasks.scheduled.actions.reloadCenter')}</Button>}
                </div>
              )}
              {isCreate ? (
                <section className={drawerSectionClass}>
                  <label className="flex flex-col gap-2">
                    <span className={drawerFieldLabelClass}>{t('tasks.scheduled.fields.displayName')}</span>
                    <Input disabled={saving}
                      value={displayName}
                      onChange={(e) => update({displayName: e.target.value})}
                      placeholder={t('tasks.scheduled.fields.displayNamePlaceholder', { defaultValue: 'My scheduled task' })}
                    />
                  </label>
                </section>
              ) : (
                <div className="grid gap-3 rounded-lg border border-border/60 bg-background/80 p-5 shadow-xs sm:grid-cols-2">
                  <div className="min-w-0">
                    <div className={drawerFieldLabelClass}>Schedule ID</div>
                    <div className="mt-1 truncate font-mono text-xs text-foreground">{schedule!.schedule_id}</div>
                  </div>
                  <div>
                    <div className={drawerFieldLabelClass}>{t('tasks.scheduled.columns.type')}</div>
                    <div className="mt-1 text-sm text-foreground">
                      {t(`tasks.scheduled.targetTypes.${schedule!.target_type}`, { defaultValue: schedule!.target_type })}
                    </div>
                  </div>
                </div>
              )}

              <section className={drawerSectionClass}>
                <div className="grid gap-4">
                  <div>
                    <div className={drawerFieldLabelClass}>{t('tasks.scheduled.fields.targetType')}</div>
                    <div className="mt-2 inline-flex rounded-md border border-border/60 bg-muted/45 px-2.5 py-1 text-xs font-medium text-foreground">
                      {isCreate
                        ? t('tasks.scheduled.targetKinds.prompt', { defaultValue: 'Prompt' })
                        : t(`tasks.scheduled.targetKinds.${getScheduleTargetKindLabelKey(schedule!)}`, {
                          defaultValue: getScheduleTargetKindFallback(schedule!),
                        })}
                    </div>
                  </div>
                  {isCreate || isPromptBackedSchedule(schedule!) ? (
                    <label className="flex flex-col gap-2">
                      <span className={drawerFieldLabelClass}>{t('tasks.scheduled.fields.promptText')}</span>
                      <Textarea disabled={saving}
                        aria-label={t('tasks.scheduled.fields.promptText')}
                        value={targetPrompt}
                        onChange={(event) => update({targetPrompt: event.target.value})}
                        rows={6}
                        className="min-h-[150px] resize-y leading-6"
                      />
                    </label>
                  ) : (
                    <div className="space-y-2">
                      <div className={drawerFieldLabelClass}>{t('tasks.scheduled.fields.targetPayload')}</div>
                      <pre className="max-h-56 overflow-auto rounded-md border border-border/60 bg-muted/40 p-3 font-mono text-xs leading-5 text-muted-foreground">
                        {JSON.stringify(schedule!.target_payload || {}, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              </section>

              <section className={drawerSectionClass}>
                <label className="flex items-start justify-between gap-4">
                  <div className="space-y-1">
                    <div className="font-medium text-foreground">{t('tasks.scheduled.fields.enabled')}</div>
                    <p className="text-xs text-muted-foreground">
                      {t('tasks.scheduled.fields.triggerType')}: {t(`tasks.scheduled.triggerTypes.${triggerType}`)}
                    </p>
                  </div>
                  <input
                    type="checkbox" disabled={saving}
                    checked={enabled}
                    onChange={(event) => update({enabled: event.target.checked})}
                    className="mt-0.5 h-4 w-4 shrink-0 accent-primary"
                  />
                </label>
              </section>

              <section className={drawerSectionClass}>
                <div className="grid gap-4">
                  <label className="flex flex-col gap-2">
                    <span className={drawerFieldLabelClass}>
                      {t('tasks.scheduled.fields.triggerType')}
                    </span>
                    <ChoiceField disabled={saving} value={triggerType}
                      ariaLabel={t('tasks.scheduled.fields.triggerType')}
                      options={(['interval', 'once', 'cron'] as const).map(value => ({
                        value, label: t('tasks.scheduled.triggerTypes.' + value),
                      }))}
                      onChange={value => update({triggerType: value})}
                    />
                  </label>

                  {triggerType === 'interval' ? (
                    <label className="flex flex-col gap-2">
                      <span className={drawerFieldLabelClass}>
                        {t('tasks.scheduled.fields.intervalSeconds')}
                      </span>
                      <Input disabled={saving}
                        type="number"
                        min={1}
                        value={intervalSeconds}
                        onChange={(event) => update({intervalSeconds: event.target.value})}
                      />
                    </label>
                  ) : null}

                  {triggerType === 'once' ? (
                    <label className="flex flex-col gap-2">
                      <span className={drawerFieldLabelClass}>
                        {t('tasks.scheduled.fields.runAt')}
                      </span>
                      <DateTimeField disabled={saving} mode="datetime-local" required
                        label={t('tasks.scheduled.fields.runAt')} value={onceRunAt}
                        onChange={value => update({onceRunAt: value})}
                      />
                    </label>
                  ) : null}

                  {triggerType === 'cron' ? (
                    <label className="flex flex-col gap-2">
                      <span className={drawerFieldLabelClass}>
                        {t('tasks.scheduled.fields.cronConfig')}
                      </span>
                      <Textarea disabled={saving}
                        value={cronConfig}
                        onChange={(event) => update({cronConfig: event.target.value})}
                        rows={8}
                        className="min-h-[180px] font-mono text-xs"
                      />
                    </label>
                  ) : null}
                </div>
              </section>
            </SheetBody>
            <SheetFooter>
                <Button type="button" variant="ghost" size="sm" disabled={saving} onClick={requestClose}>
                  {t('tasks.scheduled.actions.cancelEdit')}
                </Button>
                <Button type="button" size="sm" onClick={() => void handleSave()} disabled={saving || conflict}>
                  {saving ? <LoadingSpinner className="mr-2 h-3.5 w-3.5" /> : null}
                  {t('tasks.scheduled.actions.save')}
                </Button>
            </SheetFooter>
          </div>
        ) : null}
        <DiscardChangesDialog open={confirmDiscard} onKeep={() => setConfirmDiscard(false)}
          onDiscard={() => { setConfirmDiscard(false); exit.close(onClose); }} />
      </SheetContent>
    </Sheet>
  );
};
