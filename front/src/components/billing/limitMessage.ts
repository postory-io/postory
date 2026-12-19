import type { IntlShape } from "react-intl";

import type { LimitErrorDetail } from "@/services/api";

/** A refusal here is the server's own sentence: no plan or trial of ours stands behind it. */
export function trialLimitMessage(_intl: IntlShape, detail: LimitErrorDetail): string {
  return detail.upgrade_message ?? "";
}

export function planLimitMessage(_intl: IntlShape, detail: LimitErrorDetail): string {
  return detail.upgrade_message ?? "";
}

export function biggerPlanOf(_detail: LimitErrorDetail | null): string | boolean {
  return false;
}

export function limitRefusalLine(_intl: IntlShape, _detail: LimitErrorDetail): { text: string; closed?: boolean } | null {
  return null;
}
