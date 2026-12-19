import { CheckCircle2, Download, Loader2, Search } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { EmbeddingVectorStatus } from '@/api/modules/memory';
import { Button } from '@/components/ui/button';
import { useLocalEmbeddingActivation } from '@/hooks/useLocalEmbeddingActivation';
import { useChatShellStore } from '@/stores/chat-shell';

function openSettings(section: 'llmModels' | 'memoryData') {
  const shell = useChatShellStore.getState();
  shell.setSettingsNavigationIntent(section === 'llmModels' ? { section, modelTab: 'embedding' } : { section });
  shell.setActivePanel('settings');
}

export function OverviewSemanticSearch({ status, onStatus }: {
  status: EmbeddingVectorStatus;
  onStatus: (next: EmbeddingVectorStatus) => void;
}) {
  const { t } = useTranslation('app', { keyPrefix: 'memory.overview.semanticSearch' });
  const local = useLocalEmbeddingActivation(onStatus);
  const { configuration, latest_job: job, active_identities: { l1 } } = status;
  const { mode, l1_enabled: enabled, remote_model: model } = configuration;
  const off = enabled && mode === 'off';
  const active = enabled && (mode === 'local' ? l1?.mode === 'local' && l1.identity_known
    : mode === 'remote' && l1?.mode === 'remote' && Boolean(model));
  const indexing = active && job && !job.terminal && job.requested_layers.includes('l1');
  const downloading = local.state === 'downloading';
  const unindexed = active && !indexing && status.ready_counts.l1 === 0;
  const Icon = downloading || indexing ? Loader2 : active && !unindexed ? CheckCircle2 : Search;

  function describe() {
    if (!enabled) return t('layerDisabled');
    if (downloading) return t('downloading');
    if (indexing) {
      const percent = job.total_items > 0 ? Math.min(100, Math.round(job.processed_items / job.total_items * 100)) : 0;
      return t('indexing', { percent });
    }
    if (unindexed) return t('noIndex');
    if (active) return t(mode === 'local' ? 'readyLocal' : 'readyRemote');
    if (!off) return t('unavailable');
    if (local.state === 'failed') return t('failed');
    if (local.state === 'unconfirmed') return t('unconfirmed');
    return model ? t('selectedOff', { model }) : t('keywordOnly');
  }

  return (
    <section data-testid="memory-overview-semantic-status" className="flex max-w-full flex-wrap items-center gap-2 px-1 text-xs">
      <div role="status" className="flex min-w-0 items-center gap-2 text-muted-foreground">
        <Icon className={`h-3.5 w-3.5 shrink-0 ${downloading || indexing ? 'animate-spin' : ''}`} aria-hidden="true" />
        <span className="break-words">{describe()}</span>
      </div>
      {enabled && !downloading && (!active || unindexed) && (
        <Button type="button" size="sm" variant="outline" className="h-7 px-2.5 text-xs"
          onClick={() => openSettings(unindexed ? 'memoryData' : 'llmModels')}>
          {t(unindexed ? 'manageIndex' : off && model ? 'remoteSettings' : 'modelSettings')}
        </Button>
      )}
      {off && !downloading && (
        <Button type="button" size="sm" variant="outline" data-testid="memory-overview-enable-local-embedding"
          className="h-7 px-2.5 text-xs" onClick={() => void local.activate()}>
          <Download className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
          {t(local.state === 'failed' || local.state === 'unconfirmed' ? 'retry' : 'enableLocal')}
        </Button>
      )}
    </section>
  );
}
