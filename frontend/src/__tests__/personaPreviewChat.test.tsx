import { useState, type ComponentProps } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  PersonaPreviewChat,
  type CustomPersonaDraft,
  type PersonaCreationDraft,
} from '../components/onboarding/PersonaPreviewChat';
import { createEmptyCreationDraft, creationDraftSchema } from '../components/personality/authoring/personaCreationModel';
import { createFreeformPersona, FREEFORM_LIMIT } from '../components/personality/authoring/freeform';
import {
  buildPreviewHistory,
  PREVIEW_HISTORY_TURN_LIMIT,
} from '../components/onboarding/persona-preview/personaPreviewModel';
import { toolsApi } from '../api/modules/tools';
import { personasApi, type SeedPreview, type PersonalityConfig } from '../api/modules/personas';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: 'zh-CN' },
  }),
}));

// Mock the streaming client so tests don't hit the network
const mockStream = vi.fn();
vi.mock('../api/modules/chatPreview', () => ({
  streamChatPreview: (...args: any[]) => mockStream(...args),
}));

function makeAsyncIter(chunks: (string | { reactionEmoji: string })[]) {
  return (async function* () {
    for (const c of chunks) yield c;
  })();
}

const previews: SeedPreview[] = [
  {
    seed_slug: 'nova',
    name: 'Nova',
    description: 'Polished assistant',
    avatar: '/avatars/nova.png',
    group: 'en',
    order: 0,
  },
  {
    seed_slug: 'ember',
    name: 'Ember',
    description: 'Deep listener',
    avatar: '/avatars/ember.png',
    group: 'en',
    order: 1,
  },
];

const languageProps = {
  locale: 'zh' as const,
  communicationLanguage: 'auto' as const,
  onCommunicationLanguageChange: vi.fn(),
};

type ControlledPersonaPreviewProps = Omit<
  ComponentProps<typeof PersonaPreviewChat>,
  | 'activeSeed'
  | 'onActiveSeedChange'
  | 'previewsLoading'
  | 'disabled'
  | 'confirmationError'
  | keyof typeof languageProps
> & {
  locale?: 'zh' | 'en';
  initialActiveSeed?: string | null;
  onActiveSeedChange?: (seedSlug: string | null) => void;
  previewsLoading?: boolean;
  disabled?: boolean;
  confirmationError?: string | null;
};

function ControlledPersonaPreview({
  initialActiveSeed = 'nova',
  onActiveSeedChange,
  previewsLoading = false,
  disabled = false,
  confirmationError = null,
  ...props
}: ControlledPersonaPreviewProps): JSX.Element {
  const [activeSeed, setActiveSeed] = useState<string | null>(initialActiveSeed);

  return (
    <PersonaPreviewChat
      {...languageProps}
      {...props}
      activeSeed={activeSeed}
      previewsLoading={previewsLoading}
      disabled={disabled}
      confirmationError={confirmationError}
      onActiveSeedChange={(seedSlug) => {
        setActiveSeed(seedSlug);
        onActiveSeedChange?.(seedSlug);
      }}
    />
  );
}

function renderPersonaPreview(props: ControlledPersonaPreviewProps & { stayInPicker?: boolean }) {
  const { stayInPicker, ...rest } = props;
  const utils = render(<ControlledPersonaPreview {...rest} />);
  // The step is now two-stage (picker → detail); most tests exercise the
  // detail view, so enter it by clicking the active seed's picker card.
  if (!stayInPicker) {
    const seed = rest.initialActiveSeed ?? 'nova';
    const action = screen.queryByTestId(`persona-chat-${seed}`);
    if (action) {
      fireEvent.click(action);
    }
  }
  return utils;
}

