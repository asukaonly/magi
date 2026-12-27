import { Textarea } from '@/components/ui/textarea';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { useEffect, useMemo, useRef, useState } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { ChevronDown } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import {
  MUTED_FIELD_CLASS,
  SELECTED_SURFACE_CLASS,
} from '@/components/ui/formStyles';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import type {
  PersonaFidelityLevel,
  PersonaIntentResolution,
  PersonaResearchPreference,
  PersonaReferenceCandidate,
  PersonaReferenceKind,
} from '@/api/modules/personas';

import { candidateToEditableReference, type EditablePersonaReference } from './personaCreationModel';

import { PersonaReferenceAliases, PersonaReferenceStyle, type PersonaReferenceStyleProps } from './PersonaReferenceChoices';

interface PersonaReferenceEditorProps extends PersonaReferenceStyleProps {
  resolution: PersonaIntentResolution;
  value: EditablePersonaReference;
  confirmed: boolean;
  fidelityLevel: PersonaFidelityLevel;
  constraintsText: string;
  researchPreference: PersonaResearchPreference;
  descriptionOnly: boolean;
  referenceUrlsText: string;
  referenceUrlsValid: boolean;
  disabled: boolean;
  onChange: (value: EditablePersonaReference) => void;
  onFidelityLevelChange: (level: PersonaFidelityLevel) => void;
  onConstraintsTextChange: (value: string) => void;
  onResearchPreferenceChange: (preference: PersonaResearchPreference) => void;
  onReferenceUrlsTextChange: (value: string) => void;
}

interface ModeOption {
  value: PersonaFidelityLevel;
  titleKey: string;
  descriptionKey: string;
  recommended?: boolean;
}

const MODE_OPTIONS: Record<PersonaReferenceKind, ModeOption[]> = {
  fictional_reference: [
    {
      value: 'traits',
      titleKey: 'personaPreview.reference.modes.fictionalInspired.title',
      descriptionKey: 'personaPreview.reference.modes.fictionalInspired.description',
    },
    {
      value: 'natural',
      titleKey: 'personaPreview.reference.modes.fictionalNatural.title',
      descriptionKey: 'personaPreview.reference.modes.fictionalNatural.description',
      recommended: true,
    },
    {
      value: 'faithful',
      titleKey: 'personaPreview.reference.modes.fictionalImmersive.title',
      descriptionKey: 'personaPreview.reference.modes.fictionalImmersive.description',
    },
  ],
  public_person_reference: [
    {
      value: 'traits',
      titleKey: 'personaPreview.reference.modes.publicTraits.title',
      descriptionKey: 'personaPreview.reference.modes.publicTraits.description',
      recommended: true,
    },
    {
      value: 'natural',
      titleKey: 'personaPreview.reference.modes.publicExpression.title',
      descriptionKey: 'personaPreview.reference.modes.publicExpression.description',
    },
    {
      value: 'faithful',
      titleKey: 'personaPreview.reference.modes.publicImage.title',
      descriptionKey: 'personaPreview.reference.modes.publicImage.description',
    },
  ],
  private_person_reference: [
    {
      value: 'traits',
      titleKey: 'personaPreview.reference.modes.privateTraits.title',
      descriptionKey: 'personaPreview.reference.modes.privateTraits.description',
      recommended: true,
    },
  ],
};

function candidateLabel(candidate: PersonaReferenceCandidate): string {
  return [
    candidate.name,
    candidate.work_title ? `《${candidate.work_title}》` : '',
    candidate.version || '',
    ...(candidate.aliases ?? []),
    ...(candidate.work_aliases ?? []),
  ].filter(Boolean).join(' · ');
}

