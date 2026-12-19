"use client";

import { useState } from "react";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import { apiErrorText } from "@/lib/apiErrorText";
import { ApiError, isLimitError } from "@/services/api";
import { createApiKey, type ApiKey } from "@/services/apiKeys";

export interface ShownKey {
  name: string;
  secret: string;
  rotated: boolean;
}

/** The server refused a rotation because a sign-out everywhere stopped the key. */
export function isApiKeyStopped(error: unknown): boolean {
  return error instanceof ApiError && error.code === "api_key_stopped";
}

/**
 * A key action's refusal in the app's language: the key cap and a stopped
 * key's rotation by their codes (`api_key_limit`, `copies_limit`, `api_key_stopped`,
 * `back/app/services/api_keys.py`), anything else as the
 * action's own line with the server's reason under it (`apiErrorText`: English
 * reads the server's sentence, another language its catalogue line). A refusal
 * the app-wide dialog already answers (a plan is needed) says nothing here.
 */
export function apiKeyErrorToast(error: unknown, fallback: string, intl: IntlShape) {
  if (isLimitError(error)) return;
  if (error instanceof ApiError && error.code === "api_key_limit") {
    const limit = error.body?.limit;
    toast.error(
      intl.formatMessage(
        { id: "mcp.keys.limit_reached", defaultMessage: "You already have {limit, plural, one {# API key} other {# API keys}}. Revoke one to create another." },
        { limit: typeof limit === "number" ? limit : 10 },
      ),
    );
    return;
  }
  if (error instanceof ApiError && error.code === "copies_limit") {
    const limit = error.body?.limit;
    toast.error(
      intl.formatMessage(
        { id: "mcp.keys.copies_limit", defaultMessage: "You already have {limit, plural, one {# key} other {# keys}} for your own copies. Revoke one to create another." },
        { limit: typeof limit === "number" ? limit : 3 },
      ),
    );
    return;
  }
  if (isApiKeyStopped(error)) {
    toast.error(
      intl.formatMessage({
        id: "mcp.keys.stopped",
        defaultMessage: "This key stopped working when you signed out everywhere or changed your password. Create a new one.",
      }),
    );
    return;
  }
  toast.error(fallback, { description: apiErrorText(error, intl) });
}

/**
 * Create a key and hold its plaintext for the one time it is shown — the flow
 * Settings → API keys and the /welcome "Connect your AI" step share, so both
 * create the same grant (`back/app/services/api_keys.py`) and say the same
 * error. The secret lives only in `shown` until `setShown(null)`.
 */
export function useCreateApiKey(onCreated?: (key: ApiKey) => void) {
  const intl = useIntl();
  const [creating, setCreating] = useState(false);
  const [shown, setShown] = useState<ShownKey | null>(null);

  const create = async (name: string, scopes: string[], kind?: "api_key" | "copy_key"): Promise<boolean> => {
    setCreating(true);
    try {
      const created = await (kind ? createApiKey(name, scopes, kind) : createApiKey(name, scopes));
      onCreated?.(created.key);
      setShown({ name: created.key.name, secret: created.secret, rotated: false });
      return true;
    } catch (error) {
      apiKeyErrorToast(error, intl.formatMessage({ id: "mcp.keys.create_error", defaultMessage: "Could not create the key." }), intl);
      return false;
    } finally {
      setCreating(false);
    }
  };

  return { creating, shown, setShown, create };
}
