import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { sourcesApi } from '@/api';
import { AddSourceSheet } from '@/components/sources/AddSourceSheet';
import { Button } from '@/components/ui/button';
import type { FirstChatHandoffSource } from '@/domain/chat/first-context';
import { APP_EVENTS } from '@/constants/events';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { firstChatImportOrigin } from '@/hooks/useFirstChatImportReturn';

/** The optional shortcut checks existing connections only. Opening the catalog is user initiated. */
export function FirstContextSourceOffer({ onConnected }: {
  onConnected: (source: FirstChatHandoffSource) => void;
}) {
  const { t } = useTranslation('app');
  const navigate = useAppNavigate();
  const [available, setAvailable] = useState(false);
  const [open, setOpen] = useState(false);
  const begin = useRequestOwner();
  const ownsConnection = useRef<() => boolean>(() => false);
  useEffect(() => {
    const current = begin('status');
    void sourcesApi.getStatus().then(({ sources }) => {
      if (current()) setAvailable(!sources.some(source => source.enabled));
    }).catch(() => {
      // An unavailable status should neither imply an empty center nor block chat.
    });
    const invalidate = () => {
      begin('status');
      begin('connection');
      setAvailable(false);
    };
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
    return () => window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
  }, [begin]);

  if (!available) return null;
  return <>
    <Button type="button" variant="ghost" size="sm" className="h-7 shrink-0 px-1.5 text-xs font-normal"
      onClick={() => { ownsConnection.current = begin('connection'); setOpen(true); }}>
      {t('chat.firstContextContinuation.connect')}
    </Button>
    <AddSourceSheet open={open} onOpenChange={setOpen} context="first_context"
      footer={<Button type="button" variant="ghost" size="sm" onClick={() => navigate('/memory/sources', {
        state: { firstChatImport: firstChatImportOrigin() },
      })}>
        {t('chat.firstContextContinuation.import')}
      </Button>}
      onConnected={info => {
        if (!ownsConnection.current() || !info?.pluginId) return;
        onConnected({
          pluginId: info.pluginId, sourceName: info.sourceName?.trim() || null,
          syncedCount: info.firstContextCount ?? null, connectionId: info.connectionId,
        });
      }}
    />
  </>;
}
