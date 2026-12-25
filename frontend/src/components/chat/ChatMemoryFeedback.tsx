import { useState } from 'react';
import { Check, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { ChatMemoryChange, ChatMemorySource } from '@/api/modules/memory/chatChanges';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { Button } from '@/components/ui/button';
import { IconActionButton } from '@/components/ui/icon-action-button';
import { Input } from '@/components/ui/input';
import type { FirstContextQuestionId } from '@/domain/chat/first-context';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useChatMemoryReceipt } from '@/hooks/useChatMemoryReceipt';
import { FirstContextMemoryPreview } from './FirstContextMemoryPreview';

type Props = ChatMemorySource & {
  questionId: FirstContextQuestionId | null;
  onAsk: (question: string) => void;
};

export function ChatMemoryFeedback({ questionId, onAsk, ...source }: Props) {
  if (questionId && questionId !== 'preferred_name') {
    return <FirstContextMemoryPreview {...source} questionId={questionId} onAsk={onAsk} />;
  }
  return <MessageChanges key={JSON.stringify([source.sessionId, source.messageId, questionId])}
    source={source} guided={questionId === 'preferred_name'} />;
}

function MessageChanges({ source, guided }: { source: ChatMemorySource; guided: boolean }) {
  const { t } = useTranslation('app');
  const [expanded, setExpanded] = useState(false);
  const receipt = useChatMemoryReceipt(source, guided);
  const { items, failed, refresh } = receipt;
  if (!failed && !items.length) return null;
  const first = items.find((item) => item.state === 'proposed') ?? items[0];
  const extra = items.filter((item) => item !== first);
  return (
    <section className="mt-1 w-full space-y-1 text-xs text-muted-foreground empty:hidden"
      data-testid={guided ? 'first-context-memory-preview' : 'chat-memory-feedback'}>
      {failed ? (
        <div className="flex flex-wrap items-center gap-2">
          <span role="status">{t('chat.memoryChange.failed')}</span>
          <Button type="button" size="xs" variant="ghost" className="px-1" onClick={refresh}>
            {t('chat.firstContextMemory.refresh')}
          </Button>
        </div>
      ) : (expanded ? [first, ...extra] : [first]).map((item) => (
        <ChangeRow key={JSON.stringify([item.change_id, item.version, item.state])} item={item} receipt={receipt}>
          {item === first && extra.length > 0 && (
            <button type="button" className="h-7 hover:underline" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
              {expanded ? t('chat.memoryChange.less') : t('chat.memoryChange.more', { total: extra.length })}
            </button>
          )}
        </ChangeRow>
      ))}
    </section>
  );
}

function ChangeRow({ item, receipt, children }: {
  item: ChatMemoryChange;
  receipt: ReturnType<typeof useChatMemoryReceipt>;
  children: React.ReactNode;
}) {
  const { t } = useTranslation('app');
  const navigate = useAppNavigate();
  const [draft, setDraft] = useState(item.value ?? '');
  const [editing, setEditing] = useState(false);
  const { decide, actionId, failedId, refresh } = receipt;
  const busy = !!actionId;
  const proposed = item.state === 'proposed';
  const address = item.kind === 'address';
  const manual = address && !item.value;
  const canReview = address ? !manual : !!item.text;
  const { actions } = item;
  const label = (() => {
    if (manual) return t('chat.firstContextMemory.unconfirmed');
    if (address) return t(proposed ? 'chat.firstContextMemory.suggestName' : 'chat.firstContextMemory.savedName', { name: item.value });
    if (proposed) return canReview ? t('chat.memoryChange.propose', { value: item.text }) : t('chat.memoryChange.pending');
    if (item.kind === 'stop' || item.kind === 'remember') return t(`chat.memoryChange.${item.kind}`);
    if (!item.text && item.kind === 'profile') return t('chat.memoryChange.updated');
    return [t(`chat.memoryChange.${item.kind}`), item.text].filter(Boolean).join(' · ');
  })();
  const confirm = editing || (canReview && actions.includes('confirm'));
  const submit = () => {
    if (!confirm || busy) return;
    if (!editing) void decide(item, { action: 'confirm' });
    else if (draft.trim()) void decide(item, { action: 'edit', value: draft.trim() });
  };
  const dismiss = t(proposed ? 'chat.memoryChange.later' : 'chat.memoryChange.dismiss');
  return (
    <form className="flex flex-wrap items-center gap-x-1.5 gap-y-1" onSubmit={(event) => {
      event.preventDefault();
      submit();
    }}>
      {editing ? (
        <Input autoFocus maxLength={100} aria-label={t('chat.firstContextMemory.name')} value={draft} className="h-8 max-w-48 text-sm"
          disabled={busy} onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape' && !event.nativeEvent.isComposing) setEditing(false);
          }} />
      ) : label && (
        <span role="status" className="flex min-w-0 items-center gap-1.5 wrap-anywhere">
          {!proposed && !manual && <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
          {label}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-0.5">
        {confirm && (
          <Button type="submit" variant="outline" size="xs" disabled={busy || (editing && !draft.trim())}>
            {t(actionId === item.change_id ? 'chat.firstContextMemory.saving' : 'chat.firstContextMemory.confirm')}
          </Button>
        )}
        {address && !editing && (!proposed || actions.includes('edit')) && (
          <Button type="button" variant="ghost" size="xs" className="px-1 text-muted-foreground" disabled={busy}
            onClick={() => proposed ? setEditing(true) : navigate('/memory/portrait#preferred_form_of_address')}>
            {t(manual ? 'chat.firstContextMemory.setName' : 'chat.firstContextMemory.edit')}
          </Button>
        )}
        {!address && proposed && !canReview && (
          <button type="button" className="h-7 hover:underline" onClick={() => navigate('/memory/pending')}>
            {t('chat.memoryChange.review')}
          </button>
        )}
        {!address && canReview && actions.includes('reject') && (
          <Button type="button" variant="ghost" size="xs" className="px-1 text-muted-foreground" disabled={busy}
            onClick={() => { void decide(item, { action: 'reject' }); }}>
            {t('chat.memoryChange.reject')}
          </Button>
        )}
        {!proposed && !address && (
          <MemoryEvidenceButton target={{ title: label, eventIds: [item.event_id], recordRef: item.assertion_id
            ? { kind: 'assertion', id: item.assertion_id } : { kind: 'event', id: item.event_id } }} onChanged={refresh} />
        )}
        {actions.includes('dismiss') && (
          <IconActionButton variant="ghost" size="icon-sm" label={dismiss} disabled={busy}
            icon={<X aria-hidden="true" className="h-3.5 w-3.5" />}
            className="text-muted-foreground" onClick={() => { void decide(item, { action: 'dismiss' }); }} />
        )}
      </div>
      {children}
      {failedId === item.change_id && <span role="alert" className="text-xs text-destructive">{t('chat.memoryChange.actionFailed')}</span>}
    </form>
  );
}
