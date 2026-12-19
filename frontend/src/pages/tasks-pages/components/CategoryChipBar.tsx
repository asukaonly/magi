import React from 'react';
import { useTranslation } from 'react-i18next';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { SCHEDULE_CATEGORIES, type ScheduleCategory } from '../utils/scheduleCategory';

export type CategoryFilter = 'all' | ScheduleCategory;

export interface CategoryChipBarProps {
  value: CategoryFilter;
  counts: Record<CategoryFilter, number>;
  onChange: (value: CategoryFilter) => void;
}

export const CATEGORY_CHIPS: ReadonlyArray<CategoryFilter> = ['all', ...SCHEDULE_CATEGORIES];

export const CategoryChipBar: React.FC<CategoryChipBarProps> = ({ value, counts, onChange }) => {
  const { t } = useTranslation('app');
  return (
    <SegmentedControl
      label={t('tasks.scheduled.filters.category')}
      size="sm"
      value={value}
      onChange={onChange}
      options={CATEGORY_CHIPS.map(category => ({
        value: category,
        label: <>
          <span>{t(`tasks.scheduled.categories.${category}`)}</span>
          <span className="text-[11px] tabular-nums text-muted-foreground">{counts[category] ?? 0}</span>
        </>,
      }))}
    />
  );
};
