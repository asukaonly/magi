import { readFile, writeFile, mkdir } from 'node:fs/promises';
import openapiTS, { astToString } from 'openapi-typescript';
import Ajv from 'ajv/dist/2020.js';
import standaloneCode from 'ajv/dist/standalone/index.js';

async function generate(domain, names) {
  const contractUrl = new URL(`../../contracts/api/frontend-${domain}.json`, import.meta.url);
  const outputDir = new URL('../src/api/generated/', import.meta.url);
  const schema = JSON.parse(await readFile(contractUrl, 'utf8'));
  const header = '// Generated from production response schemas. Run npm run contracts:generate.\n';
  const types = header + astToString(await openapiTS(schema, { defaultNonNullable: false }));
  // Timestamps remain strings in the UI; semantic datetime rules stay with their owner.
  const ajv = new Ajv({ strict: false, inlineRefs: false, allErrors: false, formats: { date: /^\d{4}-\d{2}-\d{2}$/, 'date-time': true, uuid: /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i }, code: { source: true, esm: true, lines: true } });
  // Compile ahead of time: desktop WebViews never need eval or a runtime schema compiler.
  ajv.addSchema({ $id: 'magi-config', components: schema.components });
  // JSON Schema lengths count Unicode code points; keep that helper self-contained in the WebView.
  const validators = header + standaloneCode(ajv, Object.fromEntries(names.map((name) =>
    ['validate' + name, 'magi-config#/components/schemas/' + name])))
    .replaceAll('require("ajv/dist/runtime/ucs2length").default',
      '(function(value) { let length = 0; for (const character of value) { length += 1; } return length; })');
  if (/\brequire\s*\(|\beval\s*\(|\bnew Function\b/.test(validators)) {
    throw new Error('Generated validators must run without Node imports or dynamic evaluation');
  }
  const declarations = header +
    `import type { components } from './${domain}-types';\n` +
    names.map((name) => 'export declare function validate' + name +
      "(value: unknown): value is components['schemas']['" + name + "'];").join('\n') + '\n';
  const outputs = { [domain + '-types.ts']: types, [domain + '-validators.js']: validators, [domain + '-validators.d.ts']: declarations };
  if (!process.argv.includes('--check')) await mkdir(outputDir, { recursive: true });
  for (const [name, content] of Object.entries(outputs)) {
    const target = new URL(name, outputDir);
    if (process.argv.includes('--check')) {
      const current = await readFile(target, 'utf8').catch(() => '');
      if (current !== content) throw new Error(name + ' is stale; run npm run contracts:generate');
    } else {
      await writeFile(target, content);
    }
  }
}

await generate('config', ['ConfigResponse', 'OnboardingStatusResponse', 'OnboardingTemplateResponse', 'SecurityStatusResponse', 'PrivacyFilterTestResponse', 'ToolConfigResponse', 'ToolsListResponse', 'CodeAgentSettingsResponse', 'CodeAgentProbeResponse', 'HooksListResponse', 'CommandRunResult', 'ListCommandsResponse', 'RunSkillAsBackgroundResponse']);
await generate('client', ['TurnSnapshot', 'SendConfirmation', 'SendConfirmationRequest']);
await generate('device', ['CollectionCapability', 'CollectorScope', 'CollectorClaim', 'CapabilityIdentity', 'SourceObservation', 'DeliveryBatch', 'DeliveryReceipt']);
await generate('product-events', [
  'ProductEvent', 'ProductMessageHidden', 'ProductMessageUpsert', 'ProductResponseDisplay',
  'ProductResponsePreview', 'ProductTurnControl', 'ProductTurnPresentation', 'ProductContextUsage',
]);
await generate('tts', ['SynthesisJob', 'TTSConfiguration', 'TTSModelStatus', 'TTSReferenceAudio']);
await generate('plugins', ['PluginConnectionResponse', 'PluginConnectionsResponse', 'PluginPackageResponse', 'PluginInstallCandidateResponse', 'PluginInstallJobSnapshot', 'PluginRegistryResponse', 'PluginInstallPlanResponse', 'PluginSettingsActionRunResponse', 'PluginSettingsResourceResponse', 'PluginsListResponse', 'SourceCatalogResponse']);

await generate('events', ['ChatDisplayMessage', 'ChatSessionSummary', 'HistoryPageResponse', 'SessionPageResponse', 'BackgroundTaskView', 'BackgroundTaskEventView', 'RunEvent', 'DelegateResult']);

await generate('lifecycle', ['HistoryImportJobResponse', 'HistoryImportAppendResponse', 'HistoryImporterResponse', 'HistoryImportSourcePreviewResponse', 'MemoryPortabilityOperation', 'ClearMemoryResponseModel', 'DeleteL1EventResponse', 'ForgetEntityResponse', 'ForgetEpisodeResponse', 'ForgetSourcePreview', 'ForgetSourceResponse', 'ClearHistoryResponse', 'DeleteMessageResponse', 'DeleteSessionResponse', 'MemoryStorageReport', 'HistoryCacheUsage', 'HistoryImportEventsResponse']);

await generate('identity', ['EntityChangePreview', 'EntityChangeResult', 'EntityTypeReviewGroups', 'EntityReviewRejectResult', 'EntityReviewKeepResult', 'EntityReviewKeepBatchResult', 'EntityIdentityAudit']);

async function generateEntityMetadata() {
  const registry = JSON.parse(await readFile(new URL('../../contracts/api/entity-types.json', import.meta.url), 'utf8'));
  const target = new URL('../src/api/generated/entity-types.ts', import.meta.url);
  const content = '// Generated from the ordered backend entity registry. Run npm run contracts:generate.\n' +
    'export const ENTITY_TYPES = ' + JSON.stringify(registry, null, 2) + ' as const;\n' +
    'export type EntityType = typeof ENTITY_TYPES[number]["key"];\n';
  if (process.argv.includes('--check')) {
    if (await readFile(target, 'utf8') !== content) throw new Error('Entity metadata is stale');
  } else await writeFile(target, content);
  for (const [language, label] of [['zh-CN', 'label_zh'], ['en', 'label_en']]) {
    const localeUrl = new URL(`../src/i18n/locales/${language}/app.json`, import.meta.url);
    const current = await readFile(localeUrl, 'utf8');
    const locale = JSON.parse(current);
    const labels = Object.fromEntries(registry.map((item) => [item.key, item[label]]));
    if (process.argv.includes('--check')) {
      if (JSON.stringify(locale.memory.entityTypes) !== JSON.stringify(labels)) throw new Error(`${language} entity labels are stale`);
    } else {
      locale.memory.entityTypes = labels;
      await writeFile(localeUrl, JSON.stringify(locale, null, 2) + '\n');
    }
  }
}
await generateEntityMetadata();

await generate('asr', ['ASRJob', 'ASRStatus', 'ASRModel', 'ASRModels']);
await generate('model-download', ['DownloadProgress', 'ModelDownloadStatus']);
