import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2, Pencil, Plus, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { profileApi, type UserProfileProjection } from '@/api/modules/profile';
import {
  toProfileDraft,
  toProfileFieldPatch,
  type ProfileFieldKey,
} from '@/components/profile/profileDraft';
import { ProfileFieldSource } from '@/components/profile/ProfileFieldSource';
import type { PortraitPrefillRequest } from './portraitStarterPrompts';
import { PortraitAddFactRow } from '@/components/memory/portrait/PortraitAddFactRow';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { shouldSubmitOnEnter } from '@/utils/keyboard';

interface IdentityFieldDef {
  key: ProfileFieldKey;
  /** snake_case key used by profile.field_sources */
  sourceKey: string;
  type?: string;
  placeholderKey?: string;
}

const IDENTITY_FIELDS: IdentityFieldDef[] = [
  { key: 'preferredFormOfAddress', sourceKey: 'preferred_form_of_address' },
  { key: 'realName', sourceKey: 'real_name' },
  { key: 'birthDate', sourceKey: 'birth_date', type: 'date' },
  { key: 'homeLocation', sourceKey: 'home_location', placeholderKey: 'homeLocation' },
  {
    key: 'disallowedFormsOfAddress',
    sourceKey: 'disallowed_forms_of_address',
    placeholderKey: 'disallowedForms',
  },
];

