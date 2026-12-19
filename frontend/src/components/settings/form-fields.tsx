/**
 * Reusable form field components for settings page.
 */

import React from 'react';

import { SelectField as BaseSelectField } from '@/components/config-forms/fields';
import { FieldRow } from '@/components/ui/field-row';
import { elevatedField } from '@/components/ui/field-styles';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';

// ============================================================================
// Types
// ============================================================================

export interface SelectOption {
  label: string;
  value: string;
  disabled?: boolean;
  group?: string;
}

// ============================================================================
// LabeledSelectField
// ============================================================================

export interface LabeledSelectFieldProps {
  label: string;
  ariaLabel?: string;
  value: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  className?: string;
  triggerClassName?: string;
  menuClassName?: string;
  disabled?: boolean;
  searchable?: boolean;
}

export const LabeledSelectField: React.FC<LabeledSelectFieldProps> = ({
  label,
  ariaLabel,
  value,
  options,
  onChange,
  className,
  triggerClassName,
  menuClassName,
  disabled,
  searchable,
}) => (
  <label className={cn('flex flex-col gap-2.5', className)}>
    {label ? <span className="text-sm font-semibold leading-6 text-foreground">{label}</span> : null}
    <BaseSelectField
      value={value}
      onChange={onChange}
      options={options}
      allowEmpty={false}
      ariaLabel={ariaLabel ?? label}
      disabled={disabled}
      searchable={searchable}
      triggerClassName={triggerClassName}
      menuClassName={menuClassName}
    />
  </label>
);

// ============================================================================
// NumberField
// ============================================================================

export interface NumberFieldProps {
  label: string;
  value: number | undefined;
  min?: number;
  max?: number;
  step?: number;
  onChange: (value: number) => void;
}

export const NumberField: React.FC<NumberFieldProps> = ({
  label,
  value,
  min,
  max,
  step,
  onChange,
}) => (
  <FieldRow label={label}>
    {(attrs) => (
      <Input
        {...attrs}
        density="comfortable"
        className={elevatedField}
        type="number"
        min={min}
        max={max}
        step={step}
        value={value ?? ''}
        onChange={(event) => onChange(Number(event.target.value))}
      />
    )}
  </FieldRow>
);
