import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { DEFAULT_PERSONALITY_CONFIG, personasApi } from '@/api/modules/personas';
import * as preview from '@/api/modules/chatPreview';
import PersonalityModern from '@/components/personality/PersonalityModern';
import { appendRound, trialHistory, type TrialRound } from '@/components/personality/trial/trialModel';

vi.mock('react-i18next', async original => ({
  ...await original<typeof import('react-i18next')>(),
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'zh-CN' } }),
}));
vi.mock('@/components/personality/PersonaThoughts', () => ({ PersonaThoughts: () => null }));
vi.mock('@/components/personality/PersonaRelationshipCard', () => ({ PersonaRelationshipCard: () => null }));

const config = structuredClone(DEFAULT_PERSONALITY_CONFIG);
config.name = 'Aster';
config.identity_core = {
  identity_statement: 'An observer', values_loved: ['trains'], values_rejected: ['waste'], attention_biases: [],
};
config.idiolect.sentence_style = 'Short';
config.registers.chat.behavior = 'Listen';
const record = {
  default_name: config.name, has_translations: false,
  persona_id: 'active', config, name: config.name, locale: 'zh',
  slug: 'current', avatar_path: '', group_name: '', sort_order: 0, is_builtin: false, seed_slug: null,
  created_at: 1, updated_at: 2, description: '',
};
function answer(text: string): preview.TrialAnswer {
  return { bubbles: [text], receipt: {
    input_key: text.padEnd(64, '0'), context_key: 'a'.repeat(64), unchanged: false, active_register: 'chat', stage: 'initial',
  } };
}

beforeEach(() => {
  sessionStorage.clear();
  vi.spyOn(personasApi, 'getActive').mockResolvedValue({ success: true, persona_id: record.persona_id });
  vi.spyOn(personasApi, 'list').mockResolvedValue({ success: true, message: 'ok', data: [record] });
  vi.spyOn(personasApi, 'get').mockResolvedValue({ success: true, message: 'ok', data: record });
  vi.spyOn(personasApi, 'update').mockRejectedValue(new Error('Unexpected update'));
  vi.spyOn(personasApi, 'create').mockRejectedValue(new Error('Unexpected creation'));
  vi.spyOn(personasApi, 'setActive').mockRejectedValue(new Error('Unexpected switch'));
});
afterEach(() => vi.restoreAllMocks());

function click(key: string) {
  fireEvent.click(screen.getByRole('button', { name: 'personality.trial.' + key }));
}
function send(text: string) {
  fireEvent.change(screen.getByLabelText('personality.trial.input'), { target: { value: text } });
  click('send');
}
function change(key: string, value: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'personality.fields.' + key }), { target: { value } });
}
async function open() {
  render(<PersonalityModern embedded authoringLocale="zh" />);
  await screen.findByRole('heading', { name: 'Aster' });
}

it('compares the same prefix, restores a selected version and sends only its reply', async () => {
  const call = vi.spyOn(preview, 'previewDraft')
    .mockResolvedValueOnce(answer('first')).mockResolvedValueOnce(answer('before'))
    .mockResolvedValueOnce(answer('after')).mockResolvedValueOnce(answer('end'));
  await open();
  click('try');
  send('hello');
  await screen.findByText('first');
  send('one secret question');
  await screen.findByText('before');
  click('edit');
  change('name', 'Nova');
  click('try');
  click('compare');
  await screen.findByText('after');
  const request = call.mock.calls[2][0];
  expect(request.message.content).toBe('one secret question');
  expect(request.history).toEqual([{ role: 'user', content: 'hello' }, { role: 'assistant', content: 'first' }]);
  expect(request.persona_override.name).toBe('Nova');
  expect(request.trial.compare_with?.input_key).toBe(answer('before').receipt.input_key);
  expect(screen.getByText('before')).toBeVisible();
  click('choose');
  expect(screen.getByRole('heading', { name: 'Aster' })).toBeVisible();
  send('continue');
  await screen.findByText('end');
  expect(call.mock.calls[3][0].history.map(item => item.content)).toEqual(['hello', 'first', 'one secret question', 'before']);
  expect(personasApi.update).not.toHaveBeenCalled();
  expect(personasApi.setActive).not.toHaveBeenCalled();
  expect(personasApi.create).not.toHaveBeenCalled();
  expect(JSON.stringify(sessionStorage)).not.toContain('one secret question');
});

