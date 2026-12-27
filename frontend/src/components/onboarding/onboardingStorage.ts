import type { CommunicationLanguage } from '@/api/modules/config';
import { centerLocalStorage } from '@/runtime/center-storage';
import { STORAGE_KEYS } from "../../constants/app";
import { isPersonaPreviewRoute } from "./persona-preview/personaPreviewRoute";

export const ONBOARDING_PROGRESS_VERSION = 1;

export function isCommunicationLanguage(value: unknown): value is CommunicationLanguage {
  return value === "auto" || value === "zh" || value === "en";
}

const CREDENTIAL_FIELD_NAMES = new Set([
  "apikey",
  "token",
  "accesstoken",
  "refreshtoken",
  "secret",
  "clientsecret",
  "password",
  "authorization",
  "cookie",
  "privatekey",
  "credential",
  "credentials",
]);

export function stripOnboardingCredentialFields(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map(stripOnboardingCredentialFields);
  }
  if (!value || typeof value !== "object") {
    return value;
  }
  const sanitized: Record<string, unknown> = {};
  for (const [key, nestedValue] of Object.entries(
    value as Record<string, unknown>,
  )) {
    const normalizedKey = key.replace(/[^a-z0-9]/gi, "").toLowerCase();
    if (CREDENTIAL_FIELD_NAMES.has(normalizedKey)) {
      continue;
    }
    sanitized[key] = stripOnboardingCredentialFields(nestedValue);
  }
  return sanitized;
}

export function sanitizeStoredOnboardingProgress(
  serialized: string | null,
): string | null {
  if (!serialized) return null;
  try {
    const parsed = JSON.parse(serialized) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return null;
    }
    if (parsed.version !== ONBOARDING_PROGRESS_VERSION) {
      return null;
    }
    const rawValues = parsed.values;
    if (!rawValues || typeof rawValues !== "object" || Array.isArray(rawValues)) {
      return null;
    }
    const rawPreferences = (rawValues as Record<string, unknown>).preferences;
    if (
      !rawPreferences ||
      typeof rawPreferences !== "object" ||
      Array.isArray(rawPreferences)
    ) {
      return null;
    }
    const language =
      (rawPreferences as Record<string, unknown>).language === "en"
        ? "en"
        : "zh";
    const { revision } = rawValues as Record<string, unknown>;
    const { communication_language } = rawPreferences as Record<string, unknown>;
    const validRevision = typeof revision === "string" && /^[a-f0-9]{64}$/.test(revision);
    // Normalize the four former English preset keys once at the storage boundary.
    const custom = Array.isArray(parsed.customPersonas) && parsed.customPersonas.some(
      (item: unknown) => item && typeof item === "object" && "slug" in item && item.slug === parsed.seedSlug,
    );
    const seedSlug = typeof parsed.seedSlug === "string" && !custom
      ? parsed.seedSlug.replace(/^(xiaoman|qihao|sichen_studio|chichi)_en$/, "$1")
      : parsed.seedSlug;
    return JSON.stringify({
      version: parsed.version,
      current: parsed.current,
      values: {
        revision: validRevision ? revision : undefined,
        preferences: {
          language,
          communication_language: validRevision && isCommunicationLanguage(communication_language)
            ? communication_language : undefined,
        },
      },
      seedSlug,
      customPersonas: stripOnboardingCredentialFields(parsed.customPersonas),
      personaCreationDraft: stripOnboardingCredentialFields(
        parsed.personaCreationDraft,
      ),
      personaPreviewRoute: isPersonaPreviewRoute(parsed.personaPreviewRoute)
        ? parsed.personaPreviewRoute
        : "picker",
      firstContextPluginIds: stripOnboardingCredentialFields(
        parsed.firstContextPluginIds,
      ),
      firstContextCountsByPluginId: stripOnboardingCredentialFields(
        parsed.firstContextCountsByPluginId,
      ),
      firstContextSourceNamesByPluginId: stripOnboardingCredentialFields(
        parsed.firstContextSourceNamesByPluginId,
      ),
      firstContextConnectionIdsByPluginId: stripOnboardingCredentialFields(
        parsed.firstContextConnectionIdsByPluginId,
      ),
      firstContextProgress: stripOnboardingCredentialFields(
        parsed.firstContextProgress,
      ),
    });
  } catch {
    return null;
  }
}

export function sanitizeOnboardingProgressStorage(
  storageKey: string,
): string | null {
  const serialized = centerLocalStorage().getItem(storageKey);
  const sanitized = sanitizeStoredOnboardingProgress(serialized);
  if (sanitized) {
    centerLocalStorage().setItem(storageKey, sanitized);
  } else if (serialized) {
    centerLocalStorage().removeItem(storageKey);
  }
  return sanitized;
}

/** Remove user-authored onboarding content without resetting setup choices. */
export function clearOnboardingContentState(
  storageKey: string = STORAGE_KEYS.ONBOARDING_STATE,
): boolean {
  if (typeof window === "undefined") {
    return true;
  }
  try {
    const raw = centerLocalStorage().getItem(storageKey);
    if (raw === null) {
      return true;
    }
    const sanitized = sanitizeStoredOnboardingProgress(raw);
    if (!sanitized) {
      centerLocalStorage().removeItem(storageKey);
      return centerLocalStorage().getItem(storageKey) === null;
    }
    const snapshot = JSON.parse(sanitized) as Record<string, unknown>;
    const rawFirstContext = snapshot.firstContextProgress;
    const firstContext = rawFirstContext
      && typeof rawFirstContext === "object"
      && !Array.isArray(rawFirstContext)
      ? rawFirstContext as Record<string, unknown>
      : {};
    snapshot.customPersonas = [];
    snapshot.personaCreationDraft = null;
    snapshot.personaPreviewRoute = "picker";
    snapshot.firstContextCountsByPluginId = {};
    snapshot.firstContextSourceNamesByPluginId = {};
    snapshot.firstContextConnectionIdsByPluginId = {};
    snapshot.firstContextProgress = {
      ...firstContext,
      draft: "",
      sessionCreationKey: null,
      sessionId: null,
      turnId: null,
      messageId: null,
      historyImportJobId: null,
      historyPreparedCount: 0,
      submitted: false,
      sendUncertain: false,
      admission: undefined,
    };
    centerLocalStorage().setItem(storageKey, JSON.stringify(snapshot));

    const persisted = JSON.parse(
      centerLocalStorage().getItem(storageKey) || "null",
    ) as Record<string, unknown> | null;
    const persistedFirstContext = persisted?.firstContextProgress;
    if (
      !persisted
      || !Array.isArray(persisted.customPersonas)
      || persisted.customPersonas.length !== 0
      || persisted.personaCreationDraft !== null
      || persisted.personaPreviewRoute !== "picker"
      || !persisted.firstContextCountsByPluginId
      || typeof persisted.firstContextCountsByPluginId !== "object"
      || Array.isArray(persisted.firstContextCountsByPluginId)
      || Object.keys(
        persisted.firstContextCountsByPluginId as Record<string, unknown>,
      ).length !== 0
      || !persistedFirstContext
      || typeof persistedFirstContext !== "object"
      || Array.isArray(persistedFirstContext)
    ) {
      return false;
    }
    const verified = persistedFirstContext as Record<string, unknown>;
    return verified.draft === ""
      && verified.sessionCreationKey === null
      && verified.sessionId === null
      && verified.turnId === null
      && verified.messageId === null
      && verified.historyImportJobId === null
      && verified.historyPreparedCount === 0
      && verified.submitted === false
      && verified.sendUncertain === false;
  } catch {
    return false;
  }
}
