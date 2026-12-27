import { useImportSourcePreview } from "./useImportSourcePreview";
import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { historyImportsApi, type HistoryImportJob } from "@/api/modules/historyImports";
import { useHistoryImportJobProgress } from "./useHistoryImportJobProgress";
import {
  errorReason,
  type HistoryImportFlowHandle,
  type HistoryImportFlowProps,
  type HistoryImportAction,
} from "./historyImportSessionTypes";
import { useHistoryImportSources } from "./useHistoryImportSources";

export function useHistoryImportSession(
  { initialJobId = null, onJobUpdate, onActionStateChange, anticipateRecall }: HistoryImportFlowProps,
  ref: React.ForwardedRef<HistoryImportFlowHandle>,
) {
  const { t } = useTranslation("onboarding");
  const [job, setJob] = useState<HistoryImportJob | null>(null);
  const [selfParticipantIds, setSelfParticipantIds] = useState<string[]>([]);
  const [action, setAction] = useState<HistoryImportAction>(null);
  const [selectionBusy, setSelectionBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [appendNotice, setAppendNotice] = useState<{
    added: number;
    duplicates: number;
  } | null>(null);
  const onJobUpdateRef = useRef(onJobUpdate);
  const mountedRef = useRef(true);
  const actionRef = useRef<typeof action>(null);
  const selectionBusyRef = useRef<string | null>(null);
  const jobMutationVersionRef = useRef(0);
  const statusHeadingRef = useRef<HTMLHeadingElement | null>(null);
  const focusedStageRef = useRef<string | null>(null);
  onJobUpdateRef.current = onJobUpdate;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;

    };
  }, []);

  const setCurrentSelectionBusy = useCallback((busyKey: string | null): void => {
    selectionBusyRef.current = busyKey;
    if (mountedRef.current) {
      setSelectionBusy(busyKey);
    }
  }, []);

  const applyJob = useCallback(
    (nextJob: HistoryImportJob): void => {
      if (!mountedRef.current) {
        return;
      }
      setJob(nextJob);
      const validParticipantIds = new Set(
        nextJob.participants.map((participant) => participant.participant_id),
      );
      setSelfParticipantIds((current) => {
        const candidate = nextJob.self_participant_ids.length > 0
          ? nextJob.self_participant_ids
          : current;
        return candidate.filter((participantId) =>
          validParticipantIds.has(participantId));
      });
      onJobUpdateRef.current(nextJob);
    },
    [],
  );

  const onRestoreError = useCallback((cause: unknown) => setError(errorReason(cause)), []);
  const {
    loading, restoreFailed, retryRestore, beginJobAction,
    progressPollingFailed, progressRefreshBusy, refreshProgress,
  } = useHistoryImportJobProgress({
    initialJobId, job, paused: action !== null, onLoaded: applyJob, onRestoreError,
  });

  const setCurrentAction = useCallback((nextAction: typeof action): void => {
    if (nextAction !== null) beginJobAction();
    actionRef.current = nextAction;
    if (mountedRef.current) {
      setAction(nextAction);
    }
  }, [beginJobAction]);

  const sources = useHistoryImportSources({
    job, actionRef, selectionBusyRef, mountedRef, setCurrentAction, setError, setAppendNotice, applyJob,
  });
  const updateIncludedSources = async (
    nextIncluded: string[],
    busyKey: string,
  ): Promise<void> => {
    if (!job || selectionBusyRef.current || actionRef.current !== null) {
      return;
    }
    if (
      nextIncluded.length === job.included_source_ids.length &&
      nextIncluded.every((sourceId) => job.included_source_ids.includes(sourceId))
    ) {
      return;
    }
    const previous = job;
    const mutationVersion = jobMutationVersionRef.current + 1;
    jobMutationVersionRef.current = mutationVersion;
    setError(null);
    setCurrentSelectionBusy(busyKey);
    setJob({
      ...job,
      included_source_ids: nextIncluded,
      sources: job.sources.map((source) =>
        ({ ...source, included: nextIncluded.includes(source.source_id) }),
      ),
    });
    try {
      const nextJob = await historyImportsApi.updateSelection(
        job.job_id,
        nextIncluded,
      );
      if (
        mountedRef.current &&
        jobMutationVersionRef.current === mutationVersion
      ) {
        applyJob(nextJob);
      }
    } catch (selectionError) {
      if (
        mountedRef.current &&
        jobMutationVersionRef.current === mutationVersion
      ) {
        applyJob(previous);
        setError(errorReason(selectionError));
      }
    } finally {
      if (jobMutationVersionRef.current === mutationVersion) {
        setCurrentSelectionBusy(null);
      }
    }
  };

  const toggleSource = async (sourceId: string): Promise<void> => {
    if (!job) {
      return;
    }
    const nextIncluded = job.included_source_ids.includes(sourceId)
      ? job.included_source_ids.filter((id) => id !== sourceId)
      : job.sources.map((source) => source.source_id).filter(
          (id) => id === sourceId || job.included_source_ids.includes(id),
        );
    await updateIncludedSources(nextIncluded, sourceId);
  };

  const selectAllSources = async (): Promise<void> => {
    if (job) {
      await updateIncludedSources(
        job.sources.map((source) => source.source_id),
        "__all__",
      );
    }
  };

  const invertSourceSelection = async (): Promise<void> => {
    if (job) {
      const included = new Set(job.included_source_ids);
      await updateIncludedSources(
        job.sources
          .map((source) => source.source_id)
          .filter((sourceId) => !included.has(sourceId)),
        "__invert__",
      );
    }
  };

  const sourcePreview = useImportSourcePreview(job);
  const { close: closeSourcePreview, cancelRequest: cancelSourcePreview } = sourcePreview;

  const includedSources = useMemo(
    () => job?.sources.filter((source) => source.included) ?? [],
    [job],
  );
  const isConversationImport = job?.detected_kind === "chat";
  const validParticipantIds = useMemo(
    () => new Set(job?.participants.map((participant) => participant.participant_id) ?? []),
    [job?.participants],
  );
  const hasValidSelfIdentity = selfParticipantIds.length > 0 &&
    selfParticipantIds.every((participantId) => validParticipantIds.has(participantId));
  const canConfirmSelection = Boolean(
    job &&
      job.status === "preview_ready" &&
      includedSources.length > 0 &&
      !selectionBusyRef.current &&
      (!isConversationImport || hasValidSelfIdentity),
  );
  const failedBeforeQuickReady = Boolean(
    job?.status === "failed" && !job.quick_ready,
  );
  const primaryAction = failedBeforeQuickReady
    ? "resume"
    : job?.status === "preview_ready"
      ? "confirm"
      : null;
  const canConfirm = primaryAction === "resume" || canConfirmSelection;

  useEffect(() => {
    onActionStateChange?.({
      canConfirm,
      busy: loading || action !== null || selectionBusy !== null,
      primaryAction,
    });
  }, [action, canConfirm, loading, onActionStateChange, primaryAction, selectionBusy]);

  const confirmImport = useCallback(async (): Promise<boolean> => {
    if (
      !job ||
      !canConfirmSelection ||
      actionRef.current !== null ||
      selectionBusyRef.current !== null
    ) {
      return false;
    }
    const mutationVersion = jobMutationVersionRef.current + 1;
    jobMutationVersionRef.current = mutationVersion;
    setCurrentAction("confirm");
    setError(null);
    try {
      const nextJob = await historyImportsApi.confirm(job.job_id, {
        confirmPersonalWriting: job.detected_kind === "document",
        includedSourceIds: job.included_source_ids,
        selfParticipantIds,
        ...(anticipateRecall && { anticipateRecall }),
      });
      if (
        !mountedRef.current ||
        jobMutationVersionRef.current !== mutationVersion
      ) {
        return false;
      }
      applyJob(nextJob);
      return true;
    } catch (confirmError) {
      if (
        mountedRef.current &&
        jobMutationVersionRef.current === mutationVersion
      ) {
        setError(errorReason(confirmError));
      }
      return false;
    } finally {
      if (jobMutationVersionRef.current === mutationVersion) {
        setCurrentAction(null);
      }
    }
  }, [anticipateRecall, applyJob, canConfirmSelection, job, selfParticipantIds, setCurrentAction]);

  const resumeImport = useCallback(async (): Promise<boolean> => {
    if (
      !job ||
      actionRef.current !== null ||
      selectionBusyRef.current !== null
    ) {
      return false;
    }
    const mutationVersion = jobMutationVersionRef.current + 1;
    jobMutationVersionRef.current = mutationVersion;
    setCurrentAction("resume");
    setError(null);
    try {
      const nextJob = await historyImportsApi.resume(job.job_id);
      if (
        !mountedRef.current ||
        jobMutationVersionRef.current !== mutationVersion
      ) {
        return false;
      }
      applyJob(nextJob);
      return true;
    } catch (resumeError) {
      if (
        mountedRef.current &&
        jobMutationVersionRef.current === mutationVersion
      ) {
        setError(errorReason(resumeError));
      }
      return false;
    } finally {
      if (jobMutationVersionRef.current === mutationVersion) {
        setCurrentAction(null);
      }
    }
  }, [applyJob, job, setCurrentAction]);

  const chooseAgain = useCallback(async (): Promise<boolean> => {
    if (
      !job ||
      actionRef.current !== null ||
      selectionBusyRef.current !== null
    ) {
      return false;
    }
    const mutationVersion = jobMutationVersionRef.current + 1;
    jobMutationVersionRef.current = mutationVersion;
    cancelSourcePreview();
    setCurrentAction("delete");
    setError(null);
    try {
      await historyImportsApi.delete(job.job_id, { previewOnly: job.status === "preview_ready" });
      if (
        !mountedRef.current ||
        jobMutationVersionRef.current !== mutationVersion
      ) {
        return false;
      }
      setJob(null);
      closeSourcePreview();
      setSelfParticipantIds([]);
      setAppendNotice(null);
      onJobUpdateRef.current(null);
      return true;
    } catch (deleteError) {
      if (
        mountedRef.current &&
        jobMutationVersionRef.current === mutationVersion
      ) {
        setError(errorReason(deleteError));
      }
      return false;
    } finally {
      if (jobMutationVersionRef.current === mutationVersion) {
        setCurrentAction(null);
      }
    }
  }, [cancelSourcePreview, closeSourcePreview, job, setCurrentAction]);

  useImperativeHandle(
    ref,
    () => ({
      confirm: primaryAction === "resume" ? resumeImport : confirmImport,
      discard: chooseAgain,
    }),
    [chooseAgain, confirmImport, primaryAction, resumeImport],
  );
  const translatedError = error
    ? t(`firstContext.history.errors.${error}`, {
        defaultValue: t("firstContext.history.errors.unknown"),
      })
    : null;
  const visualStage = !job
    ? "empty"
    : job.status === "failed" && !job.quick_ready
      ? "failed"
      : ["ready", "running"].includes(job.status) && !job.quick_ready
        ? "preparing"
      : job.quick_ready
        ? "ready"
        : "preview";
  const visualJobId = job?.job_id ?? null;

  useEffect(() => {
    if (!visualJobId || visualStage === "empty") {
      focusedStageRef.current = null;
      return;
    }
    const focusKey = `${visualJobId}:${visualStage}`;
    if (focusedStageRef.current === focusKey) {
      return;
    }
    focusedStageRef.current = focusKey;
    const frame = window.requestAnimationFrame(() => {
      statusHeadingRef.current?.focus();
    });
    return () => {
      window.cancelAnimationFrame(frame);
      if (focusedStageRef.current === focusKey) {
        focusedStageRef.current = null;
      }
    };
  }, [visualJobId, visualStage]);

  return {
    job, loading, translatedError,
    picker: {
      ...sources, action, restoreFailed,
      retryRestore: () => {
        setError(null);
        retryRestore();
      },
    },
    status: {
      statusHeadingRef, action, selectionBusy, chooseAgain, resumeImport,
      progressPollingFailed, refreshProgress, progressRefreshBusy,
    },
    review: {
      statusHeadingRef, isConversationImport, includedSources, selectionBusy, action,
      selectAllSources, invertSourceSelection, toggleSource, selfParticipantIds,
      setSelfParticipantIds, appendNotice, canConfirmSelection, chooseAgain, confirmImport,
      sourcePreview,
      appendMarkdownSelection: sources.appendMarkdownSelection,
    },
  };
}

export type HistoryImportSessionModel = ReturnType<typeof useHistoryImportSession>;