it('compares against the saved version without reverting the draft and can undo multiple edits', async () => {
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('draft')).mockResolvedValueOnce(answer('saved'));
  await open();
  change('name', 'Vega');
  change('description', 'New bio');
  click('try');
  send('hello');
  await screen.findByText('draft');
  click('compareSaved');
  await screen.findByText('saved');
  expect(call.mock.calls[1][0].persona_override.name).toBe('Aster');
  expect(screen.getByRole('heading', { name: 'Vega' })).toBeVisible();
  click('undo');
  expect(screen.queryByText('New bio')).toBeNull();
  click('undo');
  expect(screen.getByRole('heading', { name: 'Aster' })).toBeVisible();
  expect(screen.getByTestId('personality-save')).toBeDisabled();
});

it('skips unchanged input, resamples explicitly and resets on stage change or invalid context', async () => {
  const same = answer('original');
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(same)
    .mockResolvedValueOnce({ bubbles: [], receipt: { ...same.receipt, unchanged: true } })
    .mockResolvedValueOnce(answer('sample')).mockResolvedValueOnce(answer('fresh'))
    .mockRejectedValueOnce(new preview.TrialContextChanged());
  await open();
  click('try');
  send('hey');
  await screen.findByText('original');
  click('edit');
  change('description', 'Card only');
  click('try');
  click('compare');
  await screen.findByText('personality.trial.unchanged');
  expect(screen.getByText('original')).toBeVisible();
  expect(screen.queryByText('personality.trial.silent')).toBeNull();
  click('resample');
  await screen.findByText('sample');
  expect(call.mock.calls[2][0].trial.resample).toBe(true);
  click('familiar');
  fireEvent.click(screen.getByRole('button', { name: 'personality.registers.task' }));
  send('try again');
  await screen.findByText('fresh');
  expect(call.mock.calls[3][0]).toMatchObject({ history: [], trial: { mode: 'familiar', category: 'task' } });
  click('resample');
  await screen.findByText('personality.trial.changed');
  expect(screen.queryByText('fresh')).toBeNull();
});

it('cancels an in-flight preview before changing draft and ignores a late reply', async () => {
  let finish: (value: preview.TrialAnswer) => void = () => {};
  const call = vi.spyOn(preview, 'previewDraft').mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  await open();
  click('try');
  send('secret');
  fireEvent.click(screen.getByTestId('personality-create-card'));
  expect(call.mock.calls[0][1].aborted).toBe(true);
  await act(async () => finish(answer('late')));
  click('try');
  expect(screen.getByText('personality.trial.missing')).toBeVisible();
  expect(screen.queryByText('late')).toBeNull();
  expect(screen.getByLabelText('personality.trial.input')).toBeDisabled();
});

it('keeps the message on error, handles IME composition and isolates new draft trials', async () => {
  const call = vi.spyOn(preview, 'previewDraft').mockRejectedValueOnce(new Error('network')).mockResolvedValueOnce(answer('new'));
  vi.spyOn(personasApi, 'resolveGenerationIntent').mockResolvedValue({
    success: true, message: 'ok', data: { status: 'original', candidates: [], confidence: 1, requires_confirmation: false, explicit_constraints: [] },
  });
  vi.spyOn(personasApi, 'generateWithProgress').mockResolvedValue({ success: true, message: 'ok', data: config });
  await open();
  fireEvent.click(screen.getByTestId('personality-create-card'));
  fireEvent.change(screen.getByTestId('persona-custom-description'), { target: { value: 'Example' } });
  fireEvent.click(screen.getByTestId('persona-custom-generate'));
  await waitFor(() => expect(screen.getByTestId('personality-save')).toBeEnabled());
  click('try');
  const input = screen.getByLabelText('personality.trial.input');
  fireEvent.change(input, { target: { value: 'secret message' } });
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
  expect(call).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByText('personality.trial.failed');
  expect(input).toHaveValue('secret message');
  click('send');
  await screen.findByText('new');
  expect(personasApi.create).not.toHaveBeenCalled();
  expect(JSON.stringify(sessionStorage)).not.toContain('secret message');
});

it('keeps the last ten complete pairs, including visible reactions, and never invents a silent reply', () => {
  let rounds: TrialRound[] = [];
  for (let i = 0; i < 13; i++) {
    const reply = answer('a' + i);
    if (i === 5 || i === 6) reply.bubbles = [];
    if (i === 6) reply.reaction = '🙂';
    rounds = appendRound(rounds, 'q' + i, { draft: { config }, answer: reply });
  }
  const prefix = trialHistory(rounds.slice(0, -1));
  expect(prefix).toHaveLength(19);
  expect(prefix[0].content).toBe('q2');
  expect(prefix[18].content).toBe('a11');
  expect(prefix.filter(m => m.content === '🙂')).toHaveLength(1);
});

