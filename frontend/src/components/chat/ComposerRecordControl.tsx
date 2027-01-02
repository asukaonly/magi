import { useEffect, useState } from 'react';
import { BookOpenCheck, History, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { sourcesApi } from '@/api/modules/sources';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { DateTimeField } from '@/components/ui/date-time-field';
import { Popover, PopoverAnchor, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  recordSelectionSchema, recordSourceKey, type RecordSelection, type RecordSource,
} from '@/domain/chat/record-selection';
import { dayBoundary, localDay, savedSourceOptions } from '@/domain/chat/saved-sources';

type Props = {
  value: RecordSelection | null;
  onChange: (value: RecordSelection | null) => void;
  disabled?: boolean;
  hasExtraRecipients?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  triggerMode?: 'button' | 'chip';
};

function SavedRecordsForm({ value, onChange }: Pick<Props, 'value' | 'onChange'>) {
  const { t } = useTranslation();
  const [chat, setChat] = useState(value?.include_chat ?? true);
  const [sources, setSources] = useState(value?.sources ?? []);
  const [from, setFrom] = useState(localDay(value?.start));
  const [through, setThrough] = useState(localDay(value?.end, true));
  const [revision, setRevision] = useState(0);
  const [options, setOptions] = useState<ReturnType<typeof savedSourceOptions> | 'loading' | 'error'>('loading');
  useEffect(() => {
    let active = true;
    void sourcesApi.getStatus().then(response => {
      if (active) setOptions(savedSourceOptions(response));
    }).catch(() => {
      if (active) setOptions('error');
    });
    return () => { active = false; };
  }, [revision]);

  const toggle = (source: RecordSource, checked: boolean) => {
    setSources(current => checked ? [...current, source]
      : current.filter(entry => recordSourceKey(entry) !== recordSourceKey(source)));
  };
  const keys = new Set(sources.map(recordSourceKey));
  const known = new Set(Array.isArray(options) ? options.map(item => recordSourceKey(item.source)) : []);
  const missing = sources.filter(source => !known.has(recordSourceKey(source)));
  const selection = recordSelectionSchema.safeParse({
    include_chat: chat, sources,
    ...(from ? { start: dayBoundary(from) } : {}),
    ...(through ? { end: dayBoundary(through, true) } : {}),
  });
  const valid = selection.success && missing.length === 0;
  const row = 'flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-muted/50';

  return <form className="space-y-3" onSubmit={event => {
    event.preventDefault();
    if (valid) onChange(selection.data);
  }}>
    <div className="space-y-0.5">
      <h3 className="text-sm font-medium text-foreground">{t('chat.records.title')}</h3>
      <p className="text-xs text-muted-foreground">{t('chat.records.description')}</p>
    </div>
    <fieldset className="-mx-1.5 max-h-52 overflow-y-auto" aria-label={t('chat.records.sources')}>
      <label className={row}>
        <Checkbox checked={chat} onChange={event => setChat(event.target.checked)} />
        {t('chat.records.chat')}
      </label>
      {options === 'loading' && <p role="status" className="px-2 py-1 text-xs text-muted-foreground">{t('chat.records.loading')}</p>}
      {options === 'error' && <Button type="button" variant="ghost" size="xs" onClick={() => {
        setOptions('loading');
        setRevision(current => current + 1);
      }}>{t('chat.records.retry')}</Button>}
      {options !== 'loading' && missing.map(source => <label className={row} key={recordSourceKey(source)}>
        <Checkbox checked onChange={() => toggle(source, false)} />
        <span className="break-all text-xs">{source.source_name} · {t('chat.records.unavailable')}</span>
      </label>)}
      {Array.isArray(options) && options.map(({ source, name, account }) =>
        <label className={row} key={recordSourceKey(source)}>
          <Checkbox checked={keys.has(recordSourceKey(source))} onChange={e => toggle(source, e.target.checked)} />
          <span className="min-w-0 wrap-anywhere">{name}
            <span className="ml-1.5 text-xs text-muted-foreground">{account}</span>
          </span>
        </label>)}
    </fieldset>
    <div className="grid grid-cols-2 gap-2 text-xs">
      <div className="min-w-0 space-y-1">
        <span className="text-muted-foreground">{t('chat.records.from')}</span>
        <DateTimeField label={t('chat.records.from')} className="h-8 px-2 text-xs"
          value={from} max={through} onChange={setFrom} />
      </div>
      <div className="min-w-0 space-y-1">
        <span className="text-muted-foreground">{t('chat.records.through')}</span>
        <DateTimeField label={t('chat.records.through')} className="h-8 px-2 text-xs"
          value={through} min={from} onChange={setThrough} />
      </div>
    </div>
    {!selection.success && <p role="alert" className="text-xs text-destructive">
      {t(!chat && sources.length === 0 ? 'chat.records.noSource' : 'chat.records.invalidRange')}
    </p>}
    <div className="flex justify-between gap-2 pt-0.5">
      <Button type="button" size="sm" variant="ghost" onClick={() => onChange(null)}>
        {t('chat.records.reset')}
      </Button>
      <Button type="submit" size="sm" disabled={!valid}>{t('chat.records.apply')}</Button>
    </div>
  </form>;
}

export function ComposerRecordControl({
  value,
  onChange,
  disabled,
  hasExtraRecipients,
  open,
  onOpenChange,
  triggerMode = 'button',
}: Props) {
  const { t } = useTranslation();
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false);
  const isOpen = open ?? uncontrolledOpen;
  const blocked = Boolean(disabled || hasExtraRecipients);

  const setIsOpen = (next: boolean) => {
    if (open === undefined) setUncontrolledOpen(next);
    onOpenChange?.(next);
  };

  useEffect(() => {
    if (blocked && isOpen) {
      if (open === undefined) setUncontrolledOpen(false);
      onOpenChange?.(false);
    }
  }, [blocked, isOpen, open, onOpenChange]);

  const title = hasExtraRecipients ? t('chat.records.privateOnly') : t('chat.records.title');
  const selectedCount = value ? value.sources.length + Number(value.include_chat) : 0;

  return <Popover open={isOpen && !blocked} onOpenChange={setIsOpen}>
    {triggerMode === 'chip' ? (
      value ? (
        <PopoverAnchor asChild>
          <div
            data-testid="composer-record-chip"
            className="inline-flex h-7 items-center rounded-lg bg-primary/10 text-xs font-medium text-primary"
          >
            <PopoverTrigger asChild>
              <button
                type="button"
                disabled={blocked}
                aria-label={title}
                title={title}
                aria-pressed="true"
                className="inline-flex h-full items-center gap-1 rounded-l-lg pl-2 pr-1.5 transition-colors hover:bg-primary/15 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/35 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <BookOpenCheck className="size-3.5 shrink-0" aria-hidden="true" />
                <span>{t('chat.records.selected', { count: selectedCount })}</span>
              </button>
            </PopoverTrigger>
            <button
              type="button"
              disabled={blocked}
              onClick={() => {
                onChange(null);
                setIsOpen(false);
              }}
              aria-label={t('chat.records.clear')}
              title={t('chat.records.clear')}
              className="inline-flex h-full items-center justify-center rounded-r-lg px-1.5 text-primary/75 transition-colors hover:bg-primary/15 hover:text-primary focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/35 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <X className="size-3" aria-hidden="true" />
            </button>
          </div>
        </PopoverAnchor>
      ) : (
        <PopoverAnchor asChild>
          <span aria-hidden="true" className="pointer-events-none absolute inset-y-0 left-0 w-8" />
        </PopoverAnchor>
      )
    ) : (
      <PopoverTrigger asChild>
        <button type="button" disabled={blocked} aria-label={title} title={title} aria-pressed={Boolean(value)}
          className="flex h-8 items-center gap-1 rounded-lg px-2 text-xs text-muted-foreground hover:bg-muted/40 hover:text-foreground aria-pressed:bg-primary/10 aria-pressed:text-primary disabled:opacity-45">
          {value ? <>
            <BookOpenCheck className="size-4" aria-hidden="true" />
            <span>{t('chat.records.selected', { count: selectedCount })}</span>
          </> : <History className="size-4" aria-hidden="true" />}
        </button>
      </PopoverTrigger>
    )}
    <PopoverContent
      align="start"
      side="top"
      sideOffset={8}
      constrainHeight
      className="w-80 max-w-[calc(100vw-1.5rem)] rounded-xl border-border/75 p-3 shadow-[0_14px_36px_hsl(var(--shadow-color)/0.14)] dark:shadow-[0_18px_48px_hsl(var(--shadow-color)/0.5)]"
    >
      <SavedRecordsForm value={value} onChange={selection => { onChange(selection); setIsOpen(false); }} />
    </PopoverContent>
  </Popover>;
}
