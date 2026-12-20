import type { IntlShape } from "react-intl";

/** The conflict modal's words when no other account's sign-in can be named: who to ask: whoever runs this server. */
export function conflictBody(intl: IntlShape, ...[]: [reason?: string]): string {
  return intl.formatMessage({
    id: "connectors.conflict.body_server",
    defaultMessage:
      "This channel is already connected to Postory. If this wasn't you, or if you use multiple Postory accounts and need the same channel connected to more than one, ask whoever runs this Postory server.",
  });
}
