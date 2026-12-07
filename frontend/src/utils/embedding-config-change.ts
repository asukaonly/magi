import type { SystemConfig } from '@/api/modules/config';

// Keep the execution fields in sync with config/embedding_coordination.py.
function embeddingSignature({ memory, llm }: SystemConfig): string {
  const { mode, local } = memory.embedding;
  const layers = [memory.l1, memory.l2, memory.l3, memory.l4].map(layer => [
    layer.enabled, 'vectors_enabled' in layer && layer.vectors_enabled,
  ]);
  const selection = llm.selections.embedding;
  const provider = llm.providers[selection.provider_id];
  const remote = mode === 'remote' && [
    selection.provider_id, selection.model, selection.embedding_dimension,
    selection.capability_override_enabled, selection.capabilities.embedding, selection.provider_options,
    provider?.enabled, provider?.provider_type, provider?.provider_plan, provider?.api_format,
    provider?.services.embedding.enabled, provider?.services.embedding.base_url || provider?.base_url,
  ];
  return JSON.stringify([memory.db_path, mode, layers, remote, mode === 'local' && [
    local.model_source, local.managed_model_id, local.model_dir_path, local.variant,
  ]]);
}

export function hasEmbeddingConfigChanged(saved: SystemConfig, draft: SystemConfig): boolean {
  return embeddingSignature(saved) !== embeddingSignature(draft);
}
