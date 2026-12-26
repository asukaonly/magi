import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import { personasApi, type PersonalityConfig } from '../api/modules/personas';

vi.mock('@/runtime/config', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/runtime/config')>(),
  getRuntimeConfig: () => ({ apiBaseUrl: 'http://localhost/api' }),
}));

function makeGeneratedConfig(): PersonalityConfig {
  return {
    name: 'Soryu',
    avatar: '',
    description: 'quietly intense persona',
    appearance_prompt: '',
    identity_core: {
      identity_statement: 'a guarded pilot',
      values_loved: [],
      values_rejected: [],
      attention_biases: [],
    },
    idiolect: {
      sentence_style: 'sharp and restrained',
      vocab_available: [],
      vocab_avoided: [],
      structural_quirks: [],
    },
    registers: {},
    situational_shifts: [],
    closeness_growth: { familiar: '', close: '', turning_point: '' },
    interim_lines: {},
    bootstrap: null,
  };
}

it('rejects lossy persona order changes before sending a write', async () => {
  const put = vi.spyOn(api, 'put').mockResolvedValue({ success: true, message: 'ok' });
  try {
    for (const sort_order of [1.5, Number.MAX_SAFE_INTEGER + 1, Number.NaN]) {
      await expect(personasApi.update('p', { expected_updated_at: 1, sort_order })).rejects.toThrow(RangeError);
    }
    expect(put).not.toHaveBeenCalled();
    await personasApi.update('p', { expected_updated_at: 1, sort_order: 0 });
    expect(put).toHaveBeenCalledWith('/personas/p', { expected_updated_at: 1, sort_order: 0 });
  } finally {
    put.mockRestore();
  }
});

describe('personasApi generation jobs', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('keeps polling custom persona generation jobs beyond three minutes', async () => {
    vi.useFakeTimers();
    const generated = makeGeneratedConfig();
    let pollCount = 0;

    vi.spyOn(personasApi, 'startGenerationJob').mockResolvedValue({
      success: true,
      message: 'started',
      data: { job_id: 'job-1', status: 'running', stages: [] },
    });
    vi.spyOn(personasApi, 'getGenerationJob').mockImplementation(async () => {
      pollCount += 1;
      if (pollCount >= 185) {
        return {
          success: true,
          message: 'done',
          data: {
            job_id: 'job-1',
            status: 'completed',
            stages: [],
            data: generated,
          },
        };
      }
      return {
        success: true,
        message: 'running',
        data: { job_id: 'job-1', status: 'running', stages: [] },
      };
    });

    const resultPromise = personasApi.generateWithProgress({
      description: 'eva里的明日香',
      target_language: 'Chinese',
    });

    await vi.advanceTimersByTimeAsync(185_000);

    await expect(resultPromise).resolves.toMatchObject({
      success: true,
      data: { name: 'Soryu' },
    });
  });

  it('marks a poll network failure as non-terminal and keeps the job id', async () => {
    vi.useFakeTimers();
    vi.spyOn(personasApi, 'startGenerationJob').mockResolvedValue({
      success: true,
      message: 'started',
      data: { job_id: 'job-poll', request_id: 'request-poll', status: 'running', stages: [] },
    });
    vi.spyOn(personasApi, 'getGenerationJob').mockRejectedValue(
      new Error('poll network unavailable'),
    );

    const resultPromise = personasApi.generateWithProgress({
      description: 'retryable persona',
      request_id: 'request-poll',
    });
    const expectation = expect(resultPromise).rejects.toMatchObject({
      message: 'poll network unavailable',
      terminal: false,
      generationJobId: 'job-poll',
    });
    await vi.advanceTimersByTimeAsync(1_000);

    await expectation;
  });

  it('marks an explicit failed job as terminal', async () => {
    vi.spyOn(personasApi, 'startGenerationJob').mockResolvedValue({
      success: true,
      message: 'failed',
      data: {
        job_id: 'job-failed',
        request_id: 'request-failed',
        status: 'failed',
        stages: [],
        error: 'generation rejected',
        error_code: 'GENERATION_REJECTED',
      },
    });

    await expect(
      personasApi.generateWithProgress({
        description: 'terminal persona',
        request_id: 'request-failed',
      }),
    ).rejects.toMatchObject({
      message: 'generation rejected',
      code: 'GENERATION_REJECTED',
      terminal: true,
      generationJobId: 'job-failed',
    });
  });

  it.each([
    { request_id: 'another-request' }, { draft_id: 'another-draft' }, { job_id: 'another-job' },
  ])('refuses to deliver a restored result with a different owner %o', async (mismatch) => {
    const request = { request_id: 'r', draft_id: 'draft', description: 'Mine' };
    const progress = vi.fn();
    vi.spyOn(personasApi, 'getGenerationJob').mockResolvedValue({
      success: true, message: 'ok', data: {
        job_id: 'job', request_id: 'r', draft_id: 'draft', status: 'completed',
        data: makeGeneratedConfig(), stages: [], ...mismatch,
      },
    });
    await expect(personasApi.generateWithProgress(request, progress, 'job')).rejects.toMatchObject({
      terminal: true, code: 'PERSONA_JOB_UNAVAILABLE',
    });
    expect(progress).not.toHaveBeenCalled();
  });

  it('rejects a poll that changes jobs before delivering a result', async () => {
    vi.useFakeTimers();
    const progress = vi.fn();
    vi.spyOn(personasApi, 'startGenerationJob').mockResolvedValue({
      success: true, message: 'ok', data: { job_id: 'expected', status: 'running', stages: [] },
    });
    vi.spyOn(personasApi, 'getGenerationJob').mockResolvedValue({
      success: true, message: 'ok',
      data: { job_id: 'unexpected', status: 'completed', stages: [], data: makeGeneratedConfig() },
    });
    const check = expect(personasApi.generateWithProgress({ description: 'mine' }, progress))
      .rejects.toMatchObject({ terminal: true, code: 'PERSONA_JOB_UNAVAILABLE' });
    await vi.advanceTimersByTimeAsync(1000);
    await check;
    expect(progress).toHaveBeenCalledOnce();
  });

  it('leaves expired jobs for explicit regeneration without automatically starting over', async () => {
    const start = vi.spyOn(personasApi, 'startGenerationJob');
    vi.spyOn(personasApi, 'getGenerationJob').mockRejectedValue({ status: 404 });
    await expect(personasApi.generateWithProgress({ description: 'mine' }, undefined, 'old')).rejects.toMatchObject({
      terminal: true, code: 'PERSONA_JOB_UNAVAILABLE',
    });
    expect(start).not.toHaveBeenCalled();
    start.mockRejectedValueOnce({ status: 409 });
    await expect(personasApi.generateWithProgress({ description: 'mismatch' })).rejects.toMatchObject({
      terminal: true, code: 'PERSONA_JOB_UNAVAILABLE',
    });
  });

  it('rejects malformed results before displaying the progress or the dossier', async () => {
    const progress = vi.fn();
    vi.spyOn(api, 'post').mockResolvedValue({
      success: true, message: 'ok',
      data: { job_id: 'job', status: 'completed', data: makeGeneratedConfig(), stages: [],
        reference_dossier: { sources: [{ url: 'invalid' }] } },
    });
    await expect(personasApi.generateWithProgress({ description: 'mine' }, progress)).rejects.toMatchObject({
      terminal: true, code: 'PERSONA_JOB_UNAVAILABLE',
    });
    expect(progress).not.toHaveBeenCalled();
  });

  it('keeps a failed start request retryable without inventing a job id', async () => {
    const startSpy = vi
      .spyOn(personasApi, 'startGenerationJob')
      .mockRejectedValue(new Error('start response lost'));
    const request = {
      description: 'start retry',
      request_id: 'request-stable',
    };

    await expect(personasApi.generateWithProgress(request)).rejects.toMatchObject({
      message: 'start response lost',
      terminal: false,
      generationJobId: undefined,
    });
    expect(startSpy).toHaveBeenCalledWith(request);
  });
});

