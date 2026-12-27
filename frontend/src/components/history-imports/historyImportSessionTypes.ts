import type { HistoryImportJob } from "@/api/modules/historyImports";

export interface HistoryImportFlowProps {
  anticipateRecall?: boolean;
  initialJobId?: string | null;
  onJobUpdate: (job: HistoryImportJob | null) => void;
  confirmationPlacement?: "inline" | "footer";
  onActionStateChange?: (state: HistoryImportFlowActionState) => void;
}

export interface HistoryImportFlowHandle {
  confirm: () => Promise<boolean>;
  discard: () => Promise<boolean>;
}

export interface HistoryImportFlowActionState {
  canConfirm: boolean;
  busy: boolean;
  primaryAction: "confirm" | "resume" | null;
}

export type HistoryImportAction = "preview" | "append" | "confirm" | "resume" | "delete" | null;

export function errorReason(error: unknown): string {
  if (!error || typeof error !== "object") {
    return "unknown";
  }
  const candidate = error as {
    message?: unknown;
    details?: unknown;
    code?: unknown;
  };
  for (const value of [candidate.details, candidate.message, candidate.code]) {
    if (typeof value === "string" && value.trim()) {
      return value.trim();
    }
  }
  return "unknown";
}
