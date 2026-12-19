import { Checkbox } from '@/components/ui/checkbox';
import { asEventHandler } from '@/utils/as-event-handler';
import React, { useCallback, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { File, FolderOpen, Plus, X } from 'lucide-react';

import { SelectField } from '@/components/config-forms/fields';
import { FieldRow } from '@/components/ui/field-row';
import { SecretField } from '@/components/ui/secret-field';
import { Textarea } from '@/components/ui/textarea';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { normalizeDynamicSpec, validateDynamicConfigValue, type DynamicConfigSpec, type DynamicConfigIssue } from '@/components/config-forms/dynamic-config-specs';
import { isRecord, isStringArray } from '@/utils/value-guards';
import { pickCenterDirectory, pickCenterFile } from '@/runtime/center-files';

interface DynamicConfigFieldProps {
  spec: DynamicConfigSpec;
  value: unknown;
  onChange: (value: unknown) => void;
  disabled?: boolean;
  providerName?: string;
  selectOptions?: Array<{ label: string; value: string; disabled?: boolean }>;
  validationIssue?: DynamicConfigIssue | null;
}

export const DynamicConfigField: React.FC<DynamicConfigFieldProps> = ({
  spec,
  value,
  onChange,
  disabled = false,
  providerName,
  selectOptions,
  validationIssue: ownedValidationIssue,
}) => {
  const { t } = useTranslation('app');
  const fieldId = useId();
  const [tagInput, setTagInput] = useState('');
  const [pickerFailed, setPickerFailed] = useState(false);
  const normalized = normalizeDynamicSpec(spec, providerName);
  const effectiveValue = value === undefined ? normalized.defaultValue : value;
  const validationIssue = ownedValidationIssue === undefined
    ? validateDynamicConfigValue(spec, effectiveValue) : ownedValidationIssue;

  const handleChange = useCallback(
    (newValue: unknown) => {
      if (!disabled) {
        onChange(newValue);
      }
    },
    [disabled, onChange]
  );

  const renderLabel = () => (
    <span id={`${fieldId}-label`} className="text-sm font-medium">
      {normalized.label}
      {normalized.required ? <span className="ml-1 text-destructive">*</span> : null}
    </span>
  );

  const error = validationIssue ? t(`settings.dynamicValidation.${validationIssue}`) : undefined;
  if (['secret', 'number', 'string', 'json'].includes(normalized.inputKind)) {
    return (
      <FieldRow id={fieldId} label={renderLabel()} error={error} hint={normalized.description}>
        {(attrs) => {
          const common = {
            ...attrs,
            disabled: disabled || normalized.readOnly,
            'aria-required': normalized.required,
            placeholder: normalized.placeholder,
          };
          if (normalized.inputKind === 'number') {
            return (
              <Input
                {...common}
                type="number"
                min={normalized.minimum}
                max={normalized.maximum}
                value={typeof effectiveValue === 'number' || typeof effectiveValue === 'string' ? effectiveValue : ''}
                onChange={(event) => handleChange(event.target.value === '' ? '' : Number(event.target.value))}
              />
            );
          }
          if (normalized.inputKind === 'json') {
            return (
              <Textarea
                {...common}
                value={typeof value === 'string' ? value : typeof value === 'object' && value !== null ? JSON.stringify(value, null, 2) : ''}
                onChange={(event) => {
                  const draft = event.target.value;
                  try {
                    const parsed: unknown = JSON.parse(draft);
                    handleChange(isRecord(parsed) ? parsed : draft);
                  } catch {
                    // Preserve the draft; save validation rejects it until it is an object.
                    handleChange(draft);
                  }
                }}
                placeholder={normalized.placeholder || '{}'}
                rows={3}
                className="font-mono text-xs"
              />
            );
          }
          const text = {
            ...common,
            value: typeof value === 'string' ? value : '',
            onChange: (event: React.ChangeEvent<HTMLInputElement>) => handleChange(event.target.value),
          };
          if (normalized.inputKind === 'secret') {
            return (
              <SecretField
                key={'key' in spec ? spec.key : spec.path}
                {...text}
                showLabel={t('settings.showSensitiveValue')}
                hideLabel={t('settings.hideSensitiveValue')}
                placeholder={normalized.placeholder || (value ? '•••••••••' : undefined)}
              />
            );
          }
          return <Input {...text} />;
        }}
      </FieldRow>
    );
  }

  const renderField = () => {
    if (normalized.inputKind === 'boolean') {
      return (
        <label className="flex items-center justify-between">
          {renderLabel()}
          <Switch
            aria-label={normalized.label}
            checked={value === true}
            onCheckedChange={handleChange}
            disabled={disabled || normalized.readOnly}
          />
        </label>
      );
    }

    if (normalized.inputKind === 'select') {
      const options = selectOptions ?? (normalized.enumValues || []).map((item) => ({
        label: String(item),
        value: String(item),
      }));

      return (
        <label className="flex flex-col gap-2">
          {renderLabel()}
          <SelectField
            ariaLabel={normalized.label}
            value={String(value ?? normalized.defaultValue ?? '')}
            onChange={handleChange}
            options={options}
            placeholder={normalized.placeholder || t('settings.selectPlaceholder')}
            disabled={disabled || normalized.readOnly}
            allowEmpty={!normalized.required}
          />
        </label>
      );
    }

    if (normalized.inputKind === 'path') {
      const selectedPath = typeof value === 'string' ? value : '';
      const isDirectory = normalized.pathKind === 'directory';
      const browseLabel = t(isDirectory ? 'settings.browseFolder' : 'settings.browseFile');
      const emptyLabel = t(isDirectory ? 'settings.noFolderSelected' : 'settings.noFileSelected');
      const clearLabel = t(
        isDirectory ? 'settings.clearFolderSelection' : 'settings.clearFileSelection',
      );
      const PathIcon = isDirectory ? FolderOpen : File;
      const handleBrowse = async () => {
        setPickerFailed(false);
        try {
          const selected = isDirectory
            ? await pickCenterDirectory(selectedPath || undefined)
            : await pickCenterFile(selectedPath || undefined);
          if (selected) {
            handleChange(selected);
          }
        } catch {
          setPickerFailed(true);
        }
      };

      return (
        <div className="space-y-2">
          {renderLabel()}
          <div className="flex min-w-0 gap-2">
            <button
              type="button"
              onClick={asEventHandler(handleBrowse)}
              disabled={disabled || normalized.readOnly}
              aria-label={`${normalized.label}: ${browseLabel}`}
              className="flex h-10 min-w-0 flex-1 items-center gap-2 rounded-md border border-input bg-background px-3 text-left text-sm transition-colors hover:border-primary/60 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <PathIcon className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span
                className={selectedPath ? 'min-w-0 flex-1 truncate' : 'min-w-0 flex-1 text-muted-foreground'}
                title={selectedPath || undefined}
              >
                {selectedPath || emptyLabel}
              </span>
              <span className="shrink-0 text-xs font-medium text-primary">
                {browseLabel}
              </span>
            </button>
            {selectedPath && !normalized.required && !disabled && !normalized.readOnly ? (
              <button
                type="button"
                onClick={() => handleChange('')}
                aria-label={`${normalized.label}: ${clearLabel}`}
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md border border-input text-muted-foreground transition-colors hover:border-destructive/50 hover:text-destructive"
              >
                <X className="h-4 w-4" />
              </button>
            ) : null}
          </div>
        </div>
      );
    }

    if (normalized.inputKind === 'path_list') {
      const paths: string[] = isStringArray(value) ? value : [];
      const handleBrowse = async () => {
        setPickerFailed(false);
        try {
          const selected = await pickCenterDirectory(paths[paths.length - 1] ?? undefined);
          if (selected && !paths.includes(selected)) {
            handleChange([...paths, selected]);
          }
        } catch {
          setPickerFailed(true);
        }
      };
      const handleRemove = (index: number) => {
        handleChange(paths.filter((_, itemIndex) => itemIndex !== index));
      };
      return (
        <div className="space-y-2">
          {renderLabel()}
          {paths.length > 0 && (
            <div className="space-y-1.5">
              {paths.map((path, index) => (
                <div key={index} className="flex items-center gap-2 rounded-md border border-input bg-background px-3 py-1.5 text-sm">
                  <FolderOpen className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="flex-1 truncate" title={path}>{path}</span>
                  {!disabled && !normalized.readOnly && (
                    <button
                      type="button"
                      aria-label={t('settings.removeArrayItem', { item: path })}
                      onClick={() => handleRemove(index)}
                      className="shrink-0 text-muted-foreground hover:text-destructive"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
          {!disabled && !normalized.readOnly && (
            <button
              type="button"
              onClick={asEventHandler(handleBrowse)}
              className="flex items-center gap-1.5 rounded-md border border-dashed border-input px-3 py-1.5 text-sm text-muted-foreground transition-colors hover:border-primary hover:text-foreground"
            >
              <Plus className="h-3.5 w-3.5" />
              {normalized.placeholder || t('settings.browseFolder')}
            </button>
          )}
        </div>
      );
    }

    if (normalized.inputKind === 'checkbox_group') {
      const selected: string[] = isStringArray(value) ? value : [];
      const options = selectOptions ?? (normalized.enumValues || []).map((optionValue) => ({
        label: String(optionValue),
        value: String(optionValue),
      }));
      const handleToggle = (optionValue: string) => {
        if (selected.includes(optionValue)) {
          handleChange(selected.filter((selectedValue) => selectedValue !== optionValue));
        } else {
          handleChange([...selected, optionValue]);
        }
      };
      return (
        <div className="space-y-2">
          {renderLabel()}
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {options.map((option) => (
              <label key={option.value} className="flex cursor-pointer items-center gap-2 text-sm">
                <Checkbox
                  checked={selected.includes(option.value)}
                  onChange={() => handleToggle(option.value)}
                  disabled={disabled || normalized.readOnly}
                />
                {option.label}
              </label>
            ))}
          </div>
        </div>
      );
    }

    if (normalized.inputKind === 'array') {
      const tags: string[] = isStringArray(value) ? value : [];
      const handleAdd = () => {
        const trimmed = tagInput.trim();
        if (trimmed && !tags.includes(trimmed)) {
          handleChange([...tags, trimmed]);
        }
        setTagInput('');
      };
      const handleKeyDown = (event: React.KeyboardEvent) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          handleAdd();
        }
      };
      const handleRemoveTag = (index: number) => {
        handleChange(tags.filter((_, itemIndex) => itemIndex !== index));
      };
      return (
        <div className="space-y-2">
          {renderLabel()}
          {tags.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {tags.map((tag, index) => (
                <span
                  key={index}
                  className="inline-flex items-center gap-1 rounded-full bg-secondary px-2.5 py-0.5 text-xs font-medium text-secondary-foreground"
                >
                  {tag}
                  {!disabled && !normalized.readOnly && (
                    <button
                      type="button"
                      aria-label={t('settings.removeArrayItem', { item: tag })}
                      onClick={() => handleRemoveTag(index)}
                      className="text-muted-foreground hover:text-destructive"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </span>
              ))}
            </div>
          )}
          {!disabled && !normalized.readOnly && (
            <div className="flex gap-2">
              <Input
              aria-labelledby={`${fieldId}-label`}
              aria-invalid={Boolean(validationIssue)}
              aria-describedby={validationIssue ? `${fieldId}-error` : undefined}
                value={tagInput}
                onChange={(event) => setTagInput(event.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={normalized.placeholder || t('settings.arrayPlaceholder')}
                className="flex-1"
              />
              <button
                type="button"
                aria-label={t('settings.addArrayItem', { field: normalized.label })}
                onClick={handleAdd}
                disabled={!tagInput.trim()}
                className="flex items-center gap-1 rounded-md border border-input px-2.5 py-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
      );
    }

    return null;
  };

  return (
    <div className="space-y-1.5">
      {renderField()}
      {error ? <p id={`${fieldId}-error`} role="alert" className="text-xs text-destructive">{error}</p> : null}
      {pickerFailed ? <p role="alert" className="text-xs text-destructive">{t('settings.dynamicValidation.pickerFailed')}</p> : null}
      {normalized.description ? (
        <p className="text-xs leading-5 text-muted-foreground">
          {normalized.description}
        </p>
      ) : null}
    </div>
  );
};
