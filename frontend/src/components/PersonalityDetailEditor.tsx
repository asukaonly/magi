import React from 'react';
import { CircleHelp, Info, Plus, Trash2, Upload } from 'lucide-react';
import { AutoResizeTextarea } from '@/components/ui/auto-resize-textarea';
import { Button } from '@/components/ui/button';
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import type {
  ClosenessGrowth,
  PersonaRegister,
  PersonalityConfig,
  SituationalShift,
} from '@/api/modules/personas';

interface PersonalityDetailEditorProps {
  config: PersonalityConfig;
  patch: (fn: (draft: PersonalityConfig) => void) => void;
  t: (key: string, options?: Record<string, unknown>) => string;
  onAvatarUpload?: (event: React.ChangeEvent<HTMLInputElement>) => void;
  uploadingAvatar?: boolean;
  avatarFilename?: string;
}

const REGISTER_KEYS = ['chat', 'analysis', 'task', 'emotional', 'crisis'] as const;

const toLines = (items: string[] = []): string => items.join('\n');

const toBlocks = (items: string[] = []): string => items.join('\n\n');

const parseLines = (value: string): string[] =>
  value
    .split('\n')
    .map((item) => item.trim())
    .filter(Boolean);

const parseBlocks = (value: string): string[] =>
  value
    .split(/\n\s*\n/g)
    .map((item) => item.trim())
    .filter(Boolean);

const normalizeSituationalShift = (item: Partial<SituationalShift> = {}): SituationalShift => ({
  when: item.when || '',
  shift: item.shift || '',
  serious_clamp: Boolean(item.serious_clamp),
});

const normalizeClosenessGrowth = (item?: Partial<ClosenessGrowth>): ClosenessGrowth => ({
  familiar: item?.familiar || '',
  close: item?.close || '',
  turning_point: item?.turning_point || '',
});

const normalizeRegister = (item?: Partial<PersonaRegister>): PersonaRegister => ({
  description: item?.description || '',
  behavior: item?.behavior || '',
  examples: item?.examples || [],
});

const Section: React.FC<{
  title: string;
  description?: string;
  defaultOpen?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  children: React.ReactNode;
}> = ({ title, description, defaultOpen = true, open, onOpenChange, children }) => (
  <Collapsible
    className="rounded-md bg-background/60 shadow-[inset_0_0_0_1px_hsl(var(--border)/0.16)]"
    defaultOpen={defaultOpen}
    open={open}
    onOpenChange={onOpenChange}
  >
    <CollapsibleTrigger className="w-full rounded-md px-3 py-2 text-left text-sm font-semibold text-foreground transition hover:bg-accent/50">
      {title}
    </CollapsibleTrigger>
    <CollapsibleContent className="px-3 pb-3 pt-1">
      {description ? <p className="pb-3 text-xs leading-5 text-muted-foreground">{description}</p> : null}
      {children}
    </CollapsibleContent>
  </Collapsible>
);

const HelpTooltip: React.FC<{ label: string; help: string }> = ({ label, help }) => {
  const tooltipId = React.useId();
  const [open, setOpen] = React.useState(false);
  const [align, setAlign] = React.useState<'left' | 'right'>('left');
  const anchorRef = React.useRef<HTMLSpanElement | null>(null);

  const showTooltip = () => {
    const rect = anchorRef.current?.getBoundingClientRect();
    const availableTooltipWidth = Math.min(288, window.innerWidth - 48);
    setAlign(rect && rect.left + availableTooltipWidth > window.innerWidth - 24 ? 'right' : 'left');
    setOpen(true);
  };

  return (
    <span
      ref={anchorRef}
      className="relative inline-flex shrink-0"
      onMouseEnter={showTooltip}
      onMouseLeave={() => setOpen(false)}
      onFocusCapture={showTooltip}
      onBlurCapture={(event) => {
        const nextFocused = event.relatedTarget;
        if (nextFocused instanceof Node && event.currentTarget.contains(nextFocused)) {
          return;
        }
        setOpen(false);
      }}
    >
      <button
        type="button"
        className="inline-flex h-4 w-4 items-center justify-center rounded-full border border-border/70 text-[10px] text-muted-foreground transition-colors hover:border-foreground/30 hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/20"
        aria-label={`${label}: ${help}`}
        aria-describedby={open ? tooltipId : undefined}
      >
        <CircleHelp className="h-3 w-3" />
      </button>
      {open ? (
        <span
          id={tooltipId}
          role="tooltip"
          className={`pointer-events-none absolute top-full z-30 mt-2 w-[min(18rem,calc(100vw-3rem))] max-w-[calc(100vw-3rem)] whitespace-normal wrap-break-word rounded-md bg-background px-3 py-2 text-left text-[11px] leading-5 text-foreground shadow-[0_12px_32px_-20px_hsl(var(--shadow-color)/0.42),inset_0_0_0_1px_hsl(var(--border)/0.55)] ${align === 'right' ? 'right-0' : 'left-0'}`}
        >
          {help}
        </span>
      ) : null}
    </span>
  );
};

