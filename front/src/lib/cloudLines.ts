import type { ReactNode } from "react";
import type { IntlShape, MessageDescriptor } from "react-intl";

/**
 * Words only a server that sells plans makes true: a refusal of a plan bought or changed, a trial's cap, a channel
 * paused or hidden over a plan's room, a payment. A server of one's own has none of those states (the plain halves of
 * `back/app/services/access.py` and `plan_limits/` never answer them), so here every line is absent: a caller shows
 * nothing, or what it shows for a case it does not know. The words are the cloud's half at this path.
 */

type Format = IntlShape["formatMessage"];
type Line = (format: Format) => string;

export interface CloudLines {
  publishPlanNeeded?: Line;
  videoTrialLimit?: Line;
  videoPlanLimit?: Line;
  imageTrialLimit?: Line;
  imageTrialPrice?: (format: Format, max: number) => string;
  replyTrialLimit?: Line;
  calendarGate?: (format: Format) => { title: string; message: string };
  deleteSubscriptionWarning?: Line;
  restrictedSubscriptionPaused?: Line;
  channelUnpaid?: Line;
  profileReadOnlyUnpaid?: (format: Format) => ReactNode;
  feedPausedPlan?: Line;
  feedWaitPlan?: Line;
  feedCheckWaitPlan?: (format: Format, fresh: number, waiting: number) => string;
  feedAccountsPaused?: (format: Format, accounts: string) => string;
  feedEntryAccountSuspended?: Line;
  channelsPlanFull?: (format: Format, limit: number) => string;
  webhookOffPlan?: Line;
  setLabelsSkipped?: Line;
  autoPlugNoPlan?: Line;
  channelsHidden?: (format: Format, count: number) => string;
  composerChannelsHidden?: (format: Format, count: number) => string;
  heldPlanPaused?: Line;
  heldOverPlanLimit?: Line;
  rowHoldPlanPaused?: Line;
  accountOverPlanLimit?: Line;
}

export const cloudLines: CloudLines = {};

/** Why Telegram did not connect, when the reason is the account's plan (`TelegramConnectModal`). */
export const CLOUD_TELEGRAM_FAILURES: Readonly<Record<string, MessageDescriptor>> = {};
