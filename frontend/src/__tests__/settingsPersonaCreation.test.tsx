import { toast } from 'sonner';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_PERSONALITY_CONFIG, personasApi, personaReferenceDossierSchema, type PersonalityGenerateResponse, type PersonaReferenceDossier,
} from '@/api/modules/personas';
import { usePersonaConfirmation } from '@/components/onboarding/usePersonaConfirmation';
import PersonalityModern from '@/components/personality/PersonalityModern';
import { createFreeformPersona, FREEFORM_LIMIT } from '@/components/personality/authoring/freeform';

vi.mock('react-i18next', async (importOriginal) => ({
  ...await importOriginal<typeof import('react-i18next')>(),
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'zh-CN' } }),
}));
vi.mock('sonner', () => ({ toast: { warning: vi.fn(), success: vi.fn(), error: vi.fn() } }));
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
  default_name: 'Current', has_translations: false,
  persona_id: 'active', config: { ...config, name: 'Current' }, name: 'Current', locale: 'zh',
  slug: 'current', avatar_path: '', group_name: '', sort_order: 0, is_builtin: false, seed_slug: null,
  created_at: 1, updated_at: 2, description: '',
};
const dossier: PersonaReferenceDossier = {
  schema_version: 1, reference_fingerprint: 'source-1', grounding_status: 'disabled', identity_status: 'unverified',
  research_level: 'none', profile_dimensions: {}, evidence: [], unknowns: [], contradictions: [], sources: [],
  coverage: 0, volatility: 'unknown', sufficient: false,
};

const setupApis = () => {
  vi.spyOn(personasApi, 'getActive').mockResolvedValue({ success: true, persona_id: record.persona_id });
  vi.spyOn(personasApi, 'list').mockResolvedValue({ success: true, message: 'ok', data: [record] });
  vi.spyOn(personasApi, 'get').mockResolvedValue({ success: true, message: 'ok', data: record });
  const create = vi.spyOn(personasApi, 'create').mockImplementation(async (input) => ({
    success: true, message: 'ok',
    data: {
      ...record, persona_id: input.persona_id!, config: JSON.parse(input.config_json), locale: input.locale!,
      reference_dossier: input.reference_dossier,
    },
  }));
  const resolve = vi.spyOn(personasApi, 'resolveGenerationIntent').mockResolvedValue({
    success: true, message: 'ok',
    data: { status: 'original', candidates: [], confidence: 1, requires_confirmation: false, explicit_constraints: [] },
  });
  const verify = vi.spyOn(personasApi, 'verifyReferenceIdentity').mockRejectedValue(new Error('No verification expected'));
  const generate = vi.spyOn(personasApi, 'generateWithProgress').mockResolvedValue({ success: true, message: 'ok', data: config });
  return { create, resolve, verify, generate };
};

async function openCreation() {
  await screen.findByRole('heading', { name: 'Current' });
  fireEvent.click(screen.getByTestId('personality-create-card'));
}
function describeDraft(text: string) {
  fireEvent.change(screen.getByTestId('persona-custom-description'), { target: { value: text } });
  fireEvent.click(screen.getByTestId('persona-custom-generate'));
}
const nameField = () => screen.getByRole('textbox', { name: 'personality.fields.name' });
const save = () => screen.getByTestId('personality-save');
const promptField = () => screen.getByRole('textbox', { name: 'personality.fields.freeformPrompt' });
const chooseMethod = (key: string) => fireEvent.click(screen.getByRole('radio', { name: 'personality.freeform.' + key }));

