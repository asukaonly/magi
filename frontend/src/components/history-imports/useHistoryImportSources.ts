import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  historyImportsApi,
  type HistoryImportJob,
  type HistoryImportMonthRange,
  type HistoryImporterSpec,
} from "@/api/modules/historyImports";
import { pluginsApi, type PluginRegistryEntry } from "@/api/modules/plugins";
import { uploadMarkdownFiles, uploadMarkdownFolder, uploadHistoryFiles } from '@/runtime/file-transfers';
import { openExternalUrl } from '@/runtime/desktop';
import { usePluginInstallPanelStore } from "@/stores/pluginInstallPanel";
import { localizedPluginText } from "@/utils/plugin-display-groups";
import { errorReason, type HistoryImportAction } from "./historyImportSessionTypes";

interface SourcePickerOptions {
  job: HistoryImportJob | null;
  actionRef: React.RefObject<HistoryImportAction>;
  selectionBusyRef: React.RefObject<string | null>;
  mountedRef: React.RefObject<boolean>;
  setCurrentAction: (next: HistoryImportAction) => void;
  setError: (reason: string | null) => void;
  setAppendNotice: (notice: { added: number; duplicates: number } | null) => void;
  applyJob: (next: HistoryImportJob) => void;
}

export function useHistoryImportSources({
  job, actionRef, selectionBusyRef, mountedRef, setCurrentAction, setError, setAppendNotice, applyJob,
}: SourcePickerOptions) {
  const { i18n } = useTranslation("onboarding");
  const [importers, setImporters] = useState<HistoryImporterSpec[]>([]);
  const [installCandidates, setInstallCandidates] = useState<PluginRegistryEntry[]>([]);
  const [importersLoading, setImportersLoading] = useState(true);
  const [importersError, setImportersError] = useState(false);
  const [previewTarget, setPreviewTarget] = useState<string | null>(null);
  const platformOptionsRequestRef = useRef(0);
  const openPluginInstallPanel = usePluginInstallPanelStore((state) => state.openPanel);

  const loadPlatformOptions = useCallback(async (forceRegistry = false): Promise<void> => {
    if (!mountedRef.current) {
      return;
    }
    const requestId = platformOptionsRequestRef.current + 1;
    platformOptionsRequestRef.current = requestId;
    setImportersLoading(true);
    const [availableResult, registryResult] = await Promise.allSettled([
      historyImportsApi.listImporters(),
      pluginsApi.getRegistry(forceRegistry ? { force: true } : undefined),
    ]);
    if (!mountedRef.current || platformOptionsRequestRef.current !== requestId) {
      return;
    }
    const nextImporters = availableResult.status === "fulfilled"
      ? availableResult.value
      : [];
    setImporters(nextImporters);
    if (registryResult.status === "fulfilled") {
      const availablePluginIds = new Set(
        nextImporters.map((importer) => importer.plugin_id),
      );
      setInstallCandidates(
        registryResult.value.plugins.filter(
          (entry) =>
            entry.official &&
            !availablePluginIds.has(entry.plugin_id) &&
            entry.contribution_types.includes("history_importer"),
        ),
      );
    } else {
      setInstallCandidates([]);
    }
    setImportersError(
      availableResult.status === "rejected" || registryResult.status === "rejected",
    );
    setImportersLoading(false);
  }, [mountedRef]);

  useEffect(() => {
    void loadPlatformOptions();
    return () => { platformOptionsRequestRef.current += 1; };
  }, [loadPlatformOptions]);

  const installPlatformImporter = useCallback(
    (candidate: PluginRegistryEntry): void => {
      openPluginInstallPanel(candidate.plugin_id, {
        install: !candidate.installed,
        pluginName: localizedPluginText(
          candidate.name,
          candidate.name_i18n,
          i18n.language,
        ),
        pluginIcon: candidate.icon,
        context: "history_import",
        onDone: () => {
          void loadPlatformOptions(true);
        },
      });
    },
    [i18n.language, loadPlatformOptions, openPluginInstallPanel],
  );

  const previewPaths = async (paths: string[], target: string): Promise<void> => {
    if (!mountedRef.current || paths.length === 0 || actionRef.current !== null) {
      return;
    }
    setCurrentAction("preview");
    if (mountedRef.current) {
      setPreviewTarget(target);
    }
    setError(null);
    try {
      applyJob(await historyImportsApi.previewMarkdown(paths));
    } catch (previewError) {
      if (mountedRef.current) {
        setError(errorReason(previewError));
      }
    } finally {
      setCurrentAction(null);
      if (mountedRef.current) {
        setPreviewTarget(null);
      }
    }
  };

  const chooseFiles = async (): Promise<void> => {
    if (actionRef.current !== null) {
      return;
    }
    setCurrentAction("preview");
    setPreviewTarget("markdown");
    setError(null);
    try {
      const paths = await uploadMarkdownFiles();
      setCurrentAction(null);
      if (!mountedRef.current) {
        return;
      }
      if (mountedRef.current) {
        setPreviewTarget(null);
      }
      await previewPaths(paths, "markdown");
    } catch {
      if (mountedRef.current) {
        setError("history_import_upload_failed");
      }
      setCurrentAction(null);
      if (mountedRef.current) {
        setPreviewTarget(null);
      }
    }
  };

  const chooseFolder = async (): Promise<void> => {
    if (actionRef.current !== null) {
      return;
    }
    setCurrentAction("preview");
    setPreviewTarget("markdown");
    setError(null);
    try {
      const resources = await uploadMarkdownFolder();
      setCurrentAction(null);
      if (!mountedRef.current) {
        return;
      }
      if (mountedRef.current) {
        setPreviewTarget(null);
      }
      if (resources.length > 0) {
        await previewPaths(resources, "markdown");
      }
    } catch {
      if (mountedRef.current) {
        setError("history_import_upload_failed");
      }
      setCurrentAction(null);
      if (mountedRef.current) {
        setPreviewTarget(null);
      }
    }
  };

  const appendMarkdownSelection = async (
    picker: "files" | "folder",
  ): Promise<void> => {
    if (
      !job ||
      job.source_type !== "markdown" ||
      actionRef.current !== null ||
      selectionBusyRef.current !== null
    ) {
      return;
    }
    setCurrentAction("append");
    setError(null);
    setAppendNotice(null);
    let paths: string[];
    try {
      paths = picker === "files"
        ? await uploadMarkdownFiles()
        : await uploadMarkdownFolder();
    } catch {
      if (mountedRef.current) {
        setError("history_import_upload_failed");
      }
      setCurrentAction(null);
      return;
    }
    if (!mountedRef.current || paths.length === 0) {
      setCurrentAction(null);
      return;
    }
    try {
      const result = await historyImportsApi.appendMarkdown(job.job_id, paths);
      if (!mountedRef.current) {
        return;
      }
      applyJob(result.job);
      setAppendNotice({
        added: result.added_source_count,
        duplicates: result.duplicate_source_count,
      });
    } catch (appendError) {
      if (mountedRef.current) {
        setError(errorReason(appendError));
      }
    } finally {
      setCurrentAction(null);
    }
  };

  const choosePlatformExport = async (
    importer: HistoryImporterSpec,
    range?: HistoryImportMonthRange,
  ): Promise<void> => {
    if (actionRef.current !== null) {
      return;
    }
    const importerKey = `${importer.plugin_id}:${importer.connection_id}:${importer.importer_id}`;
    setCurrentAction("preview");
    setPreviewTarget(importerKey);
    setError(null);
    let paths: string[];
    try {
      paths = await uploadHistoryFiles(
        importer.accepted_extensions,
      );
    } catch {
      if (mountedRef.current) {
        setError("history_import_upload_failed");
      }
      setCurrentAction(null);
      if (mountedRef.current) {
        setPreviewTarget(null);
      }
      return;
    }
    if (paths.length === 0) {
      setCurrentAction(null);
      if (mountedRef.current) {
        setPreviewTarget(null);
      }
      return;
    }
    if (!mountedRef.current) {
      setCurrentAction(null);
      return;
    }
    try {
      const preview = await historyImportsApi.previewWithImporter({
        pluginId: importer.plugin_id,
        connectionId: importer.connection_id,
        importerId: importer.importer_id,
        resourceIds: paths,
        ...range,
      });
      if (mountedRef.current) {
        applyJob(preview);
      }
    } catch (previewError) {
      if (mountedRef.current) {
        setError(errorReason(previewError));
      }
    } finally {
      setCurrentAction(null);
      if (mountedRef.current) {
        setPreviewTarget(null);
      }
    }
  };

  const openExportHelp = async (url: string): Promise<void> => {
    setError(null);
    try {
      await openExternalUrl(url);
    } catch {
      if (mountedRef.current) {
        setError("history_import_export_help_failed");
      }
    }
  };

  return {
    importers, installCandidates, importersLoading, importersError, loadPlatformOptions,
    installPlatformImporter, previewTarget, chooseFiles, chooseFolder, choosePlatformExport,
    openExportHelp, appendMarkdownSelection,
  };
}
