import type { SourceSyncFailure } from '@/api/modules/sources';

/** Keep recovery actions independent of raw, platform-specific error text. */
export function sourceSyncRecovery(failure?: SourceSyncFailure | null) {
  switch (failure?.code) {
    case 'missing_observation_time':
      return { action: 'updatePlugin', title: 'sourceRecovery.missingTimeTitle' } as const;
    case 'file_access_denied':
    case 'permission_required':
      return { action: 'authorize', title: 'sourceRecovery.permissionTitle' } as const;
    default:
      return null;
  }
}
