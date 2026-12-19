import { pickerMenu, pickerOption, pickerTrigger } from '@/components/ui/picker-styles';
import { cn } from '@/lib/utils';
import { useTranslation } from 'react-i18next';
import { Check, ChevronDown } from 'lucide-react';
import { Fragment, useState, useRef, useEffect, useId, type KeyboardEvent } from 'react';
import { Input } from '@/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';

interface OptionItem {
  label: string;
  value: string;
  disabled?: boolean;
  group?: string;
}

export function SelectField({
  id,
  value,
  onChange,
  options,
  placeholder: placeholderProp,
  disabled = false,
  allowEmpty = true,
  className,
  triggerClassName,
  menuClassName,
  ariaLabel,
  searchable = false,
  searchThreshold = 10,
  searchPlaceholder: searchPlaceholderProp,
  noResultsText: noResultsTextProp,
}: {
  id?: string;
  value?: string;
  onChange?: (value: string) => void;
  options: OptionItem[];
  placeholder?: string;
  disabled?: boolean;
  allowEmpty?: boolean;
  className?: string;
  triggerClassName?: string;
  menuClassName?: string;
  ariaLabel?: string;
  searchable?: boolean;
  searchThreshold?: number;
  searchPlaceholder?: string;
  noResultsText?: string;
}): JSX.Element {
  const { t } = useTranslation('app');
  const placeholder = placeholderProp ?? t('settings.selectPlaceholder');
  const searchPlaceholder = searchPlaceholderProp ?? t('common.search');
  const noResultsText = noResultsTextProp ?? t('common.noResults');
  const menuId = useId();
  const [open, setOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const returnFocusRef = useRef(false);
  const showSearch = searchable && options.length > searchThreshold;
  const normalizedQuery = showSearch ? searchQuery.trim().toLowerCase() : '';
  const visibleOptions = normalizedQuery
    ? options.filter((opt) => {
        const label = opt.label.toLowerCase();
        const optionValue = opt.value.toLowerCase();
        return label.includes(normalizedQuery) || optionValue.includes(normalizedQuery);
      })
    : options;
  // Case-insensitive matching for selected option
  const selectedOption = options.find(
    (opt) => opt.value.toLowerCase() === (value || '').toLowerCase()
  );

  useEffect(() => {
    if (disabled && open) setOpen(false);
    if ((!open || !showSearch) && searchQuery) {
      setSearchQuery('');
    }
  }, [disabled, open, searchQuery, showSearch]);

  const focusInitialChoice = () => {
    returnFocusRef.current = false;
    const menu = menuRef.current;
    const initial = showSearch ? menu?.querySelector<HTMLInputElement>('input')
      : menu?.querySelector<HTMLButtonElement>('[data-select-option][aria-pressed="true"]:not(:disabled)')
        ?? menu?.querySelector<HTMLButtonElement>('[data-select-option]:not(:disabled)');
    initial?.focus();
  };

  const closeAndReturnFocus = () => {
    returnFocusRef.current = true;
    setOpen(false);
    triggerRef.current?.focus();
  };

  const handleMenuKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Tab') { closeAndReturnFocus(); returnFocusRef.current = false; return; }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    if (event.target instanceof HTMLInputElement && ['Home', 'End'].includes(event.key)) return;
    const choices = [...(menuRef.current?.querySelectorAll<HTMLButtonElement>('[data-select-option]:not(:disabled)') ?? [])];
    if (!choices.length) return;
    event.preventDefault();
    const current = choices.findIndex((choice) => choice === document.activeElement);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? choices.length - 1
      : event.key === 'ArrowUp' ? (current <= 0 ? choices.length - 1 : current - 1)
      : (current + 1) % choices.length;
    choices[next]?.focus();
  };

  const handleSelect = (optValue: string) => {
    onChange?.(optValue);
    setSearchQuery('');
    closeAndReturnFocus();
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <div className={cn('relative', className)}>
        <PopoverTrigger asChild>
          <button
            id={id}
            ref={triggerRef}
            type="button"
            onKeyDown={(event) => {
              if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); if (!disabled) setOpen(true); }
            }}
            disabled={disabled}
            aria-haspopup="dialog"
            aria-expanded={open}
            aria-controls={open ? menuId : undefined}
            aria-label={ariaLabel}
            className={cn(
              pickerTrigger,
              !selectedOption && 'text-muted-foreground',
              triggerClassName
            )}
          >
            <span>{selectedOption?.label || placeholder}</span>
            <ChevronDown className="h-4 w-4 opacity-50" />
          </button>
        </PopoverTrigger>
        <PopoverContent
          ref={menuRef}
          data-select-field-menu=""
          id={menuId}
          role="dialog"
          aria-label={ariaLabel ?? placeholder}
          onKeyDown={handleMenuKeyDown}
          sideOffset={4}
          align="start"
          collisionPadding={8}
          onOpenAutoFocus={(event) => { event.preventDefault(); focusInitialChoice(); }}
          onEscapeKeyDown={(event) => {
            // Radix dismisses on document capture, before the menu's keydown handler.
            event.preventDefault();
            closeAndReturnFocus();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (returnFocusRef.current) triggerRef.current?.focus();
          }}
          style={{ width: 'var(--radix-popover-trigger-width)', maxHeight: 'min(240px, var(--radix-popover-content-available-height))' }}
          className={cn(
            pickerMenu,
            'overflow-auto p-1.5',
            'data-[side=top]:origin-bottom data-[side=bottom]:origin-top',
            menuClassName
          )}
        >
          {showSearch ? (
            <div className="sticky top-0 z-1 border-b border-border bg-background p-2">
              <Input
                type="text"
                aria-label={searchPlaceholder}
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder={searchPlaceholder}
                className="h-9 shadow-xs"
              />
            </div>
          ) : null}
          {allowEmpty && !normalizedQuery && (
            <button
              type="button"
              data-select-option=""
              aria-pressed={!value}
              onClick={() => handleSelect('')}
              className={cn(pickerOption, 'justify-between')}
            >
              <span className="text-muted-foreground">{placeholder}</span>
              {!value && <Check className="h-4 w-4 text-primary" />}
            </button>
          )}
          {visibleOptions.map((opt, index) => (
            <Fragment key={opt.value}>
            {opt.group && opt.group !== visibleOptions[index - 1]?.group &&
              <p className="px-3 pb-1 pt-3 text-xs font-semibold text-muted-foreground">{opt.group}</p>}
            <button
              type="button"
              data-select-option=""
              aria-pressed={selectedOption?.value === opt.value}
              onClick={() => {
                if (!opt.disabled) {
                  handleSelect(opt.value);
                }
              }}
              disabled={opt.disabled}
              className={cn(
                pickerOption, 'justify-between wrap-anywhere',
                opt.disabled
                  ? 'cursor-not-allowed text-muted-foreground/60'
                  : 'hover:bg-muted/50'
              )}
            >
              <span>{opt.label}</span>
              {value === opt.value && <Check className="h-4 w-4 text-primary" />}
            </button>
            </Fragment>
          ))}
          {visibleOptions.length === 0 ? (
            <div className="px-3 py-2 text-sm text-muted-foreground">{noResultsText}</div>
          ) : null}
        </PopoverContent>
      </div>
    </Popover>
  );
}

SelectField.displayName = 'Select';
