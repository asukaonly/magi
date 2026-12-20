import { z } from 'zod';
import { fetchService, type ServiceSession } from '@/client/http';
import {
  demoRequests as input, demoResponses as output, matchesEvidence,
  type DemoAsk, type DemoDecision, type DemoEvidence, type DemoExperiences,
  type DemoMemories, type DemoScale, type DemoSearch, type DemoSearchParams,
  type DemoState, type DemoThread, type DemoTimeline,
} from './contracts';

export interface DemoClient {
  state(signal?: AbortSignal): Promise<DemoState>;
  memories(signal?: AbortSignal): Promise<DemoMemories>;
  experiences(signal?: AbortSignal): Promise<DemoExperiences>;
  timeline(day: string, scale: DemoScale, signal?: AbortSignal): Promise<DemoTimeline>;
  thread(thread: string, signal?: AbortSignal): Promise<DemoThread>;
  evidence(ids: readonly string[], signal?: AbortSignal): Promise<DemoEvidence>;
  search(params: DemoSearchParams, signal?: AbortSignal): Promise<DemoSearch>;
  ask(id: string, revision: string): Promise<DemoAsk>;
  decide(id: string, action: string, revision: string): Promise<DemoDecision>;
  reset(revision: string): Promise<DemoState>;
  dispose(): void;
}

export class DemoError extends Error {
  constructor(readonly status: number) {
    super('Demo request failed');
    this.name = 'DemoError';
  }
}

// Match only the dedicated owner's announcement. Never accept a deployment
// configuration, URL with user information, or alternate spelling of loopback.
const announcement = z.strictObject({
  baseUrl: z.string().regex(/^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}\/api$/)
    .refine(url => URL.canParse(url)),
  sessionToken: z.string().regex(/^[A-Za-z0-9_-]{32,256}$/),
});

function checked<T>(schema: z.ZodType<T>, value: unknown, status: number): T {
  const parsed = schema.safeParse(value);
  if (!parsed.success) throw new DemoError(status);
  return parsed.data;
}

/** A visit owns its entire transport. It cannot renew, switch centers or retry writes. */
export function createDemoClient(launch: unknown): DemoClient {
  const credentials = checked(announcement, launch, 0);
  const { baseUrl } = credentials;
  const owner = new AbortController();
  const session: ServiceSession = {
    baseUrl,
    signal: owner.signal,
    token: async () => credentials.sessionToken,
    renew: async () => undefined,
    assertCurrent: () => owner.signal.throwIfAborted(),
  };

  async function request<T>(
    path: string, schema: z.ZodType<T>, body?: object, signal?: AbortSignal,
  ): Promise<T> {
    const timeout = AbortSignal.timeout(30_000);
    const read = signal ? AbortSignal.any([signal, timeout]) : timeout;
    try {
      read.throwIfAborted();
      const response = await fetchService(session, `${baseUrl}/demo/${path}`, {
        signal: read, cache: 'no-store', referrerPolicy: 'no-referrer',
        ...(body && {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        }),
      });
      if (!response.ok) throw new DemoError(response.status);
      const data: unknown = await response.json();
      // Reading the body can outlive the view even after the HTTP request succeeds.
      session.assertCurrent();
      read.throwIfAborted();
      return checked(schema, data, 502);
    } catch (error) {
      if (owner.signal.aborted || signal?.aborted) {
        throw new DOMException('Demo request cancelled', 'AbortError');
      }
      if (error instanceof DemoError) throw error;
      // Never include a token, URL, search term, transport error or response in logs.
      throw new DemoError(timeout.aborted ? 408 : 0);
    }
  }

  return {
    state: signal => request('state', output.state, undefined, signal),
    memories: signal => request('memories', output.memories, undefined, signal),
    experiences: signal => request('experiences', output.experiences, undefined, signal),
    timeline: async (day, scale, signal) => {
      const path = `timeline/${checked(input.date, day, 422)}?scale=${checked(input.scale, scale, 422)}`;
      return request(path, output.timeline, undefined, signal);
    },
    thread: async (thread, signal) =>
      request(`threads/${checked(input.id, thread, 422)}`, output.thread, undefined, signal),
    evidence: async (ids, signal) => {
      const body = checked(input.evidence, { ids }, 422);
      const result = await request('evidence', output.evidence, body, signal);
      if (!matchesEvidence(body.ids, result.records)) throw new DemoError(502);
      return result;
    },
    search: async (params, signal) =>
      request('search', output.search, checked(input.search, params, 422), signal),
    ask: async (id, revision) => request('ask', output.ask, checked(input.ask, { id, revision }, 422)),
    decide: async (id, action, revision) =>
      request('decide', output.decision, checked(input.decision, { id, action, revision }, 422)),
    reset: async revision => request('reset', output.state, checked(input.reset, { revision }, 422)),
    dispose: () => {
      credentials.sessionToken = '';
      owner.abort();
    },
  };
}