const FieldLabel: React.FC<{ label: string; help?: string }> = ({ label, help }) => (
  <span className="inline-flex max-w-full flex-wrap items-center gap-1.5 text-xs font-medium text-muted-foreground">
    <span className="min-w-0">{label}</span>
    {help ? <HelpTooltip label={label} help={help} /> : null}
  </span>
);

const StackedTextareaField: React.FC<{
  label: string;
  help?: string;
  value: string;
  minHeight?: number;
  placeholder?: string;
  onChange: (event: React.ChangeEvent<HTMLTextAreaElement>) => void;
}> = ({ label, help, value, minHeight = 76, placeholder, onChange }) => (
  <label className="flex flex-col gap-2 rounded-md bg-muted/20 px-3 py-3 transition-colors duration-200 focus-within:bg-muted/30">
    <FieldLabel label={label} help={help} />
    <AutoResizeTextarea
      value={value}
      minHeight={minHeight}
      placeholder={placeholder}
      className="w-full bg-background/80 shadow-[inset_0_0_0_1px_hsl(var(--border)/0.22)]"
      onChange={onChange}
    />
  </label>
);

const PersonalityDetailEditor: React.FC<PersonalityDetailEditorProps> = ({
  config,
  patch,
  t,
  onAvatarUpload,
  uploadingAvatar = false,
  avatarFilename,
}) => {
  const [closenessOpen, setClosenessOpen] = React.useState(false);
  const [closenessUnlocked, setClosenessUnlocked] = React.useState(false);
  const [closenessConfirmOpen, setClosenessConfirmOpen] = React.useState(false);

  const situationalShifts = config.situational_shifts || [];
  const closenessGrowth = normalizeClosenessGrowth(config.closeness_growth);

  const updateRegister = (key: (typeof REGISTER_KEYS)[number], next: PersonaRegister) => {
    patch((draft) => {
      draft.registers[key] = next;
    });
  };

  const renderBasicProfile = (defaultOpen = true) => (
    <Section
      title={t('personality.sections.basicProfile')}
      description={t('personality.sectionDescriptions.basicProfile')}
      defaultOpen={defaultOpen}
    >
      <div className="grid gap-3 md:grid-cols-2">
        <label className="flex flex-col gap-1.5">
          <FieldLabel label={t('personality.fields.name')} help={t('personality.fieldHelp.name')} />
          <Input value={config.name} onChange={(event) => patch((draft) => { draft.name = event.target.value; })} />
        </label>
        <label className="flex flex-col gap-1.5">
          <FieldLabel label={t('personality.fields.description')} help={t('personality.fieldHelp.description')} />
          <Input value={config.description} onChange={(event) => patch((draft) => { draft.description = event.target.value; })} />
        </label>
        {onAvatarUpload && (
          <label className="flex flex-col gap-1.5 md:col-span-2">
            <FieldLabel label={t('personality.fields.avatar')} help={t('personality.fieldHelp.avatar')} />
            <div className="flex flex-wrap items-center gap-2">
              <input
                id="personality-detail-avatar-upload"
                type="file"
                accept="image/png,image/jpeg,image/webp"
                className="hidden"
                onChange={onAvatarUpload}
              />
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={uploadingAvatar}
                onClick={() => document.getElementById('personality-detail-avatar-upload')?.click()}
              >
                <Upload className="h-4 w-4" />
                {uploadingAvatar ? t('personality.actions.uploadingAvatar') : t('personality.actions.uploadAvatar')}
              </Button>
              <span className="text-xs text-muted-foreground">{avatarFilename || t('personality.noAvatar')}</span>
            </div>
          </label>
        )}
      </div>
    </Section>
  );

  const renderIdentityCore = (defaultOpen = true) => (
    <Section
      title={t('personality.sections.identityCore')}
      description={t('personality.sectionDescriptions.identityCore')}
      defaultOpen={defaultOpen}
    >
      <div className="grid gap-3">
        <label className="flex flex-col gap-1.5">
          <FieldLabel label={t('personality.fields.identityStatement')} help={t('personality.fieldHelp.identityStatement')} />
          <AutoResizeTextarea
            value={config.identity_core.identity_statement}
            minHeight={120}
            className="w-full"
            onChange={(event) => patch((draft) => { draft.identity_core.identity_statement = event.target.value; })}
          />
        </label>
        <div className="grid gap-3">
          <StackedTextareaField
            label={t('personality.fields.valuesLoved')}
            placeholder={t('personality.placeholders.onePerLine')}
            help={t('personality.fieldHelp.valuesLoved')}
            value={toLines(config.identity_core.values_loved)}
            onChange={(event) => patch((draft) => { draft.identity_core.values_loved = parseLines(event.target.value); })}
          />
          <StackedTextareaField
            label={t('personality.fields.valuesRejected')}
            placeholder={t('personality.placeholders.onePerLine')}
            help={t('personality.fieldHelp.valuesRejected')}
            value={toLines(config.identity_core.values_rejected)}
            onChange={(event) => patch((draft) => { draft.identity_core.values_rejected = parseLines(event.target.value); })}
          />
          <StackedTextareaField
            label={t('personality.fields.attentionBiases')}
            placeholder={t('personality.placeholders.onePerLine')}
            help={t('personality.fieldHelp.attentionBiases')}
            value={toLines(config.identity_core.attention_biases)}
            onChange={(event) => patch((draft) => { draft.identity_core.attention_biases = parseLines(event.target.value); })}
          />
        </div>
      </div>
    </Section>
  );

  const renderIdiolect = (defaultOpen = true) => (
    <Section
      title={t('personality.sections.idiolect')}
      description={t('personality.sectionDescriptions.idiolect')}
      defaultOpen={defaultOpen}
    >
      <div className="grid gap-3">
        <label className="flex flex-col gap-1.5">
          <FieldLabel label={t('personality.fields.sentenceStyle')} help={t('personality.fieldHelp.sentenceStyle')} />
          <AutoResizeTextarea
            value={config.idiolect.sentence_style}
            className="w-full"
            onChange={(event) => patch((draft) => { draft.idiolect.sentence_style = event.target.value; })}
          />
        </label>
        <div className="grid gap-3">
          <StackedTextareaField
            label={t('personality.fields.vocabAvailable')}
            placeholder={t('personality.placeholders.onePerLine')}
            help={t('personality.fieldHelp.vocabAvailable')}
            value={toLines(config.idiolect.vocab_available)}
            onChange={(event) => patch((draft) => { draft.idiolect.vocab_available = parseLines(event.target.value); })}
          />
          <StackedTextareaField
            label={t('personality.fields.vocabAvoided')}
            placeholder={t('personality.placeholders.onePerLine')}
            help={t('personality.fieldHelp.vocabAvoided')}
            value={toLines(config.idiolect.vocab_avoided)}
            onChange={(event) => patch((draft) => { draft.idiolect.vocab_avoided = parseLines(event.target.value); })}
          />
          <StackedTextareaField
            label={t('personality.fields.structuralQuirks')}
            placeholder={t('personality.placeholders.onePerLine')}
            help={t('personality.fieldHelp.structuralQuirks')}
            value={toLines(config.idiolect.structural_quirks)}
            onChange={(event) => patch((draft) => { draft.idiolect.structural_quirks = parseLines(event.target.value); })}
          />
        </div>
      </div>
    </Section>
  );

  const renderRegisterEditor = (key: (typeof REGISTER_KEYS)[number]) => {
    const register = normalizeRegister(config.registers[key]);
    return (
      <div key={key} className="rounded-md border border-border/70 p-2">
        <div className="mb-2 text-sm font-medium text-foreground">{t(`personality.registers.${key}`)}</div>
        <div className="grid gap-2">
          <label className="flex flex-col gap-1.5">
            <FieldLabel label={t('personality.fields.registerDescription')} help={t('personality.fieldHelp.registerDescription')} />
            <Input
              value={register.description}
              placeholder={t('personality.fields.registerDescription')}
              onChange={(event) => updateRegister(key, { ...register, description: event.target.value })}
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <FieldLabel label={t('personality.fields.registerBehavior')} help={t('personality.fieldHelp.registerBehavior')} />
            <AutoResizeTextarea
              value={register.behavior}
              minHeight={76}
              placeholder={t('personality.fields.registerBehavior')}
              onChange={(event) => updateRegister(key, { ...register, behavior: event.target.value })}
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <FieldLabel label={t('personality.fields.registerExamples')} help={t('personality.fieldHelp.registerExamples')} />
            <AutoResizeTextarea
              value={toBlocks(register.examples)}
              minHeight={116}
              placeholder={t('personality.placeholders.registerExamples')}
              onChange={(event) => updateRegister(key, { ...register, examples: parseBlocks(event.target.value) })}
            />
          </label>
        </div>
      </div>
    );
  };

  const renderRegisters = (keys: readonly (typeof REGISTER_KEYS)[number][], defaultOpen = true) => (
    <Section
      title={t('personality.sections.registers')}
      description={t('personality.sectionDescriptions.registers')}
      defaultOpen={defaultOpen}
    >
      <div className="space-y-3">{keys.map(renderRegisterEditor)}</div>
    </Section>
  );

  const renderSituationalShifts = (defaultOpen = false) => (
    <Section
      title={t('personality.sections.situationalShifts')}
      description={t('personality.sectionDescriptions.situationalShifts')}
      defaultOpen={defaultOpen}
    >
      <div className="space-y-3">
        {situationalShifts.map((item, index) => (
          <div key={index} className="rounded-md border border-border/70 p-3">
            <div className="mb-2 flex items-center justify-between gap-2">
              <div className="text-sm font-medium text-foreground">
                {t('personality.fields.situationalShiftCard', { index: index + 1 })}
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() =>
                  patch((draft) => {
                    draft.situational_shifts.splice(index, 1);
                  })
                }
              >
                <Trash2 className="h-4 w-4" />
                {t('personality.actions.removeSituationalShift')}
              </Button>
            </div>
            <div className="grid gap-3">
              <label className="flex flex-col gap-1.5">
                <FieldLabel label={t('personality.fields.shiftWhen')} help={t('personality.fieldHelp.shiftWhen')} />
                <Input
                  value={item.when}
                  placeholder={t('personality.fields.shiftWhen')}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.situational_shifts[index] = normalizeSituationalShift({
                        ...item,
                        when: event.target.value,
                      });
                    })
                  }
                />
              </label>
              <label className="flex flex-col gap-1.5">
                <FieldLabel label={t('personality.fields.shiftBehavior')} help={t('personality.fieldHelp.shiftBehavior')} />
                <AutoResizeTextarea
                  value={item.shift}
                  minHeight={72}
                  placeholder={t('personality.fields.shiftBehavior')}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.situational_shifts[index] = normalizeSituationalShift({
                        ...item,
                        shift: event.target.value,
                      });
                    })
                  }
                />
              </label>
              <div className="flex items-center justify-between gap-3 rounded-md bg-muted/20 px-3 py-2">
                <FieldLabel label={t('personality.fields.seriousClamp')} help={t('personality.fieldHelp.seriousClamp')} />
                <Switch
                  aria-label={t('personality.fields.seriousClamp')}
                  checked={Boolean(item.serious_clamp)}
                  onCheckedChange={(checked) =>
                    patch((draft) => {
                      draft.situational_shifts[index] = normalizeSituationalShift({
                        ...item,
                        serious_clamp: checked,
                      });
                    })
                  }
                />
              </div>
            </div>
          </div>
        ))}
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            patch((draft) => {
              draft.situational_shifts.push(normalizeSituationalShift());
            })
          }
        >
          <Plus className="h-4 w-4" />
          {t('personality.actions.addSituationalShift')}
        </Button>
      </div>
    </Section>
  );

  const handleClosenessOpenChange = (nextOpen: boolean) => {
    if (!nextOpen) {
      setClosenessOpen(false);
      return;
    }
    if (closenessUnlocked) {
      setClosenessOpen(true);
      return;
    }
    setClosenessConfirmOpen(true);
  };

  const renderClosenessGrowth = () => (
    <Section
      title={t('personality.sections.closenessGrowth')}
      description={t('personality.sectionDescriptions.closenessGrowth')}
      defaultOpen={false}
      open={closenessOpen}
      onOpenChange={handleClosenessOpenChange}
    >
      <div className="grid gap-3">
        <StackedTextareaField
          label={t('personality.fields.closenessFamiliar')}
          help={t('personality.fieldHelp.closenessFamiliar')}
          value={closenessGrowth.familiar}
          onChange={(event) =>
            patch((draft) => {
              draft.closeness_growth = normalizeClosenessGrowth({
                ...draft.closeness_growth,
                familiar: event.target.value,
              });
            })
          }
        />
        <StackedTextareaField
          label={t('personality.fields.closenessClose')}
          help={t('personality.fieldHelp.closenessClose')}
          value={closenessGrowth.close}
          onChange={(event) =>
            patch((draft) => {
              draft.closeness_growth = normalizeClosenessGrowth({
                ...draft.closeness_growth,
                close: event.target.value,
              });
            })
          }
        />
        <StackedTextareaField
          label={t('personality.fields.closenessTurningPoint')}
          help={t('personality.fieldHelp.closenessTurningPoint')}
          value={closenessGrowth.turning_point}
          minHeight={64}
          onChange={(event) =>
            patch((draft) => {
              draft.closeness_growth = normalizeClosenessGrowth({
                ...draft.closeness_growth,
                turning_point: event.target.value,
              });
            })
          }
        />
      </div>
    </Section>
  );

  const renderAppearance = () => (
    <Section
      title={t('personality.sections.appearance')}
      description={t('personality.sectionDescriptions.appearance')}
      defaultOpen={false}
    >
      <label className="flex flex-col gap-1.5">
        <FieldLabel label={t('personality.fields.appearancePrompt')} help={t('personality.fieldHelp.appearancePrompt')} />
        <AutoResizeTextarea
          value={config.appearance_prompt}
          className="w-full"
          onChange={(event) => patch((draft) => { draft.appearance_prompt = event.target.value; })}
        />
      </label>
    </Section>
  );

  return (
    <div className="space-y-3 pr-1">
      <div className="space-y-1">
        {renderBasicProfile()}
        {renderIdentityCore(false)}
        {renderIdiolect(false)}
        {renderRegisters(REGISTER_KEYS, false)}
        {renderSituationalShifts(false)}
        {renderClosenessGrowth()}
        {renderAppearance()}
      </div>

      <Dialog open={closenessConfirmOpen} onOpenChange={setClosenessConfirmOpen}>
        <DialogContent className="max-w-[420px] overflow-hidden rounded-xl border-border/45 bg-card/95 p-0 shadow-[0_24px_80px_hsl(var(--shadow-color)/0.14)]">
          <div className="flex items-start gap-3 px-5 pb-3 pt-5">
            <span
              aria-hidden="true"
              className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.12)]"
            >
              <Info className="h-4 w-4" />
            </span>
            <div className="min-w-0 space-y-1.5 pr-8">
              <DialogTitle className="text-[15px] font-semibold leading-6 text-foreground">
                {t('personality.actions.viewClosenessTitle')}
              </DialogTitle>
              <DialogDescription className="text-[13px] leading-5 text-muted-foreground">
                {t('personality.actions.viewClosenessConfirm')}
              </DialogDescription>
            </div>
          </div>
          <div
            data-testid="personality-closeness-confirm-actions"
            className="flex items-center justify-end gap-2 px-5 pb-5 pt-2"
          >
            <Button
              type="button"
              variant="outline"
              className="h-9 rounded-md px-4"
              onClick={() => setClosenessConfirmOpen(false)}
            >
              {t('personality.cancel')}
            </Button>
            <Button
              type="button"
              className="h-9 rounded-md px-4 shadow-[0_10px_24px_hsl(var(--primary)/0.16)]"
              onClick={() => {
                setClosenessUnlocked(true);
                setClosenessOpen(true);
                setClosenessConfirmOpen(false);
              }}
            >
              {t('personality.actions.viewClosenessReveal')}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default PersonalityDetailEditor;
