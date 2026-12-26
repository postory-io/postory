"use client"

import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { DeliveryPlanPriceNote } from "@/components/post/PublishCostText"
import { PlatformBadge } from "@/components/ui/platform-badge"
import { usePublicationPrice } from "@/components/post/usePublicationPrice"
import { Hint } from "@/components/ui/tooltip"
import { atHandle, platformName } from "@/lib/platformNames"
import { ReplacesScheduleNote } from "@/components/post/ReplacesScheduleNote"
import { TikTokDeclaration } from "@/components/post/TikTokDeclaration"
import { publicationCost } from "@/lib/publicationCost"

export interface ConfirmDeliveryTarget {
  id: string
  platform: string
  username: string | null
  /** The account's name: its label where it has no @handle (a Telegram chat). */
  name?: string | null
  detail?: string
  /** The parts that go out to this account. */
  parts: readonly string[]
  isReply?: boolean
  /** A delivery queued there gives way to this publish. */
  replacesSchedule?: boolean
  /** The post already went there: this publishes it once more. */
  again?: boolean
  /** A paid partnership on TikTok: its declaration names that policy too. */
  branded?: boolean
}

interface DeliveryPlanConfirmDialogProps {
  open: boolean
  busy: boolean
  immediateTargets: ConfirmDeliveryTarget[]
  fallbackTargetLabel?: string
  onOpenChange: (open: boolean) => void
  onConfirm: () => void
}

function TargetRow({ target }: { target: ConfirmDeliveryTarget }) {
  return (
    <div className="flex items-center gap-2 rounded-md bg-muted/50 px-2.5 py-2 text-sm">
      <PlatformBadge platform={target.platform} size={16} />
      <span className="ltr-run min-w-0 flex-1 truncate">{atHandle(target.username, target.platform, target.name)}</span>
      {target.detail && (
        <Hint content={target.detail} clipped>
          <span className="max-w-[50%] shrink-0 truncate text-[11px] text-muted-foreground">
            {target.detail}
          </span>
        </Hint>
      )}
    </div>
  )
}

export function DeliveryPlanConfirmDialog({
  open,
  busy,
  immediateTargets,
  fallbackTargetLabel,
  onOpenChange,
  onConfirm,
}: DeliveryPlanConfirmDialogProps) {
  const intl = useIntl()
  const description = immediateTargets.length > 0
    ? intl.formatMessage({ id: "composer.delivery_plan.immediate_desc_count", defaultMessage: "This publishes immediately to {count, plural, one {# selected channel} other {# selected channels}}." }, { count: immediateTargets.length })
    : fallbackTargetLabel
      ? intl.formatMessage({ id: "composer.delivery_plan.immediate_desc_target", defaultMessage: "This publishes immediately to {target}." }, { target: fallbackTargetLabel })
      : intl.formatMessage({ id: "composer.delivery_plan.immediate_desc_fallback", defaultMessage: "This publishes immediately to the connected channel." })
  const again = immediateTargets.filter((target) => target.again)
  const tiktok = immediateTargets.filter((target) => target.platform === "tiktok")
  const publishNowLabel = intl.formatMessage({ id: "schedule_row.publish_now", defaultMessage: "Publish now" })
  // The server charges each delivery once it is live: per-account price × the
  // accounts publishing now (its own rule). A free price names nothing.
  const { price, failed, retry } = usePublicationPrice(open)
  const totalCost = price ? (immediateTargets.length ? publicationCost(price, immediateTargets) : price.base) : null

  return (
    <AlertDialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <AlertDialogContent className="max-h-[85dvh] max-w-[calc(100%-2rem)] overflow-y-auto sm:max-w-md">
        <AlertDialogHeader>
          <AlertDialogTitle>
            {intl.formatMessage({ id: "calendar.post_actions.publish_now_title", defaultMessage: "Publish now?" })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {description}
            {immediateTargets.some((target) => target.replacesSchedule) && <>{" "}<ReplacesScheduleNote /></>}
            {again.length > 0 && (
              <>
                {" "}
                {intl.formatMessage(
                  { id: "composer.delivery_plan.again", defaultMessage: "The post already went to {channels}, so it will be there twice." },
                  { channels: intl.formatList(again.map((target) => `${platformName(target.platform, "account")} (${atHandle(target.username, target.platform, target.name)})`)) },
                )}
              </>
            )}
          </AlertDialogDescription>
          <DeliveryPlanPriceNote total={totalCost} failed={failed} onRetry={retry} />
          {immediateTargets.length > 0 && (
            <div className="mt-3 space-y-1.5">
              <p className="text-xs font-medium text-foreground">{publishNowLabel}</p>
              {immediateTargets.map((target) => <TargetRow key={target.id} target={target} />)}
            </div>
          )}
          {tiktok.length > 0 && <TikTokDeclaration branded={tiktok.some((target) => target.branded)} className="mt-3" />}
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>
            {intl.formatMessage({ id: "calendar.post_actions.not_now", defaultMessage: "Not now" })}
          </AlertDialogCancel>
          <AlertDialogAction
            disabled={busy || totalCost === null}
            aria-busy={busy || undefined}
            onClick={(event) => {
              event.preventDefault()
              onConfirm()
            }}
          >
            {busy && <Loader2 className="mr-1.5 size-4 animate-spin" aria-hidden="true" />}
            {publishNowLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
