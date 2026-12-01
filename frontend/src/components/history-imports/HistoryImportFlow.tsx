import { forwardRef, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { HistoryImportFlowHandle, HistoryImportFlowProps } from "./historyImportSessionTypes";
import { ImportSourcePicker } from "./ImportSourcePicker";
import { ImportJobStatus } from "./ImportJobStatus";
import { ImportSelectionReview } from "./ImportSelectionReview";
import { useHistoryImportSession } from "./useHistoryImportSession";

export type { HistoryImportFlowHandle, HistoryImportFlowActionState } from "./historyImportSessionTypes";

export const HistoryImportFlow = forwardRef<
  HistoryImportFlowHandle,
  HistoryImportFlowProps
>(function HistoryImportFlow({ initialJobId = null, onJobUpdate, ...props }, ref) {
  const [session, setSession] = useState({ input: initialJobId, restoreId: initialJobId, key: 0 });
  const published = useRef<{ key: number; id: string | null } | null>(null);
  if (session.input !== initialJobId) {
    // The parent persists our preview/discard result by passing its ID back.
    // Only an external selection should start a fresh editor and cancel old work.
    const echo = published.current?.key === session.key && published.current.id === initialJobId;
    setSession(echo
      ? { ...session, input: initialJobId }
      : { input: initialJobId, restoreId: initialJobId, key: session.key + 1 });
  }

  return (
    <HistoryImportSession
      {...props}
      key={session.key}
      ref={ref}
      initialJobId={session.restoreId}
      onJobUpdate={(job) => {
        published.current = { key: session.key, id: job?.job_id ?? null };
        onJobUpdate(job);
      }}
    />
  );
});

const HistoryImportSession = forwardRef<HistoryImportFlowHandle, HistoryImportFlowProps>(
  function HistoryImportSession(props, ref) {
    const { t } = useTranslation("onboarding");
    const { job, loading, translatedError, picker, status, review } = useHistoryImportSession(props, ref);
    const confirmationPlacement = props.confirmationPlacement ?? "inline";
    if (loading) {
      return (
        <div
          role="status"
          className="flex min-h-48 items-center justify-center gap-2 text-sm text-muted-foreground"
        >
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          {t("firstContext.history.loading")}
        </div>
      );
    }

    if (!job) return <ImportSourcePicker {...picker} translatedError={translatedError} />;
    if (job.quick_ready || ["ready", "running", "failed"].includes(job.status)) {
      return <ImportJobStatus {...status} job={job} translatedError={translatedError} confirmationPlacement={confirmationPlacement} />;
    }
    return <ImportSelectionReview {...review} job={job} translatedError={translatedError} confirmationPlacement={confirmationPlacement} />;
  },
);

export default HistoryImportFlow;
