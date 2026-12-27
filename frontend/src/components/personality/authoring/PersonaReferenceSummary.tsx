import { PersonaReferenceSources } from "./PersonaReferenceSources";
import { useTranslation } from "react-i18next";
import { referenceSummary, type CustomPersonaDraft } from "./personaCreationModel";

export function PersonaReferenceSummary({ draft, onEdit }: {
  draft: Pick<CustomPersonaDraft, "intent" | "referenceDossier">;
  onEdit: (refresh: boolean) => void;
}) {
  const { t } = useTranslation("onboarding");
  if (!draft.intent?.reference) {
    return (
      <button type="button" data-testid="persona-reference-manual" onClick={() => onEdit(false)}
        className="self-start text-xs font-medium text-primary hover:underline">
        {t("personaPreview.reference.manualSource")}
      </button>
    );
  }
  return (
    <div className="max-h-[50vh] space-y-2 overflow-y-auto">
      <div
        data-testid="persona-reference-summary"
        className="flex items-center justify-between gap-3 rounded-lg border border-border/55 bg-muted/25 px-3 py-2"
      >
        <div className="min-w-0">
          <div className="text-xs text-muted-foreground">
            {t("personaPreview.reference.currentReference")}
          </div>
          <div className="truncate text-sm font-medium text-foreground">
            {referenceSummary(draft.intent)}
          </div>
        </div>
        <button
          type="button"
          data-testid="persona-reference-edit"
          onClick={() => onEdit(false)}
          className="shrink-0 rounded-md px-2.5 py-1.5 text-xs font-medium text-primary transition-colors hover:bg-primary/10"
        >
          {t("personaPreview.reference.edit")}
        </button>
      </div>
      {draft.intent.reference_focus && (
        <p className="break-words text-xs leading-5 text-muted-foreground">
          {t("personaPreview.reference.yourFocus")} · {draft.intent.reference_focus}
        </p>
      )}
      <PersonaReferenceSources
        dossier={draft.referenceDossier}
        descriptionOnly={draft.intent.description_only || draft.intent.source_kind === "private_person_reference"}
        onRefresh={draft.intent.research.preference === "disabled" ? undefined : () => onEdit(true)}
      />
    </div>
  );
}
