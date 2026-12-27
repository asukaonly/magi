import { useEffect, useState } from 'react';
import { BookOpenCheck, History } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { sourcesApi } from '@/api/modules/sources';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { DateTimeField } from '@/components/ui/date-time-field';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  recordSelectionSchema, recordSourceKey, type RecordSelection, type RecordSource,
} from '@/domain/chat/record-selection';
import { dayBoundary, localDay, savedSourceOptions } from '@/domain/chat/saved-sources';

type Props = {
  value: RecordSelection | null;
  onChange: (value: RecordSelection | null) => void;
  disabled?: boolean;
  hasExtraRecipients?: boolean;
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
  const row = 'flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-muted/50';

  return <form className="space-y-3" onSubmit={event => {
    event.preventDefault();
    if (valid) onChange(selection.data);
  }}>
    <div>
      <h3 className="text-sm font-medium">{t('chat.records.title')}</h3>
      <p className="mt-1 text-xs leading-5 text-muted-foreground">{t('chat.records.description')}</p>
    </div>
    <fieldset className="-mx-1.5 max-h-52 overflow-y-auto" aria-label={t('chat.records.sources')}>
      <label className={row}>
        <Checkbox checked={chat} onChange={event => setChat(event.target.checked)} />
        {t('chat.records.chat')}
      </label>
      {options === 'loading' && <p role="status" className="px-2 py-1 text-xs">{t('chat.records.loading')}</p>}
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
        <span>{t('chat.records.from')}</span>
        <DateTimeField label={t('chat.records.from')} className="h-8 px-2 text-xs"
          value={from} max={through} onChange={setFrom} />
      </div>
      <div className="min-w-0 space-y-1">
        <span>{t('chat.records.through')}</span>
        <DateTimeField label={t('chat.records.through')} className="h-8 px-2 text-xs"
          value={through} min={from} onChange={setThrough} />
      </div>
    </div>
    {!selection.success && <p role="alert" className="text-xs text-destructive">
      {t(!chat && sources.length === 0 ? 'chat.records.noSource' : 'chat.records.invalidRange')}
    </p>}
    <div className="flex justify-between gap-2">
      <Button type="button" size="sm" variant="ghost" onClick={() => onChange(null)}>
        {t('chat.records.reset')}
      </Button>
      <Button type="submit" size="sm" disabled={!valid}>{t('chat.records.apply')}</Button>
    </div>
  </form>;
}

export function ComposerRecordControl({ value, onChange, disabled, hasExtraRecipients }: Props) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const blocked = Boolean(disabled || hasExtraRecipients);
  if (blocked && open) setOpen(false);
  const title = hasExtraRecipients ? t('chat.records.privateOnly') : t('chat.records.title');
  return <Popover open={open && !blocked} onOpenChange={setOpen}>
    <PopoverTrigger asChild>
      <button type="button" disabled={blocked} aria-label={title} title={title} aria-pressed={Boolean(value)}
        className="flex h-8 items-center gap-1 rounded-lg px-2 text-xs text-muted-foreground hover:bg-muted/40 hover:text-foreground aria-pressed:bg-primary/10 aria-pressed:text-primary disabled:opacity-45">
        {value ? <>
          <BookOpenCheck className="size-4" aria-hidden="true" />
          <span>{t('chat.records.selected', { count: value.sources.length + Number(value.include_chat) })}</span>
        </> : <History className="size-4" aria-hidden="true" />}
      </button>
    </PopoverTrigger>
    <PopoverContent align="start" side="top" constrainHeight className="w-80 max-w-[calc(100vw-1.5rem)]">
      <SavedRecordsForm value={value} onChange={selection => { onChange(selection); setOpen(false); }} />
    </PopoverContent>
  </Popover>;
}
