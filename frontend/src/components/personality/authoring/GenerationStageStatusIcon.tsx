import { CheckCircle2, Circle, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

export function GenerationStageStatusIcon({
  status,
  shouldReduceMotion,
}: {
  status: string;
  shouldReduceMotion: boolean;
}): JSX.Element {
  if (status === "completed") {
    return (
      <CheckCircle2
        className="h-4 w-4 text-primary"
        aria-hidden="true"
      />
    );
  }
  if (status === "running") {
    return (
      <Loader2
        data-testid="persona-generation-stage-spinner"
        className={cn(
          "h-4 w-4 text-primary",
          !shouldReduceMotion && "animate-spin",
        )}
        aria-hidden="true"
      />
    );
  }
  return (
    <Circle
      className="h-3.5 w-3.5 text-muted-foreground/45"
      aria-hidden="true"
    />
  );
}
