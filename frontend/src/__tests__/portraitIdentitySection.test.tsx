import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import { PortraitIdentitySection, usePortraitIdentity } from '@/components/memory/portrait/PortraitIdentitySection';
import { profileApi } from '@/api/modules/profile';

vi.mock('react-i18next', async () => {
  const labels: Record<string, string> = {
    'memory.portrait.loading': '正在读取关于你的内容…',
    'memory.portrait.identity.title': '你是谁',
    'memory.portrait.identity.fields.preferredFormOfAddress': '称呼',
    'memory.portrait.identity.fields.realName': '真实姓名',
    'memory.portrait.identity.fields.birthDate': '生日',
    'memory.portrait.identity.fields.homeLocation': '常住地',
    'memory.portrait.identity.fields.disallowedFormsOfAddress': '不希望使用的称呼',
    'memory.portrait.identity.empty': '未填写',
    'memory.portrait.identity.add': '点击补充',
    'memory.portrait.identity.editField': '修改{{field}}',
    'memory.portrait.identity.clearAddress': '清空称呼',
    'memory.portrait.identity.completeFields': '补充 {{fields}}',
    'memory.portrait.identity.fieldSeparator': '、',
    'memory.portrait.identity.source': '来源：{{source}}',
    'memory.portrait.identity.sources.settings_profile': '你的设置',
    'memory.portrait.identity.sources.chat': '对话记忆',
    'memory.portrait.identity.sources.derived': '派生',
    'memory.portrait.identity.sources.user_authored': '你告诉 Magi 的',
    'memory.portrait.identity.saveSuccess': '已保存',
    'memory.portrait.identity.saveFailed': '保存失败：{{message}}',
    'memory.portrait.identity.loadFailed': '个人资料加载失败',
    'memory.portrait.identity.retry': '重试',
    'memory.portrait.identity.refresh': '从记忆刷新建议',
    'memory.portrait.identity.refreshing': '查找中...',
    'memory.portrait.identity.refreshSuccess': '已生成记忆建议',
    'memory.portrait.identity.suggestionsTitle': '记忆建议',
    'memory.portrait.identity.suggestionsDesc': '这些来自已有记忆。',
    'memory.portrait.identity.suggestionsEmpty': '暂时没有新的建议。',
    'memory.portrait.identity.applySuggestion': '采纳',
  };
  return {
    useTranslation: () => ({
      t: (key: string, opts?: Record<string, unknown>) => {
        const label = labels[key] ?? opts?.defaultValue ?? key;
        return label.replace(/\{\{(\w+)\}\}/g, (_match, name) =>
          name in (opts ?? {}) ? String(opts?.[name]) : `{{${name}}}`
        );
      },
      i18n: { language: 'zh-CN' },
    }),
  };
});

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock('sonner', () => ({ toast: toastMock }));

vi.mock('@/api/modules/profile', () => ({
  profileApi: {
    getMe: vi.fn(),
    updateMe: vi.fn(),
    refreshMe: vi.fn(),
  },
}));

const buildProfile = (overrides: Record<string, unknown> = {}) => ({
  user_id: 'user-1',
  entity_id: 'entity-1',
  display_name: '明日香',
  preferred_form_of_address: '明日香',
  real_name: '',
  birth_date: '',
  birth_year: null,
  age_years: null,
  age_as_of: '',
  home_location: '上海',
  communication: {},
  identity: {},
  preferences: {},
  state: {},
  field_sources: {},
  field_conflicts: {},
  completeness_score: 0.5,
  refreshed_at: 0,
  created_at: 0,
  updated_at: 0,
  ...overrides,
});

const IdentityView = () => <PortraitIdentitySection identity={usePortraitIdentity()} />;

