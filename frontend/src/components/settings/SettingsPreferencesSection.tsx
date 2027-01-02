import { Check } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { BackgroundDeliveryPanel } from '@/components/connections/BackgroundDeliveryPanel';
import { CenterNotificationPolicy } from '@/components/connections/CenterNotificationPolicy';

import type { SystemConfig } from '@/api/modules/config';
import { LabeledSelectField } from '@/components/settings';
import { DesktopUpdateSection } from '@/components/settings/DesktopUpdateSection';
import { SettingsGroup, SettingsSectionShell } from '@/components/settings/SettingsSectionPrimitives';
import { FieldRow } from '@/components/ui/field-row';
import { elevatedField } from '@/components/ui/field-styles';
import { SecretField } from '@/components/ui/secret-field';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';
import { requestDesktopNotificationPermission } from '@/runtime/desktop-notifications';
import {
  THEME_MODE_OPTIONS,
  THEME_STYLE_OPTIONS,
  useThemeStore,
  type ResolvedTheme,
  type ThemeMode,
  type ThemeStyle,
} from '@/stores/theme';

type StyleSwatchPalette = {
  sidebar: string;
  sidebarActive: string;
  canvas: string;
  composer: string;
  border: string;
  accent: string;
  ink: string;
};

const STYLE_SWATCHES: Record<ThemeStyle, Record<ResolvedTheme, StyleSwatchPalette>> = {
  warm: {
    light: {
      sidebar: '#f3efe9',
      sidebarActive: '#ffffff',
      canvas: '#fcfaf7',
      composer: '#ffffff',
      border: '#e2dcd3',
      accent: '#c25520',
      ink: '#221d1a',
    },
    dark: {
      sidebar: '#1d1c1b',
      sidebarActive: '#3b3835',
      canvas: '#252422',
      composer: '#312e2c',
      border: '#403d3a',
      accent: '#e48258',
      ink: '#ece9e4',
    },
  },
  native: {
    light: {
      sidebar: '#f3f5f8',
      sidebarActive: '#ffffff',
      canvas: '#ffffff',
      composer: '#ffffff',
      border: '#dfe3ea',
      accent: '#1d6ce0',
      ink: '#171b21',
    },
    dark: {
      sidebar: '#15171b',
      sidebarActive: '#30333b',
      canvas: '#1c1e23',
      composer: '#26282e',
      border: '#34373f',
      accent: '#5298f4',
      ink: '#ebecf0',
    },
  },
};

interface SettingsPreferencesSectionProps {
  section: SettingsPreferencesSectionId;
  draftConfig: SystemConfig;
  fakeIpCompatibilityEnabled: boolean | undefined;
  onFakeIpCompatibilityChange: (enabled: boolean) => void;
  draftThemeMode: ThemeMode;
  draftThemeStyle?: ThemeStyle;
  patchDraftConfig: (updater: (draft: SystemConfig) => void) => void;
  onThemePreviewChange: (mode: ThemeMode) => void;
  onThemeStylePreviewChange?: (style: ThemeStyle) => void;
  onLanguageDraftChange: (value: string) => void;
}

export type SettingsPreferencesSectionId = 'appearance' | 'desktop' | 'network' | 'diagnostics' | 'about';

function PreferenceToggleRow({
  label,
  description,
  checked,
  disabled = false,
  onCheckedChange,
}: {
  label: string;
  description?: string;
  checked: boolean;
  disabled?: boolean;
  onCheckedChange: (checked: boolean) => void;
}) {
  return (
    <div className="flex min-h-10 items-center justify-between gap-6 rounded-lg px-1 py-1.5 transition-colors duration-200 hover:bg-[hsl(var(--settings-shell-elevated)/0.34)]">
      <div className="min-w-0">
        <div className="text-sm font-medium leading-6 text-foreground/85">{label}</div>
        {description ? (
          <div className="max-w-2xl text-xs leading-5 text-muted-foreground">
            {description}
          </div>
        ) : null}
      </div>
      <Switch
        aria-label={label}
        checked={checked}
        disabled={disabled}
        onCheckedChange={onCheckedChange}
      />
    </div>
  );
}

