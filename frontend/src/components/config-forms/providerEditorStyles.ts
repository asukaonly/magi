import { elevatedField } from '@/components/ui/field-styles';
import { cn } from '@/lib/utils';

export const selectTriggerClassName = cn(elevatedField, 'h-11 px-4');

export const selectMenuClassName =
  'rounded-lg border-0 shadow-[0_18px_42px_hsl(var(--shadow-color)/0.12),inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.2)]';
