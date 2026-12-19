/** How many accounts one browser remembers: MAX_ACCOUNTS for everyone, whoever they are. */
import type { IntlShape } from "react-intl";

import type { StoredAccount } from "@/services/storedAccounts";

/** Whether the accounts a browser holds lift its cap: never. */
export function liftsAccountCap(accounts: readonly StoredAccount[]): boolean {
  void accounts;
  return false;
}

/** The add-account banner's line for a browser whose cap is lifted. */
export function liftedCapHint(intl: IntlShape): string {
  void intl;
  return "";
}
