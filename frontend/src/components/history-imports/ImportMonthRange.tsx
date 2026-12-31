import { useState } from "react";
import { FileArchive, Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { HistoryImportMonthRange } from "@/api/modules/historyImports";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

interface ImportMonthRangeProps {
  timezone: string;
  disabled: boolean;
  pending: boolean;
  onChoose: (range: HistoryImportMonthRange) => void;
}

const validMonth = (month: string): boolean =>
  !month || /^(?!0000)\d{4}-(0[1-9]|1[0-2])$/.test(month);

export function ImportMonthRange({
  timezone, disabled, pending, onChoose,
}: ImportMonthRangeProps): JSX.Element {
  const { t } = useTranslation("onboarding");
  const [startMonth, setStartMonth] = useState("");
  const [endMonth, setEndMonth] = useState("");
  const reversed = Boolean(startMonth && endMonth && startMonth > endMonth);
  const invalid = reversed || !validMonth(startMonth) || !validMonth(endMonth);

  return (
    <form
      className="space-y-2 border-t border-border/50 bg-muted/20 px-5 py-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (disabled || invalid || !event.currentTarget.checkValidity()) return;
        onChoose({
          ...(startMonth && { startMonth }),
          ...(endMonth && { endMonth }),
        });
      }}
    >
      <div className="flex flex-wrap items-end gap-3">
        <label className="min-w-36 flex-1 space-y-1 text-xs font-medium">
          <span>{t("firstContext.history.platform.startMonth")}</span>
          <Input
            type="month"
            min="0001-01"
            max="9999-12"
            placeholder={t("firstContext.history.platform.monthFormat")}
            value={startMonth}
            onChange={(event) => setStartMonth(event.currentTarget.value)}
            aria-invalid={reversed || !validMonth(startMonth)}
            disabled={disabled}
          />
        </label>
        <label className="min-w-36 flex-1 space-y-1 text-xs font-medium">
          <span>{t("firstContext.history.platform.endMonth")}</span>
          <Input
            type="month"
            min="0001-01"
            max="9999-12"
            placeholder={t("firstContext.history.platform.monthFormat")}
            value={endMonth}
            onChange={(event) => setEndMonth(event.currentTarget.value)}
            aria-invalid={reversed || !validMonth(endMonth)}
            disabled={disabled}
          />
        </label>
        <Button type="submit" disabled={disabled || invalid}>
          {pending ? (
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <FileArchive className="h-4 w-4" aria-hidden="true" />
          )}
          {t("firstContext.history.platform.choose")}
        </Button>
      </div>
      {invalid && (
        <p role="alert" className="text-xs text-destructive">
          {t("firstContext.history.errors.history_importer_invalid_month_range")}
        </p>
      )}
      <p className="text-xs leading-5 text-muted-foreground">
        {t("firstContext.history.platform.rangeHint", { timezone })}
      </p>
    </form>
  );
}
