import { useState } from "react";
import { ChevronDown, ChevronUp, Search, UserRound } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { HistoryImportParticipant } from "@/api/modules/historyImports";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { HistoryImportSessionModel } from "./useHistoryImportSession";

const PARTICIPANT_SEARCH_THRESHOLD = 8;
const PARTICIPANT_INITIAL_LIMIT = 20;

type ImportParticipantsProps = Pick<
  HistoryImportSessionModel["review"],
  "selfParticipantIds" | "setSelfParticipantIds"
> & {
  participants: HistoryImportParticipant[];
  disabled: boolean;
};

export function ImportParticipants({
  participants, selfParticipantIds, setSelfParticipantIds, disabled,
}: ImportParticipantsProps): JSX.Element {
  const { t } = useTranslation("onboarding");
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState(false);
  const searchable = participants.length > PARTICIPANT_SEARCH_THRESHOLD;
  const query = searchable ? search.trim().toLocaleLowerCase() : "";
  const selectedIds = new Set(selfParticipantIds);
  const collapsed = participants.filter((participant, index) =>
    index < PARTICIPANT_INITIAL_LIMIT || selectedIds.has(participant.participant_id),
  );
  const hiddenCount = participants.length - collapsed.length;
  const visible = query
    ? participants.filter(({ display_name, sample }) =>
        [display_name, sample].some((value) => value?.toLocaleLowerCase().includes(query)),
      )
    : expanded ? participants : collapsed;

  return (
    <section
      aria-labelledby="history-import-identity-title"
      className="overflow-hidden rounded-2xl border border-border/65 bg-card"
    >
      <div className="space-y-3 border-b border-border/50 px-5 py-4">
        <div className="flex items-start gap-3">
          <UserRound className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 id="history-import-identity-title" className="text-sm font-semibold text-foreground">
                {t("firstContext.history.identity.title")}
              </h4>
              {selectedIds.size > 0 && (
                <span role="status" className="text-xs tabular-nums text-muted-foreground">
                  {t("firstContext.history.identity.selected", { count: selectedIds.size })}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              {t("firstContext.history.identity.body")}
            </p>
          </div>
        </div>
        {searchable && (
          <div className="relative">
            <Search aria-hidden="true" className="absolute top-2 left-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              type="search"
              density="compact"
              className="pl-9"
              aria-label={t("firstContext.history.identity.searchLabel")}
              placeholder={t("firstContext.history.identity.searchPlaceholder")}
              value={search}
              onChange={(event) => setSearch(event.currentTarget.value)}
            />
          </div>
        )}
      </div>
      {participants.length === 0 ? (
        <p className="px-5 py-4 text-xs text-destructive">
          {t("firstContext.history.identity.empty")}
        </p>
      ) : visible.length === 0 ? (
        <p role="status" className="px-5 py-4 text-xs text-muted-foreground">
          {t("firstContext.history.identity.noMatches")}
        </p>
      ) : (
        <div
          role="group"
          aria-labelledby="history-import-identity-title"
          className="grid gap-px bg-border/45 sm:grid-cols-2"
        >
          {visible.map((participant) => {
            const selected = selectedIds.has(participant.participant_id);
            return (
              <button
                key={participant.participant_id}
                type="button"
                role="checkbox"
                aria-checked={selected}
                className={`flex min-w-0 items-start gap-3 bg-card px-5 py-4 text-left transition-colors hover:bg-accent/30 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring ${
                  selected ? "bg-primary/5.5" : ""
                }`}
                disabled={disabled}
                onClick={() =>
                  setSelfParticipantIds((current) =>
                    current.includes(participant.participant_id)
                      ? current.filter((id) => id !== participant.participant_id)
                      : [...current, participant.participant_id],
                  )
                }
              >
                <span
                  aria-hidden="true"
                  className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                    selected ? "border-primary" : "border-muted-foreground/45"
                  }`}
                >
                  {selected ? <span className="h-2 w-2 rounded-full bg-primary" /> : null}
                </span>
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium text-foreground">
                    {participant.display_name}
                  </span>{" "}
                  <span className="mt-0.5 block text-[11px] text-muted-foreground">
                    {t("firstContext.history.identity.messageCount", {
                      count: participant.message_count,
                    })}
                  </span>{" "}
                  {participant.sample ? (
                    <span className="mt-1 block line-clamp-1 text-xs text-muted-foreground/80">
                      {participant.sample}
                    </span>
                  ) : null}
                </span>
              </button>
            );
          })}
        </div>
      )}
      {!query && hiddenCount > 0 && (
        <div className="flex justify-center border-t border-border/55 px-5 py-2">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            aria-expanded={expanded}
            onClick={() => setExpanded((current) => !current)}
          >
            {expanded ? (
              <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {expanded
              ? t("firstContext.history.identity.showLess")
              : t("firstContext.history.identity.showMore", { count: hiddenCount })}
          </Button>
        </div>
      )}
    </section>
  );
}