describe('PortraitIdentitySection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(profileApi.getMe).mockResolvedValue(buildProfile());
  });

  it('saves a single field inline without touching the others', async () => {
    vi.mocked(profileApi.updateMe).mockResolvedValue(
      buildProfile({ preferred_form_of_address: 'Asuka' }),
    );

    render(<IdentityView />);
    fireEvent.click(await screen.findByText('明日香'));

    const input = await screen.findByLabelText('称呼');
    fireEvent.change(input, { target: { value: 'Asuka' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(profileApi.updateMe).toHaveBeenCalledTimes(1));
    expect(profileApi.updateMe).toHaveBeenCalledWith({ preferred_form_of_address: 'Asuka' });
    expect(toastMock.success).toHaveBeenCalledWith('已保存');
    expect(await screen.findByText('Asuka')).toBeInTheDocument();
  });

  it('cancels an edit on Escape without saving', async () => {
    render(<IdentityView />);
    fireEvent.click(await screen.findByText('明日香'));

    const input = await screen.findByLabelText('称呼');
    fireEvent.change(input, { target: { value: '别的东西' } });
    fireEvent.keyDown(input, { key: 'Escape' });
    fireEvent.blur(input);

    expect(profileApi.updateMe).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('称呼')).not.toBeInTheDocument();
    expect(screen.getByText('明日香')).toBeInTheDocument();
  });

  it('consumes an edit only once on Enter followed by blur and ignores an IME confirmation', async () => {
    let complete!: (value: ReturnType<typeof buildProfile>) => void;
    vi.mocked(profileApi.updateMe).mockImplementationOnce(() => new Promise((resolve) => { complete = resolve; }));
    render(<IdentityView />);
    fireEvent.click(await screen.findByText('明日香'));
    const input = screen.getByLabelText('称呼');
    fireEvent.change(input, { target: { value: '小香' } });
    fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
    expect(profileApi.updateMe).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.blur(input);
    expect(profileApi.updateMe).toHaveBeenCalledTimes(1);
    expect(profileApi.updateMe).toHaveBeenCalledWith({ preferred_form_of_address: '小香' });
    await act(async () => { complete(buildProfile({ preferred_form_of_address: '小香' })); });
    expect(screen.getByText('小香')).toBeVisible();
  });

  it('clears only the preferred name even with a typed draft and a late profile read', async () => {
    let stale!: (value: ReturnType<typeof buildProfile>) => void;
    const Profile = () => {
      const identity = usePortraitIdentity();
      return <>
        <button type="button" onClick={() => void identity.loadProfile(true)}>Refresh</button>
        <PortraitIdentitySection identity={identity} />
      </>;
    };
    vi.mocked(profileApi.updateMe).mockResolvedValueOnce(buildProfile({ preferred_form_of_address: '', display_name: '' }));
    render(<Profile />);
    const name = await screen.findByText('明日香');
    vi.mocked(profileApi.getMe).mockImplementationOnce(() => new Promise((resolve) => { stale = resolve; }));
    fireEvent.click(screen.getByText('Refresh'));
    fireEvent.click(name);
    const input = screen.getByLabelText('称呼');
    fireEvent.change(input, { target: { value: '不保存这个草稿' } });
    const clear = screen.getByRole('button', { name: '清空称呼' });
    fireEvent.blur(input, { relatedTarget: clear });
    expect(profileApi.updateMe).not.toHaveBeenCalled();
    fireEvent.click(clear);
    await waitFor(() => expect(input).not.toBeInTheDocument());
    expect(profileApi.updateMe).toHaveBeenCalledTimes(1);
    expect(profileApi.updateMe).toHaveBeenCalledWith({ preferred_form_of_address: '' });
    await act(async () => { stale(buildProfile()); });
    expect(screen.queryByText('明日香')).not.toBeInTheDocument();
    expect(screen.getByText('上海')).toBeVisible();
  });

  it('keeps the old value and reports the error when saving fails', async () => {
    vi.mocked(profileApi.updateMe).mockRejectedValue(new Error('network down'));

    render(<IdentityView />);
    fireEvent.click(await screen.findByText('明日香'));

    const input = await screen.findByLabelText('称呼');
    fireEvent.change(input, { target: { value: 'Asuka' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('保存失败：network down'));
    expect(screen.getByText('明日香')).toBeInTheDocument();
  });

  it('splits disallowed forms of address on commas when saving', async () => {
    vi.mocked(profileApi.updateMe).mockResolvedValue(buildProfile());

    render(<IdentityView />);
    fireEvent.click(await screen.findByTestId('portrait-identity-show-empty'));
    const row = await screen.findByTestId('portrait-identity-field-disallowed_forms_of_address');
    fireEvent.click(within(row).getByText('未填写'));

    const input = await screen.findByLabelText('不希望使用的称呼');
    fireEvent.change(input, { target: { value: '香香, 小香' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(profileApi.updateMe).toHaveBeenCalledTimes(1));
    expect(profileApi.updateMe).toHaveBeenCalledWith({
      disallowed_forms_of_address: ['香香', '小香'],
    });
  });

  it('collapses empty fields behind an add-more affordance', async () => {
    render(<IdentityView />);

    // 已填字段直接显示
    expect(await screen.findByText('明日香')).toBeInTheDocument();
    expect(screen.getByText('上海')).toBeInTheDocument();
    // 空字段不占行,收进「补充 …」入口
    expect(screen.queryByTestId('portrait-identity-field-birth_date')).not.toBeInTheDocument();
    expect(screen.queryByTestId('portrait-identity-field-real_name')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('portrait-identity-show-empty'));
    expect(await screen.findByTestId('portrait-identity-field-birth_date')).toBeInTheDocument();
    expect(screen.getByTestId('portrait-identity-field-real_name')).toBeInTheDocument();
  });

  it('renders a readable label for user-authored sources and hides unknown ones', async () => {
    vi.mocked(profileApi.getMe).mockResolvedValue(
      buildProfile({
        field_sources: {
          preferred_form_of_address: { source: 'user_authored' },
          home_location: { source: 'internal_pipeline_v2' },
        },
      }),
    );

    render(<IdentityView />);
    expect(await screen.findByText('来源：你告诉 Magi 的')).toBeInTheDocument();
    const evidence = screen.getByRole('button', { name: 'memory.evidence.open' });
    expect(evidence).toHaveAttribute('title', 'memory.evidence.open');
    expect(evidence).toHaveClass('group-hover:opacity-100', 'focus-visible:opacity-100');
    expect(evidence).toHaveTextContent(/^$/);
    expect(screen.queryByText(/internal_pipeline_v2/)).not.toBeInTheDocument();
  });

  it('shows a retry action when the profile fails to load', async () => {
    vi.mocked(profileApi.getMe)
      .mockRejectedValueOnce(new Error('down'))
      .mockResolvedValueOnce(buildProfile());

    render(<IdentityView />);
    expect(await screen.findByText('个人资料加载失败')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByText('明日香')).toBeInTheDocument();
    expect(profileApi.getMe).toHaveBeenCalledTimes(2);
  });

  it('offers memory suggestions and applies one via a single-field save', async () => {
    vi.mocked(profileApi.refreshMe).mockResolvedValue(
      buildProfile({ real_name: '小室哲哉' }),
    );
    vi.mocked(profileApi.updateMe).mockResolvedValue(
      buildProfile({ real_name: '小室哲哉' }),
    );

    render(<IdentityView />);
    fireEvent.click(await screen.findByRole('button', { name: '从记忆刷新建议' }));

    expect(await screen.findByText('记忆建议')).toBeInTheDocument();
    expect(await screen.findByText('小室哲哉')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '采纳' }));
    await waitFor(() =>
      expect(profileApi.updateMe).toHaveBeenCalledWith({ real_name: '小室哲哉' }),
    );
    expect(toastMock.success).toHaveBeenCalledWith('已保存');
  });
});
