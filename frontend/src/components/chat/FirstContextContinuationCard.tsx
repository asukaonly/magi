import type { ReactNode } from "react";
import { RefreshCw, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";

type FirstContextContinuationCardProps = {
  onDismiss: () => void;
} & (
  | { mode: "offer"; onContinue: () => void; alternative?: ReactNode }
  | { mode: "question"; question: string; onChangeQuestion: () => void }
);

export function FirstContextContinuationCard(props: FirstContextContinuationCardProps) {
  const { t } = useTranslation("app");
  const asking = props.mode === "question";
  const dismiss = t(asking ? "chat.firstContextContinuation.dismiss" : "chat.firstContextContinuation.startChat");

  return (
    <div
      className="mb-2 flex flex-wrap items-center gap-1 border-b border-border/70 pb-2 text-muted-foreground"
      data-testid={asking ? "first-context-continuation-question" : "first-context-continuation-offer"}
    >
      {asking ? (
        <p className="min-w-0 flex-1 break-words text-sm leading-5 text-foreground">
          {props.question}
        </p>
      ) : (
        <p className="min-w-20 flex-1 text-sm">{t("chat.firstContextContinuation.title")}</p>
      )}
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="h-7 shrink-0 gap-1 px-1.5 text-xs font-normal"
        onClick={asking ? props.onChangeQuestion : props.onContinue}
      >
        {asking && <RefreshCw className="h-3 w-3" aria-hidden="true" />}
        {t(asking ? "chat.firstContextContinuation.changeQuestion" : "chat.firstContextContinuation.continue")}
      </Button>
      {!asking && props.alternative}
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="h-7 w-7 shrink-0"
        aria-label={dismiss}
        title={dismiss}
        onClick={props.onDismiss}
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </Button>
    </div>
  );
}
