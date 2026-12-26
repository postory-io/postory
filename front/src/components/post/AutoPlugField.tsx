"use client"

import { useState } from "react"
import { X, Zap } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { AutoPlugChip } from "@/components/post/AutoPlugChip"
import { AUTO_PLUG_DEFAULT, AUTO_PLUG_MAX_LIKES as MAX_LIKES, AUTO_PLUG_WINDOWS, autoPlugToSave } from "@/components/post/autoPlug"
import { composerErrorText } from "@/components/post/composerApiMessage"
import { accountCharHardLimit, accountPostLength, accountPublishCharLimit, strictestTextLimit } from "@/components/post/sessionPostLimits"
import { xLongHint } from "@/components/post/NetworkCounters"
import { Hint } from "@/components/ui/tooltip"
import { networkName, type CapabilityGate } from "@/lib/capabilities"
import { postLength } from "@/lib/postLength"
import { updateAutoPlug } from "@/services/posts"
import type { ConnectorResponse } from "@/types/connector"
import type { AutoPlug, AutoPlugRun } from "@/types/post"
import { accountLabel } from "@/lib/platformNames"

const samePlug = (a: AutoPlug | null, b: AutoPlug | null) => JSON.stringify(autoPlugToSave(a)) === JSON.stringify(autoPlugToSave(b))

interface AutoPlugFieldProps {
  /** The composer's plug (a post not yet out): saved with the post. */
  value: AutoPlug | null
  onChange: (value: AutoPlug | null) => void
  /** The accounts the post goes to: the reply is counted against the strictest that takes it. */
  connectors: ConnectorResponse[]
  /** Each delivery's run: with one, the plug is the post's that went out — saved on its own while one watches. */
  runs?: AutoPlugRun[]
  postId?: string | null
  replyGate: CapabilityGate<ConnectorResponse>
  repostGate: CapabilityGate<ConnectorResponse>
  disabled?: boolean
  onClose: () => void
}

/**
 * Auto-plug: when the post gets N likes within a window, Postory replies under
 * part 1 and/or reposts it, once. Before the post goes out it is saved with
 * the post; after, it is changed here on its own until a delivery fires, then
 * it reads as what each delivery did.
 */
