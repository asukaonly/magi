import examples from '../../../contracts/api/frontend-lifecycle-examples.json';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import { historyImportsApi } from '@/api/modules/historyImports';

describe('historyImportsApi contract', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('accepts visible records only from the requested import', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(examples.importEvents as never);
    expect(await historyImportsApi.getEvents('fixture-import')).toEqual(examples.importEvents.items);
    expect(get).toHaveBeenCalledWith('/memory/history-imports/fixture-import/events');
    await expect(historyImportsApi.getEvents('another')).rejects.toThrow();
    get.mockResolvedValue({ ...examples.importEvents, items: [{ ...examples.importEvents.items[0], source: 'chat' }] } as never);
    await expect(historyImportsApi.getEvents('fixture-import')).rejects.toThrow();
  });

  it('rejects missing or inconsistent projection targets before presenting progress', async () => {
    const get = vi.spyOn(api, 'get');
    for (const counts of [
      { projection_target_count: undefined, projected_count: 0 },
      { projection_target_count: 0, projected_count: 1 },
      { projection_target_count: 2, projected_count: 1 },
    ]) {
      get.mockResolvedValue([{ ...examples.importJob, total_records: 1, ...counts }] as never);
      await expect(historyImportsApi.list()).rejects.toThrow();
    }
  });

  it('discovers plugin importers through the stable collection route', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue([] as never);

    await historyImportsApi.listImporters();

    expect(getSpy).toHaveBeenCalledWith('/memory/history-imports/importers');
  });

  it('previews an export through its plugin and importer identifiers', async () => {
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ ...examples.importJob, job_id: 'him-1' } as never);

    await historyImportsApi.previewWithImporter({
      pluginId: 'platform-history',
      connectionId: "archive-connection",
      importerId: 'account-export',
      resourceIds: ['/tmp/export.zip'],
    });

    expect(postSpy).toHaveBeenCalledWith(
      '/memory/history-imports/importers/platform-history/account-export/preview',
      { resource_ids: ['/tmp/export.zip'], connection_id: 'archive-connection' },
      { timeout: 75_000 },
    );
  });

  it('validates month selection support and sends explicit month bounds with the preview', async () => {
    const spec = {
      plugin_id: 'qq-history', connection_id: 'account', importer_id: 'qq_export',
      connection_display_name: null, display_name: 'QQ', display_name_i18n: {},
      description: '', description_i18n: {}, accepted_extensions: ['json'],
      participant_identity_scope: 'export', export_help_url: null, month_timezone: 'Asia/Shanghai',
    };
    const get = vi.spyOn(api, 'get').mockResolvedValue([spec] as never);
    expect(await historyImportsApi.listImporters()).toEqual([spec]);
    get.mockResolvedValue([{ ...spec, month_timezone: 42 }] as never);
    await expect(historyImportsApi.listImporters()).rejects.toThrow();

    const post = vi.spyOn(api, 'post').mockResolvedValue(examples.importJob as never);
    await historyImportsApi.previewWithImporter({
      pluginId: 'qq-history', connectionId: 'account', importerId: 'qq_export',
      resourceIds: ['archive'], startMonth: '2025-04', endMonth: '2025-09',
    });
    expect(post).toHaveBeenCalledWith(
      '/memory/history-imports/importers/qq-history/qq_export/preview',
      { resource_ids: ['archive'], connection_id: 'account', start_month: '2025-04', end_month: '2025-09' },
      { timeout: 75_000 },
    );
  });

  it('uses source and participant ids for review and confirmation', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ ...examples.sourcePreview, source_id: 'conversation:stable-id' } as never);
    const patchSpy = vi.spyOn(api, 'patch').mockResolvedValue({ ...examples.importJob, job_id: 'him-1' } as never);
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ ...examples.importJob, job_id: 'him-1' } as never);

    const controller = new AbortController();
    await historyImportsApi.getSourcePreview(
      'him-1',
      'conversation:stable-id',
      controller.signal,
    );
    await historyImportsApi.updateSelection('him-1', ['conversation:stable-id']);
    await historyImportsApi.confirm('him-1', {
      confirmPersonalWriting: false,
      includedSourceIds: ['conversation:stable-id'],
      selfParticipantIds: ['participant:me'],
    });

    expect(getSpy).toHaveBeenCalledWith(
      '/memory/history-imports/him-1/source-preview',
      {
        params: { source_id: 'conversation:stable-id' },
        signal: controller.signal,
      },
    );
    expect(patchSpy).toHaveBeenCalledWith(
      '/memory/history-imports/him-1/selection',
      { included_source_ids: ['conversation:stable-id'] },
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/memory/history-imports/him-1/confirm',
      {
        confirm_personal_writing: false,
        included_source_ids: ['conversation:stable-id'],
        self_participant_ids: ['participant:me'],
      },
    );
  });

  it('passes a short-lived recall hint only for a guided confirmation', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ ...examples.importJob, job_id: 'guided' } as never);
    await historyImportsApi.confirm('guided', {
      confirmPersonalWriting: true,
      includedSourceIds: ['notes.md'],
      anticipateRecall: true,
    });
    expect(post).toHaveBeenCalledWith('/memory/history-imports/guided/confirm', {
      confirm_personal_writing: true,
      included_source_ids: ['notes.md'],
      self_participant_ids: [],
      anticipate_recall: true,
    });
  });
});
