import { useCallback, useEffect, useRef, useState } from "react";

import { historyImportsApi, type HistoryImportJob } from "@/api/modules/historyImports";

const POLL_INTERVAL_MS = 1_200;

function isProcessing(job: HistoryImportJob | null): job is HistoryImportJob & { status: "ready" | "running" } {
  return job?.status === "ready" || job?.status === "running";
}

interface JobProgressOptions {
  initialJobId: string | null;
  job: HistoryImportJob | null;
  paused: boolean;
  onLoaded: (job: HistoryImportJob) => void;
  onRestoreError: (error: unknown) => void;
}

/** Restore the opened draft and follow its progress for the lifetime of this import flow. */
export function useHistoryImportJobProgress({
  initialJobId, job, paused, onLoaded, onRestoreError,
}: JobProgressOptions) {
  const [restoreState, setRestoreState] = useState<"loading" | "failed" | "idle">(
    initialJobId ? "loading" : "idle",
  );
  const [restoreAttempt, setRestoreAttempt] = useState(0);
  const [progress, setProgress] = useState<"polling" | "failed" | "refreshing">("polling");
  const [pollCycle, setPollCycle] = useState(0);
  const cancelPoll = useRef<(() => void) | null>(null);
  const retryProgress = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (!initialJobId) return;
    const controller = new AbortController();
    const { signal } = controller;
    setRestoreState("loading");
    const restore = async (): Promise<void> => {
      try {
        const restored = await historyImportsApi.get(initialJobId, signal);
        if (signal.aborted) return;
        setRestoreState("idle");
        onLoaded(restored);
      } catch (error) {
        if (signal.aborted) return;
        setRestoreState("failed");
        onRestoreError(error);
      }
    };
    void restore();
    return () => controller.abort();
  }, [initialJobId, onLoaded, onRestoreError, restoreAttempt]);

  const trackedJobId = !paused && isProcessing(job) ? job.job_id : null;
  useEffect(() => {
    setProgress("polling");
    if (!trackedJobId) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number;
    const read = async (): Promise<void> => {
      retryProgress.current = null;
      try {
        const updated = await historyImportsApi.get(trackedJobId, signal);
        if (signal.aborted) return;
        setProgress("polling");
        onLoaded(updated);
        if (!signal.aborted && isProcessing(updated)) schedule();
      } catch {
        if (signal.aborted) return;
        setProgress("failed");
        retryProgress.current = () => {
          setProgress("refreshing");
          void read();
        };
      }
    };
    function schedule(): void {
      timer = window.setTimeout(() => void read(), POLL_INTERVAL_MS);
    }
    schedule();
    const cancel = (): void => {
      controller.abort();
      window.clearTimeout(timer);
      retryProgress.current = null;
      cancelPoll.current = null;
    };
    cancelPoll.current = cancel;
    return cancel;
  }, [onLoaded, pollCycle, trackedJobId]);

  const beginJobAction = useCallback(() => {
    setRestoreState((current) => current === "failed" ? "idle" : current);
    if (!cancelPoll.current) return;
    // A mutation and an older progress response can settle in the same render batch.
    cancelPoll.current();
    setPollCycle((cycle) => cycle + 1);
  }, []);

  return {
    loading: restoreState === "loading",
    restoreFailed: restoreState === "failed",
    beginJobAction,
    retryRestore: () => setRestoreAttempt((attempt) => attempt + 1),
    progressPollingFailed: progress !== "polling",
    progressRefreshBusy: progress === "refreshing",
    refreshProgress: () => retryProgress.current?.(),
  };
}
