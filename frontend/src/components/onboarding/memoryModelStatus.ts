import type { LLMConfig, MemoryConfig } from '@/api/modules/config';

export function getMemoryModelStatus(value: LLMConfig, memory: MemoryConfig) {
  const coreProviderId = value.selections.core.provider_id;
  if (!coreProviderId || !value.providers[coreProviderId]) return null;
  if (!memory.l1.enabled || !memory.l1.vectors_enabled) return 'layerDisabled';
  if (memory.embedding.mode === 'local') return 'local';

  const selection = value.selections.embedding;
  const provider = value.providers[selection.provider_id];
  if (!selection.model.trim() || !provider?.enabled || !provider.services.embedding.enabled) {
    return 'missing';
  }
  return memory.embedding.mode === 'remote' ? 'remote' : 'selectedOff';
}

export type MemoryModelStatus = ReturnType<typeof getMemoryModelStatus>;
