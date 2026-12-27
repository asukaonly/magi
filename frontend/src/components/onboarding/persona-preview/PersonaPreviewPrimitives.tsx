import { useState } from "react";
import { cn } from "@/lib/utils";
import { ProtectedImage } from "@/components/media/ProtectedImage";
import { personasApi } from "../../../api/modules/personas";

export function PreviewAvatar({
  name,
  avatar,
  size = "md",
}: {
  name: string;
  avatar?: string;
  size?: "md" | "lg";
}): JSX.Element {
  const [failed, setFailed] = useState(false);
  const url = avatar ? personasApi.getAvatarUrl(avatar) : "";
  const initial = name.trim().charAt(0).toUpperCase() || "?";
  const boxClass = size === "lg" ? "size-16 [@media(max-height:760px)]:size-12" : "h-10 w-10";
  const textClass = size === "lg" ? "text-lg" : "text-sm";

  if (!url || failed) {
    return (
      <span
        className={cn(
          "flex shrink-0 items-center justify-center rounded-full bg-muted font-semibold text-muted-foreground",
          boxClass,
          textClass,
        )}
      >
        {initial}
      </span>
    );
  }
  return (
    <ProtectedImage
      src={url}
      alt=""
      eager
      onError={() => setFailed(true)}
      onProtectedAccessError={() => setFailed(true)}
      className={cn(
        "shrink-0 rounded-full object-cover",
        boxClass,
      )}
    />
  );
}

export function TypingDots({
  shouldReduceMotion,
  label,
}: {
  shouldReduceMotion: boolean;
  label: string;
}): JSX.Element {
  return (
    <span
      className="flex items-center gap-1.5 py-0.5"
      role="status"
      aria-label={label}
    >
      {[0, 180, 360].map((delay) => (
        <span
          key={delay}
          aria-hidden
          className="block h-1.5 w-1.5 rounded-full bg-muted-foreground/70"
          style={
            shouldReduceMotion
              ? undefined
              : {
                  animation: `magiPendingDot 1.2s ease-in-out ${delay}ms infinite`,
                }
          }
        />
      ))}
    </span>
  );
}
