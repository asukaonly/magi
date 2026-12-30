import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import surface from '../../../contracts/api/client-surface.json';
import examples from '../../../contracts/api/frontend-identity-examples.json';
import { ApiContractError } from '@/api/config-contract';
import { api } from '@/api/client';
import { entityIdentityApi, parseIdentityPreview, parseIdentityResult, type EntityChangeCommand } from '@/api/modules/entityIdentity';
import { ENTITY_TYPES } from '@/api/generated/entity-types';
import { EXTRACTABLE_ENTITY_TYPES, getEntityTypeLabel } from '@/utils/entity-types';
import { getEntityOverviewKey, getReadableEntityName } from '@/components/memory/l2KnowledgeModelHelpers';
import { useMemory } from '@/hooks/useMemory';
import en from '@/i18n/locales/en/app.json';
import zh from '@/i18n/locales/zh-CN/app.json';

const command: EntityChangeCommand = { ...examples.preview.command, kind: 'type_correction' };
afterEach(() => vi.restoreAllMocks());

describe('entity identity response contracts', () => {
  it('reads production fixtures and checks the identity and type actually changed', () => {
    const preview = parseIdentityPreview(examples.preview, command);
    expect(parseIdentityResult(examples.result, preview).entity_id).toBe(command.entity_id);
    expect(() => parseIdentityPreview({ ...examples.preview, command: { ...command, entity_id: 'other' } }, command)).toThrow();
    expect(() => parseIdentityPreview({ ...examples.preview, entity: { ...examples.preview.entity, entity_id: 'other' } }, command)).toThrow();
    expect(() => parseIdentityResult({ ...examples.result, current_type: 'brand' }, preview)).toThrow();
    expect(() => parseIdentityResult({ ...examples.result, entity_id: 'other' }, preview)).toThrow();
    expect(() => parseIdentityResult({ ...examples.result, derivation_state: 'complete' }, preview)).toThrow();
    expect(() => parseIdentityPreview({ ...examples.preview, impact: { ...examples.preview.impact, claims: 'one' } }, command)).toThrow();
  });

  it('validates list and reject responses and sends the reviewed fingerprint with an idempotency key', async () => {
    const preview = parseIdentityPreview(examples.preview, command);
    const post = vi.spyOn(api, 'post').mockResolvedValue(examples.result as never);
    await entityIdentityApi.apply(preview, 'same-attempt');
    expect(post).toHaveBeenCalledWith('/memory/l2/entities/changes/apply', {
      command, expected_fingerprint: preview.fingerprint, request_id: 'same-attempt',
    });
    const get = vi.spyOn(api, 'get').mockResolvedValue({ total: 1, items: [{}] } as never);
    await expect(entityIdentityApi.reviews()).rejects.toThrow();
    get.mockResolvedValue({ total: 1, groups: [{ name: '苹果', entities: [{}] }] } as never);
    await expect(entityIdentityApi.audit()).rejects.toThrow();
    post.mockResolvedValue({ review_id: 'different-review', status: 'rejected' } as never);
    await expect(entityIdentityApi.reject({ review_id: 'review', version: 1, entity: examples.preview.entity, proposed_type: 'food', evidence_event_ids: [] })).rejects.toThrow();
  });

  it('keeps a page using its reviewed fingerprints and validates the response', async () => {
    const groups = ['a', 'b'].map((id) => ({
      entity: { ...examples.preview.entity, entity_id: id }, proposals: [], fingerprint: id.repeat(64),
    }));
    const result = { kept_entity_count: 2, rejected_count: 3 };
    const post = vi.spyOn(api, 'post').mockResolvedValue(result as never);
    await expect(entityIdentityApi.keepBatch(groups)).resolves.toEqual(result);
    expect(post).toHaveBeenCalledWith('/memory/l2/entities/reviews/keep-batch', {
      items: groups.map(g => ({ entity_id: g.entity.entity_id, expected_fingerprint: g.fingerprint })),
    });
    for (const invalid of [{ ...result, kept_entity_count: 1 }, { kept_entity_count: 2 }]) {
      post.mockResolvedValue(invalid as never);
      await expect(entityIdentityApi.keepBatch(groups)).rejects.toThrow(ApiContractError);
    }
  });

  it('rejects a proposal attached to a different identity and validates grouped decisions', async () => {
    const group = {entity: examples.preview.entity, fingerprint: 'a'.repeat(64), proposals: [
      {review_id:'review', entity:examples.preview.entity, proposed_type:'food', evidence_event_ids:[], version:1},
    ]};
    const get = vi.spyOn(api, 'get').mockResolvedValue({items:[group], total:1} as never);
    expect((await entityIdentityApi.reviews()).items[0]).toEqual(group);
    get.mockResolvedValue({items:[{...group, proposals:[{...group.proposals[0], entity:{...group.entity, entity_id:'other'}}]}], total:1} as never);
    await expect(entityIdentityApi.reviews()).rejects.toThrow();
    const post = vi.spyOn(api, 'post').mockResolvedValue({entity_id:'other', rejected_count:1} as never);
    await expect(entityIdentityApi.keep(group)).rejects.toThrow();
    expect(post).toHaveBeenCalledWith('/memory/l2/entities/reviews/keep', {entity_id:group.entity.entity_id, expected_fingerprint:group.fingerprint});
  });
});

describe('one entity type registry and explicit self identity', () => {
  it('keeps prompt order, labels and every extractable option aligned', () => {
    expect(Object.keys(zh.memory.entityTypes)).toEqual(ENTITY_TYPES.map((item) => item.key));
    for (const item of ENTITY_TYPES) {
      expect(zh.memory.entityTypes[item.key]).toBe(item.label_zh);
      expect(en.memory.entityTypes[item.key]).toBe(item.label_en);
    }
    expect(EXTRACTABLE_ENTITY_TYPES.map((item) => item.key)).not.toContain('weather_state');
    expect(getEntityTypeLabel('service', (key) => key)).toBe('memory.entityTypes.service');
    expect(getEntityTypeLabel('brand', (key) => key)).toBe('memory.entityTypes.brand');
  });

  it('loads the knowledge view through the published memory API without channel bindings', async () => {
    const stats = { relation_count: 4, assertion_count: 8 };
    const requests = vi.spyOn(api, 'get').mockImplementation(async (path) => {
      const data = path === '/memory/l2/statistics' ? stats
        : path === '/memory/l2/conflict-rules' ? [] : { items: [], total: 0 };
      return { success: true, message: '', data };
    });
    const { result } = renderHook(() => useMemory({ initialLoadScope: 'l2' }));
    await waitFor(() => expect(result.current.l2Stats).toEqual(stats));
    const published = new Set(surface.operations.filter(op => op.method === 'GET').map(op => op.path));
    for (const [path] of requests.mock.calls) {
      expect(published.has(`/api${path}`), path).toBe(true);
    }
  });

  it('does not turn namesakes or matching ID suffixes into the user', () => {
    const namesake = { entity_id: 'person:someone', canonical_name: 'local user', entity_type: 'person', aliases: ['local_user', 'user:self'] };
    expect(getReadableEntityName((key) => key, namesake.entity_id, namesake)).toBe('local user');
    for (const other of ['person:local_user', 'user:external-alice', 'channel_test_external-alice']) {
      expect(getEntityOverviewKey(other)).toBe(other);
    }
  });

  it.each(['local_user', 'user:local_user', 'user:self'])('groups the desktop owner ID %s under self', (id) => {
    expect(getEntityOverviewKey(id)).toBe('user:self');
    expect(getReadableEntityName((key) => key, id, undefined)).toBe('memory.pages.knowledge.entities.self');
  });
});
