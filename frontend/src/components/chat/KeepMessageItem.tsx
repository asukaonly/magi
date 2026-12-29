import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { chatKeep } from '@/api/modules/timelineKeeps';
import { DropdownMenuItem } from '@/components/ui/dropdown-menu';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { asEventHandler } from '@/utils/as-event-handler';

type Props = {sessionId: string; messageId: string; close: () => void};

export function KeepMessageItem({ sessionId, messageId, close }: Props) {
  const { t } = useTranslation('app');
  const begin = useRequestOwner(JSON.stringify([sessionId, messageId]));
  const [kept, setKept] = useState<boolean>();
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);

  useTimelineInvalidation(() => { begin('keep'); close(); });
  useEffect(() => {
    const current = begin('keep');
    const controller = new AbortController();
    setFailed(false);
    setKept(undefined);
    chatKeep(sessionId, messageId, undefined, controller.signal).then(
      value => { if (current()) setKept(value); },
      () => { if (current()) setFailed(true); },
    );
    return () => controller.abort();
  }, [begin, sessionId, messageId]);

  const toggle = asEventHandler(async (event: Event) => {
    event.preventDefault();
    if (kept === undefined || saving) return;
    const current = begin('keep');
    setSaving(true);
    try {
      await chatKeep(sessionId, messageId, !kept);
      if (!current()) return;
      toast.success(t(kept ? 'chat.context.unkept' : 'chat.context.kept'));
      close();
    } catch {
      if (current()) {
        setSaving(false);
        toast.error(t('chat.context.keepFailed'));
      }
    }
  });

  return <DropdownMenuItem disabled={kept === undefined || saving} onSelect={toggle}>
    {failed ? t('chat.context.keepUnavailable') : t(kept ? 'chat.context.unkeep' : 'chat.context.keep')}
  </DropdownMenuItem>;
}
