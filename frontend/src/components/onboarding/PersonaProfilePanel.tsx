import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { ChevronDown, Eye } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import { isFreeform } from '@/components/personality/authoring/freeform';
import type {
  ClosenessGrowth,
  PersonaRegister,
  PersonalityConfig,
  SituationalShift,
} from '../../api/modules/personas';

const REGISTER_KEYS = ['chat', 'analysis', 'task', 'emotional', 'crisis'] as const;

interface PersonaProfilePanelProps {
  config: PersonalityConfig;
}

interface ProfileSectionProps {
  sectionId: string;
  title: string;
  children: ReactNode;
  open: boolean;
  onOpenChange: (
    sectionId: string,
    open: boolean,
    section: HTMLElement,
  ) => void;
}

function ProfileSection({
  sectionId,
  title,
  children,
  open,
  onOpenChange,
}: ProfileSectionProps): JSX.Element {
  const sectionRef = useRef<HTMLElement>(null);
  const shouldReduceMotion = useReducedMotion() ?? false;

  return (
    <section
      ref={sectionRef}
      data-testid={`persona-profile-section-${sectionId}`}
      data-state={open ? 'open' : 'closed'}
      className={cn(
        'scroll-mt-3 rounded-xl transition-[background-color,box-shadow] duration-200',
        open
          ? 'bg-card shadow-[inset_0_0_0_1px_hsl(var(--border)/0.55),0_14px_34px_-32px_hsl(var(--shadow-color)/0.3)]'
          : 'bg-transparent',
      )}
    >
      <button
        type="button"
        aria-expanded={open}
        className="group flex min-h-12 w-full items-center justify-between gap-4 rounded-lg px-4 py-3.5 text-left transition-colors duration-200 hover:bg-muted/45 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        onClick={() => {
          if (sectionRef.current) {
            onOpenChange(sectionId, !open, sectionRef.current);
          }
        }}
      >
        <span className="text-[0.9375rem] font-semibold text-foreground">{title}</span>
        <ChevronDown
          className={cn(
            'h-4 w-4 shrink-0 text-muted-foreground transition-transform duration-200',
            open && 'rotate-180',
          )}
          aria-hidden="true"
        />
      </button>
      {open ? (
        <motion.div
          initial={shouldReduceMotion ? false : { opacity: 0, y: -6 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{
            duration: shouldReduceMotion ? 0 : 0.22,
            ease: [0.22, 1, 0.36, 1],
          }}
          className="px-5 pb-8 pt-3"
        >
          {children}
        </motion.div>
      ) : null}
    </section>
  );
}

function TextField({ label, value }: { label: string; value?: string | null }): JSX.Element | null {
  if (!value?.trim()) return null;
  return (
    <div className="max-w-3xl">
      <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">{label}</div>
      <p className="mt-2 whitespace-pre-wrap text-[0.9375rem] leading-7 text-foreground/90">{value}</p>
    </div>
  );
}

