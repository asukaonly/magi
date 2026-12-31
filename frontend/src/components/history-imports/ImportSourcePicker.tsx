import {
  AlertCircle,
  BookOpenText,
  CalendarRange,
  ExternalLink,
  FileArchive,
  FileText,
  FolderOpen,
  Loader2,
  MessagesSquare,
  NotebookPen,
  RotateCcw,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { PluginIcon } from "@/components/plugins/PluginIcon";
import { Button } from "@/components/ui/button";
import { getRuntimeConfig } from "@/runtime/config";
import { localizedPluginText } from "@/utils/plugin-display-groups";
import { ImportMonthRange } from "./ImportMonthRange";
import type { HistoryImportSessionModel } from "./useHistoryImportSession";

type SourcePickerProps = HistoryImportSessionModel["picker"] & { translatedError: string | null };

export function ImportSourcePicker({
  importers, installCandidates, importersLoading, importersError, loadPlatformOptions,
  installPlatformImporter, previewTarget, chooseFiles, chooseFolder, choosePlatformExport,
  openExportHelp, translatedError, action, restoreFailed, retryRestore,
}: SourcePickerProps): JSX.Element {
  const { t, i18n } = useTranslation("onboarding");
  const { mode, apiBaseUrl } = getRuntimeConfig();
  const [rangeTarget, setRangeTarget] = useState<string | null>(null);
  const importerCount = new Map<string, number>();
  for (const { connection_id } of importers) {
    importerCount.set(connection_id, (importerCount.get(connection_id) ?? 0) + 1);
  }
  return (
    <div className="space-y-5" data-testid="history-import-empty">
      <p className="text-sm leading-6 text-muted-foreground wrap-anywhere">
        {mode === "remote"
          ? t("firstContext.history.remotePreview", { host: new URL(apiBaseUrl).origin })
          : t("firstContext.history.localPreview")}
      </p>
      <section className="overflow-hidden rounded-2xl border border-border/60 bg-card">
        <div className="flex flex-col gap-4 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex min-w-0 items-start gap-3.5">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary/9 text-primary">
              <NotebookPen className="h-5 w-5" aria-hidden="true" />
            </span>
            <div className="min-w-0">
              <h4 className="text-sm font-semibold leading-6 text-foreground">
                {t("firstContext.history.picker.markdownTitle")}
              </h4>
              <p className="max-w-xl text-xs leading-5 text-muted-foreground">
                {t("firstContext.history.picker.markdownBody")}
              </p>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
            <Button
              type="button"
              onClick={() => void chooseFiles()}
              disabled={action !== null}
            >
              {action === "preview" && previewTarget === "markdown" ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <FileText className="h-4 w-4" aria-hidden="true" />
              )}
              {t("firstContext.history.picker.files")}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => void chooseFolder()}
              disabled={action !== null}
            >
              <FolderOpen className="h-4 w-4" aria-hidden="true" />
              {t("firstContext.history.picker.folder")}
            </Button>
          </div>
        </div>
        <div className="flex items-start gap-2 border-t border-border/50 bg-muted/20 px-5 py-3 text-[11px] leading-5 text-muted-foreground">
          <BookOpenText className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {t("firstContext.history.picker.note")}
        </div>
      </section>

      <section aria-labelledby="platform-importers-title" className="space-y-2.5">
        <div className="flex items-end justify-between gap-4 px-1">
          <div>
            <h4
              id="platform-importers-title"
              className="text-sm font-semibold leading-6 text-foreground"
            >
              {t("firstContext.history.platform.title")}
            </h4>
            <p className="text-xs leading-5 text-muted-foreground">
              {t("firstContext.history.platform.body")}
            </p>
          </div>
          <span className="shrink-0 text-[11px] text-muted-foreground/75">
            {t("firstContext.history.platform.oneShot")}
          </span>
        </div>
        <div className="overflow-hidden rounded-2xl border border-border/60 bg-card">
          {importersLoading ? (
            <div
              role="status"
              className="flex min-h-20 items-center justify-center gap-2 text-xs text-muted-foreground"
            >
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              {t("firstContext.history.platform.loading")}
            </div>
          ) : importers.length === 0 && installCandidates.length === 0 && importersError ? (
            <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
              <p role="alert" className="text-xs text-muted-foreground">
                {t("firstContext.history.platform.loadError")}
              </p>
              <Button type="button" size="sm" variant="ghost" onClick={() => void loadPlatformOptions(true)}>
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                {t("firstContext.history.platform.retry")}
              </Button>
            </div>
          ) : importers.length === 0 && installCandidates.length === 0 ? (
            <div className="flex items-start gap-3 px-5 py-4 text-xs leading-5 text-muted-foreground">
              <MessagesSquare className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p>{t("firstContext.history.platform.empty")}</p>
            </div>
          ) : (
            <div className="divide-y divide-border/45">
              {importers.map((importer) => {
                const key = `${importer.plugin_id}:${importer.connection_id}:${importer.importer_id}`;
                const expanded = rangeTarget === key;
                const pending = action === "preview" && previewTarget === key;
                const connectionTitle = importerCount.get(importer.connection_id) === 1 && importer.connection_display_name;
                return (
                  <div key={key} data-connection-id={importer.connection_id}>
                    <div className="flex flex-col gap-4 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
                      <div className="flex min-w-0 items-start gap-3.5">
                        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-muted text-foreground">
                          <MessagesSquare className="h-5 w-5" aria-hidden="true" />
                        </span>
                        <div className="min-w-0">
                          <p className="text-sm font-semibold leading-6 text-foreground">
                            {connectionTitle || localizedPluginText(
                              importer.display_name,
                              importer.display_name_i18n,
                              i18n.resolvedLanguage ?? i18n.language,
                            )}
                          </p>
                          <p className="max-w-xl text-xs leading-5 text-muted-foreground">
                            {localizedPluginText(
                              importer.description,
                              importer.description_i18n,
                              i18n.resolvedLanguage ?? i18n.language,
                            )}
                          </p>
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground/80">
                            <span>
                              {t("firstContext.history.platform.formats", {
                                formats: importer.accepted_extensions
                                  .map((extension) => `.${extension.replace(/^\./, "")}`)
                                  .join(" / "),
                              })}
                            </span>
                            {importer.export_help_url ? (
                              <button
                                type="button"
                                className="inline-flex items-center gap-1 text-primary hover:underline"
                                onClick={() => void openExportHelp(importer.export_help_url!)}
                              >
                                {t("firstContext.history.platform.help")}
                                <ExternalLink className="h-3 w-3" aria-hidden="true" />
                              </button>
                            ) : null}
                          </div>
                        </div>
                      </div>
                      {importer.month_timezone ? (
                        <Button
                          type="button"
                          variant="outline"
                          className="shrink-0"
                          aria-expanded={expanded}
                          onClick={() => setRangeTarget(expanded ? null : key)}
                          disabled={action !== null}
                        >
                          <CalendarRange className="h-4 w-4" aria-hidden="true" />
                          {t("firstContext.history.platform.chooseRange")}
                        </Button>
                      ) : (
                        <Button
                          type="button"
                          variant="outline"
                          className="shrink-0"
                          onClick={() => {
                            setRangeTarget(null);
                            void choosePlatformExport(importer);
                          }}
                          disabled={action !== null}
                        >
                          {pending ? (
                            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                          ) : (
                            <FileArchive className="h-4 w-4" aria-hidden="true" />
                          )}
                          {t("firstContext.history.platform.choose")}
                        </Button>
                      )}
                    </div>
                    {importer.month_timezone && expanded && (
                      <ImportMonthRange
                        timezone={importer.month_timezone}
                        disabled={action !== null}
                        pending={pending}
                        onChoose={(range) => void choosePlatformExport(importer, range)}
                      />
                    )}
                  </div>
                );
              })}
              {installCandidates.map((candidate) => (
                <div
                  key={candidate.plugin_id}
                  className="flex flex-col gap-4 px-5 py-4 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="flex min-w-0 items-start gap-3.5">
                    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-muted text-foreground">
                      <PluginIcon iconId={candidate.icon} className="h-5 w-5" />
                    </span>
                    <div className="min-w-0">
                      <p className="text-sm font-semibold leading-6 text-foreground">
                        {localizedPluginText(
                          candidate.name,
                          candidate.name_i18n,
                          i18n.language,
                        )}
                      </p>
                      <p className="max-w-xl text-xs leading-5 text-muted-foreground">
                        {localizedPluginText(
                          candidate.description,
                          candidate.description_i18n,
                          i18n.language,
                        )}
                      </p>
                      <p className="mt-1.5 text-[11px] text-muted-foreground/80">
                        {t(
                          candidate.installed
                            ? "firstContext.history.platform.enableHint"
                            : "firstContext.history.platform.installHint",
                        )}
                      </p>
                    </div>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    className="shrink-0"
                    onClick={() => installPlatformImporter(candidate)}
                    disabled={action !== null}
                  >
                    {t(
                      candidate.installed
                        ? "firstContext.history.platform.enable"
                        : "firstContext.history.platform.install",
                    )}
                  </Button>
                </div>
              ))}
              {importersError ? (
                <div className="flex flex-wrap items-center justify-between gap-3 bg-muted/20 px-5 py-3">
                  <p role="alert" className="text-[11px] text-muted-foreground">
                    {t("firstContext.history.platform.partialLoadError")}
                  </p>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => void loadPlatformOptions(true)}
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    {t("firstContext.history.platform.retry")}
                  </Button>
                </div>
              ) : null}
            </div>
          )}
        </div>
      </section>
      {translatedError ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p role="alert" className="flex items-start gap-2 text-sm text-destructive">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            {translatedError}
          </p>
          {restoreFailed ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={retryRestore}
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              {t("firstContext.history.restoreRetry")}
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