describe('settings persona prompt editing', () => {
  beforeEach(() => sessionStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it('creates directly from multiline text, counts code points and never truncates an oversized paste', async () => {
    const { create, generate, resolve, verify } = setupApis();
    const first = render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    chooseMethod('write');
    expect(screen.queryByTestId('persona-custom-generate')).toBeNull();
    expect(screen.queryByText('personality.sections.identityCore')).toBeNull();
    expect(screen.queryByText('personality.sections.registers')).toBeNull();
    fireEvent.change(nameField(), { target: { value: 'Aster' } });
    fireEvent.change(promptField(), { target: { value: '  \n ' } });
    expect(save()).toBeDisabled();
    const full = '🌻'.repeat(FREEFORM_LIMIT);
    fireEvent.change(promptField(), { target: { value: full + 'x' } });
    expect(promptField()).toHaveValue(full + 'x');
    expect(screen.getByRole('alert')).toHaveTextContent('personality.validationIssues.freeformLength');
    expect(save()).toBeDisabled();
    fireEvent.change(promptField(), { target: { value: full } });
    expect(screen.getByText('12000 / 12000')).toBeInTheDocument();
    expect(save()).toBeEnabled();
    const text = '  # Aster\n\n- 嗨！🌻\n    Indented.   \n';
    fireEvent.change(promptField(), { target: { value: text } });
    first.unmount();
    render(<PersonalityModern embedded authoringLocale="zh" />);
    await openCreation();
    expect(promptField()).toHaveValue(text);
    fireEvent.click(save());
    await waitFor(() => expect(create).toHaveBeenCalledOnce());
    const request = create.mock.calls[0][0];
    expect(request.locale).toBe('en');
    expect(JSON.parse(request.config_json)).toEqual(createFreeformPersona('Aster', text));
    expect(request.reference_dossier).toBeUndefined();
    await waitFor(() => expect(screen.queryByText('personality.discardDraft')).toBeNull());
    expect(promptField()).toHaveValue(text);
    expect(screen.queryByRole('radiogroup', { name: 'personality.freeform.mode' })).toBeNull();
    for (const call of [generate, resolve, verify]) expect(call).not.toHaveBeenCalled();
  });

  it('keeps generated fields and pending instructions separate from a handwritten replacement', async () => {
    const { create, generate } = setupApis();
    const generated = { ...config, description: 'Rail enthusiast', appearance_prompt: 'Blue cap' };
    generate.mockResolvedValue({ success: true, message: 'ok', data: generated, reference_dossier: dossier });
    const first = render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    describeDraft('Likes trains');
    await screen.findByRole('heading', { name: 'Aster' });
    fireEvent.click(screen.getByText('Likes trains'));
    fireEvent.change(screen.getByTestId('persona-custom-description'), { target: { value: 'Pending idea' } });
    expect(save()).toBeDisabled();
    chooseMethod('write');
    expect(promptField()).toHaveValue('');
    expect(screen.queryByTestId('persona-custom-description')).toBeNull();
    fireEvent.change(promptField(), { target: { value: 'An entirely different persona.' } });
    fireEvent.change(nameField(), { target: { value: 'New name' } });
    expect(save()).toBeEnabled();
    first.unmount();
    render(<PersonalityModern embedded authoringLocale="zh" />);
    await openCreation();
    chooseMethod('assisted');
    expect(nameField()).toHaveValue('New name');
    expect(screen.getByTestId('persona-custom-description')).toHaveValue('Pending idea');
    fireEvent.click(screen.getByText('personality.sections.identityCore'));
    expect(screen.getByRole('textbox', { name: 'personality.fields.identityStatement' })).toHaveValue('An observer');
    chooseMethod('write');
    expect(promptField()).toHaveValue('An entirely different persona.');
    fireEvent.click(save());
    await waitFor(() => expect(create).toHaveBeenCalledOnce());
    expect(JSON.parse(create.mock.calls[0][0].config_json)).toEqual(
      createFreeformPersona('New name', 'An entirely different persona.', generated));
    expect(create.mock.calls[0][0].reference_dossier).toBeUndefined();
    expect(generate).toHaveBeenCalledOnce();
  });

  it('never sends an inactive prompt to the generation workflow or overwrites it on acceptance', async () => {
    const { resolve, generate } = setupApis();
    render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    chooseMethod('write');
    fireEvent.change(nameField(), { target: { value: 'Jules' } });
    const text = 'An unpublished prompt';
    fireEvent.change(promptField(), { target: { value: text } });
    chooseMethod('assisted');
    describeDraft('Enjoys radios');
    await waitFor(() => expect(generate).toHaveBeenCalledOnce());
    expect(generate.mock.calls[0][0].current_config?.name).toBe('Jules');
    expect(JSON.stringify(resolve.mock.calls)).not.toContain(text);
    expect(JSON.stringify(generate.mock.calls)).not.toContain(text);
    chooseMethod('write');
    expect(promptField()).toHaveValue(text);
  });

  it('resumes both unsaved variants and edits or copies the saved prompt without changing its text on rename', async () => {
    const { create } = setupApis();
    const update = vi.spyOn(personasApi, 'update').mockImplementation(async (id, request) => ({
      success: true, message: 'ok', data: {
        ...record, persona_id: id, updated_at: 3, config: JSON.parse(request.config_json!),
      },
    }));
    const first = render(<PersonalityModern embedded authoringLocale="zh" />);
    await screen.findByRole('heading', { name: 'Current' });
    fireEvent.click(screen.getByText('personality.sections.identityCore'));
    fireEvent.change(screen.getByRole('textbox', { name: 'personality.fields.identityStatement' }),
      { target: { value: 'Pending edit' } });
    chooseMethod('write');
    expect(save()).toBeDisabled();
    const text = 'Current listens.\n\n  Quietly. ';
    fireEvent.change(promptField(), { target: { value: text } });
    first.unmount();
    render(<PersonalityModern embedded authoringLocale="en" />);
    await screen.findByRole('heading', { name: 'Current' });
    expect(promptField()).toHaveValue(text);
    chooseMethod('structured');
    fireEvent.click(screen.getByText('personality.sections.identityCore'));
    expect(screen.getByRole('textbox', { name: 'personality.fields.identityStatement' })).toHaveValue('Pending edit');
    chooseMethod('write');
    expect(promptField()).toHaveValue(text);
    fireEvent.click(save());
    expect(update).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('personality.identity.saveConfirm'));
    await waitFor(() => expect(screen.queryByText('personality.freeform.switchHint')).toBeNull());
    expect(update).toHaveBeenCalledWith('active', expect.objectContaining({
      presentation_locale: 'zh', expected_updated_at: 2,
    }));
    expect(JSON.parse(update.mock.calls[0][1].config_json!)).toEqual(createFreeformPersona('Current', text));
    fireEvent.change(promptField(), { target: { value: text + 'A new line.' } });
    fireEvent.click(screen.getByText('personality.identity.copy'));
    fireEvent.change(screen.getByRole('textbox', { name: 'personality.identity.newName' }), { target: { value: 'Copy' } });
    fireEvent.click(screen.getByText('personality.identity.copyConfirm'));
    expect(promptField()).toHaveValue(text + 'A new line.');
    expect(screen.queryByTestId('persona-custom-generate')).toBeNull();
    fireEvent.click(save());
    await waitFor(() => expect(create).toHaveBeenCalledOnce());
    expect(create.mock.calls[0][0].persona_id).not.toBe('active');
    expect(JSON.parse(create.mock.calls[0][0].config_json)).toEqual(createFreeformPersona('Copy', text + 'A new line.'));
  });
});

