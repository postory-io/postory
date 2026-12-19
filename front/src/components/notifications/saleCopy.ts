import type { IntlShape } from "react-intl";

import type { NotificationCopy, Params } from "@/components/notifications/copyParts";

/**
 * The words of a row about plans, credits and payments, by its copy key: none in this edition, which sells neither.
 * `undefined`: not such a row (the open rows word it); null: such a row this does not know, which shows its stored text.
 */
export function saleCopy(key: string, params: Params, intl: IntlShape): NotificationCopy | null | undefined {
  void key;
  void params;
  void intl;
  return undefined;
}

/** Why a publish failed, for a failure about plans or credits: none here. */
export function saleFailureReason(code: string | null, intl: IntlShape): string | null {
  void code;
  void intl;
  return null;
}
