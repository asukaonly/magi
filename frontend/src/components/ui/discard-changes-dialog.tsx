import { useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { asEventHandler } from '@/utils/as-event-handler';
import { ConfirmDialog } from './confirm-dialog';

type GuardCondition = boolean | (() => boolean);

interface DiscardGuardOptions {
  dirty: GuardCondition;
  busy?: boolean;
  scope?: string;
  beforeDiscard?: () => Promise<void>;
}

const check = (condition: GuardCondition) => typeof condition === 'function' ? condition() : condition;

/** Keep only the current dismissal intent. A scope change invalidates even an in-flight discard. */
export function useDiscardGuard({ dirty, busy = false, scope = '', beforeDiscard }: DiscardGuardOptions) {
  const [pending, setPending] = useState<{ run: () => void } | null>(null);
  const [discarding, setDiscarding] = useState(false);
  const active = useRef<symbol | null>(null);

  useLayoutEffect(() => {
    setPending(null);
    setDiscarding(false);
    return () => { active.current = null; };
  }, [scope]);

  function request(intent: () => void) {
    if (pending || active.current || busy) return;
    if (check(dirty)) setPending({ run: intent });
    else intent();
  }

  function onKeep() {
    if (!active.current && !busy) setPending(null);
  }

  const onDiscard = asEventHandler(async () => {
    if (!pending || active.current || busy) return;
    const token = Symbol();
    active.current = token;
    try {
      if (beforeDiscard) {
        setDiscarding(true);
        await beforeDiscard();
        if (active.current !== token) return;
      }
      setPending(null);
      pending.run();
    } finally {
      if (active.current === token) {
        active.current = null;
        setDiscarding(false);
      }
    }
  });

  return {
    request,
    dialog: { open: pending !== null, busy: discarding || busy, onKeep, onDiscard },
  };
}

interface DiscardChangesDialogProps {
  open: boolean;
  busy?: boolean;
  onKeep: () => void;
  onDiscard: () => void;
}

export function DiscardChangesDialog({ open, onKeep, onDiscard, busy }: DiscardChangesDialogProps) {
  const { t } = useTranslation('app');
  return <ConfirmDialog
    open={open}
    busy={busy}
    destructive
    title={t('controls.discardTitle')}
    cancelLabel={t('controls.keepEditing')}
    confirmLabel={t('controls.discard')}
    onCancel={onKeep}
    onConfirm={onDiscard}
  />;
}
