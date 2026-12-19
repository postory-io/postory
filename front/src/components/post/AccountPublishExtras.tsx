"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { PartDelayControl } from "@/components/post/PartDelayControl"
import { apiErrorMessage } from "@/components/post/composerApiMessage"
import { updatePublishPrefs, type PublishPrefs } from "@/services/publishPrefs"
import type { ConnectorResponse } from "@/types/connector"
import { accountLabel } from "@/lib/platformNames"
import { CONTROL_BOX, CONTROL_HEIGHT, SettingRow } from "@/components/post/settingsForm"
import { cn } from "@/lib/utils"

/** A text box on the settings' box (`CONTROL_BOX`), growing with what is typed. */
const FIELD = "min-h-16 w-full resize-none rounded-md border border-border bg-card px-2.5 py-1.5 text-[13px] md:text-[13px] shadow-none field-sizing-content"

interface AccountPublishExtrasProps {
  connector: ConnectorResponse
  /** This post on this account: its own comment, `undefined` = the post's. */
  showCommentOverride: boolean
  commentOverride: string | undefined
  onCommentOverride: (value: string | undefined) => void
  prefs: PublishPrefs | undefined
  onPrefsSaved: (prefs: PublishPrefs) => void
}

/**
 * Inside an account's settings block: this post's own first comment there
 * (empty = none on this account), and the account's finisher — a closing part
 * after every long enough thread, saved on the account for every post.
 */
export function AccountPublishExtras({
  connector, showCommentOverride, commentOverride, onCommentOverride, prefs, onPrefsSaved,
}: AccountPublishExtrasProps) {
  const { formatMessage } = useIntl()
  return (
    // Rows of the settings block it sits in (`SettingRows`): the same label, control and hint.
    <div className="contents" data-testid="account-publish-extras">
      {showCommentOverride && (
        <SettingRow
          label={formatMessage({ id: "composer.comment_override.label", defaultMessage: "First comment" })}
          hint={formatMessage({ id: "composer.comment_override.hint", defaultMessage: "Replaces the post's first comment on this channel" })}
        >
          <div className="flex w-full min-w-0 flex-col gap-2">
            <div className={cn(CONTROL_HEIGHT, "flex items-center")}>
              <Switch
                checked={commentOverride !== undefined}
                onCheckedChange={(checked) => onCommentOverride(checked === true ? "" : undefined)}
                aria-label={formatMessage({ id: "composer.comment_override.toggle", defaultMessage: "Own first comment on this channel" })}
                data-testid="comment-override-toggle"
              />
            </div>
            {commentOverride !== undefined && (
              <Textarea
                value={commentOverride}
                onChange={(e) => onCommentOverride(e.target.value)}
                data-testid="comment-override-input"
                placeholder={formatMessage({ id: "composer.comment_override.placeholder", defaultMessage: "Leave empty to send no comment here" })}
                className={FIELD}
              />
            )}
          </div>
        </SettingRow>
      )}
      {prefs?.supported && (
        // Keyed by the saved prefs: a save remounts it on what was stored.
        <FinisherEditor key={JSON.stringify(prefs)} connector={connector} prefs={prefs} onPrefsSaved={onPrefsSaved} />
      )}
    </div>
  )
}

function FinisherEditor({ connector, prefs, onPrefsSaved }: {
  connector: ConnectorResponse
  prefs: PublishPrefs
  onPrefsSaved: (prefs: PublishPrefs) => void
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  const [enabled, setEnabled] = useState(prefs.finisher_enabled)
  const [text, setText] = useState(prefs.finisher_text ?? "")
  const [delay, setDelay] = useState<number | null>(prefs.finisher_delay_seconds)
  const [minParts, setMinParts] = useState(prefs.finisher_min_parts)
  const [saving, setSaving] = useState(false)

  const dirty =
    enabled !== prefs.finisher_enabled ||
    text.trim() !== (prefs.finisher_text ?? "").trim() ||
    delay !== prefs.finisher_delay_seconds ||
    minParts !== prefs.finisher_min_parts

  const save = async () => {
    setSaving(true)
    try {
      const saved = await updatePublishPrefs(connector.id, {
        finisher_enabled: enabled,
        finisher_text: text.trim() || null,
        finisher_delay_seconds: delay,
        finisher_min_parts: minParts,
      })
      toast.success(formatMessage({ id: "composer.finisher.saved", defaultMessage: "Finisher saved for {handle}" }, { handle: accountLabel(connector) }))
      onPrefsSaved(saved)
    } catch (err) {
      toast.error(apiErrorMessage(err, formatMessage({ id: "composer.finisher.save_failed", defaultMessage: "Couldn't save the finisher" }), intl))
      setSaving(false)
    }
  }

  return (
    <div className="contents" data-testid="finisher-editor">
      <SettingRow
        label={formatMessage({ id: "composer.finisher.title", defaultMessage: "Finisher" })}
        hint={formatMessage({ id: "composer.finisher.hint", defaultMessage: "Every thread on this channel, not just this post" })}
      >
        <div className="flex w-full min-w-0 flex-col gap-2">
          <div className={cn(CONTROL_HEIGHT, "flex items-center")}>
            <Switch
              checked={enabled}
              onCheckedChange={setEnabled}
              aria-label={formatMessage({ id: "composer.finisher.enable", defaultMessage: "Send a finisher after threads" })}
              data-testid="finisher-toggle"
            />
          </div>
          {enabled && (
            <>
              <Textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                data-testid="finisher-text"
                placeholder={formatMessage({ id: "composer.finisher.placeholder", defaultMessage: "A closing post — follow for more, a link, a recap…" })}
                className={FIELD}
              />
              <div className="flex flex-wrap items-center gap-2 text-[13px]">
                <label className="flex items-center gap-2 text-muted-foreground">
                  {formatMessage({ id: "composer.finisher.min_parts", defaultMessage: "From parts" })}
                  <input
                    type="number"
                    min={1}
                    max={25}
                    value={minParts}
                    onChange={(e) => setMinParts(Math.min(25, Math.max(1, Number(e.target.value) || 1)))}
                    className={cn(CONTROL_BOX, "w-16 text-foreground outline-none focus-visible:border-spot-text")}
                  />
                </label>
                <PartDelayControl
                  value={delay}
                  onChange={setDelay}
                  label={formatMessage({ id: "composer.finisher.delay_target", defaultMessage: "the finisher" })}
                  className={cn(CONTROL_BOX, "gap-1.5 [&_svg]:size-3.5")}
                />
              </div>
            </>
          )}
          {dirty && (
            <Button size="sm" variant="outline" onClick={save} disabled={saving} className={cn(CONTROL_HEIGHT, "self-start rounded-md")}>
              {formatMessage({ id: "composer.finisher.save", defaultMessage: "Save finisher" })}
            </Button>
          )}
        </div>
      </SettingRow>
    </div>
  )
}
