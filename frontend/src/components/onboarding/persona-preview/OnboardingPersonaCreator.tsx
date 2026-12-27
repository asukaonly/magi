import { useId } from "react";
import { useTranslation } from "react-i18next";
import { PersonaCreationPanel } from "@/components/personality/authoring/PersonaCreationPanel";
import { FREEFORM_LIMIT } from "@/components/personality/authoring/freeform";
import type { PersonaGenerationController } from "@/components/personality/authoring/usePersonaGenerationController";
import { Button } from "@/components/ui/button";
import { MUTED_FIELD_CLASS } from "@/components/ui/formStyles";
import { Input } from "@/components/ui/input";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

interface OnboardingPersonaCreatorProps {
  controller: PersonaGenerationController;
  shouldReduceMotion: boolean;
  onCancel: () => void;
  onApplyFreeform: () => void;
}

export function OnboardingPersonaCreator({
  controller,
  shouldReduceMotion,
  onCancel,
  onApplyFreeform,
}: OnboardingPersonaCreatorProps) {
  const { t } = useTranslation("onboarding");
  const hintId = useId();
  const { creationDraft, updateFreeform, generating, enablingCompatibility } = controller;
  const freeform = creationDraft?.freeform ?? { active: false, name: "", text: "" };
  const length = Array.from(freeform.text).length;
  const tooLong = length > FREEFORM_LIMIT;
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4">
      {!creationDraft?.editingPersonaSlug && (
        <SegmentedControl
          className="self-start"
          label={t("personaPreview.creationMethod.label")}
          value={freeform.active ? "freeform" : "generate"}
          options={[
            { value: "generate", label: t("personaPreview.creationMethod.generate") },
            { value: "freeform", label: t("personaPreview.creationMethod.freeform") },
          ]}
          disabled={generating || enablingCompatibility}
          onChange={(value) => updateFreeform({ ...freeform, active: value === "freeform" })}
        />
      )}
      {freeform.active ? (
        <>
          <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-1">
            <label className="space-y-2 text-sm font-medium">
              {t("personality.fields.name")}
              <Input
                value={freeform.name}
                onChange={(event) => updateFreeform({ ...freeform, name: event.target.value })}
                className={MUTED_FIELD_CLASS}
              />
            </label>
            <label className="flex flex-1 flex-col gap-2 text-sm font-medium">
              {t("personality.fields.freeformPrompt")}
              <Textarea
                rows={6}
                value={freeform.text}
                aria-invalid={tooLong}
                aria-describedby={hintId}
                placeholder={t("personaPreview.freeform.placeholder")}
                onChange={(event) => updateFreeform({ ...freeform, text: event.target.value })}
                className={cn("min-h-32 flex-1 resize-none rounded-lg px-4 py-3 text-base font-normal leading-7", MUTED_FIELD_CLASS)}
              />
            </label>
            <div className="flex items-start justify-between gap-3 text-xs leading-5 text-muted-foreground">
              <div id={hintId}>
                {tooLong ? (
                  <p role="alert" className="text-destructive">{t("personality.validationIssues.freeformLength")}</p>
                ) : null}
                {t("personaPreview.freeform.hint")}
              </div>
              <span className="shrink-0 tabular-nums">{length} / {FREEFORM_LIMIT}</span>
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button type="button" variant="ghost" onClick={onCancel}>{t("personaPreview.cancelCreate")}</Button>
            <Button type="button" onClick={onApplyFreeform} disabled={tooLong || !freeform.name.trim() || !freeform.text.trim()}>
              {t("personaPreview.freeform.apply")}
            </Button>
          </div>
        </>
      ) : (
        <PersonaCreationPanel controller={controller} shouldReduceMotion={shouldReduceMotion} onCancel={onCancel} />
      )}
    </div>
  );
}
