import { useEffect, useMemo, useState } from 'react';
import { z } from 'zod';
import { sourcesApi } from '@/api/modules/sources';
import type { Experience } from '@/api/modules/timelineExperiences';
import { useTimelineMediaRevision } from '@/components/media/timelineMediaAccess';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { canReadSourceMedia, sourceAccountLabel, sourceBindingKey, sourceMediaAccountSchema } from '@/lib/sourceIdentity';

export const sourceKey = (source: string, connection: string) => JSON.stringify([source, connection]);
interface Account { label: string; binding?: string }
type Accounts = Map<string, Account>;
function readAccounts(input: unknown): Accounts {
  const rows = z.array(sourceMediaAccountSchema).parse(input);
  const accounts: Accounts = new Map();
  for (const row of rows) {
    const key = sourceKey(row.source_name, row.connection_id);
    const peers = rows.filter(other => other.source_name === row.source_name);
    const label = sourceAccountLabel(row, peers);
    const title = row.display_name_translated || row.display_name;
    const unique = peers.filter(other => other.connection_id === row.connection_id).length === 1;
    accounts.set(key, {
      label: title && title !== label ? title + ' · ' + label : label,
      binding: unique && canReadSourceMedia(row) ? sourceBindingKey(row) : undefined,
    });
  }
  return accounts;
}

export type PhotoOwner = Experience | Experience[] | 'settings';
const empty: Accounts = new Map();

// Never apply the status of a previous set of candidates to another list or a replacement library.
export function usePhotoAccounts(scope: string, owner?: PhotoOwner) {
  const revision = useTimelineMediaRevision();
  const [generation, setGeneration] = useState(0);
  const [result, setResult] = useState<{ batch: string; revision: number; generation: number; accounts: Accounts }>();
  const batch = useMemo(() => {
    if (!owner) return null;
    if (owner === 'settings') return JSON.stringify([scope, owner]);
    const ids = (Array.isArray(owner) ? owner : [owner]).flatMap(item =>
      item.cover_candidates?.flatMap(photo => photo.connection_id
        ? [[photo.source, photo.connection_id, photo.asset_ref]] : []) ?? []);
    return ids.length ? JSON.stringify([scope, ids]) : null;
  }, [owner, scope]);
  useTimelineInvalidation(reason => {
    if (reason === 'reset') setResult(undefined);
    setGeneration(current => current + 1);
  }, { includePlugins: true });
  useEffect(() => {
    if (!batch || revision < 0) return;
    let active = true;
    const publish = (accounts: Accounts) => {
      if (active) setResult({ batch, generation, revision, accounts });
    };
    void sourcesApi.getStatus().then(({ sources }) => publish(readAccounts(sources))).catch(() => publish(empty));
    return () => { active = false; };
  }, [batch, generation, revision]);
  const same = batch && result?.batch === batch ? result : undefined;
  return {
    accounts: same?.accounts ?? empty,
    suspended: !!batch && (same?.generation !== generation || same.revision !== revision || revision < 0),
    revision,
  };
}
