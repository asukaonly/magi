import { useState } from 'react';
import { Check, Copy, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Dialog, DialogHeader, DialogTitle, DialogContent, DialogDescription, DialogFooter } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { asEventHandler } from '@/utils/as-event-handler';
import type { PersonaBaseline, PersonaEditImpact } from './personaPresentation';

interface SaveActions {
  baseline: PersonaBaseline | null;
  impact?: PersonaEditImpact;
  hasAlternate: boolean;
  disabled: boolean;
  busy: boolean;
  saving: boolean;
  canCopy: boolean;
  occupied: boolean;
  onCopy: (name: string) => void;
  save: () => Promise<void>;
  reload: () => Promise<void>;
}

export function IdentityImpact({ baseline, impact }: Pick<SaveActions, 'baseline' | 'impact'>) {
  const { t } = useTranslation('app');
  if (!baseline || !impact) return null;
  return <>
    {t('personality.identity.' + impact)}
    {impact !== 'presentation' && baseline.presentation.has_translations &&
      <> {t(baseline.presentation.locale === 'zh' ? 'personality.identity.ownZh' : 'personality.identity.ownEn')}</>}
  </>;
}

/** Keep the same identity by default. A copy always starts a new unsaved form. */
export function PersonaSaveActions({
  baseline, impact, hasAlternate, disabled, busy, saving, canCopy, occupied, onCopy, save, reload,
}: SaveActions) {
  const { t } = useTranslation('app');
  const [action, setAction] = useState<'save' | 'copy' | 'discard'>();
  const [name, setName] = useState('');
  const confirm = impact === 'core' || (impact === 'expression' && baseline?.presentation.has_translations);
  const startCopy = () => { setName(''); setAction('copy'); };
  const close = () => setAction(undefined);
  const commit = asEventHandler(async () => {
    close();
    if (action === 'discard') await reload();
    else if (action === 'copy') onCopy(name);
    else await save();
  });
  const copyButton = baseline && (
    <Button variant="outline" type="button" size="sm" onClick={startCopy}
      disabled={!canCopy || busy || occupied} title={occupied ? t('personality.identity.occupied') : undefined}>
      <Copy size={14} className="mr-1.5" />{t('personality.identity.copy')}
    </Button>
  );

  return <>
    {copyButton}
    {baseline && (impact || hasAlternate ? (
      <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => setAction('discard')}>
        {t('personality.identity.discard')}
      </Button>
    ) : (
      <Button variant="ghost" type="button" size="sm" className="h-8 w-8 px-0 text-muted-foreground"
        aria-label={t('personality.reload')} title={t('personality.reload')} onClick={asEventHandler(reload)} disabled={busy}>
        <RefreshCw size={15} />
      </Button>
    ))}
    <Button type="button" data-testid="personality-save" size="sm" className="rounded-md"
      disabled={disabled} onClick={confirm ? () => setAction('save') : commit}>
      <Check className="mr-2 h-4 w-4" />{saving ? t('personality.saving') : t('personality.save')}
    </Button>
    {action && <Dialog open onOpenChange={open => { if (!open) close(); }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t('personality.identity.' + action + 'Title')}</DialogTitle>
          <DialogDescription>{action === 'save'
            ? <IdentityImpact baseline={baseline} impact={impact} />
            : t('personality.identity.' + action + 'Hint')}</DialogDescription>
        </DialogHeader>
        {action === 'copy' && (
          <label className="block space-y-1 px-6 py-2 text-sm">
            <span>{t('personality.identity.newName')}</span>
            <Input autoFocus value={name} onChange={event => setName(event.target.value)} />
          </label>
        )}
        <DialogFooter className="flex-wrap gap-y-2">
          <Button type="button" variant="ghost" onClick={close}>{t('personality.cancel')}</Button>
          {action === 'save' && copyButton}
          <Button type="button" variant={action === 'discard' ? 'destructive' : 'default'}
            disabled={busy || (action === 'save' && disabled) || (action === 'copy' && (!canCopy || occupied || !name.trim()))}
            onClick={commit}>{t('personality.identity.' + action + 'Confirm')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>}
  </>;
}
