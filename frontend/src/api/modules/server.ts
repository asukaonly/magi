import { z } from 'zod';
import { api, unwrapGatewayPayload } from '../client';
import { getRuntimeConfig } from '@/runtime/config';

export const maintenanceSchema = z.object({
  version: z.literal(2), kind: z.enum(['clear', 'restore']).nullable(), operation_id: z.string().nullable(),
  phase: z.enum(['idle', 'admitting', 'pending', 'draining', 'clearing', 'restoring', 'verifying', 'failed', 'completed']),
  content_epoch: z.string().min(1).max(128),
  data_epoch: z.string().min(1).max(128), result: z.unknown().nullable(), error: z.string().nullable(),
});
export type CenterMaintenance = z.infer<typeof maintenanceSchema>;
export const supervisorSchema = z.object({
  phase: z.enum(['starting', 'ready', 'unresponsive', 'backoff', 'cooldown', 'failed', 'stopping']),
  restart_count: z.number().int().nonnegative(),
  last_error: z.string().nullable(),
  next_retry_at_ms: z.number().int().nonnegative().nullable(),
});
export type SupervisorStatus = z.infer<typeof supervisorSchema>;
const infoSchema = z.object({
  server_id: z.string().uuid(), protocol_version: z.literal(3), service_ready: z.boolean(),
  supervisor: supervisorSchema,
  maintenance: maintenanceSchema, plugin_execution: z.literal('server'),
});
const clientSchema = z.object({ client_id: z.string().uuid(), name: z.string(), created_at_ms: z.number(), revoked_at_ms: z.number().nullable(),
  role: z.enum(['admin', 'collector']), collector_scope: z.object({ connection_id: z.string().regex(/^conn_[0-9a-f]{32}$/), source_type: z.string().min(1) }).nullable(),
}).refine((client) => (client.role === 'collector') === (client.collector_scope !== null), 'Invalid client role scope');

const notificationPolicySchema = z.object({ mode: z.enum(['single_device', 'all_devices']) });
export type CenterNotificationMode = z.infer<typeof notificationPolicySchema>['mode'];

const ipAddressSchema = z.union([z.ipv4(), z.ipv6()]);
const pairingNetworkSchema = z.object({
  listen_host: ipAddressSchema,
  listen_port: z.number().int().min(1).max(65535),
  lan_ips: z.array(ipAddressSchema).max(32),
});

export const serverApi = {
  async notificationPolicy() { return notificationPolicySchema.parse(unwrapGatewayPayload(await api.get<unknown>('/server/notification-policy'))); },
  async setNotificationPolicy(mode: CenterNotificationMode) { return notificationPolicySchema.parse(unwrapGatewayPayload(await api.put<unknown>('/server/notification-policy', { mode }))); },
  async claimNotification(notificationId: string): Promise<boolean> {
    const runtime = getRuntimeConfig();
    if (!runtime.serverId || !runtime.dataEpoch || !notificationId) return false;
    return z.object({ allowed: z.boolean() }).parse(unwrapGatewayPayload(await api.post<unknown>('/server/notification-claims', {
      server_id: runtime.serverId, data_epoch: runtime.dataEpoch, notification_id: notificationId,
    }))).allowed;
  },
  async info() {
    const info = infoSchema.parse(unwrapGatewayPayload(await api.get<unknown>('/server/info')));
    if (info.server_id !== getRuntimeConfig().serverId) throw new Error('Center identity changed');
    return info;
  },
  async maintenance(): Promise<CenterMaintenance> {
    return maintenanceSchema.parse(unwrapGatewayPayload(await api.get<unknown>('/server/maintenance')));
  },
  async operation(operationId: string): Promise<CenterMaintenance> {
    const status = maintenanceSchema.parse(unwrapGatewayPayload(await api.get<unknown>(`/server/maintenance/${encodeURIComponent(operationId)}`)));
    if (status.operation_id !== operationId) throw new Error('Maintenance operation identity changed');
    return status;
  },
  async restore(candidateId: string): Promise<CenterMaintenance> {
    const status = maintenanceSchema.parse(unwrapGatewayPayload(await api.post<unknown>(`/memory/portability/restores/${encodeURIComponent(candidateId)}/confirm`)));
    if (status.operation_id !== candidateId || status.kind !== 'restore') throw new Error('Restore operation identity changed');
    return status;
  },
  async clear(operationId: string): Promise<CenterMaintenance> {
    const status = maintenanceSchema.parse(unwrapGatewayPayload(await api.delete<unknown>('/memory/clear', {
      headers: { 'X-Magi-Full-Clear-Transaction': operationId },
    })));
    if (status.operation_id !== operationId) throw new Error('Maintenance operation identity changed');
    return status;
  },
  async clients() { return z.array(clientSchema).parse(unwrapGatewayPayload(await api.get<unknown>('/server/clients'))); },
  async revoke(clientId: string): Promise<void> { await api.delete(`/server/clients/${encodeURIComponent(clientId)}`); },
  async pairingIdentity() {
    const identity = z.object({
      server_id: z.string().uuid(),
      identity_key: z.string().base64().length(44).refine((key) => atob(key).length === 32),
    }).parse(unwrapGatewayPayload(await api.get<unknown>('/server/info')));
    if (identity.server_id !== getRuntimeConfig().serverId) throw new Error('Center identity changed');
    return identity;
  },
  async pairingGrant() {
    return z.object({ pairing_token: z.string(), expires_at_ms: z.number(), network: pairingNetworkSchema.nullable() }).parse(unwrapGatewayPayload(await api.post<unknown>('/server/pairing-grants')));
  },
};
