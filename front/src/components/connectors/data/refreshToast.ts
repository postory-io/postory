import type { IntlShape } from "react-intl";
import { toast } from "sonner";

import { runFinishToastId } from "./dataRunFinishMessage";
import { refreshFinishMessage } from "./refreshRunText";
import type { RefreshOutcome } from "./useChannelRefresh";

/**
 * What a refresh did, said once it lands: "Data updated". A
 * failed run says nothing here: the refresh control names it.
 */
export function announceRefresh(intl: IntlShape, outcome: RefreshOutcome): void {
  const { run } = outcome;
  const message = refreshFinishMessage(intl, run);
  if (message) toast.success(message, { id: runFinishToastId(run.id) });
}
