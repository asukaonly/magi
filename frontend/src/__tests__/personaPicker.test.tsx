import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { PersonaPicker } from '@/components/onboarding/persona-preview/PersonaPicker';
import i18n from '@/i18n';

it.each([
  ['zh-CN', 'xiaoman', '小满', 'qihao', '七号', '小澄示例中的人格'],
  ['en', 'xiaoman', 'May', 'qihao', 'Seven', 'From Cheng’s sample'],
])('marks only the built-in sample persona without changing selection in %s', async (
  language, defaultSlug, defaultName, sampleSlug, sampleName, hint,
) => {
  await i18n.changeLanguage(language);
  const onSelect = vi.fn();
  render(
    <PersonaPicker
      locale={language === "zh-CN" ? "zh" : "en"}
      items={[
        { slug: defaultSlug, name: defaultName, description: 'First', isCustom: false },
        { slug: sampleSlug, name: sampleName, description: 'Second', isCustom: false },
        { slug: 'custom', name: sampleName, description: 'Third', isCustom: true },
      ]}
      activeSeed={defaultSlug}
      disabled={false}
      shouldReduceMotion
      onSelect={onSelect}
      onEnter={vi.fn()}
      onCreate={vi.fn()}
    />,
  );

  expect(screen.getByText(hint)).toBeVisible();
  expect(screen.getByText('Second')).toHaveAttribute('lang', language);
  expect(screen.getByText('Second')).not.toHaveClass('line-clamp-2');
  expect(screen.getByText('Third')).not.toHaveAttribute('lang');
  const sample = screen.getByTestId(`persona-pick-${sampleSlug}`);
  expect(sample).toHaveAccessibleName(sampleName);
  expect(sample).toHaveAccessibleDescription(`Second ${hint}`);
  expect(screen.getByTestId('persona-pick-custom')).toHaveAccessibleDescription('Third');
  expect(screen.getByTestId(`persona-pick-${defaultSlug}`)).toHaveAttribute('aria-pressed', 'true');
  expect(sample).toHaveAttribute('aria-pressed', 'false');
  expect(onSelect).not.toHaveBeenCalled();
  fireEvent.click(sample);
  expect(onSelect).toHaveBeenCalledWith(sampleSlug);
});
