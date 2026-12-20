import { invoke } from '@tauri-apps/api/core';
import { createDemoClient, type DemoClient } from './client';

/** One native lease. Closing it also cancels a launch still waiting for its port. */
export function startVisit() {
  const visitId = crypto.randomUUID();
  let client: DemoClient | undefined;
  let closing: Promise<void> | undefined;
  const ready = invoke<unknown>('start_demo_visit', { visitId }).then(async launch => {
    if (closing) throw new Error('Visit cancelled');
    client = createDemoClient(launch);
    return { client, state: await client.state() };
  });
  function close() {
    client?.dispose();
    closing ??= invoke<void>('stop_demo_visit', { visitId }).catch((error: unknown) => {
      closing = undefined;
      throw error;
    });
    return closing;
  }
  return { ready, close };
}

export type Visit = ReturnType<typeof startVisit>;
export type VisitSession = Awaited<Visit['ready']>;
