import { expect, it } from 'vitest';
import { validateSynthesisJob, validateTTSConfiguration } from '@/api/generated/tts-validators';

it('rejects malformed TTS replies instead of presenting fabricated progress', () => {
  expect(validateSynthesisJob({ job_id: 'job', state: 'completed' })).toBe(false);
  expect(validateSynthesisJob({ job_id: 'job', state: 'running', audio: 'base64' })).toBe(false);
  expect(validateTTSConfiguration({ settings: { engine: 'browser' }, revision: 'r', voices: [] })).toBe(false);
});

it('rejects unknown capabilities and malformed reference assets', async () => {
  const { modernTTSConfiguration } = await import('./fixtures/tts');
  const config = modernTTSConfiguration();
  expect(validateTTSConfiguration(config)).toBe(true);
  expect(validateTTSConfiguration({ ...config, models: [{ ...config.models[0], reference_audio: 'maybe' }] })).toBe(false);
  expect(validateTTSConfiguration({ ...config, reference_audio: [{ id: '../../voice', name: 'voice', seconds: 5 }] })).toBe(false);
});


it('rejects incomplete retirement notices before showing migration advice', async () => {
  const { ttsConfiguration } = await import('./fixtures/tts');
  const config = ttsConfiguration();
  const valid = { shutdown_date: '2027-01-06', replacement: 'gpt-realtime-2.1-mini' };
  const validates = (retirement: unknown) => validateTTSConfiguration({
    ...config, models: [{ ...config.models[0], engine: 'remote', runtime: 'remote', retirement }],
  });
  expect(validates(valid)).toBe(true);
  expect(validates({ ...valid, replacement: '' })).toBe(false);
  expect(validates({ ...valid, shutdown_date: 'next week' })).toBe(false);
  expect(validates({ shutdown_date: valid.shutdown_date })).toBe(false);
});