describe('personasApi avatar URLs', () => {
  it('does not turn generated avatar text into a broken static image URL', () => {
    expect(personasApi.getAvatarUrl('惣流·明日香·兰格雷')).toBe('');
  });

  it('resolves image filenames to the built-in static avatar directory', () => {
    expect(personasApi.getAvatarUrl('echo.png')).toBe('http://localhost/static/avatars/echo.png');
  });
});

describe('personasApi relationship norms', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates and returns relationship summary payload', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      success: true,
      message: 'ok',
      data: {
        persona_id: 'p-1',
        stage: 'familiar',
        total_interactions: 18,
        active_days: 5,
        turning_point_reached: false,
        norms: [
          {
            norm_id: 'norm-1',
            category: 'style',
            content: 'Keep engineering answers brief and direct',
            evidence_text: '',
            confidence: 0.9,
            created_at: 100,
            updated_at: 100,
          },
        ],
      },
    });

    const summary = await personasApi.getRelationship('p-1');
    expect(summary.stage).toBe('familiar');
    expect(summary.norms).toHaveLength(1);
    expect(api.get).toHaveBeenCalledWith('/personas/p-1/relationship', { signal: undefined });
  });

  it('rejects malformed or mismatched relationship payloads', async () => {
    vi.spyOn(api, 'get')
      .mockResolvedValueOnce({
        success: true,
        message: 'ok',
        data: {
          persona_id: 'p-other',
          stage: 'initial',
          total_interactions: 0,
          active_days: 0,
          turning_point_reached: false,
          norms: [],
        },
      })
      .mockResolvedValueOnce({
        success: true,
        message: 'ok',
        data: {
          persona_id: 'p-1',
          stage: 'unknown_stage',
          total_interactions: 0,
          active_days: 0,
          turning_point_reached: false,
          norms: [],
        },
      });

    await expect(personasApi.getRelationship('p-1')).rejects.toThrow('Relationship persona mismatch');
    await expect(personasApi.getRelationship('p-1')).rejects.toThrow();
  });

  it('deletes a learned relationship norm', async () => {
    vi.spyOn(api, 'delete').mockResolvedValue({ success: true, message: '', deleted: true } as never);
    await expect(personasApi.deleteRelationshipNorm('p-1', 'norm-1')).resolves.toBe(true);
    expect(api.delete).toHaveBeenCalledWith('/personas/p-1/relationship/norms/norm-1');
  });
});

it('rejects incomplete adjustment responses and supports cancellation', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ success: true, message: 'ok', data: { name: 'Incomplete' } });
  try {
    const signal = new AbortController().signal;
    const request = { current_config: makeGeneratedConfig(), instruction: 'Shorter' };
    await expect(personasApi.adjust(request, signal)).rejects.toThrow();
    expect(post).toHaveBeenCalledWith('/personality/adjust', request, expect.objectContaining({ signal }));
  } finally {
    post.mockRestore();
  }
});