export function SettingsPreferencesSection({
  section,
  draftConfig,
  fakeIpCompatibilityEnabled,
  onFakeIpCompatibilityChange,
  draftThemeMode,
  draftThemeStyle = 'warm',
  patchDraftConfig,
  onThemePreviewChange,
  onThemeStylePreviewChange,
  onLanguageDraftChange,
}: SettingsPreferencesSectionProps) {
  const { t } = useTranslation('app');
  const resolvedTheme = useThemeStore((state) => state.resolvedTheme);
  const previewMode: ResolvedTheme = draftThemeMode === 'system' ? resolvedTheme : draftThemeMode;

  const handleDesktopNotificationsChange = (checked: boolean) => {
    patchDraftConfig((draft) => {
      draft.preferences.desktop_notifications_enabled = checked;
    });
    if (!checked) {
      return;
    }
    void requestDesktopNotificationPermission().then((granted) => {
      if (!granted) {
        patchDraftConfig((draft) => {
          draft.preferences.desktop_notifications_enabled = false;
        });
      }
    });
  };

  return (
    <SettingsSectionShell>
      {section === 'appearance' ? (
        <>
          <SettingsGroup title={t('settings.fields.language')}>
            <LabeledSelectField
              label=""
              ariaLabel={t('settings.fields.language')}
              value={draftConfig.preferences.language}
              options={[
                { label: t('language.zhHans', { ns: 'onboarding' }), value: 'zh' },
                { label: t('language.en', { ns: 'onboarding' }), value: 'en' },
              ]}
              onChange={onLanguageDraftChange}
            />
          </SettingsGroup>

          <SettingsGroup
            title={t('settings.fields.theme')}
            description={t('settings.themeDesc')}
          >
            <LabeledSelectField
              label=""
              ariaLabel={t('settings.fields.theme')}
              value={draftThemeMode}
              options={THEME_MODE_OPTIONS.map((mode) => ({
                label: t(`settings.theme.${mode}`),
                value: mode,
              }))}
              onChange={(value) => onThemePreviewChange(value as ThemeMode)}
            />
          </SettingsGroup>

          {onThemeStylePreviewChange ? (
            <SettingsGroup
              title={t('settings.fields.themeStyle')}
              description={t('settings.themeStyleDesc')}
            >
              <div
                role="radiogroup"
                aria-label={t('settings.fields.themeStyle')}
                className="grid max-w-2xl gap-3 sm:grid-cols-2"
              >
                {THEME_STYLE_OPTIONS.map((style) => {
                  const selected = draftThemeStyle === style;
                  const swatch = STYLE_SWATCHES[style][previewMode];
                  return (
                    <button
                      key={style}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      data-testid={`theme-style-option-${style}`}
                      data-preview-mode={previewMode}
                      onClick={() => onThemeStylePreviewChange(style)}
                      className={cn(
                        'group flex flex-col gap-3 rounded-xl border p-3.5 text-left transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                        selected
                          ? 'border-primary bg-[hsl(var(--settings-card))] shadow-[0_1px_4px_hsl(var(--shadow-color)/0.06)] dark:shadow-[0_4px_14px_hsl(var(--shadow-color)/0.28)]'
                          : 'border-[hsl(var(--settings-subnav-border)/0.75)] bg-[hsl(var(--settings-card)/0.72)] hover:border-[hsl(var(--settings-subnav-border))] hover:bg-[hsl(var(--settings-card))]',
                      )}
                    >
                      <div
                        aria-hidden="true"
                        className="flex h-20 w-full overflow-hidden rounded-lg border"
                        style={{ borderColor: swatch.border, backgroundColor: swatch.sidebar }}
                      >
                        <div className="flex w-14 flex-col gap-1.5 p-2">
                          <span className="h-1.5 w-7 rounded-full opacity-25" style={{ backgroundColor: swatch.ink }} />
                          <span className="h-3.5 w-full rounded-sm shadow-xs" style={{ backgroundColor: swatch.sidebarActive }} />
                          <span className="h-1.5 w-8 rounded-full opacity-20" style={{ backgroundColor: swatch.ink }} />
                        </div>
                        <div
                          className="my-1 mr-1 flex flex-1 flex-col justify-between rounded-md border p-2"
                          style={{ backgroundColor: swatch.canvas, borderColor: swatch.border }}
                        >
                          <div className="space-y-1">
                            <span className="block h-1.5 w-3/4 rounded-full opacity-75" style={{ backgroundColor: swatch.ink }} />
                            <span className="block h-1.5 w-1/2 rounded-full opacity-35" style={{ backgroundColor: swatch.ink }} />
                          </div>
                          <div
                            className="flex items-center justify-between rounded-sm border px-1.5 py-1"
                            style={{ backgroundColor: swatch.composer, borderColor: swatch.border }}
                          >
                            <span className="h-1 w-10 rounded-full opacity-25" style={{ backgroundColor: swatch.ink }} />
                            <span className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: swatch.accent }} />
                          </div>
                        </div>
                      </div>
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="text-sm font-semibold text-foreground">
                            {t(`settings.themeStyle.${style}.label`)}
                          </div>
                          <div className="mt-0.5 text-xs leading-5 text-muted-foreground">
                            {t(`settings.themeStyle.${style}.description`)}
                          </div>
                        </div>
                        <span
                          aria-hidden="true"
                          className={cn(
                            'mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border transition-colors',
                            selected
                              ? 'border-primary bg-primary text-primary-foreground'
                              : 'border-border text-transparent',
                          )}
                        >
                          <Check className="h-3 w-3" />
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </SettingsGroup>
          ) : null}

          <SettingsGroup
            title={t('settings.developerMode.title')}
            description={t('settings.developerMode.description')}
          >
            <PreferenceToggleRow
              label={t('settings.developerMode.label')}
              checked={draftConfig.preferences.developer_mode}
              onCheckedChange={(checked) => patchDraftConfig((draft) => {
                draft.preferences.developer_mode = checked;
              })}
            />
          </SettingsGroup>
        </>
      ) : null}

      {section === 'desktop' ? (
        <>
          <SettingsGroup title={t('settings.fields.windowSettings')} description={t('settings.deviceOnly')}>
            <div className="space-y-1.5">
              <PreferenceToggleRow
                label={t('settings.closeToTrayLabel')}
                checked={draftConfig.preferences.close_to_tray_enabled}
                onCheckedChange={(checked) => patchDraftConfig((draft) => {
                  draft.preferences.close_to_tray_enabled = checked;
                })}
              />
              <PreferenceToggleRow
                label={t('settings.skipQuitConfirmationLabel')}
                checked={draftConfig.preferences.skip_quit_confirmation}
                onCheckedChange={(checked) => patchDraftConfig((draft) => {
                  draft.preferences.skip_quit_confirmation = checked;
                })}
              />
            </div>
          </SettingsGroup>

          <SettingsGroup title={t('settings.desktopNotificationsTitle')} description={t('settings.deviceOnly')}>
            <div className="space-y-1.5">
              <PreferenceToggleRow
                label={t('settings.desktopNotificationsLabel')}
                checked={draftConfig.preferences.desktop_notifications_enabled}
                onCheckedChange={handleDesktopNotificationsChange}
              />
              <PreferenceToggleRow
                label={t('settings.desktopNotificationPreviewsLabel')}
                checked={draftConfig.preferences.desktop_notification_previews_enabled}
                onCheckedChange={(checked) => patchDraftConfig((draft) => {
                  draft.preferences.desktop_notification_previews_enabled = checked;
                })}
              />
            </div>
          </SettingsGroup>

          <CenterNotificationPolicy />

          <SettingsGroup title={t('settings.startupSettings')} description={t('settings.deviceOnly')}>
            <div className="space-y-1.5">
              <PreferenceToggleRow
                label={t('settings.autoStartLabel')}
                checked={draftConfig.preferences.auto_start_enabled}
                onCheckedChange={(checked) => patchDraftConfig((draft) => {
                  draft.preferences.auto_start_enabled = checked;
                })}
              />
              <PreferenceToggleRow
                label={t('settings.startMinimizedLabel')}
                checked={draftConfig.preferences.start_minimized}
                onCheckedChange={(checked) => patchDraftConfig((draft) => {
                  draft.preferences.start_minimized = checked;
                })}
              />
            </div>
          </SettingsGroup>
        </>
      ) : null}

      {section === 'network' ? <>
        <SettingsGroup title={t('settings.fields.networkProxy')}>
          <div className="space-y-4">
            <LabeledSelectField
              label=""
              ariaLabel={t('settings.fields.networkProxy')}
              value={draftConfig.network.enabled ? draftConfig.network.proxy_type : 'off'}
              options={[
                { label: t('settings.proxyOff'), value: 'off' },
                { label: 'HTTP', value: 'http' },
                { label: 'SOCKS5', value: 'socks5' },
              ]}
              onChange={(value) => patchDraftConfig((draft) => {
                if (value === 'off') {
                  draft.network.enabled = false;
                } else {
                  draft.network.enabled = true;
                  draft.network.proxy_type = value as 'http' | 'socks5';
                }
              })}
            />
            {draftConfig.network.enabled && (
              <div className="grid gap-4">
                <div className="grid grid-cols-[minmax(0,1fr)_8rem] gap-4">
                  <FieldRow label={t('settings.fields.proxyHost')}>
                    {(attrs) => (
                      <Input
                        {...attrs}
                        density="comfortable"
                        aria-label={t('settings.fields.proxyHost')}
                        value={draftConfig.network.host}
                        placeholder="127.0.0.1"
                        className={elevatedField}
                        onChange={(e) => patchDraftConfig((draft) => {
                          draft.network.host = e.target.value;
                        })}
                      />
                    )}
                  </FieldRow>
                  <FieldRow label={t('settings.fields.proxyPort')}>
                    {(attrs) => (
                      <Input
                        {...attrs}
                        density="comfortable"
                        type="number"
                        aria-label={t('settings.fields.proxyPort')}
                        value={draftConfig.network.port}
                        min={1}
                        max={65535}
                        placeholder="7890"
                        className={cn(elevatedField, 'tabular-nums')}
                        onChange={(e) => patchDraftConfig((draft) => {
                          const port = parseInt(e.target.value, 10);
                          if (!Number.isNaN(port) && port >= 1 && port <= 65535) {
                            draft.network.port = port;
                          }
                        })}
                      />
                    )}
                  </FieldRow>
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <FieldRow label={t('settings.fields.proxyUsername')}>
                    {(attrs) => (
                      <Input
                        {...attrs}
                        density="comfortable"
                        aria-label={t('settings.fields.proxyUsername')}
                        value={draftConfig.network.username ?? ''}
                        placeholder={t('settings.fields.proxyUsername')}
                        className={elevatedField}
                        onChange={(e) => patchDraftConfig((draft) => {
                          draft.network.username = e.target.value;
                        })}
                      />
                    )}
                  </FieldRow>
                  <FieldRow label={t('settings.fields.proxyPassword')}>
                    {(attrs) => (
                      <SecretField
                        {...attrs}
                        density="comfortable"
                        showLabel={t('settings.showSensitiveValue')}
                        hideLabel={t('settings.hideSensitiveValue')}
                        aria-label={t('settings.fields.proxyPassword')}
                        value={draftConfig.network.password ?? ''}
                        placeholder={t('settings.fields.proxyPassword')}
                        className={elevatedField}
                        onChange={(e) => patchDraftConfig((draft) => {
                          draft.network.password = e.target.value;
                        })}
                      />
                    )}
                  </FieldRow>
                </div>
              </div>
            )}
            <PreferenceToggleRow
              label={t('settings.fakeIpCompatibility')}
              description={t('settings.fakeIpCompatibilityDesc')}
              checked={fakeIpCompatibilityEnabled === true}
              disabled={fakeIpCompatibilityEnabled === undefined}
              onCheckedChange={onFakeIpCompatibilityChange}
            />
          </div>
        </SettingsGroup>
      </> : null}

      {section === 'diagnostics' ? <><SettingsGroup
        title={t('settings.diagnostics.title')}
        description={t('settings.diagnostics.description')}
      >
        <PreferenceToggleRow
          label={t('settings.diagnostics.fullContentLoggingLabel')}
          description={t('settings.diagnostics.fullContentLoggingDesc')}
          checked={draftConfig.diagnostics.full_content_logging_enabled}
          onCheckedChange={(checked) => patchDraftConfig((draft) => {
            draft.diagnostics.full_content_logging_enabled = checked;
          })}
        />
      </SettingsGroup><BackgroundDeliveryPanel /></> : null}

      {section === 'about' ? <DesktopUpdateSection /> : null}
    </SettingsSectionShell>
  );
}
