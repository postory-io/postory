import type { IntlShape } from "react-intl";
import { toast } from "sonner";
import type { PublishTaskStatus } from "@/services/publish-tasks";
import type { DeliveryStage, NextPart } from "@/types/scheduled-post";
import { platformName } from "@/components/connectors/processingIssue";
import { platformName as networkName } from "@/lib/platformNames";

/** While a thread waits this long or more for its next part, its status is
 *  read this often — not every two seconds for the whole delay. */
export const WAITING_POLL_INTERVAL = 30_000;

/** Tasks whose thread is part-way out, its next part waiting for its delay (D01):
 *  the status read answers them `processing` with `next_part_at`; and uploads the
 *  network takes over several runs (`delivery_stage`), soonest first. */
export function waitingTasks(tasks: PublishTaskStatus[]): PublishTaskStatus[] {
  const at = (task: PublishTaskStatus) => (task.next_part_at ? Date.parse(task.next_part_at) : 0);
  return tasks
    .filter((task) => task.status === "processing" && (!!task.next_part_at || !!task.delivery_stage))
    .sort((a, b) => at(a) - at(b));
}

/** What a delivery the network takes over several runs is doing (`delivery_stage`):
 *  "Uploading to YouTube…", "YouTube is processing the video…", or its wait for an upload limit. */
export function transferStageMessage(intl: IntlShape, task: PublishTaskStatus): string | null {
  return deliveryStageMessage(intl, task.delivery_stage, task.platform)
}

/** The same words for any delivery row: a scheduled one's `deliveryStage` too (the calendar's). */
export function deliveryStageMessage(
  intl: IntlShape, stage: DeliveryStage | null | undefined, platformId: string | null | undefined,
): string | null {
  if (!stage) return null
  const platform = networkName(platformId)
  switch (stage) {
    case "uploading":
      return intl.formatMessage({ id: "publish.toast.transfer_uploading", defaultMessage: "Uploading to {platform}…" }, { platform })
    case "processing":
      return intl.formatMessage({ id: "publish.toast.transfer_processing", defaultMessage: "{platform} is processing the video…" }, { platform })
    case "daily_limit":
      return intl.formatMessage({ id: "publish.toast.transfer_daily_limit", defaultMessage: "Waiting for {platform}'s daily upload limit" }, { platform })
    case "account_limit":
      return intl.formatMessage({ id: "publish.toast.transfer_account_limit", defaultMessage: "Waiting for this channel's {platform} upload limit" }, { platform })
    default:
      return null
  }
}

/** "Part 1 of 2 published — next part at 21:35" for the waiting task due first; an
 *  upload the network takes over several runs says its stage instead. */
export function threadWaitingMessage(intl: IntlShape, task: PublishTaskStatus, now = new Date()): string {
  const stage = transferStageMessage(intl, task)
  if (stage) return stage
  return nextPartAtMessage(
    intl, { published: task.published_part_count ?? 1, parts: task.part_count ?? 2, at: task.next_part_at! }, now,
  );
}

/** "Part 1 of 2 published — next part at 21:35": the status in full of a thread waiting between parts. */
export function nextPartAtMessage(intl: IntlShape, part: NextPart, now = new Date()): string {
  const time = clockOrDay(intl, part.at, now);
  return intl.formatMessage(
    {
      id: "publish.toast.thread_waiting",
      defaultMessage: "Part {published} of {parts} published — next part at {time}",
    },
    { published: part.published, parts: part.parts, time },
  );
}

/** "Comment goes out at 21:35": a comment added to a post that is already out. */
export function commentAtMessage(intl: IntlShape, part: NextPart, now = new Date()): string {
  return intl.formatMessage(
    { id: "posts.add_comment.goes_at", defaultMessage: "The comment goes out at {time}" }, { time: clockOrDay(intl, part.at, now) },
  );
}

/** The time today, the day and time past it. */
function clockOrDay(intl: IntlShape, iso: string, now: Date): string {
  const at = new Date(iso);
  const sameDay = at.toDateString() === now.toDateString();
  return sameDay
    ? intl.formatTime(at, { hour: "numeric", minute: "2-digit" })
    : intl.formatDate(at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

/** The wait a publish's toast lets go of: every delivery not finished yet stands between two
 *  parts of its thread, or holds for an upload limit — minutes to hours in which nothing
 *  happens. The post's card and its chat say when the next part goes (ten
 *  threads would hold ten toasts open). The one due first; null while anything is being sent. */
export function longWait(tasks: PublishTaskStatus[]): PublishTaskStatus | null {
  const open = tasks.filter((task) => task.status === "processing");
  const waits = (task: PublishTaskStatus) => (task.delivery_stage
    ? task.delivery_stage === "daily_limit" || task.delivery_stage === "account_limit"
    : !!task.next_part_at);
  return open.length > 0 && open.every(waits) ? waitingTasks(open)[0] : null;
}

/** What each waiting delivery stands at: it changes when a part goes out, and the cards read again. */
export function waitMark(tasks: PublishTaskStatus[]): string {
  return waitingTasks(tasks).map((task) => `${task.task_id}:${task.published_part_count ?? 0}:${task.next_part_at ?? ""}`).join("|");
}

/** The toast's last word on such a wait: it says how it stands and closes by itself. */
export function toastLongWait(intl: IntlShape, task: PublishTaskStatus, toastId: string | number) {
  toast.info(threadWaitingMessage(intl, task), { id: toastId, duration: 6000, closeButton: true });
}

/** When to read a waiting batch again: at its next part, but at least every
 *  {@link WAITING_POLL_INTERVAL}. */
export function nextWaitingPoll(task: PublishTaskStatus, now = Date.now()): number {
  if (!task.next_part_at) return longWait([task]) ? now + WAITING_POLL_INTERVAL : now;
  return Math.min(Date.parse(task.next_part_at), now + WAITING_POLL_INTERVAL);
}

/** A batch's end with a failure, when a failed thread had parts out already (its
 *  `published_part_count`): "Part 1 of 2 went out on X, part 2 failed" for one
 *  delivery, else the counts naming how many failed ones are part-way out. Null
 *  when no failed delivery has a part out (the plain "{done} published, {failed} failed"). */
export function partialThreadMessage(
  intl: IntlShape, completed: PublishTaskStatus[], failed: PublishTaskStatus[],
): string | null {
  const partial = failed.filter((task) => (task.published_part_count ?? 0) > 0);
  if (partial.length === 0) return null;
  if (failed.length === 1 && completed.length === 0) {
    const [task] = partial;
    const published = task.published_part_count ?? 1;
    return intl.formatMessage(
      { id: "publish.toast.thread_part_failed", defaultMessage: "Part {published} of {parts} went out on {platform}, part {next} failed" },
      { published, parts: Math.max(task.part_count ?? 0, published + 1), next: published + 1, platform: platformName(task.platform) },
    );
  }
  return intl.formatMessage(
    { id: "publish.toast.partial_threads", defaultMessage: "{done} published, {failed} failed — {partial} of them part-way out" },
    { done: completed.length, failed: failed.length, partial: partial.length },
  );
}
