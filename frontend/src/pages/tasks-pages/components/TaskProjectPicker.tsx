import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { personalTasksApi } from '@/api/modules/personalTasks';
import { SelectField } from '@/components/config-forms/fields';
import { InlineLoadError } from '@/components/ui/inline-load-error';

interface ProjectOption {
  value: string;
  label: string;
}

interface Props {
  value: string;
  excludeId?: string;
  disabled: boolean;
  revision: number;
  onChange: (value: string) => void;
}

export function TaskProjectPicker({value, excludeId, disabled, revision, onChange}: Props) {
  const { t } = useTranslation('app');
  const [retry, setRetry] = useState(0);
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed'>('loading');

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const load = async () => {
      const options = new Map<string, ProjectOption>();
      let next: number | null = 0;
      while (next !== null) {
        const result = await personalTasksApi.list({view: 'projects', limit: 100, offset: next}, signal);
        if (signal.aborted) return;
        for (const {id, title} of result.items) {
          if (id !== excludeId) options.set(id, {value: id, label: title});
        }
        if (result.next_offset !== null && result.next_offset <= next) throw new Error('Invalid projects page offset');
        next = result.next_offset;
      }
      setProjects([...options.values()]);
      setStatus('ready');
    };
    // A background refresh must not dismiss an open project search.
    setStatus(previous => previous === 'ready' ? previous : 'loading');
    void load().catch(() => {
      if (!signal.aborted) {
        setProjects([]);
        setStatus('failed');
      }
    });
    return () => controller.abort();
  }, [excludeId, revision, retry]);

  const options = value && !projects.some(option => option.value === value)
    ? [{value, label: t('personalTasks.currentProject')}, ...projects] : projects;
  const loading = status === 'loading';
  return <>
    <SelectField ariaLabel={t('personalTasks.project')} value={value} options={options}
      searchable searchThreshold={0} searchPlaceholder={t('personalTasks.projectSearch')}
      placeholder={t(loading ? 'personalTasks.loading' : 'personalTasks.noProject')}
      allowEmpty={!loading} disabled={disabled || loading} onChange={onChange} />
    {status === 'failed' && <InlineLoadError message={t('personalTasks.projectsFailed')} onRetry={() => setRetry(n => n + 1)} />}
  </>;
}
