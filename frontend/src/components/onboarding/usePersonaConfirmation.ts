import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { personasApi } from "../../api/modules/personas";
import type { LanguageCode } from "@/api/modules/config";
import {
  isPersonaConflict,
  persistCustomPersona,
  type PersonaSavePoint,
} from "@/components/personality/authoring/persistCustomPersona";
import { errorCode } from "@/components/personality/authoring/personaCreationModel";
import { isReadyPersonaConfig } from "@/utils/personaValidation";
import type { CustomPersonaDraft } from "./PersonaPreviewChat";

const PERSONA_SETUP_TIMEOUT_MS = 15_000;

class PersonaConfirmationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PersonaConfirmationError";
  }
}

class PersonaConfirmationCancelledError extends Error {
  constructor() {
    super("Persona confirmation was superseded");
    this.name = "PersonaConfirmationCancelledError";
  }
}

function withTimeout<T>(
  promise: Promise<T>,
  timeoutMs: number,
  message: string,
): Promise<T> {
  let timeoutId: number | undefined;
  const timeoutPromise = new Promise<T>((_, reject) => {
    timeoutId = window.setTimeout(() => {
      reject(new PersonaConfirmationError(message));
    }, timeoutMs);
  });
  return Promise.race([promise, timeoutPromise]).finally(() => {
    if (timeoutId !== undefined) {
      window.clearTimeout(timeoutId);
    }
  });
}

interface UsePersonaConfirmationOptions {
  seedSlug: string | null;
  seedLocale: LanguageCode;
  selectedCustomPersona: CustomPersonaDraft | null;
}

export function usePersonaConfirmation({
  seedSlug,
  seedLocale,
  selectedCustomPersona,
}: UsePersonaConfirmationOptions) {
  const { t } = useTranslation("onboarding");
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState<{
    fingerprint: string;
    personaId: string;
  } | null>(null);
  const requestIdRef = useRef(0);
  const inFlightRef = useRef(false);
  const fingerprint = useMemo(
    () =>
      seedSlug
        ? JSON.stringify([
            seedSlug,
            selectedCustomPersona?.personaId ?? null,
            selectedCustomPersona?.config ?? null,
            selectedCustomPersona?.referenceDossier ?? null,
            selectedCustomPersona?.revision ?? null,
          ])
        : null,
    [seedSlug, selectedCustomPersona],
  );
  const currentFingerprintRef = useRef(fingerprint);
  currentFingerprintRef.current = fingerprint;

  useEffect(
    () => () => {
      requestIdRef.current += 1;
      inFlightRef.current = false;
    },
    [],
  );

  const invalidate = useCallback(() => {
    requestIdRef.current += 1;
    inFlightRef.current = false;
    setConfirming(false);
    setError(null);
    setConfirmed(null);
  }, []);

  const confirm = useCallback(
    async (persistSelection: (saved: PersonaSavePoint) => void): Promise<boolean> => {
      const selectedFingerprint = fingerprint;
      const selectedSlug = seedSlug;
      const customDraft = selectedCustomPersona;

      if (!selectedFingerprint || !selectedSlug) {
        requestIdRef.current += 1;
        inFlightRef.current = false;
        setConfirming(false);
        setConfirmed(null);
        setError(t("messages.personaSelectionRequired"));
        return false;
      }
      if (confirmed?.fingerprint === selectedFingerprint) {
        return true;
      }
      if (inFlightRef.current) {
        return false;
      }

      const requestId = ++requestIdRef.current;
      inFlightRef.current = true;
      setConfirming(true);
      setError(null);
      setConfirmed(null);

      const assertCurrentRequest = () => {
        if (
          requestId !== requestIdRef.current ||
          currentFingerprintRef.current !== selectedFingerprint
        ) {
          throw new PersonaConfirmationCancelledError();
        }
      };

      const runConfirmation = async () => {
        let personaId: string;
        if (customDraft) {
          if (!isReadyPersonaConfig(customDraft.config)) {
            throw new PersonaConfirmationError(t("personaPreview.incompleteDraft"));
          }
          const revision = customDraft.revision ?? 1;
          const snapshot = await persistCustomPersona({
            ...customDraft,
            locale: customDraft.authoringLocale ?? seedLocale,
            revision,
          });
          assertCurrentRequest();
          persistSelection({ revision, updatedAt: snapshot.updated_at });
          personaId = customDraft.personaId;
        } else {
          await personasApi.seed(seedLocale);
          assertCurrentRequest();
          const listResult = await personasApi.list();
          assertCurrentRequest();
          const builtin = (listResult.data || []).find(
            (persona) =>
              persona.is_builtin === true &&
              persona.seed_slug === selectedSlug,
          );
          if (!builtin) {
            throw new PersonaConfirmationError(
              t("messages.personaUnavailable"),
            );
          }
          personaId = builtin.persona_id;
        }

        const activated = await personasApi.setActive(personaId);
        assertCurrentRequest();
        if (activated.persona_id !== personaId) {
          throw new PersonaConfirmationError(
            t("messages.personaActivationFailed"),
          );
        }
        return personaId;
      };

      try {
        const personaId = await withTimeout(
          runConfirmation(),
          PERSONA_SETUP_TIMEOUT_MS,
          t("messages.personaSetupTimedOut"),
        );
        assertCurrentRequest();
        inFlightRef.current = false;
        setConfirming(false);
        setError(null);
        setConfirmed({ fingerprint: selectedFingerprint, personaId });
        return true;
      } catch (caught: unknown) {
        if (
          caught instanceof PersonaConfirmationCancelledError ||
          requestId !== requestIdRef.current ||
          currentFingerprintRef.current !== selectedFingerprint
        ) {
          return false;
        }
        requestIdRef.current += 1;
        inFlightRef.current = false;
        setConfirming(false);
        setConfirmed(null);
        setError(
          caught instanceof PersonaConfirmationError
            ? caught.message
            : errorCode(caught) === "PERSONA_REFERENCE_CHECK_FAILED"
              ? t("personaPreview.reference.saveBlocked")
              : isPersonaConflict(caught)
                ? t("messages.personaSaveConflict")
                : t("messages.personaActivationFailed"),
        );
        return false;
      }
    },
    [
      confirmed,
      fingerprint,
      seedLocale,
      seedSlug,
      selectedCustomPersona,
      t,
    ],
  );

  return {
    confirmedPersonaId: confirmed?.fingerprint === fingerprint ? confirmed.personaId : null,
    confirming,
    error,
    invalidate,
    confirm,
  };
}
