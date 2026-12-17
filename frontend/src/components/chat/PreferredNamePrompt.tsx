import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { savePreferredName, type NameSuggestion } from './firstContextReceipt';

export function PreferredNamePrompt({ suggestion, onSaved }: {
  suggestion?: NameSuggestion;
  onSaved: (assertionId: string) => void;
}) {
  const { t } = useTranslation('app', { keyPrefix: 'chat.firstContextMemory' });
  const own = useRequestOwner();
  const [draft, setDraft] = useState(suggestion?.name ?? '');
  const [editing, setEditing] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);

  if (dismissed) return null;
  if (!suggestion && !editing) return (
    <button type="button" className="text-xs text-muted-foreground hover:underline" onClick={() => setEditing(true)}>
      {t('setName')}
    </button>
  );

  const save = async () => {
    const name = draft.trim();
    if (!name || saving) return;
    const current = own('save');
    setSaving(true);
    setFailed(false);
    try {
      const id = await savePreferredName(name, suggestion);
      if (current()) onSaved(id);
    } catch {
      if (current()) setFailed(true);
    } finally {
      if (current()) setSaving(false);
    }
  };
  return (
    <form className="flex flex-wrap items-center gap-x-1.5 gap-y-1" onSubmit={(event) => {
      event.preventDefault();
      void save();
    }}>
      {editing ? (
        <Input autoFocus aria-label={t('name')} value={draft} className="h-8 max-w-48 text-sm"
          disabled={saving} onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape' && !event.nativeEvent.isComposing) setDismissed(true);
          }} />
      ) : <span className="min-w-0 break-words">{t('suggestName', { name: draft })}</span>}
      <div className="flex items-center gap-0.5">
        <Button type="submit" variant="outline" size="sm" className="h-7 px-2 text-xs" disabled={!draft.trim() || saving}>
          {t(saving ? 'saving' : 'confirm')}
        </Button>
        {!editing && <Button type="button" variant="ghost" size="sm" className="h-7 px-1 text-xs text-muted-foreground"
          disabled={saving} onClick={() => setEditing(true)}>{t('edit')}</Button>}
        <Button type="button" variant="ghost" size="icon" aria-label={t('dismiss')} disabled={saving}
          className="h-7 w-7 text-muted-foreground" onClick={() => setDismissed(true)}>
          <X aria-hidden="true" className="h-3.5 w-3.5" />
        </Button>
      </div>
      {failed && <span role="alert" className="text-xs text-destructive">{t('saveFailed')}</span>}
    </form>
  );
}