describe('settings persona creation', () => {
  beforeEach(() => sessionStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it('generates from a sentence without a placeholder and keeps the chosen language at save', async () => {
    const { resolve, generate, create, verify } = setupApis();
    const view = render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    expect(nameField()).toHaveValue('');
    expect(save()).toBeDisabled();
    expect(save()).toHaveTextContent('personality.save');
    describeDraft('A railway enthusiast');
    await screen.findByRole('heading', { name: 'Aster' });
    expect(resolve).toHaveBeenCalledWith(expect.objectContaining({ target_language: 'English' }));
    const request = generate.mock.calls[0][0];
    expect(request).toMatchObject({
      description: 'A railway enthusiast', target_language: 'English',
      intent: { source_kind: 'original', research: { preference: 'disabled' } },
      draft_id: expect.any(String), request_id: expect.any(String),
    });
    expect(request).not.toHaveProperty('current_config');
    expect(verify).not.toHaveBeenCalled();
    expect(screen.queryByTestId('persona-custom-description')).not.toBeInTheDocument();
    expect(save()).toBeEnabled();
    fireEvent.click(screen.getByText('A railway enthusiast'));
    expect(screen.getByTestId('persona-custom-description')).toHaveValue('A railway enthusiast');
    fireEvent.change(screen.getByTestId('persona-custom-description'), { target: { value: '' } });
    expect(screen.getByTestId('persona-custom-description')).toHaveValue('');
    fireEvent.click(screen.getByRole('button', { name: 'personaPreview.cancelDescriptionEdit' }));
    view.rerender(<PersonalityModern embedded authoringLocale="zh" />);
    expect(screen.getByTestId('persona-authoring-language')).toHaveTextContent('personaPreview.authoringLanguage.en');
    fireEvent.click(save());
    await waitFor(() => expect(create).toHaveBeenCalledOnce());
    expect(create.mock.calls[0][0]).toMatchObject({ locale: 'en', persona_id: expect.any(String) });
    await waitFor(() => expect(screen.queryByRole('button', { name: 'personality.discardDraft' })).not.toBeInTheDocument());
    fireEvent.click(screen.getByTestId('personality-create-card'));
    expect(screen.getByTestId('persona-custom-description')).toHaveValue('');
    expect(nameField()).toHaveValue('');
  });

  it('retains a confirmed source, disabled research, author language, manual name and dossier across remounts', async () => {
    const { resolve, generate, create, verify } = setupApis();
    resolve.mockResolvedValue({
      success: true, message: 'ok',
      data: {
        status: 'ambiguous', confidence: 0.8, requires_confirmation: true, selected_candidate_id: 'one',
        candidates: ['one', 'two'].map((id) => ({
          candidate_id: id, source_kind: 'fictional_reference', name: 'Scout', work_title: id, confidence: 0.8,
        })),
        explicit_constraints: ['No formality'],
      },
    });
    generate.mockResolvedValue({ success: true, message: 'ok', data: config, reference_dossier: dossier });
    const first = render(<PersonalityModern embedded authoringLocale="zh" />);
    await openCreation();
    fireEvent.change(nameField(), { target: { value: '我起的名字' } });
    expect(save()).toBeDisabled();
    expect(screen.getByText('personality.validation.missing')).toBeInTheDocument();
    describeDraft('像 Scout 那样');
    await screen.findByTestId('persona-reference-editor');
    expect(save()).toBeDisabled();
    expect(generate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('persona-reference-fidelity-traits'));
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();
    fireEvent.click(screen.getByTestId('persona-reference-candidate-two'));
    fireEvent.click(screen.getByTestId('persona-reference-advanced-toggle'));
    fireEvent.change(screen.getByTestId('persona-reference-version'), { target: { value: 'Early years' } });
    expect(screen.getByTestId('persona-reference-other')).toHaveAttribute('aria-checked', 'false');
    fireEvent.click(screen.getByTestId('persona-reference-research-toggle'));
    first.unmount();
    const second = render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    expect(screen.getByTestId('persona-reference-research-toggle')).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('persona-reference-candidate-two')).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(screen.getByTestId('persona-custom-generate'));
    await screen.findByTestId('persona-reference-summary');
    expect(screen.queryByTestId('persona-reference-refresh')).not.toBeInTheDocument();
    expect(generate.mock.calls[0][0]).toMatchObject({
      target_language: 'Chinese', current_config: { name: '我起的名字' },
      intent: { reference: { work_title: 'two', version: 'Early years' }, research: { preference: 'disabled' } },
    });
    expect(verify).not.toHaveBeenCalled();
    expect(generate.mock.calls[0][0].intent?.reference).not.toHaveProperty('candidateId');
    expect(nameField()).toHaveValue('我起的名字');
    second.unmount();
    render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    expect(screen.getByTestId('persona-reference-summary')).toHaveTextContent('two');
    fireEvent.click(save());
    await waitFor(() => expect(create).toHaveBeenCalledOnce());
    expect(create.mock.calls[0][0]).toMatchObject({ locale: 'zh', reference_dossier: dossier });
    expect(JSON.parse(create.mock.calls[0][0].config_json).name).toBe('我起的名字');
    expect(resolve).toHaveBeenCalledOnce();
    expect(generate).toHaveBeenCalledOnce();
  });

  it('revises the same source without losing hand edits and saves only the accepted revision', async () => {
    const { generate, resolve, create, verify } = setupApis();
    resolve.mockResolvedValue({
      success: true, message: 'ok',
      data: {
        status: 'resolved', candidates: [{
          candidate_id: 'one', source_kind: 'fictional_reference', name: 'Scout', work_title: 'Novel', confidence: 1,
        }],
        selected_candidate_id: 'one', confidence: 1, requires_confirmation: true, explicit_constraints: [],
      },
    });
    const revised = { ...dossier, reference_fingerprint: 'source-2' };
    generate.mockResolvedValueOnce({ success: true, message: 'ok', data: config, reference_dossier: dossier })
      .mockResolvedValueOnce({
        success: true, message: 'ok', data: { ...config, name: 'New', description: 'A new draft' },
        reference_dossier: revised,
      });
    render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    describeDraft('Inspired by Scout');
    await screen.findByTestId('persona-reference-editor');
    fireEvent.click(screen.getByTestId('persona-reference-research-toggle'));
    fireEvent.click(screen.getByTestId('persona-custom-generate'));
    await screen.findByTestId('persona-reference-summary');
    fireEvent.change(nameField(), { target: { value: 'My name' } });
    fireEvent.click(screen.getByTestId('persona-reference-edit'));
    expect(save()).toBeDisabled();
    fireEvent.change(screen.getByTestId('persona-reference-work'), { target: { value: 'Film' } });
    fireEvent.click(screen.getByTestId('persona-custom-generate'));
    expect(await screen.findByTestId('persona-reference-summary')).toHaveTextContent('Film');
    expect(generate.mock.calls[1][0].request_id).not.toEqual(generate.mock.calls[0][0].request_id);
    expect(generate.mock.calls[1][0]).toMatchObject({
      current_config: { name: 'My name' },
      intent: { reference: { work_title: 'Film' }, research: { preference: 'disabled' } },
    });
    expect(verify).not.toHaveBeenCalled();
    expect(resolve).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByTestId('persona-reference-edit'));
    fireEvent.change(screen.getByTestId('persona-reference-work'), { target: { value: 'Not submitted' } });
    expect(save()).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'personaPreview.cancelDescriptionEdit' }));
    expect(nameField()).toHaveValue('My name');
    expect(screen.getByTestId('persona-reference-summary')).toHaveTextContent('Film');
    fireEvent.click(save());
    await waitFor(() => expect(create).toHaveBeenCalledOnce());
    expect(create.mock.calls[0][0].reference_dossier).toEqual(revised);
    expect(JSON.parse(create.mock.calls[0][0].config_json)).toMatchObject({ name: 'My name', description: 'A new draft' });
  });

  it('keeps a conflicting submission editable and regenerates only after a new click', async () => {
    const { generate, resolve } = setupApis();
    generate.mockRestore();
    const start = vi.spyOn(personasApi, 'startGenerationJob').mockImplementation(async (request) => ({
      success: true, message: 'ok',
      data: {
        job_id: 'replacement', draft_id: request.draft_id, request_id: request.request_id,
        status: 'completed', stages: [], data: config,
      },
    }));
    start.mockRejectedValueOnce(new Error('Acknowledgement lost'));
    render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    fireEvent.change(nameField(), { target: { value: 'Handwritten' } });
    describeDraft('Enjoys rail travel');
    await screen.findByText('Acknowledgement lost');
    expect(start).toHaveBeenCalledOnce();
    start.mockRejectedValueOnce({ status: 409 });
    fireEvent.click(screen.getByTestId('persona-custom-generate'));
    await screen.findByText('personaPreview.generationUnavailable');
    expect(start).toHaveBeenCalledTimes(2);
    expect(start.mock.calls[1][0]).toEqual(start.mock.calls[0][0]);
    expect(nameField()).toHaveValue('Handwritten');
    fireEvent.click(screen.getByTestId('persona-custom-generate'));
    await waitFor(() => expect(save()).toBeEnabled());
    expect(start).toHaveBeenCalledTimes(3);
    expect(start.mock.calls[2][0].request_id).not.toEqual(start.mock.calls[0][0].request_id);
    expect(start.mock.calls[2][0].draft_id).toEqual(start.mock.calls[0][0].draft_id);
    expect(resolve).toHaveBeenCalledOnce();
    expect(nameField()).toHaveValue('Handwritten');
  });

  it('shows real progress, resumes the same job after switching and ignores late results after discard', async () => {
    const { generate, resolve } = setupApis();
    let finish: (response: PersonalityGenerateResponse) => void = () => {};
    const pending = new Promise<PersonalityGenerateResponse>((settle) => { finish = settle; });
    generate.mockImplementation(async (_, progress) => {
      progress?.({ job_id: 'job-one', status: 'running', stages: [{ stage_id: 'dynamics', status: 'running' }] });
      return pending;
    });
    render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    describeDraft('A patient observer');
    await screen.findByText('personaPreview.generationStages.dynamics');
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();
    expect(screen.getByRole('radio', { name: 'personality.freeform.write' })).toBeDisabled();
    expect(nameField()).toBeDisabled();
    fireEvent.click(screen.getByText('Current', { selector: 'span' }));
    await openCreation();
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
    expect(resolve).toHaveBeenCalledOnce();
    expect(generate.mock.calls[1][2]).toBe('job-one');
    expect(generate.mock.calls[1][0]).toEqual(generate.mock.calls[0][0]);
    fireEvent.click(screen.getByRole('button', { name: 'personality.discardDraft' }));
    await openCreation();
    await act(async () => { finish({ success: true, message: 'ok', data: config }); });
    expect(nameField()).toHaveValue('');
    expect(screen.getByTestId('persona-custom-description')).toHaveValue('');
  });
});

