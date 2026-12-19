import type { MessageDescriptor } from "react-intl";

import type { NotificationPreferences } from "@/types/notification-preferences";

/** An email switch of Settings → Notifications beside the account's own alerts. */
export interface LetterPref {
  field: keyof NotificationPreferences;
  title: MessageDescriptor & { id: string; defaultMessage: string };
  description: MessageDescriptor & { id: string; defaultMessage: string };
}

/** The letters a server sends beside the account's alerts, above and below that switch: none, it sends the alerts alone. */
export const LETTERS_BEFORE_ALERTS: LetterPref[] = [];
export const LETTERS_AFTER_ALERTS: LetterPref[] = [];
