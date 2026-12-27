import { useTranslation } from 'react-i18next';
import { personaExpressionSchema, type PersonaExpressionLevel } from '@/api/modules/personas';
import { Textarea } from '@/components/ui/textarea';
import { MUTED_FIELD_CLASS } from '@/components/ui/formStyles';
import { cn } from '@/lib/utils';
import { validReferenceAliases, type EditablePersonaReference } from './personaCreationModel';

export function PersonaReferenceAliases({ value, onChange, disabled }: {
  value: EditablePersonaReference;
  onChange: (value: EditablePersonaReference) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation('onboarding');
  const hasAliases = Boolean(value.aliasesText || value.workAliasesText);
  return (
    <details className="sm:col-span-2 text-xs text-muted-foreground" open={hasAliases || undefined}>
      <summary className="cursor-pointer font-medium">{t('personaPreview.reference.aliasesHint')}</summary>
      <div className="mt-2 grid gap-3 sm:grid-cols-2">
        <label>
          {t('personaPreview.reference.aliases')}
          <Textarea
            data-testid="persona-reference-aliases"
            value={value.aliasesText ?? ''}
            onChange={(event) => onChange({ ...value, aliasesText: event.target.value })}
            disabled={disabled}
            rows={2}
            className={cn('mt-1.5 min-h-0 leading-5', MUTED_FIELD_CLASS)}
          />
        </label>
        {(value.workTitle.trim() || value.workAliasesText) && (
          <label>
            {t('personaPreview.reference.workAliases')}
            <Textarea
              data-testid="persona-reference-work-aliases"
              value={value.workAliasesText ?? ''}
              onChange={(event) => onChange({ ...value, workAliasesText: event.target.value })}
              disabled={disabled}
              rows={2}
              className={cn('mt-1.5 min-h-0 leading-5', MUTED_FIELD_CLASS)}
            />
          </label>
        )}
      </div>
      {!validReferenceAliases(value) && (
        <p role="alert" className="mt-1 text-destructive">{t('personaPreview.reference.aliasesInvalid')}</p>
      )}
    </details>
  );
}

export interface PersonaReferenceStyleProps {
  expressionLevel: PersonaExpressionLevel;
  onExpressionLevelChange: (value: PersonaExpressionLevel) => void;
  referenceFocus: string;
  onReferenceFocusChange: (value: string) => void;
  disabled: boolean;
}

export function PersonaReferenceFocus({
  referenceFocus, onReferenceFocusChange, disabled,
}: Pick<PersonaReferenceStyleProps, 'referenceFocus' | 'onReferenceFocusChange' | 'disabled'>) {
  const { t } = useTranslation('onboarding');
  return (
    <label className="block text-sm font-semibold text-foreground">
      {t('personaPreview.reference.focus')}
      <Textarea
        data-testid="persona-reference-focus"
        maxLength={500}
        rows={2}
        disabled={disabled}
        value={referenceFocus}
        onChange={(event) => onReferenceFocusChange(event.target.value)}
        placeholder={t('personaPreview.reference.focusPlaceholder')}
        className={cn('mt-1.5 min-h-0 font-normal leading-6', MUTED_FIELD_CLASS)}
      />
      <span className="mt-1 block text-xs font-normal leading-5 text-muted-foreground">{t('personaPreview.reference.focusHint')}</span>
    </label>
  );
}

export function PersonaReferenceExpression({
  expressionLevel, onExpressionLevelChange, disabled,
}: Pick<PersonaReferenceStyleProps, 'expressionLevel' | 'onExpressionLevelChange' | 'disabled'>) {
  const { t } = useTranslation('onboarding');
  return (
    <fieldset disabled={disabled} className="sm:col-span-2">
      <legend className="text-sm font-semibold text-foreground">{t('personaPreview.reference.expressionTitle')}</legend>
      <div className="mt-2 grid grid-cols-3 gap-1 rounded-lg bg-muted/60 p-1">
        {personaExpressionSchema.options.map((level) => (
          <button
            key={level}
            type="button"
            data-testid={`persona-reference-expression-${level}`}
            aria-pressed={expressionLevel === level}
            className={cn('rounded-md px-2 py-1.5 text-xs font-medium transition-colors',
              expressionLevel === level ? 'bg-background text-foreground shadow-xs' : 'text-muted-foreground hover:bg-background/70')}
            onClick={() => onExpressionLevelChange(level)}
          >
            {t(`personaPreview.reference.expression.${level}`)}
          </button>
        ))}
      </div>
      <p className="mt-1.5 text-xs leading-5 text-muted-foreground">
        {t(`personaPreview.reference.expressionHint.${expressionLevel}`)}
      </p>
    </fieldset>
  );
}
