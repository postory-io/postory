"use client";

import { useIntl } from "react-intl";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { PublishPriceNote } from "@/components/post/PublishCostText";
import { TikTokDeclaration } from "@/components/post/TikTokDeclaration";
import { platformName } from "@/lib/platformNames";
import { CancelScheduleDialog } from "./useCancelSchedule";
import type { usePostScheduleActions } from "./usePostScheduleActions";

export function PostScheduleDialogs({ controller }: { controller: ReturnType<typeof usePostScheduleActions> }) {
  const intl = useIntl();
  const { item, holdsPublishedParts, busy, stop, publishOpen, setPublishOpen,
    confirmOpen, setConfirmOpen, skipOpen, setSkipOpen, markDoneOpen, setMarkDoneOpen,
    retryOpen, setRetryOpen, removeOpen, setRemoveOpen, unschedule, lastLive,
    publishPrice, publishPriceFailed, retryPublishPrice, doPublish, doCancel, doSkip, doMarkPublished, doRetry, doRemove, reviewConfirmDialog } = controller;
  const publishNowLabel = intl.formatMessage({ id: "calendar.post_actions.publish_now", defaultMessage: "Publish now" });
  // One delivery: never "Cancel schedule", the whole post's act.
  const network = platformName(item.socialConnectionPlatform, intl.formatMessage({ id: "schedule_section.account_fallback", defaultMessage: "Channel" }));
  const cancelLabel = holdsPublishedParts
    ? intl.formatMessage({ id: "calendar.post_actions.stop_the_rest", defaultMessage: "Stop the rest" })
    : intl.formatMessage({ id: "calendar.post_actions.cancel_on", defaultMessage: "Cancel on {network}" }, { network });
  const skipLabel = intl.formatMessage({ id: "calendar.post_actions.skip_reminder", defaultMessage: "Skip reminder" });
  const retryLabel = intl.formatMessage({ id: "calendar.post_actions.retry", defaultMessage: "Retry" });
  const markPublishedLabel = intl.formatMessage({ id: "calendar.post_actions.mark_published", defaultMessage: "Mark as published" });
  const keepItLabel = intl.formatMessage({ id: "calendar.post_actions.keep_it", defaultMessage: "Keep it" });
  const keepScheduledLabel = intl.formatMessage({ id: "calendar.post_actions.keep_scheduled", defaultMessage: "Keep scheduled" });
  const notNowLabel = intl.formatMessage({ id: "calendar.post_actions.not_now", defaultMessage: "Not now" });

  return <>
      {reviewConfirmDialog}
      <AlertDialog
        open={publishOpen}
        onOpenChange={(next) => {
          if (!busy) setPublishOpen(next);
        }}
      >
        <AlertDialogContent onClick={stop}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "calendar.post_actions.publish_now_title", defaultMessage: "Publish now?" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "calendar.post_actions.publish_now_desc",
                defaultMessage: "This will publish the post immediately instead of at the scheduled time.",
              })}
            </AlertDialogDescription>
            <PublishPriceNote total={publishPrice} failed={publishPriceFailed} onRetry={retryPublishPrice} />
            {item.socialConnectionPlatform === "tiktok" && <TikTokDeclaration branded={false} />}
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>{keepScheduledLabel}</AlertDialogCancel>
            <AlertDialogAction
              disabled={busy || publishPrice === null}
              onClick={(e) => {
                e.preventDefault();
                void doPublish();
              }}
            >
              {publishNowLabel}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog
        open={confirmOpen}
        onOpenChange={(next) => {
          if (!busy) setConfirmOpen(next);
        }}
      >
        <AlertDialogContent onClick={stop}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {holdsPublishedParts
                ? intl.formatMessage({ id: "calendar.post_actions.stop_title", defaultMessage: "Stop the rest of this thread?" })
                : intl.formatMessage({ id: "calendar.post_actions.cancel_on_title", defaultMessage: "Cancel the delivery on {network}?" }, { network })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {holdsPublishedParts
                ? intl.formatMessage(
                    {
                      id: "calendar.post_actions.stop_desc",
                      defaultMessage:
                        "{count, plural, one {# part is} other {# parts are}} already live on the platform and stay up. The rest won't be sent, and the delivery keeps the record of what did go out.",
                    },
                    { count: item.publishedPartCount ?? 0 },
                  )
                // The composer row's words: its Cancel is the same call (`cancelDelivery`).
                : lastLive
                  ? intl.formatMessage({ id: "composer.confirm.cancel_last_desc", defaultMessage: "This is the last scheduled channel, so the post moves to Drafts." })
                  : intl.formatMessage({ id: "composer.confirm.cancel_others_stay_desc", defaultMessage: "Other channels stay scheduled." })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>
              {holdsPublishedParts ? keepItLabel : keepScheduledLabel}
            </AlertDialogCancel>
            <AlertDialogAction
              disabled={busy}
              onClick={(e) => {
                e.preventDefault();
                void doCancel();
              }}
              variant="danger"
            >
              {cancelLabel}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog
        open={skipOpen}
        onOpenChange={(next) => {
          if (!busy) setSkipOpen(next);
        }}
      >
        <AlertDialogContent onClick={stop}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "calendar.post_actions.skip_title", defaultMessage: "Skip this reminder?" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "calendar.post_actions.skip_desc",
                defaultMessage:
                  "It won't be published and will be marked as a missed reminder. It stays on your timeline so you can remove it whenever you like.",
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>
              {intl.formatMessage({ id: "calendar.post_actions.keep_reminder", defaultMessage: "Keep reminder" })}
            </AlertDialogCancel>
            <AlertDialogAction
              disabled={busy}
              onClick={(e) => {
                e.preventDefault();
                void doSkip();
              }}
            >
              {skipLabel}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog
        open={markDoneOpen}
        onOpenChange={(next) => {
          if (!busy) setMarkDoneOpen(next);
        }}
      >
        <AlertDialogContent onClick={stop}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "calendar.post_actions.mark_published_title", defaultMessage: "Mark as published?" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "calendar.post_actions.mark_published_desc",
                defaultMessage:
                  "Use this once you've posted it yourself. It'll be marked as published here — we won't post anything to the platform.",
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>
              {intl.formatMessage({ id: "calendar.post_actions.not_yet", defaultMessage: "Not yet" })}
            </AlertDialogCancel>
            <AlertDialogAction
              disabled={busy}
              onClick={(e) => {
                e.preventDefault();
                void doMarkPublished();
              }}
            >
              {markPublishedLabel}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog
        open={retryOpen}
        onOpenChange={(next) => {
          if (!busy) setRetryOpen(next);
        }}
      >
        <AlertDialogContent onClick={stop}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "calendar.post_actions.retry_title", defaultMessage: "Retry this post?" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "calendar.post_actions.retry_desc",
                defaultMessage:
                  "It will be re-queued and published shortly. If it keeps failing, try reconnecting the channel or editing the post.",
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>{notNowLabel}</AlertDialogCancel>
            <AlertDialogAction
              disabled={busy}
              onClick={(e) => {
                e.preventDefault();
                void doRetry();
              }}
            >
              {retryLabel}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <CancelScheduleDialog cancel={unschedule} />

      <AlertDialog
        open={removeOpen}
        onOpenChange={(next) => {
          if (!busy) setRemoveOpen(next);
        }}
      >
        <AlertDialogContent onClick={stop}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({ id: "calendar.post_actions.remove_title", defaultMessage: "Remove this post?" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "calendar.post_actions.remove_desc",
                defaultMessage: "This permanently deletes the scheduled post. This can't be undone.",
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>{keepItLabel}</AlertDialogCancel>
            <AlertDialogAction
              disabled={busy}
              onClick={(e) => {
                e.preventDefault();
                void doRemove();
              }}
              variant="danger"
            >
              {intl.formatMessage({ id: "calendar.post_actions.remove", defaultMessage: "Remove" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
  </>;
}
