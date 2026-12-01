import { useCallback, useEffect, useRef, useState } from "react";
import {
  historyImportsApi,
  type HistoryImportJob,
  type HistoryImportSourcePreview,
  type HistoryImportSourceSummary,
} from "@/api/modules/historyImports";
import { errorReason } from "./historyImportSessionTypes";

export function useImportSourcePreview(job: HistoryImportJob | null) {
  const [previewSource, setPreviewSource] =
    useState<HistoryImportSourceSummary | null>(null);
  const [sourcePreview, setSourcePreview] =
    useState<HistoryImportSourcePreview | null>(null);
  const [sourcePreviewLoading, setSourcePreviewLoading] = useState(false);
  const [sourcePreviewError, setSourcePreviewError] = useState<string | null>(null);
  const sourcePreviewAbortRef = useRef<AbortController | null>(null);
  const sourcePreviewRequestRef = useRef(0);
  const sourcePreviewTriggerRef = useRef<HTMLButtonElement | null>(null);

  const cancelRequest = useCallback(() => {
    sourcePreviewRequestRef.current += 1;
    sourcePreviewAbortRef.current?.abort();
  }, []);

  useEffect(() => cancelRequest, [cancelRequest]);

  const close = useCallback(() => {
    cancelRequest();
    setPreviewSource(null);
    setSourcePreview(null);
    setSourcePreviewError(null);
    setSourcePreviewLoading(false);
  }, [cancelRequest]);

  const restoreFocus = (event: Event) => {
    const target = sourcePreviewTriggerRef.current;
    if (target?.isConnected) {
      event.preventDefault();
      target.focus();
    }
  };

  const openSourcePreview = async (
    source: HistoryImportSourceSummary, trigger?: HTMLButtonElement,
  ): Promise<void> => {
    if (!job) {
      return;
    }
    if (trigger) sourcePreviewTriggerRef.current = trigger;
    sourcePreviewAbortRef.current?.abort();
    const controller = new AbortController();
    sourcePreviewAbortRef.current = controller;
    const requestId = sourcePreviewRequestRef.current + 1;
    sourcePreviewRequestRef.current = requestId;
    const jobId = job.job_id;
    setPreviewSource(source);
    setSourcePreview(null);
    setSourcePreviewError(null);
    setSourcePreviewLoading(true);
    try {
      const preview = await historyImportsApi.getSourcePreview(
        jobId,
        source.source_id,
        controller.signal,
      );
      if (
        sourcePreviewRequestRef.current === requestId &&
        !controller.signal.aborted
      ) {
        setSourcePreview(preview);
      }
    } catch (previewError) {
      if (
        sourcePreviewRequestRef.current === requestId &&
        !controller.signal.aborted
      ) {
        setSourcePreviewError(errorReason(previewError));
      }
    } finally {
      if (
        sourcePreviewRequestRef.current === requestId
      ) {
        setSourcePreviewLoading(false);
      }
    }
  };

  return {
    source: previewSource, content: sourcePreview, error: sourcePreviewError, loading: sourcePreviewLoading,
    open: openSourcePreview, close, cancelRequest, restoreFocus,
  };
}
