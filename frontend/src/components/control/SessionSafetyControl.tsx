import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronUp, Loader2, ShieldCheck } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  PermissionMode,
  SessionSettingsBundleDTO,
  getSessionSettings,
  updateSessionSettings,
} from '@/api/modules/control';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';
import {
  CONTROL_PERMISSION_MODES,
  getPermissionModeLabel,
} from './ControlSettingsPanel';

interface SessionSafetyControlProps {
  sessionId: string | null;
  className?: string;
}

function resolvePermissionOverride(
  bundle: SessionSettingsBundleDTO,
  mode: PermissionMode | null,
): PermissionMode | null {
  if (mode === null) {
    return null;
  }
  return mode === bundle.base.permission_mode ? null : mode;
}

function resolvePlanApprovalOverride(
  bundle: SessionSettingsBundleDTO,
  enabled: boolean,
): boolean | null {
  return enabled === bundle.base.plan_approval_required ? null : enabled;
}

export function SessionSafetyControl({
  sessionId,
  className,
}: SessionSafetyControlProps) {
  const { t } = useTranslation('control');
  const [open, setOpen] = useState(false);
  const [bundle, setBundle] = useState<SessionSettingsBundleDTO | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const beginRead = useRequestOwner(sessionId ?? '');
  const load = useCallback(async (silent = false) => {
    const isCurrent = beginRead('settings');
    if (!sessionId) { setBundle(null); return; }
    try {
      const nextBundle = await getSessionSettings(sessionId);
      if (isCurrent()) { setBundle(nextBundle); if (!silent) setError(null); }
    } catch (err) {
      if (isCurrent() && !silent) setError(err instanceof Error ? err.message : String(err));
    }
  }, [sessionId, beginRead]);
  useEffect(() => { setOpen(false); setSaving(false); setBundle(null); void load(); }, [load]);
  useCenterRefresh(() => load(true), ["control"], !saving && Boolean(sessionId));

  useEffect(() => {
    if (!open) {
      return undefined;
    }

    const handlePointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (!rootRef.current?.contains(target) && !panelRef.current?.contains(target)) {
        setOpen(false);
      }
    };

    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
      }
    };

    window.addEventListener('mousedown', handlePointerDown);
    window.addEventListener('keydown', handleEscape);
    return () => {
      window.removeEventListener('mousedown', handlePointerDown);
      window.removeEventListener('keydown', handleEscape);
    };
  }, [open]);

  const selectedMode = useMemo<PermissionMode>(
    () => bundle?.effective.permission_mode ?? 'high_only',
    [bundle],
  );

  const triggerLabel = getPermissionModeLabel(t, selectedMode);

  const applyOverride = async (payload: {
    permission_mode?: PermissionMode | null;
    plan_approval_required?: boolean | null;
  }) => {
    if (!sessionId || !bundle || saving) return false;
    const isCurrent = beginRead('settings');
    setSaving(true);
    setError(null);
    try {
      const nextBundle = await updateSessionSettings(sessionId, { ...payload, revision: bundle.revision });
      if (!isCurrent()) return false;
      setBundle(nextBundle);
      return true;
    } catch (err) {
      if (isCurrent()) {
        const conflict = err != null && typeof err === 'object' && 'status' in err && (err.status === 409 || err.status === 428);
        setError(conflict ? t('settings.changed_on_center') : err instanceof Error ? err.message : String(err));
        if (conflict) {
          try {
            const current = await getSessionSettings(sessionId);
            if (isCurrent()) setBundle(current);
          } catch { /* Keep the rejected snapshot visible until a read succeeds. */ }
        }
      }
      return false;
    } finally {
      if (isCurrent()) setSaving(false);
    }
  };

  const handleModeSelect = async (mode: PermissionMode | null) => {
    if (!bundle) {
      return;
    }
    const saved = await applyOverride({
      permission_mode: resolvePermissionOverride(bundle, mode),
      plan_approval_required: bundle.override?.plan_approval_required ?? null,
    });
    if (saved) setOpen(false);
  };

  const handlePlanApprovalChange = async (checked: boolean) => {
    if (!bundle) {
      return;
    }
    await applyOverride({
      permission_mode: bundle.override?.permission_mode ?? null,
      plan_approval_required: resolvePlanApprovalOverride(bundle, checked),
    });
  };

  const isUsingGlobalMode = bundle?.override?.permission_mode == null;
  const hasSessionOverride = !isUsingGlobalMode || bundle?.override?.plan_approval_required != null;

  return (
    <div ref={rootRef} className={cn('relative', className)}>
      <button
        type="button"
        onClick={() => setOpen((current) => !current)}
        aria-label={t('settings.session_trigger')}
        title={`${t('settings.session_trigger')}: ${triggerLabel}`}
        aria-expanded={open}
        aria-controls={open ? 'chat-session-settings-popover' : undefined}
        disabled={!sessionId}
        className={cn(
          'inline-flex h-8 items-center justify-center rounded-lg text-xs font-medium transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/35 disabled:cursor-not-allowed disabled:opacity-50',
          hasSessionOverride
            ? 'gap-1.5 bg-primary/10 px-2 text-primary hover:bg-primary/15'
            : 'w-8 text-muted-foreground hover:bg-muted/45 hover:text-foreground',
        )}
      >
        <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
        {hasSessionOverride ? (
          <>
            <span>{triggerLabel}</span>
            <ChevronUp className={cn('h-3.5 w-3.5 transition-transform', !open && 'rotate-180')} aria-hidden="true" />
          </>
        ) : null}
      </button>

      {open ? (
        <div
          id="chat-session-settings-popover"
          ref={panelRef}
          data-testid="chat-session-settings-popover"
          className="absolute bottom-full left-0 z-20 mb-2 w-60 rounded-xl border border-border/75 bg-card p-1.5 text-card-foreground shadow-[0_14px_36px_hsl(var(--shadow-color)/0.14)] dark:shadow-[0_18px_48px_hsl(var(--shadow-color)/0.5)]"
        >
          <div className="px-2.5 pb-1.5 pt-1 text-xs font-medium text-muted-foreground">
            {t('settings.session_trigger')}
          </div>

          <div className="space-y-0.5">
            <button
              type="button"
              onClick={() => void handleModeSelect(null)}
              disabled={saving}
              aria-pressed={isUsingGlobalMode}
              className={cn(
                'flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-sm transition-colors hover:bg-muted/55 disabled:cursor-not-allowed disabled:opacity-60',
                isUsingGlobalMode && 'bg-accent/70 text-accent-foreground',
              )}
            >
              <div className="min-w-0">
                <div className="font-medium text-foreground">
                  {t('settings.follow_global')}
                </div>
                <div className="text-[11px] leading-4 text-muted-foreground">
                  {getPermissionModeLabel(t, bundle?.base.permission_mode ?? 'high_only')}
                </div>
              </div>
              {isUsingGlobalMode ? <Check className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" /> : null}
            </button>

            {CONTROL_PERMISSION_MODES.map((mode) => {
              const selected = !isUsingGlobalMode && bundle?.override?.permission_mode === mode;
              return (
                <button
                  type="button"
                  key={mode}
                  onClick={() => void handleModeSelect(mode)}
                  disabled={saving}
                  aria-pressed={selected}
                  className={cn(
                    'flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-sm transition-colors hover:bg-muted/55 disabled:cursor-not-allowed disabled:opacity-60',
                    selected && 'bg-accent/70 text-accent-foreground',
                  )}
                >
                  <span className="font-medium text-foreground">
                    {getPermissionModeLabel(t, mode)}
                  </span>
                  {selected ? <Check className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" /> : null}
                </button>
              );
            })}
          </div>

          <div className="mt-1.5 border-t border-border/60 px-2.5 pb-1 pt-2">
            <div className="flex items-center justify-between gap-3">
              <span className="text-sm font-medium text-foreground">
                {t('settings.plan_approval_required')}
              </span>
              <Switch
                checked={bundle?.effective.plan_approval_required ?? false}
                onCheckedChange={(checked) => void handlePlanApprovalChange(checked)}
                disabled={saving || !bundle}
                data-testid="session-safety-plan-approval-switch"
              />
            </div>
          </div>

          {saving ? (
            <div className="flex items-center gap-2 px-2.5 pb-1 pt-1 text-xs text-muted-foreground">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              {t('settings.applying')}
            </div>
          ) : null}

          {error ? (
            <div className="px-2.5 pb-1 pt-1 text-xs text-destructive">{error}</div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
