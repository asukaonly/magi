import type { HistoryImportJob } from "@/api/modules/historyImports";

export interface HistoryImportProgress {
  totalCount: number;
  savedCount: number;
  projectionTargetCount: number;
  queuedCount: number;
  hasSaveGap: boolean;
  hasMemoryQueueGap: boolean;
  fullyTransferred: boolean;
}

export interface HistoryImportStages {
  source: "saving" | "saved" | "paused";
  memoryHandoff: "waiting" | "sending" | "sent" | "paused" | "none";
}

export function historyImportProgress(job: HistoryImportJob): HistoryImportProgress {
  const totalCount = Math.max(0, job.total_records);
  const savedCount = Math.max(0, Math.min(job.imported_count, totalCount));
  // Counterpart turns count toward saved text but never queue as personal evidence.
  const projectionTargetCount = job.projection_target_count;
  const queuedCount = Math.max(0, Math.min(job.projected_count, savedCount));
  const hasSaveGap = savedCount < totalCount;
  const hasMemoryQueueGap = queuedCount < projectionTargetCount;

  return {
    totalCount,
    savedCount,
    projectionTargetCount,
    queuedCount,
    hasSaveGap,
    hasMemoryQueueGap,
    fullyTransferred: !hasSaveGap && !hasMemoryQueueGap,
  };
}

export function historyImportStages(job: HistoryImportJob): HistoryImportStages {
  const progress = historyImportProgress(job);
  const interrupted = job.status === "failed" || (
    job.status === "completed" && !progress.fullyTransferred
  );

  return {
    source: progress.hasSaveGap
      ? interrupted
        ? "paused"
        : "saving"
      : "saved",
    memoryHandoff: !progress.hasMemoryQueueGap
      ? progress.projectionTargetCount === 0 ? "none" : "sent"
      : interrupted
        ? "paused"
        : progress.hasSaveGap
          ? "waiting"
          : "sending",
  };
}

export function historyImportStatusKey(job: HistoryImportJob): string {
  const progress = historyImportProgress(job);
  if (job.status === "completed" && !progress.fullyTransferred) {
    return "partial";
  }
  return job.status;
}

export function canRetryHistoryImport(job: HistoryImportJob): boolean {
  const progress = historyImportProgress(job);
  return job.status === "failed" || (
    job.status === "completed" && progress.hasMemoryQueueGap
  );
}
