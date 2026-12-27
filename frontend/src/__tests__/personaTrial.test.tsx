import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { DEFAULT_PERSONALITY_CONFIG, personasApi } from '@/api/modules/personas';
import { APP_EVENTS } from '@/constants/events';
import * as preview from '@/api/modules/chatPreview';
import PersonalityModern from '@/components/personality/PersonalityModern';
import { createFreeformPersona } from '@/components/personality/authoring/freeform';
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

it('trials the unmodified text with no structured tuning action', async () => {
  const raw = createFreeformPersona('Aster', '  # Aster\n\nKeep it short.  ');
  vi.mocked(personasApi.get).mockResolvedValue({ success: true, message: 'ok', data: { ...record, config: raw } });
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('ok'));
  await open();
  click('try');
  send('hello');
  await screen.findByText('ok');
  expect(call.mock.calls[0][0].persona_override).toEqual(raw);
  expect(screen.queryByRole('button', { name: 'personality.tuning.title' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'personality.trial.resample' })).toBeEnabled();
  expect(personasApi.update).not.toHaveBeenCalled();
});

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

it.each(['public_person_reference', 'fictional_reference'] as const)(
  'sends only the saved public identity when adjusting %s and retains a rejected instruction',
  async (source_kind) => {
    const canonical_identity = { source_kind, name: 'Lin', aliases: ['Lin Wu'], context: 'Studio' };
    vi.mocked(personasApi.get).mockResolvedValue({ success: true, message: 'ok', data: {
      ...record,
      reference_dossier: {
        schema_version: 1, reference_fingerprint: 'source-1', grounding_status: 'disabled', identity_status: 'unverified',
        research_level: 'none', profile_dimensions: {}, evidence: [], unknowns: [], contradictions: [], sources: [],
        coverage: 0, volatility: 'unknown', sufficient: false, canonical_identity, model_inferences: ['Excluded guess'],
      },
    } });
    const previewCall = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('original'));
    const adjust = vi.spyOn(personasApi, 'adjust').mockRejectedValueOnce({ status: 422, code: 'PERSONA_REFERENCE_CHECK_FAILED' });
    await open();
    click('try');
    send('first');
    await screen.findByText('original');
    tune();
    await screen.findByText('personality.tuning.failed');
    expect(screen.getByLabelText('personality.tuning.input')).toHaveValue('more natural');
    expect(previewCall).toHaveBeenCalledOnce();
    expect(screen.getByTestId('personality-save')).toBeDisabled();
    const submitted = adjust.mock.calls[0][0];
    expect(submitted.intent).toBeUndefined();
    if (source_kind === 'public_person_reference') {
      expect(submitted.public_reference).toEqual(canonical_identity);
    } else {
      expect(submitted).not.toHaveProperty('public_reference');
    }
    expect(JSON.stringify(submitted)).not.toContain('Excluded guess');
  },
);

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

function identity(key: string) {
  fireEvent.click(screen.getByRole('button', { name: 'personality.identity.' + key }));
}

