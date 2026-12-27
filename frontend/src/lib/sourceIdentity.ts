import { z } from 'zod';
import type { SourceStatusItem } from '@/api/modules/sources';

const bindingId = z.string().min(1).refine(value => value === value.trim());
export const sourceMediaAccountSchema = z.object({
  source_name: bindingId, connection_id: bindingId, plugin_id: bindingId,
  connection_display_name: z.string(), connection_revision: z.number().int().nonnegative(),
  display_name: z.string().optional(), display_name_translated: z.string().nullish(),
  enabled: z.boolean(), available: z.boolean().nullish(), activation_required: z.boolean().optional(),
  status: z.string().optional(),
});

type Account = Pick<SourceStatusItem, 'connection_id' | 'connection_display_name'>;
type Binding = Pick<SourceStatusItem, 'source_name' | 'connection_id' | 'plugin_id' | 'connection_revision'>;
type Access = Pick<SourceStatusItem, 'enabled' | 'available' | 'activation_required' | 'status'>;

/** Labels may collide or change. Disambiguate within the source without exposing connection settings. */
export function sourceAccountLabel(account: Account, peers: readonly Account[]): string {
  const name = account.connection_display_name.trim() || account.connection_id;
  const duplicate = peers.some(peer => peer.connection_id !== account.connection_id
    && (peer.connection_display_name.trim() || peer.connection_id) === name);
  return duplicate ? name + ' · ' + account.connection_id : name;
}

/** Scope presentation consent to one binding inside the current center, profile and purpose. */
export function sourceBindingKey(item: Binding): string {
  return JSON.stringify([item.source_name, item.plugin_id, item.connection_id, item.connection_revision]);
}

export function canReadSourceMedia(item: Access): boolean {
  return item.enabled && !item.activation_required && item.available !== false
    && item.status !== 'disabled' && item.status !== 'setup_required';
}
