import { api, unwrapGatewayPayload } from '../client';
import { ApiContractError } from '../config-contract';
import type { components } from '../generated/identity-types';
import {
  validateEntityChangePreview, validateEntityChangeResult, validateEntityIdentityAudit,
  validateEntityTypeReviewGroups, validateEntityReviewRejectResult, validateEntityReviewKeepResult, validateEntityReviewKeepBatchResult,
} from '../generated/identity-validators';

export type IdentityWire<Name extends keyof components['schemas']> = components['schemas'][Name];
export type IdentityEntity = IdentityWire<'IdentityEntity'>;
export type EntityChangeCommand = IdentityWire<'EntityChangeCommand'>;
export type EntityTypeReview = IdentityWire<'EntityTypeReview'>;
export type EntityTypeReviewGroup = IdentityWire<'EntityTypeReviewGroup'>;

export function parseIdentityPreview(value: unknown, command: EntityChangeCommand): IdentityWire<'EntityChangePreview'> {
  if (!validateEntityChangePreview(value)
    || Object.keys(command).some((key) => Reflect.get(value.command, key) !== Reflect.get(command, key))
    || value.entity.entity_id !== command.entity_id
    || (value.target?.entity_id ?? null) !== command.target_entity_id) {
    throw new ApiContractError('entity identity preview');
  }
  return value;
}

export function parseIdentityResult(value: unknown, preview: IdentityWire<'EntityChangePreview'>): IdentityWire<'EntityChangeResult'> {
  const expectedId = preview.target?.entity_id ?? preview.entity.entity_id;
  const expectedType = preview.command.new_type ?? preview.target?.entity_type;
  if (!validateEntityChangeResult(value) || value.kind !== preview.command.kind
    || value.entity_id !== expectedId || value.current_type !== expectedType || !value.operation_id.trim()) {
    throw new ApiContractError('entity identity result');
  }
  return value;
}

const base = '/memory/l2/entities';
export const entityIdentityApi = {
  preview: async (command: EntityChangeCommand) => parseIdentityPreview(
    unwrapGatewayPayload(await api.post<unknown>(`${base}/changes/preview`, command)), command,
  ),
  apply: async (preview: IdentityWire<'EntityChangePreview'>, requestId: string) => parseIdentityResult(
    unwrapGatewayPayload(await api.post<unknown>(`${base}/changes/apply`, {
      command: preview.command, expected_fingerprint: preview.fingerprint, request_id: requestId,
    } satisfies IdentityWire<'EntityChangeApplyRequest'>)), preview,
  ),
  reviews: async (offset = 0) => {
    const value = unwrapGatewayPayload(await api.get<unknown>(`${base}/reviews`, { params: { limit: 25, offset } }));
    if (!validateEntityTypeReviewGroups(value)
      || value.items.some((group) => !group.proposals.length || group.proposals.some((proposal) => proposal.entity.entity_id !== group.entity.entity_id))) throw new ApiContractError('entity type reviews');
    return value;
  },
  reject: async (review: EntityTypeReview) => {
    const value = unwrapGatewayPayload(await api.post<unknown>(`${base}/reviews/${encodeURIComponent(review.review_id)}/reject`, {
      expected_version: review.version,
    }));
    if (!validateEntityReviewRejectResult(value) || value.review_id !== review.review_id) throw new ApiContractError('entity review rejection');
    return value;
  },
  keep: async (group: EntityTypeReviewGroup) => {
    const value = unwrapGatewayPayload(await api.post<unknown>(`${base}/reviews/keep`, {
      entity_id: group.entity.entity_id, expected_fingerprint: group.fingerprint,
    }));
    if (!validateEntityReviewKeepResult(value) || value.entity_id !== group.entity.entity_id) throw new ApiContractError('entity classification decision');
    return value;
  },
  keepBatch: async (groups: readonly EntityTypeReviewGroup[]) => {
    const value = unwrapGatewayPayload(await api.post<unknown>(`${base}/reviews/keep-batch`, {
      items: groups.map((group) => ({
        entity_id: group.entity.entity_id,
        expected_fingerprint: group.fingerprint,
      })),
    } satisfies IdentityWire<'EntityReviewKeepBatchRequest'>));
    if (!validateEntityReviewKeepBatchResult(value) || value.kept_entity_count !== groups.length) {
      throw new ApiContractError('entity classification batch decision');
    }
    return value;
  },
  audit: async (offset = 0) => {
    const value = unwrapGatewayPayload(await api.get<unknown>(`${base}/identity-audit`, { params: { limit: 25, offset } }));
    if (!validateEntityIdentityAudit(value)) throw new ApiContractError('entity identity audit');
    return value;
  },
};