export function PersonaReferenceEditor({
  resolution,
  value,
  confirmed,
  fidelityLevel,
  constraintsText,
  researchPreference,
  descriptionOnly,
  referenceUrlsText,
  referenceUrlsValid,
  disabled,
  onChange,
  onFidelityLevelChange,
  onConstraintsTextChange,
  onResearchPreferenceChange,
  onReferenceUrlsTextChange,
  ...style
}: PersonaReferenceEditorProps): JSX.Element {
  const { t } = useTranslation('onboarding');
  const shouldReduceMotion = useReducedMotion() ?? false;
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const advancedSectionRef = useRef<HTMLDivElement | null>(null);
  const options = useMemo(
    () => value.sourceKind === 'original' ? [] : MODE_OPTIONS[value.sourceKind],
    [value.sourceKind],
  );
  // Filling a missing version refines the chosen work. Never infer a different choice from typed text.
  const selectedCandidate = confirmed && resolution.candidates.find(
    (candidate) =>
      value.candidateId === candidate.candidate_id &&
      value.sourceKind === candidate.source_kind &&
      value.name === candidate.name &&
      value.workTitle === (candidate.work_title || '') &&
      (!candidate.version || value.version === candidate.version) &&
      (!candidate.context || value.context === candidate.context),
  );
  const showCandidates = resolution.candidates.length > 1 ||
    (resolution.candidates.length === 1 && !confirmed);
  const otherSelected = confirmed && !selectedCandidate;
  // A hand-edited identity must never inherit search terms from a prior subject.
  const changeIdentity = (patch: Partial<EditablePersonaReference>) => {
    onChange({ ...value, aliasesText: undefined, workAliasesText: undefined, ...patch });
  };

  useEffect(() => {
    if (!advancedOpen) return;
    const frame = window.requestAnimationFrame(() => {
      advancedSectionRef.current?.scrollIntoView?.({
        behavior: shouldReduceMotion ? 'auto' : 'smooth',
        block: 'nearest',
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [advancedOpen, shouldReduceMotion]);

  return (
    <div
      data-testid="persona-reference-editor"
      className="mt-5 space-y-5"
    >
      <div className="max-w-2xl">
        <h4 className="text-base font-semibold tracking-[-0.01em] text-foreground">
          {resolution.status === 'ambiguous'
            ? t('personaPreview.reference.ambiguousTitle')
            : resolution.status === 'unknown'
              ? t('personaPreview.reference.unknownTitle')
              : t('personaPreview.reference.reviewTitle')}
        </h4>
        <p className="mt-1.5 text-sm leading-6 text-muted-foreground">
          {t('personaPreview.reference.reviewHint')}
        </p>
      </div>

      {showCandidates && (
        <motion.div
          layout
          className="grid gap-2 sm:grid-cols-2"
          role="radiogroup"
          aria-label={t('personaPreview.reference.candidatesLabel')}
        >
          {resolution.candidates.map((candidate) => {
            const selected = selectedCandidate === candidate;
            return (
              <button
                key={candidate.candidate_id}
                type="button"
                data-testid={`persona-reference-candidate-${candidate.candidate_id}`}
                role="radio"
                aria-checked={selected}
                disabled={disabled}
                onClick={() => {
                  const next = candidateToEditableReference(candidate);
                  onChange(next);
                }}
                className={cn(
                  'group relative flex min-w-0 items-center gap-3 overflow-hidden rounded-lg px-3 py-3 text-left text-sm transition-colors duration-200 motion-reduce:transition-none',
                  selected
                    ? 'text-foreground'
                    : 'text-muted-foreground hover:bg-muted/55 hover:text-foreground',
                )}
              >
                {selected ? (
                  <motion.span
                    aria-hidden="true"
                    layoutId={shouldReduceMotion ? undefined : 'persona-reference-candidate-selection'}
                    className={cn('absolute inset-0 rounded-lg', SELECTED_SURFACE_CLASS)}
                    transition={{ duration: shouldReduceMotion ? 0 : 0.2, ease: [0.22, 1, 0.36, 1] }}
                  />
                ) : null}
                <span
                  aria-hidden="true"
                  className={cn(
                    'relative flex h-4 w-4 shrink-0 items-center justify-center rounded-full ring-1 transition-colors duration-200',
                    selected
                      ? 'bg-primary ring-primary'
                      : 'ring-border group-hover:ring-foreground/25',
                  )}
                >
                  <span
                    className={cn(
                      'h-1.5 w-1.5 rounded-full bg-primary-foreground transition-opacity',
                      selected ? 'opacity-100' : 'opacity-0',
                    )}
                  />
                </span>
                <span className="relative min-w-0 break-words">
                  <span className="font-semibold">{candidateLabel(candidate)}</span>
                  <span className="mt-1 block text-xs leading-5 text-muted-foreground">
                    {t(candidate.source_kind === 'fictional_reference' ? 'personaPreview.reference.sourceKinds.fictional'
                      : candidate.source_kind === 'public_person_reference' ? 'personaPreview.reference.sourceKinds.publicPerson'
                      : 'personaPreview.reference.sourceKinds.privatePerson')}
                    {candidate.context && <span className="block">{candidate.context}</span>}
                  </span>
                </span>
              </button>
            );
          })}
          <button
            type="button"
            data-testid="persona-reference-other"
            role="radio"
            aria-checked={otherSelected}
            disabled={disabled}
            onClick={() => {
              onChange({
                sourceKind: 'fictional_reference',
                name: '',
                workTitle: '',
                version: '',
                context: '',
              });
            }}
            className={cn(
              'group relative flex items-center gap-3 overflow-hidden rounded-lg px-3 py-3 text-left text-sm transition-colors duration-200 motion-reduce:transition-none',
              otherSelected
                ? 'text-foreground'
                : 'text-muted-foreground hover:bg-muted/55 hover:text-foreground',
            )}
          >
            {otherSelected ? (
              <motion.span
                aria-hidden="true"
                layoutId={shouldReduceMotion ? undefined : 'persona-reference-candidate-selection'}
                className={cn('absolute inset-0 rounded-lg', SELECTED_SURFACE_CLASS)}
                transition={{ duration: shouldReduceMotion ? 0 : 0.2, ease: [0.22, 1, 0.36, 1] }}
              />
            ) : null}
            <span
              aria-hidden="true"
              className={cn(
                'relative flex h-4 w-4 shrink-0 items-center justify-center rounded-full ring-1 transition-colors duration-200',
                otherSelected
                  ? 'bg-primary ring-primary'
                  : 'ring-border group-hover:ring-foreground/25',
              )}
            >
              <span
                className={cn(
                  'h-1.5 w-1.5 rounded-full bg-primary-foreground transition-opacity',
                  otherSelected ? 'opacity-100' : 'opacity-0',
                )}
              />
            </span>
            <span className="relative font-semibold">{t('personaPreview.reference.other')}</span>
          </button>
        </motion.div>
      )}

      <motion.section layout className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="text-xs font-medium text-muted-foreground">
            <span>{t('personaPreview.reference.sourceKind')}</span>
            <Select
              value={value.sourceKind}
              disabled={disabled}
              onValueChange={(nextValue) => {
                const sourceKind = nextValue as EditablePersonaReference['sourceKind'];
                const keepsFictionalFields =
                  sourceKind === 'fictional_reference' &&
                  value.sourceKind === 'fictional_reference';
                onChange({
                  sourceKind,
                  name: sourceKind === 'original' || value.sourceKind === 'private_person_reference' ? '' : value.name,
                  context: '',
                  workTitle: keepsFictionalFields ? value.workTitle : '',
                  version: keepsFictionalFields ? value.version : '',
                });
              }}
            >
              <SelectTrigger
                data-testid="persona-reference-source-kind"
                aria-label={t('personaPreview.reference.sourceKind')}
                className={cn('mt-1.5', MUTED_FIELD_CLASS)}
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="original">
                  {t('personaPreview.reference.sourceKinds.original')}
                </SelectItem>
                <SelectItem value="fictional_reference">
                  {t('personaPreview.reference.sourceKinds.fictional')}
                </SelectItem>
                <SelectItem value="public_person_reference">
                  {t('personaPreview.reference.sourceKinds.publicPerson')}
                </SelectItem>
                <SelectItem value="private_person_reference">
                  {t('personaPreview.reference.sourceKinds.privatePerson')}
                </SelectItem>
              </SelectContent>
            </Select>
          </div>

          {value.sourceKind !== 'original' && (
            <label className="text-xs font-medium text-muted-foreground">
              {t('personaPreview.reference.name')}
              <Input
                data-testid="persona-reference-name"
                maxLength={160}
                value={value.name}
                disabled={disabled}
                onChange={(event) => changeIdentity({ name: event.target.value })}
                className={cn('mt-1.5', MUTED_FIELD_CLASS)}
              />
            </label>
          )}

          {(value.sourceKind === 'fictional_reference' || value.sourceKind === 'public_person_reference') && (
            <label className="text-xs font-medium text-muted-foreground">
              {t(value.sourceKind === 'public_person_reference' ? 'personaPreview.reference.publicWork' : 'personaPreview.reference.workTitle')}
              <Input
                data-testid="persona-reference-work"
                maxLength={240}
                value={value.workTitle}
                disabled={disabled}
                onChange={(event) => changeIdentity({ workTitle: event.target.value })}
                className={cn('mt-1.5', MUTED_FIELD_CLASS)}
              />
            </label>
          )}

          {(value.sourceKind === 'fictional_reference' || value.sourceKind === 'public_person_reference') && (
            <>
              <label className="text-xs font-medium text-muted-foreground">
                {t('personaPreview.reference.version')}
                <Input
                  data-testid="persona-reference-version"
                  value={value.version}
                  maxLength={240}
                  disabled={disabled}
                  onChange={(event) => onChange({ ...value, version: event.target.value })}
                  placeholder={t(value.sourceKind === 'public_person_reference'
                    ? 'personaPreview.reference.periodPlaceholder' : 'personaPreview.reference.versionPlaceholder')}
                  className={cn('mt-1.5', MUTED_FIELD_CLASS)}
                />
              </label>
              <label className="text-xs font-medium text-muted-foreground sm:col-span-2">
                {t('personaPreview.reference.context')}
                <Textarea
                  data-testid="persona-reference-context"
                  value={value.context}
                  maxLength={1000}
                  disabled={disabled}
                  rows={2}
                  onChange={(event) => onChange({ ...value, context: event.target.value })}
                  placeholder={t('personaPreview.reference.contextPlaceholder')}
                  className={cn('mt-1.5 min-h-0 resize-none leading-6', MUTED_FIELD_CLASS)}
                />
              </label>
              <PersonaReferenceAliases disabled={disabled} value={value} onChange={onChange} />
            </>
          )}

          {value.sourceKind === 'private_person_reference' && (
            <label className="block text-xs font-medium text-muted-foreground sm:col-span-2">
              {t('personaPreview.reference.privateDetails')}
              <Textarea
                data-testid="persona-reference-context"
                maxLength={1000}
                value={value.context}
                disabled={disabled}
                rows={2}
                onChange={(event) => onChange({ ...value, context: event.target.value })}
                placeholder={t('personaPreview.reference.privateDetailsPlaceholder')}
                className={cn('mt-1.5 min-h-0 resize-none leading-6', MUTED_FIELD_CLASS)}
              />
            </label>
          )}
        </div>
        {value.sourceKind === 'private_person_reference' && (
          <p className="text-xs leading-5 text-muted-foreground">{t('personaPreview.reference.privateHint')}</p>
        )}
      </motion.section>

      {value.sourceKind !== 'original' && options.length > 0 && (
        <fieldset>
          <legend className="text-sm font-semibold text-foreground">
            {t('personaPreview.reference.modeTitle')}
          </legend>
          <div className="mt-2 space-y-2" role="radiogroup">
            {options.map((option) => {
              const selected = fidelityLevel === option.value;
              return (
                <button
                  key={option.value}
                  type="button"
                  role="radio"
                  data-testid={`persona-reference-fidelity-${option.value}`}
                  aria-checked={selected}
                  disabled={disabled}
                  onClick={() => onFidelityLevelChange(option.value)}
                  className={cn(
                    'group relative flex w-full items-start gap-3 overflow-hidden rounded-lg px-3 py-3 text-left transition-colors duration-200 hover:bg-muted/55 motion-reduce:transition-none',
                    selected && 'text-foreground',
                  )}
                >
                  {selected ? (
                    <motion.span
                      aria-hidden="true"
                      layoutId={shouldReduceMotion ? undefined : 'persona-reference-mode-selection'}
                      className={cn('absolute inset-0 rounded-lg', SELECTED_SURFACE_CLASS)}
                      transition={{ duration: shouldReduceMotion ? 0 : 0.2, ease: [0.22, 1, 0.36, 1] }}
                    />
                  ) : null}
                  <span
                    aria-hidden="true"
                    className={cn(
                      'relative mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full ring-1 transition-colors duration-200',
                      selected
                        ? 'bg-primary ring-primary'
                        : 'ring-border group-hover:ring-foreground/25',
                    )}
                  >
                    <span
                      className={cn(
                        'h-1.5 w-1.5 rounded-full bg-primary-foreground transition-opacity',
                        selected ? 'opacity-100' : 'opacity-0',
                      )}
                    />
                  </span>
                  <span className="relative min-w-0">
                    <span className="flex flex-wrap items-baseline gap-x-2 text-sm font-semibold text-foreground">
                      {t(option.titleKey)}
                      {option.recommended && (
                        <span className="text-[11px] font-normal text-primary/80">
                          · {t('personaPreview.reference.recommended')}
                        </span>
                      )}
                    </span>
                    <span className="mt-0.5 block text-xs leading-5 text-muted-foreground">
                      {t(option.descriptionKey)}
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        </fieldset>
      )}

      {value.sourceKind !== 'original' && (
        <PersonaReferenceStyle {...style} disabled={disabled} />
      )}

      {value.sourceKind !== 'original' && value.sourceKind !== 'private_person_reference' && (
        <div>
          <label className="flex w-full cursor-pointer items-center justify-between gap-4 rounded-lg border border-border/55 bg-muted/25 px-3 py-2.5">
            <span>
              <span className="block text-xs font-semibold text-foreground">
                {t('personaPreview.reference.webResearch')}
              </span>
              <span className="mt-0.5 block text-xs leading-5 text-muted-foreground">
                {t(descriptionOnly ? 'personaPreview.reference.descriptionOnlyHint'
                  : researchPreference === 'disabled' ? 'personaPreview.reference.disabledHint' : 'personaPreview.reference.webResearchHint')}
              </span>
            </span>
            <Switch
              data-testid="persona-reference-research-toggle"
              aria-label={t('personaPreview.reference.webResearch')}
              checked={researchPreference !== 'disabled'}
              disabled={disabled}
              onCheckedChange={(enabled) => onResearchPreferenceChange(enabled ? 'auto' : 'disabled')}
            />
          </label>
          {fidelityLevel === 'faithful' && researchPreference === 'disabled' && (
            <p role="alert" className="mt-2 text-sm text-destructive">
              {t('personaPreview.reference.faithfulResearchRequired')}
            </p>
          )}
        </div>
      )}

      <div ref={advancedSectionRef} className="scroll-mt-6">
        <button
          type="button"
          data-testid="persona-reference-advanced-toggle"
          aria-expanded={advancedOpen}
          onClick={() => setAdvancedOpen((open) => !open)}
          className="group flex items-center gap-2 rounded-md py-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        >
          {t('personaPreview.reference.moreSettings')}
          <ChevronDown
            aria-hidden="true"
            className={cn(
              'h-4 w-4 transition-transform duration-200 motion-reduce:transition-none',
              advancedOpen && 'rotate-180',
            )}
          />
        </button>
        <div
          aria-hidden={!advancedOpen}
          className={cn(
            'grid transition-[grid-template-rows,opacity] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
            advancedOpen
              ? 'grid-rows-[1fr] opacity-100'
              : 'pointer-events-none grid-rows-[0fr] opacity-0',
          )}
        >
          <div className="min-h-0 overflow-hidden">
            <div className="grid gap-3 pt-3 sm:grid-cols-2">
              {value.sourceKind !== 'original' &&
                value.sourceKind !== 'private_person_reference' && (
                  <div className="sm:col-span-2">
                    {researchPreference !== 'disabled' && (
                      <label className="mt-3 block text-xs font-medium text-muted-foreground">
                        {t('personaPreview.reference.referenceUrls')}
                        <Textarea
                          data-testid="persona-reference-urls"
                          value={referenceUrlsText}
                          disabled={disabled || !advancedOpen}
                          rows={2}
                          onChange={(event) => onReferenceUrlsTextChange(event.target.value)}
                          placeholder={t('personaPreview.reference.referenceUrlsPlaceholder')}
                          className={cn('mt-1.5 min-h-0 resize-none leading-6', MUTED_FIELD_CLASS)}
                        />
                        {!referenceUrlsValid && (
                          <span
                            data-testid="persona-reference-urls-error"
                            className="mt-1 block text-xs font-normal text-destructive"
                            role="alert"
                          >
                            {t('personaPreview.reference.referenceUrlsInvalid')}
                          </span>
                        )}
                      </label>
                    )}
                  </div>
                )}

              <label className="block text-xs font-medium text-muted-foreground sm:col-span-2">
                {t('personaPreview.reference.constraints')}
                <Textarea
                  data-testid="persona-reference-constraints"
                  value={constraintsText}
                  disabled={disabled || !advancedOpen}
                  rows={2}
                  onChange={(event) => onConstraintsTextChange(event.target.value)}
                  placeholder={t('personaPreview.reference.constraintsPlaceholder')}
                  className={cn('mt-1.5 min-h-0 resize-none leading-6', MUTED_FIELD_CLASS)}
                />
              </label>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
