import type { IntlShape } from "react-intl";
import { toast } from "sonner";

import { ApiError } from "@/services/api";
import { studioMutationError } from "@/lib/studioMutationError";
import { setChatAccounts } from "@/services/sessions";
import type { SessionDetail } from "@/types/session";

/** What changed from one ordered account list to another: a delta, never a replace. */
export function accountsDelta(before: string[], after: string[]): { add: string[]; remove: string[] } {
  return {
    add: after.filter((id) => !before.includes(id)),
    remove: before.filter((id) => !after.includes(id)),
  };
}

/** The server's set moved from `before` to `after`; the composer's unsent pick takes that move too. */
export function mergeServerAccounts(picked: string[], before: string[], after: string[]): string[] {
  const { add, remove } = accountsDelta(before, after);
  const kept = picked.filter((id) => !remove.includes(id));
  return [...kept, ...add.filter((id) => !kept.includes(id))];
}

function refusal(error: unknown, formatMessage: IntlShape["formatMessage"]): string {
  const code = error instanceof ApiError ? error.code : null;
  if (code === "last_account") {
    return formatMessage({ id: "studio.chat_accounts.last", defaultMessage: "A chat needs at least one account." });
  }
  if (code === "too_many_accounts") {
    return formatMessage({ id: "studio.chat_accounts.too_many", defaultMessage: "A chat writes for at most 10 accounts." });
  }
  return studioMutationError(
    error,
    formatMessage({ id: "studio.chat_accounts.failed", defaultMessage: "Couldn't change the chat's accounts." }),
    formatMessage,
  );
}

/**
 * Save "Write for" — the default new posts in this chat go to. Posts already on the board keep
 * their own accounts, so nothing else changes and there is nothing to undo. Resolves to the new session, or null
 * when the server refused (the toast says why).
 */
export async function saveChatDefault({ sessionId, add = [], remove = [], onSession, formatMessage }: {
  sessionId: string;
  add?: string[];
  remove?: string[];
  onSession: (session: SessionDetail) => void;
  formatMessage: IntlShape["formatMessage"];
}): Promise<SessionDetail | null> {
  if (!add.length && !remove.length) return null;
  try {
    const session = await setChatAccounts(sessionId, { add, remove });
    onSession(session);
    return session;
  } catch (error) {
    toast.error(refusal(error, formatMessage));
    return null;
  }
}
