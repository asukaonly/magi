import { asEventHandler } from '@/utils/as-event-handler';
import React from 'react';
import { useTranslation } from 'react-i18next';
import {
  Check,
  Loader2,
  Plus,
  Trash2,
  Upload,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import type { LanguageCode } from '@/api/modules/config';
import { IdentityImpact, PersonaSaveActions } from './authoring/PersonaSaveActions';
import { editImpact, mentionsPreviousName } from './authoring/personaPresentation';
import { PersonaReferenceSources } from './authoring/PersonaReferenceSources';
import { PersonaWorkbench } from './trial/PersonaWorkbench';
import { SettingsPersonaCreator } from './authoring/SettingsPersonaCreator';
import { isFreeform } from './authoring/freeform';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { cn } from '@/lib/utils';
import { personasApi } from '@/api/modules/personas';
import PersonalityDetailEditor from '@/components/PersonalityDetailEditor';
import { PersonaRelationshipCard } from './PersonaRelationshipCard';
import { PersonaThoughts } from './PersonaThoughts';
import {
  usePersonality,
  getInitials,
} from '@/hooks';

interface PersonalityModernProps {
  embedded?: boolean;
  authoringLocale: LanguageCode;
}

const PersonalityModern: React.FC<PersonalityModernProps> = ({ embedded = false, authoringLocale }) => {
  const { t } = useTranslation('app');
  const avatarInputRef = React.useRef<HTMLInputElement | null>(null);
  const [uploadingAvatar, setUploadingAvatar] = React.useState(false);
  const [avatarBroken, setAvatarBroken] = React.useState(false);
  const [avatarHover, setAvatarHover] = React.useState(false);

  const {
    // State
    config,
    baseline,
    list,
    currentId,
    selectedId,
    isNewMode,
    loading,
    loadError,
    retrying,
    detailReady,
    canSavePersona,
    missingFields,
    saving,
    conflict,
    generating,
    creation,
    hasNewDraft,
    hasAlternate,
    switchAuthoringMode,
    switching,
    selectedInfo,
    switchPrompt,

    // Actions
    patch, restoreDraft, canUndo, undo,
    selectPersonality,
    startNewPersonality, copyPersonality,
    cancelNewPersonality,
    save,
    switchPersonality,
    confirmSwitchPersonality,
    cancelSwitchPersonality,
    deleteConfirmOpen,
    requestDeletePersonality,
    confirmDeletePersonality,
    cancelDeletePersonality,
    reload,
    retryLoad,
  } = usePersonality({ authoringLocale });

  // Reset broken state whenever the selected persona or its avatar changes.
  // Watching the config avatar handles the race condition where the old
  // persona's broken avatar fires onError before the new config loads.
  const beginRequest = useRequestOwner(selectedId);
  const avatarValue = config.avatar || '';
  React.useEffect(() => {
    setAvatarBroken(false);
  }, [selectedId, avatarValue]);

  const busy = generating || uploadingAvatar || saving || loading;
  const freeform = isFreeform(config);
  const allowGeneration = creation && !creation.draft.copy;
  const impact = baseline && canSavePersona ? editImpact(baseline, config) : undefined;
  const detailHeader = React.useRef<HTMLDivElement>(null);
  const acceptedRevision = creation?.draft.origin ? creation.draft.creation.revision : null;
  React.useEffect(() => {
    // A long reference form can leave the save action outside the scroll viewport.
    if (acceptedRevision !== null) detailHeader.current?.scrollIntoView?.({ block: 'nearest' });
  }, [acceptedRevision]);

  const detailTitle = isNewMode
    ? (config.name || t('personality.newPersonality'))
    : (config.name || selectedInfo?.displayName || t('personality.title'));
  let detailDescription = config.description || selectedInfo?.subtitle || t('settings.personalityDesc');
  if (freeform && missingFields.length) {
    detailDescription = config.name.trim() && config.identity_core.identity_statement.trim()
      ? missingFields[0] : t('personality.freeform.required');
  } else if (creation) {
    if (creation.draft.creation.description.trim()) detailDescription = t('personality.pendingDescription');
    else if (missingFields.length && creation.draft.authoredFields.length) {
      detailDescription = t('personality.validation.missing', { fields: missingFields.join(', ') });
    } else detailDescription = canSavePersona ? config.description || t('personality.draftReady') : t('personality.newPersonalityDesc');
  }
  const avatarUrl = avatarValue && !avatarBroken ? personasApi.getAvatarUrl(avatarValue) : '';

  const handleAvatarUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;

    const isCurrent = beginRequest('avatar');
    setUploadingAvatar(true);
    try {
      const response = await personasApi.uploadAvatar(file);
      if (!isCurrent()) return;
      const nextAvatar = response.data?.url || response.data?.filename;
      if (!nextAvatar) {
        return;
      }

      patch((draft) => {
        draft.avatar = nextAvatar;
      });
      setAvatarBroken(false);
    } catch (error) {
      if (isCurrent()) toast.error((error as Error)?.message || t('personality.avatarUploadFailed'));
    } finally {
      if (isCurrent()) {
        setUploadingAvatar(false);
        event.target.value = '';
      }
    }
  };

  return (
    <div className={cn('flex h-full min-h-0 flex-col overflow-hidden', embedded ? 'bg-transparent' : 'bg-background')}>
      {/* Title row */}
      {!embedded ? (
        <div className="border-b border-border/20 px-6 py-5">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-foreground">
              {t('personality.title')}
            </h1>
            <p className="mt-1 text-sm text-muted-foreground">
              {t('settings.personalityDesc')}
            </p>
          </div>
        </div>
      ) : null}

      <div className={cn('flex-1 overflow-y-auto', embedded ? 'px-5 py-4' : 'p-6')}>
        <div className={cn('w-full space-y-3', embedded ? 'max-w-none' : 'mx-auto max-w-[1080px]')}>
          {conflict ? <p role="alert" className="rounded-md border border-status-warning/35 status-warning p-3 text-sm">{t(isNewMode ? 'personality.createConflict' : 'personality.conflict')}</p> : null}
          {loadError ? <InlineLoadError message={t('personality.loadFailed')} onRetry={asEventHandler(retryLoad)} retrying={retrying} /> : null}
          <section className="space-y-3">
            <div className="flex gap-2 overflow-x-auto pb-1">
              <button
                type="button"
                data-testid="personality-create-card"
                disabled={saving || uploadingAvatar}
                onClick={startNewPersonality}
                className={cn(
                  'group flex h-[78px] w-[76px] shrink-0 flex-col items-center justify-center gap-2 rounded-lg text-xs font-medium transition',
                  isNewMode
                    ? 'bg-primary/10 text-foreground shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.22)]'
                    : 'text-muted-foreground hover:bg-background/70 hover:text-foreground'
                )}
              >
                <div
                  className={cn(
                    'flex h-10 w-10 items-center justify-center rounded-md border border-dashed transition',
                    isNewMode
                      ? 'border-primary/40 bg-background text-primary'
                      : 'border-border/60 bg-background/50 text-muted-foreground group-hover:border-primary/30 group-hover:text-primary'
                  )}
                >
                  <Plus className="h-5 w-5" />
                </div>
                <span className="w-full truncate px-1 text-center">{t(hasNewDraft && !isNewMode ? 'personality.resumeDraft' : 'personality.create')}</span>
              </button>

              {list.map((item) => {
                const isSelected = item.id === selectedId;
                const isCurrent = item.id === currentId;
                const initials = getInitials(item.displayName);
                const selectorAvatarValue =
                  item.id === selectedId ? (avatarValue || item.avatar || '') : (item.avatar || '');
                const selectorAvatarUrl =
                  selectorAvatarValue && !(item.id === selectedId && avatarBroken)
                    ? personasApi.getAvatarUrl(selectorAvatarValue)
                    : '';

                return (
                  <button
                    key={item.id}
                    type="button"
                    disabled={saving || uploadingAvatar}
                    onClick={() => selectPersonality(item.id)}
                    className={cn(
                      'group flex h-[78px] w-[76px] shrink-0 flex-col items-center justify-center gap-2 rounded-lg text-xs font-medium transition',
                      isSelected
                        ? 'bg-primary/10 text-foreground shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.22)]'
                        : 'text-muted-foreground hover:bg-background/70 hover:text-foreground'
                    )}
                  >
                    <div
                      className={cn(
                        'relative flex h-10 w-10 items-center justify-center overflow-hidden rounded-md bg-background/70 text-sm font-semibold shadow-[inset_0_0_0_1px_hsl(var(--border)/0.35)] transition',
                        isSelected ? 'text-primary shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.28)]' : 'text-muted-foreground'
                      )}
                    >
                      {selectorAvatarUrl ? (
                        <ProtectedImage
                          src={selectorAvatarUrl}
                          alt={item.displayName}
                          eager
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <span>{initials}</span>
                      )}
                      {isCurrent ? (
                        <span className="absolute right-0.5 top-0.5 flex h-4 w-4 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-xs">
                          <Check className="h-2.5 w-2.5" />
                        </span>
                      ) : null}
                    </div>
                    <span className="w-full truncate px-1 text-center">{item.displayName}</span>
                  </button>
                );
              })}
            </div>

            {detailReady ? <div ref={detailHeader} className="flex flex-wrap items-center gap-3 rounded-lg bg-[hsl(var(--settings-shell-elevated)/0.58)] px-4 py-3">
              <div className="flex min-w-0 flex-[1_1_14rem] items-start gap-3">
                <input
                  ref={avatarInputRef}
                  data-testid="personality-avatar-input"
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  className="hidden"
                  onChange={(event) => {
                    void handleAvatarUpload(event);
                  }}
                />
                <button
                  type="button"
                  onClick={() => avatarInputRef.current?.click()}
                  onMouseEnter={() => setAvatarHover(true)}
                  onMouseLeave={() => setAvatarHover(false)}
                  onFocus={() => setAvatarHover(true)}
                  onBlur={() => setAvatarHover(false)}
                  disabled={uploadingAvatar || saving || generating}
                  className={cn(
                    'relative flex h-16 w-16 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-background/80 text-lg font-semibold text-foreground shadow-[inset_0_0_0_1px_hsl(var(--border)/0.24)] transition hover:bg-background hover:shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.22)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/20 disabled:cursor-not-allowed disabled:opacity-70'
                  )}
                  aria-label={t('personality.actions.uploadAvatar')}
                >
                  {avatarUrl ? (
                    <ProtectedImage
                      src={avatarUrl}
                      alt={detailTitle}
                      eager
                      className="h-full w-full object-cover"
                      onError={() => setAvatarBroken(true)}
                      onProtectedAccessError={() => setAvatarBroken(true)}
                    />
                  ) : (
                    <span className={cn('transition', avatarHover && 'text-primary')}>
                      {uploadingAvatar ? <Loader2 className="h-5 w-5 animate-spin" /> : getInitials(detailTitle)}
                    </span>
                  )}
                  <span
                    className={cn(
                      'pointer-events-none absolute inset-0 flex items-center justify-center bg-background/70 text-foreground opacity-0 backdrop-blur-[1px] transition',
                      (avatarHover || uploadingAvatar) && 'opacity-100'
                    )}
                  >
                    {uploadingAvatar ? (
                      <Loader2 className="h-5 w-5 animate-spin" />
                    ) : (
                      <Upload className="h-5 w-5" />
                    )}
                  </span>
                </button>

                <div className="min-w-0 flex-1">
                  {isNewMode ? (
                    <p className="text-xs font-medium text-muted-foreground">
                      {t('personality.creating')}
                    </p>
                  ) : null}
                  <div className="mt-1 flex flex-wrap items-center gap-2">
                    <h2 className="truncate text-2xl font-semibold tracking-tight text-foreground">
                      {detailTitle}
                    </h2>
                    {!isNewMode && selectedId === currentId ? (
                      <span className="inline-flex items-center rounded-full bg-primary/10 px-2.5 py-0.5 text-[11px] font-medium text-primary shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.18)]">
                        {t('personality.current')}
                      </span>
                    ) : null}
                  </div>
                  <p className={cn('mt-1 text-sm leading-6 text-muted-foreground', (!isNewMode || !missingFields.length) && 'line-clamp-2')}>
                    {detailDescription}
                  </p>
                </div>
              </div>

              <div className="ml-auto flex flex-wrap justify-end gap-2">
                {!isNewMode && selectedId !== currentId && (
                  <Button
                    onClick={asEventHandler(switchPersonality)}
                    disabled={switching}
                    size="sm"
                    className="rounded-md"
                  >
                    <Check className="mr-2 h-4 w-4" />
                    {switching ? t('personality.switching') : t('personality.switch')}
                  </Button>
                )}
                {isNewMode ? (
                  <Button
                    variant="outline"
                    disabled={saving || uploadingAvatar}
                    onClick={cancelNewPersonality}
                    size="sm"
                    className="rounded-md"
                  >
                    {t('personality.discardDraft')}
                  </Button>
                ) : null}
                <PersonaSaveActions key={selectedId + '/' + baseline?.revision}
                  baseline={baseline} busy={busy} saving={saving} impact={impact}
                  hasAlternate={hasAlternate} disabled={!canSavePersona || busy || conflict || Boolean(missingFields.length)}
                  save={save} reload={reload}
                  canCopy={!missingFields.length} occupied={hasNewDraft} onCopy={copyPersonality}
                />
                {!isNewMode && (
                  <Button
                    variant="ghost"
                    aria-label={t('personality.delete')}
                    title={t('personality.delete')}
                    onClick={requestDeletePersonality}
                    disabled={selectedId === currentId || saving || uploadingAvatar}
                    size="sm"
                    className="h-8 w-8 px-0 text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 size={15} />
                  </Button>
                )}
              </div>
            </div> : null}
            {baseline && impact && <p role="status" className="text-xs leading-5 text-muted-foreground">
              <IdentityImpact baseline={baseline} impact={impact} />
            </p>}
            {creation?.draft.copy && <p role="status" className="text-xs leading-5 text-muted-foreground">
              {t('personality.identity.fresh')}
              {mentionsPreviousName(config, creation.draft.copy.originalName) && (
                <> {t('personality.checkName', { name: creation.draft.copy.originalName })}</>
              )}
            </p>}
            {baseline && hasNewDraft && <p className="text-xs text-muted-foreground">{t('personality.identity.occupied')}</p>}
            {hasAlternate && <p className="text-xs text-muted-foreground">{t('personality.freeform.switchHint')}</p>}
          </section>
          {loading ? (
            <div className="flex min-h-[360px] items-center justify-center rounded-lg bg-[hsl(var(--settings-shell-elevated)/0.42)]">
              <Loader2 className="h-6 w-6 animate-spin text-primary" />
            </div>
          ) : detailReady ? (
            <PersonaWorkbench key={creation?.draft.creation.draftId ?? selectedId + '/' + baseline?.revision}
              creation={creation?.draft}
              locale={baseline?.presentation.locale ?? creation?.draft.creation.authoringLocale ?? authoringLocale}
              draft={{ config, authoredFields: creation?.draft.authoredFields }} baseline={baseline}
              blocked={busy || conflict || Boolean(missingFields.length || creation?.draft.creation.description.trim())}
              missingFields={missingFields} busy={busy} undo={undo} canUndo={canUndo} restoreDraft={restoreDraft}>
              {(!freeform || hasAlternate) && (
                <SegmentedControl
                  label={t('personality.freeform.mode')}
                  value={freeform ? 'freeform' : 'structured'}
                  options={[
                    { value: 'structured', label: t(allowGeneration ? 'personality.freeform.assisted' : 'personality.freeform.structured') },
                    { value: 'freeform', label: t('personality.freeform.write') },
                  ]}
                  onChange={switchAuthoringMode}
                  disabled={busy}
                  size="sm"
                />
              )}
              {allowGeneration && !freeform && (
                <SettingsPersonaCreator
                  key={creation.draft.creation.draftId}
                  session={creation}
                  locale={authoringLocale}
                  disabled={saving || uploadingAvatar}
                />
              )}

              {!isNewMode && selectedId && detailReady ? (
                <>
                  {baseline?.referenceDossier && <PersonaReferenceSources dossier={baseline.referenceDossier} />}
                  <PersonaRelationshipCard key={`rel-${selectedId}`} personaId={selectedId} />
                  <PersonaThoughts key={selectedId} personaId={selectedId} canDiscuss={selectedId === currentId} />
                </>
              ) : null}
              <fieldset disabled={generating || saving} className="min-w-0 pt-1">
                <PersonalityDetailEditor
                  key={(creation?.draft.creation.revision ?? selectedId) + '/' + freeform}
                  config={config}
                  nameActions={baseline && (
                    <div className="flex flex-wrap items-center gap-x-3 text-xs text-muted-foreground">
                      {config.name !== baseline.presentation.default_name && (
                        <button type="button" className="text-primary hover:underline"
                          onClick={() => patch(draft => { draft.name = baseline.presentation.default_name; })}>
                          {t('personality.resetName', { name: baseline.presentation.default_name })}
                        </button>
                      )}
                      {config.name !== baseline.config.name && baseline.presentation.has_translations && (
                        <span>{t(baseline.presentation.locale === 'zh' ? 'personality.chineseName' : 'personality.englishName')}</span>
                      )}
                      {mentionsPreviousName(config, baseline.config.name) && (
                        <span role="status">{t('personality.checkName', { name: baseline.config.name })}</span>
                      )}
                    </div>
                  )}
                  patch={patch}
                  t={t}
                />
              </fieldset>
            </PersonaWorkbench>
          ) : null}
        </div>
      </div>

      <Dialog
        open={Boolean(switchPrompt)}
        onOpenChange={(open) => {
          if (!open && !switching) {
            cancelSwitchPersonality();
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('personality.switchPromptTitle')}</DialogTitle>
            <DialogDescription>
              {switchPrompt
                ? t('personality.switchConfirm', {
                    from: switchPrompt.fromName,
                    to: switchPrompt.toName,
                  })
                : ''}
            </DialogDescription>
          </DialogHeader>
          <div className="px-6 pb-2">
            <div className="rounded-2xl border border-primary/20 bg-primary/5 px-4 py-4 text-sm leading-7 text-foreground">
              {switchPrompt?.phrase}
            </div>
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={cancelSwitchPersonality}
              disabled={switching}
            >
              {t('personality.cancel')}
            </Button>
            <Button
              type="button"
              onClick={() => {
                void confirmSwitchPersonality();
              }}
              disabled={switching}
            >
              {switching ? t('personality.switching') : t('personality.confirmSwitch')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={deleteConfirmOpen} onOpenChange={(open) => { if (!open) cancelDeletePersonality(); }}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('personality.deleteTitle')}</DialogTitle>
            <DialogDescription>
              {t('personality.deleteConfirm', { name: selectedInfo?.displayName || '' })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={cancelDeletePersonality}>
              {t('personality.cancel')}
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => { void confirmDeletePersonality(); }}
            >
              {t('personality.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default PersonalityModern;
