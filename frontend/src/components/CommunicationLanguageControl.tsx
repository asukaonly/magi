import { useTranslation } from 'react-i18next';
import type { CommunicationLanguage } from '@/api/modules/config';
import { SegmentedControl } from '@/components/ui/segmented-control';

interface CommunicationLanguageControlProps {
  value: CommunicationLanguage;
  onChange: (language: CommunicationLanguage) => void;
  disabled?: boolean;
}

export function CommunicationLanguageControl({ value, onChange, disabled }: CommunicationLanguageControlProps) {
  const { t } = useTranslation('app');
  return (
    <SegmentedControl<CommunicationLanguage>
      label={t('chatLanguage.label')}
      value={value}
      disabled={disabled}
      onChange={onChange}
      options={[
        { value: 'auto', label: <span title={t('chatLanguage.follow')}>{t('chatLanguage.auto')}</span> },
        { value: 'zh', label: <span lang="zh-CN">{t('chatLanguage.zh')}</span> },
        { value: 'en', label: <span lang="en">{t('chatLanguage.en')}</span> },
      ]}
    />
  );
}