function ListField({
  label,
  values,
  className,
}: {
  label: string;
  values?: string[];
  className?: string;
}): JSX.Element | null {
  const items = (values ?? []).map((value) => String(value).trim()).filter(Boolean);
  if (items.length === 0) return null;

  // Use a tag cloud when all items are short tokens; keep bullet list for full sentences.
  const compact =
    items.length > 1 && items.every((item) => item.length <= 14);

  return (
    <div className={className}>
      <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">{label}</div>
      {compact ? (
        <ul className="mt-3 flex flex-wrap gap-1.5">
          {items.map((item, index) => (
            <li
              key={`${item}-${index}`}
              className="rounded-full bg-primary/8 px-2.5 py-1 text-[13px] leading-5 text-foreground/85 shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.12)]"
            >
              {item}
            </li>
          ))}
        </ul>
      ) : (
        <ul className="mt-3 space-y-2.5 text-[0.9375rem] leading-7 text-foreground/90">
          {items.map((item, index) => (
            <li key={`${item}-${index}`} className="flex items-start gap-2.5">
              <span className="mt-[0.72rem] h-1 w-1 shrink-0 rounded-full bg-primary/65" aria-hidden="true" />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function RegisterPanel({
  name,
  register,
  behaviorLabel,
  examplesLabel,
}: {
  name: string;
  register: PersonaRegister;
  behaviorLabel: string;
  examplesLabel: string;
}): JSX.Element {
  return (
    <div className="py-5 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h4 className="text-sm font-semibold text-foreground">{name}</h4>
        {register.description ? (
          <span className="text-xs text-muted-foreground">{register.description}</span>
        ) : null}
      </div>
      <div className="mt-3 space-y-4">
        <TextField label={behaviorLabel} value={register.behavior} />
        <ListField label={examplesLabel} values={register.examples} />
      </div>
    </div>
  );
}

function SituationalShiftPanel({
  item,
  index,
  title,
  whenLabel,
  shiftLabel,
  seriousClampLabel,
}: {
  item: SituationalShift;
  index: number;
  title: string;
  whenLabel: string;
  shiftLabel: string;
  seriousClampLabel: string;
}): JSX.Element {
  return (
    <div className="py-5 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="text-sm font-semibold text-foreground">{title || String(index + 1)}</h4>
        {item.serious_clamp ? (
          <span className="rounded-full bg-muted px-2.5 py-0.5 text-[11px] font-medium text-muted-foreground">
            {seriousClampLabel}
          </span>
        ) : null}
      </div>
      <div className="mt-3 space-y-4">
        <TextField label={whenLabel} value={item.when} />
        <TextField label={shiftLabel} value={item.shift} />
      </div>
    </div>
  );
}

function ClosenessGrowthPanel({
  growth,
  familiarLabel,
  closeLabel,
  turningPointLabel,
}: {
  growth: ClosenessGrowth;
  familiarLabel: string;
  closeLabel: string;
  turningPointLabel: string;
}): JSX.Element {
  return (
    <div className="space-y-5">
      <TextField label={familiarLabel} value={growth.familiar} />
      <TextField label={closeLabel} value={growth.close} />
      <TextField label={turningPointLabel} value={growth.turning_point} />
    </div>
  );
}

export function PersonaProfilePanel({ config }: PersonaProfilePanelProps): JSX.Element {
  const { t } = useTranslation('onboarding');
  const shouldReduceMotion = useReducedMotion() ?? false;
  const [closenessRevealed, setClosenessRevealed] = useState(false);
  const [openSection, setOpenSection] = useState<string | null>('identity');
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const scrollFrameRef = useRef<number | null>(null);
  const identity = config.identity_core;
  const voice = config.idiolect;
  const registerKeys = config.registers
    ? REGISTER_KEYS.filter((key) => config.registers[key])
    : [];
  const situationalShifts = config.situational_shifts ?? [];
  const closenessGrowth = config.closeness_growth;
  const hasClosenessGrowth = Boolean(
    closenessGrowth?.familiar?.trim()
    || closenessGrowth?.close?.trim()
    || closenessGrowth?.turning_point?.trim(),
  );

  useEffect(
    () => () => {
      if (scrollFrameRef.current !== null) {
        window.cancelAnimationFrame(scrollFrameRef.current);
      }
    },
    [],
  );

  const handleSectionOpenChange = useCallback(
    (sectionId: string, open: boolean, section: HTMLElement) => {
      setOpenSection(open ? sectionId : null);
      if (!open) return;

      if (scrollFrameRef.current !== null) {
        window.cancelAnimationFrame(scrollFrameRef.current);
      }
      scrollFrameRef.current = window.requestAnimationFrame(() => {
        scrollFrameRef.current = window.requestAnimationFrame(() => {
          const container = scrollContainerRef.current;
          if (!container) return;
          const containerRect = container.getBoundingClientRect();
          const sectionRect = section.getBoundingClientRect();
          const top = Math.max(
            0,
            container.scrollTop + sectionRect.top - containerRect.top - 12,
          );
          if (typeof container.scrollTo === 'function') {
            container.scrollTo({
              top,
              behavior: shouldReduceMotion ? 'auto' : 'smooth',
            });
          } else {
            container.scrollTop = top;
          }
          scrollFrameRef.current = null;
        });
      });
    },
    [shouldReduceMotion],
  );

  if (isFreeform(config)) {
    return (
      <div data-testid="persona-profile-panel" className="min-h-0 flex-1 overflow-y-auto rounded-xl bg-muted/25 p-6">
        <h3 className="mb-3 text-sm font-medium text-muted-foreground">{t('personality.fields.freeformPrompt')}</h3>
        <p className="whitespace-pre-wrap wrap-anywhere leading-7">{identity.identity_statement}</p>
      </div>
    );
  }

  return (
    <div
      ref={scrollContainerRef}
      data-testid="persona-profile-panel"
      className="min-h-0 flex-1 overflow-y-auto rounded-xl bg-muted/25"
    >
      <div className="px-7 pb-6 pt-7 sm:px-8">
        <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">
          {t('personaPreview.profile.eyebrow')}
        </div>
        <h3 className="mt-2 font-editorial text-[1.75rem] font-bold tracking-tight text-foreground">{config.name}</h3>
        {config.description ? (
          <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">{config.description}</p>
        ) : null}
      </div>

      <div className="space-y-2 px-4 pb-8 sm:px-5">
        <ProfileSection
          sectionId="identity"
          title={t('personality.sections.identityCore')}
          open={openSection === 'identity'}
          onOpenChange={handleSectionOpenChange}
        >
          <div className="space-y-8">
            <TextField label={t('personality.fields.identityStatement')} value={identity?.identity_statement} />
            <div className="grid gap-x-10 gap-y-7 lg:grid-cols-2">
              <ListField label={t('personality.fields.valuesLoved')} values={identity?.values_loved} />
              <ListField label={t('personality.fields.valuesRejected')} values={identity?.values_rejected} />
              <ListField
                className="lg:col-span-2"
                label={t('personality.fields.attentionBiases')}
                values={identity?.attention_biases}
              />
            </div>
          </div>
        </ProfileSection>

        <ProfileSection
          sectionId="voice"
          title={t('personality.sections.idiolect')}
          open={openSection === 'voice'}
          onOpenChange={handleSectionOpenChange}
        >
          <div className="space-y-8">
            <TextField label={t('personality.fields.sentenceStyle')} value={voice?.sentence_style} />
            <div className="grid gap-x-10 gap-y-7 lg:grid-cols-2">
              <ListField label={t('personality.fields.vocabAvailable')} values={voice?.vocab_available} />
              <ListField label={t('personality.fields.vocabAvoided')} values={voice?.vocab_avoided} />
              <ListField
                className="lg:col-span-2"
                label={t('personality.fields.structuralQuirks')}
                values={voice?.structural_quirks}
              />
            </div>
          </div>
        </ProfileSection>

        {registerKeys.length > 0 ? (
          <ProfileSection
            sectionId="registers"
            title={t('personality.sections.registers')}
            open={openSection === 'registers'}
            onOpenChange={handleSectionOpenChange}
          >
            {registerKeys.map((key) => (
              <RegisterPanel
                key={key}
                name={t(`personality.registers.${key}`)}
                register={config.registers[key]}
                behaviorLabel={t('personality.fields.registerBehavior')}
                examplesLabel={t('personaPreview.profile.examples')}
              />
            ))}
          </ProfileSection>
        ) : null}

        {situationalShifts.length > 0 ? (
          <ProfileSection
            sectionId="situational-shifts"
            title={t('personality.sections.situationalShifts')}
            open={openSection === 'situational-shifts'}
            onOpenChange={handleSectionOpenChange}
          >
            {situationalShifts.map((item, index) => (
              <SituationalShiftPanel
                key={`${item.when}-${index}`}
                item={item}
                index={index}
                title={t('personality.fields.situationalShiftCard', { index: index + 1 })}
                whenLabel={t('personality.fields.shiftWhen')}
                shiftLabel={t('personality.fields.shiftBehavior')}
                seriousClampLabel={t('personality.fields.seriousClamp')}
              />
            ))}
          </ProfileSection>
        ) : null}

        {config.appearance_prompt ? (
          <ProfileSection
            sectionId="appearance"
            title={t('personality.sections.appearance')}
            open={openSection === 'appearance'}
            onOpenChange={handleSectionOpenChange}
          >
            <TextField
              label={t('personality.fields.appearancePrompt')}
              value={config.appearance_prompt}
            />
          </ProfileSection>
        ) : null}

        {hasClosenessGrowth && closenessGrowth ? (
          <ProfileSection
            sectionId="closeness"
            title={t('personality.sections.closenessGrowth')}
            open={openSection === 'closeness'}
            onOpenChange={handleSectionOpenChange}
          >
            {closenessRevealed ? (
              <ClosenessGrowthPanel
                growth={closenessGrowth}
                familiarLabel={t('personality.fields.closenessFamiliar')}
                closeLabel={t('personality.fields.closenessClose')}
                turningPointLabel={t('personality.fields.closenessTurningPoint')}
              />
            ) : (
              <div className="flex flex-col items-start gap-3 rounded-lg bg-muted/35 p-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-3">
                  <Eye className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                    {t('personality.actions.viewClosenessConfirm')}
                  </p>
                </div>
                <button
                  type="button"
                  data-testid="persona-profile-reveal-closeness"
                  className="shrink-0 rounded-md border border-border bg-background px-3 py-2 text-sm font-medium text-foreground transition-colors hover:bg-muted"
                  onClick={() => setClosenessRevealed(true)}
                >
                  {t('personality.actions.viewClosenessReveal')}
                </button>
              </div>
            )}
          </ProfileSection>
        ) : null}
      </div>
    </div>
  );
}