it('starts an independent copy from the visible version while preserving the original draft and trial boundary', async () => {
  const seven = {
    ...config, name: 'Seven', identity_core: { ...config.identity_core, identity_statement: 'Seven likes Seven Mile Beach.' },
    bootstrap: { opening_line: "I'm Seven.", style_instruction: 'Easy', max_rounds: 1 },
  };
  vi.mocked(personasApi.get).mockResolvedValue({ success: true, message: 'ok', data: {
    ...record, name: 'Seven', config: seven, is_builtin: true, has_translations: true, default_name: 'Seven', locale: 'en',
  } });
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('source reply'))
    .mockResolvedValueOnce(answer('fresh reply'));
  vi.mocked(personasApi.create).mockImplementation(async request => ({ success: true, message: 'ok', data: {
    ...record, locale: 'en', persona_id: request.persona_id!, updated_at: 3,
    config: JSON.parse(request.config_json), name: 'June', default_name: 'June',
  } }));
  render(<PersonalityModern embedded authoringLocale="zh" />);
  await screen.findByRole('heading', { name: 'Seven' });
  change('description', 'Unpublished description');
  click('try');
  send('private trial');
  await screen.findByText('source reply');
  identity('copy');
  fireEvent.change(screen.getByRole('textbox', { name: 'personality.identity.newName' }), { target: { value: 'May' } });
  identity('copyConfirm');
  await screen.findByRole('heading', { name: 'May' });
  expect(screen.getByText(/personality[.]identity[.]fresh/)).toBeVisible();
  expect(screen.queryByTestId('persona-custom-description')).toBeNull();
  change('name', 'June');
  click('try');
  expect(screen.queryByText('personality.trial.current')).toBeNull();
  send('new trial');
  await screen.findByText('fresh reply');
  expect(call.mock.calls[1][0]).toMatchObject({ history: [], trial: { mode: 'initial' }, persona_override: {
    name: 'June', description: 'Unpublished description', bootstrap: { opening_line: "I'm June." },
    identity_core: { identity_statement: 'June likes Seven Mile Beach.' },
  } });
  expect(screen.queryByText('source reply')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /Aster/ }));
  await screen.findByRole('heading', { name: 'Seven' });
  expect(screen.getByRole('textbox', { name: 'personality.fields.description' })).toHaveValue('Unpublished description');
  expect(screen.getByRole('button', { name: 'personality.identity.copy' })).toBeDisabled();
  fireEvent.click(screen.getByTestId('personality-create-card'));
  await screen.findByRole('heading', { name: 'June' });
  expect(personasApi.create).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId('personality-save'));
  await waitFor(() => expect(personasApi.create).toHaveBeenCalledTimes(1));
  const created = vi.mocked(personasApi.create).mock.calls[0][0];
  expect(created.persona_id).not.toBe(record.persona_id);
  expect(created.locale).toBe('en');
  expect(created.reference_dossier).toBeUndefined();
  expect(created.config_json).not.toContain('private trial');
  expect(created.config_json).not.toContain('new trial');
  expect(personasApi.setActive).not.toHaveBeenCalled();
  expect(personasApi.update).not.toHaveBeenCalled();
});

it('distinguishes presentation, expression and core. Only a confirmed core edit updates the original person', async () => {
  vi.mocked(personasApi.update).mockImplementation(async (id, request) => ({ success: true, message: 'ok',
    data: { ...record, persona_id: id, updated_at: 3, config: JSON.parse(request.config_json!) } }));
  await open();
  change('name', 'Nova');
  expect(screen.getByText('personality.identity.presentation')).toBeVisible();
  fireEvent.click(screen.getByText('personality.sections.idiolect'));
  change('sentenceStyle', 'Friendly');
  expect(screen.getByText('personality.identity.expression')).toBeVisible();
  fireEvent.click(screen.getByText('personality.sections.identityCore'));
  change('identityStatement', 'A different outlook');
  expect(screen.getByText('personality.identity.core')).toBeVisible();
  fireEvent.click(screen.getByTestId('personality-save'));
  await screen.findByRole('dialog');
  expect(personasApi.update).not.toHaveBeenCalled();
  identity('saveConfirm');
  await waitFor(() => expect(personasApi.update).toHaveBeenCalledWith('active', expect.objectContaining({
    expected_updated_at: 2, presentation_locale: 'zh', name: 'Nova',
  })));
  expect(personasApi.create).not.toHaveBeenCalled();
});

it('confirms explicit discard, resetting answers, unsaved changes and undo', async () => {
  vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('trial message'));
  await open();
  change('name', 'Nova');
  click('try');
  send('try');
  await screen.findByText('trial message');
  identity('discard');
  identity('discardConfirm');
  await screen.findByRole('heading', { name: 'Aster' });
  click('try');
  expect(screen.queryByText('trial message')).toBeNull();
  expect(screen.queryByText('personality.trial.undo')).toBeNull();
  expect(personasApi.update).not.toHaveBeenCalled();
});

