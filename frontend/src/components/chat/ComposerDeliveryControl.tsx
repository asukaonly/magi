import { useEffect, useRef, useState } from 'react';
import { Check, Radio } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  channelEndpointsApi, endpointKey, type EndpointRef, type EndpointView,
} from '@/api/modules/channelEndpoints';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
  DropdownMenuCheckboxItem, DropdownMenuSeparator,
} from '@/components/ui/dropdown-menu';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { cn } from '@/lib/utils';

type Props = {
  value: EndpointRef[] | null;
  onChange: (value: EndpointRef[] | null) => void;
  disabled?: boolean;
};

export function ComposerDeliveryControl({ value, onChange, disabled = false }: Props) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [endpoints, setEndpoints] = useState<EndpointView[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [revision, setRevision] = useState(0);
  const completedRevisionRef = useRef(-1);

  useCenterRefresh(
    () => setRevision(current => current + 1),
    ['plugins', 'channels', 'config'],
    !disabled,
  );

  useEffect(() => {
    if (disabled) return;
    if (completedRevisionRef.current === revision) return;
    const controller = new AbortController();
    setLoading(true);
    setError(false);
    void channelEndpointsApi.list(controller.signal).then(items => {
      if (!controller.signal.aborted) {
        setEndpoints(items.filter(item => item.capabilities.some(cap => cap === 'message' || cap === 'audio')));
        completedRevisionRef.current = revision;
      }
    }).catch(() => {
      if (!controller.signal.aborted) {
        setError(true);
        completedRevisionRef.current = revision;
      }
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [disabled, revision]);

  if (value === null && endpoints.length === 0) {
    return null;
  }

  const selected = value ?? [];
  const known = new Set(endpoints.map(item => endpointKey(item.endpoint)));
  const missing = selected.filter(item => !known.has(endpointKey(item)));
  const toggle = (endpoint: EndpointRef, checked: boolean) => {
    const others = selected.filter(item => endpointKey(item) !== endpointKey(endpoint));
    onChange(checked ? [...others, endpoint] : others);
  };
  const summary = value === null ? t('chat.delivery.default')
    : value.length === 0 ? t('chat.delivery.current')
      : t('chat.delivery.selected', { count: value.length });
  return <DropdownMenu open={open && !disabled} onOpenChange={setOpen}>
    <DropdownMenuTrigger asChild>
      <button
        type="button"
        disabled={disabled}
        aria-label={t('chat.delivery.controlLabel')}
        title={summary}
        className={cn(
          'flex h-8 shrink-0 items-center justify-center rounded-lg text-xs font-medium transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/35 dark:focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-45',
          value !== null
            ? 'gap-1.5 bg-primary/10 px-2 text-primary hover:bg-primary/15'
            : 'w-8 text-muted-foreground hover:bg-muted/45 hover:text-foreground',
        )}
      >
        <Radio className="h-4 w-4" aria-hidden="true" />
        {value !== null && <span>{summary}</span>}
      </button>
    </DropdownMenuTrigger>
    <DropdownMenuContent
      align="start"
      side="top"
      sideOffset={8}
      collisionPadding={8}
      className="max-h-80 w-60 overflow-y-auto rounded-xl border-border/75 bg-card p-1.5 text-card-foreground shadow-[0_14px_36px_hsl(var(--shadow-color)/0.14)] dark:shadow-[0_18px_48px_hsl(var(--shadow-color)/0.5)]"
    >
      <div className="px-2.5 pb-1.5 pt-1 text-xs font-medium text-muted-foreground">
        {t('chat.delivery.description')}
      </div>
      <DropdownMenuItem
        onSelect={() => onChange(null)}
        className={cn('gap-2 rounded-lg px-2.5 py-1.5 text-sm', value === null && 'bg-accent/70 text-accent-foreground')}
      >
        <Check className={cn('h-4 w-4 shrink-0 text-primary', value !== null && 'opacity-0')} aria-hidden="true" />
        {t('chat.delivery.default')}
      </DropdownMenuItem>
      <DropdownMenuItem
        onSelect={() => onChange([])}
        className={cn('gap-2 rounded-lg px-2.5 py-1.5 text-sm', value?.length === 0 && 'bg-accent/70 text-accent-foreground')}
      >
        <Check className={cn('h-4 w-4 shrink-0 text-primary', value?.length !== 0 && 'opacity-0')} aria-hidden="true" />
        {t('chat.delivery.current')}
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      {loading && <p role="status" className="px-2.5 py-1.5 text-xs text-muted-foreground">{t('settings.deliveryTargets.loading')}</p>}
      {error && <DropdownMenuItem
        className="rounded-lg px-2.5 py-1.5 text-sm"
        onSelect={event => { event.preventDefault(); setRevision(current => current + 1); }}
      >
        {t('chat.delivery.retry')}
      </DropdownMenuItem>}
      {!loading && !error && endpoints.length === 0 && (
        <p className="px-2.5 py-1.5 text-xs text-muted-foreground">{t('settings.deliveryTargets.empty')}</p>
      )}
      {!error && endpoints.map(item => {
        const checked = selected.some(target => endpointKey(target) === endpointKey(item.endpoint));
        return <DropdownMenuCheckboxItem
          key={endpointKey(item.endpoint)}
          checked={checked}
          disabled={loading || (!checked && selected.length >= 32)}
          className="rounded-lg py-1.5"
          onSelect={event => event.preventDefault()}
          onCheckedChange={enabled => toggle(item.endpoint, enabled)}
        >
          <span>{item.label}<span className="ml-1.5 text-xs text-muted-foreground">
            {t(item.available ? 'settings.deliveryTargets.available' : 'settings.deliveryTargets.unavailable')}
            {item.capabilities.includes('audio') && ` · ${t('settings.deliveryTargets.audio')}`}
          </span></span>
        </DropdownMenuCheckboxItem>;
      })}
      {!loading && missing.map(endpoint => <DropdownMenuCheckboxItem
        key={endpointKey(endpoint)}
        checked
        className="rounded-lg py-1.5"
        onSelect={event => event.preventDefault()}
        onCheckedChange={() => toggle(endpoint, false)}
      >
        {endpoint.target_id} · {t('settings.deliveryTargets.removed')}
      </DropdownMenuCheckboxItem>)}
    </DropdownMenuContent>
  </DropdownMenu>;
}
