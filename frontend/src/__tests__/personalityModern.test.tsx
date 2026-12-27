import { newSettingsPersonaDraft } from '@/components/personality/authoring/settingsPersonaDraft';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ImgHTMLAttributes } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import PersonalityModern from '@/components/personality/PersonalityModern';
import { usePersonality } from '@/hooks';
import { personasApi } from '@/api/modules/personas';

vi.mock('@/components/personality/PersonaThoughts', () => ({ PersonaThoughts: () => null }));
vi.mock('@/components/personality/PersonaRelationshipCard', () => ({ PersonaRelationshipCard: () => null }));

vi.mock('@/components/media/ProtectedImage', () => {
  const ProtectedImage = ({
    eager,
    onProtectedAccessError,
    ...imageProps
  }: ImgHTMLAttributes<HTMLImageElement> & {
    eager?: boolean;
    onProtectedAccessError?: () => void;
  }) => {
    void eager;
    void onProtectedAccessError;
    return <img {...imageProps} />;
  };
  return { ProtectedImage, default: ProtectedImage };
});

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

vi.mock('@/api/modules/personas', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/personas')>('@/api/modules/personas');
  return {
    ...actual,
    personasApi: {
      ...actual.personasApi,
      uploadAvatar: vi.fn(),
      getAvatarUrl: vi.fn((avatar?: string) => avatar || ''),
    },
  };
});

vi.mock('@/hooks', () => ({
  usePersonality: vi.fn(),
  CONFIDENCE_OPTIONS: ['Low', 'Medium', 'High'],
  parseLines: (value: string) => value.split('\n').filter(Boolean),
  toLines: (value: string[]) => value.join('\n'),
  getInitials: (value: string) => value.slice(0, 1),
  normalizeSituationalShift: (value: Record<string, unknown> = {}) => ({
    when: '',
    shift: '',
    serious_clamp: false,
    ...value,
  }),
  normalizeClosenessGrowth: (value: Record<string, unknown> = {}) => ({
    familiar: '',
    close: '',
    turning_point: '',
    ...value,
  }),
}));

const buildConfig = (name = '七号', description = '嘴硬有梗，熟悉后会开始护短') => ({
  name,
  description,
  avatar: '',
  appearance_prompt: '',
  identity_core: { identity_statement: '', values_loved: [], values_rejected: [], attention_biases: [] },
  idiolect: { sentence_style: '', vocab_available: [], vocab_avoided: [], structural_quirks: [] },
  registers: {},
  situational_shifts: [],
  closeness_growth: { familiar: '', close: '', turning_point: '' },
  interim_lines: {},
  bootstrap: null,
});

const buildHookState = (overrides: Partial<Record<string, unknown>> = {}) => ({
  config: buildConfig(),
  baseline: null,
  list: [
    { id: 'uuid-seven', name: '七号', displayName: '七号', subtitle: '嘴硬有梗，熟悉后会开始护短', avatar: '/static/user-avatars/seven.png' },
    { id: 'uuid-asuka', name: '明日香', displayName: '明日香', subtitle: '傲娇驾驶员', avatar: '' },
  ],
  currentId: 'uuid-seven',
  selectedId: 'uuid-seven',
  isNewMode: false,
  loading: false,
  loadError: false,
  retrying: false,
  detailReady: true,
  canSavePersona: false,
  missingFields: [],
  conflict: false,
  saving: false,
  generating: false,
  creation: null,
  hasNewDraft: false,
  hasAlternate: false,
  switchAuthoringMode: vi.fn(),
  switching: false,
  selectedInfo: { id: 'uuid-seven', name: '七号', displayName: '七号', subtitle: '嘴硬有梗，熟悉后会开始护短' },
  switchPrompt: null,
  patch: vi.fn(), undo: vi.fn(), restoreDraft: vi.fn(), canUndo: false,
  selectPersonality: vi.fn(),
  startNewPersonality: vi.fn(),
  copyPersonality: vi.fn(),
  cancelNewPersonality: vi.fn(),
  save: vi.fn(),
  switchPersonality: vi.fn(),
  confirmSwitchPersonality: vi.fn(),
  cancelSwitchPersonality: vi.fn(),
  deletePersonality: vi.fn(),
  deleteConfirmOpen: false,
  requestDeletePersonality: vi.fn(),
  confirmDeletePersonality: vi.fn(),
  cancelDeletePersonality: vi.fn(),
  reload: vi.fn(),
  retryLoad: vi.fn(),
  ...overrides,
});