describe('PersonaPreviewChat', () => {
  beforeEach(() => {
    mockStream.mockReset();
    mockStream.mockImplementation(() => makeAsyncIter(['hello', ' ', 'world']));
    vi.spyOn(personasApi, 'resolveGenerationIntent').mockResolvedValue({
      success: true,
      message: 'ok',
      data: {
        status: 'original',
        candidates: [],
        selected_candidate_id: null,
        confidence: 0.96,
        requires_confirmation: false,
        explicit_constraints: [],
      },
    });
    vi.spyOn(personasApi, 'verifyReferenceIdentity').mockImplementation(async (request) => ({
      success: true,
      message: 'ok',
      data: {
        status: 'verified',
        canonical_identity: {
          source_kind: request.reference.source_kind as 'fictional_reference' | 'public_person_reference',
          name: request.reference.name,
          work_title: request.reference.work_title,
          version: request.reference.version,
          context: request.reference.context,
        },
        alternatives: [],
        confidence: 0.95,
        requires_confirmation: false,
        reference_fingerprint: 'verified-reference',
        sources: [],
      },
    }));
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('returns to the picker when cancelling persona creation', async () => {
    const user = userEvent.setup();
    renderPersonaPreview({ previews, stayInPicker: true });

    await user.click(screen.getByTestId('persona-create-custom'));
    expect(await screen.findByTestId('persona-custom-description')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'personaPreview.cancelCreate' }));
    expect(await screen.findByTestId('persona-pick-nova')).toBeInTheDocument();
    expect(screen.queryByTestId('persona-custom-description')).not.toBeInTheDocument();
  });

  it('retains both inputs across method changes and reload, without starting generation or research', async () => {
    const user = userEvent.setup();
    const onCreationDraftChange = vi.fn<(value: PersonaCreationDraft | null) => void>();
    const generate = vi.spyOn(personasApi, 'generateWithProgress').mockRejectedValue(new Error('Unexpected generation'));
    const { unmount } = renderPersonaPreview({ previews, stayInPicker: true, onCreationDraftChange });
    await user.click(screen.getByTestId('persona-create-custom'));
    await user.type(screen.getByTestId('persona-custom-description'), 'A quiet gardener');
    await user.click(screen.getByRole('radio', { name: 'personaPreview.creationMethod.freeform' }));
    expect(screen.queryByTestId('persona-custom-generate')).not.toBeInTheDocument();
    expect(screen.queryByTestId('persona-reference-manual')).not.toBeInTheDocument();
    const prompt = screen.getByLabelText('personality.fields.freeformPrompt');
    const apply = screen.getByRole('button', { name: 'personaPreview.freeform.apply' });
    expect(apply).toBeDisabled();
    await user.type(screen.getByLabelText('personality.fields.name'), '柳');
    fireEvent.change(prompt, { target: { value: '  \n  ' } });
    expect(apply).toBeDisabled();
    const full = '🌱'.repeat(FREEFORM_LIMIT);
    fireEvent.change(prompt, { target: { value: full + 'x' } });
    expect(prompt).toHaveValue(full + 'x');
    expect(screen.getByRole('alert')).toHaveTextContent('personality.validationIssues.freeformLength');
    expect(apply).toBeDisabled();
    fireEvent.change(prompt, { target: { value: full } });
    expect(apply).toBeEnabled();
    const text = '  每晚去屋顶看星星。\n\n留出回答的空间。  ';
    fireEvent.change(prompt, { target: { value: text } });
    await user.click(screen.getByRole('radio', { name: 'personaPreview.creationMethod.generate' }));
    expect(screen.getByTestId('persona-custom-description')).toHaveValue('A quiet gardener');
    await user.click(screen.getByRole('radio', { name: 'personaPreview.creationMethod.freeform' }));
    const saved = creationDraftSchema.parse(onCreationDraftChange.mock.calls.at(-1)?.[0]);
    unmount();
    renderPersonaPreview({ previews, initialCreationDraft: saved });
    expect(screen.getByLabelText('personality.fields.name')).toHaveValue('柳');
    expect(screen.getByLabelText('personality.fields.freeformPrompt')).toHaveValue(text);
    expect(screen.getByRole('radio', { name: 'personaPreview.creationMethod.freeform' })).toBeChecked();
    expect(personasApi.resolveGenerationIntent).not.toHaveBeenCalled();
    expect(personasApi.verifyReferenceIdentity).not.toHaveBeenCalled();
    expect(generate).not.toHaveBeenCalled();
    expect(mockStream).not.toHaveBeenCalled();
  });

  it('tries the exact prompt only on send and reopens the same persona without an AI edit', async () => {
    const user = userEvent.setup();
    const initial = createEmptyCreationDraft();
    const text = '  Quiet and precise.\n\nTalk about 🌱.  ';
    const onCustomPersonasChange = vi.fn<(drafts: CustomPersonaDraft[]) => void>();
    renderPersonaPreview({
      previews, onCustomPersonasChange,
      initialCreationDraft: {
        ...initial, description: 'Unrelated generation idea',
        freeform: { active: true, name: 'Ivy', text },
      },
    });
    await user.click(screen.getByRole('button', { name: 'personaPreview.freeform.apply' }));
    const draft = onCustomPersonasChange.mock.calls[0][0][0];
    expect(draft).toMatchObject({ name: 'Ivy', personaId: initial.personaId, authoringLocale: 'zh', revision: 1 });
    expect(draft.config).toEqual(createFreeformPersona('Ivy', text));
    expect(draft.intent).toBeUndefined();
    expect(draft.referenceDossier).toBeUndefined();
    expect(draft.originalDescription).toBeUndefined();
    expect(mockStream).not.toHaveBeenCalled();
    expect(screen.queryByTestId('persona-adjustment-panel')).not.toBeInTheDocument();
    expect(screen.queryByTestId('persona-reference-manual')).not.toBeInTheDocument();
    await user.type(screen.getByPlaceholderText(/composerPlaceholder/i), 'Hello{Enter}');
    expect(await screen.findByText('hello world')).toBeInTheDocument();
    expect(mockStream).toHaveBeenCalledWith(expect.objectContaining({
      persona_override: draft.config, seed_slug: undefined, history: [],
    }));
    await user.click(screen.getByTestId('persona-mode-profile'));
    expect(screen.getByTestId('persona-profile-panel').textContent).toContain(text);
    expect(screen.queryByTestId('persona-profile-section-voice')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'personaPreview.freeform.edit' }));
    expect(screen.getByLabelText('personality.fields.freeformPrompt')).toHaveValue(text);
    await user.click(screen.getByRole('button', { name: 'personaPreview.freeform.apply' }));
    expect(screen.getByText('hello world')).toBeInTheDocument();
    expect(onCustomPersonasChange).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: 'personaPreview.freeform.edit' }));
    await user.type(screen.getByLabelText('personality.fields.freeformPrompt'), 'One more line.');
    await user.click(screen.getByTestId('persona-back-to-picker'));
    await user.click(screen.getByTestId(`persona-chat-${draft.slug}`));
    await user.click(screen.getByRole('button', { name: 'personaPreview.freeform.edit' }));
    expect(screen.getByLabelText('personality.fields.freeformPrompt')).toHaveValue(text + 'One more line.');
    await user.click(screen.getByRole('button', { name: 'personaPreview.freeform.apply' }));
    expect(onCustomPersonasChange).toHaveBeenLastCalledWith([{
      ...draft, revision: 2, config: createFreeformPersona('Ivy', text + 'One more line.'),
    }]);
    expect(screen.queryByText('hello world')).not.toBeInTheDocument();
    expect(personasApi.resolveGenerationIntent).not.toHaveBeenCalled();
    expect(personasApi.verifyReferenceIdentity).not.toHaveBeenCalled();
    expect(mockStream).toHaveBeenCalledTimes(1);
  });

  it('renders a picker card for every seed preview', () => {
    renderPersonaPreview({ previews, stayInPicker: true });
    expect(screen.getByRole('button', { name: /Nova/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Ember/i })).toBeInTheDocument();
  });

  it('opens in the picker stage with large persona cards and no chat composer', () => {
    renderPersonaPreview({ previews, stayInPicker: true });

    expect(screen.getByTestId('persona-pick-nova')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('persona-pick-ember')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByTestId('persona-create-custom')).toBeInTheDocument();
    expect(screen.queryByTestId('persona-back-to-picker')).not.toBeInTheDocument();
    expect(screen.queryByTestId('persona-mode-chat')).not.toBeInTheDocument();
  });

  it('enters the detail stage after picking a persona and returns via the back button', async () => {
    const user = userEvent.setup();
    renderPersonaPreview({ previews, stayInPicker: true });

    await user.click(screen.getByTestId('persona-pick-ember'));
    // 点卡片只选中,不跳转。
    expect(screen.getByTestId('persona-pick-ember')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByTestId('persona-back-to-picker')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('persona-chat-ember'));
    expect(await screen.findByTestId('persona-back-to-picker')).toBeInTheDocument();
    expect(screen.getByTestId('persona-mode-chat')).toBeInTheDocument();
    expect(screen.queryByTestId('persona-pick-nova')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('persona-back-to-picker'));
    expect(await screen.findByTestId('persona-pick-ember')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByTestId('persona-mode-chat')).not.toBeInTheDocument();
  });

  it('keeps the parent-selected persona active', () => {
    renderPersonaPreview({ previews, initialActiveSeed: 'ember', stayInPicker: true });

    expect(screen.getByRole('button', { name: /Ember/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('button', { name: /Nova/i })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
  });

  it('keeps chat as the default and loads the selected builtin profile on demand', async () => {
    const profileConfig: PersonalityConfig = {
      ...makeGeneratedConfig(),
      name: 'Nova',
      description: 'Polished and precise',
      identity_core: {
        ...makeGeneratedConfig().identity_core,
        identity_statement: 'A precise assistant with a guarded honest streak.',
        values_loved: ['clarity'],
      },
      closeness_growth: {
        familiar: 'Shares a more candid observation.',
        close: 'Drops all formality when it matters.',
        turning_point: '',
      },
    };
    const presetSpy = vi.spyOn(personasApi, 'getPresetConfig').mockResolvedValue({
      success: true,
      message: 'ok',
      data: profileConfig,
    });

    renderPersonaPreview({ previews });

    expect(screen.getByTestId('persona-mode-chat')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByPlaceholderText(/composerPlaceholder/i)).toBeInTheDocument();
    expect(presetSpy).not.toHaveBeenCalled();

    await userEvent.click(screen.getByTestId('persona-mode-profile'));

    expect(await screen.findByTestId('persona-profile-panel')).toBeInTheDocument();
    expect(screen.getByText('A precise assistant with a guarded honest streak.')).toBeInTheDocument();
    expect(presetSpy).toHaveBeenCalledWith('nova', 'zh');
    expect(screen.queryByPlaceholderText(/composerPlaceholder/i)).not.toBeInTheDocument();

    const closenessToggle = screen.getByRole('button', {
      name: 'personality.sections.closenessGrowth',
    });
    expect(closenessToggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(closenessToggle);
    expect(closenessToggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.queryByText('Shares a more candid observation.')).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId('persona-profile-reveal-closeness'));
    expect(screen.getByText('Shares a more candid observation.')).toBeInTheDocument();
  });

  it('opens one profile section at a time and scrolls the new section into view', async () => {
    const scrollToMock = vi.fn();
    Object.defineProperty(HTMLElement.prototype, 'scrollTo', {
      configurable: true,
      value: scrollToMock,
    });
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
      callback(0);
      return 1;
    });
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
    vi.spyOn(personasApi, 'getPresetConfig').mockResolvedValue({
      success: true,
      message: 'ok',
      data: { ...makeGeneratedConfig(), name: 'Nova' },
    });
    renderPersonaPreview({ previews });

    await userEvent.click(screen.getByTestId('persona-mode-profile'));

    const identityToggle = await screen.findByRole('button', {
      name: 'personality.sections.identityCore',
    });
    const voiceToggle = screen.getByRole('button', {
      name: 'personality.sections.idiolect',
    });
    expect(identityToggle).toHaveAttribute('aria-expanded', 'true');
    expect(voiceToggle).toHaveAttribute('aria-expanded', 'false');

    await userEvent.click(voiceToggle);

    expect(identityToggle).toHaveAttribute('aria-expanded', 'false');
    expect(voiceToggle).toHaveAttribute('aria-expanded', 'true');
    expect(scrollToMock).toHaveBeenCalledWith({
      top: 0,
      behavior: 'smooth',
    });
  });

  it('falls back to scrollTop when element scrolling is unavailable', async () => {
    const scrollToDescriptor = Object.getOwnPropertyDescriptor(
      HTMLElement.prototype,
      'scrollTo',
    );
    Object.defineProperty(HTMLElement.prototype, 'scrollTo', {
      configurable: true,
      value: undefined,
    });
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
      callback(0);
      return 1;
    });
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
    vi.spyOn(personasApi, 'getPresetConfig').mockResolvedValue({
      success: true,
      message: 'ok',
      data: { ...makeGeneratedConfig(), name: 'Nova' },
    });
    try {
      renderPersonaPreview({ previews });

      await userEvent.click(screen.getByTestId('persona-mode-profile'));

      const panel = await screen.findByTestId('persona-profile-panel');
      panel.scrollTop = 42;
      const voiceToggle = screen.getByRole('button', {
        name: 'personality.sections.idiolect',
      });

      await userEvent.click(voiceToggle);

      expect(panel.scrollTop).toBe(30);
    } finally {
      if (scrollToDescriptor) {
        Object.defineProperty(HTMLElement.prototype, 'scrollTo', scrollToDescriptor);
      } else {
        delete (HTMLElement.prototype as { scrollTo?: unknown }).scrollTo;
      }
    }
  });

  it('preserves the trial transcript while switching between chat and profile', async () => {
    vi.spyOn(personasApi, 'getPresetConfig').mockResolvedValue({
      success: true,
      message: 'ok',
      data: { ...makeGeneratedConfig(), name: 'Nova' },
    });
    renderPersonaPreview({ previews });

    await userEvent.type(screen.getByPlaceholderText(/composerPlaceholder/i), 'keep-this');
    await userEvent.click(screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }));
    await waitFor(() => expect(screen.getByText('keep-this')).toBeInTheDocument());

    await userEvent.click(screen.getByTestId('persona-mode-profile'));
    expect(await screen.findByTestId('persona-profile-panel')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('persona-mode-chat'));

    expect(screen.getByText('keep-this')).toBeInTheDocument();
    expect(screen.getByText('hello world')).toBeInTheDocument();
  });

  it('shows a custom persona profile from its existing draft without another request', async () => {
    const presetSpy = vi.spyOn(personasApi, 'getPresetConfig');
    const customDraft: CustomPersonaDraft = {
      personaId: '11111111-1111-4111-8111-111111111111',
      slug: 'custom-1',
      name: 'Sage',
      description: 'wise mentor',
      config: makeGeneratedConfig(),
    };

    renderPersonaPreview({
      previews,
      initialActiveSeed: 'custom-1',
      initialCustomPersonas: [customDraft],
    });

    await userEvent.click(screen.getByTestId('persona-mode-profile'));

    expect(screen.getByTestId('persona-profile-panel')).toBeInTheDocument();
    expect(screen.getByText('a patient mentor')).toBeInTheDocument();
    expect(presetSpy).not.toHaveBeenCalled();
  });

  it('offers a retry when a builtin profile cannot be loaded', async () => {
    const presetSpy = vi
      .spyOn(personasApi, 'getPresetConfig')
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({
        success: true,
        message: 'ok',
        data: { ...makeGeneratedConfig(), name: 'Nova' },
      });
    renderPersonaPreview({ previews });

    await userEvent.click(screen.getByTestId('persona-mode-profile'));
    expect(await screen.findByTestId('persona-profile-error')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'personaPreview.profileRetry' }));
    expect(await screen.findByTestId('persona-profile-panel')).toBeInTheDocument();
    expect(presetSpy).toHaveBeenCalledTimes(2);
  });

  it('preserves a parent selection while previews are temporarily empty and after it loads', async () => {
    const onActiveSeedChange = vi.fn();
    const { rerender } = render(
      <PersonaPreviewChat
        {...languageProps}
        previews={[]}
        previewsLoading
        activeSeed="ember"
        disabled={false}
        confirmationError={null}
        onActiveSeedChange={onActiveSeedChange}
      />,
    );

    await waitFor(() => expect(onActiveSeedChange).not.toHaveBeenCalled());

    rerender(
      <PersonaPreviewChat
        {...languageProps}
        previews={previews}
        previewsLoading={false}
        activeSeed="ember"
        disabled={false}
        confirmationError={null}
        onActiveSeedChange={onActiveSeedChange}
      />,
    );

    expect(screen.getByRole('button', { name: /Ember/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(onActiveSeedChange).not.toHaveBeenCalled();
  });

  it('requests the first persona only after a non-empty list confirms the selection is missing', async () => {
    const onActiveSeedChange = vi.fn();
    const { rerender } = render(
      <PersonaPreviewChat
        {...languageProps}
        previews={[]}
        previewsLoading
        activeSeed="missing"
        disabled={false}
        confirmationError={null}
        onActiveSeedChange={onActiveSeedChange}
      />,
    );

    await waitFor(() => expect(onActiveSeedChange).not.toHaveBeenCalled());

    rerender(
      <PersonaPreviewChat
        {...languageProps}
        previews={previews}
        previewsLoading={false}
        activeSeed="missing"
        disabled={false}
        confirmationError={null}
        onActiveSeedChange={onActiveSeedChange}
      />,
    );

    await waitFor(() => expect(onActiveSeedChange).toHaveBeenCalledTimes(1));
    expect(onActiveSeedChange).toHaveBeenCalledWith('nova');
  });

  it('streams the persona reply and forwards the locale + llm_override', async () => {
    const llmConfig = { providers: {}, selections: {} } as any;
    renderPersonaPreview({ previews, locale: 'zh', llmConfig });
    const input = screen.getByPlaceholderText(/composerPlaceholder/i);
    await userEvent.type(input, 'hi');
    await userEvent.click(screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }));
    await waitFor(() => {
      expect(screen.getByText(/hello world/i)).toBeInTheDocument();
    });
    expect(mockStream).toHaveBeenCalledWith(
      expect.objectContaining({
        seed_slug: 'nova',
        locale: 'zh',
        message: { role: 'user', content: 'hi' },
        llm_override: llmConfig,
      }),
    );
  });

  it('does not send a preview message when Enter confirms an IME candidate', async () => {
    renderPersonaPreview({ previews });
    const input = screen.getByPlaceholderText(/composerPlaceholder/i);
    fireEvent.change(input, { target: { value: '你好' } });
    fireEvent.compositionStart(input);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(mockStream).not.toHaveBeenCalled();
    fireEvent.compositionEnd(input);
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 });
    expect(mockStream).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 });
    await waitFor(() => expect(mockStream).toHaveBeenCalledOnce());
  });

  it('shows a typing indicator while waiting, then swaps it for the streamed reply', async () => {
    // Gate the stream so the assistant turn stays empty until we release it.
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    mockStream.mockImplementation(() =>
      (async function* () {
        await gate;
        yield 'hello world';
      })(),
    );

    renderPersonaPreview({ previews });
    await userEvent.type(screen.getByPlaceholderText(/composerPlaceholder/i), 'hi');
    await userEvent.click(screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }));

    // Before the first chunk lands, the empty bubble shows typing dots, not text.
    expect(await screen.findByRole('status')).toBeInTheDocument();
    expect(screen.queryByText(/hello world/i)).not.toBeInTheDocument();

    // Once the reply streams in, the indicator is replaced by the text.
    release();
    await waitFor(() => expect(screen.getByText(/hello world/i)).toBeInTheDocument());
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('preserves each persona transcript when switching back and forth', async () => {
    renderPersonaPreview({ previews });
    // Send a message to Nova
    await userEvent.type(
      screen.getByPlaceholderText(/composerPlaceholder/i),
      'nova-msg',
    );
    await userEvent.click(screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }));
    await waitFor(() => expect(screen.getByText('nova-msg')).toBeInTheDocument());

    // Switch to Ember, then back to Nova — nova-msg must still be there
    await userEvent.click(screen.getByTestId('persona-back-to-picker'));
    await userEvent.click(await screen.findByTestId('persona-chat-ember'));
    expect(screen.queryByText('nova-msg')).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId('persona-back-to-picker'));
    await userEvent.click(await screen.findByTestId('persona-chat-nova'));
    expect(screen.getByText('nova-msg')).toBeInTheDocument();
  });

  it('reports a persona slug when the user changes the selection', async () => {
    const onActiveSeedChange = vi.fn();
    renderPersonaPreview({ previews, onActiveSeedChange, stayInPicker: true });

    expect(onActiveSeedChange).not.toHaveBeenCalled();
    await userEvent.click(screen.getByTestId('persona-pick-ember'));
    await waitFor(() =>
      expect(onActiveSeedChange).toHaveBeenLastCalledWith('ember'),
    );
  });

  function makeGeneratedConfig(): PersonalityConfig {
    return {
      name: 'Sage',
      avatar: '',
      description: 'wise mentor',
      appearance_prompt: '',
      identity_core: {
        identity_statement: 'a patient mentor',
        values_loved: ["patience"],
        values_rejected: ["haste"],
        attention_biases: [],
      },
      idiolect: {
        sentence_style: 'measured and kind',
        vocab_available: [],
        vocab_avoided: [],
        structural_quirks: [],
        chattiness: 0.8,
      },
      registers: { chat: { description: "", behavior: "Listen.", examples: [] } },
      situational_shifts: [],
      closeness_growth: { familiar: '', close: '', turning_point: '' },
      interim_lines: {},
      bootstrap: null,
    };
  }

  it('does not replace a restored builtin persona while its previews are loading', async () => {
    const onActiveSeedChange = vi.fn();
    const customDraft: CustomPersonaDraft = {
      personaId: '11111111-1111-4111-8111-111111111111',
      slug: 'custom-1',
      name: 'Sage',
      description: 'wise mentor',
      config: makeGeneratedConfig(),
    };

    render(
      <PersonaPreviewChat
        {...languageProps}
        previews={[]}
        previewsLoading
        activeSeed="ember"
        disabled={false}
        confirmationError={null}
        initialCustomPersonas={[customDraft]}
        onActiveSeedChange={onActiveSeedChange}
      />,
    );

    expect(screen.getByRole('button', { name: /Sage/i })).toBeInTheDocument();
    await waitFor(() => expect(onActiveSeedChange).not.toHaveBeenCalled());
  });

  it('generates a custom persona and chats with it via persona_override', async () => {
    const personaId = '11111111-1111-4111-8111-111111111111';
    vi.spyOn(globalThis.crypto, 'randomUUID').mockReturnValue(personaId);
    const generated = makeGeneratedConfig();
    const genSpy = vi
      .spyOn(personasApi, 'generateWithProgress')
      .mockResolvedValue({ success: true, message: 'ok', data: generated, stages: [] } as any);
    const onCustomPersonasChange = vi.fn();
    const llmConfig = { providers: {}, selections: {} } as any;

    renderPersonaPreview({ previews, llmConfig, onCustomPersonasChange, stayInPicker: true });

    // Open the custom composer, describe, and generate.
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'a wise mentor');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    await waitFor(() => expect(genSpy).toHaveBeenCalled());
    expect(genSpy.mock.calls[0][0]).toEqual(
      expect.objectContaining({ description: 'a wise mentor', llm_override: llmConfig }),
    );

    // The parent is told about the new draft.
    await waitFor(() => expect(onCustomPersonasChange).toHaveBeenCalled());
    const calls = onCustomPersonasChange.mock.calls;
    const lastDrafts = calls[calls.length - 1][0];
    expect(lastDrafts).toHaveLength(1);
    expect(lastDrafts[0]).toEqual(
      expect.objectContaining({
        personaId,
        slug: `onboarding-custom-${personaId}`,
        name: 'Sage',
        config: generated,
      }),
    );

    // The new persona is auto-selected; sending a message uses persona_override.
    const input = await screen.findByPlaceholderText(/composerPlaceholder/i);
    await userEvent.type(input, 'hi');
    await userEvent.click(screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }));

    await waitFor(() => {
      expect(mockStream).toHaveBeenCalledWith(
        expect.objectContaining({
          persona_override: generated,
          llm_override: llmConfig,
        }),
      );
    });
  });

  it('requires a choice for even one uncertain candidate and keeps research off', async () => {
    vi.mocked(personasApi.resolveGenerationIntent).mockResolvedValueOnce({
      success: true,
      message: 'ok',
      data: {
        status: 'unknown',
        candidates: [
          {
            candidate_id: 'candidate-1',
            source_kind: 'fictional_reference',
            name: '明日香',
            work_title: '新世纪福音战士',
            version: null,
            context: null,
            confidence: 0.7,
          },
        ],
        selected_candidate_id: null,
        confidence: 0.7,
        requires_confirmation: true,
        explicit_constraints: [],
      },
    });
    const genSpy = vi
      .spyOn(personasApi, 'generateWithProgress')
      .mockResolvedValue({
        success: true,
        message: 'ok',
        data: makeGeneratedConfig(),
        stages: [],
      } as any);

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'eva里的明日香');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    expect(await screen.findByTestId('persona-reference-editor')).toBeInTheDocument();
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();
    await userEvent.click(screen.getByTestId('persona-reference-candidate-candidate-1'));
    expect(screen.getByTestId('persona-reference-research-toggle')).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('persona-custom-generate')).toBeEnabled();

    await userEvent.click(screen.getByTestId('persona-custom-generate'));
    await waitFor(() => expect(genSpy).toHaveBeenCalledTimes(1));
  });

  it('requires the user to choose between ambiguous character sources', async () => {
    vi.mocked(personasApi.resolveGenerationIntent).mockResolvedValueOnce({
      success: true,
      message: 'ok',
      data: {
        status: 'ambiguous',
        candidates: [
          {
            candidate_id: 'candidate-1',
            source_kind: 'fictional_reference',
            name: '孙悟空',
            work_title: '西游记',
            version: null,
            context: null,
            confidence: 0.52,
          },
          {
            candidate_id: 'candidate-2',
            source_kind: 'fictional_reference',
            name: '孙悟空',
            work_title: '龙珠',
            version: null,
            context: null,
            confidence: 0.46,
          },
        ],
        selected_candidate_id: null,
        confidence: 0.52,
        requires_confirmation: true,
        explicit_constraints: [],
      },
    });
    const genSpy = vi
      .spyOn(personasApi, 'generateWithProgress')
      .mockResolvedValue({
        success: true,
        message: 'ok',
        data: makeGeneratedConfig(),
        stages: [],
      } as any);

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), '孙悟空');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    expect(await screen.findByTestId('persona-reference-editor')).toBeInTheDocument();
    expect(genSpy).not.toHaveBeenCalled();
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();

    expect(screen.getByTestId('persona-reference-candidate-candidate-1')).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('persona-reference-name')).toHaveValue('');
    await userEvent.click(screen.getByTestId('persona-reference-fidelity-traits'));
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();
    await userEvent.click(screen.getByTestId('persona-reference-fidelity-natural'));
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();
    expect(personasApi.verifyReferenceIdentity).not.toHaveBeenCalled();
    await userEvent.click(screen.getByTestId('persona-reference-candidate-candidate-2'));
    expect(screen.getByTestId('persona-reference-work')).toHaveValue('龙珠');
    await userEvent.clear(screen.getByTestId('persona-reference-work'));
    await userEvent.type(screen.getByTestId('persona-reference-work'), '龙珠 Z');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    await waitFor(() => expect(genSpy).toHaveBeenCalledTimes(1));
    expect(genSpy.mock.calls[0][0]).toEqual(
      expect.objectContaining({
        intent: expect.objectContaining({
          source_kind: 'fictional_reference',
          fidelity_level: 'natural',
          expression_level: 'balanced',
          research: expect.objectContaining({
            preference: 'auto',
            identity_verified: true,
          }),
          reference: expect.objectContaining({
            name: '孙悟空',
            work_title: '龙珠 Z',
            user_confirmed: true,
          }),
        }),
      }),
    );
  });

  it('locks persona creation while reference resolution is pending', async () => {
    let finishResolution: (value: unknown) => void = () => {};
    const resolutionSpy = vi
      .mocked(personasApi.resolveGenerationIntent)
      .mockImplementation(
        () =>
          new Promise((resolve) => {
            finishResolution = resolve;
          }) as any,
      );

    function ParentRerenderHarness(): JSX.Element {
      const [, setSavedCreationDraft] = useState<unknown>(null);
      return (
        <ControlledPersonaPreview
          previews={previews}
          onCreationDraftChange={(draft) => setSavedCreationDraft(draft)}
        />
      );
    }

    render(<ParentRerenderHarness />);
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), '孙悟空');

    const generateButton = screen.getByTestId('persona-custom-generate');
    await act(async () => {
      generateButton.click();
      generateButton.click();
      await Promise.resolve();
    });

    expect(resolutionSpy).toHaveBeenCalledTimes(1);
    expect(generateButton).toBeDisabled();
    expect(generateButton).toHaveAttribute('aria-busy', 'true');
    expect(generateButton).toHaveTextContent('personaPreview.reference.resolving');
    expect(screen.getByTestId('persona-custom-description')).toBeDisabled();
    expect(
      screen.getByRole('button', { name: 'personaPreview.cancelCreate' }),
    ).toBeDisabled();

    finishResolution({
      success: true,
      message: 'ok',
      data: {
        status: 'ambiguous',
        candidates: [
          {
            candidate_id: 'candidate-1',
            source_kind: 'fictional_reference',
            name: '孙悟空',
            work_title: '西游记',
            version: null,
            context: null,
            confidence: 0.8,
          },
          {
            candidate_id: 'candidate-2',
            source_kind: 'fictional_reference',
            name: '孙悟空',
            work_title: '龙珠',
            version: null,
            context: null,
            confidence: 0.7,
          },
        ],
        selected_candidate_id: null,
        confidence: 0.8,
        requires_confirmation: true,
        explicit_constraints: [],
      },
    });
    await waitFor(() =>
      expect(screen.getByTestId('persona-reference-editor')).toBeInTheDocument(),
    );
  });

  it('locks persona creation while public reference verification is pending', async () => {
    vi.mocked(personasApi.resolveGenerationIntent).mockResolvedValueOnce({
      success: true,
      message: 'ok',
      data: {
        status: 'resolved',
        candidates: [{
          candidate_id: 'candidate-1',
          source_kind: 'public_person_reference',
          name: 'Public Reference',
          work_title: null,
          version: null,
          context: null,
          confidence: 0.92,
        }],
        selected_candidate_id: 'candidate-1',
        confidence: 0.92,
        requires_confirmation: true,
        explicit_constraints: [],
      },
    });
    let finishVerification: (value: unknown) => void = () => {};
    const verificationSpy = vi
      .mocked(personasApi.verifyReferenceIdentity)
      .mockImplementationOnce(
        () => new Promise((resolve) => {
          finishVerification = resolve;
        }) as any,
      );
    const generationSpy = vi.spyOn(personasApi, 'generateWithProgress').mockResolvedValue({
      success: true,
      message: 'ok',
      data: makeGeneratedConfig(),
      stages: [],
    } as any);

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'Public Reference');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));
    await screen.findByTestId('persona-reference-editor');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();
    expect(verificationSpy).toHaveBeenCalledTimes(1);
    expect(generationSpy).not.toHaveBeenCalled();

    await act(async () => {
      finishVerification({
        success: true,
        message: 'ok',
        data: {
          status: 'verified',
          canonical_identity: {
            source_kind: 'public_person_reference',
            name: 'Public Reference',
          },
          alternatives: [],
          confidence: 0.96,
          requires_confirmation: false,
          reference_fingerprint: 'verified-public-reference',
          sources: [],
        },
      });
    });

    await waitFor(() => expect(generationSpy).toHaveBeenCalledTimes(1));
    expect(verificationSpy).toHaveBeenCalledTimes(1);
  });

  it('offers a narrow fake-IP compatibility retry for reference generation', async () => {
    vi.mocked(personasApi.resolveGenerationIntent).mockResolvedValueOnce({
      success: true,
      message: 'ok',
      data: {
        status: 'resolved',
        candidates: [{
          candidate_id: 'candidate-1',
          source_kind: 'public_person_reference',
          name: 'Public Reference',
          work_title: null,
          version: null,
          context: null,
          confidence: 0.92,
        }],
        selected_candidate_id: 'candidate-1',
        confidence: 0.92,
        requires_confirmation: true,
        explicit_constraints: [],
      },
    });
    const compatibilityError = Object.assign(
      new Error('Blocked web-fetch URL'),
      { code: 'FAKE_IP_COMPATIBILITY_REQUIRED' },
    );
    const generationSpy = vi
      .spyOn(personasApi, 'generateWithProgress')
      .mockRejectedValueOnce(compatibilityError)
      .mockResolvedValueOnce({
        success: true,
        message: 'ok',
        data: makeGeneratedConfig(),
        stages: [],
      } as any);
    const updateToolSpy = vi.spyOn(toolsApi, 'updateToolConfig').mockResolvedValue({
      revision: 'b'.repeat(64), configurable: true,
      name: 'web-fetch', display_name: 'Web Fetch', description: '', category: 'web', version: '1',
      enabled: true, is_ready: true, is_multi_provider: false, providers: [], config_specs: [],
      current_values: { allow_rfc2544_benchmark_range: true },
    });
    vi.spyOn(toolsApi, 'getToolConfig').mockResolvedValue({
      revision: 'a'.repeat(64), configurable: true, name: 'web-fetch', display_name: 'Web Fetch', description: '', category: 'web', version: '1',
      enabled: true, is_ready: true, is_multi_provider: false, providers: [], config_specs: [], current_values: {},
    });

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'Public Reference');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));
    await screen.findByTestId('persona-reference-editor');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    expect(await screen.findByTestId('persona-fake-ip-compatibility')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', {
      name: 'settings.fakeIpCompatibilityEnableRetry',
    }));

    await waitFor(() => expect(updateToolSpy).toHaveBeenCalledWith('web-fetch', {
      revision: 'a'.repeat(64),
      updates: { allow_rfc2544_benchmark_range: true },
    }));
    await waitFor(() => expect(generationSpy).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId('persona-fake-ip-compatibility')).not.toBeInTheDocument();
  });

  it('keeps style and creative focus separate from research and fidelity', async () => {
    vi.mocked(personasApi.resolveGenerationIntent).mockResolvedValueOnce({
      success: true,
      message: 'ok',
      data: {
        status: 'resolved',
        candidates: [
          {
            candidate_id: 'candidate-1',
            source_kind: 'fictional_reference',
            name: '孙悟空',
            work_title: '龙珠',
            aliases: ['Son Goku'], work_aliases: ['Dragon Ball'],
            version: null,
            context: null,
            confidence: 0.96,
          },
        ],
        selected_candidate_id: 'candidate-1',
        confidence: 0.96,
        requires_confirmation: true,
        explicit_constraints: ['少说设定黑话'],
      },
    });
    const generated = makeGeneratedConfig();
    const genSpy = vi.spyOn(personasApi, 'generateWithProgress').mockResolvedValue({
      success: true,
      message: 'ok',
      data: generated,
      stages: [],
    } as any);

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), '龙珠里的孙悟空');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    expect(await screen.findByTestId('persona-reference-work')).toHaveValue('龙珠');
    expect(screen.getByTestId('persona-reference-constraints')).toHaveValue('少说设定黑话');
    const directions = screen.getAllByTestId(/^persona-reference-fidelity-/);
    expect(directions.map((option) => option.dataset.testid)).toEqual([
      'persona-reference-fidelity-natural', 'persona-reference-fidelity-traits', 'persona-reference-fidelity-faithful',
    ]);
    expect(directions[0]).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('persona-reference-focus')).toBeEnabled();
    expect(screen.getByTestId('persona-reference-expression-balanced')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('persona-reference-expression-low')).toBeDisabled();
    expect(screen.getByTestId('persona-custom-description-summary')).toHaveTextContent(
      '龙珠里的孙悟空',
    );
    expect(screen.getByTestId('persona-custom-description')).toBeDisabled();
    expect(screen.getByTestId('persona-reference-source-kind').tagName).toBe('BUTTON');
    expect(screen.getByTestId('persona-reference-advanced-toggle')).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    await userEvent.click(screen.getByTestId('persona-reference-advanced-toggle'));
    expect(screen.getByTestId('persona-reference-constraints')).toBeEnabled();
    expect(screen.getByTestId('persona-reference-expression-low')).toBeEnabled();
    await userEvent.click(screen.getByTestId('persona-custom-description-edit'));
    expect(screen.getByTestId('persona-custom-description')).toBeEnabled();
    expect(screen.getByTestId('persona-reference-aliases')).toHaveValue('Son Goku');
    expect(screen.getByTestId('persona-reference-work-aliases')).toHaveValue('Dragon Ball');
    await userEvent.click(screen.getByTestId('persona-reference-expression-low'));
    await userEvent.type(screen.getByTestId('persona-reference-focus'), '认真对待每场较量');
    await userEvent.click(screen.getByTestId('persona-reference-advanced-toggle'));
    expect(screen.getByTestId('persona-reference-expression-low')).toBeDisabled();
    expect(screen.getByTestId('persona-reference-focus')).toHaveValue('认真对待每场较量');
    await userEvent.click(screen.getByTestId('persona-reference-fidelity-faithful'));
    expect(screen.getByTestId('persona-reference-expression-low')).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    await waitFor(() => expect(genSpy).toHaveBeenCalledTimes(1));
    const precheck = vi.mocked(personasApi.verifyReferenceIdentity).mock.calls[0][0];
    expect(precheck.reference).toMatchObject({ aliases: ['Son Goku'], work_aliases: ['Dragon Ball'] });
    expect(precheck).not.toHaveProperty('reference_focus');
    expect(JSON.stringify(precheck)).not.toContain('认真对待每场较量');
    expect(genSpy.mock.calls[0][0].intent).toEqual(
      expect.objectContaining({
        fidelity_level: 'faithful',
        expression_level: 'low',
        reference: precheck.reference,
        reference_focus: '认真对待每场较量',
        explicit_constraints: ['少说设定黑话'],
      }),
    );
  });

  it('validates optional source links and drops them when research is disabled', async () => {
    vi.mocked(personasApi.resolveGenerationIntent).mockResolvedValueOnce({
      success: true,
      message: 'ok',
      data: {
        status: 'resolved',
        candidates: [{
          candidate_id: 'candidate-1',
          source_kind: 'fictional_reference',
          name: 'Reference',
          work_title: 'Example Work',
          version: null,
          context: null,
          confidence: 0.95,
        }],
        selected_candidate_id: 'candidate-1',
        confidence: 0.95,
        requires_confirmation: true,
        explicit_constraints: [],
      },
    });
    const generationSpy = vi.spyOn(personasApi, 'generateWithProgress').mockResolvedValue({
      success: true,
      message: 'ok',
      data: makeGeneratedConfig(),
      stages: [],
    } as any);

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'Reference');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));
    await screen.findByTestId('persona-reference-editor');
    await userEvent.click(screen.getByTestId('persona-reference-advanced-toggle'));

    const links = screen.getByTestId('persona-reference-urls');
    fireEvent.change(links, { target: { value: 'ftp://example.com/source' } });
    expect(screen.getByTestId('persona-reference-urls-error')).toBeInTheDocument();
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();

    fireEvent.change(links, {
      target: {
        value: Array.from(
          { length: 5 },
          (_, index) => `https://example${index}.com/source`,
        ).join('\n'),
      },
    });
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();

    fireEvent.change(links, { target: { value: 'https://example.com/source' } });
    expect(screen.queryByTestId('persona-reference-urls-error')).not.toBeInTheDocument();
    expect(screen.getByTestId('persona-custom-generate')).toBeEnabled();

    await userEvent.click(screen.getByTestId('persona-reference-research-toggle'));
    expect(screen.queryByTestId('persona-reference-urls')).not.toBeInTheDocument();
    await userEvent.type(screen.getByTestId('persona-reference-version'), 'Original');
    await userEvent.type(screen.getByTestId('persona-reference-work'), ' 2');
    expect(screen.getByTestId('persona-reference-research-toggle')).toHaveAttribute('aria-checked', 'false');
    await userEvent.click(screen.getByTestId('persona-reference-fidelity-faithful'));
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent('personaPreview.reference.faithfulResearchRequired');
    await userEvent.click(screen.getByTestId('persona-reference-fidelity-natural'));
    await userEvent.click(screen.getByTestId('persona-custom-generate'));
    expect(personasApi.verifyReferenceIdentity).not.toHaveBeenCalled();

    await waitFor(() => expect(generationSpy).toHaveBeenCalledTimes(1));
    expect(generationSpy.mock.calls[0][0].intent?.research).toEqual(
      expect.objectContaining({
        preference: 'disabled',
        force_refresh: false,
        reference_urls: [],
      }),
    );
  });

  it('reopens a generated reference for correction without changing its persona id', async () => {
    const generated = makeGeneratedConfig();
    const customDraft: CustomPersonaDraft = {
      personaId: '11111111-1111-4111-8111-111111111111',
      slug: 'custom-1',
      name: 'Goku',
      description: 'natural Goku',
      originalDescription: '孙悟空',
      revision: 1,
      intent: {
        source_kind: 'fictional_reference',
        reference: {
          source_kind: 'fictional_reference',
          name: '孙悟空',
          work_title: '西游记',
          version: null,
          context: null,
          user_confirmed: true,
        },
        fidelity_level: 'natural',
        expression_level: 'balanced',
        research: {
          preference: 'disabled',
          force_refresh: false,
          reference_urls: [],
          identity_confidence: 1,
          identity_ambiguous: false,
          identity_verified: false,
          reference_modified: false,
          verification_fingerprint: null,
        },
        explicit_constraints: [],
      },
      config: generated,
    };
    const onCustomPersonasChange = vi.fn();
    const genSpy = vi.spyOn(personasApi, 'generateWithProgress').mockResolvedValue({
      success: true,
      message: 'ok',
      data: { ...generated, name: 'Dragon Goku' },
      stages: [],
    } as any);

    renderPersonaPreview({
      previews,
      initialActiveSeed: 'custom-1',
      initialCustomPersonas: [customDraft],
      onCustomPersonasChange,
    });

    const composer = screen.getByPlaceholderText(/composerPlaceholder/i);
    await userEvent.type(composer, 'old source question');
    await userEvent.click(screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }));
    expect(await screen.findByText('hello world')).toBeInTheDocument();

    expect(screen.getByTestId('persona-reference-summary')).toHaveTextContent('西游记');
    await userEvent.click(screen.getByTestId('persona-reference-edit'));
    await userEvent.clear(screen.getByTestId('persona-reference-work'));
    await userEvent.type(screen.getByTestId('persona-reference-work'), '龙珠');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    await waitFor(() => expect(genSpy).toHaveBeenCalledTimes(1));
    expect(screen.queryByText('old source question')).not.toBeInTheDocument();
    expect(screen.queryByText('hello world')).not.toBeInTheDocument();
    const draftCalls = onCustomPersonasChange.mock.calls;
    const lastDrafts = draftCalls[draftCalls.length - 1]?.[0] as CustomPersonaDraft[];
    expect(lastDrafts).toHaveLength(1);
    expect(lastDrafts[0]).toEqual(
      expect.objectContaining({
        personaId: customDraft.personaId,
        slug: customDraft.slug,
        revision: 2,
      }),
    );
    expect(lastDrafts[0].intent?.reference?.work_title).toBe('龙珠');
  });

  it('shows traceable sources and refreshes them without changing the persona id', async () => {
    const generated = makeGeneratedConfig();
    const customDraft: CustomPersonaDraft = {
      personaId: '22222222-2222-4222-8222-222222222222',
      slug: 'custom-grounded',
      name: 'Grounded',
      description: 'Grounded reference',
      originalDescription: 'Reference',
      revision: 1,
      intent: {
        source_kind: 'fictional_reference',
        reference: {
          source_kind: 'fictional_reference',
          name: 'Reference',
          work_title: 'Example Work',
          version: null,
          context: null,
          user_confirmed: true,
        },
        fidelity_level: 'natural',
        expression_level: 'balanced',
        research: {
          preference: 'auto',
          force_refresh: false,
          reference_urls: [],
          identity_confidence: 1,
          identity_ambiguous: false,
          identity_verified: true,
          reference_modified: false,
          verification_fingerprint: 'reference-fingerprint',
        },
        explicit_constraints: [],
      },
      referenceDossier: {
        schema_version: 1,
        reference_fingerprint: 'reference-fingerprint',
        identity_status: 'verified',
        grounding_status: 'verified',
        research_level: 'representative',
        canonical_identity: {
          source_kind: 'fictional_reference',
          name: 'Reference',
          work_title: 'Example Work',
        },
        profile_dimensions: {},
        evidence: [{
          claim: 'Quiet in public', dimension: 'ordinary_baseline', confidence: 0.9,
          support: 'verified', citations: [{ source_id: 'source-1', excerpt: 'She is quiet in public.' }],
          source_ids: ['source-1'],
        }],
        unknowns: [],
        contradictions: [],
        sources: [{
          source_id: 'source-1',
          fetch_status: 'fetched',
          url: 'https://example.com/reference',
          title: 'Reference source',
          domain: 'example.com',
          source_type: 'official',
          authority: 0.9,
          directness: 0.9,
          summary: 'Public source',
          retrieved_at: '2026-07-22T00:00:00Z',
          user_provided: false,
          warnings: [],
        }],
        coverage: 0.8,
        volatility: 'stable',
        sufficient: true,
      },
      config: generated,
    };
    const generationSpy = vi.spyOn(personasApi, 'generateWithProgress').mockResolvedValue({
      success: true,
      message: 'ok',
      data: generated,
      stages: [],
      reference_dossier: customDraft.referenceDossier,
    } as any);

    renderPersonaPreview({
      previews,
      initialActiveSeed: 'custom-grounded',
      initialCustomPersonas: [customDraft],
    });

    expect(screen.getByTestId('persona-reference-sources')).toBeInTheDocument();
    fireEvent.click(within(screen.getByTestId('persona-reference-sources')).getByText('personaPreview.reference.sourcesVerified'));
    expect(screen.getByRole('link', { name: /Reference source/i })).toHaveAttribute(
      'href',
      'https://example.com/reference',
    );
    await userEvent.click(screen.getByTestId('persona-reference-refresh'));
    expect(await screen.findByTestId('persona-reference-editor')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    await waitFor(() => expect(generationSpy).toHaveBeenCalledTimes(1));
    expect(generationSpy.mock.calls[0][0].intent?.research.force_refresh).toBe(true);
    expect(generationSpy.mock.calls[0][0].draft_id).toBeDefined();
  });

  it('adjusts a custom persona separately and re-answers the last preview turn', async () => {
    const originalConfig = makeGeneratedConfig();
    const adjustedConfig = {
      ...originalConfig,
      idiolect: {
        ...originalConfig.idiolect,
        sentence_style: 'short and natural',
        chattiness: 0.2,
      },
    };
    const customDraft: CustomPersonaDraft = {
      personaId: '11111111-1111-4111-8111-111111111111',
      slug: 'custom-1',
      name: 'Sage',
      description: 'wise mentor',
      originalDescription: 'a wise mentor',
      revision: 1,
      authoringLocale: 'en',
      config: originalConfig,
    };
    const adjustSpy = vi.spyOn(personasApi, 'adjust').mockResolvedValue({
      success: true,
      message: 'ok',
      data: adjustedConfig,
    });
    const onCustomPersonasChange = vi.fn();
    mockStream
      .mockImplementationOnce(() => makeAsyncIter(['old reply']))
      .mockImplementationOnce(() => makeAsyncIter(['new short reply']))
      .mockImplementationOnce(() => makeAsyncIter(['next reply']));

    renderPersonaPreview({
      previews,
      initialActiveSeed: 'custom-1',
      initialCustomPersonas: [customDraft],
      onCustomPersonasChange,
    });

    const composer = screen.getByPlaceholderText(/composerPlaceholder/i);
    await userEvent.type(composer, 'first question');
    await userEvent.click(screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }));
    expect(await screen.findByText('old reply')).toBeInTheDocument();

    await userEvent.type(
      screen.getByTestId('persona-adjustment-input'),
      '回复短一点',
    );
    const adjustmentInput = screen.getByTestId('persona-adjustment-input');
    fireEvent.compositionStart(adjustmentInput);
    fireEvent.keyDown(adjustmentInput, { key: 'Enter' });
    expect(adjustSpy).not.toHaveBeenCalled();
    fireEvent.compositionEnd(adjustmentInput);
    await userEvent.click(screen.getByTestId('persona-adjustment-submit'));

    expect(await screen.findByTestId('persona-adjustment-divider')).toBeInTheDocument();
    expect(await screen.findByText('new short reply')).toBeInTheDocument();
    expect(screen.getByText('old reply')).toBeInTheDocument();
    expect(adjustSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        current_config: originalConfig,
        instruction: '回复短一点',
        target: { sample: { history: [], question: 'first question', reply: 'old reply' } },
        scope: 'auto',
        target_language: 'English',
      }),
    );
    expect(mockStream.mock.calls[1][0].locale).toBe('zh');
    const draftCalls = onCustomPersonasChange.mock.calls;
    const adjustedDrafts = draftCalls[draftCalls.length - 1][0] as CustomPersonaDraft[];
    expect(adjustedDrafts[0].revision).toBe(2);
    expect(adjustedDrafts[0].config).toBe(adjustedConfig);

    await userEvent.type(composer, 'next question');
    await userEvent.click(screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }));
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(3));
    expect(mockStream.mock.calls[2][0].history).toEqual([
      { role: 'user', content: 'first question' },
      { role: 'assistant', content: 'new short reply' },
    ]);
    expect(mockStream.mock.calls[2][0].persona_override).toBe(adjustedConfig);
  });

  it('keeps the adjustment instruction and transcript when a patch is ineffective', async () => {
    vi.spyOn(personasApi, 'adjust').mockRejectedValue({ status: 422 });
    const draft = {
      personaId: '11111111-1111-4111-8111-111111111111', slug: 'custom-1',
      name: 'Sage', description: 'wise mentor', revision: 1, config: makeGeneratedConfig(),
    };
    renderPersonaPreview({ previews, initialActiveSeed: draft.slug, initialCustomPersonas: [draft] });
    const input = screen.getByTestId('persona-adjustment-input');
    await userEvent.type(input, 'A little shorter');
    await userEvent.click(screen.getByTestId('persona-adjustment-submit'));
    expect(await screen.findByText(/adjustment.notApplied/)).toBeInTheDocument();
    expect(input).toHaveValue('A little shorter');
    expect(screen.queryByTestId('persona-adjustment-divider')).not.toBeInTheDocument();
    expect(mockStream).not.toHaveBeenCalled();
  });

  it('blocks chat input while a persona adjustment is still running', async () => {
    const originalConfig = makeGeneratedConfig();
    const customDraft: CustomPersonaDraft = {
      personaId: '11111111-1111-4111-8111-111111111111',
      slug: 'custom-1',
      name: 'Sage',
      description: 'wise mentor',
      revision: 1,
      config: originalConfig,
    };
    let finishAdjustment: (value: unknown) => void = () => {};
    vi.spyOn(personasApi, 'adjust').mockImplementation(
      () =>
        new Promise((resolve) => {
          finishAdjustment = resolve;
        }) as any,
    );

    renderPersonaPreview({
      previews,
      initialActiveSeed: 'custom-1',
      initialCustomPersonas: [customDraft],
    });

    await userEvent.type(
      screen.getByTestId('persona-adjustment-input'),
      '回复短一点',
    );
    await userEvent.click(screen.getByTestId('persona-adjustment-submit'));

    const composer = screen.getByPlaceholderText(/composerPlaceholder/i);
    const sendButton = screen.getByRole('button', {
      name: /^(personaPreview\.)?send$/i,
    });
    expect(composer).toBeDisabled();
    expect(sendButton).toBeDisabled();

    finishAdjustment({
      success: true,
      message: 'ok',
      data: originalConfig,
    });
    await waitFor(() => expect(composer).not.toBeDisabled());
  });

  it('reveals rhythm segments over time and collapses them in history', async () => {
    let releaseSecondSegment: () => void = () => {};
    const secondSegmentGate = new Promise<void>((resolve) => {
      releaseSecondSegment = resolve;
    });
    mockStream
      .mockImplementationOnce(() =>
        (async function* () {
          yield 'first reply';
          await secondSegmentGate;
          yield '‖second reply';
        })(),
      )
      .mockImplementationOnce(() => makeAsyncIter(['third reply']));

    renderPersonaPreview({ previews });
    const input = screen.getByPlaceholderText(/composerPlaceholder/i);
    const sendButton = screen.getByRole('button', { name: /^(personaPreview\.)?send$/i });

    await userEvent.type(input, 'first question');
    await userEvent.click(sendButton);
    await waitFor(() => expect(screen.getByText('first reply')).toBeInTheDocument());

    expect(screen.getAllByTestId('persona-preview-assistant-bubble')).toHaveLength(1);
    expect(screen.queryByText('second reply')).not.toBeInTheDocument();
    await userEvent.type(input, 'second question');
    expect(sendButton).toBeDisabled();

    releaseSecondSegment();
    await waitFor(() => expect(screen.getByText('second reply')).toBeInTheDocument());
    expect(screen.getAllByTestId('persona-preview-assistant-bubble')).toHaveLength(2);
    await waitFor(() => expect(sendButton).toBeEnabled());

    await userEvent.click(sendButton);
    await waitFor(() => expect(screen.getByText('third reply')).toBeInTheDocument());

    expect(mockStream.mock.calls[1][0].history).toEqual([
      { role: 'user', content: 'first question' },
      { role: 'assistant', content: 'first reply\nsecond reply' },
    ]);
  });

  it('closes silent and reaction turns without assistant placeholders or artificial history', async () => {
    mockStream
      .mockImplementationOnce(() => makeAsyncIter([]))
      .mockImplementationOnce(() => makeAsyncIter([{ reactionEmoji: '👋' }]))
      .mockImplementationOnce(() => makeAsyncIter(['next reply']));
    renderPersonaPreview({ previews });
    const input = screen.getByPlaceholderText(/composerPlaceholder/i);
    const send = screen.getByRole('button', { name: /^(personaPreview\.)?send$/i });
    for (const message of ['Done', 'Thanks']) {
      await userEvent.type(input, message);
      await userEvent.click(send);
      await waitFor(() => expect(screen.queryByTestId('persona-preview-assistant-bubble')).not.toBeInTheDocument());
    }
    const users = screen.getAllByTestId('persona-preview-user-bubble');
    expect(within(users[1]).getByTestId('persona-preview-reaction')).toHaveTextContent('👋');
    await userEvent.type(input, 'Next');
    await userEvent.click(send);
    expect(await screen.findByText('next reply')).toBeInTheDocument();
    expect(mockStream.mock.calls[2][0].history).toEqual([
      { role: 'user', content: 'Done' },
      { role: 'user', content: 'Thanks' },
    ]);
  });

  it('clears stale reactions and the revision divider on a silent re-answer', async () => {
    const config = makeGeneratedConfig();
    vi.spyOn(personasApi, 'adjust').mockResolvedValue({ success: true, message: 'ok', data: config });
    mockStream
      .mockImplementationOnce(() => makeAsyncIter([{ reactionEmoji: '👌' }]))
      .mockImplementationOnce(() => makeAsyncIter([]))
      .mockImplementationOnce(() => makeAsyncIter(['reply']));
    renderPersonaPreview({
      previews,
      initialActiveSeed: 'custom-1',
      initialCustomPersonas: [{
        personaId: '11111111-1111-4111-8111-111111111111', slug: 'custom-1',
        name: 'Sage', description: 'wise mentor', config,
      }],
    });
    const input = screen.getByPlaceholderText(/composerPlaceholder/i);
    const send = screen.getByRole('button', { name: /^(personaPreview\.)?send$/i });
    await userEvent.type(input, 'Thanks');
    await userEvent.click(send);
    expect(await screen.findByTestId('persona-preview-reaction')).toHaveTextContent('👌');
    await userEvent.type(screen.getByTestId('persona-adjustment-input'), 'Allow silence');
    await userEvent.click(screen.getByTestId('persona-adjustment-submit'));
    await waitFor(() => expect(input).toBeEnabled());
    expect(screen.queryByTestId('persona-preview-assistant-bubble')).not.toBeInTheDocument();
    expect(screen.queryByTestId('persona-adjustment-divider')).not.toBeInTheDocument();
    expect(screen.queryByTestId('persona-preview-reaction')).not.toBeInTheDocument();
    await userEvent.type(input, 'Next');
    await userEvent.click(send);
    expect(await screen.findByText('reply')).toBeInTheDocument();
    expect(mockStream.mock.calls[2][0].history).toEqual([{ role: 'user', content: 'Thanks' }]);
  });

  it('does not pass a failed preview as assistant dialogue', async () => {
    mockStream.mockImplementationOnce(() => { throw new Error('Invalid response'); });
    renderPersonaPreview({ previews });
    const input = screen.getByPlaceholderText(/composerPlaceholder/i);
    const send = screen.getByRole('button', { name: /^(personaPreview\.)?send$/i });
    await userEvent.type(input, 'First');
    await userEvent.click(send);
    expect(await screen.findByText('personaPreview.replyFailed')).toBeInTheDocument();
    await userEvent.type(input, 'Second');
    await userEvent.click(send);
    expect(await screen.findByText('hello world')).toBeInTheDocument();
    expect(mockStream.mock.calls[1][0].history).toEqual([{ role: 'user', content: 'First' }]);
  });

  it('disables every persona control and keeps confirmation errors visible', () => {
    renderPersonaPreview({
      previews,
      ...({
        disabled: true,
        confirmationError: 'messages.personaActivationFailed',
      } as any),
    });

    expect(screen.getByRole('alert')).toHaveTextContent('messages.personaActivationFailed');
    expect(screen.getByRole('button', { name: /Nova/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Ember/i })).toBeDisabled();
    expect(screen.getByTestId('persona-create-custom')).toBeDisabled();
    // 禁用状态下 picker 卡片不可点,无法进入 detail。
    expect(screen.queryByTestId('persona-back-to-picker')).not.toBeInTheDocument();
  });

  it('shows a generation progress indicator while the persona is being built', async () => {
    let resolveGen: (value: any) => void = () => {};
    vi.spyOn(personasApi, 'generateWithProgress').mockImplementation(
      () => new Promise((resolve) => { resolveGen = resolve; }),
    );

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'x');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    // While the job is in flight, a progress indicator is visible.
    expect(await screen.findByTestId('persona-generation-progress')).toBeInTheDocument();

    resolveGen({ success: true, message: 'ok', data: makeGeneratedConfig(), stages: [] });
    await waitFor(() =>
      expect(screen.queryByTestId('persona-generation-progress')).not.toBeInTheDocument(),
    );
  });

  it('localizes backend generation stage labels', async () => {
    let resolveGen: (value: any) => void = () => {};
    vi.spyOn(personasApi, 'generateWithProgress').mockImplementation(
      (_request, onProgress) => {
        onProgress?.({
          job_id: 'job-1',
          status: 'running',
          stages: [
            {
              stage_id: 'base',
              label: 'Understand persona spine',
              status: 'running',
            },
          ],
        });
        return new Promise((resolve) => { resolveGen = resolve; });
      },
    );

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'x');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    expect(await screen.findByText('personaPreview.generationStages.base')).toBeInTheDocument();
    expect(screen.queryByText('Understand persona spine')).not.toBeInTheDocument();

    resolveGen({ success: true, message: 'ok', data: makeGeneratedConfig(), stages: [] });
  });

  it('marks the running generation stage with motion-friendly state', async () => {
    let resolveGen: (value: any) => void = () => {};
    vi.spyOn(personasApi, 'generateWithProgress').mockImplementation(
      (_request, onProgress) => {
        onProgress?.({
          job_id: 'job-1',
          status: 'running',
          stages: [
            { stage_id: 'base', status: 'completed' },
            { stage_id: 'registers', status: 'running' },
            { stage_id: 'dynamics', status: 'pending' },
          ],
        });
        return new Promise((resolve) => { resolveGen = resolve; });
      },
    );

    renderPersonaPreview({ previews, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'x');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    const runningStage = await screen.findByTestId('persona-generation-stage-running');
    expect(runningStage).toHaveAttribute('aria-current', 'step');
    expect(within(runningStage).getByTestId('persona-generation-stage-spinner')).toHaveClass('animate-spin');

    resolveGen({ success: true, message: 'ok', data: makeGeneratedConfig(), stages: [] });
  });

  it('reports generating state via onGeneratingChange', async () => {
    let resolveGen: (value: any) => void = () => {};
    vi.spyOn(personasApi, 'generateWithProgress').mockImplementation(
      () => new Promise((resolve) => { resolveGen = resolve; }),
    );
    const onGeneratingChange = vi.fn();

    renderPersonaPreview({ previews, onGeneratingChange, stayInPicker: true });
    await userEvent.click(screen.getByTestId('persona-create-custom'));
    await userEvent.type(screen.getByTestId('persona-custom-description'), 'x');
    await userEvent.click(screen.getByTestId('persona-custom-generate'));

    await waitFor(() => expect(onGeneratingChange).toHaveBeenLastCalledWith(true));

    resolveGen({ success: true, message: 'ok', data: makeGeneratedConfig(), stages: [] });
    await waitFor(() => expect(onGeneratingChange).toHaveBeenLastCalledWith(false));
  });

  it('keeps chat available after the five-turn guidance appears', async () => {
    renderPersonaPreview({ previews });
    for (let i = 0; i < 5; i++) {
      await userEvent.type(
        screen.getByPlaceholderText(/composerPlaceholder/i),
        `m${i}`,
      );
      await userEvent.click(
        screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }),
      );
      await waitFor(() =>
        expect(screen.getAllByText(/hello world/i).length).toBeGreaterThanOrEqual(i + 1),
      );
    }
    expect(
      screen.getByPlaceholderText(/composerPlaceholder/i),
    ).toBeEnabled();
    expect(
      screen.getByTestId('persona-preview-continuation-hint'),
    ).toHaveTextContent('personaPreview.continuationHint');

    await userEvent.type(
      screen.getByPlaceholderText(/composerPlaceholder/i),
      'one more question',
    );
    await userEvent.click(
      screen.getByRole('button', { name: /^(personaPreview\.)?send$/i }),
    );
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(6));
  });

  it('keeps only the recent history accepted by the preview API', () => {
    const turns = Array.from({ length: 12 }, (_, index) => [
      { role: 'user' as const, content: `question ${index}` },
      { role: 'assistant' as const, content: `answer ${index}` },
    ]).flat();

    const history = buildPreviewHistory(turns);

    expect(history).toHaveLength(PREVIEW_HISTORY_TURN_LIMIT);
    expect(history[0]).toEqual({ role: 'user', content: 'question 2' });
    expect(history[history.length - 1]).toEqual({
      role: 'assistant',
      content: 'answer 11',
    });
  });
});
