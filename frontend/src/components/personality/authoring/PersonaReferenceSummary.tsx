import { ExternalLink, RefreshCw } from "lucide-react";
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
    <div className="space-y-2">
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
      <details
        data-testid="persona-reference-sources"
        className="rounded-lg border border-border/45 bg-background/60 px-3 py-2"
      >
        <summary className="cursor-pointer list-none text-xs text-muted-foreground">
          {draft.referenceDossier?.grounding_status === "verified"
            ? t("personaPreview.reference.sourcesVerified", { count: draft.referenceDossier.sources.length })
            : draft.referenceDossier?.grounding_status === "unavailable"
              ? t("personaPreview.reference.sourcesUnavailable")
              : draft.referenceDossier?.grounding_status === "insufficient"
                ? t("personaPreview.reference.sourcesInsufficient")
                : t("personaPreview.reference.sourcesUnverified")}
        </summary>
        <div className="mt-2 space-y-2 border-t border-border/40 pt-2">
          {draft.referenceDossier?.sources.map(
            (source) => (
              <a
                key={source.source_id}
                href={source.url}
                target="_blank"
                rel="noreferrer"
                className="flex items-start justify-between gap-3 rounded-md px-2 py-1.5 text-xs hover:bg-muted/55"
              >
                <span className="min-w-0">
                  <span className="block truncate font-medium text-foreground">
                    {source.title || source.domain}
                  </span>
                  <span className="block truncate text-muted-foreground">
                    {source.domain}
                  </span>
                </span>
                <ExternalLink
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground"
                  aria-hidden="true"
                />
              </a>
            ),
          )}
          {draft.referenceDossier?.warning ? (
            <p className="px-2 text-xs leading-5 text-muted-foreground">
              {draft.referenceDossier.warning}
            </p>
          ) : null}
          {draft.intent.research.preference !== "disabled" && (
            <button
              type="button"
              data-testid="persona-reference-refresh"
              onClick={() => onEdit(true)}
              className="flex items-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium text-primary hover:bg-primary/10"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              {t("personaPreview.reference.refreshSources")}
            </button>
          )}
        </div>
      </details>
    </div>
  );
}
