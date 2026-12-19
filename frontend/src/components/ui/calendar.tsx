import * as React from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { enUS, zhCN } from "date-fns/locale";
import { useTranslation } from "react-i18next";
import { DayPicker } from "react-day-picker";

import { cn } from "@/lib/utils";
import { buttonVariants } from "@/components/ui/button";

export type CalendarProps = React.ComponentProps<typeof DayPicker>;

function Calendar({
  className,
  classNames,
  showOutsideDays = true,
  labels,
  locale,
  defaultMonth,
  formatters,
  ...props
}: CalendarProps) {
  const { t, i18n } = useTranslation('app');
  const resolvedLocale = locale ?? (i18n?.language?.startsWith('zh') ? zhCN : enUS);
  const selectedDay = props.mode === 'single' ? props.selected : undefined;
  return (
    <DayPicker
      locale={resolvedLocale}
      defaultMonth={defaultMonth ?? selectedDay}
      labels={{
        labelPrevious: () => t('controls.previousMonth'),
        labelNext: () => t('controls.nextMonth'),
        ...labels,
      }}
      formatters={{
        formatCaption: month => month.toLocaleDateString(resolvedLocale.code, { year: 'numeric', month: 'long' }),
        ...formatters,
      }}
      showOutsideDays={showOutsideDays}
      className={cn("p-3", className)}
      classNames={{
        months: "flex flex-col sm:flex-row space-y-4 sm:space-x-4 sm:space-y-0",
        month: "space-y-4",
        caption: "flex justify-center pt-1 relative items-center",
        caption_label: "text-sm font-medium",
        nav: "space-x-1 flex items-center",
        nav_button: cn(
          buttonVariants({ variant: "outline" }),
          "h-7 w-7 bg-transparent p-0 opacity-50 hover:opacity-100"
        ),
        nav_button_previous: "absolute left-1",
        nav_button_next: "absolute right-1",
        table: "w-full border-collapse space-y-1",
        head_row: "flex",
        head_cell:
          "text-muted-foreground rounded-md w-8 font-normal text-[0.8rem]",
        row: "flex w-full mt-2",
        cell: "h-8 w-8 text-center text-sm p-0 relative focus-within:relative focus-within:z-20",
        day: cn(
          buttonVariants({ variant: "ghost" }),
          "h-8 w-8 p-0 font-normal aria-selected:opacity-100"
        ),
        day_selected:
          "bg-primary text-primary-foreground hover:bg-primary hover:text-primary-foreground focus:bg-primary focus:text-primary-foreground",
        // Today gets a subtle dot under the number (not a filled cell), so the
        // selected-day cell stays the only strong color. Gated on
        // `aria-selected` rather than the day_selected class so the dot
        // suppression doesn't depend on Tailwind's after:* compile order.
        day_today:
          "relative after:absolute after:bottom-0.5 after:left-1/2 after:h-1 after:w-1 after:-translate-x-1/2 after:rounded-full after:bg-foreground/80 after:content-[''] aria-selected:after:hidden",
        day_outside: "text-muted-foreground aria-selected:text-primary-foreground",
        day_disabled: "text-muted-foreground opacity-50",
        day_hidden: "invisible",
        ...classNames,
      }}
      components={{
        IconLeft: () => <ChevronLeft className="h-4 w-4" />,
        IconRight: () => <ChevronRight className="h-4 w-4" />,
      }}
      {...props}
    />
  );
}
Calendar.displayName = "Calendar";

export { Calendar };