function signed(text: string, key: string): preview.TrialAnswer {
  const base = answer(text);
  return { ...base, receipt: { ...base.receipt, stage: 'familiar', history_key: key.repeat(64) } };
}

it('opts into the selected relationship, signs only chosen rounds and excludes all private samples from tuning', async () => {
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(answer('isolated'))
    .mockResolvedValueOnce(signed('private first', 'a')).mockResolvedValueOnce(signed('private second', 'b'))
    .mockResolvedValueOnce(signed('private version', 'c')).mockResolvedValueOnce(signed('next response', 'd'))
    .mockResolvedValueOnce(answer('new conversation'));
  const adjustment = vi.spyOn(personasApi, 'adjust').mockResolvedValue({ success: true, message: 'ok', data: candidate() });
  await open();
  click('try');
  send('ordinary question');
  await screen.findByText('isolated');
  expect(call.mock.calls[0][0].trial).not.toHaveProperty('persona_id');
  click('current');
  expect(screen.queryByText('isolated')).toBeNull();
  expect(screen.getByText('personality.trial.readOnly')).toBeVisible();
  send('private original question');
  await screen.findByText('private first');
  expect(screen.getByText('personality.trial.actual.familiar')).toBeVisible();
  expect(call.mock.calls[1][0]).toMatchObject({
    history: [], trial: { mode: 'current', persona_id: 'active', expected_updated_at: 2, presentation_locale: 'zh' },
  });
  send('private followup');
  await screen.findByText('private second');
  expect(call.mock.calls[2][0].trial).toMatchObject({ history_key: 'a'.repeat(64) });
  tune();
  await screen.findByText('private version');
  expect(screen.getByText('personality.tuning.currentHint')).toBeVisible();
  expect(adjustment.mock.calls[0][0].target).toEqual({ active_register: 'chat' });
  expect(JSON.stringify(adjustment.mock.calls[0][0])).not.toContain('private');
  expect(call.mock.calls[3][0]).toMatchObject({
    history: call.mock.calls[2][0].history, message: { role: 'user', content: 'private followup' },
    trial: { mode: 'current', history_key: 'a'.repeat(64) },
  });
  fireEvent.click(screen.getByRole('button', { name: 'personality.tuning.apply' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  send('continue');
  await screen.findByText('next response');
  const next = call.mock.calls[4][0];
  expect(next.history[3].content).toBe('private version');
  expect(next.trial).toMatchObject({ history_key: 'c'.repeat(64) });
  expect(JSON.stringify(sessionStorage)).not.toContain('private');
  expect(JSON.stringify(sessionStorage)).not.toContain('c'.repeat(64));
  click('close');
  send('start anew');
  await screen.findByText('new conversation');
  expect(call.mock.calls[5][0].history).toEqual([]);
  expect(call.mock.calls[5][0].trial).not.toHaveProperty('history_key');
  expect(personasApi.setActive).not.toHaveBeenCalled();
  expect(personasApi.update).not.toHaveBeenCalled();
});

it('drops a pending private reply on memory clear and retains the form', async () => {
  let finish: (value: preview.TrialAnswer) => void = () => {};
  const call = vi.spyOn(preview, 'previewDraft').mockResolvedValueOnce(signed('private first', 'a'))
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
    .mockRejectedValueOnce(new preview.TrialRelationshipUnavailable());
  await open();
  change('description', 'This edit survives');
  click('try');
  click('current');
  send('question');
  await screen.findByText('private first');
  send('second');
  act(() => { window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED)); });
  expect(call.mock.calls[1][1].aborted).toBe(true);
  await act(async () => { finish(signed('too late', 'b')); });
  expect(screen.queryByText('private first')).toBeNull();
  expect(screen.queryByText('too late')).toBeNull();
  expect(screen.getByText('personality.trial.changed')).toBeVisible();
  send('retry');
  await screen.findByText('personality.trial.unavailable');
  expect(call.mock.calls[2][0].history).toEqual([]);
  click('edit');
  expect(screen.getByRole('textbox', { name: 'personality.fields.description' })).toHaveValue('This edit survives');
});
