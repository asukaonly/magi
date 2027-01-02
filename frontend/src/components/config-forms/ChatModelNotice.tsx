import { AlertTriangle } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { LLMProviderConfig, LLMProviderRegistry } from '@/api/modules/config';

const noticeKeys = {
  retirement: 'llm.warnings.retirement',
  redirect: 'llm.warnings.redirect',
  existing_projects: 'llm.warnings.existingProjects',
  retention: 'llm.warnings.retention',
} as const;

interface ChatModelNoticeProps {
  registry: LLMProviderRegistry;
  provider: LLMProviderConfig;
  model: string;
}

export function ChatModelNotice({ registry, provider, model }: ChatModelNoticeProps) {
  const { t } = useTranslation('onboarding');
  const template = registry.templates.find((entry) => entry.id === provider.provider_type);
  if (!template?.chat_model_notices?.length || !model.trim()) return null;

  const plan = provider.provider_plan?.trim() || null;
  const endpoint = provider.services.chat.base_url?.trim() || provider.base_url?.trim()
    || template.plans?.find((item) => item.id === plan)?.default_base_url || template.default_base_url;
  if (!endpoint) return null;
  let host: string;
  try {
    host = new URL(endpoint).hostname.toLowerCase();
  } catch {
    return null;
  }
  const notice = template.chat_model_notices.find((item) =>
    item.provider_plan === plan && item.hosts.includes(host)
    && item.models.some((id) => id.toLowerCase() === model.trim().toLowerCase())
  );
  if (!notice) return null;

  const key = noticeKeys[notice.kind];
  return (
    <div role="alert" className="mt-3 flex gap-2 rounded-lg border border-amber-300/45 bg-amber-50/80 px-3 py-2 text-xs leading-5 text-amber-900 dark:bg-amber-500/10 dark:text-amber-100">
      <AlertTriangle aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
      <span>{t(key, { model, replacement: notice.replacement, date: notice.shutdown_date ?? '' })}</span>
    </div>
  );
}