it('offers a reset for a renamed preset and flags remaining mentions without rewriting them', async () => {
  sessionStorage.clear();
  setupApis();
  vi.spyOn(personasApi, 'get').mockResolvedValue({ success: true, message: 'ok', data: {
    ...record, default_name: 'Seven', locale: 'en', is_builtin: true, has_translations: true,
    config: { ...config, name: 'Seven', identity_core: { ...config.identity_core, identity_statement: 'Seven likes Seven Mile Beach.' } },
  } });
  render(<PersonalityModern embedded authoringLocale="zh" />);
  await screen.findByRole('heading', { name: 'Seven' });
  fireEvent.change(nameField(), { target: { value: 'Sev' } });
  expect(screen.getByText('personality.englishName')).toBeVisible();
  expect(screen.getByText('personality.checkName')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'personality.resetName' }));
  expect(nameField()).toHaveValue('Seven');
  expect(save()).toBeDisabled();
  vi.restoreAllMocks();
});

describe('reference identity, research consent and recovery', () => {
  beforeEach(() => sessionStorage.clear());
  afterEach(() => vi.restoreAllMocks());
  const first = { source_kind: 'public_person_reference' as const, name: 'Lin', context: 'Artist @lin-a' };
  const second = { ...first, context: 'Chef @lin-b' };
  async function openReference() {
    const calls = setupApis();
    calls.resolve.mockResolvedValue({
      success: true, message: 'ok',
      data: {
        status: 'resolved', candidates: [{ ...first, confidence: 0.8, candidate_id: 'one' }],
        requires_confirmation: true, confidence: 0.8, explicit_constraints: [],
      },
    });
    render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    describeDraft('Someone like Lin');
    await screen.findByTestId('persona-reference-editor');
    return { ...calls, submit: screen.getByTestId('persona-custom-generate') };
  }

  it('resolves same-name alternatives once and drops the earlier source and verification fingerprint', async () => {
    const { verify, generate, submit } = await openReference();
    verify.mockResolvedValue({
      success: true, message: 'ok',
      data: {
        status: 'ambiguous', canonical_identity: first, alternatives: [second], confidence: 0.5,
        requires_confirmation: true, sources: [], reference_fingerprint: 'old-identity', discovery_status: 'partial',
      },
    });
    expect(verify).not.toHaveBeenCalled();
    expect(screen.getByTestId('persona-reference-context')).toBeEnabled();
    expect(screen.getByTestId('persona-reference-version')).toBeEnabled();
    fireEvent.click(screen.getByTestId('persona-reference-advanced-toggle'));
    fireEvent.change(screen.getByTestId('persona-reference-urls'), { target: { value: 'https://example.org/a' } });
    fireEvent.click(submit);
    expect(await screen.findByTestId('persona-reference-candidate-verified-candidate-1')).toHaveTextContent(first.context);
    const alternate = screen.getByTestId('persona-reference-candidate-verified-candidate-2');
    expect(alternate).toHaveTextContent(second.context);
    expect(submit).toBeDisabled();
    expect(screen.getByText('personaPreview.reference.discovery.partial')).toBeInTheDocument();
    fireEvent.click(alternate);
    expect(screen.queryByText('personaPreview.reference.discovery.partial')).not.toBeInTheDocument();
    fireEvent.click(submit);
    await waitFor(() => expect(generate).toHaveBeenCalledOnce());
    expect(verify).toHaveBeenCalledOnce();
    expect(verify.mock.calls[0][0].reference_urls).toEqual(['https://example.org/a']);
    expect(generate.mock.calls[0][0].intent).toMatchObject({
      reference: second,
      research: { identity_ambiguous: false, identity_verified: false, reference_urls: [], verification_fingerprint: null },
    });
  });

  it('defaults to public traits and clears invalidated spellings before activating the next identity', async () => {
    const { submit, verify, generate } = await openReference();
    expect(screen.getByTestId('persona-reference-fidelity-traits')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('persona-reference-fidelity-faithful')).toHaveAttribute('aria-checked', 'false');
    expect(screen.queryByTestId('persona-reference-fidelity-natural')).not.toBeInTheDocument();
    expect(screen.getByTestId('persona-reference-focus')).toBeEnabled();
    expect(screen.getByTestId('persona-reference-expression-balanced')).toBeDisabled();
    fireEvent.change(screen.getByTestId('persona-reference-aliases'), { target: { value: 'one\ntwo\nthree\nfour\nfive' } });
    expect(submit).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent('personaPreview.reference.aliasesInvalid');
    fireEvent.change(screen.getByTestId('persona-reference-name'), { target: { value: 'Other' } });
    expect(screen.getByTestId('persona-reference-aliases')).toHaveValue('');
    expect(submit).toBeEnabled();
    expect(generate).not.toHaveBeenCalled();
    expect(verify).not.toHaveBeenCalled();
  });

  it('creates from a private reference without extra directions or web controls', async () => {
    const { resolve, verify, generate } = setupApis();
    resolve.mockResolvedValue({
      success: true, message: 'ok',
      data: {
        status: 'resolved', requires_confirmation: true, confidence: 0.93, explicit_constraints: [],
        candidates: [{ candidate_id: 'one', source_kind: 'private_person_reference', name: 'Lin', confidence: 0.93 }],
      },
    });
    render(<PersonalityModern embedded authoringLocale="en" />);
    await openCreation();
    describeDraft('A friend who enjoys books');
    await screen.findByTestId('persona-reference-editor');
    expect(screen.getByText('personaPreview.reference.privateHint')).toBeInTheDocument();
    expect(screen.queryByTestId(/^persona-reference-fidelity-/)).not.toBeInTheDocument();
    expect(screen.queryByTestId('persona-reference-research-toggle')).not.toBeInTheDocument();
    fireEvent.change(screen.getByTestId('persona-reference-focus'), { target: { value: 'Enjoys books' } });
    fireEvent.click(screen.getByTestId('persona-reference-advanced-toggle'));
    expect(screen.queryByTestId('persona-reference-urls')).not.toBeInTheDocument();
    expect(screen.getByTestId('persona-reference-expression-balanced')).toBeEnabled();
    fireEvent.click(screen.getByTestId('persona-custom-generate'));
    await waitFor(() => expect(generate).toHaveBeenCalledOnce());
    expect(verify).not.toHaveBeenCalled();
    expect(generate.mock.calls[0][0].intent).toMatchObject({
      source_kind: 'private_person_reference', fidelity_level: 'traits', expression_level: 'balanced',
      reference_focus: 'Enjoys books', research: { preference: 'disabled' },
    });
  });

  it('requires a separate creative choice after failure and preserves the reference without stale links', async () => {
    const { generate, submit, verify } = await openReference();
    fireEvent.click(screen.getByTestId('persona-reference-advanced-toggle'));
    fireEvent.change(screen.getByTestId('persona-reference-urls'), { target: { value: 'https://example.org/a' } });
    fireEvent.click(submit);
    expect(await screen.findByRole('alert')).toHaveTextContent('personaPreview.reference.verificationUnavailable');
    expect(generate).not.toHaveBeenCalled();
    fireEvent.change(screen.getByTestId('persona-reference-focus'), { target: { value: 'Take creative risks' } });
    fireEvent.click(screen.getByTestId('persona-reference-expression-high_contextual'));
    fireEvent.click(screen.getByTestId('persona-reference-use-description'));
    expect(screen.getByTestId('persona-reference-research-toggle')).toHaveAttribute('aria-checked', 'false');
    expect(generate).not.toHaveBeenCalled();
    fireEvent.click(submit);
    await waitFor(() => expect(generate).toHaveBeenCalledOnce());
    expect(verify).toHaveBeenCalledOnce();
    expect(generate.mock.calls[0][0].intent).toMatchObject({
      description_only: true, reference: first, fidelity_level: 'traits',
      reference_focus: 'Take creative risks', expression_level: 'high_contextual',
      research: { preference: 'disabled', force_refresh: false, identity_verified: false, reference_urls: [], verification_fingerprint: null },
    });
    fireEvent.click(await screen.findByTestId('persona-reference-edit'));
    expect(screen.getByTestId('persona-reference-focus')).toHaveValue('Take creative risks');
    expect(screen.getByTestId('persona-reference-expression-high_contextual')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('persona-reference-use-description')).toHaveTextContent('personaPreview.reference.allowPrior');
  });

  it('preserves description-only consent across corrections and a new public candidate until explicitly changed', async () => {
    const { generate, submit, verify } = await openReference();
    verify.mockResolvedValueOnce({
      success: true, message: 'ok', data: {
        status: 'ambiguous', canonical_identity: first, alternatives: [{ ...second, aliases: ['Another'] }],
        confidence: 0.4, requires_confirmation: true, sources: [],
      },
    });
    fireEvent.click(submit);
    fireEvent.click(await screen.findByTestId('persona-reference-candidate-verified-candidate-1'));
    fireEvent.click(screen.getByTestId('persona-reference-use-description'));
    fireEvent.click(screen.getByTestId('persona-reference-candidate-verified-candidate-2'));
    fireEvent.change(screen.getByTestId('persona-reference-version'), { target: { value: 'Early' } });
    fireEvent.change(screen.getByTestId('persona-reference-context'), { target: { value: 'Public TV' } });
    expect(screen.getByTestId('persona-reference-aliases')).toHaveValue('Another');
    fireEvent.change(screen.getByTestId('persona-reference-name'), { target: { value: 'New name' } });
    fireEvent.change(screen.getByTestId('persona-reference-aliases'), { target: { value: 'New spelling' } });
    expect(screen.getByTestId('persona-reference-use-description')).toHaveTextContent('personaPreview.reference.allowPrior');
    fireEvent.click(submit);
    await waitFor(() => expect(generate).toHaveBeenCalledOnce());
    expect(verify).toHaveBeenCalledOnce();
    expect(generate.mock.calls[0][0].intent).toMatchObject({
      description_only: true, reference: { name: 'New name', aliases: ['New spelling'] },
      research: { preference: 'disabled', identity_verified: false, verification_fingerprint: null },
    });
    fireEvent.click(await screen.findByTestId('persona-reference-edit'));
    fireEvent.click(screen.getByTestId('persona-reference-use-description'));
    fireEvent.click(screen.getByTestId('persona-custom-generate'));
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
    expect(generate.mock.calls[1][0].intent).toMatchObject({
      description_only: false, research: { preference: 'disabled' },
    });
  });

  it('keeps a description-only choice after editing the initial sentence and resolving again', async () => {
    const { generate, submit, verify, resolve } = await openReference();
    fireEvent.click(screen.getByTestId('persona-reference-use-description'));
    fireEvent.click(screen.getByTestId('persona-custom-description-edit'));
    fireEvent.change(screen.getByTestId('persona-custom-description'), { target: { value: 'A calmer Lin' } });
    fireEvent.click(submit);
    await waitFor(() => expect(resolve).toHaveBeenCalledTimes(2));
    expect(await screen.findByTestId('persona-reference-use-description')).toHaveTextContent('personaPreview.reference.allowPrior');
    fireEvent.click(submit);
    await waitFor(() => expect(generate).toHaveBeenCalledOnce());
    expect(verify).not.toHaveBeenCalled();
    expect(generate.mock.calls[0][0].intent).toMatchObject({
      description_only: true, research: { preference: 'disabled' },
    });
  });

  it('keeps manual creation offline and bypasses automatic detection', async () => {
    const { generate, resolve, verify } = setupApis();
    render(<PersonalityModern embedded authoringLocale="zh" />);
    await openCreation();
    fireEvent.change(screen.getByTestId('persona-custom-description'), { target: { value: 'nickname' } });
    fireEvent.click(screen.getByTestId('persona-reference-manual'));
    expect(screen.getByTestId('persona-reference-research-toggle')).toHaveAttribute('aria-checked', 'false');
    fireEvent.change(screen.getByTestId('persona-reference-name'), { target: { value: 'Actual' } });
    fireEvent.click(screen.getByTestId('persona-custom-generate'));
    await waitFor(() => expect(generate).toHaveBeenCalledOnce());
    expect(resolve).not.toHaveBeenCalled();
    expect(verify).not.toHaveBeenCalled();
    expect(generate.mock.calls[0][0].intent).toMatchObject({
      description_only: false, reference: { name: 'Actual' }, research: { preference: 'disabled' },
    });
  });

  it('shows weak evidence, read failures and the creative record before and after saving', async () => {
    const { generate, verify, submit, create } = await openReference();
    verify.mockResolvedValue({
      success: true, message: 'ok',
      data: { status: 'verified', canonical_identity: first, alternatives: [], confidence: 1,
        requires_confirmation: false, sources: [], reference_fingerprint: 'fingerprint' },
    });
    const page = {
      domain: 'example.org', title: 'Interviews', source_type: 'official', authority: 0.9, directness: 1,
      summary: 'Told one joke', retrieved_at: '2026', warnings: [], user_provided: false,
    };
    const review = personaReferenceDossierSchema.parse({
      ...dossier, canonical_identity: first, identity_status: 'verified', grounding_status: 'insufficient', discovery_status: 'partial',
      sources: [
        { ...page, source_id: 'a', url: 'https://example.org/', final_url: 'https://news.example.org/archive',
          fetch_status: 'fetched', truncated: true },
        { ...page, source_id: 'b', url: 'https://example.org/b', title: 'Unavailable', fetch_status: 'failed',
          warnings: ['Link requires a login'], user_provided: true },
      ],
      evidence: [{
        dimension: 'speech_rhythm', claim: 'Made a joke at a launch', confidence: 0.4, source_ids: ['a'],
        citations: [{ source_id: 'a', excerpt: 'Told one joke' }], support: 'event',
      }],
      contradictions: ['Dates disagree'], unknowns: ['Everyday behavior'],
      model_inferences: ['Possibly terse'], adaptations: ['Quiet greeting'],
    });
    expect(personaReferenceDossierSchema.safeParse({
      ...review, sources: [{ ...review.sources[0], final_url: 'javascript:alert(1)' }],
    }).success).toBe(false);
    generate.mockResolvedValue({ success: true, message: 'ok', data: config, reference_dossier: review });
    fireEvent.click(submit);
    const summary = await screen.findByTestId('persona-reference-sources');
    expect(summary).toHaveTextContent('personaPreview.reference.discovery.partial');
    fireEvent.click(screen.getByText('personaPreview.reference.sourcesInsufficient'));
    for (const text of ['personaPreview.reference.failedCount', 'Link requires a login',
      'personaPreview.reference.support.event', 'Told one joke', 'Dates disagree', 'Everyday behavior',
      'Possibly terse', 'Quiet greeting', 'personaPreview.reference.partial']) {
      expect(summary).toHaveTextContent(text);
    }
    expect(screen.getByRole('link', { name: /Interviews/ })).toHaveAttribute('href', 'https://news.example.org/archive');
    expect(screen.getByTestId('persona-reference-refresh')).toBeInTheDocument();
    fireEvent.click(save());
    await waitFor(() => expect(create).toHaveBeenCalledOnce());
    expect(create.mock.calls[0][0].reference_dossier).toEqual(review);
    await waitFor(() => expect(screen.queryByTestId('persona-reference-refresh')).not.toBeInTheDocument());
    expect(screen.getByTestId('persona-reference-sources')).toHaveTextContent('Quiet greeting');
    expect(screen.getByTestId('persona-reference-sources')).toHaveTextContent('personaPreview.reference.discovery.partial');
  });

  it('opens the saved record read-only and isolates an invalid external URL from the editor', async () => {
    setupApis();
    vi.mocked(personasApi.get).mockResolvedValue({
      success: true, message: 'ok', data: { ...record, reference_dossier: { ...dossier, adaptations: ['Opening line'] } },
    });
    const view = render(<PersonalityModern embedded authoringLocale="zh" />);
    expect(await screen.findByTestId('persona-reference-sources')).toHaveTextContent('Opening line');
    expect(screen.queryByTestId('persona-reference-refresh')).not.toBeInTheDocument();
    view.unmount();
    vi.mocked(personasApi.get).mockResolvedValue({
      success: true, message: 'ok', data: { ...record, reference_dossier: { ...dossier, sources: [{
        source_id: 'a', url: 'javascript:alert(1)', domain: 'example.org', title: 'Hostile',
        authority: 0, directness: 0, source_type: 'community', summary: '', retrieved_at: '', warnings: [], user_provided: false,
      }] } },
    });
    render(<PersonalityModern embedded authoringLocale="zh" />);
    await screen.findByText('personaPreview.reference.invalidDossier');
    expect(screen.queryByText('Hostile')).not.toBeInTheDocument();
    expect(nameField()).toBeEnabled();
  });

  it('keeps a rejected public draft available for editing in settings and onboarding', async () => {
    const { submit, create } = await openReference();
    create.mockRejectedValue({ status: 422, code: 'PERSONA_REFERENCE_CHECK_FAILED' });
    fireEvent.click(screen.getByTestId('persona-reference-use-description'));
    fireEvent.click(submit);
    await screen.findByTestId('persona-reference-summary');
    fireEvent.click(save());
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('personaPreview.reference.saveBlocked'));
    expect(nameField()).toHaveValue('Aster');
    expect(save()).toBeEnabled();
    const activate = vi.spyOn(personasApi, 'setActive');
    const savePoint = vi.fn();
    const { result } = renderHook(() => usePersonaConfirmation({
      seedSlug: 'custom-1', seedLocale: 'en', selectedCustomPersona: {
        slug: 'custom-1', name: 'Aster', description: 'Custom', config, personaId: 'custom-id',
      },
    }));
    await act(async () => { await result.current.confirm(savePoint); });
    expect(result.current.error).toBe('personaPreview.reference.saveBlocked');
    expect(savePoint).not.toHaveBeenCalled();
    expect(activate).not.toHaveBeenCalled();
  });

  it('separates a failed search from a successful supplied page without guessing that the person is unknown', async () => {
    const { generate, submit, verify } = await openReference();
    verify.mockResolvedValue({
      success: true, message: 'ok', data: {
        status: 'unverified', canonical_identity: first, alternatives: [], confidence: 0, discovery_status: 'unavailable',
        requires_confirmation: false, warning: 'Public sources could not be fetched. Identity remains unverified.',
        sources: [{
          source_id: 'a', url: 'https://example.org/about', title: 'Interviews', domain: 'example.org',
          user_provided: true, fetch_status: 'fetched', authority: 0.5, directness: 0.5,
          source_type: 'user_provided', summary: '', retrieved_at: '', warnings: [],
        }],
      },
    });
    fireEvent.click(submit);
    const notice = await screen.findByRole('alert');
    expect(notice).toHaveTextContent('personaPreview.reference.discovery.unavailable');
    expect(notice).toHaveTextContent('personaPreview.reference.discovery.paused');
    expect(screen.queryByText('personaPreview.reference.verificationUnavailable')).not.toBeInTheDocument();
    expect(screen.queryByText('personaPreview.reference.notice.unavailable')).not.toBeInTheDocument();
    expect(screen.getByTestId('persona-reference-verification-sources')).toHaveTextContent('personaPreview.reference.read.fetched');
    expect(generate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('persona-reference-use-description'));
    expect(screen.queryByText('personaPreview.reference.discovery.unavailable')).not.toBeInTheDocument();
  });

  it('drops stale precheck after a terminal identity error and uses a fresh request', async () => {
    const { generate, submit, verify } = await openReference();
    verify.mockResolvedValue({
      success: true, message: 'ok',
      data: { status: 'verified', canonical_identity: first, alternatives: [], confidence: 1,
        requires_confirmation: false, sources: [], reference_fingerprint: 'fingerprint' },
    });
    generate.mockRejectedValueOnce(Object.assign(new Error('identity'), { code: 'PERSONA_REFERENCE_IDENTITY_CHANGED', terminal: true }));
    fireEvent.click(submit);
    expect(await screen.findByRole('alert')).toHaveTextContent('personaPreview.reference.identityChanged');
    fireEvent.click(submit);
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
    expect(verify).toHaveBeenCalledTimes(2);
    expect(generate.mock.calls[0][0].request_id).not.toBe(generate.mock.calls[1][0].request_id);
  });
});