export function AutoPlugField({ value, onChange, connectors, runs = [], postId, replyGate, repostGate, disabled, onClose }: AutoPlugFieldProps) {
  const intl = useIntl()
  const { formatMessage, formatNumber, formatList } = intl
  const live = runs.length > 0
  const [liveRuns, setLiveRuns] = useState(runs)
  const [saved, setSaved] = useState<AutoPlug | null>(value)
  const [draft, setDraft] = useState<AutoPlug | null>(value)
  const [saving, setSaving] = useState(false)
  const watching = liveRuns.some((run) => run.status === "watching")
  const readOnly = live && !watching
  const plug = (live ? draft : value) ?? AUTO_PLUG_DEFAULT
  const set = (next: Partial<AutoPlug>) => (live ? setDraft : onChange)({ ...plug, ...next })

  const takesReply = connectors.filter((connector) => !replyGate.affected.some((a) => a.id === connector.id))
  // Counted as the main editor counts: against what each account is written
  // for (X 280 while its tier is unread), amber past it; refused past what it
  // publishes (an X account that may have Premium: 25,000), red.
  const measure = strictestTextLimit(takesReply, [plug.reply], accountCharHardLimit)
  const limit = measure && Number.isFinite(measure.limit) ? measure.limit : null
  const count = measure?.count ?? postLength(null, plug.reply)
  const over = takesReply.some((connector) => accountPostLength(connector, plug.reply) > accountPublishCharLimit(connector))
  const long = !over && limit !== null && count > limit
  const noAction = !plug.reply.trim() && !plug.repost
  const handleOf = (id: string) => {
    const connector = connectors.find((item) => item.id === id)
    return connector?.platform_username ? accountLabel(connector) : null
  }

  const windowLabel = (minutes: number) => minutes <= 1440
    ? formatMessage({ id: "auto_plug.window.hours", defaultMessage: "{count, plural, one {# hour} other {# hours}}" }, { count: minutes / 60 })
    : formatMessage({ id: "auto_plug.window.days", defaultMessage: "{count, plural, one {# day} other {# days}}" }, { count: minutes / 1440 })

  const save = async (next: AutoPlug | null) => {
    if (!postId) return
    setSaving(true)
    try {
      const post = await updateAutoPlug(postId, autoPlugToSave(next))
      setSaved(post.autoPlug ?? null)
      setDraft(post.autoPlug ?? null)
      setLiveRuns(post.autoPlugRuns ?? [])
      toast.success(next
        ? formatMessage({ id: "auto_plug.toast.saved", defaultMessage: "Auto-plug saved" })
        : formatMessage({ id: "auto_plug.toast.removed", defaultMessage: "Auto-plug removed" }))
      if (!next) onClose()
    } catch (err) {
      toast.error(composerErrorText(err, formatMessage({ id: "auto_plug.toast.save_failed", defaultMessage: "Couldn't save the Auto-plug. Try again." }), formatMessage, intl.locale))
    } finally {
      setSaving(false)
    }
  }

  const remove = () => {
    if (live) void save(null)
    else {
      onChange(null)
      onClose()
    }
  }

  // Removed after it went out: nothing left to show.
  if (live && !saved && !watching) return null
  const off = disabled || readOnly || saving
  const refusedNote = (gate: CapabilityGate<ConnectorResponse>, on: boolean) => on && !gate.allowed ? gate.reason : null
  // A mixed selection: the networks that take neither action, named beside the ones it runs on.
  const takesNone = (connector: ConnectorResponse) =>
    replyGate.affected.some((a) => a.id === connector.id) && repostGate.affected.some((a) => a.id === connector.id)
  const runsOn = [...new Set(connectors.filter((c) => !takesNone(c)).map((c) => networkName(c.platform)))]
  const leftOut = [...new Set(connectors.filter(takesNone).map((c) => networkName(c.platform)))]
    .filter((network) => !runsOn.includes(network))
  const onlyOn = runsOn.length > 0 && leftOut.length > 0
  const refused = refusedNote(replyGate, !!plug.reply.trim()) ?? refusedNote(repostGate, plug.repost)

  return (
    <div className="mt-3 border-t border-border/60 pt-3" data-testid="auto-plug">
      <div className="mb-2 flex items-center gap-2">
        <span className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <Zap className="size-3.5" />
          {formatMessage({ id: "auto_plug.title", defaultMessage: "Auto-plug" })}
        </span>
        {!readOnly && (
          <button
            type="button"
            onClick={remove}
            disabled={disabled || saving}
            aria-label={formatMessage({ id: "auto_plug.remove", defaultMessage: "Remove the Auto-plug" })}
            className="tap-target ml-auto inline-flex size-6 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground cursor-pointer"
          >
            <X className="size-3.5" />
          </button>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 text-sm text-foreground">
        <span>{formatMessage({ id: "auto_plug.when", defaultMessage: "When this post gets" })}</span>
        <Input
          type="number"
          inputMode="numeric"
          min={1}
          max={MAX_LIKES}
          value={plug.minLikes ? String(plug.minLikes) : ""}
          onChange={(e) => set({ minLikes: Math.min(MAX_LIKES, Number.parseInt(e.target.value, 10) || 0) })}
          onBlur={() => { if (plug.minLikes < 1) set({ minLikes: 1 }) }}
          disabled={off}
          aria-label={formatMessage({ id: "auto_plug.likes_label", defaultMessage: "Likes" })}
          data-testid="auto-plug-likes"
          className="h-8 w-20 px-2 text-sm md:text-sm"
        />
        <span>
          {formatMessage(
            { id: "auto_plug.likes_within", defaultMessage: "{count, plural, one {like within} other {likes within}}" },
            { count: plug.minLikes || 0 },
          )}
        </span>
        <Select value={String(plug.windowMinutes)} disabled={off} onValueChange={(next) => set({ windowMinutes: Number(next) })}>
          <SelectTrigger
            size="sm"
            aria-label={formatMessage({ id: "auto_plug.window_label", defaultMessage: "Time window" })}
            data-testid="auto-plug-window"
            className="w-auto min-w-0 gap-1.5 rounded-md px-2.5 text-sm md:text-sm"
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {AUTO_PLUG_WINDOWS.map((minutes) => (
              <SelectItem key={minutes} value={String(minutes)}>{windowLabel(minutes)}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <p className="mt-3 text-[11px] text-muted-foreground">
        {formatMessage({ id: "auto_plug.reply_with", defaultMessage: "Reply with" })}
      </p>
      <Textarea
        value={plug.reply}
        onChange={(e) => set({ reply: e.target.value })}
        disabled={off || !replyGate.allowed}
        aria-invalid={over || undefined}
        aria-label={formatMessage({ id: "auto_plug.reply_with", defaultMessage: "Reply with" })}
        data-testid="auto-plug-reply"
        placeholder={formatMessage({ id: "auto_plug.reply_placeholder", defaultMessage: "A link, an offer, your next post…" })}
        className="min-h-[56px] field-sizing-content resize-none border-0 bg-transparent p-0 text-md md:text-md leading-relaxed shadow-none focus-visible:ring-0"
      />
      <div className="mt-1 flex items-center justify-between gap-2">
        <label className={cn("flex items-center gap-2 text-sm text-foreground", off || !repostGate.allowed ? "opacity-60" : "cursor-pointer")}>
          <Checkbox
            checked={plug.repost}
            disabled={off || !repostGate.allowed}
            data-testid="auto-plug-repost"
            onCheckedChange={(next) => set({ repost: next === true })}
          />
          {formatMessage({ id: "auto_plug.repost", defaultMessage: "Repost it" })}
        </label>
        <Hint content={long && measure?.platform === "x" && limit !== null ? xLongHint(intl, limit) : null}>
          <span
            data-testid="auto-plug-count"
            data-tone={over ? "over" : long ? "long" : "ok"}
            className={cn("ltr-run shrink-0 text-xs tabular-nums", over ? "font-medium text-block-text" : long ? "text-wait-text" : "text-muted-foreground")}
          >
            {limit !== null ? `${formatNumber(count)} / ${formatNumber(limit)}` : formatNumber(count)}
          </span>
        </Hint>
      </div>
      {onlyOn && !readOnly && (
        <p data-testid="auto-plug-only-on" className="mt-1.5 text-[11px] text-muted-foreground">
          {formatMessage(
            {
              id: "auto_plug.only_on",
              defaultMessage: "Auto-plug runs on {networks} only — {refused} {count, plural, one {doesn't} other {don't}} allow it.",
            },
            {
              networks: formatList(runsOn, { type: "conjunction" }),
              refused: formatList(leftOut, { type: "conjunction" }),
              count: leftOut.length,
            },
          )}
        </p>
      )}
      {refused ? (
        <p role="alert" data-testid="auto-plug-refused" className="mt-1.5 text-[11px] text-block-text">{refused}</p>
      ) : !readOnly && noAction ? (
        <p data-testid="auto-plug-no-action" className="mt-1.5 text-[11px] text-muted-foreground">
          {formatMessage({ id: "auto_plug.no_action", defaultMessage: "Add a reply or tick Repost it." })}
        </p>
      ) : onlyOn ? null : !live ? (
        <p className="mt-1.5 text-[11px] text-muted-foreground">
          {formatMessage({ id: "auto_plug.hint", defaultMessage: "Postory checks the likes and does this once." })}
        </p>
      ) : null}
      {liveRuns.length > 0 && (
        <div className="mt-2 flex flex-col gap-1" data-testid="auto-plug-runs">
          {liveRuns.map((run) => (
            <AutoPlugChip key={run.id} run={run} handle={liveRuns.length > 1 ? handleOf(run.socialConnectionId) : null} />
          ))}
        </div>
      )}
      {live && watching && !samePlug(draft, saved) && (
        <div className="mt-2 flex justify-end">
          <Button
            type="button"
            size="sm"
            onClick={() => void save(draft)}
            disabled={saving || noAction || over}
            data-testid="auto-plug-save"
            className="h-8 px-3 text-xs"
          >
            {formatMessage({ id: "auto_plug.save", defaultMessage: "Save Auto-plug" })}
          </Button>
        </div>
      )}
    </div>
  )
}
