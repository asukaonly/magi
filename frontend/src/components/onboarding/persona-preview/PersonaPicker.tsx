import { motion } from "framer-motion";
import { Check } from "lucide-react";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { LanguageCode } from "@/api/modules/config";
import { toI18nLanguage } from "@/utils/language";
import { isDemoCompanion } from "@/runtime/demo/companion";
import { useSampleSetup } from "../SampleSetup";
import type { RailItem } from "./personaPreviewModel";
import { PreviewAvatar } from "./PersonaPreviewPrimitives";

interface PersonaPickerProps {
  locale: LanguageCode;
  items: RailItem[];
  activeSeed: string | null;
  disabled: boolean;
  shouldReduceMotion: boolean;
  onSelect: (seedSlug: string) => void;
  onEnter: (item: RailItem, mode: "chat" | "profile") => void;
  onCreate: () => void;
}

export function PersonaPicker({
  locale,
  items,
  activeSeed,
  disabled,
  shouldReduceMotion,
  onSelect,
  onEnter,
  onCreate,
}: PersonaPickerProps): JSX.Element {
  const { t } = useTranslation("onboarding");
  const pickerId = useId();
  const afterSample = useSampleSetup()?.seen;

  return (
    <motion.div
      key="persona-picker"
      className="min-h-0 flex-1 overflow-y-auto"
      initial={
        shouldReduceMotion ? false : { opacity: 0, x: -16 }
      }
      animate={{ opacity: 1, x: 0 }}
      transition={{
        duration: shouldReduceMotion ? 0 : 0.24,
        ease: [0.22, 1, 0.36, 1],
      }}
    >
      <div className="grid grid-cols-2 gap-3 p-1 sm:grid-cols-3 xl:grid-cols-4">
        {items.map((item, index) => {
          const selected = activeSeed === item.slug;
          const lang = item.isCustom ? undefined : toI18nLanguage(locale);
          const nameId = `${pickerId}-name-${index}`;
          const descriptionId = `${pickerId}-description-${index}`;
          const sampleId = !item.isCustom && isDemoCompanion(item.slug)
            ? `${pickerId}-sample-${index}`
            : null;
          return (
            <div
              key={item.slug}
              className={cn(
                "relative flex min-w-0 flex-col items-center gap-1.5 rounded-xl px-4 pt-4 pb-3 [@media(max-height:760px)]:py-2 text-center shadow-[inset_0_0_0_1px_hsl(var(--border)/0.58)] transition-[background-color,box-shadow] duration-200 hover:bg-card hover:shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.35),0_10px_28px_-24px_hsl(var(--shadow-color)/0.3)] motion-reduce:transition-none",
                selected
                  ? "bg-card shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.38)]"
                  : "bg-transparent",
              )}
            >
              <button
                type="button"
                data-testid={`persona-pick-${item.slug}`}
                aria-pressed={selected}
                aria-labelledby={nameId}
                aria-describedby={sampleId ? `${descriptionId} ${sampleId}` : descriptionId}
                disabled={disabled}
                onClick={() => onSelect(item.slug)}
                className="w-full before:absolute before:inset-0 before:rounded-xl focus-visible:outline-hidden focus-visible:before:ring-2 focus-visible:before:ring-ring"
              >
                <span className="relative flex w-full flex-col items-center gap-1.5">
                  <PreviewAvatar name={item.name} avatar={item.avatar} size="lg" />
                  <span lang={lang} id={nameId} className="w-full truncate text-sm font-semibold text-foreground">
                    {item.name}
                  </span>
                  <span
                    id={descriptionId}
                    lang={lang}
                    className={cn("min-h-5 w-full wrap-anywhere text-xs leading-5 text-muted-foreground", item.isCustom && "line-clamp-2")}
                  >
                    {item.description}
                  </span>
                  {sampleId && (
                    <span id={sampleId} className={cn("max-w-full rounded-full px-2.5 py-0.5 text-xs",
                      afterSample && !selected ? "bg-accent text-accent-foreground" : "bg-muted text-muted-foreground")}>
                      {afterSample && !selected
                        ? t("personaPreview.pickSampleCompanion", { name: item.name })
                        : t("personaPreview.sampleCompanion")}
                    </span>
                  )}
                </span>
              </button>
              {selected ? (
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute right-3 top-3 z-10 flex h-5 w-5 items-center justify-center rounded-full bg-primary text-primary-foreground"
                >
                  <Check className="h-3 w-3" />
                </span>
              ) : null}
              <div className="relative mt-auto flex flex-wrap justify-center gap-1">
                {(["chat", "profile"] as const).map((mode) => (
                  <Button
                    key={mode}
                    type="button"
                    size="xs"
                    variant="ghost"
                    aria-describedby={nameId}
                    data-testid={`persona-${mode}-${item.slug}`}
                    disabled={disabled}
                    onClick={() => onEnter(item, mode)}
                    className={mode === "chat" ? "text-primary" : "text-muted-foreground"}
                  >
                    {mode === "chat" ? t("personaPreview.chatAction") : t("personaPreview.profileAction")}
                  </Button>
                ))}
              </div>
            </div>
          );
        })}
        <button
          type="button"
          data-testid="persona-create-custom"
          aria-pressed={false}
          disabled={disabled}
          onClick={onCreate}
          className="group flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-border px-4 py-6 text-center text-muted-foreground transition-colors duration-200 hover:border-primary/45 hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring motion-reduce:transition-none"
        >
          <span className="flex h-16 w-16 items-center justify-center rounded-full bg-muted/70 text-2xl shadow-[inset_0_0_0_1px_hsl(var(--border)/0.65)] transition-colors group-hover:text-foreground">
            +
          </span>
          <span className="text-sm font-semibold">
            {t("personaPreview.createCustom")}
          </span>
        </button>
      </div>
    </motion.div>
  );
}
