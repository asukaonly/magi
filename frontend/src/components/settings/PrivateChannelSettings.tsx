import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { channelEndpointsApi, type ChannelBinding } from '@/api/modules/channelEndpoints';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';

interface Props {
  selected: readonly string[];
  onChange: (refs: string[]) => void;
}

export function PrivateChannelSettings({ selected, onChange }: Props) {
  const { t } = useTranslation('app');
  const [bindings, setBindings] = useState<ChannelBinding[]>([]);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const request = new AbortController();
    void channelEndpointsApi.bindings(request.signal).then((rows) => {
      if (!request.signal.aborted) {
        setBindings(rows);
        setFailed(false);
      }
    }).catch(() => {
      if (!request.signal.aborted) setFailed(true);
    });
    return () => request.abort();
  }, [attempt]);

  if (!failed && bindings.length === 0 && !selected.length) return null;
  const missing = selected.some((ref) => !bindings.some((row) => row.owner_ref === ref));

  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">{t('settings.memory.fields.private_channels.label')}</h3>
      <p className="max-w-3xl text-xs leading-6 text-muted-foreground">
        {t('settings.memory.fields.private_channels.description')}
      </p>
      {failed && (
        <div role="alert" className="text-sm">
          {t('settings.memory.fields.private_channels.failed')}
          <Button type="button" variant="ghost" size="sm" onClick={() => setAttempt((value) => value + 1)}>
            {t('settings.memory.fields.private_channels.retry')}
          </Button>
        </div>
      )}
      {bindings.map(({ owner_ref: ref, display_name, channel_type, external_user_id, external_chat_id, external_thread_id }) => {
        const enabled = selected.includes(ref);
        const parts = [channel_type, external_user_id, external_chat_id !== external_user_id ? external_chat_id : null,
          external_thread_id, display_name].filter((part): part is string => Boolean(part));
        const label = parts.join(' · ');
        return (
          <label key={ref} className="flex items-center justify-between gap-4 py-2 text-sm">
            <span className="break-all">
              {parts.map((part, index) => <span key={index}>{index > 0 && ' · '}<bdi>{part}</bdi></span>)}
            </span>
            <Switch
              aria-label={label}
              checked={enabled}
              disabled={!enabled && selected.length >= 64}
              onCheckedChange={(active) => onChange(active ? [...selected, ref] : selected.filter((id) => id !== ref))}
            />
          </label>
        );
      })}
      {missing && <p className="text-xs text-muted-foreground">{t('settings.memory.fields.private_channels.unavailable')}</p>}
      {selected.length > 0 && (
        <Button type="button" size="sm" variant="outline" onClick={() => onChange([])}>
          {t('settings.memory.fields.private_channels.clear')}
        </Button>
      )}
    </section>
  );
}