function tune() {
  fireEvent.click(screen.getByRole('button', { name: 'personality.tuning.title' }));
  fireEvent.click(screen.getByRole('button', { name: 'personality.tuning.voice' }));
  fireEvent.change(screen.getByLabelText('personality.tuning.input'), { target: { value: 'more natural' } });
  fireEvent.click(screen.getByRole('button', { name: 'personality.tuning.preview' }));
}
function candidate() {
  const revised = structuredClone(config);
  revised.name = 'Wrong name';
  revised.idiolect.sentence_style = 'Understated';
  revised.registers.chat.behavior = 'Unwanted register change';
  revised.identity_core.identity_statement = 'Wrong identity';
  return revised;
}

it('proposes a scoped patch and re-answer before applying, without injecting the instruction into the chat', async () => {
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('start'))
    .mockResolvedValueOnce(answer('original')).mockResolvedValueOnce(answer('proposed')).mockResolvedValueOnce(answer('followup'));
  const adjust = vi.spyOn(personasApi, 'adjust').mockResolvedValue({ success: true, message: 'ok', data: candidate() });
  await open();
  click('try');
  send('hello');
  await screen.findByText('start');
  send('I won a prize');
  await screen.findByText('original');
  tune();
  await screen.findByText('proposed');
  const history = [{ role: 'user', content: 'hello' }, { role: 'assistant', content: 'start' }];
  expect(adjust.mock.calls[0][0]).toMatchObject({ instruction: 'more natural', target_language: 'Chinese', scope: 'voice',
    target: { active_register: 'chat', sample: { history, question: 'I won a prize', reply: 'original' } } });
  expect(call.mock.calls[2][0]).toMatchObject({
    history, message: { role: 'user', content: 'I won a prize' },
    persona_override: { ...config, idiolect: { ...config.idiolect, sentence_style: 'Understated' } },
  });
  expect(JSON.stringify(call.mock.calls[2][0])).not.toContain('more natural');
  expect(screen.getByText('Understated')).toBeVisible();
  expect(screen.getByTestId('personality-save')).toBeDisabled();
  expect(JSON.stringify(sessionStorage)).not.toContain('Understated');
  fireEvent.click(screen.getByRole('button', { name: 'personality.tuning.apply' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(screen.getByTestId('personality-save')).toBeEnabled();
  expect(JSON.stringify(sessionStorage)).toContain('Understated');
  expect(JSON.stringify(sessionStorage)).not.toContain('I won a prize');
  click('undo');
  expect(screen.getByTestId('personality-save')).toBeDisabled();
  send('continue');
  await screen.findByText('followup');
  expect(call.mock.calls[3][0].history[3].content).toBe('original');
  expect(personasApi.update).not.toHaveBeenCalled();
});

it('lets a failed adjustment retry with its instruction and discard the proposed version', async () => {
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('original'))
    .mockRejectedValueOnce(new Error('failed')).mockResolvedValueOnce(answer('proposed')).mockResolvedValueOnce(answer('next'));
  vi.spyOn(personasApi, 'adjust').mockResolvedValue({ success: true, message: 'ok', data: candidate() });
  await open();
  click('try');
  send('first');
  await screen.findByText('original');
  tune();
  await screen.findByText('personality.tuning.failed');
  expect(screen.getByLabelText('personality.tuning.input')).toHaveValue('more natural');
  fireEvent.click(screen.getByRole('button', { name: 'personality.tuning.preview' }));
  await screen.findByText('proposed');
  fireEvent.click(screen.getByRole('button', { name: 'personality.tuning.cancel' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(screen.getByTestId('personality-save')).toBeDisabled();
  send('again');
  await screen.findByText('next');
  expect(call.mock.calls[3][0].history[1].content).toBe('original');
  expect(call.mock.calls[3][0].persona_override).toEqual(config);
});

it('prevents a late adjustment from starting another model call after cancellation', async () => {
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('original'));
  let finish: (value: Awaited<ReturnType<typeof personasApi.adjust>>) => void = () => {};
  const adjust = vi.spyOn(personasApi, 'adjust').mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  await open();
  click('try');
  send('first');
  await screen.findByText('original');
  tune();
  fireEvent.click(screen.getByRole('button', { name: 'personality.tuning.cancel' }));
  await act(async () => finish({ success: true, message: 'ok', data: candidate() }));
  expect(adjust.mock.calls[0][1]?.aborted).toBe(true);
  expect(call).toHaveBeenCalledTimes(1);
  expect(screen.getByTestId('personality-save')).toBeDisabled();
});