/** The portrait heading and inline editor share the same confirmed profile. */
export function usePortraitIdentity() {
  const beginRead = useRequestOwner();
  const [profile, setProfile] = useState<UserProfileProjection | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const loadProfile = useCallback(async (silent = false) => {
    const isCurrent = beginRead('profile');
    if (!silent) setLoading(true);
    try {
      const nextProfile = await profileApi.getMe();
      if (!isCurrent()) return;
      setProfile(nextProfile);
      setLoadFailed(false);
    } catch {
      if (isCurrent() && !silent) setLoadFailed(true);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [beginRead]);

  useEffect(() => {
    void loadProfile();
  }, [loadProfile]);

  const acceptProfile = (nextProfile: UserProfileProjection) => {
    // A read started before the write receipt can no longer update the page.
    beginRead('profile');
    setProfile(nextProfile);
    setLoading(false);
    setLoadFailed(false);
  };

  return { profile, loading, loadFailed: loadFailed || (!loading && !profile), loadProfile, acceptProfile };
}

export const PortraitIdentitySection = ({
  identity,
  addressEditRequest,
  onFactSubmitted,
  onProfileChanged,
  prefillRequest,
}: {
  identity: ReturnType<typeof usePortraitIdentity>;
  addressEditRequest?: string;
  onFactSubmitted?: () => void;
  onProfileChanged?: () => void;
  prefillRequest?: PortraitPrefillRequest | null;
}) => {
  const { t } = useTranslation('app');
  const { profile, loading, loadFailed, loadProfile, acceptProfile } = identity;
  const beginRequest = useRequestOwner();
  const [editingField, setEditingField] = useState<ProfileFieldKey | null>(null);
  const [editValue, setEditValue] = useState('');
  const [savingField, setSavingField] = useState<ProfileFieldKey | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [suggestion, setSuggestion] = useState<ReturnType<typeof toProfileDraft> | null>(null);
  const [showEmptyFields, setShowEmptyFields] = useState(false);
  const activeEdit = useRef<ProfileFieldKey | null>(null);
  const handledRequest = useRef<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const draft = useMemo(() => toProfileDraft(profile), [profile]);

  const { filledFields, emptyFields } = useMemo(() => {
    const filled: IdentityFieldDef[] = [];
    const empty: IdentityFieldDef[] = [];
    for (const field of IDENTITY_FIELDS) {
      (draft[field.key].trim() ? filled : empty).push(field);
    }
    return { filledFields: filled, emptyFields: empty };
  }, [draft]);

  const suggestionItems = useMemo(() => {
    if (!suggestion) return [];
    return IDENTITY_FIELDS.map((field) => ({
      ...field,
      value: suggestion[field.key].trim(),
    })).filter((item) => item.value && item.value !== draft[item.key].trim());
  }, [draft, suggestion]);

  const startEdit = useCallback((field: ProfileFieldKey) => {
    if (savingField || refreshing) return;
    activeEdit.current = field;
    setEditingField(field);
    setEditValue(draft[field]);
  }, [draft, savingField, refreshing]);

  useEffect(() => {
    if (!addressEditRequest || handledRequest.current === addressEditRequest || !profile || savingField || refreshing) return;
    handledRequest.current = addressEditRequest;
    if (draft.preferredFormOfAddress && !activeEdit.current) startEdit('preferredFormOfAddress');
  }, [addressEditRequest, profile, draft.preferredFormOfAddress, savingField, refreshing, startEdit]);

  useEffect(() => {
    if (editingField === 'preferredFormOfAddress' && addressEditRequest) {
      inputRef.current?.scrollIntoView?.({ block: 'center' });
    }
  }, [editingField, addressEditRequest]);

  const cancelEdit = () => {
    activeEdit.current = null;
    setEditingField(null);
    setEditValue('');
  };

  const applyFieldValue = async (field: ProfileFieldKey, value: string) => {
    if (savingField) return;
    const isCurrent = beginRequest('save');
    setSavingField(field);
    try {
      const nextProfile = await profileApi.updateMe(toProfileFieldPatch(field, value));
      if (!isCurrent()) return;
      acceptProfile(nextProfile);
      setSuggestion(null);
      toast.success(t('memory.portrait.identity.saveSuccess'));
      cancelEdit();
      onProfileChanged?.();
    } catch (error: unknown) {
      if (!isCurrent()) return;
      const message = error instanceof Error ? error.message : String(error);
      toast.error(t('memory.portrait.identity.saveFailed', { message }));
      cancelEdit();
    } finally {
      if (isCurrent()) setSavingField(null);
    }
  };

  const commitEdit = (field: ProfileFieldKey, value: string) => {
    // Consume the edit synchronously before a blur can follow Enter or Escape.
    if (activeEdit.current !== field) return;
    activeEdit.current = null;
    if (value.trim() === draft[field].trim()) {
      cancelEdit();
      return;
    }
    void applyFieldValue(field, value);
  };

  const handleRefresh = async () => {
    const isCurrent = beginRequest('suggestions');
    setRefreshing(true);
    try {
      const nextProfile = await profileApi.refreshMe();
      if (!isCurrent()) return;
      setSuggestion(toProfileDraft(nextProfile));
      toast.success(t('memory.portrait.identity.refreshSuccess'));
    } catch (error: unknown) {
      if (!isCurrent()) return;
      const message = error instanceof Error ? error.message : String(error);
      toast.error(t('memory.portrait.identity.saveFailed', { message }));
    } finally {
      if (isCurrent()) setRefreshing(false);
    }
  };

  const renderFieldRow = (field: IdentityFieldDef) => {
    const isEditing = editingField === field.key;
    const isSaving = savingField === field.key;
    const value = draft[field.key].trim();
    return (
      <div
        key={field.key}
        id={field.sourceKey}
        data-testid={`portrait-identity-field-${field.sourceKey}`}
        onBlur={(event) => {
          if (!isEditing) return;
          if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
          commitEdit(field.key, editValue);
        }}
        onKeyDown={(event) => {
          if (isEditing && event.key === 'Escape' && !event.nativeEvent.isComposing) {
            event.preventDefault();
            cancelEdit();
          }
        }}
        className="group grid gap-1 border-b border-[hsl(var(--memory-divider)/0.4)] py-2.5 last:border-b-0 sm:grid-cols-[minmax(7rem,9rem)_minmax(0,1fr)_auto] sm:items-center sm:gap-4"
      >
        <span className="text-xs text-[hsl(var(--memory-muted))]">
          {t(`memory.portrait.identity.fields.${field.key}`)}
        </span>
        {isEditing ? (
          <Input
            autoFocus
            ref={inputRef}
            type={field.type ?? 'text'}
            value={editValue}
            disabled={isSaving}
            aria-label={t(`memory.portrait.identity.fields.${field.key}`)}
            placeholder={
              field.placeholderKey
                ? t(`memory.portrait.identity.placeholders.${field.placeholderKey}`)
                : undefined
            }
            onChange={(event) => setEditValue(event.target.value)}
            onKeyDown={(event) => {
              if (shouldSubmitOnEnter(event, false)) {
                event.preventDefault();
                commitEdit(field.key, editValue);
              }
            }}
            className="h-8 max-w-sm text-sm"
          />
        ) : (
          <span className="flex min-w-0 flex-wrap items-baseline gap-x-3">
            <button
              type="button"
              onClick={() => startEdit(field.key)}
              disabled={refreshing || savingField !== null}
              className="min-w-0 truncate text-left text-[0.95rem] leading-7 text-[hsl(var(--memory-title))] outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.14)]"
            >
              {value || (
                <span className="text-[hsl(var(--memory-muted))]">
                  {t('memory.portrait.identity.empty')}
                </span>
              )}
            </button>
            <ProfileFieldSource profile={profile} fieldKey={field.sourceKey} onChanged={() => {
              void loadProfile();
              onProfileChanged?.();
            }} />
          </span>
        )}
        {!isEditing ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => startEdit(field.key)}
            disabled={refreshing || savingField !== null}
            aria-label={t('memory.portrait.identity.editField', {
              field: t(`memory.portrait.identity.fields.${field.key}`),
            })}
            className="min-h-9 rounded-lg px-2.5 text-[hsl(var(--memory-body))] opacity-0 transition-opacity hover:bg-[hsl(var(--memory-panel-subtle)/0.72)] hover:text-[hsl(var(--memory-title))] focus-visible:opacity-100 group-hover:opacity-100 max-sm:hidden"
          >
            <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        ) : field.key === 'preferredFormOfAddress' && value ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={isSaving}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => commitEdit(field.key, '')}
            className="text-xs text-muted-foreground"
          >
            {t('memory.portrait.identity.clearAddress')}
          </Button>
        ) : null}
      </div>
    );
  };

  return (
    <section data-testid="portrait-identity">
      <header className="flex items-baseline justify-between gap-4">
        <h2 className="text-[13px] font-semibold text-[hsl(var(--memory-title))]">
          {t('memory.portrait.identity.title')}
        </h2>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => void handleRefresh()}
          disabled={refreshing || loading || loadFailed || editingField !== null || savingField !== null}
          className="min-h-9 rounded-lg px-2.5 text-xs text-[hsl(var(--memory-muted))] hover:bg-[hsl(var(--memory-panel-subtle)/0.72)] hover:text-[hsl(var(--memory-title))]"
        >
          {refreshing ? (
            <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : (
            <Sparkles className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
          )}
          {refreshing
            ? t('memory.portrait.identity.refreshing')
            : t('memory.portrait.identity.refresh')}
        </Button>
      </header>

      {loading ? (
        <p role="status" className="mt-4 flex items-center gap-2 text-sm text-[hsl(var(--memory-muted))]">
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          {t('memory.portrait.loading', { defaultValue: '正在读取关于你的内容…' })}
        </p>
      ) : loadFailed ? (
        <div className="mt-4 flex items-center gap-3">
          <p className="text-sm text-[hsl(var(--memory-muted))]">
            {t('memory.portrait.identity.loadFailed')}
          </p>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void loadProfile()}
            className="min-h-9 rounded-lg px-2.5 text-xs text-[hsl(var(--memory-body))] hover:bg-[hsl(var(--memory-panel-subtle)/0.72)] hover:text-[hsl(var(--memory-title))]"
          >
            {t('memory.portrait.identity.retry')}
          </Button>
        </div>
      ) : (
        <div className="mt-3 rounded-xl border border-[hsl(var(--memory-border)/0.55)] bg-[hsl(var(--memory-panel))] px-4 py-1">
          {filledFields.map(renderFieldRow)}
          {emptyFields.length > 0 ? (
            showEmptyFields ? (
              emptyFields.map(renderFieldRow)
            ) : (
              <button
                type="button"
                data-testid="portrait-identity-show-empty"
                onClick={() => setShowEmptyFields(true)}
                className="mt-1 flex min-h-9 items-center gap-1.5 rounded-lg px-1 text-xs text-[hsl(var(--memory-muted))] outline-hidden transition-colors hover:text-[hsl(var(--memory-title))] focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.14)]"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                {t('memory.portrait.identity.completeFields', {
                  fields: emptyFields
                    .map((field) => t(`memory.portrait.identity.fields.${field.key}`))
                    .join(t('memory.portrait.identity.fieldSeparator')),
                })}
              </button>
            )
          ) : null}
        </div>
      )}

      {suggestion ? (
        <div className="mt-4 rounded-lg bg-[hsl(var(--memory-panel-subtle)/0.32)] px-4 py-3">
          <h3 className="text-xs font-semibold text-[hsl(var(--memory-title))]">
            {t('memory.portrait.identity.suggestionsTitle')}
          </h3>
          <p className="mt-1 text-xs leading-5 text-[hsl(var(--memory-muted))]">
            {t('memory.portrait.identity.suggestionsDesc')}
          </p>
          {suggestionItems.length > 0 ? (
            <div className="mt-2 divide-y divide-[hsl(var(--memory-divider)/0.4)]">
              {suggestionItems.map((item) => (
                <div
                  key={item.key}
                  className="grid gap-2 py-2 sm:grid-cols-[minmax(7rem,9rem)_minmax(0,1fr)_auto] sm:items-center"
                >
                  <span className="text-xs text-[hsl(var(--memory-muted))]">
                    {t(`memory.portrait.identity.fields.${item.key}`)}
                  </span>
                  <span className="min-w-0 text-sm text-[hsl(var(--memory-title))]">{item.value}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => void applyFieldValue(item.key, item.value)}
                    disabled={refreshing || savingField !== null || editingField !== null}
                    className="min-h-9 rounded-lg px-2.5 text-[hsl(var(--memory-body))] hover:bg-[hsl(var(--memory-panel-subtle)/0.72)] hover:text-[hsl(var(--memory-title))]"
                  >
                    {t('memory.portrait.identity.applySuggestion')}
                  </Button>
                </div>
              ))}
            </div>
          ) : (
            <p className="mt-2 text-sm text-[hsl(var(--memory-muted))]">
              {t('memory.portrait.identity.suggestionsEmpty')}
            </p>
          )}
        </div>
      ) : null}

      <div className="mt-4">
        <PortraitAddFactRow onSubmitted={onFactSubmitted} prefillRequest={prefillRequest} />
      </div>
    </section>
  );
};

export default PortraitIdentitySection;
