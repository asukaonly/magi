import { isExtensionFieldVisible, type DynamicConfigIssue } from '@/components/config-forms/dynamic-config-specs';
import React from 'react';
import { useTranslation } from 'react-i18next';

import { DynamicConfigField } from '@/components/config-forms/DynamicConfigField';
import type { ExtensionFieldOption, ExtensionFieldSpec } from '@/api/modules/plugins';

type TFunction = (key: string) => string;

const getOptionalTranslation = (t: TFunction, key: string): string | undefined => {
  const translated = t(key);
  return translated === key ? undefined : translated;
};

/**
 * Section title resolution (Phase 4):
 *   1. ``field.section_translated`` (API, per-plugin override from plugin i18n)
 *      — handled at the caller via ``getSectionTitleForFields``.
 *   2. shared host i18n at ``settings.pluginSections.{section}``
 *   3. the raw section key with underscores replaced
 */
const getSharedSectionTitle = (section: string, t: TFunction): string =>
  getOptionalTranslation(t, `settings.pluginSections.${section}`) ?? section.replace(/_/g, ' ');

const getSectionTitleForFields = (
  section: string,
  fields: ExtensionFieldSpec[],
  t: TFunction
): string => {
  const apiOverride = fields.find((field) => field.section_translated)?.section_translated;
  if (apiOverride) {
    return apiOverride;
  }
  return getSharedSectionTitle(section, t);
};

/**
 * Option label resolution (Phase 4):
 *   1. ``option.label_translated`` (API, plugin i18n)
 *   2. raw ``option.label`` (English fallback from the manifest)
 */
const getOptionLabel = (option: ExtensionFieldOption): string =>
  option.label_translated || option.label;

/**
 * Field text resolution (Phase 4):
 *   1. ``field.{property}_translated`` (API, plugin i18n)
 *   2. raw ``fallback`` (English value from the manifest)
 */
const getTranslatedFieldValue = (
  field: ExtensionFieldSpec,
  property: 'label' | 'description' | 'placeholder',
  fallback: string
): string => {
  if (property === 'label' && field.label_translated) {
    return field.label_translated;
  }
  if (property === 'description' && field.description_translated != null) {
    return field.description_translated;
  }
  return fallback;
};

interface PluginSettingsFieldsProps {
  fields: ExtensionFieldSpec[];
  values: Record<string, unknown>;
  onChange: (key: string, value: unknown) => void;
  disabled?: boolean;
  pluginId?: string;
  activeTab?: string;
  compact?: boolean;
  getValidationIssue?: (field: ExtensionFieldSpec) => DynamicConfigIssue | null;
  renderField?: (field: ExtensionFieldSpec) => React.ReactNode;
}

const sortFields = (fields: ExtensionFieldSpec[]) =>
  [...fields].sort((left, right) => {
    const sectionOrder = ['general', 'connection', 'sync', 'filters', 'privacy', 'storage', 'analysis', 'notifications', 'delivery', 'advanced_settings'];
    const leftSection = left.section || 'general';
    const rightSection = right.section || 'general';
    const leftIndex = sectionOrder.indexOf(leftSection);
    const rightIndex = sectionOrder.indexOf(rightSection);
    if (leftSection !== rightSection) {
      if (leftSection === 'advanced_settings') return 1;
      if (rightSection === 'advanced_settings') return -1;
      if (leftIndex !== -1 || rightIndex !== -1) {
        return (leftIndex === -1 ? Number.MAX_SAFE_INTEGER : leftIndex) - (rightIndex === -1 ? Number.MAX_SAFE_INTEGER : rightIndex);
      }
      return leftSection.localeCompare(rightSection);
    }
    return left.order - right.order;
  });


const getSectionNoteForFields = (fields: ExtensionFieldSpec[]): string | undefined =>
  fields.find((field) => field.section_note_translated)?.section_note_translated || undefined;

export const PluginSettingsFields: React.FC<PluginSettingsFieldsProps> = ({
  fields,
  values,
  onChange,
  disabled = false,
  activeTab,
  compact = false,
  getValidationIssue,
  renderField,
}) => {
  const { t } = useTranslation('app');

  const grouped = sortFields(fields).reduce<Record<string, ExtensionFieldSpec[]>>((acc, field) => {
    if (!isExtensionFieldVisible(field, values)) {
      return acc;
    }
    const section = field.section || 'general';
    acc[section] = acc[section] || [];
    acc[section].push(field);
    return acc;
  }, {});

  return (
    <div className="space-y-5">
      {Object.entries(grouped).map(([section, sectionFields]) => {
        const note = getSectionNoteForFields(sectionFields);
        const advanced = section === 'advanced_settings';
        const showTitle = !advanced && (!compact || Object.keys(grouped).length > 1);
        const Section = advanced ? 'details' : 'div';
        return (
          <Section key={section} className={advanced ? 'space-y-3 border-t border-border pt-4' : 'space-y-3'}>
            {advanced ? <summary className="cursor-pointer text-sm font-medium text-muted-foreground">{t('settings.pluginSections.advanced_settings')}</summary> : null}
            {showTitle || note ? <div>
              {showTitle ? (
              <h4 className="text-sm font-medium capitalize text-foreground">
                {getSectionTitleForFields(section, sectionFields, t)}
              </h4>
              ) : null}
              {note ? (
                <p className="mt-1 max-w-3xl text-xs leading-6 text-muted-foreground">{note}</p>
              ) : null}
            </div> : null}
            <div className={compact ? 'grid gap-4' : 'grid gap-4 md:grid-cols-2'}>
              {sectionFields.map((field) => (
                <React.Fragment key={field.key}>
                {renderField?.(field) ?? <DynamicConfigField
                  key={field.type === 'secret' ? activeTab : undefined}
                  spec={{
                    ...field,
                    label: getTranslatedFieldValue(field, 'label', field.label),
                    description: getTranslatedFieldValue(field, 'description', field.description),
                    placeholder: field.placeholder
                      ? getTranslatedFieldValue(field, 'placeholder', field.placeholder)
                      : field.placeholder,
                  }}
                  value={values[field.key] ?? field.default ?? (field.type === 'tags' || (field.type === 'path' && Array.isArray(field.default)) ? [] : '')}
                  onChange={(value) => onChange(field.key, value)}
                  disabled={disabled}
                  validationIssue={getValidationIssue?.(field)}
                  selectOptions={field.options.map((option) => ({
                    label: getOptionLabel(option),
                    value: option.value,
                  }))}
                />}
                </React.Fragment>
              ))}
            </div>
          </Section>
        );
      })}
    </div>
  );
};

export default PluginSettingsFields;