describe('PersonalityModern', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows a persistent read error with retry and hides an unloaded editor', () => {
    const state = buildHookState({ loadError: true, detailReady: false, selectedId: '' });
    vi.mocked(usePersonality).mockReturnValue(state as ReturnType<typeof usePersonality>);
    render(<PersonalityModern embedded authoringLocale="zh" />);
    expect(screen.getByRole('alert')).toHaveTextContent('personality.loadFailed');
    expect(screen.queryByRole('button', { name: 'personality.save' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: '七号' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    expect(state.retryLoad).toHaveBeenCalledOnce();
  });

  it('shows the current badge beside the active personality name', () => {
    vi.mocked(usePersonality).mockReturnValue(buildHookState() as any);

    render(<PersonalityModern embedded authoringLocale="zh" />);

    expect(screen.getByRole('heading', { name: '七号' })).toBeInTheDocument();
    expect(screen.getAllByText('personality.current')).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'personality.save' })).toBeDisabled();
  });

  it('keeps the avatar upload affordance icon-only', () => {
    vi.mocked(usePersonality).mockReturnValue(buildHookState() as any);

    render(<PersonalityModern embedded authoringLocale="zh" />);

    const uploadButton = screen.getByRole('button', { name: 'personality.actions.uploadAvatar' });
    expect(uploadButton.querySelector('.lucide-upload')).toBeInTheDocument();
    expect(screen.queryByText('personality.actions.uploadAvatar')).not.toBeInTheDocument();
    expect(screen.queryByText('personality.actions.uploadingAvatar')).not.toBeInTheDocument();
  });

  it('hides the current badge when viewing a non-active personality', () => {
    vi.mocked(usePersonality).mockReturnValue(
      buildHookState({
        selectedId: 'uuid-asuka',
        selectedInfo: { id: 'uuid-asuka', name: '明日香', displayName: '明日香', subtitle: '傲娇驾驶员' },
        config: buildConfig('明日香', '傲娇驾驶员'),
      }) as any
    );

    render(<PersonalityModern embedded authoringLocale="zh" />);

    expect(screen.getByRole('heading', { name: '明日香' })).toBeInTheDocument();
    expect(screen.queryByText('personality.current')).not.toBeInTheDocument();
  });

  it('keeps the create card selected and only shows AI generation in new mode', () => {
    vi.mocked(usePersonality).mockReturnValue(
      buildHookState({
        isNewMode: true,
        creation: {
          draft: newSettingsPersonaDraft(), onCreationDraftChange: vi.fn(), onGenerated: vi.fn(), clearDescription: vi.fn(),
        },
        selectedId: '__new__',
        selectedInfo: undefined,
        config: buildConfig('', ''),
      }) as any
    );

    render(<PersonalityModern embedded authoringLocale="zh" />);

    const createCard = screen.getByTestId('personality-create-card');

    expect(createCard).toBeInTheDocument();
    expect(createCard).toHaveClass('bg-primary/10');
    expect(screen.getByRole('radio', { name: 'personality.freeform.write' })).toBeEnabled();
    expect(screen.getByTestId('persona-custom-generate')).toBeDisabled();
    expect(within(createCard).queryByText('personality.current')).not.toBeInTheDocument();
    expect(createCard.querySelectorAll('.lucide-check')).toHaveLength(0);
  });

  it('exposes a paused draft separately from editing a saved persona', () => {
    vi.mocked(usePersonality).mockReturnValue(
      buildHookState({ hasNewDraft: true }) as ReturnType<typeof usePersonality>
    );
    render(<PersonalityModern embedded authoringLocale="en" />);
    expect(screen.getByTestId('personality-create-card')).toHaveTextContent('personality.resumeDraft');
    expect(screen.queryByTestId('persona-custom-description')).not.toBeInTheDocument();
  });

  it('hides AI generation when editing an existing personality', () => {
    vi.mocked(usePersonality).mockReturnValue(buildHookState() as any);

    render(<PersonalityModern embedded authoringLocale="zh" />);

    expect(screen.queryByTestId('persona-custom-generate')).not.toBeInTheDocument();
  });

  it('renders the personality detail editor as a unified lean form', () => {
    vi.mocked(usePersonality).mockReturnValue(
      buildHookState({
        isNewMode: true,
        creation: {
          draft: newSettingsPersonaDraft(), onCreationDraftChange: vi.fn(), onGenerated: vi.fn(), clearDescription: vi.fn(),
        },
        selectedId: '__new__',
        selectedInfo: undefined,
        config: buildConfig('', ''),
      }) as any
    );

    render(<PersonalityModern embedded authoringLocale="zh" />);

    expect(screen.queryByRole('tab')).not.toBeInTheDocument();
    expect(screen.queryByText('personality.validation.missing')).not.toBeInTheDocument();
    expect(screen.getByText('personality.sections.identityCore')).toBeInTheDocument();
    expect(screen.getByText('personality.sections.registers')).toBeInTheDocument();
    expect(screen.getByText('personality.sections.situationalShifts')).toBeInTheDocument();
    expect(screen.getByText('personality.sections.closenessGrowth')).toBeInTheDocument();
    expect(screen.queryByText('personality.registers.crisis')).not.toBeInTheDocument();
  });

  it('reveals registers, situational shifts, and spoiler-gated closeness growth in the editor', () => {
    vi.mocked(usePersonality).mockReturnValue(
      buildHookState({
        config: {
          ...buildConfig(),
          situational_shifts: [
            { when: 'Production incident', shift: 'Drop banter immediately', serious_clamp: true },
          ],
          closeness_growth: {
            familiar: 'More relaxed shorthand.',
            close: 'Quiet, grounded care.',
            turning_point: 'User shares something genuinely vulnerable.',
          },
        },
      }) as any
    );

    render(<PersonalityModern embedded authoringLocale="zh" />);

    expect(screen.getByText('personality.sections.registers')).toBeInTheDocument();
    expect(screen.getByText('personality.sections.situationalShifts')).toBeInTheDocument();
    expect(screen.getByText('personality.sections.closenessGrowth')).toBeInTheDocument();
    expect(screen.getByText('personality.sections.appearance')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'personality.sections.registers' }));
    expect(screen.getByText('personality.registers.crisis')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'personality.sections.situationalShifts' }));
    expect(screen.getByDisplayValue('Production incident')).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'personality.fields.seriousClamp' })).toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: 'personality.sections.closenessGrowth' }));
    const confirmDialog = screen.getByRole('dialog');
    expect(confirmDialog.querySelector('.lucide-info')).toBeInTheDocument();
    expect(screen.getByTestId('personality-closeness-confirm-actions')).not.toHaveClass('border-t');
    expect(screen.getByText('personality.actions.viewClosenessConfirm')).toBeInTheDocument();
    expect(screen.queryByDisplayValue('More relaxed shorthand.')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'personality.actions.viewClosenessReveal' }));
    expect(screen.getByDisplayValue('More relaxed shorthand.')).toBeInTheDocument();
    expect(screen.getByDisplayValue('Quiet, grounded care.')).toBeInTheDocument();
    expect(screen.getByDisplayValue('User shares something genuinely vulnerable.')).toBeInTheDocument();
  });

  it('stacks identity core list fields and keeps help tips inside the editor', async () => {
    vi.mocked(usePersonality).mockReturnValue(buildHookState() as any);

    render(<PersonalityModern embedded authoringLocale="zh" />);
    if (!screen.queryByText('personality.fields.valuesLoved')) {
      fireEvent.click(screen.getByRole('button', { name: 'personality.sections.identityCore' }));
    }

    const lovedField = screen.getByRole('textbox', { name: 'personality.fields.valuesLoved' }).parentElement;
    const rejectedField = screen.getByRole('textbox', { name: 'personality.fields.valuesRejected' }).parentElement;
    const attentionField = screen.getByRole('textbox', { name: 'personality.fields.attentionBiases' }).parentElement;

    expect(lovedField).toHaveClass('flex', 'flex-col', 'gap-2');
    expect(lovedField).toHaveClass('bg-muted/20');
    expect(rejectedField).toHaveClass('flex', 'flex-col', 'gap-2');
    expect(attentionField).toHaveClass('flex', 'flex-col', 'gap-2');

    const attentionHelp = screen.getByRole('button', {
      name: 'personality.fields.attentionBiases: personality.fieldHelp.attentionBiases',
    });
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1024 });
    vi.spyOn(attentionHelp.parentElement as HTMLElement, 'getBoundingClientRect').mockReturnValue({
      left: 900,
      right: 916,
      top: 0,
      bottom: 16,
      width: 16,
      height: 16,
      x: 900,
      y: 0,
      toJSON: () => ({}),
    });

    fireEvent.mouseEnter(attentionHelp);
    expect(screen.getByRole('tooltip')).toHaveClass('right-0');
    expect(screen.getByRole('tooltip')).toHaveClass('wrap-break-word');
    fireEvent.mouseLeave(attentionHelp);
    await waitFor(() => {
      expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
    });
  });

  it('stacks voice list fields instead of squeezing them into columns', () => {
    vi.mocked(usePersonality).mockReturnValue(buildHookState() as any);

    render(<PersonalityModern embedded authoringLocale="zh" />);
    if (!screen.queryByText('personality.fields.vocabAvailable')) {
      fireEvent.click(screen.getByRole('button', { name: 'personality.sections.idiolect' }));
    }

    const availableField = screen.getByRole('textbox', { name: 'personality.fields.vocabAvailable' }).parentElement;
    const avoidedField = screen.getByRole('textbox', { name: 'personality.fields.vocabAvoided' }).parentElement;
    const quirksField = screen.getByRole('textbox', { name: 'personality.fields.structuralQuirks' }).parentElement;

    expect(availableField).toHaveClass('flex', 'flex-col', 'gap-2');
    expect(availableField).toHaveClass('bg-muted/20');
    expect(avoidedField).toHaveClass('flex', 'flex-col', 'gap-2');
    expect(quirksField).toHaveClass('flex', 'flex-col', 'gap-2');
  });

  it('uploads an avatar and patches the personality profile', async () => {
    const patch = vi.fn();
    vi.mocked(usePersonality).mockReturnValue(buildHookState({ patch }) as any);
    vi.mocked(personasApi.uploadAvatar).mockResolvedValue({
      data: {
        url: '/static/user-avatars/test-avatar.png',
      },
    } as any);

    render(<PersonalityModern embedded authoringLocale="zh" />);

    const fileInput = screen.getByTestId('personality-avatar-input');
    const file = new File(['avatar'], 'avatar.png', { type: 'image/png' });

    fireEvent.change(fileInput, { target: { files: [file] } });

    await waitFor(() => expect(personasApi.uploadAvatar).toHaveBeenCalledWith(file));
    expect(patch).toHaveBeenCalledTimes(1);
    const draft = buildHookState().config;
    const updater = patch.mock.calls[0][0] as (value: typeof draft) => void;
    updater(draft);
    expect(draft.avatar).toBe('/static/user-avatars/test-avatar.png');
  });

  it('shows avatars in the selector cards before falling back to initials', () => {
    vi.mocked(usePersonality).mockReturnValue(buildHookState() as any);

    render(<PersonalityModern embedded authoringLocale="zh" />);

    expect(screen.getByAltText('七号')).toBeInTheDocument();
    expect(screen.getByText('明')).toBeInTheDocument();
  });
});
