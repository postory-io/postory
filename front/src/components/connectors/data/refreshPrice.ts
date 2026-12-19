import type { IntlShape } from "react-intl";

import type { AccountDataRun } from "@/types/accountData";

/** A refresh names no price in this edition: no tooltip, no cost on a run's line. */
export function refreshPriceNote(_intl: IntlShape): false {
  return false;
}

export function runCostLabels(_intl: IntlShape, _run: AccountDataRun): string[] {
  return [];
}
